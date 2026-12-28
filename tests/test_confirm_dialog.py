"""ui/dialogs/confirm_dialog.py: No is the default, and the window goes away."""

import pytest
import wx

from ui.dialogs import confirm_dialog


class FakeDialog:
    built = []
    answer = wx.ID_YES

    def __init__(self, parent, text, title, style):
        self.args, self.destroyed = (parent, text, title, style), False
        FakeDialog.built.append(self)

    def ShowModal(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def Destroy(self):
        self.destroyed = True


@pytest.fixture(autouse=True)
def dialogs(monkeypatch):
    FakeDialog.built = []
    monkeypatch.setattr(confirm_dialog.wx, "MessageDialog", FakeDialog)
    return FakeDialog


@pytest.mark.parametrize("answer, expected", [(wx.ID_YES, True), (wx.ID_NO, False), (wx.ID_CANCEL, False)])
def test_only_yes_is_a_yes(monkeypatch, answer, expected):
    monkeypatch.setattr(FakeDialog, "answer", answer)
    assert confirm_dialog.confirm(None, "Remove?", "Cart") is expected
    built, = FakeDialog.built
    assert built.args == (None, "Remove?", "Cart", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
    assert built.destroyed


def test_the_icon_can_be_a_warning():
    confirm_dialog.confirm(None, "Leave?", "Communities", wx.ICON_WARNING)
    assert FakeDialog.built[0].args[3] == wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING


def test_a_failure_still_destroys_it(monkeypatch):
    monkeypatch.setattr(FakeDialog, "answer", RuntimeError("closed"))
    with pytest.raises(RuntimeError):
        confirm_dialog.confirm(None, "a", "b")
    assert FakeDialog.built[0].destroyed
