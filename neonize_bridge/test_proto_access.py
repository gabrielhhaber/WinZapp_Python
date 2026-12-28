"""A JID as text and a protobuf field's presence (proto_access.py)."""
from types import SimpleNamespace as N

import pytest

import proto_access as pa


@pytest.mark.parametrize("jid, expected", [
    (N(User="5511", Server="s.whatsapp.net"), "5511@s.whatsapp.net"),
    (N(User="1", Server="lid", Device=7), "1@lid"),
    (N(User="", Server="lid"), ""), (N(), ""), (None, "")])
def test_jid_text(jid, expected):
    assert pa.jid_text(jid) == expected


class Proto:
    Name = N(Name="a")
    Topic = N(Topic="b", TopicDeleted=False)

    def HasField(self, field):
        if field not in ("Name", "Topic"):
            raise ValueError(field)
        return field == "Name"


def test_has_field_of_a_protobuf_message_and_of_a_plain_object():
    """HasField() decides when it exists: Topic is there, but was not filled in."""
    assert pa.has_field(Proto(), "Name") and not pa.has_field(Proto(), "Topic")
    assert not pa.has_field(Proto(), "Locked")
    assert pa.has_field(N(Name="x"), "Name") and not pa.has_field(N(Name=None), "Name")
    assert not pa.has_field(None, "Name")
