"""File picker, fallback and preview for the selected Sound Events entry.

Edits the dialog's working copy only; Cancel never changes account settings.
"""
import os
import wx

from ui.optional_button import OptionalButton

from core.sound_system import (
    AlertPreviewController, SOUND_EVENTS, resolve_classic_sound_path,
    resolve_sound_event_path,
)


def preview_path(active_pack, default_pack, key, override_path, classic_on) -> str:
    """The file the Listen button plays: the same choice the running program
    makes (main_window/settings.py). With "old WhatsApp sounds (2016)" ticked,
    the classic file replaces the event's own, unless the user set a custom
    file for it; an event without a classic file keeps its normal sound."""
    resolved = resolve_sound_event_path(active_pack, default_pack, key, override_path)
    if resolved and classic_on and not override_path:
        return resolve_classic_sound_path(default_pack, key) or resolved
    return resolved


def displayed_path(active_pack, default_pack, key, override_path, classic_on) -> str:
    """What the event's path field shows: the user's own file, else the file
    that will play (the 2016 one when that option is on)."""
    return override_path or preview_path(active_pack, default_pack, key, "", classic_on)


class SoundEventFiles:
    def __init__(self, dialog, page, sizer):
        self.dialog = dialog
        i18n = dialog.main_window.i18n
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.browse = OptionalButton(
            page, dialog.main_window, "sound_events", "sound_event_browse",
            label=i18n.t("sound_event_browse"))
        self.reset = OptionalButton(
            page, dialog.main_window, "sound_events", "sound_event_reset",
            label=i18n.t("sound_event_reset"))
        self.preview_button = wx.Button(page, label=i18n.t("sound_event_preview"))
        for button in (self.browse, self.reset, self.preview_button):
            row.Add(button, 0, wx.RIGHT, 8)
        sizer.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.preview = AlertPreviewController(dialog.main_window, self.preview_button,
                                              self.resolve, play_label_key="sound_event_preview",
                                              stop_label_key="sound_event_preview_stop")
        self.browse.Bind(wx.EVT_BUTTON, self._browse)
        self.reset.Bind(wx.EVT_BUTTON, self._reset)
        dialog._sound_events_list.Bind(wx.EVT_LISTBOX, self._stop)
        dialog._sound_pack_combo.Bind(wx.EVT_COMBOBOX, self._stop)
        dialog._sound_event_path_field.Bind(wx.EVT_TEXT, self._stop)

    def resolve(self):
        dialog = self.dialog
        selected = dialog._sound_events_list.GetSelection()
        if not 0 <= selected < len(SOUND_EVENTS):
            return ""
        key = SOUND_EVENTS[selected][0]
        mw = dialog.main_window
        # The user's own file is the stored override of the event, never the
        # path field's text: with no override the field shows the file in
        # use today, which is not a choice of the user.
        entry = dialog._pack_event_settings.get(dialog._current_pack_id, {}).get(key) or {}
        override = (entry.get("path") or "").strip()
        return preview_path(mw._sound_packs.get(dialog._current_pack_id),
                            mw._default_sound_pack, key, override,
                            dialog._classic_sounds_ticked())

    def _stop(self, event):
        self.preview.stop()
        event.Skip()

    def _browse(self, event):
        dialog = self.dialog
        i18n = dialog.main_window.i18n
        current = dialog._sound_event_path_field.GetValue().strip()
        with wx.FileDialog(dialog, message=i18n.t("sound_event_choose_file"),
                           defaultDir=os.path.dirname(current) if os.path.isfile(current) else "",
                           wildcard=i18n.t("sound_event_file_filter"),
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as picker:
            if picker.ShowModal() != wx.ID_OK:
                return
            dialog._sound_event_path_field.SetValue(picker.GetPath())
        dialog._mark_dirty()
        dialog._sound_event_path_field.SetFocus()

    def _reset(self, event):
        dialog = self.dialog
        # SetValue emits EVT_TEXT, updating the working override to empty.
        dialog._sound_event_path_field.SetValue("")
        dialog._update_sound_event_path_display()
        dialog._mark_dirty()

    def relabel(self):
        i18n = self.dialog.main_window.i18n
        self.browse.SetLabel(i18n.t("sound_event_browse"))
        self.reset.SetLabel(i18n.t("sound_event_reset"))
        self.preview.refresh_label()
