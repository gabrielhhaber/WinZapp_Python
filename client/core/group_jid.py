"""Shape of a group JID, for telling a real group from a self-chat artifact."""


def is_legacy_hyphenated_group(jid: str) -> bool:
    """Whether *jid* is an old-style group id ("<creator phone>-<timestamp>@g.us").

    The self-chat artifact detectors (`_redirect_self_chat_artifact()` and
    `deduplicate_chats()` Pass 0) treat a "@g.us" whose digits equal a
    participant's digits as a phantom made from an @lid or phone number. That
    phantom is always a plain digit string; a hyphen can never be part of a
    participant's number, so a hyphenated id is a real group, whatever its
    records say. One record whose participant carried the group's own id made
    the pass merge a 6,000-message group into the self-chat (issue #976).
    """
    if not isinstance(jid, str) or not jid.endswith("@g.us"):
        return False
    return "-" in jid.split("@", 1)[0]
