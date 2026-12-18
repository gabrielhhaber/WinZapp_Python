"""The install-wide settings are reconciled with global/app.json by difference.

`MainWindow._persist_global_settings()` runs on every `save_settings()`, and
most saves have nothing to do with settings (an audio speed, a recent
reaction, the session token). It used to copy every key of
`app_settings._GENERAL_GLOBAL` / `_CONNECTION_GLOBAL` from this account's copy
into the shared file each time — a copy as old as the account's startup — so
the last account to save *anything* won every install-wide setting at once.
Reproduced by review with the real methods and two windows on one app.json:
A chooses "keep both open", B stores something unrelated, the shared file says
"single" again, and A's Settings dialog shows its choice undone.

Now a key is written only when it differs from what this account last took
from the shared file (`_global_settings_snapshot`); any other key is pulled.

Two halves of the same bug are covered below as well: a pull must not
overwrite a change the Settings dialog made to the local copy while the save
was running, and the dialog's OK writes back only the install-wide controls
the user changed in it — writing an untouched one read as this account's
change and undid the other account's.

Two stub windows share one `AppSettings(tmp_path)` and carry the real methods
under the real attribute names (`_app_settings` with the underscore,
`_save_lock`, `global_dir`), and save through the real `save_settings()`.
"""

import ast
import inspect
import json
import textwrap
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

from app_settings import _CONNECTION_GLOBAL, _GENERAL_GLOBAL, AppSettings
from core import connection_engine as engines
from core.i18n import I18n
from core.profile_recovery import profile_is_local
from core.settings_transfer import build_export
from main import MainWindow
from tests.settings_dialog_frame import give_settings_write_state
from main_window import settings as settings_module
from ui.dialogs.settings_dialog import SettingsDialog


@pytest.fixture(autouse=True)
def _call_after_inline(monkeypatch):
    """A pulled value is applied on the main thread through wx.CallAfter; no
    wx.App here, so it runs inline."""
    monkeypatch.setattr(settings_module.wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))


@pytest.fixture(autouse=True)
def _account_dir(tmp_path, monkeypatch):
    """settings.json goes to a scratch folder, never to the real data dir."""
    account = tmp_path / "account"
    account.mkdir()
    monkeypatch.setattr(settings_module, "data_path",
                        lambda *parts: str(account.joinpath(*parts)))


class _Window:
    def __init__(self, global_dir, general=None, connection=None):
        self.settings = {"general": dict(general or {}),
                         "connection": dict(connection or {})}
        self.global_dir = str(global_dir)
        self._save_lock = threading.Lock()
        # Raised from inside save_settings()'s own except: a save that failed
        # must fail the test, not pass it on whatever the file already held.
        self.error_sound = Mock(play=Mock(side_effect=AssertionError("save failed")))
        self.i18n = Mock()
        self.app_name = "WinZapp"
        self.apply_settings_live = Mock()
        self.apply_language_changes = Mock()
        self.tray_icon = None
        self._init_tray = Mock()
        self._window_hidden = False
        self.background_mode = False
        give_settings_write_state(self)

    _apply_global_settings = MainWindow._apply_global_settings
    _share_keyboard_shortcuts = MainWindow._share_keyboard_shortcuts
    _pull_shared_shortcuts = MainWindow._pull_shared_shortcuts
    _shared_shortcut_mirror = MainWindow._shared_shortcut_mirror
    _compose_shortcuts = MainWindow._compose_shortcuts
    _route_imported_shortcuts = MainWindow._route_imported_shortcuts
    # The virtual buffer keys an import carries, to the install or the account.
    _route_imported_virtual_buffer_keys = MainWindow._route_imported_virtual_buffer_keys
    save_virtual_buffer_keys = MainWindow.save_virtual_buffer_keys
    _virtual_buffer_shares_keys = MainWindow._virtual_buffer_shares_keys
    _virtual_buffer_tell_others = MainWindow._virtual_buffer_tell_others
    _virtual_buffer_install_keys = MainWindow._virtual_buffer_install_keys
    _virtual_buffer_key_settings = MainWindow._virtual_buffer_key_settings
    _virtual_buffer_multi_account = MainWindow._virtual_buffer_multi_account
    _virtual_buffer_import_view = MainWindow._virtual_buffer_import_view
    _split_imported_virtual_buffer_keys = MainWindow._split_imported_virtual_buffer_keys
    _virtual_buffer_save_failed = MainWindow._virtual_buffer_save_failed
    shortcut_sharing_state = MainWindow.shortcut_sharing_state
    choose_keyboard_shortcuts = MainWindow.choose_keyboard_shortcuts
    _persist_global_settings = MainWindow._persist_global_settings
    choose_global_settings = MainWindow.choose_global_settings
    install_wide_values = MainWindow.install_wide_values
    _apply_pulled_global_settings = MainWindow._apply_pulled_global_settings
    _apply_pending_language_switch = MainWindow._apply_pending_language_switch
    _call_window_on_screen = MainWindow._call_window_on_screen
    _retry_pending_language_switch = MainWindow._retry_pending_language_switch
    _sync_voice_call_bar = MainWindow._sync_voice_call_bar
    _close_incoming_call_dialog = MainWindow._close_incoming_call_dialog
    _forget_incoming_call_dialog = MainWindow._forget_incoming_call_dialog
    _on_window_activate = MainWindow._on_window_activate
    _sync_tray_icon_with_setting = MainWindow._sync_tray_icon_with_setting
    save_settings = MainWindow.save_settings
    _save_settings_locked = MainWindow._save_settings_locked
    import_settings_from_file = MainWindow.import_settings_from_file


class _Radio:
    def __init__(self, value=False):
        self.value = value

    def SetValue(self, value):
        self.value = value

    def GetValue(self):
        return self.value


class _Check(_Radio):
    """A checkbox another one greys out (Enable)."""

    enabled = True

    def Enable(self, enable=True):
        self.enabled = enable


class _Dialog:
    """SettingsDialog carrying only the two radio buttons and the window."""

    def __init__(self, main_window):
        self.main_window = main_window
        self._switch_behavior_single_rb = _Radio()
        self._switch_behavior_keep_open_rb = _Radio()

    _install_wide_settings = SettingsDialog._install_wide_settings
    _load_switch_behavior = SettingsDialog._load_switch_behavior
    _apply_switch_behavior = SettingsDialog._apply_switch_behavior
    _global_control_changed = SettingsDialog._global_control_changed


def _started(global_dir, **sections):
    window = _Window(global_dir, **sections)
    window._apply_global_settings()
    return window


def _stored(global_dir, key):
    with open(AppSettings(str(global_dir))._path, encoding="utf-8") as f:
        return json.load(f).get(key)


def _choose(window, behavior):
    """What OK on the Settings dialog does with the account-switch choice."""
    dialog = _Dialog(window)
    dialog._load_switch_behavior()
    getattr(dialog, f"_switch_behavior_{behavior}_rb").SetValue(True)
    if behavior == "keep_open":
        dialog._switch_behavior_single_rb.SetValue(False)
    else:
        dialog._switch_behavior_keep_open_rb.SetValue(False)
    choices = {}
    dialog._apply_switch_behavior(choices)
    window.choose_global_settings(choices)
    window.save_settings()


def _unrelated_save(window):
    """One of the dozens of saves that change no setting at all."""
    window.settings.setdefault("audio_playback", {})["audio_default_speed"] = 1.5
    window.save_settings()


class TestAnUnrelatedSaveDoesNotUndoAnotherAccount:
    def test_the_choice_survives_the_other_account_saving(self, tmp_path):
        a = _started(tmp_path, general={"switch_behavior": "single"})
        b = _started(tmp_path, general={"switch_behavior": "single"})

        _choose(a, "keep_open")
        assert _stored(tmp_path, "switch_behavior") == "keep_open"

        _unrelated_save(b)

        assert _stored(tmp_path, "switch_behavior") == "keep_open"
        dialog = _Dialog(a)
        dialog._load_switch_behavior()
        assert dialog._switch_behavior_keep_open_rb.GetValue() is True
        assert dialog._switch_behavior_single_rb.GetValue() is False

    def test_every_global_key_is_covered_not_only_the_switch(self, tmp_path):
        """The fix is in the mirroring, so the tray icon and the connection
        block are protected the same way."""
        a = _started(tmp_path)
        b = _started(tmp_path)

        a.settings["general"]["show_tray_icon"] = False
        a.settings["connection"]["wpp_server"] = "http://192.0.2.10"
        a.save_settings()
        _unrelated_save(b)

        assert _stored(tmp_path, "show_tray_icon") is False
        assert _stored(tmp_path, "wpp_server") == "http://192.0.2.10"


class TestTheOtherAccountSeesTheChange:
    def test_its_next_save_pulls_the_shared_value(self, tmp_path):
        a = _started(tmp_path, general={"switch_behavior": "single"})
        b = _started(tmp_path, general={"switch_behavior": "single"})

        _choose(a, "keep_open")
        _unrelated_save(b)

        assert b.settings["general"]["switch_behavior"] == "keep_open"
        assert b._global_settings_snapshot["switch_behavior"] == "keep_open"

    def test_and_can_then_change_it_back(self, tmp_path):
        """Pulled into the snapshot too, so B choosing the value it started
        with is still read as a change once B has seen A's."""
        a = _started(tmp_path, general={"switch_behavior": "single"})
        b = _started(tmp_path, general={"switch_behavior": "single"})
        _choose(a, "keep_open")
        _unrelated_save(b)

        b.settings["general"]["switch_behavior"] = "single"
        b.save_settings()

        assert _stored(tmp_path, "switch_behavior") == "single"


class TestTwoExplicitChangesOfTheSameKey:
    def test_the_later_one_wins(self, tmp_path):
        a = _started(tmp_path, general={"switch_behavior": "single"})
        b = _started(tmp_path, general={"switch_behavior": "single"})

        _choose(a, "keep_open")
        _choose(b, "single")

        assert _stored(tmp_path, "switch_behavior") == "single"
        _unrelated_save(a)
        assert _stored(tmp_path, "switch_behavior") == "single"
        assert a.settings["general"]["switch_behavior"] == "single"

    def test_the_later_one_wins_through_the_local_copy_alone(self, tmp_path):
        """Not only through the dialog's direct write: a changed local value
        is written on that account's next save."""
        a = _started(tmp_path)
        b = _started(tmp_path)

        a.settings["general"]["show_tray_icon"] = False
        a.save_settings()
        b.settings["general"]["updates_enabled"] = False
        b.save_settings()
        b.settings["general"]["show_tray_icon"] = True
        b.save_settings()

        assert _stored(tmp_path, "show_tray_icon") is True
        assert _stored(tmp_path, "updates_enabled") is False


class TestASettingsImportIsWritten:
    def _export(self, tmp_path, general):
        path = tmp_path / "export.json"
        path.write_text(json.dumps(build_export({"general": general})), encoding="utf-8")
        return str(path)

    def test_the_imported_value_reaches_the_shared_file(self, tmp_path):
        a = _started(tmp_path, general={"switch_behavior": "single"})

        error, applied = a.import_settings_from_file(
            self._export(tmp_path, {"switch_behavior": "keep_open"}))

        assert (error, applied) == ("", 1)
        assert _stored(tmp_path, "switch_behavior") == "keep_open"
        a.apply_settings_live.assert_called_once()

    def test_even_when_it_equals_the_value_this_account_started_with(self, tmp_path):
        """By difference alone the import would read as "unchanged" here and
        the other account's value would be pulled over it. An import is an
        explicit choice, so it is written."""
        a = _started(tmp_path, general={"switch_behavior": "single"})
        b = _started(tmp_path, general={"switch_behavior": "single"})
        _choose(b, "keep_open")

        a.import_settings_from_file(self._export(tmp_path, {"switch_behavior": "single"}))

        assert _stored(tmp_path, "switch_behavior") == "single"
        assert a.settings["general"]["switch_behavior"] == "single"

    def test_a_key_the_file_does_not_carry_is_not_forced(self, tmp_path):
        a = _started(tmp_path, general={"switch_behavior": "single"})
        b = _started(tmp_path, general={"switch_behavior": "single"})
        _choose(b, "keep_open")

        a.import_settings_from_file(self._export(tmp_path, {"notifications_enabled": False}))

        assert _stored(tmp_path, "switch_behavior") == "keep_open"


    def test_a_shared_accounts_buffer_keys_go_to_the_install(self, tmp_path):
        """The keys a shared account answers to are the install's: the file's
        go there, the install's other keys stay, and the account's own copy
        (its keys if the box is unchecked) is left alone."""
        nb, ni = "virtual_buffer_next_buffer_hotkey", "virtual_buffer_next_item_hotkey"
        own = {nb: {"vk": 0x22, "mod": 3}, ni: {"vk": 0x28, "mod": 3}}
        AppSettings(str(tmp_path)).set("virtual_buffer_hotkeys", {nb: {"vk": 0x21, "mod": 3}})
        a = _started(tmp_path, general={"keyboard_shortcuts_shared": True, **own})

        error, applied = a.import_settings_from_file(
            self._export(tmp_path, {ni: {"vk": 0x26, "mod": 3}}))

        assert error == "" and applied
        assert _stored(tmp_path, "virtual_buffer_hotkeys") == {
            nb: {"vk": 0x21, "mod": 3}, ni: {"vk": 0x26, "mod": 3}}
        assert {k: a.settings["general"][k] for k in own} == own


class TestFirstRun:
    def test_no_shared_file_is_seeded_from_the_account(self, tmp_path):
        _started(tmp_path, general={"switch_behavior": "keep_open",
                                    "first_run": False})

        assert _stored(tmp_path, "switch_behavior") == "keep_open"
        assert _stored(tmp_path, "first_run") is False

    def test_a_key_the_shared_file_lacks_is_seeded_on_save(self, tmp_path):
        """Every save used to write every key, so the file ends up complete
        exactly as before; there was nobody's choice there to overwrite."""
        window = _started(tmp_path)

        window.save_settings()

        stored = json.loads(open(AppSettings(str(tmp_path))._path, encoding="utf-8").read())
        assert stored["wpp_api_key"] == window.settings["connection"]["wpp_api_key"]
        assert stored["switch_behavior"] == "single"

    def test_a_new_account_takes_the_install_wide_values(self, tmp_path):
        a = _started(tmp_path, general={"switch_behavior": "single"})
        _choose(a, "keep_open")

        fresh = _started(tmp_path, general={"switch_behavior": "single"})
        _unrelated_save(fresh)

        assert fresh.settings["general"]["switch_behavior"] == "keep_open"
        assert _stored(tmp_path, "switch_behavior") == "keep_open"


class TestWithoutABaseline:
    def test_a_half_started_window_never_writes_a_stale_copy(self, tmp_path):
        """_apply_global_settings() failing after it set _app_settings leaves
        no snapshot. With no baseline a stale copy and a choice look the
        same, so the shared value is kept rather than overwritten."""
        app = AppSettings(str(tmp_path))
        app.set("switch_behavior", "keep_open")
        window = _Window(tmp_path, general={"switch_behavior": "single"})
        window._app_settings = app

        window.save_settings()

        assert _stored(tmp_path, "switch_behavior") == "keep_open"
        assert window.settings["general"]["switch_behavior"] == "keep_open"


def _while_the_file_is_read(window, change):
    """Run `change` inside window's next app.all(): after the comparison, before
    the pull — where the Settings dialog's OK, which writes self.settings without
    `_save_lock`, can land during a background save."""
    app = window._app_settings
    real_all = app.all
    pending = [change]

    def _all():
        result = real_all()
        if pending:
            pending.pop()()
        return result

    app.all = _all


class TestAChangeMadeDuringTheSaveSurvives:
    """Reproduced by review with the write interleaved inside app.all(): the
    background save compared `language`, found it equal to the snapshot and
    read the file; OK set "en-US" meanwhile; the pull wrote "pt-BR" back over
    it, and OK's own save then found "equal to the snapshot" and wrote
    nothing. The choice was gone without a word."""

    def test_the_pull_leaves_it_and_the_next_save_writes_it(self, tmp_path):
        a = _started(tmp_path, general={"language": "pt-BR"})

        _while_the_file_is_read(
            a, lambda: a.settings["general"].__setitem__("language", "en-US"))
        _unrelated_save(a)

        assert a.settings["general"]["language"] == "en-US"
        assert _stored(tmp_path, "language") == "pt-BR"  # not written yet...

        a.save_settings()  # ...OK's own save, right after

        assert _stored(tmp_path, "language") == "en-US"
        assert a.settings["general"]["language"] == "en-US"

    def test_the_other_keys_are_still_pulled(self, tmp_path):
        a = _started(tmp_path, general={"language": "pt-BR", "switch_behavior": "single"})
        b = _started(tmp_path, general={"switch_behavior": "single"})
        _choose(b, "keep_open")

        _while_the_file_is_read(
            a, lambda: a.settings["general"].__setitem__("language", "en-US"))
        _unrelated_save(a)

        assert a.settings["general"]["switch_behavior"] == "keep_open"
        assert a._global_settings_snapshot["switch_behavior"] == "keep_open"

    def test_even_when_it_is_the_value_the_file_holds(self, tmp_path):
        """The snapshot keeps the value compared, not the file's. From the
        file it would read "unchanged" whenever the new value and the file
        agree — here B set "en-US" and A's OK chose "en-US" during the save —
        and the next save would pull whatever the file says by then instead
        of writing the choice."""
        a = _started(tmp_path, general={"language": "pt-BR"})
        b = _started(tmp_path, general={"language": "pt-BR"})
        b.settings["general"]["language"] = "en-US"
        b.save_settings()

        _while_the_file_is_read(
            a, lambda: a.settings["general"].__setitem__("language", "en-US"))
        _unrelated_save(a)

        assert a.settings["general"]["language"] == "en-US"
        assert a._global_settings_snapshot["language"] == "pt-BR"
        # Another account changes it before A's OK saves: A's choice is
        # written then, like any change saved after another account's — the
        # later write wins.
        AppSettings(str(tmp_path)).set("language", "es-ES")
        a.save_settings()
        assert _stored(tmp_path, "language") == "en-US"

    def test_a_change_back_during_the_save_of_the_first(self, tmp_path):
        """The written branch: A's save writes "keep_open" while OK sets
        "single" back. The snapshot becomes "keep_open", so "single" is a
        change on the next save and is written."""
        a = _started(tmp_path, general={"switch_behavior": "single"})
        a.settings["general"]["switch_behavior"] = "keep_open"

        _while_the_file_is_read(
            a, lambda: a.settings["general"].__setitem__("switch_behavior", "single"))
        a.save_settings()
        assert _stored(tmp_path, "switch_behavior") == "keep_open"
        assert a.settings["general"]["switch_behavior"] == "single"

        a.save_settings()

        assert _stored(tmp_path, "switch_behavior") == "single"



# ── The Settings dialog writes back only what was changed in it ─────────────
# Reproduced by review: OK wrote every install-wide control back, touched or
# not. (i) A's dialog opens on "single", B chooses "keep_open", A presses OK
# without touching the radio: app.json says "single" again, no save needed in
# between. (ii) The General/connection keys the same way, through a
# background save between the opening and OK. And an untouched OK in A
# switched A's language, because B had changed it.

_LANGS = ["pt-BR", "en-US", "es-ES"]

#: Global keys the dialog has no control for, and why. Together with
#: _global_control_values() they must cover _GENERAL_GLOBAL/_CONNECTION_GLOBAL.
NOT_EDITED_BY_THE_DIALOG = {
    "first_run": "set by the first-run questions",
    "hotkey_first_run_asked": "set by the first-run questions",
    "api_type_first_run_asked": "set by the first-run questions",
    "neonize_offer_asked": "set when the one-time Neonize notice is shown",
    "background_on_close": "the older on/off form of close_action, only read while close_action is empty",
    "autostart": ("the box mirrors the Windows Run entry and is applied through "
                  "MainWindow._apply_autostart() only when it differs from it"),
}

#: A value other than the default for each key the dialog edits.
_ANOTHER_VALUE = {
    "language": "es-ES",
    "updates_enabled": False,
    "alpha_updates_enabled": True,
    "background_update_downloads": True,
    "update_on_exit": True,
    "start_hidden": True,
    "close_action": "ask",
    "remove_button_shortcuts": True,
    "update_ready_action": "notify",
    "wpp_all_updates": True,
    "show_tray_icon": False,
    "switch_behavior": "keep_open",
    "wpp_custom_api": True,
    "wpp_engine": "custom",
    "wpp_server": "http://192.0.2.10",
    "wpp_ws_server": "ws://192.0.2.10",
    "wpp_api_key": "outra-chave",
    "neonize_port": 7300,
}


class _Combo:
    def __init__(self):
        self.selection = -1

    def SetSelection(self, index):
        self.selection = index

    def GetSelection(self):
        return self.selection


class _SettingsDialog(_Dialog):
    """SettingsDialog with its install-wide controls only, driving the real
    load and apply halves."""

    def __init__(self, main_window):
        super().__init__(main_window)
        self._lang_codes = list(_LANGS)
        self._lang_combo = _Combo()
        self._updates_check = _Radio()
        self._alpha_updates_check = _Radio()
        self._background_updates_check = _Radio()
        self._update_on_exit_check = _Radio()
        self._start_hidden_check = _Radio()
        self._close_action_choice = _Combo()
        self._update_ready_choice = _Combo()
        self._wpp_all_updates_check = _Radio()
        self._tray_icon_check = _Radio()
        # greyed out with the tray icon off (_update_tray_fields_state)
        self._hide_tray_unread_check = _Check()
        self._remove_shortcuts_check = _Radio()
        self._custom_api_check = _Radio()
        self._engine_choice = _Combo()
        self._server_field = _Radio("")
        self._ws_server_field = _Radio("")
        self._api_key_field = _Radio("")
        self._neonize_port = 0

    def _set_port_slot(self, key, port):
        """The Advanced page's box (ui/dialogs/advanced_tab.py), reduced to the
        bridge's value, which is the only one this half of the dialog reads."""
        assert key == "neonize"
        self._neonize_port = port or 0

    def _neonize_port_value(self):
        return self._neonize_port

    _close_action_value = SettingsDialog._close_action_value
    _set_close_action_value = SettingsDialog._set_close_action_value
    _global_control_values = SettingsDialog._global_control_values
    _load_install_wide_values = SettingsDialog._load_install_wide_values
    _update_tray_fields_state = SettingsDialog._update_tray_fields_state
    _apply_install_wide_values = SettingsDialog._apply_install_wide_values
    _engine_takes_effect_now = SettingsDialog._engine_takes_effect_now


def _opened(window):
    window.i18n.language = window.settings["general"].get("language") or "pt-BR"
    dialog = _SettingsDialog(window)
    dialog._load_install_wide_values()
    return dialog


def _ok(dialog):
    """What OK (or Apply) does with the install-wide half, then its save.
    Returns whether the language changed."""
    language_changed = dialog._apply_install_wide_values()
    dialog.main_window.save_settings()
    return language_changed


def _section_of(key):
    return "connection" if key in _CONNECTION_GLOBAL else "general"


def _change_elsewhere(window, key, value):
    window.settings[_section_of(key)][key] = value
    if key == "wpp_engine":
        # An engine is stored with the switch that goes with it.
        window.settings["connection"]["wpp_custom_api"] = engines.uses_custom_api(value)
    window.save_settings()


def _set_control(dialog, key, value):
    if key == "language":
        dialog._lang_combo.SetSelection(_LANGS.index(value))
    elif key == "wpp_engine":
        dialog._engine_choice.SetSelection(engines.index_of(value))
    elif key == "neonize_port":
        dialog._neonize_port = value
    elif key == "update_ready_action":
        dialog._update_ready_choice.SetSelection(("ask", "notify").index(value))
    elif key == "close_action":
        dialog._close_action_choice.SetSelection(("background", "exit", "ask").index(value))
    elif key == "switch_behavior":
        dialog._switch_behavior_keep_open_rb.SetValue(value == "keep_open")
        dialog._switch_behavior_single_rb.SetValue(value != "keep_open")
    else:
        control = {
            "updates_enabled": dialog._updates_check,
            "alpha_updates_enabled": dialog._alpha_updates_check,
            "background_update_downloads": dialog._background_updates_check,
            "update_on_exit": dialog._update_on_exit_check,
            "start_hidden": dialog._start_hidden_check,
            "wpp_all_updates": dialog._wpp_all_updates_check,
            "show_tray_icon": dialog._tray_icon_check,
            "remove_button_shortcuts": dialog._remove_shortcuts_check,
            "wpp_custom_api": dialog._custom_api_check,
            "wpp_server": dialog._server_field,
            "wpp_ws_server": dialog._ws_server_field,
            "wpp_api_key": dialog._api_key_field,
        }[key]
        control.SetValue(value)


def _chosen_key(node):
    """KEY of `choices[KEY] = ...`: a choice handed to choose_global_settings()."""
    if (isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Subscript)
            and isinstance(node.targets[0].slice, ast.Constant)
            and ast.unparse(node.targets[0].value) == "choices"):
        return node.targets[0].slice.value
    return None


def _written_key(node):
    """KEY of `<...settings...>[KEY] = ...` or `<...settings...>.set(KEY, ...)`."""
    if (isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Subscript)
            and isinstance(node.targets[0].slice, ast.Constant)
            and "settings" in ast.unparse(node.targets[0].value)):
        return node.targets[0].slice.value
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "set" and node.args
            and isinstance(node.args[0], ast.Constant)
            and "settings" in ast.unparse(node.func.value)):
        return node.args[0].value
    return None


def _under_guard(node, parents, key):
    """Inside `if self._global_control_changed(KEY, ...):`, same KEY."""
    while node in parents:
        node = parents[node]
        if (isinstance(node, ast.If) and isinstance(node.test, ast.Call)
                and ast.unparse(node.test.func) == "self._global_control_changed"
                and isinstance(node.test.args[0], ast.Constant)
                and node.test.args[0].value == key):
            return True
    return False


class TestEveryInstallWideControlIsKnown:
    def test_the_dialog_edits_global_keys_and_the_rest_are_named(self, tmp_path):
        every = set(_GENERAL_GLOBAL) | set(_CONNECTION_GLOBAL)
        edited = set(_opened(_started(tmp_path))._global_control_values())

        assert edited <= every
        assert every - edited == set(NOT_EDITED_BY_THE_DIALOG)
        assert set(_ANOTHER_VALUE) == edited

    def test_every_global_write_on_ok_is_a_guarded_choice(self):
        """By source, for _apply_values() itself, which no stub can run. A
        global key reaches the shared file only as a choice, each behind the
        check for its own key: one chosen unguarded would bring the untouched
        -OK bug back, and one written to the settings directly would skip
        choose_global_settings() -- by difference it can be lost, and without
        the save lock it races a background save."""
        every = set(_GENERAL_GLOBAL) | set(_CONNECTION_GLOBAL)
        guarded, unguarded, direct, port = set(), [], [], []
        for name in ("_apply_values", "_apply_install_wide_values", "_apply_switch_behavior"):
            tree = ast.parse(textwrap.dedent(inspect.getsource(getattr(SettingsDialog, name))))
            parents = {child: node for node in ast.walk(tree)
                       for child in ast.iter_child_nodes(node)}
            for node in ast.walk(tree):
                key = _written_key(node)
                if key == "wpp_port":
                    port.append(_under_guard(node, parents, key))
                if key in every:
                    direct.append(f"{name}: {key}")
                key = _chosen_key(node)
                if key not in every:
                    continue
                if _under_guard(node, parents, key):
                    guarded.add(key)
                else:
                    unguarded.append(f"{name}: {key}")

        assert direct == []
        assert unguarded == []
        assert guarded == set(_ANOTHER_VALUE)
        # The port is this account's own, not install-wide: written every
        # time, as before.
        assert port == [False]


class TestAnUntouchedDialogDoesNotUndoAnotherAccount:
    def test_the_account_switch_choice(self, tmp_path):
        """(i): no save in between — the radio went straight to the file."""
        a = _started(tmp_path, general={"switch_behavior": "single"})
        b = _started(tmp_path, general={"switch_behavior": "single"})
        dialog = _opened(a)

        _choose(b, "keep_open")
        _ok(dialog)

        assert _stored(tmp_path, "switch_behavior") == "keep_open"
        assert a.settings["general"]["switch_behavior"] == "keep_open"

    @pytest.mark.parametrize("key", sorted(_ANOTHER_VALUE))
    def test_any_key_through_a_background_save(self, tmp_path, key):
        """(ii): the background save pulls B's value into A's copy and
        snapshot, so OK writing the control back read as A's change."""
        a = _started(tmp_path)
        b = _started(tmp_path)
        dialog = _opened(a)

        _change_elsewhere(b, key, _ANOTHER_VALUE[key])
        _unrelated_save(a)
        _ok(dialog)

        assert _stored(tmp_path, key) == _ANOTHER_VALUE[key]
        assert a.settings[_section_of(key)][key] == _ANOTHER_VALUE[key]

    @pytest.mark.parametrize("key", sorted(_ANOTHER_VALUE))
    def test_any_key_with_no_save_in_between(self, tmp_path, key):
        a = _started(tmp_path)
        b = _started(tmp_path)
        dialog = _opened(a)

        _change_elsewhere(b, key, _ANOTHER_VALUE[key])
        _ok(dialog)

        assert _stored(tmp_path, key) == _ANOTHER_VALUE[key]

    def test_nor_switches_this_windows_language(self, tmp_path):
        """B changed it, A's copy pulled it, A's dialog shows it: OK without
        touching the combo is not A choosing a language."""
        a = _started(tmp_path, general={"language": "pt-BR"})
        b = _started(tmp_path, general={"language": "pt-BR"})
        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)
        dialog = _opened(a)
        a.i18n.language = "pt-BR"  # what A is still showing

        assert _ok(dialog) is False
        assert _stored(tmp_path, "language") == "en-US"

    def test_nor_touches_the_tray_icon(self, tmp_path):
        a = _started(tmp_path, general={"show_tray_icon": False})
        b = _started(tmp_path, general={"show_tray_icon": False})
        dialog = _opened(a)

        _change_elsewhere(b, "show_tray_icon", True)
        _unrelated_save(a)
        # The pulled value itself brings the icon up (see TestAPulledValue);
        # what matters here is that OK does not act on it a second time.
        a._init_tray.reset_mock()
        _ok(dialog)

        a._init_tray.assert_not_called()


class TestAChangeMadeInTheDialogIsWritten:
    @pytest.mark.parametrize("key", sorted(_ANOTHER_VALUE))
    def test_every_control(self, tmp_path, key):
        a = _started(tmp_path)
        dialog = _opened(a)

        _set_control(dialog, key, _ANOTHER_VALUE[key])
        _ok(dialog)

        assert _stored(tmp_path, key) == _ANOTHER_VALUE[key]
        assert a.settings[_section_of(key)][key] == _ANOTHER_VALUE[key]

    def test_and_wins_over_an_earlier_change_elsewhere(self, tmp_path):
        a = _started(tmp_path)
        b = _started(tmp_path)
        dialog = _opened(a)

        _change_elsewhere(b, "wpp_server", "http://192.0.2.10")
        _unrelated_save(a)
        dialog._server_field.SetValue("http://192.0.2.20")
        _ok(dialog)
        _unrelated_save(b)

        assert _stored(tmp_path, "wpp_server") == "http://192.0.2.20"
        assert b.settings["connection"]["wpp_server"] == "http://192.0.2.20"
        assert a.wpp_server == "http://192.0.2.20"

    def test_a_language_chosen_here_switches_the_window(self, tmp_path):
        a = _started(tmp_path, general={"language": "pt-BR"})
        b = _started(tmp_path, general={"language": "pt-BR"})
        dialog = _opened(a)

        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)
        dialog._lang_combo.SetSelection(_LANGS.index("es-ES"))

        assert _ok(dialog) is True
        assert _stored(tmp_path, "language") == "es-ES"

    def test_the_tray_icon_follows_a_change_made_here(self, tmp_path):
        a = _started(tmp_path, general={"show_tray_icon": False})
        dialog = _opened(a)

        dialog._tray_icon_check.SetValue(True)
        _ok(dialog)

        a._init_tray.assert_called_once()

    def test_ok_after_apply_does_not_write_it_again(self, tmp_path):
        """What Apply wrote is the new baseline: OK right after, untouched
        since, is not a second choice over B's change in between."""
        a = _started(tmp_path)
        b = _started(tmp_path)
        dialog = _opened(a)
        dialog._server_field.SetValue("http://192.0.2.20")
        dialog._lang_combo.SetSelection(_LANGS.index("en-US"))
        assert _ok(dialog) is True  # Apply

        _change_elsewhere(b, "wpp_server", "http://192.0.2.30")
        assert _ok(dialog) is False  # OK

        assert _stored(tmp_path, "wpp_server") == "http://192.0.2.30"


# ── A choice made in the dialog is explicit, not inferred ────────────────────
# Reproduced by review, three events: A's dialog opens on "pt-BR"; B sets
# "en-US" and a background save in A pulls it (A's snapshot "en-US"); B sets
# "es-ES"; the user of A picks "en-US" and presses OK. Equal to the snapshot,
# so by difference the save read "unchanged", pulled "es-ES", and A's choice --
# the newest of the three -- was gone without a word.


class TestADialogChoiceIsExplicit:
    def test_three_events_the_latest_choice_wins(self, tmp_path):
        a = _started(tmp_path, general={"language": "pt-BR"})
        b = _started(tmp_path, general={"language": "pt-BR"})
        dialog = _opened(a)

        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)
        assert a._global_settings_snapshot["language"] == "en-US"
        _change_elsewhere(b, "language", "es-ES")
        dialog._lang_combo.SetSelection(_LANGS.index("en-US"))
        _ok(dialog)

        assert _stored(tmp_path, "language") == "en-US"
        assert a.settings["general"]["language"] == "en-US"
        _unrelated_save(b)
        assert b.settings["general"]["language"] == "en-US"

    @pytest.mark.parametrize("key", sorted(_ANOTHER_VALUE))
    def test_for_every_key_the_dialog_edits(self, tmp_path, key):
        """The same three events for each key: the value chosen is the one
        pulled in between, and another account moved on since."""
        a = _started(tmp_path)
        b = _started(tmp_path)
        dialog = _opened(a)
        chosen = _ANOTHER_VALUE[key]
        later = {"language": "en-US", "wpp_server": "http://192.0.2.99",
                 "wpp_ws_server": "ws://192.0.2.99", "wpp_api_key": "terceira"}.get(
                     key, dialog._loaded_global_values[key])

        _change_elsewhere(b, key, chosen)
        _unrelated_save(a)
        _change_elsewhere(b, key, later)
        _set_control(dialog, key, chosen)
        _ok(dialog)

        assert _stored(tmp_path, key) == chosen

    def test_a_choice_made_during_a_running_save_is_not_pulled_over(self, tmp_path):
        """The TOCTOU: a background save compares a key, reads the file, and
        pulls -- two steps. OK used to write the local copy with no lock, so
        its write could land between them (interleaved here inside app.all(),
        as the tests above do). The choice now takes effect at once and stays
        pending until written, so that pull leaves it alone."""
        a = _started(tmp_path, general={"language": "pt-BR"})
        b = _started(tmp_path, general={"language": "pt-BR"})
        dialog = _opened(a)
        _change_elsewhere(b, "language", "en-US")
        dialog._lang_combo.SetSelection(_LANGS.index("es-ES"))

        seen_during_the_pull = []
        ok_thread = []

        def _ok_now():
            thread = threading.Thread(target=dialog._apply_install_wide_values)
            ok_thread.append(thread)
            thread.start()
            thread.join(0.3)
            seen_during_the_pull.append(a.settings["general"]["language"])

        _while_the_file_is_read(a, _ok_now)
        _unrelated_save(a)
        ok_thread[0].join(5)

        assert not ok_thread[0].is_alive()
        assert seen_during_the_pull == ["es-ES"]  # without waiting
        assert _stored(tmp_path, "language") == "es-ES"
        assert a.settings["general"]["language"] == "es-ES"

    def test_an_import_still_writes_what_the_file_carries(self, tmp_path):
        """Not a regression of the import path the dialog now shares."""
        a = _started(tmp_path, general={"switch_behavior": "single"})
        b = _started(tmp_path, general={"switch_behavior": "single"})
        _choose(b, "keep_open")
        path = tmp_path / "export.json"
        path.write_text(json.dumps(build_export({"general": {"switch_behavior": "single"}})),
                        encoding="utf-8")

        a.import_settings_from_file(str(path))

        assert _stored(tmp_path, "switch_behavior") == "single"


# ── The dialog opens on the value in effect, and a pulled value is applied ───
# A value another account chose reached this copy only on this account's next
# save, and the dialog loaded language, updates, tray and connection from that
# copy -- the account-switch radio alone read the shared file.


class TestTheDialogShowsTheSharedValue:
    @pytest.mark.parametrize("key", sorted(_ANOTHER_VALUE))
    def test_with_no_save_in_between(self, tmp_path, key):
        a = _started(tmp_path)
        b = _started(tmp_path)

        _change_elsewhere(b, key, _ANOTHER_VALUE[key])
        dialog = _opened(a)

        assert dialog._global_control_values()[key] == _ANOTHER_VALUE[key]
        # And that is the baseline: OK untouched writes nothing back.
        _ok(dialog)
        assert _stored(tmp_path, key) == _ANOTHER_VALUE[key]

    def test_opening_does_not_wait_for_a_save_in_progress(self, tmp_path):
        """Reconciling the local copy before loading took _save_lock on the UI
        thread, so opening Settings waited for whatever save held it (then
        also a sync's database write). The values are read from the shared
        file instead, under its own lock only."""
        a = _started(tmp_path)
        b = _started(tmp_path)
        _change_elsewhere(b, "wpp_server", "http://192.0.2.10")
        opened = []

        with a._save_lock:  # a save on another thread, mid-write
            worker = threading.Thread(target=lambda: opened.append(_opened(a)))
            worker.start()
            worker.join(2)
            finished_while_held = not worker.is_alive()
        worker.join(5)

        assert finished_while_held
        assert opened[0]._server_field.GetValue() == "http://192.0.2.10"

    def test_a_legacy_install_shows_its_own_copy(self, tmp_path):
        """No shared file (no global_dir): the account's copy is all there is."""
        window = _Window(tmp_path, general={"updates_enabled": False})

        dialog = _opened(window)

        assert dialog._updates_check.GetValue() is False


class _Icon:
    def __init__(self):
        self.removed = False

    def RemoveIcon(self):
        self.removed = True

    def Destroy(self):
        pass


class TestAPulledValue:
    def test_the_tray_icon_comes_up_when_another_account_turns_it_on(self, tmp_path):
        a = _started(tmp_path, general={"show_tray_icon": False})
        b = _started(tmp_path, general={"show_tray_icon": False})

        _change_elsewhere(b, "show_tray_icon", True)
        _unrelated_save(a)

        a._init_tray.assert_called_once()

    def test_and_goes_away_when_it_is_turned_off_on_a_visible_window(self, tmp_path):
        a = _started(tmp_path)
        b = _started(tmp_path)
        icon = a.tray_icon = _Icon()

        _change_elsewhere(b, "show_tray_icon", False)
        _unrelated_save(a)

        assert icon.removed is True
        assert a.tray_icon is None

    @pytest.mark.parametrize("hidden", ["_window_hidden", "background_mode"])
    def test_but_stays_while_the_window_is_hidden(self, tmp_path, hidden):
        """Without the icon only the hotkey or another account's switch could
        bring a hidden window back; nobody chose that for this window."""
        a = _started(tmp_path)
        b = _started(tmp_path)
        icon = a.tray_icon = _Icon()
        setattr(a, hidden, True)

        _change_elsewhere(b, "show_tray_icon", False)
        _unrelated_save(a)
        assert a.tray_icon is icon and icon.removed is False

        setattr(a, hidden, False)  # what restore_window() does, then:
        a._sync_tray_icon_with_setting()
        assert a.tray_icon is None and icon.removed is True

    def test_nothing_is_applied_once_the_window_is_shutting_down(self, tmp_path):
        """The teardown's last saves still pull, after _perform_shutdown()
        removed the icon; one created then is never removed (os._exit)."""
        a = _started(tmp_path, general={"show_tray_icon": False})
        b = _started(tmp_path, general={"show_tray_icon": False})
        a._shutting_down = True

        _change_elsewhere(b, "show_tray_icon", True)
        _unrelated_save(a)

        a._init_tray.assert_not_called()

    def test_a_pull_before_the_window_has_a_tray_attribute(self, tmp_path):
        a = _started(tmp_path, general={"show_tray_icon": False})
        b = _started(tmp_path, general={"show_tray_icon": False})
        del a.tray_icon

        _change_elsewhere(b, "show_tray_icon", True)
        _unrelated_save(a)

        a._init_tray.assert_called_once()

    def test_restoring_the_window_applies_a_deferred_change(self):
        source = inspect.getsource(MainWindow.restore_window)
        assert "self._sync_tray_icon_with_setting()" in source

    def _showing(self, tmp_path, language, active):
        """A started window showing `language`, the real I18n on it, and
        apply_language_changes() -- the repaint itself -- recorded."""
        window = _started(tmp_path, general={"language": language})
        window.i18n = I18n(window)
        window.i18n.get_language()
        window.apply_language_changes = Mock()
        window._main_window_active = active
        return window

    def test_the_language_switches_the_whole_window_when_it_is_not_active(self, tmp_path):
        """Product decision: an install has one interface language, so a
        language chosen in another account reaches this window too -- the
        whole window at once, as the Settings dialog's OK does."""
        a = self._showing(tmp_path, "pt-BR", active=False)
        b = _started(tmp_path, general={"language": "pt-BR"})

        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)

        assert a.i18n.language == "en-US"
        a.apply_language_changes.assert_called_once()

    def test_but_not_under_the_users_focus_it_waits_for_the_window_to_lose_it(self, tmp_path):
        """With the window active, renaming the focused control would have
        NVDA read it again in another language. The switch waits for the
        deactivation, which _on_window_activate() reports."""
        a = self._showing(tmp_path, "pt-BR", active=True)
        a._set_bookmark_zero_hotkey = Mock()
        b = _started(tmp_path, general={"language": "pt-BR"})

        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)
        assert a.i18n.language == "pt-BR"
        a.apply_language_changes.assert_not_called()

        a._on_window_activate(Mock(GetActive=Mock(return_value=False)))

        assert a.i18n.language == "en-US"
        a.apply_language_changes.assert_called_once()

    def test_a_string_drawn_while_it_waits_does_not_switch_it_first(self, tmp_path):
        """I18n.t() refreshes the language on every lookup so that no instance
        answers in the pt-BR it starts with. On the window's own instance that
        read the settings the pull had just updated: the next row drawn came
        out in the new language over a window still in the old one, and the
        deferred switch then found "already showing it" and never repainted
        the rest. The window's instance keeps what it shows until it is
        asked."""
        a = self._showing(tmp_path, "pt-BR", active=True)
        a._set_bookmark_zero_hotkey = Mock()
        b = _started(tmp_path, general={"language": "pt-BR"})
        portuguese = a.i18n.t("no_pairing_code_received")

        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)
        assert a.settings["general"]["language"] == "en-US"  # pulled

        assert a.i18n.t("no_pairing_code_received") == portuguese
        assert a.i18n.language == "pt-BR"
        a.apply_language_changes.assert_not_called()

        a._on_window_activate(Mock(GetActive=Mock(return_value=False)))

        assert a.i18n.language == "en-US"
        assert a.i18n.t("no_pairing_code_received") != portuguese
        a.apply_language_changes.assert_called_once()

    @pytest.mark.parametrize("call_window", ["voice_call_window", "_incoming_call_dialogs"])
    def test_nor_while_a_call_window_has_the_focus(self, tmp_path, call_window):
        """During a call the main window is inactive, but the call frame or
        the ringing popup holds the focus -- and they are relabelled too."""
        a = self._showing(tmp_path, "pt-BR", active=False)
        a._set_bookmark_zero_hotkey = Mock()
        if call_window == "voice_call_window":
            a.voice_call_window = Mock(IsShown=Mock(return_value=True))
        else:
            a._incoming_call_dialogs = {"call-1": object()}
        b = _started(tmp_path, general={"language": "pt-BR"})

        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)
        a.apply_language_changes.assert_not_called()

        # The call ends; focus comes back to the main window and leaves it.
        if call_window == "voice_call_window":
            a.voice_call_window.IsShown.return_value = False
        else:
            a._incoming_call_dialogs.clear()
        a._on_window_activate(Mock(GetActive=Mock(return_value=True)))
        a._on_window_activate(Mock(GetActive=Mock(return_value=False)))

        assert a.i18n.language == "en-US"
        a.apply_language_changes.assert_called_once()

    def _in_a_call_when_the_language_arrives(self, tmp_path):
        """A on a call (its call frame holds the focus, the main window is
        inactive) while B changes the language: the switch is pending."""
        a = self._showing(tmp_path, "pt-BR", active=False)
        a._set_bookmark_zero_hotkey = Mock()
        a._active_voice_call = {"peer_jid": "5511999999999@s.whatsapp.net"}
        a.voice_call_window = Mock(IsShown=Mock(return_value=True))
        a.call_video_image = Mock()
        b = _started(tmp_path, general={"language": "pt-BR"})
        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)
        a.apply_language_changes.assert_not_called()
        return a

    @staticmethod
    def _end_the_call(window, focus_returns_to_the_main_window):
        """_sync_voice_call_bar() with no call hides the frame. Windows
        activates the next window inside that Hide(), synchronously."""
        def _hide():
            window.voice_call_window.IsShown.return_value = False
            if focus_returns_to_the_main_window:
                window._main_window_active = True
        window.voice_call_window.Hide.side_effect = _hide
        window._active_voice_call = None
        window._sync_voice_call_bar()

    def test_the_call_ending_switches_it_when_focus_goes_to_another_program(self, tmp_path):
        """The main window gets no activation change at all then, so its
        deactivation cannot be what applies the language."""
        a = self._in_a_call_when_the_language_arrives(tmp_path)

        self._end_the_call(a, focus_returns_to_the_main_window=False)

        assert a.i18n.language == "en-US"
        a.apply_language_changes.assert_called_once()

    def test_and_waits_when_the_main_window_takes_the_focus_back(self, tmp_path):
        a = self._in_a_call_when_the_language_arrives(tmp_path)

        self._end_the_call(a, focus_returns_to_the_main_window=True)
        a.apply_language_changes.assert_not_called()

        a._on_window_activate(Mock(GetActive=Mock(return_value=False)))
        a.apply_language_changes.assert_called_once()

    @pytest.mark.parametrize("closing", ["_close_incoming_call_dialog",
                                         "_forget_incoming_call_dialog"])
    def test_a_ringing_popup_closing_switches_it(self, tmp_path, closing):
        a = self._showing(tmp_path, "pt-BR", active=False)
        a._incoming_call_dialogs = {"call-1": Mock()}
        a._sync_incoming_call_bar = Mock()
        b = _started(tmp_path, general={"language": "pt-BR"})
        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)
        a.apply_language_changes.assert_not_called()

        getattr(a, closing)("call-1")

        assert a.i18n.language == "en-US"
        a.apply_language_changes.assert_called_once()

    def test_a_language_the_window_already_shows_repaints_nothing(self, tmp_path):
        """Changed and changed back before the window lost focus."""
        a = self._showing(tmp_path, "pt-BR", active=True)
        a._set_bookmark_zero_hotkey = Mock()
        b = _started(tmp_path, general={"language": "pt-BR"})

        _change_elsewhere(b, "language", "en-US")
        _unrelated_save(a)
        _change_elsewhere(b, "language", "pt-BR")
        _unrelated_save(a)
        a._on_window_activate(Mock(GetActive=Mock(return_value=False)))

        a.apply_language_changes.assert_not_called()
        assert a._pending_language_switch is False

    def test_the_connection_this_process_uses_stays(self, tmp_path):
        """self.wpp_* say where this process's session lives; moving them
        mid-session abandons its Node. They change at the next start."""
        a = _started(tmp_path)
        b = _started(tmp_path)
        a.wpp_server = a.settings["connection"]["wpp_server"]
        a.wpp_custom_api = a.settings["connection"]["wpp_custom_api"]

        _change_elsewhere(b, "wpp_server", "http://192.0.2.10")
        _change_elsewhere(b, "wpp_custom_api", True)
        _unrelated_save(a)

        assert a.settings["connection"]["wpp_server"] == "http://192.0.2.10"
        assert a.wpp_server == "http://127.0.0.1"
        assert a.wpp_custom_api is False


def _running_on(global_dir, engine):
    """A window as __init__ leaves it after starting on ``engine``."""
    _change_elsewhere(_started(global_dir), "wpp_engine", engine)
    window = _started(global_dir)
    connection = window.settings["connection"]
    window.wpp_engine = engine
    window.wpp_custom_api = connection["wpp_custom_api"]
    window.wpp_server = connection["wpp_server"]
    window.wpp_ws_server = connection["wpp_ws_server"]
    window.wpp_api_key = connection["wpp_api_key"]
    return window


class TestANewEngineWaitsForTheRestart:
    """Settings stores the engine at once, and the process keeps the API it
    started with. A client on Neonize that took wpp_custom_api=False from the
    dialog went through _stop_wpp_server() as a WPPConnect one: the audit said
    "no node pid to kill", the bridge stayed on port 6300 with nobody to stop
    it (the exit is os._exit, so no atexit either), and the next start, seeing
    the port taken, fell back to the startup dialog before the window."""

    def test_leaving_neonize_keeps_the_process_on_the_bridge(self, tmp_path):
        window = _running_on(tmp_path, engines.NEONIZE)
        dialog = _opened(window)
        _set_control(dialog, "wpp_engine", engines.WPPCONNECT)
        _set_control(dialog, "wpp_custom_api", False)

        _ok(dialog)

        assert _stored(tmp_path, "wpp_engine") == engines.WPPCONNECT
        assert _stored(tmp_path, "wpp_custom_api") is False
        assert window.wpp_custom_api is True
        assert profile_is_local(window) is False    # _stop_wpp_server() stops the bridge

    def test_leaving_wppconnect_keeps_the_address_of_the_live_session(self, tmp_path):
        window = _running_on(tmp_path, engines.WPPCONNECT)
        dialog = _opened(window)
        _set_control(dialog, "wpp_engine", engines.CUSTOM)
        _set_control(dialog, "wpp_custom_api", True)
        _set_control(dialog, "wpp_server", "http://192.0.2.10")
        _set_control(dialog, "wpp_ws_server", "ws://192.0.2.10")
        _set_control(dialog, "wpp_api_key", "outra-chave")

        _ok(dialog)

        assert _stored(tmp_path, "wpp_server") == "http://192.0.2.10"
        assert window.wpp_custom_api is False
        assert window.wpp_server == "http://127.0.0.1"
        assert window.wpp_ws_server == "ws://127.0.0.1"
        assert window.wpp_api_key != "outra-chave"

    def test_a_custom_servers_own_address_still_follows_live(self, tmp_path):
        window = _running_on(tmp_path, engines.CUSTOM)
        dialog = _opened(window)
        _set_control(dialog, "wpp_server", "http://192.0.2.10")

        _ok(dialog)

        assert window.wpp_server == "http://192.0.2.10"

    def test_the_port_waits_too_by_source(self):
        """_apply_values() itself is out of a stub's reach. The new engine's
        port would send this process's close-session to a server it never
        used, and a session it cannot close is hard-killed on the way out."""
        tree = ast.parse(textwrap.dedent(inspect.getsource(SettingsDialog._apply_values)))
        parents = {child: node for node in ast.walk(tree)
                   for child in ast.iter_child_nodes(node)}
        writes = [node for node in ast.walk(tree)
                  if isinstance(node, ast.Assign)
                  and ast.unparse(node.targets[0]) == "self.main_window.wpp_port"]

        assert len(writes) == 1
        guard = parents[writes[0]]
        assert isinstance(guard, ast.If)
        assert ast.unparse(guard.test) == "self._engine_takes_effect_now()"


class TestEveryReconciliationHoldsTheGlobalLock:
    def test_by_source(self):
        """One reconciliation at a time: two interleaving would each write its
        own snapshot. _reconcile_global_settings() is only ever reached through
        _persist_global_settings(), under _global_lock. Every module MainWindow
        is made of, so a call added to another mixin is held to the same rule."""
        package = Path(settings_module.__file__).parent
        modules = sorted(package.glob("*.py")) + [package.parent / "main.py"]

        bare = [f"{module.name}:{line}" for module in modules
                for line in _bare_reconciliations(module)]

        assert bare == []


def _bare_reconciliations(module):
    """Lines of `_reconcile_global_settings(...)` calls not under _global_lock."""
    tree = ast.parse(module.read_text(encoding="utf-8"))
    parents = {child: node for node in ast.walk(tree)
               for child in ast.iter_child_nodes(node)}
    bare = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_reconcile_global_settings"):
            continue
        up, held = node, False
        while up in parents and not held:
            up = parents[up]
            held = (isinstance(up, ast.With) and any(
                ast.unparse(item.context_expr) == "self._global_lock"
                for item in up.items)
                # The exit flush, which takes it with a deadline.
                or isinstance(up, ast.Try) and any(
                    ast.unparse(step) == "self._global_lock.release()"
                    for step in up.finalbody))
        if not held:
            bare.append(node.lineno)
    return bare
