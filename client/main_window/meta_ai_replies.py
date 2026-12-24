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
                    raw = self._fetch_message_by_id(serialized)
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

    def _fetch_message_by_id(self, serialized: str):
        """The raw WPPConnect message for *serialized*, or None."""
        try:
            return self._request_message_by_id(serialized)
        except Exception as e:
            logging.info("[message-by-id] unavailable: %s", type(e).__name__)
            return None

    def _request_message_by_id(self, serialized: str):
        """The same, None being the engine's answer that it has none: a request
        that got no answer raises."""
        url = (f"{self.wpp_server}:{self.wpp_port}/api/{self.token}"
               f"/message-by-id/{_url_quote(serialized, safe='@_.:')}")
        response = api_get(url, token=self.token, timeout=10)
        if response.status_code >= 400:
            return None
        body = response.json()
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
            if existing.get("messageType") != "rich_response" or message:
                return False
            old = ""
        new = ((fetched.get("message") or {}).get("conversation"))
        if not fuller_reply(old, new):
            return False
        existing["message"] = {"conversation": new}
        existing["messageType"] = "conversation"
        existing[RICH_REPLY_FLAG] = True
        return True

    #: Most stored replies without text one refresh reads again (one request each).
    _TEXTLESS_REPLY_REFRESH_MAX = 40

    @staticmethod
    def _textless_rich_reply_ids(records) -> list:
        """Ids of stored Meta AI replies that came without any text.

        The bulk get-messages page can hold a reply with no usable
        richResponse/unifiedResponse (issue #1122: old Muse replies stored as
        an unreadable rich_response); message-by-id may still have its words.
        """
        found = []
        for record in records or ():
            if not isinstance(record, dict) or record.get("messageType") != "rich_response":
                continue
            if record.get("message"):
                continue
            key = record.get("key") or {}
            if key.get("id"):
                found.append((key["id"], bool(key.get("fromMe"))))
        return found

    def _refresh_textless_meta_replies(self, remote_jid: str, records) -> None:
        """After a sync: read each text-less reply of this chat once, one by one."""
        if str(remote_jid).endswith("@g.us"):
            return
        pending = MetaAiRepliesMixin._textless_rich_reply_ids(records)
        pending = pending[-MetaAiRepliesMixin._TEXTLESS_REPLY_REFRESH_MAX:]
        # Once per session per reply: one that has no text by id either would
        # otherwise be asked for again on every sync of the chat.
        tried = self.__dict__.setdefault("_textless_meta_tried", set())
        pending = [item for item in pending if item[0] not in tried]
        if not pending:
            return
        tried.update(item[0] for item in pending)
        candidates = [remote_jid]
        lid = getattr(self, "_phone_to_lid", {}).get(remote_jid)
        if lid and lid != remote_jid:
            candidates.append(lid)

        def _worker():
            try:
                for message_id, from_me in pending:
                    if getattr(self, "_shutting_down", False):
                        return
                    for jid in candidates:
                        raw = self._fetch_message_by_id(
                            f"{'true' if from_me else 'false'}_{jid}_{message_id}")
                        ws = getattr(self, "ws", None)
                        if raw is None or ws is None:
                            continue
                        normalized = ws._normalize_wpp_message(raw)
                        wx.CallAfter(self._apply_meta_ai_reply_text,
                                     remote_jid, message_id, normalized)
                        if (normalized.get("message") or {}).get("conversation"):
                            break
            except Exception:
                logging.exception("[meta_ai] text-less reply refresh failed")

        threading.Thread(target=_worker, daemon=True, name="meta-ai-old-replies").start()
