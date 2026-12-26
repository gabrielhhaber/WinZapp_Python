"""ui/clipboard_text.py: text on the clipboard, always closed again."""

import pytest

from ui import clipboard_text


class Clipboard:
    def __init__(self, opens=True, takes=True, fails=False):
        self.opens, self.takes, self.fails = opens, takes, fails
        self.calls, self.text = [], None

    def Open(self):
        self.calls.append("open")
        return self.opens

    def SetData(self, data):
        self.calls.append("set")
        if self.fails:
            raise RuntimeError("clipboard")
        self.text = data.GetText()
        return self.takes

    def Flush(self):
        self.calls.append("flush")

    def Close(self):
        self.calls.append("close")


def _use(monkeypatch, **kw):
    board = Clipboard(**kw)
    monkeypatch.setattr(clipboard_text.wx, "TheClipboard", board)
    return board


def test_the_text_is_copied_and_the_clipboard_closed(monkeypatch):
    board = _use(monkeypatch)
    assert clipboard_text.copy_text("olá") is True
    assert board.text == "olá" and board.calls == ["open", "set", "close"]


def test_kept_after_exit_only_when_asked(monkeypatch):
    board = _use(monkeypatch)
    assert clipboard_text.copy_text("a", keep_after_exit=True) is True
    assert board.calls == ["open", "set", "flush", "close"]


def test_a_clipboard_held_by_another_program(monkeypatch):
    board = _use(monkeypatch, opens=False)
    assert clipboard_text.copy_text("a") is False
    assert board.calls == ["open"]


def test_refused_text_is_not_a_copy(monkeypatch):
    _use(monkeypatch, takes=False)
    assert clipboard_text.copy_text("a") is False


def test_a_failure_still_closes_it(monkeypatch):
    board = _use(monkeypatch, fails=True)
    with pytest.raises(RuntimeError):
        clipboard_text.copy_text("a")
    assert board.calls[-1] == "close"
