"""Temporary messages of groups: what has expired, and the sweep that removes it."""
import os
import types

from core.expired_group_messages import (
    expired_messages, group_timer, remove_files, retain_setting,
)
from main_window.expired_messages import ExpiredMessagesMixin

DAY = 86400
NOW = 10 * DAY


def group(duration=DAY, stamp=DAY, jid="1@g.us"):
    return {"remoteJid": jid, "ephemeralDuration": duration, "ephemeralSettingTimestamp": stamp}


def msg(mid, ts, **extra):
    return {"key": {"id": mid}, "messageTimestamp": ts, **extra}


def ids(chat, records):
    return [m["key"]["id"] for m in expired_messages(chat, records, NOW)]


def test_setting_is_off_by_default():
    assert retain_setting({}) is False
    assert retain_setting({"storage": {"retain_group_temporary_messages": True}}) is True


def test_only_groups_with_a_known_timer_have_one():
    assert group_timer(group()) == (DAY, DAY)
    assert group_timer(group(jid="5511@s.whatsapp.net")) is None
    assert group_timer(group(duration=0)) is None
    assert group_timer(group(stamp=0)) is None
    assert group_timer({"remoteJid": "1@g.us"}) is None
    assert group_timer(group(duration=True)) is None


def test_a_message_expires_when_its_timer_has_run_out():
    records = [msg("old", 3 * DAY), msg("edge", NOW - DAY), msg("fresh", NOW - DAY + 1)]
    assert ids(group(), records) == ["old", "edge"]


def test_a_message_older_than_the_timer_setting_never_expires():
    assert ids(group(stamp=5 * DAY), [msg("before", 2 * DAY), msg("after", 5 * DAY)]) == ["after"]


def test_milliseconds_timestamps_are_read():
    base = 1_700_000_000
    chat = group(stamp=base)
    assert [m["key"]["id"] for m in expired_messages(chat, [msg("ms", (base + 100) * 1000)],
                                                     base + 3 * DAY)] == ["ms"]


def test_starred_unsent_and_failed_messages_stay():
    records = [msg("star", 3 * DAY, starred=True), msg("failed", 3 * DAY, _send_failed=True),
               msg("pending", 3 * DAY, _local_pending=True), msg("local", 3 * DAY, _local_id="local")]
    records[3]["key"]["id"] = "local"
    assert ids(group(), records) == []


def test_a_chat_that_is_not_a_timed_group_expires_nothing():
    assert ids(group(jid="5511@s.whatsapp.net"), [msg("a", 3 * DAY)]) == []


def test_remove_files_skips_missing_ones(tmp_path):
    present = tmp_path / "a.wzmedia"
    present.write_bytes(b"x")
    assert remove_files([str(present), str(tmp_path / "gone")]) == 1
    assert not present.exists()


class FakeDb:
    def __init__(self, records):
        self.records, self.deleted = records, []

    def get_messages(self, jid, limit, offset):
        return self.records[offset:offset + limit]

    def delete_messages(self, jid, ids):
        self.deleted.extend((jid, mid) for mid in ids)


def test_the_sweep_finds_expired_records_in_the_database():
    db = FakeDb([msg("fresh", NOW), msg("old", 3 * DAY), msg("older", 2 * DAY), msg("pre", 100)])
    stub = types.SimpleNamespace(db=db)
    found = ExpiredMessagesMixin._expired_group_records(stub, "1@g.us", group(), NOW)
    assert [m["key"]["id"] for m in found] == ["old", "older"]


def test_removal_drops_memory_rows_and_database_rows():
    db = FakeDb([])
    chat = group()
    chat["messages"] = {"messages": {"records": [msg("old", 3 * DAY), msg("keep", NOW)]}}
    calls = []
    stub = types.SimpleNamespace(
        db=db, chats={"1@g.us": chat}, conversations_panel=None,
        _recompute_chat_last_message=lambda jid, persist=True: calls.append(("last", persist)),
        _schedule_set_chats=lambda: calls.append("list"),
        _schedule_save=lambda dirty_jid=None: calls.append(("save", dirty_jid)))
    ExpiredMessagesMixin._remove_expired_group_messages(stub, "1@g.us", {"old"})
    assert [m["key"]["id"] for m in chat["messages"]["messages"]["records"]] == ["keep"]
    assert db.deleted == [("1@g.us", "old")]
    # Not persisted here: that would wait for the database on the window's thread.
    assert calls == [("last", False), "list", ("save", "1@g.us")]
