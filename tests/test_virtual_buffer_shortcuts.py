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


def _refuse_swap(monkeypatch):
    """Answer No to the swap question; returns the questions asked."""
    asked = []

    class _Question:
        def __init__(self, *args, **kwargs):
            asked.append(args)

        def ShowModal(self):
            return wx.ID_NO

        def Destroy(self):
            pass

    monkeypatch.setattr(wx, "MessageDialog", _Question)
    return asked


def test_a_buffer_key_cannot_take_a_call_key(monkeypatch):
    asked = _refuse_swap(monkeypatch)
    dialog = settings_stub()
    assert not dialog._accept_shortcut(NEXT_ITEM, dialog._shortcut_binding(CALL_ANSWER))
    assert asked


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


NI_KEY = vb.hotkey_setting_key("next_item")
INSTALL_PAIR, OWN_PAIR = (0x26, 3), (0x28, 3)


def test_the_help_text_shows_the_buffer_keys_this_account_answers_to():
    from ui.dialogs.shortcuts_tab import hotkey_binding, shortcut_name
    i18n = SimpleNamespace(t=translate)
    w = window()
    w.settings["general"] = {NI_KEY: {"vk": OWN_PAIR[0], "mod": OWN_PAIR[1]}}
    w._virtual_buffer_key_settings = lambda shared=None: {
        NI_KEY: {"vk": INSTALL_PAIR[0], "mod": INSTALL_PAIR[1]}}
    text = shortcuts_help_text(w, i18n)
    assert shortcut_name(hotkey_binding(*INSTALL_PAIR), i18n) in text
    assert shortcut_name(hotkey_binding(*OWN_PAIR), i18n) not in text


def _buffer_page(shared=True, save_result=True, box_saved=True):
    """The page on an account whose own next-item key differs from the
    install's, as _build_shortcuts_page leaves it."""
    from tests.test_keyboard_shortcut_scenarios import _shared_stub
    dialog = _shared_stub(default_shared=shared)
    mw = dialog.main_window
    mw.settings["general"] = {"keyboard_shortcuts_shared": shared}
    mw._virtual_buffer_shares_keys = lambda: mw.settings["general"]["keyboard_shortcuts_shared"]

    def choose(state, before):
        if not box_saved:
            return False
        mw.settings["general"]["keyboard_shortcuts_shared"] = state["default_shared"]

    mw.choose_keyboard_shortcuts = choose
    saved = dialog.saved = []

    def save(keys, before):
        saved.append((keys, before))
        return save_result

    mw.save_virtual_buffer_keys = save
    dialog._load_buffer_keys({**dict.fromkeys(vb.HOTKEY_SETTING_KEYS), NI_KEY: INSTALL_PAIR},
                             {**dict.fromkeys(vb.HOTKEY_SETTING_KEYS), NI_KEY: OWN_PAIR},
                             mw._virtual_buffer_shares_keys())
    dialog._system_hotkeys_loaded = dict(dialog._system_hotkeys)
    return dialog


def _toggle(dialog, value):
    dialog._shortcuts_shared_box = SimpleNamespace(GetValue=lambda: value)
    dialog._on_shortcuts_shared_box()


NEW_PAIR = (0x22, 3)


class TestTheCheckBoxAndTheBufferKeys:
    def test_the_page_opens_on_the_home_the_window_answers_to(self):
        assert _buffer_page(shared=True)._system_hotkeys[NI_KEY] == INSTALL_PAIR
        assert _buffer_page(shared=False)._system_hotkeys[NI_KEY] == OWN_PAIR

    def test_checking_shows_the_installs_keys(self):
        dialog = _buffer_page(shared=False)
        _toggle(dialog, True)
        assert dialog._system_hotkeys[NI_KEY] == INSTALL_PAIR

    def test_unchecking_a_shared_account_keeps_the_keys_shown(self):
        dialog = _buffer_page(shared=True)
        _toggle(dialog, False)
        assert dialog._system_hotkeys[NI_KEY] == INSTALL_PAIR

    def test_checking_and_unchecking_again_brings_the_own_keys_back(self, monkeypatch):
        monkeypatch.setattr("ui.dialogs.shortcuts_tab.refresh_shortcuts", lambda _: None)
        dialog = _buffer_page(shared=False)
        _toggle(dialog, True)
        _toggle(dialog, False)
        assert dialog._system_hotkeys[NI_KEY] == OWN_PAIR
        dialog._apply_shortcut_values()
        assert dialog.saved == [({}, False)]

    def test_an_edit_survives_switching_away_and_back(self):
        dialog = _buffer_page(shared=True)
        dialog._system_hotkeys[NI_KEY] = NEW_PAIR
        _toggle(dialog, False)
        _toggle(dialog, True)
        assert dialog._system_hotkeys[NI_KEY] == NEW_PAIR

    def test_an_edit_made_after_unchecking_survives_checking_and_unchecking_again(self):
        dialog = _buffer_page(shared=True)
        _toggle(dialog, False)
        dialog._system_hotkeys[NI_KEY] = NEW_PAIR
        _toggle(dialog, True)
        assert dialog._system_hotkeys[NI_KEY] == INSTALL_PAIR
        _toggle(dialog, False)
        assert dialog._system_hotkeys[NI_KEY] == NEW_PAIR

    def test_unchecking_after_apply_starts_from_the_keys_just_saved(self, monkeypatch):
        """Apply keeps the dialog open: an install key saved there is what the
        account's own copy starts from on the next uncheck, not the copy made
        before it."""
        monkeypatch.setattr("ui.dialogs.shortcuts_tab.refresh_shortcuts", lambda _: None)
        dialog = _buffer_page(shared=True)
        _toggle(dialog, False)
        _toggle(dialog, True)
        dialog._system_hotkeys[NI_KEY] = NEW_PAIR
        dialog._apply_shortcut_values()
        _toggle(dialog, False)
        assert dialog._system_hotkeys[NI_KEY] == NEW_PAIR

    def test_checking_with_no_edit_saves_no_key(self, monkeypatch):
        monkeypatch.setattr("ui.dialogs.shortcuts_tab.refresh_shortcuts", lambda _: None)
        dialog = _buffer_page(shared=False)
        _toggle(dialog, True)
        dialog._apply_shortcut_values()
        assert dialog.saved == [({}, False)]

    def test_unchecking_hands_the_window_only_the_edit(self, monkeypatch):
        monkeypatch.setattr("ui.dialogs.shortcuts_tab.refresh_shortcuts", lambda _: None)
        dialog = _buffer_page(shared=True)
        _toggle(dialog, False)
        dialog._system_hotkeys[NI_KEY] = NEW_PAIR
        dialog._apply_shortcut_values()
        assert dialog.saved == [({NI_KEY: {"vk": NEW_PAIR[0], "mod": NEW_PAIR[1]}}, True)]
        dialog._apply_shortcut_values()          # saved: nothing changed since
        assert dialog.saved[-1] == ({}, False)

    def test_a_save_that_failed_is_tried_again_on_the_next_ok(self, monkeypatch):
        monkeypatch.setattr("ui.dialogs.shortcuts_tab.refresh_shortcuts", lambda _: None)
        dialog = _buffer_page(shared=True, save_result=False)
        dialog._system_hotkeys[NI_KEY] = OWN_PAIR
        dialog._apply_shortcut_values()
        dialog._apply_shortcut_values()
        change = {NI_KEY: {"vk": OWN_PAIR[0], "mod": OWN_PAIR[1]}}
        assert dialog.saved == [(change, True), (change, True)]

    def test_a_check_box_that_was_not_saved_saves_no_buffer_key(self, monkeypatch):
        monkeypatch.setattr("ui.dialogs.shortcuts_tab.refresh_shortcuts", lambda _: None)
        dialog = _buffer_page(shared=True, box_saved=False)
        _toggle(dialog, False)
        dialog._apply_shortcut_values()
        assert dialog.saved == []
