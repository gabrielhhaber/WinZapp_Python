"""One phrase through PhraseTranscriber, with a fake run in place of Whisper.

The engine's tests use a fake transcriber, so without these nothing checked
that a phrase reaches the run and that its result comes back.
"""

from core.call_captions_transcriber import PhraseTranscriber


class _Result:
    is_empty = False
    text = "hello there"


class _Run:
    def __init__(self, settings, chunks=(), rate=16000, channels=1, **kwargs):
        self.chunks = list(chunks)
        self.on_finished = kwargs.get("on_finished")

    def preflight(self):
        pass

    def start(self):
        self.on_finished(_Result(), None)

    def join(self):
        pass


def test_a_phrase_is_transcribed():
    transcriber = PhraseTranscriber({}, make_run=_Run)
    assert transcriber.transcribe(b"\0\0" * 1600) == "hello there"


def test_preflight_needs_no_callback():
    PhraseTranscriber({}, make_run=_Run).preflight()
