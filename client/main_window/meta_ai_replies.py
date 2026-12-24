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
from core.connection_engine import NEONIZE, loaded_engine
from core.own_sent_ids import OwnSentIds
from core.reply_audio import reply_audio, replace_message, take_reply_audio
from main_window.chat_row_position import conversation_on_screen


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
                    if not raw or ws is None:
                        continue
                    normalized = ws._normalize_wpp_message(raw)
                    wx.CallAfter(self._apply_meta_ai_reply_text, remote_jid, message_id, normalized)
            except Exception:
                logging.exception("[meta_ai] reply watch failed")
            finally:
                watched.discard(message_id)

        threading.Thread(target=_worker, daemon=True, name="meta-ai-reply").start()

    def _fetch_message_by_id(self, serialized: str):
        """_request_message_by_id(), None also when nothing answered."""
        try:
            return self._request_message_by_id(serialized)
        except Exception as e:
            logging.info("[message-by-id] unavailable: %s", type(e).__name__)
            return None

    def _request_message_by_id(self, serialized: str):
        """The engine's raw message for *serialized*, {} when it answers that it
        has none, None when it answers with an error. Raises when nothing
        answered."""
        url = (f"{self.wpp_server}:{self.wpp_port}/api/{self.token}"
               f"/message-by-id/{_url_quote(serialized, safe='@_.:')}")
        response = api_get(url, token=self.token, timeout=10)
        if response.status_code in (404, 410):
            return {}
        if response.status_code >= 400:
            return None
        body = response.json()
        data = ((body or {}).get("response") or {}).get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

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
            return take_reply_audio(existing, fetched)
        replace_message(existing, {"conversation": new})
        take_reply_audio(existing, fetched)
        existing["messageType"] = "conversation"
        existing[RICH_REPLY_FLAG] = True
        return True

    #: Most stored replies one pass asks the audio of.
    _SPOKEN_REPLY_REFRESH_MAX = 60
    #: Ids remembered as already asked for.
    _SPOKEN_REPLIES_REMEMBERED = 5000

    def _refresh_spoken_replies(self, remote_jid: str) -> None:
        """Ask the server for the audio of Muse's stored replies that have none:
        those kept before WinZapp read it (core/reply_audio.py). Called when the
        chat opens and when older messages are loaded. One pass at a time, off
        the GUI thread; a reply the server answered about is not asked for again
        in this session, and all that came back is written and painted at once."""
        ws = getattr(self, "ws", None)
        if ws is None or loaded_engine(self) != NEONIZE:
            return              # only the Neonize bridge can download that audio
        if getattr(self, "_spoken_replies_running", False):
            self._spoken_replies_again = remote_jid
            return
        tried = self.__dict__.setdefault(
            "_spoken_replies_tried", OwnSentIds(self._SPOKEN_REPLIES_REMEMBERED))
        pending = [
            (record.get("key") or {}).get("id")
            for record in self._reply_records(remote_jid)
            if record.get(RICH_REPLY_FLAG) and record.get("message") and not reply_audio(record)]
        pending = [message_id for message_id in pending if message_id and message_id not in tried]
        pending = pending[-self._SPOKEN_REPLY_REFRESH_MAX:]
        if not pending:
            return
        self._spoken_replies_running = True

        def _worker():
            answered, found = [], {}
            try:
                for message_id in pending:
                    if getattr(self, "_shutting_down", False):
                        return
                    raw = self._fetch_message_by_id(f"false_{remote_jid}_{message_id}")
                    if raw is None:
                        continue        # no answer: asked again next time
                    answered.append(message_id)
                    fetched = ws._normalize_wpp_message(raw) if raw else None
                    if fetched and reply_audio(fetched):
                        found[message_id] = fetched
            except Exception:
                logging.exception("[meta_ai] spoken reply refresh failed")
            wx.CallAfter(self._finish_spoken_replies, remote_jid, answered, found)

        threading.Thread(target=_worker, daemon=True, name="meta-ai-spoken").start()

    def _finish_spoken_replies(self, remote_jid: str, answered: list, found: dict) -> None:
        """Main thread: end one pass, and start the one asked for meanwhile."""
        self._spoken_replies_running = False
        for message_id in answered:
            self._spoken_replies_tried.add(message_id)
        again, self._spoken_replies_again = getattr(self, "_spoken_replies_again", None), None
        try:
            if found:
                self._apply_spoken_replies(remote_jid, found)
        finally:
            if again:
                self._refresh_spoken_replies(again)

    def _reply_records(self, remote_jid: str) -> list:
        """The chat's records in memory. The open conversation can be another
        dict than the stored chat (history_loading.py), with its own pages."""
        chats = [getattr(self, "chats", {}).get(remote_jid)]
        if conversation_on_screen(self, remote_jid):
            chats.append(getattr(self.conversations_panel, "conversation", None))
        found = {}
        for chat in chats:
            records = (((chat or {}).get("messages") or {}).get("messages") or {}).get("records")
            found.update((id(record), record) for record in records or ()
                         if isinstance(record, dict))
        return list(found.values())

    def _apply_spoken_replies(self, remote_jid: str, found: dict) -> None:
        """Give the stored replies their audio, and repaint only their rows, only
        when their conversation is the one open: every row written again makes
        the screen reader start over."""
        changed = [
            record for record in self._reply_records(remote_jid)
            if (record.get("key") or {}).get("id") in found
            and take_reply_audio(record, found[record["key"]["id"]])]
        if not changed:
            return

        def _save():
            try:
                self.db.insert_messages_batch(remote_jid, changed)
            except Exception as error:
                logging.error("[meta_ai] the audio of %d replies was not saved: %s",
                              len(changed), type(error).__name__)
        self._msg_bg_executor.submit(_save)
        logging.info("[meta_ai] %d stored replies got their audio", len(changed))
        if not conversation_on_screen(self, remote_jid):
            return
        panel = self.conversations_panel
        ids = {record["key"]["id"] for record in changed} & {
            (row.get("key") or {}).get("id") for row in panel._sorted_messages}
        if ids and not panel._repaint_message_rows(ids):
            panel.refresh_active_conversation_messages()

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
                        if not raw or ws is None:
                            continue
                        normalized = ws._normalize_wpp_message(raw)
                        wx.CallAfter(self._apply_meta_ai_reply_text,
                                     remote_jid, message_id, normalized)
                        if (normalized.get("message") or {}).get("conversation"):
                            break
            except Exception:
                logging.exception("[meta_ai] text-less reply refresh failed")

        threading.Thread(target=_worker, daemon=True, name="meta-ai-old-replies").start()
