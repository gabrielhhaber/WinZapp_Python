"""Linux Do Not Disturb detection for WinZapp's quiet-hours gate.

Checks desktop notification settings when readable:
- GNOME: ``gsettings get org.gnome.desktop.notifications show-banners``
- KDE Plasma: ``org.freedesktop.Notifications.Inhibited`` property over D-Bus

Always fails OPEN (False), matching Windows and macOS: a false negative costs
one unwanted sound; a false positive silences WinZapp indefinitely.
"""

import logging
import shutil
import subprocess


def _gnome_dnd():
    exe = shutil.which("gsettings")
    if not exe:
        return None
    try:
        res = subprocess.run(
            [exe, "get", "org.gnome.desktop.notifications", "show-banners"],
            capture_output=True, text=True, timeout=2,
        )
        if res.returncode != 0:
            return None
        val = res.stdout.strip().lower()
        if val == "false":
            return True
        if val == "true":
            return False
    except Exception:
        pass
    return None


def _kde_inhibited():
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        res = bus.call_sync(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.DBus.Properties",
            "Get",
            GLib.Variant("(ss)", ("org.freedesktop.Notifications", "Inhibited")),
            GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        val = res.get_child_value(0).get_variant()
        return bool(val.get_boolean())
    except Exception:
        return None


def focus_active():
    kde = _kde_inhibited()
    if kde is not None:
        return kde
    gnome = _gnome_dnd()
    if gnome is not None:
        return gnome
    return False


def _compute_quiet_hours_active():
    active = focus_active()
    if active:
        logging.info("[quiet_hours] Suppressed: Linux Do Not Disturb is active")
    return active


def install():
    from core import quiet_hours
    quiet_hours._compute_quiet_hours_active = _compute_quiet_hours_active
