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


def test_message_search_wiring(monkeypatch):
    from ui.conversation_panel.message_search import MessageSearchMixin as M

    class Field:
        value = ""

        def GetValue(self):
            return self.value

    class Stub:
        _search_results = ["old"]
        _search_field = Field()
        ran = 0
        _message_search_debounce = None
        _cancel_stored_search = lambda self: None
        _message_search_debouncer = M._message_search_debouncer
        _flush_message_search = M._flush_message_search

        def _run_message_search(self):
            self.ran += 1

    s = Stub()
    timers = []
    import ui.conversation_panel.message_search as ms
    monkeypatch.setattr(ms.wx, "CallLater", lambda d, fn: (timers.append(fn), FakeTimer(fn))[1])
    s._search_field.value = "a"
    M._on_search_text_changed(s, None)
    s._search_field.value = "ab"
    M._on_search_text_changed(s, None)
    assert s.ran == 0
    s._flush_message_search()
    assert s.ran == 1
    s._search_field.value = ""
    M._on_search_text_changed(s, None)
    assert s.ran == 2


def test_bind_debounced_search(monkeypatch):
    import ui.debounced_search as ds

    timers = []
    monkeypatch.setattr(ds.wx, "CallLater", lambda d, fn: (timers.append(fn), FakeTimer(fn))[1])

    class Event:
        skipped = 0

        def Skip(self):
            self.skipped += 1

    class Field:
        value = ""
        handlers = {}
        alive = True

        def __bool__(self):
            return self.alive

        def GetValue(self):
            return self.value

        def Bind(self, kind, fn):
            self.handlers[kind] = fn

    field, ran = Field(), []
    deb = ds.bind_debounced_search(field, lambda: ran.append(field.value))
    text, kill = field.handlers[ds.wx.EVT_TEXT], field.handlers[ds.wx.EVT_KILL_FOCUS]

    field.value = "ab"
    text(Event())
    assert ran == [] and deb.pending
    kill(Event())
    assert ran == ["ab"] and not deb.pending

    field.value = "abc"
    text(Event())
    field.value = "  "
    text(Event())
    assert ran == ["ab", "  "] and not deb.pending

    field.value = "x"
    text(Event())
    field.alive = False
    deb.flush()
    assert ran == ["ab", "  "]
