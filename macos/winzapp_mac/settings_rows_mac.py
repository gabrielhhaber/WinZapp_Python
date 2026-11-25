"""Settings lists whose rows act on Space/Enter answer VO-Space too.

On macOS a plain wx.ListBox is a cell-based NSTableView whose rows only
offer AXConfirm/AXShowMenu, so VO-Space never reaches WinZapp's Space/Enter
handlers. native_rows.adopt_listbox gives these lists' rows AXPress, which
selects the row and runs the same action, and sets a row's new text in
place so VoiceOver stays on it:

  * Settings, Event sounds (SettingsDialog._sound_events_list): Space or
    Enter turns the sound on or off and rewrites the row's ", Enabled" /
    ", Disabled" (_toggle_current_sound_event).
  * Settings search results (SettingsPages._results): Space or Enter opens
    the setting found (_on_result_activated).
"""

from . import native_rows


def _sound_event_toggler(dialog):
    from ui.dialogs import settings_dialog
    return lambda row: settings_dialog.SettingsDialog._toggle_current_sound_event(dialog)


def _search_result_opener(pages):
    from ui.dialogs import settings_pages
    return lambda row: settings_pages.SettingsPages._on_result_activated(pages, None)


def install():
    from ui.dialogs import settings_dialog, settings_pages
    orig_sounds = settings_dialog.SettingsDialog._build_sound_events_controls
    orig_navigation = settings_pages.SettingsPages.build_navigation

    def build_sound_events_controls(self, *args, **kwargs):
        result = orig_sounds(self, *args, **kwargs)
        native_rows.adopt_listbox(self._sound_events_list, _sound_event_toggler(self))
        return result

    def build_navigation(self, *args, **kwargs):
        result = orig_navigation(self, *args, **kwargs)
        native_rows.adopt_listbox(self._results, _search_result_opener(self))
        return result

    settings_dialog.SettingsDialog._build_sound_events_controls = build_sound_events_controls
    settings_pages.SettingsPages.build_navigation = build_navigation
