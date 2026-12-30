"""What a second copy of a message must not take away from the first.

A link preview and the quote of a reply are fixed for the life of a message:
WhatsApp has no way to remove either from one already sent. Yet a copy of the
same message can arrive without them: the history fetch of a quote whose
original WhatsApp Web has not loaded (its text comes back empty), a copy
delivered before the preview was resolved. The sync replaces the stored
records with the server's copies, and a live redelivery was dropped as a
duplicate, so the row lost its preview or its excerpt, or never gained one.

``fill_missing_context(target, source)`` copies from one copy into the other
only what the target lacks: the preview only when both say the same words.
``carry_over_known_context()`` is its sync form, shaped like
``carry_over_edited_marker()``. It sees only the records in memory, the newest
of each chat, so ``DatabaseManager._apply_known_local_fields()`` applies the
same rule to the stored row of every copy ``may_lack_context()`` finds
incomplete. A text copy that names no quoted message at all is one of them there
only when it is an edit: nothing in it says that it answers one, and asking for
every text would read the stored row of every message of every sync. Pure, no wx.

Authority. A second copy is either an INCOMPLETE REDELIVERY (the same id and
words, fewer fields: a history copy, a copy before the preview resolved) or an
AUTHORITATIVE CHANGE (an edit, a revoke). Only the first is completed here:
- other words (an edit, also one that removes the link) take no preview: the
  edit replaces the message and what it does not restate is gone. They take the
  quote, live and in a sync alike: an edit never changes what a message answers;
- a copy WhatsApp marks edited that the other is not marked as is an edit, so
  the other's preview may be that of the text before it: not restored;
- a revoked record, or one being deleted for everyone, takes and gives nothing;
- a preview is not restored to words that name no link;
- a same-words copy WITHOUT a preview never removes the stored one: this module
  only adds, and the same words are an incomplete copy until proved otherwise.
"""

import copy
import re

from core.link_preview import preview_fields
from core.reply_context import reply_context as _context_of
from core.utils import quoted_message_text

_PREVIEW_KEYS = ("title", "description", "canonicalUrl", "matchedText")
# Something a link preview can be about: an address, or a name with a domain (in
# any script). Read from the dot, with a fixed number of characters on each side:
# this runs over whole pages of a chat on the database thread, and an expression
# that reads the name before the dot goes over "a-a-a-..." again from each letter.
_LINKISH = re.compile(r"https?://|www\.|(?<=\w)\.[^\W\d_]{2}", re.IGNORECASE)
# A quote that holds only these says nothing the row can read.
_QUOTE_TEXT_KEYS = frozenset({"conversation", "text", "caption", "body",
                              "mentionedJid", "mentionedJidList"})
_QUOTE_KEYS = ("stanzaId", "participant", "quotedMessage", "remoteJid")


def _text_and_holder(msg):
    """(words, the extendedTextMessage dict or None) of a text record, or
    (None, None) for any other kind."""
    body = msg.get("message") if isinstance(msg, dict) else None
    if not isinstance(body, dict):
        return None, None
    ext = body.get("extendedTextMessage")
    if isinstance(ext, dict):
        return ext.get("text") or "", ext
    if "conversation" in body:
        return body.get("conversation") or "", None
    return None, None


def _withdrawn(msg) -> bool:
    """A revoked record (a protocol message), or one being deleted for everyone."""
    return msg.get("messageType") == "protocolMessage" or bool(msg.get("_delete_requested"))


def _names_a_link(text) -> bool:
    """Whether the words name something a preview can be of. The address of the
    preview is no test: it is the page's own (``canonicalUrl``), which may be
    another site than the one typed."""
    return ("." in text or "://" in text) and bool(_LINKISH.search(text))


def _has_content(quoted) -> bool:
    """Whether a stored quote says anything: words, or the kind of message
    that was quoted."""
    return isinstance(quoted, dict) and bool(
        quoted_message_text(quoted) or any(k not in _QUOTE_TEXT_KEYS for k in quoted))


def _extend_plain_text(target, text) -> dict:
    """Turn a plain `conversation` into the extended text a preview or a quote
    rides on, in place: the other keys of the message (the reply-audio key, set
    by take_reply_audio/replace_message) must survive."""
    body = target["message"]
    body.pop("conversation", None)
    body["extendedTextMessage"] = {"text": text}
    target["messageType"] = "extendedTextMessage"
    return body["extendedTextMessage"]


def _fill_preview(target, source) -> bool:
    text, holder = _text_and_holder(target)
    source_text, source_holder = _text_and_holder(source)
    if text is None or text != source_text or not source_holder:
        return False
    if preview_fields(holder):
        return False
    preview = preview_fields(source_holder)
    if not preview:
        return False
    # An edit WhatsApp marks on this copy and not on the other: the other's
    # preview may be that of the words before it.
    if target.get("_edited") and not source.get("_edited"):
        return False
    if not _names_a_link(text):
        return False
    if holder is None:
        # A plain conversation becomes the extended text a preview rides on.
        holder = _extend_plain_text(target, text)
    holder.update({k: source_holder[k] for k in _PREVIEW_KEYS if source_holder.get(k)})
    return True


def fill_missing_quote(target, source) -> bool:
    """Give the text record *target* the quote *source* has and it lacks (an
    empty one, or none). Never replaces words, never takes the quote of another
    message. True when *target* changed."""
    ctx = _context_of(source)
    quoted = (ctx or {}).get("quotedMessage")
    if not _has_content(quoted):
        return False
    own = _context_of(target)
    if own is not None:
        if own.get("stanzaId") and own["stanzaId"] != ctx.get("stanzaId"):
            return False
        if _has_content(own.get("quotedMessage")):
            return False
        own["quotedMessage"] = copy.deepcopy(quoted)
        # A context with no stanzaId names no message yet: take the source's ids.
        own.update({k: copy.deepcopy(ctx[k]) for k in _QUOTE_KEYS if ctx.get(k) and not own.get(k)})
        return True
    # No quote at all in the target: only a text record has an obvious place
    # for one (the nested contextInfo, as the websocket normalizer stores it).
    text, holder = _text_and_holder(target)
    if text is None:
        return False
    if holder is None:
        holder = _extend_plain_text(target, text)
    # Beside what the target's own context holds (its mentions, "forwarded").
    own = holder.get("contextInfo")
    if not isinstance(own, dict):
        own = holder["contextInfo"] = {}
    own.update({k: copy.deepcopy(ctx[k]) for k in _QUOTE_KEYS if ctx.get(k) and not own.get(k)})
    return True


def fill_missing_context(target, source) -> bool:
    """Give *target* the link preview and the quote *source* has and it lacks.

    For two copies of one text message (the quote only, when the words differ),
    or, the quote only, of one voice message, photo, sticker... of the same kind
    answering the same message; nothing the target already says is replaced, and a
    quote of another message is never taken. True when *target* changed."""
    if not isinstance(target, dict) or not isinstance(source, dict):
        return False
    if (target.get("key") or {}).get("id") != (source.get("key") or {}).get("id"):
        return False
    if _withdrawn(target) or _withdrawn(source):
        return False
    text, source_text = _text_and_holder(target)[0], _text_and_holder(source)[0]
    if text is None and source_text is None:
        return _same_media_reply(target, source) and fill_missing_quote(target, source)
    if text is None or source_text is None:
        return False
    changed = _fill_preview(target, source)
    return fill_missing_quote(target, source) or changed


def _same_media_reply(target, source) -> bool:
    """Whether two copies without a text are the same kind of message and both
    name the same message as the one they answer."""
    own = (_context_of(target) or {}).get("stanzaId")
    return bool(own and own == (_context_of(source) or {}).get("stanzaId")
                and target.get("messageType") == source.get("messageType"))


def may_lack_context(msg) -> bool:
    """Whether this copy, seen alone, may be an incomplete one: it answers a
    message and says nothing of it, it is an edit that names no message it answers,
    or it names a link and has no preview."""
    if not isinstance(msg, dict) or _withdrawn(msg):
        return False
    ctx = _context_of(msg)
    if ctx is not None and not _has_content(ctx.get("quotedMessage")):
        return True
    text, holder = _text_and_holder(msg)
    if text and ctx is None and msg.get("_edited"):
        return True
    return bool(text) and not preview_fields(holder) and _names_a_link(text)


def carry_over_known_context(new_msgs, old_msgs) -> int:
    """fill_missing_context() for each copy in *new_msgs* from the stored copy
    of the same id in *old_msgs*. Returns how many changed.

    The sync replaces a chat's records with the server's copies, so a preview
    or an excerpt the server copy does not restate would vanish with it."""
    known = {}
    for m in old_msgs or ():
        if isinstance(m, dict) and (m.get("key") or {}).get("id"):
            known[m["key"]["id"]] = m
    carried = 0
    for m in new_msgs or ():
        if isinstance(m, dict) and fill_missing_context(m, known.get((m.get("key") or {}).get("id"))):
            carried += 1
    return carried
