"""get_messages()/get_messages_asc() read each JID variant through the index.

They must answer exactly what the single ``remote_jid IN (...)`` query they
replace answered — same rows, same order — and must not sort a whole chat to
return one page of it.
"""

import asyncio
import shutil

import pytest
from cryptography.fernet import Fernet

from core.database import DatabaseManager

PHONE = "5511999990000@s.whatsapp.net"
LEGACY = "5511999990000@c.us"
GROUP = "120363000000000000@g.us"


def _msg(mid, jid, ts):
    return {"key": {"id": mid, "remoteJid": jid, "fromMe": False},
            "messageType": "conversation",
            "message": {"conversation": mid}, "messageTimestamp": ts}


@pytest.fixture
async def db(tmp_path):
    manager = DatabaseManager(str(tmp_path / "m.db"), Fernet.generate_key())
    await manager.connect()
    yield manager
    await manager.close()


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    """(file, key) of a database with _fill's rows, written once: each of its 80
    messages waits for the disk, and 55 tests read the same ones."""
    path, key = tmp_path_factory.mktemp("filled") / "m.db", Fernet.generate_key()

    async def write():
        manager = DatabaseManager(str(path), key)
        await manager.connect()
        await _fill(manager)
        await manager.close()
    asyncio.run(write())
    return path, key


@pytest.fixture
async def filled_db(filled, tmp_path):
    path, key = filled
    manager = DatabaseManager(str(shutil.copy(path, tmp_path / "m.db")), key)
    await manager.connect()
    yield manager
    await manager.close()


async def _fill(db):
    # Ties on the timestamp, interleaved variants, and another chat.
    for index in range(40):
        jid = LEGACY if index % 3 == 0 else PHONE
        await db.insert_message(jid, _msg(f"m{(index * 17) % 40:02d}", jid, 1000 + index // 4))
        await db.insert_message(GROUP, _msg(f"g{index:02d}", GROUP, 1000 + index))


async def _reference(db, jid, direction, limit, offset):
    jids = db._jid_variants(jid)
    marks = ",".join("?" * len(jids))
    cursor = await db._conn.execute(
        f"SELECT message_json FROM messages WHERE remote_jid IN ({marks}) "
        f"ORDER BY timestamp {direction}, message_id LIMIT ? OFFSET ?",
        (*jids, limit, offset))
    return [db._decrypt_json(row[0])["key"]["id"] for row in await cursor.fetchall()]


@pytest.mark.parametrize("jid", [PHONE, LEGACY, GROUP, "none@s.whatsapp.net"])
@pytest.mark.parametrize("limit,offset", [
    (200, 0), (7, 0), (7, 5), (7, 38), (7, 100), (0, 0), (1, 39), (-1, 0), (-1, 10),
])
async def test_a_page_matches_the_single_query(filled_db, jid, limit, offset):
    newest = await filled_db.get_messages(jid, limit=limit, offset=offset)
    oldest = await filled_db.get_messages_asc(jid, limit=limit, offset=offset)
    assert [m["key"]["id"] for m in newest] == await _reference(filled_db, jid, "DESC", limit, offset)
    assert [m["key"]["id"] for m in oldest] == await _reference(filled_db, jid, "ASC", limit, offset)


@pytest.mark.parametrize("jid,stored", [
    (PHONE, [PHONE]), (PHONE, [LEGACY]), (PHONE, [PHONE, LEGACY]), (GROUP, [GROUP]),
])
@pytest.mark.parametrize("direction", ["DESC", "ASC"])
async def test_each_form_holding_rows_is_read_through_the_index(db, jid, stored, direction):
    """Sorting the last ORDER BY term within one timestamp is fine; a temp
    B-tree for the whole ORDER BY inside a form's own read is the sort of the
    whole chat."""
    for number, form in enumerate(stored * 6):
        await db.insert_message(form, _msg(f"m{number}", form, 1000 + number))
    read = db.get_messages if direction == "DESC" else db.get_messages_asc
    statements = []
    await db._conn.set_trace_callback(statements.append)
    page = await read(jid, limit=4)
    await db._conn.set_trace_callback(None)
    assert [m["key"]["id"] for m in page] == await _reference(db, jid, direction, 4, 0)
    cursor = await db._conn.execute("EXPLAIN QUERY PLAN " + statements[-1])
    rows = [tuple(row) for row in await cursor.fetchall()]
    searches = [row for row in rows if row[3].startswith("SEARCH messages")]
    assert len(searches) == len(stored)
    for search in searches:
        assert "idx_msgs_jid_ts" in search[3]
        siblings = [row[3] for row in rows if row[1] == search[1]]
        assert "USE TEMP B-TREE FOR ORDER BY" not in siblings


async def _twins(db, count=12, per_second=3):
    """The same message_id and second stored under both forms, plus singles."""
    for index in range(count):
        stamp = 1000 + index // per_second
        for form in (PHONE, LEGACY):
            await db.insert_message(form, _msg(f"t{index:02d}", form, stamp))
    for index in range(5):
        await db.insert_message(PHONE, _msg(f"s{index}", PHONE, 1000 + index))


async def _walk(read, size):
    """Every page of *size* rows, until an empty one."""
    seen, offset = [], 0
    while True:
        page = await read(PHONE, limit=size, offset=offset)
        if not page:
            return seen
        seen += [(m["key"]["id"], m["key"]["remoteJid"]) for m in page]
        offset += size


@pytest.mark.parametrize("read_name", ["get_messages", "get_messages_asc"])
@pytest.mark.parametrize("size", [1, 2, 3, 5, 7, 29, 100])
async def test_twin_rows_survive_page_boundaries(db, read_name, size):
    """No row is lost or shown twice when a page ends between two twins, and
    the pages add up to the one big read."""
    await _twins(db)
    read = getattr(db, read_name)
    walked = await _walk(read, size)
    everything = await _walk(read, 1000)
    assert walked == everything
    assert len(walked) == len(set(walked)) == 12 * 2 + 5


@pytest.mark.parametrize("read_name", ["get_messages", "get_messages_asc"])
async def test_twin_order_is_fixed_and_repeatable(db, read_name):
    await _twins(db)
    read = getattr(db, read_name)
    first = await _walk(read, 1000)
    for _ in range(3):
        assert await _walk(read, 1000) == first
    # Within one second and id the canonical form comes after the legacy one
    # (remote_jid order), in both directions.
    twins = [row for row in first if row[0] == "t00"]
    assert [jid for _id, jid in twins] == sorted(jid for _id, jid in twins)


async def test_twins_are_kept_as_two_rows(db):
    await _twins(db, count=1)
    page = await db.get_messages(PHONE, limit=10)
    assert sorted(m["key"]["remoteJid"] for m in page if m["key"]["id"] == "t00") == [LEGACY, PHONE]


@pytest.mark.parametrize("jid", [PHONE, LEGACY, GROUP, "none@s.whatsapp.net"])
@pytest.mark.parametrize("limit", [200, 7, 1, 0])
async def test_the_page_with_its_count_matches_the_two_calls_it_replaces(filled_db, jid, limit):
    page, total = await filled_db.get_messages_page(jid, limit=limit)
    assert [m["key"]["id"] for m in page] == await _reference(filled_db, jid, "DESC", limit, 0)
    assert total == await filled_db.get_message_count(jid)


@pytest.mark.parametrize("jid", [PHONE, LEGACY, GROUP])
async def test_opening_a_chat_waits_in_the_queue_twice_at_most(filled_db, jid):
    statements = []
    await filled_db._conn.set_trace_callback(statements.append)
    await filled_db.get_messages_page(jid, limit=200)
    await filled_db._conn.set_trace_callback(None)
    # One statement counts every JID form (the total and which forms hold
    # rows), one reads the page: a separate count would be a third wait.
    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 2


async def test_the_total_adds_up_both_forms_of_a_chat(db):
    await _twins(db, count=5)
    _page, total = await db.get_messages_page(PHONE, limit=3)
    cursor = await db._conn.execute("SELECT COUNT(*) FROM messages")
    assert total == (await cursor.fetchone())[0] == await db.get_message_count(PHONE)
