"""Pure unit tests for period (date-range) and conversation import filters."""

from __future__ import annotations

import datetime

from core.local_history_import.filters import (
    CHAT_SORT_MESSAGES,
    CHAT_SORT_NAME,
    CHAT_SORT_RECENT,
    chat_matches_scope,
    date_format_example,
    date_to_day_bounds,
    expand_selected_chat_jids,
    filter_and_sort_source_chats,
    fold_search_text,
    format_local_date_only,
    has_active_filters,
    message_matches_period,
    parse_local_date,
    resolve_period_bounds,
)
from core.local_history_import.models import (
    CHAT_SCOPE_ALL,
    CHAT_SCOPE_GROUPS,
    CHAT_SCOPE_PRIVATE,
    CHAT_SCOPE_SELECTED,
    ImportRequest,
    PERIOD_ALL,
    PERIOD_CUSTOM,
    PERIOD_LAST_6_MONTHS,
    PERIOD_LAST_MONTH,
    PERIOD_LAST_YEAR,
    SOURCE_EXPORT_TXT,
    SOURCE_IOS_FOLDER,
    SourceChatSummary,
)


class TestDateParsingAndFormatting:
    def test_parse_local_date_handles_regional_separators_and_iso(self):
        assert parse_local_date("20/12/2026", date_fmt="%d/%m/%Y") == datetime.date(2026, 12, 20)
        assert parse_local_date("20-12-2026", date_fmt="%d/%m/%Y") == datetime.date(2026, 12, 20)
        assert parse_local_date("20.12.2026", date_fmt="%d/%m/%Y") == datetime.date(2026, 12, 20)
        assert parse_local_date("2026-12-20", date_fmt="%d/%m/%Y") == datetime.date(2026, 12, 20)
        assert parse_local_date("12/20/2026", date_fmt="%m/%d/%Y") == datetime.date(2026, 12, 20)
        assert parse_local_date("20/12/26", date_fmt="%d/%m/%Y") == datetime.date(2026, 12, 20)

    def test_parse_local_date_rejects_invalid_and_empty_dates(self):
        assert parse_local_date("", date_fmt="%d/%m/%Y") is None
        assert parse_local_date("   ", date_fmt="%d/%m/%Y") is None
        assert parse_local_date("31/02/2026", date_fmt="%d/%m/%Y") is None
        assert parse_local_date("abc", date_fmt="%d/%m/%Y") is None
        assert parse_local_date("01/01/1969", date_fmt="%d/%m/%Y") is None
        assert parse_local_date("01/01/2101", date_fmt="%d/%m/%Y") is None

    def test_format_helpers_follow_supplied_regional_pattern(self):
        assert date_format_example(date_fmt="%d/%m/%Y") == "31/12/2026"
        assert date_format_example(date_fmt="%m/%d/%Y") == "12/31/2026"
        ts = int(datetime.datetime(2026, 5, 19, 12, 0).timestamp())
        assert format_local_date_only(ts, date_fmt="%d/%m/%Y") == "19/05/2026"
        assert format_local_date_only(0, date_fmt="%d/%m/%Y") == ""


class TestPeriodBoundsResolution:
    def test_presets_subtract_exact_calendar_months_and_clamp_leap_days(self):
        now = datetime.datetime(2026, 3, 31, 15, 0)
        f_all, t_all, err_all = resolve_period_bounds(PERIOD_ALL, now=now)
        assert (f_all, t_all, err_all) == (0, 0, None)

        f_m, t_m, err_m = resolve_period_bounds(PERIOD_LAST_MONTH, now=now)
        exp_m, _ = date_to_day_bounds(datetime.date(2026, 2, 28), None)
        assert (f_m, t_m, err_m) == (exp_m, 0, None)

        f_6m, t_6m, err_6m = resolve_period_bounds(PERIOD_LAST_6_MONTHS, now=now)
        exp_6m, _ = date_to_day_bounds(datetime.date(2025, 9, 30), None)
        assert (f_6m, t_6m, err_6m) == (exp_6m, 0, None)

        f_y, t_y, err_y = resolve_period_bounds(PERIOD_LAST_YEAR, now=datetime.datetime(2024, 2, 29, 10, 0))
        exp_y, _ = date_to_day_bounds(datetime.date(2023, 2, 28), None)
        assert (f_y, t_y, err_y) == (exp_y, 0, None)

    def test_custom_range_validates_empty_invalid_and_inverted_dates(self):
        assert resolve_period_bounds(PERIOD_CUSTOM, "", "", date_fmt="%d/%m/%Y")[2] == (
            "local_import_err_custom_dates_required"
        )
        assert resolve_period_bounds(PERIOD_CUSTOM, "32/12/2026", "", date_fmt="%d/%m/%Y")[2] == (
            "local_import_err_invalid_date"
        )
        assert resolve_period_bounds(PERIOD_CUSTOM, "01/01/2026", "99/01/2026", date_fmt="%d/%m/%Y")[2] == (
            "local_import_err_invalid_date"
        )
        assert resolve_period_bounds(PERIOD_CUSTOM, "20/12/2026", "10/12/2026", date_fmt="%d/%m/%Y")[2] == (
            "local_import_err_date_range_inverted"
        )

        f_ts, t_ts, err = resolve_period_bounds(
            PERIOD_CUSTOM, "01/06/2026", "30/06/2026", date_fmt="%d/%m/%Y"
        )
        assert err is None
        exp_f, exp_t = date_to_day_bounds(datetime.date(2026, 6, 1), datetime.date(2026, 6, 30))
        assert (f_ts, t_ts) == (exp_f, exp_t)

        # Open-ended single bound allowed
        f_only, t_only, err2 = resolve_period_bounds(
            PERIOD_CUSTOM, "01/06/2026", "", date_fmt="%d/%m/%Y"
        )
        assert err2 is None and f_only == exp_f and t_only == 0

    def test_message_matches_period_bounds(self):
        assert message_matches_period(0, 0, 0) is True
        assert message_matches_period(0, 100, 0) is False
        assert message_matches_period(99, 100, 200) is False
        assert message_matches_period(100, 100, 200) is True
        assert message_matches_period(200, 100, 200) is True
        assert message_matches_period(201, 100, 200) is False


class TestChatScopeAndSearch:
    def test_expand_selected_chat_jids_includes_lid_and_brazilian_variants(self):
        expanded = expand_selected_chat_jids(
            ["12345@lid"],
            set(),
            {"12345@lid": "5511999998888@s.whatsapp.net"},
        )
        assert "12345@lid" in expanded
        assert "5511999998888@s.whatsapp.net" in expanded
        assert "551199998888@s.whatsapp.net" in expanded

    def test_chat_matches_scope(self):
        selected = frozenset({"5511999998888@s.whatsapp.net"})
        assert chat_matches_scope("5511999998888@s.whatsapp.net", False, CHAT_SCOPE_ALL, selected, SOURCE_IOS_FOLDER)
        assert chat_matches_scope("5511999998888@s.whatsapp.net", False, CHAT_SCOPE_PRIVATE, selected, SOURCE_IOS_FOLDER)
        assert not chat_matches_scope("120363000111@g.us", True, CHAT_SCOPE_PRIVATE, selected, SOURCE_IOS_FOLDER)
        assert chat_matches_scope("120363000111@g.us", True, CHAT_SCOPE_GROUPS, selected, SOURCE_IOS_FOLDER)
        assert not chat_matches_scope("5511999998888@s.whatsapp.net", False, CHAT_SCOPE_GROUPS, selected, SOURCE_IOS_FOLDER)
        assert chat_matches_scope("5511999998888@s.whatsapp.net", False, CHAT_SCOPE_SELECTED, selected, SOURCE_IOS_FOLDER)
        assert not chat_matches_scope("551177776666@s.whatsapp.net", False, CHAT_SCOPE_SELECTED, selected, SOURCE_IOS_FOLDER)
        # Export TXT always ignores conversation scope
        assert chat_matches_scope("other@s.whatsapp.net", False, CHAT_SCOPE_SELECTED, selected, SOURCE_EXPORT_TXT)

    def test_has_active_filters(self):
        base = ImportRequest(SOURCE_IOS_FOLDER, "x")
        assert has_active_filters(base) is False
        assert has_active_filters(ImportRequest(SOURCE_IOS_FOLDER, "x", date_from_ts=10)) is True
        assert has_active_filters(ImportRequest(SOURCE_IOS_FOLDER, "x", chat_scope=CHAT_SCOPE_GROUPS)) is True
        assert has_active_filters(ImportRequest(SOURCE_EXPORT_TXT, "x", chat_scope=CHAT_SCOPE_GROUPS)) is False

    def test_fold_and_filter_and_sort_source_chats(self):
        assert fold_search_text("José Ação") == "jose acao"
        chats = [
            SourceChatSummary("5511999990001@s.whatsapp.net", "José", False, message_count=10, last_ts=300),
            SourceChatSummary("120363000001@g.us", "Família", True, message_count=50, last_ts=200),
            SourceChatSummary("5511999990002@s.whatsapp.net", "Ana", False, message_count=5, last_ts=500),
        ]
        assert [c.display_name for c in filter_and_sort_source_chats(chats, sort_by=CHAT_SORT_RECENT)] == [
            "Ana", "José", "Família",
        ]
        assert [c.display_name for c in filter_and_sort_source_chats(chats, sort_by=CHAT_SORT_MESSAGES)] == [
            "Família", "José", "Ana",
        ]
        assert [c.display_name for c in filter_and_sort_source_chats(chats, sort_by=CHAT_SORT_NAME)] == [
            "Ana", "Família", "José",
        ]
        assert [c.display_name for c in filter_and_sort_source_chats(chats, query="familia")] == ["Família"]
        assert [c.display_name for c in filter_and_sort_source_chats(chats, query="999990001")] == ["José"]

    def test_filter_matches_digits_in_chat_aliases(self):
        chats = [
            SourceChatSummary(
                "5511999990001@s.whatsapp.net",
                "Maria",
                False,
                message_count=3,
                last_ts=100,
                aliases=("551199990001@s.whatsapp.net", "5511999990001@s.whatsapp.net", "777888999@lid"),
            ),
        ]
        # 8-digit Brazilian variant in aliases
        assert [c.display_name for c in filter_and_sort_source_chats(chats, query="99990001")] == ["Maria"]
        # @lid digits in aliases
        assert [c.display_name for c in filter_and_sort_source_chats(chats, query="777888999")] == ["Maria"]
        assert filter_and_sort_source_chats(chats, query="11112222") == []


class TestForwardStylePickerHelpers:
    def test_apply_range_selection_adds_missing_only(self):
        from core.local_history_import.filters import apply_range_selection

        selected = {"b"}
        newly = apply_range_selection(selected, ["a", "b", "c", "d"], 2, 0)
        assert newly == [0, 2]
        assert selected == {"a", "b", "c"}
        assert apply_range_selection(selected, [], 0, 0) == []

    def test_toggle_all_visible_selection(self):
        from core.local_history_import.filters import toggle_all_visible_selection

        selected = {"hidden", "a"}
        all_now, changed = toggle_all_visible_selection(selected, ["a", "b", "c"])
        assert all_now is True
        assert changed == [1, 2]
        assert selected == {"hidden", "a", "b", "c"}

        all_now2, changed2 = toggle_all_visible_selection(selected, ["a", "b", "c"])
        assert all_now2 is False
        assert changed2 == [0, 1, 2]
        assert selected == {"hidden"}

    def test_resolve_confirmed_chat_jids_matches_forward_rule(self):
        from core.local_history_import.filters import resolve_confirmed_chat_jids

        all_chats = [
            SourceChatSummary("j1", "One", False),
            SourceChatSummary("j2", "Two", False),
            SourceChatSummary("j3", "Three", False),
        ]
        # Explicit selections win in stable order
        assert resolve_confirmed_chat_jids(all_chats, {"j3", "j1"}, all_chats, 1, False) == ["j1", "j3"]
        # Nothing explicitly selected -> falls back to focused row
        assert resolve_confirmed_chat_jids(all_chats, set(), all_chats[1:], 0, False) == ["j2"]
        # Explicitly cleared -> returns empty even if list row is focused
        assert resolve_confirmed_chat_jids(all_chats, set(), all_chats, 0, True) == []
        # Out-of-range focus -> empty
        assert resolve_confirmed_chat_jids(all_chats, set(), all_chats, -1, False) == []


def test_media_matches_direction():
    from core.local_history_import.filters import media_matches_direction
    from core.local_history_import.models import (
        MEDIA_DIRECTION_ALL,
        MEDIA_DIRECTION_RECEIVED,
        MEDIA_DIRECTION_SENT,
    )

    assert media_matches_direction(False, MEDIA_DIRECTION_ALL) is True
    assert media_matches_direction(True, MEDIA_DIRECTION_ALL) is True
    assert media_matches_direction(False, MEDIA_DIRECTION_RECEIVED) is True
    assert media_matches_direction(True, MEDIA_DIRECTION_RECEIVED) is False
    assert media_matches_direction(False, MEDIA_DIRECTION_SENT) is False
    assert media_matches_direction(True, MEDIA_DIRECTION_SENT) is True
    assert media_matches_direction(False, "unknown") is True
