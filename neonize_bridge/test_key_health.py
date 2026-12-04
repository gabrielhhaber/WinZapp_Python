import logging
from types import SimpleNamespace as N

import key_health


def test_error_kind_recognises_the_reported_lines():
    k = key_health.error_kind
    assert k("Failed to decrypt: mismatching MAC") == key_health.MAC
    assert k("error decrypting: no valid sessions") == key_health.SESSION
    assert k("Failed to decrypt prekey message: error") == key_health.PREKEY
    assert k("didn't find app state key ABC") == key_health.APP_STATE
    assert k("Connected to WhatsApp") is None
    assert k("sending prekey bundle") is None      # no failure word


def test_burst_warns_once_then_cools_down():
    now = [0.0]
    m = key_health.Monitor(clock=lambda: now[0], threshold=3, window=10, cooldown=100)
    assert m.note("mac") is None and m.note("mac") is None
    assert m.note("session") == {"mac": 2, "session": 1}
    for _ in range(5):
        assert m.note("mac") is None            # cooling down
    now[0] = 200
    assert m.note("mac") is None and m.note("mac") is None
    assert m.note("mac") == {"mac": 3}


def test_slow_failures_never_make_a_burst():
    now = [0.0]
    m = key_health.Monitor(clock=lambda: now[0], threshold=3, window=10, cooldown=0)
    for _ in range(10):
        now[0] += 6
        assert m.note("mac") is None


def test_handler_emits_to_connected_sessions_only():
    sent = []
    a = N(name="a", emit=lambda *x: sent.append(x))
    h = key_health.Handler(lambda c: [a.emit("key-store-health", key_health.notice(a.name, c))],
                           key_health.Monitor(threshold=2))
    for text in ("mismatching MAC error", "other", "no valid sessions error"):
        h.emit(logging.LogRecord("whatsmeow.Client", logging.ERROR, "", 0, text, (), None))
    assert sent == [("key-store-health", {"session": "a", "counts": {"mac": 1, "session": 1}})]
