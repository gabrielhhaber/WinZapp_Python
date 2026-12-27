"""A displaced phone or LID must not inherit another chat's profile name."""

import pytest

from main import MainWindow
from tests.test_get_remote_chats_persistence import _chat, _make, post  # noqa: F401


PHONE = "447700900001@s.whatsapp.net"
LID = "123456789012345@lid"


@pytest.mark.parametrize("writer", ["register", "snapshot"])
@pytest.mark.parametrize("old_phone, old_lid, displaced", [
    ("447700900002@s.whatsapp.net", LID, "447700900002@s.whatsapp.net"),
    (PHONE, "123456789012346@lid", "123456789012346@lid"),
], ids=["lid-changes-phone", "phone-changes-lid"])
def test_reassigned_alias_does_not_duplicate_profile_name(
        post, writer, old_phone, old_lid, displaced):
    win = _make()
    win._is_self_jid = lambda jid: False
    win._is_bad_contact_name = MainWindow._is_bad_contact_name
    win._get_contact_tolerant = MainWindow._get_contact_tolerant.__get__(win)
    win._find_alt_jid_from_messages = MainWindow._find_alt_jid_from_messages.__get__(win)
    win._follow_saved_contacts = MainWindow._follow_saved_contacts.__get__(win)
    win._lid_to_phone = {old_lid: old_phone}
    win._phone_to_lid = {old_phone: old_lid}

    named = _chat(PHONE, pushName="Alice")
    if writer == "register":
        MainWindow.register_jid_mapping(win, LID, PHONE, save=False, defer_ui=True)
    else:
        named["lastMessage"] = {"key": {"remoteJid": PHONE, "remoteJidAlt": LID}}

    post["payload"] = [_chat(displaced), named]
    chats = win.get_remote_chats({}, persist_full=False, notify_errors=False)

    assert MainWindow._resolve_contact_name(win, chats[PHONE]) == "Alice"
    assert MainWindow._resolve_contact_name(win, chats[displaced]) is None
    assert win._lid_to_phone == {LID: PHONE}
    assert win._phone_to_lid == {PHONE: LID}

    # A later scan of stored messages still sees the old association.
    key = {"remoteJid": old_lid, "remoteJidAlt": old_phone}
    win.chats = {old_lid: {"messages": {"messages": {"records": [{"key": key}]}}}}
    MainWindow._build_lid_to_phone_cache(win)
    assert win._lid_to_phone == {LID: PHONE}
    assert win._phone_to_lid == {PHONE: LID}
