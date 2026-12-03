"""Asking the phone for the stretch a re-paired account is missing.

After a new pairing the phone sends only a recent window of each chat, so a
chat can hold a block of old local messages, a block of new ones and nothing
between them (`_history_gap_jids`). Such a chat usually holds more than one
page of messages, so the "short chat" test that decides when the backfill may
ask the phone never fired, and the gap was released as soon as one local pass
added nothing. The phone is the only place the middle is, so a chat the user
has opened keeps its place in the queue, and may be asked, while the phone's
request budget lasts.
"""


def needs_phone_history(count: int, page_target: int, in_gap: bool) -> bool:
    """A chat is worth a phone request when it is short or has a known gap."""
    return in_gap or count < page_target


def gap_awaits_phone(opened: bool, exhausted: bool, attempts: int,
                     max_attempts: int, asked_at, now_ts: float,
                     grace: float) -> bool:
    """Whether a known gap stays queued for a phone answer.

    Only for a chat the user opened (the one case where a notification on the
    phone is welcome), that the phone did not already answer with nothing, and
    whose request budget is not spent, or whose last request is still inside
    the reply grace.
    """
    if not opened or exhausted:
        return False
    if attempts < max_attempts:
        return True
    return asked_at is not None and (now_ts - asked_at) < grace
