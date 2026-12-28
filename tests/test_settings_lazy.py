"""The settings window builds a page when it is first needed (settings_lazy.py).

Ctrl+, took 4 to 5 seconds, building every control of every page. What must hold
now that a control may not exist yet, above all that no setting is ever lost:

* A unit never opened is left out of validating and saving: nothing it shows was
  loaded, so writing it back would overwrite what is stored.
* A unit that was opened loads everything it saves.
* Nothing that runs on every window (a key press, OK, Cancel) builds a page.

The dialog itself is only built by tests/test_settings_lazy_gui.py, in CI. Here
the rules are read from the source, statement by statement, so a control added
to the wrong place fails on any machine.
"""

import ast
import pathlib
import re
import sys
import types

import pytest

from ui.dialogs import settings_lazy, settings_pages
from ui.dialogs.settings_dialog import SettingsDialog
from ui.dialogs.settings_lazy import (
    CHANGES, LazyUnitsMixin, PAGE_UNITS, UNITS, attributes_created, ready, to_save,
    unit_of_attribute, wanted,
)
from ui.dialogs.settings_pages import SettingsPages, SubPageDialog

SOURCE = (pathlib.Path(__file__).resolve().parents[1] / "client" / "ui" / "dialogs"
          / "settings_dialog.py").read_text(encoding="utf-8")
_CLASS = next(n for n in ast.parse(SOURCE).body
              if isinstance(n, ast.ClassDef) and n.name == "SettingsDialog")
METHODS = {n.name: n for n in _CLASS.body if isinstance(n, ast.FunctionDef)}
#: Exist from the start: the pages, the windows, the buttons of the dialog.
SKELETON = {
    t.attr for method in ("__init__", "_build_ui") for node in ast.walk(METHODS[method])
    if isinstance(node, ast.Assign) for t in node.targets if isinstance(t, ast.Attribute)}


def _unit_of(attribute):
    return None if attribute in SKELETON else unit_of_attribute(SettingsDialog, attribute)


def _self_attributes(node):
    return {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)
            and isinstance(n.value, ast.Name) and n.value.id == "self"}


def _guard_unit(node):
    """The unit an `if ready(self, "x"):` / `if wanted(unit, "x"):` protects."""
    test = node.test if isinstance(node, ast.If) else None
    if (isinstance(test, ast.Call) and isinstance(test.func, ast.Name)
            and test.func.id in ("ready", "to_save", "wanted") and len(test.args) == 2
            and isinstance(test.args[1], ast.Constant)):
        return test.args[1].value
    return None


def _unguarded_controls(method):
    """(line, attribute, unit it needs, guard it sits under) for each control a
    top-level statement of `method` reaches outside its own unit's guard."""
    found = []
    for statement in METHODS[method].body:
        guard = _guard_unit(statement)
        for attribute in _self_attributes(statement):
            unit = _unit_of(attribute)
            if unit is not None and unit != guard:
                found.append((statement.lineno, attribute, unit, guard))
    return found


class TestWhatIsTouched:
    @pytest.mark.parametrize("method", [
        "_load_values", "_validate", "_apply_values", "_refresh_dialog_labels"])
    def test_every_control_sits_under_the_guard_of_its_own_unit(self, method):
        """A control read outside its guard builds a page on every OK; one
        written under another's would be loaded without being saved, or saved
        without being loaded, and that second one is a setting lost."""
        assert _unguarded_controls(method) == []

    @pytest.mark.parametrize("method", ["_on_ok", "_on_cancel", "_on_apply", "_mark_dirty",
                                        "_on_dialog_char_hook", "_on_settings_page_changed",
                                        "_build_ui", "__init__", "_maybe_warn_restart_required"])
    def test_what_runs_on_every_window_builds_nothing(self, method):
        """Reaching a control here would still work (__getattr__), and open the
        window as slowly as before without anybody noticing."""
        body = METHODS[method]
        # A lambda runs when its button is pressed, not here; a guard is the point.
        safe = {id(inner) for outer in ast.walk(body)
                if isinstance(outer, ast.Lambda) or (isinstance(outer, ast.If) and _guard_unit(outer))
                for inner in ast.walk(outer)}
        offenders = [
            (node.lineno, node.attr) for node in ast.walk(body)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
            and node.value.id == "self" and _unit_of(node.attr) and id(node) not in safe]
        assert offenders == []

    def test_each_page_of_the_list_has_a_unit(self):
        added = [node for node in ast.walk(METHODS["_build_ui"])
                 if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "AddPage"]
        assert [n.args[0].attr for n in added] == [attribute for attribute, _unit in PAGE_UNITS]
        assert {unit for _attribute, unit in PAGE_UNITS} <= set(UNITS)

    def test_each_unit_has_its_builder(self):
        for builder in UNITS.values():
            assert callable(getattr(SettingsDialog, builder)), builder

    def test_the_controls_of_a_page_belong_to_its_unit(self):
        assert unit_of_attribute(SettingsDialog, "_lang_combo") == "general"
        assert unit_of_attribute(SettingsDialog, "_notifications_check") == "notifications"
        assert unit_of_attribute(SettingsDialog, "_custom_api_check") == "connection"
        assert unit_of_attribute(SettingsDialog, "_noise_reduction_check") == "audio"
        # state, not a control: "Activate all" reads it before anything else
        assert unit_of_attribute(SettingsDialog, "_pack_event_settings") == "sounds"
        assert unit_of_attribute(SettingsDialog, "_transcription_auto_check") == "transcription"
        assert unit_of_attribute(SettingsDialog, "_shortcut_list") == "shortcuts"

    def test_a_name_nobody_builds_has_no_unit(self):
        assert unit_of_attribute(SettingsDialog, "_no_such_control") is None

    def test_a_window_title_and_a_category_name_follow_the_language_unopened(self):
        """They exist from the start, so they may not be under a guard: the
        window would keep the language it was created in."""
        refresh = METHODS["_refresh_dialog_labels"]
        guarded = [s for s in refresh.body if _guard_unit(s)]
        for statement in guarded:
            for node in ast.walk(statement):
                assert getattr(node, "attr", "") not in ("SetTitle", "SetPageText")


def _changed_by_handlers_of(unit):
    """{other unit} whose controls the methods the builder of `unit` mentions
    reach, handlers included, read off the bytecode."""
    seen, pending, touched = set(), [UNITS[unit]], set()
    while pending:
        name = pending.pop()
        code = getattr(getattr(SettingsDialog, name, None), "__code__", None)
        if name in seen or code is None:
            continue
        seen.add(name)
        for used in settings_lazy._names_called(code):
            if callable(getattr(SettingsDialog, used, None)):
                if used.startswith("_") and used not in (
                        "_ensure_unit", "_apply_values", "_mark_dirty"):
                    pending.append(used)
            elif unit_of_attribute(SettingsDialog, used) not in (None, unit):
                touched.add(unit_of_attribute(SettingsDialog, used))
    return touched


class TestWhatIsSaved:
    """A page built ahead (the user never saw it) must not be validated: an
    unplugged microphone on Audio refused an OK pressed on Chats."""

    def _owner(self, built, seen):
        return types.SimpleNamespace(_built_units=set(built), _seen_units=set(seen))

    def test_a_page_only_built_ahead_is_not_saved(self):
        assert not to_save(self._owner({"chats", "audio"}, {"chats"}), "audio")

    def test_a_page_opened_is(self):
        assert to_save(self._owner({"audio"}, {"audio"}), "audio")

    def test_one_never_built_is_not(self):
        assert not to_save(self._owner(set(), {"audio"}), "audio")

    def test_a_stub_saves_everything(self):
        assert to_save(types.SimpleNamespace(), "audio")

    def test_a_page_another_one_changes_is_saved_with_it(self):
        assert to_save(self._owner({"ai", "transcription"}, {"ai"}), "transcription")

    #: Reached only to enable, relabel or redraw what the other page shows.
    READ_ONLY = {("accessibility", "notifications"), ("accessibility", "sounds")}

    @pytest.mark.parametrize("unit", UNITS)
    def test_every_control_of_another_page_a_handler_reaches_is_declared(self, unit):
        """Missing here, a change made from `unit` on the other page would be
        shown and never saved."""
        declared = set(CHANGES.get(unit, ()))
        allowed = {other for by, other in self.READ_ONLY if by == unit}
        assert _changed_by_handlers_of(unit) <= declared | allowed

    @pytest.mark.parametrize("method", ["_validate", "_apply_values"])
    def test_saving_asks_what_was_opened_not_what_exists(self, method):
        called = {n.func.id for n in ast.walk(METHODS[method])
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        assert "to_save" in called and "ready" not in called


class TestTheGuards:
    def test_ready_only_for_what_was_built(self):
        owner = types.SimpleNamespace(_built_units={"general"})
        assert ready(owner, "general") and not ready(owner, "calls")

    def test_a_stub_has_everything(self):
        assert ready(types.SimpleNamespace(), "calls")

    def test_a_load_covers_its_own_unit(self):
        assert wanted("calls", "calls") and not wanted("calls", "general")

    def test_a_load_with_no_unit_covers_everything(self):
        assert wanted(None, "calls")


class _Dialog(LazyUnitsMixin):
    def __init__(self):
        self._built_units = set()
        self._building_units = set()
        self._seen_units = set()
        self._loading_values = False
        self.loaded = []
        self.built = []

    def _build_general_controls(self):
        self.built.append("general")
        self._general_field = "field"

    def _build_notifications_controls(self):
        self.built.append("notifications")
        raise RuntimeError("no such control")

    def _build_sound_events_controls(self):
        self.built.append("sounds")

    def _load_values(self, unit):
        self.loaded.append((unit, self._loading_values))

    def Centre(self):
        pass


@pytest.fixture
def units(monkeypatch):
    monkeypatch.setattr(settings_lazy, "UNITS", {
        "general": "_build_general_controls",
        "notifications": "_build_notifications_controls"})
    settings_lazy._owners_of_class.pop(_Dialog, None)
    yield
    settings_lazy._owners_of_class.pop(_Dialog, None)


class TestBuildingAUnit:
    def test_it_is_built_and_loaded_once(self, units):
        dialog = _Dialog()
        dialog._ensure_unit("general")
        dialog._ensure_unit("general")
        assert dialog.built == ["general"]
        assert dialog.loaded == [("general", True)]

    def test_what_a_unit_needs_is_built_before_it(self, units, monkeypatch):
        monkeypatch.setitem(settings_lazy.UNITS, "sounds", "_build_sound_events_controls")
        monkeypatch.setattr(settings_lazy, "NEEDS", {"sounds": ("general",)})
        dialog = _Dialog()
        dialog._ensure_unit("sounds")
        assert dialog.built == ["general", "sounds"]
        assert [unit for unit, _ in dialog.loaded] == ["general", "sounds"]

    def test_the_typing_sound_needs_the_accessibility_page(self):
        """TypingFeedbackControls binds the typing announcement box, which sits
        on the Accessibility page with the rest of the spoken content."""
        assert "accessibility" in settings_lazy.NEEDS["sounds"]
        assert "speech" not in settings_lazy.UNITS
        assert (list(settings_lazy.UNITS).index("accessibility")
                < list(settings_lazy.UNITS).index("sounds"))

    def test_a_page_built_ahead_counts_as_seen_once_shown(self, units):
        dialog = _Dialog()
        dialog._building_ahead = True
        dialog._ensure_unit("general")
        assert dialog.built == ["general"] and not to_save(dialog, "general")
        dialog._building_ahead = False
        dialog._ensure_unit("general")
        assert dialog.built == ["general"] and to_save(dialog, "general")

    def test_what_a_page_built_ahead_needs_is_not_seen_either(self, units, monkeypatch):
        monkeypatch.setitem(settings_lazy.UNITS, "sounds", "_build_sound_events_controls")
        monkeypatch.setattr(settings_lazy, "NEEDS", {"sounds": ("general",)})
        dialog = _Dialog()
        dialog._building_ahead = True
        dialog._ensure_unit("sounds")
        assert dialog._built_units == {"general", "sounds"} and dialog._seen_units == set()

    def test_nothing_it_sets_counts_as_a_change(self, units):
        dialog = _Dialog()
        dialog._ensure_unit("general")
        assert dialog._loading_values is False

    def test_a_control_reached_early_is_built_instead_of_raising(self, units):
        dialog = _Dialog()
        assert dialog._general_field == "field"
        assert "general" in dialog._built_units

    def test_a_name_nobody_builds_still_raises(self, units):
        dialog = _Dialog()
        with pytest.raises(AttributeError):
            dialog._nothing_like_this
        assert getattr(dialog, "_nothing_like_this", "default") == "default"

    def test_a_unit_that_failed_is_not_tried_again(self, units):
        """A second run would put a second set of controls on the page."""
        dialog = _Dialog()
        dialog._ensure_unit("notifications")
        dialog._ensure_unit("notifications")
        assert dialog.built == ["notifications"]

    def test_a_control_of_a_unit_that_failed_is_an_attribute_error(self, units, monkeypatch):
        """getattr(..., default) catches AttributeError, not KeyError."""
        monkeypatch.setattr(settings_lazy, "unit_of_attribute",
                            lambda cls, name: "notifications" if name == "_bell" else None)
        dialog = _Dialog()
        assert getattr(dialog, "_bell", "none") == "none"

    def test_a_unit_that_failed_is_not_saved_nor_built_again(self, units):
        """Half a page holds half its values: saving it would lose the rest."""
        dialog = _Dialog()
        dialog._ensure_unit("notifications")
        assert not ready(dialog, "notifications")
        assert "notifications" in dialog._failed_units
        assert dialog._loading_values is False


class TestTheWindowsOfTheButtons:
    """The windows opened from a button are made when first asked for, not
    with the dialog: each is a top-level window of its own."""

    def _dialog(self, made):
        dialog = _Dialog()

        def make(name):
            made.append(name)
            setattr(dialog, name, "window")
        dialog._make_window = make
        return dialog

    def test_it_is_made_the_first_time_it_is_asked_for(self, units):
        made = []
        dialog = self._dialog(made)
        assert made == []
        assert dialog._reactions_dialog == "window"
        assert dialog._reactions_dialog == "window"
        assert made == ["_reactions_dialog"]

    def test_asking_for_it_builds_no_unit(self, units):
        dialog = self._dialog([])
        dialog._reactions_dialog
        assert dialog.built == []

    def test_every_window_has_its_maker(self):
        made = {t.attr for node in ast.walk(METHODS["_make_window"]) if isinstance(node, ast.Assign)
                for t in node.targets if isinstance(t, ast.Attribute)}
        assert made == settings_lazy.WINDOWS

    def test_none_is_made_when_the_dialog_is(self):
        """_build_ui keeps factories, never the windows themselves."""
        made = {t.attr for node in ast.walk(METHODS["_build_ui"]) if isinstance(node, ast.Assign)
                for t in node.targets if isinstance(t, ast.Attribute)}
        assert not {name for name in made if name.endswith("_dialog")}

    def test_relabelling_makes_no_window(self):
        """A window made later reads the language then."""
        assert not re.search(r"self\._\w+_dialog\.SetTitle", ast.unparse(METHODS["_refresh_dialog_labels"]))


class TestWhichPageIsBuilt:
    def _dialog(self, built):
        dialog = _Dialog()
        dialog._built_units = set(built)
        dialog._calls_page = calls = object()
        dialog._extra = extra = object()
        pages = [calls, extra]
        dialog._notebook = types.SimpleNamespace(GetPage=lambda index: pages[index])
        return dialog

    def test_a_page_is_built_with_its_unit(self):
        assert self._dialog({"calls"})._page_index_built(0) is True
        assert self._dialog(set())._page_index_built(0) is False

    def test_a_page_of_no_unit_counts_as_built(self):
        assert self._dialog(set())._page_index_built(1) is True

    def test_a_page_the_search_found_is_still_fitted_when_shown(self, units):
        dialog = _Dialog()
        fitted = []
        page = object()
        dialog._fit_page = fitted.append
        dialog._fitted_pages = set()
        dialog._built_units = {"general"}
        dialog._general_page = page
        dialog._notebook = types.SimpleNamespace(GetPage=lambda index: page)
        dialog._ensure_page_of_index(0)
        dialog._ensure_page_of_index(0)
        assert fitted == [page]


class TestWarmingUp:
    def test_the_map_of_the_units_is_made_off_the_main_thread(self, monkeypatch):
        threads = []

        class _Thread:
            def __init__(self, target, args, **kwargs):
                threads.append((target, args))

            def start(self):
                pass

        monkeypatch.setattr("threading.Thread", _Thread)
        settings_lazy.warm_up()
        assert threads == [(settings_lazy._map_units, (SettingsDialog,))]

    def test_the_map_is_kept_for_the_dialog(self):
        settings_lazy._owners_of_class.pop(SettingsDialog, None)
        settings_lazy._map_units(SettingsDialog)
        assert SettingsDialog in settings_lazy._owners_of_class

    def test_a_failure_is_only_logged(self, monkeypatch):
        def fail(cls, name):
            raise RuntimeError("bytecode")
        monkeypatch.setattr(settings_lazy, "unit_of_attribute", fail)
        settings_lazy._map_units(SettingsDialog)

    def test_the_main_window_schedules_it(self):
        main = (pathlib.Path(__file__).resolve().parents[1] / "client" / "main.py").read_text(
            encoding="utf-8")
        assert "schedule_warm_up()" in main


def test_saving_and_closing_build_nothing():
    """OK, Apply and Cancel touch only what is built (ready())."""
    calls = []
    stub = types.SimpleNamespace(
        _stop_alert_previews=lambda: calls.append("stop previews"),
        EndModal=lambda code: calls.append("end"))
    SettingsDialog._on_cancel(stub, None)
    assert calls == ["stop previews", "end"]


class TestTheInstallWideBaseline:
    """What was loaded is what OK compares with (_global_control_changed())."""

    class _Stub:
        _load_install_wide_values = SettingsDialog._load_install_wide_values
        _lang_codes = ["pt-BR"]

        def __init__(self):
            self._built_units = {"general"}
            self.values = {"language": "pt-BR"}
            self.main_window = types.SimpleNamespace(install_wide_values=lambda: {})
            self._wpp_all_updates_check = types.SimpleNamespace(SetValue=lambda value: None)
            self._set_port_slot = lambda key, port: None

        def _global_control_values(self):
            return dict(self.values)

    def test_opening_a_page_does_not_take_a_pending_change_for_the_original(self):
        """Language changed and not saved yet, then another page opened: taken
        as the baseline, the change would look like no change and be lost."""
        stub = self._Stub()
        stub._loaded_global_values = {"language": "pt-BR"}
        stub.values = {"language": "en-US", "wpp_all_updates": True}
        stub._load_install_wide_values("advanced")
        assert stub._loaded_global_values == {"language": "pt-BR", "wpp_all_updates": True}

    def test_a_page_with_no_install_wide_option_reads_nothing(self):
        stub = self._Stub()
        stub.main_window = None
        stub._load_install_wide_values("calls")


class TestTheWindowOfAButton:
    def _dialog(self, first_open=None, build=None):
        events = []
        stub = types.SimpleNamespace(
            _first_open=first_open, _build=build,
            CentreOnParent=lambda: events.append("centre"),
            ShowModal=lambda: events.append("modal"))
        return stub, events

    def test_it_is_built_the_first_time_only(self):
        stub, events = self._dialog()
        stub._build = lambda: events.append("build")
        SubPageDialog.open(stub)
        SubPageDialog.open(stub)
        assert events == ["build", "centre", "modal", "centre", "modal"]

    def test_it_is_built_before_its_first_open_hook(self):
        stub, events = self._dialog(first_open=lambda: events.append("load"))
        stub._build = lambda: events.append("build")
        SubPageDialog.open(stub)
        assert events == ["build", "centre", "load", "modal"]

    def test_closing_raises_a_shown_parent_dialog(self):
        events = []
        parent = types.SimpleNamespace(
            IsShown=lambda: True,
            Raise=lambda: events.append("raise"),
        )
        stub, _ = self._dialog()
        stub.GetParent = lambda: parent
        stub.ShowModal = lambda: events.append("modal")
        SubPageDialog.open(stub)
        assert events == ["modal", "raise"]


class TestTheSearchReachesWindowsNotBuiltYet:
    class _Book:
        _subpage_window = SettingsPages._subpage_window

        def __init__(self, parent):
            self.parent = parent

        def GetParent(self):
            return self.parent

    def test_a_window_not_built_is_nothing_yet(self):
        book = self._Book(types.SimpleNamespace())
        assert book._subpage_window("_speech_page") is None

    def test_looking_builds_nothing(self):
        """Read off the instance, so __getattr__ is never asked."""
        class _Owner:
            def __getattr__(self, name):
                raise AssertionError(f"{name} was asked for")

        assert self._Book(_Owner())._subpage_window("_speech_page") is None

    def test_a_built_window_is_found(self):
        window = object()
        book = self._Book(types.SimpleNamespace(_speech_page=window))
        assert book._subpage_window("_speech_page") is window

    def test_a_dotted_path_goes_through_the_page(self):
        panel = object()
        page = types.SimpleNamespace(auto_panel=panel)
        book = self._Book(types.SimpleNamespace(_ai_page=page))
        assert book._subpage_window("_ai_page.auto_panel") is panel

    def test_a_window_given_directly_is_itself(self):
        window = object()
        assert self._Book(None)._subpage_window(window) is window



class TestWhatTheReviewFound:
    """Checks that ran for every OK before the pages were built lazily, and
    must still run when the page that holds them was never opened."""

    def test_the_auto_download_follows_only_a_storage_page_that_was_built(self):
        """REGRESSION: with Storage unopened and no `storage` key, OK raised
        KeyError after saving, and the window stayed open."""
        at = SOURCE.index("_on_auto_download_settings_changed(")
        assert 'if to_save(self, "storage"):' in SOURCE[at - 120:at]

    def test_a_new_global_hotkey_builds_the_shortcuts_to_be_checked(self):
        at = SOURCE.index("def _apply_values")
        body = SOURCE[at:SOURCE.index("if not self._validate():", at)]
        assert 'self._global_hotkey_changed()' in body
        assert body.index('self._ensure_unit("shortcuts")') < body.index("_validate_shortcut_values")

    @pytest.mark.parametrize("stored,field,changed", [
        (None, (0, 0), False),
        ({"vk": 0, "mod": 3}, (0, 0), False),
        ({"vk": 65, "mod": 3}, (65, 3), False),
        ({"vk": 65, "mod": 3}, (66, 3), True),
        (None, (65, 2), True),
    ])
    def test_global_hotkey_changed(self, stored, field, changed):
        general = {} if stored is None else {"global_hotkey": stored}
        stub = types.SimpleNamespace(
            main_window=types.SimpleNamespace(settings={"general": general}),
            _hotkey_field=types.SimpleNamespace(_vk=field[0], _mod=field[1]))
        assert SettingsDialog._global_hotkey_changed(stub) is changed

    def test_both_automatic_transcriptions_are_checked_from_either_page(self):
        assert 'if to_save(self, "transcription") or to_save(self, "ai"):' in SOURCE

    def test_the_ai_page_asks_before_replacing_the_local_transcription(self):
        at = SOURCE.index("def _build_ai_controls")
        body = SOURCE[at:SOURCE.index("def ", at + 10)]
        assert "confirm_replaces_local = self._confirm_online_replaces_local" in body

    def test_errors_point_at_their_page_not_at_a_number(self):
        assert not re.search(r"_notebook\.SetSelection\(\d+\)", SOURCE)



class TestWhereABuildWentInTheLog:
    def test_without_debug_it_only_runs(self, caplog):
        caplog.set_level("INFO")
        assert settings_lazy.call_profiled(lambda: 7, "calls") == 7
        assert "where building" not in caplog.text

    def test_with_debug_it_says_where_the_time_went(self, caplog):
        caplog.set_level("DEBUG")
        assert settings_lazy.call_profiled(lambda: 7, "calls") == 7
        assert "where building calls went" in caplog.text

    def test_a_build_inside_another_is_not_profiled_twice(self, caplog):
        caplog.set_level("DEBUG")
        inner = lambda: settings_lazy.call_profiled(lambda: 1, "inner")
        assert settings_lazy.call_profiled(inner, "outer") == 1
        assert "where building outer went" in caplog.text

    def test_the_profile_of_a_page_counts_its_values_too(self, units, monkeypatch):
        dialog = _Dialog()
        inside = []

        def profiled(function, unit):
            function()
            inside.extend(dialog.loaded)

        monkeypatch.setattr(settings_lazy, "call_profiled", profiled)
        dialog._ensure_unit("general")
        assert inside == [("general", True)]


class _Page:
    def __init__(self, calls):
        self.calls = calls

    def Freeze(self):
        self.calls.append("freeze")

    def Thaw(self):
        self.calls.append("thaw")


class TestThePageTheWindowOpensOn:
    """Ctrl+, puts the window up before building the page it opens on: the
    focus starts on the search field, so nobody waits for that page."""

    def _dialog(self, calls, selection=0):
        dialog = _Dialog()
        dialog._fitted_pages = set()
        dialog._fit_page = lambda page: calls.append("fit")
        dialog.Centre = lambda: calls.append("centre")
        dialog._general_page = page = _Page(calls)
        dialog._notebook = types.SimpleNamespace(
            GetPage=lambda index: page, GetSelection=lambda: selection)
        return dialog

    def test_no_page_is_built_while_the_window_is_made(self, units):
        dialog = self._dialog([])
        dialog._opening = True
        dialog._ensure_page_of_index(0)
        assert dialog.built == []

    def test_it_is_built_once_the_window_shows(self, units):
        calls = []
        dialog = self._dialog(calls)
        dialog._build_shown_page()
        assert dialog.built == ["general"]
        # centred again once it has grown, or its bottom can be off screen
        assert calls == ["freeze", "fit", "thaw", "centre"]

    def test_a_window_already_closed_builds_nothing(self, units, monkeypatch):
        dialog = self._dialog([])
        monkeypatch.setattr(_Dialog, "__bool__", lambda self: False, raising=False)
        dialog._build_shown_page()
        assert dialog.built == []

    def test_no_page_chosen_builds_nothing(self, units):
        dialog = self._dialog([], selection=settings_lazy.wx.NOT_FOUND)
        dialog._build_shown_page()
        assert dialog.built == []

    def test_the_dialog_schedules_it_after_making_the_window(self):
        init = ast.unparse(METHODS["__init__"])
        assert init.index("self._opening = True") < init.index("self._build_ui()")
        assert init.index("self._opening = False") < init.index(
            "wx.CallAfter(self._build_shown_page)")


class _Sized:
    _size_like_last_time = LazyUnitsMixin._size_like_last_time

    def __init__(self, size):
        self.size = size

    def GetSize(self):
        return self.size

    def SetSize(self, size):
        self.size = size


def test_the_window_opens_as_large_as_it_grew_last_time(monkeypatch):
    monkeypatch.setattr(_Sized, "_last_size", settings_lazy.wx.Size(700, 500), raising=False)
    window = _Sized(settings_lazy.wx.Size(600, 520))
    window._size_like_last_time()
    assert tuple(window.size) == (700, 520)


def test_the_first_time_it_keeps_its_own_size():
    window = _Sized(settings_lazy.wx.Size(600, 520))
    window._size_like_last_time()
    assert tuple(window.size) == (600, 520)


class TestTheUIThreadFirst:
    """While a page is built another thread must hand the GIL back soon."""

    def test_the_interval_is_short_inside_and_restored_after(self):
        before = sys.getswitchinterval()
        with settings_lazy.ui_thread_first():
            assert sys.getswitchinterval() == pytest.approx(settings_lazy.UI_SWITCH_INTERVAL)
        assert sys.getswitchinterval() == before

    def test_restored_when_the_build_fails(self):
        before = sys.getswitchinterval()
        with pytest.raises(RuntimeError):
            with settings_lazy.ui_thread_first():
                raise RuntimeError("no such control")
        assert sys.getswitchinterval() == before

    def test_an_already_shorter_interval_is_left_alone(self, monkeypatch):
        set_to = []
        monkeypatch.setattr(sys, "getswitchinterval", lambda: 0.0001)
        monkeypatch.setattr(sys, "setswitchinterval", set_to.append)
        with settings_lazy.ui_thread_first():
            pass
        assert set_to == []

    def test_a_page_is_built_inside_it(self, units, monkeypatch):
        dialog = _Dialog()
        seen = []

        def profiled(function, unit):
            seen.append(sys.getswitchinterval())
            function()

        monkeypatch.setattr(settings_lazy, "call_profiled", profiled)
        dialog._ensure_unit("general")
        assert seen == [pytest.approx(settings_lazy.UI_SWITCH_INTERVAL)]

    def test_the_log_tells_working_from_waiting(self, units, caplog):
        caplog.set_level("INFO")
        _Dialog()._ensure_unit("general")
        assert "general built in" in caplog.text and "of it working" in caplog.text


class _Later:
    made = []

    def __init__(self, delay, function, *args):
        self.delay, self.function, self.args = delay, function, args
        self.stopped = False
        _Later.made.append(self)

    def Stop(self):
        self.stopped = True


class TestTheNextPageBuiltAhead:
    """Once the category list rests, the next page the user is heading for is
    built, so the arrow key that reaches it does not wait."""

    @pytest.fixture
    def later(self, units, monkeypatch):
        monkeypatch.setitem(settings_lazy.UNITS, "sounds", "_build_sound_events_controls")
        monkeypatch.setattr(settings_lazy, "NEEDS", {})
        # Resting on the category list unless a test moves the focus.
        self.focus = ["list"]
        monkeypatch.setattr(settings_lazy.wx.Window, "FindFocus",
                            staticmethod(lambda: self.focus[0]))
        _Later.made = []
        monkeypatch.setattr(settings_lazy.wx, "CallLater", _Later)
        return _Later.made

    def _dialog(self, pages=3):
        dialog = _Dialog()
        dialog._failed_units = set()
        holders = [object() for _ in range(pages)]
        dialog._general_page, dialog._sound_events_page = holders[0], holders[1]
        dialog._notebook = types.SimpleNamespace(
            GetPageCount=lambda: pages, GetPage=lambda index: holders[index],
            GetSelection=lambda: 0, category_list="list")
        return dialog

    def test_going_down_it_builds_the_next_one(self, units, later):
        dialog = self._dialog()
        dialog._build_ahead_later(0, settings_lazy.wx.NOT_FOUND)
        (timer,) = later
        assert timer.delay == settings_lazy.BUILD_AHEAD_DELAY_MS and timer.args == (1,)
        timer.function(*timer.args)
        assert dialog.built == ["sounds"]
        assert not to_save(dialog, "sounds"), "nobody has seen it"

    def test_going_up_it_builds_the_one_above(self, units, later):
        dialog = self._dialog()
        dialog._build_ahead_later(1, 2)
        assert later[0].args == (0,)

    def test_a_new_category_replaces_the_waiting_build(self, units, later):
        dialog = self._dialog()
        dialog._build_ahead_later(0, settings_lazy.wx.NOT_FOUND)
        dialog._build_ahead_later(1, 0)
        assert later[0].stopped and not later[1].stopped

    def test_past_the_ends_or_a_page_without_unit_nothing_is_built(self, units, later):
        dialog = self._dialog()
        dialog._build_ahead(3)
        dialog._build_ahead(-1)
        dialog._build_ahead(2)
        assert dialog.built == []

    def test_a_closed_window_builds_nothing(self, units, later, monkeypatch):
        dialog = self._dialog()
        monkeypatch.setattr(_Dialog, "__bool__", lambda self: False, raising=False)
        dialog._build_ahead(1)
        assert dialog.built == []

    def test_a_built_page_is_not_built_again(self, units, later):
        dialog = self._dialog()
        dialog._build_ahead(1)
        dialog._build_ahead(1)
        assert dialog.built == ["sounds"]

    def test_the_page_the_window_opened_on_starts_nothing(self, units, later):
        """The focus is on the search field then: building a page nobody asked
        for would hold up the first letters typed."""
        calls = []
        dialog = self._dialog()
        dialog._fitted_pages = set()
        dialog._fit_page = lambda page: calls.append("fit")
        page = _Page(calls)
        dialog._general_page = page
        dialog._notebook = types.SimpleNamespace(
            GetPage=lambda index: page, GetSelection=lambda: 0, GetPageCount=lambda: 3)
        dialog._build_shown_page()
        assert later == []

    def test_reaching_the_list_starts_it(self, units, later):
        skipped = []
        dialog = self._dialog()
        dialog._on_category_list_focus(types.SimpleNamespace(Skip=lambda: skipped.append(1)))
        assert [timer.args for timer in later] == [(1,)] and skipped == [1]

    def test_the_focus_given_back_to_the_list_keeps_the_way_up(self, units, later):
        """Showing a category gives the focus back to the list: that must not
        turn an "up" already waiting into a "down"."""
        dialog = self._dialog()
        dialog._build_ahead_later(1, 2)
        dialog._on_category_list_focus(types.SimpleNamespace(Skip=lambda: None))
        assert [timer.args for timer in later] == [(0,)]

    @pytest.mark.parametrize("focus", ["a control of the page", "search", None])
    def test_a_focus_anywhere_else_cancels_it(self, units, later, focus):
        """Arrived at a category and pressed Tab before the list rested: the
        next key must not wait for a page the user is not heading for."""
        self.focus[0] = focus
        dialog = self._dialog()
        dialog._build_ahead(1)
        assert dialog.built == []

    def test_the_dialog_starts_it_on_every_category_shown(self):
        started = []
        stub = types.SimpleNamespace(
            _notebook=types.SimpleNamespace(GetPageCount=lambda: 5, GetPage=lambda index: "page"),
            _build_ahead_later=lambda index, previous: started.append((index, previous)),
            _built_units=set(), _transcription_holder="t", _whisper_holder="w",
            _audio_devices_page="audio")
        SettingsDialog._on_settings_page_changed(stub, types.SimpleNamespace(
            Skip=lambda: None, GetSelection=lambda: 2, GetOldSelection=lambda: 3))
        assert started == [(2, 3)]


class TestAPageBuiltAfterTheWindowWasShown:
    def _dialog(self, monkeypatch, **pages):
        done = []
        monkeypatch.setattr(settings_lazy.system_accessible, "update_new_controls",
                            lambda page: done.append(("answers", page)))
        monkeypatch.setattr(settings_lazy.radio_box_letters, "announce_letters",
                            lambda page: done.append(("letters", page)))
        dialog = types.SimpleNamespace(
            main_window=types.SimpleNamespace(
                paint_built_controls=lambda page: done.append(("paint", page))), **pages)
        return dialog, done

    def test_every_page_of_the_unit_gets_what_a_shown_window_gets(self, monkeypatch):
        dialog, done = self._dialog(
            monkeypatch, _transcription_holder="one", _whisper_holder="two", _ui_page="other")
        LazyUnitsMixin._finish_controls(dialog, "transcription")
        assert done == [("paint", "one"), ("answers", "one"), ("letters", "one"),
                        ("paint", "two"), ("answers", "two"), ("letters", "two")]

    def test_a_window_of_its_own_is_left_to_its_show(self, monkeypatch):
        dialog, done = self._dialog(monkeypatch, _ui_page="other")
        LazyUnitsMixin._finish_controls(dialog, "shortcuts")
        assert done == []

    def test_it_runs_once_the_values_are_loaded(self, monkeypatch):
        calls = []
        dialog = types.SimpleNamespace(
            _built_units=set(), _load_values=lambda unit: calls.append("load"),
            _finish_controls=lambda unit: calls.append("finish"))
        setattr(dialog, UNITS["interface"], lambda: calls.append("build"))
        LazyUnitsMixin._build_and_load(dialog, "interface")
        assert calls == ["build", "load", "finish"]
