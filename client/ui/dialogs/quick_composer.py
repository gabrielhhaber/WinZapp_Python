"""The virtual buffer's quick composer: a one-line message for the open chat.

Opened by the virtual buffer's Send message / Reply keys from another program
(main_window/virtual_buffer_compose.py), so it has no parent window: the main
window may be hidden in the tray. Enter sends, Escape closes; the caller does
the sending. The focus goes back to the program in use through *before_close*,
called while the dialog is still in front: once it hides as the active window,
Windows hands the activation to WinZapp's main window instead.
"""

import wx

from core.utils import normalize_line_separators


def _plain(label: str) -> str:
    """A label without its mnemonic, for the title bar."""
    return label.replace("&&", "\0").replace("&", "").replace("\0", "&")


class QuickComposerDialog(wx.Dialog):
    def __init__(self, label: str, i18n, before_close=None):
        super().__init__(None, title=_plain(label),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.DIALOG_NO_PARENT)
        self._before_close = before_close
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
        # Escape and the close box both end up here (SetEscapeId, wx's
        # OnCloseWindow emulating the Cancel button).
        self.Bind(wx.EVT_BUTTON, lambda event: self._close(wx.ID_CANCEL), id=wx.ID_CANCEL)
        self.field.SetFocus()

    def _on_send(self, event):
        # Nothing typed: stay open rather than close on a stray Enter.
        if self.text():
            self._close(wx.ID_OK)

    def _close(self, answer: int):
        if self._before_close is not None:
            self._before_close()
        self.EndModal(answer)

    def text(self) -> str:
        return normalize_line_separators(self.field.GetValue()).strip()
