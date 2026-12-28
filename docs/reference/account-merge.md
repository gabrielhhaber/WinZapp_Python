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
2. the newest **noted** message the other copy still has. A database notes (id, chat,
   time, in `system_metadata`) the newest messages it shared: when the copy is made,
   and before and after each merge. Without this, deleting the chat that held them
   moved the point back and the merge brought the chat again;
3. in the copy the other was made from: the moment it was made. The other copy's
   database carries that note, with the id of the database it came from.

The note lives in the database it describes, so a safety copy put back, a lost
database and a logout take it along. The resync that empties the chats deletes it.

## Deletes not written yet

What the journal of server events still holds is finished after the point is worked
out and before anything is added; when it cannot be, nothing is merged
(`server-event-writes.md`).

## Known limits

- A copy made, and a database last merged, before version 3.1.0.0 has no note: rule 1
  alone applies until the first merge.
- When the other copy deleted every noted message too, rule 1 alone applies.
- A message the other copy received late, with a date before the shared point, is
  taken as deleted here and is not brought.
- A message with a date in the future that both hold keeps newer ones from being
  brought while it is there. The date is not checked against the clock on purpose: with
  the clock set back, everything deleted would return.
