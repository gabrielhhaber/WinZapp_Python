"""What the status bar says about a voice message stays true.

A slowed message (negative BASS_FX tempo) stops a few thousand bytes short of
its length, so the 30 ms timer never saw "position >= length": the message was
over but stayed loaded and the bar kept saying "Playing". BASS reports the
stopped channel; that report now ends the message, and the bar follows
immediately (NVDA+End reads the bar when asked, not on the next tick)."""
from types import SimpleNamespace

import pytest

from core import status_bar as sb
from core.playback_state import playback_completed, playback_ended, playback_status
from ui.conversation_panel.audio_playback import AudioPlaybackMixin
from ui.conversation_panel.status_bar_context import StatusBarContextMixin


class TestPlaybackEnded:
    def test_position_at_the_length_is_the_end(self):
        assert playback_ended(44100, 44100, False)

    def test_a_stopped_channel_is_the_end_even_short_of_the_length(self):
        assert playback_ended(43906, 44100, True)         # measured with tempo -30

    def test_a_playing_channel_before_its_length_is_not(self):
        assert not playback_ended(100, 44100, False)

    def test_an_unknown_length_does_not_end_a_playing_channel(self):
        assert not playback_ended(100, 0, False) and not playback_ended(None, -1, False)
        assert playback_ended(0, 0, True)


class TestPlaybackStatus:
    def test_words(self):
        assert playback_status(True, True, False) == "playing"
        assert playback_status(True, False, False) == "paused"

    def test_nothing_loaded_or_stopped_is_nothing(self):
        assert playback_status(False, True, False) is None
        assert playback_status(True, True, True) is None
        assert playback_status(True, False, True) is None


class I18n:
    def t(self, key):
        return {"status_bar_playback": "Playing: {elapsed} of {total}",
                "status_bar_playback_paused": "Paused: {elapsed} of {total}"}[key]


def test_the_bar_says_paused_when_paused():
    paused = sb._render_playback(I18n(), {"playback": (3, 10), "playback_state": "paused"})
    playing = sb._render_playback(I18n(), {"playback": (3, 10), "playback_state": "playing"})
    assert paused == "Paused: 0:03 of 0:10" and playing == "Playing: 0:03 of 0:10"


def _channel(stopped=False, pos=5, length=10):
    return SimpleNamespace(is_stopped=stopped, get_position=lambda: pos, get_length=lambda: length)


def _panel(stream, playing=True, tempo=None):
    return SimpleNamespace(
        _current_video_msg_id=None, _video_player=SimpleNamespace(is_playing=False),
        _audio_stream=stream, _audio_tempo_ctrl=tempo, _audio_stream_duration=10,
        _is_audio_playing=playing)


def test_a_stopped_channel_has_no_progress_and_no_status():
    panel = _panel(_channel(stopped=True), tempo=_channel(stopped=True, pos=9))
    assert AudioPlaybackMixin.audio_progress_seconds(panel) is None
    assert AudioPlaybackMixin.audio_playback_status(panel) is None


def test_status_follows_the_pause_flag_of_a_live_channel():
    panel = _panel(_channel())
    assert AudioPlaybackMixin.audio_playback_status(panel) == "playing"
    panel._is_audio_playing = False
    assert AudioPlaybackMixin.audio_playback_status(panel) == "paused"
    assert AudioPlaybackMixin.audio_progress_seconds(panel) == (5, 10)


def test_the_context_hands_the_state_with_the_progress():
    panel = SimpleNamespace(
        conversation={"remoteJid": "a@s.whatsapp.net"}, _sorted_messages=[],
        _is_separator=lambda m: False, main_window=SimpleNamespace(chats={}),
        messages_list=SimpleNamespace(GetSelectedItemCount=lambda: 0),
        _search_panel=SimpleNamespace(IsShown=lambda: False),
        recording_seconds=lambda: None, audio_progress_seconds=lambda: (2, 9),
        audio_playback_status=lambda: "paused")
    values = StatusBarContextMixin.status_bar_context(panel)
    assert values["playback"] == (2, 9) and values["playback_state"] == "paused"


def test_audio_changes_repaint_the_bar_at_once_without_a_chat_recount():
    from ui.conversation_panel.audio_playback import status_bar_changed
    calls = []
    panel = SimpleNamespace(main_window=SimpleNamespace(
        request_status_bar_repaint=lambda: calls.append(1)))
    status_bar_changed(panel)
    assert calls == [1]
    status_bar_changed(SimpleNamespace(main_window=SimpleNamespace()))     # a stub without a bar


def test_a_burst_of_audio_changes_queues_one_repaint(monkeypatch):
    import main_window.status_bar as module
    queued = []
    monkeypatch.setattr(module.wx, "CallAfter", lambda fn, *a: queued.append(fn))
    window = SimpleNamespace(status_bar=SimpleNamespace(IsShown=lambda: True),
                             _status_bar_repaint_queued=False, _run_queued_status_bar_repaint=lambda: None)
    for _ in range(4):
        module.StatusBarMixin.request_status_bar_repaint(window)
    assert len(queued) == 1


def test_the_natural_end_of_a_slowed_message_unloads_it(monkeypatch):
    """The timer tick that finds the channel stopped short of its length."""
    import ui.conversation_panel.audio_playback as module
    events = []
    channel = _channel(stopped=True, pos=43906, length=44100)
    panel = _panel(channel)
    panel._audio_timer = SimpleNamespace(Stop=lambda: events.append("timer stopped"))
    panel._current_audio_id = "A"
    panel._sorted_messages = [{"key": {"id": "A"}}]
    panel._in_auto_timer_stop = False
    panel._stop_audio = lambda: events.append("stop")
    panel._hide_audio_controls = lambda: events.append("hide")
    panel._next_message_is_chainable_audio = lambda i: False
    panel._auto_chain_next_audio = lambda i, pending_played_msg_id=None: events.append("chain")
    panel.main_window = SimpleNamespace(mark_audio_message_played=lambda *a, **k: None)
    monkeypatch.setattr(module, "end_marks_played", lambda m: False)
    AudioPlaybackMixin.on_audio_timer(panel, None)
    assert events == ["stop", "hide", "chain"]


# -- transfers: only the app knows when one is over --------------------------

def test_a_download_ends_in_the_bar_however_the_request_ends():
    from main_window.media import ends_download_in_status_bar
    tracker = sb.TransferTracker()
    window = SimpleNamespace(status_bar_transfers=tracker)

    @ends_download_in_status_bar
    def fetch(self, media, fail=False):
        tracker.note("download", "M1", 0.97)           # progress never said 100%
        assert tracker.download_count() == 1
        if fail:
            raise RuntimeError("cancelled")
        return "data"

    assert fetch(window, {"key": {"id": "M1"}}) == "data"
    assert tracker.download_count() == 0
    with pytest.raises(RuntimeError):
        fetch(window, {"key": {"id": "M1"}}, fail=True)
    assert tracker.download_count() == 0


def test_a_progress_event_queued_before_the_end_does_not_bring_the_download_back():
    tracker = sb.TransferTracker()
    tracker.note("download", "M1", 0.5)
    tracker.finish("download", "M1")
    tracker.note("download", "M1", 0.6)                # the late event
    assert tracker.download_count() == 0
    tracker.begin("download", "M1")                    # the same message is downloaded again
    tracker.note("download", "M1", 0.1)
    assert tracker.download_count() == 1


def test_the_tracker_survives_a_worker_finishing_while_the_ui_reads():
    import threading
    tracker = sb.TransferTracker()
    stop = threading.Event()

    def worker():
        i = 0
        while not stop.is_set():
            tracker.note("download", f"m{i % 50}", 0.2)
            tracker.finish("download", f"m{(i + 7) % 50}")
            i += 1

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        for _ in range(3000):
            tracker.download_count()
            tracker.download_fractions()
    finally:
        stop.set()
        thread.join()


def test_a_message_cut_off_far_from_its_end_is_not_played_and_not_chained(monkeypatch):
    import ui.conversation_panel.audio_playback as module
    events = []
    panel = _panel(_channel(stopped=True, pos=2, length=10))
    panel._audio_timer = SimpleNamespace(Stop=lambda: None)
    panel._current_audio_id = "A"
    panel._sorted_messages = [{"key": {"id": "A"}}]
    panel._stop_audio = lambda: events.append("stop")
    panel._hide_audio_controls = lambda: events.append("hide")
    panel._next_message_is_chainable_audio = lambda i: True
    panel._auto_chain_next_audio = lambda *a, **k: events.append("chain")
    panel.main_window = SimpleNamespace(
        mark_audio_message_played=lambda *a, **k: events.append("played"))
    monkeypatch.setattr(module, "end_marks_played", lambda m: True)
    AudioPlaybackMixin.on_audio_timer(panel, None)
    assert events == ["stop", "hide"]


def test_an_upload_that_left_the_queue_leaves_the_bar():
    from tests.test_status_bar import window
    win = window(message_queue=SimpleNamespace(pending_count=lambda: 0, media_count=lambda: 0))
    win.status_bar_transfers.note("upload", "U1", 0.4)  # failed before reporting its end
    values = win._status_bar_values()
    assert values["uploads"] == 0 and "transfer_percent" not in values


def test_a_freed_handle_stops_the_timer_and_the_playing_state(monkeypatch):
    """BASS reinitialised under a playing message: position and length raise."""
    events = []

    def dead(*a):
        raise RuntimeError("5: invalid handle")

    channel = SimpleNamespace(is_stopped=True, get_position=dead, get_length=dead)
    panel = _panel(channel)
    panel._audio_timer = SimpleNamespace(Stop=lambda: events.append("timer"))
    panel.main_window = SimpleNamespace(request_status_bar_repaint=lambda: events.append("repaint"))
    AudioPlaybackMixin.on_audio_timer(panel, None)
    assert events == ["timer", "repaint"]
    assert panel._is_audio_playing is False and panel._audio_stream is channel   # kept for recovery


def test_uploads_are_bounded_while_nothing_reads_the_bar():
    clock = [0.0]
    tracker = sb.TransferTracker(clock=lambda: clock[0])
    for i in range(500):
        clock[0] += 1.0
        tracker.note("upload", f"u{i}", 0.3)
    assert len(tracker._uploads) <= sb.TRANSFER_STALE_SECONDS + 2


def test_a_very_short_slowed_clip_still_counts_as_finished():
    from core.playback_state import playback_completed
    assert playback_completed(44100 - 194, 44100)          # a second at 22 kHz mono: 0.4% short
    assert playback_completed(9000, 13000)                 # a clip under 0.3 s, 4000 bytes short
    assert playback_completed(10, 10)
    assert not playback_completed(2, 10_000_000)           # cut off far from its end
    assert not playback_completed(None, 100)


class TestResumeRepaintsAtOnce:
    def test_a_seek_that_resumes_a_paused_message_repaints_the_bar(self, monkeypatch):
        from ui.conversation_panel import audio_seek
        calls = []
        ctrl = SimpleNamespace(set_position=lambda p: None, play=lambda: calls.append("play"),
                               get_length=lambda: 1000, get_position=lambda: 0,
                               is_stopped=False)
        panel = SimpleNamespace(
            _audio_tempo_ctrl=None, _audio_stream=ctrl, _is_audio_playing=False,
            _audio_timer=SimpleNamespace(Start=lambda ms: calls.append(("start", ms))),
            main_window=SimpleNamespace(request_status_bar_repaint=lambda: calls.append("repaint")))
        monkeypatch.setattr(audio_seek, "_is_loaded", lambda p, m: True)
        monkeypatch.setattr(audio_seek, "_byte_position", lambda c, s: 10)
        assert audio_seek.seek_message_audio(panel, "m", 1.0) is True
        assert "repaint" in calls and panel._is_audio_playing is True


class TestVideoState:
    def _panel(self, playing, paused):
        return SimpleNamespace(
            _current_video_msg_id="v", _video_player=SimpleNamespace(is_playing=playing, is_paused=paused),
            _audio_tempo_ctrl=None, _audio_stream=None, _is_audio_playing=False)

    def test_a_paused_video_says_paused(self):
        assert AudioPlaybackMixin.audio_playback_status(self._panel(True, True)) == "paused"

    def test_a_playing_video_says_playing(self):
        assert AudioPlaybackMixin.audio_playback_status(self._panel(True, False)) == "playing"

    def test_an_ended_video_says_nothing(self):
        assert AudioPlaybackMixin.audio_playback_status(self._panel(False, False)) is None

    def test_the_player_reports_its_own_state_changes(self):
        from core.video_player import VideoPlayer
        seen = []
        player = VideoPlayer.__new__(VideoPlayer)
        player._on_state_changed = lambda: seen.append(1)
        player._state_changed()
        player._on_state_changed = lambda: 1 / 0
        player._state_changed()            # a failing callback never breaks playback
        assert seen == [1]


class TestFailedSendCountIsEventDriven:
    def test_a_new_failure_is_counted_at_once(self):
        from main_window.status_bar import send_failures_changed
        repaints = []
        window = SimpleNamespace(_status_bar_failed={"at": 99.0, "count": 0, "running": False},
                                 request_status_bar_repaint=lambda: repaints.append(1))
        send_failures_changed(window)
        assert window._status_bar_failed["at"] == 0.0 and repaints == [1]

    def test_a_window_without_a_bar_yet_is_left_alone(self):
        from main_window.status_bar import send_failures_changed
        send_failures_changed(SimpleNamespace())


class TestHiddenWindowSkipsTheTick:
    def test_no_rebuild_while_hidden_in_the_tray(self):
        from main_window.status_bar import StatusBarMixin
        painted = []
        window = SimpleNamespace(_window_hidden=True, _paint_status_bar=lambda: painted.append(1))
        StatusBarMixin._on_status_bar_tick(window, None)
        assert painted == []
        window._window_hidden = False
        StatusBarMixin._on_status_bar_tick(window, None)
        assert painted == [1]


class TestRestoreFromTheTray:
    def test_the_bar_is_placed_and_refreshed(self):
        from main_window.status_bar import window_restored
        calls = []
        window_restored(SimpleNamespace(queue_status_bar_placement=lambda: calls.append("place"),
                                        refresh_status_bar=lambda: calls.append("refresh")))
        assert calls == ["place", "refresh"]
        window_restored(SimpleNamespace())        # a window without a bar is left alone


def test_a_failure_marked_during_a_scan_is_rescanned_at_once(monkeypatch):
    import main_window.status_bar as module
    from tests.test_status_bar import window
    monkeypatch.setattr(module.wx, "CallAfter", lambda fn, *a: None)
    win = window()
    win.settings = {"status_bar_items": [{"id": "failed", "on": True}]}
    monkeypatch.setattr(module.sb, "items_of", lambda s: [{"id": "failed", "on": True}])
    started = []

    class Immediate:
        def __init__(self, target, **k):
            self.target = target

        def start(self):
            started.append(1)
            module.send_failures_changed(win)     # the failure lands while the scan runs
            self.target()

    monkeypatch.setattr(module.threading, "Thread", Immediate)
    win._status_bar_failed = {"at": 0.0, "count": None, "running": False}
    win.chats = {}
    module.StatusBarMixin._status_bar_failed_count(win)
    assert win._status_bar_failed["at"] == 0.0 and win._status_bar_failed["running"] is False


class TestPausedVideoHasNoTick:
    def _panel(self, paused):
        events = []
        player = SimpleNamespace(is_playing=True, is_paused=paused,
                                 get_position=lambda: 50, get_length=lambda: 100)
        panel = SimpleNamespace(
            _current_video_msg_id="v", _video_player=player, _audio_stream=None, _audio_tempo_ctrl=None,
            _audio_timer=SimpleNamespace(Stop=lambda: events.append("stop"),
                                         Start=lambda ms: events.append(("start", ms)),
                                         IsRunning=lambda: False),
            _set_audio_slider=lambda v: events.append(("slider", v)),
            main_window=SimpleNamespace(request_status_bar_repaint=lambda: events.append("repaint")))
        panel._update_video_slider = lambda: AudioPlaybackMixin._update_video_slider(panel)
        return panel, events

    def test_a_tick_while_paused_stops_the_timer(self):
        panel, events = self._panel(paused=True)
        AudioPlaybackMixin.on_audio_timer(panel, None)
        assert events == [("slider", 500), "stop"]

    def test_resuming_starts_the_tick_and_repaints(self):
        panel, events = self._panel(paused=False)
        AudioPlaybackMixin.on_video_state_changed(panel)
        assert events == ["repaint", ("start", 30)]

    def test_pausing_does_not_start_it(self):
        panel, events = self._panel(paused=True)
        AudioPlaybackMixin.on_video_state_changed(panel)
        assert events == ["repaint"]

    def test_a_seek_while_paused_moves_the_slider(self):
        panel, events = self._panel(paused=True)
        panel._video_player.seconds_to_bytes = lambda s: 10
        panel._video_player.set_position = lambda p: events.append(("seek", p))
        panel._notify_audio_progress_changed = lambda: events.append("notified")
        assert AudioPlaybackMixin.seek_active_playback_by(panel, 1) is True
        assert events == [("seek", 60), ("slider", 500), "notified"]
        events.clear()
        assert AudioPlaybackMixin.seek_active_playback_to_edge(panel, True) is True
        assert events == [("seek", 99), ("slider", 500), "notified"]


class TestMediaViewerPausedTick:
    def _viewer(self, paused):
        from ui.media_viewer import MediaViewerDialog as MediaViewer
        events = []
        viewer = SimpleNamespace(
            _cleaned_up=False, _slider_dragging=False, SLIDER_MAX=1000,
            _player=SimpleNamespace(is_playing=True, is_paused=paused, get_position=lambda: 5,
                                    get_length=lambda: 10, bytes_to_seconds=lambda b: b),
            _progress_timer=SimpleNamespace(Stop=lambda: events.append("stop"),
                                            Start=lambda ms: events.append(("start", ms)),
                                            IsRunning=lambda: False),
            _position_slider=SimpleNamespace(SetValue=lambda v: events.append(("slider", v))),
            _time_label=SimpleNamespace(SetLabel=lambda t: events.append("label")),
            _format_time=lambda t: str(t), i18n=SimpleNamespace(t=lambda k: k),
            _play_btn=SimpleNamespace(SetLabel=lambda t: None))
        return MediaViewer, viewer, events

    def test_a_tick_while_paused_refreshes_once_and_stops(self, monkeypatch):
        cls, viewer, events = self._viewer(paused=True)
        monkeypatch.setattr("ui.media_viewer.bool", lambda v: True, raising=False)
        cls._on_progress_timer(viewer, None)
        assert events[-1] == "stop" and ("slider", 500) in events

    def test_resuming_starts_the_tick(self):
        cls, viewer, events = self._viewer(paused=False)
        viewer._player.toggle_pause = lambda: None
        cls._on_play_pause(viewer, None)
        assert ("start", 250) in events


def test_a_paused_video_keeps_the_tick_while_a_voice_message_plays_on():
    panel, events = TestPausedVideoHasNoTick()._panel(paused=True)
    panel._audio_stream = SimpleNamespace(is_stopped=False)
    panel._is_audio_playing = True
    AudioPlaybackMixin.on_audio_timer(panel, None)
    assert "stop" not in events


def test_stopping_an_idle_player_asks_for_no_repaint():
    from core.video_player import VideoPlayer
    seen = []
    player = VideoPlayer.__new__(VideoPlayer)
    player._on_state_changed = lambda: seen.append(1)
    player._is_active = False
    player._stop_event = SimpleNamespace(set=lambda: None, is_set=lambda: True)
    player._timer = SimpleNamespace(Stop=lambda: None)
    player._tempo_ctrl = player._audio_stream = None
    player._discard_temp_wav = lambda: None
    player._kill_ffmpeg_without_waiting = lambda: None
    player._drain_frames = lambda: None
    player._owned_paths = []
    player._eof_reached = False
    player.is_paused = False
    player.stop()
    assert seen == []


class TestVideoWithoutFfmpeg:
    """No frame pipe (ffmpeg missing, not startable): the playback still ends."""

    def _player(self, audio, monkeypatch, popen_fails=False):
        import threading
        import core.video_player as module
        from core.video_player import VideoPlayer
        monkeypatch.setattr(module.wx, "CallAfter", lambda fn, *a: fn(*a))
        events = []
        player = VideoPlayer.__new__(VideoPlayer)
        player._generation = 3
        player._stop_event = threading.Event()
        player._video_path = "v.mp4"
        player._eof_reached = False
        player.is_paused = False
        player._is_active = True
        player._speed = 1.0
        player._timer = SimpleNamespace(Start=lambda ms: events.append(("timer", ms)),
                                        Stop=lambda: events.append("timer stopped"))
        player.bitmap_ctrl = object()
        player._audio_ctrl = lambda: audio
        player._ffmpeg_bin = (lambda: "C:/ff/ffmpeg.exe") if popen_fails else (lambda: None)
        player.stop = lambda: events.append("stop")
        if popen_fails:
            monkeypatch.setattr(module.os.path, "isfile", lambda p: True)
            monkeypatch.setattr(module.subprocess, "Popen",
                                lambda *a, **k: (_ for _ in ()).throw(OSError("no ffmpeg")))
        return player, events

    def test_missing_ffmpeg_with_sound_ends_when_the_sound_ends(self, monkeypatch):
        player, events = self._player(object(), monkeypatch)
        player._start_video_pipe()
        assert player._eof_reached is True and ("timer", 83) in events
        player._frame_queue = __import__("queue").Queue()
        player._audio_still_active = lambda: False            # the audio has ended
        player._on_timer(None)
        assert "stop" in events and player.is_playing is False

    def test_the_sound_still_playing_keeps_it_going(self, monkeypatch):
        player, events = self._player(object(), monkeypatch)
        player._start_video_pipe()
        player._frame_queue = __import__("queue").Queue()
        player._audio_still_active = lambda: True
        player._on_timer(None)
        assert "stop" not in events and player.is_playing is True

    def test_no_picture_and_no_sound_ends_at_once(self, monkeypatch):
        player, events = self._player(None, monkeypatch)
        player._start_video_pipe()
        assert "stop" in events and ("timer", 83) not in events

    def test_ffmpeg_that_cannot_start_ends_the_same_way(self, monkeypatch):
        player, events = self._player(None, monkeypatch, popen_fails=True)
        player._start_video_pipe()
        assert "stop" in events
        player2, events2 = self._player(object(), monkeypatch, popen_fails=True)
        player2._start_video_pipe()
        assert player2._eof_reached is True

    def test_a_replaced_playback_is_left_alone(self, monkeypatch):
        player, events = self._player(None, monkeypatch)
        player._without_picture(2)                            # an older generation
        assert events == []


def test_ffmpeg_that_dies_or_cannot_read_the_file_ends_the_picture(monkeypatch):
    """The reader sees no output at all (the process exited or failed on the file):
    the end is declared, and the frame timer then finishes the playback."""
    import queue
    import threading
    from core.video_player import VideoPlayer
    player = VideoPlayer.__new__(VideoPlayer)
    player._generation = 1
    player._stop_event = threading.Event()
    player._frame_queue = queue.Queue()
    player._eof_reached = False
    proc = SimpleNamespace(stdout=SimpleNamespace(read=lambda n: b""))
    player._read_frames(1, proc)
    assert player._eof_reached is True
    boom = SimpleNamespace(stdout=SimpleNamespace(read=lambda n: (_ for _ in ()).throw(OSError("pipe"))))
    player._eof_reached = False
    player._read_frames(1, boom)
    assert player._eof_reached is True


@pytest.mark.parametrize("bytes_per_second", [44100, 96000, 192000])
@pytest.mark.parametrize("remaining_ms", [10, 50, 100, 200])
def test_a_stop_in_the_last_200_ms_counts_as_the_end(bytes_per_second, remaining_ms):
    """Measured on real BASS (device stop and channel stop at every speed): a stop
    this close to the end leaves the channel stopped within a few thousand bytes of
    its length, which is the end (played, and the next message follows)."""
    length = 3 * bytes_per_second
    position = length - bytes_per_second * remaining_ms // 1000
    assert playback_ended(position, length, True) and playback_completed(position, length)


@pytest.mark.parametrize("bytes_per_second", [44100, 96000, 192000])
def test_a_stop_seconds_before_the_end_does_not(bytes_per_second):
    length = 30 * bytes_per_second
    position = length - 5 * bytes_per_second
    assert playback_ended(position, length, True) and not playback_completed(position, length)


class TestStalledPicture:
    """ffmpeg alive but silent: the end is declared once the sound has ended."""

    def _player(self, monkeypatch, *, audio_active, paused=False, has_audio=True):
        import queue
        import threading
        import core.video_player as module
        from core.video_player import VideoPlayer
        clock = [50.0]
        monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])
        events = []
        player = VideoPlayer.__new__(VideoPlayer)
        player.is_paused = paused
        player._is_active = True
        player._stop_event = threading.Event()
        player._frame_queue = queue.Queue()
        player._eof_reached = False
        player.bitmap_ctrl = object()
        player._timer = SimpleNamespace(Stop=lambda: events.append("timer stopped"))
        player._audio_ctrl = lambda: object() if has_audio else None
        player._audio_still_active = lambda: audio_active
        player.stop = lambda: events.append("stop")
        player.is_playing = True
        return player, events, clock

    def test_a_silent_ffmpeg_after_the_sound_ended_finishes(self, monkeypatch):
        player, events, clock = self._player(monkeypatch, audio_active=False)
        player._on_timer(None)
        assert "stop" not in events                  # not at once
        clock[0] += 2.5
        player._on_timer(None)
        assert "stop" in events

    def test_a_sound_still_playing_keeps_it_going(self, monkeypatch):
        player, events, clock = self._player(monkeypatch, audio_active=True)
        for _ in range(3):
            clock[0] += 10
            player._on_timer(None)
        assert "stop" not in events

    def test_a_pause_is_never_a_stall(self, monkeypatch):
        player, events, clock = self._player(monkeypatch, audio_active=False, paused=True)
        for _ in range(3):
            clock[0] += 10
            player._on_timer(None)
        assert "stop" not in events

    def test_a_video_without_sound_is_left_alone_for_a_long_time(self, monkeypatch):
        player, events, clock = self._player(monkeypatch, audio_active=False, has_audio=False)
        player._on_timer(None)
        clock[0] += 19
        player._on_timer(None)
        assert "stop" not in events                  # slow, not broken

    def test_a_video_without_sound_whose_picture_never_comes_ends(self, monkeypatch):
        player, events, clock = self._player(monkeypatch, audio_active=False, has_audio=False)
        player._on_timer(None)
        clock[0] += 21
        player._on_timer(None)
        assert "stop" in events

    def test_a_frame_arriving_restarts_the_count(self, monkeypatch):
        player, events, clock = self._player(monkeypatch, audio_active=False, has_audio=False)
        player._on_timer(None)
        clock[0] += 15
        player._picture_idle_since = None            # what a received frame does
        clock[0] += 15
        player._on_timer(None)
        assert "stop" not in events


class TestStopDoesNotWaitForFfmpeg:
    def test_stop_returns_before_ffmpeg_is_gone_and_the_worker_deletes_the_copy(self, tmp_path):
        import threading
        import time
        from core.video_player import VideoPlayer
        copy = tmp_path / "decrypted.mp4"
        copy.write_bytes(b"x")
        released = threading.Event()
        proc = SimpleNamespace(pid=1, kill=lambda: None,
                               wait=lambda timeout=None: released.wait(timeout))
        player = VideoPlayer.__new__(VideoPlayer)
        player._stop_event = threading.Event()
        player._timer = SimpleNamespace(Stop=lambda: None)
        player._tempo_ctrl = None
        player._audio_stream = None
        player._audio_temp_wav = None
        player._ffmpeg_proc = proc
        player._pipe_lock = threading.Lock()
        player._frame_queue = __import__("queue").Queue()
        player._owned_paths = [str(copy)]
        player.is_playing = False
        player.is_paused = False
        started = time.monotonic()
        player.stop()
        assert time.monotonic() - started < 0.5          # it did not wait out the 2 s
        assert copy.exists() and player._owned_paths == []   # held back until ffmpeg is gone
        released.set()
        for _ in range(100):
            if not copy.exists():
                break
            time.sleep(0.02)
        assert not copy.exists()


class TestIdleCountResets:
    def test_a_long_pause_does_not_count_as_a_silent_picture(self, monkeypatch):
        helper = TestStalledPicture()
        player, events, clock = helper._player(monkeypatch, audio_active=False, has_audio=False)
        player._timer = SimpleNamespace(Stop=lambda: None, Start=lambda ms: None)
        player._timer_interval = lambda: 83
        player._audio_ctrl = lambda: None
        player._state_changed = lambda: None
        player._on_timer(None)                         # the count starts
        clock[0] += 5
        player._pause()
        clock[0] += 25                                 # paused for longer than the limit
        player._resume()
        player._on_timer(None)                         # first tick after resuming
        assert "stop" not in events and player._picture_idle_since is not None
        clock[0] += 19
        player._on_timer(None)
        assert "stop" not in events                    # counted from the resume, not before


def test_a_viewer_releasing_its_copy_after_stop_waits_for_ffmpeg_in_the_worker(tmp_path):
    import threading
    import time
    from core.video_player import VideoPlayer
    copy = tmp_path / "viewer.mp4"
    copy.write_bytes(b"x")
    gone = threading.Event()
    proc = SimpleNamespace(pid=1, poll=lambda: None if not gone.is_set() else 0,
                           wait=lambda timeout=None: gone.wait(timeout))
    player = VideoPlayer.__new__(VideoPlayer)
    player._dying_proc = proc
    started = time.monotonic()
    player.release_files([str(copy)])
    assert time.monotonic() - started < 0.5 and copy.exists()      # held back, not blocking
    gone.set()
    for _ in range(100):
        if not copy.exists():
            break
        time.sleep(0.02)
    assert not copy.exists()
    # nothing dying: deleted at once
    other = tmp_path / "plain.mp4"
    other.write_bytes(b"x")
    player._dying_proc = None
    player.release_files([str(other)])
    assert not other.exists()


class TestSeekingDoesNotWaitAndNeverGoesBackwards:
    def _player(self):
        import queue
        import threading
        from core.video_player import VideoPlayer
        p = VideoPlayer.__new__(VideoPlayer)
        p._pipe_lock = threading.RLock()
        p._stop_event = threading.Event()
        p._frame_queue = queue.Queue()
        p._generation = 1
        p._eof_reached = False
        p._ffmpeg_proc = None
        p._video_path = "v.mp4"
        p.started = []
        gate = threading.Event()
        gate.set()
        p.gate = gate

        def start(seconds=0.0, generation=None):
            p.gate.wait(5)
            if generation is not None and generation != p._generation:
                return
            p.started.append(seconds)

        p._start_video_pipe = start
        return p

    def _wait(self, player, predicate):
        import time
        for _ in range(200):
            if predicate():
                return
            time.sleep(0.01)
        raise AssertionError("timed out")

    def test_a_held_key_makes_one_worker_and_only_the_newest_seek_starts(self):
        import threading
        player = self._player()
        player.gate.clear()                        # the first start is slow
        before = threading.active_count()
        for second in range(1, 201):
            player._restart_video_pipe(float(second))
        assert threading.active_count() <= before + 1      # one worker, not 200 threads
        player.gate.set()
        self._wait(player, lambda: not player._seek_worker_active)
        assert player.started and player.started[-1] == 200.0
        assert player.started == sorted(player.started)    # never an older position after a newer one
        assert len(player.started) <= 2                     # the first in flight, then the newest

    def test_the_caller_does_not_wait_for_a_slow_ffmpeg_and_the_process_goes_to_the_reaper(self, monkeypatch):
        import threading
        import time
        import core.video_player as vp
        player = self._player()
        release = threading.Event()
        killed = []
        proc = SimpleNamespace(pid=1, kill=lambda: killed.append(1), poll=lambda: None,
                               wait=lambda timeout=None: release.wait(timeout))
        player._ffmpeg_proc = proc
        handed = []
        monkeypatch.setattr(vp, "hand_to_reaper", lambda p, paths: handed.append(p))
        started = time.monotonic()
        player._restart_video_pipe(5.0)
        assert time.monotonic() - started < 0.2             # before: up to 2 s under the lock
        assert killed == [1] and handed == [proc]
        release.set()
        self._wait(player, lambda: player.started == [5.0])

    def test_a_seek_is_dropped_when_another_video_was_loaded_meanwhile(self):
        player = self._player()
        player.gate.clear()
        player._restart_video_pipe(30.0)
        self._wait(player, lambda: getattr(player, "_seek_worker_active", False))
        player._generation += 1                              # load_and_play of another video
        player.gate.set()
        self._wait(player, lambda: not player._seek_worker_active)
        assert player.started == []                          # never the old position on the new video

    def test_a_stop_during_a_seek_starts_nothing(self):
        player = self._player()
        player.gate.clear()
        player._restart_video_pipe(10.0)
        player._restart_video_pipe(20.0)
        player._stop_event.set()
        player.gate.set()
        self._wait(player, lambda: not player._seek_worker_active)
        assert 20.0 not in player.started

    def test_an_ffmpeg_that_already_died_does_not_break_a_seek(self, monkeypatch):
        import core.video_player as vp
        player = self._player()

        def dead_kill():
            raise OSError("already gone")

        player._ffmpeg_proc = SimpleNamespace(pid=2, kill=dead_kill, poll=lambda: 1,
                                              wait=lambda timeout=None: 1)
        monkeypatch.setattr(vp, "hand_to_reaper", lambda p, paths: None)
        player._restart_video_pipe(3.0)
        self._wait(player, lambda: player.started == [3.0])


class TestHeldSeekKeyStartsFewerPipes:
    def test_the_first_request_and_one_after_a_pause_start_at_once(self):
        from core.video_player import is_seek_burst
        assert is_seek_burst(None, 10.0) is False
        assert is_seek_burst(10.0, 10.5) is False          # a separate press
        assert is_seek_burst(10.0, 10.03) is True          # key repeat

    def test_a_single_press_is_not_delayed(self):
        import time
        helper = TestSeekingDoesNotWaitAndNeverGoesBackwards()
        player = helper._player()
        start = time.monotonic()
        player._restart_video_pipe(5.0)
        helper._wait(player, lambda: player.started == [5.0])
        assert time.monotonic() - start < 0.3

    def test_a_held_key_waits_for_quiet_then_starts_only_the_last_position(self):
        import time
        helper = TestSeekingDoesNotWaitAndNeverGoesBackwards()
        player = helper._player()
        player._wait_for_quiet = player._wait_for_quiet      # the real one
        for second in range(1, 31):
            player._restart_video_pipe(float(second))
            time.sleep(0.01)
        helper._wait(player, lambda: player.started and not getattr(player, "_seek_worker_active", False))
        assert player.started[-1] == 30.0                    # the final position, exactly
        assert len(player.started) <= 3                      # not one start per repeat
        assert player.started == sorted(player.started)      # never backwards

    def test_a_long_hold_still_gets_a_picture_by_the_cap(self):
        import time
        from core import video_player
        helper = TestSeekingDoesNotWaitAndNeverGoesBackwards()
        player = helper._player()
        end = time.monotonic() + video_player.SEEK_BURST_CAP + 0.4
        n = 0
        while time.monotonic() < end:
            n += 1
            player._restart_video_pipe(float(n))
            time.sleep(0.03)
        helper._wait(player, lambda: len(player.started) >= 2)   # not frozen for the whole hold

    def test_stopping_during_the_wait_starts_nothing(self):
        import time
        helper = TestSeekingDoesNotWaitAndNeverGoesBackwards()
        player = helper._player()
        player._restart_video_pipe(1.0)
        helper._wait(player, lambda: player.started == [1.0])
        player._restart_video_pipe(2.0)                      # a burst: waiting for quiet
        player._stop_event.set()
        time.sleep(0.4)
        assert player.started == [1.0]


class TestFailedAndUnconfirmedSends:
    """Upstream tells a send that certainly did not go out ("_send_failed") from
    one that may have reached WhatsApp ("_send_unconfirmed"). The bar counts and
    announces only the first."""

    def test_the_count_ignores_unconfirmed_rows(self):
        from core.status_bar import count_failed_sends
        records = [{"_send_failed": True}, {"_send_unconfirmed": True}, {}]
        chats = {"a": {"messages": {"messages": {"records": records}}}}
        assert count_failed_sends(chats) == 1

    def _panel(self, calls):
        from types import SimpleNamespace
        from ui.conversation_panel import text_sending
        from ui.conversation_panel.text_sending import TextSendingMixin
        message = {"_local_id": "l1", "_local_pending": True}

        class Panel:
            _mark_message_not_sent = TextSendingMixin._mark_message_not_sent
            _hide_media_transfer_gauge = lambda self: None
            _render_message_line = lambda self, msg: ""
            _outgoing_virtual_messages = {}
            _sorted_messages = [message]
            messages_list = SimpleNamespace(SetItemText=lambda *a: None, RefreshItem=lambda *a: None)
            main_window = SimpleNamespace(_schedule_save=lambda *a, **k: None)
            conversation = {"remoteJid": "x"}

            def __getattr__(self, name):
                return lambda *a, **k: None

        return Panel(), message, text_sending

    def test_a_certain_failure_updates_the_bar_and_an_unconfirmed_one_does_not(self, monkeypatch):
        calls = []
        panel, message, module = self._panel(calls)
        monkeypatch.setattr(module, "send_failures_changed", lambda window: calls.append("rescan"))
        panel._mark_message_not_sent("l1", "_send_unconfirmed")
        assert message.get("_send_unconfirmed") and not message.get("_send_failed") and calls == []
        message2 = {"_local_id": "l2", "_local_pending": True}
        type(panel)._sorted_messages = [message2]
        panel._mark_message_not_sent("l2", "_send_failed")
        assert message2["_send_failed"] and calls == ["rescan"]


def test_a_failed_row_that_became_sent_or_unconfirmed_leaves_the_count_within_one_scan_interval(monkeypatch):
    """The count is rescanned every _FAILED_SCAN_SECONDS, and at once when a
    failure is marked, so a row leaving the failed state (resent and confirmed,
    or turned unconfirmed, or deleted) cannot stay counted longer than that."""
    import main_window.status_bar as module
    from tests.test_status_bar import window
    monkeypatch.setattr(module.wx, "CallAfter", lambda fn, *a: None)
    monkeypatch.setattr(module.sb, "items_of", lambda s: [{"id": "failed", "on": True}])

    class Now:
        value = 1000.0
    monkeypatch.setattr(module.time, "monotonic", lambda: Now.value)

    class Inline:
        def __init__(self, target, **k):
            self.target = target

        def start(self):
            self.target()
    monkeypatch.setattr(module.threading, "Thread", Inline)
    win = window()
    win.settings = {}
    record = {"_send_failed": True}
    win.chats = {"a": {"messages": {"messages": {"records": [record]}}}}
    win._status_bar_failed = {"at": 0.0, "count": None, "running": False}
    module.StatusBarMixin._status_bar_failed_count(win)
    assert win._status_bar_failed["count"] == 1
    record.pop("_send_failed")                     # the resend was confirmed
    record["_send_unconfirmed"] = True
    Now.value += module._FAILED_SCAN_SECONDS - 1
    module.StatusBarMixin._status_bar_failed_count(win)
    assert win._status_bar_failed["count"] == 1    # not yet scanned: bounded by the interval
    Now.value += 2
    module.StatusBarMixin._status_bar_failed_count(win)
    assert win._status_bar_failed["count"] == 0    # the interval passed: no stale count


class TestFailedCountFollowsEveryExit:
    """A failed row that is deleted, resent, or whose chat is deleted or cleared
    starts the same background recount as a new failure does."""

    def _window(self):
        from tests.test_status_bar import window
        win = window()
        win._status_bar_failed = {"at": 5.0, "count": 1, "running": False}
        win.request_status_bar_repaint = lambda: None
        win._recompute_chat_last_message = lambda *a, **k: None
        win._schedule_save = win._schedule_set_chats = lambda *a, **k: None
        return win

    def _panel(self, records, win):
        from ui.conversation_panel.message_actions import MessageActionsMixin

        class Panel:
            remove_messages_by_id = MessageActionsMixin.remove_messages_by_id
            selected_messages = set()
            _sorted_messages = []
            _all_sorted_messages = []
            _messages_offset = 0
            _unread_sep_idx = -1
            messages_list = SimpleNamespace(GetFocusedItem=lambda: -1, GetItemCount=lambda: 0)
            main_window = win
            conversation = {"remoteJid": "x", "messages": {"messages": {"records": records}}}

            def __getattr__(self, name):
                return lambda *a, **k: ""

        return Panel()

    def _remove(self, monkeypatch, records):
        import ui.conversation_panel.message_actions as module
        for name in ("retire_message_notifications", "submit_db_write", "op_delete_messages",
                     "chat_aliases", "discard_nr_pending_resend", "write_rows_deleted", "data_path"):
            monkeypatch.setattr(module, name, lambda *a, **k: None)
        win = self._window()
        self._panel(records, win).remove_messages_by_id({"f"})
        return win._status_bar_failed

    def test_removing_a_failed_row_asks_for_a_recount(self, monkeypatch):
        state = self._remove(monkeypatch, [{"key": {"id": "f"}, "_send_failed": True}])
        assert state["dirty"] is True and state["at"] == 0.0

    def test_removing_an_ordinary_row_does_not(self, monkeypatch):
        state = self._remove(monkeypatch, [{"key": {"id": "f"}}])
        assert not state.get("dirty") and state["at"] == 5.0

    def test_deleting_or_clearing_a_chat_asks_for_a_recount(self):
        from main_window.chat_actions import ChatActionsMixin as C
        win = self._window()
        win.chats = {"j": {"messages": {"messages": {"records": [{"_send_failed": True}]}}}}
        win._deleted_chats = set()
        win._forget_chat_lock = lambda jid: None
        win.__dict__.setdefault("db", None)
        win._schedule_save = win._schedule_set_chats = lambda *a, **k: None
        C.delete_chat_local(win, "j@g.us")
        assert win._status_bar_failed["dirty"] is True
        win._status_bar_failed.update(dirty=False, at=5.0)
        win.chats = {"j": {"messages": {"messages": {"records": [{"_send_failed": True}]}}}}
        C.clear_chat_messages_local(win, "j", record_cutoff=False)
        assert win._status_bar_failed["dirty"] is True

    def test_many_events_start_one_scan_at_a_time(self, monkeypatch):
        import main_window.status_bar as module
        monkeypatch.setattr(module.wx, "CallAfter", lambda fn, *a: None)
        monkeypatch.setattr(module.sb, "items_of", lambda s: [{"id": "failed", "on": True}])
        started = []

        class Held:
            def __init__(self, target, **k):
                pass

            def start(self):
                started.append(1)          # the scan never finishes during the test
        monkeypatch.setattr(module.threading, "Thread", Held)
        win = self._window()
        win.settings = {}
        win.chats = {}
        for _ in range(20):
            module.send_failures_changed(win)
            module.StatusBarMixin._status_bar_failed_count(win)
        assert len(started) == 1 and win._status_bar_failed["dirty"] is True
