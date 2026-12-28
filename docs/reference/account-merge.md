# Merging another copy of an account

Code: `client/core/account_merge.py` (files and tables), `client/core/shared_history.py`
(what a database remembers), `client/main_window/account_merge_ui.py` (dialogs).
Tests: `tests/test_account_merge.py`, `tests/test_leftover_deletes.py`.

A portable WinZapp made from the installed one is the same linked device, but each
keeps its own `messages.db`. The merge adds to this copy what only the other has. It
runs at start, with the database closed, and only reads the other copy.

## What was deleted here must not come back

The other copy still has what the person deleted here. The merge takes only what is
newer than the history both shared, which is the newest of:

1. the newest message both hold;
2. the newest **noted** message the other copy still has. A database notes (id and
   time, in `system_metadata`) the newest messages it shared: when the copy is made,
   and before and after each merge. Without this, deleting the chat that held them
   moved the point back and the merge brought the chat again. Only messages that were
   here are noted, and undoing an import forgets its own;
3. when one was made from the other: the moment it was made. The portable's database
   carries that note, with the id of the database it came from.

The note lives in the database it describes, so a safety copy put back, a lost
database and a logout take it along. The resync that empties the chats deletes it.
Emptying a database gives it a new id, and a safety copy carries none: once put back
it is no longer what the portable was made from, so rule 3 stops applying.

## Deletes not written yet

What the journal of server events still holds is finished after the point is worked
out and before anything is added; when it cannot be, nothing is merged
(`server-event-writes.md`).

## Known limits

- A copy made before version 3.1.0.0, or by this version from an installed one that
  never ran it, has no note or no id to compare: rule 1 applies, and rule 2 from the
  first merge on.
- An older copy of the whole folder put back by hand keeps its id, so what was
  received between it and the portable is taken as deleted.
- When the other copy deleted every noted message too, rule 1 alone applies.
- A message the other copy received late, with a date before the shared point, is
  taken as deleted here and is not brought.
- A message with a date in the future that both hold keeps newer ones from being
  brought while it is there. The date is not checked against the clock on purpose: with
  the clock set back, everything deleted would return.
