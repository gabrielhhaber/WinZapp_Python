"""Audio is prepared off the window's thread, and a stale job never plays.

The preparation (read, decrypt, temp file, FFmpeg) is a worker's job; the
panel's callbacks run on the window's thread. Here the worker and the
window's queue are two lists the test drains by hand, so every ordering of
"the user did something else meanwhile" can be reproduced. No FFmpeg, no BASS,
no window.
"""
import os

import pytest

from core import audio_prepare as ap
from core.audio_prepare import Cancelled, PreparedAudio, prepare_audio
from ui.conversations import ConversationsPanel
from ui.conversation_panel.audio_seek import STARTING, listen_from

OGG = b"OggS" + b"\0" * 60


@pytest.fixture(autouse=True)
def plain_decrypt(monkeypatch):
    monkeypatch.setattr(ap, "decrypt_bytes", lambda content, key: content)


def _stored(tmp_path, content=OGG, name="a.msv"):
    path = tmp_path / name
    path.write_bytes(content)
    return str(path)


@pytest.fixture
def made():
    files = []
    yield files
    for f in files:
        if os.path.exists(f):
            os.unlink(f)


# -- the pure part ---------------------------------------------------------------

@pytest.mark.parametrize("content, default, expected", [
    (b"RIFF....", ".ogg", ".wav"), (b"ID3\x04", ".ogg", ".mp3"),
    (b"\xff\xfbxx", ".ogg", ".mp3"), (b"\0\0\0\x18ftypM4A ", ".ogg", ".m4a"),
    (OGG, ".m4a", ".ogg"), (b"OggS" + b"\0" * 20 + b"OpusHead", ".m4a", ".opus"),
    (b"unknown", ".opus", ".opus"), (b"", ".ogg", ".ogg")])
def test_the_extension_comes_from_the_bytes(content, default, expected):
    assert ap.audio_temp_extension(content, default) == expected


def test_an_ordinary_voice_note_is_decrypted_and_not_converted(tmp_path, made, monkeypatch):
    monkeypatch.setattr(ap, "transcode_audio_to_wav",
                        lambda *a, **k: pytest.fail("an Ogg voice note must not run FFmpeg"))
    out = prepare_audio(_stored(tmp_path), ".ogg", b"k", lambda: "ffmpeg")
    made.append(out.path)
    assert out.ext == ".ogg" and not out.converted
    assert open(out.path, "rb").read() == OGG


def test_m4a_is_converted_and_the_source_removed(tmp_path, made, monkeypatch):
    def fake(ffmpeg, source, **kw):
        wav = source + ".wav"
        open(wav, "wb").write(b"RIFF" + b"\0" * 60)
        return wav
    monkeypatch.setattr(ap, "transcode_audio_to_wav", fake)
    out = prepare_audio(_stored(tmp_path, b"\0\0\0\x18ftypM4A " + b"\0" * 40), ".ogg", b"k",
                        lambda: "ffmpeg")
    made.append(out.path)
    assert out.converted and out.ext == ".wav" and os.path.exists(out.path)
    assert not os.path.exists(out.path[:-4])


def test_a_failed_conversion_keeps_the_original_for_bass_to_try(tmp_path, made, monkeypatch):
    monkeypatch.setattr(ap, "transcode_audio_to_wav", lambda *a, **k: None)    # also a timeout
    out = prepare_audio(_stored(tmp_path, b"\0\0\0\x18ftypM4A " + b"\0" * 40), ".ogg", b"k",
                        lambda: "ffmpeg")
    made.append(out.path)
    assert out.ext == ".m4a" and not out.converted and os.path.exists(out.path)


def test_a_bad_file_raises_before_any_temp_file_exists(tmp_path, monkeypatch):
    created = []
    monkeypatch.setattr(ap.tempfile, "NamedTemporaryFile",
                        lambda **kw: created.append(kw) or pytest.fail("no temp file expected"))

    def boom(content, key):
        raise ValueError("not encrypted")
    monkeypatch.setattr(ap, "decrypt_bytes", boom)
    with pytest.raises(ValueError):
        prepare_audio(_stored(tmp_path), ".ogg", b"k", lambda: "ffmpeg")
    assert created == []


def test_cancelling_after_the_temp_file_removes_it(tmp_path, monkeypatch):
    seen = []
    answers = iter([True, False])           # wanted before reading, not after writing
    monkeypatch.setattr(ap.tempfile, "NamedTemporaryFile", lambda **kw: _RealTemp(seen, kw))
    with pytest.raises(Cancelled):
        prepare_audio(_stored(tmp_path), ".ogg", b"k", lambda: "ffmpeg",
                      wanted=lambda: next(answers))
    assert seen and not os.path.exists(seen[0])


class _RealTemp:
    def __init__(self, seen, kw):
        import tempfile as t
        fd, self.name = t.mkstemp(suffix=kw["suffix"])
        os.close(fd)
        self._h = open(self.name, "wb")
        seen.append(self.name)

    def write(self, data):
        self._h.write(data)

    def close(self):
        self._h.close()


def test_cancelling_during_conversion_removes_both_files(tmp_path, monkeypatch):
    produced = []
    answers = iter([True, True, False])

    def fake(ffmpeg, source, **kw):
        wav = source + ".wav"
        open(wav, "wb").write(b"RIFF")
        produced.extend([source, wav])
        return wav
    monkeypatch.setattr(ap, "transcode_audio_to_wav", fake)
    with pytest.raises(Cancelled):
        prepare_audio(_stored(tmp_path, b"\0\0\0\x18ftypM4A " + b"\0" * 40), ".ogg", b"k",
                      lambda: "ffmpeg", wanted=lambda: next(answers))
    assert produced and not any(os.path.exists(p) for p in produced)


def test_the_fallback_conversion_replaces_the_file_and_can_be_cancelled(tmp_path, monkeypatch):
    src = tmp_path / "x.ogg"
    src.write_bytes(b"x")

    def fake(ffmpeg, source, **kw):
        open(source + ".wav", "wb").write(b"RIFF")
        return source + ".wav"
    monkeypatch.setattr(ap, "transcode_audio_to_wav", fake)
    wav = ap.convert_after_failed_open(lambda: "f", str(src))
    assert wav.endswith(".wav") and os.path.exists(wav) and not src.exists()
    os.unlink(wav)
    src.write_bytes(b"x")
    with pytest.raises(Cancelled):
        ap.convert_after_failed_open(lambda: "f", str(src), wanted=lambda: False)
    assert not src.exists() and not os.path.exists(str(src) + ".wav")   # nothing left in %TEMP%
    src.write_bytes(b"x")
    monkeypatch.setattr(ap, "transcode_audio_to_wav", lambda *a, **k: None)
    assert ap.convert_after_failed_open(lambda: "f", str(src)) is None


def test_discarding_a_result_removes_its_file(tmp_path):
    f = tmp_path / "t.wav"
    f.write_bytes(b"x")
    ap.discard_prepared(PreparedAudio(str(f), ".wav"))
    assert not f.exists()
    ap.discard_prepared(RuntimeError("nothing to remove"))


# -- the panel's side --------------------------------------------------------------

class _Worker:
    """The audio worker and the window's queue, drained by hand."""

    def __init__(self):
        self.jobs, self.window = [], []

    def submit(self, func):
        self.jobs.append(func)

    def run_worker(self):
        jobs, self.jobs = self.jobs, []
        for job in jobs:
            job()

    def run_window(self):
        queued, self.window = self.window, []
        for call in queued:
            call()


class _Stream:
    def __init__(self):
        self.played = 0
        self.position = None

    def play(self):
        self.played += 1

    def set_position(self, pos):
        self.position = pos

    def get_length(self):
        return 1000

    def seconds_to_bytes(self, seconds):
        return int(seconds * 10)


class _Timer:
    def Start(self, ms):
        pass

    def Stop(self):
        pass

    def IsRunning(self):
        return False


class _Main:
    key = b"k"
    _shutting_down = False

    def __init__(self):
        self.spoken = []
        self.sound_system = type("S", (), {"handle_playback_failure": lambda s: False})()
        self.i18n = type("I", (), {"t": staticmethod(lambda k: k)})()

    def output(self, text, interrupt=False):
        self.spoken.append(text)

    def _find_api_ffmpeg(self):
        return "ffmpeg"


class _Panel:
    _play_audio = ConversationsPanel._play_audio
    _toggle_playback = ConversationsPanel._toggle_playback
    _download_then_play = ConversationsPanel._download_then_play
    _begin_audio_prepare = ConversationsPanel._begin_audio_prepare
    _audio_job_is_current = ConversationsPanel._audio_job_is_current
    _deliver_audio_job = ConversationsPanel._deliver_audio_job
    _on_audio_prepared = ConversationsPanel._on_audio_prepared
    _on_audio_fallback_ready = ConversationsPanel._on_audio_fallback_ready
    _start_prepared_audio = ConversationsPanel._start_prepared_audio
    _stop_audio = ConversationsPanel._stop_audio
    _open_stream_recovering_device = ConversationsPanel._open_stream_recovering_device
    _announce_audio_failure = ConversationsPanel._announce_audio_failure

    def __init__(self, open_fails=False):
        self.main_window = _Main()
        self.conversation = {"remoteJid": "5511999999999@s.whatsapp.net"}
        self._audio_stream = self._audio_tempo_ctrl = None
        self._audio_temp_file = None
        self._current_audio_id = None
        self._audio_positions = {}
        self._audio_timer = _Timer()
        self._audio_speed_steps = [1.0]
        self._audio_speed_index = 0
        self._is_audio_playing = False
        self.opened, self.open_fails = [], open_fails
        self._voice_playback_epoch = 0

    def _open_audio_stream_from_temp_file(self):
        if self.open_fails and not self._audio_temp_file.endswith(".wav"):
            raise RuntimeError("41, unsupported file format")
        s = _Stream()
        self.opened.append((self._audio_temp_file, s))
        return s, None

    def _focused_msg_id(self):
        return None

    def _cancel_pending_chain_timers(self):
        pass

    def _release_chain_held_repaints(self):
        pass


@pytest.fixture
def worker(monkeypatch):
    from ui.conversation_panel import audio_playback
    w = _Worker()
    monkeypatch.setattr(audio_playback, "audio_executor", lambda: w)
    monkeypatch.setattr(audio_playback.wx, "CallAfter", lambda fn, *a: w.window.append(lambda: fn(*a)))
    return w


def test_pressing_enter_returns_before_anything_slow_runs(tmp_path, worker, made):
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path))
    assert panel._audio_stream is None and worker.jobs        # nothing prepared yet
    assert panel.main_window.spoken == []                     # and nothing announced
    worker.run_worker()
    worker.run_window()
    assert panel._is_audio_playing and panel.opened
    made.append(panel._audio_temp_file)


def test_a_repeated_start_of_the_same_message_is_ignored(tmp_path, worker, made):
    panel = _Panel()
    f = _stored(tmp_path)
    panel._toggle_playback("m1", 5, {}, f, ".ogg")
    panel._toggle_playback("m1", 5, {}, f, ".ogg")
    panel._toggle_playback("m1", 5, {}, f, ".ogg")
    assert len(worker.jobs) == 1
    worker.run_worker()
    worker.run_window()
    assert len(panel.opened) == 1 and panel.opened[0][1].played == 1
    made.append(panel._audio_temp_file)


def test_choosing_another_message_meanwhile_plays_only_the_last(tmp_path, worker, made):
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path, name="1.msv"))
    panel._play_audio("m2", 5, _stored(tmp_path, name="2.msv"))
    worker.run_worker()
    worker.run_window()
    assert [s.played for _, s in panel.opened] == [1] and panel._current_audio_id == "m2"
    made.append(panel._audio_temp_file)


def test_stopping_while_it_is_being_prepared_discards_the_result(tmp_path, worker):
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path))
    worker.run_worker()                          # prepared, not yet delivered
    panel._stop_audio()                          # the user moved on
    worker.run_window()
    assert panel.opened == [] and panel._audio_stream is None
    assert panel.main_window.spoken == []


def test_a_job_stopped_before_the_worker_starts_does_nothing(tmp_path, worker):
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path))
    panel._stop_audio()
    worker.run_worker()
    worker.run_window()
    assert panel.opened == [] and worker.window == []


def test_closing_the_app_discards_a_ready_result_and_its_file(tmp_path, worker):
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path))
    worker.run_worker()
    panel.main_window._shutting_down = True
    worker.run_window()
    assert panel.opened == [] and panel._audio_temp_file is None


@pytest.fixture
def broken_link(tmp_path, monkeypatch):
    """The cache file of a voice message, a link to a Save As copy now gone."""
    from core import media_link, utils
    from core.media_save import write_file_atomically
    monkeypatch.setattr(ap, "decrypt_bytes", utils.decrypt_bytes)
    copy, cache = tmp_path / "nota.ogg", tmp_path / "v1.msv"
    assert media_link.link_cache_to_saved_copy(
        str(cache), str(copy), OGG, write_file_atomically(str(copy), OGG))
    copy.unlink()
    return str(cache)


def test_a_broken_link_is_found_out_by_the_worker_and_downloaded(broken_link, worker, monkeypatch):
    """The window's thread never asks for the copy: on a network disk that is
    off the answer takes some twenty seconds, with the screen reader waiting."""
    from core import media_link
    on_worker = []
    real = media_link.read_linked

    def read(data):
        assert on_worker, "the copy was asked for on the window's thread"
        return real(data)

    monkeypatch.setattr(media_link, "read_linked", read)
    monkeypatch.setattr(media_link, "link_is_intact", lambda data: pytest.fail("asked"))
    panel = _Panel()
    fetched = []
    panel._download_then_play = lambda *args: fetched.append(args)
    msg = {"messageType": "audioMessage"}
    panel._toggle_playback("v1", 5, msg, broken_link, ".ogg")
    assert fetched == []
    on_worker.append(True)
    worker.run_worker()
    worker.run_window()
    assert [call[:5] for call in fetched] == [("v1", 5, msg, broken_link, ".ogg")]
    assert panel.main_window.spoken == [] and panel.opened == []


def test_a_link_still_broken_after_the_download_is_said_once(broken_link, worker):
    panel = _Panel()
    panel._download_then_play = lambda *args: pytest.fail("a second download")
    panel._play_audio("v1", 5, broken_link)
    worker.run_worker()
    worker.run_window()
    assert len(panel.main_window.spoken) == 1


def test_another_message_chosen_meanwhile_is_not_followed_by_a_download(broken_link, worker):
    panel = _Panel()
    panel._download_then_play = lambda *args: pytest.fail("nobody waits for it")
    panel._toggle_playback("v1", 5, {"messageType": "audioMessage"}, broken_link, ".ogg")
    worker.run_worker()
    panel._stop_audio()
    worker.run_window()
    assert panel.main_window.spoken == []


def test_a_destroyed_panel_does_not_break_the_delivery(tmp_path, worker):
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path))
    worker.run_worker()

    def gone(job, outcome):
        raise RuntimeError("wrapped C/C++ object has been deleted")
    panel._on_audio_prepared = gone
    worker.run_window()                          # must not raise


def test_a_bad_file_is_announced_once(tmp_path, worker, monkeypatch):
    def boom(content, key):
        raise ValueError("not encrypted")
    monkeypatch.setattr(ap, "decrypt_bytes", boom)
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path))
    worker.run_worker()
    worker.run_window()
    assert panel.main_window.spoken == ["audio_playback_failed"]


def test_the_fallback_after_a_failed_open_converts_off_the_window_thread(tmp_path, worker, monkeypatch, made):
    def fake(ffmpeg, source, **kw):
        open(source + ".wav", "wb").write(b"RIFF")
        return source + ".wav"
    monkeypatch.setattr(ap, "transcode_audio_to_wav", fake)
    panel = _Panel(open_fails=True)
    panel._play_audio("m1", 5, _stored(tmp_path))
    worker.run_worker()
    worker.run_window()                          # open failed: conversion queued
    assert panel.opened == [] and worker.jobs
    worker.run_worker()
    worker.run_window()
    assert panel.opened and panel.opened[0][0].endswith(".wav")
    assert panel._is_audio_playing
    made.append(panel._audio_temp_file)


def test_a_failed_fallback_conversion_is_announced(tmp_path, worker, monkeypatch):
    monkeypatch.setattr(ap, "transcode_audio_to_wav", lambda *a, **k: None)
    panel = _Panel(open_fails=True)
    panel._play_audio("m1", 5, _stored(tmp_path))
    for _ in range(2):
        worker.run_worker()
        worker.run_window()
    assert panel.main_window.spoken == ["audio_playback_failed"]
    assert not panel._is_audio_playing


def test_switching_during_the_fallback_conversion_discards_the_converted_file(tmp_path, worker, monkeypatch):
    produced = []

    def fake(ffmpeg, source, **kw):
        open(source + ".wav", "wb").write(b"RIFF")
        produced.append(source + ".wav")
        return source + ".wav"
    monkeypatch.setattr(ap, "transcode_audio_to_wav", fake)
    panel = _Panel(open_fails=True)
    panel._play_audio("m1", 5, _stored(tmp_path))
    worker.run_worker()
    worker.run_window()
    worker.run_worker()                          # converted, not yet delivered
    panel._stop_audio()
    worker.run_window()
    assert produced and not any(os.path.exists(p) for p in produced)
    assert panel.opened == []


@pytest.mark.parametrize("converts", [True, False])
def test_recording_during_the_fallback_conversion_keeps_the_voice_note_silent(
        tmp_path, worker, monkeypatch, converts):
    from ui.conversation_panel.audio_playback import pause_voice_for_recording
    produced = []

    def fake(ffmpeg, source, **kw):
        produced.append(source)
        if not converts:
            return None
        open(source + ".wav", "wb").write(b"RIFF")
        produced.append(source + ".wav")
        return source + ".wav"
    monkeypatch.setattr(ap, "transcode_audio_to_wav", fake)
    panel = _Panel(open_fails=True)
    panel._play_audio("m1", 5, _stored(tmp_path), voice_epoch=0)
    worker.run_worker()
    worker.run_window()                          # open failed: conversion queued
    worker.run_worker()
    pause_voice_for_recording(panel)
    worker.run_window()
    assert panel.opened == [] and not panel._is_audio_playing
    assert panel._audio_temp_file is None and panel._audio_preparing_id is None
    assert panel.main_window.spoken == []
    assert produced and not any(os.path.exists(p) for p in produced)


def test_audio_keeps_the_chat_it_was_requested_in(tmp_path, worker, made):
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path))
    panel.conversation = {"remoteJid": "other@g.us"}      # the user opened another chat
    worker.run_worker()
    worker.run_window()
    assert panel._audio_conv_jid == "5511999999999@s.whatsapp.net"
    made.append(panel._audio_temp_file)


def test_a_message_removed_while_it_is_prepared_never_starts(tmp_path, worker):
    from ui.conversations import ConversationsPanel as C
    panel = _Panel()
    panel._stop_playback_for_removed_messages = C._stop_playback_for_removed_messages.__get__(panel)
    panel._current_video_msg_id = None
    panel._hide_audio_controls = lambda: None
    panel._play_audio("m1", 5, _stored(tmp_path))
    worker.run_worker()
    panel._stop_playback_for_removed_messages({"m1"})
    worker.run_window()
    assert panel.opened == [] and not panel._is_audio_playing


def test_a_failure_inside_the_handler_is_logged_and_keeps_the_open_file(tmp_path, worker, caplog):
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path))
    worker.run_worker()
    original = panel._start_prepared_audio

    def boom(job):
        raise RuntimeError("handler failed")
    panel._start_prepared_audio = boom
    worker.run_window()
    assert "delivering a prepared file failed" in caplog.text
    assert panel._audio_temp_file and os.path.exists(panel._audio_temp_file)
    os.unlink(panel._audio_temp_file)


# -- a stale conversion is stopped, not waited for ---------------------------------

def test_a_cancelled_conversion_kills_its_process_quickly(tmp_path):
    import subprocess
    import sys
    import time
    from core.audio_transcode import _run_cancellable
    marker = tmp_path / "finished.txt"
    code = f"import time; time.sleep(2); open(r'{marker}', 'w').write('x')"
    stop_at = time.monotonic() + 0.4
    started = time.monotonic()
    result = _run_cancellable([sys.executable, "-c", code], timeout=60,
                              creationflags=0, cancelled=lambda: time.monotonic() > stop_at)
    assert result is None and time.monotonic() - started < 1.5
    time.sleep(2.2)
    assert not marker.exists()          # the process did not run on


def test_an_uncancelled_conversion_returns_its_output(tmp_path):
    import sys
    from core.audio_transcode import _run_cancellable
    result = _run_cancellable([sys.executable, "-c", "import sys; sys.stdout.write('ok')"],
                              timeout=30, creationflags=0, cancelled=lambda: False)
    assert result.returncode == 0 and result.stdout == b"ok"


def test_a_timeout_kills_the_process_and_raises(tmp_path):
    import subprocess
    import sys
    from core.audio_transcode import _run_cancellable
    import pytest
    with pytest.raises(subprocess.TimeoutExpired):
        _run_cancellable([sys.executable, "-c", "import time; time.sleep(30)"],
                         timeout=0.5, creationflags=0)


def test_cancelling_a_real_conversion_leaves_no_output_file(tmp_path, monkeypatch):
    import sys
    import time
    from core import audio_transcode
    source = tmp_path / "a.m4a"
    source.write_bytes(b"x")
    fake = tmp_path / ("ffmpeg.bat")
    fake.write_text("@echo off\r\n", encoding="utf-8")
    real = audio_transcode._run_cancellable

    def slow(command, timeout, creationflags, cancelled=None):
        open(command[-1], "wb").write(b"partial")
        return real([sys.executable, "-c", "import time; time.sleep(5)"], timeout,
                    creationflags, cancelled)
    monkeypatch.setattr(audio_transcode, "_run_cancellable", slow)
    stop_at = time.monotonic() + 0.3
    out = audio_transcode.transcode_audio_to_wav(
        str(fake), str(source), cancelled=lambda: time.monotonic() > stop_at)
    assert out is None and not os.path.exists(str(source) + ".wav")


# -- lifecycle: repeated plays leave nothing behind ----------------------------------

def test_two_hundred_plays_and_stops_leave_no_temp_file_and_no_pending_job(tmp_path, worker, monkeypatch):
    import tempfile
    created = []
    real = tempfile.NamedTemporaryFile

    def tracking(**kw):
        handle = real(**kw)
        created.append(handle.name)
        return handle
    monkeypatch.setattr(ap.tempfile, "NamedTemporaryFile", tracking)
    panel = _Panel()
    f = _stored(tmp_path)
    for n in range(200):
        panel._play_audio(f"m{n}", 5, f)
        if n % 3 == 0:
            worker.run_worker()
            worker.run_window()
        panel._stop_audio()                     # stop, switch or close at any point
        worker.run_worker()
        worker.run_window()
    assert panel.opened == [] or all(s.played <= 1 for _, s in panel.opened)
    leftovers = [p for p in created if os.path.exists(p)]
    assert leftovers == [] and worker.jobs == [] and worker.window == []
    assert panel._audio_preparing_id is None


def test_any_error_in_the_handler_frees_the_message_to_be_started_again(tmp_path, worker):
    panel = _Panel()
    panel._play_audio("m1", 5, _stored(tmp_path))
    assert panel._audio_preparing_id == "m1"
    worker.run_worker()

    def boom(job, outcome):
        raise ValueError("not a RuntimeError")
    panel._on_audio_prepared = boom
    worker.run_window()
    assert panel._audio_preparing_id is None


def test_listen_from_starts_an_unloaded_message_at_that_second(tmp_path, worker, made):
    """Issue 1377: the second asked for is applied once the stream exists, and
    wins over the position the message was left at."""
    panel = _Panel()
    f = _stored(tmp_path)
    panel._audio_positions["m1"] = 400
    panel._toggle_audio_message_playback = (
        lambda msg: panel._toggle_playback("m1", 90, msg, f, ".ogg"))
    assert listen_from(panel, {"key": {"id": "m1"}}, 61.4) == STARTING
    worker.run_worker()
    worker.run_window()
    stream = panel.opened[0][1]
    assert stream.position == 614 and stream.played == 1
    made.append(panel._audio_temp_file)


def test_a_newer_playback_request_drops_the_second_asked_for(tmp_path, worker, made):
    panel = _Panel()
    panel._toggle_audio_message_playback = lambda msg: None      # e.g. offline
    listen_from(panel, {"key": {"id": "m1"}}, 61.4)
    panel._toggle_playback("m1", 90, {}, _stored(tmp_path), ".ogg")
    worker.run_worker()
    worker.run_window()
    assert panel.opened[0][1].position is None
    made.append(panel._audio_temp_file)
