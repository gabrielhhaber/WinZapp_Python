"""A group invitation received in a chat reaches the client in the shape
WhatsApp Web's model gives it (client/core/group_invites.py reads it)."""
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import GroupInviteMessage, Message

import msgmap


def test_a_group_invitation():
    m = Message(groupInviteMessage=GroupInviteMessage(
        groupJID="120363000000000002@g.us", inviteCode="AbCdEfGhIjKlMn",
        inviteExpiration=1900000000, groupName="Amigos", caption="Entra!"))
    out = msgmap.build(chat="5511999998888@s.whatsapp.net", from_me=False, id="X",
                       sender="5511999998888@s.whatsapp.net", ts=1, message=m)
    assert out["type"] == "groups_v4_invite"
    assert out["inviteGrp"] == "120363000000000002@g.us"
    assert out["inviteGrpName"] == "Amigos" and out["inviteCode"] == "AbCdEfGhIjKlMn"
    assert out["caption"] == "Entra!" and out["inviteCodeExp"] == 1900000000
