"""Plaintext a crashed run left in %TEMP%, removed at the next start.

A transcription writes the decrypted voice note, its converted WAV and
whisper.cpp's output into the system temp folder under random names, and
deletes them when it ends. A process killed in the middle (a crash, a power
cut, Task Manager) never gets to, and %TEMP% is not a private place. The day
of grace is what keeps this from touching a run another WinZapp account on
the same machine is in the middle of: a transcription of a long recording on a
slow machine outlasts an hour, and what a live run still holds open is left by
the delete's own refusal, not by guesswork about its age.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time

from core import clipboard_files

#: What message_audio, audio_prep and whisper_cpp_backend name their temporaries.
PREFIXES = ("winzapp-audio-", "winzapp-transcribe-", "winzapp-whisper-",
            # The download of a status being transcribed (statuses.TEMP_PREFIX).
            "winzapp-status-",
            # The folder an external-viewer open stages a file in (core.external_open).
            "winzapp-open-",
            # The WAV of a dictation (dictation_run.TEMP_PREFIX).
            "winzapp-dictation-",
            # A decrypted video message made to be played (media_files.VIDEO_TEMP_PREFIX).
            "winzapp-video-",
            # The hardware probe process's answer (probe_worker.TEMP_PREFIX).
            "winzapp-hwprobe-")

#: A decrypted file staged for the clipboard, and a pasted image
#: (core.clipboard_files). Swept with extra care, see below.
CLIPBOARD_PREFIXES = (clipboard_files.COPY_PREFIX, clipboard_files.LEGACY_COPY_PREFIX,
                      clipboard_files.PASTE_PREFIX)

#: Staged copies and pasted images outlive a day on purpose: the clipboard, or a
#: message being written, may still use them.
LONG_LIVED_SECONDS = 7 * 24 * 3600
COPY_PREFIXES = (clipboard_files.COPY_PREFIX, clipboard_files.LEGACY_COPY_PREFIX)

MAX_AGE_SECONDS = 24 * 3600


def _remove_tree(path) -> bool:
    """rmtree that goes on past a locked file; False if anything stayed.

    Whatever could be deleted is, so a run that holds one file open does not
    keep its siblings' plaintext alive; the entry is not counted as removed and
    the next start tries it again.
    """
    failures = []

    def _skip(_function, _path, exc):
        failures.append(type(exc).__name__)

    shutil.rmtree(path, onexc=_skip)
    if failures:
        logging.warning(
            "[transcription] a stale temporary folder is partly locked (%s)", failures[0]
        )
    return not failures


def sweep_stale_temporaries(temp_dir=None, now=None, max_age_seconds=MAX_AGE_SECONDS,
                            clipboard_paths=None) -> int:
    """Delete this package's temporaries older than `max_age_seconds`.

    Returns how many entries went. Never raises, and logs counts only: a
    temporary's name is random, but nothing else about it is worth saying.

    `clipboard_paths` is what the clipboard names now (clipboard_files.
    files_on_clipboard), or a function that returns it: the function is called
    only once a copy folder old enough to go has been found, so a start-up with
    nothing to clean never touches the clipboard (reading it can wait on the
    program that owns it). A copy folder is only ever removed when the answer is
    known and the folder is not on it; None (unknown) leaves every copy folder
    alone.
    """
    removed = 0
    on_clipboard = []                      # [answer] once asked, at most once
    try:
        root = temp_dir or tempfile.gettempdir()
        now = time.time() if now is None else now
        names = os.listdir(root)
    except OSError:
        return 0
    for name in names:
        if not name.startswith(PREFIXES + CLIPBOARD_PREFIXES):
            continue
        path = os.path.join(root, name)
        limit = (max(max_age_seconds, LONG_LIVED_SECONDS)
                 if name.startswith(CLIPBOARD_PREFIXES) else max_age_seconds)
        try:
            info = os.stat(path)
            # A file only read lately (atime) is as recent as one written.
            if now - max(info.st_mtime, info.st_atime) < limit:
                continue
            if name.startswith(COPY_PREFIXES):
                if not on_clipboard:
                    on_clipboard.append(clipboard_paths() if callable(clipboard_paths)
                                        else clipboard_paths)
                held = on_clipboard[0]
                if held is None or clipboard_files.names_inside(path, held):
                    continue
            if os.path.isdir(path) and not os.path.islink(path):
                if not _remove_tree(path):
                    continue
            else:
                os.remove(path)
            removed += 1
        except OSError as exc:
            logging.warning(
                "[transcription] could not remove a stale temporary (%s)",
                type(exc).__name__,
            )
    if removed:
        logging.info("[transcription] removed %d stale temporary file(s)", removed)
    return removed


def sweep_at_startup(**kwargs) -> int:
    """The start-up sweep: the clipboard is read (once, and only when an old
    copy folder is found) so a folder it still names is never removed."""
    return sweep_stale_temporaries(clipboard_paths=clipboard_files.files_on_clipboard, **kwargs)
