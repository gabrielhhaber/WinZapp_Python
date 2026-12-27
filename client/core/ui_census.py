"""A periodic count of what the process holds, for slowdowns that grow with
the hours (issue #992).

One ``[ui-census]`` INFO line every ten minutes: top-level windows, every
window below them, the process's GDI and USER handles and its Python threads.
A number that climbs across the session points at what leaks. Counts only,
never a name, JID or text.

``count_windows`` needs the wx thread; ``census_line`` is pure.
"""

import logging
import sys
import threading

from core import (accessible_timing, bind_census, engine_census, process_census,
                  ui_latency)

CENSUS_INTERVAL_SECONDS = 600.0


def gui_handles():
    """(GDI, USER) handle counts of this process, or (None, None) off Windows."""
    if sys.platform != "win32":
        return None, None
    try:
        import ctypes
        from ctypes import wintypes
        # Private library objects: the shared ctypes.windll ones are used by
        # other code with their default (int) argument and return types.
        kernel32 = ctypes.WinDLL("kernel32")
        user32 = ctypes.WinDLL("user32")
        # Without these the 64-bit pseudo handle is truncated and the call
        # answers 0.
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        user32.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        user32.GetGuiResources.restype = wintypes.DWORD
        process = kernel32.GetCurrentProcess()
        return (int(user32.GetGuiResources(process, 0)),
                int(user32.GetGuiResources(process, 1)))
    except Exception:
        return None, None


def count_windows(top_levels):
    """(top-level windows, all windows below and including them)."""
    total = 0
    stack = list(top_levels)
    seen = set()
    while stack:
        window = stack.pop()
        if id(window) in seen:
            continue
        seen.add(id(window))
        total += 1
        try:
            stack.extend(window.GetChildren())
        except Exception:
            pass
    return len(top_levels), total


def census_line(top_levels, windows, gdi, user, threads):
    def shown(value):
        return "n/a" if value is None else str(value)
    return (f"[ui-census] top_levels={top_levels} windows={windows} "
            f"gdi={shown(gdi)} user={shown(user)} py_threads={threads}")


def start_census(is_shutting_down, call_after, get_top_levels,
                 interval=CENSUS_INTERVAL_SECONDS, accessible_base=None,
                 engine_root=None):
    """Daemon thread: every *interval* seconds, ask the wx thread to count.

    With *engine_root* (WinZapp's own folder), also write the memory and CPU
    of the engine's processes (core/engine_census.py), from this thread.
    """
    stop = threading.Event()
    baseline = []
    if accessible_base is not None:
        accessible_timing.install(accessible_base)

    def _count(total, types, handles=None):
        try:
            top_levels, windows = count_windows(list(get_top_levels()))
            gdi, user = gui_handles()
            logging.info(census_line(top_levels, windows, gdi, user,
                                     threading.active_count()))
            logging.info(process_census.growth_line(
                *process_census.read_process_numbers(), total, types,
                baseline[0] if baseline else None))
            logging.info(process_census.handle_types_line(handles))
            logging.info(ui_latency.ping_stats_line(ui_latency.ping_stats.take_summary()))
            if not baseline:
                baseline.append((total, types))
            if accessible_base is not None:
                accessible_timing.install(accessible_base)
                slowest = accessible_timing.take_report()
                if slowest:
                    logging.info("[ui-census] accessible answers in the last interval: %s",
                                 "; ".join(slowest))
            sites = bind_census.top_sites()
            if sites:
                logging.info("[ui-census] busiest Bind call sites since the window was built: %s",
                             "; ".join(sites))
        except Exception:
            logging.debug("[ui-census] count failed", exc_info=True)

    def _loop():
        while not stop.wait(interval):
            if is_shutting_down():
                return
            try:
                # Off the wx thread: listing every live object can take a
                # few hundred ms, which a screen-reader user would feel.
                total, types = process_census.snapshot()
                handles = process_census.handle_types()
                call_after(_count, total, types, handles)
                if engine_root:
                    logging.info(engine_census.engine_line(
                        engine_census.measure(engine_root), engine_census.system_ram()))
            except Exception:
                return

    threading.Thread(target=_loop, daemon=True, name="ui-census").start()
    return stop
