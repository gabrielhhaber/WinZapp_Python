"""The two checklists of Settings > Audio: how voice notes play and which
playback controls stay out of the Tab order.

They were six check boxes in a window behind the "Audio playback" button; the
rows are the same switches (same settings keys), now on the page itself. The
playback speed stays a plain combo box on the page.
"""

import wx

from core.checklist_control import ChecklistCtrl

#: (settings section, key, default, i18n key of its sentence), in listed order.
PLAYBACK = (
    ("audio_playback", "mark_audio_played_in_list", True, "audio_mark_played_in_list_label"),
    ("user_interface", "auto_play_voice_in_sequence", True, "ui_auto_play_voice_in_sequence"),
    ("user_interface", "pause_voice_on_record", True, "ui_pause_voice_on_record"),
    ("user_interface", "auto_focus_next_audio", True, "ui_auto_focus_next_audio"),
)

#: Checked means hidden: the controls after the message list while media plays.
HIDDEN = (
    ("audio_playback", "hide_speed_button", False, "audio_hide_speed_button"),
    ("audio_playback", "hide_progress_bar", False, "audio_hide_progress_bar"),
)


def row_label(i18n, key):
    """A row's text: the sentence without its Alt letter (a list row has none)."""
    return i18n.t(key).replace("&", "")


def checked_keys(rows, settings):
    """The keys of `rows` that are on, from the settings (a missing one takes
    the row's default)."""
    return [key for section, key, default, _ in rows
            if bool(settings.get(section, {}).get(key, default))]


def apply_checked(rows, settings, checked):
    """Write every switch of `rows` into `settings` from the checked keys."""
    checked = set(checked)
    for section, key, _default, _ in rows:
        settings.setdefault(section, {})[key] = key in checked


def build(parent, sizer, i18n, rows, on_change, height):
    checklist = ChecklistCtrl(
        parent, [(key, row_label(i18n, text)) for _, key, _, text in rows],
        size=(-1, height))
    checklist.on_changed(on_change)
    sizer.Add(checklist, 0, wx.EXPAND | wx.ALL, 8)
    return checklist


def load(checklist, rows, settings):
    checklist.set_checked(checked_keys(rows, settings))


def store(checklist, rows, settings):
    apply_checked(rows, settings, checklist.get_checked())


def relabel(checklist, rows, i18n):
    for index, (_, _key, _default, text) in enumerate(rows):
        checklist.set_label(index, row_label(i18n, text))
