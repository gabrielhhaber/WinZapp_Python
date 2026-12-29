"""A page of older messages is added to the list in steps.

One page is up to a thousand rows. Rendering and writing them in a single call
held the window thread for a time that grew with the page, and a screen reader
waiting on the window froze for ten seconds when pages followed each other.
The page goes in as steps of PREPEND_STEP_ROWS rows, newest first so the list
is always a contiguous stretch of the history, and the event loop runs between
the steps: keys, focus and the screen reader's calls are answered in between.

Each step is a complete, consistent state of the panel (the rows, the full
list, the unread separator, the expanded window), so a handler that runs
between two steps sees nothing half done. If something else rebuilt the list
meanwhile, or the conversation was closed, the steps stop: the rows not yet
shown are already in the chat's records and come with the next page. A message
deleted meanwhile leaves the records, and is not shown by a later step.

The screen reader is told nothing during the steps: the list box moves its
selected row down by itself when rows are added above it. The index it was last
told for the row is then old, so the last step raises one focus event for the
row the user is on, unless the user moved after that step.
"""

import logging
import time

from ui.conversation_panel.message_rows import _position_suffix_state, announce_row_focus

PREPEND_STEP_ROWS = 150        # a page above this many rows goes in steps
FIRST_STEP_ROWS = 40           # the first step is a probe: its time sizes the next
STEP_TARGET_SECONDS = 0.04     # what one step should hold the window thread for
MIN_STEP_ROWS = 10
MAX_STEP_ROWS = 450
# A step this small means that what a step costs does not depend on its rows
# (the list is long, or each step rewrites it): more steps only cost more.
GIVE_UP_STEP_ROWS = 20
MERGE_MARGIN = 1.25
STEP_PAUSE_MS = 1


def steps_pay_off(panel, shown_rows) -> bool:
    """Whether adding a page in steps is cheaper than adding it at once.

    A step renders again every shown row that read the list (the concise
    reading profile, the position in the list, a selection), so when most of
    the rows did, each step costs about what the whole page did and several
    steps cost more than one. Then the page goes in at once, as before. When
    nothing is known yet (no render has recorded which rows are independent),
    the steps are used."""
    # Measured: with every row's position in its text each step rewrites the
    # whole list, and the classic list control pays for an insert at the top
    # in proportion to its length, so there steps cost more than the page did
    # (900 rows into 5000: 93 to 181 ms at once, tens of seconds in steps).
    if getattr(panel, "_message_list_mode", "classic") != "listbox" \
            or _position_suffix_state(panel) is True:
        return False
    independent = getattr(panel, "_independent_row_keys", None)
    key_of = getattr(panel, "_message_row_key", None)
    if not independent or key_of is None or not shown_rows:
        return True
    reusable = sum(1 for row in shown_rows if key_of(row) in independent)
    return reusable * 2 >= len(shown_rows)


def next_step_size(size: int, elapsed: float, target: float = STEP_TARGET_SECONDS,
                   max_rows: int = MAX_STEP_ROWS) -> int:
    """The size of the next step, given that a step of *size* rows took
    *elapsed* seconds. Long rows (a quoted message, many reactions, an
    attachment) cost more per row than short ones, so the step follows the
    time spent and not a count of rows: it halves at most and doubles at most
    per step, and stays between MIN_STEP_ROWS and MAX_STEP_ROWS. The first step
    is small (FIRST_STEP_ROWS), so rows that are expensive on a slow computer
    cost one short hold before the size is corrected, not one long one."""
    if elapsed <= 0:
        return min(max_rows, size * 2)
    wanted = int(size * target / elapsed)
    wanted = max(size // 2, min(size * 2, wanted))
    return max(MIN_STEP_ROWS, min(max_rows, wanted))


def merge_is_no_worse(history: list, remaining: int) -> bool:
    """Whether the *remaining* rows in one step would hold the window no longer
    than the steps already taken did. *history* is the last two steps as
    ``(rows, seconds)``. Two small steps do not say the rest is cheap, so the
    cost of the rest is estimated from them (a fixed part plus a part per row)
    and merged only when it stays within the longest step seen, with a margin.
    Steps that cost the same whatever their rows (each rewrites the whole list)
    qualify; steps whose cost follows their rows do not."""
    if len(history) < 2 or any(rows > GIVE_UP_STEP_ROWS for rows, _ in history):
        return False
    (rows_a, secs_a), (rows_b, secs_b) = history
    if rows_a != rows_b:
        slope = (secs_a - secs_b) / (rows_a - rows_b)
        if slope < 0:
            return False        # the smaller step took longer: noise, not a fixed cost
    else:
        slope = secs_b / rows_b
    fixed = max(0.0, secs_b - slope * rows_b)
    predicted = fixed + slope * remaining
    return predicted <= MERGE_MARGIN * max(secs_a, secs_b)


def run_prepend_steps(panel, fresh: list, *, size: int = FIRST_STEP_ROWS,
                      schedule=None) -> None:
    """Show *fresh* (oldest first) above the rows the panel shows now.

    The first step runs now; each next one is scheduled on the event loop.
    ``panel._prepend_steps_pending`` is set until the last step, and
    ``panel._is_loading_more`` is cleared by the last one.

    Opening or closing a conversation replaces ``panel._prepend_chain``, and
    that is what ends the steps of the one left. ``panel.conversation`` says
    nothing about it: a sync replaces that dict while the same chat stays open.
    """
    if schedule is None:
        import wx

        def schedule(fn):
            # Not wx.CallAfter: a pending event queued while the pending events
            # run is run in the same batch, so the steps followed each other
            # without the message loop in between and a key waited for several
            # of them (measured: P95 130 to 150 ms, against 22 ms a step). A
            # short timer returns to the message loop first.
            wx.CallLater(STEP_PAUSE_MS, fn)
    remaining = list(fresh)
    lst = panel.messages_list
    recorded = _records_by_id(panel)
    state = {"expected": panel._sorted_messages, "tracked": _focused(lst), "size": size,
             "history": [], "reading": None,
             "stored": {i for i in map(_id, fresh) if i in recorded}}
    # One token per chain: a stale step of an earlier chain (another
    # conversation, or a list rebuilt meanwhile) must not clear the flags of
    # the chain that runs now.
    token = panel._prepend_chain = object()
    panel._prepend_steps_pending = True

    def finish():
        if panel._prepend_chain is not token:
            return
        panel._prepend_chain = None
        panel._prepend_steps_pending = False
        panel._is_loading_more = False
        try:
            _announce_the_row_that_moved(lst, state["tracked"])
        except Exception as error:      # the list was destroyed meanwhile
            logging.debug("[prepend_steps] nothing to announce (%s)", type(error).__name__)

    def step():
        try:
            if panel._prepend_chain is not token:
                return              # another chain, or another conversation: not ours to clear
            if panel._sorted_messages is not state["expected"]:
                # A rebuild that finds the focus on the right row leaves it there
                # without an event, so it still has to be said where it is now.
                same = (state["tracked"] is not None
                        and state["reading"] == _focused_id(panel, lst))
                state["tracked"] = _focused(lst) if same else None
                finish()
                return
            started = _clock()
            _one_step(panel, lst, remaining, state["size"], state)
            elapsed = _clock() - started
            history = state["history"]
            history.append((state["size"], elapsed))
            del history[:-2]
            state["size"] = next_step_size(state["size"], elapsed)
            if remaining and len(remaining) > state["size"] \
                    and merge_is_no_worse(history, len(remaining)):
                state["size"] = len(remaining)      # the rest in one step
            if remaining:
                schedule(step)
                return
        except Exception as error:
            # Never leave loading blocked: the rows not shown are in the
            # records and come with the next page.
            logging.error("[prepend_steps] a step failed (%s)", type(error).__name__)
        finish()

    step()


def _id(row):
    return (row.get("key") or {}).get("id") if isinstance(row, dict) else None


def _focused_id(panel, lst):
    """The message id of the row with the focus (None: no such message)."""
    index = _focused(lst)
    rows = panel._sorted_messages
    return _id(rows[index]) if index is not None and index < len(rows) else None


def _records_by_id(panel) -> dict:
    """The records of the open chat, by message id."""
    conversation = getattr(panel, "conversation", None)
    if not isinstance(conversation, dict):
        return {}
    inner = (conversation.get("messages") or {}).get("messages") or {}
    return {_id(m): m for m in inner.get("records") or () if _id(m)}


def _drop_deleted(panel, remaining: list, stored: set) -> None:
    """Take out of *remaining* the messages deleted since the page was read:
    they were in the chat's records (*stored*) and no longer are. The others
    become the record of now, which a sync may have replaced."""
    records = _records_by_id(panel)
    remaining[:] = [records.get(_id(row), row) for row in remaining
                    if _id(row) in records or _id(row) not in stored]


def _announce_the_row_that_moved(lst, index) -> None:
    """Tell the screen reader, once, where the row the user is on went. A move
    after the last step raised its own event, with the right index."""
    settle = getattr(lst, "settle_row", None)
    if settle is not None:
        settle()
    if index is None or index != _focused(lst):
        return
    has_focus = getattr(lst, "HasFocus", None)
    if has_focus is None or has_focus():
        announce_row_focus(lst, index)


def _one_step(panel, lst, remaining: list, size: int, state: dict) -> None:
    _drop_deleted(panel, remaining, state["stored"])
    if not remaining:
        return
    take = remaining[-size:]
    del remaining[-size:]
    old = panel._sorted_messages
    new = take + old
    panel._sorted_messages = new
    panel._all_sorted_messages = take + panel._all_sorted_messages
    panel._messages_offset = 0
    state["expected"] = new
    panel._recompute_unread_sep_idx()
    focused = _focused(lst)
    state["reading"] = _id(old[focused]) if focused is not None and focused < len(old) else None
    lst.Freeze()
    try:
        panel._sync_message_rows(old, new, older_page=True, quiet=True)
    finally:
        lst.Thaw()
    panel._remember_expanded_window()
    tracked = state["tracked"]
    if focused is None:
        state["tracked"] = None
        return
    target = focused + len(take)
    now = _focused(lst)
    if now == target:
        # The control followed its row by itself: no call, no event. The row is
        # another one when the user moved between two steps, and it is followed
        # from there: this step moved it again.
        state["tracked"] = target
    elif now == tracked == focused:
        # A control whose focus does not move with its row when rows are added
        # above it: put it on the row the user was on. This raises the events
        # for a move, so it is done only when the control did not do it itself.
        lst.Focus(target)
        lst.Select(target, True)
        lst.EnsureVisible(target)
        state["tracked"] = target
    else:
        state["tracked"] = None


_clock = time.monotonic


def _focused(lst):
    getter = getattr(lst, "GetFocusedItem", None)
    if getter is None:
        return None
    index = getter()
    return index if index is not None and index >= 0 else None
