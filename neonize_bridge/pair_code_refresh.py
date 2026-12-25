"""The phone asks for a new pairing code (neonize 0.15.0's PairCodeRefreshEv,
event 77: whatsmeow's `events.PairCodeRefresh`, sent when the primary device
asks the companion to refresh the code it is linking with).

The client already shows a `phoneCode` that arrives while the pairing dialog
is open (the field is replaced, with the sound and the announcement the
WPPConnect engine gives a rotated code), so the bridge only has to mint the
code again and emit it the same way. A code is only minted because the phone
asked, never on a timer: an unattended stream spends the number's quota
(docs/traps/pairing-flow.md). The count per pairing is bounded like wa-js's
own refreshes (5).
"""
import logging
import threading

log = logging.getLogger("bridge")

MAX_REFRESHES = 5


class Budget:
    """How many codes the phone may still ask for during one pairing."""

    def __init__(self, limit=MAX_REFRESHES):
        self.limit = limit
        self.used = 0
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            if self.used >= self.limit:
                return False
            self.used += 1
            return True


def register_events(cli, on_refresh):
    """Calls `on_refresh()` (without blocking neonize's thread) when the phone
    asks for a new code. An older neonize without the event does nothing."""
    import neonize.events as nev

    event_class = getattr(nev, "PairCodeRefreshEv", None)
    if event_class is None:
        return

    def handler(_client, _event):
        threading.Thread(target=_run, args=(on_refresh,), daemon=True,
                         name="pair-code-refresh").start()

    cli.event(event_class)(handler)


def _run(on_refresh):
    try:
        on_refresh()
    except Exception:
        log.exception("pair code refresh")
