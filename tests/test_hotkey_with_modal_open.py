"""The global hotkey with a WinZapp modal dialog open brings the dialog to the
front, not the disabled main window behind it (reported with the update
prompt left waiting in the tray)."""

import types

from core import dialog_foreground as df


def _modal_stub(shown=True, modal=True):
    return types.SimpleNamespace(IsShown=lambda: shown, IsModal=lambda: modal)


def test_the_newest_modal_dialog_on_screen_is_picked():
    frame = types.SimpleNamespace(IsShown=lambda: True)
    older, newer = _modal_stub(), _modal_stub()
    assert df.open_modal_dialog([frame, older, newer]) is newer
    assert df.open_modal_dialog([frame, older, _modal_stub(modal=False)]) is older


def test_no_modal_open_is_none():
    assert df.open_modal_dialog([_modal_stub(shown=False), _modal_stub(modal=False)]) is None
    assert df.open_modal_dialog([]) is None


def test_bringing_it_forward_raises_and_takes_the_foreground(monkeypatch):
    calls = []
    window = types.SimpleNamespace(IsShown=lambda: True, Raise=lambda: calls.append("raise"),
                                   GetHandle=lambda: 42)
    monkeypatch.setattr(df, "force_foreground",
                        lambda hwnd, topmost=False: calls.append((hwnd, topmost)) or True)
    assert df.bring_modal_to_front(window) is True
    assert df.bring_modal_to_front(window, topmost=True) is True
    assert calls == ["raise", (42, False), "raise", (42, True)]
    assert df.bring_modal_to_front(types.SimpleNamespace(IsShown=lambda: False)) is False


def test_the_focus_is_said_again_only_once_the_dialog_is_in_front(monkeypatch):
    """A hotkey dialog's field is focused before it has the foreground, and
    NVDA drops that event; fired again from the background it would be noise."""
    fired = []
    monkeypatch.setattr(df, "_notify_focus", fired.append)
    field = types.SimpleNamespace(GetHandle=lambda: 7)
    dialog = types.SimpleNamespace(IsShown=lambda: True, GetHandle=lambda: 42,
                                   FindFocus=lambda: field)
    monkeypatch.setattr(df, "foreground_window", lambda: 99)
    assert df.renotify_focus(dialog) is False
    monkeypatch.setattr(df, "foreground_window", lambda: 42)
    assert df.renotify_focus(dialog) is True
    assert fired == [7]
