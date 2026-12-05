"""A/B switch for the Tab delay (issue #992): run without WinZapp's Python
``wx.Accessible`` objects.

NVDA debug logs show the extra time on conversation-panel controls is spent
answering NVDA's MSAA queries, although the Python overrides measure ~0.1 ms
and the GIL is not contended. If the delay is gone with no Python
accessible object attached to any control, the cost is in the native glue
wxWidgets builds around them.

Set ``WINZAPP_DIAG_NO_ACCESSIBLE=1`` in the environment before starting
WinZapp. ``wx.Window.SetAccessible`` then does nothing, so controls keep
their standard accessibility: shortcuts such as Ctrl+. are no longer
announced by NVDA's shortcut-key report and some names differ.

Also an opt-in setting (Settings > Interface, ``remove_button_shortcuts``,
off by default, read from the install-wide settings at startup): a person
who prefers a faster Tab to hearing the shortcut can turn it on. It takes
effect the next time WinZapp starts, because no control exists yet when the
switch is made.
"""

import logging
import os

ENVIRONMENT_VARIABLE = "WINZAPP_DIAG_NO_ACCESSIBLE"
SETTING_KEY = "remove_button_shortcuts"


def is_requested(environ=None):
    """True when the environment asks for the switch."""
    value = (os.environ if environ is None else environ).get(ENVIRONMENT_VARIABLE, "")
    return value.strip() == "1"


def apply(wx_module, environ=None, enabled_by_setting=False):
    """Turn ``SetAccessible`` into a no-op when the environment or the saved
    setting asks. Returns whether it did."""
    from_environment = is_requested(environ)
    if not (from_environment or enabled_by_setting):
        return False
    wx_module.Window.SetAccessible = lambda self, accessible: None
    logging.warning("[a11y] wx.Accessible objects are disabled for this run (%s).",
                    ENVIRONMENT_VARIABLE if from_environment else "setting")
    return True


def setting_enabled(app_settings):
    """The saved ``remove_button_shortcuts`` setting; False when unreadable."""
    try:
        return bool(app_settings.get(SETTING_KEY))
    except Exception:
        logging.exception("[a11y] could not read %s", SETTING_KEY)
        return False


def setting_enabled_in(global_dir):
    """``setting_enabled`` for the install-wide settings stored in
    ``global_dir``; False when they cannot be opened (startup must go on)."""
    try:
        from app_settings import AppSettings
        return setting_enabled(AppSettings(global_dir))
    except Exception:
        logging.exception("[a11y] could not open the settings for %s", SETTING_KEY)
        return False
