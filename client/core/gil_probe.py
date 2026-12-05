"""Is the Python GIL held back from the UI thread? (issue #992)

NVDA logs show Tab landing on a conversation-panel control taking ~25 ms when
WinZapp has just started and ~70 ms an hour later. The time is spent after the
focus event reaches NVDA, while NVDA asks the control for its name, role,
state and shortcut: each question is a COM call served on the UI thread that
runs a Python override, and a call that has to wait for the GIL waits up to
the interpreter's switch interval (5 ms by default). A dozen such questions
per focus would add up to the whole delay, and the time spent waiting is
invisible to every timer inside the Python function.

``start_probe`` runs a thread that sleeps a few milliseconds over and over and
measures how late it wakes; a late wake is a GIL wait (or timer slack, so
read the maximum, not the median). ``summary_line``
reports the spread once per census interval. ``apply_switch_interval`` lowers
the switch interval so a GIL waiter is served sooner; the log says which value
is in force.
"""

import sys
import threading
import time

PROBE_SLEEP_SECONDS = 0.005
#: A wake later than this counts as a wait for the GIL, not scheduling noise.
LATE_SECONDS = 0.004
#: The interpreter default is 5 ms; this is the value the diagnostic tries.
TRIAL_SWITCH_INTERVAL = 0.0005

_lock = threading.Lock()
_samples = []
_started = False


def apply_switch_interval(seconds=TRIAL_SWITCH_INTERVAL):
    """Set the GIL switch interval; returns (previous, current) in seconds."""
    previous = sys.getswitchinterval()
    try:
        sys.setswitchinterval(seconds)
    except (ValueError, TypeError):
        pass
    return previous, sys.getswitchinterval()


def take_summary():
    """Sorts every sample of the interval, so call it off the UI thread.

    ``(wakes, median ms, p95 ms, max ms, late)`` since the last call, or None."""
    global _samples
    with _lock:
        samples, _samples = _samples, []
    if not samples:
        return None
    samples.sort()
    late = sum(1 for value in samples if value >= LATE_SECONDS)
    return (len(samples), samples[len(samples) // 2] * 1000.0,
            samples[min(len(samples) - 1, int(len(samples) * 0.95))] * 1000.0,
            samples[-1] * 1000.0, late)


def summary_line(summary, switch_interval):
    """The census line for ``take_summary()``'s result."""
    prefix = f"[ui-census] gil probe (switch interval {switch_interval * 1000:.1f}ms): "
    if summary is None:
        return prefix + "none"
    wakes, median, p95, worst, late = summary
    return (f"{prefix}wakes={wakes} median_late={median:.2f}ms "
            f"p95_late={p95:.2f}ms max_late={worst:.1f}ms late_over_4ms={late}")


def start_probe(is_shutting_down, sleep=time.sleep, clock=time.perf_counter):
    """Daemon thread: sleep, note how late the wake was, repeat. Once per process."""
    global _started
    if _started:
        return
    _started = True

    def _loop():
        while not is_shutting_down():
            started = clock()
            sleep(PROBE_SLEEP_SECONDS)
            late = clock() - started - PROBE_SLEEP_SECONDS
            with _lock:
                _samples.append(max(late, 0.0))

    threading.Thread(target=_loop, daemon=True, name="gil-probe").start()
