"""The real settings window, built a page at a time (ui/dialogs/settings_lazy.py).

Creates a REAL top-level wx dialog, so it only runs in CI: see the wxgui marker
in pytest.ini. tests/test_settings_lazy.py holds what can be read without one.
"""

import copy

import pytest
import wx

from core.i18n import I18n
from core.sound_system import DEFAULT_PACK_ID
from ui.dialogs.settings_dialog import SettingsDialog
from core.checklist_control import ChecklistCtrl
from ui.dialogs.settings_lazy import PAGE_UNITS, UNITS, to_save
from ui.dialogs.settings_name_search import clean_caption, option_labels
from ui.dialogs.settings_pages import _fold, collect_entries
from ui.dialogs.settings_search_names import NAMES
from tests.conftest import destroy_now, hidden_frame
from tests.settings_dialog_frame import give_global_settings

pytestmark = pytest.mark.wxgui


class _FakeSoundSystem:
    def get_output_devices(self):
        return []

    def get_input_devices(self):
        return []

    def apply_output_device(self, name):
        return True

    def apply_effects_device(self, name):
        return True


@pytest.fixture
def make_dialog(wx_app):
    built = []

    def make(settings=None):
        frame = hidden_frame()
        frame.settings = settings if settings is not None else {}
        frame._on_auto_download_settings_changed = lambda old, new: None
        frame.app_name = "WinZapp"
        frame.i18n = I18n(frame)
        frame.i18n.get_language()
        frame.wpp_port = 6300
        frame.wpp_custom_api = False
        frame._sound_packs = {DEFAULT_PACK_ID: {"name": "Default", "path": ""}}
        frame._default_sound_pack = {"name": "Default", "path": ""}
        frame.set_global_hotkey = lambda vk, mod: None
        frame.save_settings = lambda: None
        give_global_settings(frame)
        frame.load_sounds = lambda: None
        frame.apply_language_changes = lambda: None
        frame.sound_system = _FakeSoundSystem()
        frame.refresh_sound_packs = lambda: None
        dialog = SettingsDialog(frame)
        built.append(dialog)
        return dialog

    yield make
    for dialog in built:
        destroy_now(dialog)


def _open_all(dialog):
    for unit in UNITS:
        dialog._ensure_unit(unit)


def test_making_the_window_builds_no_page(make_dialog):
    assert make_dialog()._built_units == set()


def test_once_shown_it_builds_the_general_page_and_nothing_else(make_dialog):
    dialog = make_dialog()
    dialog._build_shown_page()
    assert dialog._built_units == {"general"}


def test_a_page_is_built_when_it_is_shown(make_dialog):
    dialog = make_dialog()
    dialog._notebook.SetSelection(dialog._notebook.FindPage(dialog._calls_page))
    assert dialog._built_units == {"calls"}
    assert dialog._calls_page.GetChildren()


def test_every_category_opens_and_nothing_fails(make_dialog):
    dialog = make_dialog()
    for index in range(dialog._notebook.GetPageCount()):
        dialog._notebook.SetSelection(index)
    assert {unit for _attribute, unit in PAGE_UNITS} <= dialog._built_units
    assert not getattr(dialog, "_failed_units", None)


def test_a_page_leaves_the_windows_of_its_buttons_unbuilt(make_dialog):
    dialog = make_dialog()
    dialog._notebook.SetSelection(dialog._notebook.FindPage(dialog._ui_page))
    assert "reactions" not in dialog._built_units
    assert dialog._reactions_btn.GetParent() is dialog._ui_page


def test_a_window_is_built_when_its_button_opens_it(make_dialog, monkeypatch):
    dialog = make_dialog()
    monkeypatch.setattr(dialog._reactions_dialog, "ShowModal", lambda: wx.ID_OK)
    dialog._reactions_dialog.open()
    assert "reactions" in dialog._built_units
    assert dialog._reactions_page.GetChildren()


def test_the_search_builds_nothing_and_finds_options_by_name(make_dialog):
    dialog = make_dialog()
    book = dialog._notebook
    built = set(dialog._built_units)
    label = dialog.main_window.i18n.t("calls_alerts_enabled_label").replace("&", "")
    book.search_field.SetValue(label)
    book._search_debouncer.flush()
    assert dialog._built_units == built, "searching built nothing"
    assert any(e.label == label and e.control is None for e in book._found)
    book.search_field.SetValue("")


def test_choosing_a_result_found_by_name_builds_its_page_and_finds_the_control(make_dialog):
    dialog = make_dialog()
    book = dialog._notebook
    label = dialog.main_window.i18n.t("calls_alerts_enabled_label").replace("&", "")
    book.search_field.SetValue(label)
    book._search_debouncer.flush()
    entry = next(e for e in book._found if e.label == label)
    book.SetSelection(entry.page_index)
    assert "calls" in dialog._built_units
    assert book._locate(entry) is dialog._call_alerts_check
    book.search_field.SetValue("")


def test_an_option_in_a_window_is_found_and_its_window_built_on_choosing(make_dialog):
    dialog = make_dialog()
    book = dialog._notebook
    # one that is always shown: a hidden option is not given back (find_control)
    label = dialog.main_window.i18n.t("reactions_fixed_label").replace("&", "")
    book.search_field.SetValue(label)
    book._search_debouncer.flush()
    entry = next(e for e in book._found if e.label == label)
    assert "reactions" not in dialog._built_units
    assert book._locate(entry) is dialog._fixed_quick_reactions_cb
    assert "reactions" in dialog._built_units
    book.search_field.SetValue("")


#: Labels made at run time, or read from what the window shows now: found once
#: the page is built, never by name.
FOUND_ONLY_WHEN_BUILT = set()


def test_every_option_of_a_built_page_has_its_name_in_the_table(make_dialog):
    """The search of a page not built yet goes by settings_search_names.NAMES:
    what the controls of the built page say must be there. (Rows of a
    checklist are searched one by one once built.)"""
    dialog = make_dialog()
    _open_all(dialog)
    book = dialog._notebook
    i18n = dialog.main_window.i18n
    known = {_fold(clean_caption(label)) for keys in NAMES.values()
             for label in option_labels(keys, i18n.t)}
    missing = set()
    windows = [book.GetPage(i) for i in range(book.GetPageCount())]
    windows += [w for w in (book._subpage_window(s[2]) for s in book._subpages) if w is not None]
    for window in windows:
        for entry in collect_entries(window, 0, ""):
            if isinstance(entry.control, ChecklistCtrl) and entry.label in entry.control.labels:
                continue
            if _fold(clean_caption(entry.label)) not in known:
                missing.add(entry.label)
    assert missing <= FOUND_ONLY_WHEN_BUILT


def test_a_page_built_ahead_is_not_saved_until_it_is_shown(make_dialog):
    dialog = make_dialog()
    index = dialog._notebook.FindPage(dialog._audio_devices_page)
    dialog._building_ahead = True
    dialog._ensure_unit("audio")
    dialog._building_ahead = False
    assert not to_save(dialog, "audio")
    dialog._notebook.SetSelection(index)
    assert to_save(dialog, "audio")


def test_a_built_page_is_searched_through_its_controls(make_dialog):
    dialog = make_dialog()
    book = dialog._notebook
    label = dialog._updates_check.GetLabelText()
    book.search_field.SetValue(label)
    book._search_debouncer.flush()
    assert any(e.control is dialog._updates_check for e in book._found)
    book.search_field.SetValue("")


def test_opening_every_unit_changes_no_setting(make_dialog):
    """OK with everything shown and nothing touched."""
    dialog = make_dialog()
    _open_all(dialog)
    dialog._apply_values()
    baseline = copy.deepcopy(dialog.main_window.settings)
    reopened = make_dialog(copy.deepcopy(baseline))
    _open_all(reopened)
    assert reopened._apply_values() is True
    assert reopened.main_window.settings == baseline


@pytest.mark.parametrize("unit", sorted(UNITS))
def test_one_page_opened_never_costs_the_others_a_setting(make_dialog, unit):
    dialog = make_dialog()
    _open_all(dialog)
    dialog._apply_values()
    baseline = copy.deepcopy(dialog.main_window.settings)
    reopened = make_dialog(copy.deepcopy(baseline))
    reopened._ensure_unit(unit)
    assert reopened._apply_values() is True
    assert reopened.main_window.settings == baseline


def test_a_setting_nobody_opened_stays_exactly_as_it_was(make_dialog):
    """Whatever it holds, even what no control here would show."""
    settings = {"calls": {"alerts_enabled": False, "from_a_later_version": 7}}
    dialog = make_dialog(settings)
    assert dialog._apply_values() is True
    assert settings["calls"] == {"alerts_enabled": False, "from_a_later_version": 7}


def test_a_change_waits_through_opening_another_page(make_dialog):
    """Opening a page must not take a pending change for the original value."""
    dialog = make_dialog()
    dialog._updates_check.SetValue(not dialog._updates_check.GetValue())
    wanted_value = dialog._updates_check.GetValue()
    dialog._notebook.SetSelection(dialog._notebook.FindPage(dialog._conn_page))
    assert dialog._apply_values() is True
    assert dialog.main_window.settings["general"]["updates_enabled"] is wanted_value


def test_apply_relabels_what_was_built_and_later_pages_read_the_language(make_dialog):
    dialog = make_dialog()
    dialog._on_apply(None)
    dialog._notebook.SetSelection(dialog._notebook.FindPage(dialog._calls_page))
    assert dialog._call_alerts_check.GetLabel() == dialog.main_window.i18n.t("calls_alerts_enabled_label")
