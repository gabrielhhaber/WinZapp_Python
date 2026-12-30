"""Configurações, every tab, driven through the real dialog: every settings-backed
checkbox opens on the stored value (or the shipped default), and what the user
leaves ticked is what Apply writes — for each one, not just the one someone
remembered to test.

The list of checkboxes is not written out here. It comes from the same parse
tests/test_settings_checkboxes_wiring.py uses, so a checkbox added to any tab
is covered the moment it exists, and that file fails loudly if the parse stops
finding them. A box whose section is read through its own module (the
Transcrição tab's) is not visible to that parse; it is declared there, with
the key it writes, in WIRED_THROUGH_A_MODULE, and driven here all the same.

The static file proves load and save name the same key; this one proves that
wiring actually carries the value through wx, which a source reading cannot
see (a load that runs before the control exists, a later write in
_apply_values() overwriting the key, a side effect that resets a box).

Start with Windows and the locked-chat navigation policy are not toggled: they
are not settings.json values (see NOT_BACKED_BY_SETTINGS in the static wiring
test). Applying the first would write the runner's real Windows registry; the
second belongs to the authenticated encrypted vault and has its own focused
tests.

Needs a real wx.App — see tests/test_settings_dialog_apply_button.py's
docstring for why this dialog cannot be exercised against a stub.
"""

import pytest
import wx

from core.i18n import I18n
from core.sound_system import DEFAULT_PACK_ID
from core.utils import DEFAULT_SETTINGS
from tests.conftest import hidden_frame
from tests.settings_dialog_frame import give_global_settings
from tests.test_settings_checkboxes_wiring import checkbox_keys
from ui.dialogs.settings_dialog import SettingsDialog

# Creates a REAL top-level wx dialog - see the wxgui marker in pytest.ini.
pytestmark = pytest.mark.wxgui


CHECKBOXES = checkbox_keys()
IDS = [attr for attr, _, _ in CHECKBOXES]


class _FakeSoundSystem:
    def get_output_devices(self):
        return []

    def get_input_devices(self):
        return []

    def apply_output_device(self, name):
        return True

    def apply_effects_device(self, name):
        return True


def _make_frame(settings):
    frame = hidden_frame()
    frame.settings = settings
    # _apply_values() reports storage changes to the main window; the stub
    # has no sweep to start.
    frame._on_auto_download_settings_changed = lambda old, new: None
    frame.app_name = "WinZapp"
    frame.i18n = I18n(frame)
    frame.i18n.get_language()
    frame.wpp_port = 6300
    frame.wpp_custom_api = False
    frame._sound_packs = {DEFAULT_PACK_ID: {"name": "Default", "path": ""}}
    frame._default_sound_pack = {"name": "Default", "path": ""}
    frame.set_global_hotkey = lambda vk, mod: None
    frame.save_settings = lambda: None
    give_global_settings(frame)
    frame.load_sounds = lambda: None
    frame.apply_language_changes = lambda: None
    frame.sound_system = _FakeSoundSystem()
    frame.refresh_sound_packs = lambda: None
    frame.chat_refreshes = []
    frame.add_chats_to_ui = lambda: frame.chat_refreshes.append(True)
    # Turning "show tray icon" off (its default is on) reads and clears
    # main_window.tray_icon; _init_tray is only reached going off -> on, which
    # these tests never do, and is stubbed so a future one cannot build a real
    # tray icon either.
    frame.tray_icon = None
    frame._init_tray = lambda: None
    return frame


@pytest.fixture
def make_dialog(wx_app):
    created = []

    def _make(settings=None):
        dlg = SettingsDialog(_make_frame(settings if settings is not None else {}))
        created.append(dlg)
        return dlg

    yield _make
    # The dialog AND its hidden parent frame, deleted now rather than queued
    # for an idle cycle that never comes (see conftest.destroy_now).
    from tests.conftest import destroy_now
    destroy_now(*created)


def _default(section, key):
    return bool(DEFAULT_SETTINGS[section][key])


def _opposite_of_defaults():
    settings = {}
    for _, section, key in CHECKBOXES:
        settings.setdefault(section, {})[key] = not _default(section, key)
    return settings


@pytest.mark.parametrize("attr, section, key", CHECKBOXES, ids=IDS)
def test_an_install_without_the_key_shows_the_shipped_default(make_dialog, attr, section, key):
    dialog = make_dialog({})

    assert getattr(dialog, attr).GetValue() is _default(section, key)


@pytest.mark.parametrize("attr, section, key", CHECKBOXES, ids=IDS)
def test_a_stored_value_is_what_the_box_shows(make_dialog, attr, section, key):
    """Every key set to the opposite of its default at once: a box loading
    from a neighbour's key shows the wrong state here."""
    dialog = make_dialog(_opposite_of_defaults())

    assert getattr(dialog, attr).GetValue() is (not _default(section, key))


def test_apply_writes_each_box_to_its_own_key(make_dialog):
    expected = {(section, key): not _default(section, key) for _, section, key in CHECKBOXES}
    dialog = make_dialog({})
    for attr, section, key in CHECKBOXES:
        getattr(dialog, attr).SetValue(not _default(section, key))

    assert dialog._apply_values() is True

    stored = dialog.main_window.settings
    wrong = {
        f"{section}.{key}": stored.get(section, {}).get(key)
        for (section, key), value in expected.items()
        if stored.get(section, {}).get(key) is not value
    }
    assert wrong == {}


def test_opening_again_after_apply_keeps_every_choice(make_dialog):
    """The full cycle a user goes through: change, save, reopen."""
    first = make_dialog({})
    for attr, section, key in CHECKBOXES:
        getattr(first, attr).SetValue(not _default(section, key))
    assert first._apply_values() is True

    second = make_dialog(first.main_window.settings)

    wrong = [
        attr for attr, section, key in CHECKBOXES
        if getattr(second, attr).GetValue() is _default(section, key)
    ]
    assert wrong == []


def test_hiding_own_sender_refreshes_the_open_messages(make_dialog):
    from types import SimpleNamespace

    dialog = make_dialog({})
    refreshed = []
    dialog.main_window.conversations_panel = SimpleNamespace(
        conversation={"jid": "chat"},
        populate_messages=lambda **kwargs: refreshed.append(kwargs),
    )
    dialog._hide_own_sender_cb.SetValue(True)

    assert dialog._apply_values() is True

    assert refreshed == [{"preserve_focus": True}]
    assert dialog.main_window.chat_refreshes == [True]
    assert dialog.main_window.settings["user_interface"]["hide_own_sender_in_message_list"] is True


@pytest.mark.parametrize("stored, shown, changed_to", [("12", True, "24"), ("24", False, "12")])
def test_the_scheduling_clock_is_shown_and_written_only_when_changed(
        make_dialog, stored, shown, changed_to):
    """Not a true/false setting, so CHECKBOXES leaves it out (NOT_BACKED_BY_SETTINGS)."""
    dialog = make_dialog({"user_interface": {"schedule_clock": stored}})
    ui = dialog.main_window.settings["user_interface"]
    assert dialog._schedule_12_hour_cb.GetValue() is shown

    assert dialog._apply_values() is True
    assert ui["schedule_clock"] == stored

    dialog._schedule_12_hour_cb.SetValue(not shown)
    assert dialog._apply_values() is True
    assert ui["schedule_clock"] == changed_to


def test_unchanged_boxes_are_saved_as_they_were(make_dialog):
    """Opening Settings and pressing OK must not reset anything.

    The expected values are taken before the dialog opens: the dialog keeps
    the very same settings dict and _apply_values() writes into it, so
    comparing against that dict afterwards would compare it with itself."""
    expected = {(section, key): not _default(section, key) for _, section, key in CHECKBOXES}
    dialog = make_dialog(_opposite_of_defaults())

    assert dialog._apply_values() is True

    stored = dialog.main_window.settings
    assert {(s, k): stored[s][k] for (s, k) in expected} == expected


def test_fixed_quick_reactions_box_sits_on_the_reactions_tab_and_reaches_the_reaction_dialog(
    make_dialog,
):
    """Pinned by name as well as by the parse above: this is the key
    ConversationsPanel._on_menu_react reads to use the twelve configured rows
    (off by default: most-used first)."""
    assert ("_fixed_quick_reactions_cb", "reactions",
            "fixed_quick_reactions") in CHECKBOXES

    dialog = make_dialog({})
    box = dialog._fixed_quick_reactions_cb
    assert box.GetParent() is dialog._reactions_page
    assert box.GetValue() is False

    box.SetValue(True)
    assert dialog._apply_values() is True
    assert dialog.main_window.settings["reactions"]["fixed_quick_reactions"] is True

    assert make_dialog(dialog.main_window.settings)._fixed_quick_reactions_cb.GetValue() is True


def test_show_typing_row_row_sits_on_the_messages_page_and_apply_refreshes_the_open_chat(
        make_dialog):
    """The key ui/conversation_panel/typing_row.py reads on every presence
    update (off by default). Apply must also refresh the open conversation, so
    the row shows or goes away at once instead of at the next presence event."""

    class _ConversationsPanel:
        def __init__(self):
            self.refreshed = 0

        def refresh_typing_row(self):
            self.refreshed += 1

    dialog = make_dialog({})
    panel = _ConversationsPanel()
    dialog.main_window.conversations_panel = panel
    checklist = dialog._messages_display_list
    assert checklist.GetParent() is dialog._messages_page
    assert "show_typing_row" not in checklist.get_checked()

    checklist.set_checked(checklist.get_checked() + ["show_typing_row"])
    assert dialog._apply_values() is True
    assert dialog.main_window.settings["user_interface"]["show_typing_row"] is True
    assert panel.refreshed == 1

    assert "show_typing_row" in make_dialog(
        dialog.main_window.settings)._messages_display_list.get_checked()


class TestTheUserInterfacePageScrolls:
    """The Interface options are in the windows of the Messages and
    Conversations buttons, which scroll: on a plain panel the sizer squeezed
    the bottom ones to a height of zero, and NVDA, which finds a control's
    group box by geometry, read "Posição para anunciar itens selecionados" on
    the checkbox after the group instead of on its radio buttons. The mechanism
    is pinned without a dialog in test_settings_ui_page_scrolls.py; these are
    the real pages."""

    @staticmethod
    def _pages(dlg):
        pages = (dlg._messages_page, dlg._chats_page, dlg._selection_page)
        for page in pages:
            page.Layout()
            page.FitInside()
        return pages

    def test_the_pages_are_scrolled_panels(self, make_dialog):
        from wx.lib.scrolledpanel import ScrolledPanel
        dlg = make_dialog()
        for page in (dlg._ui_page, dlg._messages_page, dlg._chats_page, dlg._selection_page):
            assert isinstance(page, ScrolledPanel)

    def test_no_option_is_squeezed_out_of_existence(self, make_dialog):
        for page in self._pages(make_dialog()):
            flat = [child for child in page.GetChildren()
                    if child.IsShown() and child.GetSize().height <= 0]
            assert not flat, [child.GetLabel() for child in flat]

    def test_every_radio_button_sits_inside_a_group_box(self, make_dialog):
        from tests.test_settings_ui_page_scrolls import group_box_of
        for page in self._pages(make_dialog()):
            boxes = [child for child in page.GetChildren() if isinstance(child, wx.StaticBox)]
            radios = [child for child in page.GetChildren() if isinstance(child, wx.RadioButton)]
            assert boxes and radios
            outside = [radio.GetLabel() for radio in radios if group_box_of(radio, boxes) is None]
            assert not outside

    def test_the_reported_group_and_the_checkbox_before_it(self, make_dialog):
        from tests.test_settings_ui_page_scrolls import group_box_of
        dlg = make_dialog()
        page = self._pages(dlg)[2]
        boxes = [child for child in page.GetChildren() if isinstance(child, wx.StaticBox)]
        for radio in (dlg._selected_announce_start_rb, dlg._selected_announce_end_rb):
            assert group_box_of(radio, boxes) is dlg._selected_announce_box
        assert group_box_of(dlg._keep_search_after_open_cb, boxes) is None


def test_changing_the_unread_position_repaints_the_chat_list(make_dialog):
    """Issue 684: every row says its new-message count; a changed position
    must not wait for the next full rebuild (the single-row refresh would
    mix both orders meanwhile)."""
    dialog = make_dialog({})
    dialog._unread_position_before_rb.SetValue(True)

    assert dialog._apply_values() is True

    assert dialog.main_window.settings["user_interface"]["unread_count_position"] == "before"
    assert dialog.main_window.chat_refreshes
