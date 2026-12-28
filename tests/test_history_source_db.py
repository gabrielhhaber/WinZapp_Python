"""core/local_history_import/source_db.py: a backup's database, read-only."""

import sqlite3

import pytest

from core.local_history_import.source_db import any_match, open_readonly, source_stats


@pytest.fixture
def backup(tmp_path):
    # A folder name that has to be quoted in a file: URI.
    folder = tmp_path / "cópia #1 100%"
    folder.mkdir()
    path = folder / "msgstore.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE message (kind INTEGER, timestamp INTEGER)")
    conn.executemany("INSERT INTO message VALUES (?, ?)", [(0, 0), (0, 5000), (1, 9000), (7, 12000)])
    conn.commit()
    conn.close()
    return str(path)


def test_the_backup_cannot_be_written(backup):
    conn = open_readonly(backup)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM message")
    finally:
        conn.close()


def test_stats_ignore_rows_without_a_date(backup):
    conn = open_readonly(backup)
    try:
        def to_seconds(value):
            return int(value or 0) // 1000

        assert source_stats(conn, "message", "timestamp", "kind IN (0, 1)", to_seconds) == (3, 5, 9)
        assert source_stats(conn, "message", "timestamp", "", to_seconds) == (4, 5, 12)
        assert source_stats(conn, "message", "", "kind = 0", to_seconds) == (2, 0, 0)
    finally:
        conn.close()


def test_any_match(backup):
    conn = open_readonly(backup)
    try:
        assert any_match(conn, "message m", ["m.kind = 0", "m.timestamp > ?"], [1]) is True
        assert any_match(conn, "message m", ["m.kind = 3"], []) is False
        assert any_match(conn, "message", [], []) is True
    finally:
        conn.close()
