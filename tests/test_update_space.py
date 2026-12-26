"""An update that does not fit is refused before any WinZapp closes for it."""

import types

import pytest

import updater
from core import update_space
from core.update_handoff import InstallHandoff

MB = 1024 * 1024


@pytest.fixture
def package(tmp_path):
    root = tmp_path / "pkg" / "WinZapp"
    (root / "_internal" / "PIL").mkdir(parents=True)
    (root / "WinZapp.exe").write_bytes(b"x" * 100)
    (root / "_internal" / "PIL" / "a.pyd").write_bytes(b"x" * 200)
    (root / "api.js").write_bytes(b"x" * 5000)   # written over the installed one
    return root


def _disk(free):
    return lambda _path: types.SimpleNamespace(free=free)


def test_only_the_files_written_beside_the_old_ones_are_counted(package):
    exact = update_space.MARGIN + 300
    assert update_space.megabytes_needed_if_short(str(package), "C:/x", _disk(exact)) == 0
    short = update_space.megabytes_needed_if_short(str(package), "C:/x", _disk(exact - 1))
    assert short * MB >= exact


def test_what_cannot_be_read_does_not_stop_the_update(package, tmp_path):
    def broken(_path):
        raise OSError("no answer")
    assert update_space.megabytes_needed_if_short(str(package), "C:/x", broken) == 0
    assert update_space.megabytes_needed_if_short(str(tmp_path / "none"), "C:/x", _disk(0)) == 0


def test_the_dialog_says_so_and_asks_no_account_to_close(package, monkeypatch):
    monkeypatch.setattr(updater, "_is_frozen", lambda: True)
    monkeypatch.setattr(updater, "_outer_exe_dir", lambda: "D:\\WinZapp")
    monkeypatch.setattr(updater, "megabytes_needed_if_short",
                        lambda source, install: 321 if source == str(package) else 0)
    monkeypatch.setattr("core.update_guard_process.find_guard", lambda _package: "guard.exe")
    monkeypatch.setattr(updater.wx, "CallAfter", lambda fn, *a: fn(*a))

    def never(*_a, **_k):
        raise AssertionError("nothing may close or start")
    monkeypatch.setattr(updater, "_run_batch_installer", never)
    dialog = types.SimpleNamespace(
        _extracted_dir=str(package.parent), _relaunch_app=True, _install_ok=False, _error_msg="",
        _handoff=InstallHandoff(), _request_install_handoff=never,
        _gauge=types.SimpleNamespace(SetValue=lambda value: None),
        _status_label=types.SimpleNamespace(SetLabel=lambda text: None),
        _main_window=types.SimpleNamespace(i18n=types.SimpleNamespace(
            t=lambda key: key + " {drive} {needed}"), wpp_port=6300),
        _quit_other_accounts=never, _claim_install_slot=never, _end_install_slot=never,
        EndModal=lambda result: None, IsModal=lambda: True)
    updater.UpdateProgressDialog._worker(dialog)
    assert dialog._error_msg == "update_no_space D:\\ 321"
    assert dialog._install_ok is False
