"""The calls whose alert the user silenced here and that go on ringing elsewhere.

An offer can come again for the same call: the bridge and the page repeat it, and one
that waited during another call is offered once more when WhatsApp Web's engine gets it.
It must not ring again. It does after its end was told: a group can call twice under the
same id. On the GUI thread.
"""
import time

KEPT = 20
RING_SECONDS = 120          # no call rings longer


def silence(window, identity: str) -> None:
    calls = window._silenced_calls
    calls.pop(identity, None)
    calls[identity] = time.monotonic()
    while len(calls) > KEPT:
        calls.pop(next(iter(calls)))


def is_silenced(window, identity: str) -> bool:
    since = getattr(window, "_silenced_calls", {}).get(identity)
    return since is not None and time.monotonic() - since < RING_SECONDS


def forget(window, identity: str) -> None:
    """Its end was told."""
    getattr(window, "_silenced_calls", {}).pop(identity, None)
