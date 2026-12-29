"""The Mac's wait for the profile follows the Windows contract under a shutdown
budget: the process list query gets no more than what is left, and
extra_kill=False returns at once instead of killing the holders."""

import pathlib
import sys
from types import SimpleNamespace

import pytest

_MACOS = pathlib.Path(__file__).resolve().parents[1] / "macos"

pytestmark = pytest.mark.skipif(not (_MACOS / "winzapp_mac" / "profile_lock_mac.py").is_file(),
                                reason="no macOS layer in this checkout")

if str(_MACOS) not in sys.path:
    sys.path.insert(0, str(_MACOS))

from winzapp_mac import profile_lock_mac as P  # noqa: E402


def _stubbed(monkeypatch):
    seen = {"timeouts": [], "kills": 0}
    monkeypatch.setattr("core.profile_recovery.profile_is_local", lambda window: True)
    monkeypatch.setattr(P, "chrome_pids_owning_session",
                        lambda self, name, timeout=15: seen["timeouts"].append(timeout) or [4242])
    monkeypatch.setattr(P, "kill_orphaned_chrome_for_session",
                        lambda self, name: seen.__setitem__("kills", seen["kills"] + 1))
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    return seen


def test_without_extra_kill_a_held_profile_returns_false_and_kills_nothing(monkeypatch):
    seen = _stubbed(monkeypatch)
    assert P.wait_for_profile_release(SimpleNamespace(), "s" * 12, timeout=0.2, extra_kill=False) is False
    assert seen["kills"] == 0


def test_the_query_never_gets_more_than_the_time_left(monkeypatch):
    seen = _stubbed(monkeypatch)
    P.wait_for_profile_release(SimpleNamespace(), "s" * 12, timeout=0.2, extra_kill=False)
    assert seen["timeouts"] and all(1.0 <= t <= 15.0 for t in seen["timeouts"])


def test_with_extra_kill_the_holders_are_killed_as_before(monkeypatch):
    seen = _stubbed(monkeypatch)
    P.wait_for_profile_release(SimpleNamespace(), "s" * 12, timeout=0.2)
    assert seen["kills"] == 1
