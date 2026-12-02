"""Pictures and videos in an AI summary: which ones get described (pure, no wx).

A summary used to carry a picture or video as "[Image]" / "[Video]" unless the
person had already asked for its description. The summary now describes them
itself, with the providers the person already uses for that kind of media and
after the same consent, so a "summarize from here to the end" covers a chat
that holds pictures and videos after the first message.

Only what is decided here: which messages are worth a request, and how many.
The wx half (consent, progress window, requests) is
ui/conversation_panel/summary_visual.py. Nothing here logs.
"""

#: Pictures and videos described per summary (the newest ones). Every one is a
#: request to a provider, so the cost and the wait are bounded; older ones stay
#: markers and the result window says how many were left out.
MAX_VISUAL_DESCRIPTIONS = 10

#: Message type -> media kind. Stickers are left out on purpose: they are rarely
#: what a summary is about, and describing them would only spend requests.
VISUAL_KIND = {"imageMessage": "image", "videoMessage": "video"}


def visual_kind(msg) -> str:
    """"image", "video" or "" for a message a summary may describe."""
    return VISUAL_KIND.get(str((msg or {}).get("messageType") or ""), "")


def visual_to_describe(messages, has_description, can_describe, limit=MAX_VISUAL_DESCRIPTIONS):
    """(the messages to describe, oldest first; how many were left over the limit).

    ``has_description(msg)`` is true when the message already has a description
    to use (saved with it, or made earlier in this session); ``can_describe(msg)``
    when a provider is set up for its kind. The NEWEST ``limit`` pending ones
    are kept: the end of the chat is what a summary is read for.
    """
    pending = [msg for msg in messages
               if visual_kind(msg) and not has_description(msg) and can_describe(msg)]
    to_run = pending[-limit:] if limit > 0 else []
    return to_run, len(pending) - len(to_run)


def kinds_of(messages) -> list:
    """The distinct kinds in ``messages``, "image" before "video", for the
    consent questions (one per kind, as the AI window asks)."""
    found = {visual_kind(msg) for msg in messages}
    return [kind for kind in ("image", "video") if kind in found]
