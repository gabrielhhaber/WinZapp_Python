"""Pure @mention suggestion and insertion helpers for both composers."""

from core.mention_all import says_everyone


def mention_query_at(text: str, index: int) -> tuple[int | None, str | None]:
    """Return ``(start_pos, query)`` when *index* sits inside an ``@word``,
    otherwise ``(None, None)``."""
    index = max(0, min(index, len(text)))
    i = min(index - 1, len(text) - 1)
    while i >= 0:
        ch = text[i]
        if ch == "@":
            return i, text[i + 1 : index]
        if ch in (" ", "\n", "\t"):
            break
        i -= 1
    return None, None


def filter_mention_suggestions(
    participants,
    query: str,
    all_keyword: str,
    normalize_jid=None,
) -> list[tuple[str, str]]:
    """Filter and order group participants plus ``@all`` for *query*."""
    q = (query or "").lower()
    matches = []
    for name, jid in participants or ():
        norm_jid = normalize_jid(jid) if normalize_jid is not None else jid
        if not q or q in name.lower() or q in str(norm_jid or "").lower():
            matches.append((name, jid))
    if q:
        matches.sort(key=lambda item: (0 if item[0].lower().startswith(q) else 1, item[0].lower()))
    all_kw = (all_keyword or "").lower()
    if not q or (all_kw and q in all_kw) or q in "all" or q in "todos":
        matches = [("__ALL__", "@all")] + matches
    return matches


def apply_mention_insertion(
    text: str,
    start: int,
    query: str,
    display_name: str,
    jid: str,
    participants,
    all_keyword: str,
) -> tuple[str, int, list[tuple[str, str]]]:
    """Replace ``@query`` at *start* with the chosen mention.

    Returns ``(new_text, new_caret_index, [(jid, display_name), ...])``.
    """
    if jid == "@all":
        replacement = f"@{all_keyword} "
        added = [
            (p_jid, p_name or p_jid.rsplit("@", 1)[0])
            for p_name, p_jid in (participants or ())
        ]
    else:
        replacement = f"@{display_name} "
        added = [(jid, display_name)]
    new_text = text[:start] + replacement + text[start + 1 + len(query) :]
    return new_text, start + len(replacement), added


def active_mentions_in_text(
    text: str,
    pending_mentions,
    pending_names,
    *,
    all_keyword: str = "",
    all_jids=(),
) -> tuple[list[str], dict[str, str]]:
    """Keep only pending mentions still present in *text*."""
    all_set = set(all_jids or ())
    has_everyone = bool(all_set) and says_everyone(text, all_keyword)
    kept = []
    seen = set()
    names_map = pending_names or {}
    for jid in pending_mentions or ():
        if not jid or jid in seen:
            continue
        display = names_map.get(jid, "")
        if (jid in all_set and has_everyone) or (display and f"@{display}" in text):
            seen.add(jid)
            kept.append(jid)
    return kept, {jid: names_map[jid] for jid in kept if jid in names_map}
