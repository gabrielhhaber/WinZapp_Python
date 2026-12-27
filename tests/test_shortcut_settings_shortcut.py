"""File > Keyboard shortcut settings opens Settings on the shortcuts, on
Ctrl+Shift+period.

Plain Ctrl+. was the first idea, but it is the emoji picker's key (messages and
status scopes). No window is opened and wx is not imported: the catalog is plain
data and the wiring is read from source, like tests/test_whatsapp_settings_shortcut.py.
"""

from pathlib import Path

from core.shortcut_catalog import SHORTCUTS

ROOT = Path(__file__).resolve().parents[1] / "client"
CTRL, SHIFT = 2, 4
PERIOD = ord(".")


def _source(path):
    return (ROOT / path).read_text(encoding="utf-8-sig")


def test_the_catalog_row_is_ctrl_shift_period():
    rows = [s for s in SHORTCUTS if s.id == "main.ID_CTRL_SHIFT_PERIOD"]
    assert len(rows) == 1
    row = rows[0]
    assert (row.scope, row.command) == ("main", "ID_CTRL_SHIFT_PERIOD")
    assert (row.mod, row.key) == (CTRL | SHIFT, PERIOD)


def test_no_other_command_defaults_to_that_chord():
    clashes = [s.id for s in SHORTCUTS
               if (s.mod, s.key) == (CTRL | SHIFT, PERIOD)
               and s.id != "main.ID_CTRL_SHIFT_PERIOD"]
    assert clashes == []


def test_the_main_window_table_opens_the_shortcut_settings():
    source = _source("main_window/shortcuts.py")
    assert "self.ID_CTRL_SHIFT_PERIOD = wx.NewIdRef()" in source
    assert "ord('.'), self.ID_CTRL_SHIFT_PERIOD)" in source
    assert "self.open_shortcut_settings, id=self.ID_CTRL_SHIFT_PERIOD" in source
    assert "dlg.show_shortcut_settings()" in source


def test_the_menu_item_advertises_and_follows_the_binding():
    chrome = _source("main_window/window_chrome.py")
    # Built once and relabelled after a language change: both must carry it.
    assert chrome.count("menu_settings_shortcuts')}\\tCtrl+Shift+.") == 2
    bindings = _source("ui/shortcut_bindings.py")
    assert "'_ID_SHORTCUT_SETTINGS': 'main.ID_CTRL_SHIFT_PERIOD'" in bindings


def test_the_dialog_opens_the_shortcuts_window_on_the_interface_page():
    source = _source("ui/dialogs/settings_dialog.py")
    body = source.split("def show_shortcut_settings(self):")[1].split("    def ")[0]
    assert "self._ui_page" in body and "self._shortcuts_dialog.open" in body


def test_the_shortcuts_help_lists_it():
    assert 'i18n.t("shortcut_ctrl_shift_period_label")' in _source("ui/dialogs/shortcuts_dialog.py")
