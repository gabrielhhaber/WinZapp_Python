"""OldStickerPacksMixin — part of MainWindow (see main_window/__init__.py).

Reads again, from the engine, the sticker packs stored as text before WinZapp
knew the type (core/old_sticker_packs.py), once their conversation is on screen.
"""

import logging
import threading

import wx

from core import old_sticker_packs


class OldStickerPacksMixin:

    #: Most packs one page of a conversation reads again (one request each).
    _OLD_PACKS_PER_PAGE = 40

    def refresh_old_sticker_packs(self, remote_jid: str, records) -> None:
        """GUI thread, once per page of messages put on screen. Each pack is
        asked for once per session: the engine may not hold it any more."""
        pending = old_sticker_packs.waiting(records)
        if not pending or not getattr(self, "_wa_connected", False):
            return
        tried = self.__dict__.setdefault("_old_packs_tried", set())
        pending = [r for r in pending if (r.get("key") or {}).get("id") not in tried]
        pending = pending[:self._OLD_PACKS_PER_PAGE]
        if not pending:
            return
        tried.update((r.get("key") or {}).get("id") for r in pending)
        keys = [dict(r.get("key") or {}) for r in pending]
        threading.Thread(target=self._read_old_sticker_packs, args=(remote_jid, keys),
                         daemon=True, name="old-sticker-packs").start()

    def _read_old_sticker_packs(self, remote_jid: str, keys: list) -> None:
        """Worker: what the engine says of each, handed over in one go."""
        found = {}
        for key in keys:
            ws = getattr(self, "ws", None)
            if getattr(self, "_shutting_down", False) or ws is None:
                return
            try:
                raw = self._fetch_message_by_id(self._sticker_source(remote_jid, key)["messageId"])
                if raw is not None:
                    found[key.get("id")] = (raw.get("type"), ws._normalize_wpp_message(raw))
            except Exception as exc:
                logging.info("[old packs] one not read: %s", type(exc).__name__)
        logging.info("[old packs] %d of %d read again", len(found), len(keys))
        if found:
            wx.CallAfter(self._apply_old_sticker_packs, remote_jid, found)

    def _apply_old_sticker_packs(self, remote_jid: str, found: dict) -> None:
        """GUI thread: the open conversation can be another dict than the one in
        `chats` (a resync swaps it), so both get the details."""
        panel = getattr(self, "conversations_panel", None)
        opened = getattr(panel, "conversation", None) or {}
        chats = [(getattr(self, "chats", None) or {}).get(remote_jid) or {}]
        if opened.get("remoteJid") == remote_jid and opened is not chats[0]:
            chats.append(opened)
        changed = {}
        for chat in chats:
            for record in (((chat.get("messages") or {}).get("messages") or {})
                           .get("records") or []):
                message_id = (record.get("key") or {}).get("id") if isinstance(record, dict) else ""
                if message_id in found and old_sticker_packs.settle(record, *found[message_id]):
                    changed[message_id] = record
        if not changed:
            return
        self._msg_bg_executor.submit(self._save_old_sticker_packs, remote_jid,
                                     [dict(record) for record in changed.values()])
        if opened.get("remoteJid") == remote_jid:
            panel.refresh_active_conversation_messages()
        self._schedule_set_chats()

    def _save_old_sticker_packs(self, remote_jid: str, records: list) -> None:
        try:
            self.db.insert_messages_batch(remote_jid, records)
        except Exception as exc:
            logging.error("[old packs] not saved: %s", type(exc).__name__)
