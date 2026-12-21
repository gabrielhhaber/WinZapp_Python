"""_own_sent_ids forgets the oldest id first, deterministically."""
import threading

from core.own_sent_ids import LIMIT, OwnSentIds


def test_the_oldest_goes_first_whatever_the_hash_order():
    ids = OwnSentIds()
    sent = [f"3EB0{n:020X}" for n in range(LIMIT + 50)]
    for mid in sent:
        ids.add(mid)
    assert len(ids) == LIMIT
    assert all(mid not in ids for mid in sent[:50])
    assert all(mid in ids for mid in sent[50:])      # every newer id is kept


def test_the_newest_ids_survive_in_any_run():
    import random
    for seed in range(200):
        rng = random.Random(seed)
        ids = OwnSentIds()
        sent = ["".join(rng.choice("0123456789ABCDEF") for _ in range(20)) for _ in range(600)]
        for mid in sent:
            ids.add(mid)
        assert all(mid in ids for mid in sent[-10:])


def test_a_repeated_id_neither_grows_the_set_nor_looks_newer():
    ids = OwnSentIds(limit=3)
    for mid in ("a", "b", "c", "a"):
        ids.add(mid)
    assert len(ids) == 3
    ids.add("d")                      # "a" is still the oldest and goes
    assert "a" not in ids and all(m in ids for m in "bcd")


def test_discard_and_membership():
    ids = OwnSentIds()
    ids.add("x")
    ids.discard("x")
    ids.discard("never-there")
    assert "x" not in ids and len(ids) == 0


def test_concurrent_adds_under_the_callers_lock_stay_bounded():
    ids, lock = OwnSentIds(limit=100), threading.Lock()

    def add(base):
        for n in range(300):
            with lock:
                ids.add(f"{base}-{n}")

    threads = [threading.Thread(target=add, args=(b,)) for b in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(ids) == 100


def test_the_real_window_uses_it():
    import inspect
    from main import MainWindow
    assert "OwnSentIds()" in inspect.getsource(MainWindow.__init__)


def test_dropped_edit_ids_are_bounded_oldest_first_and_still_found():
    from main_window import message_events as me

    class Stub:
        pass
    stub = Stub()
    remember = me.MessageEventsMixin._remember_dropped_edit_events if hasattr(me, "MessageEventsMixin") else None
    if remember is None:
        import inspect
        cls = next(c for _, c in inspect.getmembers(me, inspect.isclass)
                   if "_remember_dropped_edit_events" in vars(c))
        remember = vars(cls)["_remember_dropped_edit_events"]
    limit = me.DROPPED_EDIT_IDS_LIMIT
    for n in range(limit + 50):
        remember(stub, {f"e{n}"})
    ids = stub._dropped_edit_event_ids
    assert len(ids) == limit
    assert f"e{limit + 49}" in ids and "e0" not in ids          # oldest went first
    remember(stub, {f"e{limit + 49}", ""})                        # a repeat and an empty id
    assert len(ids) == limit
