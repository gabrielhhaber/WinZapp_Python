"""LidIndex gives the same answers as walking the whole LID map.

The resolvers used to normalize every entry of ``lid_to_phone`` on every
call. The ``_walk_*`` functions below are the resolvers as they were before
the index, kept as the reference.
"""

import random

from core.local_history_import.jid_normalize import (
    LidIndex,
    chat_aliases,
    normalize_jid,
    resolve_chat_jid,
    resolve_storage_jid,
)
from core.phone_variants import other_brazilian_mobile_jid


def _walk_chat(raw_jid, existing_chats, lid_to_phone):
    jid = normalize_jid(raw_jid)
    if not jid:
        return ""
    if jid.endswith("@lid"):
        mapped = normalize_jid(lid_to_phone.get(jid, ""))
        if mapped and (mapped in existing_chats or jid not in existing_chats):
            jid = mapped
    if jid in existing_chats:
        return jid
    variant = other_brazilian_mobile_jid(jid)
    if variant and variant in existing_chats:
        return variant
    if jid.endswith("@s.whatsapp.net"):
        candidates = {jid} | ({variant} if variant else set())
        for lid, phone in lid_to_phone.items():
            nlid, nphone = normalize_jid(lid), normalize_jid(phone)
            if nlid.endswith("@lid") and nphone in candidates and nlid in existing_chats:
                return nlid
    return jid


def _walk_storage(resolved_jid, existing_chats, existing_msg_jids, lid_to_phone):
    base = normalize_jid(resolved_jid)
    if not base or base.endswith("@lid") or base.endswith("@g.us"):
        return base
    if base in existing_chats or base in existing_msg_jids:
        return base
    variant = other_brazilian_mobile_jid(base)
    if variant and (variant in existing_chats or variant in existing_msg_jids):
        return variant
    candidates = {base} | ({variant} if variant else set())
    fallback = ""
    for lid, phone in lid_to_phone.items():
        nlid, nphone = normalize_jid(lid), normalize_jid(phone)
        if not nlid.endswith("@lid") or nphone not in candidates:
            continue
        if nlid in existing_msg_jids:
            return nlid
        if not fallback and nlid in existing_chats:
            fallback = nlid
    return fallback or base


def _walk_aliases(base, lid_to_phone):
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


def _random_map(rng, size):
    phones = [f"55119{rng.randint(10000000, 10000040)}@s.whatsapp.net" for _ in range(size)]
    phones += [f"551{rng.randint(100000000, 100000040)}@c.us" for _ in range(size // 4)]
    lid_to_phone = {}
    for i, phone in enumerate(phones):
        # Several LIDs for one phone, raw forms with device suffixes, and a
        # few entries that are not LIDs at all.
        lid = f"{rng.randint(1, size // 2)}:{i % 3}@lid" if i % 5 else f" {1000 + i}@LID "
        if i % 11 == 0:
            lid = f"{1000 + i}@s.whatsapp.net"
        lid_to_phone[lid] = phone
    return lid_to_phone, phones


def test_index_matches_walking_the_map():
    rng = random.Random(1297)
    for _round in range(30):
        lid_to_phone, phones = _random_map(rng, 60)
        index = LidIndex(lid_to_phone)
        lids = [normalize_jid(lid) for lid in lid_to_phone]
        existing_chats = set(rng.sample(lids, 15)) | set(
            normalize_jid(p) for p in rng.sample(phones, 5)
        )
        existing_msg_jids = set(rng.sample(lids, 10))
        probes = [normalize_jid(p) for p in phones] + lids + ["5511912345678@s.whatsapp.net"]
        for jid in probes:
            expected_chat = _walk_chat(jid, existing_chats, lid_to_phone)
            assert resolve_chat_jid(jid, existing_chats, lid_to_phone, index) == expected_chat
            assert resolve_chat_jid(jid, existing_chats, lid_to_phone) == expected_chat
            expected_storage = _walk_storage(jid, existing_chats, existing_msg_jids, lid_to_phone)
            assert resolve_storage_jid(
                jid, existing_chats, existing_msg_jids, lid_to_phone, index
            ) == expected_storage
            if jid:
                assert chat_aliases(jid, lid_to_phone, index) == _walk_aliases(jid, lid_to_phone)
                assert chat_aliases(jid, lid_to_phone) == _walk_aliases(jid, lid_to_phone)


def test_first_mapped_lid_in_map_order_wins_across_both_phone_forms():
    # Two LIDs, one per Brazilian form of the same number: the one listed
    # first in the map is chosen, as when the whole map was walked.
    lid_to_phone = {
        "200@lid": "551188887777@s.whatsapp.net",
        "100@lid": "5511988887777@s.whatsapp.net",
    }
    existing = {"100@lid", "200@lid"}
    index = LidIndex(lid_to_phone)
    assert resolve_chat_jid("5511988887777@s.whatsapp.net", existing, lid_to_phone, index) == "200@lid"
    assert resolve_storage_jid(
        "5511988887777@s.whatsapp.net", set(), existing, lid_to_phone, index
    ) == "200@lid"


def test_storage_prefers_a_lid_with_messages_over_an_earlier_chat_only_lid():
    lid_to_phone = {
        "1@lid": "5511999990001@s.whatsapp.net",
        "2@lid": "5511999990001@s.whatsapp.net",
    }
    index = LidIndex(lid_to_phone)
    assert resolve_storage_jid(
        "5511999990001@s.whatsapp.net", {"1@lid"}, {"2@lid"}, lid_to_phone, index
    ) == "2@lid"
    assert resolve_storage_jid(
        "5511999990001@s.whatsapp.net", {"1@lid"}, set(), lid_to_phone, index
    ) == "1@lid"
