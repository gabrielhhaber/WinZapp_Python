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
- ``restore()`` puts back only what failed because the database did.
- ``park()`` keeps a chat the database refused for what it holds (a name that
  cannot be encoded). Trying it again unchanged fails again, so it waits for its
  own next change or for the exit, and never uses up the retries of the others.
- ``rename()`` follows a chat that moves to another address.
- A chat is read from the live chat dict when written, so a deleted one (gone from
  it) is skipped by every round and retry: it cannot be brought back.
- One round at a time (``begin_round()``/``end_round()``).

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
        self._round = threading.Lock()
        self._asked = threading.Event()
        self._jids: set[str] = set()
        self._contacts = False
        self._parked: set[str] = set()
        self._contacts_parked = False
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

    def rename(self, old: str, new: str) -> None:
        """The chat under *old* is now (part of) the one under *new*.

        *new* is marked whether or not *old* was waiting: a round that has
        already taken *old* finds no such chat any more and skips it, and a merge
        changes the surviving chat (its unread count) anyway."""
        with self._lock:
            self._jids.discard(old)
            self._parked.discard(old)
            self._jids.add(new)

    def take(self, parked: bool = False) -> tuple[set[str], bool]:
        """Everything to write now; *parked* adds what was refused before."""
        with self._lock:
            jids, contacts = self._jids, self._contacts
            self._jids, self._contacts = set(), False
            if parked:
                jids = jids | self._parked
                contacts = contacts or self._contacts_parked
            # What is handed out is no longer parked: it is refused again, or saved.
            self._parked -= jids
            if contacts:
                self._contacts_parked = False
            return jids, contacts

    def restore(self, jids, contacts: bool = False) -> None:
        """Put back what could not be written (a newer mark is kept as it is)."""
        with self._lock:
            self._jids.update(jids)
            self._contacts = self._contacts or contacts

    def park(self, jids, contacts: bool = False) -> None:
        """Keep what was refused for its own content until it changes or the exit."""
        with self._lock:
            self._parked.update(jids)
            self._contacts_parked = self._contacts_parked or contacts

    def clear(self) -> None:
        """Forget everything: the data it belongs to no longer exists."""
        with self._lock:
            self._jids, self._contacts = set(), False
            self._parked, self._contacts_parked = set(), False
            self._failed_rounds = 0

    def pending(self) -> bool:
        with self._lock:
            return bool(self._jids or self._parked) or self._contacts or self._contacts_parked

    def unfinished(self) -> bool:
        """Something is waiting, or in the hands of a round that may still fail."""
        return self.pending() or self._round.locked()

    def begin_round(self, wait: float = 0.0) -> bool:
        """Start a save round, or say that one is running. A round refused here
        is not lost: the running one asks for another when it ends."""
        self._asked.set()                       # before trying: see end_round()
        got = self._round.acquire(timeout=wait) if wait > 0 else self._round.acquire(blocking=False)
        if got:
            self._asked.clear()
        return got

    def end_round(self) -> bool:
        """End the round. True when another was asked for meanwhile. Read after
        the release: a request that found the round running had asked before
        that, so it is always seen here."""
        self._round.release()
        asked = self._asked.is_set()
        if asked:                               # a request made since stays for its round
            self._asked.clear()
        return asked

    def round_finished(self, failed: bool, retry: bool = False) -> float | None:
        """Record how a save round ended. Returns the wait before the automatic
        retry, or None when nothing is left to retry (or the retries are used up).
        *failed* is about the database, not about a parked chat.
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


def rename_pending_save(window, old: str, new: str) -> None:
    """Call right after a chat of *window* was re-keyed from *old* to *new*."""
    dirty = getattr(window, "_dirty_chat_saves", None)
    if isinstance(dirty, DirtyChats):
        dirty.rename(old, new)
