"""Only temporary receipt files and generated text; no native/child calls."""
import pytest
from pathlib import Path


@pytest.mark.parametrize("value,expected", [
    ("stage:guard_lock", "stage:guard_lock"), ("stage:running", "stage:running"),
    ("error:job_configure:5", "error:job_configure:5"),
    ("error:guard_lock:32", "error:guard_lock:32"),
    ("completed:0", "completed:0"), ("completed:5", "completed:5"),
    ("error:process_create:2", "error:process_create:2"),
    # the PowerShell guardian's stages (issue #968) are no longer reported
    ("stage:compile", "unavailable"), ("error:process_resume:5", "unavailable"),
    ("error:job_assign:5\nprivate data", "unavailable"),
    ("error:job_assign:4294967296", "unavailable"),
    ("error:unknown:1", "unavailable"), ("stage:arbitrary_path", "unavailable"),
    ("C:\\Users\\private\\file", "unavailable"), ("", "unavailable"),
])
def test_only_known_stages_and_bounded_codes_can_enter_logs(tmp_path, value, expected):
    from core.update_guard_diagnostics import diagnostic_summary
    path = tmp_path / "diagnostic"
    path.write_text(value, encoding="ascii")
    assert diagnostic_summary(str(path)) == expected


def test_missing_diagnostic_never_becomes_a_permission_or_an_exception(tmp_path):
    from core.update_guard_diagnostics import diagnostic_summary
    assert diagnostic_summary(str(tmp_path / "missing")) == "unavailable"


def test_diagnostic_failures_cannot_hide_an_already_visible_commit(tmp_path, monkeypatch):
    from core import update_guard_launch as launch
    from core import update_install_guard as guard
    paths = guard.guard_paths(str(tmp_path), "a" * 32)
    guard.write_signal(paths["commit"], "commit")
    monkeypatch.setattr(launch, "write_recovery_note", lambda *args: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(launch.logging, "error", lambda *args: (_ for _ in ()).throw(OSError()))
    assert launch.launch_guarded(str(tmp_path / "run.bat"), paths, "", "handoff", "exe", "log",
                                  111, False, None, None, None, None, {}, recovery_text="Recovery")
    assert not Path(paths["abort"]).exists()


def test_the_native_guardian_reports_only_allowlisted_stages():
    """installer/update_guard.c: every stage it writes is one the log admits,
    and it writes codes, never a message or a path."""
    import re
    from core.update_guard_diagnostics import PHASES
    source = (Path(__file__).resolve().parents[1] / "installer" / "update_guard.c").read_text(
        encoding="utf-8")
    stages = set(re.findall(r'stage = "([a-z_]+)"', source))
    assert stages and stages <= PHASES
    assert stages | {"exit_code"} == PHASES
    assert '"error:%s:%lu"' in source and '"completed:%lu"' in source
    assert "FormatMessage" not in source
