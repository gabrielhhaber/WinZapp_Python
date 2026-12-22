"""The two checklists of Settings > Accessibility > Spoken content.

"Announce" lists the events WinZapp says aloud, "Speak automatically" the
messages it reads as they arrive. They were ten and two check boxes in a
window behind a button; the rows are the same switches (same settings keys,
all on unless the user turned them off), now on the page itself.

The typing announcement is the first row of "Announce"; the Sound events page
drives it through `RowSwitch` (`typing_feedback_controls.py`).
"""

import wx

from core.checklist_control import ChecklistCtrl, RowSwitch  # noqa: F401 (re-exported)

#: (settings section, key, i18n key of its sentence), in the order listed.
ANNOUNCE = (
    ("speech_content", "announce_typing", "speech_announce_typing_label"),
    ("speech_content", "announce_recording", "speech_announce_recording_label"),
    ("speech_content", "announce_pinned_messages", "speech_announce_pinned_label"),
    ("speech_content", "announce_group_multiple_activity",
     "speech_announce_group_multiple_label"),
    ("speech_content", "announce_conversations_update_start",
     "speech_announce_conversations_update_start_label"),
    ("speech_content", "announce_conversations_update_complete",
     "speech_announce_conversations_update_label"),
    ("speech_content", "announce_sync_progress", "speech_announce_sync_progress_label"),
    ("speech_content", "announce_media_progress", "speech_announce_media_progress_label"),
    ("speech_content", "announce_link_previews", "speech_announce_link_previews_label"),
    ("general", "announce_sync_events", "announce_sync_events_label"),
)

SPEAK = (
    ("speech_content", "speak_active_conv_messages", "speech_speak_active_conv_label"),
    ("speech_content", "speak_other_conv_messages", "speech_speak_other_conv_label"),
)


def row_label(i18n, key):
    """A row's text: the sentence without its Alt letter (a list row has none)."""
    return i18n.t(key).replace("&", "")


def checked_keys(rows, settings):
    """The keys of `rows` that are on, from the settings (a missing one is on)."""
    return [key for section, key, _ in rows
            if bool(settings.get(section, {}).get(key, True))]


def apply_checked(rows, settings, checked):
    """Write every switch of `rows` into `settings` from the checked keys."""
    checked = set(checked)
    for section, key, _ in rows:
        settings.setdefault(section, {})[key] = key in checked


def build(parent, sizer, i18n, rows, on_change, height):
    checklist = ChecklistCtrl(
        parent, [(key, row_label(i18n, text)) for _, key, text in rows],
        size=(-1, height))
    checklist.on_changed(on_change)
    sizer.Add(checklist, 0, wx.EXPAND | wx.ALL, 8)
    return checklist


def load(checklist, rows, settings):
    checklist.set_checked(checked_keys(rows, settings))


def store(checklist, rows, settings):
    apply_checked(rows, settings, checklist.get_checked())


def relabel(checklist, rows, i18n):
    for index, (_, _key, text) in enumerate(rows):
        checklist.set_label(index, row_label(i18n, text))
