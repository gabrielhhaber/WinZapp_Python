"""Benchmark the message database on synthetic data.

    python winzapp_tools/bench_database.py --json out.json
    python winzapp_tools/bench_database.py --client <other checkout>/client

Builds throw-away databases in a temporary directory with the real
DatabaseManager (same schema, same encryption), so no user data is read and no
window is opened. ``--client`` points at another tree's ``client/`` to compare
two versions on the same data. Times are milliseconds.
"""

import argparse
import asyncio
import json
import os
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

CHAT = "5500000000000@s.whatsapp.net"


def _message(index: int, jid: str) -> dict:
    return {
        "key": {"id": f"{jid[:6]}M{index:09d}", "remoteJid": jid, "fromMe": index % 3 == 0},
        "messageType": "conversation",
        "message": {"conversation": "synthetic message %d " % index + "lorem ipsum " * 8},
        "messageTimestamp": 1_600_000_000 + index // 2,  # pairs share a second
        "pushName": "Synthetic",
    }


async def _fill(db, jid: str, count: int, alternate_jid: str | None = None) -> None:
    """Insert *count* messages; with *alternate_jid*, every other one goes there."""
    conn = db._conn
    for start in range(0, count, 5000):
        rows = []
        for index in range(start, min(count, start + 5000)):
            target = alternate_jid if alternate_jid and index % 2 else jid
            msg = _message(index, target)
            values = db._build_message_values(target, msg)
            rows.append(values)
        marks = ",".join("?" * len(rows[0]))
        columns = ("message_id, remote_jid, from_me, participant, message_type, "
                   "message_json, timestamp, status")
        if len(rows[0]) != 8:
            columns += ", starred"
        await conn.executemany(f"INSERT INTO messages ({columns}) VALUES ({marks})", rows)
    await conn.commit()


async def _measure(action, repeat: int) -> dict:
    await action()  # warm the page cache; every variant gets the same one
    samples = []
    for _ in range(repeat):
        started = time.perf_counter()
        await action()
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    return {
        "n": repeat,
        "min": round(samples[0], 3),
        "median": round(statistics.median(samples), 3),
        "mean": round(statistics.fmean(samples), 3),
        "p95": round(samples[min(repeat - 1, int(repeat * 0.95))], 3),
        "max": round(samples[-1], 3),
    }


async def run(args) -> dict:
    from cryptography.fernet import Fernet

    from core.database import DatabaseManager

    results = {}
    with tempfile.TemporaryDirectory(prefix="winzapp-bench-") as folder:
        for size in args.sizes:
            db = DatabaseManager(os.path.join(folder, f"chat-{size}.db"), Fernet.generate_key())
            await db.connect()
            await _fill(db, CHAT, size)
            repeat = args.repeat if size <= 10_000 else max(10, args.repeat // 3)
            results[f"open_last_200/{size}"] = await _measure(
                lambda: db.get_messages(CHAT, limit=200), repeat)
            if hasattr(db, "get_messages_page"):
                results[f"open_page_with_count/{size}"] = await _measure(
                    lambda: db.get_messages_page(CHAT, limit=200), repeat)
            results[f"message_count/{size}"] = await _measure(
                lambda: db.get_message_count(CHAT), repeat)
            results[f"older_page_at_1000/{size}"] = await _measure(
                lambda: db.get_messages(CHAT, limit=200, offset=1000), repeat)
            results[f"last_page_of_history/{size}"] = await _measure(
                lambda: db.get_messages(CHAT, limit=500, offset=max(0, size - 500)), repeat)
            counter = iter(range(size, size + 10_000))
            results[f"insert_one/{size}"] = await _measure(
                lambda: db.insert_message(CHAT, _message(next(counter), CHAT)), repeat)
            await db.close()

        # A chat whose rows sit under both JID forms (legacy @c.us and the
        # canonical one), interleaved in time: the one case that still merges.
        size = args.sizes[-1]
        db = DatabaseManager(os.path.join(folder, "both.db"), Fernet.generate_key())
        await db.connect()
        await _fill(db, CHAT, size, CHAT.replace("@s.whatsapp.net", "@c.us"))
        repeat = max(10, args.repeat // 3)
        for label, offset in (("0", 0), ("1000", 1000), ("half", size // 2),
                              ("end", max(0, size - 200))):
            results[f"both_jid_forms/{size}/offset_{label}"] = await _measure(
                lambda offset=offset: db.get_messages(CHAT, limit=200, offset=offset), repeat)
        await db.close()

        # Startup: every chat's newest page, as get_chats() does.
        db = DatabaseManager(os.path.join(folder, "many.db"), Fernet.generate_key())
        await db.connect()
        for number in range(args.chats):
            jid = f"55{number:011d}@s.whatsapp.net"
            await _fill(db, jid, args.per_chat)
            await db.upsert_chat(jid, {"remoteJid": jid, "name": f"Chat {number}"})
        results[f"get_chats/{args.chats}x{args.per_chat}"] = await _measure(db.get_chats, 5)
        await db.close()
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", default=str(Path(__file__).resolve().parents[1] / "client"))
    parser.add_argument("--sizes", type=int, nargs="+", default=[100, 1000, 10_000, 100_000])
    parser.add_argument("--chats", type=int, default=300)
    parser.add_argument("--per-chat", type=int, default=300)
    parser.add_argument("--repeat", type=int, default=30)
    parser.add_argument("--json")
    args = parser.parse_args()
    sys.path.insert(0, args.client)
    report = {
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "client": args.client,
        "results": asyncio.run(run(args)),
    }
    for name, row in report["results"].items():
        print(f"{name:32} median {row['median']:10.3f}  p95 {row['p95']:10.3f}  n={row['n']}")
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
