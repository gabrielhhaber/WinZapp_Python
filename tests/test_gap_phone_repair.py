"""A re-paired chat with a hole in its history may ask the phone for the middle."""

from core.gap_phone_repair import gap_awaits_phone, needs_phone_history


def test_a_full_chat_with_a_known_gap_needs_the_phone():
    assert needs_phone_history(500, 200, in_gap=True)
    assert not needs_phone_history(500, 200, in_gap=False)
    assert needs_phone_history(10, 200, in_gap=False)


def _awaits(**kw):
    args = dict(opened=True, exhausted=False, attempts=0, max_attempts=3,
                asked_at=None, now_ts=1000.0, grace=600.0)
    args.update(kw)
    return gap_awaits_phone(**args)


def test_an_opened_gap_chat_stays_queued_while_it_may_be_asked():
    assert _awaits()
    assert _awaits(attempts=2)


def test_a_chat_the_user_never_opened_is_not_kept_for_the_phone():
    assert not _awaits(opened=False)


def test_an_exhausted_chat_is_released():
    assert not _awaits(exhausted=True)


def test_a_spent_budget_waits_only_for_the_reply_grace():
    assert _awaits(attempts=3, asked_at=900.0)
    assert not _awaits(attempts=3, asked_at=100.0)
    assert not _awaits(attempts=3, asked_at=None)
