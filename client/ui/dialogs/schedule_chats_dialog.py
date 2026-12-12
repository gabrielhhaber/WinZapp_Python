"""WinZapp – the chats a scheduled message goes to.

A search box and a list of chats with a check box each, at most five ticked
(core/scheduled_messages.MAX_TARGETS, like a forward). The tick state lives in
a plain dict keyed by JID, so a search that narrows the list never loses it.
Plain wx controls, each with its label, so a screen reader reads them.
"""

import wx

from core import scheduled_messages as sm
from ui.accessible import split_mnemonic
from core.type_ahead_controls import TypeAheadCheckListBox


class ScheduleChatsDialog(wx.Dialog):
    """After ``wx.ID_OK``: :attr:`targets`, the (jid, name) of the chats ticked."""

    def __init__(self, parent, i18n, chats, names, checked=()):
        t = i18n.t
        super().__init__(parent, title=t("schedule_chats_title"),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER, size=(420, 480))
        self._i18n = i18n
        self._all = [(c.get("remoteJid", ""), n) for c, n in zip(chats, names)
                     if c.get("remoteJid")]
        self._names = dict(self._all)
        self._checked = {jid: self._names[jid] for jid in checked if jid in self._names}
        self._shown = list(self._all)
        self.targets = []
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(wx.StaticText(panel, label=t("forward_search_label")), 0,
                  wx.LEFT | wx.TOP | wx.RIGHT, 6)
        self._search = wx.TextCtrl(panel)
        self._search.SetName(split_mnemonic(t("forward_search_label"))[0])
        self._search.SetHint(t("search_conversations"))
        sizer.Add(self._search, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
        label = t("schedule_chats_label").format(count=sm.MAX_TARGETS)
        sizer.Add(wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT, 6)
        self._list = TypeAheadCheckListBox(panel, choices=[n for _j, n in self._shown])
        self._list.SetName(split_mnemonic(label)[0])
        sizer.Add(self._list, 1, wx.EXPAND | wx.ALL, 6)
        buttons = wx.StdDialogButtonSizer()
        ok = wx.Button(panel, wx.ID_OK, label=t("ok"))
        ok.Bind(wx.EVT_BUTTON, self._on_ok)
        buttons.AddButton(ok)
        buttons.AddButton(wx.Button(panel, wx.ID_CANCEL, label=t("cancel")))
        buttons.Realize()
        sizer.Add(buttons, 0, wx.EXPAND | wx.ALL, 6)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        ok.SetDefault()
        self._render()
        self._search.Bind(wx.EVT_TEXT, self._on_search)
        self._search.Bind(wx.EVT_KEY_DOWN, self._on_search_key)
        self._list.Bind(wx.EVT_CHECKLISTBOX, self._on_check)
        self.CentreOnParent()
        self._search.SetFocus()

    def _render(self) -> None:
        self._list.Set([n for _j, n in self._shown])
        for i, (jid, _name) in enumerate(self._shown):
            self._list.Check(i, jid in self._checked)
        if self._shown:
            self._list.SetSelection(0)

    def _on_search(self, event=None) -> None:
        query = self._search.GetValue().strip().lower()
        self._shown = [(j, n) for j, n in self._all if query in n.lower()]
        self._render()

    def _on_search_key(self, event) -> None:
        if event.GetKeyCode() == wx.WXK_DOWN and self._shown:
            self._list.SetFocus()
            return
        event.Skip()

    def _on_check(self, event) -> None:
        row = event.GetInt()
        if not 0 <= row < len(self._shown):
            return
        jid, name = self._shown[row]
        if self._list.IsChecked(row):
            if not sm.can_add_target(self._checked, jid):
                self._list.Check(row, False)          # refused, never trimmed
                wx.MessageBox(self._i18n.t("schedule_chats_limit").format(count=sm.MAX_TARGETS),
                              self._i18n.t("schedule_title"), wx.OK | wx.ICON_WARNING, self)
                return
            self._checked[jid] = name
        else:
            self._checked.pop(jid, None)

    def _on_ok(self, event=None) -> None:
        if not self._checked:
            wx.MessageBox(self._i18n.t("schedule_chats_none"), self._i18n.t("schedule_title"),
                          wx.OK | wx.ICON_WARNING, self)
            return
        self.targets = list(self._checked.items())
        self.EndModal(wx.ID_OK)
