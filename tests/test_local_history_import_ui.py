"""Pure UI helper and startup mixin tests (no visible wx windows created)."""

from __future__ import annotations

import os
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
from tests.regional_format import pin_regional_format


@pytest.fixture(autouse=True)
def _no_delete_is_left(monkeypatch):
    """The accounts here have no folder to keep a journal in; what is left in
    one is tests/test_leftover_deletes.py."""
    monkeypatch.setattr(local_history_import_ui, "finish_leftovers_before_adding_history", lambda _mw: True)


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

    def test_unnamed_chats_never_show_a_group_or_lid_id_as_a_number(self):
        from core.local_history_import.ui_helpers import (
            chat_names_from_window,
            fallback_chat_label,
        )

        t = {"unknown_group": "Unnamed group", "unknown_contact": "Unnamed contact",
             "unnamed_participant": "Unnamed participant"}.get
        assert fallback_chat_label("5511999991111@s.whatsapp.net", t) == "+5511999991111"
        assert fallback_chat_label("120363000999@g.us", t) == "Unnamed group"
        assert fallback_chat_label("123456789012345@lid", t) == "Unnamed contact"

        mw = types.SimpleNamespace(
            chats={
                "120363000999@g.us": {"name": ""},
                "123456789012345@lid": {"name": ""},
                "120363000777@g.us": {"name": ""},
            },
            contacts={},
            i18n=types.SimpleNamespace(t=t),
            # The window labels an unnamed group with its own placeholder.
            get_display_name=lambda jid: "Unnamed group" if jid == "120363000777@g.us" else "",
        )
        assert dict(chat_choices_from_window(mw)) == {
            "120363000999@g.us": "Unnamed group",
            "123456789012345@lid": "Unnamed contact",
            "120363000777@g.us": "Unnamed group",
        }
        # None of those labels is a name that may seed a backup chat's name.
        assert chat_names_from_window(mw) == {
            "120363000999@g.us": "",
            "123456789012345@lid": "",
            "120363000777@g.us": "",
        }

    def test_backup_chat_fallback_maps_a_lid_to_its_phone_and_blanks_ids(self):
        from core.local_history_import.importer import _safe_display_fallback

        lids = {"123456789012345@lid": "5511999991111@s.whatsapp.net"}
        assert _safe_display_fallback("123456789012345@lid", lids) == "+5511999991111"
        assert _safe_display_fallback("999999999999999@lid", lids) == ""
        assert _safe_display_fallback("120363000999@g.us", lids) == ""
        assert _safe_display_fallback("5511888882222@s.whatsapp.net", lids) == "+5511888882222"

    def test_unnamed_backup_chats_get_a_label_and_sort_last_by_name(self):
        from core.local_history_import.filters import CHAT_SORT_NAME, filter_and_sort_source_chats
        from core.local_history_import.models import SourceChatSummary
        from core.local_history_import.ui_helpers import format_source_chat_label

        t = lambda k: {
            "unknown_group": "Unnamed group",
            "unknown_contact": "Unnamed contact",
            "local_import_chats_group_tag": "grp",
            "local_import_chats_item": "{name}|{count}",
            "local_import_chats_item_group": "{name}|{group}|{count}",
        }[k]
        group = SourceChatSummary("120363@g.us", "", True, 3, 0)
        lid = SourceChatSummary("123456789012345@lid", "", False, 2, 0)
        named = SourceChatSummary("5511999991111@s.whatsapp.net", "Zeca", False, 1, 0)
        assert format_source_chat_label(group, t).startswith("Unnamed group|grp|3")
        assert format_source_chat_label(lid, t).startswith("Unnamed contact|2")
        ordered = filter_and_sort_source_chats([group, named, lid], "", CHAT_SORT_NAME)
        assert ordered[0] is named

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

        pin_regional_format(monkeypatch, date="%d/%m/%Y", time="%H:%M")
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

        class _FakeUndoDlg:
            def __init__(self, *_a, **_kw):
                self._closing = False

            def IsModal(self):
                return False

            def EndModal(self, _c):
                pass

            def ShowModal(self):
                return 0

            def Destroy(self):
                pass

            def update_status(self, _t, _p):
                pass

        monkeypatch.setattr(local_history_import_ui, "data_path", lambda: str(tmp_dir))
        monkeypatch.setattr(local_history_import_ui, "_LocalImportProgressDialog", _FakeUndoDlg)
        monkeypatch.setattr(local_history_import_ui.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
        monkeypatch.setattr(local_history_import_ui, "consume_pending_undo", lambda _own: "messages.db.before-import-1")
        monkeypatch.setattr(local_history_import_ui, "undo_import_from_backup", lambda _own, _f, progress_cb=None: None)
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

        class _FakeUndoDlg:
            def __init__(self, *_a, **_kw):
                self._closing = False

            def IsModal(self):
                return False

            def EndModal(self, _c):
                pass

            def ShowModal(self):
                return 0

            def Destroy(self):
                pass

            def update_status(self, _t, _p):
                pass

        monkeypatch.setattr(local_history_import_ui, "data_path", lambda: str(tmp_dir))
        monkeypatch.setattr(local_history_import_ui, "_LocalImportProgressDialog", _FakeUndoDlg)
        monkeypatch.setattr(local_history_import_ui.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
        monkeypatch.setattr(local_history_import_ui, "consume_pending_undo", lambda _own: "bad")

        def _boom(_own, _f, progress_cb=None):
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

                deadline = time.time() + 10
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


class TestLocalImportDialogBehavior:
    @staticmethod
    def _make_chats_stub(chats, *, selected=(), query="", loaded=True):
        import threading

        import wx

        from ui.dialogs.local_history_import_chats_dialog import LocalImportChatsDialog

        events = []
        spoken = []
        status_text = [""]
        focus_idx = [0 if chats else -1]

        t_map = {
            "selected": "selected",
            "unselected": "unselected",
            "all_selected": "all_selected",
            "all_unselected": "all_unselected",
            "selection_mode_on": "mode_on",
            "selection_mode_off": "mode_off",
            "local_import_chats_selected_count": "{selected}/{total}",
            "local_import_chats_no_match": "NO_MATCH:{selected}/{total}",
        }

        stub = types.SimpleNamespace(
            _mw=types.SimpleNamespace(i18n=types.SimpleNamespace(t=lambda k: t_map[k])),
            _conv_panel=None,
            _all_chats=list(chats),
            _visible_chats=list(chats),
            _selected_jids=set(selected),
            _confirmed_jids=None,
            _explicitly_cleared=False,
            _loaded_from_source=loaded,
            _cancel_event=threading.Event(),
            _search_ctrl=types.SimpleNamespace(GetValue=lambda: query),
            _sort_choice=types.SimpleNamespace(GetSelection=lambda: 0),
            _status_label=types.SimpleNamespace(
                SetLabel=lambda txt: status_text.__setitem__(0, txt),
                GetLabel=lambda: status_text[0],
            ),
            _search_debouncer=types.SimpleNamespace(
                cancel=lambda: events.append("debounce_cancel"),
                flush=lambda: events.append("debounce_flush"),
            ),
            _chats_list=types.SimpleNamespace(
                GetCount=lambda: len(stub._visible_chats),
                GetSelection=lambda: focus_idx[0],
                SetSelection=lambda idx: (focus_idx.__setitem__(0, idx), events.append(("select", idx))),
                SetFocus=lambda: events.append("list_focus"),
                Freeze=lambda: events.append("freeze"),
                Thaw=lambda: events.append("thaw"),
            ),
            EndModal=lambda code: events.append(("end_modal", code)),
            _play_selection_sound=lambda: events.append("sound"),
            _refresh_row=lambda idx: events.append(("refresh", idx)),
            _speak=lambda text, interrupt=True: spoken.append((text, interrupt)),
            _selection_mode_enabled=lambda: True,
            _selection_mode_announcement=lambda base, was, now: base,
        )
        stub._jid_at = lambda idx: LocalImportChatsDialog._jid_at(stub, idx)
        stub._selection_visible = lambda: LocalImportChatsDialog._selection_visible(stub)
        stub._selected_sort = lambda: LocalImportChatsDialog._selected_sort(stub)
        stub._update_status_label = lambda: LocalImportChatsDialog._update_status_label(stub)
        stub._render_chats = lambda: None
        stub._on_ok = lambda event=None: LocalImportChatsDialog._on_ok(stub, event)
        stub.get_selected_jids = lambda: LocalImportChatsDialog.get_selected_jids(stub)
        stub._wx = wx
        return stub, events, spoken, status_text

    def test_chats_dialog_follows_forward_picker_pattern(self, monkeypatch):
        from ui.dialogs import local_history_import_chats_dialog as mod
        from ui.dialogs.local_history_import_chats_dialog import LocalImportChatsDialog

        created = []
        bound = []

        class _Widget:
            def __init__(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs
                self.name = ""
                self.shown = True
                self.enabled = True
                created.append((type(self).__name__, self))

            def SetName(self, n):
                self.name = n

            def SetHint(self, _h):
                pass

            def SetSelection(self, _i):
                pass

            def SetLabel(self, _l):
                pass

            def SetValue(self, _v):
                pass

            def SetDefault(self):
                pass

            def Show(self, v=True):
                self.shown = bool(v)

            def Hide(self):
                self.shown = False

            def Enable(self, v=True):
                self.enabled = bool(v)

            def SetFocus(self):
                pass

            def GetValue(self):
                return ""

            def GetSelection(self):
                return 0

            def Freeze(self):
                pass

            def Thaw(self):
                pass

            def Set(self, _items):
                pass

            def Bind(self, ev, fn):
                bound.append((self, ev, fn))

        class _FakeListBox(_Widget):
            pass

        class _FakeChoice(_Widget):
            pass

        class _FakeSizer:
            def Add(self, *a, **kw):
                pass

        class _FakeDialogBase:
            def __init__(self, *a, **kw):
                pass

            def Bind(self, *a, **kw):
                pass

            def SetSizer(self, _s):
                pass

            def SetMinSize(self, _sz):
                pass

            def Fit(self):
                pass

            def Layout(self):
                pass

            def CentreOnParent(self):
                pass

        fake_wx = types.SimpleNamespace(
            Dialog=_FakeDialogBase,
            BoxSizer=lambda *_a, **_kw: _FakeSizer(),
            StaticText=_Widget,
            TextCtrl=_Widget,
            Gauge=_Widget,
            Button=_Widget,
            DEFAULT_DIALOG_STYLE=1,
            RESIZE_BORDER=2,
            VERTICAL=4,
            HORIZONTAL=8,
            LEFT=16,
            RIGHT=32,
            TOP=64,
            BOTTOM=128,
            ALL=256,
            EXPAND=512,
            ALIGN_RIGHT=1024,
            TE_PROCESS_ENTER=2048,
            TE_DONTWRAP=4096,
            LB_SINGLE=8192,
            GA_HORIZONTAL=16384,
            GA_SMOOTH=32768,
            ID_OK=5100,
            ID_CANCEL=5101,
            EVT_KEY_DOWN="EVT_KEY_DOWN",
            EVT_TEXT_ENTER="EVT_TEXT_ENTER",
            EVT_CHOICE="EVT_CHOICE",
            EVT_LISTBOX="EVT_LISTBOX",
            EVT_BUTTON="EVT_BUTTON",
            EVT_CHAR_HOOK="EVT_CHAR_HOOK",
            EVT_CLOSE="EVT_CLOSE",
        )
        monkeypatch.setattr(mod, "wx", fake_wx)
        monkeypatch.setattr(mod, "TypeAheadListBox", _FakeListBox)
        monkeypatch.setattr(mod, "TypeAheadChoice", _FakeChoice)
        monkeypatch.setattr(mod, "bind_debounced_search", lambda _c, _cb: types.SimpleNamespace(cancel=lambda: None))

        _PureChats = type(
            "_PureChats",
            (_FakeDialogBase,),
            {k: v for k, v in LocalImportChatsDialog.__dict__.items() if k not in ("__dict__", "__weakref__")},
        )
        monkeypatch.setattr(mod, "LocalImportChatsDialog", _PureChats)
        monkeypatch.setattr(mod, "super", lambda *_a: _FakeDialogBase(), raising=False)
        mw = types.SimpleNamespace(i18n=types.SimpleNamespace(t=lambda k: k), settings={})
        req = ImportRequest(SOURCE_IOS_FOLDER, "C:/dummy")
        dlg = _PureChats(None, mw, req, cached_chats=[])

        assert isinstance(dlg._chats_list, _FakeListBox)
        assert dlg._load_gauge.name == "local_import_chats_gauge_name"
        assert any(obj is dlg._cancel_btn and fn == dlg._on_close for obj, _ev, fn in bound)
        # No 5-target forwarding limit: selecting 8 chats keeps all 8.
        from core.local_history_import.models import SourceChatSummary

        many = [SourceChatSummary(f"55119999000{i}@s.whatsapp.net", f"Chat {i}", False) for i in range(8)]
        stub, _events, _spoken, _status = self._make_chats_stub(many)
        LocalImportChatsDialog._on_check_visible(stub)
        assert len(stub._selected_jids) == 8

    def test_chats_dialog_on_close_cancels_debouncer_and_worker(self):
        import wx

        from ui.dialogs.local_history_import_chats_dialog import LocalImportChatsDialog

        stub, events, _spoken, _status = self._make_chats_stub([])
        LocalImportChatsDialog._on_close(stub, None)
        assert stub._cancel_event.is_set() is True
        assert "debounce_cancel" in events
        assert ("end_modal", wx.ID_CANCEL) in events

    def test_chats_dialog_search_enter_focuses_list_or_speaks_no_match(self):
        from core.local_history_import.models import SourceChatSummary
        from ui.dialogs.local_history_import_chats_dialog import LocalImportChatsDialog

        chats = [SourceChatSummary("5511999990001@s.whatsapp.net", "Ana", False)]
        stub, events, spoken, _status = self._make_chats_stub(chats)
        LocalImportChatsDialog._on_search_enter(stub)
        assert "debounce_flush" in events
        assert ("select", 0) in events
        assert "list_focus" in events
        assert not any(isinstance(e, tuple) and e[0] == "end_modal" for e in events)
        assert spoken == []

        empty_stub, empty_events, empty_spoken, status_text = self._make_chats_stub(
            chats, query="zzz"
        )
        empty_stub._visible_chats = []
        LocalImportChatsDialog._update_status_label(empty_stub)
        assert status_text[0] == "NO_MATCH:0/1"
        LocalImportChatsDialog._on_search_enter(empty_stub)
        assert "debounce_flush" in empty_events
        assert empty_spoken == [("NO_MATCH:0/1", True)]
        assert not any(isinstance(e, tuple) and e[0] == "end_modal" for e in empty_events)

    def test_chats_dialog_search_debounced_speaks_empty_state(self):
        from core.local_history_import.models import SourceChatSummary
        from ui.dialogs.local_history_import_chats_dialog import LocalImportChatsDialog

        chats = [SourceChatSummary("5511999990001@s.whatsapp.net", "Ana", False)]
        stub, _events, spoken, status_text = self._make_chats_stub(chats, query="nope")
        stub._visible_chats = []
        LocalImportChatsDialog._on_search_debounced(stub)
        assert status_text[0] == "NO_MATCH:0/1"
        assert spoken == [("NO_MATCH:0/1", True)]

    def test_unselecting_last_item_does_not_reselect_on_ok(self):
        from core.local_history_import.models import SourceChatSummary
        from ui.dialogs.local_history_import_chats_dialog import LocalImportChatsDialog

        chats = [
            SourceChatSummary("5511999990001@s.whatsapp.net", "Ana", False),
            SourceChatSummary("5511999990002@s.whatsapp.net", "Bob", False),
        ]
        # Via _toggle_at (Ctrl+Space / Space)
        stub, _events, _spoken, _status = self._make_chats_stub(
            chats, selected={"5511999990001@s.whatsapp.net"}
        )
        assert LocalImportChatsDialog._toggle_at(stub, 0) is True
        assert stub._selected_jids == set()
        assert stub._explicitly_cleared is True
        LocalImportChatsDialog._on_ok(stub)
        assert stub._confirmed_jids == []

        # Via Ctrl+Shift+Space (toggle all visible on -> off)
        import wx

        stub2, _events2, _spoken2, _status2 = self._make_chats_stub(chats)
        key_ev = types.SimpleNamespace(
            GetKeyCode=lambda: wx.WXK_SPACE,
            ControlDown=lambda: True,
            ShiftDown=lambda: True,
            Skip=lambda: None,
        )
        LocalImportChatsDialog._on_list_key_down(stub2, key_ev)
        assert len(stub2._selected_jids) == 2
        assert stub2._explicitly_cleared is False
        LocalImportChatsDialog._on_list_key_down(stub2, key_ev)
        assert stub2._selected_jids == set()
        assert stub2._explicitly_cleared is True
        LocalImportChatsDialog._on_ok(stub2)
        assert stub2._confirmed_jids == []

    def test_alias_map_expands_request_without_inflating_canonical_selection(self, tmp_path):
        from core.local_history_import.models import CHAT_SCOPE_SELECTED, PERIOD_ALL, SourceChatSummary
        from ui.dialogs.local_history_import_chats_dialog import LocalImportChatsDialog
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        chat = SourceChatSummary(
            "5511999990001@s.whatsapp.net",
            "Ana",
            False,
            aliases=("123456@lid", "5511999990001@s.whatsapp.net"),
        )
        chats_stub, _events, _spoken, _status = self._make_chats_stub(
            [chat], selected={"5511999990001@s.whatsapp.net"}
        )
        LocalImportChatsDialog._on_ok(chats_stub)
        alias_map = LocalImportChatsDialog.get_selected_alias_map(chats_stub)
        assert alias_map == {"5511999990001@s.whatsapp.net": ("123456@lid", "5511999990001@s.whatsapp.net")}

        parent_stub = types.SimpleNamespace(
            _mw=types.SimpleNamespace(i18n=types.SimpleNamespace(t=lambda k: k)),
            _selected_source=lambda: SOURCE_IOS_FOLDER,
            _path_ctrl=types.SimpleNamespace(GetValue=lambda: str(tmp_path)),
            _secret_ctrl=types.SimpleNamespace(GetValue=lambda: ""),
            _discovered_backups=[],
            _target_chat_choice=types.SimpleNamespace(GetSelection=lambda: -1),
            _chat_choices=[],
            _include_media_check=types.SimpleNamespace(GetValue=lambda: False),
            _media_path_ctrl=types.SimpleNamespace(GetValue=lambda: ""),
            _media_kinds_list=types.SimpleNamespace(get_checked=lambda: ()),
            _own_name_ctrl=types.SimpleNamespace(GetValue=lambda: ""),
            _selected_period=lambda: PERIOD_ALL,
            _date_from_ctrl=types.SimpleNamespace(GetValue=lambda: ""),
            _date_to_ctrl=types.SimpleNamespace(GetValue=lambda: ""),
            _selected_chat_scope=lambda: CHAT_SCOPE_SELECTED,
            _selected_chat_jids={"5511999990001@s.whatsapp.net"},
            _selected_chat_aliases=alias_map,
            _date_format="%d/%m/%Y",
        )
        req, err = LocalHistoryImportDialog._build_request(parent_stub)
        assert err is None and req is not None
        assert len(parent_stub._selected_chat_jids) == 1
        assert set(req.selected_chat_jids) == {"5511999990001@s.whatsapp.net", "123456@lid"}

    def test_import_dialog_close_cancels_preview_and_ignores_late_callback(self, monkeypatch):
        import threading

        import wx

        from ui.dialogs import local_history_import_dialog as mod
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        events = []
        spoken = []
        boxes = []
        monkeypatch.setattr(mod.wx, "MessageBox", lambda msg, *_a, **_kw: boxes.append(msg) or 0)

        stub = types.SimpleNamespace(
            _mw=types.SimpleNamespace(
                app_name="WinZapp",
                speak_output=types.SimpleNamespace(output=spoken.append),
            ),
            _preview_busy=True,
            _preview_cancel_event=threading.Event(),
            _last_preview=None,
            _preview_btn=types.SimpleNamespace(Enable=lambda val: events.append(("enable", val))),
            _summary_ctrl=types.SimpleNamespace(SetValue=lambda val: events.append(("summary", val))),
            EndModal=lambda code: events.append(("end_modal", code)),
        )
        LocalHistoryImportDialog._on_close(stub, None)
        assert stub._preview_cancel_event.is_set() is True
        assert ("end_modal", wx.ID_CANCEL) in events

        events.clear()
        LocalHistoryImportDialog._finish_preview(stub, "Late error", False)
        assert stub._preview_busy is False
        assert events == []
        assert spoken == []
        assert boxes == []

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

    def test_progress_dialog_deduplicates_updates_and_ignores_closing_state(self):
        from main_window.local_history_import_ui import _LocalImportProgressDialog

        labels = []
        values = []
        pulses = []
        stub = types.SimpleNamespace(
            _closing=False,
            _last_text="",
            _last_percent=-2,
            _status=types.SimpleNamespace(SetLabel=labels.append),
            _gauge=types.SimpleNamespace(SetValue=values.append, Pulse=lambda: pulses.append(1)),
        )
        _LocalImportProgressDialog.update_status(stub, "Step 1", 10)
        _LocalImportProgressDialog.update_status(stub, "Step 1", 10)
        _LocalImportProgressDialog.update_status(stub, "Step 2", 10)
        _LocalImportProgressDialog.update_status(stub, "Step 2", -1)
        stub._closing = True
        _LocalImportProgressDialog.update_status(stub, "Step 3", 50)

        assert labels == ["Step 1", "Step 2"]
        assert values == [10]
        assert len(pulses) == 1

    def test_execute_startup_import_throttles_progress_and_skips_show_modal_when_done(
        self, monkeypatch, tmp_dir, fernet_key
    ):
        ui_updates = []
        modal_shown = [0]

        class _FakeDlg:
            def __init__(self, *_a, **_kw):
                self._closing = False

            def update_status(self, text, pct=-1):
                ui_updates.append((text, pct))

            def ShowModal(self):
                modal_shown[0] += 1
                return 0

            def IsModal(self):
                return modal_shown[0] > 0

            def EndModal(self, *_a):
                pass

            def Destroy(self):
                pass

        def _rapid_import(_own, _key, _req, progress_cb=None, cancel_check=None):
            for i in range(1000):
                progress_cb(i, 1000, 0, i)
            progress_cb(1000, 1000, 0, 1000)
            return ImportResult(1000, 0, 1, 0, 0, 0, "bkp")

        class _Stub:
            app_name = "WinZapp"
            key = fernet_key
            i18n = types.SimpleNamespace(
                t=lambda k: {
                    "local_import_progress_starting": "start",
                    "local_import_progress_detail": "{processed}/{total} ({percent}%)",
                    "local_import_done": "{messages}/{chats}/{media}",
                }.get(k, k)
            )
            speak_output = types.SimpleNamespace(output=lambda _m: None)
            _execute_startup_local_import = MainWindow._execute_startup_local_import

        monkeypatch.setattr(local_history_import_ui, "_LocalImportProgressDialog", _FakeDlg)
        monkeypatch.setattr(local_history_import_ui, "run_import", _rapid_import)
        monkeypatch.setattr(local_history_import_ui.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
        monkeypatch.setattr(local_history_import_ui.wx, "MessageBox", lambda *_a, **_kw: 0)

        _Stub()._execute_startup_local_import(
            str(tmp_dir), ImportRequest(SOURCE_IOS_FOLDER, str(tmp_dir), include_media=False), _Stub.i18n
        )
        assert len(ui_updates) <= 5
        assert ui_updates[-1][1] == 100

    @pytest.mark.parametrize("fails", [False, True])
    def test_execute_startup_import_releases_decrypted_backup_when_the_worker_ends(
        self, monkeypatch, tmp_dir, fernet_key, fails
    ):
        # The decrypted copy of the phone's WhatsApp database must not
        # outlive the import: os._exit() skips the caches' atexit hooks.
        events = []

        class _FakeDlg:
            def __init__(self, *_a, **_kw):
                self._closing = False

            def update_status(self, *_a):
                pass

            def ShowModal(self):
                return 0

            def IsModal(self):
                return False

            def EndModal(self, *_a):
                pass

            def Destroy(self):
                pass

        def _import(_own, _key, _req, progress_cb=None, cancel_check=None):
            events.append("import")
            if fails:
                raise RuntimeError("boom")
            return ImportResult(1, 0, 1, 0, 0, 0, "bkp")

        class _Stub:
            app_name = "WinZapp"
            key = fernet_key
            i18n = types.SimpleNamespace(t=lambda k: k)
            speak_output = types.SimpleNamespace(output=lambda _m: None)
            _execute_startup_local_import = MainWindow._execute_startup_local_import

        monkeypatch.setattr(local_history_import_ui, "_LocalImportProgressDialog", _FakeDlg)
        monkeypatch.setattr(local_history_import_ui, "run_import", _import)
        monkeypatch.setattr(
            local_history_import_ui, "release_decrypted_caches", lambda: events.append("release")
        )
        monkeypatch.setattr(local_history_import_ui.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
        monkeypatch.setattr(local_history_import_ui.wx, "MessageBox", lambda *_a, **_kw: 0)

        _Stub()._execute_startup_local_import(
            str(tmp_dir), ImportRequest(SOURCE_IOS_FOLDER, str(tmp_dir), include_media=False), _Stub.i18n
        )
        assert events == ["import", "release"]

    def test_import_dialog_clears_stale_summary_on_filter_and_media_changes(self):
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        summary_val = ["old unfiltered summary"]
        events = []
        stub = types.SimpleNamespace(
            _last_preview=("old_req", "old_prev"),
            _preview_busy=False,
            _summary_ctrl=types.SimpleNamespace(SetValue=lambda val: summary_val.__setitem__(0, val)),
            _include_media_check=types.SimpleNamespace(GetValue=lambda: False),
            _media_kinds_label=types.SimpleNamespace(),
            _media_kinds_list=types.SimpleNamespace(),
            _set_visible=lambda ctrls, vis, enable=None: events.append(("visible", vis)),
            _sync_filter_fields=lambda: events.append("sync_filter"),
            _sync_media_direction_enabled=lambda: events.append("sync_media_dir"),
            Layout=lambda: events.append("layout"),
            Fit=lambda: events.append("fit"),
        )
        stub._clear_stale_summary = lambda: LocalHistoryImportDialog._clear_stale_summary(stub)

        # While idle, _invalidate_preview clears both _last_preview and visible summary text.
        LocalHistoryImportDialog._invalidate_preview(stub, None)
        assert stub._last_preview is None
        assert summary_val[0] == ""

        # Toggling media kinds calls both stale-summary clearing and direction syncing.
        stub._last_preview = ("old_req", "old_prev")
        summary_val[0] = "stale"
        LocalHistoryImportDialog._on_media_kinds_changed(stub, None)
        assert stub._last_preview is None
        assert summary_val[0] == ""
        assert "sync_media_dir" in events

        # While busy, _clear_stale_summary cancels in-flight preview, hides gauge, and bumps seq.
        import threading
        stub._last_preview = ("req2", "prev2")
        stub._preview_busy = True
        stub._preview_seq = 1
        cancel_ev = threading.Event()
        stub._preview_cancel_event = cancel_ev
        stub._preview_gauge = types.SimpleNamespace(Show=lambda vis: events.append(("gauge_show", vis)))
        stub._preview_btn = types.SimpleNamespace(Enable=lambda en: events.append(("btn_enable", en)))
        summary_val[0] = "Working..."
        LocalHistoryImportDialog._clear_stale_summary(stub)
        assert stub._last_preview is None
        assert stub._preview_busy is False
        assert stub._preview_seq == 2
        assert cancel_ev.is_set()
        assert summary_val[0] == ""
        assert ("gauge_show", False) in events
        assert ("btn_enable", True) in events

        # Delayed callback from the superseded seq=1 must be ignored.
        LocalHistoryImportDialog._finish_preview(stub, "Stale result", True, req="r", preview="p", seq=1)
        assert summary_val[0] == ""
        assert stub._last_preview is None

        # Changing period/scope or toggling include_media clears stale summary when idle.
        stub._preview_busy = False
        stub._last_preview = ("req3", "prev3")
        summary_val[0] = "Stale 1"
        LocalHistoryImportDialog._on_filter_changed(stub, None)
        assert stub._last_preview is None
        assert summary_val[0] == ""

        stub._last_preview = ("req4", "prev4")
        summary_val[0] = "Stale 2"
        LocalHistoryImportDialog._sync_media_kinds_fields(stub)
        assert stub._last_preview is None
        assert summary_val[0] == ""

    def test_on_preview_moves_focus_before_disabling_button_and_close_clears_cache(self, monkeypatch):
        import threading

        from ui.dialogs import local_history_import_dialog as mod
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        order = []
        cache_cleared = []
        preview_btn = types.SimpleNamespace(
            Enable=lambda val: order.append(("btn_enable", val))
        )
        summary_ctrl = types.SimpleNamespace(
            SetValue=lambda val: order.append(("summary_val", val)),
            SetFocus=lambda: order.append("summary_focus"),
        )
        preview_gauge = types.SimpleNamespace(
            SetValue=lambda val: order.append(("gauge_val", val)),
            Show=lambda val: order.append(("gauge_show", val)),
        )
        monkeypatch.setattr(mod.wx.Window, "FindFocus", staticmethod(lambda: preview_btn))
        monkeypatch.setattr(mod, "clear_ios_extracted_db_cache", lambda: cache_cleared.append(1))
        monkeypatch.setattr(
            mod.threading,
            "Thread",
            lambda target, **kw: types.SimpleNamespace(start=lambda: order.append("thread_start")),
        )

        stub = types.SimpleNamespace(
            _preview_busy=False,
            _preview_seq=0,
            _preview_cancel_event=threading.Event(),
            _scan_cancel_event=threading.Event(),
            _last_preview_pct=-1,
            _preview_gauge=preview_gauge,
            _preview_btn=preview_btn,
            _summary_ctrl=summary_ctrl,
            _build_request=lambda: (ImportRequest(SOURCE_IOS_FOLDER, "C:/dummy"), None),
            _mw=types.SimpleNamespace(
                app_name="WinZapp",
                i18n=types.SimpleNamespace(t=lambda k: k),
                speak_output=types.SimpleNamespace(output=lambda txt: order.append(("speak", txt))),
                chats={},
                _lid_to_phone={},
            ),
            Layout=lambda: order.append("layout"),
            Fit=lambda: order.append("fit"),
            EndModal=lambda code: order.append(("end_modal", code)),
        )
        stub._cleanup_and_end_modal = lambda code: LocalHistoryImportDialog._cleanup_and_end_modal(stub, code)

        LocalHistoryImportDialog._on_preview(stub, None)
        assert ("gauge_val", 0) in order
        assert ("gauge_show", True) in order
        assert order.index(("gauge_show", True)) < order.index("thread_start")
        assert order.index("summary_focus") < order.index(("btn_enable", False))

        LocalHistoryImportDialog._on_close(stub, None)
        assert cache_cleared == [1]
        assert stub._scan_cancel_event.is_set()
        assert stub._preview_cancel_event.is_set()

    def test_preview_progress_gauge_updates_deduplicates_and_hides_on_finish(self, monkeypatch):
        import threading

        from ui.dialogs import local_history_import_dialog as mod
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        events = []
        preview_gauge = types.SimpleNamespace(
            SetValue=lambda val: events.append(("gauge_val", val)),
            Show=lambda val: events.append(("gauge_show", val)),
        )
        preview_btn = types.SimpleNamespace(Enable=lambda val: events.append(("btn_enable", val)))
        summary_ctrl = types.SimpleNamespace(SetValue=lambda val: events.append(("summary_val", val)))
        monkeypatch.setattr(mod.wx, "MessageBox", lambda *_a, **_kw: 0)

        stub = types.SimpleNamespace(
            _preview_busy=True,
            _preview_cancel_event=threading.Event(),
            _last_preview_pct=0,
            _last_preview=None,
            _preview_gauge=preview_gauge,
            _preview_btn=preview_btn,
            _summary_ctrl=summary_ctrl,
            _mw=types.SimpleNamespace(
                app_name="WinZapp",
                i18n=types.SimpleNamespace(t=lambda k: k),
                speak_output=types.SimpleNamespace(output=lambda txt: events.append(("speak", txt))),
            ),
            Layout=lambda: events.append("layout"),
            Fit=lambda: events.append("fit"),
        )

        # Clamping and deduplication
        LocalHistoryImportDialog._update_preview_progress(stub, 0)
        LocalHistoryImportDialog._update_preview_progress(stub, 42)
        LocalHistoryImportDialog._update_preview_progress(stub, 42)
        LocalHistoryImportDialog._update_preview_progress(stub, 150)
        assert [e for e in events if e[0] == "gauge_val"] == [("gauge_val", 42), ("gauge_val", 100)]

        # Cancelled or idle updates are ignored
        stub._preview_cancel_event.set()
        LocalHistoryImportDialog._update_preview_progress(stub, 55)
        assert [e for e in events if e[0] == "gauge_val"] == [("gauge_val", 42), ("gauge_val", 100)]

        # Finishing on success sets 100, hides gauge, and re-enables button
        stub._preview_cancel_event.clear()
        events.clear()
        LocalHistoryImportDialog._finish_preview(stub, "Summary ready", True, req="r", preview="p")
        assert ("gauge_val", 100) in events
        assert ("gauge_show", False) in events
        assert ("btn_enable", True) in events
        assert ("summary_val", "Summary ready") in events
        assert stub._preview_busy is False
        assert stub._last_preview == ("r", "p")

    def test_media_direction_request_and_visibility_sync(self, tmp_path):
        from core.local_history_import.models import (
            MEDIA_DIRECTION_ALL,
            MEDIA_DIRECTION_RECEIVED,
            SOURCE_IOS_FOLDER,
        )
        from core.local_history_import.ui_helpers import build_import_request
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        req, err = build_import_request(
            SOURCE_IOS_FOLDER,
            str(tmp_path),
            "",
            "",
            None,
            True,
            ("audio",),
            "",
            media_direction=MEDIA_DIRECTION_RECEIVED,
        )
        assert err is None
        assert req.media_direction == MEDIA_DIRECTION_RECEIVED

        req_off, err = build_import_request(
            SOURCE_IOS_FOLDER,
            str(tmp_path),
            "",
            "",
            None,
            False,
            ("audio",),
            "",
            media_direction=MEDIA_DIRECTION_RECEIVED,
        )
        assert err is None
        assert req_off.media_direction == MEDIA_DIRECTION_ALL

        vis_calls = []
        dir_lbl = object()
        dir_choice = object()
        kinds_lbl = object()
        kinds_list = object()
        stub = types.SimpleNamespace(
            _last_preview=None,
            _preview_busy=False,
            _summary_ctrl=types.SimpleNamespace(SetValue=lambda _v: None),
            _include_media_check=types.SimpleNamespace(GetValue=lambda: False),
            _media_kinds_label=kinds_lbl,
            _media_kinds_list=kinds_list,
            _media_direction_label=dir_lbl,
            _media_direction_choice=dir_choice,
            _set_visible=lambda ctrls, vis, enable=None: vis_calls.append((ctrls, vis)),
            Layout=lambda: None,
            Fit=lambda: None,
        )
        stub._clear_stale_summary = lambda: LocalHistoryImportDialog._clear_stale_summary(stub)
        LocalHistoryImportDialog._sync_media_kinds_fields(stub)
        assert vis_calls == [((kinds_lbl, kinds_list, dir_lbl, dir_choice), False)]

    def test_startup_progress_cancel_moves_focus_before_disabling_button(self, monkeypatch):
        import threading

        from main_window import local_history_import_ui as mod

        order = []
        cancel_btn = types.SimpleNamespace(Enable=lambda val: order.append(("btn_enable", val)))
        monkeypatch.setattr(mod.wx.Window, "FindFocus", staticmethod(lambda: cancel_btn))
        stub = types.SimpleNamespace(
            _cancel_event=threading.Event(),
            _cancel_btn=cancel_btn,
            SetFocus=lambda: order.append("dlg_focus"),
        )
        mod._LocalImportProgressDialog._on_cancel(stub, None)
        assert stub._cancel_event.is_set()
        assert order == ["dlg_focus", ("btn_enable", False)]

    def test_chats_dialog_load_gauge_monotonic_and_hides_on_finish(self, monkeypatch):
        import threading

        from ui.dialogs.local_history_import_chats_dialog import LocalImportChatsDialog

        events = []
        gauge = types.SimpleNamespace(
            SetValue=lambda val: events.append(("gauge_val", val)),
            Show=lambda val: events.append(("gauge_show", val)),
        )
        stub = types.SimpleNamespace(
            _loading=True,
            _cancel_event=threading.Event(),
            _last_load_pct=0,
            _load_gauge=gauge,
            _all_chats=[],
            _selected_jids=set(),
            _loaded_from_source=False,
            _build_row_labels=lambda: None,
            _set_controls_enabled=lambda _v: None,
            _render_chats=lambda: None,
            _update_status_label=lambda: None,
            _speak=lambda _m, interrupt=False: None,
            _search_ctrl=types.SimpleNamespace(SetFocus=lambda: None),
            _mw=types.SimpleNamespace(i18n=types.SimpleNamespace(t=lambda k: "{count}" if k == "local_import_chats_loaded" else k)),
            Layout=lambda: events.append("layout"),
        )

        # Clamping, dedup, and monotonic (30 after 50 ignored)
        LocalImportChatsDialog._update_load_progress(stub, 50)
        LocalImportChatsDialog._update_load_progress(stub, 30)
        LocalImportChatsDialog._update_load_progress(stub, 120)
        assert [e for e in events if e[0] == "gauge_val"] == [("gauge_val", 50), ("gauge_val", 100)]

        events.clear()
        LocalImportChatsDialog._finish_load(stub, [], None)
        assert ("gauge_val", 100) in events
        assert ("gauge_show", False) in events

    def test_media_direction_disabled_when_no_media_kinds_checked(self, monkeypatch):
        from ui.dialogs import local_history_import_dialog as mod
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        enabled_calls = []
        dir_lbl = types.SimpleNamespace(Enable=lambda v: enabled_calls.append(("lbl", v)))
        dir_choice = types.SimpleNamespace(Enable=lambda v: enabled_calls.append(("choice", v)))
        checked = [()]
        stub = types.SimpleNamespace(
            _include_media_check=types.SimpleNamespace(GetValue=lambda: True),
            _media_kinds_list=types.SimpleNamespace(
                get_checked=lambda: checked[0],
                SetFocus=lambda: None,
            ),
            _media_direction_label=dir_lbl,
            _media_direction_choice=dir_choice,
        )
        monkeypatch.setattr(mod.wx.Window, "FindFocus", staticmethod(lambda: None))

        LocalHistoryImportDialog._sync_media_direction_enabled(stub)
        assert enabled_calls == [("lbl", False), ("choice", False)]

        enabled_calls.clear()
        checked[0] = ("audio",)
        LocalHistoryImportDialog._sync_media_direction_enabled(stub)
        assert enabled_calls == [("lbl", True), ("choice", True)]

    def test_conversations_block_precedes_media_and_backups_subdialog_manages_focus(self, monkeypatch):
        import threading
        import wx

        from ui.dialogs import local_history_import_backups_dialog as bmod
        from ui.dialogs.local_history_import_backups_dialog import LocalImportSafetyBackupsDialog
        from ui.dialogs import local_history_import_dialog as dmod
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        # Exercise LocalHistoryImportDialog.__init__ against fake widgets (no real wx windows)
        # to verify layout order, gauge accessible name, TE_DONTWRAP summary box, and media-change hook.
        created_order = []

        class _FakeCtrl:
            def __init__(self, *args, **kwargs):
                self.label = kwargs.get("label", args[2] if len(args) > 2 else "")
                self.style = kwargs.get("style", 0)
                self.name = ""
                self.value = ""
                self.selection = 0
                self.checked = ()
                self.change_cb = None
                self.shown = True
                self.enabled = True
                created_order.append(self)

            def SetName(self, n):
                self.name = n

            def SetLabel(self, l):
                self.label = l

            def SetValue(self, v):
                self.value = v

            def GetValue(self):
                return self.value

            def SetSelection(self, i):
                self.selection = i

            def GetSelection(self):
                return self.selection

            def SetDefault(self):
                pass

            def Clear(self):
                pass

            def Append(self, _s):
                pass

            def Wrap(self, _w):
                pass

            def Show(self, v=True):
                self.shown = bool(v)

            def Hide(self):
                self.shown = False

            def Enable(self, v=True):
                self.enabled = bool(v)

            def SetFocus(self):
                pass

            def Bind(self, *_a, **_kw):
                pass

            def set_checked(self, vals):
                self.checked = tuple(vals)

            def get_checked(self):
                return self.checked

            def on_changed(self, cb):
                self.change_cb = cb

        class _FakeSizer:
            def Add(self, *a, **kw):
                pass

        class _FakeBase:
            def __init__(self, *a, **kw):
                pass

            def Bind(self, *a, **kw):
                pass

            def SetSizer(self, _s):
                pass

            def SetMinSize(self, _sz):
                pass

            def Layout(self):
                pass

            def Fit(self):
                pass

            def CentreOnParent(self):
                pass

        fake_wx = types.SimpleNamespace(
            Dialog=_FakeBase,
            BoxSizer=lambda *_a, **_kw: _FakeSizer(),
            RadioBox=_FakeCtrl,
            StaticText=_FakeCtrl,
            TextCtrl=_FakeCtrl,
            Button=_FakeCtrl,
            CheckBox=_FakeCtrl,
            Gauge=_FakeCtrl,
            Window=types.SimpleNamespace(FindFocus=staticmethod(lambda: None)),
            DEFAULT_DIALOG_STYLE=wx.DEFAULT_DIALOG_STYLE,
            RESIZE_BORDER=wx.RESIZE_BORDER,
            VERTICAL=wx.VERTICAL,
            HORIZONTAL=wx.HORIZONTAL,
            RA_SPECIFY_COLS=wx.RA_SPECIFY_COLS,
            EXPAND=wx.EXPAND,
            ALL=wx.ALL,
            LEFT=wx.LEFT,
            RIGHT=wx.RIGHT,
            TOP=wx.TOP,
            BOTTOM=wx.BOTTOM,
            ALIGN_RIGHT=wx.ALIGN_RIGHT,
            TE_DONTWRAP=wx.TE_DONTWRAP,
            TE_PASSWORD=wx.TE_PASSWORD,
            TE_MULTILINE=wx.TE_MULTILINE,
            TE_READONLY=wx.TE_READONLY,
            TE_BESTWRAP=wx.TE_BESTWRAP,
            GA_HORIZONTAL=wx.GA_HORIZONTAL,
            GA_SMOOTH=wx.GA_SMOOTH,
            ID_CANCEL=wx.ID_CANCEL,
            EVT_RADIOBOX="EVT_RADIOBOX",
            EVT_CHOICE="EVT_CHOICE",
            EVT_TEXT="EVT_TEXT",
            EVT_BUTTON="EVT_BUTTON",
            EVT_CHECKBOX="EVT_CHECKBOX",
            EVT_CHAR_HOOK="EVT_CHAR_HOOK",
            EVT_CLOSE="EVT_CLOSE",
        )
        with monkeypatch.context() as mp:
            mp.setattr(dmod, "wx", fake_wx)
            mp.setattr(dmod, "TypeAheadChoice", _FakeCtrl)
            mp.setattr(dmod, "ChecklistCtrl", _FakeCtrl)
            _PureImport = type(
                "_PureImport",
                (_FakeBase,),
                {
                    **{k: v for k, v in LocalHistoryImportDialog.__dict__.items() if k not in ("__dict__", "__weakref__")},
                    "_start_scan": lambda self: None,
                },
            )
            mp.setattr(dmod, "LocalHistoryImportDialog", _PureImport)
            mp.setattr(dmod, "super", lambda *_a: _FakeBase(), raising=False)
            mw = types.SimpleNamespace(i18n=types.SimpleNamespace(t=lambda k: k), chats={}, contacts={})
            dlg = _PureImport(None, mw)

        assert created_order.index(dlg._chat_scope_choice) < created_order.index(dlg._include_media_check)
        assert dlg._backups_btn.label == "local_import_backups_button"
        assert not hasattr(dlg, "_backups_choice")
        assert dlg._preview_gauge.name == "local_import_preview_gauge_name"
        assert dlg._media_kinds_list.change_cb == dlg._on_media_kinds_changed
        assert dlg._summary_ctrl.style & wx.TE_DONTWRAP
        assert not (dlg._summary_ctrl.style & wx.TE_BESTWRAP)

        # Emptying safety backups moves focus off disabled controls before disabling them.
        order = []
        close_btn = types.SimpleNamespace(SetFocus=lambda: order.append("close_focus"))
        delete_btn = types.SimpleNamespace(Enable=lambda v: order.append(("del_enable", v)))
        undo_btn = types.SimpleNamespace(Enable=lambda v: order.append(("undo_enable", v)))
        choice = types.SimpleNamespace(
            Freeze=lambda: order.append("freeze"),
            Thaw=lambda: order.append("thaw"),
            Clear=lambda: None,
            Append=lambda _s: None,
            SetSelection=lambda _i: None,
            Enable=lambda v: order.append(("choice_enable", v)),
        )
        monkeypatch.setattr(bmod.wx.Window, "FindFocus", staticmethod(lambda: delete_btn))
        b_stub = types.SimpleNamespace(
            _mw=types.SimpleNamespace(i18n=types.SimpleNamespace(t=lambda k: k)),
            _safety_backups=[],
            _backups_choice=choice,
            _undo_btn=undo_btn,
            _delete_backup_btn=delete_btn,
            _close_btn=close_btn,
        )
        LocalImportSafetyBackupsDialog._apply_safety_backups(b_stub, [])
        assert order.index("close_focus") < order.index(("del_enable", False))
        assert order.index("freeze") < order.index("thaw") < order.index("close_focus")
        assert ("undo_enable", False) in order
        assert ("choice_enable", False) in order

        # _on_manage_backups triggers single-step automatic restart when undo is queued.
        main_events = []

        class _FakeBackupsDlg:
            def __init__(self, parent, mw, backups):
                self.undo_queued = True

            def ShowModal(self):
                return 0

            def get_safety_backups(self):
                return []

            def Destroy(self):
                main_events.append("destroy")

        monkeypatch.setattr(dmod, "LocalImportSafetyBackupsDialog", _FakeBackupsDlg)
        monkeypatch.setattr(dmod, "clear_ios_extracted_db_cache", lambda: main_events.append("cache_clear"))
        monkeypatch.setattr(dmod, "arrange_local_import_restart", lambda: main_events.append("auto_restart") or True)
        monkeypatch.setattr(dmod.wx, "CallAfter", lambda fn, *a, **kw: main_events.append("call_after") or fn(*a, **kw))
        m_stub = types.SimpleNamespace(
            _mw=types.SimpleNamespace(
                app_name="WinZapp",
                i18n=types.SimpleNamespace(t=lambda k: k),
                real_exit=lambda: main_events.append("real_exit"),
            ),
            _safety_backups=[],
            _scan_cancel_event=threading.Event(),
            _preview_cancel_event=threading.Event(),
            _preview_busy=False,
            exit_requested=False,
            _backups_btn=types.SimpleNamespace(IsShown=lambda: True, SetFocus=lambda: main_events.append("btn_focus")),
            EndModal=lambda code: main_events.append(("end_modal", code)),
        )
        LocalHistoryImportDialog._on_manage_backups(m_stub, None)
        assert "destroy" in main_events
        assert "auto_restart" in main_events
        assert "cache_clear" in main_events
        assert "call_after" in main_events
        assert "real_exit" in main_events
        assert m_stub.exit_requested is True

    def test_start_import_uses_single_confirmation_and_auto_restart(self, monkeypatch):
        import threading
        import wx

        from ui.dialogs import advanced_tab as amod
        from ui.dialogs import local_history_import_dialog as dmod
        from ui.dialogs import settings_pages as smod
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        boxes = []
        events = []
        req = ImportRequest(SOURCE_IOS_FOLDER, "C:/dummy")

        monkeypatch.setattr(dmod.wx, "MessageBox", lambda msg, *_a, **_kw: boxes.append(msg) or wx.YES)
        monkeypatch.setattr(dmod.wx, "CallAfter", lambda fn, *a, **kw: events.append("call_after") or fn(*a, **kw))
        monkeypatch.setattr(dmod, "data_path", lambda *a: "C:/own")
        monkeypatch.setattr(dmod, "request_pending_import", lambda own, key, r: events.append(("queued", r)))
        monkeypatch.setattr(dmod, "arrange_local_import_restart", lambda: events.append("auto_restart") or True)
        monkeypatch.setattr(dmod, "clear_ios_extracted_db_cache", lambda: events.append("cache_clear"))

        parent_dialog = types.SimpleNamespace(Hide=lambda: events.append("parent_hide"))
        stub = types.SimpleNamespace(
            _mw=types.SimpleNamespace(
                app_name="WinZapp",
                key=b"k",
                i18n=types.SimpleNamespace(t=lambda k: k),
                real_exit=lambda: events.append("real_exit"),
            ),
            _last_preview=None,
            _scan_cancel_event=threading.Event(),
            _preview_cancel_event=threading.Event(),
            _preview_busy=False,
            exit_requested=False,
            _build_request=lambda: (req, None),
            GetParent=lambda: parent_dialog,
            EndModal=lambda code: events.append(("end_modal", code)),
        )
        LocalHistoryImportDialog._on_start_import(stub, None)
        assert boxes == ["local_import_start_confirm"]
        assert ("queued", req) in events
        assert "auto_restart" in events
        assert "parent_hide" not in events
        assert "call_after" in events
        assert "real_exit" in events
        assert stub.exit_requested is True

        # Fallback when auto-restart is unavailable asks local_import_restart_now.
        boxes.clear()
        events.clear()
        stub.exit_requested = False
        monkeypatch.setattr(dmod, "arrange_local_import_restart", lambda: False)
        LocalHistoryImportDialog._finish_and_restart_for_pending(stub)
        assert boxes == ["local_import_restart_now"]
        assert "call_after" in events
        assert "real_exit" in events
        assert stub.exit_requested is True

        # Enclosing modal SettingsDialog unwinds cleanly after child Destroy().
        unwind_order = []

        class _FakeOwner(wx.Dialog):
            def __init__(self):
                pass

            def IsModal(self):
                return True

            def EndModal(self, code):
                unwind_order.append(("owner_end_modal", code))

        class _FakeImportDlg:
            def __init__(self, owner, mw):
                self.exit_requested = False

            def ShowModal(self):
                unwind_order.append("child_show")
                self.exit_requested = True
                return wx.ID_OK

            def Destroy(self):
                unwind_order.append("child_destroy")

        owner = _FakeOwner()
        monkeypatch.setattr(smod, "dialog_owner", lambda _page: owner)
        monkeypatch.setattr(dmod, "LocalHistoryImportDialog", _FakeImportDlg)
        tab_stub = types.SimpleNamespace(main_window=object())
        amod.AdvancedTabMixin._on_import_local_history(tab_stub, None)
        assert unwind_order == ["child_show", "child_destroy", ("owner_end_modal", wx.ID_CANCEL)]

    def test_startup_undo_uses_progress_dialog_and_early_hook_runs_only_when_queued(self, monkeypatch):
        from core.local_history_import.models import ImportResult
        from main_window import local_history_import_ui as umod
        from main_window.local_history_import_ui import LocalHistoryImportMixin

        # 1) Early hook is a no-op when nothing is pending, apart from the
        #    background sweep of decrypted backups a hard kill left behind.
        ran = []
        swept = []
        monkeypatch.setattr(umod, "sweep_leftover_decrypted_dirs_in_background", lambda: swept.append(1))
        monkeypatch.setattr(umod, "data_path", lambda *a: "C:/own")
        monkeypatch.setattr(umod, "has_pending_undo", lambda _p: False)
        monkeypatch.setattr(umod, "has_pending_import", lambda _p: False)
        mw_stub = types.SimpleNamespace(
            app_name="WinZapp",
            key=None,
            i18n=types.SimpleNamespace(t=lambda k: k),
            speak_output=types.SimpleNamespace(output=lambda txt: ran.append(("speak", txt))),
            generate_secret_key=lambda: ran.append("gen_key"),
            retrieve_secret_key=lambda: b"k",
            _run_local_history_import_at_startup=lambda: ran.append("run_startup"),
        )
        LocalHistoryImportMixin._run_pending_local_import_early(mw_stub)
        assert ran == []
        assert swept == [1]

        # 2) Early hook initializes key and runs startup flow when undo is pending.
        monkeypatch.setattr(umod, "has_pending_undo", lambda _p: True)
        monkeypatch.setattr(umod.os, "makedirs", lambda *_a, **_kw: None)
        LocalHistoryImportMixin._run_pending_local_import_early(mw_stub)
        assert "gen_key" in ran and "run_startup" in ran

        # 3) _apply_local_import_undo drives the non-cancellable progress dialog and speaks completion.
        undo_events = []

        class _FakeProgressDlg:
            def __init__(self, parent, mw, cancel_event=None, **kw):
                self._closing = False
                undo_events.append(("dlg_init", kw.get("cancellable"), kw.get("gauge_name")))

            def IsModal(self):
                return True

            def EndModal(self, code):
                undo_events.append(("end_modal", code))

            def ShowModal(self):
                undo_events.append("show_modal")
                return 0

            def Destroy(self):
                undo_events.append("destroy")

            def update_status(self, text, pct):
                undo_events.append(("status", pct))

        def _fake_undo(_own, _fname, progress_cb=None):
            if progress_cb:
                progress_cb(0)
                progress_cb(50)
                progress_cb(100)

        monkeypatch.setattr(umod, "_LocalImportProgressDialog", _FakeProgressDlg)
        monkeypatch.setattr(umod, "undo_import_from_backup", _fake_undo)
        monkeypatch.setattr(umod.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
        monkeypatch.setattr(umod.wx, "MessageBox", lambda msg, *_a, **_kw: undo_events.append(("msgbox", msg)))
        LocalHistoryImportMixin._apply_local_import_undo(mw_stub, "C:/own", "messages.db.before-import-1", mw_stub.i18n)
        assert ("dlg_init", False, "local_import_undo_gauge_name") in undo_events
        assert ("status", 0) in undo_events and ("status", 100) in undo_events
        assert ("msgbox", "local_import_undo_done") in undo_events
        assert "destroy" in undo_events

        # 4) Media-only completion uses local_import_done_media_only instead of "0 messages added".
        msgboxes = []
        monkeypatch.setattr(umod.wx, "MessageBox", lambda msg, *_a, **_kw: msgboxes.append(msg))
        monkeypatch.setattr(
            umod,
            "run_import",
            lambda *_a, **_kw: ImportResult(
                added_messages=0,
                skipped_messages=10,
                added_chats=0,
                added_contacts=0,
                copied_media=4,
                skipped_media=0,
                backup_filename="messages.db.before-import-1",
            ),
        )
        req = ImportRequest(SOURCE_IOS_FOLDER, "C:/dummy")
        i18n = types.SimpleNamespace(
            t=lambda k: "media_only:{media}" if k == "local_import_done_media_only" else k
        )
        LocalHistoryImportMixin._execute_startup_local_import(mw_stub, "C:/own", req, i18n)
        assert msgboxes == ["media_only:4"]

        # 5) Nothing-new completion explains how many messages were already in WinZapp.
        msgboxes.clear()
        monkeypatch.setattr(
            umod,
            "run_import",
            lambda *_a, **_kw: ImportResult(
                added_messages=0,
                skipped_messages=741,
                added_chats=0,
                added_contacts=0,
                copied_media=0,
                skipped_media=0,
                backup_filename="messages.db.before-import-2",
            ),
        )
        i18n_none = types.SimpleNamespace(
            t=lambda k: "nothing_new:{skipped}" if k == "local_import_done_nothing_new" else k
        )
        LocalHistoryImportMixin._execute_startup_local_import(mw_stub, "C:/own", req, i18n_none)
        assert msgboxes == ["nothing_new:741"]

    def test_txt_media_direction_requires_own_sender_name_and_focuses_field(self, tmp_path):
        from core.local_history_import.models import MEDIA_DIRECTION_SENT, SOURCE_EXPORT_TXT
        from core.local_history_import.ui_helpers import build_import_request
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog

        txt = tmp_path / "chat.txt"
        txt.write_text("[01/01/2025, 10:00] Ana: oi\n", encoding="utf-8")

        req, err = build_import_request(
            SOURCE_EXPORT_TXT,
            str(txt),
            "",
            "",
            ("5511999990001@s.whatsapp.net", "Ana"),
            True,
            ("image",),
            "",
            media_direction=MEDIA_DIRECTION_SENT,
        )
        assert req is None
        assert err == "local_import_err_own_name_required_for_direction"

        # Supplying own_sender_name succeeds cleanly.
        req2, err2 = build_import_request(
            SOURCE_EXPORT_TXT,
            str(txt),
            "",
            "",
            ("5511999990001@s.whatsapp.net", "Ana"),
            True,
            ("image",),
            "Gustavo",
            media_direction=MEDIA_DIRECTION_SENT,
        )
        assert err2 is None and req2 is not None and req2.own_sender_name == "Gustavo"

        # Validation error focuses _own_name_ctrl.
        focused = []
        ctrl = types.SimpleNamespace(
            IsShown=lambda: True,
            IsEnabled=lambda: True,
            SetFocus=lambda: focused.append("own_name"),
        )
        stub = types.SimpleNamespace(_own_name_ctrl=ctrl)
        LocalHistoryImportDialog._focus_validation_error(stub, "local_import_err_own_name_required_for_direction")
        assert focused == ["own_name"]





class TestImportWaitsForAMerge:
    """A merge of another copy only brings over messages newer than the
    newest one both copies hold. An import that ran first could move that
    point forward and keep the other copy's older messages out, so the import
    waits whenever a merge may run at this start."""

    def _stub(self, ran):
        return types.SimpleNamespace(
            key=b"k",
            i18n=types.SimpleNamespace(t=lambda k: k),
            _run_local_history_import_at_startup=lambda: ran.append("import"),
            _run_local_import_undo_at_startup=lambda: ran.append("undo"),
        )

    def _patch(self, monkeypatch, *, merge_due):
        from main_window import local_history_import_ui as umod

        monkeypatch.setattr(umod, "sweep_leftover_decrypted_dirs_in_background", lambda: None)
        monkeypatch.setattr(umod, "data_path", lambda *a: "C:/own")
        monkeypatch.setattr(umod, "has_pending_undo", lambda _p: True)
        monkeypatch.setattr(umod, "has_pending_import", lambda _p: True)
        monkeypatch.setattr(umod.os, "makedirs", lambda *_a, **_kw: None)
        monkeypatch.setattr(umod, "merge_may_run_at_startup", lambda _own: merge_due)

    def test_the_early_import_waits_when_a_merge_may_run(self, monkeypatch):
        from main_window.local_history_import_ui import LocalHistoryImportMixin

        ran = []
        self._patch(monkeypatch, merge_due=True)
        LocalHistoryImportMixin._run_pending_local_import_early(self._stub(ran))
        assert ran == ["undo"]

    def test_without_a_merge_the_import_runs_early(self, monkeypatch):
        from main_window.local_history_import_ui import LocalHistoryImportMixin

        ran = []
        self._patch(monkeypatch, merge_due=False)
        LocalHistoryImportMixin._run_pending_local_import_early(self._stub(ran))
        assert ran == ["import"]

    def test_a_requested_merge_or_a_copied_account_counts(self, tmp_path):
        from core import account_merge
        from main_window.local_history_import_ui import merge_may_run_at_startup

        own = str(tmp_path / "own")
        os.makedirs(own)
        assert merge_may_run_at_startup(own) is False
        account_merge.remember_origin(own, str(tmp_path / "installed"))
        assert merge_may_run_at_startup(own) is True
        os.remove(os.path.join(own, account_merge.COPIED_FROM_NAME))
        account_merge.request_merge(own, str(tmp_path / "other"))
        assert merge_may_run_at_startup(own) is True

    def test_prepare_sync_merges_before_it_imports(self):
        import inspect

        from main_window.sync import SyncMixin

        source = inspect.getsource(SyncMixin.prepare_sync)
        assert source.index("_merge_other_copy_at_startup()") < source.index(
            "_run_local_history_import_at_startup()"
        )

    def test_why_an_import_first_would_lose_the_other_copys_older_messages(self, tmp_path):
        import sqlite3

        from core import account_merge as merge
        from core.database import _SCHEMA_SQL

        def _account(folder, messages):
            os.makedirs(folder)
            with open(os.path.join(folder, merge.KEY_NAME), "wb") as handle:
                handle.write(b"k" * 44)
            conn = sqlite3.connect(os.path.join(folder, merge.DB_NAME))
            conn.executescript(_SCHEMA_SQL)
            for msg_id, jid, ts in messages:
                conn.execute(
                    "INSERT INTO messages (message_id, remote_jid, message_json, timestamp) "
                    "VALUES (?, ?, ?, ?)", (msg_id, jid, "enc", ts))
            conn.commit()
            conn.close()
            return folder

        def _ids(folder):
            conn = sqlite3.connect(os.path.join(folder, merge.DB_NAME))
            try:
                return {r[0] for r in conn.execute("SELECT message_id FROM messages")}
            finally:
                conn.close()

        other = _account(str(tmp_path / "other"), [("a", "x@s", 1), ("b", "y@s", 2), ("c", "x@s", 3)])
        # Imported first: "c" (newer than "b") makes the copies agree up to 3.
        imported_first = _account(str(tmp_path / "first"), [("a", "x@s", 1), ("c", "x@s", 3)])
        merge.merge_account_data(other, imported_first)
        assert "b" not in _ids(imported_first)

        merged_first = _account(str(tmp_path / "merged"), [("a", "x@s", 1)])
        merge.merge_account_data(other, merged_first)
        assert _ids(merged_first) == {"a", "b", "c"}
