"""Saying that a chat deleted or cleared here was not deleted on the phone.

The change is made in WinZapp first and sent to the phone afterwards, on a
worker. When that request failed only the log knew: the user found the chat
still on the phone and had no way to tell why (#1185).
"""
import time

#: Deleting twenty chats offline fails twenty times: said once per this many
#: seconds, in words that hold for one chat or many.
QUIET_SECONDS = 10


def announce_phone_removal_failed(window, now=None):
    """GUI thread: speak it, unless it was just said."""
    now = time.monotonic() if now is None else now
    last = getattr(window, "_phone_removal_failed_at", None)
    if last is not None and now - last < QUIET_SECONDS:
        return
    window._phone_removal_failed_at = now
    # Not interrupting: "Chat deleted" is still being read.
    window.output(window.i18n.t("phone_removal_failed"), interrupt=False)
