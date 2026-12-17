"""Settings > Audio > Audio playback: leaving the speed button and the duration
bar out of the controls after the message list while media plays.

`_show_audio_controls()` runs unbound on a stub; no window opens.
"""

from types import MethodType, SimpleNamespace

from core import playback_controls
from core.utils import DEFAULT_SETTINGS
from ui.conversation_panel.audio_playback import AudioPlaybackMixin


def test_both_shown_by_default():
    assert DEFAULT_SETTINGS["audio_playback"]["hide_speed_button"] is False
    assert DEFAULT_SETTINGS["audio_playback"]["hide_progress_bar"] is False
    assert playback_controls.shown(DEFAULT_SETTINGS) == (True, True)
    assert playback_controls.shown({}) == (True, True)
    assert playback_controls.shown(None) == (True, True)


def test_only_an_explicit_true_hides():
    assert playback_controls.shown({"audio_playback": {"hide_speed_button": True}}) == (False, True)
    assert playback_controls.shown({"audio_playback": {"hide_progress_bar": True}}) == (True, False)
    assert playback_controls.shown({"audio_playback": {"hide_progress_bar": "yes"}}) == (True, True)


class _Control:
    def __init__(self, name=""):
        self.name = name
        self.shown = None
        self.label = None
        self.tab_calls = []

    def MoveBeforeInTabOrder(self, other):
        self.tab_calls.append(("before", other.name))

    def MoveAfterInTabOrder(self, other):
        self.tab_calls.append(("after", other.name))

    def Show(self, show=True):
        self.shown = show

    def Hide(self):
        self.shown = False

    def IsShown(self):
        return bool(self.shown)

    def SetLabel(self, label):
        self.label = label

    def SetValue(self, _value):
        pass

    def Refresh(self):
        pass


def _panel(settings):
    panel = SimpleNamespace(
        main_window=SimpleNamespace(settings=settings),
        audio_speed_btn=_Control("speed"), audio_progress_label=_Control(),
        audio_slider=_Control("slider"),
        _media_action_slot=_Control("media_slot"),
        _contact_save_btn=_Control("contact_save"),
        conversation_panel=SimpleNamespace(Layout=lambda: None),
        _notify_audio_progress_changed=lambda: None,
    )
    panel._order_audio_controls_in_tab = MethodType(
        AudioPlaybackMixin._order_audio_controls_in_tab, panel)
    return panel


def test_playback_shows_what_settings_allow():
    panel = _panel({"audio_playback": {"hide_speed_button": True, "hide_progress_bar": True}})
    AudioPlaybackMixin._show_audio_controls(panel)
    assert (panel.audio_speed_btn.shown, panel.audio_progress_label.shown,
            panel.audio_slider.shown) == (False, False, False)
    panel = _panel({})
    AudioPlaybackMixin._show_audio_controls(panel)
    assert (panel.audio_speed_btn.shown, panel.audio_progress_label.shown,
            panel.audio_slider.shown) == (True, True, True)


class _Stream:
    def play(self):
        pass

    def pause(self):
        pass

    def get_position(self):
        return 10

    def get_length(self):
        return 100


def _loaded_panel(focused_id, playing):
    """A panel with a sticker's sound (or a voice note) loaded and its
    controls currently hidden -- the state a hide between pause and resume
    leaves behind."""
    panel = _panel({})
    panel.main_window.i18n = SimpleNamespace(t=lambda _key: ",")
    panel._current_audio_id = "s1"
    panel._audio_stream = _Stream()
    panel._audio_tempo_ctrl = None
    panel._is_audio_playing = playing
    panel._audio_timer = SimpleNamespace(Start=lambda _ms: None, Stop=lambda: None)
    panel._audio_speed_steps = [1.0, 1.5, 2.0]
    panel._audio_speed_index = 0
    panel._release_chain_held_repaints = lambda: None
    panel._focused_msg_id = lambda: focused_id
    panel._audio_controls_anchor_id = None
    panel._current_video_msg_id = None
    panel._sorted_messages = [{"key": {"id": "s1"}}, {"key": {"id": "other"}}]
    panel._is_separator = lambda _m: False
    panel.hidden = []
    panel._hide_audio_controls = lambda: panel.hidden.append(True)
    for name in ("_show_audio_controls", "_show_audio_controls_if_focused",
                 "_update_audio_controls_for_row", "_format_speed",
                 "_order_audio_controls_in_tab"):
        setattr(panel, name, MethodType(getattr(AudioPlaybackMixin, name), panel))
    return panel


def test_resuming_the_focused_row_shows_the_speed_button_again():
    # Enter on a sticker with sound pauses/resumes through the same-id
    # toggle, which never re-showed the controls: a hide in between left
    # the resumed sound playing with no 1x/1,5x/2x button beside it.
    panel = _loaded_panel("s1", playing=False)
    AudioPlaybackMixin._toggle_playback(panel, "s1", 9, {}, "s1.msv", ".ogg")
    assert panel._is_audio_playing is True
    assert panel.audio_speed_btn.shown is True
    assert panel.audio_speed_btn.label == "1,0\u00d7"
    assert panel.audio_slider.shown is True


def test_pausing_the_focused_row_keeps_the_speed_button():
    panel = _loaded_panel("s1", playing=True)
    AudioPlaybackMixin._toggle_playback(panel, "s1", 9, {}, "s1.msv", ".ogg")
    assert panel._is_audio_playing is False
    assert panel.audio_speed_btn.shown is True


def test_resuming_an_unfocused_row_shows_no_controls():
    panel = _loaded_panel("other", playing=False)
    AudioPlaybackMixin._toggle_playback(panel, "s1", 9, {}, "s1.msv", ".ogg")
    assert panel._is_audio_playing is True
    assert panel.audio_speed_btn.shown is None


def test_activated_sticker_shows_controls_even_if_focused_id_diverges():
    # Enter on a channel sticker: by the time its sound plays, a rebuild
    # can leave _focused_msg_id() pointing at another row. The activation
    # anchor, not that divergent focus, decides the controls -- the
    # reported "voice always, sticker never" (neither speed nor bar).
    panel = _loaded_panel("other", playing=False)
    AudioPlaybackMixin._toggle_playback(
        panel, "s1", 9, {"soundSticker": True}, "s1.msv", ".ogg")
    assert panel._is_audio_playing is True
    assert panel.audio_speed_btn.shown is True
    assert panel.audio_speed_btn.label == "1,0\u00d7"
    assert panel.audio_slider.shown is True


def test_rebuild_redecides_controls_for_the_sticker_row():
    # populate_messages() ends by re-deciding the focused row's controls;
    # the audio ones were not among them, so a channel refresh that hid
    # them mid-playback never brought them back.
    panel = _loaded_panel("s1", playing=True)
    panel._audio_controls_anchor_id = "s1"
    # A transient focus event mid-rebuild, on another row, hides nothing.
    panel._populating_messages = True
    panel._update_audio_controls_for_row(1)
    assert panel.hidden == []
    assert panel._audio_controls_anchor_id == "s1"
    panel._populating_messages = False
    panel._update_audio_controls_for_row(0, rebuild_done=True)
    assert panel.audio_speed_btn.shown is True
    assert panel.audio_slider.shown is True
    # Moving to another real row still hides them and drops the anchor.
    panel._update_audio_controls_for_row(1)
    assert panel.hidden == [True]
    assert panel._audio_controls_anchor_id is None


def test_timer_restores_sticker_controls_hidden_after_play():
    panel = _loaded_panel("s1", playing=True)
    panel._audio_controls_anchor_id = "s1"
    panel.audio_speed_btn.shown = False
    panel.audio_slider.shown = False
    AudioPlaybackMixin.on_audio_timer(panel, None)
    assert panel.audio_speed_btn.shown is True
    assert panel.audio_slider.shown is True


def test_sticker_speed_comes_before_describe_in_tab_order():
    # The describe button ("Ler o texto nesse computador") sits in the
    # media action slot, created before the audio controls: Tab reached it
    # before the speed button. For the activated sticker, speed (then the
    # bar) moves before the slot; voice restores the creation order.
    panel = _loaded_panel("s1", playing=True)
    panel._audio_controls_anchor_id = "s1"
    panel._show_audio_controls()
    assert panel.audio_speed_btn.tab_calls == [("before", "media_slot")]
    assert panel.audio_slider.tab_calls == [("after", "speed")]
    panel._audio_controls_anchor_id = None
    panel._show_audio_controls()
    assert panel.audio_speed_btn.tab_calls[-1] == ("after", "contact_save")
    assert panel.audio_slider.tab_calls[-1] == ("after", "speed")
