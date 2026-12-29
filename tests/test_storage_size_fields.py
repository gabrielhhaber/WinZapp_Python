"""Storage size fields: decimal MB or GB on screen, the stored bytes untouched."""
import json
from pathlib import Path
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
    ("0", True, 0), ("0.000001", False, 1), ("1e3", False, 1_000_000_000),
])
def test_parse_bytes_is_exact_decimal(text, gb, want):
    assert parse_bytes(text, gb) == want


@pytest.mark.parametrize("text, separator", [
    ("2.000", ","), ("\u0662.\u0660\u0660\u0660", ","), ("2,000", "."), ("150.000", ","), ("1.234.567", ","), ("1,234.5", ".")])
def test_thousands_are_refused_and_never_taken_for_decimals(text, separator):
    """"2.000" for a target of 2000 MB became 2 MB, which pauses the downloads."""
    with pytest.raises(ValueError):
        parse_bytes(text, False, separator)


@pytest.mark.parametrize("text, separator, want", [
    ("2147,484", ",", 2_147_484_000), ("2,125", ",", 2_125_000), ("2.125", ".", 2_125_000),
    ("1.5", ",", 1_500_000), ("1,5", ".", 1_500_000), ("0.125", ",", 125_000),
    ("2000", ",", 2_000_000_000)])
def test_either_mark_still_writes_the_decimals(text, separator, want):
    assert parse_bytes(text, False, separator) == want


def test_a_number_too_small_to_count_is_refused_not_made_no_limit():
    with pytest.raises(ValueError):
        parse_bytes("0.0000005", False)


@pytest.mark.parametrize("bad", ["", "  ", "-1", "NaN", "inf", "1.2.3", "abc", "2e20", None])
def test_parse_bytes_rejects_what_the_old_fields_rejected(bad):
    with pytest.raises(ValueError):
        parse_bytes(bad, True)


@pytest.mark.parametrize("bad", ["1e999999999", "1e100000000", "1e30", "-1e999999999", "Infinity", "NaN"])
@pytest.mark.parametrize("gb", [False, True])
def test_parse_bytes_refuses_a_huge_exponent_with_value_error_and_at_once(bad, gb):
    # Building the number would hang this test, not fail it by a clock.
    with pytest.raises(ValueError):
        parse_bytes(bad, gb)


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
        GetTitle=lambda: "rule", EndModal=ended.append, ended=ended)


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


def test_a_rule_refuses_a_thousand_days_written_with_a_point_where_a_comma_is_the_decimal(monkeypatch):
    from ui.dialogs import storage_rules
    warned = []
    monkeypatch.setattr(storage_rules.wx, "MessageBox", lambda text, *args: warned.append(text))
    stub = rule_stub("0", "0", 0, False)
    stub.i18n = SimpleNamespace(t=lambda key: "," if key == "decimal_separator" else key)
    stub.days = SimpleNamespace(GetValue=lambda: "1.000", SetFocus=lambda: None)
    storage_rules.RuleEditor.accept(stub, None)
    assert stub.result is None and not stub.ended and len(warned) == 1
    stub.days = SimpleNamespace(GetValue=lambda: "2,125")
    storage_rules.RuleEditor.accept(stub, None)
    assert stub.result.days == 2.125


def test_the_options_refuse_a_thousand_minutes_written_with_a_point_there_too():
    stub = options_stub(Preferences(), False)
    texts = {"decimal_separator": ","}
    stub.i18n = SimpleNamespace(t=lambda key: texts.get(key, key))
    stub._numbers["interval_minutes"].value = "1.000"
    with pytest.raises(ValueError):
        StorageOptionsPanel.collect(stub)
    stub._numbers["interval_minutes"].value = "1000"
    assert StorageOptionsPanel.collect(stub).interval_minutes == 1000


# -- the option itself (Settings > Storage) and the Media cleanup window ----------------

def test_the_option_is_off_in_a_fresh_install_and_in_the_seed_file():
    from core.utils import DEFAULT_SETTINGS
    seed = Path(__file__).parents[1] / "client" / "data" / "settings_default.json"
    assert DEFAULT_SETTINGS["storage"]["sizes_in_gb"] is False
    assert json.loads(seed.read_text(encoding="utf-8"))["storage"]["sizes_in_gb"] is False


@pytest.mark.parametrize("on", [True, False])
def test_the_storage_page_saves_the_option_and_shows_it_again(on, monkeypatch):
    from ui.dialogs import settings_dialog
    monkeypatch.setattr(settings_dialog, "read_number", lambda field, *limits: int(field.GetValue()))
    names = ("_auto_download_media_check", "_storage_gb_check", "_media_max_days_field",
             "_media_max_mb_field", "_probe_video_duration_check", "_retain_group_temp_check",
             "_use_saved_copy_check")
    page = SimpleNamespace(**{name: Control() for name in names}, _types=None,
                           _selected_auto_download_types=lambda: ["photos"],
                           _update_auto_download_types_state=lambda: None)
    page._load_auto_download_types = lambda types: setattr(page, "_types", types)
    dialog = settings_dialog.SettingsDialog
    saved = {"auto_download_media": True, "sizes_in_gb": on, "media_max_days": 7,
             "media_max_mb": 50, "probe_video_duration_on_download": True,
             "retain_group_temporary_messages": False, "use_saved_copy_as_cache": True,
             "auto_download_media_types": ["photos"]}
    dialog._show_storage_page_values(page, saved)
    assert page._storage_gb_check.GetValue() is on
    assert dialog._storage_page_values(page) == saved
    storage_presentation.use_gigabytes({"storage": dialog._storage_page_values(page)})
    assert storage_presentation.gigabytes_on() is on


def cleanup_stub(typed, gigabytes, scanned):
    texts = {"decimal_separator": ",", "cleanup_summary_header": "{chats} {files} {size}",
             "cleanup_summary_line": "{category} {files} {size}"}
    check = SimpleNamespace(GetValue=lambda: True)
    field = SimpleNamespace(GetValue=lambda: typed, SetFocus=lambda: scanned.append("focus"))
    nothing = SimpleNamespace(Enable=lambda: None, Disable=lambda: None, SetFocus=lambda: None)
    summary = SimpleNamespace(value="", SetFocus=lambda: None)
    summary.ChangeValue = lambda text: setattr(summary, "value", text)
    return SimpleNamespace(
        _busy=False, _alive=True, _size_gb=gigabytes, _min_size_field=field, _summary=summary,
        _i18n=SimpleNamespace(t=lambda key: texts.get(key, key)), _say=lambda text: None,
        _chat_picker=SimpleNamespace(checked_jids=lambda: ["chat"]),
        _category_checks={"photos": check}, _proceed_btn=nothing, _scan_btn=nothing,
        _on_scanned=None, main_window=SimpleNamespace(
            db=SimpleNamespace(get_messages_asc=lambda jid, limit: [])))


class _RunNow:
    def __init__(self, target=None, **kwargs):
        self.start = target


def _scan(monkeypatch, typed, gigabytes=False):
    from ui.dialogs import media_cleanup_dialog as module
    done, warned = [], []
    monkeypatch.setattr(module.threading, "Thread", _RunNow)
    monkeypatch.setattr(module.wx, "CallAfter", lambda *args: None)
    monkeypatch.setattr(module.wx, "MessageBox", lambda text, *args: warned.append(text))
    monkeypatch.setattr(module.media_cleanup, "scan",
                        lambda records, categories, minimum: done.append(minimum))
    module.MediaCleanupDialog._on_scan(cleanup_stub(typed, gigabytes, done), None)
    return done, warned


@pytest.mark.parametrize("typed, gigabytes, want", [
    ("5", False, 5_000_000), ("1,5", True, 1_500_000_000), ("", False, 0), ("0", True, 0)])
def test_the_media_cleanup_reads_its_minimum_in_the_same_unit(monkeypatch, typed, gigabytes, want):
    assert _scan(monkeypatch, typed, gigabytes) == ([want], [])


@pytest.mark.parametrize("typed", ["abc", "-5", "2.000"])
def test_a_bad_minimum_searches_nothing_instead_of_offering_every_file(monkeypatch, typed):
    done, warned = _scan(monkeypatch, typed)
    assert done == ["focus"] and warned == ["cleanup_min_size_invalid"]


@pytest.mark.parametrize("gigabytes, want", [(False, "105 MB"), (True, "0,10 GB")])
def test_the_same_files_have_the_same_size_in_the_cleanup_and_in_the_manager(gigabytes, want):
    from ui.dialogs.media_cleanup_dialog import MediaCleanupDialog
    storage_presentation.use_gigabytes({"storage": {"sizes_in_gb": gigabytes}})
    stub = cleanup_stub("0", gigabytes, [])
    size = 100 * 1024**2
    preview = SimpleNamespace(total_files=2, total_bytes=size, chats_affected=1,
                              by_category=lambda: {"photos": (2, size)})
    MediaCleanupDialog._on_scanned(stub, preview)
    assert stub._summary.value.splitlines() == [f"1 2 {want}", "", f"cleanup_cat_photos 2 {want}"]
    assert storage_presentation.size_text(size, stub._i18n) == want


def _english(key):
    import polib
    path = Path(__file__).parents[1] / "translations" / "en-US" / "LC_MESSAGES" / "winzapp.po"
    return next(e for e in polib.pofile(str(path)) if e.msgctxt == key).msgid


def test_the_cleanup_confirms_and_reports_with_the_real_sentences_and_the_same_size(monkeypatch):
    from ui.dialogs import media_cleanup_dialog as module
    shown, spoken = [], []
    monkeypatch.setattr(module.wx, "MessageBox", lambda text, *args: shown.append(text))
    stub = cleanup_stub("0", False, [])
    stub._i18n = SimpleNamespace(t=_english)
    stub.main_window.output = spoken.append
    stub._preview = SimpleNamespace(total_files=2, total_bytes=3_500_000)
    module.MediaCleanupDialog._on_proceed(stub, None)
    module.MediaCleanupDialog._on_done(stub, SimpleNamespace(
        files_deleted=2, bytes_freed=3_500_000, files_failed=0))
    assert len(shown) == 2 and all("3.50 MB" in text and "2" in text for text in shown)
    assert len(spoken) == 1 and "3.50 MB" in spoken[0]
    assert not any("{" in text for text in shown + spoken)
