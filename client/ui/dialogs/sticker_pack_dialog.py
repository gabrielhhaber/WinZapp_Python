"""A shared sticker pack's stickers ("See the stickers" on a sticker pack
message): one row per sticker, its emojis or description, animated, with
sound (core/stickers.pack_sticker_lines). Read-only: WhatsApp sends the pack
as one file, so its stickers have no address of their own to send from."""

import wx

from core.stickers import pack_sticker_lines, sticker_pack_title
from core.type_ahead_controls import TypeAheadListBox
from ui.dialogs.labelled_control import add_labelled


class StickerPackDialog(wx.Dialog):
    def __init__(self, parent, main_window, pack):
        i18n = main_window.i18n
        super().__init__(parent, title=sticker_pack_title(pack, i18n), size=(520, 420),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        sizer = wx.BoxSizer(wx.VERTICAL)
        rows = pack_sticker_lines(pack, i18n) or [i18n.t("sticker_list_empty")]
        self._list = add_labelled(self, sizer, i18n.t("sticker_list"),
                                  lambda: TypeAheadListBox(self, choices=rows, style=wx.LB_SINGLE), 1)
        self._list.SetSelection(0)
        close = wx.Button(self, wx.ID_CANCEL, label=i18n.t("close"))
        sizer.Add(close, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizer(sizer)
        self._list.SetFocus()
        self.CentreOnParent()
