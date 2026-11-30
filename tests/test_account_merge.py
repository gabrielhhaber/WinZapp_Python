"""Issue #984: bringing across the messages another copy of an account has."""

import os
import sqlite3

import pytest

from core import account_merge as merge
from core.database import _SCHEMA_SQL


def _account(folder, key=b"k" * 44, messages=(), chats=(), media=()):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, merge.KEY_NAME), "wb") as handle:
        handle.write(key)
    conn = sqlite3.connect(os.path.join(folder, merge.DB_NAME))
    conn.executescript(_SCHEMA_SQL)
    for msg_id, jid, ts in messages:
        conn.execute(
            "INSERT INTO messages (message_id, remote_jid, message_json, timestamp) "
            "VALUES (?, ?, ?, ?)", (msg_id, jid, "enc-" + msg_id, ts))
    for jid, t, last in chats:
        conn.execute("INSERT INTO chats (jid, remote_jid, t, last_message_json) "
                     "VALUES (?, ?, ?, ?)", (jid, jid, t, last))
    conn.commit()
    conn.close()
    for rel in media:
        path = os.path.join(folder, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(b"x")
    return folder


def _ids(folder):
    conn = sqlite3.connect(os.path.join(folder, merge.DB_NAME))
    try:
        return {r[0] for r in conn.execute("SELECT message_id FROM messages")}
    finally:
        conn.close()


def test_only_the_missing_messages_come_across(tmp_path):
    ours = _account(str(tmp_path / "ours"), messages=[("a", "x@s", 1), ("b", "x@s", 2)])
    theirs = _account(str(tmp_path / "theirs"), messages=[("b", "x@s", 2), ("c", "x@s", 3)])
    counts = merge.merge_account_data(theirs, ours)
    assert counts["messages"] == 1
    assert _ids(ours) == {"a", "b", "c"}
    assert _ids(theirs) == {"b", "c"}          # the other copy is only read
    assert os.path.isfile(os.path.join(ours, merge.BACKUP_NAME))


def test_a_row_both_hold_is_left_as_this_copy_has_it(tmp_path):
    ours = _account(str(tmp_path / "ours"), messages=[("a", "x@s", 1)])
    theirs = _account(str(tmp_path / "theirs"), messages=[("a", "x@s", 1)])
    sqlite3.connect(os.path.join(theirs, merge.DB_NAME)).execute(
        "UPDATE messages SET message_json='edited'").connection.commit()
    merge.merge_account_data(theirs, ours)
    conn = sqlite3.connect(os.path.join(ours, merge.DB_NAME))
    assert conn.execute("SELECT message_json FROM messages").fetchone()[0] == "enc-a"


def test_the_chat_takes_the_newer_last_message_and_new_chats_come_across(tmp_path):
    ours = _account(str(tmp_path / "ours"), chats=[("x@s", 5, "old")])
    theirs = _account(str(tmp_path / "theirs"), chats=[("x@s", 9, "new"), ("y@s", 2, "y")])
    merge.merge_account_data(theirs, ours)
    conn = sqlite3.connect(os.path.join(ours, merge.DB_NAME))
    rows = dict((r[0], (r[1], r[2])) for r in conn.execute(
        "SELECT jid, t, last_message_json FROM chats"))
    assert rows == {"x@s": (9, "new"), "y@s": (2, "y")}


def test_a_chat_that_is_older_in_the_other_copy_is_not_touched(tmp_path):
    ours = _account(str(tmp_path / "ours"), chats=[("x@s", 9, "new")])
    theirs = _account(str(tmp_path / "theirs"), chats=[("x@s", 5, "old")])
    merge.merge_account_data(theirs, ours)
    conn = sqlite3.connect(os.path.join(ours, merge.DB_NAME))
    assert conn.execute("SELECT last_message_json FROM chats").fetchone()[0] == "new"


def test_media_files_it_lacks_are_copied_and_its_own_kept(tmp_path):
    ours = _account(str(tmp_path / "ours"), media=["media/a.wzmedia"])
    theirs = _account(str(tmp_path / "theirs"),
                      media=["media/a.wzmedia", "media/b.wzmedia", "voice_messages/c.msv"])
    assert merge.merge_account_data(theirs, ours)["files"] == 2
    assert sorted(os.listdir(os.path.join(ours, "media"))) == ["a.wzmedia", "b.wzmedia"]


def test_another_account_or_itself_is_refused(tmp_path):
    ours = _account(str(tmp_path / "ours"), messages=[("a", "x@s", 1)])
    other = _account(str(tmp_path / "other"), key=b"z" * 44, messages=[("c", "x@s", 3)])
    with pytest.raises(merge.MergeError):
        merge.merge_account_data(other, ours)
    with pytest.raises(merge.MergeError):
        merge.merge_account_data(ours, ours)
    assert _ids(ours) == {"a"}


def test_a_failure_leaves_this_database_as_it_was(tmp_path, monkeypatch):
    ours = _account(str(tmp_path / "ours"), messages=[("a", "x@s", 1)])
    theirs = _account(str(tmp_path / "theirs"), messages=[("c", "x@s", 3)])

    def boom(conn):
        raise RuntimeError("boom")
    monkeypatch.setattr(merge, "_refresh_chat_last_message", boom)
    with pytest.raises(RuntimeError):
        merge.merge_account_data(theirs, ours)
    assert _ids(ours) == {"a"}


def test_count_missing_and_resolving_the_folder(tmp_path):
    ours = _account(str(tmp_path / "ours" / "data" / "accounts" / "id1"),
                    messages=[("a", "x@s", 1)])
    theirs_root = tmp_path / "theirs"
    theirs = _account(str(theirs_root / "data" / "accounts" / "id1"),
                      messages=[("a", "x@s", 1), ("b", "x@s", 2), ("c", "x@s", 3)])
    assert merge.count_missing(theirs, ours) == 2
    for chosen in (theirs, str(theirs_root / "data"), str(theirs_root)):
        assert merge.resolve_source_dir(chosen, "id1") == theirs
    assert merge.resolve_source_dir(str(tmp_path), "id1") is None


def test_pending_request_and_origin_roundtrip(tmp_path):
    own = _account(str(tmp_path / "own"))
    other = _account(str(tmp_path / "other"))
    assert merge.pending_source(own) is None
    merge.request_merge(own, other)
    assert merge.pending_source(own) == other
    merge.clear_pending(own)
    assert merge.pending_source(own) is None
    merge.remember_origin(own, other)
    assert merge.origin(own) == (other, 0)
    merge.mark_offered(own, other)
    assert merge.origin(own)[1] == merge.source_signature(other) > 0
