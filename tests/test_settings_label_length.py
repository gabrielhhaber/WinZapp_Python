"""A Settings label is read whole every time the control takes the focus, so
it stays short (issue #1203, phase 3): at most 70 characters in en-US, without
its Alt letter. How-to text belongs in what is spoken when the person does the
thing, not in the label.

The labels still above the limit are listed below and each rewrite takes its
key off the list; the list may only shrink.
"""

import polib

from tests.settings_controls import collect

LIMIT = 70
LABELS_PO = "translations/en-US/LC_MESSAGES/winzapp.po"

#: Labels not rewritten yet. Remove a key when its label is short.
LONG_LABEL_EXEMPTIONS = frozenset({
    "accessibility_virtual_buffer_label",
    "advanced_wpp_all_updates_check",
    "discount_archived_from_unread_badge_label",
    "discount_muted_from_unread_badge_label",
    "hide_tray_unread_count_label",
    "probe_video_duration_on_download_label",
    "profile_backup_disabled_label",
    "profile_backup_live_label",
    "reactions_slots_label",
    "speech_silence_while_recording_label",
    "status_bar_list_label",
    "transcription_auto_transcribe_check",
    "transcription_vocabulary_label",
    "ui_enter_transcribes_voice",
    "ui_forward_voice_as_voice",
    "ui_keep_search_after_open",
    "ui_mark_unsaved_contacts",
    "ui_message_field_wrap",
    "ui_message_list_mode_listbox",
    "ui_open_communities_in_panel",
    "ui_tray_restore_focus_label",
    "whatsapp_links_label",
})

def _labels():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    texts = {e.msgctxt: e.msgstr for e in polib.pofile(str(root / LABELS_PO))}
    keys = {key for items in collect().values() for key, _ctor, _where in items if key}
    return {key: texts[key].replace("&", "") for key in keys if key in texts}


def test_no_settings_label_is_longer_than_the_limit_unless_listed():
    too_long = {key for key, text in _labels().items() if len(text) > LIMIT}
    assert too_long <= LONG_LABEL_EXEMPTIONS, sorted(too_long - LONG_LABEL_EXEMPTIONS)


def test_a_listed_label_is_still_too_long():
    labels = _labels()
    stale = {key for key in LONG_LABEL_EXEMPTIONS if len(labels.get(key, "x" * (LIMIT + 1))) <= LIMIT}
    assert not stale, f"short enough now, take them off the list: {sorted(stale)}"
