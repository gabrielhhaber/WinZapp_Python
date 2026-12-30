"""The macOS layer, without ever showing a window (WinZapp rule 1: frames
are created but never Show()n, so nothing takes focus from VoiceOver).

Run from the repo root:  python3 -m pytest macos/tests -q
"""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "macos"), os.path.join(ROOT, "client"), os.path.join(ROOT, ".pydeps")]

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS layer")

import wx  # noqa: E402


@pytest.fixture(scope="module")
def app():
    import winzapp_mac
    winzapp_mac.install()
    a = wx.App(False)
    yield a


@pytest.fixture
def frame(app):
    f = wx.Frame(None)          # never shown
    yield f
    f.Destroy()


# ---------------------------------------------------------------- lists --

def _list(frame, rows=(("Alice", "hi"), ("Bob", "voice message 0:12"), ("Carol", ""))):
    lc = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
    lc.InsertColumn(0, "name")
    lc.InsertColumn(1, "detail")
    for i, (a, b) in enumerate(rows):
        lc.InsertItem(i, a)
        lc.SetItem(i, 1, b)
    return lc


def test_listctrl_is_the_native_stand_in(frame):
    from winzapp_mac.listctrl import MacListCtrl
    assert isinstance(_list(frame), MacListCtrl)


def test_row_text_joins_non_empty_columns(frame):
    lc = _list(frame)
    assert [lc.GetString(i) for i in range(3)] == ["Alice, hi", "Bob, voice message 0:12", "Carol"]
    assert lc.GetItemText(1, 1) == "voice message 0:12"


def test_programmatic_focus_emits_focused_and_selected(frame):
    lc = _list(frame)
    seen = []
    lc.Bind(wx.EVT_LIST_ITEM_FOCUSED, lambda e: seen.append(("focused", e.GetIndex())))
    lc.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: seen.append(("selected", e.GetIndex())))
    lc.Focus(2)
    assert seen == [("focused", 2), ("selected", 2)]
    assert lc.GetFirstSelected() == 2


def test_insert_above_selection_keeps_the_same_row_selected(frame):
    lc = _list(frame)
    lc.Focus(1)
    lc.InsertItem(0, "Zed")
    assert lc.GetItemText(lc.GetFirstSelected()) == "Bob"


def test_item_data_survives_delete(frame):
    lc = _list(frame)
    for i in range(3):
        lc.SetItemData(i, 100 + i)
    lc.DeleteItem(0)
    assert [lc.GetItemData(i) for i in range(2)] == [101, 102]


def test_checkbox_rows_show_state(frame):
    lc = _list(frame)
    lc.EnableCheckBoxes(True)
    lc.CheckItem(0, True)
    assert lc.IsItemChecked(0) and lc.GetString(0).startswith("✓")
    lc.CheckItem(0, False)
    assert not lc.GetString(0).startswith("✓")


def test_row_labels_use_mac_shortcut_names(frame):
    lc = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
    lc.InsertColumn(0, "x")
    lc.InsertItem(0, "Chats alt+1")
    assert lc.GetString(0) == "Chats Command-1"


# ---------------------------------------------------- VoiceOver rows ----

def _cell(lc, row):
    import objc
    table = objc.objc_object(c_void_p=lc.GetHandle()).documentView()
    return table.viewAtColumn_row_makeIfNecessary_(0, row, True)


def _menu_handler(frame, lc, events, destroy=True):
    def on_ctx(evt):
        row = lc.GetFirstSelected()
        m = wx.Menu()
        it = m.Append(wx.ID_ANY, "Reply\tCtrl+R")
        frame.Bind(wx.EVT_MENU, lambda e, r=row: events.append(("reply", r)), it)
        sub = wx.Menu()
        s1 = sub.Append(wx.ID_ANY, "Thumbs up")
        frame.Bind(wx.EVT_MENU, lambda e, r=row: events.append(("react", r)), s1)
        m.AppendSubMenu(sub, "React")
        frame.PopupMenu(m)
        if destroy:
            m.Destroy()          # what WinZapp's handlers do
    lc.Bind(wx.EVT_CONTEXT_MENU, on_ctx)


def test_rows_are_native_cells_with_the_row_text(frame):
    lc = _list(frame)
    cell = _cell(lc, 1)
    assert cell.className() == "WZRowCell"
    assert cell.accessibilityLabel() == "Bob, voice message 0:12"


def test_vo_space_activates_the_row(frame, app):
    lc = _list(frame)
    seen = []
    lc.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: seen.append(e.GetIndex()))
    assert _cell(lc, 2).accessibilityPerformPress()
    app.ProcessPendingEvents()
    wx.SafeYield()
    assert seen == [2]


def test_context_menu_items_become_voiceover_actions(frame):
    lc = _list(frame)
    _menu_handler(frame, lc, [])
    cell = _cell(lc, 1)
    assert cell.accessibilityCustomActions() == []      # not the focused row
    lc.Focus(1)
    assert [a.name() for a in cell.accessibilityCustomActions()] == ["Reply", "React: Thumbs up"]


def test_running_an_action_reaches_winzapps_handler(frame):
    from winzapp_mac import native_rows
    lc = _list(frame)
    events = []
    _menu_handler(frame, lc, events)
    lc.Focus(1)
    assert native_rows.run_menu_action(lc, "React: Thumbs up")
    assert events == [("react", 1)]


def test_reading_actions_leaves_no_handlers_behind(frame):
    from winzapp_mac import native_rows
    lc = _list(frame)
    events = []
    _menu_handler(frame, lc, events)
    lc.Focus(1)
    for _ in range(100):
        native_rows.menu_actions(lc)
    native_rows.run_menu_action(lc, "Reply")
    assert events == [("reply", 1)]


# ----------------------------------------------------------- audio ------

def test_microphone_recovers_after_coreaudio_restart(monkeypatch):
    from winzapp_mac import audio_mac
    calls = []

    def fake_open(self, *a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("Unanticipated host error", -9999)
        return "stream"

    monkeypatch.setattr(audio_mac._OrigPyAudio, "open", fake_open)
    monkeypatch.setattr(audio_mac.HealingPyAudio, "_reinitialise", lambda self: calls.append("reinit"))
    pa = audio_mac.HealingPyAudio.__new__(audio_mac.HealingPyAudio)
    pa._healed_since_success = False
    assert pa.open() == "stream"
    assert calls == [1, "reinit", 1]


def test_format_errors_do_not_trigger_a_rebuild(monkeypatch):
    from winzapp_mac import audio_mac

    def fake_open(self, *a, **k):
        raise OSError("Invalid sample rate", -9997)

    monkeypatch.setattr(audio_mac._OrigPyAudio, "open", fake_open)
    rebuilt = []
    monkeypatch.setattr(audio_mac.HealingPyAudio, "_reinitialise", lambda self: rebuilt.append(1))
    pa = audio_mac.HealingPyAudio.__new__(audio_mac.HealingPyAudio)
    pa._healed_since_success = False
    with pytest.raises(OSError):
        pa.open()
    assert rebuilt == []


# -------------------------------------------------------- lifecycle ----

class _StubWindow:
    def __init__(self):
        self.calls = []
        self._window_hidden = False

    def lock_chat_vault(self, **k):
        self.calls.append("lock")

    def Hide(self):
        self.calls.append("hide")

    def real_exit(self):
        self.calls.append("exit")


class _StubClose:
    def __init__(self, can_veto):
        self._can = can_veto
        self.vetoed = False

    def CanVeto(self):
        return self._can

    def Veto(self):
        self.vetoed = True


def test_closing_the_window_hides_it_and_keeps_running():
    from winzapp_mac.lifecycle_mac import on_close
    w, e = _StubWindow(), _StubClose(True)
    on_close(w, e)
    assert w.calls == ["lock", "hide"] and e.vetoed and w._window_hidden


def test_a_forced_close_still_exits():
    from winzapp_mac.lifecycle_mac import on_close
    w, e = _StubWindow(), _StubClose(False)
    on_close(w, e)
    assert w.calls == ["exit"]


# ------------------------------------------------------------ spelling --

@pytest.fixture(scope="module")
def warm_spell_server(app):
    """NSSpellServer starts cold on a fresh CI VM: its first answers time out
    ("findMisspelledWordInString timed out", measured on the macos-15-intel
    runner in three of four runs) and the checker, by design, then reports no
    errors. Give it time to come up. Nothing is skipped: if it never answers,
    the tests below still fail on their own assertions."""
    import time
    from core import spell_checker as sc
    c = sc.WindowsSpellChecker(language="en-US")
    for _ in range(10):
        if c.errors_for_text("this is a mispeled word"):
            break
        time.sleep(2)


def test_mac_spell_checker_finds_misspellings(app, warm_spell_server):
    from core import spell_checker as sc
    c = sc.WindowsSpellChecker(language="en-US")
    assert c.errors_for_text("this is a mispeled word") == [(10, 18)]


def test_finishing_a_misspelled_word_plays_the_cue_once(app, warm_spell_server):
    from core import spell_checker as sc
    cues = []
    c = sc.WindowsSpellChecker(language="en-US", on_error=lambda: cues.append(1))
    for ch in "I realy like it ":
        c.text_changed(c._last_text + ch)
    assert cues == [1]


def test_spell_checker_uses_the_winzapp_language(app):
    from core import spell_checker as sc
    c = sc.WindowsSpellChecker(language="pt-BR")
    c._get_checker()
    assert c.language.lower().startswith("pt")


# ------------------------------------------------------------- camera ---

AVF_LISTING = """\
[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FHD User Facing
[AVFoundation indev @ 0x1] [1] OBS Virtual Camera
[AVFoundation indev @ 0x1] [2] Capture screen 0
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] Audient iD44
"""


def test_cameras_are_listed_without_screens_or_microphones():
    from winzapp_mac.camera_mac import camera_names
    assert camera_names(AVF_LISTING) == ["FHD User Facing", "OBS Virtual Camera"]


def test_capture_uses_avfoundation_video_only():
    from winzapp_mac.camera_mac import capture_command
    cmd = capture_command("ffmpeg", "FHD User Facing", "30")
    assert cmd[cmd.index("-f") + 1] == "avfoundation"
    assert "FHD User Facing:none" in cmd and "-an" in cmd
    assert cmd[cmd.index("-framerate") + 1] == "30"


# ------------------------------------------------------ regional dates --

def test_dates_follow_the_mac_regional_format():
    import datetime
    from winzapp_mac import platform_mac as pm
    from Foundation import NSDateFormatter, NSLocale
    f = NSDateFormatter.alloc().init()
    f.setLocale_(NSLocale.currentLocale())
    f.setDateStyle_(1)
    f.setTimeStyle_(0)
    d = datetime.datetime(2026, 9, 28, 16, 55)
    fmt = pm.mac_date_strftime()
    assert fmt and "%" in fmt
    # Same fields, same order as macOS's own short date.
    mac = str(f.stringFromDate_(__import__("Foundation").NSDate.dateWithTimeIntervalSince1970_(d.timestamp())))
    assert [int(p) for p in mac.replace(".", "/").replace("-", "/").split("/")] == \
        [int(p) for p in d.strftime(fmt).replace(".", "/").replace("-", "/").split("/")]


# -------------------------------------------------------------- focus ---

class _FakeStatus:
    def __init__(self, focused):
        self._f = focused

    def isFocused(self):
        return self._f


class _FakeCenter:
    def __init__(self, auth, focused):
        self._auth, self._focused = auth, focused

    def authorizationStatus(self):
        return self._auth

    def focusStatus(self):
        return _FakeStatus(self._focused)


def test_focus_counts_only_when_permitted(monkeypatch):
    from winzapp_mac import focus_mac
    monkeypatch.setattr(focus_mac, "_center", lambda: _FakeCenter(3, True))
    assert focus_mac.focus_active() is True
    monkeypatch.setattr(focus_mac, "_center", lambda: _FakeCenter(0, True))
    assert focus_mac.focus_active() is False          # not authorized: behave as before
    monkeypatch.setattr(focus_mac, "_center", lambda: _FakeCenter(3, None))
    assert focus_mac.focus_active() is False


def test_focus_drives_winzapps_quiet_hours(monkeypatch):
    from winzapp_mac import focus_mac
    from core import quiet_hours
    focus_mac.install()
    monkeypatch.setattr(focus_mac, "_center", lambda: _FakeCenter(3, True))
    quiet_hours.invalidate_cache()
    assert quiet_hours.is_quiet_hours_active() is True
    monkeypatch.setattr(focus_mac, "_center", lambda: _FakeCenter(3, False))
    quiet_hours.invalidate_cache()
    assert quiet_hours.is_quiet_hours_active() is False


# ------------------------------------------------------- label texts ----

def test_a_label_that_names_a_control_is_not_a_separate_voiceover_stop(frame):
    import objc
    from winzapp_mac import accessibility_mac as am
    panel = wx.Panel(frame)
    label = wx.StaticText(panel, label="Search chats")
    field = wx.TextCtrl(panel)
    info = wx.StaticText(panel, label="Some information")
    am._apply(field)
    assert objc.objc_object(c_void_p=field.GetHandle()).accessibilityLabel() == "Search chats"
    cell = lambda w: objc.objc_object(c_void_p=w.GetHandle()).cell()
    assert not cell(label).isAccessibilityElement()
    assert cell(info).isAccessibilityElement()


# ------------------------------------------------------- pop-up buttons --

def test_readonly_combo_is_a_popup_button_that_still_talks_combo(frame):
    events = []
    combo = wx.ComboBox(frame, value="Two", choices=["One", "Two", "Three"], style=wx.CB_READONLY)
    assert isinstance(combo, wx.Choice) and isinstance(combo, wx.ComboBox)
    assert combo.GetValue() == "Two"
    combo.Bind(wx.EVT_COMBOBOX, lambda e: events.append(("combo", e.GetString())))
    combo.Bind(wx.EVT_TEXT, lambda e: events.append(("text", e.GetString())))
    combo.SetSelection(2)
    evt = wx.CommandEvent(wx.wxEVT_CHOICE, combo.GetId())
    evt.SetEventObject(combo)
    combo.GetEventHandler().ProcessEvent(evt)          # what a user's pick sends
    assert events == [("combo", "Three"), ("text", "Three")]
    combo.SetValue("One")
    assert combo.GetSelection() == 0


def test_editable_combo_stays_a_combo(frame):
    combo = wx.ComboBox(frame, choices=["a"])
    assert not isinstance(combo, wx.Choice)


# ------------------------------------------------------ notifications ---

def test_every_usernotifications_call_in_notify_mac_exists():
    """A misspelt pyobjc selector fails only at run time, inside a try that
    falls back to speech — notifications silently never appeared once."""
    import re
    import UserNotifications as UN
    src = open(os.path.join(ROOT, "macos", "winzapp_mac", "notify_mac.py"), encoding="utf-8").read()
    objs = {"center": UN.UNUserNotificationCenter, "content": UN.UNMutableNotificationContent,
            "UN.UNNotificationRequest": UN.UNNotificationRequest,
            "UN.UNTextInputNotificationAction": UN.UNTextInputNotificationAction,
            "UN.UNNotificationAction": UN.UNNotificationAction,
            "UN.UNNotificationCategory": UN.UNNotificationCategory,
            "_center": UN.UNUserNotificationCenter}
    checked = 0
    for obj, name in re.findall(r"([A-Za-z_.]+)\.([a-zA-Z]+_[A-Za-z_]*)\(", src):
        if obj in objs:
            assert hasattr(objs[obj], name), f"{obj}.{name} does not exist"
            checked += 1
    assert checked >= 8


def test_a_failed_regional_format_is_logged_and_tried_again(caplog):
    from winzapp_mac import platform_mac as pm
    answers = [RuntimeError("no formatter"), None, "%d/%m/%Y", "%m/%d/%Y"]

    @pm._logged_once
    def fmt():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert fmt() is None and "no formatter" in caplog.text
    caplog.clear()
    assert fmt() is None            # no pattern: asked again too
    assert fmt() == "%d/%m/%Y"
    # Nothing is kept here: core/locale_format.py keeps it for a few seconds, so
    # a new Date format in System Settings is seen without a restart.
    assert fmt() == "%m/%d/%Y"


def test_a_persistent_formatter_failure_is_logged_once(caplog):
    from winzapp_mac import platform_mac as pm

    @pm._logged_once
    def fmt():
        raise RuntimeError("always broken")

    for _ in range(5):
        assert fmt() is None
    assert caplog.text.count("[platform_mac]") == 1


# ---------------------------------------------------------- stale node ---

def test_only_the_runtimes_own_node_is_stopped(tmp_path):
    import shutil
    import subprocess
    import time
    from winzapp_mac import paths_mac
    node = str(tmp_path / "node")
    shutil.copy("/bin/sleep", node)
    real = subprocess.Popen([node, "30"])
    # Mentions the runtime path on its command line but runs something else.
    decoy = subprocess.Popen(["/bin/sh", "-c", "sleep 30", node])
    try:
        time.sleep(0.3)
        assert paths_mac.runtime_node_pids(node) == [real.pid]
        paths_mac._stop_stale_node(node, grace=5)
        assert real.wait(timeout=5) is not None
        assert decoy.poll() is None
    finally:
        for proc in (real, decoy):
            if proc.poll() is None:
                proc.kill()
                proc.wait()


# ----------------------------------------------------- message-box log ---

def test_the_message_box_log_never_records_the_text():
    from winzapp_mac import diagnostics_mac
    entry = diagnostics_mac.persistent_entry(
        "WinZapp", "Delete the chat with Maria Silva (5511987654321@s.whatsapp.net)?",
        "  File connect.py, line 1\n", when="2026-09-30 15:00:00")
    assert "Maria" not in entry and "5511987654321" not in entry
    assert entry.startswith("2026-09-30 15:00:00 'WinZapp' | 64 characters")
    assert "connect.py" in entry


def test_the_message_box_log_is_capped(tmp_path):
    from winzapp_mac import diagnostics_mac
    path = str(tmp_path / "message-boxes.log")
    with open(path, "w") as fh:
        fh.write("x" * 100)
    diagnostics_mac._rotate(path, max_bytes=1000)
    assert not (tmp_path / "message-boxes.log.1").exists()
    with open(path, "w") as fh:
        fh.write("x" * 2000)
    diagnostics_mac._rotate(path, max_bytes=1000)
    assert (tmp_path / "message-boxes.log.1").exists() and not (tmp_path / "message-boxes.log").exists()


def test_home_and_end_move_to_the_list_edges():
    import wx
    from winzapp_mac.listctrl import edge_row

    assert edge_row(wx.WXK_HOME, 5, 10) == 0
    assert edge_row(wx.WXK_END, 5, 10) == 9
    assert edge_row(wx.WXK_NUMPAD_END, -1, 10) == 9


def test_home_on_the_first_row_stays_load_older():
    import wx
    from winzapp_mac.listctrl import edge_row

    assert edge_row(wx.WXK_HOME, 0, 10) is None
    assert edge_row(wx.WXK_END, 9, 10) is None
    assert edge_row(wx.WXK_HOME, -1, 0) is None
    assert edge_row(wx.WXK_DOWN, 3, 10) is None


# ------------------------------------------------- audio position slider --
# VoiceOver kept reading the time from when focus reached the slider, because
# the time was its name and only focus refreshed it. Now the name is the
# visible label and the value is the time, refreshed on every SetValue (the
# playback timer) and every user move (EVT_SLIDER).

import types  # noqa: E402


def _panel(duration=300, loaded=True):
    return types.SimpleNamespace(
        _audio_stream=object() if loaded else None,
        _audio_stream_duration=duration,
        _format_duration=lambda s: f"{s // 60}:{s % 60:02d}",
        main_window=types.SimpleNamespace(i18n=types.SimpleNamespace(t=lambda k: k)),
    )


def test_the_position_follows_the_slider_value():
    from winzapp_mac.audio_slider_mac import position_text
    acc = types.SimpleNamespace(_panel=_panel(300))
    assert position_text(acc, 0, 1000) == "0:00 of 5:00"
    assert position_text(acc, 500, 1000) == "2:30 of 5:00"
    assert position_text(acc, 1000, 1000) == "5:00 of 5:00"


def test_nothing_is_said_without_loaded_audio():
    from winzapp_mac.audio_slider_mac import position_text
    assert position_text(types.SimpleNamespace(_panel=_panel(loaded=False)), 10, 1000) == ""
    assert position_text(types.SimpleNamespace(_panel=_panel(duration=0)), 10, 1000) == ""


def _slider(frame):
    from winzapp_mac import accessibility_mac
    from ui.accessible import AccessibleAudioSlider
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(wx.StaticText(frame, label="Audio progress"))
    slider = wx.Slider(frame, value=0, minValue=0, maxValue=1000)
    sizer.Add(slider)
    frame.SetSizer(sizer)
    slider.SetAccessible(AccessibleAudioSlider(_panel(300)))
    view = accessibility_mac._ns_views(slider)[0]
    return slider, view


def test_the_name_is_the_label_and_the_value_the_time(frame):
    slider, view = _slider(frame)
    assert str(view.accessibilityLabel()) == "Audio progress"
    assert str(view.accessibilityValueDescription()) == "0:00 of 5:00"


def test_playback_moving_the_slider_updates_the_value(frame):
    slider, view = _slider(frame)
    slider.SetValue(200)                       # what on_audio_timer() does
    assert str(view.accessibilityValueDescription()) == "1:00 of 5:00"
    slider.SetValue(900)
    assert str(view.accessibilityValueDescription()) == "4:30 of 5:00"


def test_a_user_move_updates_the_value_before_any_handler_runs(frame):
    from winzapp_mac import accessibility_mac
    slider, view = _slider(frame)
    accessibility_mac._orig_slider_set_value(slider, 600)   # the native move, no refresh
    evt = wx.CommandEvent(wx.wxEVT_SLIDER, slider.GetId())
    evt.SetEventObject(slider)
    accessibility_mac._Filter.filter(evt)
    assert str(view.accessibilityValueDescription()) == "3:00 of 5:00"


def test_a_slider_without_the_hook_is_left_alone(frame):
    from winzapp_mac import accessibility_mac
    slider = wx.Slider(frame, value=10, minValue=0, maxValue=100)
    assert accessibility_mac._slider_value_text(slider) is None


def test_a_video_in_the_conversation_reads_its_time():
    from winzapp_mac.audio_slider_mac import position_text
    panel = _panel(loaded=False)
    panel._current_video_msg_id = "V1"
    panel._video_player = types.SimpleNamespace(is_playing=True,
                                                get_length_seconds=lambda: 120.4)
    assert position_text(types.SimpleNamespace(_panel=panel), 250, 1000) == "0:30 of 2:00"


def _viewer(length=240.0):
    from ui.media_viewer import MediaViewerDialog
    return types.SimpleNamespace(
        _player=types.SimpleNamespace(get_length_seconds=lambda: length),
        _format_time=MediaViewerDialog._format_time,
        i18n=types.SimpleNamespace(t=lambda k: k),
    )


def test_the_media_viewer_position_reads_in_its_own_time_format():
    from winzapp_mac.audio_slider_mac import viewer_position_text
    assert viewer_position_text(_viewer(240.0), 500, 1000) == "02:00 of 04:00"
    assert viewer_position_text(_viewer(0), 500, 1000) == ""


def test_the_media_viewer_slider_keeps_its_label_and_reads_the_time(frame):
    from winzapp_mac import accessibility_mac
    from winzapp_mac.audio_slider_mac import viewer_accessible
    sizer = wx.BoxSizer(wx.HORIZONTAL)
    sizer.Add(wx.StaticText(frame, label="Position"))
    slider = wx.Slider(frame, value=0, minValue=0, maxValue=1000)
    sizer.Add(slider)
    frame.SetSizer(sizer)
    slider.SetAccessible(viewer_accessible(_viewer(240.0)))
    view = accessibility_mac._ns_views(slider)[0]
    assert str(view.accessibilityLabel()) == "Position"
    slider.SetValue(250)                      # what _on_progress_timer() does
    assert str(view.accessibilityValueDescription()) == "01:00 of 04:00"


def test_the_media_viewer_gets_the_mac_position_reading(app):
    from ui.media_viewer import MediaViewerDialog
    assert MediaViewerDialog.__init__.__module__ == "winzapp_mac.audio_slider_mac"


# ------------------------------------------------ number fields, Settings --

def test_a_number_field_is_labelled_where_voiceover_lands(frame):
    from winzapp_mac import accessibility_mac
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(wx.StaticText(frame, label="&Repeat interval (seconds):"))
    spin = wx.SpinCtrl(frame, min=1, max=30, initial=3)
    sizer.Add(spin)
    frame.SetSizer(sizer)
    accessibility_mac._apply(spin)
    text, stepper = spin.GetChildren()
    assert str(accessibility_mac._ns_views(text)[0].accessibilityLabel()) == "Repeat interval (seconds)"
    step_view = accessibility_mac._ns_views(stepper)[0]
    assert str(step_view.accessibilityLabel()) == "Repeat interval (seconds)"
    assert str(step_view.accessibilityValueDescription()) == "3"
    spin.SetValue(7)
    evt = wx.CommandEvent(wx.wxEVT_SPINCTRL, spin.GetId())
    evt.SetEventObject(spin)
    accessibility_mac._Filter.filter(evt)
    assert str(step_view.accessibilityValueDescription()) == "7"


def _settings_page(frame):
    from ui.dialogs.settings_pages import ScrollingPage
    page = ScrollingPage(frame)
    sizer = wx.BoxSizer(wx.VERTICAL)
    label = wx.StaticText(page, label="Repeat interval (seconds):")
    spin = wx.SpinCtrl(page, min=1, max=30, initial=3)
    check = wx.CheckBox(page, label="Silence typing sounds")
    for w in (label, spin, check):
        sizer.Add(w)
    page.SetSizer(sizer)
    return page, label, spin, check


def test_an_option_that_does_not_apply_is_hidden_with_its_label(frame):
    page, label, spin, check = _settings_page(frame)
    spin.Enable(False)
    check.Disable()
    assert not spin.IsShown() and not label.IsShown() and not check.IsShown()
    spin.Enable(True)
    check.Enable()
    assert spin.IsShown() and label.IsShown() and check.IsShown()


def test_a_control_the_code_hid_itself_stays_hidden(frame):
    page, label, spin, check = _settings_page(frame)
    check.Hide()
    check.Disable()
    check.Enable()
    assert not check.IsShown()


def test_dimming_outside_settings_is_unchanged(frame):
    button = wx.Button(frame, label="Apply")
    button.Disable()
    assert button.IsShown() and not button.IsEnabled()


def test_toggling_a_sound_says_its_new_state():
    from winzapp_mac.settings_rows_mac import announce_sound_event_state
    said = []
    lb = types.SimpleNamespace(GetSelection=lambda: 0,
                               GetString=lambda i: "Message received, Disabled")
    dialog = types.SimpleNamespace(
        _sound_events_list=lb,
        main_window=types.SimpleNamespace(speak_output=types.SimpleNamespace(output=said.append)))
    announce_sound_event_state(dialog)
    assert said == ["Disabled"]


def test_the_focused_control_is_hidden_only_after_focus_leaves(frame, app, monkeypatch):
    """A button that disables itself while it works must not vanish from
    under VoiceOver (review of #1253)."""
    page, label, spin, check = _settings_page(frame)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: check))
    check.Disable()
    assert check.IsShown() and not check.IsEnabled()
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
    evt = wx.FocusEvent(wx.wxEVT_KILL_FOCUS, check.GetId())
    evt.SetEventObject(check)
    check.GetEventHandler().ProcessEvent(evt)
    app.ProcessPendingEvents()
    assert not check.IsShown()
    check.Enable()
    assert check.IsShown()


def test_the_code_hiding_a_control_takes_it_back(frame):
    page, label, spin, check = _settings_page(frame)
    check.Disable()                 # hidden here
    check.Hide()                    # the code wants it hidden for its own reason
    check.Enable()
    assert not check.IsShown()


def test_the_code_showing_a_control_takes_it_back(frame):
    page, label, spin, check = _settings_page(frame)
    check.Disable()                 # hidden here
    check.Show()                    # the code shows it, dimmed
    check.Hide()                    # and later hides it again itself
    check.Enable()
    assert not check.IsShown()
