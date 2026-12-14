"""The virtual buffer's link list: which of a message's links to open.

Opened by the virtual buffer's Open link key from another program when the
message under its cursor has two or more links
(main_window/virtual_buffer_links.py), so it has no parent window: the main
window may be hidden in the tray. Enter opens the selected link, Escape
closes; the caller opens it. Escape gives the focus back to the program in
use through *before_cancel*, called while the list is still in front (see
quick_composer.py); an opened link takes the focus itself.
"""

import wx
from core.type_ahead_controls import TypeAheadListBox


class LinkChooserDialog(wx.Dialog):
    def __init__(self, links, i18n, before_cancel=None):
        title = i18n.t("links_list_label")
        super().__init__(None, title=title,
                         style=wx.DEFAULT_DIALOG_STYLE | wx.DIALOG_NO_PARENT)
        self._links = list(links)
        self._before_cancel = before_cancel
        sizer = wx.BoxSizer(wx.VERTICAL)
        # No mnemonic: the list is focused already (see quick_composer.py).
        prompt = wx.StaticText(self)
        prompt.SetLabelText(title)
        sizer.Add(prompt, 0, wx.ALL, 8)
        self.list = TypeAheadListBox(self, choices=self._links, size=(480, 160))
        self.list.SetSelection(0)
        sizer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        open_button = wx.Button(self, wx.ID_OK, i18n.t("open_link"))
        open_button.SetDefault()
        buttons.Add(open_button, 0, wx.RIGHT, 8)
        buttons.Add(wx.Button(self, wx.ID_CANCEL, i18n.t("cancel")))
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CANCEL)
        # Escape and the close box both end up here.
        self.Bind(wx.EVT_BUTTON, self._on_cancel, id=wx.ID_CANCEL)

        # A double click opens it, as Enter does.
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self.EndModal(wx.ID_OK))
        self.list.SetFocus()

    def _on_cancel(self, _event):
        if self._before_cancel is not None:
            self._before_cancel()
        self.EndModal(wx.ID_CANCEL)

    def url(self) -> str:
        index = self.list.GetSelection()
        return self._links[index] if 0 <= index < len(self._links) else ""
