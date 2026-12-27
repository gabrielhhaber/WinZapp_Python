"""The files the clipboard names, read again only when the clipboard changed.

The storage manager must not remove a copy folder the clipboard still holds,
and the clipboard may change while a removal runs. Reading it costs a call on
the interface thread; asking whether it changed costs one cheap system call
that touches no window. `ClipboardAnswers` therefore keeps the last answer and
reads again only when the system's clipboard change counter moved. Without a
counter (macOS and Linux here) there is no reliable way to know, so the answer
is unknown and the caller keeps the copy. An answer that could not be obtained
is None as well.
"""
from __future__ import annotations

import os


def clipboard_sequence():
    """The system's clipboard change counter, or None when there is none."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        value = int(ctypes.windll.user32.GetClipboardSequenceNumber())
    except (AttributeError, OSError, ValueError):
        return None
    return value or None          # 0: no access to the window station


class ClipboardAnswers:
    """Where the system has no change counter the answer is None (unknown), so
    the caller keeps the copy: the start-up sweep still reads the clipboard
    itself for those."""

    def __init__(self, read, sequence=clipboard_sequence):
        self._read, self._sequence = read, sequence
        self._value, self._seen = None, None
        self._failed_at = None

    def __call__(self):
        before = self._sequence()
        if before is None:
            return None
        if before == self._seen:
            return self._value
        if before == self._failed_at:
            return None            # failed for this very state: do not wait again
        value = self._read()
        if value is None:
            self._failed_at = before
            return None
        # `before`, not a later number: a change during the read is noticed
        # at the next call.
        self._value, self._seen = value, before
        return value
