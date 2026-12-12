import types

from core.foreground_sound import (
    CHOICE_NOTIFICATION,
    SCOPE_ACTIVE,
    SCOPE_OTHER,
    foreground_sound_choice,
    foreground_sound_label_key,
    play_foreground_message_sound,
)
from core.sound_system import SOUND_EVENTS, sound_event_label_key
from ui.dialogs import foreground_sound_choice as fsc_module
from ui.dialogs.foreground_sound_choice import ForegroundSoundChoice
from ui.dialogs.settings_dialog import SettingsDialog


class _Sound:
    def __init__(self):
        self.plays = 0

    def play(self):
        self.plays += 1


class _Window:
    def __init__(self, settings):
        self.settings = settings
        self.message_current_sound = _Sound()
        self.message_foreground_sound = _Sound()
        self.background_calls = []

    def play_background_notification_sound(self, remote_jid, respect_quiet_hours=True):
        self.background_calls.append((remote_jid, respect_quiet_hours))


def test_choice_defaults_to_dedicated_for_missing_or_invalid_values():
    assert foreground_sound_choice({}, SCOPE_ACTIVE) == "dedicated"
    assert foreground_sound_choice({"foreground_sounds": "x"}, SCOPE_OTHER) == "dedicated"
    assert foreground_sound_choice({"foreground_sounds": {"active": "bogus"}}, SCOPE_ACTIVE) == "dedicated"


def test_dedicated_plays_the_matching_foreground_sound():
    window = _Window({})
    play_foreground_message_sound(window, SCOPE_ACTIVE, "a@s.whatsapp.net")
    play_foreground_message_sound(window, SCOPE_OTHER, "b@s.whatsapp.net")
    assert (window.message_current_sound.plays, window.message_foreground_sound.plays) == (1, 1)
    assert window.background_calls == []


def test_notification_choice_uses_background_sound_ignoring_quiet_hours():
    window = _Window({"foreground_sounds": {"active": "notification", "other": "dedicated"}})
    play_foreground_message_sound(window, SCOPE_ACTIVE, "a@s.whatsapp.net")
    play_foreground_message_sound(window, SCOPE_OTHER, "b@s.whatsapp.net")
    assert window.background_calls == [("a@s.whatsapp.net", False)]
    assert window.message_current_sound.plays == 0
    assert window.message_foreground_sound.plays == 1


class _I18n:
    def t(self, key: str) -> str:
        return f"<{key}>"


class _FakeLabel:
    def __init__(self, parent, label=""):
        self.label = label

    def SetLabel(self, label):
        self.label = label


class _FakeCombo:
    def __init__(self, parent, style=0, choices=()):
        self.choices = list(choices)
        self.selection = 0

    def GetSelection(self):
        return self.selection

    def SetSelection(self, index):
        self.selection = index

    def Set(self, choices):
        self.choices = list(choices)


class _FakeSizer:
    def Add(self, *args, **kwargs):
        pass


class _FakeSoundList:
    def __init__(self, count):
        self.count = count
        self.updates = {}
        self.freeze_count = 0
        self.thaw_count = 0

    def GetCount(self):
        return self.count

    def Freeze(self):
        self.freeze_count += 1

    def Thaw(self):
        self.thaw_count += 1

    def SetString(self, idx, value):
        self.updates[idx] = value


class _SettingsStub:
    _sound_event_label = SettingsDialog._sound_event_label
    _sync_virtual_buffer_sound_labels = SettingsDialog._sync_virtual_buffer_sound_labels
    _on_virtual_buffer_toggle = SettingsDialog._on_virtual_buffer_toggle

    def __init__(self, *, vb_saved=False, vb_checked=False, built_units=()):
        self.main_window = types.SimpleNamespace(
            i18n=_I18n(),
            settings={"accessibility": {"virtual_buffer_enabled": vb_saved}},
        )
        self._built_units = set(built_units)
        self._virtual_buffer_check = types.SimpleNamespace(GetValue=lambda: vb_checked)
        self._vb_checked = vb_checked
        self._current_pack_id = "default"
        self._pack_event_settings = {
            "default": {
                "message_background": {"enabled": False, "path": ""},
                "message_foreground": {"enabled": True, "path": ""},
            }
        }
        self._foreground_sound_choice = types.SimpleNamespace(calls=[])
        self._foreground_sound_choice.set_virtual_buffer = (
            lambda on: self._foreground_sound_choice.calls.append(on)
        )
        self._sound_events_list = _FakeSoundList(len(SOUND_EVENTS))
        self.layouts = 0
        self._sound_events_page = types.SimpleNamespace(
            Layout=lambda: setattr(self, "layouts", self.layouts + 1)
        )
        self.notif_syncs = 0

    def _sync_notification_content_enabled(self):
        self.notif_syncs += 1


def test_label_key_helpers_switch_only_affected_entries():
    assert foreground_sound_label_key(SCOPE_ACTIVE, False) == "foreground_sound_active_label"
    assert foreground_sound_label_key(SCOPE_ACTIVE, True) == "foreground_sound_active_label_virtual_buffer"
    assert foreground_sound_label_key(SCOPE_OTHER, False) == "foreground_sound_other_label"
    assert foreground_sound_label_key(SCOPE_OTHER, True) == "foreground_sound_other_label_virtual_buffer"

    assert sound_event_label_key("message_foreground", False) == "sound_event_message_foreground"
    assert sound_event_label_key("message_foreground", True) == "sound_event_message_foreground_virtual_buffer"
    assert sound_event_label_key("message_background", False) == "sound_event_message_background"
    assert sound_event_label_key("message_background", True) == "sound_event_message_background_virtual_buffer"

    for untouched in (
        "message_current",
        "message_edited_foreground",
        "message_edited_background",
        "message_sent",
    ):
        assert sound_event_label_key(untouched, False) == f"sound_event_{untouched}"
        assert sound_event_label_key(untouched, True) == f"sound_event_{untouched}"


def test_foreground_sound_choice_updates_labels_and_preserves_selection(monkeypatch):
    monkeypatch.setattr(fsc_module.wx, "StaticText", _FakeLabel)
    monkeypatch.setattr(fsc_module, "TypeAheadComboBox", _FakeCombo)

    dialog = types.SimpleNamespace(main_window=types.SimpleNamespace(i18n=_I18n()))
    choice = ForegroundSoundChoice(dialog, None, _FakeSizer(), virtual_buffer=False)
    assert choice._labels[SCOPE_ACTIVE].label == "<foreground_sound_active_label>"
    assert choice._labels[SCOPE_OTHER].label == "<foreground_sound_other_label>"

    choice.select(SCOPE_OTHER, CHOICE_NOTIFICATION)
    choice.set_virtual_buffer(True)
    assert choice._labels[SCOPE_ACTIVE].label == "<foreground_sound_active_label_virtual_buffer>"
    assert choice._labels[SCOPE_OTHER].label == "<foreground_sound_other_label_virtual_buffer>"
    assert choice.choice(SCOPE_OTHER) == CHOICE_NOTIFICATION

    choice.relabel(virtual_buffer=False)
    assert choice._labels[SCOPE_ACTIVE].label == "<foreground_sound_active_label>"
    assert choice._labels[SCOPE_OTHER].label == "<foreground_sound_other_label>"
    assert choice.choice(SCOPE_OTHER) == CHOICE_NOTIFICATION


def test_sound_event_label_reads_saved_or_live_virtual_buffer_state():
    # Accessibility page not built yet: falls back to saved settings.
    stub = _SettingsStub(vb_saved=True, vb_checked=False, built_units={"sounds"})
    assert stub._sound_event_label("message_foreground", True) == (
        "<sound_event_message_foreground_virtual_buffer>, <sound_event_state_enabled>"
    )

    # Accessibility page built: live checkbox value overrides saved settings.
    stub._built_units.add("accessibility")
    assert stub._sound_event_label("message_foreground", True) == (
        "<sound_event_message_foreground>, <sound_event_state_enabled>"
    )
    assert stub._sound_event_label("message_current", True) == (
        "<sound_event_message_current>, <sound_event_state_enabled>"
    )


def test_toggling_virtual_buffer_updates_only_sound_labels_when_sounds_built():
    stub = _SettingsStub(vb_saved=False, vb_checked=True, built_units={"accessibility", "sounds", "notifications"})
    skipped = []
    event = types.SimpleNamespace(Skip=lambda: skipped.append(True))

    stub._on_virtual_buffer_toggle(event)

    assert skipped == [True]
    assert stub.notif_syncs == 1
    assert stub._foreground_sound_choice.calls == [True]
    assert stub._sound_events_list.freeze_count == 1
    assert stub._sound_events_list.thaw_count == 1
    assert stub.layouts == 1

    keys = [key for key, _ in SOUND_EVENTS]
    fg_idx = keys.index("message_foreground")
    bg_idx = keys.index("message_background")
    assert stub._sound_events_list.updates == {
        fg_idx: "<sound_event_message_foreground_virtual_buffer>, <sound_event_state_enabled>",
        bg_idx: "<sound_event_message_background_virtual_buffer>, <sound_event_state_disabled>",
    }


def test_toggling_virtual_buffer_skips_unbuilt_sounds_page():
    stub = _SettingsStub(vb_saved=False, vb_checked=True, built_units={"accessibility"})
    skipped = []
    stub._on_virtual_buffer_toggle(types.SimpleNamespace(Skip=lambda: skipped.append(True)))

    assert skipped == [True]
    assert stub.notif_syncs == 0
    assert stub._foreground_sound_choice.calls == []
    assert stub._sound_events_list.updates == {}
    assert stub.layouts == 0
