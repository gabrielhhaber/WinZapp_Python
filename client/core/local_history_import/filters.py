"""Pure period (date-range) and conversation filtering helpers for local import."""

from __future__ import annotations

import calendar
import datetime
import re
import unicodedata

from core.local_history_import.jid_normalize import chat_aliases, resolve_chat_jid
from core.local_history_import.models import (
    CHAT_SCOPE_ALL,
    CHAT_SCOPE_GROUPS,
    CHAT_SCOPE_PRIVATE,
    CHAT_SCOPE_SELECTED,
    ImportRequest,
    MEDIA_DIRECTION_ALL,
    MEDIA_DIRECTION_RECEIVED,
    MEDIA_DIRECTION_SENT,
    PERIOD_ALL,
    PERIOD_CUSTOM,
    PERIOD_LAST_6_MONTHS,
    PERIOD_LAST_MONTH,
    PERIOD_LAST_YEAR,
    SOURCE_EXPORT_TXT,
    SourceChatSummary,
)
from core.locale_format import get_date_format

CHAT_SORT_RECENT = "recent"
CHAT_SORT_MESSAGES = "messages"
CHAT_SORT_NAME = "name"

ALL_CHAT_SORTS = (
    CHAT_SORT_RECENT,
    CHAT_SORT_MESSAGES,
    CHAT_SORT_NAME,
)

_PRESET_MONTHS = {
    PERIOD_LAST_MONTH: 1,
    PERIOD_LAST_6_MONTHS: 6,
    PERIOD_LAST_YEAR: 12,
}

_DATE_SEPARATORS = ("/", "-", ".")
_EXAMPLE_DATE = datetime.date(2026, 12, 31)
_MIN_YEAR = 1970
_MAX_YEAR = 2100


def resolve_date_format(t=None, date_fmt: str | None = None) -> str:
    """Return the active short-date strftime pattern (Windows regional format first)."""
    if isinstance(date_fmt, str) and "%" in date_fmt:
        return date_fmt
    fallback = "%d/%m/%Y"
    if callable(t):
        try:
            cand = t("date_fmt")
        except KeyError:
            cand = None
        if isinstance(cand, str) and "%" in cand:
            fallback = cand
    return get_date_format(fallback)


def date_format_example(t=None, date_fmt: str | None = None) -> str:
    """Return an example date formatted in the user's regional date pattern."""
    return _EXAMPLE_DATE.strftime(resolve_date_format(t=t, date_fmt=date_fmt))


def format_local_date_only(ts: int, t=None, date_fmt: str | None = None) -> str:
    """Format a Unix timestamp as a short local date using the OS regional pattern."""
    if not ts:
        return ""
    fmt = resolve_date_format(t=t, date_fmt=date_fmt)
    try:
        return datetime.datetime.fromtimestamp(int(ts)).strftime(fmt)
    except (OSError, OverflowError, ValueError):
        return ""


def _date_format_candidates(primary_fmt: str) -> list[str]:
    candidates = [primary_fmt]
    sep_match = re.search(r"[/.\-]", primary_fmt)
    if sep_match:
        orig_sep = sep_match.group(0)
        for sep in _DATE_SEPARATORS:
            if sep != orig_sep:
                variant = primary_fmt.replace(orig_sep, sep)
                if variant not in candidates:
                    candidates.append(variant)
    # Two-digit year variant matching the same token order
    if "%Y" in primary_fmt:
        short_base = primary_fmt.replace("%Y", "%y")
        if short_base not in candidates:
            candidates.append(short_base)
    if "%Y-%m-%d" not in candidates:
        candidates.append("%Y-%m-%d")
    return candidates


def parse_local_date(
    text: str,
    date_fmt: str | None = None,
    t=None,
) -> datetime.date | None:
    """Parse a user-typed short date using the regional pattern first.

    Returns ``None`` for empty strings, invalid calendar dates, or years outside
    ``[1970, 2100]``.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    primary = resolve_date_format(t=t, date_fmt=date_fmt)
    for fmt in _date_format_candidates(primary):
        try:
            parsed = datetime.datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
        if _MIN_YEAR <= parsed.year <= _MAX_YEAR:
            return parsed
    return None


def _subtract_months(ref: datetime.date, months: int) -> datetime.date:
    total = (ref.year * 12 + (ref.month - 1)) - int(months)
    year, zero_month = divmod(total, 12)
    month = zero_month + 1
    last_day = calendar.monthrange(year, month)[1]
    return datetime.date(year, month, min(ref.day, last_day))


def date_to_day_bounds(
    start_date: datetime.date | None,
    end_date: datetime.date | None,
) -> tuple[int, int]:
    """Convert optional calendar dates into inclusive local Unix timestamp bounds."""
    from_ts = 0
    to_ts = 0
    if start_date is not None:
        start_dt = datetime.datetime.combine(start_date, datetime.time(0, 0, 0))
        from_ts = max(1, int(start_dt.timestamp()))
    if end_date is not None:
        end_dt = datetime.datetime.combine(end_date, datetime.time(23, 59, 59))
        to_ts = max(1, int(end_dt.timestamp()))
    return from_ts, to_ts


def resolve_period_bounds(
    preset: str,
    start_text: str = "",
    end_text: str = "",
    *,
    now: datetime.datetime | None = None,
    date_fmt: str | None = None,
    t=None,
) -> tuple[int, int, str | None]:
    """Resolve a period preset or custom date inputs to ``(from_ts, to_ts, err_key)``."""
    if not preset or preset == PERIOD_ALL:
        return 0, 0, None

    if preset in _PRESET_MONTHS:
        ref = (now or datetime.datetime.now()).date()
        start_date = _subtract_months(ref, _PRESET_MONTHS[preset])
        from_ts, _ = date_to_day_bounds(start_date, None)
        return from_ts, 0, None

    if preset != PERIOD_CUSTOM:
        return 0, 0, None

    start_raw = (start_text or "").strip()
    end_raw = (end_text or "").strip()
    if not start_raw and not end_raw:
        return 0, 0, "local_import_err_custom_dates_required"

    start_date = None
    if start_raw:
        start_date = parse_local_date(start_raw, date_fmt=date_fmt, t=t)
        if start_date is None:
            return 0, 0, "local_import_err_invalid_date"

    end_date = None
    if end_raw:
        end_date = parse_local_date(end_raw, date_fmt=date_fmt, t=t)
        if end_date is None:
            return 0, 0, "local_import_err_invalid_date"

    if start_date is not None and end_date is not None and start_date > end_date:
        return 0, 0, "local_import_err_date_range_inverted"

    from_ts, to_ts = date_to_day_bounds(start_date, end_date)
    return from_ts, to_ts, None


def message_matches_period(ts: int, date_from_ts: int, date_to_ts: int) -> bool:
    """Return True when message timestamp *ts* falls within inclusive period bounds."""
    if date_from_ts <= 0 and date_to_ts <= 0:
        return True
    if ts <= 0:
        return False
    if date_from_ts > 0 and ts < date_from_ts:
        return False
    if date_to_ts > 0 and ts > date_to_ts:
        return False
    return True


def expand_selected_chat_jids(
    selected_jids,
    existing_chats: set[str],
    lid_to_phone: dict[str, str],
) -> frozenset[str]:
    """Resolve and expand selected chat JIDs across LID and BR 8/9-digit aliases."""
    expanded: set[str] = set()
    for raw in selected_jids or ():
        resolved = resolve_chat_jid(str(raw or ""), existing_chats, lid_to_phone)
        if not resolved:
            continue
        expanded.add(resolved)
        expanded.update(chat_aliases(resolved, lid_to_phone))
    return frozenset(expanded)


def chat_matches_scope(
    resolved_jid: str,
    is_group: bool,
    chat_scope: str,
    expanded_selected: frozenset[str],
    source_kind: str,
) -> bool:
    """Return True when *resolved_jid* satisfies the requested conversation scope."""
    if source_kind == SOURCE_EXPORT_TXT:
        return True
    if not chat_scope or chat_scope == CHAT_SCOPE_ALL:
        return True
    group_flag = bool(is_group or resolved_jid.endswith("@g.us"))
    if chat_scope == CHAT_SCOPE_PRIVATE:
        return not group_flag
    if chat_scope == CHAT_SCOPE_GROUPS:
        return group_flag
    if chat_scope == CHAT_SCOPE_SELECTED:
        return resolved_jid in expanded_selected
    return True


def has_active_filters(request: ImportRequest) -> bool:
    """Return True when *request* restricts messages by period or conversations."""
    if request.date_from_ts > 0 or request.date_to_ts > 0:
        return True
    if request.source_kind != SOURCE_EXPORT_TXT and request.chat_scope != CHAT_SCOPE_ALL:
        return True
    return False


def media_matches_direction(from_me: bool, media_direction: str) -> bool:
    """Return True when a media attachment satisfies *media_direction*."""
    if media_direction == MEDIA_DIRECTION_RECEIVED:
        return not bool(from_me)
    if media_direction == MEDIA_DIRECTION_SENT:
        return bool(from_me)
    return True


def fold_search_text(text: str) -> str:
    """Lowercase *text* and strip combining accents for fast substring search."""
    decomposed = unicodedata.normalize("NFD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def filter_and_sort_source_chats(
    chats,
    query: str = "",
    sort_by: str = CHAT_SORT_RECENT,
) -> list[SourceChatSummary]:
    """Filter *chats* by case/accent-insensitive search text and sort them."""
    folded_query = fold_search_text(query).strip()
    digits_query = "".join(ch for ch in folded_query if ch.isdigit())
    items: list[SourceChatSummary] = []
    for chat in chats or ():
        if not folded_query:
            items.append(chat)
            continue
        if folded_query in fold_search_text(chat.display_name):
            items.append(chat)
            continue
        if digits_query and len(digits_query) >= 4:
            candidates = chat.aliases or (chat.jid,)
            if any(digits_query in j.split("@", 1)[0] for j in candidates):
                items.append(chat)

    if sort_by == CHAT_SORT_MESSAGES:
        items.sort(key=lambda c: (-c.message_count, -c.last_ts, fold_search_text(c.display_name)))
    elif sort_by == CHAT_SORT_NAME:
        # Unnamed chats (empty name, labelled by the picker) go last.
        items.sort(key=lambda c: (not c.display_name, fold_search_text(c.display_name), -c.last_ts))
    else:
        items.sort(key=lambda c: (-c.last_ts, -c.message_count, fold_search_text(c.display_name)))
    return items


def apply_range_selection(
    selected_jids: set[str],
    visible_jids,
    start_idx: int,
    end_idx: int,
) -> list[int]:
    """Select every JID between *start_idx* and *end_idx* inclusive; return new indices."""
    jids = list(visible_jids)
    if not jids:
        return []
    lo = max(0, min(int(start_idx), int(end_idx)))
    hi = min(len(jids) - 1, max(int(start_idx), int(end_idx)))
    newly_added: list[int] = []
    for idx in range(lo, hi + 1):
        jid = jids[idx]
        if jid and jid not in selected_jids:
            selected_jids.add(jid)
            newly_added.append(idx)
    return newly_added


def toggle_all_visible_selection(
    selected_jids: set[str],
    visible_jids,
) -> tuple[bool, list[int]]:
    """Select all visible JIDs, or unselect all if every visible JID is already selected.

    Returns ``(now_all_selected, changed_indices)``.
    """
    jids = list(visible_jids)
    real_indices = [i for i, j in enumerate(jids) if j]
    if not real_indices:
        return False, []
    all_selected = all(jids[i] in selected_jids for i in real_indices)
    changed: list[int] = []
    if all_selected:
        for i in real_indices:
            selected_jids.discard(jids[i])
            changed.append(i)
        return False, changed
    for i in real_indices:
        if jids[i] not in selected_jids:
            selected_jids.add(jids[i])
            changed.append(i)
    return True, changed


def resolve_confirmed_chat_jids(
    all_chats,
    selected_jids: set[str],
    visible_chats,
    focused_idx: int,
    explicitly_cleared: bool,
) -> list[str]:
    """Return the final confirmed chat JIDs following Forward's confirmation rule.

    If explicit selections exist, return them in stable order. Otherwise, unless
    the user explicitly cleared the selection, fall back to the focused row.
    """
    if selected_jids:
        ordered = [c.jid for c in all_chats if c.jid in selected_jids]
        seen = set(ordered)
        for jid in sorted(selected_jids):
            if jid not in seen:
                ordered.append(jid)
        return ordered
    if not explicitly_cleared and 0 <= focused_idx < len(visible_chats):
        jid = visible_chats[focused_idx].jid
        return [jid] if jid else []
    return []
