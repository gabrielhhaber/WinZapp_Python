"""Where one row goes in the conversation lists after its chat changed.

A new message or a receipt changes one chat. Both lists (conversations and
archived) are sorted already, so that chat's place is settled by comparing it
with a neighbour or two instead of sorting and naming every chat again.
"""

import bisect
import logging

from core.pinned_chat_order import keep_pinned_order


def conversation_on_screen(window, jid) -> bool:
    """Whether *jid* is the conversation open in the panel."""
    panel = getattr(window, "conversations_panel", None)
    matches = getattr(panel, "_matches_open_conversation", None)
    return matches is not None and matches(jid) is True


def refresh_unread_counts(window) -> None:
    """The title and the archived item count unread chats; a full rebuild of the
    lists brings them up to date, a single row that moved has to ask."""
    schedule = getattr(window, "_schedule_title_refresh", None)
    if schedule is not None:
        schedule()


def place_chat_row(window, jid) -> bool:
    """Move one chat's row to its place after its chat changed; False when the
    lists have to be rebuilt instead, which is asked for here."""
    if not window.move_chat_row_to_top(jid):
        window._schedule_set_chats()
        return False
    if getattr(window, "_chat_list_generation", 0) != getattr(window, "_chat_list_settled", 0):
        # A rebuild sorted before this change is still to be applied, and would
        # put the row back: with_rows_placed_meanwhile() corrects it.
        window.__dict__.setdefault("_rows_placed_meanwhile", set()).add(jid)
    return True


def settle_rebuild(window, generation) -> bool:
    """The rebuild *generation* came back, or failed. False: a newer one is on its
    way, and what moved meanwhile waits for that one."""
    if generation != window._chat_list_generation:
        return False
    window._chat_list_settled = generation
    window.__dict__.pop("_rows_placed_meanwhile", None)
    return True


def with_rows_placed_meanwhile(window, chats, names):
    """The sorted (*chats*, *names*) of a rebuild, with the chats whose rows moved
    while it was being computed taken to their places. Only those are compared
    again, a few times each: every other one is already in order."""
    jids = set(window.__dict__.get("_rows_placed_meanwhile", ()))
    jids |= {(window.chats.get(jid) or {}).get("remoteJid") for jid in jids}
    rows = list(zip(chats, names))
    moved = [row for row in rows if row[0].get("remoteJid") in jids]
    if not moved:
        return chats, names

    def key(row):
        return window._chat_sort_key(*row)
    rows = [row for row in rows if row[0].get("remoteJid") not in jids]
    for row in moved:
        bisect.insort(rows, row, key=key)
    return [chat for chat, _ in rows], [name for _, name in rows]


def group_start(window, chats, chat) -> int:
    """First row of *chat*'s group: pinned chats head the list."""
    pinned = window._pinned_chats
    if chat.get("remoteJid", "") in pinned:
        return 0
    row = 0
    while row < len(chats) and chats[row].get("remoteJid", "") in pinned:
        row += 1
    return row


def still_in_place(window, chats, names, row) -> bool:
    """Whether the chat at *row* still sorts between its two neighbours."""
    pinned = window._pinned_chats
    key = window._chat_sort_key(chats[row], names[row], pinned)
    if row > 0 and window._chat_sort_key(chats[row - 1], names[row - 1], pinned) > key:
        return False
    return (row + 1 >= len(chats)
            or key <= window._chat_sort_key(chats[row + 1], names[row + 1], pinned))


def _target_row(window, chats, names, row):
    """The row the chat at *row* belongs to now, or None when only a full sort
    can tell."""
    if chats[row].get("remoteJid", "") in window._pinned_chats and keep_pinned_order(window):
        return row
    top = group_start(window, chats, chats[row])
    if still_in_place(window, chats, names, row):
        return row
    pinned = window._pinned_chats
    if (window._chat_sort_key(chats[row], names[row], pinned)
            < window._chat_sort_key(chats[top], names[top], pinned)):
        return top
    return None


def _shows_every_archived_chat(panel) -> bool:
    if getattr(panel, "_conv_filter", "all") != "all":
        return False
    field = getattr(panel, "search_field", None)
    return field is None or not field.GetValue().strip()


def update_archived_row(window, chat_jid) -> bool:
    """Repaint one archived chat and move it to its place. False: the caller
    rebuilds the lists.

    An archived chat has no row in the conversations list, so each of its
    messages and receipts used to rebuild both lists in full: 2,120 times in two
    days on one account, for groups the user had put away."""
    panel = getattr(window, "archived_conversations_panel", None)
    chat = window.chats.get(chat_jid)
    chats = getattr(panel, "_all_chats_list", None)
    names = getattr(panel, "_all_chat_names", None)
    shown = getattr(panel, "_displayed_jids", None)
    if not isinstance(chat, dict) or not chats or not names or not shown:
        return False
    row = next((i for i, other in enumerate(chats) if other is chat), None)
    if row is None or not _shows_every_archived_chat(panel):
        return False
    # Taken out of the archive or locked since the lists were built.
    jid = chat.get("remoteJid", "")
    if (not window.is_chat_archived(chat_jid) or window.is_chat_locked(jid)
            or window.is_chat_locked(chat_jid)):
        return False
    lst = panel.conversations_list
    jids = [other.get("remoteJid", "") for other in chats]
    if not (shown == jids == [other.get("remoteJid", "") for other in panel.chats_list]
            and len(names) == len(jids) == lst.GetItemCount()):
        return False
    target = _target_row(window, chats, names, row)
    if target is None:
        return False
    name = names[row]
    text = window._build_archived_item_text(chat, name)
    if target == row:
        try:
            if lst.GetItemText(row, 0) != text:
                lst.SetItem(row, 0, text)
        except Exception:
            logging.exception("[archived_row] the list refused the new text")
            return False
        return True

    texts = [lst.GetItemText(i, 0) for i in range(len(jids))]
    texts.pop(row)
    texts.insert(target, text)
    focused = lst.GetFocusedItem()
    focused_jid = jids[focused] if 0 <= focused < len(jids) else None
    jids.insert(target, jids.pop(row))
    if not window._apply_chat_rows_incrementally(lst, shown, jids, texts, focused_jid):
        return False
    chats, names = list(chats), list(names)
    chats.insert(target, chats.pop(row))
    names.insert(target, names.pop(row))
    panel._all_chats_list, panel._all_chat_names = chats, names
    panel.chats_list, panel.chat_names = list(chats), list(names)
    panel._displayed_jids = jids
    return True
