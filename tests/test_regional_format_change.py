"""The Windows Regional format changes while WinZapp is open.

What is on screen is written again once, without a rebuild, and a window with date
fields keeps reading them in the format it filled them in with.
"""

import datetime
from types import SimpleNamespace as NS

import pytest

from core import locale_format
from main_window import regional_format
from tests.regional_format import pin_regional_format

LANGUAGE = {"date_fmt": "%d/%m/%Y", "time_fmt": "%H:%M", "datetime_fmt": "%d/%m/%Y %H:%M"}


def _window(calls, **changes):
    rows = [{"key": {"id": "a"}}, {"_type": "unread_separator"}, {"key": {"id": "b"}}, {"key": {}}]
    panel = NS(conversation={"remoteJid": "x"}, _sorted_messages=rows,
               _is_separator=lambda row: "_type" in row,
               refresh_message_status=lambda msg_id, status: calls.append(("row", msg_id, status)))

    class Window(NS):
        def __bool__(self):
            return self.alive
    return Window(**{**dict(
        alive=True, Bind=lambda kind, handler: None, _shutting_down=False, _chats_ui_fp="old", conversations_panel=panel,
        add_chats_to_ui=lambda: calls.append("chats"),
        _refresh_open_contact_presence_note=lambda: calls.append("last seen"),
        locked_conversations_panel=NS(
            conversations_list=NS(Freeze=lambda: None, Thaw=lambda: None),
            _repaint_chat_selection=lambda: calls.append("locked")),
        calls_panel=NS(_loaded=True, _populate_all=lambda: calls.append("calls")),
        status_panel=NS(_status_list=NS(Refresh=lambda: calls.append("status")))), **changes})


@pytest.fixture
def later(monkeypatch):
    queue = []
    monkeypatch.setattr(regional_format.wx, "CallAfter", lambda work, *args: queue.append((work, args)))
    locale_format._regional.clear()
    yield queue
    locale_format._regional.clear()
    locale_format.watch_regional_format(None)


def _run(queue):
    while queue:
        work, args = queue.pop(0)
        work(*args)


def test_a_change_writes_every_list_again_once(later, monkeypatch):
    calls, now = [], [100.0]
    state = {"v": "HH:mm"}
    window = _window(calls)
    monkeypatch.setattr(locale_format, "_clock", lambda: now[0])
    monkeypatch.setattr(locale_format, "_get_windows_locale_pattern", lambda lctype: state["v"])
    regional_format.follow_regional_format(window)
    locale_format.get_time_format("x")
    assert later == []
    state["v"] = "h:mm tt"
    now[0] += 60
    for _ in range(20):
        locale_format.get_time_format("x")
    assert len(later) == 1 and calls == []       # nothing is written by who asked
    _run(later)
    assert calls == [("row", "a", ""), ("row", "b", ""), "last seen", "chats", "locked", "calls", "status"]
    assert window._chats_ui_fp is None


def test_coming_back_to_the_window_reads_the_format_at_once(later, monkeypatch):
    calls, state, skipped = [], {"v": "HH:mm"}, []
    monkeypatch.setattr(locale_format, "_clock", lambda: 100.0)       # still fresh
    monkeypatch.setattr(locale_format, "_get_windows_locale_pattern", lambda lctype: state["v"])
    bound = {}
    regional_format.follow_regional_format(
        _window(calls, Bind=lambda kind, handler: bound.update({kind: handler})))
    locale_format.get_time_format("x")
    state["v"] = "h:mm tt"

    def activate(active):
        bound[regional_format.wx.EVT_ACTIVATE](
            NS(GetActive=lambda: active, Skip=lambda: skipped.append(active)))
    activate(False)
    assert later == []
    activate(True)
    activate(True)
    assert len(later) == 1 and skipped == [False, True, True]


def test_two_threads_noticing_queue_one_repaint_and_a_later_change_another(later):
    calls = []
    regional_format.follow_regional_format(_window(calls))
    locale_format._change_watcher()
    locale_format._change_watcher()
    assert len(later) == 1
    _run(later)
    locale_format._change_watcher()
    assert len(later) == 1


@pytest.mark.parametrize("gone", [{"alive": False}, {"_shutting_down": True}])
def test_a_window_that_closed_meanwhile_is_left_alone(gone):
    calls = []
    regional_format.repaint_dates(_window(calls, **gone))
    assert calls == []


def test_one_list_that_fails_does_not_stop_the_others():
    calls = []
    window = _window(calls, conversations_panel=None)
    regional_format.repaint_dates(window)
    assert calls == ["last seen", "chats", "locked", "calls", "status"]


def test_no_open_conversation_and_calls_never_loaded_write_nothing():
    calls = []
    window = _window(calls)
    window.conversations_panel.conversation = None
    window.calls_panel._loaded = False
    regional_format.repaint_dates(window)
    assert calls == ["last seen", "chats", "locked", "status"]


# ── windows with date fields ────────────────────────────────────────────────

def _field(value):
    return NS(GetValue=lambda: value, SetFocus=lambda: None)


def _i18n():
    return NS(t=lambda key: LANGUAGE.get(key, key))


def _future():
    day = datetime.datetime.now() + datetime.timedelta(days=20)
    # A day that reads in both orders, so a wrong order gives another date.
    return day.replace(day=5, hour=17, minute=30, second=0, microsecond=0) + datetime.timedelta(days=31)


def _opened(dialog_class, *args):
    """The dialog's fields' formats, without a window: wx refuses the stub."""
    dialog = NS()
    dialog._init_background = lambda window: setattr(dialog, "_i18n", window.i18n)
    with pytest.raises(TypeError):
        dialog_class.__init__(dialog, *args)
    return dialog


@pytest.mark.parametrize("hours, used", [("%I:%M", "%H:%M"), ("%I:%M %p", "%I:%M %p")])
def test_a_window_with_date_fields_never_takes_a_format_it_cannot_read(monkeypatch, hours, used):
    from ui.dialogs.chat_export_dialog import ChatExportDialog
    from ui.dialogs.event_dialog import EventDialog
    from ui.dialogs.schedule_dialog import ScheduleMessageDialog
    pin_regional_format(monkeypatch, date="%m/%d/%Y", time=hours)
    window = NS(i18n=_i18n())
    assert _opened(ScheduleMessageDialog, window)._date_fmt == "%m/%d/%Y"
    assert _opened(EventDialog, window)._formats == ("%m/%d/%Y", used)
    pin_regional_format(monkeypatch, date="%m/%d", time=hours)
    assert _opened(ChatExportDialog, None, window, "Ana", None)._date_format == "%d/%m/%Y"


def test_the_import_never_takes_a_format_it_cannot_read(monkeypatch):
    from core.local_history_import.filters import resolve_date_format
    pin_regional_format(monkeypatch, date="%m/%d")
    assert resolve_date_format(_i18n().t) == "%d/%m/%Y"


def test_a_schedule_is_read_in_the_format_it_was_shown_in(monkeypatch):
    from ui.dialogs.schedule_dialog import ScheduleMessageDialog
    when, ended = _future().replace(day=5), []
    pin_regional_format(monkeypatch, date="%m/%d/%Y", time="%I:%M %p")      # changed after it opened
    dialog = NS(_mw=NS(i18n=_i18n()), _date_fmt="%d/%m/%Y", _twelve=False, attachment="",
                _choosing=False, _date=_field(when.strftime("%d/%m/%Y")),
                _hour=NS(GetSelection=lambda: 17), _minute=NS(GetSelection=lambda: 30), _meridiem=None,
                _text=_field("oi"), EndModal=ended.append)
    monkeypatch.setattr("ui.dialogs.schedule_dialog.sm.validate", lambda *args: "")
    ScheduleMessageDialog._on_ok(dialog)
    assert dialog.when == int(when.timestamp()) and len(ended) == 1


def test_an_event_is_read_in_the_format_it_was_shown_in(monkeypatch):
    from ui.dialogs.event_dialog import EventDialog
    when, ended = _future().replace(day=5), []
    pin_regional_format(monkeypatch, date="%m/%d/%Y", time="%I:%M %p")
    typed = when.strftime("%d/%m/%Y")
    dialog = NS(_mw=NS(i18n=_i18n()), _formats=("%d/%m/%Y", "%H:%M"), _event={},
                _start_date=_field(typed), _start_time=_field("17:30"),
                _end_date=_field(typed), _end_time=_field("18:30"),
                _name=_field("n"), _description=_field(""), _location=_field(""),
                _call=NS(GetSelection=lambda: 0), _guests=NS(GetValue=lambda: False), EndModal=ended.append)
    dialog._options_of = lambda which, d, t: EventDialog._options_of(dialog, which, d, t)
    EventDialog._on_ok(dialog)
    assert (dialog.fields["startTime"], dialog.fields["endTime"]) == (
        int(when.timestamp()), int(when.timestamp()) + 3600) and len(ended) == 1


def test_the_import_reads_its_days_as_its_example_showed_them(monkeypatch):
    from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog
    pin_regional_format(monkeypatch, date="%m/%d/%Y", time="%I:%M %p")
    focused = []

    def control(name, value):
        return NS(GetValue=lambda: value, IsShown=lambda: True, IsEnabled=lambda: True,
                  SetFocus=lambda: focused.append(name))
    dialog = NS(_date_format="%d/%m/%Y", _mw=NS(i18n=_i18n()),
                _date_from_ctrl=control("from", "31/12/2025"), _date_to_ctrl=control("to", "x"))
    # The first day is good as it was shown, so the focus goes to the wrong one.
    LocalHistoryImportDialog._focus_validation_error(dialog, "local_import_err_invalid_date")
    assert focused == ["to"]


def test_a_native_chat_row_is_worked_out_again_in_the_new_format(monkeypatch):
    from ui.wa_views import row_data
    made = []
    monkeypatch.setattr(row_data, "chat_row", lambda *args: made.append(1) or f"row {len(made)}")
    monkeypatch.setattr(row_data, "_chat_marks", lambda *args: ())
    window = NS(i18n=_i18n(), _normalize_jid=lambda jid: jid)
    panel = NS(chats_list=[{"remoteJid": "x"}], chat_names=["Ana"],
               conversations_list=NS(GetItemCount=lambda: 1))
    rows = row_data.ChatRows(window, panel)
    pin_regional_format(monkeypatch, date="%d/%m/%Y", time="%H:%M")
    assert rows(0, "Ana") == rows(0, "Ana") == "row 1"
    pin_regional_format(monkeypatch, date="%m/%d/%Y", time="%H:%M")
    assert rows(0, "Ana") == "row 2"
