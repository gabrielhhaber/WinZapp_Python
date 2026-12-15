"""The virtual buffer's Previous / Next chat rules (core/virtual_buffer_chats.py,
issue #1214)."""

import pytest

from core import virtual_buffer_chats as vbch

ROWS = [0, 1, 2]


def fake_t(key):
    return {
        "virtual_buffer_top": "Top",
        "virtual_buffer_bottom": "Bottom",
        "virtual_buffer_no_chats": "No chats",
    }[key]


def test_next_and_previous_step_one_chat():
    assert vbch.step_chat(ROWS, 0, "next_chat") == (1, None)
    assert vbch.step_chat(ROWS, 2, "previous_chat") == (1, None)


def test_there_is_no_wrap_around():
    assert vbch.step_chat(ROWS, 2, "next_chat") == (2, "bottom")
    assert vbch.step_chat(ROWS, 0, "previous_chat") == (0, "top")


def test_from_no_focused_row_next_reads_the_first_chat():
    assert vbch.step_chat(ROWS, -1, "next_chat") == (0, None)


def test_no_chats_is_empty():
    assert vbch.step_chat([], -1, "next_chat") == (None, "empty")


def test_a_non_chat_action_is_refused():
    with pytest.raises(ValueError):
        vbch.step_chat(ROWS, 0, "next_item")


def test_the_announcement_is_the_row_as_the_list_shows_it():
    assert vbch.chat_announcement(None, "Bia, 1 unread", fake_t) == "Bia, 1 unread"


def test_the_ends_say_top_and_bottom():
    assert vbch.chat_announcement("top", "Ana", fake_t) == "Top. Ana"
    assert vbch.chat_announcement("bottom", "Caio", fake_t) == "Bottom. Caio"


def test_no_chats_is_said():
    assert vbch.chat_announcement("empty", "", fake_t) == "No chats"


def test_same_chat_tolerates_the_two_jid_forms():
    normalize = lambda jid: jid.replace("@c.us", "@s.whatsapp.net")
    assert vbch.same_chat("1@c.us", "1@s.whatsapp.net", normalize)
    assert vbch.same_chat("1@s.whatsapp.net", "1@s.whatsapp.net", normalize)
    assert not vbch.same_chat("1@s.whatsapp.net", "2@s.whatsapp.net", normalize)
    assert not vbch.same_chat("", "", normalize)


def test_same_chat_matches_a_brazilian_mobile_with_or_without_its_9th_digit():
    normalize = lambda jid: jid
    nine, eight = "5511987654321@s.whatsapp.net", "551187654321@s.whatsapp.net"
    assert vbch.same_chat(nine, eight, normalize)
    assert vbch.same_chat(eight, nine, normalize)
    assert not vbch.same_chat(nine, "5511987654322@s.whatsapp.net", normalize)
    # Only Brazilian mobiles have the two forms.
    assert not vbch.same_chat("4411987654321@s.whatsapp.net",
                              "441187654321@s.whatsapp.net", normalize)


@pytest.mark.parametrize("blocker,waits", [
    ("dialog", True), ("recording", False), ("call", False)])
def test_only_a_dialog_keeps_the_chosen_chat_waiting(blocker, waits):
    assert vbch.activation_waits(blocker) is waits


@pytest.mark.parametrize("recording,dialog,call,blocker", [
    (False, False, False, None),
    (True, True, True, "recording"),
    (False, True, True, "dialog"),
    (False, False, True, "call"),
])
def test_what_keeps_the_chosen_chat_waiting(recording, dialog, call, blocker):
    assert vbch.activation_blocker(recording, dialog, call) == blocker
