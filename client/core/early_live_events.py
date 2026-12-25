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

Everything but `release_soon()` and `forget()` runs on the GUI thread.
"""
import logging
from collections import deque

import wx

#: Oldest go first past this; what an offline period leaves is about this much.
LIMIT = 2000
#: Events handled per turn of the event loop.
BATCH = 20


class _Held:
    def __init__(self):
        self.events = deque(maxlen=LIMIT)
        self.replaying = False      # the event in hand is one of ours
        self.scheduled = False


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
    held.events.append(replay)
    if ready:
        _schedule(window, held)
    return False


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
        wx.CallAfter(_replay_some, window, held)


def _replay_some(window, held) -> None:
    held.scheduled = False
    if getattr(window, "_shutting_down", False) or not window._live_events_ready():
        return
    held.replaying = True
    try:
        for _ in range(min(BATCH, len(held.events))):
            try:
                held.events.popleft()()
            except IndexError:      # forget() emptied it from another thread
                break
            except Exception as exc:
                logging.warning("[early-events] a kept event failed: %s", type(exc).__name__)
    finally:
        held.replaying = False
    if held.events:
        _schedule(window, held)
