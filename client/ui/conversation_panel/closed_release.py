"""Letting go of the rows of a conversation that was closed and stayed closed.

Closing a conversation hides the panel and keeps its window of messages, so
that opening the same chat again is a diff of rows and not a full fill
(measured, 5000 rows: 203 ms kept, 248 ms refilled; classic list at 20000 rows:
833 ms against 1928 ms). A window of 20000 messages also holds about 66 MB of
process memory for as long as no other chat replaces it. So the window is kept
for a while and let go of only when it is large and the conversation is still
closed: the state after is the one the panel starts in, which every reader of
these lists already handles, and the next open fills the list again.
"""

import logging

RELEASE_AFTER_MS = 60_000
RELEASE_MIN_ROWS = 2000


def _holds_a_lot(panel) -> bool:
    return len(getattr(panel, "_sorted_messages", ()) or ()) >= RELEASE_MIN_ROWS


def schedule_release_of_closed_messages(panel, schedule=None) -> None:
    """Called when a conversation was closed."""
    cancel_scheduled_release(panel)
    if not _holds_a_lot(panel):
        return
    if schedule is None:
        import wx
        schedule = wx.CallLater
    panel._closed_release_timer = schedule(
        RELEASE_AFTER_MS, lambda: release_closed_messages(panel, schedule))


def cancel_scheduled_release(panel) -> None:
    timer = getattr(panel, "_closed_release_timer", None)
    panel._closed_release_timer = None
    if timer is not None:
        try:
            timer.Stop()
        except Exception:
            pass


def release_closed_messages(panel, schedule=None) -> bool:
    """Drop the rows if the conversation is still closed and nothing plays from
    them. Returns whether it did. While audio plays or rows are still being
    added, it asks again after another wait (and stops asking once a
    conversation is open: closing it schedules again)."""
    panel._closed_release_timer = None
    try:
        if not panel:           # the panel was destroyed while the timer ran
            return False
        if panel.conversation is not None or not _holds_a_lot(panel):
            return False
        # The audio chain walks _sorted_messages to the next voice message.
        if getattr(panel, "_is_audio_playing", False) or getattr(panel, "_is_in_audio_chain", False):
            schedule_release_of_closed_messages(panel, schedule)
            return False
        # Rows added in steps (the paging branch) are not let go of mid-chain.
        if getattr(panel, "_prepend_steps_pending", False):
            schedule_release_of_closed_messages(panel, schedule)
            return False
        rows = len(panel._sorted_messages)
        if hasattr(panel, "_prepend_chain"):
            panel._prepend_chain = None
        panel._sorted_messages = []
        panel._all_sorted_messages = []
        panel._messages_offset = 0
        if hasattr(panel, "_independent_row_keys"):
            panel._independent_row_keys = {}
        # None means "no rows pass is running" to the readers of these two
        # indexes: an empty dict would read as a pass that finds nothing.
        for name in ("_row_id_index", "_row_push_index"):
            if hasattr(panel, name):
                setattr(panel, name, None)
        lst = panel.messages_list
        clear = getattr(lst, "Clear", None) if getattr(panel, "_message_list_mode", "classic") == "listbox" \
            else getattr(lst, "DeleteAllItems", None)
        if clear is not None:
            clear()
        # The typing row was a row of the control just emptied: left as shown,
        # the next open would count one row too few.
        panel._typing_row_list = None
        panel._typing_row_text = ""
        logging.info("[closed_release] released %d rows of the closed conversation", rows)
        return True
    except Exception:
        logging.exception("[closed_release] could not release the closed conversation")
        return False
