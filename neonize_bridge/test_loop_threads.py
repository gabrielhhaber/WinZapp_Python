"""A route's blocking call leaves the event loop free (loop_threads.py)."""
import asyncio
import threading

import pytest

from loop_threads import in_thread


def test_the_call_runs_off_the_loop_and_its_answer_comes_back():
    async def main():
        return threading.get_ident(), await in_thread(lambda a, b: (threading.get_ident(), a + b), 1, 2)
    loop_thread, (worker, total) = asyncio.run(main())
    assert worker != loop_thread and total == 3


def test_what_the_call_raises_reaches_the_route():
    def boom():
        raise LookupError("gone")
    with pytest.raises(LookupError):
        asyncio.run(in_thread(boom))
