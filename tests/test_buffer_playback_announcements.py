"""A voice message played from a virtual buffer key is heard from the other
program the key was pressed in, including what is said after the key has
returned: a download that fails, or a playback that fails once downloaded.

_toggle_playback() runs unbound on a stub; the download thread and
wx.CallAfter are captured and run by hand, after the key's answering flag
is down again, as they would be in the app.
"""

import types

import pytest

import ui.conversation_panel.audio_playback as playback
from main_window.shortcuts import ShortcutsMixin
from ui.conversations import ConversationsPanel


class _Speech:
    def __init__(self):
        self.said = []

    def output(self, text, **options):
        self.said.append((text, options.get("even_in_background", False)))


class _Window:
    output = ShortcutsMixin.output

    def __init__(self):
        self.speak_output = _Speech()
        self.i18n = types.SimpleNamespace(t=lambda key: key)
        self._wa_connected = True
        self._virtual_buffer_answering = False

    def handle_audio_message(self, msg):
        pass  # the download writes nothing: it failed


class _Panel:
    _toggle_playback = ConversationsPanel._toggle_playback
    _download_then_play = ConversationsPanel._download_then_play

    def __init__(self):
        self.main_window = _Window()
        self._current_audio_id = None
        self._audio_stream = None

    def _stop_audio(self):
        pass

    def _play_audio(self, *args, **kwargs):
        self.main_window.output("audio_playback_failed", interrupt=True)


@pytest.fixture
def deferred(monkeypatch):
    later = []

    class _Thread:
        def __init__(self, target, daemon, name=None):
            self.target = target

        def start(self):
            later.append(self.target)

    monkeypatch.setattr(playback.threading, "Thread", _Thread)
    monkeypatch.setattr(playback.wx, "CallAfter", lambda f, *a, **kw: later.append(
        lambda: f(*a, **kw)))

    def run_all():
        while later:
            later.pop(0)()
    return run_all


MSG = {"key": {"id": "V1"}, "messageType": "audioMessage"}


def _press(panel, from_buffer, missing_file):
    mw = panel.main_window
    mw._virtual_buffer_answering = from_buffer
    panel._toggle_playback("V1", 3, MSG, str(missing_file), ".ogg")
    mw._virtual_buffer_answering = False  # the key has returned


def test_a_failed_download_from_the_buffer_is_heard_in_the_background(deferred, tmp_path):
    panel = _Panel()
    _press(panel, True, tmp_path / "none.msv")
    deferred()
    said = panel.main_window.speak_output.said
    assert said[0] == ("downloading", True)
    assert said[-1][1] is True and said[-1][0] != "downloading"
    assert panel.main_window._virtual_buffer_answering is False


def test_from_the_window_nothing_reaches_the_background(deferred, tmp_path):
    panel = _Panel()
    _press(panel, False, tmp_path / "none.msv")
    deferred()
    assert all(not background for _text, background in panel.main_window.speak_output.said)


def test_a_playback_failure_after_the_download_is_heard_too(deferred, tmp_path):
    panel = _Panel()
    target = tmp_path / "v.msv"
    panel.main_window.handle_audio_message = lambda msg: target.write_bytes(b"x" * 64)
    _press(panel, True, target)
    deferred()
    assert panel.main_window.speak_output.said[-1] == ("audio_playback_failed", True)


def test_a_bad_file_from_the_buffer_is_announced_in_the_background(monkeypatch, tmp_path):
    queued = []
    monkeypatch.setattr(playback, "audio_executor",
                        lambda: types.SimpleNamespace(submit=queued.append))
    monkeypatch.setattr(playback.wx, "CallAfter", lambda f, *a: queued.append(lambda: f(*a)))

    def bad_file(*args, **kwargs):
        raise ValueError("not encrypted")
    monkeypatch.setattr(playback, "prepare_audio", bad_file)
    panel = _Panel()
    mw = panel.main_window
    mw.key, mw._find_api_ffmpeg = b"k", lambda: "ffmpeg"
    panel.conversation = None
    for name in ("_play_audio", "_begin_audio_prepare", "_audio_job_is_current",
                 "_deliver_audio_job", "_on_audio_prepared", "_announce_audio_failure"):
        setattr(panel, name, getattr(ConversationsPanel, name).__get__(panel))
    stored = tmp_path / "v.msv"
    stored.write_bytes(b"x")

    playback.answer_as_buffer_key(mw, panel._play_audio, "V1", 3, str(stored))
    assert mw._virtual_buffer_answering is False  # the key has returned
    while queued:
        queued.pop(0)()

    assert mw.speak_output.said == [("audio_playback_failed", True)]
    assert mw._virtual_buffer_answering is False


def test_answer_as_buffer_key_restores_the_flag_on_error():
    mw = types.SimpleNamespace(_virtual_buffer_answering=False)

    def boom():
        assert mw._virtual_buffer_answering
        raise RuntimeError

    with pytest.raises(RuntimeError):
        playback.answer_as_buffer_key(mw, boom)
    assert mw._virtual_buffer_answering is False
