"""Repeat our own typing/recording state while it goes on.

The official apps do not send "composing"/"recording" once: while the person
keeps typing or recording they repeat it about every 10 seconds (seen in a
phone's traffic: a 30 s voice note produced events at 17.4 s, 27.5 s and
37.9 s, then "paused"). The receiving app lets the indicator lapse after a
few seconds without a repeat, so a state sent once vanished from the other
phone long before a long recording ended.

Recording lasts until the caller says it stopped. Typing only lasts while
keys keep arriving (``touch``): a draft left in the box must not show
"typing" forever, so a tick finding no keystroke for ``TYPING_IDLE_SECONDS``
sends "paused" and the entry ends; the next keystroke starts it again.
"""
import time

INTERVAL_SECONDS = 10
TYPING_IDLE_SECONDS = 5


class ChatStateKeepalive:
    """``send(kind, jid, active, is_group)`` posts one state; ``call_later(ms,
    fn)`` schedules a tick (wx.CallLater). One entry per kind."""

    def __init__(self, send, call_later, clock=time.monotonic):
        self._send = send
        self._call_later = call_later
        self._clock = clock
        self._entries = {}
        self._timer = None
        self._epoch = 0

    def start(self, kind, jid, is_group):
        """The state was just sent as active: keep repeating it."""
        self._entries[kind] = [jid, is_group, self._clock()]
        self._arm()

    def stop(self, kind):
        """The state was sent as stopped (or no longer applies)."""
        self._entries.pop(kind, None)
        if not self._entries:
            self._disarm()

    def stop_all(self):
        self._entries.clear()
        self._disarm()

    def touch(self, kind, jid, is_group):
        """A keystroke: refresh a running typing entry, or restart one that
        went idle (sending the state again)."""
        entry = self._entries.get(kind)
        if entry is not None and entry[0] == jid:
            entry[2] = self._clock()
            return
        self._send(kind, jid, True, is_group)
        self.start(kind, jid, is_group)

    def _arm(self):
        if self._timer is None:
            epoch = self._epoch
            self._timer = self._call_later(
                INTERVAL_SECONDS * 1000, lambda: self._tick(epoch))

    def _disarm(self):
        self._epoch += 1
        timer, self._timer = self._timer, None
        if timer is not None:
            try:
                timer.Stop()
            except Exception:
                pass

    def _tick(self, epoch):
        if epoch != self._epoch:
            return  # a stopped/restarted schedule's queued callback
        self._timer = None
        now = self._clock()
        for kind, (jid, is_group, last) in list(self._entries.items()):
            if kind == "typing" and now - last >= TYPING_IDLE_SECONDS:
                del self._entries[kind]
                self._send(kind, jid, False, is_group)
            else:
                self._send(kind, jid, True, is_group)
        if self._entries:
            self._arm()
