"""Interpret provider results without turning transport success into membership."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class GroupCreation:
    jid: str
    members_confirmed: bool


def group_jid(value):
    if isinstance(value, dict):
        value = value.get("_serialized") or value.get("user")
    if not isinstance(value, str):
        return ""
    if re.fullmatch(r"\d+(?:-\d+)?", value):
        value += "@g.us"
    return value if re.fullmatch(r"\d+(?:-\d+)?@g\.us", value) else ""


def created_group_jid(body):
    if not isinstance(body, dict) or str(body.get("status", "success")).lower() != "success":
        return ""
    response = body.get("response")
    if not isinstance(response, dict):
        return ""
    info = response.get("groupInfo")
    if isinstance(info, list) and len(info) == 1 and isinstance(info[0], dict):
        return group_jid(info[0].get("id"))
    return group_jid(response.get("gid"))


def created_group(body, requested, aliases=None):
    jid = created_group_jid(body)
    if not jid:
        return None
    response = body["response"]
    info = response.get("groupInfo")
    participants = info[0].get("participants") if isinstance(info, list) and len(info) == 1 else response.get("participants")
    outcomes = member_outcomes({"response": {"result": [participants]}}, requested, aliases)
    return GroupCreation(jid, bool(outcomes) and all(state == "added" for _, state in outcomes))


def _canonical(jid):
    return jid.replace("@s.whatsapp.net", "@c.us") if isinstance(jid, str) else ""


def _member_results(body):
    """{canonical jid: (state, code)}; a person answered twice with different
    states is ('unknown', '')."""
    found = {}
    response = body.get("response") if isinstance(body, dict) else None
    groups = response.get("result") if isinstance(response, dict) else None
    if isinstance(groups, list) and str(body.get("status", "success")).lower() == "success":
        for group in groups:
            if not isinstance(group, dict):
                continue
            for jid, info in group.items():
                key = _canonical(jid)
                code = info.get("code") if isinstance(info, dict) else None
                code = str(code) if type(code) in (int, str) else ""
                state = {"200": "added", "409": "added", "421": "pending"}.get(code)
                if state is None:
                    state = "invitable" if code == "403" and info.get("invite_code") else (
                        "failed" if code.isdigit() else "unknown")
                if key in found and found[key][0] != state:
                    found[key] = ("unknown", "")
                else:
                    found[key] = (state, code)
    return found


def member_aliases(requested, phone_to_lid, lid_to_phone):
    """{requested jid: [its other known identity]} from WinZapp's own LID/PN
    maps. A group in LID addressing mode answers each person under the LID
    even when the phone number was asked (wa-js keeps only that `userWid`),
    so the answer is found only through an identity WinZapp already knows."""
    out = {}
    for jid in requested:
        if not isinstance(jid, str):
            continue
        if jid.endswith("@lid"):
            other = (lid_to_phone or {}).get(jid, "")
        else:
            other = (phone_to_lid or {}).get(jid.replace("@c.us", "@s.whatsapp.net"), "")
        if other:
            out[jid] = [other]
    return out


def _result_for(found, jid, aliases):
    """(state, code) under the jid or one of its known aliases; two different
    answers for the same person are unknown."""
    hits = {found[k] for k in map(_canonical, [jid, *(aliases or {}).get(jid, [])]) if k in found}
    return hits.pop() if len(hits) == 1 else ("unknown", "")


def member_outcomes(body, requested, aliases=None):
    """Return (jid, state) in request order; missing/conflicting results are unknown.

    An invitation code is not a delivery receipt. 421 is pending approval.
    Match PN suffixes and the identities in `aliases` (member_aliases());
    never infer an unmapped LID/PN relationship.
    """
    found = _member_results(body)
    return [(jid, _result_for(found, jid, aliases)[0]) for jid in requested]


# Why the server refused a person, by the participant's error code (WhatsApp
# Web's WASmaxGroupsAddParticipantsRPC mixins and WAWebGroupStringsAction).
# 451 is "ParticipantRequestCodeCannotBeCreatedForLegalConcerns": the person's
# privacy does not let you add them and no invitation could be created
# either, so a group with admin approval does not queue them as 421 does.
_REFUSAL_KEYS = {
    "402": "group_add_refused_removed_by_admin",
    "408": "group_add_refused_left_recently",
    "419": "group_add_refused_community_full",
    "451": "group_add_refused_invite_blocked",
    "500": "group_add_refused_group_full",
}


def refusal_key(code):
    """The i18n key explaining a refused add; the generic one for codes
    WhatsApp itself does not explain."""
    return _REFUSAL_KEYS.get(str(code), "add_member_could_not_add")


def member_failure_codes(body, requested, aliases=None):
    """{requested jid: code} for each person whose outcome is 'failed'."""
    found = _member_results(body)
    out = {}
    for jid in requested:
        state, code = _result_for(found, jid, aliases)
        if state == "failed":
            out[jid] = code
    return out


def group_permissions(is_admin, is_member, metadata):
    """Known restrictions win; unknown edit permission never grants admin rights.

    For legacy servers, adding remains available for members and is checked
    by the provider, matching the existing Overview behavior.
    """
    edit = bool(is_admin or (is_member and metadata.get("restrict") is False))
    mode = metadata.get("memberAddMode")
    add = bool(is_admin or (is_member and mode != "admin_add"))
    return edit, add


def invitation_link(value):
    if not isinstance(value, str):
        return ""
    return value if re.fullmatch(r"https://chat\.whatsapp\.com/[A-Za-z0-9]{10,64}", value) else ""
