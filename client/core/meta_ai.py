"""Meta AI chat helpers: which JIDs are the assistant, and its terms state.

WhatsApp refuses every message to Meta AI (the send comes back ``ack=-1``,
``ackErrorCode 488``) until the account has accepted Meta AI's own terms of
service (user notice 20250502). WhatsApp Web's own send function fails the
same way, so this is not a send bug -- the user has to accept first. Measured
over CDP on a live session, 2026-09-25: ``TosManager.getState('20250502')``
was ``NOT_ACCEPTED`` on the account that got the 488.
"""

import re

# Meta AI's terms of service, the page WhatsApp's own prompt links to.
META_AI_TERMS_URL = "https://www.facebook.com/legal/ai-terms"

STATE_ACCEPTED = "accepted"
STATE_NOT_ACCEPTED = "not_accepted"
STATE_UNKNOWN = "unknown"

# WhatsApp's assistant is the phone-number account 13135550002 (its chat is
# still keyed that way in the store, though messages to it are addressed to
# 867051314767696@bot). The whole 1313555000x block is reserved for WhatsApp's
# own bots, which is also how WhatsApp Web's Wid.isBot() recognises them.
_META_AI_USER = re.compile(r"^1313555000\d$")


def is_meta_ai_jid(jid) -> bool:
    """Whether *jid* is a chat with WhatsApp's Meta AI assistant (or another
    WhatsApp bot, which shares its terms: any @bot address counts)."""
    if not isinstance(jid, str) or "@" not in jid:
        return False
    user, server = jid.split("@", 1)
    user = user.split(":", 1)[0]
    if server == "bot":
        return True
    return server in ("s.whatsapp.net", "c.us") and bool(_META_AI_USER.match(user))


def is_meta_ai_phone_jid(jid) -> bool:
    """Whether *jid* is the assistant's phone-number account (1313555000x)."""
    return is_meta_ai_jid(jid) and not str(jid).endswith("@bot")


def collapse_meta_ai_rows(rows):
    """Drop the duplicate Meta AI row from a list of ``(name, jid, chat)``.

    WhatsApp knows the assistant under two addresses: its phone-number account
    (``13135550002@c.us``) and its bot address (``867051314767696@bot``). They
    share no digits, so the person-based dedup key keeps both and the new
    conversation picker listed "Meta AI" twice, one of them a dead end. The
    phone-form rows go when a ``@bot`` row exists (it is the real chat);
    several phone-form rows and any number of different ``@bot`` rows (other
    WhatsApp bots) are left alone, except that only one phone-form row stays.
    """
    phone_rows = [row for row in rows if is_meta_ai_phone_jid(row[1])]
    if not phone_rows:
        return list(rows)
    has_bot = any(str(row[1]).endswith("@bot") for row in rows)
    keep = None if has_bot else phone_rows[0]
    return [row for row in rows if row[1] is None or not is_meta_ai_phone_jid(row[1]) or row is keep]


def terms_state(body) -> str:
    """Read the Node ``/meta-ai-terms`` response.

    Anything that is not an explicit "not accepted" answer counts as unknown or
    accepted, so a probe that fails never blocks a send that might have worked.
    """
    result = body.get("response") if isinstance(body, dict) else None
    state = str((result or {}).get("state") or "").upper()
    if state == "ACCEPTED":
        return STATE_ACCEPTED
    if state == "NOT_ACCEPTED":
        return STATE_NOT_ACCEPTED
    return STATE_UNKNOWN


def _strip_markdown(text: str) -> str:
    """The unified layout's markdown as plain text (bold, code, headings)."""
    text = re.sub(r"(\*\*|__|`)", "", text)
    return re.sub(r"(?m)^#{1,6}\s+", "", text)


def rich_response_text(wpp_msg) -> str:
    """The text of one of Meta AI's replies.

    A reply is not a ``chat`` message: it arrives as ``type: "rich_response"``
    with no ``body``, and its words live in ``richResponse.fragments`` (one
    ``{"type": "Text", "text": ...}`` per block) and, in the newer layout, in
    ``unifiedResponse.sections[].view_model.primitive.text`` (markdown).
    Measured over CDP on 2026-09-25 -- WPPConnect's serializer
    (WAPI.getMessageById) carries both, and without this the reply showed as a
    row with only the sender's name and the time.

    The longer of the two wins (fragments are plain text, the unified layout is
    markdown); the shorter one is the reply still streaming. A reply with neither (an
    image-only answer, say) gives "" and is left to the caller.
    """
    if not isinstance(wpp_msg, dict):
        return ""
    rich = wpp_msg.get("richResponse")
    fragments = rich.get("fragments") if isinstance(rich, dict) else None
    texts = [
        fragment["text"].strip()
        for fragment in fragments or ()
        if isinstance(fragment, dict) and isinstance(fragment.get("text"), str)
        and fragment["text"].strip()
    ]
    fragment_text = "\n\n".join(texts)
    unified = wpp_msg.get("unifiedResponse")
    sections = unified.get("sections") if isinstance(unified, dict) else None
    unified_texts = []
    for section in sections or ():
        model = section.get("view_model") if isinstance(section, dict) else None
        primitive = model.get("primitive") if isinstance(model, dict) else None
        text = primitive.get("text") if isinstance(primitive, dict) else None
        if isinstance(text, str) and text.strip():
            unified_texts.append(text.strip())
    unified_text = _strip_markdown("\n\n".join(unified_texts))
    # Issue #1122: the fragments can hold only the words streamed so far while
    # the unified layout already has the whole reply, so the fuller one wins.
    # Compared after the markup is gone, so a finished reply with bold or
    # headings keeps its plain fragments instead of showing asterisks.
    return unified_text if len(unified_text) > len(fragment_text) else fragment_text


#: Set on a record that arrived as a Meta AI "rich_response" -- also in a chat
#: that is not 1313555000x (a persona's own chat, e.g. one named "Muse").
RICH_REPLY_FLAG = "_rich_reply"

# Meta AI streams a reply: the message is stored with the first words and the
# rest arrives as bot edits that WPPConnect's edit event does not always carry
# (issue #1122: a reply read "...la hora que" and stopped). Re-reading the
# message from WhatsApp Web's own store at these delays (seconds after the
# reply arrived) picks up the finished text.
REPLY_REFRESH_DELAYS = (2, 3, 5, 8, 12, 20)


def shows_edited_marker(msg) -> bool:
    """Whether *msg* reads ", Editada".

    Meta AI's streamed words are bot edits of its own reply, not an edit a
    person made, so a message in the assistant's chat never reads edited.
    """
    if not isinstance(msg, dict) or not msg.get("_edited") or msg.get(RICH_REPLY_FLAG):
        return False
    return not is_meta_ai_jid((msg.get("key") or {}).get("remoteJid"))


def fuller_reply(stored_text, fetched_text) -> bool:
    """Whether *fetched_text* is a newer state of the reply *stored_text*.

    A streamed reply only grows; an empty or identical text is not an update.
    """
    if not isinstance(fetched_text, str) or not fetched_text.strip():
        return False
    return fetched_text != (stored_text or "")
