"""Cost of one search over the usual lists, and what typing does to it.

    python -X utf8 winzapp_tools/bench_search_typing.py [client-dir]

Synthetic names and texts (Latin, accented, Cyrillic). No window: it imports
the pure functions the search boxes call. Reports, per search: the settings
search's folding of its index, the chat-list filter, the starred list, and a
typing simulation through the real `Debouncer` with a fake clock (how many
searches 30 keystrokes, a deletion and a rapid restart cause).
"""
import os
import random
import statistics
import sys
import time

CLIENT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else
                         os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "client"))
sys.path.insert(0, CLIENT)
from core.debounce import Debouncer
from core.utils import normalize_for_search

random.seed(7)
WORDS = ["čevapi", "Šećer", "Đorđe", "Hadžirović", "São", "Paulo", "Straße", "Привет", "мир", "audio",
         "áudio", "settings", "Maria", "Ana", "João", "work", "family", "group", "grupo", "vídeo"]


def phrase(n=3):
    return " ".join(random.choice(WORDS) for _ in range(n))


def median_ms(fn, runs=15):
    values = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        values.append((time.perf_counter() - t0) * 1e3)
    return statistics.median(values)


def fold_current(text):                      # ui/dialogs/settings_pages._fold
    import unicodedata
    text = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


for size in (500, 3000):
    labels = [phrase(4) for _ in range(size)]
    query = "audio sao".split()

    def settings_index():
        return [fold_current(t) for t in labels]
    folded = settings_index()
    print(f"settings search, {size} entries: fold the index {median_ms(settings_index):.2f} ms, "
          f"match {median_ms(lambda: [e for e in folded if all(w in e for w in query)]):.3f} ms")

for size in (1000, 5000, 20000):
    names = [phrase(2) for _ in range(size)]
    for mode in ("off", "nfd", "nfkd"):
        cost = median_ms(lambda: [n for n in names if "sao" in normalize_for_search(n, mode)])
        print(f"chat-list filter, {size} names, mode {mode}: {cost:.2f} ms per query")

from types import SimpleNamespace
from core.starred_list import matching
entries = [SimpleNamespace(text=phrase(12), jid="j", message_id=str(i)) for i in range(5000)]
print(f"starred list filter (core.starred_list.matching), 5000 entries, 2 words: "
      f"{median_ms(lambda: matching(entries, 'audio sao')):.2f} ms")


class Clock:
    """Fake timers: the debouncer's callback fires when time passes."""
    def __init__(self):
        self.now, self.timers = 0, []

    def factory(self, delay, fn):
        timer = {"at": self.now + delay, "fn": fn, "live": True}
        self.timers.append(timer)
        return type("T", (), {"Stop": lambda s, t=timer: t.__setitem__("live", False)})()

    def advance(self, ms):
        self.now += ms
        for timer in sorted(self.timers, key=lambda t: t["at"]):
            if timer["live"] and timer["at"] <= self.now:
                timer["live"] = False
                timer["fn"]()


clock, runs, queries = Clock(), [], []
typed = ""
deb = Debouncer(150, lambda: runs.append(typed), clock.factory)
for ch in "configuracoes de audio ":
    typed += ch
    deb.call()
    clock.advance(80)                      # keystrokes 80 ms apart, under the 150 ms pause
print(f"{len('configuracoes de audio ')} keystrokes 80 ms apart -> {len(runs)} search runs while typing")
clock.advance(200)
print(f"after the pause -> {len(runs)} run(s), last query {runs[-1]!r}")
n = len(runs)
typed = typed[:-1]; deb.call(); clock.advance(100); deb.cancel(); clock.advance(500)
print(f"typed, then cleared before the pause -> {len(runs) - n} stale runs")
typed = "a"; deb.call(); typed = "au"; deb.call(); clock.advance(149); typed = "aud"; deb.call(); clock.advance(151)
print(f"restarted just before the pause -> runs {runs[n:]}")
