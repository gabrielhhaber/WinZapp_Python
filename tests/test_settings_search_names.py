"""The settings search finds an option by its name without building its page.

Ctrl+, built every page of the settings as soon as something was typed in the
search field, because the search walked the controls. It now reads the names
of the options of a page not built yet from settings_search_names.py, which is
generated from the sources (winzapp_tools/settings_search_names.py), and builds
the page when a result on it is chosen.
"""

import ast
import pathlib
import re
import types

import pytest
import wx

from tests.mnemonics import load_strings
from tests.settings_controls import FILES, LABELLED, collect
from ui.dialogs import settings_search_names
from ui.dialogs.settings_lazy import PAGE_UNITS
from ui.dialogs.settings_name_search import (
    label_text, option_labels, options_not_offered, same_label,
)
from ui.dialogs.settings_pages import SearchEntry, SettingsPages, _fold, find_control
from ui.dialogs.transcription_windows import SEARCHED_WINDOWS
from winzapp_tools import settings_search_names as generator

DIALOGS = pathlib.Path(__file__).resolve().parents[1] / "client" / "ui" / "dialogs"
NAMES = settings_search_names.NAMES


# ── The generated file ───────────────────────────────────────────────────────

def test_the_generated_names_are_current():
    """Out of date: python -m winzapp_tools.settings_search_names"""
    assert generator.TARGET.read_text(encoding="utf-8") == generator.current()


def test_every_name_is_a_key_of_the_english_catalog():
    strings = load_strings("en-US")
    missing = sorted({key for keys in NAMES.values() for key in keys if key not in strings})
    assert not missing


def test_every_place_is_a_category_or_a_window_the_dialog_registers():
    pages = {attribute for attribute, _unit in PAGE_UNITS}
    source = (DIALOGS / "settings_dialog.py").read_text(encoding="utf-8")
    registered = set(re.findall(r'"(_[\w.]+)",\s*\n?\s*lambda control=None', source))
    registered |= {panel for panel, _window, _key in SEARCHED_WINDOWS}
    assert set(generator.SUBPAGES.values()) == registered
    assert set(NAMES) <= pages | registered


def test_no_window_of_the_settings_is_left_out():
    """REGRESSION: the three windows of the Whisper page were read and then
    dropped, so nothing in them was found before the page was opened."""
    windows = {name for name in collect() if name.startswith("window self._")
               or name.startswith("window AISettingsPage:")}
    assert windows == set(generator.SUBPAGES)


def test_the_main_categories_have_names():
    for place in ("_general_page", "_calls_page", "_conn_page", "_reactions_page",
                  "_transcription_folders_panel", "_transcription_cuda_panel",
                  "_transcription_whisper_panel"):
        assert NAMES.get(place), place


def test_every_checklist_table_of_the_settings_is_listed():
    """A checklist's rows are options, and only CHECKLISTS names them."""
    listed = {spec.split(":")[1] for specs in generator.CHECKLISTS.values() for spec in specs}
    used = set()
    for path in DIALOGS.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        used |= set(re.findall(r"checklists?\.build\(\s*[^)]*?\b\w+\.([A-Z][A-Z_]+)", text))
        used |= set(re.findall(r"ChecklistCtrl\(\s*\w+,\s*\[[^\]]*\bin ([A-Z][A-Z_]+)\]", text))
    assert used, "the checklists are no longer found in the sources"
    assert used <= listed


class TestTheGenerator:
    def test_a_page_and_a_window_are_named_by_their_place(self):
        windows = {
            "page self._calls_page": [("calls_alerts", "CheckBox", "x")],
            "window self._reactions_dialog": [("ok", "Button", "x"), ("reset", "Button", "x")],
            "window SomeOtherDialog": [("elsewhere", "Button", "x")],
        }
        assert generator.names_by_place(windows, rows=lambda place: []) == {
            "_calls_page": ("calls_alerts",), "_reactions_page": ("reset",)}

    def test_a_key_is_listed_once(self):
        windows = {"page self._x": [("a", "CheckBox", "1"), ("a", "CheckBox", "2")]}
        assert generator.names_by_place(windows, rows=lambda place: ["a", "b"]) == {
            "_x": ("a", "b")}

    def test_a_row_is_named_by_its_last_string(self):
        assert generator.row_keys([("section", "key", True, "label"), ("k", "other")]) == [
            "label", "other"]


# ── Labels ───────────────────────────────────────────────────────────────────

class TestLabels:
    def test_the_alt_letter_goes(self):
        assert label_text("&Search settings") == "Search settings"

    def test_a_double_ampersand_is_one(self):
        assert label_text("Tom && Jerry") == "Tom & Jerry"

    def test_the_trailing_colon_goes(self):
        assert label_text("&Language:") == "Language"

    def test_a_placeholder_goes(self):
        assert label_text("Keep {count} messages") == "Keep messages"

    def test_what_a_parenthesis_counts_now_goes(self):
        assert label_text("Daily limit (0 for no limit; {used} made today):") == "Daily limit"

    def test_a_fixed_parenthesis_stays(self):
        assert label_text("Bitrate (kbps)") == "Bitrate (kbps)"

    def test_nothing_is_nothing(self):
        assert label_text(None) == "" and label_text("&:") == ""

    def test_labels_skip_blanks_and_repeats(self):
        texts = {"a": "&One", "b": "One:", "c": "", "d": "Two"}
        assert option_labels(["a", "b", "c", "d"], texts.get) == ["One", "Two"]

    def test_the_same_label_ignores_case_accents_and_colon(self):
        assert same_label("Áudio:", "audio", _fold)
        assert not same_label("Audio", "Video", _fold)


# ── The search on a page not built ───────────────────────────────────────────

class _Book:
    """What _unbuilt_entries asks of the book."""
    _unbuilt_entries = SettingsPages._unbuilt_entries
    _subpage_window = SettingsPages._subpage_window

    def __init__(self, built=(), built_windows=None, not_offered=()):
        self.dialog = types.SimpleNamespace(_calls_page="calls", _ui_page="ui",
                                            **(built_windows or {}))
        self._titles = ["Calls", "Interface"]
        self._subpages = [(1, "Reactions", "_reactions_page", "open reactions")]
        self._option_names = {"_calls_page": ("alerts", "popup"),
                              "_ui_page": ("hidden",),
                              "_reactions_page": ("reset",),
                              "_nowhere": ("lost",)}
        self._translate = {"alerts": "&Alerts", "popup": "Pop-&up", "hidden": "Start hidden",
                           "reset": "&Reset"}.get
        self._page_built = lambda index: index in built
        self._option_offered = lambda key: key not in not_offered

    def GetParent(self):
        return self.dialog

    def _own_page_index(self, page):
        return {"calls": 0, "ui": 1}.get(page, wx.NOT_FOUND)


def _shown(entries):
    return [(e.page_index, e.category, e.label, e.control, e.opener, e.place) for e in entries]


def test_the_options_of_pages_not_built_are_found_by_name():
    assert _shown(_Book()._unbuilt_entries()) == [
        (0, "Calls", "Alerts", None, None, None),
        (0, "Calls", "Pop-up", None, None, None),
        (1, "Interface", "Start hidden", None, None, None),
        (1, "Interface: Reactions", "Reset", None, "open reactions", "_reactions_page"),
    ]


def test_a_built_page_is_left_to_its_controls():
    labels = [e.label for e in _Book(built={0})._unbuilt_entries()]
    assert "Alerts" not in labels and "Start hidden" in labels


def test_a_built_window_is_left_to_its_controls():
    book = _Book(built_windows={"_reactions_page": object()})
    assert "Reset" not in [e.label for e in book._unbuilt_entries()]


def test_an_option_this_window_does_not_have_is_not_found_by_name():
    labels = [e.label for e in _Book(not_offered={"alerts"})._unbuilt_entries()]
    assert "Alerts" not in labels and "Pop-up" in labels


class TestWhatTheWindowDoesNotOffer:
    ALL = dict(windows=True, vault_button=True, profile_backup=True, all_sounds=True)

    def test_a_hidden_vault_is_never_named(self):
        """REGRESSION: typing "locked" gave away a vault the user had hidden."""
        assert "chat_lock_settings_button" in options_not_offered(**{**self.ALL, "vault_button": False})

    @pytest.mark.parametrize("reason,key", [
        ("windows", "whatsapp_links_label"), ("windows", "ui_visual_layout"),
        ("vault_button", "chat_lock_settings_button"),
        ("profile_backup", "profile_backup_disabled_label"),
        ("profile_backup", "profile_backup_live_hours_label"),
        ("all_sounds", "sound_classic_2016_label")])
    def test_each_is_left_out_for_its_own_reason(self, reason, key):
        assert key not in options_not_offered(**self.ALL)
        assert key in options_not_offered(**{**self.ALL, reason: False})

    def test_the_switch_behind_the_engine_is_never_offered(self):
        assert options_not_offered(**self.ALL) == {"connection_custom_api_label"}

    def test_every_key_is_an_option_of_the_settings(self):
        """A key renamed in the page and not here would bring the option back."""
        known = {key for keys in NAMES.values() for key in keys}
        assert options_not_offered(windows=False, vault_button=False,
                                   profile_backup=False, all_sounds=False) <= known


@pytest.mark.parametrize("key", [
    "connection_engine_label", "wpp_port_label", "media_max_days_label",
    "typing_feedback_label", "speech_announce_caption", "customization_confirmations",
    "shortcut_settings_list", "audio_hidden_controls_caption", "foreground_sound_active_label",
    "ai_auto_daily_limit_used", "transcription_reuse_cuda_label"])
def test_options_made_by_a_helper_are_in_the_table(key):
    """REGRESSION: number fields, checklists and the rows another module builds
    were left out, so the search did not find them before their page opened."""
    assert any(key in keys for keys in NAMES.values())


#: Imported by the settings, but a window apart, opened from a button and not searched.
WINDOWS_OF_THEIR_OWN = {"emoji_picker", "media_cleanup_dialog", "storage_manager_dialog"}
#: Notes under a control, never searched for.
NOTES = {"connection_engine_hint", "typing_feedback_hint"}


def _labels_made_by(module):
    """The literal label keys of the controls a module of ui/dialogs creates."""
    tree = ast.parse((DIALOGS / f"{module}.py").read_text(encoding="utf-8"))
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or getattr(call.func, "attr", "") not in LABELLED:
            continue
        for keyword in call.keywords:
            key = getattr(keyword.value, "args", None)
            if keyword.arg == "label" and key and isinstance(key[0], ast.Constant):
                yield key[0].value


def test_what_a_helper_module_puts_on_a_page_is_in_the_table():
    """A module that gets the page as an argument is not read by
    tests/settings_controls.py: its labels are listed there by hand, and one
    forgotten is an option the search does not find and a letter nobody checks."""
    tree = ast.parse((DIALOGS / "settings_dialog.py").read_text(encoding="utf-8"))
    helpers = {node.module.rpartition(".")[2] for node in ast.walk(tree)
               if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("ui.dialogs.")}
    helpers |= {alias.name for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module == "ui.dialogs"
                for alias in node.names}
    helpers -= {name.removesuffix(".py") for name in FILES} | WINDOWS_OF_THEIR_OWN
    known = {key for keys in NAMES.values() for key in keys} | NOTES
    missing = {(module, key) for module in helpers for key in _labels_made_by(module)
               if key not in known}
    assert missing == set()


def test_a_name_found_carries_no_control_until_chosen():
    entry = SearchEntry(0, "Calls", "Alerts", None, place=None)
    assert entry.control is None and entry.folded == "calls alerts"


def test_nothing_found_says_so_at_once():
    book = types.SimpleNamespace(_found=[], _no_results="none")
    assert SettingsPages._result_rows(book) == ["none"]


# ── The control of a result chosen ───────────────────────────────────────────

class _Node:
    def __init__(self, text="", shown=True, children=()):
        self._text, self._shown, self._children = text, shown, list(children)

    def IsShown(self):
        return self._shown

    def GetChildren(self):
        return self._children

    def GetLabelText(self):
        return self._text

    def GetName(self):
        return ""


class _Panel(_Node, wx.Panel):
    pass


class _Check(_Node, wx.CheckBox):
    pass


class _Radios(_Node, wx.RadioBox):
    pass


class _Static(_Node, wx.StaticText):
    pass


class _Choice(_Node, wx.Choice):
    pass


def test_the_control_is_found_by_its_label():
    check = _Check("Start hidden")
    assert find_control(_Panel(children=[_Check("Other"), check]), "start HIDDEN") is check


def test_a_field_is_found_by_its_caption():
    choice = _Choice()
    assert find_control(_Panel(children=[_Static("Language:"), choice]), "Language") is choice


def test_a_radio_box_is_found_by_its_own_label():
    radios = _Radios("Spell checking")
    assert find_control(_Panel(children=[radios]), "Spell checking") is radios


def test_a_hidden_control_is_not_found():
    assert find_control(_Panel(children=[_Check("Gone", shown=False)]), "Gone") is None


@pytest.mark.parametrize("path", ["_reactions_page", "_ai_page.usage_panel"])
def test_a_window_of_a_button_is_built_by_asking_for_it(path):
    asked = []

    class _Dialog:
        def __getattr__(self, name):
            asked.append(name)
            return self

    book = types.SimpleNamespace(GetParent=_Dialog)
    assert SettingsPages._build_subpage(book, path) is not None
    assert asked == path.split(".")


def test_a_window_that_cannot_be_built_is_none():
    class _Dialog:
        def __getattr__(self, name):
            raise AttributeError(name)

    book = types.SimpleNamespace(GetParent=_Dialog)
    assert SettingsPages._build_subpage(book, "_reactions_page") is None
