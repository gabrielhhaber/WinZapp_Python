"""How long the screen reader waits on WinZapp's own accessibility code
(issue #992).

A screen reader asks a control for its name, role, state and shortcut through
MSAA, and for the controls that carry a ``wx.Accessible`` subclass the answer
is computed by Python code running on the UI thread. NVDA logs show Tab
landing on those controls taking about twice as long after an hour of use,
with no object, handle or window count growing, so this times each of those
calls.

``install(base)`` wraps the answer methods of every subclass of *base*;
``take_report()`` returns the busiest ones since the last call, as
``Class.Method n=.. avg=..ms max=..ms``, and starts the next interval. Only
counts and durations are kept, never a name or a value.
"""

import threading
import time

_PREFIXES = ("Get", "HitTest", "Navigate", "Select", "DoDefaultAction")
_MARK = "_winzapp_timed"
_lock = threading.Lock()
_stats = {}


def _record(key, seconds):
    with _lock:
        entry = _stats.get(key)
        if entry is None:
            _stats[key] = [1, seconds, seconds]
        else:
            entry[0] += 1
            entry[1] += seconds
            entry[2] = max(entry[2], seconds)


def _wrap(cls, name, function):
    key = f"{cls.__name__}.{name}"

    def timed(*args, **kwargs):
        started = time.perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            _record(key, time.perf_counter() - started)

    timed.__name__ = name
    timed.__wrapped__ = function
    setattr(timed, _MARK, True)
    return timed


def _subclasses(base):
    seen, stack = set(), list(base.__subclasses__())
    while stack:
        cls = stack.pop()
        if cls in seen:
            continue
        seen.add(cls)
        stack.extend(cls.__subclasses__())
    return seen


def install(base):
    """Time the answer methods of every subclass of *base* defined so far.

    Safe to call again: classes defined later are picked up, wrapped ones are
    left alone. Returns how many methods were newly wrapped.
    """
    wrapped = 0
    for cls in _subclasses(base):
        for name, function in list(vars(cls).items()):
            if (name.startswith(_PREFIXES) and callable(function)
                    and not isinstance(function, type)
                    and not getattr(function, _MARK, False)):
                try:
                    setattr(cls, name, _wrap(cls, name, function))
                    wrapped += 1
                except (AttributeError, TypeError):
                    pass
    return wrapped


def take_report(limit=6):
    """The *limit* methods that took the most total time since the last call."""
    global _stats
    with _lock:
        taken, _stats = _stats, {}
    ranked = sorted(taken.items(), key=lambda item: -item[1][1])[:limit]
    return [f"{key} n={count} avg={total / count * 1000:.2f}ms max={peak * 1000:.1f}ms"
            for key, (count, total, peak) in ranked]
