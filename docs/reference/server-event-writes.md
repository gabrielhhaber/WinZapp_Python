# Server-event database writes

A message delete changes memory at once and the database later
(`core/ordered_db_writes.py`), so the window thread never waits for SQLite.
Tests: `tests/test_ordered_db_writes.py`, `tests/test_batch_delete_messages.py`,
`tests/test_batch_delete_integrity.py`, `tests/test_pending_delete_reads.py`,
`tests/test_message_insert.py`, `tests/test_deleted_during_fetch.py`.

## What goes through it

| Change | Asked for by |
|---|---|
| `clear`, `delete_chat`, `delete_message` | another device |
| `delete_messages` | the person (one message or a selection), deletions mirrored from the phone, expired temporary group messages |
| `edit_events` | rows an edit event had been stored as |

`delete_messages` is one change however many ids it has. It is applied in
groups of 500 (`DELETE_CHUNK`), each its own transaction, so a message arriving
meanwhile does not wait for all of them; a group that fails is rolled back and
the whole change is run again. It names every address form of the chat
(`chat_aliases`): while it waits, a chat kept under its `@lid` can be merged into
its phone JID, and a delete naming only the first form would find nothing.

The chat row (preview, order) is saved by the debounced save, not by the delete.

## Guarantees

- **Durable.** Each change is appended to an encrypted journal
  (`server_event_journal.bin` in the account's data folder, Fernet with the
  database key, ids only, no message text) before it is queued, and marked done
  once the database has it. At start `prepare_sync` makes the writer as soon as
  the database is open and queues what is left (`start_server_event_writes`).
  Every change is a DELETE, so running one twice is harmless.
- **History added later is never erased.** An import and a merge run at start,
  with the database closed, and add nothing until what the journal still holds
  was finished and the file, read again, is empty (`core/leftover_deletes.py`).
  When it cannot be emptied they fail with their usual message. So a change found
  later was always asked for after that history was there.
- **Bounded exit.** `close(5)` stops running queued work after 5 seconds and
  returns. What is left is in the journal; nothing is dropped and nothing is
  run against the closing database. After `close()` a change is only journaled.
- **No waiting on the window thread, and nothing comes back.** A row stays
  stored until its delete is written, so every read of stored messages that is
  shown or put back in memory takes `pending_snapshot()` before reading and
  filters the result: opening a conversation and loading older messages, the
  chats loaded at start, search (one chat and all), bookmarks, starred messages
  (window and tab), the local stars scan, the calls tab, the media tab, the
  summary of a closed chat, the quote recovery and the expired messages sweep.
  The helpers are in `core/pending_delete_reads.py`; **a new reader uses them**.
  A failed change keeps its tombstone for the session
  and is retried before the next change (5 attempts per run), then at next start.
- **Order.** One writer thread, first in first out.
- **A row written late does not undo a delete.** Messages are written by another
  pool, which also downloads media, so a delete can run before the row it names
  is there. `core/message_insert.py` asks `deleted_since()` after the write and
  deletes the row again; only changes handed over after the message count, and
  the last 256 are remembered. **A new writer of message rows on another thread
  uses it** (or `delete_again_if_deleted()` after its own write). The quote
  recovery reads the stored row again before writing instead. A page fetched from
  the server has the same gap: the sync and the older messages take
  `deletes_so_far()` before asking, and leave out (`without_deleted()`) what was
  deleted while the answer was on its way.
- **Logs.** Exception type only.

## Known limits and options

- A page of messages reads as many rows more as are waiting to be deleted in
  that chat, up to 1000 (`MAX_EXTRA_ROWS`): it is read on the window's thread.
  With more than that waiting, a page can still come short or empty until the
  database has the change.
- The address forms are the ones known when the message was deleted. When the
  phone number of an `@lid` chat is learned later, the merge waits up to 30 s
  for the queue before it moves the rows (`_merge_lid_into_phone`). A delete the
  database refused, or a longer wait, still leaves the moved row in place.
- A crash before the debounced save keeps the old preview in the chat row. At
  the next start it is recomputed only if the replayed change is still waiting
  when the chats are loaded, which is not the usual case: normally the preview
  follows the next message or sync of that chat.
- What the alphas of 3.1.0.0 left in the journal before this rule is not run: they
  never ran it either, so it can be older than an import made since.
- Cleaning up media files and the backup read the database as it is: they may
  still count a message that is waiting to be deleted.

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
