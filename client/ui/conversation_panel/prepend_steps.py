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
shown are already in the chat's records and come with the next page.
"""

import logging
import time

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
    from ui.conversation_panel.message_rows import _position_suffix_state
    if getattr(panel, "_message_list_mode", "listbox") != "listbox" \
            or _position_suffix_state(panel) is True:
        return False
    independent = getattr(panel, "_independent_row_keys", None)
    key_of = getattr(panel, "_message_row_key", None)
    if not independent or key_of is None or not shown_rows:
        return True
    reusable = sum(1 for row in shown_rows if key_of(row) in independent)
    return reusable * 2 >= len(shown_rows)


def step_sizes(count: int, size: int = PREPEND_STEP_ROWS) -> "list[int]":
    """How many rows each step takes for a page of *count* rows."""
    if count <= 0:
        return []
    full, rest = divmod(count, size)
    return [size] * full + ([rest] if rest else [])


def next_step_size(size: int, elapsed: float, target: float = STEP_TARGET_SECONDS) -> int:
    """The size of the next step, given that a step of *size* rows took
    *elapsed* seconds. Long rows (a quoted message, many reactions, an
    attachment) cost more per row than short ones, so the step follows the
    time spent and not a count of rows: it halves at most and doubles at most
    per step, and stays between MIN_STEP_ROWS and MAX_STEP_ROWS. The first step
    is small (FIRST_STEP_ROWS), so rows that are expensive on a slow computer
    cost one short hold before the size is corrected, not one long one."""
    if elapsed <= 0:
        return min(MAX_STEP_ROWS, size * 2)
    wanted = int(size * target / elapsed)
    wanted = max(size // 2, min(size * 2, wanted))
    return max(MIN_STEP_ROWS, min(MAX_STEP_ROWS, wanted))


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


def run_prepend_steps(panel, fresh: list, conversation, *, size: int = FIRST_STEP_ROWS,
                      schedule=None) -> None:
    """Show *fresh* (oldest first) above the rows the panel shows now.

    The first step runs now; each next one is scheduled on the event loop.
    ``panel._prepend_steps_pending`` is set until the last step, and
    ``panel._is_loading_more`` is cleared by the last one.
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
    state = {"expected": panel._sorted_messages, "tracked": None, "size": size, "history": []}
    lst = panel.messages_list
    # One token per chain: a stale step of an earlier chain (another
    # conversation, or a list rebuilt meanwhile) must not clear the flags of
    # the chain that runs now.
    token = panel._prepend_chain = object()
    state["tracked"] = _focused(lst)
    panel._prepend_steps_pending = True

    def finish():
        if panel._prepend_chain is not token:
            return
        panel._prepend_chain = None
        panel._prepend_steps_pending = False
        if panel.conversation is conversation:
            panel._is_loading_more = False

    def step():
        try:
            if (panel._prepend_chain is not token or panel.conversation is not conversation
                    or panel._sorted_messages is not state["expected"]):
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
        except Exception as error:
            # Never leave loading blocked: the rows not shown are in the
            # records and come with the next page.
            logging.error("[prepend_steps] a step failed (%s)", type(error).__name__)
            finish()
            return
        if remaining:
            schedule(step)
        else:
            finish()

    step()


def _one_step(panel, lst, remaining: list, size: int, state: dict) -> None:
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
    lst.Freeze()
    try:
        panel._sync_message_rows(old, new)
    finally:
        lst.Thaw()
    panel._remember_expanded_window()
    tracked = state["tracked"]
    if tracked is None or focused != tracked:
        state["tracked"] = None         # the user went elsewhere: leave the focus alone
        return
    target = tracked + len(take)
    now = _focused(lst)
    if now == target:
        state["tracked"] = target       # the control followed its row by itself: no call, no event
    elif now == tracked:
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
