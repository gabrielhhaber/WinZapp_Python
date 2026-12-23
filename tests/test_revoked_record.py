"""One answer to "was this message taken back?", for every place that asks."""

import pytest

from core.revoked_record import is_revoke_protocol, is_revoke_type, is_revoked_record
from main_window.chat_list import ChatListMixin


def _record(kind):
    return {"messageType": "protocolMessage", "message": {"protocolMessage": {"type": kind}}}


@pytest.mark.parametrize("kind", [3, "REVOKE", "revoke"])
def test_every_spelling_of_a_revoke_is_one(kind):
    assert is_revoke_type(kind)
    assert is_revoked_record(_record(kind))
    assert is_revoke_protocol(_record(kind)["message"])


@pytest.mark.parametrize("kind", [0, 14, "EPHEMERAL_SETTING", None])
def test_other_protocol_messages_are_not(kind):
    assert not is_revoked_record(_record(kind))


@pytest.mark.parametrize("value", [None, {}, {"messageType": "conversation"}, "x"])
def test_what_is_not_a_protocol_record_is_not(value):
    assert not is_revoked_record(value)
    assert not is_revoke_protocol(value if isinstance(value, dict) else None)


def test_the_chat_list_preview_uses_the_same_answer():
    for kind in (3, "REVOKE", "revoke", 14):
        assert ChatListMixin._counts_as_last_message(_record(kind)) is is_revoked_record(
            _record(kind))


def test_one_answer_for_what_whatsapp_wrote_itself():
    from core.system_record import is_system_record
    from ui.conversation_panel.message_rendering import MessageRenderingMixin
    for record in ({"messageType": "groupNotification"}, {"messageType": "conversation"},
                   {"messageType": "call_log"}, None, "x"):
        assert MessageRenderingMixin._is_system_event(record) is is_system_record(record)
