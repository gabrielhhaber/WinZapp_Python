"""Native buttons that honor a visibility preference and their own UI state."""

import weakref

import wx

from core.button_visibility import button_is_visible, register_button


class OptionalButton(wx.Button):
    def __init__(self, parent, main_window, screen, key, *, label="", required=None):
        register_button(screen, key)
        super().__init__(parent, label=label)
        self._main_window = main_window
        self._screen = screen
        self._key = key
        self._requested = True
        self._required = required
        buttons = getattr(main_window, "_optional_buttons", None)
        if buttons is None:
            buttons = main_window._optional_buttons = weakref.WeakSet()
        buttons.add(self)
        self.refresh_visibility()

    def Show(self, show=True):
        self._requested = bool(show)
        return self.refresh_visibility()

    def Hide(self):
        return self.Show(False)

    def refresh_visibility(self):
        settings = getattr(self._main_window, "settings", {})
        visible = self._requested and (
            button_is_visible(settings, self._screen, self._key)
            or (self._required is not None and self._required())
        )
        if visible == self.IsShown():
            return False
        if not visible and self.HasFocus():
            # As Tab does: without FromTab, wxWidgets 3.4 enters a radio box by
            # its first option instead of the selected one.
            self.Navigate(wx.NavigationKeyEvent.IsForward | wx.NavigationKeyEvent.FromTab)
        return super().Show(visible)


def action_available(button):
    """The underlying command can be offered even if its button is hidden."""
    if isinstance(button, OptionalButton):
        return button._requested
    return button.IsShown()


def refresh_optional_buttons(main_window):
    """Reapply saved preferences without rerunning call or message actions."""
    parents = set()
    for button in list(getattr(main_window, "_optional_buttons", ())):
        if button and button.refresh_visibility():
            parents.add(button.GetParent())
    for parent in parents:
        parent.Layout()
    conversation = getattr(main_window, "conversations_panel", None)
    if getattr(conversation, "_media_action_slot", None) in parents:
        conversation._sync_media_action_slot_visibility()
    if hasattr(conversation, "_sync_wa_list_visibility"):
        conversation._sync_wa_list_visibility()
    navigation = getattr(main_window, "navigation_panel", None)
    if navigation is not None:
        navigation.refresh_visibility()
