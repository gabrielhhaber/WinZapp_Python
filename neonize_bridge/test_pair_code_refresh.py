"""The phone asks for a new pairing code (pair_code_refresh.py, Session._refresh_code)."""
import threading
from types import SimpleNamespace as N

import pair_code_refresh as pcr
import server


def _session(status="QRCODE", current=True, number="5511999990000"):
    emitted = []
    s = N(_pair_number=number, _code_epoch=1, status=status, name="s",
          _code_lock=threading.Lock(),
          lifecycle=N(current=lambda generation: current),
          emit=lambda event, payload: emitted.append((event, payload)),
          _watch_code=lambda generation, epoch=None: emitted.append(("watch", epoch)))
    return s, emitted


def _client(code="ABCD-1234", error=None):
    calls = []

    def pair(number, *_):
        calls.append(number)
        if error:
            raise error
        return code
    return N(PairPhone=pair), calls


def test_the_budget_allows_five_requests():
    budget = pcr.Budget()
    assert [budget.take() for _ in range(7)] == [True] * 5 + [False] * 2


def test_a_request_from_the_phone_mints_and_emits_a_new_code():
    s, emitted = _session()
    cli, calls = _client()
    server.Session._refresh_code(s, cli, 1, pcr.Budget())
    assert calls == ["5511999990000"]
    assert emitted == [("phoneCode", {"session": "s", "data": "ABCD-1234"}), ("watch", 2)]
    assert s._code_epoch == 2


def test_no_code_is_minted_outside_a_waiting_pairing():
    for kwargs in ({"status": "CONNECTED"}, {"current": False}, {"number": ""}):
        s, emitted = _session(**kwargs)
        cli, calls = _client()
        server.Session._refresh_code(s, cli, 1, pcr.Budget())
        assert calls == [] and emitted == []


def test_requests_beyond_the_budget_are_ignored():
    s, emitted = _session()
    cli, calls = _client()
    budget = pcr.Budget(limit=1)
    server.Session._refresh_code(s, cli, 1, budget)
    server.Session._refresh_code(s, cli, 1, budget)
    assert len(calls) == 1


def test_a_refused_code_is_reported_as_a_code_error():
    s, emitted = _session()
    cli, _ = _client(error=RuntimeError("rate-overlimit"))
    server.Session._refresh_code(s, cli, 1, pcr.Budget())
    assert [e for e, _ in emitted] == ["phoneCodeError"]
    assert emitted[0][1]["rateLimited"] is True
    assert s._code_epoch == 2       # the old code's watch ends: no second "expired"


def test_the_event_runs_the_refresh_off_neonizes_thread(monkeypatch):
    import neonize.events as nev
    if not hasattr(nev, "PairCodeRefreshEv"):
        monkeypatch.setattr(nev, "PairCodeRefreshEv", type("PairCodeRefreshEv", (), {}), raising=False)
    registered = {}
    cli = N(event=lambda cls: lambda fn: registered.setdefault("fn", fn))
    done, thread = threading.Event(), []
    pcr.register_events(cli, lambda: (thread.append(threading.current_thread()), done.set()))
    registered["fn"](None, None)
    assert done.wait(30) and thread[0] is not threading.current_thread()


def test_a_request_while_a_code_is_being_minted_is_dropped():
    s, emitted = _session()
    cli, calls = _client()
    s._code_lock.acquire()
    server.Session._refresh_code(s, cli, 1, pcr.Budget())
    assert calls == [] and emitted == []


def test_an_older_codes_watch_ends_when_a_newer_code_replaces_it():
    s = N(_code_epoch=2, status="QRCODE", name="s", lifecycle=N(current=lambda g: True),
          emitted=[])
    s.emit = lambda event, payload: s.emitted.append(event)
    server.Session._watch_code(s, 1, lifetime=0.05, step=0, epoch=1)
    assert s.emitted == []
    server.Session._watch_code(s, 1, lifetime=0.05, step=0, epoch=2)
    assert s.emitted == ["phoneCodeError"]
