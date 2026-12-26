"""Exporting a chat to a text file (core/chat_export.py): what may be in it,
how it is read from the database, written, stopped, and read back by the
importer. And that the panel and its window give it what it needs, without
building a window."""
import datetime
import os
import threading
from types import SimpleNamespace as NS

import pytest
from cryptography.fernet import Fernet

from core import chat_export as export
from core.database_bridge import DatabaseBridge
from core.local_history_import.txt_export_reader import open_txt_export_source
from tests.locales import registered_locale_codes
from tests.mnemonics import load_strings, mnemonic
from ui.conversation_panel import chat_export as panel_module
from ui.conversation_panel.chat_export import ChatExportMixin
from ui.dialogs import chat_export_dialog as window_module
from ui.dialogs.chat_export_dialog import ChatExportDialog

PHONE, LID = "5511999990000@s.whatsapp.net", "100000000000001@lid"
GROUP = "120363000000000000@g.us"
T0 = int(datetime.datetime(2026, 3, 5, 14, 30).timestamp())


def text(message_id, stamp, body="hi", *, mine=False, jid=PHONE, **more):
    return {"key": {"id": message_id, "remoteJid": jid, "fromMe": mine}, "messageTimestamp": stamp,
            "messageType": "conversation", "message": {"conversation": body}, **more}


# ── What may be exported ────────────────────────────────────────────────────

@pytest.mark.parametrize("jid,offered", [
    (PHONE, True), (GROUP, True), (LID, True), ("5511999990000@c.us", True),
    ("1@newsletter", False), ("status@broadcast", False), ("", False), (None, False)])
def test_conversations_and_groups_only(jid, offered):
    assert export.offered_for(jid) is offered


@pytest.mark.parametrize("details,group,problem", [
    ({"advancedPrivacy": False}, False, ""), ({"advancedPrivacy": False}, True, ""),
    ({"advancedPrivacy": True}, False, "chat_export_private"),
    ({"advancedPrivacy": True}, True, "chat_export_private"),
    # No message of the person ever brought the setting: nothing says it is on.
    ({"advancedPrivacy": None}, False, ""),
    # The group was asked about and did not answer.
    ({"advancedPrivacy": None}, True, "chat_export_unchecked"),
    ({}, False, "chat_export_unchecked"), ({}, True, "chat_export_unchecked")])
def test_a_private_chat_is_refused_and_so_is_a_doubt(details, group, problem):
    assert export.privacy_problem(details, group) == problem


def test_the_period_includes_both_days():
    start, end = export.period(" 05/03/2026", "05/03/2026 ", "%d/%m/%Y")
    assert start == int(datetime.datetime(2026, 3, 5).timestamp())
    assert end == int(datetime.datetime(2026, 3, 6).timestamp())


@pytest.mark.parametrize("first,last", [
    ("06/03/2026", "05/03/2026"), ("", "05/03/2026"), ("2026-03-05", "05/03/2026"), ("05/03/2026", "31/12/9999")])
def test_a_period_that_does_not_read_is_refused(first, last):
    assert export.period(first, last, "%d/%m/%Y") is None


@pytest.mark.parametrize("chat,since", [
    ({}, None), ({"ephemeralDuration": 0, "ephemeralSettingTimestamp": T0}, None),
    ({"ephemeralDuration": 86400, "ephemeralSettingTimestamp": T0}, T0),
    ({"ephemeralDuration": 86400, "ephemeralSettingTimestamp": T0 * 1000}, T0),
    # On since nobody knows when: a doubt keeps them out.
    ({"ephemeralDuration": 86400}, 0)])
def test_since_when_messages_disappear(chat, since):
    assert export.temporary_since(chat) == since


@pytest.mark.parametrize("message", [
    None, {**text("a", T0), "messageType": "reactionMessage"},
    {**text("a", T0), "messageType": "protocolMessage"},
    {**text("a", T0), "messageType": "viewOnceUnavailableMessage"},
    {**text("a", T0), "messageType": "viewOnceMessageV2"},
    {**text("a", T0), "messageType": "imageMessage", "message": {"imageMessage": {"viewOnce": True}}},
    text("a", T0, _send_failed=True), text("a", T0, _local_pending=True)])
def test_what_stays_out(message):
    assert not export.is_exported(message)


def test_a_line_is_the_one_of_whatsapp():
    assert export.export_line(text("a", T0), "Ana: the\nfirst", "hi") == "05/03/2026, 14:30 - Ana the first: hi"
    assert export.export_line(text("a", T0 * 1000), "", "Ana left") == "05/03/2026, 14:30 - Ana left"


@pytest.mark.parametrize("title,name", [
    ("Chat with A/B: C", "Chat with A-B_ C.txt"), ("Chat\\x", "Chat-x.txt"), ("  ", ".txt")])
def test_the_file_is_named_after_the_chat(title, name):
    found = export.file_name(title)
    assert not set(found) & set('<>:"/\\|?*') and found.endswith("txt")
    if title.strip():
        assert found == name


# ── Reading the database ────────────────────────────────────────────────────

@pytest.fixture
def db(tmp_path):
    bridge = DatabaseBridge(str(tmp_path / "test.db"), Fernet.generate_key())
    yield bridge
    bridge.close()


def ids(db, jids, start=0, end=None, hidden=lambda jid, message: False):
    return [m["key"]["id"] for m in export.stored_messages(
        db.get_export_page, db.decrypt_message_json, hidden, jids, start, end)]


def test_the_whole_chat_in_order_whatever_the_page(db, monkeypatch):
    # Many in the same second: the place in the chat has to include the id.
    stamps = [T0 + n // 7 for n in range(40)]
    db.insert_messages_batch(PHONE, [text(f"m{n:03}", stamp) for n, stamp in enumerate(stamps)])
    db.insert_messages_batch(GROUP, [text("other", T0, jid=GROUP)])
    for size in (1, 3, 7, 40, 500):
        monkeypatch.setattr(export, "PAGE_SIZE", size)
        assert ids(db, [PHONE]) == [f"m{n:03}" for n in range(40)]


def test_both_addresses_are_one_chat_and_a_copy_counts_once(db):
    db.insert_messages_batch(PHONE, [text("a", T0), text("c", T0 + 2), text("both", T0 + 3)])
    db.insert_messages_batch(LID, [text("b", T0 + 1, jid=LID), text("both", T0 + 3, jid=LID)])
    assert ids(db, [PHONE, LID]) == ["a", "b", "c", "both"]


def test_the_period_and_what_is_being_deleted(db):
    db.insert_messages_batch(PHONE, [text(name, T0 + n) for n, name in enumerate("abcd")])
    assert ids(db, [PHONE], T0 + 1, T0 + 3) == ["b", "c"]
    assert ids(db, [PHONE], hidden=lambda jid, m: jid == PHONE and m["key"]["id"] == "b") == ["a", "c", "d"]


# ── Writing ─────────────────────────────────────────────────────────────────

def line_of(message):
    body = message["message"]["conversation"]
    return export.export_line(message, "Me" if message["key"]["fromMe"] else "Ana", body) if body else ""


def write(path, messages, **more):
    return export.write_export(str(path), "Header", messages, line_of, **more)


def test_the_importer_reads_the_file_back(tmp_path):
    path = tmp_path / "chat.txt"
    result = write(path, [text("a", T0, "olá\nsegunda linha"), text("b", T0 + 60, "ok", mine=True)])
    assert result == (2, 0)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    rows = list(open_txt_export_source(str(path), PHONE, "Ana", "Me")[3])
    assert [(r.timestamp, r.from_me, r.text) for r in rows] == [
        (T0, False, "olá\nsegunda linha"), (T0 + 60, True, "ok")]


def test_disappearing_messages_are_counted_not_written(tmp_path):
    result = write(tmp_path / "chat.txt", [text("a", T0, "keep"), text("b", T0 + 5, "gone")], temporary_from=T0 + 5)
    assert result == (1, 1) and "gone" not in (tmp_path / "chat.txt").read_text("utf-8")


def test_an_empty_chat_makes_no_file(tmp_path):
    assert write(tmp_path / "chat.txt", [text("a", T0, "")]) == (0, 0)
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("stop_at", [0, 1, 2])
def test_stopping_leaves_the_file_that_was_there(tmp_path, stop_at):
    path, asked = tmp_path / "chat.txt", []
    path.write_text("before")

    def stopped():
        asked.append(1)
        return len(asked) > stop_at
    with pytest.raises(export.ExportStopped):
        write(path, [text("a", T0), text("b", T0)], stopped=stopped)
    assert os.listdir(tmp_path) == ["chat.txt"] and path.read_text() == "before"


def test_a_failure_leaves_nothing_behind(tmp_path):
    def broken():
        yield text("a", T0)
        raise RuntimeError
    with pytest.raises(RuntimeError):
        write(tmp_path / "chat.txt", broken())
    assert os.listdir(tmp_path) == []


def test_progress_is_told_in_steps(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "PROGRESS_STEP", 2)
    told = []
    write(tmp_path / "chat.txt", [text(str(n), T0) for n in range(5)], progress=told.append)
    assert told == [2, 4]


# ── The panel ───────────────────────────────────────────────────────────────

class Panel(ChatExportMixin):
    def __init__(self, db=None, hidden=False):
        self.names = 0
        self.main_window = NS(
            i18n=NS(t=lambda key: {"chat_export_header": "{name} {app_name}",
                                   "unsupported_message": "{app_name}?"}.get(key, key)),
            app_name="WinZapp", db=db, hidden=hidden)
        self.main_window.is_chat_hidden_by_vault = lambda jid: self.main_window.hidden

    def _history_storage_jids(self, jid):
        return [LID, PHONE]

    def _summary_sender(self, message, chat):
        self.names += 1
        return "Me" if message["key"]["fromMe"] else ""

    def _is_system_event(self, message):
        return message["messageType"] in ("groupNotification", "callLogMessage")

    def _message_text_with_names(self, message):
        return message["message"].get("conversation", "")

    def _get_message_content(self, message):
        if message["messageType"] == "broken":
            raise ValueError
        return message["messageType"]


def run(panel, path, details, monkeypatch, chat=None, days=None, stopped=lambda: False):
    monkeypatch.setattr(panel_module, "fetch_contact_details", lambda mw, jid: details)
    return panel._export_chat(chat or {"remoteJid": PHONE}, "Ana", str(path), days, stopped, lambda n: None)


def test_the_panel_writes_the_chat_of_every_address(db, tmp_path, monkeypatch):
    db.insert_messages_batch(PHONE, [
        text("a", T0, "one"), text("b", T0 + 60, "two", mine=True),
        {**text("c", T0 + 120), "messageType": "imageMessage", "message": {"imageMessage": {}}},
        {**text("d", T0 + 180), "messageType": "groupNotification", "message": {}},
        {**text("e", T0 + 240), "messageType": "broken", "message": {}}])
    db.insert_messages_batch(LID, [text("f", T0 + 300, "six", jid=LID)])
    panel, path = Panel(db), tmp_path / "out.txt"
    assert run(panel, path, {"advancedPrivacy": False}, monkeypatch) == (6, 0)
    assert path.read_text("utf-8-sig").splitlines() == [
        "Ana WinZapp",
        "05/03/2026, 14:30 - unknown_contact: one",
        "05/03/2026, 14:31 - Me: two",
        "05/03/2026, 14:32 - unknown_contact: imageMessage",
        "05/03/2026, 14:33 - groupNotification",
        "05/03/2026, 14:34 - unknown_contact: WinZapp?",
        "05/03/2026, 14:35 - unknown_contact: six"]
    assert panel.names == 2         # each person's name is looked up once


@pytest.mark.parametrize("details,problem", [
    ({"advancedPrivacy": True}, "chat_export_private"), ({}, "chat_export_unchecked")])
def test_a_refused_chat_never_reaches_the_database(tmp_path, monkeypatch, details, problem):
    assert run(Panel(db=None), tmp_path / "out.txt", details, monkeypatch) == problem
    assert os.listdir(tmp_path) == []


def test_a_chat_locked_meanwhile_is_not_exported(db, tmp_path, monkeypatch):
    db.insert_messages_batch(PHONE, [text("a", T0)])
    with pytest.raises(export.ExportStopped):
        run(Panel(db, hidden=True), tmp_path / "out.txt", {"advancedPrivacy": False}, monkeypatch)
    assert not [name for name in os.listdir(tmp_path) if name.startswith("out")]


@pytest.mark.parametrize("jid,offered", [(PHONE, True), (GROUP, True), ("1@newsletter", False)])
def test_the_menu_offers_it(jid, offered):
    panel, labels = Panel(db=object()), []
    panel.Bind = lambda *args: None
    panel._append_chat_export_item(NS(Append=lambda _id, label: labels.append(label)), {"remoteJid": jid})
    assert labels == (["chat_export_menu"] if offered else [])


# ── The window ──────────────────────────────────────────────────────────────

class Control:
    def __init__(self, value=""):
        self.value, self.enabled, self.focuses, self.label = value, True, 0, ""

    def GetValue(self):
        return self.value

    def Enable(self, enabled=True):
        self.enabled = enabled

    def SetFocus(self):
        self.focuses += 1

    def SetLabel(self, label):
        self.label = label


class Window:
    """ChatExportDialog without a window; the worker runs inline."""
    def __init__(self, export_, *, period=False, path="C:/x.txt", days=("01/03/2026", "05/03/2026")):
        self._i18n = NS(t=lambda key: key)
        self.said, self.asked = [], 0
        self._mw = NS(speak_output=NS(output=self.said.append))
        self._export, self._title, self._date_format = export_, "Ana", "%d/%m/%Y"
        self._busy, self._closed, self._path = False, threading.Event(), path
        self._all, self._period = Control(not period), Control(period)
        self._first, self._last = Control(days[0]), Control(days[1])
        self._start, self._leave, self._status = Control(), Control(), Control()

    def _ask_path(self):
        self.asked += 1
        return self._path

    def _run_async(self, work, done):
        assert self._busy and not self._start.enabled and self._leave.focuses == 1
        done(work())


for _name in ("_on_start", "_run_export", "_set_enabled", "_controls", "_on_choice", "_on_progress",
              "_on_done", "_outcome", "_announce"):
    setattr(Window, _name, getattr(ChatExportDialog, _name))


@pytest.fixture(autouse=True)
def _inline(monkeypatch):
    monkeypatch.setattr(window_module.wx, "CallAfter", lambda function, *args: function(*args))


def test_the_whole_chat_is_exported_and_told():
    calls = []

    def work(title, path, days, stopped, progress):
        calls.append((title, path, days))
        progress(5000)
        return export.ExportResult(3, 2)
    window = Window(work)
    window._on_start()
    assert calls == [("Ana", "C:/x.txt", None)]
    assert window.said == ["chat_export_running", "chat_export_progress",
                           "chat_export_done chat_export_temporary"]
    assert window._leave.label == "close" and window._start.enabled and not window._busy
    assert not window._first.enabled        # the period was not chosen


def test_a_period_is_checked_before_the_file_is_asked(monkeypatch):
    shown = []
    monkeypatch.setattr(window_module.wx, "MessageBox", lambda text, *args: shown.append(text))
    window = Window(None, period=True, days=("05/03/2026", "01/03/2026"))
    window._on_start()
    assert shown == ["chat_export_date_invalid"] and not window.asked and window._first.focuses == 1
    seen = []
    good = Window(lambda title, path, days, *rest: seen.append(days) or "chat_export_private", period=True)
    good._on_start()
    assert seen == [export.period("01/03/2026", "05/03/2026", "%d/%m/%Y")]
    assert good.said[-1] == "chat_export_private" and good._first.enabled


@pytest.mark.parametrize("path,busy", [("", False), ("C:/x.txt", True)])
def test_nothing_starts_without_a_file_or_twice(path, busy):
    window = Window(None, path=path)
    window._busy = busy
    window._on_start()
    assert not window.said


@pytest.mark.parametrize("error,said", [(OSError, "chat_export_failed"), (export.ExportStopped, "chat_export_failed")])
def test_a_failure_is_told(error, said):
    def work(*args):
        raise error
    window = Window(work)
    window._on_start()
    assert window.said[-1] == said


def test_progress_after_closing_is_silent():
    window = Window(None)
    window._closed.set()
    window._on_progress(5000, window._closed)
    assert not window.said


# ── The words ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("code", registered_locale_codes())
def test_every_control_has_its_own_letter(code):
    strings = load_strings(code)
    keys = ["chat_export_all", "chat_export_period", "chat_export_from", "chat_export_to", "chat_export_button"]
    for leaving in ("cancel", "close"):         # one button with two labels
        letters = [mnemonic(strings[key]) for key in [*keys, leaving]]
        assert None not in letters and len(set(letters)) == len(letters), (code, letters)


@pytest.mark.parametrize("code", registered_locale_codes())
def test_the_header_is_never_taken_for_a_message(code, tmp_path):
    strings = load_strings(code)
    header = strings["chat_export_header"].format(name="Ana", app_name="WinZapp")
    path = tmp_path / "chat.txt"
    export.write_export(str(path), header, [text("a", T0)], line_of)
    assert len(list(open_txt_export_source(str(path), PHONE)[3])) == 1


# ── With the panel's own rows ───────────────────────────────────────────────

def test_the_lines_say_what_the_rows_say(monkeypatch):
    """The real ConversationsPanel methods, on a group's most common records."""
    from ui.conversations import ConversationsPanel
    strings = load_strings("en-US")

    class RealPanel(ConversationsPanel):
        def __init__(self):
            self.main_window = NS(
                i18n=NS(t=strings.__getitem__), app_name="WinZapp", _lid_to_phone={}, _phone_to_lid={},
                settings={"accessibility": {}, "user_interface": {}}, self_reference_label=lambda: "You")
            self.contact_names, self._download_progress, self.conversation = {}, {}, None

        def _saved_contact_name(self, jid):
            return {"5511999990001@s.whatsapp.net": "Bia"}.get(jid, "")

    def record(kind, body, who="5511999990001@s.whatsapp.net", mine=False, **more):
        return {"key": {"id": kind, "remoteJid": GROUP, "fromMe": mine, "participant": who},
                "messageTimestamp": T0, "messageType": kind, "message": body, **more}

    line = RealPanel()._chat_export_lines({"remoteJid": GROUP})
    said = lambda message: line(message).removeprefix("05/03/2026, 14:30 - ")
    assert said(record("conversation", {"conversation": " hi\nthere "})) == "Bia: hi\nthere"
    assert said(record("conversation", {"conversation": "ok"}, mine=True)) == "You: ok"
    # Nobody saved the number, but the message came with a name.
    assert said(record("conversation", {"conversation": "yo"}, "5511999990002@s.whatsapp.net",
                       pushName="Caio")) == "Caio: yo"
    image = said(record("imageMessage", {"imageMessage": {"caption": "the beach"}}))
    assert image.startswith("Bia: ") and "the beach" in image
    assert said(record("audioMessage", {"audioMessage": {"seconds": 5, "ptt": True}})).startswith("Bia: ")
    assert said(record("documentMessage", {"documentMessage": {"fileName": "a.pdf"}})).startswith("Bia: ")
