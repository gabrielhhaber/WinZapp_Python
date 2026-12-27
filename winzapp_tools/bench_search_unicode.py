"""Time search normalization (reference vs current) on synthetic texts.

    python -X utf8 winzapp_tools/bench_search_unicode.py [out.json]

Synthetic texts only. For each corpus and size it times the reference
(character scan, the behaviour before the lookup table) and
core.utils.normalize_for_search, then the whole find_in_message scan on
messages built from the same texts. Prints median / p95 / p99 of repeated runs.
"""
import json
import random
import statistics
import sys
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
from core.history_search import find_in_message, query_words  # noqa: E402
from core.utils import normalize_for_search, search_normalization_mode  # noqa: E402


def reference(text, mode):
    text = (text or "").lower()
    mode = search_normalization_mode(mode)
    if mode == "off":
        return text
    form = "NFD" if mode == "nfd" else "NFKD"
    return "".join(ch for ch in unicodedata.normalize(form, text)
                   if not unicodedata.combining(ch))


ASCII = "hello world meeting tomorrow at noon please confirm the invoice".split()
BS = "čevapi ćevapi šećer Đorđe Hadžirović željezničar Sarajevo sutra idemo na kafu".split()
CY = "Привет как дела сегодня встреча завтра".split()
EM = "😀 👨‍👩‍👧 ❤️ 🇧🇦 ok hvala 👍🏽".split()
OTHER = "São Paulo Straße łódka İstanbul año über".split()


def build(rng, words, count, per, fill=None, p=1.0):
    fill = fill or ASCII
    return [" ".join(rng.choice(words) if rng.random() < p else rng.choice(fill)
                     for _ in range(per)) for _ in range(count)]


def corpora(rng, n):
    return {
        "ascii": build(rng, ASCII, n, 12),
        "bosnian": build(rng, BS, n, 12),
        "rare_diacritic": build(rng, BS, n, 12, p=0.06),
        "cyrillic": build(rng, CY, n, 12),
        "mixed_scripts": build(rng, BS + CY + ASCII + OTHER, n, 12),
        "emoji": build(rng, EM + ASCII, n, 12, p=0.5),
        "long_bosnian": build(rng, BS, max(1, n // 100), 1500),
    }


def percentile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def timed(func, repeats):
    runs = []
    for _ in range(repeats):
        start = time.perf_counter()
        func()
        runs.append((time.perf_counter() - start) * 1000)
    return {"median_ms": round(statistics.median(runs), 3),
            "p95_ms": round(percentile(runs, 0.95), 3),
            "p99_ms": round(percentile(runs, 0.99), 3)}


def main():
    rng = random.Random(7)
    out = {}
    for n in (100, 1000, 10000, 100000):
        repeats = 15 if n <= 1000 else (7 if n <= 10000 else 3)
        for name, texts in corpora(rng, n).items():
            for mode in ("nfd", "nfkd"):
                ref = timed(lambda: [reference(t, mode) for t in texts], repeats)
                cur = timed(lambda: [normalize_for_search(t, mode) for t in texts], repeats)
                out[f"normalize/{name}/{mode}/{n}"] = {
                    "texts": len(texts), "reference": ref, "current": cur,
                    "speedup": round(ref["median_ms"] / max(cur["median_ms"], 1e-9), 2)}
            if n <= 10000:
                msgs = [{"key": {"id": str(i)}, "messageType": "conversation",
                         "message": {"conversation": t}} for i, t in enumerate(texts)]
                words = query_words("zzzznotfound", "nfd")
                scan = timed(lambda: [find_in_message(m, words, "nfd") for m in msgs], repeats)
                out[f"scan/{name}/nfd/{n}"] = {"messages": len(msgs), "current": scan}
    for key, value in out.items():
        if key.startswith("normalize/") and key.endswith(("/1000", "/100000")):
            print(f"{key:44} x{value['speedup']:5.2f}  ref {value['reference']['median_ms']:9.2f} ms"
                  f"  now {value['current']['median_ms']:9.2f} ms")
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
