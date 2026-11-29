"""Foreign voice message translation helpers.

Pure core logic (no wxPython imports) following WinZapp privacy rules: never log
message text, file paths, contact names, or message identifiers.
"""

from __future__ import annotations

from core.ai_media.config import _view_once
from core.i18n import LANGUAGE_NAMES
from core.quote_recovery import RECOVERED_FROM_QUOTE
from core.text_translation import languages
from core.transcription import message_audio, stored as stored_transcription
from core.transcription.auto_queue import too_old


def is_translatable_voice(message) -> bool:
    """Whether *message* is a playable voice note or audio file eligible for translation."""
    if (not isinstance(message, dict) or message.get("isDeleted")
            or message.get(RECOVERED_FROM_QUOTE) or _view_once(message)):
        return False
    msg_type = message.get("messageType") or ""
    if msg_type == "audioMessage":
        return True
    if msg_type == "documentMessage":
        return message_audio.is_transcribable(message) and not message_audio.is_video(message)
    return False


def saved_voice_transcription(message, selection=None) -> tuple[str, str]:
    """Return ``(text, language)`` from the message's stored transcription, or ``('', '')``."""
    record = stored_transcription.saved_transcription(message, selection)
    if not isinstance(record, dict):
        return "", ""
    text = record.get("text")
    lang = record.get("language")
    return (text.strip() if isinstance(text, str) else "",
            lang.strip() if isinstance(lang, str) else "")


def _base_language_code(value: str) -> str:
    code = languages.language_code(value, LANGUAGE_NAMES) if value else None
    if code:
        return code.lower().split("-", 1)[0].split("_", 1)[0]
    raw = str(value or "").strip().lower()
    return raw.split("-", 1)[0].split("_", 1)[0] if raw else ""


def is_foreign_language(detected_language: str, target_language: str) -> bool:
    """Whether *detected_language* differs from *target_language* (True if unknown)."""
    detected = _base_language_code(detected_language)
    target = _base_language_code(target_language)
    if not detected or not target:
        return True
    return detected != target


def automatic_voice_candidate(message, config, *, now=None) -> bool:
    """Whether an incoming voice message is recent enough for automatic
    translation (the text path's age limit; ``automatic_candidate`` needs
    message text, which a voice note does not have)."""
    if (not is_translatable_voice(message) or (message.get("key") or {}).get("fromMe")
            or not message.get("messageTimestamp")):
        return False
    return not too_old(message, now=now, max_age=config.max_age_minutes * 60)
