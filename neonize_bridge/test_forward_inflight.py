"""forward_inflight: an overlapping retry of the same forward shares the
first one's answer and never sends again (docs/traps/send-contract.md)."""

import asyncio

import pytest

from forward_inflight import InflightForwards, forward_key


def test_the_key_tells_apart_what_makes_a_different_send():
    base = forward_key("acc", "5511@c.us", ["A"], False, False)
    assert base == forward_key("acc", "5511@c.us", ["A"], 0, None)
    assert base != forward_key("other", "5511@c.us", ["A"], False, False)
    assert base != forward_key("acc", "5522@c.us", ["A"], False, False)
    assert base != forward_key("acc", "5511@c.us", ["A", "B"], False, False)
    assert base != forward_key("acc", "5511@c.us", ["A"], True, False)
    assert base != forward_key("acc", "5511@c.us", ["A"], False, True)


@pytest.mark.asyncio
async def test_an_overlapping_call_shares_the_answer_and_never_runs_work():
    inflight, calls = InflightForwards(), []
    release = asyncio.Event()

    async def work():
        calls.append(1)
        await release.wait()
        return 200, {"sent": len(calls)}

    first = asyncio.ensure_future(inflight.run("k", work))
    await asyncio.sleep(0)
    second = asyncio.ensure_future(inflight.run("k", work))
    await asyncio.sleep(0)
    release.set()
    assert await first == await second == (200, {"sent": 1})
    assert calls == [1]
    assert len(inflight) == 0            # released: a later forward is a new send
    assert await inflight.run("k", work) == (200, {"sent": 2})


@pytest.mark.asyncio
async def test_a_failure_reaches_every_waiter_and_releases_the_key():
    inflight = InflightForwards()

    async def broken():
        await asyncio.sleep(0)
        raise RuntimeError("upload failed")

    results = await asyncio.gather(inflight.run("k", broken), inflight.run("k", broken),
                                   return_exceptions=True)
    assert all(isinstance(r, RuntimeError) for r in results)
    assert len(inflight) == 0


@pytest.mark.asyncio
async def test_different_keys_run_side_by_side():
    inflight, calls = InflightForwards(), []

    async def work(name):
        calls.append(name)
        await asyncio.sleep(0)
        return name

    assert await asyncio.gather(inflight.run("a", lambda: work("a")),
                                inflight.run("b", lambda: work("b"))) == ["a", "b"]
    assert sorted(calls) == ["a", "b"]


@pytest.mark.asyncio
async def test_a_waiter_that_goes_away_does_not_cancel_the_send():
    inflight, done = InflightForwards(), []
    release = asyncio.Event()

    async def work():
        await release.wait()
        done.append(True)
        return "sent"

    first = asyncio.ensure_future(inflight.run("k", work))
    await asyncio.sleep(0)
    first.cancel()
    release.set()
    await asyncio.sleep(0.01)
    assert done == [True]
