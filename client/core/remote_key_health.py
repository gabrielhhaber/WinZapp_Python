"""The bridge saw a burst of decryption failures (issue #1040): say so once."""
import logging

import wx


def announce(main_window):
    """Speak the notice and log it; runs on the UI thread."""
    if getattr(main_window, "_shutting_down", False):
        return
    speak_output = getattr(main_window, "speak_output", None)
    if speak_output is not None:
        speak_output.output(main_window.i18n.t("key_store_health_warning"))


def on_key_store_health(client, data):
    if not isinstance(data, dict) or not client._belongs_to_this_session(data):
        return
    counts = data.get("counts")
    logging.warning("[key-store-health] burst of decryption failures: %s",
                    counts if isinstance(counts, dict) else "?")
    wx.CallAfter(announce, client.main_window)
