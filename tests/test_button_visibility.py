"""Visibility changes can be exercised without constructing a native window."""

import runpy
from string import Formatter
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.button_visibility import KNOWN_CONTROLS, SCREENS, button_is_visible, hidden_buttons
from tests.locales import load_strings, registered_locale_codes


class NativeButton:
    def __init__(self, parent, label):
        self.parent = parent
        self.visible = True
        self.focused = False
        self.focus_moves = 0

    def Show(self, show):
        changed = self.visible != show
        self.visible = show
        return changed

    def IsShown(self):
        return self.visible

    def HasFocus(self):
        return self.focused

    def Navigate(self, flags):
        self.focused = False
        self.focus_moves += 1
        assert flags == 5, "as Tab moves, forward"

    def GetParent(self):
        return self.parent


class Owner:
    def __init__(self):
        self.settings = {"user_interface": {"hidden_buttons": []}}
        self.layouts = 0

    def Layout(self):
        self.layouts += 1


@pytest.fixture
def button_module(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "client/ui/optional_button.py"
    with monkeypatch.context() as mask:
        mask.setitem(sys.modules, "wx", SimpleNamespace(
            Button=NativeButton,
            NavigationKeyEvent=SimpleNamespace(IsForward=1, FromTab=4)))
        return runpy.run_path(str(path))


def test_only_known_optional_controls_can_be_hidden():
    config = {"user_interface": {"hidden_buttons": [
        "active_call.call_captions_button", "active_call.voice_call_end_button",
        "navigation.settings", {"invalid": []}, "active_call.call_captions_button",
    ]}}
    assert hidden_buttons(config) == {"active_call.call_captions_button"}
    assert button_is_visible(config, "active_call", "voice_call_end_button")
    assert button_is_visible({}, "active_call", "call_captions_button")
    assert hidden_buttons({"user_interface": []}) == set()


def test_dynamic_caption_visibility_never_overrides_user_preference(button_module):
    main = Owner()
    button = button_module["OptionalButton"](
        main, main, "active_call", "call_captions_button")
    button.focused = True
    main.settings["user_interface"]["hidden_buttons"] = ["active_call.call_captions_button"]
    button_module["refresh_optional_buttons"](main)
    assert not button.IsShown()
    assert button.focus_moves == 1
    assert main.layouts == 1
    assert not button.Show(True)
    button.Hide()
    assert not button.Show(True)
    main.settings["user_interface"]["hidden_buttons"] = []
    button.Hide()
    button_module["refresh_optional_buttons"](main)
    assert not button.IsShown()
    assert button.Show(True)


def test_running_audio_share_retains_stop_control(button_module):
    main = Owner()
    main.settings["user_interface"]["hidden_buttons"] = ["active_call.call_desktop_share"]
    state = {"sharing": False}
    button = button_module["OptionalButton"](
        main, main, "active_call", "call_desktop_share", required=lambda: state["sharing"])
    assert not button.IsShown()
    state["sharing"] = True
    button.Show(True)
    assert button.IsShown()
    button.Hide()
    assert not button.IsShown()
    state["sharing"] = False
    button.Show(True)
    assert not button.IsShown()


def test_same_label_can_have_different_visibility_on_two_screens():
    settings = {"user_interface": {"hidden_buttons": ["composer.emoji_button"]}}
    assert not button_is_visible(settings, "composer", "emoji_button")
    assert button_is_visible(settings, "status", "emoji_button")
    assert len(KNOWN_CONTROLS) == sum(len(labels) for _, labels in SCREENS.values())


@pytest.mark.parametrize("locale", registered_locale_codes())
def test_all_screen_and_control_labels_are_localized(locale):
    strings = load_strings(locale)
    for screen_label, controls in SCREENS.values():
        for label in (screen_label, *controls.values()):
            text = strings[label]
            assert text
            assert all(field is None for _, field, _, _ in Formatter().parse(text)), label


def test_the_same_action_can_be_hidden_only_in_one_result_window():
    config = {"user_interface": {"hidden_buttons": [
        "media_answer.ai_copy_answer", "sound_events.sound_event_preview",
    ]}}
    assert not button_is_visible(config, "media_answer", "ai_copy_answer")
    assert button_is_visible(config, "text_answer", "ai_copy_answer")
    assert button_is_visible(config, "sound_events", "sound_event_preview")


def test_saved_preferences_are_preserved_when_moving_between_screens():
    from ui.dialogs.visible_buttons_dialog import VisibleButtonsDialog

    captions = "active_call.call_captions_button"
    emoji = "composer.emoji_button"

    class List:
        def __init__(self):
            self.checked = set()
            self.frozen = False

        def Freeze(self):
            self.frozen = True

        def Thaw(self):
            self.frozen = False

        def clear(self):
            assert self.frozen
            self.checked.clear()

        def add_row(self, key, label, checked):
            assert self.frozen
            if checked:
                self.checked.add(key)

        def get_checked(self):
            return list(self.checked)

        def set_checked(self, keys):
            assert self.frozen
            self.checked = set(keys)

        def select_row(self, index):
            self.selected = index

    class Editor:
        _label = VisibleButtonsDialog._label
        _store_screen = VisibleButtonsDialog._store_screen
        _show_screen = VisibleButtonsDialog._show_screen
        _change_screen = VisibleButtonsDialog._change_screen
        _restore_screen = VisibleButtonsDialog._restore_screen
        choices = VisibleButtonsDialog.choices

    dialog = Editor()
    dialog._i18n = SimpleNamespace(t=lambda key: key)
    dialog._screens = ("active_call", "composer")
    dialog._groups = {key: SCREENS[key][1] for key in dialog._screens}
    dialog._screen_index = 0
    dialog._hidden = {emoji}
    dialog._list = List()
    dialog._screen = SimpleNamespace(GetSelection=lambda: 1)
    dialog._show_screen()
    dialog._list.checked.remove(captions)
    dialog._change_screen(None)
    assert emoji not in dialog._list.checked
    assert dialog._list.selected == 0
    dialog._list.selected = 1
    dialog._restore_screen(None)
    assert dialog.choices() == [captions]
    assert dialog._list.selected == 1
    assert not dialog._list.frozen


@pytest.mark.parametrize("key", ["starred_play_or_open", "starred_open_file", "save_as"])
def test_starred_file_actions_are_independent_between_windows(key):
    settings = {"user_interface": {"hidden_buttons": [f"starred.{key}"]}}
    assert not button_is_visible(settings, "starred", key)
    assert button_is_visible(settings, "chat_starred", key)


@pytest.mark.parametrize("key", ["communities", "channels", "starred"])
def test_hidden_navigation_rows_do_not_block_global_shortcuts(key, monkeypatch):
    from unittest.mock import Mock
    from main_window.shortcuts import ShortcutsMixin

    main = Owner()
    main.settings["user_interface"]["hidden_buttons"] = [f"navigation.{key}"]
    assert not button_is_visible(main.settings, "navigation", key)
    open_view = Mock()
    path = ("ui.dialogs.starred_messages.show_starred_messages" if key == "starred"
            else f"main_window.content_panels.show_{key}")
    monkeypatch.setattr(path, open_view)
    getattr(ShortcutsMixin, f"_on_global_{key}")(main)
    open_view.assert_called_once_with(*((main, main) if key == "starred" else (main,)))


def test_hidden_captions_and_recording_buttons_keep_their_commands(button_module):
    from unittest.mock import Mock
    from main_window.call_captions import CallCaptionsMixin
    from ui.conversation_panel.voice_recording import VoiceRecordingMixin

    main = Owner()
    main.settings["user_interface"]["hidden_buttons"] = [
        "active_call.call_captions_button", "composer.record_voice_message"]
    make = button_module["OptionalButton"]
    main.voice_call_window_captions_button = make(main, main, "active_call", "call_captions_button")
    assert not main.voice_call_window_captions_button.IsShown()
    window = Mock()
    main._call_captions = {"window": window, "stopped": False}
    CallCaptionsMixin._on_call_captions_command(main)
    window.focus_list.assert_called_once_with()

    panel = SimpleNamespace(record_voice_message_btn=make(main, main, "composer", "record_voice_message"),
                            _is_recording=False, _recording_starting=False,
                            _start_voice_recording=Mock(), _send_voice_message=Mock())
    assert not panel.record_voice_message_btn.IsShown()
    VoiceRecordingMixin.on_record_voice_message(panel, None)
    panel._start_voice_recording.assert_called_once_with()
    panel._is_recording = True
    VoiceRecordingMixin.on_record_voice_message(panel, None)
    panel._send_voice_message.assert_called_once_with(None)


@pytest.mark.parametrize("viewing,offered", [(True, True), (True, False), (False, True)])
def test_describe_status_shortcut_uses_eligibility_not_visibility(button_module, viewing, offered):
    from unittest.mock import Mock
    from status_tab.status_ai import StatusAIMixin

    main = Owner()
    main.settings["user_interface"]["hidden_buttons"] = ["status.ai_describe_image_menu"]
    button = button_module["OptionalButton"](main, main, "status", "ai_describe_image_menu")
    assert not button.IsShown()
    panel = SimpleNamespace(_viewer_panel=SimpleNamespace(IsShown=lambda: viewing),
                            _current_status={}, _describe_status_btn=button, _describe_status=Mock(),
                            _status_describe_label=lambda status: "Describe" if offered else "")
    StatusAIMixin._on_describe_status(panel)
    assert panel._describe_status.call_count == int(viewing and offered)


def test_new_button_registers_once_and_survives_a_restart_before_the_view_opens(
        button_module, monkeypatch):
    from core import button_visibility as catalog

    monkeypatch.setattr(catalog, "KNOWN_CONTROLS", set(KNOWN_CONTROLS))
    monkeypatch.setattr(catalog, "SCREENS", {
        screen: (title, dict(rows)) for screen, (title, rows) in SCREENS.items()})
    main = Owner()
    hidden = ["channels.new_action"]
    main.settings["user_interface"]["hidden_buttons"] = hidden
    assert catalog.merge_hidden_buttons(main.settings, []) == hidden
    for label in ("New", "Yeni"):
        button = button_module["OptionalButton"](main, main, "channels", "new_action", label=label)
        assert not button.IsShown()
    assert list(catalog.SCREENS["channels"][1]).count("new_action") == 1
    assert catalog.merge_hidden_buttons(main.settings, []) == []
    button_module["OptionalButton"](main, main, "new_window_title", "more_details")
    assert catalog.SCREENS["new_window_title"] == ("new_window_title", {"more_details": "more_details"})
