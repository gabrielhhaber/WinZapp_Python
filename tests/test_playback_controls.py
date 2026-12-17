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
    def __init__(self):
        self.shown = None
        self.label = None

    def Show(self, show=True):
        self.shown = show

    def SetLabel(self, label):
        self.label = label


def _panel(settings):
    return SimpleNamespace(
        main_window=SimpleNamespace(settings=settings),
        audio_speed_btn=_Control(), audio_progress_label=_Control(), audio_slider=_Control(),
        conversation_panel=SimpleNamespace(Layout=lambda: None),
        _notify_audio_progress_changed=lambda: None,
    )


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
    for name in ("_show_audio_controls", "_show_audio_controls_if_focused",
                 "_format_speed"):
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
