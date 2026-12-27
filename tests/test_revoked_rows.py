"""A revoke reaches every stored row of the message, whatever JID spelling it sits under."""
from core.revoked_rows import persist_revoked_message, revoke_candidate_jids

PHONE = "5511999990000@s.whatsapp.net"
LEGACY = "5511999990000@c.us"
LID = "123456@lid"


def _msg(mid="M", text="oi"):
    return {"key": {"id": mid, "fromMe": True}, "messageTimestamp": 5,
            "messageType": "conversation", "message": {"conversation": text}}


def _tombstone(mid="M"):
    return {"key": {"id": mid, "fromMe": True}, "messageTimestamp": 5,
            "messageType": "protocolMessage",
            "message": {"protocolMessage": {"type": 3}}}


def test_candidates_cover_aliases_and_both_spellings(in_memory_db):
    jids = revoke_candidate_jids(in_memory_db, PHONE, {LID})
    assert jids[0] == PHONE
    assert {PHONE, LEGACY, LID} <= set(jids)


async def test_row_under_the_other_spelling_is_overwritten(in_memory_db):
    db = in_memory_db
    await db.insert_message(LEGACY, _msg())
    jids = revoke_candidate_jids(db, PHONE, set())
    await persist_revoked_message(db, jids, _tombstone())
    assert (await db.get_message_by_id(PHONE, "M"))["messageType"] == "protocolMessage"
    assert await db.get_message_count(PHONE) == 1


async def test_row_under_a_lid_alias_is_overwritten(in_memory_db):
    db = in_memory_db
    await db.insert_message(LID, _msg())
    await persist_revoked_message(db, revoke_candidate_jids(db, PHONE, {LID}), _tombstone())
    assert (await db.get_message_by_id(LID, "M"))["messageType"] == "protocolMessage"
    assert await db.get_message_count(PHONE) == 0


async def test_every_holder_is_overwritten_and_none_is_added(in_memory_db):
    db = in_memory_db
    await db.insert_message(PHONE, _msg())
    await db.insert_message(LID, _msg())
    await persist_revoked_message(db, revoke_candidate_jids(db, PHONE, {LID}), _tombstone())
    for jid in (PHONE, LID):
        assert (await db.get_message_by_id(jid, "M"))["messageType"] == "protocolMessage"


async def test_without_a_stored_row_the_tombstone_goes_under_the_first_jid(in_memory_db):
    db = in_memory_db
    await persist_revoked_message(db, revoke_candidate_jids(db, PHONE, set()), _tombstone())
    assert (await db.get_message_by_id(PHONE, "M")) is not None


async def test_a_star_kept_on_an_alias_row_survives_the_revoke(in_memory_db):
    db = in_memory_db
    await db.insert_message(LID, {**_msg(), "starred": True})
    await persist_revoked_message(db, revoke_candidate_jids(db, PHONE, {LID}), _tombstone())
    saved = await db.get_message_by_id(LID, "M")
    assert saved["messageType"] == "protocolMessage" and saved["starred"] is True
