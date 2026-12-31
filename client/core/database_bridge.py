"""
DatabaseBridge
==============
Synchronous bridge from wxPython (main thread / background threads) to the
async :class:`DatabaseManager`.

Design
------
A dedicated asyncio event loop runs in a background daemon thread.  Every
DatabaseManager call is dispatched to that loop via
``asyncio.run_coroutine_threadsafe()`` and blocked on from the caller's
thread, except explicitly queued presence names and UI event updates. This gives us:

- A single serialised SQLite connection (no thread-safety hacks).
- Clean async code inside DatabaseManager.
- Transparent sync wrappers for existing wxPython code.

Usage
-----
.. code-block:: python

    bridge = DatabaseBridge("messages.db", fernet_key)
    chats = bridge.get_chats()
    bridge.save_full_state(data)
    bridge.close()
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Any

from core import ui_latency
from core.database import DatabaseManager
from core.latest_metadata import LatestMetadataWrite
from core.event_writes import EventWritesMixin
from core.message_drafts import METADATA_KEY
from core.old_sticker_packs import recognise

log = logging.getLogger(__name__)

# Every synchronous DB call from wx (frequently the UI thread itself) blocks on
# this for as long as the coroutine takes.  Without a bound, a stuck coroutine
# (event-loop thread died, a write wedged behind SQLite's busy_timeout, a
# close() racing an in-flight call — see below) froze the whole app forever,
# with no way to recover short of killing the process. This is the single
# most commonly reported "WinZapp parou de responder" symptom. A bounded wait
# turns that into a logged, recoverable error instead.
_DEFAULT_CALL_TIMEOUT = 20.0
# Bulk operations (a full save_full_state/import over a large account) can
# legitimately take longer than a single read/write; give them more rope
# before giving up.
_BULK_CALL_TIMEOUT = 120.0


class DatabaseBridgeClosed(RuntimeError):
    """Raised when a call is made after close() has started."""


class DatabaseBridgeTimeout(RuntimeError):
    """Raised when a database call does not complete within its timeout.

    This does NOT mean the underlying operation failed or was rolled back —
    only that the calling thread stopped waiting for it. The operation may
    still complete on the event-loop thread afterwards.

    That is deliberate: the timeout does NOT cancel the coroutine, and must
    not start doing so. Cancelling looks like the tidier option — no stale
    write landing after the caller gave up — but it corrupts the database.
    Every batch write in DatabaseManager runs `BEGIN` ... `COMMIT` guarded by
    `except Exception: await conn.rollback()`, and asyncio.CancelledError
    derives from BaseException, so that rollback never runs. The connection
    is a single serialized one, so the half-finished transaction stays open
    and the NEXT unrelated write commits it. Measured on a real database:
    cancelling `import_from_dict(clear_first=True)` mid-flight left the old
    chats deleted and 285 of 4000 new ones committed, with no error surfaced
    anywhere. `clear_all()` fails the same way.

    Nor would cancelling buy anything today: nothing in client/ catches
    DatabaseBridgeTimeout, so no caller ever retries a timed-out write —
    the "stale write races the caller's retry" scenario it would protect
    against has no call site. If one ever appears, the fix belongs in
    database.py (roll back on BaseException, or asyncio.shield the
    transaction), and both halves have to land together.
    """


class DatabaseBridge(EventWritesMixin):
    """Synchronous wrapper around the async DatabaseManager.

    Parameters
    ----------
    db_path : str
        Path to the SQLite database file.
    key : bytes
        Fernet symmetric key.
    """

    def __init__(self, db_path: str, key: bytes):
        self._db_path = Path(db_path)
        self._key = key
        self._closing = False
        # Guards _closing and _inflight together. They used to be checked/
        # updated under two separate locks (a plain read of _closing in
        # _call(), then a *different* lock around incrementing _inflight in
        # _call_unchecked()) — a caller could read _closing as False, and
        # before it got as far as incrementing _inflight, close() could set
        # _closing, see _inflight still at 0 (nothing counted yet) and treat
        # everything as already drained, stop the loop, and then have that
        # caller's coroutine scheduled onto a loop that no longer runs —
        # timing out for a reason that has nothing to do with a slow query.
        # One lock around both makes "still open, and now counted as
        # in-flight" a single atomic step close() cannot slip through.
        self._state_lock = threading.Lock()
        # Tracks calls currently waiting on the event loop, so close() can
        # give them a moment to finish instead of yanking the loop out from
        # under them (which would otherwise strand their future forever).
        self._inflight = 0
        self._inflight_drained = threading.Event()
        self._inflight_drained.set()

        # Start background event loop
        self._loop: asyncio.AbstractEventLoop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run_loop, daemon=True, name="db-asyncio"
        )
        self._thread.start()

        # Create DatabaseManager on the event loop thread
        self._db: DatabaseManager = self._call(
            self._create_db(), timeout=_DEFAULT_CALL_TIMEOUT
        )
        self._presence_names = LatestMetadataWrite(
            lambda value: self._db.set_metadata_json("presence_pushname_map", value))
        # Unsent message drafts (core/message_drafts.py): one sealed token,
        # written the same way, so typing never waits for SQLite.
        self._drafts = LatestMetadataWrite(
            lambda value: self._db.set_metadata(METADATA_KEY, value["token"]))
        self._init_event_writes()

    # ── Loop management ──────────────────────────────────────────────────────

    def _run_loop(self) -> None:
        """Target for the background daemon thread."""
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _call(self, coro, timeout: float = _DEFAULT_CALL_TIMEOUT) -> Any:
        """Schedule *coro* on the event loop and block until done, or timeout.

        Re-raises any exception the coroutine raised. Raises
        ``DatabaseBridgeClosed`` immediately if ``close()`` has already been
        called, and ``DatabaseBridgeTimeout`` if the loop does not answer
        within *timeout* seconds — either of which the caller can catch,
        instead of the whole app (often the wx UI thread) hanging forever.
        """
        with self._state_lock:
            if self._closing:
                coro.close()  # avoid a "coroutine was never awaited" warning
                raise DatabaseBridgeClosed("DatabaseBridge is closing")
            if not self._thread.is_alive():
                coro.close()
                raise DatabaseBridgeTimeout(
                    "db-asyncio thread is not running; cannot execute query"
                )
            self._inflight += 1
            self._inflight_drained.clear()
        try:
            return self._run_scheduled(coro, timeout)
        finally:
            with self._state_lock:
                self._inflight -= 1
                if self._inflight <= 0:
                    self._inflight_drained.set()

    def _call_unchecked(self, coro, timeout: float = _DEFAULT_CALL_TIMEOUT) -> Any:
        """Like ``_call`` but skips the ``_closing`` gate.

        Used only by ``close()`` itself, whose own DB-close call must run even
        though it has already flipped ``_closing`` to True.
        """
        if not self._thread.is_alive():
            coro.close()
            raise DatabaseBridgeTimeout(
                "db-asyncio thread is not running; cannot execute query"
            )
        with self._state_lock:
            self._inflight += 1
            self._inflight_drained.clear()
        try:
            return self._run_scheduled(coro, timeout)
        finally:
            with self._state_lock:
                self._inflight -= 1
                if self._inflight <= 0:
                    self._inflight_drained.set()

    def _run_scheduled(self, coro, timeout: float) -> Any:
        """Schedule *coro* on the loop and block for the result, or timeout.

        Shared tail end of ``_call``/``_call_unchecked`` — everything about
        whether this coroutine was even allowed to be scheduled (the
        ``_closing``/``_inflight`` bookkeeping) already happened in the
        caller; this only runs it and translates a timeout.
        """
        # A UI-thread call waits behind every write queued before it on the
        # one connection, so on a slow disk this is where the window freezes.
        # Timed only there; a worker waiting freezes nothing.
        on_ui = ui_latency.on_main_thread()
        name = getattr(coro, "__qualname__", "?") if on_ui else ""
        started = time.monotonic() if on_ui else 0.0
        # _inflight already counts this call: the rest were there first, and
        # the single connection serves them before this one.
        ahead = max(0, self._inflight - 1) if on_ui else 0
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout=timeout)
        except asyncio.TimeoutError as exc:
            # Deliberately does NOT cancel the future — see
            # DatabaseBridgeTimeout's docstring for why letting the coroutine
            # run to completion is the safe option.
            log.error(
                "[DatabaseBridge] Call timed out after %.0fs (coroutine may "
                "still complete in the background): %s",
                timeout, coro,
            )
            raise DatabaseBridgeTimeout(
                f"Database call timed out after {timeout:.0f}s"
            ) from exc
        finally:
            if on_ui:
                ui_latency.ui_database_reporter.record(
                    time.monotonic() - started, name,
                    f"{ahead} other calls in flight when it started")

    async def _create_db(self) -> DatabaseManager:
        """Factory: connect a new DatabaseManager on the event loop."""
        db = DatabaseManager(str(self._db_path), self._key)
        await db.connect()
        return db

    def close(self) -> None:
        """Shut down the event loop and release the database.

        Rejects any new call the moment this starts (``_closing`` is checked,
        and ``_inflight`` incremented, atomically under ``_state_lock`` — see
        that attribute's own comment for the race two separate locks used to
        leave open), then waits briefly for calls already in flight to
        finish on their own before stopping the loop — stopping it out from
        under a pending call would otherwise leave that caller's
        ``future.result()`` blocked forever with nothing left to ever
        resolve it.
        """
        with self._state_lock:
            if self._closing:
                return
            self._closing = True

        # Give in-flight calls a chance to finish normally.
        self._inflight_drained.wait(timeout=5)

        try:
            # Bypasses the _closing gate in _call() — that gate exists to
            # reject callers *other than* close() itself, which must still be
            # able to run this one shutdown call after setting it.
            self._call_unchecked(self._close_database(), timeout=5)
        except Exception:
            pass
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except Exception:
            pass
        self._thread.join(timeout=2)

    async def _close_database(self):
        # Keep the existing bounded close wait, but never close/reopen the
        # connection ahead of an accepted name snapshot that is still running.
        await self._event_writes.flush()
        await self._presence_names.flush()
        await self._drafts.flush()
        await self._db.close()

    # ── Full-state save (replacement for save_data) ───────────────────────────

    def save_full_state(self, data: dict[str, Any], clear_first: bool = True,
                         clear_metadata: bool = True) -> None:
        """Replace all data in the database with the given dict.

        This is the SQLite equivalent of the old full-state rewrite: it
        clears all tables then re-imports everything within a single
        transaction. Uses the longer bulk timeout — a large account's full
        chat/message set can legitimately take longer than a routine call.

        clear_metadata=False preserves system_metadata (cleared_chats,
        deleted_chats, archived_chats, pinned_chats, muted_chats,
        blocked_contacts, ...) across the wipe — see
        DatabaseManager.import_from_dict()'s own docstring for when that
        matters (an F5 resync should not also discard those).
        """
        if clear_first and not clear_metadata:
            # The kept metadata may still have a newer value queued, which the
            # reset below would discard. Waited for outside it: a flush inside
            # the reset would wait on the reset itself.
            self.wait_for_event_writes(timeout=_DEFAULT_CALL_TIMEOUT)

        def operation():
            return self._db.import_from_dict(data, clear_first=clear_first, clear_metadata=clear_metadata)
        reset_operation = (lambda: self._reset_metadata_writers(operation)) if clear_metadata else operation
        coro = self._event_writes.reset(reset_operation) if clear_first else operation()
        self._call(coro, timeout=_BULK_CALL_TIMEOUT)

    def clear_all(self) -> None:
        """Delete all records from every table."""
        self._call(self._event_writes.reset(
            lambda: self._reset_metadata_writers(self._db.clear_all)), timeout=_BULK_CALL_TIMEOUT)

    def _reset_metadata_writers(self, operation):
        """Run a wipe of system_metadata behind both queued writers, so neither
        a push-name snapshot nor a draft token accepted earlier lands after it
        and brings the previous account's data back."""
        return self._presence_names.reset(lambda: self._drafts.reset(operation))

    # ── Delegated read methods ────────────────────────────────────────────────

    def get_chats(self, limit: int = 200) -> dict[str, dict]:
        return self._call(self._db.get_chats(limit), timeout=_BULK_CALL_TIMEOUT)

    def get_chat_jids(self) -> list[str]:
        return self._call(self._db.get_chat_jids())

    def update_message_star_state(self, remote_jid: str, message_id: str, state: dict) -> None:
        return self._call(self._db.update_message_star_state(remote_jid, message_id, state))

    def update_message_pin_state(self, jid, mid, pinned, timestamp, duration):
        return self._call(self._db.update_message_pin_state(jid, mid, pinned, timestamp, duration))

    def merge_message_star_states(self, remote_jid: str, messages: list[dict]) -> list[dict]:
        return self._call(self._db.merge_message_star_states(remote_jid, messages), timeout=_BULK_CALL_TIMEOUT)

    def get_message_by_id(self, remote_jid: str, message_id: str) -> dict | None:
        return self._call(self._db.get_message_by_id(remote_jid, message_id))

    def get_messages_of_types(self, message_types, limit: int = 500,
                              offset: int = 0) -> list[tuple[str, dict]]:
        return self._call(self._db.get_messages_of_types(message_types, limit, offset))

    def get_call_logs(self, limit: int = 1000) -> list[tuple[str, dict]]:
        return self._call(self._db.get_call_logs(limit))

    def get_starred_messages(self, limit: int = 2000, remote_jids=None) -> list[tuple[str, dict]]:
        return self._call(self._db.get_starred_messages(limit, remote_jids),
                          timeout=_BULK_CALL_TIMEOUT)

    def get_message_rows_page(self, before_rowid, limit: int, remote_jid: str = "") -> list:
        return self._call(self._db.get_message_rows_page(before_rowid, limit, remote_jid))

    def get_export_page(self, remote_jid: str, place, end, limit: int, others=()) -> list:
        return self._call(self._db.get_export_page(remote_jid, place, end, limit, others))

    def decrypt_message_json(self, token: str):
        """One stored row's message, decrypted on the calling thread (Fernet
        is stateless; no event-loop round trip per row of a history scan)."""
        return recognise(self._db._decrypt_json(token))

    def get_message_count(self, remote_jid: str) -> int:
        return self._call(self._db.get_message_count(remote_jid))

    def get_messages(
        self, remote_jid: str, limit: int = 200, offset: int = 0
    ) -> list[dict]:
        return self._call(self._db.get_messages(remote_jid, limit, offset))

    def get_messages_page(self, remote_jid: str, limit: int = 200) -> tuple:
        """``(newest messages, newest-first; total count)``: count and page, two waits in
        the queue, for the UI thread opening a conversation."""
        return self._call(self._db.get_messages_page(remote_jid, limit))

    def get_messages_asc(
        self, remote_jid: str, limit: int = 200, offset: int = 0
    ) -> list[dict]:
        return self._call(
            self._db.get_messages_asc(remote_jid, limit, offset)
        )

    def get_contacts(self) -> dict[str, dict]:
        return self._call(self._db.get_contacts())

    def get_lid_mappings(self) -> dict[str, str]:
        return self._call(self._db.get_lid_mappings())

    def get_unresolvable_lids(self) -> tuple[set[str], set[str]]:
        return self._call(self._db.get_unresolvable_lids())

    def get_status_updates(self) -> dict[str, list[dict]]:
        return self._call(self._db.get_status_updates())

    def export_as_dict(self) -> dict[str, Any]:
        return self._call(self._db.export_as_dict())

    # ── Delegated write methods ───────────────────────────────────────────────

    def upsert_chat(self, jid: str, data: dict) -> None:
        return self._call(self._db.upsert_chat(jid, data))

    def upsert_chats_batch(self, chats: dict[str, dict]) -> None:
        return self._call(self._db.upsert_chats_batch(chats), timeout=_BULK_CALL_TIMEOUT)

    def insert_message(self, remote_jid: str, msg: dict) -> None:
        return self._call(self._db.insert_message(remote_jid, msg))

    def persist_revoked_message(self, remote_jid: str, msg: dict, aliases=()) -> None:
        """The tombstone over every stored row of the message (core/revoked_rows.py)."""
        from core.revoked_rows import persist_revoked_message, revoke_candidate_jids
        jids = revoke_candidate_jids(self._db, remote_jid, aliases)
        return self._call(persist_revoked_message(self._db, jids, msg))

    def insert_messages_batch(
        self, remote_jid: str, msgs: list[dict]
    ) -> None:
        return self._call(
            self._db.insert_messages_batch(remote_jid, msgs),
            timeout=_BULK_CALL_TIMEOUT,
        )

    def update_message_status(
        self, remote_jid: str, message_id: str, status: int
    ) -> None:
        return self._call(
            self._db.update_message_status(remote_jid, message_id, status)
        )

    def update_message_id(
        self, remote_jid: str, old_id: str, new_id: str
    ) -> None:
        return self._call(
            self._db.update_message_id(remote_jid, old_id, new_id)
        )


    def settle_old_sticker_packs(self, remote_jids, found: dict) -> int:
        return self._call(self._db.settle_old_sticker_packs(remote_jids, found))

    def set_message_transcription(
        self, remote_jids, message_id: str, value: dict
    ) -> bool:
        return self._call(
            self._db.set_message_transcription(remote_jids, message_id, value)
        )

    def delete_message_transcription(
        self, remote_jids, message_id: str, deleted_at: float, description=None
    ) -> bool:
        return self._call(
            self._db.delete_message_transcription(
                remote_jids, message_id, deleted_at, description
            )
        )

    def clear_model_transcriptions(
        self, model_id: str, backend_id, decided_at: float
    ) -> int:
        return self._call(
            self._db.clear_model_transcriptions(model_id, backend_id, decided_at),
            timeout=_BULK_CALL_TIMEOUT,
        )

    def clear_all_transcriptions(self, decided_at: float) -> int:
        return self._call(
            self._db.clear_all_transcriptions(decided_at),
            timeout=_BULK_CALL_TIMEOUT,
        )

    def delete_chat(self, jid: str) -> None:
        return self._call(self._db.delete_chat(jid))

    def delete_contact(self, jid: str) -> None:
        return self._call(self._db.delete_contact(jid))

    def merge_or_rename_chat(self, old_jid: str, new_jid: str) -> None:
        return self._call(self._db.merge_or_rename_chat(old_jid, new_jid))

    def return_misfiled_group_messages(self) -> tuple:
        """Rows a 1:1 chat holds that belong to an old-style group (#976)."""
        from core.misfiled_group_repair import return_to_groups
        return self._call(return_to_groups(self._db), timeout=120)


    def has_message(self, remote_jid: str, message_id: str) -> bool:
        return self._call(self._db.has_message(remote_jid, message_id))

    def delete_message(self, remote_jid: str, message_id: str) -> None:
        return self._call(self._db.delete_message(remote_jid, message_id))

    def delete_messages(self, remote_jid: str, message_ids) -> None:
        return self._call(self._db.delete_messages(remote_jid, list(message_ids)))

    def delete_chat_messages(self, remote_jid: str) -> None:
        return self._call(self._db.delete_chat_messages(remote_jid))

    def delete_chat_messages_except(self, remote_jid: str, keep_message_ids) -> None:
        return self._call(self._db.delete_chat_messages_except(remote_jid, keep_message_ids))

    def delete_chat_messages_through(self, remote_jid: str, before_ts: int,
                                     delete_ids=(), keep_message_ids=()) -> None:
        return self._call(self._db.delete_chat_messages_through(
            remote_jid, before_ts, delete_ids, keep_message_ids))

    def delete_chat_through(self, jid: str, before_ts: int, delete_ids=()) -> None:
        return self._call(self._db.delete_chat_through(jid, before_ts, delete_ids))

    def upsert_contact(self, jid: str, data: dict) -> None:
        return self._call(self._db.upsert_contact(jid, data))

    def upsert_contacts_batch(self, contacts: dict[str, dict]) -> None:
        # A batch can be the whole address book (thousands of rows, one
        # statement each), so it gets the bulk bound, like upsert_chats_batch.
        return self._call(self._db.upsert_contacts_batch(contacts),
                          timeout=_BULK_CALL_TIMEOUT)

    def set_lid_mapping(self, lid_jid: str, phone_jid: str) -> None:
        return self._call(self._db.set_lid_mapping(lid_jid, phone_jid))

    def delete_lid_mapping(self, lid_jid: str) -> None:
        return self._call(self._db.delete_lid_mapping(lid_jid))

    def add_unresolvable_lid(self, jid: str) -> None:
        return self._call(self._db.add_unresolvable_lid(jid))

    def add_unresolvable_name(self, jid: str) -> None:
        return self._call(self._db.add_unresolvable_name(jid))

    def delete_unresolvable_lid(self, jid: str) -> None:
        return self._call(self._db.delete_unresolvable_lid(jid))

    def delete_unresolvable_name(self, jid: str) -> None:
        return self._call(self._db.delete_unresolvable_name(jid))

    def delete_expired_unresolvable(self, cutoff_ts: int) -> int:
        return self._call(self._db.delete_expired_unresolvable(cutoff_ts))

    def upsert_status_update(self, participant: str, msg: dict) -> None:
        return self._call(
            self._db.upsert_status_update(participant, msg)
        )

    def delete_status_update(self, message_id: str) -> int:
        return self._call(self._db.delete_status_update(message_id))

    def delete_expired_status_updates(self, cutoff_ts: int) -> int:
        return self._call(self._db.delete_expired_status_updates(cutoff_ts))

    def vacuum(self) -> None:
        """Reclaim disk space freed by deletes. Slow on a large DB — call
        rarely, from a background thread, never from the wx UI thread."""
        self._call(self._db.vacuum(), timeout=_BULK_CALL_TIMEOUT)

    # ── Metadata ──────────────────────────────────────────────────────────────

    def get_metadata(self, key: str, default: str | None = None) -> str | None:
        return self._call(self._db.get_metadata(key, default))

    def set_metadata(self, key: str, value: str) -> None:
        return self._call(self._db.set_metadata(key, value))

    def get_metadata_json(self, key: str, default: Any = None) -> Any:
        return self._call(self._db.get_metadata_json(key, default))

    def set_metadata_json(self, key: str, value: Any) -> None:
        return self._call(self._db.set_metadata_json(key, value))

    def queue_presence_names(self, names: dict[str, str]) -> None:
        """Admit a full snapshot without waiting for SQLite on the UI thread.

        One physical runner and one latest pending snapshot per bridge. Admission
        is not a durability acknowledgement. Normal close drains accepted work;
        the existing hard close budgets still apply to a permanently stuck DB.
        """
        with self._state_lock:
            if self._closing:
                raise DatabaseBridgeClosed("DatabaseBridge is closing")
            if not self._thread.is_alive():
                raise DatabaseBridgeTimeout("db-asyncio thread is not running")
            lease = self._presence_names.offer(names)
            if lease is None:
                return
            self._inflight += 1
            self._inflight_drained.clear()
        coro = self._write_presence_names(lease)
        try:
            asyncio.run_coroutine_threadsafe(coro, self._loop)
        except Exception:
            coro.close()
            self._presence_names.abort_start(lease)
            self._presence_write_finished()
            raise

    async def _write_presence_names(self, lease):
        try:
            await self._presence_names.run(lease)
        finally:
            self._presence_write_finished()

    def queue_message_drafts(self, token: str) -> None:
        """Admit the sealed drafts token ("" = none) without waiting for
        SQLite; the latest one wins. Same admission and close accounting as
        queue_presence_names()."""
        with self._state_lock:
            if self._closing:
                raise DatabaseBridgeClosed("DatabaseBridge is closing")
            if not self._thread.is_alive():
                raise DatabaseBridgeTimeout("db-asyncio thread is not running")
            lease = self._drafts.offer({"token": token})
            if lease is None:
                return
            self._inflight += 1
            self._inflight_drained.clear()
        coro = self._write_message_drafts(lease)
        try:
            asyncio.run_coroutine_threadsafe(coro, self._loop)
        except Exception:
            coro.close()
            self._drafts.abort_start(lease)
            self._presence_write_finished()
            raise

    async def _write_message_drafts(self, lease):
        try:
            await self._drafts.run(lease)
        finally:
            self._presence_write_finished()

    def _presence_write_finished(self):
        with self._state_lock:
            self._inflight -= 1
            if self._inflight <= 0:
                self._inflight_drained.set()
