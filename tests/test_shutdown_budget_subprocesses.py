"""A shutdown under a time budget (Windows session end: 4 s) does not start a
subprocess whose own timeout is longer than what is left, and never reads a cut
short answer as "Chrome released the profile"."""

import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from main_window import connection, wpp_server

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows process queries")


def _stub(**extra):
    stub = SimpleNamespace(wpp_custom_api=False, **extra)
    stub._shutdown_audit = lambda *a, **k: None
    return stub


def _cls(module):
    return next(v for v in vars(module).values()
                if isinstance(v, type) and hasattr(v, "wait_for_profile_release")
                or isinstance(v, type) and hasattr(v, "_find_pid_listening_on_port"))


def test_the_process_list_query_gets_no_more_than_the_wait_has_left(monkeypatch):
    seen = []
    cls = _cls(connection)
    stub = _stub(_chrome_pids_owning_session=lambda s, timeout=15: seen.append(timeout) or ["1"])
    monkeypatch.setattr(connection, "profile_is_local", lambda w: True)
    start = time.monotonic()
    assert cls.wait_for_profile_release(stub, "sess", timeout=2.0, extra_kill=False) is False
    assert time.monotonic() - start < 3.5
    assert seen and max(seen) <= 2.0 and min(seen) >= 1.0


def test_under_a_budget_the_holders_are_not_killed_and_waited_for_after_the_wait(monkeypatch):
    cls = _cls(connection)
    calls = []
    stub = _stub(_chrome_pids_owning_session=lambda s, timeout=15: ["1"],
                 _kill_orphaned_chrome_for_session=lambda s: calls.append("kill"))
    monkeypatch.setattr(connection, "profile_is_local", lambda w: True)
    assert cls.wait_for_profile_release(stub, "sess", timeout=1.0, extra_kill=False) is False
    assert calls == []                             # Node's tree kill takes Chrome down
    cls.wait_for_profile_release(stub, "sess", timeout=1.0)  # an ordinary exit still does it
    assert calls[:1] == ["kill"]


def test_a_query_cut_short_is_unknown_not_released(monkeypatch):
    cls = _cls(connection)

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("powershell", 1)

    monkeypatch.setattr(connection.subprocess, "check_output", slow)
    stub = SimpleNamespace()
    assert cls._chrome_pids_owning_session(stub, "sess", timeout=1) is None


def test_the_port_lookup_passes_the_remaining_time_to_netstat_and_tasklist(monkeypatch):
    cls = _cls(wpp_server)
    seen = []

    def fake(cmd, **kw):
        seen.append((cmd[0], kw["timeout"]))
        if cmd[0] == "netstat":
            return "  TCP    127.0.0.1:6300    0.0.0.0:0    LISTENING    4242\n"
        return '"node.exe","4242"'

    monkeypatch.setattr(wpp_server.subprocess, "check_output", fake)
    assert cls._find_pid_listening_on_port(SimpleNamespace(), 6300, timeout=2.5) == 4242
    assert dict(seen) == {"netstat": 2.5, "tasklist": 2.5}
