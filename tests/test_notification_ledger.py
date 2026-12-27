"""The rule for which notifications go (core/notification_ledger.py)."""

import pytest

from core.notification_ledger import (
    MAX_ENTRIES, NotificationLedger, chat_is_read)


def chat(unread=0, **extra):
    return {"unreadCount": unread, **extra}


@pytest.mark.parametrize("record,expected", [
    (chat(0), True),
    (chat(3), False),
    (chat(1), False),                                   # also a chat marked unread by hand
    (chat(0, _unread_count_unsynced=True), False),      # unknown is never read
    ({"unreadCount": None}, True),
    ({"unreadCount": "x"}, False),
    (None, False),
    ("not a chat", False),
])
def test_only_a_known_zero_counts_as_read(record, expected):
    assert chat_is_read(record) is expected


def test_the_count_capped_by_stored_messages_is_not_used():
    # A chat whose history is not loaded yet has no local messages, so the
    # capped count would say 0 while the phone still counts it unread.
    assert chat_is_read(chat(5, messages={"messages": {"records": []}})) is False


class TestLedger:
    def test_register_replaces_and_orders_newest_last(self):
        ledger = NotificationLedger()
        ledger.register("a", "1")
        ledger.register("b", "2")
        ledger.register("a", "3")
        assert ledger.with_message("3", "a") and not ledger.with_message("1", "a") and len(ledger) == 2
        assert [k for k, _s in ledger.stale(lambda k: chat(0))] == ["b", "a"]

    def test_an_empty_key_is_ignored(self):
        ledger = NotificationLedger()
        ledger.register("", "1")
        assert len(ledger) == 0

    def test_stale_means_read_or_gone_and_nothing_else(self):
        ledger = NotificationLedger()
        for key in ("read", "unread", "gone", "unsynced"):
            ledger.register(key)
        chats = {"read": chat(0), "unread": chat(2), "unsynced": chat(0, _unread_count_unsynced=True)}
        assert sorted(k for k, _s in ledger.stale(chats.get)) == ["gone", "read"]

    def test_discard_is_idempotent(self):
        ledger = NotificationLedger()
        ledger.register("a")
        assert ledger.discard("a") is True
        assert ledger.discard("a") is False

    def test_an_untracked_entry_is_never_retired_by_the_count(self):
        ledger = NotificationLedger()
        ledger.register("open", "m1", tracked=False)
        ledger.register("tracked", "m2", tracked=True)
        assert [k for k, _s in ledger.stale(lambda k: chat(0))] == ["tracked"]
        assert ledger.is_active("open")             # still shown, still clearable by name

    def test_it_never_grows_past_its_cap(self):
        ledger = NotificationLedger(max_entries=5)
        for i in range(50):
            ledger.register(f"c{i}")
        assert len(ledger) == 5 and ledger.is_active("c49") and not ledger.is_active("c0")
        assert MAX_ENTRIES >= 100

    def test_clear_returns_what_it_held(self):
        ledger = NotificationLedger()
        ledger.register("a")
        assert ledger.clear() == ["a"] and len(ledger) == 0


def test_a_group_and_the_community_it_belongs_to_are_separate_chats():
    ledger = NotificationLedger()
    ledger.register("123-1@g.us")
    ledger.register("123@g.us")
    chats = {"123-1@g.us": chat(0), "123@g.us": chat(4)}
    assert [k for k, _s in ledger.stale(chats.get)] == ["123-1@g.us"]


def test_a_private_chat_and_a_group_of_the_same_person_are_separate_chats():
    ledger = NotificationLedger()
    ledger.register("5511@s.whatsapp.net")
    ledger.register("5511-9@g.us")
    chats = {"5511@s.whatsapp.net": chat(0), "5511-9@g.us": chat(1)}
    assert [k for k, _s in ledger.stale(chats.get)] == ["5511@s.whatsapp.net"]


def test_an_untracked_entry_survives_a_count_of_zero_but_not_an_explicit_read():
    ledger = NotificationLedger()
    ledger.register("a", tracked=False)
    assert not ledger.discard("a", only_tracked=True) and ledger.is_active("a")
    assert ledger.untracked_keys() == {"a"}
    assert ledger.discard("a")
