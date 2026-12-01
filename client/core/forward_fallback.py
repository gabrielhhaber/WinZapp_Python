"""What a forward sends about a text message, for an engine whose store may not
hold it.

The Neonize bridge forwards from its own store, which only has what it received
and decrypted itself: a message that arrived while the account was on another
engine, or that this device could not decrypt, is missing from it although
WinZapp shows it, and the forward of that one message was refused while its
neighbours went through. WinZapp has the text, so the forward carries it and
the bridge uses it only when its store misses (neonize_bridge/forwarding.py).
Text only: media needs the keys the store would have kept. WPPConnect ignores
the extra field.
"""

_WRAPPERS = ("ephemeralMessage", "viewOnceMessage", "viewOnceMessageV2",
             "documentWithCaptionMessage", "editedMessage")


def _text_of(message):
    if not isinstance(message, dict):
        return ""
    for wrapper in _WRAPPERS:
        inner = message.get(wrapper)
        if isinstance(inner, dict) and isinstance(inner.get("message"), dict):
            return _text_of(inner["message"])
    if isinstance(message.get("conversation"), str):
        return message["conversation"]
    extended = message.get("extendedTextMessage")
    if isinstance(extended, dict) and isinstance(extended.get("text"), str):
        return extended["text"]
    return ""


def forward_fallback(msg):
    """{"type": "chat", "body": text} for a text message, else None."""
    if not isinstance(msg, dict):
        return None
    body = _text_of(msg.get("message"))
    if not body.strip():
        return None
    return {"type": "chat", "body": body}
