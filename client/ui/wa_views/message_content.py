"""What a message bubble shows, from the parts its native row is made of.
No wx: the panel is asked, nothing is drawn."""

from __future__ import annotations

import logging
from dataclasses import replace

from core.message_stage import message_stage
from ui.conversation_panel.message_rendering import message_row_parts
from ui.conversation_panel.typing_row import message_row_count
from ui.wa_views.bubble_layout import Content, tame

#: Written out next to the time: their tick alone would be easy to miss.
_STAGES_IN_WORDS = ("failed", "unconfirmed", "played", "delete_pending", "delete_requested")


def content_from_parts(parts, kind, stage="", group=False, chosen=False) -> Content:
    """The bubble of one message. The sender only shows where it tells people
    apart, in a group, and never when the row itself leaves it out."""
    def joined(*names, by=" · "):
        return by.join(text for text in (str(parts.get(name) or "").strip(" ,") for name in names) if text)

    quote = joined("replying_to", "quoted_text", by="\n")
    counts = parts.get("reaction_counts") or {}
    meta = [joined("edited"), "★" if parts.get("starred_prefix") or parts.get("starred_suffix") else "",
            str(parts.get("time") or "")]
    if stage in _STAGES_IN_WORDS:
        meta.append(joined("status"))
    return Content(
        kind=kind, body=str(parts.get("body") or ""),
        sender=str(parts.get("sender") or "") if group and kind == "in" and not parts.get("hide_sender") else "",
        lead=joined("pinned", "forwarded_prefix", "forwarded_suffix"), quote=quote,
        notes=joined("comments", "label", "upload"),
        meta=" · ".join(text for text in meta if text), stage=stage if kind == "out" else "",
        reactions=" ".join(f"{emoji} {count}" if count > 1 else emoji for emoji, count in counts.items()),
        chosen=chosen)


def message_at(panel, index):
    """The message of row *index*, None for a row that is not one (someone is
    typing) or while the list and its messages do not match."""
    messages = getattr(panel, "_sorted_messages", None) or []
    if index < len(messages) == message_row_count(panel):
        return messages[index]
    return None


def row_content(panel, index, native_text) -> Content:
    """The bubble of row *index*; a notice in the middle for anything that is
    not a message, or that could not be read."""
    content = _row_content(panel, index, native_text)
    return replace(content, **{name: tame(getattr(content, name)) for name in _TEXTS})


_TEXTS = ("body", "sender", "lead", "quote", "notes", "meta", "reactions")


def _row_content(panel, index, native_text) -> Content:
    message = message_at(panel, index)
    if message is None:
        return Content("pill", body=native_text)
    try:
        if panel._is_separator(message) or message.get("_type") == "empty_placeholder" \
                or panel._is_system_event(message):
            return Content("pill", body=panel._render_message_line(message, index=index, standalone=True))
        parts, _time = message_row_parts(panel, message, index, len(panel._sorted_messages))
        key = message.get("key") or {}
        jid = (getattr(panel, "conversation", None) or {}).get("remoteJid", "")
        return content_from_parts(
            parts, "out" if key.get("fromMe") else "in",
            stage=message_stage(message, lambda: panel._receipts_are_meaningless(None)),
            group=jid.endswith("@g.us"),
            chosen=bool(key.get("id")) and key["id"] in getattr(panel, "selected_messages", ()))
    except Exception as exc:
        logging.debug("[wa_views] message not read: %s", type(exc).__name__)
        return Content("pill", body=native_text)
