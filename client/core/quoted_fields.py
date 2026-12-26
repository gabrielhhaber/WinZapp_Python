"""What a WPPConnect message says about the one it answers.

The top level (quotedStanzaID, quotedParticipant) is the most reliable; the
quoted message itself, which arrives as quotedMsg or as quotedMsgObj, fills in
what the top level left out.
"""

from core.message_ids import bare_id


def fill_quote(quoted: dict, stanza_id, participant, body, clean_jid) -> tuple:
    """(stanza id, participant jid, body) with what is still empty taken from
    *quoted*. *clean_jid* is WebSocketClient._clean_jid."""
    if not body:
        body = (
            quoted.get("body")
            or quoted.get("caption")
            or quoted.get("conversation")
            or (quoted.get("extendedTextMessage") or {}).get("text")
            or ""
        )
    if not stanza_id:
        quoted_id = quoted.get("id")
        if isinstance(quoted_id, dict):
            quoted_id = quoted_id.get("_serialized", "")
        if quoted_id:
            stanza_id = bare_id(quoted_id)
    if not participant:
        author = quoted.get("author") or (quoted.get("sender") or {}).get("id") or ""
        if author:
            # author (and .sender.id) can be a raw WPPConnect Wid object
            # ({"server":..., "user":..., "_serialized":...}) rather than a
            # plain string, which clean_jid accounts for. Calling .replace()
            # directly here raised AttributeError, which
            # _normalize_wpp_message's only caller swallowed with a bare
            # `except Exception: print(...)` — silently dropping the entire
            # live message, not just its quote.
            participant = clean_jid(author)
    return stanza_id, participant, body
