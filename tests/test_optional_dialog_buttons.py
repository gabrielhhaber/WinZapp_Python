"""Exercise dialog builders with no native controls or desktop windows."""

from importlib import import_module
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from core.button_visibility import SCREENS


@pytest.mark.parametrize("module,dialog_class,screen,helpers", [
    ("ui.dialogs.new_conversation", "NewConversationDialog", "new_chat",
     ("bind_debounced_search",)),
    ("ui.dialogs.new_poll_dialog", "NewPollDialog", "poll_create",
     ("TypeAheadChoice", "TypeAheadListBox", "AccessibleReorderButton", "bind_reorder_keys")),
    ("ui.dialogs.add_member_dialog", "AddMemberDialog", "group_member",
     ("ContactListPicker", "get_countries", "TypeAheadComboBox")),
    ("status_tab.status_dialogs", "MyStatusDialog", "own_status",
     ("AccessibleStatusPrev", "AccessibleStatusNext", "AccessibleStatusDelete", "VideoPlayer",
      "CenteredBitmapPanel")),
    ("ui.dialogs.transcription_result", "TranscriptionResultDialog", "transcription", ()),
])
def test_dialog_builders_use_their_own_account(monkeypatch, module, dialog_class, screen, helpers):
    mod = import_module(module)
    monkeypatch.setattr(mod, "wx", MagicMock())
    for name in helpers:
        monkeypatch.setattr(mod, name, MagicMock())
    button = Mock()
    monkeypatch.setattr(mod, "OptionalButton", button)
    i18n = SimpleNamespace(t=lambda key: key, language="en-US")
    account = SimpleNamespace(i18n=i18n, settings={})
    dialog = Mock(_i18n=i18n, _statuses=[{}], _notes=(), _duration=0, _segments=())
    if screen == "transcription":
        dialog._main_window = account
    else:
        dialog._mw = account
    cls = getattr(mod, dialog_class)
    if screen == "own_status":
        cls._init_ui(dialog)
    elif screen in ("new_chat", "poll_create"):
        cls._build_ui(dialog, i18n)
    else:
        cls._build_ui(dialog)

    assert [call.args[1:4] for call in button.call_args_list] == [
        (account, screen, key) for key in SCREENS[screen][1]]
