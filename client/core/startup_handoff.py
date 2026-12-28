"""A launch that finds the previous instance of the account still closing.

The account's mutex is held until the previous process really ends, so a second
launch used to reach it, be acknowledged by a window that was about to vanish,
and exit: the person had to start WinZapp twice. Now the instance that is
exiting for good says so ("closing", ipc.IpcListener(closing_predicate=)), and
this launch waits for the mutex instead, within a budget, and then starts as the
first instance. Another launch that arrives meanwhile polls the same way; only
one of them takes the mutex, and the others find it running and are handled
as any second launch of a running instance (activate it, or open the link).

Never waits for an instance that is not closing: a running one is activated as
before, and one that does not answer keeps the "not answering" notice. A
process that dies unexpectedly releases its mutex, which ends the wait.
"""
import logging
import time

ACQUIRED = "acquired"
RUNNING = "running"
NO_ANSWER = "no_answer"
TIMED_OUT = "timed_out"
CLOSING = "closing"
ALIVE = "alive"

#: Longest wait for a closing instance. A normal exit ends in seconds; the
#: process itself forces its end after 150 s at the latest, which is longer than
#: anyone should have to wait for a window that did not open.
WAIT_SECONDS = 45.0
#: A probe made while waiting: a pipe that is gone answers at once, one that is
#: stuck must not stretch the wait by seconds.
PROBE_SECONDS = 0.5

#: How bootstrap.log names a wait, before its outcome.
_EVENT = "waiting for the closing instance"


def _try_a_few_times(reacquire, clock, sleep, seconds: float = 2.0, poll: float = 0.25) -> bool:
    end = clock() + seconds
    while True:
        if reacquire():
            return True
        if clock() >= end:
            return False
        sleep(poll)


def wait_out_closing_instance(ask_state, reacquire, *, budget: float = WAIT_SECONDS,
                              poll: float = 0.25, state_every: float = 1.0,
                              clock=time.monotonic, sleep=time.sleep,
                              on_waiting=None, notice_after: float = 1.0) -> str:
    """Wait, within a budget, for the instance that holds the mutex to end.

    ACQUIRED: the previous instance ended and this launch holds the mutex.
    RUNNING: the holder runs normally (or another launch got there first): the
    caller activates it as before. TIMED_OUT: still closing after the budget.
    NO_ANSWER: the holder does not answer (the caller's existing handling
    applies). on_waiting() is called once when the wait has lasted notice_after
    seconds (the caller tells the person); it must not block. ask_state([timeout])
    is ipc.probe_instance, which shows nothing.

    A holder that said "closing" and then stops answering may already be another
    launch that took the mutex and is still building its window, which answers
    only when that is done. The budget then starts again, once, so this launch
    finds it running instead of telling the person it does not answer."""
    state = ask_state()                    # the first probe may take its whole time
    if state == ALIVE:
        return RUNNING
    if state != CLOSING:
        # The closing process may have stopped its pipe a moment before it
        # releases the mutex: try the mutex before concluding nobody answers.
        if state == NO_ANSWER and _try_a_few_times(reacquire, clock, sleep):
            return ACQUIRED
        return NO_ANSWER
    started = clock()
    deadline = started + budget
    told = on_waiting is None
    next_state = clock() + state_every
    renewed = False
    while clock() < deadline:
        if reacquire():
            return ACQUIRED
        sleep(min(poll, max(0.0, deadline - clock())))
        if not told and clock() - started >= notice_after:
            told = True
            on_waiting()
        if clock() >= next_state:
            # The holder may just have ended: try the mutex before a probe that
            # could spend seconds on a pipe that is gone, and keep it short.
            if reacquire():
                return ACQUIRED
            next_state = clock() + state_every
            state = ask_state(PROBE_SECONDS)
            if state == ALIVE:
                return RUNNING
            if state == NO_ANSWER and not renewed:
                renewed = True
                deadline = clock() + budget
    return TIMED_OUT


def take_over_closing_instance(global_dir: str, account_id: str, data_dir: str, *,
                               background: bool, notice_text, wait=None, probe=None,
                               notice=None, record=None) -> bool:
    """For a launch that found the account's mutex held: True when the previous
    instance was closing, ended, and this process now holds the mutex, so it
    starts as the first one. False for every other outcome and on any error: the
    caller then deals with a running instance as it always did.

    The outcome goes to bootstrap.log: the account's own log is not open yet.
    notice_text() is asked for only here, on the way that needs it."""
    if record is None:
        from startup_exit_notice import record
    try:
        import ipc
        from autostart import reacquire_single_instance_mutex
        from core.closing_notice import NOTICE_AFTER, ClosingNotice
        ask = probe or ipc.probe_instance
        notice = notice or ClosingNotice(notice_text(), background=background, data_dir=data_dir)
        try:
            outcome = (wait or wait_out_closing_instance)(
                lambda timeout=3.0: ask(global_dir, account_id, timeout=timeout),
                reacquire_single_instance_mutex,
                on_waiting=notice.announce, notice_after=NOTICE_AFTER)
        finally:
            notice.release()
    except Exception as exc:
        logging.exception("[startup] waiting for a closing instance failed")
        record(f"failed ({type(exc).__name__})", account_id, event=_EVENT)
        return False
    if outcome != RUNNING:
        record(outcome, account_id, event=_EVENT)
    return outcome == ACQUIRED
