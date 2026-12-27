"""A plain wx.ListBox registered with native_rows.adopt_listbox: VO-Space
(AXPress) on a row runs its Space/Enter action, the row's new text is set in
place, and an unregistered ListBox is left exactly as wx made it.

Frames are created but never Show()n (WinZapp rule 1), as in test_layer.
"""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "macos"), os.path.join(ROOT, "client"), os.path.join(ROOT, ".pydeps")]

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS layer")

import wx  # noqa: E402

_VIEW_FOR = "tableView:viewForTableColumn:row:"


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


def _table(lb):
    import objc
    return objc.objc_object(c_void_p=lb.GetHandle()).documentView()


def _cell(lb, row):
    return _table(lb).viewAtColumn_row_makeIfNecessary_(0, row, True)


def _run_pending(app):
    app.ProcessPendingEvents()
    wx.SafeYield()


ROWS = ["Message received, Enabled", "Message sent, Enabled", "Call ringing, Disabled"]


def _toggling_list(frame, calls):
    """A ListBox wired like Settings > Event sounds: Space toggles the
    selected row, rewriting its label with SetString()."""
    from winzapp_mac import native_rows
    lb = wx.ListBox(frame, choices=list(ROWS))
    lb.SetSelection(0)

    def toggle(row):
        idx = lb.GetSelection()
        calls.append((row, idx))
        text = lb.GetString(idx)
        flipped = text.replace("Enabled", "Disabled") if text.endswith("Enabled") \
            else text.replace("Disabled", "Enabled")
        lb.SetString(idx, flipped)
        lb.SetSelection(idx)

    native_rows.adopt_listbox(lb, toggle)
    return lb


def test_vo_space_on_a_row_toggles_it_once_and_leaves_the_selection_there(frame, app):
    calls, selected = [], []
    lb = _toggling_list(frame, calls)
    lb.Bind(wx.EVT_LISTBOX, lambda e: selected.append(e.GetInt()))
    cell = _cell(lb, 2)
    assert cell.className() == "WZRowCell"
    assert cell.accessibilityLabel() == "Call ringing, Disabled"

    assert cell.accessibilityPerformPress()
    _run_pending(app)

    assert calls == [(2, 2)]                     # once, on the pressed row
    assert selected == [2]                       # selected as a click would
    assert lb.GetSelection() == 2
    assert lb.GetString(2) == "Call ringing, Enabled"
    assert _cell(lb, 2).accessibilityLabel() == "Call ringing, Enabled"


def test_vo_space_on_the_selected_row_does_not_reselect_it(frame, app):
    calls, selected = [], []
    lb = _toggling_list(frame, calls)
    lb.Bind(wx.EVT_LISTBOX, lambda e: selected.append(e.GetInt()))
    assert _cell(lb, 0).accessibilityPerformPress()
    _run_pending(app)
    assert calls == [(0, 0)] and selected == [] and lb.GetSelection() == 0
    assert lb.GetString(0) == "Message received, Disabled"


def test_the_label_update_changes_that_row_only(frame, app, monkeypatch):
    from winzapp_mac import native_rows
    plans = []
    real = native_rows.reload_plan
    monkeypatch.setattr(native_rows, "reload_plan",
                        lambda *a: plans.append(real(*a)) or plans[-1])
    lb = _toggling_list(frame, [])
    other = _cell(lb, 0)
    assert _cell(lb, 1).accessibilityPerformPress()
    app.ProcessPendingEvents()      # runs the CallAfter; no run-loop pass
    assert plans == [(native_rows.ROW, 1)]        # no full reload
    assert _cell(lb, 0) is other                  # other rows' views kept
    assert _cell(lb, 1).accessibilityLabel() == "Message sent, Disabled"


def test_a_destroyed_list_box_ignores_a_late_press(frame, app):
    calls = []
    lb = _toggling_list(frame, calls)
    assert _cell(lb, 1).accessibilityPerformPress()
    lb.Destroy()
    _run_pending(app)
    assert calls == []


def test_an_unregistered_list_box_keeps_wx_stock_rows(frame):
    lb = wx.ListBox(frame, choices=list(ROWS))
    table = _table(lb)
    assert not table.respondsToSelector_(_VIEW_FOR)    # still cell-based
    assert table.viewAtColumn_row_makeIfNecessary_(0, 1, True) is None
    assert "SetString" not in vars(lb)
    lb.SetString(1, "Message sent, Disabled")
    assert lb.GetString(1) == "Message sent, Disabled"


def test_settings_event_sounds_list_is_registered_with_the_real_toggle(frame, app, monkeypatch):
    """settings_rows_mac wraps SettingsDialog._build_sound_events_controls;
    VO-Space then runs upstream's own _toggle_current_sound_event."""
    from ui.dialogs import settings_dialog
    from winzapp_mac import settings_rows_mac

    class Dialog:
        _current_pack_id = "default"

        def __init__(self):
            self._pack_event_settings = {}
            self.dirty = 0

        def _sound_event_label(self, key, enabled):
            return f"{key}, {'Enabled' if enabled else 'Disabled'}"

        def _mark_dirty(self):
            self.dirty += 1

    def stock_build(self):
        keys = [k for k, _f in settings_dialog.SOUND_EVENTS[:3]]
        self._sound_events_list = wx.ListBox(frame, choices=[
            self._sound_event_label(k, settings_dialog.sound_event_enabled(None, k)) for k in keys])
        self._sound_events_list.SetSelection(0)

    monkeypatch.setattr(settings_dialog.SettingsDialog, "_build_sound_events_controls", stock_build)
    settings_rows_mac.install()
    dlg = Dialog()
    settings_dialog.SettingsDialog._build_sound_events_controls(dlg)
    lb = dlg._sound_events_list
    before = lb.GetString(1)

    assert _cell(lb, 1).accessibilityPerformPress()
    _run_pending(app)

    assert lb.GetSelection() == 1 and dlg.dirty == 1
    assert lb.GetString(1) != before
    assert _cell(lb, 1).accessibilityLabel() == lb.GetString(1)


def test_settings_search_results_open_the_setting_on_vo_space(frame, app, monkeypatch):
    """settings_rows_mac wraps SettingsPages.build_navigation; VO-Space on a
    result runs upstream's own _on_result_activated, as Space/Enter do."""
    from ui.dialogs import settings_pages
    from winzapp_mac import settings_rows_mac
    opened = []

    class Pages:
        pass

    def stock_build(self, parent):
        self._results = wx.ListBox(frame, choices=["Sounds: Event sounds", "Chats: Archive"])
        return None

    monkeypatch.setattr(settings_pages.SettingsPages, "build_navigation", stock_build)
    monkeypatch.setattr(settings_pages.SettingsPages, "_on_result_activated",
                        lambda self, event: opened.append(self._results.GetSelection()))
    settings_rows_mac.install()
    pages = Pages()
    settings_pages.SettingsPages.build_navigation(pages, frame)

    assert _cell(pages._results, 1).accessibilityPerformPress()
    _run_pending(app)
    assert opened == [1]
