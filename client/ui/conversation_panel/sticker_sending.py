"""StickerSendingMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Sending a sticker (attachment menu → StickerPickerDialog, or "Send this
sticker again" on a sticker message), adding a received sticker to the
favourite stickers or taking it out, and showing a shared sticker pack. The
engine calls are main_window/sticker_api.py; a sent sticker reaches the list
through the socket's echo of the message, as a forward does.
"""

import threading

import wx

from core.sticker_picker import error_key
from ui.conversation_panel.channel_conversation import refuse_in_channel


def sticker_menu_keys(msg) -> list:
    """The sticker items a message's menu gets, as catalog keys."""
    msg_type = (msg or {}).get("messageType", "")
    if (msg or {}).get("_local_pending"):
        return []
    if msg_type == "stickerMessage":
        return ["sticker_send_again", "sticker_favorite_toggle"]
    if msg_type == "stickerPackMessage":
        return ["sticker_pack_show"]
    return []


class StickerSendingMixin:
    """Choosing, sending and favouriting stickers."""

    def _on_attach_sticker(self, event=None):
        if refuse_in_channel(self, "sticker"):
            return
        from ui.dialogs.sticker_picker import StickerPickerDialog

        if not (self.conversation or {}).get("remoteJid"):
            return
        dlg = StickerPickerDialog(self, self.main_window)
        try:
            if dlg.ShowModal() != wx.ID_OK or dlg.chosen is None:
                return
            sticker = dlg.chosen
        finally:
            dlg.Destroy()
        self._send_sticker(sticker=sticker)

    def _send_sticker(self, sticker=None, source_msg=None):
        """Send a descriptor, or the sticker of `source_msg`, to the open
        conversation, quoting the message being replied to."""
        remote_jid = (self.conversation or {}).get("remoteJid", "")
        if not remote_jid or refuse_in_channel(self, "sticker"):
            return
        window, quoted = self.main_window, self._quoted_message
        self._on_cancel_reply()
        source_key = (source_msg or {}).get("key") or None

        def run():
            try:
                window.send_sticker(remote_jid, sticker=sticker,
                                    source_jid=(source_key or {}).get("remoteJid", ""),
                                    msg_key=source_key, quoted=quoted)
                said = window.i18n.t("sticker_sent")
            except Exception as exc:
                said = window.i18n.t(error_key(getattr(exc, "code", ""), "sticker_error_send"))
            wx.CallAfter(window.output, said)
        threading.Thread(target=run, daemon=True, name="sticker-send").start()

    def _append_sticker_menu_items(self, menu, msg):
        """The sticker items of a message's context menu."""
        i18n = self.main_window.i18n
        handlers = {
            "sticker_send_again": lambda e, m=msg: self._send_sticker(source_msg=m),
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
        chat = key.get("remoteJid") or (self.conversation or {}).get("remoteJid", "")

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
