"""Every date and clock time people read is written by core/locale_format.py.

One case per place that shows one: with Windows set to a format no language of
WinZapp uses, each has to give that format. A place that formats on its own gives
the language's, and fails here.
"""

import dataclasses
import datetime
import re
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from core import locale_format
from tests.regional_format import pin_regional_format

ROOT = Path(__file__).resolve().parents[1]
MOMENT = datetime.datetime(2026, 3, 4, 17, 5)
TS = int(MOMENT.timestamp())
DATE, HOUR = "2026|03|04", "17h05"
LANGUAGE = {"date_fmt": "%d/%m/%Y", "time_fmt": "%I:%M %p", "datetime_fmt": "%d/%m/%Y %I:%M %p"}


class I18n:
    """Every other text is its key followed by what it was formatted with."""

    class _Text(str):
        def format(self, *args, **values):
            return " ".join([str(self), *(str(v) for v in values.values())])

    def t(self, key):
        return LANGUAGE.get(key) or self._Text(key)


I18N = I18n()


@pytest.fixture(autouse=True)
def _windows(monkeypatch):
    pin_regional_format(monkeypatch, date="%Y|%m|%d", time="%Hh%M")


def _window():
    return NS(i18n=I18N, settings={}, _get_contact_name=lambda *a: "Ana")


def _panel():
    from ui.conversations import ConversationsPanel
    panel = NS(main_window=_window())
    panel._format_date = lambda ts: ConversationsPanel._format_date(panel, ts)
    panel._format_full_datetime = lambda ts: ConversationsPanel._format_full_datetime(panel, ts)
    return panel


def _last_seen():
    from ui.conversation_panel.text_helpers import _fmt_last_seen
    return _fmt_last_seen(TS, I18N)


def _channel():
    from core import channels as ch
    from ui.dialogs.channels import channel_details
    channel = ch.parse_channel({"id": "5@newsletter"}, default_role="guest")
    return channel_details(dataclasses.replace(channel, created=TS), I18N, True)


def _storage_summary():
    from ui.dialogs.storage_presentation import summary
    snapshot = NS(complete=True, cancelled=False, total_bytes=1, entries=(), created=TS, volumes=(),
                  totals=dict, issues={})
    return summary(snapshot, NS(include_other_accounts=False), I18N)


def _storage_modified():
    from ui.dialogs.storage_presentation import modified_text
    return modified_text(NS(modified=TS), I18N)


def _storage_list(load, value):
    """What the held files or the history list is filled with."""
    from ui.dialogs.storage_manager_auxiliary import StorageAuxiliaryMixin
    shown = []
    dialog = NS(i18n=I18N, _alive=True, available=lambda: True, say=lambda text: None,
                service=NS(jobs=NS(start=lambda work, done: done(value, None))),
                held_list=NS(Freeze=lambda: None, Thaw=lambda: None, Set=shown.extend),
                history=NS(ChangeValue=shown.append))
    getattr(StorageAuxiliaryMixin, load)(dialog)
    return shown[0]


def _storage_held():
    class Page(list):
        next_cursor = partial = None
    item = NS(original=NS(category="media"), entry=NS(size=1), created=TS)
    return _storage_list("load_held", Page([item]))


def _community_comment():
    from ui.dialogs.community_comments import CommunityCommentsDialog
    window = NS(i18n=I18N, _normalize_jid=lambda jid: jid, self_reference_label=lambda: "me")
    return CommunityCommentsDialog._row_label(
        NS(_mw=window, _jid="x@g.us"), {"fromMe": True, "timestamp": TS, "type": "chat", "body": "oi"})


def _event():
    from core.events import time_text
    return time_text({"startTime": TS}, I18N)


def _scheduled():
    from core.scheduled_messages import row_text
    return row_text({"scheduledTime": TS, "text": "oi", "status": "pending"}, I18N)


def _transcription():
    from ui.transcription_flow import saved_when
    return saved_when(I18N, TS)


def _message_data():
    from ui.dialogs.conversation_data_dialog import _fmt_ts
    return _fmt_ts(TS, I18N)


def _whats_new():
    from main_window.whats_new_since import WhatsNewSinceMixin
    return WhatsNewSinceMixin._whats_new_seen_on(NS(i18n=I18N), {"seen_at": TS})


def _import_backup():
    from core.local_history_import.ui_helpers import _format_local_date
    return _format_local_date(TS, I18N.t)


BOTH = {
    "message row": lambda: _panel()._format_date(TS),
    "message data": lambda: _panel()._format_full_datetime(TS),
    "conversation data": _message_data,
    "last seen": _last_seen,
    "chat list preview": lambda: locale_format.preview_time_text(TS, I18N),
    "storage manager, when measured": _storage_summary,
    "storage manager, file": _storage_modified,
    "storage manager, held files": _storage_held,
    "storage manager, history": lambda: _storage_list("refresh_history", [{"time": TS}]),
    "community comment": _community_comment,
    "event": _event,
    "scheduled message": _scheduled,
    "saved transcription": _transcription,
    "what is new since": _whats_new,
    "import, backup date": _import_backup,
}


@pytest.mark.parametrize("place", BOTH)
def test_a_date_and_hour_follow_windows(place):
    text = BOTH[place]()
    assert DATE in text and HOUR in text


def test_a_date_alone_follows_windows():
    from core.local_history_import.filters import format_local_date_only
    from ui.wa_views.row_data import row_time
    assert DATE in _channel()
    assert row_time(TS, I18N) == DATE
    assert format_local_date_only(TS, I18N.t) == DATE


def test_an_hour_alone_follows_windows():
    from core import status_bar
    from ui.wa_views.row_data import row_time
    assert row_time(TS, I18N, today=MOMENT.date()) == HOUR
    fields = status_bar.compose_fields(I18N, [{"id": "sync", "on": True}], {"last_sync": TS})
    assert len(fields) == 1 and HOUR in fields[0]


def test_a_business_says_its_hours_and_the_month_it_joined():
    from core.contact_details import business_lines
    lines = business_lines({"memberSince": "Joined in March, 2019", "hours": [
        {"day": "mon", "mode": "specific_hours", "ranges": [[540, 1065]]}]}, I18N)
    assert any("09h00" in line and "17h45" in line for line in lines)
    assert lines[-1].endswith("2019|03")


def test_one_pattern_serves_a_whole_batch():
    """The bulk transcription, the copied lines and the text given to the AI."""
    from core.message_copy_format import format_copied_message
    assert format_copied_message(TS, "Ana", "oi", locale_format.regional_pattern(I18N.t)) \
        == f"{DATE} {HOUR} - Ana: oi"


def test_the_channel_windows_write_dates_as_the_conversation_does():
    from ui.dialogs.channel_insights_dialog import ChannelInsightsDialog
    dialog = NS(_mw=NS(conversations_panel=_panel()), _i18n=I18N)
    assert ChannelInsightsDialog._date(dialog, TS) == _panel()._format_date(TS)


def test_only_the_central_module_uses_the_language_formats():
    """The catalog records which files use each key (its "#:" lines, written by
    translations-update). A second file there is a second formatter."""
    catalog = (ROOT / "translations/en-US/LC_MESSAGES/winzapp.po").read_text(encoding="utf-8")
    for key in LANGUAGE:
        entry = next(block for block in re.split(r"\n\s*\n", catalog) if f'msgctxt "{key}"' in block)
        files = set(re.findall(r"client/\S+\.py", "\n".join(
            line for line in entry.splitlines() if line.startswith("#:"))))
        assert files == {"client/core/locale_format.py"}, key
