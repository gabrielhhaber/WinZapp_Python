"""Settings > Accessibility > Spoken content > "Reading order...": the order
in which a message-list row reads its five parts. The rules live in
``ui.conversation_panel.row_order``; only the message list follows it.

Keyboard: the list holds the five parts; "Move up" / "Move down" (or Alt+Up /
Alt+Down on the list) move the selected part and keep it selected, so a screen
reader announces its new place. A read-only line shows an example row.
"""
import wx

from ui.conversation_panel import row_order as ro
from core.type_ahead_controls import TypeAheadListBox

_LABEL_KEYS = {
    ro.MESSAGE: "message_row_field_message",
    ro.SENDER: "message_row_field_sender",
    ro.REPLY: "message_row_field_reply",
    ro.TIME: "message_row_field_time",
    ro.STATUS: "message_row_field_status",
}


def field_label(i18n, field: str) -> str:
    return i18n.t(_LABEL_KEYS[field])


def moved(order, index: int, step: int):
    """*order* with the part at *index* moved by *step* (-1 up, +1 down), and
    the part's new index. Unchanged at either end."""
    target = index + step
    if not 0 <= index < len(order) or not 0 <= target < len(order):
        return list(order), index
    items = list(order)
    items[index], items[target] = items[target], items[index]
    return items, target


def example_row(i18n, order, pause_after_message: bool = False) -> str:
    """A sample row in *order*, with the app's own words for the parts."""
    return ro.compose_row(
        order, i18n.t("message_row_sample_body"), "Milo",
        i18n.t("replying_to").format(name="Ana"), "12:11", i18n.t("status_read"),
        pause_after_message)


class MessageRowOrderDialog(wx.Dialog):
    def __init__(self, parent, i18n, order, pause_after_message: bool = False):
        super().__init__(parent, title=i18n.t("message_row_order_title"))
        self._i18n = i18n
        self._pause_after_message = pause_after_message
        self._order = list(order if ro.valid_order(order) else ro.NAME_FIRST)

        root = wx.BoxSizer(wx.VERTICAL)
        label = wx.StaticText(self, label=i18n.t("message_row_order_list_label"))
        root.Add(label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._list = TypeAheadListBox(self, choices=self._labels(),
                                name=i18n.t("message_row_order_list_label").replace("&", ""))
        root.Add(self._list, 1, wx.EXPAND | wx.ALL, 8)
        self._list.SetSelection(0)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self._up = wx.Button(self, label=i18n.t("message_row_move_up"))
        self._down = wx.Button(self, label=i18n.t("message_row_move_down"))
        buttons.Add(self._up, 0, wx.RIGHT, 8)
        buttons.Add(self._down, 0)
        root.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        example_label = wx.StaticText(self, label=i18n.t("message_row_example_label"))
        root.Add(example_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._example = wx.TextCtrl(
            self, value="", style=wx.TE_READONLY | wx.TE_DONTWRAP,
            name=i18n.t("message_row_example_label").replace("&", ""))
        root.Add(self._example, 0, wx.EXPAND | wx.ALL, 8)

        ok = wx.Button(self, wx.ID_OK, label=i18n.t("ok"))
        cancel = wx.Button(self, wx.ID_CANCEL, label=i18n.t("cancel"))
        ok.SetDefault()
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(ok, 0, wx.RIGHT, 8)
        row.Add(cancel, 0)
        root.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self.SetSizerAndFit(root)
        self.SetAffirmativeId(wx.ID_OK)
        self.SetEscapeId(wx.ID_CANCEL)

        self._up.Bind(wx.EVT_BUTTON, lambda e: self._move(-1))
        self._down.Bind(wx.EVT_BUTTON, lambda e: self._move(1))
        self._list.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self._refresh()
        self._list.SetFocus()

    @property
    def order(self):
        return list(self._order)

    def _labels(self):
        return [field_label(self._i18n, f) for f in self._order]

    def _refresh(self):
        self._example.ChangeValue(example_row(self._i18n, self._order, self._pause_after_message))

    def _move(self, step: int):
        index = self._list.GetSelection()
        if index == wx.NOT_FOUND:
            return
        self._order, new_index = moved(self._order, index, step)
        self._list.Set(self._labels())
        self._list.SetSelection(new_index)
        self._refresh()
        self._list.SetFocus()

    def _on_key(self, event):
        if event.AltDown() and event.GetKeyCode() in (wx.WXK_UP, wx.WXK_DOWN):
            self._move(-1 if event.GetKeyCode() == wx.WXK_UP else 1)
            return
        event.Skip()
