"""The virtual buffer's quick composer: a one-line message for the open chat.

Opened by the virtual buffer's Send message / Reply keys from another program
(main_window/virtual_buffer_compose.py), so it has no parent window: the main
window may be hidden in the tray. Enter sends, Escape closes; the caller does
the sending and gives the focus back.
"""

import wx

from core.utils import normalize_line_separators


def _plain(label: str) -> str:
    """A label without its mnemonic, for the title bar."""
    return label.replace("&&", "\0").replace("&", "").replace("\0", "&")


class QuickComposerDialog(wx.Dialog):
    def __init__(self, label: str, i18n):
        super().__init__(None, title=_plain(label),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.DIALOG_NO_PARENT)
        sizer = wx.BoxSizer(wx.VERTICAL)
        # No mnemonic: the field is focused already, and the main window's
        # Alt letter could clash with Cancel's (Arabic: both on "ل").
        prompt = wx.StaticText(self)
        prompt.SetLabelText(_plain(label))
        sizer.Add(prompt, 0, wx.ALL, 8)
        self.field = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER, size=(420, -1))
        sizer.Add(self.field, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        send = wx.Button(self, wx.ID_OK, i18n.t("send_message"))
        send.SetDefault()
        buttons.Add(send, 0, wx.RIGHT, 8)
        buttons.Add(wx.Button(self, wx.ID_CANCEL, i18n.t("cancel")))
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CANCEL)

        self.field.Bind(wx.EVT_TEXT_ENTER, self._on_send)
        self.Bind(wx.EVT_BUTTON, self._on_send, id=wx.ID_OK)
        self.field.SetFocus()

    def _on_send(self, event):
        # Nothing typed: stay open rather than close on a stray Enter.
        if self.text():
            self.EndModal(wx.ID_OK)

    def text(self) -> str:
        return normalize_line_separators(self.field.GetValue()).strip()
