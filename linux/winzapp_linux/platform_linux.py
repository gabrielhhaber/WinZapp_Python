"""Linux equivalents for smaller Windows-only pieces of WinZapp.

* Reveal file in folder: org.freedesktop.FileManager1.ShowItems via D-Bus,
  falling back to xdg-open on the containing directory.
* Regional settings: short date/time format, country code and UI language
  from standard POSIX locale / environment variables.
* Computer-audio recording: Windows uses WASAPI; until a PipeWire/PulseAudio
  monitor recorder is added, the button is shown dimmed and announces that it
  is not yet available on Linux.
"""

import functools
import locale
import logging
import os
import subprocess
from urllib.parse import quote


def _file_uri(path):
    return "file://" + quote(os.path.abspath(path), safe="/")


def reveal_file_in_folder(filepath):
    if not filepath or not os.path.isfile(filepath):
        return False
    abs_path = os.path.abspath(filepath)
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.freedesktop.FileManager1",
            "/org/freedesktop/FileManager1",
            "org.freedesktop.FileManager1",
            "ShowItems",
            GLib.Variant("(ass)", ([_file_uri(abs_path)], "")),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        return True
    except Exception:
        logging.debug("[platform_linux] FileManager1 unavailable; falling back to xdg-open", exc_info=True)
    try:
        subprocess.Popen(
            ["xdg-open", os.path.dirname(abs_path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False


def _posix_locale_tag():
    for var in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        val = os.environ.get(var, "").strip()
        if not val:
            continue
        first = val.split(":", 1)[0].split(".", 1)[0].split("@", 1)[0]
        if first and first.upper() not in ("C", "POSIX"):
            return first.replace("_", "-")
    try:
        loc = locale.getlocale()[0]
        if loc and loc.upper() not in ("C", "POSIX"):
            return loc.replace("_", "-")
    except Exception:
        pass
    return None


# On Linux the format is the locale the process was started with (LC_TIME): a new
# one reaches WinZapp at its next start, so both are read once.
@functools.lru_cache(maxsize=1)
def linux_date_strftime():
    try:
        fmt = locale.nl_langinfo(locale.D_FMT)
        return fmt if fmt and "%" in fmt else None
    except Exception:
        return None


@functools.lru_cache(maxsize=1)
def linux_time_strftime():
    try:
        fmt = locale.nl_langinfo(locale.T_FMT)
        if not fmt or "%" not in fmt:
            return None
        return fmt.replace(":%S", "").replace(".%S", "")
    except Exception:
        return None


@functools.lru_cache(maxsize=1)
def linux_country_iso2():
    tag = _posix_locale_tag()
    if tag and "-" in tag:
        region = tag.split("-", 1)[1].strip()
        if len(region) == 2 and region.isalpha():
            return region.upper()
    return None


def linux_ui_language():
    return _posix_locale_tag()


def _unavailable_label(panel):
    i18n = panel.main_window.i18n
    return f"{i18n.t('record_voice_message_system_audio')} ({i18n.t('linux_not_yet_available')})"


def _dim_system_audio_button(panel):
    btn = getattr(panel, "_record_voice_system_btn", None)
    if btn is None:
        return
    btn.SetLabel(_unavailable_label(panel))
    btn.Disable()


def _on_record_system_audio(self, event=None):
    try:
        self.main_window.output(_unavailable_label(self))
    except Exception:
        logging.debug("[platform_linux] could not announce", exc_info=True)


def install():
    from ui.conversation_panel import media_paths
    media_paths.reveal_file_in_folder = reveal_file_in_folder

    from core import locale_format as lf
    lf._read_date_strftime = linux_date_strftime
    lf._read_time_strftime = linux_time_strftime
    lf.get_country_or_region_iso2 = linux_country_iso2
    lf._get_windows_ui_language_raw = linux_ui_language

    from ui.conversation_panel import system_audio_recording as sar
    sar.SystemAudioRecordingMixin._on_record_system_audio = _on_record_system_audio

    from ui import conversations
    cls = conversations.ConversationsPanel
    orig_init_ui = cls.init_UI
    orig_refresh = cls.refresh_labels

    def init_ui(self, *a, **k):
        result = orig_init_ui(self, *a, **k)
        _dim_system_audio_button(self)
        return result

    def refresh_labels(self, *a, **k):
        result = orig_refresh(self, *a, **k)
        _dim_system_audio_button(self)
        return result

    cls.init_UI = init_ui
    cls.refresh_labels = refresh_labels
