"""Unit tests for the Linux compatibility layer.

All tests are pure Python / stubbed and never open a window (WinZapp rule 1).
Run from repo root:
    python3 -m pytest linux/tests -q -c /dev/null --rootdir linux/tests
"""

import os
import sys
import types

import pytest
import wx

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "linux"), os.path.join(ROOT, "client")]

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux layer")


def test_strings_linux_substitutes_windows_and_nvda_and_honors_variants():
    from winzapp_linux.strings_linux import linux_wording
    data = {
        "greeting": "Start with Windows and NVDA",
        "autostart": "Start with Windows",
        "autostart_linux": "Start at login",
    }
    out = linux_wording(data)
    assert out["greeting"] == "Start with Linux and Orca"
    assert out["autostart"] == "Start at login"


def test_server_linux_parses_proc_net_tcp_and_ss():
    from winzapp_linux import server_linux
    sample = (
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        "   0: 0100007F:189C 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 424242 1\n"
        "   1: 0100007F:189C 0100007F:C123 01 00000000:00000000 00:00000000 00000000  1000        0 999999 1\n"
    )
    assert server_linux._parse_proc_net_tcp_inodes(sample, 6300) == {"424242"}
    assert server_linux._parse_proc_net_tcp_inodes(sample, 6301) == set()
    ss_out = 'LISTEN 0 511 127.0.0.1:6300 0.0.0.0:* users:(("node",pid=51234,fd=21))'
    assert server_linux._parse_ss_pid(ss_out) == 51234


def test_camera_linux_parses_v4l2_ctl_output():
    from winzapp_linux.camera_linux import camera_names, capture_command
    sample = (
        "Integrated Camera: Integrated C (usb-0000:00:14.0-5):\n"
        "\t/dev/video0\n"
        "\t/dev/video1\n"
        "\n"
        "OBS Virtual Camera (platform:v4l2loopback-000):\n"
        "\t/dev/video2\n"
    )
    assert camera_names(sample) == ["Integrated Camera: Integrated C (usb-0000:00:14.0-5)",
                                    "OBS Virtual Camera (platform:v4l2loopback-000)"]
    cmd = capture_command("ffmpeg", "/dev/video0", "30")
    assert cmd[cmd.index("-f") + 1] == "v4l2"
    assert "/dev/video0" in cmd and "-an" in cmd


def test_restart_linux_builds_expected_commands():
    from winzapp_linux import restart_linux
    assert restart_linux.restart_command(
        "/usr/bin/python3", ["main.py", "--account", "a1", "--background"],
        False, "/repo/linux/launcher.py", ("--background", "--post-update"),
    ) == ["/usr/bin/python3", "/repo/linux/launcher.py", "--account", "a1"]
    assert restart_linux.restart_command(
        "/app/share/winzapp/WinZapp", ["WinZapp", "--account", "a1", "--background"],
        True, "/unused", ("--background",),
    ) == ["/app/share/winzapp/WinZapp", "--account", "a1"]
    assert restart_linux.restart_command(
        "/tmp/.mount_xyz/WinZapp", ["WinZapp", "--account", "a2"],
        True, "/unused", ("--background",), appimage="/home/user/WinZapp.AppImage",
    ) == ["/home/user/WinZapp.AppImage", "--account", "a2"]


def test_autostart_linux_uses_xdg_autostart_dir(monkeypatch, tmp_path):
    from winzapp_linux import autostart_linux
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.delenv("FLATPAK_ID", raising=False)
    expected = str(tmp_path / "cfg" / "autostart" / f"{autostart_linux.DEFAULT_APP_ID}.desktop")
    assert autostart_linux.autostart_path() == expected
    autostart_linux.enable_autostart()
    assert autostart_linux.is_autostart_enabled()
    content = open(expected, encoding="utf-8").read()
    assert "Type=Application" in content and "--background" in content
    autostart_linux.disable_autostart()
    assert not autostart_linux.is_autostart_enabled()


def test_autostart_linux_single_instance_flock(tmp_path, monkeypatch):
    import fcntl
    from winzapp_linux import autostart_linux
    import app_paths
    monkeypatch.setattr(app_paths, "data_path", lambda *p: str(tmp_path.joinpath(*p)))
    assert autostart_linux.acquire_single_instance_mutex() is True
    # Release cleanly after test
    if autostart_linux._lock_fh is not None:
        fcntl.flock(autostart_linux._lock_fh.fileno(), fcntl.LOCK_UN)
        autostart_linux._lock_fh.close()
        autostart_linux._lock_fh = None


def test_focus_linux_fails_open(monkeypatch):
    from winzapp_linux import focus_linux
    monkeypatch.setattr(focus_linux, "_kde_inhibited", lambda: None)
    monkeypatch.setattr(focus_linux, "_gnome_dnd", lambda: None)
    assert focus_linux.focus_active() is False
    monkeypatch.setattr(focus_linux, "_kde_inhibited", lambda: True)
    assert focus_linux.focus_active() is True
    monkeypatch.setattr(focus_linux, "_kde_inhibited", lambda: None)
    monkeypatch.setattr(focus_linux, "_gnome_dnd", lambda: True)
    assert focus_linux.focus_active() is True


def test_diagnostics_linux_redacts_message_text_and_rotates(tmp_path):
    from winzapp_linux import diagnostics_linux
    entry = diagnostics_linux.persistent_entry(
        "WinZapp", "Delete chat with Maria Silva (5511987654321@s.whatsapp.net)?",
        "  File connect.py, line 1\n", when="2026-12-29 18:00:00",
    )
    assert "Maria" not in entry and "5511987654321" not in entry
    assert "characters" in entry and "connect.py" in entry

    p = tmp_path / "message-boxes.log"
    p.write_text("x" * 200, encoding="utf-8")
    diagnostics_linux._rotate(str(p), max_bytes=100)
    assert (tmp_path / "message-boxes.log.1").exists() and not p.exists()


def test_profile_lock_linux_matches_session_cmdline():
    from winzapp_linux import profile_lock_linux
    ps = (
        "1234 /usr/bin/chrome-headless-shell --user-data-dir=/home/u/.local/share/WinZapp/data/global/api/userDataDir/acct1\n"
        "5678 /usr/bin/chrome-headless-shell --user-data-dir=/home/u/.local/share/WinZapp/data/global/api/userDataDir/acct2\n"
    )
    assert profile_lock_linux.owning_pids(ps, "acct1") == [1234]
    assert profile_lock_linux.owning_pids(ps, "acct2") == [5678]


def test_paths_linux_runtime_sync_and_stale_node(tmp_path):
    from winzapp_linux import paths_linux
    bundle = tmp_path / "bundle"
    runtime = tmp_path / "runtime"
    (bundle / "node").mkdir(parents=True)
    (bundle / "api").mkdir(parents=True)
    (bundle / "node" / "node").write_text("#!/bin/sh\n", encoding="utf-8")
    (bundle / "STAMP").write_text("v1\n", encoding="utf-8")

    assert paths_linux.sync_runtime(str(bundle), str(runtime)) is True
    assert (runtime / "STAMP").read_text(encoding="utf-8").strip() == "v1"
    # Second sync with same stamp is a no-op
    assert paths_linux.sync_runtime(str(bundle), str(runtime)) is False


def test_platform_linux_file_uri_and_locale_parsing(monkeypatch):
    from winzapp_linux import platform_linux
    assert platform_linux._file_uri("/tmp/hello world.txt") == "file:///tmp/hello%20world.txt"
    monkeypatch.setenv("LC_ALL", "pt_BR.UTF-8")
    platform_linux.linux_country_iso2.cache_clear()
    assert platform_linux._posix_locale_tag() == "pt-BR"
    assert platform_linux.linux_country_iso2() == "BR"


def test_coord_linux_matches_current_process():
    from winzapp_linux import coord_linux
    assert coord_linux.matches_us(os.getpid()) is True


def test_runtime_prune_linux_filters_platform_entries():
    import runtime_prune
    assert runtime_prune._for_this_linux({"os": ["linux"], "cpu": ["x64"]}, "x64") is True
    assert runtime_prune._for_this_linux({"os": ["darwin"], "cpu": ["arm64"]}, "x64") is False
    assert runtime_prune._for_this_linux({"os": ["!linux"]}, "x64") is False
    assert runtime_prune._for_this_linux({"os": ["linux"], "cpu": ["arm64"]}, "x64") is False


def test_spell_linux_word_regex_and_hunspell(monkeypatch):
    from winzapp_linux import spell_linux
    fake_res = types.SimpleNamespace(returncode=0, stdout="mispeled\n")
    monkeypatch.setattr(spell_linux.subprocess, "run", lambda *a, **k: fake_res)
    assert spell_linux._hunspell_errors("hunspell", "en_US", "this is mispeled ok") == [(8, 16)]


class _Accessible:
    def GetName(self, _child):
        return (wx.ACC_OK, "Search conversations")

    def GetDescription(self, _child):
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetKeyboardShortcut(self, _child):
        return (wx.ACC_OK, "Ctrl+F")


def test_accessibility_linux_stand_in_can_be_built_and_read():
    from winzapp_linux import accessibility_linux as a11y
    base = a11y.LinuxAccessible()
    assert a11y.accessible_texts(base) == ("", "")
    assert a11y.accessible_texts(_Accessible()) == ("Search conversations", "Ctrl+F")
    assert a11y.clean_label("&Name:") == "Name"


def test_hotkey_stop_accepts_wait():
    from winzapp_linux.hotkey_linux import LinuxHotkeyManager
    LinuxHotkeyManager(1, 2, lambda: None).stop(wait=True)


def test_notification_body_is_not_read_as_markup():
    from winzapp_linux.notify_linux import markup_text
    assert markup_text('a < b <img src="x">') == 'a &lt; b &lt;img src="x"&gt;'


def test_bundle_takes_every_bass_library(tmp_path):
    import build_app
    with pytest.raises(RuntimeError):
        build_app.bass_libraries(str(tmp_path))
    lib = tmp_path / "sound_lib" / "lib" / "x64"
    lib.mkdir(parents=True)
    for name in ("libbass.so", "libbass_fx.so", "bass.dll"):
        (lib / name).write_bytes(b"")
    assert [os.path.basename(src) for src, _ in build_app.bass_libraries(str(tmp_path))] == [
        "libbass.so", "libbass_fx.so"]


def test_flatpak_sandbox_cannot_run_host_commands():
    manifest = os.path.join(ROOT, "linux", "flatpak", "io.github.gabrielhhaber.WinZapp.yml")
    with open(manifest, encoding="utf-8") as fh:
        assert "org.freedesktop.Flatpak" not in fh.read()


def test_the_widget_pointer_is_not_the_window_id():
    from winzapp_linux import accessibility_linux as a11y
    win = types.SimpleNamespace(GetGtkWidget=lambda: 4096, GetHandle=lambda: 7)
    assert a11y.gtk_widget(win) == 4096
    assert a11y.gtk_widget(types.SimpleNamespace(GetGtkWidget=lambda: None)) == 0


def test_bridge_bundle_linux_library_names():
    import bridge_bundle
    assert bridge_bundle.library_name("x86_64") == "neonize-linux-amd64.so"
    assert bridge_bundle.library_name("aarch64") == "neonize-linux-arm64.so"


def test_child_processes_get_the_users_library_path():
    from winzapp_linux.paths_linux import restore_library_path
    environ = {"LD_LIBRARY_PATH": "/app/_internal"}
    restore_library_path(environ)
    assert environ == {"PYINSTALLER_RESET_ENVIRONMENT": "1"}
    environ = {"LD_LIBRARY_PATH": "/app/_internal:/opt", "LD_LIBRARY_PATH_ORIG": "/opt"}
    restore_library_path(environ)
    assert environ == {"LD_LIBRARY_PATH": "/opt", "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def test_the_linux_bundle_puts_the_bridge_beside_the_program():
    import bridge_bundle
    from winzapp_linux import paths_linux
    assert bridge_bundle.bundled_dir("/app") == os.path.join("/app", "neonize_bridge")
    assert paths_linux.BRIDGE_FOLDER == bridge_bundle.FOLDER


def test_notification_text_ends_with_a_full_stop_before_the_unread_line(monkeypatch):
    from unittest.mock import Mock

    from winzapp_linux import notify_linux

    sent = []
    monkeypatch.setitem(sys.modules, "gi", types.SimpleNamespace(
        repository=types.SimpleNamespace(GLib=Mock())))
    monkeypatch.setitem(sys.modules, "gi.repository", types.SimpleNamespace(GLib=Mock()))
    monkeypatch.setattr(notify_linux, "_dbus_notify",
                        lambda replaces, title, body, *a: sent.append((title, body)))
    monkeypatch.setattr(notify_linux, "_send_via_notify_send",
                        lambda title, body: True)
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
    monkeypatch.setattr("core.notification_manager.format_toast_unread_suffix",
                        lambda count, i18n: "✉️")
    manager = Mock()
    manager.main_window.get_chat.return_value = {"unreadCount": 2}
    manager.main_window.is_chat_locked.return_value = False
    manager._toast_tag.return_value = "tag"
    manager._TOAST_REACTIONS = []

    notify_linux._dispatch(manager, "Name", "hi", "x@s.whatsapp.net")
    notify_linux._dispatch(manager, "Name replied: hi", "", "x@s.whatsapp.net")

    assert sent == [("Name", "hi.\n✉️"), ("Name replied: hi.", "✉️")]
