"""Where a message record keeps the context of its reply.

The row of the message list and core/kept_context.py must read the same one: a
context whose quote is empty and has no ``stanzaId`` is still the one the row
shows, so the one to fill. (core/quote_recovery.py has a finder of its own with
other rules: it needs the id of the quoted message.) Pure, no wx.
"""

from core.utils import CONTEXT_SUB_KEYS


def reply_context(msg: dict):
    """The contextInfo of *msg* that holds a quote or a stanza id, wherever it
    sits in the record, or None. WPPConnect's API merges a text reply's into the
    top-level ``contextInfo``; an audio, image or video reply keeps it inside
    its own sub-message."""
    top_ctx = msg.get("contextInfo")
    if isinstance(top_ctx, dict) and ("quotedMessage" in top_ctx or top_ctx.get("stanzaId")):
        return top_ctx
    msg_obj = msg.get("message") or {}
    if not isinstance(msg_obj, dict):
        return None
    for sub_key in CONTEXT_SUB_KEYS:
        sub = msg_obj.get(sub_key)
        if isinstance(sub, dict):
            ctx = sub.get("contextInfo")
            if isinstance(ctx, dict) and ("quotedMessage" in ctx or ctx.get("stanzaId")):
                return ctx
    return None
