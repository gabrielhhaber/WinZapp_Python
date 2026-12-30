"""The part of a message record's fingerprint that is not its body, and where
a reply's context sits in the record.

``_messages_signature()`` (list_refresh.py) decides whether the open list has
to be written again. It used to fingerprint the body and the status but not the
rest of what a row reads: the quote a reply carries, the "Forwarded" mark, the
comment count and the label. A record replaced with a copy that had gained or
lost one of them (a sync, a recovered quote) left the old row on screen until
the chat was opened again.

Pure, no wx.
"""

from core.message_labels import LABEL_FIELD, message_label
from core.reply_context import reply_context  # noqa: F401 (re-exported: the list code and tests import it from here)
from core.utils import CONTEXT_SUB_KEYS, quoted_message_text


#: What a row reads of a message with no reply, not forwarded, no comments and
#: no label: nearly every message, so one shared tuple (and no allocation).
_PLAIN = ("", "", (), False, 0, "")
_SUB_RANK = {key: rank for rank, key in enumerate(CONTEXT_SUB_KEYS)}
_SUB_KEYS = frozenset(CONTEXT_SUB_KEYS)


def _holds_quote(ctx) -> bool:
    return "quotedMessage" in ctx or bool(ctx.get("stanzaId"))


def row_context_signature(msg: dict) -> tuple:
    """What the row reads of *msg* besides its body, its status and its marks:
    the reply it answers, whether it was forwarded, the comment count and the
    label. Equal tuples mean the same words in the row.

    One pass over the record answers both questions the row asks of its
    context (reply_context() and is_message_forwarded()). It runs for every
    message on every background refresh, so the usual message, which has none
    of them, costs a few lookups: no sorting, no string building. No cache: the
    records are plain dicts that many paths change in place, so nothing but a
    new reading can tell this one is still right.
    """
    ctx = msg.get("contextInfo")
    forwarded = False
    if isinstance(ctx, dict):
        forwarded = bool(ctx.get("isForwarded"))
        if not _holds_quote(ctx):
            ctx = None
    else:
        ctx = None
    from_top = ctx is not None
    best = len(CONTEXT_SUB_KEYS)
    body = msg.get("message")
    # A text message holds only its words: nothing to look into.
    if isinstance(body, dict) and not _SUB_KEYS.isdisjoint(body):
        for key, sub in body.items():
            rank = _SUB_RANK.get(key)
            if rank is None or not isinstance(sub, dict):
                continue
            sub_ctx = sub.get("contextInfo")
            if not isinstance(sub_ctx, dict):
                continue
            forwarded = forwarded or bool(sub_ctx.get("isForwarded"))
            # The first of CONTEXT_SUB_KEYS wins, as in reply_context().
            if not from_top and rank < best and _holds_quote(sub_ctx):
                ctx, best = sub_ctx, rank
    replies = msg.get("replyCount") or 0
    label = message_label(msg) if LABEL_FIELD in msg else ""
    if ctx is None:
        if not (forwarded or replies or label):
            return _PLAIN
        return ("", "", (), forwarded, replies, label)
    quote = ()
    quoted = ctx.get("quotedMessage")
    if isinstance(quoted, dict):
        # The text and which kinds of message it was: a quoted photo reads
        # as its label, not as text, and its record carries no text at all.
        quote = (tuple(sorted(str(k) for k in quoted)), quoted_message_text(quoted),
                 quoted.get("text") or "", str(quoted.get("type") or ""),
                 tuple(quoted.get("mentionedJid") or quoted.get("mentionedJidList") or ()))
    return (ctx.get("stanzaId") or "", ctx.get("participant") or "", quote, forwarded,
            replies, label)
