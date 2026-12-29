"""WinZapp – scheduled message windows.

ScheduleMessageDialog asks for the text (or a photo or video, with the text as
its caption), the date (typed in the app's own format) and the time (picked
from lists, core/time_choices.py) of a message to send later. ScheduledMessagesDialog lists a
chat's pending ones and unschedules the selected one. Plain wx controls, each
with its label, so a screen reader reads them. The rules are
core/scheduled_messages.py.
"""

import datetime
import os
import time

import wx

from ui.optional_button import OptionalButton

from core import scheduled_messages as sm
from core import time_choices as tc
from core.type_ahead_controls import TypeAheadChoice
from ui.accessible import split_mnemonic


def _formats(main_window):
    """The date and time formats of these windows, in the clock the hour is
    picked in."""
    t = main_window.i18n.t
    return t("date_fmt"), tc.time_format(main_window.settings, t("time_fmt"))


class ScheduleMessageDialog(wx.Dialog):
    """After ``wx.ID_OK``: :attr:`text`, :attr:`when` (epoch seconds) and
    :attr:`attachment` (the path of the photo or video to send, or "")."""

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
        self.attachment = ""
        self._choosing = False      # Enter is closing a dropped-down list
        date_fmt, time_fmt = _formats(main_window)
        now = time.time()
        if when is None or when - now < sm.MIN_SECONDS:     # a new one, or one already due
            when = sm.default_when(now)
        date_text, _ = sm.format_when(when, date_fmt, time_fmt)
        self._twelve = tc.uses_12_hour(main_window.settings, time_fmt)
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(wx.StaticText(panel, label=t("schedule_error_window")), 0, wx.ALL, 8)
        self._text_label = wx.StaticText(panel, label=t("schedule_text_label"))
        self._text = self._field(panel, sizer, t("schedule_text_label"), text, multiline=True,
                                 caption=self._text_label)
        if target and pick_chats:       # a new message: it may carry a photo or video
            self._build_attachment(panel, sizer)
        self._date = self._field(panel, sizer, t("schedule_date_label"), date_text)
        self._hour, self._minute, self._meridiem = self._build_time(panel, sizer, when)
        if target and pick_chats:
            self._summary = wx.TextCtrl(panel, value=self._summary_text(),
                                        style=wx.TE_READONLY | wx.TE_MULTILINE,
                                        size=(-1, 50))
            self._summary.SetName(split_mnemonic(t("schedule_chats_summary_label"))[0])
            sizer.Add(wx.StaticText(panel, label=t("schedule_chats_summary_label")), 0,
                      wx.LEFT | wx.RIGHT | wx.TOP, 8)
            sizer.Add(self._summary, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
            more = OptionalButton(
                panel, main_window, "schedule", "schedule_chats_button",
                label=t("schedule_chats_button"))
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

    def _build_time(self, panel, sizer, when):
        """The hour, the minute and (in the 12-hour picker only) AM/PM: plain
        read-only choices, each with its own label, in Tab order. The AM/PM
        choice does not exist in the 24-hour picker, so Tab cannot reach it."""
        t = self._mw.i18n.t
        moment = datetime.datetime.fromtimestamp(when)
        hour_i, minute_i, meridiem_i = tc.selection_for(moment.hour, moment.minute, self._twelve)
        hour = self._pick_list(panel, sizer, t("schedule_hour_label"),
                               tc.hour_choices(self._twelve), hour_i)
        minute = self._pick_list(panel, sizer, t("schedule_minute_label"),
                                 tc.minute_choices(), minute_i)
        meridiem = None if meridiem_i is None else self._pick_list(
            panel, sizer, t("schedule_meridiem_label"), tc.meridiem_choices(), meridiem_i)
        return hour, minute, meridiem

    def _pick_list(self, panel, sizer, label, items, index):
        sizer.Add(wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        choice = TypeAheadChoice(panel, choices=items)
        choice.SetName(split_mnemonic(label)[0])
        choice.SetSelection(index)
        choice.Bind(wx.EVT_CHAR_HOOK, self._on_list_key)
        sizer.Add(choice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        return choice

    def _on_list_key(self, event):
        """With a list dropped down Enter only chooses, even if the key reaches
        the default button too: it would schedule with the minute still unpicked."""
        if (event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                and event.GetEventObject().is_dropped_down()):
            self._choosing = True
            wx.CallAfter(self._chosen)
        event.Skip()

    def _chosen(self):
        if self:
            self._choosing = False

    def _summary_text(self) -> str:
        return ", ".join(name for _jid, name in self.targets)

    def _on_more_chats(self, event=None):
        from ui.dialogs.schedule_chats_dialog import ScheduleChatsDialog
        chats, names = self._pick_chats()
        dlg = ScheduleChatsDialog(self, self._mw.i18n, chats, names,
                                  [jid for jid, _name in self.targets],
                                  speak=self._mw.speak_output.output)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            self.targets = dlg.targets
        finally:
            dlg.Destroy()
        self._summary.SetValue(self._summary_text())

    def _build_attachment(self, panel, sizer):
        t = self._mw.i18n.t
        sizer.Add(wx.StaticText(panel, label=t("schedule_attached_label")), 0,
                  wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._file = wx.TextCtrl(panel, value=t("schedule_attached_none"), style=wx.TE_READONLY)
        self._file.SetName(split_mnemonic(t("schedule_attached_label"))[0])
        sizer.Add(self._file, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        attach = OptionalButton(
            panel, self._mw, "schedule", "schedule_attach_button", label=t("schedule_attach_button"))
        attach.Bind(wx.EVT_BUTTON, self._on_attach)
        self._remove = wx.Button(panel, label=t("schedule_attach_remove"))
        self._remove.Bind(wx.EVT_BUTTON, self._on_remove_attachment)
        self._remove.Disable()
        row.Add(attach, 0, wx.RIGHT, 5)
        row.Add(self._remove, 0)
        sizer.Add(row, 0, wx.LEFT | wx.TOP, 8)

    def _on_attach(self, event=None):
        t = self._mw.i18n.t
        wildcard = "|".join((
            t("schedule_attach_wildcard") + "|" + ";".join(
                "*" + ext for ext in sm.IMAGE_EXTENSIONS + sm.VIDEO_EXTENSIONS),
            "*.*|*.*"))
        dlg = wx.FileDialog(self, t("schedule_attach_title"), wildcard=wildcard,
                            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            path = dlg.GetPath()
        finally:
            dlg.Destroy()
        problem = sm.attachment_problem(path)
        if problem:
            wx.MessageBox(t(problem), t("schedule_title"), wx.OK | wx.ICON_WARNING, self)
            return
        self._set_attachment(path)

    def _on_remove_attachment(self, event=None):
        self._set_attachment("")
        self._text.SetFocus()

    def _set_attachment(self, path):
        """Show the chosen file and call the text field a caption while a file is attached."""
        t = self._mw.i18n.t
        self.attachment = path
        self._file.SetValue(os.path.basename(path) if path else t("schedule_attached_none"))
        self._remove.Enable(bool(path))
        label = t("schedule_caption_label" if path else "schedule_text_label")
        self._text_label.SetLabel(label)
        self._text.SetName(split_mnemonic(label)[0])

    @staticmethod
    def _field(panel, sizer, label, value, multiline=False, caption=None):
        sizer.Add(caption or wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        ctrl = wx.TextCtrl(panel, value=value,
                           style=wx.TE_MULTILINE if multiline else 0,
                           size=(-1, 90) if multiline else wx.DefaultSize)
        ctrl.SetName(split_mnemonic(label)[0])
        sizer.Add(ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        return ctrl

    def _on_ok(self, event=None):
        if self._choosing:
            return
        i18n = self._mw.i18n
        date_fmt, time_fmt = _formats(self._mw)
        clock = tc.moment_from(
            self._hour.GetSelection(), self._minute.GetSelection(),
            self._meridiem.GetSelection() if self._meridiem is not None else None, self._twelve)
        when = sm.when_of(self._date.GetValue(), date_fmt, clock)
        text = self._text.GetValue().strip()
        problem = sm.validate(text, when, time.time(), self.attachment)
        if problem in ("schedule_media_unsupported", "schedule_media_too_large"):
            wx.MessageBox(i18n.t(problem), i18n.t("schedule_title"), wx.OK | wx.ICON_WARNING, self)
            return
        if problem:
            example_date, _ = sm.format_when(time.time(), date_fmt, time_fmt)
            if when is None:
                problem = "schedule_date_invalid"
            wx.MessageBox(i18n.t(problem).format(date=example_date),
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
        date_fmt, time_fmt = _formats(main_window)
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(wx.StaticText(panel, label=t("schedule_list_label")), 0, wx.LEFT | wx.TOP, 8)
        self._list = wx.ListBox(panel, choices=[sm.row_text(i, i18n, date_fmt, time_fmt)  # no type-ahead: rows are message text
                                                for i in self._items], size=(520, 220))
        self._list.SetName(split_mnemonic(t("schedule_list_label"))[0])
        if self._items:
            self._list.SetSelection(0)
        sizer.Add(self._list, 1, wx.EXPAND | wx.ALL, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        remove = wx.Button(panel, label=t("schedule_unschedule_button"))
        remove.Bind(wx.EVT_BUTTON, lambda event: self._pick("unschedule"))
        buttons.Add(remove, 0, wx.ALL, 5)
        edit = OptionalButton(
            panel, main_window, "scheduled_messages", "schedule_edit_button",
            label=t("schedule_edit_button"))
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
        if action == "edit" and self._items[index].get("kind", "text") != "text":
            # the file is not kept here, so a media cannot be scheduled again
            wx.MessageBox(self._mw.i18n.t("schedule_edit_media_unsupported"),
                          self._mw.i18n.t("schedule_list_title"), wx.OK | wx.ICON_INFORMATION, self)
            return
        self.item = self._items[index]
        self.chosen = self.item["id"]
        self.action = action
        self.EndModal(wx.ID_OK)
