#WinZapp's Sound System Module

import ctypes
import json
import logging
import os
import shutil
import sys
import time
import tempfile
import threading
import zipfile
import wx


def _prefer_bundled_bass_dlls():
    """Point sound_lib at the shipped lib/ folder before it loads BASS.

    sound_lib loads bass.dll (and every pybass_* plugin) from its own
    package folder, which in the frozen app is _internal/sound_lib/
    lib/x64 — the 2.4.16 core from 2021, and its 2.4.2 bassopus. The
    installer build stages the whole sound_lib DLL set in lib/, then
    puts client/lib's bass.dll (2.4.18, the generation of the updated
    bassopus 2.4.3) and bassopus.dll over it (build.py,
    stage_bundled_bass_core), so redirect sound_lib.external.paths
    there before any sound_lib import loads a DLL: sound_lib then runs
    the 2.4.18 core and registers only the updated plugin. Importing
    sound_lib.external.paths normally would run that package's
    __init__, which imports pybassopus and loads the old DLLs first —
    load paths.py directly and register it in sys.modules so the later
    package import reuses it.

    Only an app with a full lib/ next to the executable is redirected
    (the installer's onedir build). A source checkout's client/lib has
    no bass_fx.dll for Tempo, and the onefile build has no lib/ next
    to the executable, so both keep sound_lib's own core; there
    SoundSystem.start() loads the updated plugin on that core and
    retires sound_lib's (core/bass_plugins.py).

    Logging is not configured yet when this runs at import, so the
    outcome is returned and SoundSystem.start() logs it.
    """
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        return None
    lib_dir = os.path.join(os.path.dirname(sys.executable), 'lib')
    if not (os.path.isfile(os.path.join(lib_dir, 'bass.dll'))
            and os.path.isfile(os.path.join(lib_dir, 'bass_fx.dll'))):
        return None
    try:
        import importlib.util
        spec = importlib.util.find_spec('sound_lib')
        if spec is None or not spec.submodule_search_locations:
            return None
        paths_file = os.path.join(
            spec.submodule_search_locations[0], 'external', 'paths.py')
        paths_spec = importlib.util.spec_from_file_location(
            'sound_lib.external.paths', paths_file)
        paths = importlib.util.module_from_spec(paths_spec)
        paths_spec.loader.exec_module(paths)
        paths.x64_path = lib_dir
        paths.x86_path = lib_dir
        sys.modules['sound_lib.external.paths'] = paths
        return f"sound_lib DLLs redirected to {lib_dir}"
    except Exception as _e:
        return f"could not redirect sound_lib DLLs: {_e}"


_BASS_REDIRECT_NOTE = _prefer_bundled_bass_dlls()

import sound_lib, sound_lib.output
from sound_lib import stream
from sound_lib.main import bass_call
import sound_lib.main as _bass_main

from core.bass_plugins import (
    BASS_CTYPE_STREAM_AAC, BASS_CTYPE_STREAM_OPUS, loaded_plugin_handle,
    retire_other_opus_plugins,
)
from core.audio_devices import find_output_device_index, find_default_output_device_index
from core.alert_tones import (
    discover_alert_tone_choices,  # noqa: F401 - reached from the alert dialogs
    resolve_alert_tone_path,  # noqa: F401 - reached from the alert dialogs
)


# Any sound_lib import runs sound_lib/external/__init__.py, which imports
# pybassopus and registers sound_lib's bassopus.dll with BASS: 2.4.2 from
# its own folder, or the updated 2.4.3 from lib/ when the redirect above
# applied. Not importing pybassopus here changes nothing. What makes the
# updated plugin decode is start(): it loads it on sound_lib's own core and
# retires any other Opus plugin (core/bass_plugins.py).

try:
    import sound_lib.external.pybass_aac as _pybass_aac
except Exception as _e:
    _pybass_aac = None


class SoundSystem:
    #: The stream of the last sound replayed after a failure (see Sound.play()).
    #: At most one is held, and whoever takes it out of this slot owns it and is
    #: the only one to free it: a new one, a device change, the end of the
    #: sound and shutdown all go through _take_retry_stream().
    _retry_stream = None
    #: Guards only the swap of the slot (never held across a BASS call), so the
    #: GUI thread and the shutdown thread cannot both take the same stream.
    _retry_lock = threading.Lock()
    #: True once an exit was confirmed (silence_for_exit): nothing plays again.
    silenced = False

    def _take_retry_stream(self, replacement=None, only_if=None):
        """Put *replacement* in the slot and hand back what was in it, or None
        when *only_if* is given and is no longer the held stream."""
        with self._retry_lock:
            held = self._retry_stream
            if only_if is not None and held is not only_if:
                return None
            self._retry_stream = replacement
        return held

    def hold_retry_stream(self, retry) -> None:
        """Keep *retry* alive while it plays (sound_lib frees a channel when its
        object is collected) and let go of the one before it."""
        self._free_once(self._take_retry_stream(retry))

    def silence_for_exit(self) -> None:
        """Stop all output at once and refuse new sounds. BASS_Stop() pauses
        every stream and channel of ONE device, the calling thread's current
        one, so each initialised device is stopped in turn (the output device
        and, when the effects sound goes to another one, that device too) and the
        thread's own device is put back. The output stays stopped: a later
        play() fails instead of starting again, and handle_playback_failure()
        no longer reopens the device."""
        self.silenced = True
        try:
            import ctypes
            from sound_lib.external import pybass
            previous = pybass.BASS_GetDevice()
            info = pybass.BASS_DEVICEINFO()
            device = 1                      # 0 is the "no sound" device
            while pybass.BASS_GetDeviceInfo(device, ctypes.byref(info)):
                if info.flags & pybass.BASS_DEVICE_INIT and pybass.BASS_SetDevice(device):
                    pybass.BASS_Stop()
                device += 1
            if previous != -1 and previous != pybass.BASS_GetDevice():
                pybass.BASS_SetDevice(previous)
            pybass.BASS_Stop()              # the current device again, whatever the loop found
        except Exception as exc:
            logging.debug("[sound_system] BASS_Stop at exit: %s", exc)

    def release_retry_stream(self) -> None:
        self._free_once(self._take_retry_stream())

    def release_finished_retry_stream(self) -> None:
        """Free the held stream once its sound has ended; asked at the next
        sound, so a finished stream never outlives the next playback."""
        held = self._retry_stream
        if held is None:
            return
        try:
            if held.is_playing:
                return
        except Exception:
            pass                            # its handle is gone: nothing to wait for
        self._free_once(self._take_retry_stream(only_if=held))

    @staticmethod
    def _free_once(stream_to_free) -> None:
        """Free a stream its caller owns. sound_lib's Channel.__del__ frees the
        handle again when the object is collected, so the handle is zeroed
        afterwards: the second call then fails on handle 0 and cannot free a
        stream BASS has given the same number since."""
        if stream_to_free is None:
            return
        try:
            stream_to_free.free()
        except Exception as exc:    # its handle died with a reinitialised device
            logging.debug("[sound_system] replacement stream already gone: %s", exc)
        finally:
            try:
                stream_to_free.handle = 0
            except Exception:
                pass

    def __init__(self, main_window, sound_dir):
        self.enabled = False
        self.main_window = main_window
        self.sound_dir = sound_dir
        # Friendly name of the output device Settings currently has
        # configured (""  == system default) — kept so a later playback
        # failure can be attributed to it and reported. Set by
        # apply_output_device(), read by handle_playback_failure().
        self._configured_output_device = ""
        self._warned_output_failure = False
        # (kind, device name) pairs already announced as unavailable this
        # session, so each missing device is spoken once, not per apply.
        self._announced_device_failures = set()
        self._last_recovery_at = None
        # Optional SEPARATE output device for one-shot UI effect sounds (the
        # Sound class), so alerts can play on a different device than voice/
        # conversation audio. None = route effects to the main output device
        # like everything else (the maintainer's original single-device model).
        # A concrete BASS device index means every effect channel is explicitly
        # routed there on play via BASS_ChannelSetDevice. Set by
        # apply_effects_device(); an empty configured name leaves it None.
        self._effects_device = None
        self._configured_effects_device = ""
        logging.info("[sound_system] sound_dir = %s (exists=%s)", sound_dir, os.path.isdir(sound_dir))

    @staticmethod
    def _log_plugin_formats(bass_dll, handle, dll_name: str) -> None:
        """Log the file extensions a loaded BASS plugin registers.

        A plugin can load fine yet never be chosen for a file whose
        extension it did not register (voice notes saved as .ogg were
        rejected with error 41 while bassopus only claimed .opus), and
        without this line the log cannot tell that apart from a broken
        DLL. Best-effort: any failure here must not break playback.
        """
        try:
            class _PluginForm(ctypes.Structure):
                _fields_ = [("ctype", ctypes.c_ulong),
                            ("name", ctypes.c_char_p),
                            ("exts", ctypes.c_char_p)]

            class _PluginInfo(ctypes.Structure):
                _fields_ = [("version", ctypes.c_ulong),
                            ("formatc", ctypes.c_ulong),
                            ("formats", ctypes.POINTER(_PluginForm))]

            get_info = bass_dll.BASS_PluginGetInfo
            get_info.restype = ctypes.POINTER(_PluginInfo)
            get_info.argtypes = [ctypes.c_ulong]
            info = get_info(handle)
            if not info:
                return
            formats = []
            for i in range(info.contents.formatc):
                form = info.contents.formats[i]
                name = (form.name or b"").decode("utf-8", "replace")
                exts = (form.exts or b"").decode("utf-8", "replace")
                formats.append(f"{name} [{exts}]")
            logging.info(
                "[sound_system] %s plugin version=%#x formats: %s",
                dll_name, info.contents.version, "; ".join(formats),
            )
        except Exception as _e:
            logging.debug("[sound_system] plugin info for %s failed: %s", dll_name, _e)

    @staticmethod
    def _plugin_candidate_dirs() -> list:
        """Where _load_bass_plugin looks for a plugin DLL, in order."""
        candidates_dirs = []
        if getattr(sys, 'frozen', False):
            exe_dir = os.path.dirname(sys.executable)
            candidates_dirs += [exe_dir, os.path.join(exe_dir, 'lib')]
        if hasattr(sys, '_MEIPASS'):
            candidates_dirs += [sys._MEIPASS, os.path.join(sys._MEIPASS, 'lib')]
        _src_lib = os.path.join(os.path.dirname(__file__), '..', 'lib')
        candidates_dirs.append(os.path.normpath(_src_lib))
        return candidates_dirs

    def _load_bass_plugin(self, dll_name: str, ctype=None) -> bool:
        """Load a BASS plugin DLL via BASS_PluginLoad with an absolute path.

        Called after BASS Output() is initialised so both the logger and BASS
        device are ready. pybassopus/pybass_aac may import without error even
        when their internal libloader search fails silently — so we always call
        this explicitly with the real path.

        The plugin is registered with sound_lib's own core
        (sound_lib.main.bass_module), the one every stream is opened on. A
        bass.dll loaded by path would be a second, never-initialised core
        whenever its file is not the one sound_lib loaded: the plugin would
        land there and never decode anything. `ctype` is the stream type the
        plugin declares, to find its handle when sound_lib registered the same
        file first (BASS_ERROR_ALREADY, core/bass_plugins.py).
        """
        candidates_dirs = self._plugin_candidate_dirs()

        logging.info("[sound_system] Looking for %s in: %s", dll_name, candidates_dirs)

        for d in candidates_dirs:
            path = os.path.join(d, dll_name)
            logging.info("[sound_system] Checking %s (exists=%s)", path, os.path.isfile(path))
            if not os.path.isfile(path):
                continue
            
            # Temporarily add the specific DLL directory to Windows DLL search path
            cookie = None
            if sys.platform == 'win32' and hasattr(os, 'add_dll_directory'):
                try:
                    cookie = os.add_dll_directory(d)
                except Exception as e:
                    logging.debug("[sound_system] os.add_dll_directory failed for %s: %s", d, e)

            # Keep track of current working directory to restore it later
            old_cwd = os.getcwd()
            try:
                # Change directory to where the DLL resides so dependencies like libopus-0.dll are resolved locally
                os.chdir(d)
                # Load DLL dependency search paths locally using win32 API SetDllDirectoryW if available
                try:
                    ctypes.windll.kernel32.SetDllDirectoryW(d)
                except Exception:
                    pass

                # Pre-load all potential Opus dependency DLL names if present in same directory
                for _op_name in ["libopus-0.dll", "opus.dll", "libopus.dll"]:
                    _op_dep = os.path.join(d, _op_name)
                    if os.path.isfile(_op_dep):
                        try:
                            ctypes.WinDLL(_op_dep)
                            logging.info("[sound_system] Pre-loaded Opus dependency: %s", _op_dep)
                        except Exception as _e:
                            logging.debug("[sound_system] Failed pre-loading %s: %s", _op_dep, _e)

                # Pre-load the plugin DLL itself via WinDLL so Windows handles dependent symbols
                try:
                    ctypes.WinDLL(path)
                except Exception as _e:
                    logging.debug("[sound_system] WinDLL pre-load for %s: %s", path, _e)

                bass_dll = getattr(_bass_main, "bass_module", None)
                if bass_dll is None:
                    logging.warning("[sound_system] sound_lib has no BASS core; %s not loaded", dll_name)
                    return False
                BASS_PluginLoad = bass_dll.BASS_PluginLoad

                # 1) Full path, Unicode (BASS_UNICODE = 0x80000000). The
                # bare filename must never go first: it can resolve to a
                # same-named DLL bundled elsewhere (sound_lib ships its
                # own old bassopus.dll) instead of the one in lib/.
                BASS_PluginLoad.restype  = ctypes.c_ulong
                BASS_UNICODE = 0x80000000
                BASS_PluginLoad.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong]
                handle = BASS_PluginLoad(path, BASS_UNICODE)

                # 2) Full path, UTF-8
                if not handle:
                    BASS_PluginLoad.argtypes = [ctypes.c_char_p, ctypes.c_ulong]
                    handle = BASS_PluginLoad(path.encode('utf-8'), 0)

                err = 0
                if not handle:
                    try:
                        err = bass_dll.BASS_ErrorGetCode()
                    except Exception:
                        err = "?"
                loaded, handle = loaded_plugin_handle(
                    handle, err, ctype, _bass_main.BASS_PluginGetInfo)
                if loaded:
                    if err:
                        logging.info("[sound_system] %s already registered by sound_lib (handle=%s)",
                                     path, handle or "?")
                    else:
                        logging.info("[sound_system] BASS_PluginLoad OK: %s (handle=%s)", path, handle)
                    self._last_plugin_handle = handle
                    if handle:
                        self._log_plugin_formats(bass_dll, handle, dll_name)
                    return True
                logging.warning("[sound_system] BASS_PluginLoad=0 for %s (BASS error=%s)", path, err)
            except Exception as _ex:
                logging.warning("[sound_system] BASS_PluginLoad exception for %s: %s", path, _ex)
            finally:
                # Restore original CWD and clean SetDllDirectoryW
                try:
                    os.chdir(old_cwd)
                    if sys.platform == 'win32':
                        ctypes.windll.kernel32.SetDllDirectoryW(None)
                except Exception:
                    pass
                if cookie:
                    try:
                        cookie.close()
                    except Exception:
                        pass
        return False

    #: How many device numbers _create_output() tries after the default one
    #: failed, before settling for the "no sound" device.
    _FALLBACK_DEVICE_SCAN = 8

    def _create_output(self, output_cls=None):
        """Open BASS output without ever failing the launch.

        Returns (output, silent). The system default is tried first. After a
        cable or port reshuffle BASS can answer error 3 ("can't find a
        free/valid driver") for it even though devices are plugged in, and
        this used to end the launch in a fatal startup dialog. So the other
        device numbers are tried next, and as a last resort device 0, the
        "no sound" device, which always initialises: silent is then True and
        the app starts without sound, recovering through the usual device
        reinit once a device answers. Only if even device 0 fails is the
        error raised.
        """
        output_cls = output_cls or sound_lib.output.Output
        try:
            return output_cls(), False
        except Exception as exc:
            logging.warning(
                "[sound_system] BASS_Init on the default device failed (%s); trying other devices",
                exc,
            )
        for device in range(1, self._FALLBACK_DEVICE_SCAN + 1):
            try:
                output = output_cls(device=device)
                logging.warning("[sound_system] Using BASS device %s after the default failed", device)
                return output, False
            except Exception:
                continue
        logging.warning("[sound_system] No BASS output device works; starting with no sound")
        return output_cls(device=0), True

    def _announce_no_sound_fallback(self):
        """Say, once the UI is up, that WinZapp started without sound."""
        main_window = self.main_window
        if getattr(main_window, "background_mode", False):
            return

        def _speak():
            speak_output = getattr(main_window, "speak_output", None)
            if speak_output is not None:
                speak_output.output(main_window.i18n.t("audio_no_device_started_silent"))

        wx.CallAfter(_speak)

    @staticmethod
    def _log_bass_version() -> None:
        """Log the loaded BASS core version.

        Which bass.dll actually loaded decides whether the updated
        bassopus plugin can open voice notes at all (error 41 with the
        old 2.4.16 core), and without this line a log cannot tell the
        two apart. Best-effort: any failure here must not break
        playback.
        """
        try:
            bass_dll = (getattr(_bass_main, "bass_module", None)
                        or getattr(_bass_main, "bass", None))
            if bass_dll is None:
                return
            bass_dll.BASS_GetVersion.restype = ctypes.c_ulong
            version = bass_dll.BASS_GetVersion()
            logging.info(
                "[sound_system] BASS version=%d.%d.%d.%d",
                (version >> 24) & 0xFF, (version >> 16) & 0xFF,
                (version >> 8) & 0xFF, version & 0xFF,
            )
        except Exception as _e:
            logging.debug("[sound_system] BASS version log failed: %s", _e)

    def start(self):
        self.enabled = True
        if _BASS_REDIRECT_NOTE:
            logging.info("[sound_system] %s", _BASS_REDIRECT_NOTE)
        self._log_bass_version()
        self.output, silent = self._create_output()
        if silent:
            self._announce_no_sound_fallback()
        # Load BASS plugins AFTER Output() so BASS device is initialised
        self._last_plugin_handle = 0
        opus_loaded = (self._load_bass_plugin('bassopus.dll', BASS_CTYPE_STREAM_OPUS)
                       or self._load_bass_plugin('bass_opus.dll', BASS_CTYPE_STREAM_OPUS))
        if opus_loaded:
            # sound_lib registered its own older bassopus at import, and BASS
            # asks plugins in registration order (core/bass_plugins.py).
            try:
                retire_other_opus_plugins(self._last_plugin_handle)
            except Exception:
                logging.exception("[sound_system] retiring sound_lib's Opus plugin failed")

        if not opus_loaded:
            logging.warning("[sound_system] bassopus.dll not loaded — OGG Opus playback will fail")
        if not (self._load_bass_plugin('bass_aac.dll', BASS_CTYPE_STREAM_AAC)
                or self._load_bass_plugin('bassaac.dll', BASS_CTYPE_STREAM_AAC)):
            logging.warning("[sound_system] bass_aac.dll not loaded")

    def _switch_to_default_device(self, force: bool = False):
        """Actually switch BASS back to the system default device.

        sound_lib.output.Output.set_device(-1) does NOT work for this:
        internally it calls BASS_Init(-1) (which correctly resolves -1 to
        the real default device) but then ALSO calls BASS_SetDevice(-1)
        unconditionally — and BASS_SetDevice rejects -1 outright ("illegal
        device number"; -1 is only ever valid as a BASS_Init() argument).
        That call raised every single time, silently swallowed by the
        try/except this used to wrap it in, so "switch to default" was a
        no-op that lied about succeeding: the previously-selected device
        stayed active. Free + reinit directly instead, skipping Output.
        set_device()'s own broken second call.
        """
        return self._reinit_output_device(-1, force=force)

    @staticmethod
    def _is_already_initialised(exc) -> bool:
        """BASS error 14 — the device is up, which is what we wanted."""
        text = str(exc)
        return "14" in text or "already" in text.lower()

    def _output_device_is_healthy(self, device: int) -> bool:
        """Whether BASS is already on `device` and that device still exists.

        Both halves matter. "Already on it" alone is what the old sentinel
        checked, and it cannot see a device that has since been unplugged —
        BASS stays bound to an index that no longer resolves. "Still exists"
        alone would churn BASS on every call.
        """
        try:
            from sound_lib.external.pybass import (
                BASS_DEVICEINFO, BASS_GetDevice, BASS_GetDeviceInfo, BASS_DEVICE_ENABLED,
            )
        except Exception:
            return False
        target = device
        if target == -1:
            target = find_default_output_device_index()
        if target is None:
            return False
        try:
            if BASS_GetDevice() != target:
                return False
            info = BASS_DEVICEINFO()
            if not BASS_GetDeviceInfo(target, ctypes.byref(info)):
                return False
            return bool(info.flags & BASS_DEVICE_ENABLED)
        except Exception:
            # Unreadable is not healthy: fall through and reinitialise, which
            # is the safe direction — a needless reinit costs the streams that
            # are currently open, a skipped one costs all audio until restart.
            return False

    def _reinit_output_device(self, device: int, force: bool = False) -> bool:
        """Free BASS's current output device and bring `device` up, safely.

        Three faults lived in the two lines this replaces, and together they
        are both reported audio bugs.

        **It could raise, and did.** `Output.free()` is BASS_Free(), which
        frees only the *current* device; `init_device(-1)` then BASS_Init's the
        system default — which apply_effects_device() has usually already
        initialised, because it pins effects to the concrete default index. So
        BASS_Init answered 14, "already initialized", and the exception escaped
        apply_output_device() (only the set_device() branch was ever wrapped),
        through settings_dialog._validate/_apply_values/_on_ok, to the global
        handler. Captured on a live install:

            File "core/sound_system.py", line 203, in _switch_to_default_device
            File "sound_lib/output.py", line 65, in init_device
            sound_lib.main.BassError: 14, already initialized/paused/whatever

        The old device was freed and no new one was initialised, so every later
        play() raised "invalid handle" or "BASS_Start has not been successfully
        called" — the endless errors while arrowing through voice messages.
        Being already initialised is success here, not failure.

        **It skipped the case that matters.** `if self.output._device == -1:
        return` reads "already on default, nothing to do", but the device
        BASS is bound to is a concrete one resolved when -1 was last passed. If
        that device then disappears — unplug a wireless dongle and let a USB
        device take over as default — BASS is still bound to a device that no
        longer exists, and this returned without touching it. That is bug one:
        nothing plays, and only switching the device away and back repairs it,
        because that is the one path that reaches the free/init.

        **-1 is not selectable.** BASS_Init accepts -1; BASS_SetDevice rejects
        it. So the default is resolved to its real index and selected
        explicitly, leaving BASS's current device and `output._device`
        agreeing with each other.

        Never raises. Returns whether a device is usable afterwards.
        """
        if self.silenced:
            return False        # the app is leaving: BASS_Free/Init would start the output again
        from sound_lib.external.pybass import BASS_SetDevice
        if not force and self._output_device_is_healthy(device):
            # Nothing to change, and changing it anyway is destructive: a
            # free/init invalidates every BASS stream already created against
            # the device, including every Sound load_sounds() built.
            #
            # This is what the `if self.output._device == -1: return` line this
            # method replaced was really doing, and removing it shipped a
            # regression: __init__ calls apply_output_device() at line 1694,
            # load_sounds() at 1702, and _apply_configured_audio_devices() at
            # 1741 calls apply_output_device() a second time. For a user on
            # "system default" the second call used to be a no-op; unguarded it
            # frees every stream that had just been loaded, so the startup
            # sound and every effect afterwards raised "5, invalid handle".
            # Reported by a user on a fresh install within hours of the alpha.
            #
            # So the sentinel is gone but the restraint is not: skip when BASS
            # is already on the device asked for AND that device still exists.
            # The dead-device case the sentinel could not see — a dongle
            # unplugged, its index still cached — fails the health check and
            # falls through to the reinit, which is the whole point.
            return True
        self.release_retry_stream()     # BASS_Free() ends every stream, this one too
        try:
            self.output.free()
        except Exception as exc:
            # Nothing initialised, or the device is already gone. Both are
            # fine: the point of this call is what comes next.
            logging.debug("[sound_system] BASS_Free before reinit: %s", exc)
        try:
            self.output.init_device(device=device)
        except Exception as exc:
            if not self._is_already_initialised(exc):
                logging.warning("[sound_system] could not initialise output device %s: %s",
                                device, exc)
                return False
            self.output._device = device
        target = device
        if target == -1:
            target = find_default_output_device_index()
        if target is not None and target >= 0:
            try:
                BASS_SetDevice(target)
            except Exception as exc:
                logging.warning("[sound_system] could not select output device %s: %s",
                                target, exc)
                return False
        return True

    def apply_output_device(self, device_name: str, warn_on_failure: bool = False) -> bool:
        """Switch the single process-wide BASS output device to the one
        named `device_name` (every stream anywhere in the app plays through
        it — there is only one). An empty name means "system default".

        On failure the device is left on the system default (never in a
        half-freed state) and, if `warn_on_failure`, the user is told once per
        session, by speech, that playback fell back to the default. Returns
        whether the requested device is the one actually active afterwards.
        """
        self._configured_output_device = device_name or ""
        self._warned_output_failure = False
        # A deliberate change is not a recovery, and must not be held off by
        # one: the user is entitled to be listened to immediately.
        self._last_recovery_at = None
        if not device_name:
            return self._switch_to_default_device()

        idx = find_output_device_index(device_name)
        ok = False
        if idx is not None:
            try:
                self.output.set_device(idx)
                ok = True
            except Exception as e:
                logging.warning(
                    "[sound_system] Failed to switch output device to '%s': %s",
                    device_name, e,
                )
        if not ok:
            self._switch_to_default_device()
            if warn_on_failure:
                self._warn_device_failure("output", device_name)
        return ok

    def _ensure_device_inited(self, device: int) -> bool:
        """BASS_Init an extra output device on demand so an effect channel can
        be routed to it (the main Output() device is always ready). Returns True
        if the device is usable. Idempotent: 'already initialised' (BASS error
        14) counts as success.

        CRITICAL: BASS_Init(device) also makes `device` BASS's *current* device,
        which every stream created afterwards inherits — so initialising the
        effects device would silently send voice/conversation streams to it too
        (bug: everything ended up on the effects device). Save the current
        device before BASS_Init and restore it after, so this only ADDS a device
        without moving where new streams land.
        """
        try:
            from sound_lib.external.pybass import BASS_Init, BASS_GetDevice, BASS_SetDevice
            try:
                prev = BASS_GetDevice()
            except Exception:
                prev = None
            try:
                bass_call(BASS_Init, device, 44100, 0, 0, None)
            except Exception as exc:
                if not ("14" in str(exc) or "already" in str(exc).lower()):
                    raise
            finally:
                # Restore the current device so we didn't hijack new streams.
                if prev is not None and prev != device:
                    try:
                        BASS_SetDevice(prev)
                    except Exception:
                        pass
            return True
        except Exception as exc:
            logging.warning("[sound_system] BASS_Init failed for effects device %s: %s", device, exc)
            return False

    def apply_effects_device(self, device_name: str, warn_on_failure: bool = False) -> bool:
        """Choose the output device for UI effect sounds and PIN effect channels
        to it so they don't follow the voice output when it's switched.

        An empty name means "system default device" — but resolved to the
        CONCRETE default-device index, not left as None. That distinction is the
        whole fix: with the maintainer's single-process-Output model, switching
        the voice output frees + re-inits that one BASS device, and effects that
        weren't pinned to a specific device rode along with it (bug: picking a
        non-default voice output dragged the effect sounds off the default
        device too, even though effects were set to "default"). Pinning effects
        to the resolved default index keeps them there regardless.

        A named device is resolved to its BASS index instead. Either way the
        device is BASS_Init'd and stored so Sound.play() routes effect channels
        to it. Returns whether a concrete device was resolved.

        This never switches the process-wide Output; it only sets up a device
        that effect channels are individually routed to, so voice/conversation
        audio keeps playing on the main output.
        """
        self._configured_effects_device = device_name or ""
        if device_name:
            idx = find_output_device_index(device_name)
        else:
            idx = find_default_output_device_index()
        if idx is not None and self._ensure_device_inited(idx):
            self._effects_device = idx
            return True
        # Couldn't resolve/init a concrete device — fall back to None (effects
        # play on the current process device, i.e. the old shared behaviour).
        self._effects_device = None
        if warn_on_failure and device_name:
            self._warn_device_failure("output", device_name)
        return False

    def _warn_device_failure(self, kind: str, device_name: str):
        """Say, once per session, that a configured device could not be
        opened and the system default is used instead.

        Spoken, never a message box: this runs at startup, where a modal box
        sat on the UI thread in front of the queued Node spawn until the user
        answered it, so an unattended launch with headphones unplugged ended
        in "API failed to start in time" and the app closed. The setting is
        not touched, so the device is used again once it is back. Skipped in
        the no-UI --background autostart mode, as the box was.
        """
        announced = self._announced_device_failures
        logging.warning(
            "[sound_system] Configured %s device unavailable; using the system default",
            kind,
        )
        if (kind, device_name) in announced:
            return
        announced.add((kind, device_name))
        if getattr(self.main_window, "background_mode", False):
            return
        key = "audio_device_failed_output" if kind == "output" else "audio_device_failed_input"
        text = self.main_window.i18n.t(key).format(device=device_name)
        speak_output = getattr(self.main_window, "speak_output", None)
        if speak_output is not None:
            wx.CallAfter(speak_output.output, text)

    #: Floor between two output-device recoveries. See handle_playback_failure().
    _RECOVERY_COOLDOWN_SECONDS = 5.0

    def _recovery_cooldown_elapsed(self, now=None) -> bool:
        last = getattr(self, "_last_recovery_at", None)
        if last is None:
            return True
        now = time.monotonic() if now is None else now
        return (now - last) >= self._RECOVERY_COOLDOWN_SECONDS

    def handle_playback_failure(self) -> bool:
        """Called when playing a BASS stream raises (or a stream cannot be opened for
        want of an output device), on some already-active
        output device configured earlier (not the default). Falls back to
        the system default device and warns once per session — further
        failures on the same device this session stay silent so a broken
        device doesn't spam a message box on every single sound.

        BASS_Free()/BASS_Init() during that fallback invalidates every BASS
        stream that existed before it — including whichever one just failed
        to play, so the caller must not retry play() on that same stream/
        channel object (it'll raise the same "invalid handle" error again);
        it needs to reopen a fresh one from the same source file instead.
        This also reloads every cached Settings > Sound Events sound
        (main_window.load_sounds()) so those recover for future calls too,
        without needing every one of their many call sites to handle this.

        Returns True if it just performed that fallback (caller should open
        and play a brand new stream rather than retry the old one).
        """
        if self.silenced:
            return False
        # No gate on _configured_output_device. It used to return False for
        # anyone whose output was "system default", on the reasoning that there
        # is nothing to fall back *to* — but that is precisely the reported
        # failure: the default device changed under BASS (a wireless dongle
        # unplugged, a USB device taking over as default), BASS stayed bound to
        # the one that no longer exists, and nothing plays. The recovery those
        # users need is the same free/init this performs; only the *warning*
        # about a named device that could not be opened depends on there being
        # a name.
        already_warned = self._warned_output_failure
        if not self._recovery_cooldown_elapsed():
            # A reinit invalidates every existing stream, so each one produces
            # a fresh crop of failures from whatever was mid-play. Without a
            # floor between attempts those failures drive the next reinit and
            # the app spends itself rebuilding BASS. A few seconds is long
            # enough to tell "the device moved again" from "we are chasing our
            # own invalidations", and short enough that a user unplugging a
            # headset does not sit in silence.
            return False
        self._last_recovery_at = time.monotonic()
        name = self._configured_output_device
        self._warned_output_failure = True
        # Forced: this is the recovery path, reached because a stream just
        # failed to play. The device may look healthy from BASS's own answers
        # and still not be usable, which is exactly why we are here.
        if not self._switch_to_default_device(force=True):
            return False
        try:
            self.main_window.load_sounds()
        except Exception:
            logging.exception("[sound_system] load_sounds() failed while recovering from a playback failure")
        if name and not already_warned:
            # Only a device the user named can have "failed to open"; falling
            # back from a default that moved is not something to apologise for.
            self._warn_device_failure("output", name)
        return True

    def follows_default_output(self) -> bool:
        """Whether the output or the effects play on "system default"."""
        return not self._configured_output_device or not self._configured_effects_device

    def follow_default_output(self) -> bool:
        """Windows moved its default output: move what plays on "default".

        Plugging in a wired headset often makes a new endpoint the default
        while the speakers stay valid, so no stream fails and the failure
        recovery above never runs: every other program moved to the headset
        and WinZapp's sounds stayed on the speakers (report of 2026-11-18).
        Taking it out did reach the recovery, but only after a sound had been
        lost to the device that vanished. main_window/default_audio_devices.py
        calls this when the default changes (UI thread).

        The output is reinitialised only when it is on the default and BASS is
        no longer on the default's index; the reinit invalidates every stream,
        so the sounds are reloaded, and the failures of streams that were
        playing must not start a recovery of their own (the cooldown is
        armed). The effects are only re-pointed: their device is chosen at
        every play(). Returns whether anything moved.
        """
        default = find_default_output_device_index()
        if default is None:
            return False   # no default right now: nothing to move to
        reinitialised = False
        if not self._configured_output_device and not self._output_device_is_healthy(-1):
            if not self._reinit_output_device(-1, force=True):
                return False
            self._last_recovery_at = time.monotonic()
            reinitialised = True
        effects_moved = False
        if not self._configured_effects_device and (
                reinitialised or self._effects_device != default):
            self.apply_effects_device("")
            effects_moved = True
        if not (reinitialised or effects_moved):
            return False
        logging.info("[sound_system] Windows default output changed; sounds moved to it")
        if reinitialised:
            try:
                self.main_window.load_sounds()
            except Exception:
                logging.exception("[sound_system] load_sounds() failed after the default output moved")
        return True



# ── Sound event registry ────────────────────────────────────────────────────
# Every one-shot UI sound the app plays, as (settings key, default filename in
# a pack's folder) pairs, listed (and individually enable/path-customizable)
# in Settings > Sound Events. message_background is included here too so it
# gets the same enable + custom-path override as any other event; the Alert
# Tones tab's "Padrão" choice (and the per-conversation "Padrão" override)
# ultimately resolve to this same event — see
# MainWindow._resolve_message_background_path().
SOUND_EVENTS: list[tuple[str, str]] = [
    ("startup", "startup.ogg"),
    ("error", "error.ogg"),
    ("spelling_error", "spelling_error.ogg"),
    ("typing", "typing.ogg"),
    ("qrcode_loaded", "qrcode_loaded.ogg"),
    ("waiting_pairing", "waiting_pairing.ogg"),
    ("pairing_code_updated", "pairing_code_updated.ogg"),
    ("connected", "connected.ogg"),
    ("synchronizing", "synchronizing.ogg"),
    ("ai_processing", "ai_processing.ogg"),
    ("sync_complete", "sync_complete.ogg"),
    ("offline_mode", "offline_mode.ogg"),
    ("voicemsg_startrecording", "voicemsg_startrecording.ogg"),
    ("voicemsg_pauserecording", "voicemsg_pauserecording.ogg"),
    ("voicemsg_discard", "voicemsg_discard.ogg"),
    ("voicemsg_send", "voicemsg_send.ogg"),
    ("message_current", "message_current.ogg"),
    ("message_foreground", "message_foreground.ogg"),
    ("message_background", "message_background.ogg"),
    ("reaction_received", "reaction_received.ogg"),
    ("call_incoming", "call_incoming.ogg"),
    ("call_ended", "call_ended.ogg"),
    ("message_sent", "message_sent.ogg"),
    ("message_edit_saved", "message_sent.ogg"),
    ("message_edited_foreground", "message_foreground.ogg"),
    ("message_edited_background", "message_background.ogg"),
    ("audio_transition_next", "audio_transition_next.ogg"),
    ("audio_transition_end", "audio_transition_end.ogg"),
]

_VIRTUAL_BUFFER_SOUND_EVENT_LABEL_KEYS: dict[str, str] = {
    "message_foreground": "sound_event_message_foreground_virtual_buffer",
    "message_background": "sound_event_message_background_virtual_buffer",
}


def sound_event_label_key(event_key: str, virtual_buffer: bool = False) -> str:
    """The i18n key for *event_key*'s name in Settings > Event sounds."""
    if virtual_buffer and event_key in _VIRTUAL_BUFFER_SOUND_EVENT_LABEL_KEYS:
        return _VIRTUAL_BUFFER_SOUND_EVENT_LABEL_KEYS[event_key]
    return f"sound_event_{event_key}"

# An event a pack may not define sounds like the event it was derived from:
# the pack's file for that event, and the user's own file for it when the
# derived event has none (issue #824: an edit you saved sounds like a message
# sent; someone else's edit like a message received).
SOUND_EVENT_FALLBACKS: dict[str, str] = {
    "message_edit_saved": "message_sent",
    "message_edited_foreground": "message_foreground",
    "message_edited_background": "message_background",
}

# Events that stay silent until the user turns them on in Sound Events.
SOUND_EVENTS_OFF_BY_DEFAULT = frozenset({
    "message_edited_foreground",
    "message_edited_background",
})


def sound_event_enabled(event_cfg, event_key: str) -> bool:
    """Whether a Sound Events entry is on: the stored choice, else its default."""
    stored = event_cfg.get("enabled") if isinstance(event_cfg, dict) else None
    if isinstance(stored, bool):
        return stored
    return event_key not in SOUND_EVENTS_OFF_BY_DEFAULT


def sound_event_override_path(events_cfg, event_key: str) -> str:
    """The user's own file for an event, inherited from the event it derives
    from (SOUND_EVENT_FALLBACKS) when it has none of its own."""
    events_cfg = events_cfg if isinstance(events_cfg, dict) else {}
    own = (events_cfg.get(event_key) or {}).get("path", "")
    if own:
        return own
    parent = SOUND_EVENT_FALLBACKS.get(event_key)
    if parent:
        return (events_cfg.get(parent) or {}).get("path", "") or ""
    return ""

# ── Old WhatsApp sounds (2016) ─────────────────────────────────────────────
# An opt-in set of sounds recovered from WhatsApp Messenger 2.16.318 for
# Android (2016), downloaded on request (core/classic_sounds_download.py) into
# the default pack's classic/ folder (provenance: classic/SOURCE.md). Turned on from Settings > Sound Events
# ("Use old WhatsApp sounds (2016)", settings key "classic_sounds" > "whatsapp_2016").
# Until they are downloaded, or on a WhatsApp-only install (core/sound_selection
# prunes classic/), resolution falls back to the active pack.
CLASSIC_SOUNDS_FOLDER = "classic"

# Events whose sound the option replaces, mapped to their file in classic/.
# voicemsg_send gets voice_note_stop.wav: in 2016 stopping the recording and
# sending the voice note was one action with this one sound — WhatsApp had
# no separate "voice note sent" tone then (that arrived years later), so the
# send moment is where the stop sound belongs. voicemsg_discard gets
# voice_note_error.wav: the 2016 set has no cancel tone of its own and the
# error sound is its only "negative" one.
# Notification events (message_foreground / message_background) are
# deliberately absent: only the received tone of the open chat changes.
CLASSIC_EVENT_FILES: dict[str, str] = {
    "message_current": "incomingshort.m4a",
    "voicemsg_startrecording": "voice_note_start.wav",
    "voicemsg_send": "voice_note_stop.wav",
    "voicemsg_discard": "voice_note_error.wav",
}

# A sound the option ADDS for a moment that has no Sound Events entry of its
# own: a voice recording that fails to start. No list row, no per-event
# customization — silent unless the classic option is on.
CLASSIC_ONLY_EVENT_FILES: dict[str, str] = {
    "voicemsg_errorrecording": "voice_note_error.wav",
}


def resolve_classic_sound_path(default_pack, event_key: str) -> str:
    """The classic (2016) file for *event_key*, or '' when there is none for
    it or the file is not installed (a WhatsApp-only install prunes it)."""
    name = CLASSIC_EVENT_FILES.get(event_key) or CLASSIC_ONLY_EVENT_FILES.get(event_key)
    if not name or not default_pack:
        return ""
    path = _pack_relative_file(default_pack, f"{CLASSIC_SOUNDS_FOLDER}/{name}")
    return path if path and os.path.isfile(path) else ""


def classic_sounds_installed(default_pack) -> bool:
    """Whether every classic (2016) file is present in the default pack.
    False on a WhatsApp-only sound install (core/sound_selection prunes
    classic/), where resolution quietly falls back to the active pack."""
    keys = set(CLASSIC_EVENT_FILES) | set(CLASSIC_ONLY_EVENT_FILES)
    return all(resolve_classic_sound_path(default_pack, key) for key in keys)


# ── Soundpacks ───────────────────────────────────────────────────────────────
# A soundpack is a subfolder of client/sounds/ containing a *.pack.json
# manifest ({"name": ..., "events": {event_key: relative_path}, "alerts":
# {alert_key: relative_path}}) plus the .ogg files it references. Paths in
# the manifest are always relative to the pack's own folder — never absolute,
# since an absolute path baked in at manifest-authoring time would point at
# the wrong install location on a different machine.
PACK_MANIFEST_SUFFIX = ".pack.json"
DEFAULT_PACK_ID = "default"


def _find_pack_manifest(folder: str) -> "str | None":
    """Return the path to the *.pack.json manifest directly inside `folder`."""
    try:
        for name in os.listdir(folder):
            if name.lower().endswith(PACK_MANIFEST_SUFFIX):
                candidate = os.path.join(folder, name)
                if os.path.isfile(candidate):
                    return candidate
    except OSError:
        pass
    return None


def _load_pack(pack_id: str, folder: str) -> "dict | None":
    manifest = _find_pack_manifest(folder)
    if not manifest:
        return None
    try:
        with open(manifest, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return {
        "id": pack_id,
        "name": str(data.get("name") or pack_id),
        "dir": folder,
        "events": data.get("events") if isinstance(data.get("events"), dict) else {},
        "alerts": data.get("alerts") if isinstance(data.get("alerts"), dict) else {},
    }


def discover_sound_packs(sounds_root: str) -> dict:
    """Scan sounds_root for immediate subfolders containing a *.pack.json
    manifest. Returns {pack_id: pack_dict}, pack_id being the folder name."""
    packs: dict = {}
    try:
        entries = os.listdir(sounds_root)
    except OSError:
        return packs
    for entry in entries:
        folder = os.path.join(sounds_root, entry)
        if not os.path.isdir(folder):
            continue
        pack = _load_pack(entry, folder)
        if pack:
            packs[entry] = pack
    return packs


def _pack_relative_file(pack: dict, rel_path) -> str:
    """Join a pack-relative path onto the pack's dir. Returns '' if the path
    is missing or (a corrupted/hand-edited manifest) absolute — a manifest
    must never carry an absolute path, so one is treated as not resolvable
    rather than trusted."""
    if not rel_path or not isinstance(rel_path, str) or os.path.isabs(rel_path):
        return ""
    pack_dir = os.path.abspath(pack["dir"])
    candidate = os.path.abspath(os.path.join(pack_dir, rel_path))
    try:
        if os.path.commonpath((pack_dir, candidate)) != pack_dir:
            return ""
    except ValueError:
        return ""
    return candidate


def resolve_sound_event_path(active_pack, default_pack, event_key: str, override_path: str = "") -> str:
    """Resolve the file to play for a Sound Events entry, in priority order:
    1. `override_path` (a per-event custom path the user set), if it exists.
    2. The active pack's own file for this event.
    3. The default pack's file for this event — covers packs that don't
       define every event, or a broken/hand-edited settings.json leaving an
       empty/stale override path. This is the fallback the previous
       (non-pack-aware) implementation was missing: an empty or invalid
       stored path used to silently produce no sound instead of falling
       back to the bundled default.
    Returns '' if nothing resolves at all (caller falls back to NullSound).
    """
    if override_path and os.path.isfile(override_path):
        return override_path
    # A derived event (SOUND_EVENT_FALLBACKS) the pack does not define takes
    # the pack's file for its parent before the default pack is asked, so a
    # third-party pack keeps its own voice for edits too.
    keys = [event_key]
    if SOUND_EVENT_FALLBACKS.get(event_key):
        keys.append(SOUND_EVENT_FALLBACKS[event_key])
    for pack in (active_pack, default_pack if default_pack is not active_pack else None):
        if not pack:
            continue
        for key in keys:
            p = _pack_relative_file(pack, pack.get("events", {}).get(key, ""))
            if p and os.path.isfile(p):
                return p
    return ""


def validate_soundpack_folder(folder: str):
    """Check that `folder` is a valid, importable soundpack.

    Returns (ok: bool, error_i18n_key: str, parsed: dict|None). On success
    error_i18n_key is '' and parsed has 'name'/'events'/'alerts' (paths still
    relative to `folder`, not yet pointed at the copied destination).
    """
    if not folder or not os.path.isdir(folder):
        return False, "soundpack_import_error_no_folder", None

    manifest = _find_pack_manifest(folder)
    if not manifest:
        return False, "soundpack_import_error_no_manifest", None

    try:
        with open(manifest, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False, "soundpack_import_error_bad_manifest", None

    if not isinstance(data, dict) or not data.get("name") or not isinstance(data.get("events"), dict):
        return False, "soundpack_import_error_bad_manifest", None

    events = data.get("events") or {}
    alerts = data.get("alerts") if isinstance(data.get("alerts"), dict) else {}
    for rel_path in list(events.values()) + list(alerts.values()):
        if not isinstance(rel_path, str) or not rel_path:
            continue
        if os.path.isabs(rel_path):
            return False, "soundpack_import_error_absolute_path", None
        if not os.path.isfile(os.path.join(folder, rel_path)):
            return False, "soundpack_import_error_missing_file", None

    return True, "", {"name": str(data["name"]), "events": events, "alerts": alerts}


def import_soundpack(source_path, sounds_root: str):
    """Validate `source_path` (folder or .zip archive) as a soundpack, then
    copy/extract it into `sounds_root` as a new subfolder (named after the
    source folder, de-duplicated if one with that name already exists).

    Returns (ok: bool, error_i18n_key: str, new_pack_id: str|None).
    """
    if not source_path:
        return False, "soundpack_import_error_no_folder", None

    temp_dir_obj = None
    source_folder = source_path

    # If user selected a .zip file, extract it to a temporary folder first
    if os.path.isfile(source_path) and source_path.lower().endswith(".zip"):
        try:
            temp_dir_obj = tempfile.TemporaryDirectory()
            with zipfile.ZipFile(source_path, 'r') as zip_ref:
                zip_ref.extractall(temp_dir_obj.name)
            source_folder = temp_dir_obj.name
            # If the zip extracted a single root folder containing the pack,
            # use that subfolder.
            entries = [os.path.join(source_folder, e) for e in os.listdir(source_folder)]
            dirs = [e for e in entries if os.path.isdir(e)]
            if len(dirs) == 1 and not validate_soundpack_folder(source_folder)[0]:
                source_folder = dirs[0]
        except Exception:
            if temp_dir_obj is not None:
                try:
                    temp_dir_obj.cleanup()
                except Exception:
                    pass
            return False, "soundpack_import_error_invalid_zip", None

    ok, err_key, _data = validate_soundpack_folder(source_folder)
    if not ok:
        if temp_dir_obj is not None:
            try:
                temp_dir_obj.cleanup()
            except Exception:
                pass
        return False, err_key, None

    base_name = os.path.basename(os.path.normpath(source_folder)) or "soundpack"
    safe_name = "".join(c for c in base_name if c.isalnum() or c in ("-", "_")) or "soundpack"
    dest_id = safe_name
    suffix = 2
    while os.path.exists(os.path.join(sounds_root, dest_id)):
        dest_id = f"{safe_name}_{suffix}"
        suffix += 1

    dest_folder = os.path.join(sounds_root, dest_id)
    try:
        shutil.copytree(source_folder, dest_folder)
    except OSError:
        if temp_dir_obj is not None:
            try:
                temp_dir_obj.cleanup()
            except Exception:
                pass
        return False, "soundpack_import_error_copy_failed", None

    if temp_dir_obj is not None:
        try:
            temp_dir_obj.cleanup()
        except Exception:
            pass
    return True, "", dest_id


class NullSound:
    """Returned when a sound file can't be loaded — all methods are no-ops."""
    def play(self): return None
    def stop(self): pass


class Sound(stream.FileStream):
    def __init__(self, sound_system, file, event_key=None, pack_id=None,
                 looping=False, *args, allow_device_recovery=True, **kwargs):
        self.sound_system = sound_system
        self.allow_device_recovery = allow_device_recovery
        self.event_key = event_key
        # Which soundpack this event's enabled/path settings live under —
        # settings["sound_events"] is keyed {pack_id: {event_key: {...}}},
        # not flat, since a pack switch can carry different enabled states.
        self.pack_id = pack_id
        if os.path.isfile(os.path.join(self.sound_system.sound_dir, file)): #sound is a file on disk
            self.file = os.path.join(self.sound_system.sound_dir, file)
        else: #sound is coming from memory
            self.file = file
        if looping:
            kwargs["flags"] = kwargs.get("flags", 0) | stream.BASS_SAMPLE_LOOP
        super().__init__(*args, file=self.file, **kwargs)

    def play(self):
        """Start the sound. True when the audio engine accepted it, False when
        it did not (or the event is switched off); BASS confirms nothing more."""
        # Guarded, and it has to be: this is a BASS_ChannelStop on a handle
        # that may have been freed underneath us — the single commonest way
        # this whole class fails. Outside the try it escaped `play()` entirely,
        # so the recovery below never ran and the error reached the global
        # handler, which plays a sound of its own and raised again from inside
        # sys.excepthook. One stale handle then produced a pair of tracebacks
        # per QR refresh, forever:
        #
        #   File "core/sound_system.py", line 729, in play
        #   File "sound_lib/channel.py", line 139, in stop
        #   sound_lib.main.BassError: 5, invalid handle
        #
        # Stopping a channel that is not playing, or no longer exists, is not
        # a failure worth propagating — the caller asked for a sound, and the
        # try below is what knows how to deliver one.
        if self.sound_system.silenced:
            return False
        try:
            self.sound_system.release_finished_retry_stream()
        except Exception as exc:
            logging.debug("[sound_system] finished replacement stream: %s", exc)
        try:
            super().stop()
        except Exception as exc:
            logging.debug("[sound_system] stop() before play: %s", exc)
        # Each sound event can be individually enabled/disabled from the
        # Settings > Sound Events tab. Sounds not tied to an event (e.g. the
        # background notification tone, resolved dynamically elsewhere) always
        # play — there's nothing here to gate them on.
        if self.event_key is not None and self.pack_id is not None:
            events = self.sound_system.main_window.settings.get("sound_events", {})
            pack_events = events.get(self.pack_id, {})
            if not sound_event_enabled(pack_events.get(self.event_key), self.event_key):
                return False
        try:
            # Route this effect channel to the pinned effects output device
            # (None = play on the current process device, legacy behaviour).
            # Switching the voice output frees + re-inits BASS devices, so
            # re-ensure ours is initialised before routing to it; best-effort —
            # a routing failure must never silence the sound.
            dev = self.sound_system._effects_device
            if dev is not None:
                try:
                    self.sound_system._ensure_device_inited(dev)
                    self.set_device(dev)
                except Exception as exc:
                    logging.debug("[sound_system] effect set_device(%s) failed: %s", dev, exc)
            # restart=True: sound_lib's Channel.play() defaults to False,
            # which resumes from wherever BASS_ChannelStop above left the
            # read position instead of seeking back to 0. Two consecutive
            # play() calls close together (e.g. two messages arriving back
            # to back) would stop the still-playing channel and then resume
            # it near its own tail — audibly indistinguishable from a single
            # play, which is exactly the "sounds like only one message
            # arrived" bug this was reported as.
            super().play(restart=True)
            return True
        except Exception as exc:
            logging.warning("[sound_system] PLAY_FAILED %s (event %s)",
                            type(exc).__name__, self.event_key or "-")
            if not getattr(self, "allow_device_recovery", True):
                return False  # A request-owned stream must remain stoppable by its owner.
            # The configured output device may have gone away mid-session
            # (unplugged, disabled) after having worked fine earlier — fall
            # back to the system default. Retrying super().play() on `self`
            # would still fail: handle_playback_failure()'s BASS_Free()/
            # BASS_Init() invalidates this exact stream's BASS handle too
            # (confirmed live — same "invalid handle" error), so recovering
            # THIS particular play() call means reopening a fresh stream
            # from the same file rather than reusing `self`.
            # handle_playback_failure() itself already reloads every cached
            # Sound Events sound via main_window.load_sounds(), so future
            # calls to those (e.g. self.main_window.startup_sound) recover
            # on their own without going through this fallback again.
            # Inside the recovery's cooldown the device was just rebuilt by an
            # earlier failure: this stream is dead with the old one, but a new
            # one is not, so it is opened either way instead of losing the sound.
            recovered = self.sound_system.handle_playback_failure()
            try:
                retry = stream.FileStream(file=self.file)
            except Exception as retry_exc:
                logging.warning("[sound_system] PLAY_RETRY_FAILED %s (device recovered: %s)",
                                type(retry_exc).__name__, recovered)
                return False
            try:
                retry.play()
            except Exception as retry_exc:
                SoundSystem._free_once(retry)       # opened but never played: ours to free
                logging.warning("[sound_system] PLAY_RETRY_FAILED %s (device recovered: %s)",
                                type(retry_exc).__name__, recovered)
                return False
            # sound_lib frees a channel when its object is collected, which
            # would cut the sound off at once: hold it until the next retry.
            try:
                self.sound_system.hold_retry_stream(retry)
            except Exception as hold_exc:
                logging.debug("[sound_system] could not hold the replacement stream: %s", hold_exc)
            logging.info("[sound_system] sound replayed on a new stream (device recovered: %s)",
                         recovered)
            return True
        return False


def load_sound(sound_system, file, event_key=None, pack_id=None, looping=False,
               allow_device_recovery=True):
    """Create a Sound, returning NullSound if the file can't be opened."""
    try:
        return Sound(
            sound_system, file, event_key=event_key, pack_id=pack_id,
            looping=looping,
            allow_device_recovery=allow_device_recovery,
        )
    except Exception as e:
        logging.warning("[sound_system] Could not load sound '%s': %s", file, e)
        return NullSound()


class AlertPreviewController:
    """Wires a single "preview this sound" wx.Button to play/stop whatever
    file `resolve_path()` currently points at (an Alert Tones combo choice,
    a per-conversation sound choice, ...). The button's label flips between
    "play" and "stop" and flips back on its own once playback finishes —
    polled via a short wx.Timer since sound_lib has no completion callback.

    Multiple controllers can share a `group`: list (pass the same list to
    each) so starting one stops any other that's currently previewing —
    handy for the private/group pair on the Alert Tones tab, where only one
    preview at a time makes sense.
    """

    def __init__(self, main_window, button, resolve_path, group=None,
                 play_label_key="preview_sound_play", stop_label_key="preview_sound_stop"):
        self.main_window = main_window
        self.button = button
        self.resolve_path = resolve_path
        self.group = group if group is not None else [self]
        if self not in self.group:
            self.group.append(self)
        self.play_label_key = play_label_key
        self.stop_label_key = stop_label_key
        self._sound = None
        self._timer = wx.Timer(button)
        button.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        button.Bind(wx.EVT_BUTTON, self._on_click)

    def _on_click(self, event):
        if self._sound is not None:
            self.stop()
            return

        path = self.resolve_path()
        if not path or not os.path.isfile(path):
            wx.MessageBox(
                self.main_window.i18n.t("preview_sound_error"),
                self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                wx.OK | wx.ICON_ERROR, self.button.GetTopLevelParent(),
            )
            return

        for other in self.group:
            if other is not self:
                other.stop()

        try:
            snd = Sound(self.main_window.sound_system, path)
            snd.play()
        except Exception as e:
            logging.warning("[sound_system] Preview playback failed for '%s': %s", path, e)
            wx.MessageBox(
                self.main_window.i18n.t("preview_sound_error"),
                self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                wx.OK | wx.ICON_ERROR, self.button.GetTopLevelParent(),
            )
            return

        self._sound = snd
        self.button.SetLabel(self.main_window.i18n.t(self.stop_label_key))
        self._timer.Start(300)

    def _on_timer(self, event):
        if self._sound is None or not self._sound.is_playing:
            self.stop()

    def stop(self):
        self._timer.Stop()
        if self._sound is not None:
            try:
                self._sound.stop()
            except Exception:
                pass
            self._sound = None
        self.button.SetLabel(self.main_window.i18n.t(self.play_label_key))

    def refresh_label(self):
        """Call after a language change to relabel the button correctly for
        its current play/stop state."""
        key = self.stop_label_key if self._sound is not None else self.play_label_key
        self.button.SetLabel(self.main_window.i18n.t(key))
