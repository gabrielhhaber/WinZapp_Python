"""WhatsApp star observations and the explicit transition from local stars.

An old local star survives a remote False until the user explicitly syncs or
removes it. Missing remote metadata is unknown, never an unstar instruction.
"""

import time

from core.message_labels import LABEL_FIELD, carry_label

STAR_FIELDS = ("starred", "_star_remote", "_star_local", "_star_observed_at")


def remote_star_state(raw, observed_at=None):
    value = raw.get("star") if isinstance(raw, dict) else None
    if not isinstance(value, bool):
        return {}
    return {"starred": value, "_star_remote": value,
            "_star_observed_at": observed_at or time.time_ns()}


def is_local_star(message):
    return bool(message.get("_star_local") or (
        message.get("starred") and "_star_remote" not in message))


def merge_star_state(incoming, stored):
    """Merge only star metadata (and keep the user's own label, which has the
    same rule: stored unless incoming says something); leave the incoming
    content/identity intact."""
    return carry_label(_merge_star_fields(incoming, stored), incoming, stored)


def _merge_star_fields(incoming, stored):
    result = dict(incoming)
    if ("_star_remote" not in incoming and "_star_remote" not in stored
            and incoming.get("_star_local") is False):
        return result  # an old local star removed by the user (local_unstar_state)
    local = incoming.get("_star_local", is_local_star(stored))
    source = incoming
    if ("_star_remote" not in incoming or
            stored.get("_star_observed_at", 0) > incoming.get("_star_observed_at", 0)):
        source = stored
        local = is_local_star(stored)
    if "_star_remote" in source:
        result.update({key: source[key] for key in STAR_FIELDS if key in source})
        result["_star_local"] = bool(local)
        result["starred"] = bool(local or source["_star_remote"])
    elif is_local_star(stored):
        result["starred"] = True
    return result


def carry_over_stars(messages, stored):
    by_id = {(m.get("key") or {}).get("id"): m for m in stored}
    for message in messages:
        previous = by_id.get((message.get("key") or {}).get("id"))
        if previous:
            merged = merge_star_state(message, previous)
            message.update({k: merged[k] for k in STAR_FIELDS if k in merged})
            if LABEL_FIELD in merged:
                message[LABEL_FIELD] = merged[LABEL_FIELD]


def local_unstar_state(message):
    """Remove an old local star that WhatsApp could not confirm either way.

    It claims nothing about WhatsApp: if the message is starred there, the
    next read with star=true stars it again. A star WhatsApp is known to hold
    is only removed by a confirmed unstar.
    """
    if message.get("_star_remote") is True or not is_local_star(message):
        return {}
    return {"_star_local": False, "starred": False}


def confirmed_star_state(star):
    return {**remote_star_state({"star": star}), "_star_local": False}


def stamp_star_snapshot(messages, started):
    """A read started before a confirmation cannot undo that confirmation."""
    for message in messages:
        if "_star_observed_at" in message:
            message["_star_observed_at"] = min(message["_star_observed_at"], started)


def apply_star_fields(messages, merged):
    """Copy merged star fields onto the same dicts, keeping their identity.

    Pending local sends are shared with _outgoing_virtual_messages and the
    panel rows; replacing them with copies would let an echo stamp the wrong
    copy.
    """
    for message, result in zip(messages, merged):
        message.update({k: result[k] for k in STAR_FIELDS if k in result})
        if LABEL_FIELD in result:
            message[LABEL_FIELD] = result[LABEL_FIELD]
    return messages


def _canonical_jid(jid):
    jid = str(jid or "").strip()
    return jid[:-len("@c.us")] + "@s.whatsapp.net" if jid.endswith("@c.us") else jid


def _id_parts(raw_id):
    if isinstance(raw_id, dict):
        remote = raw_id.get("remote")
        if isinstance(remote, dict):
            remote = remote.get("_serialized")
        return str(raw_id.get("fromMe")).lower(), _canonical_jid(remote), raw_id.get("id")
    parts = str(raw_id or "").split("_")
    if len(parts) < 3:
        return None
    return parts[0].lower(), _canonical_jid(parts[1]), parts[2]


def is_same_message(raw_id, expected, chat_aliases):
    """The read returned our message: same id and direction, same chat.

    The chat may come back as its @lid or its phone form; any other chat or
    direction is a different message.
    """
    got, want = _id_parts(raw_id), _id_parts(expected)
    if not got or not want or not got[2] or got[0] != want[0] or got[2] != want[2]:
        return False
    return got[1] in {_canonical_jid(j) for j in chat_aliases if j}


def read_star_matches(raw, star):
    """A missing `star` means never starred, which satisfies an unstar only."""
    if "star" not in raw:
        return not star
    return isinstance(raw["star"], bool) and raw["star"] is bool(star)


def apply_remote_star(existing, incoming):
    if "_star_remote" not in incoming:
        return False
    merged = merge_star_state(incoming, existing)
    changed = any(existing.get(k) != merged.get(k) for k in STAR_FIELDS if k != "_star_observed_at")
    existing.update({k: merged[k] for k in STAR_FIELDS if k in merged})
    return changed
