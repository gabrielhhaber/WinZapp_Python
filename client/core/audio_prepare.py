"""Getting a voice message or audio file ready to play, off the window's thread.

Reading the stored file, decrypting it, writing the temporary copy BASS opens
and, for MP4/M4A or a codec BASS rejects, running FFmpeg (up to a minute)
used to happen inside the handler of the Enter key: the window, and the
screen reader with it, stood still for as long as that took. These functions
do that work on a worker thread and know nothing about wx or BASS.

``wanted`` is asked between the steps; once it says no (another message was
chosen, the conversation closed), the temporary files made so far are removed
and ``Cancelled`` is raised, so an abandoned preparation leaves nothing behind.
"""
import logging
import os
import tempfile
from dataclasses import dataclass

from core.audio_sniff import audio_temp_extension
from core.audio_transcode import transcode_audio_to_wav
from core.utils import decrypt_bytes


class Cancelled(Exception):
    """The playback this preparation was for is no longer wanted."""


@dataclass
class PreparedAudio:
    path: str
    ext: str
    converted: bool = False    # already a PCM WAV made by FFmpeg


def _remove(path):
    if path:
        try:
            os.unlink(path)
        except OSError:
            pass


def prepare_audio(file_path, default_ext, key, find_ffmpeg, wanted=lambda: True) -> PreparedAudio:
    """Decrypt *file_path* to a temporary file; convert MP4/M4A to WAV."""
    if not wanted():
        raise Cancelled()
    with open(file_path, "rb") as handle:
        content = decrypt_bytes(handle.read(), key)
    ext = audio_temp_extension(content, default_ext)
    tmp = tempfile.NamedTemporaryFile(prefix="winzapp-audio-", suffix=ext, delete=False)
    try:
        tmp.write(content)
        tmp.close()
        if not wanted():
            raise Cancelled()
        if ext != ".m4a":
            return PreparedAudio(tmp.name, ext)
        wav = transcode_audio_to_wav(find_ffmpeg(), tmp.name, cancelled=lambda: not wanted())
        if not wanted():
            _remove(wav)
            raise Cancelled()
        if wav:
            _remove(tmp.name)
            return PreparedAudio(wav, ".wav", converted=True)
        logging.warning("[UI Audio Playback] MP4/M4A audio could not be converted; "
                        "BASS playback may be unavailable")
        return PreparedAudio(tmp.name, ext)
    except BaseException:
        # Cancelled, or anything else: no half-made file is left behind.
        try:
            tmp.close()
        except Exception:
            pass
        _remove(tmp.name)
        raise


def convert_after_failed_open(find_ffmpeg, path, wanted=lambda: True):
    """The FFmpeg WAV fallback for a file BASS refused. The new path (the old
    file is removed), or None if it could not be converted."""
    wav = transcode_audio_to_wav(find_ffmpeg(), path, cancelled=lambda: not wanted())
    if not wanted():
        # Stopped while FFmpeg ran: the window's thread could not delete the
        # original while FFmpeg held it, so it is removed here, with the result.
        _remove(wav)
        _remove(path)
        raise Cancelled()
    if wav is None:
        return None
    _remove(path)
    return wav


def discard_prepared(outcome) -> None:
    """Remove the temporary file of a result nobody is going to play."""
    if isinstance(outcome, PreparedAudio):
        _remove(outcome.path)
    elif isinstance(outcome, str):
        _remove(outcome)


_EXECUTOR = None


def audio_executor():
    """One worker for all audio preparation: jobs queue behind each other and a
    job whose playback was abandoned ends at its first ``wanted()`` check."""
    global _EXECUTOR
    if _EXECUTOR is None:
        from concurrent.futures import ThreadPoolExecutor
        _EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audio-prepare")
    return _EXECUTOR
