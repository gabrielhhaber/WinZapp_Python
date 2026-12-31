"""WhatsApp scheduled messages (client/core/scheduled_messages.py and the
panel's scheduled_messages.py).

The WhatsApp Web limits are the ones read over CDP on 2026-12-06: between 600 s
and 14 days ahead, 30 pending per chat."""
import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core import scheduled_messages as sm
from tests.regional_format import pin_regional_format

CONNECTION = ("http://h", 1, "tok")
NOW = 1_800_000_000


class _I18n:
    texts = {"schedule_row": "{date} {time}: {text}", "schedule_row_failed": "Falhou"}

    def t(self, key):
        return self.texts.get(key, key)


@pytest.fixture(autouse=True)
def _regional_format(monkeypatch):
    pin_regional_format(monkeypatch, date="%d/%m/%Y", time="%H:%M")


def test_the_default_time_is_the_next_full_hour_at_least_ten_minutes_away():
    hour = NOW - NOW % 3600
    assert sm.default_when(hour + 60) == hour + 3600          # 59 min away is fine
    assert sm.default_when(hour + 3600 - 300) == hour + 7200  # 5 min away: the hour after
    assert sm.default_when(hour) == hour + 3600
    for now in (hour, hour + 1, hour + 3000, hour + 3599):
        assert sm.MIN_SECONDS <= sm.default_when(now) - now <= sm.MAX_SECONDS


@pytest.mark.parametrize("text, when, key", [
    ("", NOW + 3600, "schedule_text_required"),
    ("   ", NOW + 3600, "schedule_text_required"),
    ("oi", None, "schedule_date_invalid"),
    ("oi", NOW + 599, "schedule_error_window"),
    ("oi", NOW + sm.MAX_SECONDS + 1, "schedule_error_window"),
    ("oi", NOW + 600, ""),
    ("oi", NOW + sm.MAX_SECONDS, ""),
])
def test_validate_follows_whatsapp_web_window(text, when, key):
    assert sm.validate(text, when, NOW) == key


def test_engine_codes_become_messages_the_user_can_read():
    assert sm.error_key("schedule_limit", "schedule_failed") == "schedule_error_limit"
    assert sm.error_key("schedule_out_of_window", "schedule_failed") == "schedule_error_window"
    assert sm.error_key("schedule_unavailable", "x") == "schedule_error_unavailable"
    assert sm.error_key("http_500", "schedule_failed") == "schedule_failed"
    assert sm.error_key("", "schedule_failed") == "schedule_failed"


def test_the_list_is_normalized_and_soonest_first():
    got = sm.normalize([
        {"id": "b", "text": "depois", "scheduledTime": "200", "status": "pending"},
        {"id": "a", "text": "antes", "scheduledTime": 100, "status": "failed"},
        {"id": "", "text": "no id"}, "junk", None,
    ])
    assert got == [
        {"id": "a", "text": "antes", "kind": "text", "scheduledTime": 100, "status": "failed"},
        {"id": "b", "text": "depois", "kind": "text", "scheduledTime": 200, "status": "pending"},
    ]
    assert sm.normalize(None) == []


def test_a_row_says_when_what_and_whether_it_failed():
    when = int(datetime.datetime(2030, 5, 1, 14, 30).timestamp())
    item = {"id": "a", "text": "oi", "scheduledTime": when, "status": "pending"}
    assert sm.row_text(item, _I18n()) == "01/05/2030 14:30: oi"
    assert sm.row_text({**item, "status": "failed"}, _I18n()) \
        == "01/05/2030 14:30: oi. Falhou"


def test_a_row_reads_the_time_in_the_clock_it_was_picked_in():
    when = int(datetime.datetime(2030, 5, 1, 14, 30).timestamp())
    item = {"id": "a", "text": "oi", "scheduledTime": when, "status": "pending"}
    assert sm.row_text(item, _I18n(), {}) == "01/05/2030 14:30: oi"
    chosen = {"user_interface": {"schedule_clock": "12"}}
    assert sm.row_text(item, _I18n(), chosen) == "01/05/2030 02:30 PM: oi"
    in_milliseconds = {**item, "scheduledTime": when * 1000}
    assert sm.row_text(in_milliseconds, _I18n(), chosen) == "01/05/2030 02:30 PM: oi"


def test_a_typed_date_and_a_picked_time_are_the_moment_shown():
    (when,) = sm.when_options("01/05/2030", "%d/%m/%Y", (14, 30))
    assert sm.date_text(when, "%d/%m/%Y") == "01/05/2030"
    assert datetime.datetime.fromtimestamp(when).strftime("%H:%M") == "14:30"
    assert sm.when_options("32/05/2030", "%d/%m/%Y", (14, 30)) == []
    assert sm.when_options("01/05/2030", "%d/%m/%Y", None) == []
    assert not sm.when_skipped("32/05/2030", "%d/%m/%Y", (14, 30))       # a bad date is not a skipped time
    assert not sm.when_skipped("01/05/2030", "%d/%m/%Y", None)


def _answer(status, body):
    return lambda *a, **k: SimpleNamespace(status_code=status, json=lambda: body)


def test_scheduling_posts_the_chat_text_and_time(monkeypatch):
    seen = {}

    def post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, json=json)
        return SimpleNamespace(status_code=200, json=lambda: {"status": "success", "response": {"id": "true_1@lid_A_out"}})
    monkeypatch.setattr(sm, "api_post", post)
    assert sm.schedule(CONNECTION, "1@g.us", "oi", NOW + 3600) == "true_1@lid_A_out"
    assert seen["url"].endswith("/api/tok/schedule-message")
    assert seen["json"] == {"phone": "1@g.us", "message": "oi", "scheduledTime": NOW + 3600}


def test_listing_and_unscheduling(monkeypatch):
    monkeypatch.setattr(sm, "api_post", _answer(200, {"status": "success", "response": [
        {"id": "a", "text": "oi", "scheduledTime": 5, "status": "pending"}]}))
    assert sm.list_pending(CONNECTION, "1@g.us")[0]["id"] == "a"
    seen = {}
    monkeypatch.setattr(sm, "api_post", lambda url, json=None, **k: seen.update(url=url, json=json)
                        or SimpleNamespace(status_code=200, json=lambda: {"status": "success"}))
    sm.unschedule(CONNECTION, "1@g.us", "a")
    assert seen["url"].endswith("/unschedule-message")
    assert seen["json"] == {"phone": "1@g.us", "messageId": "a"}


def test_a_refused_request_raises_its_code_and_a_missing_route_says_unavailable(monkeypatch):
    monkeypatch.setattr(sm, "api_post", _answer(400, {"status": "error", "code": "schedule_limit"}))
    with pytest.raises(ValueError, match="schedule_limit"):
        sm.schedule(CONNECTION, "1@g.us", "oi", NOW)
    monkeypatch.setattr(sm, "api_post", _answer(404, {}))      # the Neonize bridge
    with pytest.raises(ValueError, match="schedule_unavailable"):
        sm.list_pending(CONNECTION, "1@g.us")


# ------------------------------------------------------- photos and videos
@pytest.mark.parametrize("path, kind", [
    ("a.JPG", "image"), ("b.png", "image"), ("c.webp", "image"),
    ("d.mp4", "video"), ("e.MOV", "video"),
    ("f.gif", ""), ("g.ogg", ""), ("h.pdf", ""), ("noext", ""), ("", "")])
def test_only_what_whatsapp_web_schedules_is_offered(path, kind):
    assert sm.media_kind(path) == kind


def test_a_file_must_be_a_photo_or_video_of_a_reasonable_size():
    assert sm.attachment_problem("a.mp4", 10) == ""
    assert sm.attachment_problem("a.mp4", sm.MAX_MEDIA_BYTES) == ""
    assert sm.attachment_problem("a.mp4", sm.MAX_MEDIA_BYTES + 1) == "schedule_media_too_large"
    assert sm.attachment_problem("a.ogg", 10) == "schedule_media_unsupported"
    assert sm.attachment_problem("missing-file.mp4") == "schedule_media_unsupported"


def test_a_media_needs_no_caption_but_a_text_does(tmp_path):
    video = tmp_path / "a.mp4"
    video.write_bytes(b"x")
    assert sm.validate("", NOW + 3600, NOW) == "schedule_text_required"
    assert sm.validate("", NOW + 3600, NOW, str(video)) == ""
    assert sm.validate("", NOW + 3600, NOW, "a.ogg") == "schedule_media_unsupported"
    assert sm.validate("", NOW + 599, NOW, str(video)) == "schedule_error_window"
    assert sm.error_key("schedule_media_too_large", "x") == "schedule_media_too_large"


def test_a_media_row_says_what_it_is_then_its_caption():
    class I18n(_I18n):
        texts = {**_I18n.texts, "schedule_kind_image": "Foto", "schedule_kind_video": "Vídeo"}
    when = int(datetime.datetime(2030, 5, 1, 14, 30).timestamp())
    base = {"id": "a", "scheduledTime": when, "status": "pending"}
    got = sm.normalize([{**base, "kind": "image", "text": "praia"}, {**base, "id": "b", "kind": "weird"}])
    assert [i["kind"] for i in got] == ["image", "text"]
    assert sm.row_text(got[0], I18n()) == "01/05/2030 14:30: Foto. praia"
    assert sm.item_text({"kind": "video", "text": ""}, I18n()) == "Vídeo"
    assert sm.item_text({"kind": "text", "text": "oi"}, I18n()) == "oi"


def test_scheduling_a_file_sends_it_as_base64_with_its_caption(monkeypatch, tmp_path):
    photo = tmp_path / "praia.png"
    photo.write_bytes(b"\x89PNGdata")
    seen = {}

    def post(url, json=None, headers=None, timeout=None):
        seen.update(json=json, timeout=timeout)
        return SimpleNamespace(status_code=200, json=lambda: {"status": "success", "response": {"id": "i"}})
    monkeypatch.setattr(sm, "api_post", post)
    assert sm.schedule(CONNECTION, "1@g.us", "legenda", NOW + 3600, str(photo)) == "i"
    body = seen["json"]
    assert body["message"] == "legenda" and body["type"] == "image"
    assert body["filename"] == "praia.png" and body["mimetype"] == "image/png"
    assert __import__("base64").b64decode(body["base64"]) == b"\x89PNGdata"
    assert seen["timeout"] > 45          # an upload is slower than a text


def test_several_chats_get_the_same_file():
    calls = []
    done, failed = sm.schedule_many(
        CONNECTION, [("a@g.us", "A"), ("b@g.us", "B")], "", NOW + 3600,
        lambda *args: calls.append(args), attachment="x.mp4")
    assert (done, failed) == (2, []) and [c[1] for c in calls] == ["a@g.us", "b@g.us"]
    assert all(c[-1] == "x.mp4" for c in calls)
    calls.clear()
    sm.schedule_many(CONNECTION, [("a@g.us", "A")], "oi", NOW + 3600, lambda *args: calls.append(args))
    assert len(calls[0]) == 4         # a text keeps the old call


# ------------------------------------------------------------ the panel
def _panel(monkeypatch, jid="1@g.us"):
    from ui.conversation_panel import scheduled_messages as panel_module
    monkeypatch.setattr(panel_module.threading, "Thread",
                        lambda target=None, name=None, daemon=None: SimpleNamespace(start=target))
    monkeypatch.setattr(panel_module.wx, "CallAfter", lambda fn, *a: fn(*a))
    spoken = []
    window = SimpleNamespace(i18n=SimpleNamespace(t=lambda k: k), wpp_server="h", wpp_port=1, token="t",
                             output=lambda text, interrupt=False: spoken.append(text))
    field = SimpleNamespace(value="oi", GetValue=lambda: field.value,
                            SetValue=lambda v: setattr(field, "value", v))
    panel = SimpleNamespace(conversation={"remoteJid": jid}, main_window=window, message_field=field)
    panel._scheduled_list_pending = None
    panel._scheduled_list_token = 0
    for name in ("_scheduling_jid", "_clear_scheduled_draft", "_run_schedule_action",
                 "_on_attach_scheduled_list", "_show_scheduled_list", "_schedule_to_many"):
        setattr(panel, name, getattr(panel_module.ScheduledMessagesMixin, name).__get__(panel))
    return panel_module, panel, spoken


def test_a_channel_cannot_schedule(monkeypatch):
    _, panel, spoken = _panel(monkeypatch, "1234@newsletter")
    assert panel._scheduling_jid() == ""
    assert spoken == ["schedule_error_unavailable"]


def test_scheduling_says_how_it_went_and_empties_the_draft_only_if_untouched(monkeypatch):
    module, panel, spoken = _panel(monkeypatch)
    monkeypatch.setattr(module, "connection_identity", lambda mw: CONNECTION)
    panel._run_schedule_action(lambda c: None, "schedule_done", "schedule_failed",
                               on_done=lambda: panel._clear_scheduled_draft("oi", "oi"))
    assert spoken == ["schedule_done"]
    assert panel.message_field.value == ""
    panel.message_field.value = "outra coisa"                  # typed on meanwhile
    panel._clear_scheduled_draft("oi", "oi")
    assert panel.message_field.value == "outra coisa"

    def refused(connection):
        raise ValueError("schedule_limit")
    panel._run_schedule_action(refused, "schedule_done", "schedule_failed")
    assert spoken[-1] == "schedule_error_limit"


def test_an_empty_list_is_said_not_opened(monkeypatch):
    module, panel, spoken = _panel(monkeypatch)
    monkeypatch.setattr(module, "connection_identity", lambda mw: CONNECTION)
    monkeypatch.setattr(module.sm, "list_pending", lambda c, jid: [])
    panel._on_attach_scheduled_list()
    assert spoken == ["schedule_list_empty"]
    monkeypatch.setattr(module.sm, "list_pending", lambda c, jid: (_ for _ in ()).throw(ValueError("schedule_unavailable")))
    panel._on_attach_scheduled_list()
    assert spoken[-1] == "schedule_error_unavailable"


def test_the_panel_wiring():
    import inspect
    from ui.conversations import ConversationsPanel
    from ui.conversation_panel import attachments
    assert hasattr(ConversationsPanel, "_on_attach_schedule")
    assert hasattr(ConversationsPanel, "_on_attach_scheduled_list")
    source = inspect.getsource(attachments)
    assert "_on_attach_schedule" in source and "_on_attach_scheduled_list" in source


def test_editing_unschedules_then_schedules_the_new_text(monkeypatch):
    module, panel, spoken = _panel(monkeypatch)
    monkeypatch.setattr(module, "connection_identity", lambda mw: CONNECTION)
    calls = []
    monkeypatch.setattr(module.sm, "unschedule", lambda c, jid, mid: calls.append(("unschedule", jid, mid)))
    monkeypatch.setattr(module.sm, "schedule", lambda c, jid, text, when: calls.append(("schedule", jid, text, when)))

    class Dialog:
        text, when = "novo", NOW + 7200

        def __init__(self, mw, text="", when=None):
            calls.append(("opened with", text, when))

        def ShowModal(self):
            return module.wx.ID_OK

        def Destroy(self):
            pass
    import ui.dialogs.schedule_dialog as dialogs
    monkeypatch.setattr(dialogs, "ScheduleMessageDialog", Dialog)
    panel._edit_scheduled = module.ScheduledMessagesMixin._edit_scheduled.__get__(panel)
    panel._edit_scheduled("1@g.us", "true_x_A", {"text": "velho", "scheduledTime": NOW})
    assert calls == [("opened with", "velho", NOW), ("unschedule", "1@g.us", "true_x_A"),
                     ("schedule", "1@g.us", "novo", NOW + 7200)]
    assert spoken == ["schedule_edited"]


def test_an_edit_that_fails_says_so(monkeypatch):
    module, panel, spoken = _panel(monkeypatch)
    monkeypatch.setattr(module, "connection_identity", lambda mw: CONNECTION)

    def refused(connection):
        raise ValueError("schedule_not_found")
    panel._run_schedule_action(refused, "schedule_edited", "schedule_edit_failed")
    assert spoken == ["schedule_edit_failed"]


def test_an_edit_whose_new_schedule_fails_puts_the_old_message_back(monkeypatch):
    module, panel, spoken = _panel(monkeypatch)
    monkeypatch.setattr(module, "connection_identity", lambda mw: CONNECTION)
    monkeypatch.setattr(module.time, "time", lambda: NOW)
    calls = []
    monkeypatch.setattr(module.sm, "unschedule", lambda c, jid, mid: calls.append("unschedule"))

    def schedule(c, jid, text, when):
        calls.append(("schedule", text))
        if text == "novo":
            raise ValueError("schedule_limit")
    monkeypatch.setattr(module.sm, "schedule", schedule)

    class Dialog:
        text, when = "novo", NOW + 7200

        def __init__(self, mw, text="", when=None):
            pass

        def ShowModal(self):
            return module.wx.ID_OK

        def Destroy(self):
            pass
    import ui.dialogs.schedule_dialog as dialogs
    monkeypatch.setattr(dialogs, "ScheduleMessageDialog", Dialog)
    panel._edit_scheduled = module.ScheduledMessagesMixin._edit_scheduled.__get__(panel)
    panel._edit_scheduled("1@g.us", "true_x_A", {"text": "velho", "scheduledTime": NOW + 3600})
    assert calls == ["unschedule", ("schedule", "novo"), ("schedule", "velho")]
    assert spoken == ["schedule_error_limit"]


# ------------------------------------------------------------- several chats
def test_several_chats_share_the_forward_limit():
    from ui.conversation_panel.forward_limit import FORWARD_MAX_TARGETS
    assert sm.MAX_TARGETS == FORWARD_MAX_TARGETS == 5


def test_a_sixth_chat_cannot_be_added_but_one_can_always_be_removed():
    five = {f"{n}@s.whatsapp.net" for n in range(5)}
    assert sm.can_add_target(set(list(five)[:4]), "new@s.whatsapp.net")
    assert not sm.can_add_target(five, "new@s.whatsapp.net")
    assert sm.can_add_target(five, next(iter(five)))


def test_targets_within_limit_counts_distinct_chats():
    assert sm.targets_within_limit([("a@g.us", "A")])
    assert sm.targets_within_limit([("a@g.us", "A")] * 9)
    assert not sm.targets_within_limit([])
    assert not sm.targets_within_limit([(f"{n}@g.us", "x") for n in range(6)])


def test_schedule_many_keeps_going_when_one_chat_fails():
    calls = []

    def fake(connection, jid, text, when):
        calls.append((jid, text, when))
        if jid == "b@g.us":
            raise ValueError("schedule_limit")

    done, failed = sm.schedule_many(CONNECTION, [("a@g.us", "A"), ("b@g.us", "B"), ("c@g.us", "C")],
                                    "oi", NOW + 3600, fake)
    assert done == 2
    assert failed == [("B", "schedule_limit")]
    assert [c[0] for c in calls] == ["a@g.us", "b@g.us", "c@g.us"]


def test_schedule_many_refuses_more_than_five_chats_and_sends_nothing():
    calls = []
    targets = [(f"{n}@g.us", "x") for n in range(6)]
    with pytest.raises(ValueError, match="schedule_too_many_chats"):
        sm.schedule_many(CONNECTION, targets, "oi", NOW + 3600, lambda *a: calls.append(a))
    assert calls == []


def test_several_chats_say_how_many_were_scheduled_and_where_it_failed(monkeypatch):
    module, panel, spoken = _panel(monkeypatch)
    monkeypatch.setattr(module, "connection_identity", lambda mw: CONNECTION)
    targets = [("a@g.us", "Ana"), ("b@g.us", "Bia")]
    monkeypatch.setattr(module.sm, "schedule_many", lambda c, t, text, when, attachment=None: (2, []))
    panel._schedule_to_many(targets, "oi", NOW + 3600, "oi")
    assert spoken == ["schedule_done_many"]
    assert panel.message_field.value == ""                       # the draft was scheduled

    panel.message_field.value = "oi"
    monkeypatch.setattr(module.sm, "schedule_many", lambda c, t, text, when, attachment=None: (1, [("Bia", "schedule_limit")]))
    panel._schedule_to_many(targets, "oi", NOW + 3600, "oi")
    assert spoken[-1] == "schedule_partly_done"

    panel.message_field.value = "oi"
    monkeypatch.setattr(module.sm, "schedule_many", lambda c, t, text, when, attachment=None: (0, [("Ana", "schedule_limit"), ("Bia", "x")]))
    panel._schedule_to_many(targets, "oi", NOW + 3600, "oi")
    assert spoken[-1] == "schedule_error_limit"
    assert panel.message_field.value == "oi"                    # nothing scheduled: the draft stays


# ------------------------------------------------------------ the shortcuts
def test_schedule_shortcuts_are_the_message_fields_own_and_ship_without_conflicts():
    from core.keyboard_shortcuts import conflicts, default_binding
    from core.shortcut_catalog import SHORTCUTS
    rows = {s.id: s for s in SHORTCUTS}
    schedule, listing = rows["composer.schedule"], rows["composer.scheduled_list"]
    assert (schedule.scope, schedule.mod, schedule.key) == ("composer", 6, ord("S"))
    assert (listing.scope, listing.mod, listing.key) == ("composer", 7, ord("S"))
    for row in (schedule, listing):
        # Shipped on top of "save as" / "save selected" on purpose (child wins):
        # the settings page must not report that as a conflict.
        assert conflicts(row, default_binding(row, str), {}, SHORTCUTS, str) == []


@pytest.mark.parametrize("overrides,schedule_key,list_key", [
    ({}, "Ctrl+Shift+S", "Ctrl+Alt+Shift+S"),
    ({"composer.schedule": [6, ord("G")], "composer.scheduled_list": None}, "Ctrl+Shift+G", ""),
])
def test_the_attachment_menu_shows_the_schedule_shortcuts(monkeypatch, overrides,
                                                          schedule_key, list_key):
    from core.keyboard_shortcuts import SECTION
    from ui.conversation_panel import attachments
    labels = []

    class Menu:
        def Append(self, _id, label):
            labels.append(label)
            return MagicMock()

        def Destroy(self):
            pass

    monkeypatch.setattr(attachments.wx, "Menu", Menu)
    window = SimpleNamespace(i18n=SimpleNamespace(t=lambda k: k), settings={SECTION: overrides})
    panel = MagicMock()
    panel.main_window = window
    attachments.AttachmentsMixin.on_add_attachment(panel)
    [schedule] = [l for l in labels if l.split("\t")[0] == "attachment_schedule"]
    [listing] = [l for l in labels if l.split("\t")[0] == "attachment_scheduled_list"]
    assert schedule.partition("\t")[2] == schedule_key
    assert listing.partition("\t")[2] == list_key


def test_a_newer_list_request_in_another_chat_supersedes_the_pending_one(monkeypatch):
    module, panel, spoken = _panel(monkeypatch)
    monkeypatch.setattr(module, "connection_identity", lambda mw: CONNECTION)
    started = []
    monkeypatch.setattr(module.threading, "Thread",
                        lambda target=None, name=None, daemon=None:
                        SimpleNamespace(start=lambda: started.append(target)))
    monkeypatch.setattr(module.sm, "list_pending", lambda c, jid: [])
    panel._on_attach_scheduled_list()                  # chat A, still loading
    panel.conversation = {"remoteJid": "2@g.us"}
    panel._on_attach_scheduled_list()                  # chat B
    panel.conversation = {"remoteJid": "1@g.us"}
    panel._on_attach_scheduled_list()                  # back in A: asks again
    assert len(started) == 3
    started[0]()                                       # A's first answer: superseded
    started[1]()
    assert spoken == []
    started[2]()
    assert spoken == ["schedule_list_empty"]


def test_a_repeated_list_key_press_asks_once(monkeypatch):
    module, panel, _spoken = _panel(monkeypatch)
    monkeypatch.setattr(module, "connection_identity", lambda mw: CONNECTION)
    started = []
    monkeypatch.setattr(module.threading, "Thread",
                        lambda target=None, name=None, daemon=None:
                        SimpleNamespace(start=lambda: started.append(target)))
    panel._on_attach_scheduled_list()
    panel._on_attach_scheduled_list()
    assert len(started) == 1
    monkeypatch.setattr(module.sm, "list_pending", lambda c, jid: [])
    started.pop()()            # it lands, and the next press asks again
    panel._on_attach_scheduled_list()
    assert len(started) == 1


def test_a_list_that_lands_after_the_chat_changed_is_dropped(monkeypatch):
    _module, panel, spoken = _panel(monkeypatch)
    panel.conversation = {"remoteJid": "2@g.us"}
    panel._show_scheduled_list("1@g.us", [])
    assert spoken == []
