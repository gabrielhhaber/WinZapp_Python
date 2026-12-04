"""#976: a real old-style group ("<phone>-<timestamp>@g.us") was merged into
the self-chat by the self-chat artifact detectors when one of its records had
a participant carrying the group's own id."""

from core.group_jid import is_legacy_hyphenated_group
from tests.test_historical_self_chat_guard import _GuardStub, MY_PHONE


def test_hyphenated_group_detected():
    assert is_legacy_hyphenated_group("5511999999999-1600000000@g.us")
    assert not is_legacy_hyphenated_group("5511999999999@g.us")
    assert not is_legacy_hyphenated_group("120363000000000000@g.us")
    assert not is_legacy_hyphenated_group("1-2@s.whatsapp.net")
    assert not is_legacy_hyphenated_group(None)


def test_redirect_leaves_hyphenated_group_alone():
    stub = _GuardStub(my_jid=MY_PHONE)
    group = "5511888888888-1117000000@g.us"
    key = {"participant": group, "fromMe": False}
    assert stub._redirect_self_chat_artifact(group, key, False) == (group, False)


def test_redirect_still_catches_plain_group_artifact():
    stub = _GuardStub(my_jid=MY_PHONE)
    key = {"participant": "5511999999999@lid", "fromMe": False}
    assert stub._redirect_self_chat_artifact("5511999999999@g.us", key, False) == (MY_PHONE, True)


def test_dedup_pass_zero_keeps_hyphenated_group_out_of_the_self_chat():
    from tests.test_historical_self_chat_guard import _DedupStub, _stored_chat

    group = "5511888888888-1117000000@g.us"
    stub = _DedupStub(my_jid=MY_PHONE)
    chats = {group: _stored_chat(group, group, from_me=False)}

    out = stub.deduplicate_chats(chats)

    assert group in out
    assert MY_PHONE not in out
    assert stub.db.merges == []
