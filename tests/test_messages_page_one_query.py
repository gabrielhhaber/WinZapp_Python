"""Opening a conversation reads its page and its count in one database call.

On the single SQLite connection every call waits behind the writes a sync has
queued, on the UI thread when it opens a conversation. It asked for the
messages and the count as two calls, so it waited twice.
"""

import inspect

import pytest
from cryptography.fernet import Fernet

from core.database_bridge import DatabaseBridge
from ui.conversation_panel import conversation_navigation

JID = "5500000000001@s.whatsapp.net"


def _msg(mid, ts):
    return {"key": {"id": mid, "remoteJid": JID, "fromMe": False},
            "messageTimestamp": ts, "message": {"conversation": f"text {mid}"}}


@pytest.fixture
def bridge(tmp_path):
    b = DatabaseBridge(str(tmp_path / "test.db"), Fernet.generate_key())
    yield b
    b.close()


def test_the_page_matches_the_two_old_calls(bridge):
    bridge.insert_messages_batch(JID, [_msg(f"M{i}", 1000 + i) for i in range(30)])

    page, total = bridge.get_messages_page(JID, limit=10)

    assert total == bridge.get_message_count(JID) == 30
    assert [m["key"]["id"] for m in page] == [
        m["key"]["id"] for m in bridge.get_messages(JID, limit=10)]
    assert page[0]["key"]["id"] == "M29"


def test_an_empty_chat_counts_zero(bridge):
    assert bridge.get_messages_page(JID, limit=10) == ([], 0)


def test_a_zero_limit_still_counts(bridge):
    bridge.insert_messages_batch(JID, [_msg("A", 1), _msg("B", 2)])
    assert bridge.get_messages_page(JID, limit=0) == ([], 2)


def test_opening_a_conversation_makes_one_call():
    src = inspect.getsource(
        conversation_navigation.ConversationNavigationMixin._load_conversation_page_from_db)
    assert "get_messages_page(" in src
    assert "get_message_count(" not in src and ".get_messages(" not in src
