"""Maintain reciprocal phone and LID aliases."""
from core.jid_alias_guard import lid_phone_pair_allowed, retire_cross_self_aliases


def link_alias(owner, lid, phone, *, from_history=False):
    """Install a validated pair under the caller's mapping lock.

    Only retire a displaced link if it still points back to this endpoint.
    """
    if not hasattr(owner, "_lid_to_phone"):
        owner._lid_to_phone = {}
    if not hasattr(owner, "_phone_to_lid"):
        owner._phone_to_lid = {}
    forward, reverse = owner._lid_to_phone, owner._phone_to_lid
    old_phone, old_lid = forward.get(lid), reverse.get(phone)
    # A replay can predate a reassignment of either endpoint.
    if from_history and (old_phone or old_lid):
        return False
    if old_phone == phone and old_lid == lid:
        return False
    if old_phone and reverse.get(old_phone) == lid:
        del reverse[old_phone]
    if old_lid and forward.get(old_lid) == phone:
        del forward[old_lid]
    forward[lid] = phone
    reverse[phone] = lid
    return True


def learn_snapshot_alias(owner, key):
    """Keep the existing mapping lock and follow contacts outside that lock."""
    remote = owner._normalize_jid(key.get("remoteJid", ""))
    alt = owner._normalize_jid(key.get("remoteJidAlt", ""))
    retire_cross_self_aliases(owner, remote, alt, key.get("participant"))
    if remote.endswith("@lid") and alt.endswith("@s.whatsapp.net"):
        lid, phone = remote, alt
    elif alt.endswith("@lid") and remote.endswith("@s.whatsapp.net"):
        lid, phone = alt, remote
    else:
        return False
    if not lid_phone_pair_allowed(owner, lid, phone):
        return False
    with owner._lid_mapping_lock:
        # Account identity may have become available while waiting for the lock.
        if not lid_phone_pair_allowed(owner, lid, phone):
            return False
        learned = link_alias(owner, lid, phone)
    if learned:
        owner._follow_saved_contacts([(lid, phone)])
    return learned
