"""The buttons of the window that asks which of two equal times is meant."""

import pytest
import wx

from tests.conftest import destroy_now, hidden_frame
from ui.dialogs.moment_choice_dialog import MomentChoiceDialog

pytestmark = pytest.mark.wxgui


class _I18n:
    def t(self, key):
        return "{time} ({offset})" if key.endswith("_occurrence") else f"<{key}>"


def test_the_buttons_are_written_from_the_catalog(wx_app):
    frame = hidden_frame()
    try:
        dialog = MomentChoiceDialog(frame, _I18n(), "title", [1_825_000_000, 1_825_003_600], str)
        try:
            labels = {c.GetId(): c.GetLabel() for c in dialog.GetChildren()[0].GetChildren()
                      if isinstance(c, wx.Button)}
        finally:
            dialog.Destroy()
    finally:
        destroy_now(frame)
    assert labels == {wx.ID_OK: "<ok>", wx.ID_CANCEL: "<cancel>"}
