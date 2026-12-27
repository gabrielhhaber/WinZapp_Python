"""A sync must not move a message back to an earlier delivery stage.

The server's copy can carry an older ack than a live receipt already recorded.
carry_over_reached_status() keeps the higher stage on the copy before the sync
writes it, so memory, screen and database agree.
"""
import pytest
from cryptography.fernet import Fernet

from core.ack_status import carry_over_reached_status
from core.database_bridge import DatabaseBridge

JID = "7@s.whatsapp.net"


def _msg(mid, *statuses, from_me=True, status=None):
    msg = {"key": {"id": mid, "remoteJid": JID, "fromMe": from_me}, "messageTimestamp": 1700000000,
           "messageType": "conversation", "message": {"conversation": "hi"},
           "MessageUpdate": [{"status": str(s)} for s in statuses]}
    if status is not None:
        msg["status"] = status
    return msg


def _last(msg):
    return (msg.get("MessageUpdate") or [{}])[-1].get("status")


def test_a_read_message_is_not_moved_back_to_delivered():
    new, old = [_msg("a", 3)], [_msg("a", 2, 3, 4)]
    assert carry_over_reached_status(new, old) == 1
    assert _last(new[0]) == "4"


def test_a_played_voice_note_keeps_played_over_a_read_copy():
    new, old = [_msg("a", 4)], [_msg("a", 5)]
    assert carry_over_reached_status(new, old) == 1
    assert _last(new[0]) == "5"


def test_a_copy_with_no_ack_at_all_gets_the_known_stage():
    new, old = [_msg("a")], [_msg("a", 3)]
    assert carry_over_reached_status(new, old) == 1
    assert _last(new[0]) == "3"


@pytest.mark.parametrize("new, old", [
    (_msg("a", 4), _msg("a", 3)),                 # the copy is further: nothing to keep
    (_msg("a", 4), _msg("a", 4)),                 # the same stage
    (_msg("a", -1), _msg("a", 3)),                # a failure is the server's word
    (_msg("a", 2, -1), _msg("a", 3)),
    (_msg("a", 2), _msg("a", 0)),                 # nothing reached locally
    (_msg("b", 2), _msg("a", 4)),                 # another message
    (_msg("a", 2, from_me=False), _msg("a", 4, from_me=False)),   # received: no receipt to keep
])
def test_nothing_is_changed_when_there_is_nothing_to_keep(new, old):
    before = _last(new)
    assert carry_over_reached_status([new], [old]) == 0
    assert _last(new) == before


def test_empty_and_odd_input_is_ignored():
    assert carry_over_reached_status(None, None) == 0
    assert carry_over_reached_status([None, "x", {}], [None, {"key": None}]) == 0


def test_the_old_record_is_not_modified():
    old = _msg("a", 4)
    carry_over_reached_status([_msg("a", 2)], [old])
    assert old["MessageUpdate"] == [{"status": "4"}]


def test_what_the_sync_writes_keeps_the_stage_on_disk(tmp_path):
    """The write the sync uses (insert_messages_batch), with and without the carry."""
    db = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        local = _msg("a", 2, 3, 4)
        db.insert_messages_batch(JID, [local])

        stale = _msg("a", 3)
        db.insert_messages_batch(JID, [stale])          # the old behaviour
        assert db.get_message_by_id(JID, "a")["MessageUpdate"][-1]["status"] == "3"

        copy = _msg("a", 3)
        carry_over_reached_status([copy], [local])
        db.insert_messages_batch(JID, [copy])
        assert db.get_message_by_id(JID, "a")["MessageUpdate"][-1]["status"] == "4"
    finally:
        db.close()
