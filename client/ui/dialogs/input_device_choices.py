"""Settings > Audio: the microphone drop-down, filled without waiting for
PortAudio (core/device_list_prefetch.py).

The saved microphone is shown at once, on its own if the list is not known yet,
so saving before the list arrives keeps it. The list is asked for again when
the page is shown and the last one is old: a microphone plugged in with the
window open is found.
"""

import wx

from core.audio_devices import enumerate_input_devices
from core.device_list_prefetch import DeviceListPrefetch

#: Past this the list is asked for again when the page is shown.
INPUT_DEVICES_FRESH_SECONDS = 5


class InputDeviceChoicesMixin:
    def _reload_input_devices(self, prefer=None):
        """Fill the drop-down with what is known, and with the rest later."""
        chosen = prefer if prefer is not None else self._current_combo_device_name(
            self._audio_input_combo, getattr(self, "_audio_input_device_names", []))
        known = self.__dict__.get("_input_devices_ahead")
        self._ask_for_input_devices()
        # An old list is shown while the new one is on its way.
        found = self._input_devices_ahead.take()
        if found is None and known is not None:
            found = known.take()
        self._show_input_devices(found, chosen)

    def _ask_for_input_devices(self):
        """One listing at a time; none while the last one is fresh."""
        ahead = self.__dict__.get("_input_devices_ahead")
        if ahead is None or (not ahead.running() and ahead.age() > INPUT_DEVICES_FRESH_SECONDS):
            ahead = self._input_devices_ahead = DeviceListPrefetch(enumerate_input_devices)
        if ahead.running() and self.__dict__.get("_input_devices_awaited") is not ahead:
            self._input_devices_awaited = ahead
            ahead.when_ready(lambda found: wx.CallAfter(self._on_input_devices, ahead, found))

    def _on_input_devices(self, ahead, found):
        """The list asked for has arrived."""
        if not self or ahead is not self._input_devices_ahead or found is None:
            return
        self._show_input_devices(found, self._current_combo_device_name(
            self._audio_input_combo, self._audio_input_device_names))

    def _show_input_devices(self, found, chosen):
        """`found` None: not known yet, so what was shown stays. The chosen
        device is always offered, even unplugged: it must not be lost from the
        settings because it is not there now."""
        names = (list(getattr(self, "_audio_input_device_names", [])) if found is None
                 else [name for _idx, name in found])
        if chosen and chosen not in names:
            names.append(chosen)
        items = [self.main_window.i18n.t("audio_default_input_device")] + names
        self._audio_input_device_names = names
        # Untouched when it would say the same: the user may be on it.
        if self._audio_input_combo.GetItems() != items:
            self._audio_input_combo.Set(items)
            self._select_device_in_combo(self._audio_input_combo, names, chosen)
