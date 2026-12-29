"""Storage size fields: decimal MB or GB on screen, the stored bytes untouched."""
import time
from types import SimpleNamespace

import pytest

from core.storage_manager.policy import Preferences
from core.storage_manager.size_fields import field_text, parse_bytes, read_field, unit_name
from ui.dialogs import storage_presentation
from ui.dialogs.storage_options import StorageOptionsPanel

GIB = 1024**3


@pytest.mark.parametrize("size, gb, want", [
    (0, True, "0"), (1_500_000_000, True, "1.5"), (GIB, True, "1.073742"), (2 * GIB, True, "2.147484"),
    (2 * GIB, False, "2147.484"), (5 * 1024**2, False, "5.243"), (1_000_000, False, "1"),
    (100, False, "0.0001"), (3, False, "0.000003"), (400, False, "0.0004"), (1500, False, "0.002"),
])
def test_field_text_is_rounded_to_a_kilobyte_and_never_zero_for_something(size, gb, want):
    assert field_text(size, gb) == want


def test_field_text_uses_the_languages_separator():
    assert field_text(1_500_000, False, ",") == "1,5"


@pytest.mark.parametrize("text, gb, want", [
    ("1.5", True, 1_500_000_000), ("1,5", True, 1_500_000_000), (" 2 ", False, 2_000_000),
    ("0", True, 0), ("0.0000005", False, 0), ("1e3", False, 1_000_000_000),
])
def test_parse_bytes_is_exact_decimal(text, gb, want):
    assert parse_bytes(text, gb) == want


@pytest.mark.parametrize("bad", ["", "  ", "-1", "NaN", "inf", "1.2.3", "abc", "2e20", None])
def test_parse_bytes_rejects_what_the_old_fields_rejected(bad):
    with pytest.raises(ValueError):
        parse_bytes(bad, True)


@pytest.mark.parametrize("bad", ["1e999999999", "1e100000000", "1e30", "-1e999999999", "Infinity", "NaN"])
@pytest.mark.parametrize("gb", [False, True])
def test_parse_bytes_refuses_a_huge_exponent_with_value_error_and_at_once(bad, gb):
    started = time.monotonic()
    with pytest.raises(ValueError):
        parse_bytes(bad, gb)
    assert time.monotonic() - started < 1.0


def test_parse_bytes_still_takes_an_exponent_within_range():
    assert parse_bytes("1e5", False) == 100_000_000_000
    assert parse_bytes("1e5", True) == 10**14


@pytest.mark.parametrize("stored", [0, 1, 999, 5 * 1024**2, GIB, 2 * GIB, 123_456_789_123, 10**15])
@pytest.mark.parametrize("gb", [False, True])
def test_an_untouched_field_returns_the_stored_bytes_exactly(stored, gb):
    shown = field_text(stored, gb)
    assert read_field(shown, shown, stored, gb) == stored
    assert read_field(" " + shown + " ", shown, stored, gb) == stored


def test_an_edited_field_is_parsed_in_the_unit_it_was_shown_in():
    assert read_field("1", "1.073742", GIB, True) == 1_000_000_000
    assert read_field("1", "1.073742", GIB, False) == 1_000_000
    assert unit_name(True) == "GB" and unit_name(False) == "MB"


class Control:
    def __init__(self):
        self.value = ""
        self.name = self.label = None
    def GetValue(self): return self.value
    def ChangeValue(self, value): self.value = value
    def SetValue(self, value): self.value = value
    def SetFocus(self): pass
    def SetName(self, name): self.name = name
    def SetLabel(self, label): self.label = label
    def SetSelection(self, value): self.value = value
    def GetSelection(self): return 0


def options_stub(preferences, gigabytes):
    storage_presentation.use_gigabytes({"storage": {"sizes_in_gb": gigabytes}})
    texts = {"decimal_separator": ".", "storage_warning_size": "warning in {unit}",
             "storage_target_size": "target in {unit}"}
    stub = SimpleNamespace(i18n=SimpleNamespace(t=lambda key: texts.get(key, key)),
        _checks={name: Control() for name in ("scan_on_open", "match_media")},
        _numbers={name: Control() for name in ("interval_minutes", "warning_bytes", "target_bytes",
                                               "history_days", "warning_repeat_minutes")},
        _labels={name: Control() for name in ("warning_bytes", "target_bytes")},
        _KEYS={"warning_bytes": "storage_warning_size", "target_bytes": "storage_target_size"},
        _sizes={}, _gb=False, action=Control(), target_scope=Control(), target_category=Control(),
        owner=SimpleNamespace(_staged_import=None, service=SimpleNamespace(preferences=preferences),
                              rules=SimpleNamespace(rules=[])))
    stub._field_label = lambda attr, key: StorageOptionsPanel._field_label(stub, attr, key)
    StorageOptionsPanel.load(stub, preferences)
    return stub


@pytest.fixture(autouse=True)
def _megabytes_again():
    yield
    storage_presentation.use_gigabytes({})


@pytest.mark.parametrize("gigabytes", [False, True])
def test_a_round_trip_without_edits_keeps_every_stored_value(gigabytes):
    prefs = Preferences(warning_bytes=2 * GIB, target_bytes=123_456_789_123, history_days=30)
    stub = options_stub(prefs, gigabytes)
    got = StorageOptionsPanel.collect(stub)
    assert (got.warning_bytes, got.target_bytes) == (2 * GIB, 123_456_789_123)
    assert got.history_days == 30


def test_two_gibibytes_gives_the_same_byte_threshold_as_before_the_change():
    from core.storage_manager.service import StorageService
    prefs = Preferences(warning_bytes=2 * GIB)
    stub = options_stub(prefs, True)
    got = StorageOptionsPanel.collect(stub)
    service = StorageService.__new__(StorageService)
    service.preferences, service.snapshot = got, SimpleNamespace(total_bytes=2 * GIB)
    assert got.warning_bytes == int(2.0 * 1024**3)        # what the GiB field wrote
    assert StorageService.warning(service)
    service.snapshot = SimpleNamespace(total_bytes=2 * GIB - 1)
    assert not StorageService.warning(service)


def test_the_labels_and_numbers_follow_the_setting_and_an_edit_is_read_in_the_shown_unit():
    prefs = Preferences(warning_bytes=2_000_000_000, target_bytes=0)
    stub = options_stub(prefs, True)
    assert stub._labels["warning_bytes"].label == "warning in GB"
    assert stub._numbers["warning_bytes"].value == "2"
    stub._numbers["warning_bytes"].value = "1.5"
    stub._numbers["target_bytes"].value = "0.25"
    # The setting flips while the panel is open: the fields are still read as shown.
    storage_presentation.use_gigabytes({"storage": {"sizes_in_gb": False}})
    got = StorageOptionsPanel.collect(stub)
    assert (got.warning_bytes, got.target_bytes) == (1_500_000_000, 250_000_000)
    StorageOptionsPanel.load(stub, got)
    assert stub._labels["warning_bytes"].label == "warning in MB"
    assert stub._numbers["warning_bytes"].value == "1500"


@pytest.mark.parametrize("bad", ["", "-2", "x"])
def test_an_invalid_size_still_refuses_to_save(bad):
    stub = options_stub(Preferences(warning_bytes=GIB), True)
    stub._numbers["warning_bytes"].value = bad
    with pytest.raises(ValueError):
        StorageOptionsPanel.collect(stub)


def rule_stub(minimum_text, shown, stored, gigabytes):
    value = lambda v: SimpleNamespace(GetValue=lambda: v, GetSelection=lambda: 0)
    ended = []
    return SimpleNamespace(
        category=value(0), days=value("0"), minimum=value(minimum_text), combine=value(0),
        mode=value(0), enabled=value(False), media_type=value(0), _types=("",),
        _shown=shown, _stored=stored, _gb=gigabytes, result=None,
        i18n=SimpleNamespace(t=lambda key: "." if key == "decimal_separator" else key),
        EndModal=ended.append, ended=ended)


def test_saving_a_rule_without_touching_its_minimum_keeps_the_stored_bytes():
    from ui.dialogs.storage_rules import RuleEditor
    stored = 5 * 1024**2
    for gigabytes in (False, True):
        shown = field_text(stored, gigabytes)
        stub = rule_stub(shown, shown, stored, gigabytes)
        RuleEditor.accept(stub, None)
        assert stub.result.minimum == stored and stub.ended


def test_an_edited_rule_minimum_is_read_in_the_unit_of_the_label():
    from ui.dialogs.storage_rules import RuleEditor
    stub = rule_stub("2.5", "5.243", 5 * 1024**2, False)
    RuleEditor.accept(stub, None)
    assert stub.result.minimum == 2_500_000
