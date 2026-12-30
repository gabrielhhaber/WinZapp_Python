"""WinZapp – the window that asks which of two equal local times is meant.

When the clocks go back, a time such as 02:30 is shown twice. The window says
so and offers the two moments as two radio buttons whose names tell them apart
(the first or the second occurrence, the local time and the offset from UTC),
with the standard OK and Cancel buttons. The rules are core/moment_choice.py;
it is used wherever a person types a date and a time (scheduled messages, events).
"""

import wx

from core import moment_choice as mc
from ui.accessible import split_mnemonic


class MomentChoiceDialog(wx.Dialog):
    """After ``wx.ID_OK``: :attr:`moment` is the one chosen (seconds since the epoch)."""

    def __init__(self, parent, i18n, title, options, time_text):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        t = i18n.t
        self._options = list(options)
        self.moment = self._options[0]
        labels = mc.option_labels(self._options, time_text, t)
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        question = wx.StaticText(panel, label=t("time_twice"))
        question.Wrap(420)
        sizer.Add(question, 0, wx.ALL, 8)
        self._radios = []
        for position, label in enumerate(labels):
            radio = wx.RadioButton(panel, label=label, style=wx.RB_GROUP if position == 0 else 0)
            radio.SetName(split_mnemonic(label)[0])
            radio.SetValue(position == 0)
            sizer.Add(radio, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            self._radios.append(radio)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        ok = wx.Button(panel, wx.ID_OK, label=t("ok"))
        ok.Bind(wx.EVT_BUTTON, self._on_ok)
        ok.SetDefault()
        buttons.Add(ok, 0, wx.ALL, 5)
        buttons.Add(wx.Button(panel, wx.ID_CANCEL, label=t("cancel")), 0, wx.ALL, 5)
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.RIGHT | wx.BOTTOM, 8)
        panel.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.Fit()
        self.CentreOnParent()
        self._radios[0].SetFocus()

    def _on_ok(self, event=None):
        for radio, moment in zip(self._radios, self._options):
            if radio.GetValue():
                self.moment = moment
        self.EndModal(wx.ID_OK)


def pick_moment(parent, i18n, title, options, time_text, usable=None):
    """The moment to use among *options* (what a typed date and time can mean), or None
    when the person cancels. One usable moment is used without asking; none usable
    leaves the first, for the caller's own checks to refuse."""
    good = [o for o in options if usable is None or usable(o)]
    if len(good) == 1:
        return good[0]
    if len(good) != 2:
        return options[0] if options else None
    dialog = None
    try:
        dialog = MomentChoiceDialog(parent, i18n, title, good, time_text)
        return dialog.moment if dialog.ShowModal() == wx.ID_OK else None
    finally:
        if dialog is not None:
            dialog.Destroy()
