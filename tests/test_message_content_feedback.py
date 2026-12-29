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
    _message_own_text = ConversationsPanel._message_own_text
    _message_inline_text = ConversationsPanel._message_inline_text
    _on_accel_copy_message = ConversationsPanel._on_accel_copy_message
    activate_message = ConversationsPanel.activate_message
    _is_separator = ConversationsPanel._is_separator

    def __init__(self, messages, index=0):
        self.main_window = _Main()
        self._sorted_messages = messages
        self.messages_list = _List(index)
        self.selected_messages = set()

    def _bulk_shortcuts_enabled(self):
        return False

    def _focused_link_url(self):
        return ""

    def _message_own_links(self, msg):
        return []

    def _get_message_content(self, msg, name_of=None):
        return f"row of {msg['messageType']}"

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
    assert panel.main_window.said == [fb.NO_CAPTION_TO_COPY]


def test_caption_copy_on_a_text_message_does_not_deny_its_text(clipboard):
    panel = _Panel([_text("hello")])
    panel._on_accel_copy_caption(None)
    assert clipboard == [] and panel.main_window.said == [fb.NO_CAPTION_TO_COPY]


def test_caption_copy_on_a_separator_says_it_is_not_a_message(clipboard):
    panel = _Panel([{"_type": "unread_separator"}])
    panel._on_accel_copy_caption(None)
    assert clipboard == []
    assert panel.main_window.said == [fb.NOT_A_MESSAGE]


def test_enter_on_a_blank_text_row_stays_quiet():
    panel = _Panel([_text("  ")])
    panel._show_message_text_popup(panel._sorted_messages[0], say_why=False)
    assert panel.main_window.said == []


def test_enter_on_a_blank_message_stays_quiet_from_the_list():
    panel = _Panel([_text("  ")])
    panel.activate_message(panel._sorted_messages[0])
    assert panel.main_window.said == []


@pytest.mark.parametrize("command", [
    "_on_accel_show_text_popup", "_on_accel_copy_message", "_on_accel_copy_caption"])
@pytest.mark.parametrize("rows, index", [([], -1), ([{"_type": "unread_separator"}], 0)])
def test_a_key_pressed_outside_the_list_says_nothing(command, rows, index, clipboard):
    panel = _Panel(rows, index)
    panel.messages_list.HasFocus = lambda: False
    getattr(panel, command)(None)
    assert panel.main_window.said == [] and clipboard == []


@pytest.mark.parametrize("rows, said", [
    ([{"_type": "unread_separator"}], fb.NOT_A_MESSAGE),
    ([_text("  ")], fb.NO_TEXT_TO_COPY),
])
def test_ctrl_c_says_why_it_copied_nothing(rows, said, clipboard):
    panel = _Panel(rows)
    panel._on_accel_copy_message(None)
    assert clipboard == [] and panel.main_window.said == [said]


@pytest.mark.parametrize("msg_type", sorted(fb.ROW_IS_THE_TEXT))
def test_a_row_that_reads_a_text_is_copied_and_never_denied(msg_type, clipboard):
    """A bank's message was read aloud and then "has no text"."""
    msg = {"messageType": msg_type, "message": {msg_type: {}}}
    panel = _Panel([msg])
    panel._on_accel_copy_message(None)
    assert clipboard == [f"row of {msg_type}"]
    assert panel.main_window.said == ["msg_copied"]
    assert panel._message_own_text(msg) == f"row of {msg_type}"     # what Alt+C shows
    assert fb.carries_text(msg)                                     # and the menu offers


@pytest.mark.parametrize("msg_type", ["audioMessage", "stickerMessage", "locationMessage",
                                      "viewOnceUnavailable", "ciphertext", "call_log"])
def test_a_row_that_only_names_its_kind_has_no_text(msg_type, clipboard):
    panel = _Panel([{"messageType": msg_type, "message": {msg_type: {}}}])
    panel._on_accel_show_text_popup(None)
    panel._on_menu_copy_message(panel._sorted_messages[0])
    assert clipboard == [] and not fb.carries_text(panel._sorted_messages[0])
    assert panel.main_window.said == [fb.NO_TEXT_TO_SHOW, fb.NO_TEXT_TO_COPY]


def _with_line_text(monkeypatch, *parts):
    from core.transcription import stored
    monkeypatch.setattr(stored, "inline_row_parts", lambda msg, selection=None: list(parts))


class _Opened(Exception):
    """The window that would open; nothing real may."""


def _shown(monkeypatch, panel, msg):
    """The text the message window would show, without opening it."""
    from ui.conversation_panel import message_menu
    seen = []

    def check(text):
        seen.append(text)
        raise _Opened
    monkeypatch.setattr(message_menu, "feedback_key_for_show", check)
    with pytest.raises(_Opened):
        panel._show_message_text_popup(msg)
    return seen[0]


@pytest.mark.parametrize("msg_type", ["audioMessage", "stickerMessage", "videoMessage"])
def test_a_transcription_or_description_read_in_the_line_is_shown(msg_type, monkeypatch):
    _with_line_text(monkeypatch, ("description", "a cat"), ("transcription", "at eight"))
    msg = {"messageType": msg_type, "message": {msg_type: {}}}
    assert _shown(monkeypatch, _Panel([msg]), msg) == "description: a cat\ntranscription: at eight"


@pytest.mark.parametrize("line_text, shown", [
    ([("description", "a cat")], "Tom\ndescription: a cat"), ([], "Tom")])
def test_a_photo_shows_its_caption_and_then_the_description(monkeypatch, line_text, shown):
    _with_line_text(monkeypatch, *line_text)
    msg = {"messageType": "imageMessage", "message": {"imageMessage": {"caption": "Tom"}}}
    assert _shown(monkeypatch, _Panel([msg]), msg) == shown


def test_ctrl_c_copies_the_description_of_a_sticker(monkeypatch, clipboard):
    _with_line_text(monkeypatch, ("description", "a cat"))
    panel = _Panel([{"messageType": "stickerMessage", "message": {"stickerMessage": {}}}])
    panel._on_accel_copy_message(None)
    assert clipboard == ["description: a cat"] and panel.main_window.said == ["msg_copied"]


def test_a_real_poll_is_copied_as_its_row_reads(clipboard):
    class _Real(_Panel):
        _get_message_content = ConversationsPanel._get_message_content
    poll = {"messageType": "pollCreationMessage", "message": {"pollCreationMessage": {
        "name": "Lunch?", "options": [{"optionName": "Yes"}, {"optionName": "No"}]}}}
    panel = _Real([poll])
    panel._on_menu_copy_message(poll)
    assert len(clipboard) == 1 and clipboard[0] == panel._get_message_content(poll)
    assert panel.main_window.said == ["msg_copied"]


@pytest.mark.parametrize("msg_type", ["templateMessage", "buttonsResponseMessage", "listResponseMessage"])
def test_a_notice_of_winzapp_is_not_the_text_of_an_empty_message(msg_type, clipboard):
    class _Real(_Panel):
        _get_message_content = ConversationsPanel._get_message_content
    panel = _Real([{"messageType": msg_type, "message": {msg_type: {}}}])
    panel._on_menu_copy_message(panel._sorted_messages[0])
    assert clipboard == [] and panel.main_window.said == [fb.NO_TEXT_TO_COPY]
