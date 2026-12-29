"""Alt+C and the copy commands say why they did nothing, never stay silent."""

import pytest

import pyperclip
from core import message_content_feedback as fb
from ui.conversations import ConversationsPanel


class _I18n:
    def t(self, key):
        return key


class _Main:
    def __init__(self):
        self.i18n = _I18n()
        self.said = []
        self.settings = {}

    def output(self, text, interrupt=False):
        self.said.append(text)


class _List:
    def __init__(self, index):
        self.index = index

    def GetFirstSelected(self):
        return self.index


class _Panel:
    _CAPTIONABLE_TYPES = ConversationsPanel._CAPTIONABLE_TYPES
    _focused_message_or_say_why = ConversationsPanel._focused_message_or_say_why
    _on_accel_show_text_popup = ConversationsPanel._on_accel_show_text_popup
    _on_accel_copy_caption = ConversationsPanel._on_accel_copy_caption
    _on_menu_copy_message = ConversationsPanel._on_menu_copy_message
    _on_menu_copy_caption = ConversationsPanel._on_menu_copy_caption
    _show_message_text_popup = ConversationsPanel._show_message_text_popup
    _get_message_caption = ConversationsPanel._get_message_caption
    _is_separator = ConversationsPanel._is_separator

    def __init__(self, messages, index=0):
        self.main_window = _Main()
        self._sorted_messages = messages
        self.messages_list = _List(index)

    def _message_text_with_names(self, msg):
        return ConversationsPanel._message_text_with_names(self, msg)

    def _message_mentioned_jids(self, msg):
        return []


def _text(body):
    return {"messageType": "conversation", "message": {"conversation": body}}


@pytest.fixture
def clipboard(monkeypatch):
    calls = []
    monkeypatch.setattr(pyperclip, "copy", lambda text: calls.append(text))
    return calls


@pytest.mark.parametrize("body, has", [
    ("hello", True), ("😀", True), ("", False), ("   ", False),
    ("\n", False), (" \n\t ", False), (None, False),
])
def test_has_text(body, has):
    assert fb.has_text(body) is has


@pytest.mark.parametrize("messages, index", [
    ([], -1),
    ([_text("x")], -1),
    ([_text("x")], 5),
    ([{"_type": "unread_separator"}], 0),
    ([{"_type": "empty_placeholder"}], 0),
])
def test_alt_c_says_when_the_row_is_not_a_message(messages, index):
    panel = _Panel(messages, index)
    panel._on_accel_show_text_popup(None)
    assert panel.main_window.said == [fb.NOT_A_MESSAGE]


@pytest.mark.parametrize("body", ["", "  ", "\n"])
def test_alt_c_says_when_a_message_has_no_text(body):
    panel = _Panel([_text(body)])
    panel._on_accel_show_text_popup(None)
    assert panel.main_window.said == [fb.NO_TEXT_TO_SHOW]


def test_alt_c_on_a_media_message_without_caption_says_so():
    panel = _Panel([{"messageType": "imageMessage", "message": {"imageMessage": {}}}])
    panel._on_accel_show_text_popup(None)
    assert panel.main_window.said == [fb.NO_TEXT_TO_SHOW]


@pytest.mark.parametrize("body", ["", "   ", "\n"])
def test_copy_without_text_leaves_the_clipboard_alone(clipboard, body):
    panel = _Panel([_text(body)])
    panel._on_menu_copy_message(panel._sorted_messages[0])
    assert clipboard == []
    assert panel.main_window.said == [fb.NO_TEXT_TO_COPY]


def test_copy_failure_is_told_apart_from_no_text(monkeypatch):
    def broken(_text):
        raise RuntimeError("clipboard busy")

    monkeypatch.setattr(pyperclip, "copy", broken)
    panel = _Panel([_text("hello")])
    panel._on_menu_copy_message(panel._sorted_messages[0])
    assert panel.main_window.said == ["msg_copy_error"]


def test_copy_of_text_still_reports_success(clipboard):
    panel = _Panel([_text("hello")])
    panel._on_menu_copy_message(panel._sorted_messages[0])
    assert clipboard == ["hello"]
    assert panel.main_window.said == ["msg_copied"]


def test_caption_copy_without_caption_says_so(clipboard):
    panel = _Panel([{"messageType": "imageMessage", "message": {"imageMessage": {}}}])
    panel._on_accel_copy_caption(None)
    assert clipboard == []
    assert panel.main_window.said == [fb.NO_TEXT_TO_COPY]


def test_caption_copy_on_a_separator_says_it_is_not_a_message(clipboard):
    panel = _Panel([{"_type": "unread_separator"}])
    panel._on_accel_copy_caption(None)
    assert clipboard == []
    assert panel.main_window.said == [fb.NOT_A_MESSAGE]


def test_enter_on_a_blank_text_row_stays_quiet():
    panel = _Panel([_text("  ")])
    panel._show_message_text_popup(panel._sorted_messages[0], say_why=False)
    assert panel.main_window.said == []


def test_a_key_pressed_outside_the_list_says_nothing():
    panel = _Panel([], index=-1)
    panel.messages_list.HasFocus = lambda: False
    panel._on_accel_show_text_popup(None)
    assert panel.main_window.said == []
