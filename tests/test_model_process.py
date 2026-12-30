"""Models on the card run apart, and releasing one ends its process (#1386)."""

import sys
import threading
from types import SimpleNamespace

import pytest

from core import model_process
from core.cuda_components import noise_worker, noise_worker_host
from core.text_translation import local_engine
from core.transcription import errors, faster_whisper_backend as fw


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(model_process, "_closing", False)


class _Model:
    def __init__(self, fail=None):
        self.fail = fail

    def transcribe(self, audio, **options):
        if self.fail:
            raise self.fail
        segments = (SimpleNamespace(start=i, end=i + 1, text=f"part {i}") for i in range(2))
        return segments, SimpleNamespace(language="pt", language_probability=0.9, duration=2.0)

    def translate_batch(self, sources, target_prefix=None, **options):
        return [SimpleNamespace(hypotheses=[list(reversed(tokens))]) for tokens in sources]


class _Child:
    """A process that is a thread running the real child loop."""

    def __init__(self, command, env=None, load=None, **_kwargs):
        assert command[-1] == model_process.WORKER_FLAG
        address, key, _device = noise_worker.parse_address(env[model_process.ENV_ADDRESS])
        self.ended = threading.Event()

        def run():
            from multiprocessing.connection import Client
            try:
                conn = Client(address, authkey=key)
            except OSError:             # killed before it connected: nobody listens
                self.ended.set()
                return
            try:
                noise_worker.serve(conn, model_process.Worker(load))
            except OSError:
                pass
            finally:
                conn.close()
                self.ended.set()

        threading.Thread(target=run, daemon=True).start()

    def poll(self):
        return 0 if self.ended.is_set() else None

    def wait(self, timeout=None):
        self.ended.wait(timeout)

    def kill(self):
        self.ended.set()


def _factory(model, children):
    def popen(command, **kwargs):
        children.append(_Child(command, load=lambda *_args: model, **kwargs))
        return children[-1]
    return lambda: model_process.ModelProcess(popen=popen)


def test_segments_cross_and_closing_ends_the_process():
    children = []
    model = model_process.RemoteWhisperModel(
        "dir", "float16", process_factory=_factory(_Model(), children))

    segments, info = model.transcribe("audio.wav", language=None)

    assert [s.text for s in segments] == ["part 0", "part 1"]
    assert info.language == "pt" and model.alive()
    model.close()
    assert not model.alive()


def test_a_model_closed_while_in_use_ends_after_the_stream():
    model = model_process.RemoteWhisperModel(
        "dir", "float16", process_factory=_factory(_Model(), []))
    segments, _info = model.transcribe("audio.wav")
    next(segments)

    model.close()
    assert model.alive()

    segments.close()                    # what a cancellation does
    assert not model.alive()


@pytest.mark.parametrize("failure, code", [
    (RuntimeError("CUDA failed with error out of memory"), errors.INSUFFICIENT_VRAM),
    (MemoryError("x"), errors.INSUFFICIENT_RAM),
    (errors.TranscriptionError(errors.BACKEND_MISSING, "no dll"), errors.BACKEND_MISSING),
])
def test_what_the_child_raised_is_understood_here(failure, code):
    model = model_process.RemoteWhisperModel(
        "dir", "float16", process_factory=_factory(_Model(fail=failure), []))

    with pytest.raises(Exception) as raised:
        model.transcribe("audio.wav")

    caught = raised.value
    if not isinstance(caught, errors.TranscriptionError):
        caught = fw.classify_backend_error(caught, "cpu")
    assert caught.code == code
    model.close()


def test_a_crashed_child_offers_the_processor():
    children = []
    model = model_process.RemoteWhisperModel(
        "dir", "float16", process_factory=_factory(_Model(), children))
    model._process._conn.close()

    with pytest.raises(Exception) as raised:
        model._process.call(("next",))

    assert fw.classify_backend_error(raised.value, "cuda").code == errors.CUDA_UNAVAILABLE
    assert not model.alive()


def test_translations_cross():
    translator = model_process.RemoteTranslator(
        "dir", "float16", process_factory=_factory(_Model(), []))

    results = translator.translate_batch([["a", "b"]], None, beam_size=4)

    assert results[0].hypotheses[0] == ["b", "a"]
    translator.close()


def test_a_child_that_cannot_start_says_so():
    def popen(*_args, **_kwargs):
        raise OSError("blocked")

    with pytest.raises(model_process.Unavailable):
        model_process.RemoteWhisperModel(
            "dir", "float16",
            process_factory=lambda: model_process.ModelProcess(popen=popen))


def test_closing_winzapp_kills_the_models_and_starts_no_more():
    factory = _factory(_Model(), [])
    model = model_process.RemoteWhisperModel("dir", "float16", process_factory=factory)

    model_process.stop_for_exit()

    assert not model.alive()
    with pytest.raises(RuntimeError):
        model_process.RemoteWhisperModel("dir", "float16", process_factory=factory)


class _Remote:
    reads_paths = True

    def __init__(self):
        self.closed = False

    def alive(self):
        return not self.closed

    def close(self):
        self.closed = True

    def translate_batch(self, *_args, **_kwargs):
        return []


def test_releasing_the_backend_closes_the_child_model(monkeypatch):
    remote = _Remote()
    monkeypatch.setattr(model_process, "isolates", lambda: True)
    monkeypatch.setattr(model_process, "RemoteWhisperModel", lambda *_args: remote)
    monkeypatch.setattr(fw, "_prepare_cuda", lambda _d: pytest.fail("CUDA touched here"))
    backend = fw.FasterWhisperBackend()

    backend._model = backend._open_model("dir", "cuda", "float16")
    backend.release()

    assert remote.closed


def test_translation_on_the_card_never_asks_about_cuda_here(monkeypatch):
    remote = _Remote()
    monkeypatch.setattr(model_process, "isolates", lambda: True)
    monkeypatch.setattr(model_process, "RemoteTranslator", lambda *_args: remote)
    monkeypatch.setattr(local_engine, "_cuda_ready",
                        lambda _c: pytest.fail("CUDA touched here"))
    monkeypatch.setattr(local_engine, "_card_seen", lambda: True)
    monkeypatch.setattr(local_engine, "_HFTokenizer", lambda _path: object())
    model = SimpleNamespace(tokenizer_file="tokenizer.json", id="m")

    translator, _tokenizer, used = local_engine._open(model, "dir", "cuda")
    assert translator is remote and used == "cuda"

    monkeypatch.setattr(local_engine, "_loaded", (("dir", "cuda"), remote, None))
    monkeypatch.setattr(local_engine, "_idle_timer", None)
    local_engine.unload()
    assert remote.closed


def test_without_a_child_the_next_precision_is_still_tried(monkeypatch):
    def unavailable(*_args):
        raise model_process.Unavailable()

    def translator(_directory, device="cpu", compute_type="", **_kwargs):
        if compute_type == "int8_float16":
            raise RuntimeError("int8 not supported")
        return compute_type

    monkeypatch.setattr(model_process, "isolates", lambda: True)
    monkeypatch.setattr(model_process, "RemoteTranslator", unavailable)
    monkeypatch.setattr(local_engine, "_card_seen", lambda: True)
    monkeypatch.setattr(local_engine, "_cuda_ready", lambda _c: True)
    monkeypatch.setattr(local_engine, "_HFTokenizer", lambda _path: object())
    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(Translator=translator))
    model = SimpleNamespace(tokenizer_file="tokenizer.json", id="m")

    assert local_engine._open(model, "dir", "cuda")[0] == "float16"


def test_no_card_seen_starts_no_child(monkeypatch):
    monkeypatch.setattr(model_process, "isolates", lambda: True)
    monkeypatch.setattr(model_process, "RemoteTranslator",
                        lambda *_args: pytest.fail("started a child"))
    monkeypatch.setattr(local_engine, "_card_seen", lambda: False)
    monkeypatch.setattr(local_engine, "_HFTokenizer", lambda _path: object())
    monkeypatch.setitem(sys.modules, "ctranslate2",
                        SimpleNamespace(Translator=lambda *_a, **_k: "processor"))
    model = SimpleNamespace(tokenizer_file="tokenizer.json", id="m")

    assert local_engine._open(model, "dir", "cuda")[::2] == ("processor", "cpu")


def test_closing_while_a_child_starts_kills_it(monkeypatch):
    children = []

    def popen(command, **kwargs):
        children.append(_Child(command, load=lambda *_args: _Model(), **kwargs))
        monkeypatch.setattr(model_process, "_closing", True)
        return children[-1]

    with pytest.raises(RuntimeError, match="closing"):
        model_process.RemoteWhisperModel(
            "dir", "float16",
            process_factory=lambda: model_process.ModelProcess(popen=popen))

    assert children[0].ended.is_set()


def test_a_frozen_build_is_its_own_model_worker():
    assert model_process.worker_command("WinZapp.exe", frozen=True) == [
        "WinZapp.exe", model_process.WORKER_FLAG]


def test_main_py_really_answers_as_the_model_worker():
    """The real command: main.py hands over before building anything."""
    process = model_process.ModelProcess()
    process.launch(model_process.worker_command(), model_process.ENV_ADDRESS)
    try:
        assert process.call(("unknown",)) is None
    finally:
        process.stop()
