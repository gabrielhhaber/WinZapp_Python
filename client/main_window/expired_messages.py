"""Delete the temporary messages of groups, and their media, once they expire.

WhatsApp drops a disappearing message on every device when its group's timer
runs out; WinZapp used to keep the copy it had received. Unless the person
ticked Settings > Storage > "Retain disappearing messages of groups", a
background sweep finds the expired ones (core/expired_group_messages.py), deletes
their cached media files and removes the rows, locally only: nothing is sent
to WhatsApp, so a wrong guess about a timer can never delete a message from
the phone. Both engines feed it the same chat fields (`ephemeralDuration`,
`ephemeralSettingTimestamp` from list-chats, kept current by the
chat-timer-changed event).
"""
import logging
import threading
import time

import wx

from app_paths import data_path
from core.notification_sync import retire_message_notifications
from core.ordered_db_writes import hide_pending_deletes, pending_snapshot, submit_db_write
from core.remote_message_state import chat_aliases
from core.server_event_journal import op_delete_messages
from core.expired_group_messages import (
    expired_messages, group_timer, remove_files, retain_setting, seconds,
)

#: First sweep shortly after the chats are loaded, then at this interval.
_FIRST_SWEEP_SECONDS = 30
_SWEEP_INTERVAL_SECONDS = 300
_PAGE = 500
#: A group's history is read at most this deep per sweep.
_MAX_SCANNED = 20000


class ExpiredMessagesMixin:
    def _start_expired_messages_sweep(self):
        """Start the sweep thread once per session."""
        if getattr(self, "_expired_sweep_started", False):
            return
        self._expired_sweep_started = True
        threading.Thread(target=self._expired_sweep_loop, daemon=True, name="expired_messages-expired_sweep_loop").start()

    def _expired_sweep_loop(self):
        delay = _FIRST_SWEEP_SECONDS
        while True:
            time.sleep(delay)
            delay = _SWEEP_INTERVAL_SECONDS
            if getattr(self, "_shutting_down", False):
                return
            try:
                self._sweep_expired_group_messages()
            except Exception:
                logging.exception("[expired_messages] sweep failed")

    def _expired_group_records(self, jid, chat, now):
        """Expired records of one group, newest page first, read from the
        database (the chat in memory holds only a window of its history)."""
        found, offset = [], 0
        stamp = (group_timer(chat) or (0, 0))[1]
        while offset < _MAX_SCANNED:
            queued = pending_snapshot(self)
            page = self.db.get_messages(jid, _PAGE, offset)
            if not page:
                break
            # One already waiting to be deleted is not asked for again: with a
            # database that keeps refusing, each sweep would queue it once more.
            found.extend(expired_messages(
                chat, hide_pending_deletes(queued, jid, page), now))
            offset += len(page)
            oldest = min((seconds(m.get("messageTimestamp") or m.get("timestamp"))
                          for m in page if isinstance(m, dict)), default=0)
            if len(page) < _PAGE or oldest < stamp:
                break
        return found

    def _sweep_expired_group_messages(self):
        """One pass over every group with a timer (background thread)."""
        if retain_setting(self.settings) or getattr(self, "db", None) is None:
            return
        from ui.conversation_panel.media_paths import local_media_cache_paths, media_cache_id
        now = int(time.time())
        voice_dir, media_dir = data_path("voice_messages"), data_path("media")
        for jid, chat in list(self.chats.items()):
            if getattr(self, "_shutting_down", False) or retain_setting(self.settings):
                return
            if group_timer(chat) is None:
                continue
            expired = self._expired_group_records(jid, chat, now)
            if not expired:
                continue
            ids = set()
            for msg in expired:
                msg_id = msg["key"]["id"]
                ids.add(msg_id)
                remove_files(local_media_cache_paths(voice_dir, media_dir, media_cache_id(msg_id)))
            logging.info("[expired_messages] %d expired temporary message(s) removed from a group", len(ids))
            wx.CallAfter(self._remove_expired_group_messages, jid, ids)

    def _remove_expired_group_messages(self, jid, ids):
        """Drop the rows of *ids* from screen, memory and database (main thread)."""
        if getattr(self, "_shutting_down", False) or not ids:
            return
        retire_message_notifications(self, jid, ids)
        panel = getattr(self, "conversations_panel", None)
        shown = getattr(panel, "conversation", None)
        if panel is not None and isinstance(shown, dict) and shown.get("remoteJid") == jid:
            panel.remove_messages_by_id(set(ids), focus_previous=True)
        chat = self.chats.get(jid)
        if isinstance(chat, dict):
            wrapper = (chat.get("messages") or {}).get("messages")
            if isinstance(wrapper, dict):
                wrapper["records"] = [m for m in wrapper.get("records", [])
                                      if (m.get("key") or {}).get("id") not in ids]
        # One durable change off the window's thread, not one blocking call per id.
        submit_db_write(self, op_delete_messages(chat_aliases(self, jid), ids))
        self._recompute_chat_last_message(jid, persist=False)
        self._schedule_set_chats()
        self._schedule_save(dirty_jid=jid)
