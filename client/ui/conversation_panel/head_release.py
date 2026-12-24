"""The oldest rows of a very long open conversation go without a rebuild.

An open conversation keeps up to a few times the resident cap, and then its
records let go of a block of the oldest ones (trim_resident_records(),
main_window/message_rules.py). The next refresh found a list whose head had
changed, and rendered the thousands of rows that stayed to delete the few
hundred that went. Here only those rows are deleted; what else changed is left
to the steps that follow in refresh_messages_if_changed().
"""

import logging

from ui.conversation_panel.list_bulk import write_rows_deleted
from ui.conversation_panel.message_rows import announce_row_focus, row_text_unchanged
from ui.conversation_panel.typing_row import message_row_count


def _id(row):
    return (row.get("key") or {}).get("id") if isinstance(row, dict) else None


def messages_in_use(panel) -> set:
    """The ids of the messages the user is on, listens to or has selected, and
    of the oldest one while a page is being loaded above it: the block that
    holds one of them waits (trim_resident_records())."""
    ids = set(getattr(panel, "selected_messages", None) or ())
    ids.add(getattr(panel, "_current_audio_id", None))
    rows = getattr(panel, "_sorted_messages", None) or ()
    lst = getattr(panel, "messages_list", None)
    index = lst.GetFocusedItem() if lst is not None else -1
    if 0 <= index < len(rows):
        ids.add(_id(rows[index]))
    if getattr(panel, "_is_loading_more", False):
        ids.add(next(filter(None, map(_id, rows)), None))
    return ids - {None, ""}


def _released(old_sig, new_sig) -> int:
    """How many records left the head of the conversation between two
    _messages_signature(), 0 when that is not what happened."""
    if not (isinstance(old_sig, tuple) and isinstance(new_sig, tuple)) or old_sig[:3] != new_sig[:3]:
        return 0
    old_ids, new_ids = ([row[0] for row in sig[3]] for sig in (old_sig, new_sig))
    if not new_ids or new_ids[0] not in old_ids or "" in old_ids:
        return 0
    count = old_ids.index(new_ids[0])
    stayed = old_ids[count:]
    # In order and nothing taken from the middle; and none came back further down.
    if new_ids[:len(stayed)] != stayed or not set(old_ids[:count]).isdisjoint(new_ids):
        return 0
    return count


def _head_length(rows, gone) -> int:
    """How many rows at the top are of *gone*; -1 when one is further down."""
    count = next((i for i, row in enumerate(rows) if _id(row) not in gone), len(rows))
    return -1 if any(_id(row) in gone for row in rows[count:]) else count


def drop_released_head(panel, old_sig, new_sig):
    """Delete the rows of the records that left the head of the conversation.

    Returns the signature of what is shown now, to go on comparing with, or
    *old_sig* when nothing was done and the rebuild has to place the rows: the
    rows do not match the control, each carries its position in the list, the
    unread separator is among those that go, or the user is on one of them (or
    on the first one after: at the top, a focus event loads older messages)."""
    count = _released(old_sig, new_sig)
    if not count or panel.conversation is None or panel._row_position_suffix_active():
        return old_sig
    gone = {row[0] for row in old_sig[3][:count]}
    shown, every = panel._sorted_messages, panel._all_sorted_messages
    rows, loaded = _head_length(shown, gone), _head_length(every, gone)
    lst = panel.messages_list
    if rows < 0 or loaded < 0 or rows == len(shown) or message_row_count(panel) != len(shown):
        return old_sig
    focused = lst.GetFocusedItem()
    if rows and 0 <= focused <= rows:
        return old_sig
    if rows:
        lst.Freeze()
        try:
            panel._sorted_messages = shown[rows:]
            write_rows_deleted(lst, range(rows - 1, -1, -1))
            first = panel._sorted_messages[0]
            if not panel._is_separator(first):
                # It may have been worded after the row above it, which is gone.
                text = panel._render_message_line(first, index=0, total=len(panel._sorted_messages))
                if not row_text_unchanged(lst.GetItemText(0), text):
                    lst.SetItemText(0, text)
        finally:
            lst.Thaw()
        if focused > rows and not hasattr(lst, "delete_rows") and lst.HasFocus():
            # The classic list moves its focus along without an event, and the
            # screen reader would go on with the old index. The list box has
            # just put its selection back, which raises one.
            announce_row_focus(lst, focused - rows)
    panel._all_sorted_messages = every[loaded:]
    panel._messages_offset = max(0, panel._messages_offset - loaded)
    reactions = getattr(panel, "_reaction_map", None) or {}
    independent = getattr(panel, "_independent_row_keys", None) or {}
    for mid in gone:
        reactions.pop(mid, None)
        independent.pop(("id", mid), None)
    panel._recompute_unread_sep_idx()
    panel._remember_expanded_window()
    shown_sig = (*old_sig[:3], old_sig[3][count:])
    panel._messages_signature_cache = shown_sig
    logging.info("[drop_released_head] %d record(s) let go, %d row(s) deleted, %d row(s) total "
                 "— no rebuild.", count, rows, len(panel._sorted_messages))
    return shown_sig
