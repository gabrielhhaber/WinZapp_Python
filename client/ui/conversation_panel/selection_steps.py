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
A list replaced under the chain (a page of older messages, the oldest rows let
go, a refresh) is followed: a pass over the rows does not render the ones it
knows to be a function of their own message (message_rows._rows_to_reuse) nor
the ones that only moved up (head_release.py), so the rows still owed keep the
marker of the selection before until this module writes them. Opening or closing
a conversation ends the chain: conversation_navigation.py clears
``panel._selection_paint`` next to ``panel._prepend_chain``.

The time of a call is bounded by the clock, not by the estimate of what a row
costs: the estimate (the steps before) only chooses how many rows a step takes,
and _write stops a step as soon as BLOCK_SECONDS (less what thawing the list
took last time) have passed, whatever the estimate said. The rows not written
go back to the front of the queue. Every call writes at least one row, so a row
dearer than the whole budget still makes progress. What this does not do is
interrupt one row: a call can be longer than the budget by the cost of the row
it was in, and by the Thaw that ends the call (the budget is only reduced by the
Thaw of the step before), and that is not something this module can shorten.

One row that cannot be rendered (a transient error on an odd message) does not
stop the others: it is left out of its step, tried again at the end of the
queue, and given up after MAX_ROW_TRIES attempts, with one warning for the
chain. Without that the rows owed after it kept the marker of the selection
before.
"""

import logging
import time

from core.message_id_index import RowsById
from ui.conversation_panel.message_rows import row_text_unchanged
from ui.conversation_panel.prepend_steps import FIRST_STEP_ROWS, MIN_STEP_ROWS, next_step_size
from ui.conversation_panel.typing_row import message_row_count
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
#: pieces. It is also the budget of every call: _write stops writing when it has
#: passed (checked after each row: reading the clock costs about 0.08 microseconds,
#: a row 50 to 150, so the check is under 0.2 percent of the work).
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
    return [i for i, m in enumerate(messages) if _id(m) in ids and not is_separator_row(m)]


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
    found = {_id(rows[i]) for i in queue}
    if len(queue) <= SMALL_SELECTION_ROWS:
        # under the same budget as every other write: rows that are slow are
        # finished by a chain (which rows exist is known, so `found` is final)
        failed, error, _, unwritten, _ = _write(panel, queue, deadline=_clock() + BLOCK_SECONDS)
        if failed:
            raise RuntimeError(f"{len(failed)} row(s) could not be rendered ({error})")
        if unwritten:
            left = {_id(rows[i]) for i in unwritten}
            if not _join_running_chain(panel, left):
                _run_chain(panel, prioritised(panel, unwritten), left, {}, False,
                           schedule or run_when_idle, deferred=True)
        return found
    write_row_markers(panel, ids, schedule=schedule)
    return found


def write_row_markers(panel, ids, *, schedule=None, recheck=False, refresh=False, guard=False) -> None:
    """Write the row texts of the messages in *ids* (selection markers).
    *recheck*: a row whose text is right already is not set again (no event for a
    screen reader); *refresh*: each row set is also repainted (RefreshItem), as the
    status icons of the receipts need. *guard*: while a sequence of voice messages runs, a
    row that has focus when its turn comes is left for the sequence to release
    (core/chain_repaint_guard.py), as the repaint of the receipts always did."""
    ids = set(ids)
    if not ids:
        return
    guarded = set(ids) if guard else set()
    if _join_running_chain(panel, ids, refresh, guarded):
        return
    again = set(ids) if recheck else ()
    queue = rows_of(panel._sorted_messages, ids)
    if not queue:
        return              # no such row is shown: nothing to freeze or write
    tries, warned = {}, False
    deferred = False
    if len(queue) <= SMALL_SELECTION_ROWS:
        # also a small selection is under the budget: rows that are slow (or slow
        # for a moment) are finished by a chain, not held for here
        failed, error, _, unwritten, _ = _write(
            panel, queue, recheck=again, deadline=_clock() + BLOCK_SECONDS, refresh=refresh,
            guarded=guarded)
        if not failed and not unwritten:
            return
        # a row that failed is tried again by a chain, so no marker stays stale
        if failed:
            warned = _warn(error, len(failed))
        rows = panel._sorted_messages
        tries = {_id(rows[i]): 1 for i in failed}
        queue = prioritised(panel, failed + unwritten)     # the row the user is on first
        ids = {_id(rows[i]) for i in queue}
        deferred = True
    else:
        queue = prioritised(panel, queue)
    _run_chain(panel, queue, ids, tries, warned, schedule or run_when_idle, deferred,
               recheck=again, refresh=refresh, guarded=guarded)


def _join_running_chain(panel, ids, refresh=False, guarded=()) -> bool:
    """Hand *ids* to the chain that is running for this list, if there is one."""
    chain = getattr(panel, "_selection_paint", None)
    if chain is None:
        return False
    chain["refresh"] = chain.get("refresh", False) or refresh
    # Ids joined without the guard are the user's own action (a selection): the
    # hold a repaint put on them is lifted, or the marker would be parked with it.
    chain.setdefault("guarded", set()).difference_update(ids - set(guarded))
    chain["guarded"].update(guarded)
    chain["owed"] |= ids            # the running chain takes these too
    # A row owed twice may be right already (selected, then cleared before
    # its turn came): those are compared with the text before they are set.
    chain["recheck"] |= ids
    _queue_owed(panel, chain)
    # The user is on this one (Ctrl+Space, Shift+Down): not left for the next step.
    focused, rows = chain["focused"], panel._sorted_messages
    if isinstance(focused, int) and 0 <= focused < len(rows) and _id(rows[focused]) in ids:
        write_owed_row(panel, focused)
    return True


def _queue_owed(panel, chain) -> None:
    """Queue every row still owed, as the list is now."""
    rows = panel._sorted_messages
    if chain["rows"] is not rows:
        chain["rows"] = rows
        chain["recheck"] |= chain["owed"]       # the pass that replaced it may have written them
    chain["focused"] = _focused(panel)
    chain["queue"] = prioritised(panel, rows_of(rows, chain["owed"]))


def _focused(panel):
    try:
        return panel.messages_list.GetFocusedItem()
    except Exception:       # a control without it, or gone: _write finds out
        return None


def _maps(chain, rows) -> dict:
    """What a row finds in the other rows, for all the steps of *chain*: a map
    of the sender names costs a pass over the whole list, so one per step was
    most of the time of the chain in a big group. Made again when the list is
    another one, or rows were added or removed in place (its length or its last
    row tells)."""
    last = rows[-1] if rows else None
    maps = chain.get("maps")
    if maps is None or maps["rows"] is not rows or maps["total"] != len(rows) \
            or maps["last"] is not last:
        maps = chain["maps"] = {"rows": rows, "total": len(rows), "last": last,
                                "by_id": RowsById(rows), "names": None}
    return maps


def write_owed_row(panel, index) -> None:
    """Write the row at *index* now if a running chain still owes it: the user
    has just moved to it, and the screen reader is about to read it."""
    chain = getattr(panel, "_selection_paint", None)
    rows = panel._sorted_messages
    if chain is None or not isinstance(index, int) or not 0 <= index < len(rows):
        return
    if getattr(panel, "_row_id_index", None) is not None:
        return      # raised from inside a pass over the rows: a list box moves its own focus
    mid = _id(rows[index])
    if mid is None or mid not in chain["owed"]:
        return
    try:
        if message_row_count(panel) != len(rows):
            return      # raised while a row is being added or removed
        failed = _write(panel, [index], recheck={mid}, maps=_maps(chain, rows),
                       refresh=chain.get("refresh", False), guarded=chain.get("guarded", ()))[0]
    except RuntimeError as error:       # the list was destroyed meanwhile
        logging.debug("[selection_steps] the list is gone (%s)", error)
        return
    if not failed:
        chain["owed"].discard(mid)
        chain["recheck"].discard(mid)
        chain["queue"] = [i for i in chain["queue"] if i != index]


def _run_chain(panel, queue, ids, tries, warned, schedule, deferred, recheck=(), refresh=False,
               guarded=()) -> None:
    """Write the rows at *queue* in steps (the first now, unless *deferred*).
    The rows in *recheck* are set only when their text differs."""
    chain = panel._selection_paint = {
        "rows": panel._sorted_messages, "owed": ids, "queue": queue, "recheck": set(recheck),
        "refresh": refresh, "guarded": set(guarded),
        "focused": _focused(panel),
        "size": FIRST_STEP_ROWS, "tries": tries, "warned": warned, "faults": 0,
        "thaw": 0.0}

    def step():
        block = _clock()
        try:
            while True:
                if getattr(panel, "_selection_paint", None) is not chain:
                    return
                if chain["rows"] is not panel._sorted_messages \
                        or chain["focused"] != _focused(panel):
                    # another list, or the user moved: the row they are on goes first
                    _queue_owed(panel, chain)
                queue = chain["queue"]
                rows = panel._sorted_messages
                take, chain["queue"] = queue[:chain["size"]], queue[chain["size"]:]
                if any(i >= len(rows) or _id(rows[i]) not in chain["owed"] for i in take):
                    # rows moved in place since the queue was made: look again
                    _queue_owed(panel, chain)
                    queue = chain["queue"]
                    take, chain["queue"] = queue[:chain["size"]], queue[chain["size"]:]
                started = _clock()
                # The budget of this call, less what thawing the list cost the step
                # before (a list box repaints when it is thawed, outside the rows).
                limit = block + BLOCK_SECONDS - min(chain["thaw"], BLOCK_SECONDS / 2)
                failed, error, written, unwritten, chain["thaw"] = _write(
                    panel, take, recheck=chain["recheck"], deadline=limit,
                    maps=_maps(chain, rows), refresh=chain["refresh"],
                    guarded=chain["guarded"])
                now = _clock()
                rows = panel._sorted_messages
                failed_rows, unwritten_rows = set(failed), set(unwritten)
                chain["owed"] -= {_id(rows[i]) for i in take
                                  if i not in failed_rows and i not in unwritten_rows}
                chain["recheck"] &= chain["owed"]
                if unwritten:
                    chain["queue"] = unwritten + chain["queue"]     # first: same order as before
                if failed:
                    chain["warned"] = chain["warned"] or _warn(error, len(failed))
                    chain["queue"] = chain["queue"] + _retries(chain, rows, failed)
                # What a row costs on this control, as measured: a step is as long
                # as SLICE_SECONDS, whatever the control or the rows. A step of
                # rows that were right already (compared, not set) says nothing
                # of the rows that are set, so it keeps the cost known before.
                # A step the budget stopped says what the rows cost, however few it
                # wrote: it ended because they were dear.
                done = max(1, len(take) - len(unwritten))
                if written >= MIN_COST_ROWS or "row_cost" not in chain or unwritten:
                    chain["row_cost"] = (now - started) / done
                per_row = chain["row_cost"]
                chain["size"] = next_step_size(done, per_row * done, SLICE_SECONDS, MAX_SLICE_ROWS)
                if per_row > 0:
                    # The cost is measured, so a step that is too long is cut to the
                    # slice at once instead of halved over several steps (next_step_size
                    # only halves, which is right for growing, wrong for a dear control).
                    # The size is only what is tried: the budget in _write is what holds.
                    # It stays at MIN_STEP_ROWS or more so that a step still sets enough
                    # rows (MIN_COST_ROWS) to measure the cost again when it falls: a
                    # smaller step would keep the old, dear estimate for ever.
                    chain["size"] = min(chain["size"], max(MIN_STEP_ROWS, int(SLICE_SECONDS / per_row)))
                if not chain["queue"] and chain["owed"]:
                    # Rows moved in place (a deletion) after their ids were queued:
                    # look once more for what is still owed.
                    chain["queue"] = rows_of(panel._sorted_messages, chain["owed"])
                    if not chain["queue"]:
                        chain["owed"].clear()       # those messages are gone
                if not chain["queue"]:
                    break
                if not failed and not unwritten and now < limit \
                        and (now - block) + len(chain["queue"]) * per_row <= BLOCK_SECONDS:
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

    if deferred:
        schedule(step)      # rows that failed once, or were left by the budget, come after the loop ran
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


def _held_rows(panel, lst):
    """A function (id, index) -> whether that row must not be written now because a
    sequence of voice messages runs and the row has list focus (or is the one the
    sequence just left); the row is parked in the guard. None-like when no sequence."""
    guard = getattr(panel, "_chain_repaint_guard", None)
    if guard is None or not guard.armed:
        return None
    try:
        focused = lst.GetFocusedItem()
    except Exception:
        focused = -1

    def held(msg_id, index):
        if guard.must_park(msg_id, has_focus=(index == focused)):
            guard.parked.add(msg_id)
            return True
        return False
    return held


def _write(panel, indexes, recheck=(), deadline=None, maps=None, refresh=False, guarded=()):
    """Write the rows at *indexes*. Returns the indexes of the rows that could
    not be rendered, the name of the first error, how many rows were set, the
    indexes not reached because the clock passed *deadline*, and how long the
    list took to thaw; a destroyed list raises.
    A row whose id is in *recheck* is set only if its text differs.
    The clock is read after every row, and at least one row is always done:
    a row dearer than the whole budget still makes progress. A row that is
    being rendered or set is not interrupted. *maps* are those of the chain
    (_maps); a few rows written without one look their list up by a scan."""
    rows = panel._sorted_messages
    total = len(rows)
    lst = panel.messages_list
    failed, error, written, unwritten, thaw = [], "", 0, [], 0.0
    # Frozen even for a few rows: a list box repaints at every SetString unless
    # it is (60 rows: 51 ms, 4 ms frozen); the list control does not mind.
    lst.Freeze()
    try:
        if maps is not None:
            # A reply looks its quoted message up, and a sender without a name the
            # newest row that carries one.
            panel._row_id_index, panel._row_push_index = maps["by_id"], maps["names"]
        hold = _held_rows(panel, lst) if guarded else None
        for position, i in enumerate(indexes):
            if hold is not None and i < total and _id(rows[i]) in guarded \
                    and hold(_id(rows[i]), i):
                pass        # parked: the sequence of voice messages hands it back when it is over
            elif i < total:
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
                    try:
                        if _id(rows[i]) not in recheck or not row_text_unchanged(lst.GetItemText(i), text):
                            lst.SetItemText(i, text)
                            written += 1
                            if refresh:
                                try:
                                    lst.RefreshItem(i)      # the icon of a receipt shows at once
                                except Exception:
                                    pass
                    except Exception as exc:
                        # Setting is isolated like rendering: a fault here does not make
                        # the rows already set in this step owed again (and set twice).
                        if isinstance(exc, RuntimeError) and _destroyed(lst, exc):
                            raise
                        failed.append(i)
                        error = error or type(exc).__name__
            if deadline is not None and position + 1 < len(indexes) and _clock() >= deadline:
                unwritten = list(indexes[position + 1:])
                break
    finally:
        if maps is not None:
            maps["names"] = panel._row_push_index
            panel._row_id_index = panel._row_push_index = None
            panel._render_lookups = set()       # what these rows looked up is not recorded
        thawing = _clock()
        lst.Thaw()
        thaw = _clock() - thawing
    return failed, error, written, unwritten, thaw
