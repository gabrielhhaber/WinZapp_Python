# WinZapp for Linux

A native Linux compatibility layer and packaging setup for WinZapp, modeled
directly after `macos/`. Everything Linux-specific lives in this folder;
WinZapp's Windows and macOS code are unchanged and unaffected.

## How it works

`winzapp_linux/` is installed before WinZapp's `client/main.py` runs (by
`linux/launcher.py` in development, and by `linux/rthook_winzapp_linux.py` in
PyInstaller/Flatpak builds). It replaces Windows-only pieces with Linux
equivalents:

| Module | What it does on Linux |
|---|---|
| `accessibility_linux.py` | Stands in for `wx.Accessible` (which wxGTK cannot construct) and gives each control its accessible name and description through ATK, also from the static text before a field. |
| `listctrl_linux.py` | Draws every `wx.ListCtrl` as a native `wx.ListBox` Orca can read (shared with macOS: `client/ui/listbox_list_ctrl.py`). |
| `paths_linux.py` | Follows the XDG Base Directory spec (`$XDG_DATA_HOME/WinZapp`, `$XDG_STATE_HOME/WinZapp`); syncs the bundled/Flatpak WPPConnect runtime with reflink copies (`cp --reflink=auto`), keeping user data and pinned Puppeteer browser builds; locates and stops stale Node processes via `/proc`. |
| `autostart_linux.py` | Single-instance lock via `fcntl.flock`; login autostart via XDG `.desktop` entry in `$XDG_CONFIG_HOME/autostart/` (uses `flatpak run <id> --background` inside Flatpak). |
| `server_linux.py` | Finds listeners via `/proc/net/tcp{,6}` + `/proc/<pid>/fd` (falling back to `ss`/`lsof`), walks descendants via `/proc` (falling back to `pgrep -P`), and stops the Node process tree cleanly on quit. |
| `profile_lock_linux.py` | Finds orphaned Chromium processes holding the session's `userDataDir` via `/proc/<pid>/cmdline` (falling back to `ps`), waits/stops stragglers honoring the shutdown budget, and removes stale `Singleton*` symlinks. |
| `coord_linux.py` | Identifies WinZapp processes by executable/comm via `psutil` or `/proc` for `update_coord` lease checks. |
| `restart_linux.py` | Detached `/bin/sh` restart waiter replacing Windows' batch file; supports frozen binaries, AppImage (`$APPIMAGE`), Flatpak (the binary is run again inside the sandbox), and dev `launcher.py`. |
| `lifecycle_linux.py` | Drives `restore_window`, `hide_to_tray`, and `_on_close` through standard wxGTK APIs while keeping upstream's close-action, tray, and unsent-recording rules. |
| `speech_linux.py` | Drop-in `accessible_output2.outputs.auto.Auto` using Speech Dispatcher (`speechd` Python client, falling back to `spd-say`); detects running Orca. |
| `notify_linux.py` | Desktop notifications via `org.freedesktop.Notifications` (Gio D-Bus) with click and quick-reaction actions, per-chat replacement/close/sweep, and `notify-send` fallback. |
| `focus_linux.py` | Quiet-hours / Do Not Disturb check via KDE `org.freedesktop.Notifications.Inhibited` or GNOME `show-banners`; always fails open (`False`). |
| `sound_linux.py`, `audio_linux.py` | Maps Windows BASS plugin DLLs to Linux `.so` files and locates `ffmpeg`; recovers PortAudio if PipeWire/PulseAudio restarts mid-session. |
| `spell_linux.py` | Spell checking via PyEnchant (Hunspell/Aspell) or `hunspell` CLI fallback. |
| `camera_linux.py` | V4L2 camera listing (`/dev/video*` + `/sys/class/video4linux` or `v4l2-ctl`) and `ffmpeg -f v4l2` capture. |
| `hotkey_linux.py` | wxGTK hotkey capture in WinZapp's `(vk, mod)` format and safe no-op global hotkey manager for Wayland/sandboxed environments (bind a desktop shortcut to relaunch WinZapp and raise it via IPC). |
| `platform_linux.py` | Reveal in folder via `org.freedesktop.FileManager1.ShowItems` (or `xdg-open`), POSIX locale date/time/country/language, and dims the WASAPI-only computer-audio recording button. |
| `strings_linux.py` | Runtime substitution (`Windows` -> `Linux`, `NVDA` -> `Orca`, plus optional `<key>_linux` overrides) without editing upstream catalogs. |
| `menubar_linux.py` | Hides Windows-only self-updater/reinstall menu entries and disables Windows updater handlers. |
| `diagnostics_linux.py` | Logs `wx.MessageBox` caption, length, and stack trace (never text) to `$XDG_STATE_HOME/WinZapp/message-boxes.log` (256 KB rotation). |

## State of the port

Experimental. No build has been run with Orca or on a real desktop yet, so
screen-reader behaviour is unverified. x86_64 only.

Known gaps to close before a Linux build is published:

- In Flatpak the XDG autostart entry is written inside the sandbox, where the
  desktop never reads it (the Background portal is needed).
- The camera chosen in Settings can be ignored when `v4l2-ctl` is installed.
- Stopping the server does not check that the process on the port is WinZapp's Node.
- Without the `speechd` client, spoken text is passed to `spd-say` as an argument,
  visible to other local users in the process list.
- Notifications left by an earlier run are not removed.
- Global, call and virtual-buffer keys do nothing, and Settings does not say so.
- The Neonize engine builds and passes its tests, but pairing, calls and media
  have not been tried on Linux; calls run without the NetEq sidecar, as on macOS.
- The bridge uses the system's `ffmpeg` (with libx264) for video.
- ffmpeg is not bundled, and the usage guide (F1) does not open.

## Development run

```bash
python3 linux/launcher.py
```

## Building a standalone bundle

Needs Python 3.13, GTK3/wxPython system libraries, PortAudio (for PyAudio),
and Go and gcc for the Neonize bridge (omit with `--no-bridge`).

```bash
python3 linux/build_app.py --tarball
```

This builds `linux/dist/WinZapp/` and `linux/dist/WinZapp-linux-<arch>.tar.gz`.
Pass `--no-bridge` to skip compiling the Neonize `.so` and freezing the bridge.

## Flatpak packaging

See [`flatpak/README.md`](flatpak/README.md) for building and installing
`io.github.gabrielhhaber.WinZapp`.

## Tests

```bash
# Pure Linux layer unit tests (never open a window):
python3 -m pytest linux/tests -q -c /dev/null --rootdir linux/tests

# Contract check against client/ (runs on all platforms, including Windows CI):
python3 -m pytest tests/test_linux_layer_contract.py -q
```

## What upstream changes can break

Just like `macos/`, the Linux layer never edits `client/` files; it replaces
functions and methods at startup. Renaming or removing a target or changing a
patched function's signature fails `tests/test_linux_layer_contract.py` on any
platform.

## Not yet on Linux

- **Recording microphone + computer audio.** Windows uses WASAPI; Linux needs a
  PipeWire/PulseAudio monitor recorder. The button is shown dimmed and says so.
- **Unprompted global hotkeys on Wayland.** Wayland restricts silent global
  grabs. Configure a desktop shortcut to launch WinZapp (which raises the
  existing window via IPC).
- **Native self-updater.** Linux builds are updated through Flatpak, distro
  packages, or downloading a newer release tarball.
