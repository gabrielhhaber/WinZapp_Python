# Lists that many rows change at once

Which lists of the app were looked at when a mass selection was made to run in
steps (`ui/conversation_panel/selection_steps.py`), what was done and why.
Numbers and method: "Many rows changed at once" in
`docs/development/performance-reference.md`. "Measured" means a real wx control
in a hidden frame; "read" means the code was read and no measurement was made.

## Changed (measured)

- Message list, classic and list box: the selection markers
  (`_refresh_message_rows_by_ids`) and the rows of a mass star, unstar, pin or
  transcription change (`_repaint_message_rows`, through `repaint_rows`). The
  old loop held the window thread 368 ms at 5000 rows (classic) and 2874 ms
  (list box); the steps hold it 33 and 40 ms. The whole selection takes longer
  in the classic list from 20000 rows on (1239 ms against 1135).

## Not changed, with the reason

- Conversations list (`MainWindow.add_chats_to_ui`): a selection change
  repaints it by rebuilding the list inside Freeze/Thaw. A rebuild of 5000
  rows measured 226 ms in the classic control and 88 ms in the list box, the
  first just above the 100 ms line and only for 5000 chats; a rebuild also
  restores focus, which the steps do not. Left as it is.
- Archived and locked chat lists: the same selection mixin with their own
  repaint (read); they have no mass repaint of their own that was measured.
- Forwarding dialog: one `SetString` per toggled row, and at most five chats
  can be chosen (read). Nothing to batch.
- "Send to more chats" picker (`chat_picker.py`): rebuilt inside Freeze/Thaw
  when the filter changes; a check changes one row (read).
- Contacts panel: rebuilt inside Freeze/Thaw on a filter change (read).
- Search results (`history_search.py`): rebuilt inside Freeze/Thaw per search;
  the results are capped by the search itself (read).
- Starred messages tab: rebuilt inside Freeze/Thaw (read).
- Status list (`client/status_tab/`): one `SetItemText` per changed status,
  rebuilds inside Freeze/Thaw (a search of the code for Freeze and
  `SetItemText`; no mass action found).
- Settings lists and the Storage manager: only searched for a mass rewrite of
  rows (none found); not read in depth and not measured.

## Other loops that a mass action reaches

- `_set_message_row_texts` callers: the selection markers and
  `_repaint_message_rows` now go through the steps. `_repaint_changed_rows_in_place`
  (a resync of changed records) and `refresh_active_conversation_messages` for
  a few JIDs repaint the rows of changed records, which are few; they keep the
  loop, inside Freeze/Thaw, because their callers need the rows written when
  they return (read).
- The key handlers still loop over every row once to fill the selected set
  (`_select_message_at`); it only touches a set and does not write a row.
- A full repaint of every row (`refresh_active_conversation_messages` without
  JIDs, `_rerender_messages_list_rows`) runs on a settings change or a name
  resolution batch, not on a selection; it already runs inside Freeze/Thaw and
  was not measured.
