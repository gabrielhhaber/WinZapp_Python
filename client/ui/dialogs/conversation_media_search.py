"""Search the same media records that the dialog can open or save."""
from core.utils import normalize_for_search


def search_media(mw, jid, messages, query):
    words = normalize_for_search(query, "nfd").split()
    if not words:
        return messages
    results = []
    contact = mw.chat_display_name(jid) if not jid.endswith("@g.us") else ""
    panel = getattr(mw, "conversations_panel", None)
    for message in messages:
        key = message.get("key") or {}
        sender = contact
        if key.get("fromMe"):
            sender = mw.self_reference_label()
        elif jid.endswith("@g.us") and key.get("participant") and panel is not None:
            sender = panel._get_participant_name(key["participant"], message, resolve_missing=False)
        body = (message.get("message") or {}).get(message.get("messageType"))
        if isinstance(body, dict):
            details = [body.get(key) for key in
                       ("text", "caption", "fileName", "title", "matchedText", "canonicalUrl")]
        else:
            details = [body]
        text = " ".join(s for s in (sender, *details) if isinstance(s, str))
        searchable = normalize_for_search(text, "nfd")
        if all(word in searchable for word in words):
            results.append(message)
    return results
