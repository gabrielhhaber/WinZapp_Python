"""MetaAiRepliesMixin — part of MainWindow (see main_window/__init__.py).

Meta AI streams its reply, so the copy that arrives live can hold only the
first words. This reads the message again a few times from WhatsApp Web's store
and replaces the stored text with the fuller one (issue #1122).
"""

import logging
import threading
import time
from urllib.parse import quote as _url_quote

import wx

from core.api_client import api_get
from core.meta_ai import REPLY_REFRESH_DELAYS, RICH_REPLY_FLAG, fuller_reply, is_meta_ai_jid


class MetaAiRepliesMixin:

    def _watch_meta_ai_reply(self, remote_jid: str, msg: dict) -> None:
        """Start following a reply from Meta AI until its text is complete."""
        if not (is_meta_ai_jid(remote_jid) or msg.get(RICH_REPLY_FLAG)) \
                or (msg.get("key") or {}).get("fromMe"):
            return
        message_id = (msg.get("key") or {}).get("id")
        if not message_id:
            return
        watched = self.__dict__.setdefault("_watched_meta_ai_replies", set())
        if message_id in watched:
            return
        watched.add(message_id)
        serialized = f"false_{remote_jid}_{message_id}"

        def _worker():
            try:
                for delay in REPLY_REFRESH_DELAYS:
                    time.sleep(delay)
                    if getattr(self, "_shutting_down", False):
                        return
                    raw = self._fetch_meta_ai_reply(serialized)
                    ws = getattr(self, "ws", None)
                    if raw is None or ws is None:
                        continue
                    normalized = ws._normalize_wpp_message(raw)
                    wx.CallAfter(self._apply_meta_ai_reply_text, remote_jid, message_id, normalized)
            except Exception:
                logging.exception("[meta_ai] reply watch failed")
            finally:
                watched.discard(message_id)

        threading.Thread(target=_worker, daemon=True, name="meta-ai-reply").start()

    def _fetch_meta_ai_reply(self, serialized: str):
        """The raw WPPConnect message for *serialized*, or None."""
        url = (f"{self.wpp_server}:{self.wpp_port}/api/{self.token}"
               f"/message-by-id/{_url_quote(serialized, safe='@_.:')}")
        try:
            response = api_get(url, token=self.token, timeout=10)
            if response.status_code >= 400:
                return None
            body = response.json()
        except Exception as e:
            logging.info("[meta_ai] message-by-id unavailable: %s", type(e).__name__)
            return None
        data = ((body or {}).get("response") or {}).get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else None

    def _apply_meta_ai_reply_text(self, remote_jid: str, message_id: str, fetched: dict) -> None:
        """Main thread: put the fuller text of a streamed reply into its record."""
        chat = getattr(self, "chats", {}).get(remote_jid) or {}
        records = chat.get("messages", {}).get("messages", {}).get("records", [])
        for existing in records:
            if (existing.get("key") or {}).get("id") != message_id:
                continue
            if self._meta_ai_take_fuller_text(existing, fetched):
                self._persist_and_repaint_edit(existing, remote_jid)
            return

    @staticmethod
    def _meta_ai_take_fuller_text(existing: dict, fetched: dict) -> bool:
        """Copy the reply text of *fetched* onto *existing* when it is fuller.

        Never marks the record edited: the streamed words are not an edit.
        """
        message = existing.get("message") or {}
        old = message.get("conversation") if isinstance(message, dict) else None
        if not isinstance(old, str):
            return False
        new = ((fetched.get("message") or {}).get("conversation"))
        if not fuller_reply(old, new):
            return False
        existing["message"] = {"conversation": new}
        existing["messageType"] = "conversation"
        return True
