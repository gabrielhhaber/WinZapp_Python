"""The rules that decide whether a message notifies, and what log.log says."""

import logging
import re

import pytest

from core import notification_decision as nd


class TestCorrelationId:
    def test_the_same_message_gets_the_same_id_from_either_stage(self):
        assert nd.correlation_id({"id": "ABC123"}) == nd.correlation_id({"id": "ABC123", "fromMe": False})

    def test_different_messages_get_different_ids(self):
        assert nd.correlation_id({"id": "A"}) != nd.correlation_id({"id": "B"})

    def test_it_is_short_and_is_not_the_message_id(self):
        tid = nd.correlation_id({"id": "3EB0C767D0F3A1B2C4D5"})
        assert len(tid) == 6 and "3EB0" not in tid

    @pytest.mark.parametrize("key", [None, {}, {"id": ""}, 5])
    def test_no_message_id_means_no_id(self, key):
        assert nd.correlation_id(key) == "-"


class TestLogDecision:
    def test_one_searchable_line(self, caplog):
        with caplog.at_level(logging.INFO):
            nd.log_decision(nd.SUPPRESSED, "ab12cd", nd.MUTED, source="live")
        assert "[notif] NOTIFICATION_SUPPRESSED id=ab12cd reason=MUTED_CHAT source=live" in caplog.text

    def test_detail_stays_out_of_the_normal_log(self, caplog):
        with caplog.at_level(logging.INFO):
            nd.log_decision(nd.RECEIVED, "ab12cd", level=logging.DEBUG)
        assert caplog.text == ""

    def test_reasons_are_fixed_words_never_content(self):
        words = [value for name, value in vars(nd).items()
                 if name.isupper() and isinstance(value, str) and name != "DECIDED_FLAG"]
        assert words and all(re.fullmatch(r"[A-Z_]+", word) for word in words)


class TestIsStale:
    NOW = 1_800_000_000
    CONNECTED = NOW - 5

    def test_a_message_from_a_moment_ago_is_news(self):
        assert not nd.is_stale(self.NOW - 3, self.CONNECTED, self.NOW)

    def test_a_replay_from_before_the_connection_is_not(self):
        assert nd.is_stale(self.CONNECTED - 61, self.CONNECTED, self.NOW)

    def test_a_minute_before_the_connection_is_still_news(self):
        assert not nd.is_stale(self.CONNECTED - 60, self.CONNECTED, self.NOW)

    @pytest.mark.parametrize("timestamp", [None, 0, "", "soon"])
    def test_what_cannot_be_proven_old_is_news(self, timestamp):
        assert not nd.is_stale(timestamp, self.CONNECTED, self.NOW)

    def test_no_connection_time_falls_back_to_now(self):
        assert nd.is_stale(self.NOW - 61, 0, self.NOW)
        assert not nd.is_stale(self.NOW - 59, 0, self.NOW)


class TestSilenceRules:
    def test_a_muted_chat_is_silent_in_the_background(self):
        assert nd.background_silence(muted=True, priority=False, archived=False) == nd.MUTED

    def test_a_reply_breaks_through_the_mute(self):
        assert nd.background_silence(muted=True, priority=True, archived=False) is None

    def test_an_archived_chat_is_silent_in_the_background(self):
        assert nd.background_silence(muted=False, priority=False, archived=True) == nd.ARCHIVED

    def test_an_ordinary_chat_is_not_silenced_here(self):
        assert nd.background_silence(muted=False, priority=False, archived=False) is None

    def test_a_muted_chat_in_front_is_silent_unless_it_is_the_open_one(self):
        assert nd.foreground_silence(muted=True, priority=False, is_current_chat=False,
                                     archived_stays_silent=False) == nd.MUTED
        assert nd.foreground_silence(muted=True, priority=False, is_current_chat=True,
                                     archived_stays_silent=False) is None

    def test_an_archived_chat_in_front_follows_the_panel_rule(self):
        assert nd.foreground_silence(muted=False, priority=False, is_current_chat=False,
                                     archived_stays_silent=True) == nd.ARCHIVED
        assert nd.foreground_silence(muted=False, priority=False, is_current_chat=False,
                                     archived_stays_silent=False) is None


def _text(body):
    return {"messageType": "conversation", "message": {"conversation": body},
            "messageTimestamp": 1000}


class TestRedeliveryIsNews:
    NOW = 1010

    def test_the_same_recent_message_found_stored_is_news(self):
        assert nd.redelivery_is_news(_text("hi"), _text("hi"), self.NOW)

    def test_an_old_one_is_not(self):
        assert not nd.redelivery_is_news(_text("hi"), _text("hi"), 1000 + nd.STALE_AFTER_SECONDS + 1)

    def test_a_record_marked_as_announced_is_not_news_even_after_a_restart(self):
        announced = dict(_text("hi"), **{nd.DECIDED_FLAG: True})
        assert not nd.redelivery_is_news(announced, _text("hi"), self.NOW)

    def test_an_edit_is_not_a_new_message(self):
        assert not nd.redelivery_is_news(_text("hi"), _text("hi there"), self.NOW)

    def test_a_marked_edit_is_not_a_new_message(self):
        edited = dict(_text("hi"), _edited=True)
        assert not nd.redelivery_is_news(_text("hi"), edited, self.NOW)
        assert not nd.redelivery_is_news(edited, _text("hi"), self.NOW)

    def test_a_deletion_is_not_a_new_message(self):
        revoked = {"messageType": "protocolMessage", "messageTimestamp": 1000,
                   "message": {"protocolMessage": {"type": 3}}}
        assert not nd.redelivery_is_news(_text("hi"), revoked, self.NOW)

    def test_a_media_message_is_news_when_nothing_changed(self):
        image = {"messageType": "imageMessage", "message": {"imageMessage": {}},
                 "messageTimestamp": 1000}
        assert nd.redelivery_is_news(image, dict(image), self.NOW)

    def test_no_timestamp_is_not_news(self):
        msg = _text("hi")
        msg.pop("messageTimestamp")
        assert not nd.redelivery_is_news(_text("hi"), msg, self.NOW)


class TestRecentlyNotified:
    def test_remembers_and_forgets_the_oldest(self):
        seen = nd.RecentlyNotified(limit=3)
        for message_id in ("a", "b", "c", "d"):
            seen.add(message_id)
        assert "a" not in seen and {"b", "c", "d"} <= {m for m in "bcd" if m in seen}
        assert len(seen) == 3

    def test_an_empty_id_is_never_remembered(self):
        seen = nd.RecentlyNotified()
        seen.add("")
        seen.add(None)
        assert len(seen) == 0 and "" not in seen and None not in seen

    def test_the_memory_is_bounded(self):
        seen = nd.RecentlyNotified()
        for number in range(5000):
            seen.add(f"id{number}")
        assert len(seen) == 512


class TestAlertSilence:
    BASE = dict(window_active=False, muted=False, locked=False, archived=False,
                is_current_chat=False, archived_stays_silent=False, keep_muted_silent=True)

    def ask(self, **change):
        return nd.alert_silence(**dict(self.BASE, **change))

    def test_nothing_in_the_way_is_not_silent(self):
        assert self.ask() is None
        assert self.ask(window_active=True) is None

    @pytest.mark.parametrize("active", [False, True])
    def test_a_muted_chat_stays_silent_when_asked_to_even_if_open(self, active):
        assert self.ask(muted=True, window_active=active, is_current_chat=True) == nd.ALWAYS_SILENT

    def test_a_muted_open_chat_is_heard_when_muted_chats_may_speak(self):
        assert self.ask(muted=True, keep_muted_silent=False, window_active=True,
                        is_current_chat=True) is None

    def test_a_muted_other_chat_is_silent_in_front_and_behind(self):
        assert self.ask(muted=True, keep_muted_silent=False, window_active=True) == nd.MUTED
        assert self.ask(muted=True, keep_muted_silent=False) == nd.MUTED

    def test_a_locked_chat_speaks_only_when_it_is_the_open_one(self):
        assert self.ask(locked=True, window_active=True, is_current_chat=True) is None
        assert self.ask(locked=True, window_active=True) == nd.LOCKED
        assert self.ask(locked=True) == nd.LOCKED

    def test_archived_follows_the_panel_rule_in_front_and_is_silent_behind(self):
        assert self.ask(archived=True, window_active=True, archived_stays_silent=True) == nd.ARCHIVED
        assert self.ask(archived=True, window_active=True) is None
        assert self.ask(archived=True) == nd.ARCHIVED


class TestCarryOverDecided:
    def test_the_mark_reaches_the_servers_copy_of_the_same_message_only(self):
        old = [{"key": {"id": "A"}, nd.DECIDED_FLAG: True}, {"key": {"id": "B"}}]
        new = [{"key": {"id": "A"}}, {"key": {"id": "B"}}, {"key": {"id": "C"}}]
        assert nd.carry_over_decided(new, old) == 1
        assert [bool(m.get(nd.DECIDED_FLAG)) for m in new] == [True, False, False]

    def test_nothing_marked_changes_nothing(self):
        assert nd.carry_over_decided([{"key": {"id": "A"}}], [{"key": {"id": "A"}}]) == 0
        assert nd.carry_over_decided(None, None) == 0


class TestWindowState:
    class _Win:
        def __init__(self, hidden=False, shown=True, iconized=False, active=True):
            self._window_hidden, self._s, self._i, self._a = hidden, shown, iconized, active

        def IsShown(self): return self._s
        def IsIconized(self): return self._i
        def IsActive(self): return self._a

    @pytest.mark.parametrize("kwargs,expected", [
        ({}, True), ({"hidden": True}, False), ({"shown": False}, False),
        ({"iconized": True}, False), ({"active": False}, False)])
    def test_window_is_active(self, kwargs, expected):
        from core.conversation_view import window_is_active
        assert window_is_active(self._Win(**kwargs)) is expected

    def test_window_is_active_and_running_stops_at_shutdown_without_asking_the_window(self):
        from core.conversation_view import window_is_active_and_running
        win = self._Win()
        assert window_is_active_and_running(win) is True
        win._shutting_down = True
        win.IsShown = win.IsIconized = win.IsActive = lambda: (_ for _ in ()).throw(
            RuntimeError("destroyed"))
        assert window_is_active_and_running(win) is False
        assert window_is_active_and_running(self._Win(active=False)) is False

    class _Panel:
        def __init__(self, conversation, shown=True):
            self.conversation, self._shown = conversation, shown

        def IsShown(self): return self._shown

    def test_open_chat_matches_needs_a_conversation_in_view(self):
        from core.conversation_view import open_chat_matches
        panel = self._Panel({"remoteJid": "a@s.whatsapp.net"})
        assert open_chat_matches(panel, "a@s.whatsapp.net")
        assert not open_chat_matches(panel, "b@s.whatsapp.net")
        assert not open_chat_matches(self._Panel({"remoteJid": "a@s.whatsapp.net"}, shown=False), "a@s.whatsapp.net")
        assert not open_chat_matches(self._Panel(None), "a@s.whatsapp.net")      # a closed chat
        assert not open_chat_matches(None, "a@s.whatsapp.net")

    def test_the_panels_own_matcher_wins_when_it_has_one(self):
        from core.conversation_view import open_chat_matches
        panel = self._Panel({"remoteJid": "x"})
        panel._matches_open_conversation = lambda jid: jid == "alias"
        assert open_chat_matches(panel, "alias") and not open_chat_matches(panel, "x")
