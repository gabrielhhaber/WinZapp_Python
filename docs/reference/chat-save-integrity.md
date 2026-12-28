# Saving the chat list: a chat is saved only when its write finished

`_schedule_save()` marks a chat as dirty and starts a 0.15 s debounce timer;
`_do_save()` then writes the dirty chats with `upsert_chat()` (and the contacts
with `upsert_contacts_batch()`). What that writes is the chat row: unread count,
name, archive state, chat type, last-message preview and time. The messages
themselves are written when they arrive (`insert_message`, the ordered write
queue), not by this path.

Before, `_do_save()` emptied the dirty set first and only logged a failed write,
so one failed write (a locked database, a bridge timeout) lost the information
that the chat still had to be saved. It also swapped the set non-atomically, so
a chat marked by another thread at that instant could be dropped.

Now (`core/dirty_chats.py`, `_do_save`):

- `take()` hands out and empties the set in one locked step; a mark made at that
  moment lands in the new set.
- A chat is read from `self.chats` when it is written, so a retry always writes
  the newest content and a chat deleted meanwhile (gone from `self.chats`) is
  skipped, never resurrected.
- One round runs at a time (`begin_round`/`end_round`). A timer that finds one
  running leaves its marks to it, and that round arms another when it ends.
- An ordinary request always replaces the pending timer, so a burst (a history
  sync) is one round after its last change. Only a retry gives way to a timer
  that is due sooner.
- A change made while a write runs marks the chat again, so the older write
  finishing never clears it.
- Only what failed is put back. When the database failed (locked, timed out, disk
  full: `_database_failed`), the round stops, `restore()` keeps the rest and a
  retry is armed after 2, 5, 15, 30 and 60 s. After that the chats simply stay
  dirty: the next change to any chat and the flush at exit write them. No endless
  loop. A closed bridge and a program that is leaving arm no retry.
- When the database works and refuses one chat for what it holds (a name with half
  an emoji cannot be encoded), that chat is parked (`park()`): it is written at its
  own next change or at exit, and neither stops the round nor uses up the retries.
- A chat that moves to another address (`@lid` to number, `@c.us`, the two Brazilian
  forms) takes its mark along: `rename_pending_save()` after each re-key in
  `deduplicate_chats()` and `_merge_lid_into_phone()`.
- `_recompute_chat_last_message()` and a remote delete write the row themselves;
  when that fails they mark the chat here. The row writes of the history import and
  the per-chat sync keep their own recovery (a full save, the chat queried again).
- `clear_local_data()` (logout, account switch, F5) cancels the timer and empties
  the set, so nothing waiting or retrying can write the old data back.
- `_flush_pending_debounced_saves()` also writes when something is still owed and no
  timer is left. If a round is running it waits for it, up to 6 s
  (`FLUSH_ROUND_WAIT_SECONDS`, longer than the 5 s SQLite itself waits for a lock),
  and then writes what that round could not. A round still stuck after that is a
  database that does not answer: what it holds is lost, and the log says so. At a
  Windows session end the wait is 3 s (`SESSION_END_ROUND_WAIT_SECONDS`), because
  Windows ends the process soon after: there a lock held longer than that does lose
  the chat rows of the round. A normal exit runs this on the shutdown thread; a Windows
  session end runs it on the UI thread, which is answering Windows. The retry timers
  are daemon threads and the waits for a write are the bridge's own (20 s per call).

## At a Windows session end

The Windows path flushes after stopping the Node, not before (an early flush is
outside its 4 s budget). If Windows ends the process before that, the chats still
dirty are only the chat rows of the last fraction of a second plus any owed
retry: the metadata above, not messages. This is the same exposure the old code
had, now limited to what was really unwritten.

## What a process that ends before the last save leaves behind

Checked with a real database and a restart in between
(`test_a_process_that_ends_before_the_flush_loses_only_unread_and_archive_of_the_last_change`).

- Messages are written when they arrive, not by this save, so none is lost.
- The chat row holds name, push name, unread count, archive flag, type, last
  message preview and its time. After a cut, the row keeps what the last
  confirmed write had. The name and the preview are in that earlier row; the
  preview and time can also be read from the messages table.
- Only the unread count and the archive flag of the very last change exist in
  nothing but the unconfirmed write. Both are owned by the server and reconciled
  by the next sync (`reconcile_snapshot_unread`). Not tried with a real sync
  against a server: that stays a manual check.
- Pinned, muted, local per-chat settings and drafts are not in this table; they
  are written by their own paths (shared files, drafts file) and are not touched
  by this change.
- When Windows calls the shutdown off, `resume_owed_saves()` arms the save again
  for what the flush could not write.
- After the five automatic retries the chat stays pending: the next ordinary
  save, the exit flush, or the next change writes it. Nothing is retried in a
  loop and nothing is written twice by a retry that meets the exit flush.
