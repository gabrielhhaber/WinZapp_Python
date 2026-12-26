"""Live events that arrive before the first sync of the session has started.

`_live_events_ready()` keeps them away from `self.chats`: the window may not
exist yet, and the list must not move before the sync that fills it. They used
to be thrown away, on the grounds that the sync fetches everything. It fetches
the messages of the chats that have news, not what an event *changes*: a delete,
an edit or a reaction on an older message, a renamed group, a member who left.
On WPPConnect the first sync can start up to 5 seconds after WhatsApp connects,
right when it hands over what happened while WinZapp was closed.

So they wait, in order, and run once the gate opens, a few at a time with the
event loop between them. A newer event queues behind them. Bulk history
(`on_historical_message`) is not held: a fresh pairing would fill the queue with
exactly what the sync brings.

A change that needs no open gate (a message deleted for me, a chat deleted or
cleared, a star, a pin) still runs at once, so that it is on disk even if
WinZapp closes now. But it may be about a message that is waiting here, which
would then come back after its own deletion: `repeat_after_waiting()` runs the
change a second time, in its place in the queue.

The queue is in memory: what is still waiting when WinZapp closes is lost, as
all of it was before.

Everything but `release_soon()` and `forget()` runs on the GUI thread.
"""
import logging
import time
from collections import deque

import wx

#: Oldest go first past this. Above the bridge's own limit (4,000,
#: neonize_bridge/pending_events.py), which arrives here in one go.
LIMIT = 5000
#: Events handled per turn of the event loop, and how long a turn may take.
BATCH = 20
BATCH_SECONDS = 0.04
#: wx runs an event queued while queued events run in the same go, so
#: wx.CallAfter would hold the window until the queue is empty; a timer lets
#: keys and the screen reader in (docs/development/performance-reference.md).
PAUSE_MS = 1


class _Held:
    def __init__(self):
        self.events = deque(maxlen=LIMIT)
        self.replaying = False      # the event in hand is one of ours
        self.scheduled = False
        self.dropped = 0

    def keep(self, replay):
        if len(self.events) == self.events.maxlen:
            self.dropped += 1
        self.events.append(replay)


def _held_by(window):
    held = getattr(window, "_early_live_events", None)
    return held if isinstance(held, _Held) else None


def admit(window, replay) -> bool:
    """Whether a live event may be handled now. If not, `replay` (a callable
    with no arguments that hands the same event in again) is kept for later."""
    held = _held_by(window)
    ready = window._live_events_ready()
    if ready and (held is None or held.replaying or not held.events):
        return True
    if held is None:
        held = window._early_live_events = _Held()
    held.keep(replay)
    if ready:
        _schedule(window, held)
    return False


def repeat_after_waiting(window, change) -> None:
    """Called by a change that runs at once: if events are waiting, `change` (a
    callable with no arguments; running it twice must be harmless) runs again
    after them, because one of them may bring what it is about."""
    held = _held_by(window)
    if held is None or held.replaying or not held.events:
        return
    held.keep(change)
    if window._live_events_ready():
        _schedule(window, held)


def release_soon(window) -> None:
    """The gate has just opened (called by the sync thread). Looks at the queue
    on the GUI thread: an event being kept at this very moment is seen too."""
    wx.CallAfter(_replay_waiting, window)


def forget(window) -> None:
    """The local data was wiped: the events are about chats that are gone."""
    held = _held_by(window)
    if held is not None:
        held.events.clear()


def _replay_waiting(window) -> None:
    held = _held_by(window)
    if held is not None and held.events:
        _schedule(window, held)


def _schedule(window, held) -> None:
    if not held.scheduled:
        held.scheduled = True
        wx.CallLater(PAUSE_MS, _replay_some, window, held)


def _replay_some(window, held) -> None:
    held.scheduled = False
    if getattr(window, "_shutting_down", False) or not window._live_events_ready():
        return
    if held.dropped:
        logging.warning("[early-events] %d kept event(s) dropped: the queue was full", held.dropped)
        held.dropped = 0
    held.replaying = True
    until = time.monotonic() + BATCH_SECONDS
    try:
        for _ in range(min(BATCH, len(held.events))):
            try:
                held.events.popleft()()
            except IndexError:      # forget() emptied it from another thread
                break
            except Exception as exc:
                logging.warning("[early-events] a kept event failed: %s", type(exc).__name__)
            if time.monotonic() >= until:
                break
    finally:
        held.replaying = False
    if held.events:
        _schedule(window, held)
