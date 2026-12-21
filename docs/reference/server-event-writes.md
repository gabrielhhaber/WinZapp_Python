# Server-event database writes

A chat cleared or a message deleted on another device changes memory at once
and the database later (`core/ordered_db_writes.py`), so the window thread never
waits for SQLite. Tests: `tests/test_ordered_db_writes.py`.

## Guarantees

- **Durable.** Each change is appended to an encrypted journal
  (`server_event_journal.bin` in the account's data folder, Fernet with the
  database key, ids only, no message text) before it is queued, and marked done
  once the database has it. At start `prepare_sync` queues what is left.
  Every change is a DELETE, so running one twice is harmless.
- **Bounded exit.** `close(5)` stops running queued work after 5 seconds and
  returns. What is left is in the journal; nothing is dropped and nothing is
  run against the closing database. After `close()` a change is only journaled.
- **No waiting on the window thread.** Reads that fill memory take
  `pending_snapshot()` before reading and pass the result through
  `hide_pending_deletes()`. A failed change keeps its tombstone for the session
  and is retried before the next change (5 attempts per run), then at next start.
- **Order.** One writer thread, first in first out.
- **Logs.** Exception type only.

## Known limits and options

- A crash (not an orderly exit) after the append but before the write is
  covered by the journal; a power cut before the OS flushes the journal is not
  (no fsync, to keep the append cheap).
- Rows of a cleared chat that are not in memory and carry exactly the cutoff's
  timestamp stay. Deleting them safely needs to tell them from a message that
  arrived after the event. Options: (1) a rowid watermark taken when the event
  arrives (no schema change, needs the bridge to track the last inserted rowid;
  recommended later); (2) an `inserted_at` column (schema change); (3) leave
  them, which is the current, conservative choice. Reads additionally honour
  `cleared_chats` in settings.
- The conversation's `total` (message count) is read from the database and can
  count a row a queued change is about to remove until it is written.
