"""Every thread's stack while the UI is stalled.

The UI watchdog (``MainWindow.start_ui_watchdog``) logs the main thread's
stack during a stall, which names *what* the UI is waiting on (a database
call, a speech call, a lock) but not *who* holds it. The holder is another
thread, so this module formats all of them, named, once when a stall starts
and once more if it is still going ten seconds later.

Pure, no wx. A stack holds file names, line numbers and source lines only,
never a local variable, so no JID, name or message text reaches the log.
"""

import sys
import threading
import traceback

#: Seconds into a stall when every thread's stack is written a second time,
#: to tell a thread that is stuck from one that is merely busy.
SECOND_DUMP_AFTER_SECONDS = 10.0
#: At most this many full dumps per stall.
MAX_DUMPS_PER_STALL = 2

#: A main stack whose innermost call is one of these is a modal dialog
#: running its own event loop, not a freeze. Dumping every thread for each
#: dialog left open would bury real stalls in noise.
_MODAL_CALLS = ("ShowModal(", "MessageBox(", "ShowWindowModal(", "PopupMenu(")


def is_modal_wait(main_stack):
    """True when the innermost frame of *main_stack* opened a modal dialog or a
    menu: native calls, so only their source line names them. An installed
    build ships no source, and there it is always False."""
    lines = [line for line in (main_stack or "").splitlines() if line.strip()]
    if not lines:
        return False
    # format_stack() ends with the innermost frame: its "File ..." line and
    # then its source line.
    innermost = lines[-1]
    return any(call in innermost for call in _MODAL_CALLS)


def should_dump_all(dumps_done, elapsed, main_stack):
    """Whether this sample of a stall should also write every thread."""
    if dumps_done >= MAX_DUMPS_PER_STALL or is_modal_wait(main_stack):
        return False
    if dumps_done == 0:
        return True
    return elapsed >= SECOND_DUMP_AFTER_SECONDS


def all_thread_stacks(skip_ids=(), frames=None, threads=None):
    """``(count, text)``: every thread's stack but *skip_ids*, each headed by
    its name, ordered by name so two dumps are easy to compare."""
    frames = sys._current_frames() if frames is None else frames
    known = {t.ident: t for t in (threading.enumerate() if threads is None else threads)}
    rows = []
    for ident, frame in frames.items():
        if ident in skip_ids:
            continue
        thread = known.get(ident)
        if thread is None:
            label = "<not a threading.Thread>"
        else:
            label = thread.name + (" (daemon)" if thread.daemon else "")
        rows.append((label, ident, frame))
    rows.sort(key=lambda row: (row[0], row[1]))
    parts = [f"--- thread {label} [{ident}] ---\n"
             + "".join(traceback.format_stack(frame)).rstrip("\n")
             for label, ident, frame in rows]
    return len(rows), "\n".join(parts) if parts else "<no other threads>"
