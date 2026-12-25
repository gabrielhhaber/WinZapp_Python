"""CTranslate2 models on the graphics card, in a process of their own (#1386).

A process that has used CUDA keeps an NVIDIA card powered until it ends, so a
model loaded inside WinZapp.exe kept a laptop's card awake, fans running, until
WinZapp was closed, even after the model was released. On Windows a model that
goes on the card is therefore loaded in a child: WinZapp's own program started
with WORKER_FLAG (main.py hands it over before importing anything else).
Releasing the model ends the process, and the card goes back to sleep.

`RemoteWhisperModel` and `RemoteTranslator` answer the calls WinZapp makes on
faster_whisper.WhisperModel and ctranslate2.Translator, so their callers keep
one code path. Models on the processor stay in WinZapp's process.

The process plumbing is the noise reducer's (noise_worker_host.WorkerProcess
and noise_worker.serve). Audio, text and results cross its local authenticated
socket only; the child writes no log.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import weakref
from types import SimpleNamespace

from core.cuda_components import noise_worker
from core.cuda_components.noise_worker_host import WorkerError, WorkerProcess
from core.transcription import device, errors

#: The argument that makes WinZapp's executable this process.
WORKER_FLAG = "--model-worker"
#: "port:authkey-hex:device" handed over in the environment, never argv.
ENV_ADDRESS = "WINZAPP_MODEL_WORKER"

#: How long a killed child is waited for.
KILL_SECONDS = 5
#: Reading a large model from disk into the card.
LOAD_SECONDS = 600
#: One segment, or one batch of translated lines.
STEP_SECONDS = 600

# Every process still running, for stop_for_exit().
_live = weakref.WeakSet()
_live_lock = threading.Lock()
_closing = False


def isolates() -> bool:
    """Whether a model on the card goes in a child process here."""
    return sys.platform.startswith("win")


def worker_command(executable=None, frozen=None, client_dir=None) -> list:
    """WinZapp's own program with the worker flag."""
    executable = executable or sys.executable
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:
        return [executable, WORKER_FLAG]
    client_dir = client_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [executable, os.path.join(client_dir, "main.py"), WORKER_FLAG]


class Unavailable(Exception):
    """The child process could not be started; the caller loads here instead."""


class ModelProcess(WorkerProcess):
    """One child holding one model. `popen` and `listen` are replaced in tests."""

    what = "the model process"

    def __init__(self, **kwargs):
        super().__init__("cuda", **kwargs)

    def open(self, kind, directory, compute_type):
        try:
            self.launch(worker_command(), ENV_ADDRESS)
            if _closing:
                # Closing began while it started, with nothing yet to kill.
                self.stop()
                raise RuntimeError("WinZapp is closing")
        except RuntimeError as exc:
            if _closing:
                raise
            logging.warning("[model_process] could not start: %s", type(exc).__name__)
            raise Unavailable() from exc
        except Exception as exc:
            logging.warning("[model_process] could not start: %s", type(exc).__name__)
            raise Unavailable() from exc
        self.call(("load", kind, directory, compute_type,
                   list(device.cuda_library_directories())), LOAD_SECONDS)

    def call(self, request, timeout=STEP_SECONDS):
        """The child's value for `request`; raises what the child raised."""
        try:
            reply = self._ask(request, timeout)[1]
        except WorkerError as exc:
            # A native crash in CUDA ends the child, not WinZapp. Worded so that
            # classify_backend_error() offers the processor.
            raise RuntimeError(f"cuda runtime: {exc}") from exc
        if reply[0] == "raise":
            raise _rebuild(*reply[1:])
        return reply[1]

    def stop(self, quit_seconds=KILL_SECONDS):
        """Kill, not ask (the driver cleans up, and a busy child would not hear),
        then wait a bounded time: the card's memory and the program files are
        free only once the process is gone."""
        proc, self._proc = self._proc, None
        conn, self._conn = self._conn, None
        if proc is not None:
            try:
                proc.kill()
                proc.wait(quit_seconds)
            except Exception:
                pass
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _rebuild(name, message, code):
    """The child's exception, with the type name and text the callers match on."""
    if code:
        return errors.TranscriptionError(code, message)
    base = next((known for known in (MemoryError, ImportError, ValueError)
                 if known.__name__ == name), RuntimeError)
    return type(name, (base,), {})(message)


class _Remote:
    """A model living in a child. close() ends it, after the call in progress."""

    def __init__(self, kind, directory, compute_type, process_factory=ModelProcess):
        self._state = threading.Lock()
        self._busy = False
        self._retired = False
        self._process = process_factory()
        with _live_lock:
            if _closing:
                raise RuntimeError("WinZapp is closing")
            _live.add(self._process)
        try:
            self._process.open(kind, directory, compute_type)
        except BaseException:
            self._process.stop()
            raise

    def alive(self) -> bool:
        return self._process.alive()

    def close(self) -> None:
        with self._state:
            self._retired = True
            if self._busy:
                return
        self._process.stop()

    def _begin(self):
        with self._state:
            self._busy = True

    def _end(self):
        with self._state:
            self._busy = False
            retired = self._retired
        if retired:
            self._process.stop()


class _Segments:
    """The child's segment generator, pulled one at a time, so that not asking
    for the next one is all a cancellation has to do."""

    def __init__(self, model):
        self._model = model
        self._open = True

    def __iter__(self):
        return self

    def __next__(self):
        if not self._open:
            raise StopIteration
        try:
            segment = self._model._process.call(("next",))
        except BaseException:
            self.close()
            raise
        if segment is None:
            self.close()
            raise StopIteration
        start, end, text = segment
        return SimpleNamespace(start=start, end=end, text=text)

    def close(self):
        if self._open:
            self._open = False
            self._model._end()


class RemoteWhisperModel(_Remote):
    #: transcribe() takes the prepared file's path: the child reads it, so the
    #: whole waveform is not copied across.
    reads_paths = True

    def __init__(self, directory, compute_type, **kwargs):
        super().__init__("whisper", directory, compute_type, **kwargs)

    def transcribe(self, audio, **options):
        self._begin()
        try:
            info = self._process.call(("transcribe", audio, options))
        except BaseException:
            self._end()
            raise
        return _Segments(self), SimpleNamespace(**info)


class RemoteTranslator(_Remote):
    def __init__(self, directory, compute_type, **kwargs):
        super().__init__("translator", directory, compute_type, **kwargs)

    def translate_batch(self, sources, target_prefix=None, **options):
        self._begin()
        try:
            hypotheses = self._process.call(("translate", sources, target_prefix, options))
        finally:
            self._end()
        return [SimpleNamespace(hypotheses=[tokens]) for tokens in hypotheses]


def stop_for_exit() -> None:
    """Kill every model process and start no more: the child is WinZapp's own
    program, and left running an update could not copy over it."""
    global _closing
    with _live_lock:
        _closing = True
        processes = list(_live)
    for process in processes:
        process.stop()


# ── The child ────────────────────────────────────────────────────────────────


def _load(kind, directory, compute_type):
    if kind == "whisper":
        from core.transcription import faster_whisper_backend

        faster_whisper_backend._prepare_cuda(device.DEVICE_CUDA)
        model_class = faster_whisper_backend._whisper_model_class()
        return model_class(directory, device="cuda", compute_type=compute_type,
                           local_files_only=True)
    import ctranslate2

    from core.text_translation import local_engine

    if not local_engine._cuda_ready(ctranslate2):
        raise RuntimeError("CUDA is not available")
    return ctranslate2.Translator(directory, device="cuda", compute_type=compute_type)


class Worker:
    """The requests of one connection; `load` is replaced in tests."""

    def __init__(self, load=_load):
        self._load = load
        self._model = None
        self._segments = None

    def handle(self, request):
        """One request -> its answer; never raises."""
        try:
            return ("ok", ("value", self._value(request)))
        except Exception as exc:
            code = exc.code if isinstance(exc, errors.TranscriptionError) else None
            message = exc.log_line if code else str(exc)
            return ("ok", ("raise", type(exc).__name__, message, code))

    def _value(self, request):
        kind = request[0]
        if kind == "next":
            segment = next(self._segments, None)
            if segment is None:
                return None
            return (segment.start, segment.end, segment.text)
        if kind == "transcribe":
            return self._transcribe(*request[1:])
        if kind == "translate":
            sources, target_prefix, options = request[1:]
            results = self._model.translate_batch(sources, target_prefix, **options)
            return [list(result.hypotheses[0]) for result in results]
        if kind == "load":
            _kind, name, directory, compute_type, libraries = request
            for folder in libraries:
                device.register_cuda_library_directory(folder)
            self._model = self._load(name, directory, compute_type)
        return None

    def _transcribe(self, audio, options):
        from core.transcription import audio_prep

        self._segments = None
        if isinstance(audio, str):
            waveform = audio_prep.read_waveform(audio)
            audio = audio if waveform is None else waveform
        segments, info = self._model.transcribe(audio, **options)
        self._segments = iter(segments)
        return {name: getattr(info, name, None)
                for name in ("language", "language_probability", "duration")}


def main(environ=None) -> int:
    environ = os.environ if environ is None else environ
    logging.getLogger().addHandler(logging.NullHandler())
    try:
        address, key, _device = noise_worker.parse_address(environ.get(ENV_ADDRESS))
    except (ValueError, TypeError):
        return 2
    from multiprocessing.connection import Client
    try:
        conn = Client(address, authkey=key)
    except Exception:
        return 3
    try:
        return noise_worker.serve(conn, Worker())
    finally:
        conn.close()
