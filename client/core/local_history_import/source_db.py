"""Reading a backup's own SQLite database: how it is opened, and the two
whole-backup questions every reader asks.

The Android readers and the iOS ones look at different tables and columns, but
count, date and match them in the same way.
"""

import os
import sqlite3
import urllib.parse


def _configured(conn: sqlite3.Connection) -> sqlite3.Connection:
    for pragma in (
        "PRAGMA temp_store = MEMORY",
        "PRAGMA cache_size = -65536",
        "PRAGMA mmap_size = 268435456",
    ):
        try:
            conn.execute(pragma)
        except sqlite3.Error:
            pass
    return conn


def open_readonly(path: str) -> sqlite3.Connection:
    """*path* opened read-only, as immutable when that is refused, and the
    plain way as the last resort."""
    abs_path = os.path.abspath(path).replace("\\", "/")
    encoded = urllib.parse.quote(abs_path, safe="/:")
    for params in ("mode=ro", "mode=ro&immutable=1"):
        try:
            return _configured(sqlite3.connect(f"file:{encoded}?{params}", uri=True))
        except sqlite3.Error:
            continue
    return _configured(sqlite3.connect(path))


def source_stats(conn, table: str, date_column: str, type_clause: str, to_seconds) -> tuple[int, int, int]:
    """(messages, earliest, latest) of the whole *table*, whatever the filters
    chosen. *date_column* is "" when the database has none; *to_seconds* reads
    what it holds."""
    where = f"WHERE {type_clause}" if type_clause else ""
    if date_column:
        sql = (
            "SELECT COUNT(*), "
            f"MIN(CASE WHEN {date_column} > 0 THEN {date_column} END), "
            f"MAX(CASE WHEN {date_column} > 0 THEN {date_column} END) "
            f"FROM {table} {where}"
        )
    else:
        sql = f"SELECT COUNT(*), NULL, NULL FROM {table} {where}"
    row = conn.execute(sql).fetchone()
    return (
        int(row[0] or 0) if row else 0,
        to_seconds(row[1]) if row else 0,
        to_seconds(row[2]) if row else 0,
    )


def any_match(conn, source: str, clauses, params) -> bool:
    """Whether any row of *source* (a table, with its alias) meets *clauses*."""
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(f"SELECT 1 FROM {source} {where} LIMIT 1", params).fetchone() is not None
