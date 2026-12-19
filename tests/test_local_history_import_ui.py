"""Pure UI helper and startup mixin tests (no visible wx windows created)."""

from __future__ import annotations

import types

import pytest

from core.local_history_import.models import (
    DiscoveredIosBackup,
    ImportPreview,
    ImportRequest,
    ImportResult,
    LocalImportError,
    SafetyBackupInfo,
    SOURCE_ANDROID_BACKUP,
    SOURCE_EXPORT_TXT,
    SOURCE_IOS_BACKUP,
    SOURCE_IOS_FOLDER,
)
from core.local_history_import.ui_helpers import (
    chat_choices_from_window,
    error_message_key,
    format_backup_label,
    format_ios_backup_label,
    format_preview_summary,
    format_size_human,
    format_size_mb,
    secret_label_key,
    should_show_secret_field,
    source_hint_key,
    validate_dialog_inputs,
)
from main import MainWindow
from main_window import local_history_import_ui


class TestLocalHistoryImportUiHelpers:
    def test_chat_choices_never_expose_raw_jids_as_labels(self):
        mw = types.SimpleNamespace(
            chats={
                "5511999991111@s.whatsapp.net": {"name": "Maria"},
                "120363000999@g.us": {"name": ""},
                "5511888882222@s.whatsapp.net": {"name": ""},
            },
            contacts={"5511888882222@s.whatsapp.net": {"pushName": "Joao"}},
        )
        choices = chat_choices_from_window(mw)
        labels = [label for _jid, label in choices]
        assert "Maria" in labels
        assert "Joao" in labels
        assert all("@" not in label for label in labels)

    def test_validate_dialog_inputs_checks_required_fields(self, tmp_dir):
        assert validate_dialog_inputs(SOURCE_IOS_BACKUP, "", "", "") == "local_import_err_source_not_found"

        crypt = tmp_dir / "msgstore.db.crypt15"
        crypt.write_bytes(b"data")
        assert validate_dialog_inputs(SOURCE_ANDROID_BACKUP, str(crypt), "", "") == "local_import_err_key_required"
        assert validate_dialog_inputs(SOURCE_ANDROID_BACKUP, str(crypt), "a" * 64, "") is None

        txt = tmp_dir / "chat.txt"
        txt.write_text("hi", encoding="utf-8")
        assert validate_dialog_inputs(SOURCE_EXPORT_TXT, str(txt), "", "") == "local_import_err_target_chat_required"
        assert validate_dialog_inputs(SOURCE_EXPORT_TXT, str(txt), "", "5511999991111@s.whatsapp.net") is None

    def test_formatting_and_error_keys(self):
        assert source_hint_key(SOURCE_ANDROID_BACKUP) == "local_import_hint_android"
        assert error_message_key("e2ee_excluded") == "local_import_err_e2ee_excluded"
        assert error_message_key("no_space") == "local_import_err_no_space"
        assert format_size_mb(2 * 1024 * 1024) == "2.0 MB"
        assert format_size_human(500 * 1024 * 1024) == "500.0 MB"
        assert format_size_human(2 * 1024 * 1024 * 1024) == "2.00 GB"

        t = lambda key: {
            "local_import_backup_item": "{date} ({size})",
            "local_import_ios_backup_item": "{device} - {date} ({status})",
            "local_import_ios_encrypted_tag": "encrypted",
            "local_import_ios_open_tag": "open",
            "local_import_preview_text": "{chats}/{messages}/{media}/{earliest}/{latest}",
            "local_import_preview_space": "need:{needed}|free:{free}",
            "local_import_preview_low_space": "LOW_SPACE",
        }[key]
        assert "2.0 MB" in format_backup_label(SafetyBackupInfo("p", "f", 1_700_000_000, 2 * 1024 * 1024), t)
        assert "encrypted" in format_ios_backup_label(
            DiscoveredIosBackup("p", "iPhone", "iPhone15", 1_700_000_000, True), t
        )
        ok_summary = format_preview_summary(
            ImportPreview(
                SOURCE_IOS_BACKUP,
                3,
                25,
                4,
                1_700_000_000,
                1_700_001_000,
                estimated_bytes=200 * 1024 * 1024,
                available_bytes=2 * 1024 * 1024 * 1024,
            ),
            t,
        )
        assert ok_summary.startswith("3/25/4/")
        assert "need:200.0 MB|free:2.00 GB" in ok_summary
        assert "LOW_SPACE" not in ok_summary

        low_summary = format_preview_summary(
            ImportPreview(
                SOURCE_IOS_BACKUP,
                3,
                25,
                4,
                1_700_000_000,
                1_700_001_000,
                warnings=("low_disk_space",),
                estimated_bytes=3 * 1024 * 1024 * 1024,
                available_bytes=1024 * 1024 * 1024,
            ),
            t,
        )
        assert "LOW_SPACE" in low_summary

    def test_secret_field_label_and_visibility_by_source(self, tmp_dir):
        assert secret_label_key(SOURCE_IOS_BACKUP) == "local_import_ios_password_label"
        assert secret_label_key(SOURCE_ANDROID_BACKUP) == "local_import_android_key_label"

        open_bkp = DiscoveredIosBackup(str(tmp_dir / "open"), "iPhone Open", "iPhone15", 10, False)
        enc_bkp = DiscoveredIosBackup(str(tmp_dir / "enc"), "iPhone Enc", "iPhone15", 20, True)
        backups = [open_bkp, enc_bkp]

        assert should_show_secret_field(SOURCE_IOS_BACKUP, open_bkp.path, backups) is False
        assert should_show_secret_field(SOURCE_IOS_BACKUP, enc_bkp.path, backups) is True
        assert should_show_secret_field(SOURCE_IOS_BACKUP, str(tmp_dir / "custom"), backups) is True
        assert should_show_secret_field(SOURCE_IOS_FOLDER, str(tmp_dir), backups) is False
        assert should_show_secret_field(SOURCE_EXPORT_TXT, str(tmp_dir / "c.txt"), backups) is False
        assert should_show_secret_field(SOURCE_ANDROID_BACKUP, str(tmp_dir / "m.crypt15"), backups) is True

    def test_dates_follow_locale_format_not_iso(self, monkeypatch):
        import datetime as dt

        from core.local_history_import import ui_helpers

        monkeypatch.setattr(ui_helpers, "get_datetime_format", lambda _fb: "%d/%m/%Y %H:%M")
        ts = int(dt.datetime(2026, 12, 20, 14, 35).timestamp())
        t = lambda key: {
            "local_import_backup_item": "{date} ({size})",
            "local_import_ios_backup_item": "{device} - {date} ({status})",
            "local_import_ios_encrypted_tag": "encrypted",
            "local_import_ios_open_tag": "open",
            "local_import_preview_text": "{chats}/{messages}/{media}/{earliest}/{latest}",
            "datetime_fmt": "%Y-%m-%d %H:%M",
        }[key]

        ios_label = format_ios_backup_label(
            DiscoveredIosBackup("p", "iPhone", "iPhone15", ts, False), t
        )
        bkp_label = format_backup_label(SafetyBackupInfo("p", "f", ts, 1024 * 1024), t)
        prev_text = format_preview_summary(
            ImportPreview(SOURCE_IOS_BACKUP, 1, 2, 0, ts, ts), t
        )

        for rendered in (ios_label, bkp_label, prev_text):
            assert "20/12/2026 14:35" in rendered
            assert "2026-12-20" not in rendered


class TestLocalHistoryImportStartupMixin:
    def test_startup_runs_undo_and_import_without_raising(self, monkeypatch, tmp_dir, fernet_key):
        spoken = []
        boxes = []

        class _Stub:
            app_name = "WinZapp"
            key = fernet_key
            i18n = types.SimpleNamespace(t=lambda k: k)
            speak_output = types.SimpleNamespace(output=spoken.append)
            _run_local_history_import_at_startup = MainWindow._run_local_history_import_at_startup
            _apply_local_import_undo = MainWindow._apply_local_import_undo

            def _execute_startup_local_import(self, own, request, i18n):
                boxes.append(("import", own, request.source_path))

        monkeypatch.setattr(local_history_import_ui, "data_path", lambda: str(tmp_dir))
        monkeypatch.setattr(local_history_import_ui, "consume_pending_undo", lambda _own: "messages.db.before-import-1")
        monkeypatch.setattr(local_history_import_ui, "undo_import_from_backup", lambda _own, _f: None)
        monkeypatch.setattr(
            local_history_import_ui,
            "consume_pending_import",
            lambda _own, _k: ImportRequest(SOURCE_ANDROID_BACKUP, "msgstore.db"),
        )
        monkeypatch.setattr(
            local_history_import_ui.wx,
            "MessageBox",
            lambda msg, *_a, **_kw: boxes.append(("msgbox", msg)) or 0,
        )

        _Stub()._run_local_history_import_at_startup()
        assert ("msgbox", "local_import_undo_done") in boxes
        assert ("import", str(tmp_dir), "msgstore.db") in boxes
        assert "local_import_undo_done" in spoken

    def test_startup_isolates_undo_error(self, monkeypatch, tmp_dir, fernet_key):
        boxes = []

        class _Stub:
            app_name = "WinZapp"
            key = fernet_key
            i18n = types.SimpleNamespace(t=lambda k: k)
            speak_output = types.SimpleNamespace(output=lambda _m: None)
            _run_local_history_import_at_startup = MainWindow._run_local_history_import_at_startup
            _apply_local_import_undo = MainWindow._apply_local_import_undo
            _execute_startup_local_import = lambda *a: None

        monkeypatch.setattr(local_history_import_ui, "data_path", lambda: str(tmp_dir))
        monkeypatch.setattr(local_history_import_ui, "consume_pending_undo", lambda _own: "bad")

        def _boom(_own, _f):
            raise LocalImportError("backup_corrupt")

        monkeypatch.setattr(local_history_import_ui, "undo_import_from_backup", _boom)
        monkeypatch.setattr(local_history_import_ui, "consume_pending_import", lambda _o, _k: None)
        monkeypatch.setattr(
            local_history_import_ui.wx,
            "MessageBox",
            lambda msg, *_a, **_kw: boxes.append(msg) or 0,
        )

        _Stub()._run_local_history_import_at_startup()
        assert boxes == ["local_import_err_backup_corrupt"]


class TestPhoneLikeBidiHandling:
    def test_is_phone_like_catches_ios_bidi_formats_and_keeps_real_names(self):
        from core.utils import is_phone_like

        assert is_phone_like("\u202a+55\u00a011\u00a099999\u20119999\u202c") is True
        assert is_phone_like("\u202a+1\u00a0(555)\u00a0123\u20114567\u202c") is True
        assert is_phone_like("\u202a+33\u00a06\u00a012\u00a034\u00a056\u00a078\u202c") is True

        assert is_phone_like("Grupo 2026") is False
        assert is_phone_like("Maria 1234567") is False
        assert is_phone_like("20/12/2026") is False

    def test_unsaved_marker_and_chat_display_name_ignore_bidi_phone(self):
        from core.unsaved_contact_marker import mark_unsaved_name

        bidi_phone = "\u202a+55\u00a011\u00a099999\u20119999\u202c"
        mw = types.SimpleNamespace(
            settings={"user_interface": {"mark_unsaved_contacts": True}},
            i18n=types.SimpleNamespace(t=lambda k: k),
            _is_bad_contact_name=MainWindow._is_bad_contact_name,
            _get_contact_tolerant=lambda _j: None,
            _resolve_contact_name=lambda _c: None,
            find_name_through_messages=lambda _c: None,
            find_jid_through_messages=lambda _c: None,
            _format_jid_for_display=lambda _j: "+55 11 99999-9999",
            get_chat=lambda jid: {"remoteJid": jid, "name": bidi_phone, "pushName": bidi_phone},
            _lid_to_phone={},
            _phone_to_lid={},
        )

        assert mark_unsaved_name(mw, "5511999999999@s.whatsapp.net", bidi_phone) == bidi_phone
        shown = MainWindow.chat_display_name(mw, "5511999999999@s.whatsapp.net")
        assert shown == "+55 11 99999-9999"
        assert "\u202a" not in shown
        assert not shown.startswith("~")

    def test_format_import_progress_reports_percent_and_media_count(self):
        from core.local_history_import.ui_helpers import format_import_progress

        t = lambda key: {
            "local_import_progress_detail_media": "{processed}/{total} ({percent}%) media={media}",
            "local_import_progress_detail": "{processed}/{total} ({percent}%)",
            "local_import_progress_count": "count={count}",
        }[key]

        text_media, pct_media = format_import_progress(250, 1000, 42, True, t)
        assert pct_media == 25
        assert text_media == "250/1000 (25%) media=42"

        text_only, pct_only = format_import_progress(500, 1000, 0, False, t)
        assert pct_only == 50
        assert text_only == "500/1000 (50%)"
        assert "media=" not in text_only

        text_unknown, pct_unknown = format_import_progress(300, 0, 10, True, t)
        assert pct_unknown == -1
        assert text_unknown == "count=300"


class TestBuildImportRequest:
    def test_export_needs_target_chat_and_trims_fields(self, tmp_path):
        from core.local_history_import.models import SOURCE_EXPORT_TXT
        from core.local_history_import.ui_helpers import build_import_request

        chat = tmp_path / "chat.txt"
        chat.write_text("x", encoding="utf-8")
        req, err = build_import_request(
            SOURCE_EXPORT_TXT, f" {chat} ", "", " m ", None, False, (), " Eu "
        )
        assert req is None and err == "local_import_err_target_chat_required"

        req, err = build_import_request(
            SOURCE_EXPORT_TXT, str(chat), "", " m ",
            ("5511999990000@s.whatsapp.net", "Ana"), False, ("image",), " Eu ",
        )
        assert err is None
        assert (req.target_chat_jid, req.target_chat_name) == ("5511999990000@s.whatsapp.net", "Ana")
        assert req.media_dir == "m" and req.own_sender_name == "Eu"
        assert req.include_media is False and req.media_kinds == ()

    def test_media_kinds_kept_only_when_media_is_included(self, tmp_path):
        from core.local_history_import.models import SOURCE_IOS_FOLDER
        from core.local_history_import.ui_helpers import build_import_request

        req, err = build_import_request(
            SOURCE_IOS_FOLDER, str(tmp_path), "", "", ("ignored@s.whatsapp.net", "x"),
            True, ("image", "audio"), "",
        )
        assert err is None
        assert req.include_media is True and req.media_kinds == ("image", "audio")
        assert req.target_chat_jid == ""  # only exported chats carry a target

        req, _ = build_import_request(SOURCE_IOS_FOLDER, str(tmp_path), "", "", None, True, (), "")
        assert req.include_media is False

    def test_android_crypt15_requires_key(self, tmp_path):
        from core.local_history_import.models import SOURCE_ANDROID_BACKUP
        from core.local_history_import.ui_helpers import build_import_request

        db = tmp_path / "msgstore.db.crypt15"
        db.write_bytes(b"x")
        req, err = build_import_request(SOURCE_ANDROID_BACKUP, str(db), "", "", None, False, (), "")
        assert req is None and err == "local_import_err_key_required"


class TestIsPhoneLikeEdges:
    def test_empty_and_format_only_strings_are_not_phones(self):
        from core.utils import is_phone_like

        assert is_phone_like("") is False
        assert is_phone_like("\u202a\u202c") is False
        assert is_phone_like("0") is True
        assert is_phone_like("Ana") is False


class TestFilterUiHelpers:
    def test_build_import_request_period_and_chat_filters(self, tmp_path):
        import datetime as dt

        from core.local_history_import.models import (
            CHAT_SCOPE_ALL,
            CHAT_SCOPE_SELECTED,
            PERIOD_CUSTOM,
            PERIOD_LAST_6_MONTHS,
            SOURCE_EXPORT_TXT,
            SOURCE_IOS_FOLDER,
        )
        from core.local_history_import.ui_helpers import build_import_request

        req, err = build_import_request(
            SOURCE_IOS_FOLDER, str(tmp_path), "", "", None, False, (), "",
            period_preset=PERIOD_CUSTOM, date_from_text="", date_to_text="", date_fmt="%d/%m/%Y",
        )
        assert req is None and err == "local_import_err_custom_dates_required"

        req, err = build_import_request(
            SOURCE_IOS_FOLDER, str(tmp_path), "", "", None, False, (), "",
            period_preset=PERIOD_CUSTOM, date_from_text="20/12/2026", date_to_text="10/12/2026",
            date_fmt="%d/%m/%Y",
        )
        assert req is None and err == "local_import_err_date_range_inverted"

        req, err = build_import_request(
            SOURCE_IOS_FOLDER, str(tmp_path), "", "", None, False, (), "",
            chat_scope=CHAT_SCOPE_SELECTED, selected_chat_jids=(),
        )
        assert req is None and err == "local_import_err_no_chats_selected"

        req, err = build_import_request(
            SOURCE_IOS_FOLDER, str(tmp_path), "", "", None, True, ("audio",), "",
            period_preset=PERIOD_LAST_6_MONTHS,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999990001@s.whatsapp.net", "5511999990001@s.whatsapp.net"),
            now=dt.datetime(2026, 12, 19, 10, 0),
        )
        assert err is None
        assert req.date_from_ts > 0
        assert req.selected_chat_jids == ("5511999990001@s.whatsapp.net",)

        txt = tmp_path / "chat.txt"
        txt.write_text("hi", encoding="utf-8")
        req_txt, err_txt = build_import_request(
            SOURCE_EXPORT_TXT, str(txt), "", "", ("5511999990000@s.whatsapp.net", "Ana"), False, (), "",
            chat_scope=CHAT_SCOPE_SELECTED, selected_chat_jids=(),
        )
        assert err_txt is None
        assert req_txt.chat_scope == CHAT_SCOPE_ALL
        assert req_txt.selected_chat_jids == ()

    def test_error_and_label_formatters_use_regional_dates(self):
        import datetime as dt

        from core.local_history_import.models import SourceChatSummary
        from core.local_history_import.ui_helpers import (
            format_import_error,
            format_pick_chats_button_label,
            format_source_chat_label,
            format_validation_error,
            validate_source_for_chat_list,
        )

        t = lambda k: {
            "local_import_err_no_messages_in_period": "EMPTY",
            "local_import_err_no_messages_in_period_range": "EMPTY:{earliest}..{latest}",
            "local_import_err_no_messages_for_filters_range": "FILTERS:{earliest}..{latest}",
            "local_import_err_invalid_date": "BAD:{example}",
            "local_import_pick_chats_button_none": "PICK:0",
            "local_import_pick_chats_button_count": "PICK:{count}",
            "local_import_chats_group_tag": "grp",
            "local_import_chats_item": "{name}|{count}|{date}",
            "local_import_chats_item_group": "{name}|{group}|{count}|{date}",
        }[k]

        t1 = int(dt.datetime(2024, 3, 14, 12, 0).timestamp())
        t2 = int(dt.datetime(2026, 12, 18, 12, 0).timestamp())
        assert format_import_error(
            LocalImportError("no_messages_in_period", earliest_ts=t1, latest_ts=t2),
            t,
            date_fmt="%d/%m/%Y",
        ) == "EMPTY:14/03/2024..18/12/2026"
        assert format_import_error(LocalImportError("no_messages_in_period"), t) == "EMPTY"
        assert format_validation_error("local_import_err_invalid_date", t, date_fmt="%d/%m/%Y") == "BAD:31/12/2026"
        assert format_pick_chats_button_label(0, t) == "PICK:0"
        assert format_pick_chats_button_label(3, t) == "PICK:3"
        assert format_source_chat_label(
            SourceChatSummary("120363@g.us", "Team", True, 42, t2), t, date_fmt="%d/%m/%Y"
        ) == "Team|grp|42|18/12/2026"
        assert validate_source_for_chat_list(SOURCE_IOS_BACKUP, "", "") == "local_import_err_source_not_found"

    def test_startup_mixin_formats_empty_period_with_backup_range(self, monkeypatch, tmp_dir, fernet_key):
        boxes = []
        spoken = []

        class _FakeDlg:
            def __init__(self, *_a, **_kw):
                pass

            def update_status(self, *_a, **_kw):
                pass

            def ShowModal(self):
                import time

                deadline = time.time() + 2.0
                while not boxes and time.time() < deadline:
                    time.sleep(0.01)
                return 0

            def EndModal(self, *_a):
                pass

            def Destroy(self):
                pass

        class _Stub:
            app_name = "WinZapp"
            key = fernet_key
            i18n = types.SimpleNamespace(
                t=lambda k: {
                    "local_import_progress_starting": "start",
                    "local_import_err_no_messages_in_period_range": "RANGE:{earliest}..{latest}",
                    "date_fmt": "%d/%m/%Y",
                }.get(k, k)
            )
            speak_output = types.SimpleNamespace(output=spoken.append)
            _execute_startup_local_import = MainWindow._execute_startup_local_import

        import datetime as dt

        t1 = int(dt.datetime(2024, 3, 14, 12, 0).timestamp())
        t2 = int(dt.datetime(2026, 12, 18, 12, 0).timestamp())

        def _empty_run(*_a, **_kw):
            raise LocalImportError("no_messages_in_period", earliest_ts=t1, latest_ts=t2)

        monkeypatch.setattr(local_history_import_ui, "_LocalImportProgressDialog", _FakeDlg)
        monkeypatch.setattr(local_history_import_ui, "run_import", _empty_run)
        monkeypatch.setattr(local_history_import_ui.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
        monkeypatch.setattr(
            local_history_import_ui.wx,
            "MessageBox",
            lambda msg, *_a, **_kw: boxes.append(msg) or 0,
        )

        # Avoid hanging ShowModal waiting on boxes (run_import appends after ShowModal returns).
        _FakeDlg.ShowModal = lambda self: 0

        _Stub()._execute_startup_local_import(
            str(tmp_dir), ImportRequest(SOURCE_IOS_FOLDER, str(tmp_dir)), _Stub.i18n
        )
        assert boxes and boxes[0].startswith("RANGE:")
        assert boxes[0] == spoken[-1]


class TestChatPickerPerformanceGuards:
    def test_checklist_set_rows_batches_in_single_freeze_and_skips_redundant_checks(self):
        from core.checklist_control import ChecklistCtrl

        events = []

        class _StubList:
            def __init__(self):
                self._keys = []
                self._labels = []
                self._checked = {}
                self._loading = False

            def Freeze(self):
                events.append("freeze")

            def Thaw(self):
                events.append("thaw")

            def DeleteAllItems(self):
                self._checked.clear()

            def InsertItem(self, idx, label):
                events.append(("insert", idx, label))

            def CheckItem(self, idx, state):
                events.append(("check", idx, state))
                self._checked[idx] = bool(state)

            def IsItemChecked(self, idx):
                return bool(self._checked.get(idx, False))

            def GetClientSize(self):
                return types.SimpleNamespace(width=600)

            def SetColumnWidth(self, col, width):
                events.append(("colwidth", col, width))

        stub = _StubList()
        ChecklistCtrl.set_rows(
            stub,
            [("k1", "Row 1", False), ("k2", "Row 2", True), ("k3", "Row 3", False)],
            autosize=False,
        )
        assert events[0] == "freeze"
        assert events[-1] == "thaw"
        assert stub._loading is False
        # Only checked=True row invokes CheckItem during batch load
        assert [e for e in events if isinstance(e, tuple) and e[0] == "check"] == [
            ("check", 1, True)
        ]
        # Single O(1) column width call at the end (no LIST_AUTOSIZE loop)
        assert [e for e in events if isinstance(e, tuple) and e[0] == "colwidth"] == [
            ("colwidth", 0, 576)
        ]

        # set_checked skips items already in desired state
        events.clear()
        ChecklistCtrl.set_checked(stub, {"k2", "k3"})
        assert events == [("check", 2, True)]

    def test_chats_dialog_follows_forward_picker_pattern(self):
        from pathlib import Path

        dlg_path = Path(__file__).resolve().parents[1] / "client" / "ui" / "dialogs" / "local_history_import_chats_dialog.py"
        source = dlg_path.read_text(encoding="utf-8")
        assert "TypeAheadListBox(" in source
        assert "ChecklistCtrl" not in source
        assert "bind_debounced_search(" in source
        assert "focus_first_result(" in source
        assert "append_selected_marker(" in source
        assert "toggle_jid_selection(" in source
        assert "visible_jid_selected(" in source
        assert "FORWARD_MAX_TARGETS" not in source

    def test_chats_dialog_cancel_enter_empty_search_and_unselect_guards(self):
        from pathlib import Path

        dlg_path = Path(__file__).resolve().parents[1] / "client" / "ui" / "dialogs" / "local_history_import_chats_dialog.py"
        source = dlg_path.read_text(encoding="utf-8")
        assert "self._cancel_btn.Bind(wx.EVT_BUTTON, self._on_close)" in source
        assert "local_import_chats_no_match" in source
        assert "def get_selected_alias_map(" in source
        assert "elif not self._selected_jids:\n            self._explicitly_cleared = True" in source
        assert "elif not self._selected_jids:\n                    self._explicitly_cleared = True" in source

        enter_block = source.split("def _on_search_enter(", 1)[1].split("\n    def ", 1)[0]
        assert "self._chats_list.SetFocus()" in enter_block
        assert "self._on_ok()" not in enter_block

        parent_path = Path(__file__).resolve().parents[1] / "client" / "ui" / "dialogs" / "local_history_import_dialog.py"
        parent_source = parent_path.read_text(encoding="utf-8")
        assert "self._selected_chat_aliases = dlg.get_selected_alias_map()" in parent_source
        assert "self._selected_chat_aliases.clear()" in parent_source

    def test_format_import_progress_filtered_mode(self):
        from core.local_history_import.ui_helpers import format_import_progress

        t = lambda key: {
            "local_import_progress_filtered": "scan {percent}% match={matched}",
            "local_import_progress_filtered_media": "scan {percent}% match={matched} media={media}",
        }[key]

        text_no_media, pct1 = format_import_progress(500, 1000, 0, False, t, filtered=True, matched=12)
        assert pct1 == 50
        assert text_no_media == "scan 50% match=12"

        text_media, pct2 = format_import_progress(750, 1000, 4, True, t, filtered=True, matched=20)
        assert pct2 == 75
        assert text_media == "scan 75% match=20 media=4"



