"""Each event that ends or changes something really reaches the status bar.

The rules have their own tests (test_status_bar_playback_state.py,
test_audio_end_reason.py). Here every place that has to call them is driven
through its real method, so a call removed from one of them fails a test."""
import ctypes
import queue
import sys
import threading
from types import SimpleNamespace

import pytest

from core.video_player import VideoPlayer
from ui.conversation_panel.audio_playback import AudioPlaybackMixin


# ── the count of failed sends ───────────────────────────────────────────────

def _failed_state():
    return {"at": 5.0, "count": 1, "running": False}


def _asked_for_a_recount(window):
    return window._status_bar_failed.get("dirty") is True


@pytest.mark.parametrize("status, recount", [(-1, True), (3, False)])
def test_a_failure_whatsapp_reports_is_counted_at_once(status, recount):
    from tests.test_on_message_status_monotone import _ack, _win_with_message
    window = _win_with_message()
    window.db = SimpleNamespace(queue_message_status=lambda *a: None)
    window._status_bar_failed = _failed_state()
    window.on_message_status_update(_ack(status))
    assert _asked_for_a_recount(window) is recount


def test_a_reply_refused_for_its_missing_quote_is_counted_at_once():
    from main_window.sending import SendingMixin
    from tests.test_missing_reply_quote import chats, message
    window = SimpleNamespace(
        chats=chats(message()), background_mode=True, _status_bar_failed=_failed_state(),
        db=SimpleNamespace(insert_message=lambda *a: None),
        _is_cancelled_send=lambda local: False, _schedule_save=lambda **k: None,
        _on_message_failed=lambda local: None)
    SendingMixin._on_reply_quote_missing(window, "local")
    assert _asked_for_a_recount(window)


def test_a_voice_message_kept_after_its_chat_was_left_is_counted_at_once():
    from ui.conversation_panel.voice_recording import VoiceRecordingMixin
    window = SimpleNamespace(_status_bar_failed=_failed_state(), _schedule_save=lambda **k: None,
                             output=lambda *a, **k: None, i18n=SimpleNamespace(t=lambda k: k))
    panel = SimpleNamespace(
        main_window=window, _nr_pending_row_alive=lambda i: False,
        _nr_pending_record_alive=lambda i, jid: True, _outgoing_virtual_messages={})
    row = {}
    assert VoiceRecordingMixin._nr_finish_kept_pending(panel, "l", "j", row, "key") is True
    assert row["_send_failed"] is True and _asked_for_a_recount(window)


def test_a_finished_scan_asks_for_a_repaint(monkeypatch):
    import main_window.status_bar as module
    from tests.test_status_bar import window
    monkeypatch.setattr(module.wx, "CallAfter", lambda fn, *a: fn(*a))
    monkeypatch.setattr(module.sb, "items_of", lambda s: [{"id": "failed", "on": True}])
    monkeypatch.setattr(module.threading, "Thread",
                        lambda target, **k: SimpleNamespace(start=target))
    seen = []
    win = window()
    win._status_bar_failed = {"at": 0.0, "count": None, "running": False, "dirty": True}
    win.request_status_bar_repaint = lambda: seen.append(win._status_bar_failed["count"])
    module.StatusBarMixin._status_bar_failed_count(win)
    assert seen == [0]                  # after the count is in place, not before


# ── the window ──────────────────────────────────────────────────────────────

def test_coming_back_from_the_tray_places_and_refreshes_the_bar(monkeypatch):
    from main_window import window_lifecycle
    calls = []
    user32 = SimpleNamespace(
        ShowWindow=lambda *a: calls.append("show"), SetForegroundWindow=lambda *a: None,
        GetForegroundWindow=lambda: 0, BringWindowToTop=lambda *a: None,
        SetActiveWindow=lambda *a: None)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(
        user32=user32, kernel32=SimpleNamespace(GetCurrentThreadId=lambda: 1)), raising=False)
    monkeypatch.setattr(window_lifecycle.wx, "CallAfter", lambda fn, *a, **k: None)
    monkeypatch.setattr(window_lifecycle.wx, "GetTopLevelWindows", lambda: [], raising=False)
    window = SimpleNamespace(
        GetHandle=lambda: 1, IsShown=lambda: True, _sync_tray_icon_with_setting=lambda: None,
        _sync_online_presence=None, _focus_after_restore=None, _virtual_buffer_return_jid=None,
        _window_hidden=True,
        queue_status_bar_placement=lambda: calls.append("placed"),
        refresh_status_bar=lambda: calls.append(("refreshed", window._window_hidden)))
    window_lifecycle.WindowLifecycleMixin.restore_window(window)
    assert calls == ["show", "placed", ("refreshed", False)]


@pytest.mark.skipif(sys.platform != "win32", reason="the guard is for the Windows bar")
def test_each_event_that_can_move_the_window_queues_a_placement():
    import wx
    from main_window.status_bar import StatusBarMixin
    from tests.conftest import hidden_frame
    app = wx.GetApp() or wx.App(False)      # noqa: F841  (kept alive for the frame)
    frame = hidden_frame(size=(400, 300))
    try:
        placed = []
        for name in ("_on_status_bar_tick", "_on_status_bar_geometry_event"):
            setattr(frame, name, getattr(StatusBarMixin, name).__get__(frame))
        frame.queue_status_bar_placement = lambda: placed.append(1)
        frame.apply_status_bar_settings = lambda: None
        StatusBarMixin.install_status_bar(frame)
        placed.clear()
        for event in (wx.SizeEvent((410, 310), frame.GetId()), wx.ShowEvent(frame.GetId(), True),
                      wx.MaximizeEvent(frame.GetId()),
                      wx.ActivateEvent(wx.wxEVT_ACTIVATE, True, frame.GetId())):
            before = len(placed)
            frame.GetEventHandler().ProcessEvent(event)
            assert len(placed) == before + 1, type(event).__name__
        frame._status_bar_timer.Stop()
    finally:
        frame.Destroy()


# ── a voice message ─────────────────────────────────────────────────────────

def _voice_panel(playing):
    log = []
    channel = SimpleNamespace(is_stopped=False, play=lambda: log.append("play"),
                              pause=lambda: log.append("pause"), stop=lambda: log.append("stop"))
    panel = SimpleNamespace(
        _current_audio_id="A", _audio_stream=channel, _audio_tempo_ctrl=None,
        _is_audio_playing=playing, _current_video_msg_id=None, _audio_temp_file=None,
        _audio_controls_anchor_id=None, _in_auto_timer_stop=True,
        _audio_end_signal=SimpleNamespace(close=lambda: log.append("signal closed")),
        _audio_timer=SimpleNamespace(Start=lambda ms: None, Stop=lambda: None,
                                     IsRunning=lambda: False),
        _release_chain_held_repaints=lambda: None, _cancel_pending_chain_timers=lambda: None,
        _show_audio_controls_if_focused=lambda *a: None,
        main_window=SimpleNamespace(
            request_status_bar_repaint=lambda: log.append(("repaint", panel._is_audio_playing))))
    return panel, log


def test_pausing_and_resuming_with_the_shortcut_repaint_the_bar():
    toggle = AudioPlaybackMixin.toggle_current_audio_playback
    panel, log = _voice_panel(playing=True)
    toggle(panel)
    assert log == ["pause", ("repaint", False)]
    log.clear()
    toggle(panel)
    assert log == ["play", ("repaint", True)]


def test_stopping_closes_the_end_signal_before_the_stream_and_repaints_after():
    panel, log = _voice_panel(playing=True)
    AudioPlaybackMixin._stop_audio(panel)
    assert log == ["signal closed", "stop", ("repaint", False)]
    assert panel._audio_end_signal is None and panel._audio_stream is None


@pytest.mark.parametrize("tempo_fails, watched", [(False, 22), (True, 11)])
def test_the_channel_that_is_heard_gets_the_end_signal_and_the_old_one_is_closed(
        monkeypatch, tempo_fails, watched):
    import ui.conversation_panel.audio_playback as module
    closed = []

    def tempo(stream):
        if tempo_fails:
            raise RuntimeError("no tempo")
        return SimpleNamespace(handle=22, tempo=0)

    monkeypatch.setattr(module, "sl_stream",
                        SimpleNamespace(FileStream=lambda **k: SimpleNamespace(handle=11)))
    monkeypatch.setattr(module, "Tempo", tempo)
    monkeypatch.setattr(module, "EndSignal", lambda handle: SimpleNamespace(handle=handle))
    panel = SimpleNamespace(
        _audio_temp_file="x", _audio_speed_steps=[1.0], _audio_speed_index=0,
        _audio_tempo_map={1.0: 0},
        _audio_end_signal=SimpleNamespace(close=lambda: closed.append(1)))
    AudioPlaybackMixin._open_audio_stream_from_temp_file(panel)
    assert panel._audio_end_signal.handle == watched and closed == [1]


def test_a_message_cut_off_is_played_again_from_where_it_stopped(monkeypatch):
    from tests.test_audio_end_reason import Flow, Signal
    for fired, expected in ((False, {"A": 2000}), (True, {})):
        flow = Flow(monkeypatch, stopped=True, pos=2000, length=10_000_000, signal=Signal(fired))
        flow.panel._audio_positions = {}
        flow.tick()
        assert flow.panel._audio_positions == expected


# ── the media request ───────────────────────────────────────────────────────

def test_the_media_request_itself_ends_its_download_in_the_bar():
    from core.status_bar import TransferTracker
    from main_window.media import MediaMixin
    tracker = TransferTracker()
    tracker.note("download", "M1", 0.4)
    window = SimpleNamespace(status_bar_transfers=tracker)      # nothing else: the request fails
    try:
        MediaMixin.get_base64_from_media(window, {"key": {"id": "M1"}})
    except Exception:
        pass
    assert tracker.download_count() == 0
    tracker.note("download", "M1", 0.9)                         # its late progress event
    assert tracker.download_count() == 0


# ── the video player ────────────────────────────────────────────────────────

class _Channel:
    def play(self):
        pass

    pause = stop = play


def _player(on_state_changed):
    player = VideoPlayer.__new__(VideoPlayer)
    player._on_state_changed = on_state_changed
    player._stop_event = threading.Event()
    player._pipe_lock = threading.RLock()
    player._frame_queue = queue.Queue()
    player._timer = SimpleNamespace(Start=lambda ms: None, Stop=lambda: None)
    player._tempo_ctrl, player._audio_stream = None, None
    player._audio_temp_wav = player._ffmpeg_proc = None
    player._owned_paths = []
    player._is_active = player.is_paused = player._eof_reached = False
    player._generation, player._speed = 0, 1.0
    player.bitmap_ctrl = object()
    player._start_audio = lambda *a: setattr(player, "_audio_stream", _Channel())
    player._start_video_pipe = lambda *a: None
    return player


def test_the_player_tells_every_change_with_the_state_already_new():
    seen = []
    player = _player(lambda: seen.append((player.is_playing, player.is_paused)))
    player.load_and_play("v.mp4")
    player.toggle_pause()
    player.toggle_pause()
    player.stop()
    assert seen == [(True, False), (True, True), (True, False), (False, False)]


def test_a_video_that_ends_by_itself_tells_it_too():
    seen = []
    player = _player(lambda: seen.append(player.is_playing))
    player.load_and_play("v.mp4")
    seen.clear()
    player._audio_still_active = lambda: False
    player._eof_reached = True
    player._on_timer(None)
    assert seen == [False]


def test_the_conversation_hands_its_callback_to_the_player(monkeypatch):
    import ui.conversation_panel.media_files as module
    monkeypatch.setattr(module, "VideoPlayer", lambda *args, **kwargs: (args, kwargs))
    panel = SimpleNamespace(main_window="window", _media_bitmap="picture",
                            _on_video_frame_size_known="sized", on_video_state_changed="changed")
    assert module.MediaFilesMixin._new_video_player(panel) == (
        ("window", "picture"), {"on_frame_size": "sized", "on_state_changed": "changed"})


def _video_panel(paused, playing=False):
    events = []
    panel = SimpleNamespace(
        _current_video_msg_id="v",
        _video_player=SimpleNamespace(is_playing=playing, is_paused=paused),
        _audio_timer=SimpleNamespace(IsRunning=lambda: False, Start=lambda ms: events.append("tick"),
                                     Stop=lambda: events.append("tick stopped")),
        _hide_audio_controls=lambda: events.append("controls hidden"),
        _audio_stream=None, _is_audio_playing=False,
        main_window=SimpleNamespace(request_status_bar_repaint=lambda: None))
    return panel, events


def test_a_paused_video_stopped_from_elsewhere_loses_its_controls():
    """Nothing ticks during a pause, so the stop has to start the tick that
    takes the controls away; before, they stayed for a video that was gone."""
    panel, events = _video_panel(paused=False)          # stop() leaves neither flag set
    AudioPlaybackMixin.on_video_state_changed(panel)
    assert events == ["tick"]
    events.clear()
    AudioPlaybackMixin.on_audio_timer(panel, None)
    assert events == ["controls hidden", "tick stopped"] and panel._current_video_msg_id is None


@pytest.mark.parametrize("voice_playing", [True, False])
@pytest.mark.parametrize("how", ["ended", "paused", "row left"])
def test_the_tick_goes_on_after_a_video_only_for_a_voice_message_that_plays(voice_playing, how):
    """One paused under it kept the window's thread waking 33 times a second."""
    panel, events = _video_panel(paused=how == "paused", playing=how == "paused")
    panel._audio_stream, panel._is_audio_playing = object(), voice_playing
    panel._update_video_slider = lambda: None
    if how == "row left":
        _leave_the_row(panel)
    else:
        AudioPlaybackMixin.on_audio_timer(panel, None)
    assert ("tick stopped" in events) is not voice_playing


def _leave_the_row(panel):
    from unittest.mock import MagicMock
    from ui.conversation_panel.media_files import MediaFilesMixin
    window = MagicMock(**vars(panel))
    window._video_player.stop = lambda: AudioPlaybackMixin.on_video_state_changed(window)
    MediaFilesMixin._hide_all_media_controls(window)
    return window


def test_leaving_the_video_row_needs_no_tick_afterwards():
    panel, events = _video_panel(paused=False, playing=True)
    window = _leave_the_row(panel)
    assert events == ["controls hidden", "tick stopped"] and window._current_video_msg_id is None


@pytest.mark.parametrize("playing", [True, False])
def test_pausing_and_resuming_a_voice_message_repaints_the_bar_at_once(playing):
    from unittest.mock import MagicMock
    panel = MagicMock(_current_audio_id="m", _is_audio_playing=playing)
    AudioPlaybackMixin._toggle_playback(panel, "m", 3, {}, "path", ".ogg")
    assert panel._is_audio_playing is not playing
    panel.main_window.request_status_bar_repaint.assert_called_once_with()
    if not playing:  # without the tick nothing would notice the message ending
        panel._audio_timer.Start.assert_called_once_with(30)


def test_a_voice_message_that_starts_repaints_the_bar_at_once():
    from unittest.mock import MagicMock
    panel = MagicMock(_audio_positions={}, _audio_start_at=None)
    AudioPlaybackMixin._start_prepared_audio(
        panel, {"msg_id": "m", "duration": 3, "voice_epoch": 1, "conv_jid": "j"})
    assert panel._is_audio_playing is True
    panel.main_window.request_status_bar_repaint.assert_called_once_with()


def test_a_pipe_asked_for_by_an_older_seek_never_starts():
    player = VideoPlayer.__new__(VideoPlayer)
    player._generation = 5
    player._ffmpeg_bin = lambda: pytest.fail("an old request got as far as ffmpeg")
    player._start_video_pipe(1.0, generation=4)


def test_a_frame_and_a_seek_start_the_silence_count_again(monkeypatch):
    import core.video_player as module
    now = [50.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(module.wx, "Image", lambda *a: SimpleNamespace(IsOk=lambda: False))
    player = _player(None)
    player._is_active = True
    player._start_audio = None
    stopped = []
    player.stop = lambda: stopped.append(1)

    def silent_for(seconds):
        player._on_timer(None)
        now[0] += seconds

    silent_for(15)
    player._frame_queue.put(b"not a picture")       # what arrives counts, not what it shows
    player._on_timer(None)
    now[0] += 15
    silent_for(15)
    assert stopped == []

    monkeypatch.setattr(module.threading, "Thread",
                        lambda **k: SimpleNamespace(start=lambda: None))
    player._restart_video_pipe(3.0)
    silent_for(19)
    player._on_timer(None)
    assert stopped == []                            # counted from the seek
    now[0] += 2
    player._on_timer(None)
    assert stopped == [1]


def test_a_copy_still_held_after_a_seek_is_deleted_later(monkeypatch):
    import core.video_player as module
    handed = []
    monkeypatch.setattr(module, "hand_to_reaper", lambda proc, paths: handed.append((proc, paths)))
    monkeypatch.setattr(module, "remove_owned_files", lambda paths: ["held.mp4"])
    player = VideoPlayer.__new__(VideoPlayer)
    player._dying_proc = None
    player.release_files(["held.mp4", "free.mp4"])
    assert handed == [(None, ["held.mp4"])]


def test_the_reaper_deletes_a_copy_that_has_no_process(tmp_path):
    from core.video_player import _reap
    copy = tmp_path / "copy.mp4"
    copy.write_bytes(b"x")
    _reap(None, [str(copy)])
    assert not copy.exists()


@pytest.mark.parametrize("which", ["viewer", "status"])
def test_closing_the_window_gives_its_copies_to_the_player(which):
    released = []
    player = SimpleNamespace(stop=lambda: released.append("stop"),
                             release_files=lambda paths: released.append(sorted(paths)))
    if which == "viewer":
        from ui.media_viewer import MediaViewerDialog as dialog
        window = SimpleNamespace(_loading_generation=0, _player=player, _owned_paths={"a", "b"},
                                 _stop_current_media=player.stop)
        owned = window._owned_paths
    else:
        from status_tab.status_dialogs import MyStatusDialog as dialog
        window = SimpleNamespace(_download_generation=0, _video_player=player,
                                 _owned_temp_paths={"a", "b"})
        owned = window._owned_temp_paths
    dialog._cleanup(window)
    assert released == ["stop", ["a", "b"]] and not owned


# ── a change of output device ───────────────────────────────────────────────

def test_the_syncs_are_forgotten_before_bass_is_freed_and_only_then(monkeypatch):
    from core import end_signal
    from tests.test_audio_devices import _make_sound_system
    order = []
    monkeypatch.setattr(end_signal, "channels_freed", lambda: order.append("forgotten"))
    sounds = _make_sound_system(monkeypatch, {"Speakers": 1})
    monkeypatch.setattr(sounds.output, "set_device", lambda i: order.append(("device", i)))
    sounds.apply_output_device("Speakers")
    assert order == ["forgotten", ("device", 1)]
    order.clear()
    sounds.output._device = 1
    sounds.apply_output_device("Speakers")          # already there: nothing is freed
    assert order == [("device", 1)]
    order.clear()
    monkeypatch.setattr(sounds.output, "free", lambda: order.append("freed"))
    sounds._reinit_output_device(-1, force=True)
    assert order[:2] == ["forgotten", "freed"]
