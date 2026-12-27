"""How long a database call made by the window waits while the sync writes.

Every DatabaseBridge call, from any thread, goes through one SQLite connection
(aiosqlite runs it on one thread). The window reads a conversation page
(``get_messages``) and writes small values (``set_metadata_json``) on the wx
thread, so it waits for every sync batch queued before it. This measures that
wait with real DatabaseBridge objects in a temporary folder; no window is
created and no user data is touched.

    uv run python winzapp_tools/bench_db_contention.py [--writers 4] [--seconds 8]
        [--dir D:\\slow-drive\\tmp] [--json out.json]

``--dir`` puts the database on another drive (an HDD, a USB stick, a folder the
antivirus scans) to see what a slower machine pays. Each run is done twice:
with SQLite's default ``synchronous`` (FULL, what WinZapp uses today) and with
``synchronous=NORMAL``.
"""

import argparse
import json
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))

from cryptography.fernet import Fernet  # noqa: E402

from core.database_bridge import DatabaseBridge  # noqa: E402

BATCH = 200          # get-messages count=200, as the sync asks
UI_EVERY = 0.05      # one window call every 50 ms


def _batch(jid, writer, n, start):
    return [{"key": {"remoteJid": jid, "id": f"w{writer}-{start + i}", "fromMe": False},
             "messageTimestamp": 1_700_000_000 + start + i,
             "message": {"conversation": "x" * 120}} for i in range(n)]


def percentiles(samples):
    if not samples:
        return {}
    s = sorted(samples)
    pick = lambda q: s[min(len(s) - 1, int(q * len(s)))]  # noqa: E731
    return {"n": len(s), "median_ms": round(statistics.median(s) * 1000, 1),
            "p95_ms": round(pick(0.95) * 1000, 1), "max_ms": round(s[-1] * 1000, 1)}


def run(folder: Path, writers: int, seconds: float, synchronous: str) -> dict:
    db_path = folder / f"bench-{synchronous}.db"
    bridge = DatabaseBridge(str(db_path), Fernet.generate_key())
    try:
        if synchronous != "default":
            bridge._call(bridge._db._conn.execute(f"PRAGMA synchronous={synchronous}"))
        reader_jid = "reader@s.whatsapp.net"
        bridge.insert_messages_batch(reader_jid, _batch(reader_jid, 99, 200, 0))
        stop = threading.Event()
        written = [0]

        def writer(index):
            jid = f"chat{index}@s.whatsapp.net"
            n = 0
            while not stop.is_set():
                bridge.insert_messages_batch(jid, _batch(jid, index, BATCH, n))
                bridge.set_metadata_json(f"sync_state_{index}", {"n": n})
                n += BATCH
                written[0] += BATCH

        threads = [threading.Thread(target=writer, args=(i,), daemon=True, name=f"bench-writer-{i}")
                   for i in range(writers)]
        idle_read, idle_write = [], []
        for _ in range(20):
            t0 = time.perf_counter()
            bridge.get_messages(reader_jid, limit=200)
            idle_read.append(time.perf_counter() - t0)
            t0 = time.perf_counter()
            bridge.set_metadata_json("opened_conversations_v1", ["reader@s.whatsapp.net"])
            idle_write.append(time.perf_counter() - t0)
        for t in threads:
            t.start()
        reads, writes = [], []
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            t0 = time.perf_counter()
            bridge.get_messages(reader_jid, limit=200)
            reads.append(time.perf_counter() - t0)
            t0 = time.perf_counter()
            bridge.set_metadata_json("opened_conversations_v1", ["reader@s.whatsapp.net"])
            writes.append(time.perf_counter() - t0)
            time.sleep(UI_EVERY)
        stop.set()
        for t in threads:
            t.join(timeout=60)
        return {"synchronous": synchronous, "writers": writers,
                "messages_written_per_s": round(written[0] / seconds),
                "ui_read_idle": percentiles(idle_read),
                "ui_small_write_idle": percentiles(idle_write),
                "ui_read_during_sync": percentiles(reads),
                "ui_small_write_during_sync": percentiles(writes)}
    finally:
        bridge.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--writers", type=int, default=4)
    parser.add_argument("--seconds", type=float, default=8.0)
    parser.add_argument("--dir", help="folder for the temporary databases")
    parser.add_argument("--json")
    args = parser.parse_args(argv)
    results = []
    with tempfile.TemporaryDirectory(dir=args.dir, prefix="winzapp-bench-") as tmp:
        for mode in ("default", "NORMAL"):
            result = run(Path(tmp), args.writers, args.seconds, mode)
            results.append(result)
            print(json.dumps(result))
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
