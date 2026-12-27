"""Shift+F5: resync only the open conversation.

F5 wipes every chat and syncs from scratch. For one conversation the same wipe
would lose history older than the single page get-messages returns, and leave
the conversation empty whenever that request failed. So Shift+F5 fetches
first, through sync_chat_messages(), and then removes only the local rows the
server contradicts -- inside the window it answered for, never local-only
records, and nothing at all while WhatsApp Web's store is known to be behind
the database after a profile restore.

MainWindow needs a wx.App, so the handler and worker run against a stub; the
menu and the sync hook are checked structurally.
"""

import inspect
import types

import pytest

import main
from core.conversation_resync import (
    record_fingerprints,
    resync_outcome,
    stale_ids_in_fetched_window,
)
from main import MainWindow
from tests.god_modules import patch_main_global, main_window_source

JID = "5511999999999@s.whatsapp.net"


def _msg(mid, ts, **extra):
    record = {"key": {"remoteJid": JID, "fromMe": False, "id": mid},
              "messageType": "conversation", "message": {"conversation": mid},
              "messageTimestamp": ts}
    record.update(extra)
    return record


def _reaction(target, ts):
    return {"key": {"remoteJid": JID, "fromMe": False, "id": f"_rxn_{target}_x"},
            "messageType": "reactionMessage",
            "message": {"reactionMessage": {"key": {"id": target}, "text": "❤️"}},
            "messageTimestamp": ts}


class TestWhatTheServerContradicts:
    def test_a_row_inside_the_window_the_server_did_not_return_is_stale(self):
        records = [_msg("A", 100), _msg("GHOST", 150), _msg("B", 200)]
        assert stale_ids_in_fetched_window(records, {"A", "B"}) == ["GHOST"]

    def test_history_older_than_the_window_is_kept(self):
        records = [_msg("OLD", 50), _msg("A", 100), _msg("B", 200)]
        assert stale_ids_in_fetched_window(records, {"A", "B"}) == []

    def test_a_message_newer_than_the_window_is_kept(self):
        """Arrived live while the request was in flight."""
        records = [_msg("A", 100), _msg("B", 200), _msg("LIVE", 250)]
        assert stale_ids_in_fetched_window(records, {"A", "B"}) == []

    def test_local_only_records_are_never_stale(self):
        records = [
            _msg("A", 100),
            _msg("SENDING", 150, _local_pending=True),
            _msg("FAILED", 160, _send_failed=True),
            _msg("CANCELLED", 170, _cancelled_awaiting_id=True),
            _msg("B", 200),
        ]
        assert stale_ids_in_fetched_window(records, {"A", "B"}) == []

    def test_nothing_fetched_removes_nothing(self):
        records = [_msg("A", 100), _msg("B", 200)]
        assert stale_ids_in_fetched_window(records, set()) == []
        assert stale_ids_in_fetched_window(records, None) == []

    def test_millisecond_timestamps_are_compared_as_seconds(self):
        records = [_msg("A", 1_790_000_100), _msg("GHOST", 1_790_000_150_000),
                   _msg("B", 1_790_000_200)]
        assert stale_ids_in_fetched_window(records, {"A", "B"}) == ["GHOST"]

    def test_a_record_without_an_id_is_left_alone(self):
        orphan = _msg("", 150)
        records = [_msg("A", 100), orphan, _msg("B", 200)]
        assert stale_ids_in_fetched_window(records, {"A", "B"}) == []


# ── The worker, on a stub ─────────────────────────────────────────────────────


class TestWhatShiftF5Says:
    """Each outcome is a claim to the user; resync_outcome() says it only
    when the answer proves it."""

    @staticmethod
    def _say(ok=True, chat_absent=False, fetched=(), known=(), removed=False,
             withheld=False, content_changed=False):
        return resync_outcome(ok, chat_absent, set(fetched), set(known), removed,
                              withheld, content_changed)

    def test_a_failed_fetch(self):
        assert self._say(ok=False, fetched={"A"}) == "resync_conversation_failed"

    def test_chat_not_found_is_whatsapp_answering(self):
        assert self._say(chat_absent=True, known={"A"}) == "resync_conversation_nothing_remote"

    def test_an_empty_page_over_local_history_is_not_an_answer(self):
        assert self._say(known={"A"}) == "resync_conversation_failed"

    def test_an_empty_page_and_nothing_here_either(self):
        assert self._say() == "resync_conversation_up_to_date"

    def test_the_same_messages_and_nothing_else(self):
        assert self._say(fetched={"A"}, known={"A"}) == "resync_conversation_up_to_date"

    @pytest.mark.parametrize("change", [
        {"fetched": {"A", "B"}}, {"removed": True}, {"withheld": True},
        {"content_changed": True},
    ])
    def test_anything_else_is_resynced(self, change):
        args = {"fetched": {"A"}, "known": {"A"}, **change}
        assert self._say(**args) == "resync_conversation_done"


class TestFingerprints:
    def test_content_decides_not_acks_or_flags(self):
        a = {"key": {"id": "A"}, "messageType": "conversation",
             "message": {"conversation": "hi"}, "status": 2}
        acked = dict(a, status=4, _played=True)
        assert record_fingerprints([a]) == record_fingerprints([acked])

    def test_an_edit_or_a_decrypted_placeholder_differs(self):
        a = {"key": {"id": "A"}, "messageType": "ciphertext", "message": {}}
        b = {"key": {"id": "A"}, "messageType": "conversation",
             "message": {"conversation": "hi"}}
        assert record_fingerprints([a])["A"] != record_fingerprints([b])["A"]

    def test_an_edit_keeps_its_type_and_still_differs(self):
        a = {"key": {"id": "A"}, "messageType": "conversation",
             "message": {"conversation": "hi"}}
        b = dict(a, message={"conversation": "hi, edited"})
        assert record_fingerprints([a])["A"] != record_fingerprints([b])["A"]

    def test_key_order_does_not_matter(self):
        a = {"key": {"id": "A"}, "message": {"x": 1, "y": 2}}
        b = {"key": {"id": "A"}, "message": {"y": 2, "x": 1}}
        assert record_fingerprints([a]) == record_fingerprints([b])

    def test_records_without_an_id_are_skipped(self):
        assert record_fingerprints([{"key": {}}, "junk", None]) == {}


class _Db:
    def __init__(self):
        self.deleted = []

    def delete_message(self, remote_jid, message_id):
        self.deleted.append((remote_jid, message_id))


class _I18n:
    def t(self, key):
        return key


class _Window:
    _resync_conversation_worker = MainWindow._resync_conversation_worker

    def __init__(self, records, fetched, ok=True, chat_absent=False, merged=None):
        self.chats = {JID: {"remoteJid": JID, "messages": {"messages": {
            "total": len(records), "records": records}}}}
        self._fetched = fetched
        self._ok = ok
        self._chat_absent = chat_absent
        # What the merge leaves in the chat, when it rewrites a known message.
        self._merged = merged
        self._resyncing_conversations = {JID}
        self.db = _Db()
        self.i18n = _I18n()
        self.spoken = []
        self.refreshed = []
        self.sync_calls = []

    def sync_chat_messages(self, chat, expected_run_id=None, sync_mode="full",
                           fetched_ids_out=None, outcome_out=None):
        self.sync_calls.append(sync_mode)
        if fetched_ids_out is not None:
            fetched_ids_out.update(self._fetched)
        if outcome_out is not None:
            outcome_out["chat_absent"] = self._chat_absent
        if self._merged is not None:
            self.chats[JID]["messages"]["messages"]["records"] = self._merged
        return self._ok

    def _refresh_open_conversation_after_sync(self, remote_jid, chat):
        self.refreshed.append(remote_jid)

    conversations_panel = None
    _normalize_jid = staticmethod(MainWindow._normalize_jid)

    def _rollback_gaps(self):
        return []

    def _mirror_remote_deletions(self, remote_jid, msg_ids):
        self.mirrored = (remote_jid, set(msg_ids))

    def _schedule_set_chats(self):
        pass

    def output(self, text, interrupt=False):
        self.spoken.append(text)


@pytest.fixture(autouse=True)
def _call_after_inline(monkeypatch):
    monkeypatch.setattr(main.wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))


class TestTheWorker:
    def test_it_asks_for_a_full_page_and_removes_the_stale_row(self):
        records = [_msg("A", 100), _msg("GHOST", 150), _msg("B", 200)]
        window = _Window(records, {"A", "B"})

        window._resync_conversation_worker(JID)

        assert window.sync_calls == ["full"]
        assert [r["key"]["id"] for r in records] == ["A", "B"]
        assert window.chats[JID]["messages"]["messages"]["total"] == 2
        assert window.db.deleted == [(JID, "GHOST")]
        assert window.refreshed == [JID]
        assert window.spoken == ["resync_conversation_done"]

    def test_a_failed_fetch_changes_nothing_and_says_so(self):
        records = [_msg("A", 100), _msg("GHOST", 150), _msg("B", 200)]
        window = _Window(records, set(), ok=False)

        window._resync_conversation_worker(JID)

        assert len(records) == 3
        assert window.db.deleted == []
        assert window.spoken == ["resync_conversation_failed"]

    def test_chat_not_found_says_whatsapp_has_none(self):
        """chat_not_found returns True from sync_chat_messages() -- with
        nothing fetched. That is WhatsApp answering, not a failure: "try
        again" would send the user retrying an answer that will not change."""
        window = _Window([_msg("A", 100)], set(), ok=True, chat_absent=True)

        window._resync_conversation_worker(JID)

        assert window.db.deleted == []
        assert window.spoken == ["resync_conversation_nothing_remote"]

    def test_an_empty_page_over_local_history_is_a_failure_to_retry(self):
        """An empty page also returns True, but it is indistinguishable from
        WhatsApp Web not having loaded the chat yet -- routine right after a
        reconnect. Saying WhatsApp has no messages would be false, and would
        keep the user from the retry that works a minute later."""
        window = _Window([_msg("A", 100)], set(), ok=True)

        window._resync_conversation_worker(JID)

        assert window.db.deleted == []
        assert window.spoken == ["resync_conversation_failed"]

    def test_a_message_rewritten_under_its_own_id_is_a_change(self):
        """A waiting placeholder decrypted, or an edit applied, keeps its id:
        nothing is new by id, but the conversation did change."""
        placeholder = _msg("A", 100, messageType="ciphertext", message={})
        decrypted = _msg("A", 100, messageType="conversation",
                         message={"conversation": "hi"})
        window = _Window([placeholder], {"A"}, merged=[decrypted])

        window._resync_conversation_worker(JID)

        assert window.spoken == ["resync_conversation_done"]

    def test_a_new_message_on_the_server_is_a_change(self):
        window = _Window([_msg("A", 100)], {"A", "B"})

        window._resync_conversation_worker(JID)

        assert window.spoken == ["resync_conversation_done"]

    def test_nothing_new_and_nothing_removed_says_it_was_up_to_date(self):
        window = _Window([_msg("A", 100), _msg("B", 200)], {"A", "B"})

        window._resync_conversation_worker(JID)

        assert window.db.deleted == []
        assert window.spoken == ["resync_conversation_up_to_date"]

    def test_after_a_profile_restore_nothing_is_removed(self):
        """GHOST is kept, but it is not known to be on WhatsApp either: "up to
        date, nothing removed" would be a claim, so the neutral "resynced"."""
        records = [_msg("A", 100), _msg("GHOST", 150), _msg("B", 200)]
        window = _Window(records, {"A", "B"})
        window._remote_deletions_untrusted = True

        window._resync_conversation_worker(JID)

        assert len(records) == 3
        assert window.db.deleted == []
        assert window.spoken == ["resync_conversation_done"]

    def test_after_a_profile_restore_with_nothing_in_question_it_is_up_to_date(self):
        window = _Window([_msg("A", 100), _msg("B", 200)], {"A", "B"})
        window._remote_deletions_untrusted = True

        window._resync_conversation_worker(JID)

        assert window.spoken == ["resync_conversation_up_to_date"]

    def test_the_conversation_can_be_resynced_again_afterwards(self):
        window = _Window([_msg("A", 100)], {"A"})

        window._resync_conversation_worker(JID)

        assert window._resyncing_conversations == set()

    def test_a_crash_is_spoken_and_releases_the_conversation(self):
        window = _Window([_msg("A", 100)], {"A"})

        def _boom(*_a, **_k):
            raise RuntimeError("boom")
        window.sync_chat_messages = _boom

        window._resync_conversation_worker(JID)

        assert window.spoken == ["resync_conversation_failed"]
        assert window._resyncing_conversations == set()


# ── The handler, on a stub ────────────────────────────────────────────────────


class _Panel:
    def __init__(self, conversation):
        self.conversation = conversation


class _Handler:
    _on_menu_resync_conversation = MainWindow._on_menu_resync_conversation
    _resync_conversation_when_checked = MainWindow._resync_conversation_when_checked
    _after_connection_check = MainWindow._after_connection_check
    _confirm_resync = MainWindow._confirm_resync
    _normalize_jid = staticmethod(MainWindow._normalize_jid)

    def __init__(self, conversation=None, connected=True):
        # Confirmations off: TestTheShortcutsAsk turns them back on.
        self.settings = {"user_interface": {"confirm_resync_all": False,
                                            "confirm_resync_conversation": False}}
        self.conversations_panel = _Panel(conversation)
        self._wa_connected = connected
        self.i18n = _I18n()
        self.spoken = []
        self.started = []
        self.error_sound = type("S", (), {"play": lambda self: None})()

    def check_wa_connection_http(self):
        pass

    def output(self, text, interrupt=False):
        self.spoken.append(text)

    def _resync_conversation_worker(self, remote_jid):
        self.started.append(remote_jid)


@pytest.fixture
def _inline_threads(monkeypatch):
    class _Inline:
        def __init__(self, target=None, args=(), **_kw):
            self._target, self._args = target, args

        def start(self):
            self._target(*self._args)
    monkeypatch.setattr(main.threading, "Thread", _Inline)
    # The connection check answers through wx.CallAfter.
    monkeypatch.setattr(main.wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))


class TestTheHandler:
    def test_without_an_open_conversation_it_says_so(self, _inline_threads):
        handler = _Handler()

        handler._on_menu_resync_conversation()

        assert handler.spoken == ["resync_conversation_none_open"]
        assert handler.started == []

    def test_it_announces_and_starts_the_worker(self, _inline_threads):
        handler = _Handler({"remoteJid": JID})

        handler._on_menu_resync_conversation()

        assert handler.spoken == ["resyncing_conversation_announcement"]
        assert handler.started == [JID]
        assert JID in handler._resyncing_conversations

    def test_a_second_press_while_it_runs_is_refused_out_loud(self, _inline_threads):
        handler = _Handler({"remoteJid": JID})
        handler._resyncing_conversations = {JID}

        handler._on_menu_resync_conversation()

        assert handler.spoken == ["resync_conversation_busy"]
        assert handler.started == []

    def test_the_full_sync_running_is_refused_out_loud(self, _inline_threads):
        handler = _Handler({"remoteJid": JID})
        handler._initial_sync_running = True

        handler._on_menu_resync_conversation()

        assert handler.spoken == ["resync_conversation_busy"]
        assert handler.started == []

    def test_offline_it_warns_like_f5(self, _inline_threads, monkeypatch):
        boxes = []
        monkeypatch.setattr(main.wx, "MessageBox", lambda *a, **k: boxes.append(a[0]))
        handler = _Handler({"remoteJid": JID}, connected=False)

        handler._on_menu_resync_conversation()

        assert boxes == ["resync_failed_offline"]
        assert handler.started == []


# ── Wiring ────────────────────────────────────────────────────────────────────


class TestTheWiring:
    def test_shift_f5_is_the_menu_accelerator_on_build_and_relabel(self):
        src = main_window_source()
        assert src.count("{self.i18n.t('menu_resync_conversation')}\\tShift+F5") == 2
        assert ("self.Bind(wx.EVT_MENU, self._on_menu_resync_conversation,\n"
                "                  id=self._ID_RESYNC_CONVERSATION)") in src

    def test_the_sync_reports_the_fetched_ids_before_merging_local_rows(self):
        src = inspect.getsource(MainWindow.sync_chat_messages)
        hook = src.index("fetched_ids_out.update(")
        assert src.index("matching_messages.append(message)") < hook
        assert hook < src.index("local_records = (local_chat.get(")
        assert "if fetched_ids_out is not None and api_ok:" in src


# ── Confirmation before F5 / Shift+F5 ─────────────────────────────────────────


class _Asker:
    """Stands in for confirm_with_checkbox; records how it was called."""

    def __init__(self, confirmed, dont_ask_again=False):
        self.answer = (confirmed, dont_ask_again)
        self.calls = []

    def __call__(self, parent, message, title, checkbox_label, **kwargs):
        self.calls.append({"message": message, "title": title,
                           "checkbox": checkbox_label, **kwargs})
        return self.answer


class _Confirming:
    _confirm_resync = MainWindow._confirm_resync

    def __init__(self, **ui):
        self.settings = {"user_interface": dict(ui)}
        self.i18n = _Titles()
        self.saves = 0

    def save_settings(self):
        self.saves += 1


class _Titles:
    def t(self, key):
        return {"menu_resync_all": "&Ressincronizar todas as conversas"}.get(key, key)


class TestTheConfirmation:
    def test_it_asks_with_no_as_the_default_button(self, monkeypatch):
        asker = _Asker(True)
        patch_main_global(monkeypatch, "confirm_with_checkbox", asker)
        window = _Confirming()

        assert window._confirm_resync("confirm_resync_all", "resync_all_confirm",
                                      "menu_resync_all") is True
        call = asker.calls[0]
        assert call["message"] == "resync_all_confirm"
        assert call["default_yes"] is False and call["checked"] is False
        assert call["checkbox"] == "mark_all_read_dont_show_again"

    def test_the_title_does_not_carry_the_menu_mnemonic(self, monkeypatch):
        """A stray & in a window title is read out by the screen reader."""
        asker = _Asker(True)
        patch_main_global(monkeypatch, "confirm_with_checkbox", asker)

        _Confirming()._confirm_resync("confirm_resync_all", "resync_all_confirm",
                                      "menu_resync_all")

        assert asker.calls[0]["title"] == "Ressincronizar todas as conversas"

    def test_no_stops_it(self, monkeypatch):
        patch_main_global(monkeypatch, "confirm_with_checkbox", _Asker(False))
        assert _Confirming()._confirm_resync(
            "confirm_resync_all", "resync_all_confirm", "menu_resync_all") is False

    def test_dont_ask_again_with_yes_turns_the_setting_off(self, monkeypatch):
        patch_main_global(monkeypatch, "confirm_with_checkbox", _Asker(True, True))
        window = _Confirming()

        window._confirm_resync("confirm_resync_conversation",
                               "resync_conversation_confirm", "menu_resync_conversation")

        assert window.settings["user_interface"]["confirm_resync_conversation"] is False
        assert window.saves == 1

    def test_dont_ask_again_with_no_changes_nothing(self, monkeypatch):
        """No with the box ticked must not make every later press unconfirmed."""
        patch_main_global(monkeypatch, "confirm_with_checkbox", _Asker(False, True))
        window = _Confirming()

        window._confirm_resync("confirm_resync_all", "resync_all_confirm", "menu_resync_all")

        assert "confirm_resync_all" not in window.settings["user_interface"]
        assert window.saves == 0

    def test_turned_off_it_does_not_ask(self, monkeypatch):
        patch_main_global(monkeypatch, "confirm_with_checkbox",
                            lambda *a, **k: pytest.fail("asked"))
        window = _Confirming(confirm_resync_all=False)

        assert window._confirm_resync("confirm_resync_all", "resync_all_confirm",
                                      "menu_resync_all") is True

    def test_each_shortcut_has_its_own_setting(self, monkeypatch):
        asker = _Asker(True)
        patch_main_global(monkeypatch, "confirm_with_checkbox", asker)
        window = _Confirming(confirm_resync_all=False)

        window._confirm_resync("confirm_resync_conversation",
                               "resync_conversation_confirm", "menu_resync_conversation")

        assert len(asker.calls) == 1


class TestTheShortcutsAsk:
    def test_shift_f5_declined_starts_nothing(self, _inline_threads, monkeypatch):
        patch_main_global(monkeypatch, "confirm_with_checkbox", _Asker(False))
        handler = _Handler({"remoteJid": JID})
        handler.settings = {"user_interface": {}}

        handler._on_menu_resync_conversation()

        assert handler.started == []
        assert handler.spoken == []
        assert JID not in handler._resyncing_conversations

    def test_shift_f5_confirmed_starts_the_worker(self, _inline_threads, monkeypatch):
        patch_main_global(monkeypatch, "confirm_with_checkbox", _Asker(True))
        handler = _Handler({"remoteJid": JID})
        handler.settings = {"user_interface": {}}

        handler._on_menu_resync_conversation()

        assert handler.started == [JID]

    def test_f5_declined_wipes_nothing(self, _inline_threads, monkeypatch):
        patch_main_global(monkeypatch, "confirm_with_checkbox", _Asker(False))

        class _F5(_Handler):
            _on_menu_resync_all = MainWindow._on_menu_resync_all
            _resync_all_when_checked = MainWindow._resync_all_when_checked

            def _resync_all_worker(self):
                self.started.append("all")

        handler = _F5()
        handler.settings = {"user_interface": {}}

        handler._on_menu_resync_all()

        assert handler.started == []
        assert handler.spoken == []

    def test_f5_confirmed_wipes_and_resyncs(self, _inline_threads, monkeypatch):
        patch_main_global(monkeypatch, "confirm_with_checkbox", _Asker(True))

        class _F5(_Handler):
            _on_menu_resync_all = MainWindow._on_menu_resync_all
            _resync_all_when_checked = MainWindow._resync_all_when_checked

            def _resync_all_worker(self):
                self.started.append("all")

        handler = _F5()
        handler.settings = {"user_interface": {}}

        handler._on_menu_resync_all()

        assert handler.started == ["all"]
        assert handler.spoken == ["resyncing_all_announcement"]


def test_both_confirmations_are_on_by_default():
    from core.utils import DEFAULT_SETTINGS
    ui = DEFAULT_SETTINGS["user_interface"]
    assert ui["confirm_resync_all"] is True
    assert ui["confirm_resync_conversation"] is True


def test_shift_f5_is_listed_right_after_f5_in_the_shortcuts_dialog():
    from ui.dialogs import shortcuts_dialog
    src = inspect.getsource(shortcuts_dialog)
    assert src.index('i18n.t("shortcut_f5_label")') < src.index(
        'i18n.t("shortcut_shift_f5_label")')


# ── Review round: what Shift+F5 must never delete ─────────────────────────────


class TestNothingTheServerCannotListIsDeleted:
    """Review blocker: the first version deleted reactions for good. WinZapp
    stores each as its own `_rxn_` record, timestamped when it arrived, and
    get-messages never lists that id, so every reaction inside the window
    read as "gone from the phone"."""

    def test_a_reaction_inside_the_window_is_kept(self):
        records = [_msg("A", 100), _reaction("A", 150), _msg("B", 200)]
        assert stale_ids_in_fetched_window(records, {"A", "B"}, main.is_countable_message) == []

    def test_a_message_sharing_the_oldest_second_is_not_judged(self):
        records = [_msg("EDGE", 100), _msg("A", 100), _msg("B", 200)]
        assert stale_ids_in_fetched_window(records, {"A", "B"}, main.is_countable_message) == []

    def test_a_system_event_is_not_judged(self):
        notice = _msg("SYS", 150)
        notice.update(messageType="groupNotification", message={})
        records = [_msg("A", 100), notice, _msg("B", 200)]
        assert stale_ids_in_fetched_window(records, {"A", "B"}, main.is_countable_message) == []

    def test_a_real_message_the_server_no_longer_has_still_goes(self):
        records = [_msg("A", 100), _reaction("A", 140), _msg("GHOST", 150), _msg("B", 200)]
        assert stale_ids_in_fetched_window(records, {"A", "B"}, main.is_countable_message) == ["GHOST"]


class TestTheOpenConversationGoesThroughThePanel:
    def test_the_removal_is_mirrored_like_a_phone_deletion(self):
        """remove_messages_by_id() also stops a removed audio and drops removed
        ids from the selection; a bare record filter left those behind."""
        records = [_msg("A", 100), _msg("GHOST", 150), _msg("B", 200)]
        window = _Window(records, {"A", "B"})
        window.conversations_panel = types.SimpleNamespace(conversation={"remoteJid": JID})

        window._resync_conversation_worker(JID)

        assert window.mirrored == (JID, {"GHOST"})
        assert window.db.deleted == []  # the panel does it, with the rows
        assert len(records) == 3

    def test_after_a_profile_restore_the_hole_is_not_judged(self):
        records = [_msg("A", 100), _msg("GHOST", 150), _msg("B", 200)]
        window = _Window(records, {"A", "B"})
        window._rollback_gaps = lambda: [(140, 160)]

        window._resync_conversation_worker(JID)

        assert window.db.deleted == []


def test_f5_refuses_while_a_shift_f5_is_running(_inline_threads):
    class _F5(_Handler):
        _on_menu_resync_all = MainWindow._on_menu_resync_all
        _resync_all_when_checked = MainWindow._resync_all_when_checked

        def _resync_all_worker(self):
            self.started.append("all")

    handler = _F5()
    handler._resyncing_conversations = {JID}

    handler._on_menu_resync_all()

    assert handler.started == []
    assert handler.spoken == ["resync_conversation_busy"]


class TestOneAnswerCannotEraseHistory:
    """The window is min..max of whatever came back, so one stray old message
    in the answer stretches it over history the page never covered. The
    periodic mirror caps immediate deletions for exactly this
    (core/remote_reconcile.py, MAX_MIRRORED_DELETIONS); Shift+F5 caps the same."""

    def test_an_outlier_in_the_answer_would_make_everything_between_look_stale(self):
        records = ([_msg("STRAY", 10)] + [_msg(f"L{i}", 100 + i) for i in range(50)]
                   + [_msg("A", 500), _msg("B", 600)])
        assert len(stale_ids_in_fetched_window(records, {"STRAY", "A", "B"})) == 50

    def test_so_a_batch_over_the_cap_deletes_nothing(self):
        from core.conversation_resync import deletions_to_apply
        from core.remote_reconcile import MAX_MIRRORED_DELETIONS
        stale = [f"L{i}" for i in range(MAX_MIRRORED_DELETIONS + 1)]
        assert deletions_to_apply(stale) == []

    def test_a_batch_within_the_cap_is_applied_whole(self):
        from core.conversation_resync import deletions_to_apply
        from core.remote_reconcile import MAX_MIRRORED_DELETIONS
        stale = [f"L{i}" for i in range(MAX_MIRRORED_DELETIONS)]
        assert deletions_to_apply(stale) == stale
        assert deletions_to_apply([]) == []

    def test_the_worker_applies_the_cap(self):
        """Over the cap nothing is deleted, and the user is not told nothing
        was removed on WhatsApp either: the neutral "resynced"."""
        records = ([_msg("STRAY", 10)] + [_msg(f"L{i}", 100 + i) for i in range(50)]
                   + [_msg("A", 500), _msg("B", 600)])
        window = _Window(records, {"STRAY", "A", "B"})

        window._resync_conversation_worker(JID)

        assert len(records) == 53
        assert window.db.deleted == []
        assert window.spoken == ["resync_conversation_done"]


class TestTheConnectionCheckLeavesTheUiThread:
    """check_wa_connection_http() is up to four HTTP calls (10, 6, 5 and 10 s)
    and may wait for _unlink_decision_lock. F5 / Shift+F5 ran it inline and
    froze the window for as long as a slow Node took to answer."""

    def test_the_check_runs_on_a_named_worker(self, monkeypatch):
        started = []

        class _Recording:
            def __init__(self, target=None, args=(), daemon=None, name=None, **_kw):
                started.append(name)

            def start(self):
                pass

        monkeypatch.setattr(main.threading, "Thread", _Recording)
        handler = _Handler({"remoteJid": JID})
        handler.check_wa_connection_http = lambda: pytest.fail("ran on the UI thread")

        handler._on_menu_resync_conversation()

        assert started == ["sync-resync_connection_check"]
        assert handler.started == []

    def test_a_second_press_during_the_check_is_refused_out_loud(self, monkeypatch):
        monkeypatch.setattr(main.threading, "Thread",
                            lambda **kw: types.SimpleNamespace(start=lambda: None))
        handler = _Handler({"remoteJid": JID})

        handler._on_menu_resync_conversation()
        handler._on_menu_resync_conversation()

        assert handler.spoken == ["resync_conversation_busy"]

    def test_a_check_that_raises_still_frees_the_next_press(self, _inline_threads, monkeypatch):
        boxes = []
        monkeypatch.setattr(main.wx, "MessageBox", lambda *a, **k: boxes.append(a[0]))
        handler = _Handler({"remoteJid": JID}, connected=False)

        def _boom():
            raise OSError("node is gone")

        handler.check_wa_connection_http = _boom

        handler._on_menu_resync_conversation()

        assert handler._resync_connection_check_running is False
        assert boxes == ["resync_failed_offline"]

    def test_f5_rechecks_a_shift_f5_that_started_during_the_check(self, monkeypatch):
        pending = []
        monkeypatch.setattr(main.threading, "Thread",
                            lambda target=None, **kw: types.SimpleNamespace(
                                start=lambda: pending.append(target)))
        monkeypatch.setattr(main.wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))

        class _F5(_Handler):
            _on_menu_resync_all = MainWindow._on_menu_resync_all
            _resync_all_when_checked = MainWindow._resync_all_when_checked

            def _resync_all_worker(self):
                self.started.append("all")

        handler = _F5()
        handler._on_menu_resync_all()
        handler._resyncing_conversations = {JID}     # Shift+F5 started meanwhile
        pending[0]()

        assert handler.started == []
        assert handler.spoken == ["resync_conversation_busy"]
