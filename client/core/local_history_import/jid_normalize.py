"""Pure JID normalization, alias matching, and safe path helpers."""

from __future__ import annotations

import hashlib
import os

from core.phone_variants import other_brazilian_mobile_jid
from core.utils import is_phone_like

_IGNORED_JIDS = frozenset({"status@broadcast", "call@s.whatsapp.net"})
_IGNORED_SUFFIXES = ("@broadcast", "@newsletter")
_ACCEPTED_SUFFIXES = ("@s.whatsapp.net", "@g.us", "@lid")
_BIDI_AND_FORMAT_CHARS = frozenset(
    "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"
)


def clean_imported_name(raw: str | None, *, is_group: bool = False) -> str:
    """Strip invisible bidi/format chars and drop phone-like private contact names."""
    if not raw or not isinstance(raw, str):
        return ""
    cleaned = "".join(ch for ch in raw if ch not in _BIDI_AND_FORMAT_CHARS).strip()
    if not cleaned:
        return ""
    if not is_group and is_phone_like(cleaned):
        return ""
    return cleaned


def normalize_jid(raw: str) -> str:
    """Return a canonical WinZapp JID, or empty string for unsupported JIDs."""
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if not cleaned or "@" not in cleaned:
        digits = "".join(ch for ch in cleaned if ch.isdigit())
        return f"{digits}@s.whatsapp.net" if len(digits) >= 5 else ""

    user_part, domain_part = cleaned.split("@", 1)
    domain = domain_part.strip().lower()
    user = user_part.strip()
    if not user or not domain:
        return ""

    if ":" in user:
        user = user.split(":", 1)[0]

    candidate = f"{user}@{domain}"
    if candidate in _IGNORED_JIDS or domain.endswith("broadcast") or candidate.endswith(_IGNORED_SUFFIXES):
        return ""

    if domain == "c.us":
        return f"{user}@s.whatsapp.net"
    if f"@{domain}" in _ACCEPTED_SUFFIXES:
        return candidate
    return ""


def resolve_chat_jid(
    raw_jid: str,
    existing_chats: set[str],
    lid_to_phone: dict[str, str],
) -> str:
    """Resolve *raw_jid* against existing account chats, LID maps, and BR variants."""
    jid = normalize_jid(raw_jid)
    if not jid:
        return ""

    if jid.endswith("@lid"):
        mapped = normalize_jid(lid_to_phone.get(jid, ""))
        if mapped:
            if mapped in existing_chats or jid not in existing_chats:
                jid = mapped

    if jid in existing_chats:
        return jid

    variant = other_brazilian_mobile_jid(jid)
    if variant and variant in existing_chats:
        return variant

    if jid.endswith("@s.whatsapp.net"):
        candidates = {jid}
        if variant:
            candidates.add(variant)
        for lid, phone in lid_to_phone.items():
            nlid = normalize_jid(lid)
            nphone = normalize_jid(phone)
            if nlid.endswith("@lid") and nphone in candidates and nlid in existing_chats:
                return nlid

    return jid


def resolve_storage_jid(
    resolved_jid: str,
    existing_chats: set[str],
    existing_msg_jids: set[str],
    lid_to_phone: dict[str, str],
) -> str:
    """Choose the ``messages.remote_jid`` for an imported chat.

    WinZapp normalizes one-to-one chats and ``messages`` rows to the canonical
    ``@s.whatsapp.net`` JID whenever known (``_merge_lid_into_phone``). Only
    fall back to ``@lid`` when neither phone variant exists in ``chats`` or
    ``messages`` yet while the mapped ``@lid`` already does.
    """
    base = normalize_jid(resolved_jid)
    if not base or base.endswith("@lid") or base.endswith("@g.us"):
        return base

    if base in existing_chats or base in existing_msg_jids:
        return base

    variant = other_brazilian_mobile_jid(base)
    if variant and (variant in existing_chats or variant in existing_msg_jids):
        return variant

    candidates = {base}
    if variant:
        candidates.add(variant)

    fallback_lid = ""
    for lid, phone in lid_to_phone.items():
        nlid = normalize_jid(lid)
        nphone = normalize_jid(phone)
        if not nlid.endswith("@lid") or nphone not in candidates:
            continue
        if nlid in existing_msg_jids:
            return nlid
        if not fallback_lid and nlid in existing_chats:
            fallback_lid = nlid
    return fallback_lid or base


def chat_aliases(
    jid: str,
    lid_to_phone: dict[str, str],
) -> set[str]:
    """Every JID under which the same chat may already be stored.

    The chat's own JID, its phone/LID counterpart from *lid_to_phone* and the
    other Brazilian 8/9-digit form of each, so a message imported under one
    form is recognised when the account already holds it under another.
    """
    base = normalize_jid(jid)
    if not base:
        return set()
    forms = {base}
    for lid, phone in lid_to_phone.items():
        nlid, nphone = normalize_jid(lid), normalize_jid(phone)
        if base in (nlid, nphone) and nlid and nphone:
            forms.update((nlid, nphone))
    for form in list(forms):
        variant = other_brazilian_mobile_jid(form)
        if variant:
            forms.add(variant)
    return forms


def deterministic_message_id(
    chat_jid: str,
    timestamp: int,
    from_me: bool,
    participant: str,
    content_sig: str,
    seq: int = 0,
) -> str:
    """Build a stable synthetic message ID when the source provides none."""
    payload = "|".join([
        chat_jid,
        str(int(timestamp)),
        "1" if from_me else "0",
        participant,
        content_sig,
        str(int(seq)),
    ])
    digest = hashlib.sha256(payload.encode("utf-8", errors="replace")).hexdigest()
    return f"LOCALIMP_{digest[:24].upper()}"


def safe_subpath(root_dir: str, relative_path: str) -> str:
    """Resolve *relative_path* strictly inside *root_dir*, or return empty string."""
    if not root_dir or not relative_path:
        return ""
    cleaned = relative_path.replace("\\", "/").lstrip("/")
    if not cleaned:
        return ""
    root_real = os.path.realpath(root_dir)
    candidate = os.path.realpath(os.path.join(root_real, *cleaned.split("/")))
    try:
        if os.path.commonpath([root_real, candidate]) != root_real:
            return ""
    except ValueError:
        return ""
    return candidate if os.path.isfile(candidate) else ""
