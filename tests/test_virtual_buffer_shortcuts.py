"""The virtual buffer's keys on Settings > Keyboard shortcuts (shortcuts_tab.py).

They are system-wide like the call keys, but ship unbound. Runs the page's
mixin on the same stub as test_keyboard_shortcut_scenarios.py: no window.
"""

from types import SimpleNamespace

import wx

from core import virtual_buffer as vb
from tests.test_keyboard_shortcut_scenarios import _tree_on, settings_stub, translate, window
from ui.dialogs.shortcuts_tab import (
    CALL_ANSWER, GLOBAL_IDS, SYSTEM_KEY_DEFAULTS, SYSTEM_KEYS, VIRTUAL_BUFFER_KEYS,
    shortcuts_help_text, system_hotkeys, visible_shortcuts,
)

NEXT_ITEM = VIRTUAL_BUFFER_KEYS[vb.ACTIONS.index("next_item")]


def test_every_action_has_a_system_wide_row_with_its_own_setting():
    assert [s.label for s in VIRTUAL_BUFFER_KEYS] == [
        f"virtual_buffer_{a}_label" for a in vb.ACTIONS]
    assert all(s.scope == "global" and s.id in GLOBAL_IDS for s in VIRTUAL_BUFFER_KEYS)
    assert [SYSTEM_KEYS[s.id] for s in VIRTUAL_BUFFER_KEYS] == list(vb.HOTKEY_SETTING_KEYS)
    assert all(SYSTEM_KEY_DEFAULTS[k] is None for k in vb.HOTKEY_SETTING_KEYS)


def test_the_rows_are_listed_even_while_the_buffer_is_off():
    rows = visible_shortcuts(window())
    assert set(VIRTUAL_BUFFER_KEYS) <= set(rows)


def test_a_key_starts_unbound():
    dialog = settings_stub()
    assert dialog._shortcut_binding(NEXT_ITEM) is None


def test_binding_a_key_and_pressing_ok_saves_it(monkeypatch):
    monkeypatch.setattr("ui.dialogs.shortcuts_tab.refresh_shortcuts", lambda _: None)
    dialog = settings_stub()
    dialog.main_window.settings["general"] = {}
    dialog._system_hotkeys[vb.hotkey_setting_key("next_item")] = (0x28, 3)
    dialog._apply_shortcut_values()
    assert dialog.main_window.settings["general"]["virtual_buffer_next_item_hotkey"] == {
        "vk": 0x28, "mod": 3}


def test_reset_unbinds_it_again():
    dialog = settings_stub()
    dialog._system_hotkeys[vb.hotkey_setting_key("next_item")] = (0x28, 3)
    dialog._shortcut_list = _tree_on(NEXT_ITEM)
    dialog._reset_shortcut()
    assert dialog._shortcut_binding(NEXT_ITEM) is None


def test_reset_all_unbinds_every_buffer_key_and_restores_the_call_keys():
    dialog = settings_stub()
    dialog._system_hotkeys[vb.hotkey_setting_key("next_item")] = (0x28, 3)
    dialog._reset_all_shortcuts()
    assert dialog._shortcut_binding(NEXT_ITEM) is None
    assert dialog._shortcut_binding(CALL_ANSWER) == (7, wx.WXK_RETURN)


def test_a_buffer_key_cannot_take_a_call_key(monkeypatch):
    warnings = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args: warnings.append(args))
    dialog = settings_stub()
    assert not dialog._accept_shortcut(NEXT_ITEM, dialog._shortcut_binding(CALL_ANSWER))
    assert warnings


def test_the_help_text_lists_the_buffer_keys():
    text = shortcuts_help_text(window(), SimpleNamespace(t=translate))
    assert "virtual_buffer_next_item_label" in text


def test_the_page_shows_the_buffer_keys_this_account_answers_to():
    own = {"call_answer_hotkey": {"vk": 0x41, "mod": 3},
           vb.hotkey_setting_key("next_item"): {"vk": 0x28, "mod": 3}}
    install = {**own, vb.hotkey_setting_key("next_item"): {"vk": 0x26, "mod": 3}}
    keys = system_hotkeys(own, install)
    assert keys[vb.hotkey_setting_key("next_item")] == (0x26, 3)
    assert keys["call_answer_hotkey"] == (0x41, 3)


def test_ok_hands_only_changed_buffer_keys_to_the_window(monkeypatch):
    monkeypatch.setattr("ui.dialogs.shortcuts_tab.refresh_shortcuts", lambda _: None)
    dialog = settings_stub()
    saved = []
    dialog.main_window.settings["general"] = {"keyboard_shortcuts_shared": False}
    dialog.main_window.save_virtual_buffer_keys = lambda keys, before: saved.append((keys, before))
    dialog._system_hotkeys.update(dict.fromkeys(vb.HOTKEY_SETTING_KEYS))
    dialog._system_hotkeys_loaded = dict(dialog._system_hotkeys)
    dialog._system_hotkeys[vb.hotkey_setting_key("next_item")] = (0x28, 3)
    dialog._apply_shortcut_values()
    assert saved == [({vb.hotkey_setting_key("next_item"): {"vk": 0x28, "mod": 3}}, False)]
    assert vb.hotkey_setting_key("next_item") not in dialog.main_window.settings["general"]
    dialog._apply_shortcut_values()          # nothing changed since
    assert saved[-1] == ({}, False)
