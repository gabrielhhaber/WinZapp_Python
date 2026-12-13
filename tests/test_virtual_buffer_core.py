"""The virtual buffer's pure model (client/core/virtual_buffer.py, issue #1037):
buffer order, switching, cursor steps over item rows, reordering and the
announcement text."""

import pytest

from core import virtual_buffer as vb


def fake_t(key):
    return {
        "virtual_buffer_accounts": "Accounts",
        "virtual_buffer_chats": "Chats",
        "virtual_buffer_messages": "Messages",
        "virtual_buffer_count_one": "{buffer}, 1 item",
        "virtual_buffer_count_many": "{buffer}, {count} items",
        "virtual_buffer_top": "Top",
        "virtual_buffer_bottom": "Bottom",
        "virtual_buffer_moved": "{buffer} moved to position {position} of {total}",
        "virtual_buffer_already_first": "{buffer} is already first",
        "virtual_buffer_already_last": "{buffer} is already last",
        "virtual_buffer_already_at": "{buffer} is already at position {position} of {total}",
    }[key]


# ── order ────────────────────────────────────────────────────────────────────

def test_default_order_is_accounts_messages():
    assert vb.normalize_order(None) == ["accounts", "messages"]


def test_normalize_keeps_saved_order_and_appends_missing_ids():
    assert vb.normalize_order(["messages"]) == ["messages", "accounts"]


def test_normalize_drops_unknown_and_duplicate_ids():
    assert vb.normalize_order(["x", "messages", "messages", 3]) == ["messages", "accounts"]


def test_a_saved_order_from_before_the_chats_buffer_went_loses_it():
    assert vb.normalize_order(["chats", "messages", "accounts"]) == ["messages", "accounts"]


def test_normalize_rejects_a_non_list():
    assert vb.normalize_order("messages") == list(vb.DEFAULT_ORDER)


def test_visible_order_hides_unavailable_buffers():
    assert vb.visible_order(["messages", "accounts"], {"messages"}) == ["messages"]


def test_hotkey_setting_keys_follow_the_actions():
    assert vb.hotkey_setting_key("next_item") == "virtual_buffer_next_item_hotkey"
    assert len(vb.HOTKEY_SETTING_KEYS) == len(vb.ACTIONS) == 21


# ── switching ────────────────────────────────────────────────────────────────

def test_switch_wraps_both_ways():
    visible = ["accounts", "messages"]
    assert vb.switch_buffer(visible, "messages", 1) == "accounts"
    assert vb.switch_buffer(visible, "accounts", -1) == "messages"
    assert vb.switch_buffer(visible, "accounts", 1) == "messages"


def test_switch_from_unknown_active_lands_on_first():
    assert vb.switch_buffer(["accounts", "messages"], None, -1) == "accounts"


def test_switch_with_nothing_visible_is_none():
    assert vb.switch_buffer([], "messages", 1) is None


# ── cursor ───────────────────────────────────────────────────────────────────

ROWS = [0, 1, 3, 4]  # row 2 is an unread separator


def test_current_row_is_the_focused_item():
    assert vb.current_row(ROWS, 3) == 3


def test_current_row_on_a_separator_is_the_item_below():
    assert vb.current_row(ROWS, 2) == 3


def test_current_row_past_the_end_is_the_last_item():
    assert vb.current_row(ROWS, 9) == 4


def test_current_row_with_no_focus_is_the_first_item():
    assert vb.current_row(ROWS, -1) == 0


def test_current_row_of_an_empty_buffer_is_none():
    assert vb.current_row([], 0) is None


@pytest.mark.parametrize("focused,action,expected", [
    (0, "next_item", (1, None)),
    (1, "next_item", (3, None)),        # skips the separator
    (2, "next_item", (3, None)),        # from the separator: first unread
    (2, "previous_item", (1, None)),    # from the separator: the message above
    (3, "previous_item", (1, None)),
    (4, "next_item", (4, "bottom")),
    (0, "previous_item", (0, "top")),
    (-1, "next_item", (0, None)),
    (-1, "previous_item", (0, "top")),
    (3, "first_item", (0, None)),
    (0, "last_item", (4, None)),
    (0, "first_item", (0, "top")),      # already there
    (4, "last_item", (4, "bottom")),
    (-1, "first_item", (0, None)),      # no focus is not the first item
])
def test_step_row(focused, action, expected):
    assert vb.step_row(ROWS, focused, action) == expected


def test_step_on_an_empty_buffer_says_empty():
    assert vb.step_row([], 0, "next_item") == (None, "empty")


@pytest.mark.parametrize("action,active,opens", [
    ("next_item", "messages", True),
    ("first_item", "messages", True),
    ("next_item", "accounts", False),       # walks Accounts, not the chat
    ("send_message", "accounts", True),
    ("reply", "messages", True),
    ("start_recording", "messages", True),
    ("open_link", "messages", True),
    ("send_voice", "messages", False),      # acts on the open chat's recording
    ("next_chat", "messages", False),       # only chooses
    ("next_buffer", "accounts", False),     # landing on Messages opens it itself
    ("move_later", "messages", False),
    ("cycle_speech_mode", "messages", False),
])
def test_only_a_key_on_the_messages_opens_the_chosen_chat(action, active, opens):
    assert vb.opens_chosen_chat(action, active) is opens


def test_step_rejects_a_non_item_action():
    with pytest.raises(ValueError):
        vb.step_row(ROWS, 0, "next_buffer")


# ── reordering ───────────────────────────────────────────────────────────────

def test_move_later_swaps_with_the_next_visible_buffer():
    order, result = vb.move_buffer(None, ["accounts", "messages"], "accounts", "move_later")
    assert order == ["messages", "accounts"]
    assert result == ("moved", 2, 2)


def test_move_earlier_when_first_is_already_first():
    order, result = vb.move_buffer(None, ["accounts", "messages"], "accounts", "move_earlier")
    assert order == ["accounts", "messages"]
    assert result == ("already_first",)


def test_move_later_when_last_is_already_last():
    _, result = vb.move_buffer(None, ["accounts", "messages"], "messages", "move_later")
    assert result == ("already_last",)


def test_move_to_a_position_past_the_end_stays_last():
    order, result = vb.move_buffer(None, ["messages"], "messages", "move_to_2")
    assert order == list(vb.DEFAULT_ORDER)
    assert result == ("already_first",)


def test_move_to_position_one():
    order, result = vb.move_buffer(None, list(vb.DEFAULT_ORDER), "messages", "move_to_1")
    assert order == ["messages", "accounts"]
    assert result == ("moved", 1, 2)


def test_move_of_a_hidden_buffer_does_nothing():
    order, result = vb.move_buffer(None, ["messages"], "accounts", "move_to_1")
    assert order == list(vb.DEFAULT_ORDER)
    assert result is None


def test_move_target_rejects_a_non_move_action():
    with pytest.raises(ValueError):
        vb.move_target(0, 2, "next_item")


# ── announcements ────────────────────────────────────────────────────────────

def test_switch_announcement_names_buffer_count_and_item():
    assert vb.switch_announcement("messages", 12, "Ana: hi", fake_t) == "Messages, 12 items. Ana: hi"


def test_switch_announcement_one_item_and_empty():
    assert vb.switch_announcement("messages", 1, "Ana: hi", fake_t) == "Messages, 1 item. Ana: hi"
    assert vb.switch_announcement("messages", 0, "", fake_t) == "Messages, 0 items"


def test_an_empty_chat_list_is_named():
    assert vb.buffer_summary("chats", 0, fake_t) == "Chats, 0 items"


def test_item_announcement_plain_and_at_the_edges():
    assert vb.item_announcement(None, "Ana: hi", fake_t) == "Ana: hi"
    assert vb.item_announcement("top", "Ana: hi", fake_t) == "Top. Ana: hi"
    assert vb.item_announcement("bottom", "Ana: hi", fake_t) == "Bottom. Ana: hi"


def test_quiet_item_announcement_keeps_only_the_edge_word():
    assert vb.item_announcement(None, "Ana: hi", fake_t, quiet=True) == ""
    assert vb.item_announcement("top", "Ana: hi", fake_t, quiet=True) == "Top"


@pytest.mark.parametrize("result,expected", [
    (("moved", 2, 3), "Messages moved to position 2 of 3"),
    (("already_first",), "Messages is already first"),
    (("already_last",), "Messages is already last"),
    (("already_at", 2, 3), "Messages is already at position 2 of 3"),
    (None, ""),
])
def test_move_announcement(result, expected):
    assert vb.move_announcement("messages", result, fake_t) == expected


class TestOlderHistoryStep:
    def test_a_request_on_its_way_is_reported_not_repeated(self):
        assert vb.older_history_step(True, False, 0) == "loading"
        assert vb.older_history_step(True, True, 0) == "loading"

    def test_the_real_beginning_is_the_top(self):
        assert vb.older_history_step(False, True, 0) == "top"

    def test_older_messages_held_in_memory_are_loaded_even_at_the_start(self):
        assert vb.older_history_step(False, True, 40) == "load"

    def test_unknown_history_is_asked_for(self):
        assert vb.older_history_step(False, False, 0) == "load"


def test_both_copies_of_the_defaults_name_every_key_unbound_and_the_default_order():
    """utils.py's defaults stay literals (other tests read them with
    ast.literal_eval), so they are pinned to the core here instead."""
    import json
    from pathlib import Path

    from core.utils import DEFAULT_SETTINGS

    shipped = json.loads((Path(__file__).resolve().parents[1]
                          / "client/data/settings_default.json").read_text(encoding="utf-8"))
    for defaults in (DEFAULT_SETTINGS, shipped):
        for key in vb.HOTKEY_SETTING_KEYS:
            assert defaults["general"][key] == {"vk": 0, "mod": 0}
        assert defaults["accessibility"]["virtual_buffer_order"] == list(vb.DEFAULT_ORDER)
        assert defaults["accessibility"]["virtual_buffer_enabled"] is False
