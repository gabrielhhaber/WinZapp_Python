"""Time find_people (the contact/chat search) per keystroke on synthetic data.

    python -X utf8 winzapp_tools/bench_people_search.py [out.json]

Synthetic names only. Compares the previous normalization with the current one
for typing "hadzirovic" one letter at a time (every call is one GUI-thread
filter pass), over 1,000 / 5,000 / 20,000 contacts, in ASCII and in Bosnian
text. Prints median / p95 per keystroke in ms.
"""
import json
import random
import statistics
import sys
import time
import unicodedata
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
from core import people_search  # noqa: E402
from core.utils import normalize_for_search, search_normalization_mode  # noqa: E402


def reference(text, mode):
    text = (text or "").lower()
    mode = search_normalization_mode(mode)
    if mode == "off":
        return text
    form = "NFD" if mode == "nfd" else "NFKD"
    return "".join(c for c in unicodedata.normalize(form, text) if not unicodedata.combining(c))


FIRST_BS = "Hadžirović Đorđe Željko Šećer Ćamil Čedomir Mirsad Emina Amra Dženan".split()
LAST_BS = "Hadžić Šabić Ćatić Mujić Đulić Žunić Delić Kovač".split()
FIRST_AS = "Hadzirovic Djordje Zeljko Secer Camil Cedomir Mirsad Emina Amra Dzenan".split()
LAST_AS = "Hadzic Sabic Catic Mujic Djulic Zunic Delic Kovac".split()


def world(rng, count, ascii_only):
    first, last = (FIRST_AS, LAST_AS) if ascii_only else (FIRST_BS, LAST_BS)
    contacts = {}
    for i in range(count):
        jid = f"55119{i:08d}@s.whatsapp.net"
        contacts[jid] = {"name": f"{rng.choice(first)} {rng.choice(last)} {i}", "isMyContact": True}
    mw = SimpleNamespace(chats={}, contacts=contacts,
                         _is_bad_contact_name=lambda n: False,
                         chat_display_name=lambda c: c.get("name", ""),
                         _normalize_jid=lambda j: j, _lid_to_phone={}, _phone_to_lid={})
    return mw


def keystrokes(mw, impl):
    people_search.normalize_for_search = impl
    runs = []
    for end in range(1, len("hadzirovic") + 1):
        start = time.perf_counter()
        people_search.find_people(mw, "hadzirovic"[:end], "nfd")
        runs.append((time.perf_counter() - start) * 1000)
    return runs


def main():
    rng = random.Random(3)
    out = {}
    for ascii_only in (True, False):
        for count in (1000, 5000, 20000):
            mw = world(rng, count, ascii_only)
            row = {}
            for label, impl in (("reference", reference), ("current", normalize_for_search)):
                per_key = []
                for _ in range(3):
                    per_key.extend(keystrokes(mw, impl))
                per_key.sort()
                row[label] = {"median_ms": round(statistics.median(per_key), 2),
                              "p95_ms": round(per_key[int(0.95 * len(per_key)) - 1], 2)}
            name = f"{'ascii' if ascii_only else 'bosnian'}/{count}"
            out[name] = row
            print(f"{name:14} reference {row['reference']['median_ms']:8.2f} ms (p95 {row['reference']['p95_ms']:8.2f})"
                  f"   current {row['current']['median_ms']:8.2f} ms (p95 {row['current']['p95_ms']:8.2f})")
    people_search.normalize_for_search = normalize_for_search
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
