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
        self.value = 0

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

    def GetValue(self):
        return self.value

    def SetValue(self, value):
        self.value = value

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
                 "_set_audio_slider",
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


def _download_panel(monkeypatch, tmp_path, *, downloads=True):
    """A panel whose next _toggle_playback must fetch the file first, with
    the download thread and wx.CallAfter run inline."""
    from ui.conversation_panel import audio_playback

    panel = _loaded_panel("s1", playing=False)
    panel._current_audio_id = None
    panel._audio_stream = None
    panel._audio_positions = {}
    panel._stop_audio = lambda: None
    panel.played = []
    panel._play_audio = lambda *args, **kwargs: panel.played.append(args[0])
    panel._download_then_play = MethodType(AudioPlaybackMixin._download_then_play, panel)
    panel.outputs = []
    panel.main_window.output = panel.outputs.append
    panel.main_window.i18n = SimpleNamespace(t=lambda key: key)
    panel.main_window._wa_connected = True
    target = tmp_path / "s1.msv"

    def handle(_msg):
        if downloads:
            target.write_bytes(b"x" * 32)

    panel.main_window.handle_audio_message = handle

    class _Thread:
        def __init__(self, target=None, daemon=None, name=None):
            self._target = target

        def start(self):
            self._target()

    monkeypatch.setattr(audio_playback.threading, "Thread", _Thread)
    monkeypatch.setattr(audio_playback.wx, "CallAfter",
                        lambda func, *args, **kwargs: func(*args, **kwargs))
    return panel, str(target)


def test_sticker_sound_downloads_without_announcing(monkeypatch, tmp_path):
    # Enter on a sticker announced "Baixando..." for a sound that lands in
    # a blink. The sticker path stays quiet; playback still starts.
    panel, target = _download_panel(monkeypatch, tmp_path)
    AudioPlaybackMixin._toggle_playback(
        panel, "s1", 9, {"messageType": "audioMessage", "soundSticker": True},
        target, ".ogg")
    assert panel.outputs == []
    assert panel.played == ["s1"]
    # Pressing again while it downloads stays quiet too.
    panel._downloading_audio_ids = {"s1"}
    AudioPlaybackMixin._toggle_playback(
        panel, "s1", 9, {"messageType": "audioMessage", "soundSticker": True},
        target, ".ogg")
    assert panel.outputs == []


def test_voice_download_still_announces(monkeypatch, tmp_path):
    panel, target = _download_panel(monkeypatch, tmp_path)
    AudioPlaybackMixin._toggle_playback(
        panel, "s1", 9, {"messageType": "audioMessage"}, target, ".ogg")
    assert panel.outputs == ["downloading"]
    assert panel.played == ["s1"]


def test_failed_sticker_download_still_announces(monkeypatch, tmp_path):
    panel, target = _download_panel(monkeypatch, tmp_path, downloads=False)
    AudioPlaybackMixin._toggle_playback(
        panel, "s1", 9, {"messageType": "audioMessage", "soundSticker": True},
        target, ".ogg")
    assert panel.played == []
    assert len(panel.outputs) == 1 and panel.outputs[0] != "downloading"


def test_moving_away_while_the_sound_downloads_drops_the_anchor():
    # Enter on a sticker stops the current audio and downloads its sound;
    # arrowing to another row meanwhile must not leave the anchor behind,
    # or the controls appear beside that row when the download lands.
    panel = _loaded_panel("other", playing=False)
    panel._audio_controls_anchor_id = "s1"
    panel._current_audio_id = None          # stopped while downloading
    panel._audio_stream = None
    panel._update_audio_controls_for_row(1)
    assert panel._audio_controls_anchor_id is None
    panel._current_audio_id = "s1"          # the download lands, _play_audio
    panel._audio_stream = _Stream()
    panel._show_audio_controls_if_focused("s1")
    assert panel.audio_speed_btn.shown is None


def test_the_separator_counts_as_moving_away():
    panel = _loaded_panel("", playing=True)
    panel._audio_controls_anchor_id = "s1"
    panel._sorted_messages = [{"key": {"id": "s1"}}, {"separator": True}]
    panel._is_separator = lambda m: bool(m.get("separator"))
    panel._update_audio_controls_for_row(1)
    assert panel.hidden == [True]
    assert panel._audio_controls_anchor_id is None
    # ...and the timer no longer brings them back 30 ms later.
    panel.audio_speed_btn.shown = False
    panel.audio_slider.shown = False
    AudioPlaybackMixin.on_audio_timer(panel, None)
    assert panel.audio_speed_btn.shown is False


def test_a_rebuild_moving_focus_on_its_own_keeps_the_anchor():
    # What the anchor is for: a channel refresh, not the user, moved focus.
    panel = _loaded_panel("other", playing=True)
    panel._audio_controls_anchor_id = "s1"
    panel._update_audio_controls_for_row(1, rebuild_done=True)
    assert panel._audio_controls_anchor_id == "s1"


def test_another_chats_sound_never_shows_its_controls_here():
    # Audio keeps playing across a chat switch; opening a chat on its
    # unread separator (focused id "") used to let the timer show the
    # other chat's sticker controls beside this one's rows.
    panel = _loaded_panel("", playing=True)
    panel._audio_controls_anchor_id = "s1"
    panel._audio_conv_jid = "111@s.whatsapp.net"
    panel.conversation = {"remoteJid": "222@s.whatsapp.net"}
    panel.audio_speed_btn.shown = False
    panel.audio_slider.shown = False
    AudioPlaybackMixin.on_audio_timer(panel, None)
    panel._show_audio_controls_if_focused("s1")
    assert panel.audio_speed_btn.shown is False
    panel.conversation = {"remoteJid": "111@s.whatsapp.net"}
    panel._show_audio_controls_if_focused("s1")
    assert panel.audio_speed_btn.shown is True


def test_audio_in_open_chat():
    from ui.conversation_panel.audio_playback import audio_in_open_chat
    panel = SimpleNamespace(_audio_conv_jid="1@s.whatsapp.net",
                            conversation={"remoteJid": "1@s.whatsapp.net"})
    assert audio_in_open_chat(panel)
    panel.conversation = {"remoteJid": "2@g.us"}
    assert not audio_in_open_chat(panel)
    # nothing to tell them apart: never hide on a guess
    assert audio_in_open_chat(SimpleNamespace(_audio_conv_jid="", conversation=None))
    assert audio_in_open_chat(SimpleNamespace(conversation={"remoteJid": "2@g.us"}))


def test_leaving_the_chat_drops_the_anchor():
    import inspect
    from ui.conversation_panel import conversation_navigation
    source = inspect.getsource(conversation_navigation)
    hide = source.index("        self._hide_audio_controls()\n        # Leaving the chat")
    assert "self._audio_controls_anchor_id = None" in source[hide:hide + 300]


def test_controls_follow_the_row_focus_lands_on_after_a_history_load():
    # Focus on row 0 pulls in older history; the load puts the new rows in
    # front and moves focus onto the message the user was on. The controls
    # must be decided for that row, not for the stale 0 (now another
    # message), or the playing message's controls flash and disappear.
    from ui.conversation_panel.message_list import MessageListMixin

    decided = []

    class _Messages:
        focused = 0

        def GetFocusedItem(self):
            return self.focused

    messages = _Messages()

    def load_more():
        messages.focused = 5

    panel = SimpleNamespace(
        _sorted_messages=[{"key": {"id": "m%d" % n}} for n in range(10)],
        _is_separator=lambda msg: False,
        selected_messages=set(),
        _unread_sep_idx=-1,
        _is_loading_more=False,
        _messages_offset=20,
        _load_more_messages=load_more,
        messages_list=messages,
        _update_focused_row_controls=decided.append,
    )
    event = SimpleNamespace(GetIndex=lambda: 0, Skip=lambda: None)
    MessageListMixin._on_message_focused(panel, event)
    assert decided == [5]
