"""SentStampMixin — part of MainWindow (see main_window/__init__.py).

After a send the Neonize bridge says nothing more about the message, so its row
keeps the PC clock. This asks the bridge for the stored copy once and puts the
server's time on the row (core/sent_stamp.py).
"""

import logging
import threading
from urllib.parse import quote as _url_quote

import wx

from core.api_client import api_get
from core.sent_stamp import apply_server_stamp
from core.wpp_message_time import wpp_message_seconds


class SentStampMixin:

    def _fetch_sent_server_stamp(self, remote_jid: str, real_id) -> None:
        """Neonize only: read the sent message's server time in the background."""
        if not (remote_jid and isinstance(real_id, str) and real_id) or not self._uses_neonize():
            return
        try:
            serialized = self._serialize_msg_id(
                remote_jid, {"id": real_id, "fromMe": True, "remoteJid": remote_jid})
        except Exception:
            logging.exception("[sent_stamp] could not build the message id")
            return
        if not serialized:
            return

        def _worker():
            try:
                url = (f"{self.wpp_server}:{self.wpp_port}/api/{self.token}"
                       f"/message-by-id/{_url_quote(serialized, safe='@_.:')}")
                response = api_get(url, token=self.token, timeout=10)
                if response.status_code >= 400:
                    return
                body = response.json()
                data = ((body or {}).get("response") or {}).get("data") \
                    if isinstance(body, dict) else None
                seconds = wpp_message_seconds(data)
                if seconds and not getattr(self, "_shutting_down", False):
                    wx.CallAfter(self._apply_sent_server_stamp, remote_jid, real_id, seconds)
            except Exception as e:
                logging.info("[sent_stamp] message-by-id unavailable: %s", type(e).__name__)

        threading.Thread(target=_worker, daemon=True, name="sent-stamp").start()

    def _apply_sent_server_stamp(self, remote_jid: str, real_id: str, seconds: int) -> None:
        """Main thread: the row takes the server's time; the list reorders."""
        chats = getattr(self, "chats", {})
        normalize = getattr(self, "_normalize_jid", lambda j: j)
        phone = normalize(remote_jid)
        candidates = [remote_jid, phone,
                      getattr(self, "_phone_to_lid", {}).get(phone, ""),
                      getattr(self, "_lid_to_phone", {}).get(remote_jid, "")]
        records = None
        for jid in dict.fromkeys(j for j in candidates if j):
            found = ((chats.get(jid) or {}).get("messages", {}).get("messages", {})
                     .get("records"))
            if isinstance(found, list) and any(
                    (r.get("key") or {}).get("id") == real_id for r in found):
                records, remote_jid = found, jid
                break
        if records is None:
            logging.info("[sent_stamp] the sent message is in no stored chat; stamp not applied")
            return
        if not apply_server_stamp(records, real_id, seconds):
            return
        record = next((r for r in records if (r.get("key") or {}).get("id") == real_id), None)
        db = getattr(self, "db", None)
        if record is not None and db is not None:
            def _persist():
                try:
                    db.insert_message(remote_jid, record)
                except Exception:
                    logging.exception("[sent_stamp] could not store the server time")
            self._msg_bg_executor.submit(_persist)
        panel = getattr(self, "conversations_panel", None)
        if panel is not None and (getattr(panel, "conversation", None) or {}).get("remoteJid") == remote_jid:
            panel.refresh_messages_if_changed()
        self._schedule_set_chats()
