"""The pure side of @mention suggestions, shared by the main composer
(ui/conversation_panel/mentions.py) and the virtual buffer's quick composer
(ui/dialogs/quick_composer.py): finding the @word at the caret, filtering the
group's participants, inserting a pick and turning the picks into the wire
text (``@<phone>``) and the ``mentionedJid`` list.
"""

# The entry that stands for the whole group in a suggestion list.
ALL_ENTRY = ("__ALL__", "@all")
ALL_JID = "@all"


def mention_query(text: str, pos: int):
    """(start, query) when the caret is inside an @word, else (None, None)."""
    i = min(pos - 1, len(text) - 1)
    while i >= 0:
        ch = text[i]
        if ch == "@":
            return (i, text[i + 1:pos])
        if ch in (" ", "\n", "\t"):
            break
        i -= 1
    return (None, None)


def mention_matches(participants, query: str, all_keyword: str, normalize=lambda j: j) -> list:
    """The (name, jid) suggestions for *query*: the @all entry first when it
    fits, then the participants whose name or number contains it, those that
    start with it before the rest."""
    q = query.lower()
    matches = []
    for name, jid in participants:
        if not q or q in name.lower() or q in normalize(jid):
            matches.append((name, jid))
    if q:
        matches.sort(key=lambda x: (0 if x[0].lower().startswith(q) else 1, x[0].lower()))
    if not q or q in all_keyword or q in "all" or q in "todos":
        matches = [ALL_ENTRY] + matches
    return matches


def insert_suggestion(text: str, start: int, query: str, name: str, jid: str,
                      participants, all_keyword: str, pending: list, names: dict):
    """Replace the ``@query`` at *start* with the picked mention and record it
    in *pending* (JIDs) and *names* (JID -> display name). Returns
    ``(new_text, caret)``."""
    if jid == ALL_JID:
        replacement = f"@{all_keyword} "
        for p_name, p_jid in participants:
            if p_jid not in pending:
                pending.append(p_jid)
            if p_jid not in names:
                names[p_jid] = p_name or p_jid.rsplit("@", 1)[0]
    else:
        replacement = f"@{name} "
        if jid not in pending:
            pending.append(jid)
        names[jid] = name
    new_text = text[:start] + replacement + text[start + 1 + len(query):]
    return new_text, start + len(replacement)


def build_payload(text: str, pending, names: dict, canonical=None,
                  normalize=lambda j: j, lid_to_phone=None):
    """``(api_text, mentioned_jids_or_None)`` for *text* and its picked
    mentions: each ``@DisplayName`` becomes ``@<phone>`` (all WhatsApp
    highlights) and the JID list is canonicalised (``@lid`` -> phone)."""
    raw_mentions = list(pending) if pending else []
    if not raw_mentions:
        return text, None
    mentioned = canonical(raw_mentions) if canonical else raw_mentions
    lid_to_phone = lid_to_phone or {}
    api_text = text
    for raw_jid in raw_mentions:
        display = names.get(raw_jid, "")
        if not display:
            continue
        if raw_jid.endswith("@lid"):
            phone = lid_to_phone.get(raw_jid, raw_jid).split("@")[0]
        else:
            phone = normalize(raw_jid).split("@")[0]
        if phone and f"@{display}" in api_text:
            api_text = api_text.replace(f"@{display}", f"@{phone}", 1)
    return api_text, (mentioned or None)


def prune_mentions(text: str, pending, names: dict, everyone, all_keyword: str):
    """``(pending, names)`` without the picks whose ``@name`` is no longer in
    *text* (deleted by hand), so a mention the user took back is not sent.
    *everyone* are the JIDs an @all added: they stay while ``@<all_keyword>``
    does."""
    all_written = f"@{all_keyword}" in text
    kept = [jid for jid in pending
            if (all_written and jid in everyone)
            or (names.get(jid) and f"@{names[jid]}" in text)]
    return kept, {jid: names[jid] for jid in kept if jid in names}


class MentionSource:
    """What the quick composer needs of the open group to suggest mentions:
    its participants (read live, the fetch may still be running), the JID
    normaliser and the way to say something."""

    def __init__(self, participants, normalize, speak):
        self.participants = participants
        self.normalize = normalize
        self.speak = speak
