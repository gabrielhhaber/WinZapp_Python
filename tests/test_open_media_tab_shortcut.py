"""Alt+Shift+X opens the conversation data window on its Media tab."""
from pathlib import Path
from types import SimpleNamespace as NS

from core.keyboard_shortcuts import ALT, SHIFT, default_binding, scopes_overlap
from core.shortcut_catalog import SHORTCUTS
from ui.conversation_panel.conversation_info import ConversationInfoMixin

ROOT = Path(__file__).resolve().parents[1]


def _own():
    entries = [s for s in SHORTCUTS if s.command == "ID_OPEN_MEDIA_TAB"]
    assert len(entries) == 1
    return entries[0]


def test_it_is_alt_shift_x_in_the_conversation():
    assert default_binding(_own(), lambda key: key) == (ALT | SHIFT, ord("X"))


def test_no_shortcut_of_an_overlapping_scope_uses_it():
    own = _own()
    taken = default_binding(own, lambda key: key)
    clashes = [s.id for s in SHORTCUTS
               if s.id != own.id and scopes_overlap(own.scope, s.scope)
               and default_binding(s, lambda key: key) == taken]
    assert clashes == []


def test_the_label_names_the_key_in_every_locale():
    import polib
    for po_path in sorted((ROOT / "translations").glob("*/LC_MESSAGES/winzapp.po")):
        entries = {e.msgctxt: e for e in polib.pofile(str(po_path))}
        assert entries["shortcut_open_media_tab_label"].msgstr.startswith("Alt+Shift+X"), po_path


def test_the_help_window_and_the_accelerator_table_carry_it():
    dialog = (ROOT / "client" / "ui" / "dialogs" / "shortcuts_dialog.py").read_text(encoding="utf-8")
    assert 'i18n.t("shortcut_open_media_tab_label")' in dialog
    accel = (ROOT / "client" / "ui" / "conversation_panel" / "accelerators.py").read_text(encoding="utf-8")
    assert 'ord("X"),          self.ID_OPEN_MEDIA_TAB)' in accel
    assert "self._on_open_media_tab,            id=self.ID_OPEN_MEDIA_TAB)" in accel


def _stub(conversation):
    calls = []
    stub = NS(conversation=conversation,
              _show_conversation_data=lambda **kw: calls.append(kw))
    return stub, calls


def test_the_shortcut_opens_the_open_conversation_on_the_media_tab():
    stub, calls = _stub({"remoteJid": "x"})
    ConversationInfoMixin._on_open_media_tab(stub)
    assert calls == [{"chat": None, "initial_tab": "media"}]


def test_the_shortcut_does_nothing_without_a_conversation():
    stub, calls = _stub(None)
    ConversationInfoMixin._on_open_media_tab(stub)
    assert calls == []


def test_a_chat_from_the_list_menu_is_passed_through():
    stub, calls = _stub(None)
    chat = {"remoteJid": "y"}
    ConversationInfoMixin._on_open_media_tab(stub, chat=chat)
    assert calls == [{"chat": chat, "initial_tab": "media"}]
