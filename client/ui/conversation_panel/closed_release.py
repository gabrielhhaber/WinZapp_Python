"""Letting go of the messages of a conversation that was closed and stayed closed.

Closing a conversation hides the panel and keeps its window of messages, so that
opening the same chat again soon is a diff of rows and not a full fill. Someone
who read far back leaves every message they went through in memory, held twice:
by the panel's rows and by the chat's own ``records``, where each page of older
messages is merged (history_loading.py). So after a while both are let go of:

* the rows, when no conversation is open: the panel is left in the state it
  starts in, and the next open reads a page from the database, as for any chat;
* the chat's ``records``, cut to the newest _MAX_RESIDENT_MESSAGES_PER_CHAT, the
  bound a new message already puts on them (message_events.py). Never fewer: the
  unread count, the preview and the sync read them.

What waits longer:

* a message still being sent. The result of the send is written on the row it
  finds in the list (text_sending.py); without it a failed send would stay
  "sending" and the echo of another message could be taken for it;
* an audio that is playing or paused. Its end looks its message up in the rows to
  tell WhatsApp that it was played (audio_playback.py).
"""

import logging

from core.remote_deletions import message_timestamp_seconds
from core.unsent_rows import drop_oldest
from main_window.message_rules import _MAX_RESIDENT_MESSAGES_PER_CHAT

RELEASE_AFTER_MS = 60_000
RELEASE_MIN_ROWS = 2000


def _holds_a_lot(panel) -> bool:
    return len(getattr(panel, "_sorted_messages", ()) or ()) >= RELEASE_MIN_ROWS


def _being_sent(messages) -> bool:
    return any(isinstance(m, dict) and m.get("_local_pending") for m in messages)


def schedule_release_of_closed_messages(panel, jid="", schedule=None) -> None:
    """Called when the conversation *jid* was closed. A chat closed before it
    and still waiting for its turn is not forgotten."""
    cancel_scheduled_release(panel)
    waiting = panel.__dict__.setdefault("_closed_release_jids", set())
    if _holds_a_lot(panel):
        if jid:
            waiting.add(jid)
    elif not waiting:
        return
    _arm(panel, schedule)


def _arm(panel, schedule) -> None:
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
    """Let go of what can go now, and ask again after another wait for what
    cannot. Returns whether the rows went."""
    try:
        if not panel:           # the panel was destroyed while the timer ran
            return False
        panel._closed_release_timer = None
        waiting = panel.__dict__.setdefault("_closed_release_jids", set())
        for jid in list(waiting):
            if _trim_records(panel, jid):
                waiting.discard(jid)
        released = False
        rows_wait = panel.conversation is None and _holds_a_lot(panel)
        if rows_wait and getattr(panel, "_current_audio_id", None) is None \
                and not _being_sent(panel._sorted_messages):
            _drop_rows(panel)
            released, rows_wait = True, False
        if waiting or rows_wait:
            _arm(panel, schedule)
        return released
    except Exception:
        logging.exception("[closed_release] could not release the closed conversation")
        return False


def _trim_records(panel, jid) -> bool:
    """Cut the chat's records to the newest ones. False: ask again later."""
    chat = panel.main_window.get_chat(jid) or {}      # also under its other identifier
    shown = panel.conversation
    if shown is not None and shown.get("remoteJid") in (jid, chat.get("remoteJid")):
        return True             # open again; closing it asks again
    records = ((chat.get("messages") or {}).get("messages") or {}).get("records")
    if not records or len(records) <= _MAX_RESIDENT_MESSAGES_PER_CHAT:
        return True
    if _being_sent(records):
        return False
    # A page of older messages is merged in front as it came, and one kept under
    # the chat's other identifier can be newer than what was loaded.
    records.sort(key=message_timestamp_seconds)
    drop_oldest(records, len(records) - _MAX_RESIDENT_MESSAGES_PER_CHAT)
    return True


def _drop_rows(panel) -> None:
    rows = len(panel._sorted_messages)
    panel._sorted_messages = []
    panel._all_sorted_messages = []
    panel._messages_offset = 0
    panel._messages_signature_cache = None      # one entry per message
    # Not Clear(), in either kind of list: this is the call the WhatsApp-style
    # layout listens to (wa_views/messages.py).
    panel.messages_list.DeleteAllItems()
    # The typing row was a row of the control just emptied: left as shown,
    # the next open would count one row too few.
    panel._typing_row_list = None
    panel._typing_row_text = ""
    logging.info("[closed_release] released %d rows of the closed conversation", rows)
