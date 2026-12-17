"""Issue 1251: the status bar list and the scheduled-message chat list gave
NVDA no checked state. Both are ChecklistCtrl (a ListCtrl with check boxes)
now, never a wx.CheckListBox, and the chat list says how many are chosen."""

import re
from pathlib import Path

from core import scheduled_messages as sm
from ui.dialogs.schedule_chats_dialog import count_text

DIALOGS = Path(__file__).resolve().parents[1] / "client" / "ui" / "dialogs"


class _I18n:
    def t(self, key):
        assert key == "schedule_chats_count"
        return "{count} of {max} chats chosen"


def test_count_text_says_chosen_and_maximum():
    assert count_text(_I18n(), 2) == f"2 of {sm.MAX_TARGETS} chats chosen"
    assert count_text(_I18n(), 0).startswith("0 of ")


def test_both_lists_are_checklist_controls_not_checklistboxes():
    for name in ("status_bar_options.py", "schedule_chats_dialog.py"):
        source = (DIALOGS / name).read_text(encoding="utf-8")
        assert "ChecklistCtrl(" in source, name
        assert not re.search(r"TypeAheadCheckListBox\(|wx\.CheckListBox\(", source), name


def test_schedule_dialog_hands_its_speech_to_the_chat_picker():
    source = (DIALOGS / "schedule_dialog.py").read_text(encoding="utf-8")
    assert "speak=self._mw.speak_output.output" in source
