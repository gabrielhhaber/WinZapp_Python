"""The "Export chat" window: the whole chat or a period, then where to save.

It stays open while the file is written, so the export can be stopped (Cancel,
Escape), and says there how it ended. What is exported is decided in
core/chat_export.py; the panel gives the function that does it.
"""
import datetime
import logging

import wx

from core import chat_export
from core.locale_format import typed_pattern
from ui.accessible import split_mnemonic
from ui.dialogs.background_work import BackgroundWork

#: What the period starts with: the last month.
_DEFAULT_DAYS = 30


class ChatExportDialog(BackgroundWork, wx.Dialog):
    def __init__(self, parent, main_window, title, export):
        """*export(title, path, days, stopped, progress)* does the work, off the
        window's thread; *days* is None for the whole chat."""
        self._init_background(main_window)
        self._title, self._export = title, export
        t = self._i18n.t
        # Read once: the days are read back with the format they were shown in.
        self._date_format = typed_pattern(t, "date")
        super().__init__(parent, title=t("chat_export_title"),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(panel, label=t("chat_export_intro"))
        intro.Wrap(480)
        sizer.Add(intro, 0, wx.ALL, 8)
        self._all = wx.RadioButton(panel, label=t("chat_export_all"), style=wx.RB_GROUP)
        self._period = wx.RadioButton(panel, label=t("chat_export_period"))
        for choice in (self._all, self._period):
            choice.Bind(wx.EVT_RADIOBUTTON, self._on_choice)
            sizer.Add(choice, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        today = datetime.date.today()
        self._first = self._day(panel, sizer, "chat_export_from",
                                today - datetime.timedelta(days=_DEFAULT_DAYS))
        self._last = self._day(panel, sizer, "chat_export_to", today)
        self._status = wx.StaticText(panel, label="")
        sizer.Add(self._status, 0, wx.EXPAND | wx.ALL, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self._start = wx.Button(panel, label=t("chat_export_button"))
        self._start.Bind(wx.EVT_BUTTON, self._on_start)
        self._start.SetDefault()
        self._leave = wx.Button(panel, wx.ID_CANCEL, label=t("cancel"))
        self._leave.Bind(wx.EVT_BUTTON, self._on_close)
        buttons.Add(self._start, 0, wx.ALL, 5)
        buttons.Add(self._leave, 0, wx.ALL, 5)
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.RIGHT | wx.BOTTOM, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
        self._on_choice()
        self.Fit()
        self.CentreOnParent()
        self._all.SetFocus()

    def _day(self, panel, sizer, key, day):
        label = self._i18n.t(key)
        sizer.Add(wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        field = wx.TextCtrl(panel, value=day.strftime(self._date_format))
        field.SetName(split_mnemonic(label)[0])
        sizer.Add(field, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        return field

    def _controls(self):
        return self._all, self._period, self._start

    def _on_choice(self, event=None):
        for field in (self._first, self._last):
            field.Enable(self._period.GetValue() and not self._busy)

    def _on_start(self, event=None):
        if self._busy:
            return
        days = None
        if self._period.GetValue():
            days = chat_export.period(self._first.GetValue(), self._last.GetValue(), self._date_format)
            if days is None:
                example = datetime.date.today().strftime(self._date_format)
                wx.MessageBox(self._i18n.t("chat_export_date_invalid").format(date=example),
                              self._i18n.t("chat_export_title"), wx.OK | wx.ICON_WARNING, self)
                self._first.SetFocus()
                return
        path = self._ask_path()
        # The file window runs its own loop: this one may be closing by now.
        if path and self and not self._closed.is_set():
            self._run_export(path, days)

    def _ask_path(self) -> str:
        t = self._i18n.t
        with wx.FileDialog(
                self, t("chat_export_title"),
                defaultFile=chat_export.file_name(t("chat_export_file_name").format(name=self._title)),
                wildcard=f"{t('chat_export_wildcard')} (*.txt)|*.txt",
                style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            return dialog.GetPath() if dialog.ShowModal() == wx.ID_OK else ""

    def _run_export(self, path, days):
        self._busy = True
        # Before the focused button is disabled, or the focus would be lost.
        self._leave.SetLabel(self._i18n.t("cancel"))
        self._leave.SetFocus()
        self._set_enabled(False)
        self._announce(self._i18n.t("chat_export_running"))
        closed = self._closed

        def work():
            try:
                return self._export(self._title, path, days, closed.is_set,
                                    lambda count: wx.CallAfter(self._on_progress, count, closed))
            except chat_export.ExportStopped:
                return None         # closed here, or the chat was locked: nothing was saved
            except Exception as error:
                logging.warning("[chat_export] failed: %s", type(error).__name__)
                return "chat_export_failed"

        self._run_async(work, self._on_done)

    def _set_enabled(self, enabled):
        for control in self._controls():
            control.Enable(enabled)
        self._on_choice()

    def _on_progress(self, count, closed):
        if not closed.is_set():
            self._announce(self._i18n.t("chat_export_progress").format(count=count))

    def _on_done(self, result):
        self._busy = False
        self._set_enabled(True)
        self._leave.SetLabel(self._i18n.t("close"))
        self._announce(self._outcome(result))

    def _outcome(self, result) -> str:
        t = self._i18n.t
        if result is None:
            return t("chat_export_failed")
        if isinstance(result, str):
            return t(result)
        said = [t("chat_export_done").format(count=result.written) if result.written
                else t("chat_export_empty")]
        if result.temporary:
            said.append(t("chat_export_temporary").format(count=result.temporary))
        return " ".join(said)
