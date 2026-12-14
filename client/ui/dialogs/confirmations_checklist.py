"""The "Confirmations" checklist of Settings > Interface.

One row per question WinZapp asks before a chat or message action, checked
while it still asks. It was a window behind a button of its own; the rows are
the same switches (`user_interface` settings that start True, the ones the
"don't show again" box of each question clears), now on the page itself.
"""

import wx

from core.checklist_control import ChecklistCtrl

#: (user_interface key, i18n key of its sentence), in the order they are listed.
CONFIRMATIONS = (
    ("confirm_mark_all_read", "ui_confirm_mark_all_read"),
    ("confirm_clear_chat", "ui_confirm_clear_chat"),
    ("confirm_delete_chat", "ui_confirm_delete_chat"),
    ("confirm_archive_chat", "ui_confirm_archive_chat"),
    ("confirm_delete_message", "ui_confirm_delete_message"),
    ("confirm_resync_all", "ui_confirm_resync_all"),
    ("confirm_resync_conversation", "ui_confirm_resync_conversation"),
    ("warn_system_audio_recording", "ui_warn_system_audio_recording"),
)


def row_label(i18n, key):
    """A row's text: the sentence without its Alt letter (a list row has none)."""
    return i18n.t(key).replace("&", "")


def checked_settings(ui_settings):
    """The keys still asking, from the `user_interface` settings."""
    return [key for key, _ in CONFIRMATIONS if bool(ui_settings.get(key, True))]


def apply_checked(ui_settings, checked):
    """Write every switch into `ui_settings` from the checked keys."""
    checked = set(checked)
    for key, _ in CONFIRMATIONS:
        ui_settings[key] = key in checked


def build(parent, sizer, i18n, on_change):
    """The caption and the list, added to `sizer`; both are returned."""
    caption = wx.StaticText(parent, label=i18n.t("customization_confirmations"))
    sizer.Add(caption, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
    checklist = ChecklistCtrl(
        parent, [(key, row_label(i18n, text)) for key, text in CONFIRMATIONS],
        size=(-1, 170))
    checklist.on_changed(on_change)
    sizer.Add(checklist, 0, wx.EXPAND | wx.ALL, 8)
    return caption, checklist


def load(checklist, ui_settings):
    checklist.set_checked(checked_settings(ui_settings))


def store(checklist, ui_settings):
    apply_checked(ui_settings, checklist.get_checked())


def relabel(caption, checklist, i18n):
    caption.SetLabel(i18n.t("customization_confirmations"))
    for index, (_, text) in enumerate(CONFIRMATIONS):
        checklist.set_label(index, row_label(i18n, text))
