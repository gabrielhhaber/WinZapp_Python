"""Which chats (and whether the contacts) still have to be written to the database.

A chat is "dirty" from the moment something changes it until a write of it
ends successfully. The old bookkeeping emptied the set *before* writing and only
logged a failure, so a write that failed (a locked database, a bridge timeout)
was forgotten for good: the unread count, name, archive state and last-message
preview of that chat stayed old on disk until something else happened to touch
it. This keeps the information until the write has really finished:

- ``take()`` hands out what is dirty and empties the set in one locked step, so
  a change made by another thread at that moment lands in the new set instead
  of in the one being thrown away.
- A change made *while* the write runs marks the chat again, so the older write
  finishing never clears it.
- ``restore()`` puts back only what failed.
- A chat is read from the live chat dict when written, so a deleted one (gone from
  it) is skipped by every round and retry: it cannot be brought back.

Pure and lock-protected; no wx, no database.
"""
from __future__ import annotations

import threading

#: Automatic retries after a failed write, with these waits in seconds. After the
#: last one the chats simply stay dirty: the next change to any chat, and the
#: flush at exit, write them. No endless loop against a database stuck for good.
RETRY_DELAYS = (2.0, 5.0, 15.0, 30.0, 60.0)


class DirtyChats:
    def __init__(self):
        self._lock = threading.Lock()
        self._jids: set[str] = set()
        self._contacts = False
        self._failed_rounds = 0

    def mark(self, jid: str) -> None:
        with self._lock:
            self._jids.add(jid)

    def mark_many(self, jids) -> None:
        with self._lock:
            self._jids.update(jids)

    def mark_contacts(self) -> None:
        with self._lock:
            self._contacts = True

    def take(self) -> tuple[set[str], bool]:
        with self._lock:
            jids, contacts = self._jids, self._contacts
            self._jids, self._contacts = set(), False
            return jids, contacts

    def restore(self, jids, contacts: bool = False) -> None:
        """Put back what could not be written (a newer mark is kept as it is)."""
        with self._lock:
            self._jids.update(jids)
            self._contacts = self._contacts or contacts

    def pending(self) -> bool:
        with self._lock:
            return bool(self._jids) or self._contacts

    def round_finished(self, failed: bool, retry: bool = False) -> float | None:
        """Record how a save round ended. Returns the wait before the automatic
        retry, or None when nothing is left to retry (or the retries are used up).
        Only a round that was itself a retry uses one up: ordinary traffic that
        fails against a locked database does not spend the retries meant for it."""
        with self._lock:
            if not failed:
                self._failed_rounds = 0
                return None
            if retry:
                self._failed_rounds += 1        # this retry is spent: wait for the next
            index = self._failed_rounds
            return RETRY_DELAYS[index] if index < len(RETRY_DELAYS) else None
