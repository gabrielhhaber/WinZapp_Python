"""One forward at a time per (account, destination, messages, options).

The client's forward_message gives up after 20 s (120 s for a media) and posts
the same forward again. aiohttp keeps running the first request (handler_cancellation is off),
so before a channel post's media was re-uploaded on the way out -- a download,
an ffmpeg thumbnail and an upload, easily past 20 s -- the retry sent a second
copy. The WPPConnect route dedupes the same way in the page
(window.__winzappForwardInflight, docs/traps/send-contract.md): a request whose
key is already running awaits the first one's answer and never sends; the key
is released when the first one ends, failed or not, so a deliberate later
forward of the same message is a new send.
"""

import asyncio


def forward_key(account, destination, ids, keep_voice, keep_preview):
    """What makes two forward requests the same forward. keepVoice and the
    link preview are part of it, as on the WPPConnect side: a kept voice and
    a plain forward of the same message are two sends."""
    return (str(account), str(destination), tuple(str(i) for i in ids),
            bool(keep_voice), bool(keep_preview))


class InflightForwards:
    def __init__(self):
        self._running = {}

    def __len__(self):
        return len(self._running)

    async def run(self, key, work):
        """The answer of `work()` (a coroutine function), run once per key at
        a time: overlapping calls with the same key share the first call's
        answer, or its exception, and never call `work` themselves."""
        task = self._running.get(key)
        if task is None:
            task = asyncio.ensure_future(work())
            self._running[key] = task

            def release(done, key=key):
                if self._running.get(key) is done:
                    del self._running[key]
            task.add_done_callback(release)
        # shield: a caller that goes away must not cancel the send the
        # others are waiting on
        return await asyncio.shield(task)
