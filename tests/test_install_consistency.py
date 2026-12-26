"""A WinZapp.exe over the _internal of another version says so and stops."""

import os
import subprocess
import sys
import types

import pytest

from core import install_consistency as ic


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    """A frozen onedir WinZapp whose exe carries the stamp "new"; nothing here
    may show a box or open a page."""
    internal = tmp_path / "_internal"
    internal.mkdir()
    shown, opened = [], []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    monkeypatch.setitem(sys.modules, ic.STAMP_MODULE, types.SimpleNamespace(STAMP="new"))

    def box(_owner, message, title, _flags):
        shown.append((title, message))
        return box.answer
    box.answer = 7

    def leave(code):
        raise SystemExit(code)
    fake = types.SimpleNamespace(windll=types.SimpleNamespace(
        user32=types.SimpleNamespace(MessageBoxW=box)))
    monkeypatch.setitem(sys.modules, "ctypes", fake)
    monkeypatch.setattr(ic, "_texts", lambda: ("title", "message"))
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(os, "_exit", leave)
    return types.SimpleNamespace(internal=internal, box=box, shown=shown, opened=opened)


def test_a_matching_installation_starts(frozen):
    (frozen.internal / ic.STAMP_FILE).write_text("new\n")
    ic.stop_if_mixed()
    assert frozen.shown == []


@pytest.mark.parametrize("stamp", [None, "old"])
def test_a_mixed_installation_is_explained_and_does_not_start(frozen, stamp):
    if stamp:
        (frozen.internal / ic.STAMP_FILE).write_text(stamp)
    with pytest.raises(SystemExit):
        ic.stop_if_mixed()
    assert frozen.shown == [("title", "message")] and frozen.opened == []


def test_yes_opens_the_download_page(frozen):
    frozen.box.answer = 6
    with pytest.raises(SystemExit):
        ic.stop_if_mixed()
    assert frozen.opened == [ic.RELEASES_URL]


@pytest.mark.parametrize("change", ["source", "onefile", "mac", "unstamped"])
def test_other_kinds_of_run_are_never_stopped(frozen, monkeypatch, change):
    if change == "source":
        monkeypatch.setattr(sys, "frozen", False)
    elif change == "onefile":
        monkeypatch.setattr(sys, "_MEIPASS", str(frozen.internal.parent / "_MEI123"))
    elif change == "mac":
        monkeypatch.setattr(sys, "platform", "darwin")
    else:
        monkeypatch.setitem(sys.modules, ic.STAMP_MODULE, types.ModuleType(ic.STAMP_MODULE))
    ic.stop_if_mixed()
    assert frozen.shown == []


def test_an_unreadable_stamp_is_not_evidence(tmp_path):
    (tmp_path / ic.STAMP_FILE).mkdir()
    assert ic.is_mixed("new", str(tmp_path)) is False


def test_a_catalog_without_the_text_falls_back_to_english(monkeypatch):
    import startup_i18n
    monkeypatch.setattr(startup_i18n, "startup_i18n",
                        lambda: types.SimpleNamespace(t=lambda key: key))
    assert ic._texts() == (ic._TITLE, ic._MESSAGE)


def test_loading_the_check_imports_nothing_that_could_be_broken():
    """It runs before the import that fails in a mixed installation."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = ("import sys; import core.install_consistency; import startup_i18n;"
            "print([m for m in ('PIL','wx','requests','cryptography','av','numpy') if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], cwd=os.path.join(root, "client"),
                         capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "[]", out.stderr


def test_the_build_stamps_the_exe_and_its_folder_alike(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["build.py"])   # it parses its arguments on import
    import build
    monkeypatch.setattr(build, "BUILD_DIR", str(tmp_path / "build"))
    folder, stamp = build.write_build_stamp()
    namespace = {}
    with open(os.path.join(folder, ic.STAMP_MODULE + ".py"), encoding="ascii") as fh:
        exec(fh.read(), namespace)
    internal = tmp_path / "_internal"
    internal.mkdir()
    build.stamp_internal(str(internal), stamp)
    assert namespace["STAMP"] == stamp and not ic.is_mixed(stamp, str(internal))
    assert build.write_build_stamp()[1] != stamp   # two builds of one version differ
