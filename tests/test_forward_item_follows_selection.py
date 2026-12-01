"""The context menu's "Forward" does what Ctrl+Shift+E does with messages marked.

Reported twice (Neonize users, 2026-11 and 2026-12): forwarding several marked
messages "often forwards only one". The second report's log shows the keys
(Ctrl+Space on two messages, Shift+F10) and then a single forward-messages
request, for the focused message only: the menu's "Forward" item carries
Ctrl+Shift+E in its label, and that shortcut forwards the whole selection while
Settings > User Interface > "Substituir atalhos por ações em massa" is on (the
default), but the item itself always forwarded just the focused message. Both
now share ConversationsPanel._on_forward_item().
"""

import pytest

from ui.conversations import ConversationsPanel


class _MainWindow:
    def __init__(self, bulk):
        self.settings = {"user_interface": {"bulk_action_shortcuts": bulk}}


class _Panel:
    _bulk_shortcuts_enabled = ConversationsPanel._bulk_shortcuts_enabled
    _on_forward_item = ConversationsPanel._on_forward_item
    _on_accel_forward = ConversationsPanel._on_accel_forward

    def __init__(self, selected=(), bulk=True):
        self.main_window = _MainWindow(bulk)
        self.selected_messages = set(selected)
        self._sorted_messages = [{"key": {"id": "A"}}, {"key": {"id": "B"}}]
        self.messages_list = self
        self.calls = []

    def GetFirstSelected(self):
        return 1

    def _on_mass_forward_messages(self, event):
        self.calls.append(("mass", None))

    def _on_menu_forward(self, msg, msgs_list=None):
        self.calls.append(("single", msg["key"]["id"]))


MSG = {"key": {"id": "B"}}


@pytest.mark.parametrize("entry", ["menu", "shortcut"])
def test_marked_messages_are_forwarded_together(entry):
    panel = _Panel(selected={"A", "B"})
    panel._on_forward_item(MSG) if entry == "menu" else panel._on_accel_forward(None)
    assert panel.calls == [("mass", None)]


@pytest.mark.parametrize("entry", ["menu", "shortcut"])
def test_nothing_marked_forwards_the_focused_message(entry):
    panel = _Panel()
    panel._on_forward_item(MSG) if entry == "menu" else panel._on_accel_forward(None)
    assert panel.calls == [("single", "B")]


@pytest.mark.parametrize("entry", ["menu", "shortcut"])
def test_with_the_setting_off_only_the_focused_message_goes(entry):
    panel = _Panel(selected={"A", "B"}, bulk=False)
    panel._on_forward_item(MSG) if entry == "menu" else panel._on_accel_forward(None)
    assert panel.calls == [("single", "B")]
