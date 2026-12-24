"""Who a forward goes to (ui/conversation_panel/forward_targets.py)."""
from ui.conversation_panel.forward_targets import (
    chosen_targets, dialog_rows, hidden_names, rows_matching)

ROWS = [("a@g.us", "Ana"), ("b@g.us", "Bruno"), ("", "no jid"), ("c@g.us", "Carla")]


def test_a_marked_chat_the_search_hides_still_receives_the_message():
    """Marking Ana, searching for Bruno and marking him sent it to him alone."""
    assert chosen_targets(ROWS, {"b@g.us", "a@g.us"}, "b@g.us") == [
        ("a@g.us", "Ana"), ("b@g.us", "Bruno")]


def test_the_focused_chat_only_counts_when_nothing_is_marked():
    assert chosen_targets(ROWS, set(), "c@g.us") == [("c@g.us", "Carla")]
    assert chosen_targets(ROWS, {"a@g.us"}, "c@g.us") == [("a@g.us", "Ana")]


def test_an_empty_search_sends_to_nobody():
    assert chosen_targets(ROWS, set(), "") == []


def test_a_chat_listed_twice_is_one_recipient():
    assert chosen_targets(ROWS + [("a@g.us", "Ana again")], {"a@g.us"}) == [("a@g.us", "Ana")]


def test_the_marked_chats_the_search_is_not_showing_are_named():
    marked = {"a@g.us", "c@g.us"}
    assert hidden_names(ROWS, marked, ["b@g.us", "c@g.us"]) == ["Ana"]
    assert hidden_names(ROWS, marked, [jid for jid, _ in ROWS]) == []
    assert hidden_names(ROWS, set(), []) == []


def test_a_chat_whose_address_changes_while_the_window_is_open_is_not_lost():
    """An @lid chat is linked to its number in place, by a message arriving."""
    chats = [{"remoteJid": "111@lid"}, {"remoteJid": "g@g.us"}]
    rows = dialog_rows(chats, ["Ana", "Group"])
    chats[0]["remoteJid"] = "222@s.whatsapp.net"
    listed = rows_matching(rows, " ana ")
    assert listed == [("111@lid", "Ana")]
    assert chosen_targets(rows, set(), listed[0][0]) == [("111@lid", "Ana")]
    assert chosen_targets(rows, {"111@lid", "g@g.us"}) == rows
    assert hidden_names(rows, {"111@lid"}, ["g@g.us"]) == ["Ana"]


def test_an_empty_search_lists_every_chat():
    assert rows_matching(ROWS, "  ") == ROWS
    assert rows_matching(ROWS, "zzz") == []
