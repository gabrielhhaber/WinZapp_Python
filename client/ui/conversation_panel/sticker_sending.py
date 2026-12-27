"""StickerSendingMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Sending a sticker (attachment menu → StickerPickerDialog, or "Send this
sticker again" on a sticker message), adding a received sticker to the
favourite stickers or taking it out, and showing a shared sticker pack. The
engine calls are main_window/sticker_api.py; a sent sticker reaches the list
through the socket's echo of the message, as a forward does.
"""

import threading

import wx

from core.sticker_picker import UNCONFIRMED, error_key
from ui.accessible import split_mnemonic
from ui.conversation_panel.channel_conversation import refuse_in_channel


def sticker_menu_keys(msg) -> list:
    """The sticker items a message's menu gets, as catalog keys."""
    msg_type = (msg or {}).get("messageType", "")
    if (msg or {}).get("_local_pending"):
        return []
    if msg_type == "stickerMessage":
        return ["sticker_send_again", "sticker_favorite_toggle"]
    if msg_type == "stickerPackMessage":
        pack = (msg.get("message") or {}).get("stickerPackMessage") or {}
        # none known: an old one whose details were not read (old_sticker_packs)
        return ["sticker_pack_show"] if pack.get("stickers") else []
    return []


#: After these the reply is not taken up again: the sticker may have gone with
#: it, or its message is what was not found.
REPLY_DONE = (UNCONFIRMED, "quoted_message_not_found")

#: A send still going after this is announced: the phone may take 50 s to
#: upload an expired sticker again, and silence invites a second send.
SLOW_SEND_S = 2.0


class StickerSendingMixin:
    """Choosing, sending and favouriting stickers."""

    def _open_chat_jid(self) -> str:
        return (self.conversation or {}).get("remoteJid", "")

    def _on_attach_sticker(self, event=None):
        if refuse_in_channel(self, "sticker") or self._refuse_when_send_blocked():
            return
        from ui.dialogs.sticker_picker import StickerPickerDialog

        # taken now: a notification can open another chat behind the window
        remote_jid, quoted = self._open_chat_jid(), self._quoted_message
        if not remote_jid:
            return
        dlg = StickerPickerDialog(self, self.main_window)
        try:
            if dlg.ShowModal() != wx.ID_OK or dlg.chosen is None:
                return
            sticker = dlg.chosen
        finally:
            dlg.Destroy()
        self._send_sticker(remote_jid, quoted, sticker=sticker)
        if self._open_chat_jid() == remote_jid:
            self._focus_composer()

    def _send_sticker_again(self, msg):
        self._send_sticker(self._open_chat_jid(), self._quoted_message, source_msg=msg)

    def _send_sticker(self, remote_jid, quoted, sticker=None, source_msg=None):
        """Send a descriptor, or the sticker of `source_msg`, to `remote_jid`,
        quoting `quoted`, the message being replied to there. The focus stays."""
        if not remote_jid:
            return
        if self._open_chat_jid() == remote_jid:
            if refuse_in_channel(self, "sticker") or self._refuse_when_send_blocked():
                return
            if quoted is not None and self._quoted_message is quoted:
                self._leave_reply_mode()
        window = self.main_window
        source_key = (source_msg or {}).get("key") or None
        source_jid = self._sticker_chat(source_key) if source_key else ""

        done = threading.Event()
        slow = threading.Timer(SLOW_SEND_S, lambda: wx.CallAfter(self._sticker_still_sending, done))
        slow.daemon = True

        def run():
            lost = None
            try:
                window.send_sticker(remote_jid, sticker=sticker, source_jid=source_jid,
                                    msg_key=source_key, quoted=quoted)
                said = window.i18n.t("sticker_sent")
            except Exception as exc:
                code = getattr(exc, "code", "")
                said = window.i18n.t(error_key(code, "sticker_error_send"))
                lost = None if code in REPLY_DONE else quoted
            done.set()
            slow.cancel()
            wx.CallAfter(self._sticker_send_ended, said, remote_jid, lost)
        slow.start()
        threading.Thread(target=run, daemon=True, name="sticker-send").start()

    def _sticker_still_sending(self, done):
        """GUI thread: say that the send goes on, unless it has ended."""
        if not done.is_set():
            self.main_window.output(self.main_window.i18n.t("sticker_sending"))

    def _sticker_send_ended(self, said, remote_jid, lost_reply):
        """Say how it went; a sticker that was not sent gives its reply back,
        and says so: what is written next will quote that message."""
        if lost_reply is not None and self._can_take_reply_back(remote_jid):
            self._enter_reply_mode(lost_reply)
            # a field label: its Alt letter is not spoken
            reply_to = split_mnemonic(self._reply_label(lost_reply))[0]
            said = f"{said.rstrip('.')}. {reply_to}"
        self.main_window.output(said)

    def _can_take_reply_back(self, remote_jid) -> bool:
        """Whether the user went on to nothing else since: another chat or
        reply, a message being written or edited, a chat closed to them."""
        return (self._open_chat_jid() == remote_jid and self._quoted_message is None
                and not getattr(self, "_editing_message_id", None)
                and not getattr(self, "_send_block", None)
                and not self.message_field.GetValue().strip())

    def _sticker_chat(self, msg_key) -> str:
        """The chat of a sticker message; an own one may not say its own."""
        return (msg_key or {}).get("remoteJid") or self._open_chat_jid()

    def _append_sticker_menu_items(self, menu, msg):
        """The sticker items of a message's context menu."""
        i18n = self.main_window.i18n
        handlers = {
            "sticker_send_again": lambda e, m=msg: self._send_sticker_again(m),
            "sticker_favorite_toggle": lambda e, m=msg: self._toggle_sticker_favorite(m),
            "sticker_pack_show": lambda e, m=msg: self._show_sticker_pack(m),
        }
        for key in sticker_menu_keys(msg):
            item = menu.Append(wx.ID_ANY, i18n.t(key))
            self.Bind(wx.EVT_MENU, handlers[key], item)

    def _toggle_sticker_favorite(self, msg):
        """Ask whether the sticker is a favourite, then turn that around."""
        window = self.main_window
        key = (msg or {}).get("key") or {}
        chat = self._sticker_chat(key)

        def run():
            try:
                favorite = not window.sticker_is_favorite(chat, key)
                window.set_sticker_favorite(favorite, source_jid=chat, msg_key=key)
                said = window.i18n.t("sticker_favorite_added" if favorite
                                     else "sticker_favorite_removed")
            except Exception as exc:
                said = window.i18n.t(error_key(getattr(exc, "code", ""), "sticker_error_favorite"))
            wx.CallAfter(window.output, said)
        threading.Thread(target=run, daemon=True, name="sticker-favorite").start()

    def _show_sticker_pack(self, msg):
        from ui.dialogs.sticker_pack_dialog import StickerPackDialog

        pack = ((msg or {}).get("message") or {}).get("stickerPackMessage") or {}
        dlg = StickerPackDialog(self, self.main_window, pack)
        try:
            dlg.ShowModal()
        finally:
            dlg.Destroy()
