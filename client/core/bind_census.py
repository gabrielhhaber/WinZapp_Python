"""Which line of code keeps binding event handlers (issue #992).

wxWidgets scans a window's whole dynamic handler list for every event that
reaches it, and a ``Bind`` that runs again and again without a matching
``Unbind`` makes that list grow for the life of the process. The window count
in ``[ui-census]`` cannot show it, since the handlers are not windows.

``install()`` wraps ``wx.EvtHandler.Bind`` to count the calls per call site
(file and line, plus the event name). ``top_sites()`` lists the busiest ones
for the census line: a site that has run thousands of times since startup is
the one to fix. Only counts are kept, never an argument.
"""

import os
import sys
import threading

_lock = threading.Lock()
_counts = {}
_installed = False


def record(filename, lineno, event_name):
    key = (os.path.basename(filename), lineno, event_name)
    with _lock:
        _counts[key] = _counts.get(key, 0) + 1


def top_sites(limit=8):
    """The *limit* busiest call sites, as ``file:line event=count`` strings."""
    with _lock:
        ranked = sorted(_counts.items(), key=lambda item: -item[1])[:limit]
    return [f"{name}:{line} {event}={count}" for (name, line, event), count in ranked]


def _event_name(event):
    return getattr(event, "evtName", None) or type(event).__name__


def install(wx_module):
    """Count every later ``Bind`` made through ``wx.EvtHandler``. Idempotent."""
    global _installed
    if _installed:
        return
    original = wx_module.EvtHandler.Bind

    def counting_bind(self, event, handler, *args, **kwargs):
        try:
            frame = sys._getframe(1)
            record(frame.f_code.co_filename, frame.f_lineno, _event_name(event))
        except Exception:
            pass
        return original(self, event, handler, *args, **kwargs)

    wx_module.EvtHandler.Bind = counting_bind
    _installed = True
