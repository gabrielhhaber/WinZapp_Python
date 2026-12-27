"""Issue #1203, phase 2: the live translation defaults window, opened from
Settings, keeps its choice as a draft until Settings' OK or Apply."""

import main_window.call_translation as call_translation
from main_window.call_translation import CallTranslationMixin
from ui.dialogs.settings_dialog import SettingsDialog


class _App:
    def __init__(self, saved=None, fail=False):
        self.values = {"call_translation": saved} if saved else {}
        self.fail = fail
        self.sets = []

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        if self.fail:
            raise OSError("disk")
        self.sets.append((key, value))
        self.values[key] = value


class _I18n:
    language = "en-US"

    def t(self, key):
        return key


class _Window:
    open_live_translation_settings = CallTranslationMixin.open_live_translation_settings
    commit_live_translation_draft = CallTranslationMixin.commit_live_translation_draft
    _save_live_translation_defaults = CallTranslationMixin._save_live_translation_defaults
    _live_translation_languages = CallTranslationMixin._live_translation_languages

    def __init__(self, app):
        self._app_settings = app
        self.i18n = _I18n()
        self.said = []

    def output(self, text, interrupt=False):
        self.said.append(text)


def _dialog(monkeypatch, result, ok=True):
    shown = []

    class _Dialog:
        def __init__(self, parent, i18n, languages, defaults=False):
            shown.append(languages)
            self.result = result

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def ShowModal(self):
            return call_translation.wx.ID_OK if ok else -1

    monkeypatch.setattr(call_translation, "LiveTranslationDialog", _Dialog)
    return shown


def test_with_a_draft_nothing_is_saved_until_the_commit(monkeypatch):
    app = _App()
    window = _Window(app)
    _dialog(monkeypatch, ("pt-BR", "en", True))
    draft = {}
    assert window.open_live_translation_settings(parent=None, draft=draft) is True
    assert app.sets == []
    assert draft["call_translation"] == {"mine": "pt-BR", "peer": "en", "duck": True}
    window.commit_live_translation_draft(draft)
    assert app.sets == [("call_translation", {"mine": "pt-BR", "peer": "en", "duck": True})]


def test_the_window_reopens_on_the_draft_and_an_unchanged_ok_is_no_change(monkeypatch):
    window = _Window(_App())
    shown = _dialog(monkeypatch, ("pt-BR", "en", True))
    draft = {"call_translation": {"mine": "pt-BR", "peer": "en", "duck": True}}
    assert window.open_live_translation_settings(parent=None, draft=draft) is False
    assert shown[0] == ("pt-BR", "en", True)


def test_cancelling_the_window_stores_nothing(monkeypatch):
    window = _Window(_App())
    _dialog(monkeypatch, None, ok=False)
    draft = {}
    assert window.open_live_translation_settings(parent=None, draft=draft) is False
    assert draft == {}


def test_without_a_draft_it_saves_at_once(monkeypatch):
    app = _App()
    window = _Window(app)
    _dialog(monkeypatch, ("es", "", False))
    window.open_live_translation_settings(parent=None)
    assert app.sets == [("call_translation", {"mine": "es", "peer": "", "duck": False})]


def test_a_failed_save_is_spoken_not_raised():
    window = _Window(_App(fail=True))
    window.commit_live_translation_draft({"call_translation": {"mine": "es", "peer": "", "duck": False}})
    assert window.said == ["call_translation_save_failed"]


def test_an_empty_draft_commits_nothing():
    app = _App()
    _Window(app).commit_live_translation_draft({})
    assert app.sets == []


class _SettingsWindow:
    def __init__(self, changed):
        self.changed = changed
        self.calls = []

    def open_live_translation_settings(self, **kwargs):
        self.calls.append(kwargs)
        return self.changed


class _Stub:
    _on_call_translation_settings = SettingsDialog._on_call_translation_settings

    def __init__(self, changed):
        self.main_window = _SettingsWindow(changed)
        self._call_devices_draft = {}
        self.dirty = 0

    def _mark_dirty(self, event=None):
        self.dirty += 1


def test_settings_passes_its_draft_and_is_marked_only_on_a_change():
    stub = _Stub(True)
    stub._on_call_translation_settings(None)
    assert stub.main_window.calls[0]["draft"] is stub._call_devices_draft
    assert stub.dirty == 1
    stub = _Stub(False)
    stub._on_call_translation_settings(None)
    assert stub.dirty == 0
