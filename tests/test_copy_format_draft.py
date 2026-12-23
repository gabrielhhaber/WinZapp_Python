"""Issue #1203, phase 2: Settings > Interface > Copy format stages its choice
as a draft (saved by Settings' OK or Apply, dropped by Cancel) instead of
writing it the moment its own window closes."""

import ui.dialogs.copy_format_dialog as copy_format_dialog
from ui.dialogs.copy_format_options import CopyFormatOptionsMixin


class _Window:
    def __init__(self, settings):
        self.settings = settings
        self.saved = 0

    def save_settings(self):
        self.saved += 1


class _Stub:
    _load_copy_format_options = CopyFormatOptionsMixin._load_copy_format_options
    _save_copy_format_options = CopyFormatOptionsMixin._save_copy_format_options
    _on_copy_format_button = CopyFormatOptionsMixin._on_copy_format_button

    def __init__(self, settings):
        self.main_window = _Window(settings)
        self.dirty = 0
        self._load_copy_format_options()

    def _mark_dirty(self, event=None):
        self.dirty += 1


def _choose(monkeypatch, result):
    seen = []

    def fake(parent, main_window, fields, ask):
        seen.append((list(fields), ask))
        return result

    monkeypatch.setattr(copy_format_dialog, "choose_copy_format", fake)
    return seen


def test_ok_in_the_window_is_a_draft_not_a_write(monkeypatch):
    stub = _Stub({"user_interface": {}})
    _choose(monkeypatch, (["text"], True))
    stub._on_copy_format_button(None)
    assert stub.dirty == 1
    assert stub.main_window.saved == 0
    assert "copy_format_fields" not in stub.main_window.settings["user_interface"]


def test_settings_ok_writes_the_draft_once(monkeypatch):
    stub = _Stub({"user_interface": {}})
    _choose(monkeypatch, (["text"], True))
    stub._on_copy_format_button(None)
    stub._save_copy_format_options()
    ui = stub.main_window.settings["user_interface"]
    assert ui["copy_format_fields"] == ["text"] and ui["copy_format_ask"] is True
    ui.clear()
    stub._save_copy_format_options()
    assert ui == {}


def test_cancelling_the_window_or_settings_changes_nothing(monkeypatch):
    stub = _Stub({"user_interface": {}})
    _choose(monkeypatch, None)
    stub._on_copy_format_button(None)
    stub._save_copy_format_options()
    assert stub.dirty == 0 and stub.main_window.settings["user_interface"] == {}


def test_the_window_opens_on_the_draft_not_the_saved_value(monkeypatch):
    stub = _Stub({"user_interface": {}})
    seen = _choose(monkeypatch, (["sender", "text"], False))
    stub._on_copy_format_button(None)
    stub._on_copy_format_button(None)
    assert seen[1][0] == ["sender", "text"]
