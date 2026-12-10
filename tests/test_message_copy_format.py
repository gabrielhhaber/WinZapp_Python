"""Tests for locale-aware copied-message timestamps."""

from datetime import datetime

import pytest

from core.message_copy_format import format_copied_message


@pytest.mark.parametrize(("locale", "pattern"), (
    ("pt-BR", "%d/%m/%Y %H:%M"),
    ("pt-PT", "%d/%m/%Y %H:%M"),
    ("en-US", "%m/%d/%Y %I:%M %p"),
    ("es-ES", "%d/%m/%Y %H:%M"),
    ("pl", "%d.%m.%Y %H:%M"),
))
def test_every_supported_locale_uses_its_own_datetime_pattern(locale, pattern):
    timestamp = datetime(2026, 8, 24, 19, 5).timestamp()

    line = format_copied_message(timestamp, "João", "Olá", pattern)

    assert line == f"{datetime.fromtimestamp(timestamp).strftime(pattern)} - João: Olá"


def test_missing_timestamp_omits_only_the_timestamp_prefix():
    assert format_copied_message(None, "João", "Olá", "%d/%m/%Y %H:%M") == "João: Olá"


from core.message_copy_format import (
    DEFAULT_COPY_FIELDS, copy_asks_first, copy_fields_from_settings,
    dialog_rows, fields_from_dialog, format_copy_line, move_field,
    normalize_copy_fields)

_TS = datetime(2026, 12, 4, 15, 3).timestamp()
_FMT = "%d/%m/%Y %H:%M"


def test_default_fields_keep_the_long_standing_line():
    line = format_copy_line(_TS, "Alex", "Oi", DEFAULT_COPY_FIELDS, _FMT)
    assert line == "04/12/2026 15:03 - Alex: Oi"


def test_fields_can_be_dropped_and_reordered():
    assert format_copy_line(_TS, "Alex", "Oi", ["text"], _FMT) == "Oi"
    assert format_copy_line(_TS, "Alex", "Oi", ["sender", "text"], _FMT) == "Alex: Oi"
    assert format_copy_line(_TS, "Alex", "Oi", ["text", "sender"], _FMT) == "Oi - Alex"
    assert (format_copy_line(_TS, "Alex", "Oi", ["text", "datetime"], _FMT)
            == "Oi - 04/12/2026 15:03")


def test_missing_timestamp_drops_the_datetime_field_only():
    assert format_copy_line(None, "Alex", "Oi", DEFAULT_COPY_FIELDS, _FMT) == "Alex: Oi"
    assert format_copy_line(None, "Alex", "Oi", ["datetime", "text"], _FMT) == "Oi"


@pytest.mark.parametrize("value", (None, "x", [], ["nope"], 5))
def test_unusable_choice_falls_back_to_default(value):
    assert normalize_copy_fields(value) == list(DEFAULT_COPY_FIELDS)


def test_normalize_drops_unknown_and_repeated_names_keeping_order():
    assert normalize_copy_fields(["text", "x", "text", "sender"]) == ["text", "sender"]


def test_settings_readers():
    assert copy_fields_from_settings({}) == list(DEFAULT_COPY_FIELDS)
    assert copy_fields_from_settings(
        {"user_interface": {"copy_format_fields": ["text"]}}) == ["text"]
    assert copy_asks_first({}) is False
    assert copy_asks_first({"user_interface": {"copy_format_ask": True}}) is True


def test_move_field_swaps_and_stops_at_the_ends():
    order = ["a", "b", "c"]
    assert move_field(order, 1, -1) == 0 and order == ["b", "a", "c"]
    assert move_field(order, 0, -1) == 0 and order == ["b", "a", "c"]
    assert move_field(order, 2, 1) == 2


def test_dialog_rows_round_trip():
    order, checked = dialog_rows(["text", "sender"])
    assert order == ["text", "sender", "datetime"]
    assert checked == {"text", "sender"}
    assert fields_from_dialog(order, checked) == ["text", "sender"]
