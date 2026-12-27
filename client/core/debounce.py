"""A debouncer for work started by typing.

Every keystroke in a search field used to run the whole search on the UI
thread, so a screen reader that was reading the field waited for it. A
``Debouncer`` restarts a short timer on each call and runs the callback once,
with the latest arguments, when the typing pauses. A call made while an older
one is pending cancels it, so an obsolete query can never replace a newer one.

The timer is injected (``wx.CallLater`` in the app, a fake in tests), so this
module imports no wx.
"""

SEARCH_DEBOUNCE_MS = 150


class Debouncer:
    def __init__(self, delay_ms, callback, timer_factory):
        """``timer_factory(delay_ms, fn)`` starts a timer and returns an object
        with ``Stop()``."""
        self._delay_ms = delay_ms
        self._callback = callback
        self._timer_factory = timer_factory
        self._timer = None
        self._args = None

    @property
    def pending(self):
        return self._args is not None

    def call(self, *args):
        """Schedule the callback with *args*, replacing any pending call."""
        self._stop_timer()
        self._args = args
        self._timer = self._timer_factory(self._delay_ms, self._fire)

    def flush(self):
        """Run a pending call now (before the user acts on its result)."""
        if self._args is None:
            return False
        self._stop_timer()
        self._fire()
        return True

    def cancel(self):
        self._stop_timer()
        self._args = None

    def _stop_timer(self):
        timer, self._timer = self._timer, None
        if timer is not None:
            try:
                timer.Stop()
            except Exception:
                pass

    def _fire(self):
        args, self._args, self._timer = self._args, None, None
        if args is not None:
            self._callback(*args)
