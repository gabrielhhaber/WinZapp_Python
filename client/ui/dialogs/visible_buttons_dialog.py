"""Settings > Interface: a checked list of the optional controls on a screen."""

import wx

from core.button_visibility import SCREENS, control_id, hidden_buttons
from core.checklist_control import ChecklistCtrl
from core.type_ahead_controls import TypeAheadChoice


class VisibleButtonsDialog(wx.Dialog):
    def __init__(self, parent, i18n, hidden):
        super().__init__(parent, title=i18n.t("visible_buttons_title"),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self._i18n = i18n
        self._hidden = set(hidden)
        self._screen_index = 0
        self._screens = tuple(SCREENS)
        self._groups = {screen: dict(controls) for screen, (_, controls) in SCREENS.items()}
        self._rows = ()
        sizer = wx.BoxSizer(wx.VERTICAL)
        screen_label = wx.StaticText(self, label=i18n.t("visible_buttons_screen"))
        sizer.Add(screen_label, 0, wx.ALL, 8)
        self._screen = TypeAheadChoice(
            self, choices=[self._label(label) for label, _ in SCREENS.values()],
            name=screen_label.GetLabelText())
        self._screen.SetSelection(0)
        self._screen.Bind(wx.EVT_CHOICE, self._change_screen)
        sizer.Add(self._screen, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        list_label = wx.StaticText(self, label=i18n.t("visible_buttons_list"))
        sizer.Add(list_label, 0, wx.ALL, 8)
        self._list = ChecklistCtrl(self, name=list_label.GetLabelText(), size=(420, 220))
        sizer.Add(self._list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        restore = wx.Button(self, label=i18n.t("visible_buttons_restore"))
        restore.Bind(wx.EVT_BUTTON, self._restore_screen)
        sizer.Add(restore, 0, wx.ALL, 8)

        buttons = wx.StdDialogButtonSizer()
        ok = wx.Button(self, wx.ID_OK, i18n.t("ok"))
        ok.SetDefault()
        buttons.AddButton(ok)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, i18n.t("cancel")))
        buttons.Realize()
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self.SetSizerAndFit(sizer)
        self.CentreOnParent()
        self._show_screen()
        self._screen.SetFocus()

    def _label(self, key):
        return self._i18n.t(key).replace("&", "").partition(" alt+")[0].rstrip("… .")

    def _store_screen(self):
        self._hidden.update(self._rows)
        self._hidden.difference_update(self._list.get_checked())

    def _show_screen(self):
        screen = self._screens[self._screen_index]
        labels = self._groups[screen]
        self._rows = tuple(control_id(screen, key) for key in labels)
        self._list.Freeze()
        try:
            self._list.clear()
            for key, label in zip(self._rows, labels.values()):
                self._list.add_row(key, self._label(label), checked=key not in self._hidden)
            self._list.select_row(0)
        finally:
            self._list.Thaw()

    def _change_screen(self, event):
        self._store_screen()
        self._screen_index = self._screen.GetSelection()
        self._show_screen()

    def _restore_screen(self, event):
        self._list.Freeze()
        try:
            self._list.set_checked(self._rows)
        finally:
            self._list.Thaw()

    def choices(self):
        self._store_screen()
        return sorted(self._hidden)


def edit_visible_buttons(parent):
    main_window = parent.main_window
    pending = getattr(parent, "_pending_hidden_buttons", None)
    saved = hidden_buttons(main_window.settings)
    dialog = VisibleButtonsDialog(parent, main_window.i18n, saved if pending is None else pending)
    try:
        if dialog.ShowModal() == wx.ID_OK:
            choices = dialog.choices()
            if set(choices) != (saved if pending is None else set(pending)):
                parent._pending_hidden_buttons = choices
                parent._mark_dirty()
    finally:
        dialog.Destroy()
