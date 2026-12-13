"""Writing an account's settings.json.

Pure file work, no wx. The callers (main_window/settings.py) hold the lock
that keeps two writers of one process apart.
"""

import json
import logging
import os
import shutil
import uuid


def serialize(settings) -> str:
    """The file text of *settings*, taken as one consistent snapshot.

    Other threads change the dict while it is being saved. json.dumps (indent
    included) runs in the C encoder, which does not release the GIL over plain
    dicts and lists, so it cannot see a dict change size half-way. json.dump
    iterates in Python and can.
    """
    return json.dumps(settings, indent=4)


#: path -> (text, stat key) of the last write of this process.
_written: dict = {}


def _stat_key(path):
    st = os.stat(path)
    return st.st_mtime_ns, st.st_size, st.st_ino


def write_if_changed(path: str, text: str) -> bool:
    """Atomically replace *path* with *text*; False if it already holds it.

    "Already holds it" means: this process wrote exactly that text and the file
    has not been touched since. The file is deliberately not read back: opening
    it just after a write made the next replace take 12 ms instead of 4 (measured
    on Windows with real-time scanning on).
    """
    last = _written.get(path)
    if last is not None and last[0] == text:
        try:
            if _stat_key(path) == last[1]:
                return False
        except OSError:
            pass  # gone: write it again
    _written.pop(path, None)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    try:
        _written[path] = (text, _stat_key(path))
    except OSError:
        pass
    return True


def keep_unreadable_copy(path: str) -> None:
    """Keep a settings file that could not be parsed, before the defaults
    overwrite it, so the person's choices can still be recovered."""
    try:
        shutil.copy2(path, path + ".corrupt")
    except OSError as exc:
        # Not the exception itself: its message holds the Windows user name.
        logging.warning("[settings] could not keep a copy of the unreadable settings file: "
                        "%s errno=%s", type(exc).__name__, exc.errno)
