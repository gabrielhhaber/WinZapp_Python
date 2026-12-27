"""The window of a local model server: the optional key next to the address.

Real native controls: CI only, never on an NVDA user's desktop.
"""
import pytest
import wx

from core.i18n import I18n
from tests.conftest import destroy_now, hidden_frame
from ui.dialogs.ai_local_provider_dialog import AILocalProviderDialog

pytestmark = pytest.mark.wxgui

URL = "http://localhost:1337/v1"


@pytest.fixture
def window(wx_app):
    frame = hidden_frame()
    frame.settings = {"general": {"language": "en-US"}}
    frame.i18n = I18n(frame)
    frame.output = lambda *args, **kwargs: None
    dialog = AILocalProviderDialog(frame, frame, "local_jan", {
        "url": URL, "key": "saved", "model": "Llama 3 8B", "enabled": True})
    yield dialog
    dialog.Destroy()
    destroy_now(frame)


def press_ok(window):
    window._ok(wx.CommandEvent(wx.wxEVT_BUTTON, wx.ID_OK))
    return window.values()


def test_the_key_is_masked_named_and_readable_only_on_request(window):
    assert window.key.GetWindowStyleFlag() & wx.TE_PASSWORD
    assert window.key.GetName() == window._plain("ai_local_key")
    assert not window.revealed.IsShown() and window.revealed.GetValue() == ""
    window._show_key(None)
    assert window.revealed.GetValue() == "saved"
    window._show_key(None)
    assert window.revealed.GetValue() == ""


def test_the_window_returns_the_key_with_the_address(window):
    assert press_ok(window) == {"url": URL, "model": "Llama 3 8B", "enabled": True, "key": "saved"}


def test_editing_the_address_drops_the_saved_key_and_undoing_it_restores_it(window):
    window.url.SetValue("http://localhost:2/v1")
    assert window.key.GetValue() == ""
    window.url.SetValue(URL)
    assert window.key.GetValue() == "saved"


def test_a_key_with_a_space_keeps_the_window_open_and_says_why(window):
    window.key.SetValue("two words")
    assert press_ok(window) is None
    assert window.status.GetValue() == window._t("ai_error_credentials")
