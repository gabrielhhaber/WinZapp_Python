"""recorded_bridge_pid: the updater's second way to find the running bridge."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "client"))

from core import neonize_bridge_process as nbp


def _write(tmp_path, text, monkeypatch):
    monkeypatch.setattr(nbp, "run_dir", lambda bridge: str(tmp_path))
    (tmp_path / nbp.BRIDGE_PID_FILE).write_text(text, encoding="utf-8")


def test_a_live_bridge_with_a_matching_stamp(tmp_path, monkeypatch):
    _write(tmp_path, "42 stamp", monkeypatch)
    assert nbp.recorded_bridge_pid("b", alive=lambda p: True, created=lambda p: "stamp") == 42


def test_a_reused_pid_is_not_the_bridge(tmp_path, monkeypatch):
    _write(tmp_path, "42 stamp", monkeypatch)
    assert nbp.recorded_bridge_pid("b", alive=lambda p: True, created=lambda p: "other") == 0


def test_a_dead_or_missing_record_gives_zero(tmp_path, monkeypatch):
    _write(tmp_path, "42 stamp", monkeypatch)
    assert nbp.recorded_bridge_pid("b", alive=lambda p: False, created=lambda p: "stamp") == 0
    (tmp_path / nbp.BRIDGE_PID_FILE).unlink()
    assert nbp.recorded_bridge_pid("b", alive=lambda p: True) == 0
