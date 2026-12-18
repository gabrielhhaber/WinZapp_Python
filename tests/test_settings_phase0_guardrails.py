"""Guardrails of the settings reorganisation (issue 1203, phase 0): Ctrl+F,
search captions, the checklist helper and static bans. No window is created."""

import re
from pathlib import Path

import wx

from core.checklist_control import (
    checked_keys, is_toggle_key, row_to_focus_on_enter, toggle_flags)
from ui.dialogs.settings_pages import clean_caption, is_search_shortcut

ROOT = Path(__file__).resolve().parents[1]
DIALOGS = ROOT / "client" / "ui" / "dialogs"


def test_ctrl_f_alone_is_the_search_shortcut():
    assert is_search_shortcut(ord("F"), True, False, False)
    assert not is_search_shortcut(ord("F"), False, False, False)
    assert not is_search_shortcut(ord("F"), True, True, False)
    assert not is_search_shortcut(ord("F"), True, False, True)
    assert not is_search_shortcut(ord("G"), True, False, False)


def test_clean_caption_drops_trailing_colon_and_spaces():
    assert clean_caption("Language:") == "Language"
    assert clean_caption(" Langue : ") == "Langue"
    assert clean_caption("Sprache：") == "Sprache"
    assert clean_caption("A: b") == "A: b"


def test_toggle_flags_and_checked_keys():
    assert toggle_flags([False, True], 0) == [True, True]
    assert toggle_flags([False], 5) == [False]
    assert checked_keys(["a", "b", "c"], [True, False, True]) == ["a", "c"]


def test_an_unselected_list_takes_the_focus_on_its_first_row():
    assert row_to_focus_on_enter(-1, 8) == 0
    assert row_to_focus_on_enter(3, 8) is None
    assert row_to_focus_on_enter(-1, 0) is None


def test_toggle_keys():
    assert is_toggle_key(wx.WXK_SPACE) and is_toggle_key(wx.WXK_RETURN)
    assert not is_toggle_key(ord("a"))


def test_no_parenthetical_mnemonics_in_en_us_catalog():
    """"(&u)" is read twice by NVDA; the mnemonic goes in the word."""
    po = (ROOT / "translations" / "en-US" / "LC_MESSAGES" / "winzapp.po").read_text(
        encoding="utf-8")
    assert not re.findall(r"\(&\w\)", po)


#: Hover-only or dead help calls still in the settings modules; phase 2 of
#: the reorganisation removes them, so this count may only go down.
HELP_CALL_BUDGET = {"settings_dialog.py": 6, "whatsapp_privacy_panel.py": 1}


def test_settings_help_and_tooltip_calls_do_not_grow():
    for name in {p.name for p in DIALOGS.glob("*settings*.py")} | set(HELP_CALL_BUDGET):
        text = (DIALOGS / name).read_text(encoding="utf-8")
        used = len(re.findall(r"\.(?:SetHelpText|SetToolTip)\(", text))
        assert used <= HELP_CALL_BUDGET.get(name, 0), name
