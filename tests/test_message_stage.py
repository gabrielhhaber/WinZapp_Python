"""core/message_stage.py: what became of a sent message, as one word. The status
text of a row and the ticks of the WhatsApp-style layout both come from it."""
import pytest

from core.message_stage import STAGE_KEYS, message_stage


def sent(**fields):
    return {"key": {"id": "A", "fromMe": True}, **fields}


@pytest.mark.parametrize("fields,stage", [
    ({}, ""),
    ({"_local_pending": True, "ack": 3}, "pending"),
    ({"_send_failed": True, "status": 2}, "failed"),
    ({"_send_unconfirmed": True}, "unconfirmed"),
    ({"status": "SERVER_ACK"}, "sent"), ({"status": 2}, "sent"), ({"ack": 1}, "sent"),
    ({"status": "DELIVERY_ACK"}, "delivered"), ({"status": 3}, "delivered"), ({"ack": 2}, "delivered"),
    ({"status": "READ"}, "read"), ({"ack": 3}, "read"),
    ({"status": 5}, "played"), ({"ack": 4}, "played"),
    ({"status": -1}, "failed"), ({"status": "-4"}, "failed"),
    ({"MessageUpdate": [{"status": "SERVER_ACK"}, {"status": "READ"}]}, "read"),
    ({"MessageUpdate": [{"status": "SERVER_ACK"}, {"status": "-2"}]}, "failed"),
    ({"MessageUpdate": [{"status": "-2"}, {"status": "SERVER_ACK"}]}, "sent"),
    ({"MessageUpdate": ["junk", {"status": None}]}, ""),
])
def test_stage_of_a_sent_message(fields, stage):
    assert message_stage(sent(**fields)) == stage


def test_a_received_message_only_says_it_was_played():
    received = {"key": {"id": "A", "fromMe": False}}
    assert message_stage({**received, "status": "READ"}) == ""
    assert message_stage({**received, "status": -1}) == ""
    assert message_stage({**received, "status": "PLAYED"}) == "played"


def test_the_chat_with_oneself_has_no_receipts():
    me = lambda: True
    assert message_stage(sent(status="READ"), me) == ""
    assert message_stage(sent(status="PLAYED"), me) == ""
    assert message_stage(sent(_local_pending=True), me) == "pending"
    assert message_stage(sent(status=-1), me) == "failed"


def test_the_chat_is_not_looked_up_for_a_message_still_on_its_way():
    def lookup():
        raise AssertionError("asked for nothing")
    assert message_stage(sent(_local_pending=True), lookup) == "pending"


def test_every_stage_has_its_words(monkeypatch):
    from core.i18n import I18n
    i18n = I18n("en-US")
    for key in STAGE_KEYS.values():
        assert i18n.t(key) != key
