"""Row markers of a big selection are written in steps.

Ctrl+Shift+Space, Shift+Home and Shift+End change the " selected" marker of
thousands of rows. Writing them in one call held the window thread for a time
that grew with the selection, and a screen reader waiting on the window (and the
next key) waited with it. The set of selected ids changes at once, so every mass
action sees the final selection straight away; only the row texts follow, in
steps of adaptive size with the event loop running between them (the size and
the pause are those of the steps that add older messages, prepend_steps.py).

A row is rendered from the selection as it is when its step runs, so a step is
never stale: a toggle made meanwhile only adds its ids to the rows still owed.
A rebuilt list, or another conversation, ends the chain: a rebuild writes every
row from the selection itself.

One row that cannot be rendered (a transient error on an odd message) does not
stop the others: it is left out of its step, tried again at the end of the
queue, and given up after MAX_ROW_TRIES attempts, with one warning for the
chain. Without that the rows owed after it kept the marker of the selection
before.
"""

import logging
import time

from ui.conversation_panel.prepend_steps import FIRST_STEP_ROWS, next_step_size
from ui.conversation_panel.unread_separator import is_separator_row

#: At or below this many rows the rows are written at once, as before.
SMALL_SELECTION_ROWS = 60
#: Attempts at one row (and at a step that failed as a whole) before it is given up.
MAX_ROW_TRIES = 3
#: What one step should hold the window thread for, and the most rows it takes
#: (a row costs 0.05 to 0.15 ms, by control and list length: the size is not a
#: constant, the measured time of the step before decides it).
SLICE_SECONDS = 0.03
MAX_SLICE_ROWS = 1500
#: Rows set in a step before its time says what a row costs.
MIN_COST_ROWS = 8
#: What is left after a step is written in the same call when the call as a
#: whole stays within this long: a selection that costs little is not cut into
#: pieces, and a step is never made longer than the longest block accepted.
BLOCK_SECONDS = 0.04

_clock = time.perf_counter
_idle = {"queue": [], "bound": False}


def run_when_idle(fn) -> None:
    """Run *fn* when the message loop has nothing else to do.

    Not wx.CallAfter (its events queued while pending events run are run in the
    same batch, with no message loop between: a key waited for the whole chain,
    measured) and not a timer (wx.CallLater(1) waits a full clock tick, about
    16 ms, between two steps, so 14 steps of a 5000 row selection added 220 ms).
    The idle event comes only when no message is waiting, so a key, a paint or a
    screen reader call is always served before the next step."""
    import wx

    app = wx.GetApp()
    if app is None:         # shutting down: nothing will run it, and nothing keeps the panel
        return
    _idle["queue"].append(fn)
    if not _idle["bound"]:
        app.Bind(wx.EVT_IDLE, _on_idle)     # once, for the life of the app
        _idle["bound"] = True
    wx.WakeUpIdle()


def _on_idle(event) -> None:
    event.Skip()        # other idle handlers (wx clean-up, the app's own) still run
    queue = _idle["queue"]
    if not queue:
        return
    fn = queue.pop(0)
    try:
        fn()
    except Exception:
        logging.exception("[selection_steps] an idle step failed")
    if queue:
        event.RequestMore()


def prioritised(panel, queue) -> list:
    """*queue* with the row the user is on, and the rows around it that are on
    screen, first: they are the ones the screen reader reads next, so they must
    not wait for the rows above and below to be written."""
    lst = panel.messages_list
    try:
        focused = lst.GetFocusedItem()
        top = lst.GetTopItem() if hasattr(lst, "GetTopItem") else focused
        count = lst.GetCountPerPage() if hasattr(lst, "GetCountPerPage") else 1
    except Exception:       # a control without these: the plain order
        return queue
    if not isinstance(focused, int) or focused < 0 or len(queue) < 2:
        return queue
    near = {focused}
    if isinstance(top, int) and isinstance(count, int) and top >= 0:
        near.update(range(max(0, top - 2), top + count + 2))
    head = [i for i in queue if i in near]
    head.sort(key=lambda i: abs(i - focused))
    if not head:
        return queue
    return head + [i for i in queue if i not in near]


def _id(row):
    return (row.get("key") or {}).get("id") if isinstance(row, dict) else None


def rows_of(messages, ids) -> list:
    """Indexes of the rows of *messages* whose id is in *ids*, in order."""
    return [i for i, m in enumerate(messages) if not is_separator_row(m) and _id(m) in ids]


def repaint_rows(panel, ids, *, schedule=None) -> set:
    """Re-render the rows of *ids* (a local flag changed: starred, pinned) and
    return the ids that are on screen. A mass star or pin of thousands of rows
    went through one synchronous loop (277 ms at 5000 rows, measured), so a big
    set goes the way of the selection markers (in steps); which rows exist is
    known at once, so the caller's fallback to a rebuild decides as before. A
    small set is written at once, and a row that cannot be rendered raises, so
    that the caller rebuilds the list."""
    rows = panel._sorted_messages
    queue = rows_of(rows, ids)
    if len(queue) <= SMALL_SELECTION_ROWS:
        lst = panel.messages_list
        lst.Freeze()        # a list box repaints at every row otherwise
        try:
            return panel._set_message_row_texts(set(ids))
        finally:
            lst.Thaw()
    found = {_id(rows[i]) for i in queue}
    write_row_markers(panel, ids, schedule=schedule)
    return found


def write_row_markers(panel, ids, *, schedule=None) -> None:
    """Write the row texts of the messages in *ids* (selection markers)."""
    ids = set(ids)
    if not ids:
        return
    chain = getattr(panel, "_selection_paint", None)
    if chain is not None and chain["rows"] is panel._sorted_messages:
        chain["owed"] |= ids            # the running chain takes these too
        # A row owed twice may be right already (selected, then cleared before
        # its turn came): those are compared with the text before they are set.
        chain["recheck"] |= ids
        chain["queue"] = prioritised(panel, rows_of(panel._sorted_messages, chain["owed"]))
        return
    queue = rows_of(panel._sorted_messages, ids)
    tries, warned = {}, False
    if len(queue) <= SMALL_SELECTION_ROWS:
        failed, error, _ = _write(panel, queue)
        if not failed:
            return
        # a row that failed is tried again by a chain, so no marker stays stale
        warned = _warn(error, len(failed))
        tries = {_id(panel._sorted_messages[i]): 1 for i in failed}
        queue, ids = failed, set(tries)
    else:
        queue = prioritised(panel, queue)
    if schedule is None:
        schedule = run_when_idle
    chain = panel._selection_paint = {
        "rows": panel._sorted_messages, "owed": ids, "queue": queue, "recheck": set(),
        "size": FIRST_STEP_ROWS, "tries": tries, "warned": warned, "faults": 0}

    def step():
        block = _clock()
        try:
            while True:
                if getattr(panel, "_selection_paint", None) is not chain \
                        or chain["rows"] is not panel._sorted_messages:
                    _end(panel, chain)
                    return
                queue = chain["queue"]
                rows = panel._sorted_messages
                take, chain["queue"] = queue[:chain["size"]], queue[chain["size"]:]
                if any(i >= len(rows) or _id(rows[i]) not in chain["owed"] for i in take):
                    # rows moved in place since the queue was made: look again
                    chain["queue"] = queue = rows_of(rows, chain["owed"])
                    take, chain["queue"] = queue[:chain["size"]], queue[chain["size"]:]
                started = _clock()
                failed, error, written = _write(panel, take, recheck=chain["recheck"])
                now = _clock()
                rows = panel._sorted_messages
                failed_rows = set(failed)
                chain["owed"] -= {_id(rows[i]) for i in take if i not in failed_rows}
                chain["recheck"] &= chain["owed"]
                if failed:
                    chain["warned"] = chain["warned"] or _warn(error, len(failed))
                    chain["queue"] = chain["queue"] + _retries(chain, rows, failed)
                # What a row costs on this control, as measured: a step is as long
                # as SLICE_SECONDS, whatever the control or the rows. A step of
                # rows that were right already (compared, not set) says nothing
                # of the rows that are set, so it keeps the cost known before.
                if written >= MIN_COST_ROWS or "row_cost" not in chain:
                    chain["row_cost"] = (now - started) / max(1, len(take))
                per_row = chain["row_cost"]
                chain["size"] = next_step_size(max(1, len(take)), per_row * max(1, len(take)),
                                               SLICE_SECONDS, MAX_SLICE_ROWS)
                if not chain["queue"] and chain["owed"]:
                    # Rows moved in place (a deletion) after their ids were queued:
                    # look once more for what is still owed.
                    chain["queue"] = rows_of(panel._sorted_messages, chain["owed"])
                    if not chain["queue"]:
                        chain["owed"].clear()       # those messages are gone
                if not chain["queue"]:
                    break
                if not failed and (now - block) + len(chain["queue"]) * per_row <= BLOCK_SECONDS:
                    chain["size"] = len(chain["queue"])     # what is left is cheap: no pause
                    continue
                schedule(step)
                return
        except RuntimeError as error:   # the list was destroyed meanwhile
            logging.debug("[selection_steps] the list is gone (%s)", error)
        except Exception as error:
            logging.warning("[selection_steps] a step failed (%s)", type(error).__name__)
            chain["faults"] += 1
            if chain["faults"] < MAX_ROW_TRIES and chain["owed"]:
                try:
                    schedule(step)      # the rows still owed are not left as they were
                    return
                except Exception:
                    pass
        _end(panel, chain)

    if tries:
        schedule(step)      # rows that failed once are tried again after the loop ran
    else:
        step()


def _warn(error, count) -> bool:
    logging.warning("[selection_steps] %d row(s) could not be rendered (%s); trying again",
                    count, error)
    return True


def _retries(chain, rows, failed) -> list:
    """The rows of *failed* that are worth another attempt; a row that has used
    up MAX_ROW_TRIES is given up (no row of the list is kept owed for ever)."""
    again = []
    for i in failed:
        mid = _id(rows[i])
        chain["tries"][mid] = chain["tries"].get(mid, 0) + 1
        if chain["tries"][mid] < MAX_ROW_TRIES:
            again.append(i)
        else:
            chain["owed"].discard(mid)
    return again


def _end(panel, chain) -> None:
    if getattr(panel, "_selection_paint", None) is chain:
        panel._selection_paint = None


def _destroyed(lst, exc) -> bool:
    """Whether a RuntimeError means the wx list is gone (a deleted wx object is
    falsy and its error says "has been deleted"), not a fault of one row."""
    return not lst or "deleted" in str(exc).lower()


def _write(panel, indexes, recheck=()):
    """Write the rows at *indexes*. Returns the indexes of the rows that could
    not be rendered, the name of the first error and how many rows were set; a
    destroyed list raises.
    A row whose id is in *recheck* is set only if its text differs."""
    rows = panel._sorted_messages
    total = len(rows)
    lst = panel.messages_list
    failed, error, written = [], "", 0
    # Frozen even for a few rows: a list box repaints at every SetString unless
    # it is (60 rows: 51 ms, 4 ms frozen); the list control does not mind.
    lst.Freeze()
    try:
        for i in indexes:
            if i < total:
                try:
                    text = panel._render_message_line(rows[i], index=i, total=total)
                except Exception as exc:
                    if isinstance(exc, RuntimeError) and _destroyed(lst, exc):
                        raise
                    # Any other error (a RuntimeError such as "dictionary changed
                    # size during iteration" included) is a row failure, retried.
                    failed.append(i)
                    error = error or type(exc).__name__
                else:
                    # a RuntimeError here is a dead list
                    if _id(rows[i]) not in recheck or lst.GetItemText(i) != text:
                        lst.SetItemText(i, text)
                        written += 1
    finally:
        lst.Thaw()
    return failed, error, written
