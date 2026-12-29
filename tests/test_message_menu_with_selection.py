"""With messages marked, the message context menu leads with the mass actions.

Reported 2026-12-01: a user marked two messages, opened the context menu and
chose "Forward", the focused message's own item at the top level, while the
selection's "Forward selected" sat in the "Bulk actions" submenu; only the
focused message went. With a selection the mass actions are now the menu
itself and the focused message's actions move into "Apply action to the
focused message" at its end. Without a selection nothing changes.

The menu is built against a stand-in for wx (message_menu's own `wx` global),
so no window or wx.App is involved.
"""

import types

import pytest

import ui.conversation_panel.message_menu as message_menu
from ui.conversations import ConversationsPanel


class _Item:
    def __init__(self, label, submenu=None):
        self.label, self.submenu = label, submenu


class _Menu:
    def __init__(self):
        self.items = []

    def Append(self, _id, label):
        item = _Item(label)
        self.items.append(item)
        return item

    def AppendCheckItem(self, _id, label):
        return self.Append(_id, label)

    def AppendSeparator(self):
        self.items.append(_Item("-"))

    def AppendSubMenu(self, submenu, label):
        self.items.append(_Item(label, submenu))

    def labels(self):
        return [i.label.split("\t")[0] for i in self.items if i.label not in (None, "-")]


class _I18n:
    def t(self, key):
        return key


class _Stub:
    _message_context_menu = ConversationsPanel._message_context_menu
    _SELF_REACTOR_KEY = "me"

    def __init__(self, selected):
        self._sorted_messages = [{"key": {"id": "A", "fromMe": False},
                                  "messageType": "locationMessage", "message": {}}]
        self.selected_messages = set(selected)
        self._reaction_map = {}
        self.conversation = {"remoteJid": "5511999990000@s.whatsapp.net"}
        self.main_window = types.SimpleNamespace(i18n=_I18n(), settings={})

    def Bind(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        # Every other helper the menu asks: "nothing to offer".
        return lambda *args, **kwargs: None


@pytest.fixture(autouse=True)
def fake_wx(monkeypatch):
    monkeypatch.setattr(message_menu, "wx", types.SimpleNamespace(
        Menu=_Menu, ID_ANY=-1, EVT_MENU=object()))
    monkeypatch.setattr(message_menu, "popup_item_label", lambda owner, label, sid: label)
    monkeypatch.setattr(message_menu, "refresh_popup_shortcuts", lambda *args: None)


def test_without_a_selection_the_menu_is_the_focused_messages_own():
    labels = _Stub(())._message_context_menu(0).labels()
    assert "forward_message" in labels and "delete_message" in labels
    assert "forward_selected" not in labels
    assert "focused_message_actions" not in labels and "mass_actions" not in labels


def test_with_a_selection_the_mass_actions_lead_and_the_message_moves_to_a_submenu():
    root = _Stub({"A"})._message_context_menu(0)
    labels = root.labels()
    assert labels[:2] == ["copy_selected", "forward_selected"]
    assert "delete_selected" in labels and "mass_actions" not in labels
    assert "forward_message" not in labels and "delete_message" not in labels
    last = root.items[-1]
    assert last.label == "focused_message_actions"
    inner = last.submenu.labels()
    assert "forward_message" in inner and "delete_message" in inner
    assert "unselect_message" in inner


@pytest.mark.parametrize("message_type, text_read, offered, not_offered", [
    # A sticker's Ctrl+C copies the text its row reads...
    ("stickerMessage", "description: a cat",
     {"copy_message_text", "show_msg_text"}, {"copy_file"}),
    # ...while a voice message's copies the file: only Alt+C reaches the text.
    ("audioMessage", "transcription: I arrive at eight",
     {"copy_file", "show_msg_text"}, {"copy_message_text"}),
    ("audioMessage", "", {"copy_file"}, {"copy_message_text", "show_msg_text"}),
])
def test_the_menu_offers_what_the_keys_do_with_a_text_read_in_the_line(
        message_type, text_read, offered, not_offered):
    stub = _Stub(selected=())
    stub._sorted_messages[0]["messageType"] = message_type
    stub._message_inline_text = lambda msg: text_read
    labels = set(stub._message_context_menu(0).labels())
    assert offered <= labels
    assert not labels & not_offered
