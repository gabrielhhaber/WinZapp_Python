from core.debounce import Debouncer


class FakeTimer:
    def __init__(self, fn):
        self.fn, self.stopped = fn, False

    def Stop(self):
        self.stopped = True


def make():
    calls, timers = [], []

    def factory(delay, fn):
        t = FakeTimer(fn)
        timers.append(t)
        return t

    return Debouncer(100, lambda *a: calls.append(a), factory), calls, timers


def test_only_latest_call_runs():
    d, calls, timers = make()
    d.call("a")
    d.call("ab")
    assert timers[0].stopped and not timers[1].stopped
    timers[1].fn()
    assert calls == [("ab",)] and not d.pending


def test_flush_runs_pending_once():
    d, calls, timers = make()
    d.call("x")
    assert d.flush() is True
    assert d.flush() is False
    assert calls == [("x",)] and timers[0].stopped


def test_cancel_drops_pending():
    d, calls, timers = make()
    d.call("x")
    d.cancel()
    assert not d.pending and timers[0].stopped and calls == []
