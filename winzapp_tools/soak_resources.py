"""Repeat non-GUI operations and watch what the process holds.

    python -X utf8 winzapp_tools/soak_resources.py [--client DIR] [--counts 100,1000,3000,10000]
                                                    [--only name,name] [--json out.json]

Synthetic data, temporary directories, no window, no network, no user data.
Windows only for handles/GDI/USER (ctypes, no extra package); on other systems
those columns are 0. For every scenario: one warm-up run, then the operation is
repeated and the process is sampled after each count. A plateau means caches
and allocators settled; a line that keeps rising between the larger counts is a
leak candidate. Nothing here calls gc.collect() to flatten the result: the
Python heap comes from tracemalloc, the rest from the operating system.

USS needs psutil, which WinZapp does not depend on; Private Bytes (the
process's committed private memory) is reported instead, plus the working set.
"""
import argparse
import ctypes
import json
import os
import sys
import tempfile
import threading
import time
import tracemalloc
from ctypes import wintypes

KERNEL = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None
USER = ctypes.WinDLL("user32") if os.name == "nt" else None
PSAPI = ctypes.WinDLL("psapi") if os.name == "nt" else None


class _Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t)]


if os.name == "nt":
    KERNEL.GetCurrentProcess.restype = wintypes.HANDLE
    PSAPI.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
    KERNEL.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    USER.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]


def os_numbers() -> dict:
    if os.name != "nt":
        return {"private_mb": 0.0, "working_set_mb": 0.0, "handles": 0, "gdi": 0, "user": 0}
    process = KERNEL.GetCurrentProcess()
    counters = _Counters()
    counters.cb = ctypes.sizeof(counters)
    PSAPI.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb)
    handles = wintypes.DWORD()
    KERNEL.GetProcessHandleCount(process, ctypes.byref(handles))
    return {"private_mb": round(counters.PrivateUsage / 1048576, 2),
            "working_set_mb": round(counters.WorkingSetSize / 1048576, 2),
            "handles": handles.value,
            "gdi": USER.GetGuiResources(process, 0), "user": USER.GetGuiResources(process, 1)}


def sample(extra=None) -> dict:
    row = os_numbers()
    row["py_heap_kb"] = round(tracemalloc.get_traced_memory()[0] / 1024, 1)
    row["threads"] = threading.active_count()
    row["temp_files"] = len(os.listdir(tempfile.gettempdir()))
    if extra:
        row.update(extra())
    return row


# -- scenarios: each returns (setup(), step(i), teardown(), extra()) ---------------

def scenario_own_sent_ids(client, work):
    from core.own_sent_ids import OwnSentIds
    ids = OwnSentIds()
    return None, lambda i: (ids.add(f"id{i}"), ids.discard(f"id{i - 400}")), None, lambda: {"size": len(ids)}


def scenario_dropped_edit_ids(client, work):
    from core.own_sent_ids import OwnSentIds
    ids = OwnSentIds(limit=20000)
    return None, lambda i: ids.add(f"e{i}"), None, lambda: {"size": len(ids)}


def scenario_search_normalization(client, work):
    from core.utils import normalize_for_search
    texts = ["Čevapi Šećer Đorđe", "plain ascii text", "São Paulo Straße", "Привет мир", "Hadžirović"]
    return None, lambda i: normalize_for_search(texts[i % 5] + str(i % 97), "diacritics"), None, None


def scenario_journal_cycle(client, work):
    from cryptography.fernet import Fernet
    from core.server_event_journal import Journal, op_delete_message
    key = Fernet.generate_key()
    journal = Journal(lambda: os.path.join(work, "j.bin"), lambda: Fernet(key), lambda: "acct")

    def step(i):
        seq = journal.append(op_delete_message(["1@s.whatsapp.net"], f"m{i}"))
        journal.mark_done(seq)
    return None, step, None, lambda: {"journal_bytes": os.path.getsize(os.path.join(work, "j.bin"))
                                      if os.path.exists(os.path.join(work, "j.bin")) else 0}


def scenario_ordered_writes_with_database(client, work):
    from cryptography.fernet import Fernet
    from core.database_bridge import DatabaseBridge
    from core.ordered_db_writes import OrderedDbWrites
    from core.server_event_journal import Journal, op_delete_message, op_delete_chat
    key = Fernet.generate_key()
    db = DatabaseBridge(os.path.join(work, "t.db"), key)
    writer = OrderedDbWrites(get_db=lambda: db,
                             journal=Journal(lambda: os.path.join(work, "w.bin"), lambda: Fernet(key), lambda: "a"))
    jid = "9@s.whatsapp.net"

    def step(i):
        db.insert_message(jid, {"key": {"id": f"m{i}", "remoteJid": jid, "fromMe": False},
                                "messageTimestamp": 1700000000 + i, "messageType": "conversation",
                                "message": {"conversation": "x"}})
        writer.submit_op(op_delete_message([jid], f"m{i}"))
        if i % 50 == 49:
            writer.wait_for_pending(30)
            writer.submit_op(op_delete_chat(jid, 1700000000 + i))
    def teardown():
        writer.close(10)
        db.close()
    return None, step, teardown, lambda: {"unfinished": writer.unfinished()}


def scenario_database_reads(client, work):
    from cryptography.fernet import Fernet
    from core.database_bridge import DatabaseBridge
    db = DatabaseBridge(os.path.join(work, "r.db"), Fernet.generate_key())
    jid = "8@s.whatsapp.net"
    for n in range(300):
        db.insert_message(jid, {"key": {"id": f"s{n}", "remoteJid": jid, "fromMe": False},
                                "messageTimestamp": 1700000000 + n, "messageType": "conversation",
                                "message": {"conversation": "hello"}})
    return None, lambda i: db.get_messages(jid, limit=50), db.close, None


def scenario_audio_prepare_cancel(client, work):
    from cryptography.fernet import Fernet
    from core import audio_prepare
    key = Fernet.generate_key()
    path = os.path.join(work, "a.wav")
    with open(path, "wb") as f:
        f.write(Fernet(key).encrypt(b"RIFF" + b"\0" * 4000))

    def step(i):
        cancel_after = 2 + (i % 3)
        calls = {"n": 0}

        def wanted():
            calls["n"] += 1
            return calls["n"] < cancel_after or i % 3 == 0
        try:
            audio_prepare.discard_prepared(audio_prepare.prepare_audio(path, ".wav", key, lambda: None, wanted))
        except audio_prepare.Cancelled:
            pass
    return None, step, None, None


def scenario_killed_subprocess(client, work):
    from core.audio_transcode import _run_cancellable
    flag = {"stop": False}
    def step(i):
        flag["stop"] = False
        threading.Timer(0.05, lambda: flag.update(stop=True)).start()
        try:
            _run_cancellable([sys.executable, "-c", "import time; time.sleep(30)"], 30, 0,
                             cancelled=lambda: flag["stop"])
        except Exception:
            pass
    return None, step, None, None


SCENARIOS = {name[len("scenario_"):]: fn for name, fn in globals().items() if name.startswith("scenario_")}
SLOW = {"killed_subprocess": 150, "ordered_writes_with_database": 3000}   # cap on repetitions


BEYOND_LIMIT = {"dropped_edit_ids": [1000, 10000, 30000, 60000],   # past its 20,000 bound
                "killed_subprocess": [50, 100, 150]}


def run(name, client, counts):
    counts = BEYOND_LIMIT.get(name, counts)
    base = getattr(tempfile, "_soak_base", None) or tempfile.gettempdir()
    tempfile._soak_base = base
    work = tempfile.mkdtemp(prefix="soak_", dir=base)
    os.makedirs(os.path.join(work, "tmp"))
    tempfile.tempdir = os.path.join(work, "tmp")        # leftovers are counted here
    setup, step, teardown, extra = SCENARIOS[name](client, work)
    for i in range(min(50, counts[0])):             # warm-up: imports, pools, first caches
        step(i)
    rows, done = [], 0
    started = time.perf_counter()
    for target in counts:
        target = min(target, SLOW.get(name, target))
        while done < target:
            step(done + 50)
            done += 1
        rows.append(dict(count=done, **sample(extra)))
        if target >= SLOW.get(name, 10 ** 9):
            break
    elapsed = time.perf_counter() - started
    if teardown:
        teardown()
    import shutil
    tempfile.tempdir = None
    shutil.rmtree(work, ignore_errors=True)
    return {"scenario": name, "seconds": round(elapsed, 1), "samples": rows}


def verdict(result):
    rows = result["samples"]
    if len(rows) < 3:
        return "too few samples"
    a, b, c = rows[-3], rows[-2], rows[-1]
    notes = []
    for key, tolerance in (("py_heap_kb", 256), ("private_mb", 3), ("handles", 2), ("threads", 0),
                           ("gdi", 0), ("user", 0), ("temp_files", 0)):
        rise_late, rise_early = c[key] - b[key], b[key] - a[key]
        if rise_late > tolerance and rise_late >= rise_early * 0.9 and rise_late > 0:
            notes.append(f"{key} still rising ({a[key]} -> {b[key]} -> {c[key]})")
    return "; ".join(notes) or "plateau"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "client"))
    parser.add_argument("--counts", default="100,1000,3000,10000")
    parser.add_argument("--only", default="")
    parser.add_argument("--json", default="")
    args = parser.parse_args()
    sys.path.insert(0, os.path.abspath(args.client))
    counts = [int(c) for c in args.counts.split(",")]
    tracemalloc.start()
    results = []
    for name in (args.only.split(",") if args.only else sorted(SCENARIOS)):
        result = run(name, args.client, counts)
        result["verdict"] = verdict(result)
        results.append(result)
        last = result["samples"][-1]
        print(f"{name}: {result['verdict']} | n={last['count']} private={last['private_mb']}MB "
              f"heap={last['py_heap_kb']}KB threads={last['threads']} handles={last['handles']} "
              f"gdi={last['gdi']} user={last['user']} temp={last['temp_files']} ({result['seconds']}s)", flush=True)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(results, handle, indent=1)
