"""Naming the people a message mentions.

A mention travels as ``@<digits>`` in the text plus the person's jid in
mentionedJid. The digits are those of the @lid or of the phone number, and the
two do not always match the jid that came with them, so both are looked for.
Shared by the message list, the chat list and the notification; who the person
is called stays with each of them.
"""


def replace_mention(text: str, jid: str, name: str, lid_to_phone: dict, count: int = 1) -> str:
    """*text* with *jid*'s ``@<digits>`` turned into ``@name``, *count* times
    (-1: every one). As it was when it is not there or *name* names nobody."""
    lid_local = jid.rsplit("@", 1)[0]
    phone_jid = lid_to_phone.get(jid, "") if jid.endswith("@lid") else ""
    phone = phone_jid.split("@")[0] if phone_jid else jid.split("@")[0]
    if f"@{lid_local}" in text:
        placeholder = lid_local
    elif phone and f"@{phone}" in text:
        placeholder = phone
    else:
        return text
    if not placeholder or not name or name in (placeholder, jid):
        return text
    return text.replace(f"@{placeholder}", f"@{name}", count)
