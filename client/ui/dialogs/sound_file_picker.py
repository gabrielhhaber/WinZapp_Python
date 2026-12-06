"""The file chooser behind the "Choose sound file..." buttons of alert tones."""

import os


def start_dir(current: str) -> str:
    """Folder the chooser opens in: the one holding the current file, if any."""
    current = (current or "").strip()
    return os.path.dirname(current) if current and os.path.isfile(current) else ""


def pick_sound_file(parent, i18n, current: str) -> str:
    """Ask for a sound file; return its path, or "" when the user cancels."""
    import wx
    with wx.FileDialog(parent, message=i18n.t("sound_event_choose_file"),
                       defaultDir=start_dir(current),
                       wildcard=i18n.t("sound_event_file_filter"),
                       style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as picker:
        if picker.ShowModal() != wx.ID_OK:
            return ""
        return picker.GetPath()
