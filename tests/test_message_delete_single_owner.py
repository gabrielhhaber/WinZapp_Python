"""Deleting messages stays one flow.

The catalog records which source files use each key. The scope choices of the
delete dialog belong to one module; a second file using them is a second
dialog that will decide differently. Starting a delete from anywhere reaches
the same code (tests/test_message_delete_flow.py).
"""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "translations" / "en-US" / "LC_MESSAGES" / "winzapp.po"
DIALOG = "client/ui/conversation_panel/delete_dialog.py"


def _users_of(key: str) -> set:
    text = CATALOG.read_text(encoding="utf-8")
    entry = re.search(r'((?:#:[^\n]*\n)+)(?:#,[^\n]*\n)*msgctxt "%s"\n' % re.escape(key), text)
    assert entry, key
    return {f for line in entry.group(1).splitlines() for f in line[3:].split()
            if not f.endswith(".po")}


def test_the_scope_choices_exist_in_one_dialog_only():
    assert _users_of("delete_for_everyone") == {DIALOG}
    assert _users_of("delete_for_me") == {DIALOG}


def test_the_delete_question_is_chosen_in_one_place():
    for key in ("delete_cancel_sending_confirm", "delete_cancel_sending_confirm_bulk",
                "delete_mixed_sending_confirm", "delete_not_everyone_note", "delete_unsent_note"):
        assert not _users_of(key) - {"client/core/message_delete_texts.py"}, key


def test_the_delete_dialog_alt_letters_differ_in_every_language():
    """Delete, Cancel and the media box share one dialog."""
    import polib
    keys = ("delete_msg_confirm_yes", "cancel", "delete_media_from_phone")
    for po_path in (ROOT / "translations").glob("*/LC_MESSAGES/winzapp.po"):
        entries = {e.msgctxt: e.msgstr for e in polib.pofile(str(po_path)) if e.msgctxt in keys}
        letters = [entries[k].split("&", 1)[1][0].lower() for k in keys]
        assert len(set(letters)) == 3, (po_path.parent.parent.name, letters)


def test_no_other_control_of_the_delete_dialog_claims_the_letter_d():
    """Alt+D is the fixed Delete shortcut; another control may not share it
    unless it is the Delete button's own letter."""
    import polib
    keys = ("delete_msg_confirm_yes", "cancel", "delete_media_from_phone")
    for po_path in (ROOT / "translations").glob("*/LC_MESSAGES/winzapp.po"):
        entries = {e.msgctxt: e.msgstr for e in polib.pofile(str(po_path)) if e.msgctxt in keys}
        letters = {k: entries[k].split("&", 1)[1][0].lower() for k in keys}
        if letters["delete_msg_confirm_yes"] != "d":
            assert "d" not in (letters["cancel"], letters["delete_media_from_phone"]), \
                po_path.parent.parent.name
