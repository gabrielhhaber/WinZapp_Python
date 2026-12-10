"""WinZapp – scheduled message windows.

ScheduleMessageDialog asks for the text and the date and time (typed in the
app's own formats) of a message to send later. ScheduledMessagesDialog lists a
chat's pending ones and unschedules the selected one. Plain wx controls, each
with its label, so a screen reader reads them. The rules are
core/scheduled_messages.py.
"""

import time

import wx

from core import scheduled_messages as sm
from ui.accessible import split_mnemonic


def _formats(i18n):
    return i18n.t("date_fmt"), i18n.t("time_fmt")


class ScheduleMessageDialog(wx.Dialog):
    """After ``wx.ID_OK``: :attr:`text` and :attr:`when` (epoch seconds)."""

    def __init__(self, main_window, text="", when=None, target=None, pick_chats=None):
        """*target* is the (jid, name) of the open chat and *pick_chats* a
        function giving the (chats, names) that can be chosen; with both, the
        window offers to send to more chats (:attr:`targets`)."""
        self._mw = main_window
        self._pick_chats = pick_chats
        self.targets = [target] if target else []
        i18n = main_window.i18n
        t = i18n.t
        super().__init__(main_window, title=t("schedule_title"),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.text = ""
        self.when = 0
        date_fmt, time_fmt = _formats(i18n)
        now = time.time()
        if when is None or when - now < sm.MIN_SECONDS:     # a new one, or one already due
            when = sm.default_when(now)
        date_text, time_text = sm.format_when(when, date_fmt, time_fmt)
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(wx.StaticText(panel, label=t("schedule_error_window")), 0, wx.ALL, 8)
        self._text = self._field(panel, sizer, t("schedule_text_label"), text, multiline=True)
        self._date = self._field(panel, sizer, t("schedule_date_label"), date_text)
        self._time = self._field(panel, sizer, t("schedule_time_label"), time_text)
        if target and pick_chats:
            self._summary = wx.TextCtrl(panel, value=self._summary_text(),
                                        style=wx.TE_READONLY | wx.TE_MULTILINE,
                                        size=(-1, 50))
            self._summary.SetName(split_mnemonic(t("schedule_chats_summary_label"))[0])
            sizer.Add(wx.StaticText(panel, label=t("schedule_chats_summary_label")), 0,
                      wx.LEFT | wx.RIGHT | wx.TOP, 8)
            sizer.Add(self._summary, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
            more = wx.Button(panel, label=t("schedule_chats_button"))
            more.Bind(wx.EVT_BUTTON, self._on_more_chats)
            sizer.Add(more, 0, wx.LEFT | wx.TOP, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        ok = wx.Button(panel, wx.ID_OK, label=t("schedule_button"))
        ok.Bind(wx.EVT_BUTTON, self._on_ok)
        ok.SetDefault()
        buttons.Add(ok, 0, wx.ALL, 5)
        buttons.Add(wx.Button(panel, wx.ID_CANCEL, label=t("cancel")), 0, wx.ALL, 5)
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.RIGHT | wx.BOTTOM, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.SetMinSize((420, 320))
        self.Fit()
        self.CentreOnParent()
        self._text.SetFocus()

    def _summary_text(self) -> str:
        return ", ".join(name for _jid, name in self.targets)

    def _on_more_chats(self, event=None):
        from ui.dialogs.schedule_chats_dialog import ScheduleChatsDialog
        chats, names = self._pick_chats()
        dlg = ScheduleChatsDialog(self, self._mw.i18n, chats, names,
                                  [jid for jid, _name in self.targets])
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            self.targets = dlg.targets
        finally:
            dlg.Destroy()
        self._summary.SetValue(self._summary_text())

    @staticmethod
    def _field(panel, sizer, label, value, multiline=False):
        sizer.Add(wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        ctrl = wx.TextCtrl(panel, value=value,
                           style=wx.TE_MULTILINE if multiline else 0,
                           size=(-1, 90) if multiline else wx.DefaultSize)
        ctrl.SetName(split_mnemonic(label)[0])
        sizer.Add(ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        return ctrl

    def _on_ok(self, event=None):
        i18n = self._mw.i18n
        date_fmt, time_fmt = _formats(i18n)
        when = sm.parse_when(self._date.GetValue(), self._time.GetValue(), date_fmt, time_fmt)
        text = self._text.GetValue().strip()
        problem = sm.validate(text, when, time.time())
        if problem:
            example_date, example_time = sm.format_when(time.time(), date_fmt, time_fmt)
            if when is None:
                problem = "schedule_date_invalid"
            wx.MessageBox(i18n.t(problem).format(date=example_date, time=example_time),
                          i18n.t("schedule_title"), wx.OK | wx.ICON_WARNING, self)
            return
        self.text, self.when = text, when
        self.EndModal(wx.ID_OK)


class ScheduledMessagesDialog(wx.Dialog):
    """A chat's pending scheduled messages. After ``wx.ID_OK``, :attr:`chosen`
    is the id of the one picked and :attr:`action` what to do with it
    ("unschedule", or "edit": unschedule it and schedule another, since
    WhatsApp has no editing), :attr:`item` the row."""

    def __init__(self, main_window, items):
        self._mw = main_window
        self._items = list(items)
        i18n = main_window.i18n
        t = i18n.t
        super().__init__(main_window, title=t("schedule_list_title"),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.chosen = ""
        self.action = ""
        self.item = None
        date_fmt, time_fmt = _formats(i18n)
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(wx.StaticText(panel, label=t("schedule_list_label")), 0, wx.LEFT | wx.TOP, 8)
        self._list = wx.ListBox(panel, choices=[sm.row_text(i, i18n, date_fmt, time_fmt)
                                                for i in self._items], size=(520, 220))
        self._list.SetName(split_mnemonic(t("schedule_list_label"))[0])
        if self._items:
            self._list.SetSelection(0)
        sizer.Add(self._list, 1, wx.EXPAND | wx.ALL, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        remove = wx.Button(panel, label=t("schedule_unschedule_button"))
        remove.Bind(wx.EVT_BUTTON, lambda event: self._pick("unschedule"))
        buttons.Add(remove, 0, wx.ALL, 5)
        edit = wx.Button(panel, label=t("schedule_edit_button"))
        edit.Bind(wx.EVT_BUTTON, lambda event: self._pick("edit"))
        buttons.Add(edit, 0, wx.ALL, 5)
        buttons.Add(wx.Button(panel, wx.ID_CANCEL, label=t("close")), 0, wx.ALL, 5)
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.RIGHT | wx.BOTTOM, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.Fit()
        self.CentreOnParent()
        self._list.SetFocus()

    def _pick(self, action):
        index = self._list.GetSelection()
        if index == wx.NOT_FOUND:
            return
        self.item = self._items[index]
        self.chosen = self.item["id"]
        self.action = action
        self.EndModal(wx.ID_OK)
