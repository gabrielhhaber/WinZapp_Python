"""The Windows Regional format changed while WinZapp is open: the rows already on
screen are written again.

core/locale_format.py finds the new format when a text asks for a date, or when the
user comes back to the window (the setting is changed outside it), and calls the
watcher set here, on whatever thread asked. Without this only new and
repainted rows would follow it, and one list would hold 04/03 and 03/04 for the
same day with nothing saying which is which.

WinZapp says nothing and moves no focus: the rows are rewritten in place. The row
with focus is rewritten too, so a screen reader may read it once more. A window that
is open keeps what it shows until its own list is loaded again, and its date
fields keep the format they were filled in on purpose (typed_pattern()).
"""

import logging

import wx

from core.locale_format import reread_regional_format, watch_regional_format


def follow_regional_format(window) -> None:
    window._regional_repaint_queued = False
    watch_regional_format(lambda: _format_changed(window))
    window.Bind(wx.EVT_ACTIVATE, _on_activate)


def _on_activate(event) -> None:
    event.Skip()
    if event.GetActive():
        reread_regional_format()      # two calls into Windows' memory, no disk


def _format_changed(window) -> None:
    """From any thread; two texts noticing the same change queue one repaint."""
    if window._regional_repaint_queued or getattr(window, "_shutting_down", False):
        return
    window._regional_repaint_queued = True
    wx.CallAfter(repaint_dates, window)


def repaint_dates(window) -> None:
    """Write again every row that shows a date or an hour."""
    window._regional_repaint_queued = False
    if not window or getattr(window, "_shutting_down", False):
        return
    for name, step in (("messages", _messages), ("last seen", _last_seen), ("chats", _chats),
                       ("locked chats", _locked_chats), ("calls", _calls), ("status", _status)):
        try:
            step(window)
        except Exception:
            logging.exception("[regional_format] could not write the %s again", name)


def _messages(window) -> None:
    # The route of the delivery receipts: one coalesced pass that writes only the
    # rows whose text differs, and holds the focused one during a sequence of
    # voice messages (core/chain_repaint_guard.py).
    panel = window.conversations_panel
    if panel.conversation is None:
        return
    for row in panel._sorted_messages:
        msg_id = "" if panel._is_separator(row) else (row.get("key") or {}).get("id", "")
        if msg_id:
            panel.refresh_message_status(msg_id, "")


def _last_seen(window) -> None:
    window._refresh_open_contact_presence_note()      # nothing without an open contact


def _chats(window) -> None:
    # The list's fingerprint does not know the format, so it is cleared or the
    # rebuild is skipped as "nothing changed"; no need to sort or to resolve the
    # names again (as the Settings do for a change of the previews' words).
    window._chats_ui_fp = None
    window.add_chats_to_ui()


def _locked_chats(window) -> None:
    # add_chats_to_ui() does not reach them. Empty while they are locked.
    panel = window.locked_conversations_panel
    panel.conversations_list.Freeze()
    try:
        panel._repaint_chat_selection()     # every row whose text differs, in place
    finally:
        panel.conversations_list.Thaw()


def _calls(window) -> None:
    if window.calls_panel._loaded:
        window.calls_panel._populate_all()


def _status(window) -> None:
    # Its text carries no date; the WhatsApp-style rows draw one.
    window.status_panel._status_list.Refresh()
