"""Configurações, every non-checkbox control, driven through the real dialog:
set a value that is not the default, Apply, check what was saved, open the
dialog again on that settings dict and check the control shows it.

Checkboxes have their own round trip (tests/test_settings_checkboxes_roundtrip.py).
The keys every scenario here covers are read by
tests/test_settings_dialog_wiring.py, which fails when a control saves a key no
scenario drives — so a new control cannot land untested.

Importing this module constructs nothing; only the tests below build a dialog.

Needs a real wx.App — see tests/test_settings_dialog_apply_button.py's
docstring for why this dialog cannot be exercised against a stub.
"""

import os

import pytest

from core import connection_engine as engines
from core import save_location
from core.spell_checker import SPELL_CHECK_MODES
from core.utils import GROUP_MEDIA_TYPES, AUTO_DOWNLOAD_MEDIA_TYPES
from core.reaction_shortcuts import DEFAULT_QUICK_REACTIONS, assign_quick_reaction

# Row 1 set to 🐶 the way Enter + the picker does it, minus the modal picker.
_QUICK_REACTION_SLOTS = ["🐶", *DEFAULT_QUICK_REACTIONS[1:]]

# Creates a REAL top-level wx dialog - see the wxgui marker in pytest.ini.
pytestmark = pytest.mark.wxgui



def _write(path):
    with open(path, "wb") as f:
        f.write(b"RIFF")
    return str(path)


# Each scenario: the keys it saves with their expected values (a callable taking
# tmp_path when the value depends on it), how to set the controls, and how to
# tell the reopened dialog shows it. Every function receives (dialog, tmp_path).
def _type_the_bridge_port(dialog, text):
    """Settings > Advanced with the Neonize engine chosen on the Connection
    page (as `_on_engine_choice` leaves it), then back to the stored one."""
    before = vars(dialog).get("_engine_shown")
    dialog._engine_shown = engines.NEONIZE
    dialog._sync_fixed_port_field()
    dialog._fixed_port_check.SetValue(True)
    dialog._fixed_port_field.SetValue(text)
    dialog._engine_shown = before
    dialog._sync_fixed_port_field()


SCENARIOS = {
    # Settings > General, what a finished background update download does
    # (update_replace.py).
    "update_ready_action": dict(
        saves={("general", "update_ready_action"): "notify"},
        set=lambda d, t: d._update_ready_choice.SetSelection(1),
        shows=lambda d, t: d._update_ready_choice.GetSelection() == 1,
    ),
    # Settings > General, start with the window hidden in the tray (main_window/start_hidden.py).
    "start_hidden": dict(
        saves={("general", "start_hidden"): True},
        set=lambda d, t: d._start_hidden_check.SetValue(True),
        shows=lambda d, t: d._start_hidden_check.GetValue() is True,
    ),
    # Settings > General, what closing the window does (main_window/close_action.py).
    "close_action": dict(
        saves={("general", "close_action"): "ask"},
        set=lambda d, t: d._close_action_choice.SetSelection(2),
        shows=lambda d, t: d._close_action_choice.GetSelection() == 2,
    ),
    # Settings > General > Notifications (core/notification_burst.py).
    "notification_burst_limit": dict(
        saves={("general", "notification_burst_limit"): 7},
        set=lambda d, t: d._notification_burst_spin.SetValue(7),
        shows=lambda d, t: d._notification_burst_spin.GetValue() == 7,
    ),
    # Settings > Conversations (ui/dialogs/reading_position_options.py).
    "message_list_open_position": dict(
        saves={("user_interface", "message_list_open_position"): "last_focused"},
        set=lambda d, t: d._open_position_radio.SetSelection(1),
        shows=lambda d, t: d._open_position_radio.GetSelection() == 1,
    ),
    # Settings > Interface (ui/dialogs/font_scale_options.py).
    "font_scale_percent": dict(
        saves={("user_interface", "font_scale_percent"): 150},
        set=lambda d, t: d._font_scale_choice.SetSelection(3),
        shows=lambda d, t: d._font_scale_choice.GetSelection() == 3,
    ),
    # Settings > Interface (ui/dialogs/appearance_options.py).
    "appearance": dict(
        saves={("user_interface", "appearance"): "dark"},
        set=lambda d, t: d._appearance_choice.SetSelection(2),
        shows=lambda d, t: d._appearance_choice.GetSelection() == 2,
    ),
    # Settings > Accessibility > Spoken content (ui/dialogs/message_reading_options.py).
    "message_reading_profile": dict(
        saves={("user_interface", "message_reading_profile"): "content_first"},
        set=lambda d, t: d._reading_profile_radio.SetSelection(1),
        shows=lambda d, t: d._reading_profile_radio.GetSelection() == 1,
    ),
    "remove_bookmarks_after_use": dict(
        saves={("user_interface", "remove_bookmarks_after_use"): True},
        set=lambda d, t: d._remove_bookmarks_after_use_cb.SetValue(True),
        shows=lambda d, t: d._remove_bookmarks_after_use_cb.GetValue() is True,
    ),
    "remove_temp_bookmarks_after_use": dict(
        saves={("user_interface", "remove_temp_bookmarks_after_use"): True},
        set=lambda d, t: d._remove_temp_bookmarks_after_use_cb.SetValue(True),
        shows=lambda d, t: d._remove_temp_bookmarks_after_use_cb.GetValue() is True,
    ),
    "voice_recording_mode": dict(
        saves={("general", "voice_recording_mode"): "mono"},
        set=lambda d, t: d._voice_recording_mode_radio.SetSelection(1),
        shows=lambda d, t: d._voice_recording_mode_radio.GetSelection() == 1,
    ),
    "voice_recording_bitrate": dict(
        saves={("general", "voice_recording_bitrate"): 128},
        set=lambda d, t: d._voice_bitrate_choice.SetSelection(4),
        shows=lambda d, t: d._voice_bitrate_choice.GetSelection() == 4,
    ),
    "voice_recording_bitrate_stereo": dict(
        saves={("general", "voice_recording_bitrate_stereo"): 192},
        set=lambda d, t: d._voice_bitrate_stereo_choice.SetSelection(5),
        shows=lambda d, t: d._voice_bitrate_stereo_choice.GetSelection() == 5,
    ),
    # Settings > Advanced (ui/dialogs/advanced_tab.py).
    "advanced_wpp_all_updates": dict(
        saves={("general", "wpp_all_updates"): True},
        set=lambda d, t: d._wpp_all_updates_check.SetValue(True),
        shows=lambda d, t: d._wpp_all_updates_check.GetValue() is True,
    ),
    # The same box, as the Neonize bridge's port (install-wide): typed while the
    # engine shown is Neonize, kept aside when it is switched back.
    "advanced_neonize_port": dict(
        saves={("connection", "neonize_port"): 7300},
        set=lambda d, t: _type_the_bridge_port(d, "7300"),
        # Touching the box builds the page first (lazy pages), which loads the value.
        shows=lambda d, t: (d._fixed_port_check, d._neonize_port_value() == 7300)[1],
    ),
    "language": dict(
        saves={("general", "language"): "en-US"},
        set=lambda d, t: d._lang_combo.SetSelection(d._lang_codes.index("en-US")),
        shows=lambda d, t: d._lang_codes[d._lang_combo.GetSelection()] == "en-US",
    ),
    "pasted_audio_as": dict(
        saves={("general", "pasted_audio_as"): "document"},
        set=lambda d, t: d._pasted_audio_radio.SetSelection(1),
        shows=lambda d, t: d._pasted_audio_radio.GetSelection() == 1,
    ),
    "notification_content": dict(
        saves={("general", "notification_content"): "sound"},
        set=lambda d, t: d._notification_content_radio.SetSelection(2),
        shows=lambda d, t: d._notification_content_radio.GetSelection() == 2,
    ),
    "group_toast_order": dict(
        saves={("general", "group_toast_order"): "group"},
        set=lambda d, t: d._group_toast_order_radio.SetSelection(1),
        shows=lambda d, t: d._group_toast_order_radio.GetSelection() == 1,
    ),
    "spell_check_mode": dict(
        saves={("general", "spell_check_mode"): "off"},
        set=lambda d, t: d._spell_check_radio.SetSelection(SPELL_CHECK_MODES.index("off")),
        shows=lambda d, t: SPELL_CHECK_MODES[d._spell_check_radio.GetSelection()] == "off",
    ),
    "search_normalization": dict(
        saves={("general", "search_normalization"): "nfkd"},
        set=lambda d, t: d._search_norm_radio.SetSelection(2),
        shows=lambda d, t: d._search_norm_radio.GetSelection() == 2,
    ),
    "switch_behavior": dict(
        saves={("general", "switch_behavior"): "keep_open"},
        set=lambda d, t: d._switch_behavior_keep_open_rb.SetValue(True),
        shows=lambda d, t: d._switch_behavior_keep_open_rb.GetValue(),
    ),
    "global_hotkey": dict(
        saves={("general", "global_hotkey"): {"vk": 0x4B, "mod": 3}},
        set=lambda d, t: (setattr(d._hotkey_field, "_vk", 0x4B), setattr(d._hotkey_field, "_mod", 3)),
        shows=lambda d, t: (d._hotkey_field._vk, d._hotkey_field._mod) == (0x4B, 3),
    ),
    "messages_page_size": dict(
        saves={("user_interface", "messages_page_size"): 321},
        set=lambda d, t: d._messages_page_size_field.SetValue("321"),
        shows=lambda d, t: d._messages_page_size_field.GetValue() == "321",
    ),
    "page_jump_size": dict(
        saves={("user_interface", "page_jump_size"): 7, ("user_interface", "page_up_down_step"): 7},
        set=lambda d, t: d._page_jump_size_field.SetValue("7"),
        shows=lambda d, t: d._page_jump_size_field.GetValue() == "7",
    ),
    "focus_on_open": dict(
        saves={("user_interface", "focus_on_open"): "unread_or_last"},
        set=lambda d, t: d._focus_unread_or_last_rb.SetValue(True),
        shows=lambda d, t: d._focus_unread_or_last_rb.GetValue(),
    ),
    "voice_record_focus": dict(
        saves={("user_interface", "voice_record_focus"): "discard"},
        set=lambda d, t: d._voice_focus_discard_rb.SetValue(True),
        shows=lambda d, t: d._voice_focus_discard_rb.GetValue(),
    ),
    "message_list_mode": dict(
        saves={("user_interface", "message_list_mode"): "listbox"},
        set=lambda d, t: d._msg_list_mode_listbox_rb.SetValue(True),
        shows=lambda d, t: d._msg_list_mode_listbox_rb.GetValue(),
    ),
    "selected_announcement_position": dict(
        saves={("user_interface", "selected_announcement_position"): "start"},
        set=lambda d, t: d._selected_announce_start_rb.SetValue(True),
        shows=lambda d, t: d._selected_announce_start_rb.GetValue(),
    ),
    "unread_count_position": dict(
        saves={("user_interface", "unread_count_position"): "before"},
        set=lambda d, t: d._unread_position_before_rb.SetValue(True),
        shows=lambda d, t: d._unread_position_before_rb.GetValue(),
    ),
    # Settings > Interface > Messages (core/link_preview_reading.py): one drop-down,
    # two stored keys.
    "link_preview_style": dict(
        saves={("user_interface", "link_preview_position"): "after",
               ("user_interface", "link_preview_verbosity"): "brief"},
        set=lambda d, t: d._link_preview_style_choice.SetSelection(3),
        shows=lambda d, t: d._link_preview_style_choice.GetSelection() == 3,
    ),
    "voice_message_mode": dict(
        saves={("user_interface", "voice_message_mode"): "audio"},
        set=lambda d, t: d._voice_msg_mode_audio_rb.SetValue(True),
        shows=lambda d, t: d._voice_msg_mode_audio_rb.GetValue(),
    ),
    "self_reference": dict(
        saves={("user_interface", "self_reference_mode"): "custom",
               ("user_interface", "self_reference_custom_word"): "Tu"},
        set=lambda d, t: (d._self_ref_other_rb.SetValue(True), d._self_ref_custom_field.SetValue("Tu")),
        shows=lambda d, t: d._self_ref_other_rb.GetValue() and d._self_ref_custom_field.GetValue() == "Tu",
    ),
    "group_media_default_types": dict(
        saves={("user_interface", "group_media_default_types"): list(GROUP_MEDIA_TYPES[1:])},
        set=lambda d, t: d._group_media_types_list.CheckItem(0, False),
        shows=lambda d, t: d._selected_group_media_types() == list(GROUP_MEDIA_TYPES[1:]),
    ),
    "quick_reaction_slots": dict(
        saves={("reactions", "quick_reaction_slots"): _QUICK_REACTION_SLOTS},
        set=lambda d, t: d._set_quick_reaction_slots(
            assign_quick_reaction(d._quick_reaction_slots, 0, "🐶")
        ),
        shows=lambda d, t: (
            d._quick_reaction_slots == _QUICK_REACTION_SLOTS
            and d._quick_reaction_slots_list.GetItemText(0)
            == d._quick_reaction_slot_text(0, "🐶")
            and d._quick_reaction_slots_list.GetItemCount() == 12
        ),
    ),
    "connection_fields": dict(
        saves={("connection", "wpp_server"): "http://10.0.0.5",
               ("connection", "wpp_ws_server"): "ws://10.0.0.5",
               ("connection", "wpp_port"): 6400,
               ("connection", "wpp_api_key"): "chave-de-teste"},
        set=lambda d, t: (d._server_field.SetValue("http://10.0.0.5"),
                          d._ws_server_field.SetValue("ws://10.0.0.5"),
                          d._port_field.SetValue("6400"),
                          d._api_key_field.SetValue("chave-de-teste")),
        shows=lambda d, t: (d._server_field.GetValue(), d._ws_server_field.GetValue(),
                            d._port_field.GetValue(), d._api_key_field.GetValue())
        == ("http://10.0.0.5", "ws://10.0.0.5", "6400", "chave-de-teste"),
    ),
    "connection_engine": dict(
        saves={("connection", "wpp_engine"): "custom"},
        set=lambda d, t: (d._engine_choice.SetSelection(engines.index_of(engines.CUSTOM)),
                          d._custom_api_check.SetValue(True)),
        shows=lambda d, t: d._engine_choice.GetSelection() == engines.index_of(engines.CUSTOM),
    ),
    "storage_limits": dict(
        saves={("storage", "media_max_days"): 12, ("storage", "media_max_mb"): 34},
        set=lambda d, t: (d._media_max_days_field.SetValue("12"), d._media_max_mb_field.SetValue("34")),
        shows=lambda d, t: (d._media_max_days_field.GetValue(), d._media_max_mb_field.GetValue()) == ("12", "34"),
    ),
    "auto_download_media_types": dict(
        saves={("storage", "auto_download_media_types"): list(AUTO_DOWNLOAD_MEDIA_TYPES[1:])},
        set=lambda d, t: d._auto_download_types_list.CheckItem(0, False),
        shows=lambda d, t: d._selected_auto_download_types() == list(AUTO_DOWNLOAD_MEDIA_TYPES[1:]),
    ),
    "save_folder_downloads": dict(
        saves={("files", "save_dialog_folder_mode"): save_location.MODE_DOWNLOADS},
        set=lambda d, t: d._save_folder_radio.SetSelection(save_location.mode_index(save_location.MODE_DOWNLOADS)),
        shows=lambda d, t: d._save_folder_radio.GetSelection() == save_location.mode_index(save_location.MODE_DOWNLOADS),
    ),
    "save_folder_custom": dict(
        saves={("files", "save_dialog_folder_mode"): save_location.MODE_CUSTOM,
               ("files", "save_dialog_custom_folder"): lambda t: str(t)},
        set=lambda d, t: (d._save_folder_radio.SetSelection(save_location.mode_index(save_location.MODE_CUSTOM)),
                          d._save_folder_custom_field.SetValue(str(t))),
        shows=lambda d, t: d._save_folder_custom_field.GetValue() == str(t),
    ),
    "audio_default_speed": dict(
        saves={("audio_playback", "audio_default_speed"): 2.0},
        set=lambda d, t: d._audio_speed_combo.SetSelection(d._AUDIO_SPEED_STEPS.index(2.0)),
        shows=lambda d, t: d._audio_speed_combo.GetSelection() == d._AUDIO_SPEED_STEPS.index(2.0),
    ),
    "alert_tones": dict(
        saves={("alert_tones", "private"): "custom",
               ("alert_tones", "private_custom_path"): lambda t: os.path.join(str(t), "private.wav"),
               ("alert_tones", "group"): "custom",
               ("alert_tones", "group_custom_path"): lambda t: os.path.join(str(t), "group.wav")},
        set=lambda d, t: (d._set_alert_combo(d._alert_private_combo, "custom"),
                          d._alert_private_custom_field.SetValue(_write(t / "private.wav")),
                          d._set_alert_combo(d._alert_group_combo, "custom"),
                          d._alert_group_custom_field.SetValue(_write(t / "group.wav"))),
        shows=lambda d, t: d._selected_alert_key(d._alert_private_combo) == "custom"
        and d._selected_alert_key(d._alert_group_combo) == "custom"
        and d._alert_private_custom_field.GetValue().endswith("private.wav")
        and d._alert_group_custom_field.GetValue().endswith("group.wav"),
    ),
    "foreground_sounds": dict(
        saves={("foreground_sounds", "active"): "notification",
               ("foreground_sounds", "other"): "notification"},
        set=lambda d, t: [c.SetSelection(1) for c in d._foreground_sound_choice._combos.values()],
        shows=lambda d, t: all(c.GetSelection() == 1
                               for c in d._foreground_sound_choice._combos.values()),
    ),
    "profile_backup_intervals": dict(
        saves={("profile_backup", "close_snapshot_min_hours"): 6,
               ("profile_backup", "live_snapshot_interval_hours"): 3},
        set=lambda d, t: (d._close_snapshot_hours_field.SetValue("6"),
                          d._live_snapshot_check.SetValue(True),
                          d._update_live_snapshot_fields(),
                          d._live_snapshot_hours_field.SetValue("3")),
        shows=lambda d, t: (d._close_snapshot_hours_field.GetValue(),
                            d._live_snapshot_hours_field.GetValue()) == ("6", "3")
        and d._live_snapshot_hours_field.IsShown(),
    ),
}

#: Every (section, key) some scenario saves — read by the static wiring test.
ROUNDTRIP_KEYS = frozenset(pair for scenario in SCENARIOS.values() for pair in scenario["saves"])

#: Scenarios left out of the combined tests because another scenario sets the
#: same control: key is the one left out, value the one that stays in.
_EXCLUSIVE_WITH = {"save_folder_downloads": "save_folder_custom"}


def _expected(scenario, tmp_path):
    return {pair: (value(tmp_path) if callable(value) else value) for pair, value in scenario["saves"].items()}


def _stored(settings, pair):
    section, key = pair
    return settings.get(section, {}).get(key)


def _make_frame(settings):
    from core.i18n import I18n
    from core.sound_system import DEFAULT_PACK_ID
    from tests.conftest import hidden_frame
    from tests.settings_dialog_frame import give_global_settings

    class _FakeSoundSystem:
        def get_output_devices(self):
            return []

        def get_input_devices(self):
            return []

        def apply_output_device(self, name):
            return True

        def apply_effects_device(self, name):
            return True

    frame = hidden_frame()
    frame.settings = settings
    frame.app_name = "WinZapp"
    frame.i18n = I18n(frame)
    frame.i18n.get_language()
    frame.wpp_port = settings.get("connection", {}).get("wpp_port", 6300)
    frame.wpp_custom_api = False
    frame._sound_packs = {DEFAULT_PACK_ID: {"name": "Default", "path": ""}}
    frame._default_sound_pack = {"name": "Default", "path": ""}

    def set_global_hotkey(vk, mod):
        # Same persistence as MainWindow.set_global_hotkey(), minus registering it.
        general = frame.settings.setdefault("general", {})
        if vk:
            general["global_hotkey"] = {"vk": vk, "mod": mod}
        else:
            general.pop("global_hotkey", None)

    frame.set_global_hotkey = set_global_hotkey
    frame.save_settings = lambda: None
    give_global_settings(frame)
    frame.load_sounds = lambda: None
    frame._on_auto_download_settings_changed = lambda old, new: None
    frame.apply_language_changes = lambda: None
    frame.sound_system = _FakeSoundSystem()
    frame.refresh_sound_packs = lambda: None
    frame.get_active_sound_pack = lambda: frame._default_sound_pack
    frame.tray_icon = None
    frame._init_tray = lambda: None
    # Changing self-reference or the voice-message mode makes _apply_values()
    # rebuild the chat list through the main window.
    frame.add_chats_to_ui = lambda: None
    return frame


@pytest.fixture
def make_dialog(wx_app):
    from ui.dialogs.settings_dialog import SettingsDialog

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


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_apply_saves_it_and_reopening_shows_it(make_dialog, tmp_path, name):
    scenario = SCENARIOS[name]
    expected = _expected(scenario, tmp_path)
    first = make_dialog({})
    scenario["set"](first, tmp_path)

    assert first._apply_values() is True

    settings = first.main_window.settings
    wrong = {f"{s}.{k}": _stored(settings, (s, k)) for (s, k), v in expected.items() if _stored(settings, (s, k)) != v}
    assert wrong == {}

    second = make_dialog(settings)
    assert scenario["shows"](second, tmp_path), f"{name}: reopened dialog does not show the saved value"


def _combined(tmp_path):
    names = [n for n in sorted(SCENARIOS) if n not in _EXCLUSIVE_WITH]
    return names, {pair: v for n in names for pair, v in _expected(SCENARIOS[n], tmp_path).items()}


def test_every_scenario_applied_together(make_dialog, tmp_path):
    """One Apply with every control changed: a later write in _apply_values()
    overwriting an earlier key only shows up when they are changed together."""
    names, expected = _combined(tmp_path)
    dialog = make_dialog({})
    for name in names:
        SCENARIOS[name]["set"](dialog, tmp_path)

    assert dialog._apply_values() is True

    settings = dialog.main_window.settings
    wrong = {f"{s}.{k}": _stored(settings, (s, k)) for (s, k), v in expected.items() if _stored(settings, (s, k)) != v}
    assert wrong == {}


def _live_backup_options(dialog):
    return (dialog._live_snapshot_hours_label, dialog._live_snapshot_hours_field,
            dialog._live_snapshot_confirm_check)


def test_the_live_backup_options_follow_their_checkbox(make_dialog):
    """The interval and the confirmation appear only while "back up with
    WinZapp open" is ticked — both when the user ticks it and when the dialog
    opens on a saved "on"."""
    import wx

    dialog = make_dialog({})
    assert not any(c.IsShown() for c in _live_backup_options(dialog))

    check = dialog._live_snapshot_check
    check.SetValue(True)
    event = wx.CommandEvent(wx.wxEVT_CHECKBOX, check.GetId())
    event.SetEventObject(check)
    event.SetInt(1)
    check.GetEventHandler().ProcessEvent(event)
    assert all(c.IsShown() for c in _live_backup_options(dialog))

    check.SetValue(False)
    event.SetInt(0)
    check.GetEventHandler().ProcessEvent(event)
    assert not any(c.IsShown() for c in _live_backup_options(dialog))

    reopened = make_dialog({"profile_backup": {"live_snapshot_enabled": True}})
    assert all(c.IsShown() for c in _live_backup_options(reopened))


def _every_other_backup_option(dialog):
    return (dialog._close_snapshot_hours_label, dialog._close_snapshot_hours_field,
            dialog._live_snapshot_check) + _live_backup_options(dialog)


def _tick(check, value):
    import wx

    check.SetValue(value)
    event = wx.CommandEvent(wx.wxEVT_CHECKBOX, check.GetId())
    event.SetEventObject(check)
    event.SetInt(int(value))
    check.GetEventHandler().ProcessEvent(event)


def test_keeping_no_copies_hides_the_rest_of_the_tab(make_dialog):
    """Nothing else on the tab means anything while "keep no profile backups"
    is ticked — hidden, so Tab and the screen reader skip it. Unticked, the
    tab is back as it was, live options included."""
    dialog = make_dialog({"profile_backup": {"live_snapshot_enabled": True}})
    assert dialog._no_profile_snapshots_check.GetValue() is False
    assert all(c.IsShown() for c in _every_other_backup_option(dialog))

    _tick(dialog._no_profile_snapshots_check, True)
    assert dialog._no_profile_snapshots_check.IsShown()
    assert not any(c.IsShown() for c in _every_other_backup_option(dialog))

    _tick(dialog._no_profile_snapshots_check, False)
    assert all(c.IsShown() for c in _every_other_backup_option(dialog))

    reopened = make_dialog({"profile_backup": {"snapshots_disabled": True,
                                               "live_snapshot_enabled": True}})
    assert reopened._no_profile_snapshots_check.GetValue() is True
    assert not any(c.IsShown() for c in _every_other_backup_option(reopened))


def test_turning_copies_off_offers_to_delete_the_ones_on_disk(make_dialog, monkeypatch):
    """Apply with the box just ticked asks once, No by default; Yes deletes.
    A dialog opened with it already ticked does not ask again."""
    import wx
    import ui.dialogs.settings_dialog as settings_dialog_module

    asked = []
    monkeypatch.setattr(settings_dialog_module.wx, "MessageBox",
                        lambda message, title, style, *a, **kw:
                        asked.append(style) or wx.YES)
    dialog = make_dialog({})
    deleted = []
    dialog.main_window.profile_snapshots_size = lambda: 1024 ** 3
    dialog.main_window.delete_profile_snapshots = lambda: deleted.append(True)

    _tick(dialog._no_profile_snapshots_check, True)
    assert dialog._apply_values() is not False
    assert dialog._apply_values() is not False

    assert len(asked) == 1 and asked[0] & wx.NO_DEFAULT
    assert deleted == [True]
    assert dialog.main_window.settings["profile_backup"]["snapshots_disabled"] is True

    again = make_dialog({"profile_backup": {"snapshots_disabled": True}})
    again.main_window.profile_snapshots_size = lambda: 1024 ** 3
    again.main_window.delete_profile_snapshots = lambda: deleted.append(True)
    assert again._apply_values() is not False
    assert len(asked) == 1


def _quick_reaction_rows(dialog):
    return (dialog._quick_reaction_slots_label, dialog._quick_reaction_slots_list,
            dialog._reset_quick_reactions_btn)


def test_the_quick_reaction_rows_follow_their_checkbox(make_dialog):
    """The twelve rows and the restore button appear only while fixed quick
    reactions are ticked, same as the live backup options above."""
    import wx

    dialog = make_dialog({})
    assert not any(c.IsShown() for c in _quick_reaction_rows(dialog))

    check = dialog._fixed_quick_reactions_cb
    check.SetValue(True)
    event = wx.CommandEvent(wx.wxEVT_CHECKBOX, check.GetId())
    event.SetEventObject(check)
    event.SetInt(1)
    check.GetEventHandler().ProcessEvent(event)
    assert all(c.IsShown() for c in _quick_reaction_rows(dialog))

    check.SetValue(False)
    event.SetInt(0)
    check.GetEventHandler().ProcessEvent(event)
    assert not any(c.IsShown() for c in _quick_reaction_rows(dialog))

    reopened = make_dialog({"reactions": {"fixed_quick_reactions": True}})
    assert all(c.IsShown() for c in _quick_reaction_rows(reopened))


def test_the_quick_reaction_list_is_named_by_its_instruction(make_dialog):
    """NVDA names the list after the label right before it, which is where
    "press Enter to choose the emoji" lives; the list opens on row 1."""
    dialog = make_dialog({"reactions": {"fixed_quick_reactions": True}})
    i18n = dialog.main_window.i18n
    assert dialog._quick_reaction_slots_label.GetLabel() == i18n.t("reactions_slots_label")
    children = list(dialog._reactions_page.GetChildren())
    label_at = children.index(dialog._quick_reaction_slots_label)
    assert children[label_at + 1] is dialog._quick_reaction_slots_list
    assert dialog._quick_reaction_slots_list.GetFirstSelected() == 0


def test_apply_hands_the_virtual_buffer_its_keys_after_saving(make_dialog):
    """The buffer's keys follow its check box: OK registers them (or lets them
    go) right away, reading the value it has just stored."""
    dialog = make_dialog({})
    seen = []
    frame = dialog.main_window
    frame._sync_virtual_buffer_hotkeys = lambda: seen.append(
        frame.settings["accessibility"]["virtual_buffer_enabled"])
    dialog._virtual_buffer_check.SetValue(True)

    assert dialog._apply_values() is True

    assert seen == [True]


@pytest.fixture
def error_boxes(monkeypatch):
    """wx.MessageBox is modal; record what it would say instead."""
    import ui.dialogs.settings_dialog as settings_dialog_module

    shown = []
    monkeypatch.setattr(settings_dialog_module.wx, "MessageBox",
                        lambda message, *a, **kw: shown.append(message) or 0)
    return shown


_STORED = {"profile_backup": {"close_snapshot_min_hours": 5, "live_snapshot_interval_hours": 7}}


@pytest.mark.parametrize("field, message_key, live_on", [
    ("_close_snapshot_hours_field", "invalid_profile_backup_close_hours", False),
    ("_close_snapshot_hours_field", "invalid_profile_backup_close_hours", True),
    ("_live_snapshot_hours_field", "invalid_profile_backup_live_hours", True),
    ("_live_snapshot_hours_field", "invalid_profile_backup_live_hours", False),
])
@pytest.mark.parametrize("bad", ["abc", "", "1.5", "-1"])
def test_an_invalid_hour_value_refuses_to_save(make_dialog, error_boxes, field, message_key,
                                               live_on, bad, monkeypatch):
    """OK and Apply both go through _apply_values(): an hour field that is not
    a whole number is an error, whether or not the live option is ticked, and
    nothing is written."""
    import copy

    dialog = make_dialog(copy.deepcopy(_STORED))
    monkeypatch.setattr(dialog._backup_dialog, "open", lambda control=None: None)
    dialog._live_snapshot_check.SetValue(live_on)
    dialog._update_live_snapshot_fields()
    getattr(dialog, field).SetValue(bad)

    assert dialog._apply_values() is False
    assert error_boxes == [dialog.main_window.i18n.t(message_key)]
    assert dialog.main_window.settings["profile_backup"] == _STORED["profile_backup"]
    # The backup options live in a window opened from the Storage page: the
    # error selects that page and asks for the window with the field focused.
    assert dialog._notebook.GetSelection() == dialog._notebook.FindPage(dialog._storage_page)
    # A hidden field cannot be corrected: the error brings it back into view.
    assert getattr(dialog, field).IsShown()


def test_a_revealed_field_hides_again_once_applied(make_dialog, error_boxes):
    """Option off, invalid value in its hidden field: the error reveals it,
    and fixing it then applying must not leave it visible under an unticked
    checkbox."""
    dialog = make_dialog({})
    dialog._live_snapshot_hours_field.SetValue("abc")
    assert dialog._apply_values() is False
    assert dialog._live_snapshot_hours_field.IsShown()

    dialog._live_snapshot_hours_field.SetValue("12")
    dialog._on_apply(None)

    assert dialog.main_window.settings["profile_backup"]["live_snapshot_interval_hours"] == 12
    assert not any(c.IsShown() for c in _live_backup_options(dialog))


@pytest.mark.parametrize("stored, close_shown, live_shown", [
    ({"close_snapshot_min_hours": -3, "live_snapshot_interval_hours": 0}, "24", "24"),
    ({"close_snapshot_min_hours": None, "live_snapshot_interval_hours": "abc"}, "24", "24"),
    ({"close_snapshot_min_hours": "6", "live_snapshot_interval_hours": 1.5}, "6", "1"),
])
def test_a_hand_edited_stored_value_never_blocks_saving(make_dialog, error_boxes, stored,
                                                        close_shown, live_shown):
    """The fields open on what WinZapp actually applies, so OK works for a user
    who came to change something else."""
    dialog = make_dialog({"profile_backup": dict(stored)})
    assert dialog._close_snapshot_hours_field.GetValue() == close_shown
    assert dialog._live_snapshot_hours_field.GetValue() == live_shown
    assert dialog._apply_values() is True
    assert error_boxes == []


def test_zero_is_refused_for_the_live_interval_only(make_dialog, error_boxes):
    dialog = make_dialog({})
    dialog._close_snapshot_hours_field.SetValue("0")
    assert dialog._apply_values() is True
    assert dialog.main_window.settings["profile_backup"]["close_snapshot_min_hours"] == 0

    dialog._live_snapshot_hours_field.SetValue("0")
    assert dialog._apply_values() is False
    assert error_boxes == [dialog.main_window.i18n.t("invalid_profile_backup_live_hours")]


def test_ok_refuses_to_close_on_an_invalid_hour_value(make_dialog, error_boxes, monkeypatch):
    """The OK button, not just Apply: the dialog stays open and nothing is saved."""
    dialog = make_dialog({})
    ended = []
    monkeypatch.setattr(dialog, "EndModal", lambda code: ended.append(code))
    dialog._close_snapshot_hours_field.SetValue("abc")

    dialog._on_ok(None)

    assert ended == []
    assert error_boxes == [dialog.main_window.i18n.t("invalid_profile_backup_close_hours")]

    # Positive control: with the value fixed, the same OK closes the dialog.
    import wx

    dialog._close_snapshot_hours_field.SetValue("6")
    dialog._on_ok(None)
    assert ended == [wx.ID_OK]


def test_ok_without_changes_resets_nothing(make_dialog, tmp_path):
    """Open on a settings dict holding every non-default value, Apply without
    touching anything: every value must survive. Expected values are computed
    before the dialog opens, since the dialog writes into that very dict."""
    names, expected = _combined(tmp_path)
    seeded = make_dialog({})
    for name in names:
        SCENARIOS[name]["set"](seeded, tmp_path)
    assert seeded._apply_values() is True

    reopened = make_dialog(seeded.main_window.settings)
    assert reopened._apply_values() is True

    settings = reopened.main_window.settings
    wrong = {f"{s}.{k}": _stored(settings, (s, k)) for (s, k), v in expected.items() if _stored(settings, (s, k)) != v}
    assert wrong == {}


def test_the_virtual_buffer_toasts_box_round_trips(make_dialog):
    """Off by default: with the buffer on, its own speech stands in for the
    Windows notification."""
    dialog = make_dialog({})
    assert dialog._virtual_buffer_toasts_check.GetValue() is False
    dialog._virtual_buffer_toasts_check.SetValue(True)

    assert dialog._apply_values() is True

    assert dialog.main_window.settings["accessibility"]["virtual_buffer_show_toasts"] is True
