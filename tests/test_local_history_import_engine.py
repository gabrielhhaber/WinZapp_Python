"""Engine tests for JID normalization, atomic DB import, media protection, undo, and encrypted queue."""

from __future__ import annotations

import errno
import json
import os
import sqlite3

import pytest
from cryptography.fernet import Fernet

from core.database import DatabaseManager
from core.local_history_import import (
    BACKUP_PREFIX,
    CHAT_SCOPE_GROUPS,
    CHAT_SCOPE_PRIVATE,
    CHAT_SCOPE_SELECTED,
    ImportRequest,
    LocalImportError,
    MEDIA_KIND_AUDIO,
    MEDIA_KIND_IMAGE,
    SOURCE_IOS_FOLDER,
    consume_pending_import,
    consume_pending_undo,
    delete_safety_backup,
    has_pending_import,
    list_safety_backups,
    list_source_chats,
    preview_import,
    request_pending_import,
    request_pending_undo,
    run_import,
    undo_import_from_backup,
)
from core.local_history_import.ios_reader import APPLE_CORE_DATA_EPOCH
from core.local_history_import.jid_normalize import normalize_jid, resolve_chat_jid


def _make_ios_fixture(root) -> str:
    folder = root / "ios_export"
    media_dir = folder / "Media"
    media_dir.mkdir(parents=True)
    (media_dir / "voice.opus").write_bytes(b"voice-bytes")
    (media_dir / "blocked.jpg").write_bytes(b"blocked-bytes")

    conn = sqlite3.connect(folder / "ChatStorage.sqlite")
    conn.executescript("""
        CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
        CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INTEGER, ZMOVIEDURATION INTEGER);
        CREATE TABLE ZWAMESSAGE (
            Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
            ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL, ZSTARRED INTEGER, ZMEDIAITEM INTEGER
        );
    """)
    conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511988887777@s.whatsapp.net', 'Ana', 0)")
    conn.execute("INSERT INTO ZWACHATSESSION VALUES (2, '551177776666@s.whatsapp.net', 'Pedro', 0)")
    conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (10, 'Media/voice.opus', 'Audio', 11, 3)")
    conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (11, 'Media/blocked.jpg', 'Photo', 13, 0)")

    t1 = 1_650_000_000 - APPLE_CORE_DATA_EPOCH
    t2 = 1_700_000_000 - APPLE_CORE_DATA_EPOCH
    conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'EXISTING-ID', 0, 0, 'Old version', ?, 0, NULL)", (t1,))
    conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 1, 'NEW-VOICE', 0, 3, '', ?, 0, 10)", (t1 + 60,))
    conn.execute("INSERT INTO ZWAMESSAGE VALUES (3, 1, 'BLOCKED-PIC', 0, 1, 'Blocked', ?, 0, 11)", (t1 + 120,))
    conn.execute("INSERT INTO ZWAMESSAGE VALUES (4, 2, 'PEDRO-1', 1, 0, 'Hi Pedro', ?, 1, NULL)", (t2,))
    conn.commit()
    conn.close()
    return str(folder)


class TestJidNormalization:
    def test_normalizes_c_us_device_suffix_and_ignores_broadcast(self):
        assert normalize_jid("5511999991111:12@c.us") == "5511999991111@s.whatsapp.net"
        assert normalize_jid("status@broadcast") == ""
        assert normalize_jid("12345@newsletter") == ""
        assert normalize_jid("120363000111@g.us") == "120363000111@g.us"

    def test_resolves_lid_and_brazilian_8_9_digit_variant(self):
        existing = {"5511999998888@s.whatsapp.net"}
        lids = {"12345@lid": "5511999998888@s.whatsapp.net"}
        assert resolve_chat_jid("12345@lid", existing, lids) == "5511999998888@s.whatsapp.net"
        # Missing 9th digit resolves to existing 9-digit chat
        assert resolve_chat_jid("551199998888@s.whatsapp.net", existing, {}) == "5511999998888@s.whatsapp.net"


class TestImportEngine:
    async def test_run_import_preserves_existing_decrypts_cleanly_and_undoes(self, tmp_dir, fernet_key):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        db_path = str(own_dir / "messages.db")

        # Seed existing WinZapp DB with 1 chat (unread=3) and 1 edited message
        async with DatabaseManager(db_path, fernet_key) as db:
            await db.upsert_chat("5511988887777@s.whatsapp.net", {
                "remoteJid": "5511988887777@s.whatsapp.net",
                "name": "Ana Live",
                "unreadCount": 3,
                "t": 1710000000,
                "lastMessage": {"conversation": "Latest"},
            })
            await db.insert_message("5511988887777@s.whatsapp.net", {
                "key": {"remoteJid": "5511988887777@s.whatsapp.net", "id": "EXISTING-ID", "fromMe": False},
                "message": {"conversation": "Edited locally in WinZapp"},
                "messageType": "conversation",
                "messageTimestamp": 1650000000,
            })

        # Mark BLOCKED-PIC as cleaned in media_cleaned.json so it is NOT restored
        (own_dir / "media_cleaned.json").write_text(
            json.dumps({"ids": ["BLOCKED-PIC"]}), encoding="utf-8"
        )

        ios_folder = _make_ios_fixture(tmp_dir)
        req = ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=ios_folder, include_media=True)

        preview = preview_import(req, existing_chats={"5511988887777@s.whatsapp.net"})
        assert preview.chat_count == 2
        assert preview.message_count == 4
        assert preview.media_count == 2

        result = run_import(str(own_dir), fernet_key, req)
        assert result.added_messages == 3
        assert result.skipped_messages == 1
        assert result.added_chats == 1
        assert result.copied_media == 1
        assert result.backup_filename.startswith(BACKUP_PREFIX)

        # Verify DatabaseManager reads every imported row + encrypted voice note
        async with DatabaseManager(db_path, fernet_key) as db:
            ana_msgs = await db.get_messages("5511988887777@s.whatsapp.net", limit=20)
            by_id = {m["key"]["id"]: m for m in ana_msgs}
            assert by_id["EXISTING-ID"]["message"]["conversation"] == "Edited locally in WinZapp"
            assert "NEW-VOICE" in by_id
            assert by_id["NEW-VOICE"]["message"]["audioMessage"]["ptt"] is True
            pedro_msgs = await db.get_messages("551177776666@s.whatsapp.net", limit=20)
            assert len(pedro_msgs) == 1
            assert pedro_msgs[0]["starred"] is True
            chats = await db.get_chats()
            assert chats["5511988887777@s.whatsapp.net"]["unreadCount"] == 3
            assert chats["551177776666@s.whatsapp.net"]["unreadCount"] == 0

        voice_file = own_dir / "voice_messages" / "NEW-VOICE.msv"
        assert voice_file.is_file()
        assert Fernet(fernet_key).decrypt(voice_file.read_bytes()) == b"voice-bytes"
        assert not (own_dir / "media" / "BLOCKED-PIC.wzmedia").exists()

        # Undo restores original pre-import DB state and deletes the backup
        backups = list_safety_backups(str(own_dir))
        assert len(backups) == 1
        undo_import_from_backup(str(own_dir), backups[0].filename)
        assert list_safety_backups(str(own_dir)) == []
        async with DatabaseManager(db_path, fernet_key) as db:
            chats = await db.get_chats()
            assert "551177776666@s.whatsapp.net" not in chats

    async def test_cancel_rolls_back_db_media_and_safety_backup(self, tmp_dir, fernet_key):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        db_path = str(own_dir / "messages.db")
        async with DatabaseManager(db_path, fernet_key):
            pass

        ios_folder = _make_ios_fixture(tmp_dir)
        req = ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=ios_folder, include_media=True)
        calls = [0]

        def cancel_after_one() -> bool:
            calls[0] += 1
            return calls[0] > 2

        with pytest.raises(LocalImportError) as exc:
            run_import(str(own_dir), fernet_key, req, cancel_check=cancel_after_one)
        assert exc.value.code == "cancelled"
        assert list_safety_backups(str(own_dir)) == []
        assert not (own_dir / "voice_messages" / "NEW-VOICE.msv").exists()

    def test_pending_import_encrypts_secret_and_deletes_on_consume(self, tmp_dir, fernet_key):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        secret = "super-secret-backup-password"
        req = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER,
            source_path="C:/dummy",
            media_kinds=(MEDIA_KIND_AUDIO, MEDIA_KIND_IMAGE),
            secret=secret,
        )
        request_pending_import(str(own_dir), fernet_key, req)
        assert has_pending_import(str(own_dir)) is True

        raw_blob = (own_dir / "pending_local_import.enc").read_bytes()
        assert secret.encode("utf-8") not in raw_blob

        loaded = consume_pending_import(str(own_dir), fernet_key)
        assert loaded == req
        assert has_pending_import(str(own_dir)) is False

    async def test_media_kinds_filters_preview_and_import_files(self, tmp_dir, fernet_key):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        db_path = str(own_dir / "messages.db")
        async with DatabaseManager(db_path, fernet_key):
            pass

        ios_folder = _make_ios_fixture(tmp_dir)
        req_audio_only = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER,
            source_path=ios_folder,
            include_media=True,
            media_kinds=(MEDIA_KIND_AUDIO,),
        )
        preview = preview_import(req_audio_only)
        assert preview.message_count == 4
        assert preview.media_count == 1

        res = run_import(str(own_dir), fernet_key, req_audio_only)
        assert res.added_messages == 4
        assert res.copied_media == 1
        assert (own_dir / "voice_messages" / "NEW-VOICE.msv").is_file()
        assert not (own_dir / "media" / "BLOCKED-PIC.wzmedia").exists()

    def test_delete_safety_backup_and_reject_traversal(self, tmp_dir):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        bfile = own_dir / f"{BACKUP_PREFIX}1700000000"
        bfile.write_bytes(b"123456")
        other = tmp_dir / "outside.txt"
        other.write_bytes(b"keep")

        with pytest.raises(LocalImportError):
            delete_safety_backup(str(own_dir), "../outside.txt")
        assert other.is_file()

        freed = delete_safety_backup(str(own_dir), bfile.name)
        assert freed == 6
        assert not bfile.exists()

    def test_pending_undo_round_trip(self, tmp_dir):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        bfile = own_dir / f"{BACKUP_PREFIX}1700000001"
        bfile.write_bytes(b"db")
        request_pending_undo(str(own_dir), bfile.name)
        assert consume_pending_undo(str(own_dir)) == bfile.name
        assert consume_pending_undo(str(own_dir)) is None

    async def test_no_space_during_media_write_rolls_back_and_cleans_tmp(
        self, monkeypatch, tmp_dir, fernet_key
    ):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        db_path = str(own_dir / "messages.db")
        async with DatabaseManager(db_path, fernet_key):
            pass

        folder = tmp_dir / "ios_export_enospc"
        media_dir = folder / "Media"
        media_dir.mkdir(parents=True)
        (media_dir / "voice1.opus").write_bytes(b"first-voice")
        (media_dir / "voice2.opus").write_bytes(b"second-voice")

        conn = sqlite3.connect(folder / "ChatStorage.sqlite")
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INTEGER, ZMOVIEDURATION INTEGER);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL, ZSTARRED INTEGER, ZMEDIAITEM INTEGER
            );
        """)
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511988887777@s.whatsapp.net', 'Ana', 0)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (10, 'Media/voice1.opus', 'Audio 1', 11, 2)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (11, 'Media/voice2.opus', 'Audio 2', 12, 2)")
        t1 = 1_650_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'VOICE-1', 0, 3, '', ?, 0, 10)", (t1,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 1, 'VOICE-2', 0, 3, '', ?, 0, 11)", (t1 + 10,))
        conn.commit()
        conn.close()

        import core.local_history_import.importer as importer_mod

        real_open = open
        write_calls = [0]

        def failing_open(file, mode="r", *args, **kwargs):
            handle = real_open(file, mode, *args, **kwargs)
            if str(file).endswith(".msv.tmp") and "w" in mode:
                write_calls[0] += 1
                if write_calls[0] >= 2:
                    class _FullDiskStream:
                        def __enter__(self):
                            return self

                        def __exit__(self, *_a):
                            handle.close()

                        def write(self, _data):
                            raise OSError(errno.ENOSPC, "No space left on device")

                    return _FullDiskStream()
            return handle

        monkeypatch.setattr("builtins.open", failing_open)
        req = ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=str(folder), include_media=True)
        with pytest.raises(LocalImportError) as exc:
            run_import(str(own_dir), fernet_key, req)
        assert exc.value.code == "no_space"
        assert list_safety_backups(str(own_dir)) == []
        assert not (own_dir / "voice_messages" / "VOICE-1.msv").exists()
        assert not any(own_dir.rglob("*.tmp"))

    async def test_no_space_during_backup_maps_to_no_space_and_cleans_tmp(
        self, monkeypatch, tmp_dir, fernet_key
    ):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        db_path = str(own_dir / "messages.db")
        async with DatabaseManager(db_path, fernet_key):
            pass

        ios_folder = _make_ios_fixture(tmp_dir)
        req = ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=ios_folder, include_media=False)

        import core.local_history_import.importer as importer_mod

        def _full_backup(_src: str, target: str) -> None:
            tmp = target + ".tmp"
            with open(tmp, "wb") as stream:
                stream.write(b"partial")
            try:
                raise OSError(errno.ENOSPC, "No space left on device")
            except Exception:
                importer_mod._safe_unlink(tmp)
                raise

        monkeypatch.setattr(importer_mod, "_backup_sqlite_db", _full_backup)
        with pytest.raises(LocalImportError) as exc:
            run_import(str(own_dir), fernet_key, req)
        assert exc.value.code == "no_space"
        assert list_safety_backups(str(own_dir)) == []
        assert not any(own_dir.rglob("*.tmp"))

    async def test_preview_reports_space_and_low_disk_warning(self, monkeypatch, tmp_dir, fernet_key):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        async with DatabaseManager(str(own_dir / "messages.db"), fernet_key):
            pass

        ios_folder = _make_ios_fixture(tmp_dir)
        req = ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=ios_folder, include_media=True)

        import core.local_history_import.importer as importer_mod

        monkeypatch.setattr(importer_mod, "available_disk_bytes", lambda _p: 1024)
        preview = preview_import(req, own_dir=str(own_dir))
        assert preview.estimated_bytes > 1024
        assert preview.available_bytes == 1024
        assert "low_disk_space" in preview.warnings

    async def test_import_strips_ios_bidi_phone_from_chats_contacts_and_messages(
        self, tmp_dir, fernet_key
    ):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        db_path = str(own_dir / "messages.db")
        async with DatabaseManager(db_path, fernet_key):
            pass

        folder = tmp_dir / "ios_bidi_engine"
        folder.mkdir()
        conn = sqlite3.connect(folder / "ChatStorage.sqlite")
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAPROFILEPUSHNAME (ZJID TEXT, ZPUSHNAME TEXT);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL, ZSTARRED INTEGER
            );
        """)
        bidi_phone_1 = "\u202a+55\u00a011\u00a099999\u20119999\u202c"
        bidi_phone_2 = "\u202a+33\u00a06\u00a012\u00a034\u00a056\u00a078\u202c"
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511999999999@s.whatsapp.net', ?, 0)", (bidi_phone_1,))
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (2, '33612345678@s.whatsapp.net', ?, 0)", (bidi_phone_2,))
        conn.execute("INSERT INTO ZWAPROFILEPUSHNAME VALUES ('5511999999999@s.whatsapp.net', 'Carlos')")
        t1 = 1_700_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'BIDI-1', 0, 0, 'Oi', ?, 0)", (t1,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 2, 'BIDI-2', 0, 0, 'Salut', ?, 0)", (t1 + 5,))
        conn.commit()
        conn.close()

        req = ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=str(folder), include_media=False)
        res = run_import(str(own_dir), fernet_key, req)
        assert res.added_messages == 2
        assert res.added_contacts == 1

        async with DatabaseManager(db_path, fernet_key) as db:
            chats = await db.get_chats()
            assert chats["5511999999999@s.whatsapp.net"]["name"] == ""
            assert chats["5511999999999@s.whatsapp.net"]["pushName"] == "Carlos"
            assert chats["33612345678@s.whatsapp.net"]["name"] == ""
            assert chats["33612345678@s.whatsapp.net"]["pushName"] == ""
            msgs1 = await db.get_messages("5511999999999@s.whatsapp.net", limit=5)
            msgs2 = await db.get_messages("33612345678@s.whatsapp.net", limit=5)
            assert msgs1[0]["pushName"] == "Carlos"
            assert msgs2[0]["pushName"] == ""

        check = sqlite3.connect(db_path)
        rows = dict((r[0], (r[1], r[2])) for r in check.execute("SELECT jid, name, push_name FROM contacts").fetchall())
        check.close()
        assert rows == {"5511999999999@s.whatsapp.net": ("", "Carlos")}

    async def test_run_import_reports_total_and_copied_media_progress(self, tmp_dir, fernet_key):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        async with DatabaseManager(str(own_dir / "messages.db"), fernet_key):
            pass

        ios_folder = _make_ios_fixture(tmp_dir)
        events: list[tuple[int, int, int]] = []
        req = ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=ios_folder, include_media=True)
        res = run_import(
            str(own_dir),
            fernet_key,
            req,
            progress_cb=lambda processed, total, media: events.append((processed, total, media)),
        )
        assert res.copied_media == 2
        assert len(events) >= 2
        assert events[0] == (0, 4, 0)
        assert events[-1] == (4, 4, 2)
        assert all(total == 4 for _p, total, _m in events)


class TestImportIdempotenceAndUndo:
    async def _seed(self, tmp_dir, fernet_key):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        async with DatabaseManager(str(own_dir / "messages.db"), fernet_key) as db:
            await db.upsert_chat("5511988887777@s.whatsapp.net", {
                "remoteJid": "5511988887777@s.whatsapp.net",
                "name": "Ana Live",
                "unreadCount": 0,
                "t": 1710000000,
                "lastMessage": {"conversation": "Latest"},
            })
        return own_dir

    async def test_second_import_adds_nothing(self, tmp_dir, fernet_key):
        own_dir = await self._seed(tmp_dir, fernet_key)
        req = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER, source_path=_make_ios_fixture(tmp_dir), include_media=False
        )
        first = run_import(str(own_dir), fernet_key, req)
        second = run_import(str(own_dir), fernet_key, req)
        assert first.added_messages == 4
        assert second.added_messages == 0
        assert second.skipped_messages == 4

    async def test_second_import_restores_missing_media_of_existing_messages(self, tmp_dir, fernet_key):
        own_dir = await self._seed(tmp_dir, fernet_key)
        folder = _make_ios_fixture(tmp_dir)
        (own_dir / "media_cleaned.json").write_text(
            json.dumps({"ids": ["BLOCKED-PIC"]}), encoding="utf-8"
        )
        without = ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=folder, include_media=False)
        with_media = ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=folder, include_media=True)
        run_import(str(own_dir), fernet_key, without)
        assert not (own_dir / "voice_messages" / "NEW-VOICE.msv").exists()

        second = run_import(str(own_dir), fernet_key, with_media)
        assert second.added_messages == 0
        assert second.copied_media == 1
        voice = own_dir / "voice_messages" / "NEW-VOICE.msv"
        assert Fernet(fernet_key).decrypt(voice.read_bytes()) == b"voice-bytes"
        # Intentionally cleaned media stays deleted.
        assert not (own_dir / "media" / "BLOCKED-PIC.wzmedia").exists()

        # Media already on disk is never overwritten.
        voice.write_bytes(Fernet(fernet_key).encrypt(b"kept"))
        third = run_import(str(own_dir), fernet_key, with_media)
        assert third.copied_media == 0
        assert Fernet(fernet_key).decrypt(voice.read_bytes()) == b"kept"

    async def test_message_known_under_other_chat_form_is_not_duplicated(self, tmp_dir, fernet_key):
        own_dir = await self._seed(tmp_dir, fernet_key)
        conn = sqlite3.connect(own_dir / "messages.db")
        # Same message already stored under the other Brazilian form of Pedro's number.
        conn.execute(
            "INSERT INTO messages (message_id, remote_jid, from_me, participant, message_type, "
            "message_json, timestamp, status) VALUES ('PEDRO-1', '5511977776666@s.whatsapp.net', "
            "1, '', 'conversation', '', 1700000000, 0)"
        )
        conn.commit()
        conn.close()
        req = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER, source_path=_make_ios_fixture(tmp_dir), include_media=False
        )
        run_import(str(own_dir), fernet_key, req)
        conn = sqlite3.connect(own_dir / "messages.db")
        count = conn.execute("SELECT COUNT(*) FROM messages WHERE message_id = 'PEDRO-1'").fetchone()[0]
        conn.close()
        assert count == 1

    async def test_undo_keeps_messages_received_after_the_import(self, tmp_dir, fernet_key):
        own_dir = await self._seed(tmp_dir, fernet_key)
        req = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER, source_path=_make_ios_fixture(tmp_dir), include_media=False
        )
        result = run_import(str(own_dir), fernet_key, req)
        conn = sqlite3.connect(own_dir / "messages.db")
        conn.execute(
            "INSERT INTO messages (message_id, remote_jid, from_me, participant, message_type, "
            "message_json, timestamp, status) VALUES ('LIVE-1', '5511988887777@s.whatsapp.net', "
            "0, '', 'conversation', '', 1800000000, 0)"
        )
        conn.commit()
        conn.close()
        undo_import_from_backup(str(own_dir), result.backup_filename)
        conn = sqlite3.connect(own_dir / "messages.db")
        ids = {r[0] for r in conn.execute("SELECT message_id FROM messages")}
        chats = {r[0] for r in conn.execute("SELECT jid FROM chats")}
        conn.close()
        assert ids == {"LIVE-1"}
        assert "551177776666@s.whatsapp.net" not in chats
        assert list_safety_backups(str(own_dir)) == []
        assert not any(p.name.endswith(".imported.json") for p in own_dir.iterdir())

    async def test_alias_via_lid_mapping_and_forged_file_id(self, tmp_dir, fernet_key):
        from core.local_history_import.jid_normalize import chat_aliases

        aliases = chat_aliases("12345@lid", {"12345@lid": "5511999998888@s.whatsapp.net"})
        assert {"12345@lid", "5511999998888@s.whatsapp.net", "551199998888@s.whatsapp.net"} <= aliases

    def test_forged_file_id_is_not_located(self, tmp_dir):
        from core.local_history_import.ios_backup_crypto import IosBackupExtractor

        stub = type("S", (), {"backup_dir": str(tmp_dir)})()
        (tmp_dir / "x").write_bytes(b"1")
        assert IosBackupExtractor._locate_blob_path(stub, "../x") == ""
        assert IosBackupExtractor._locate_blob_path(stub, "x") == ""

    async def test_undo_without_manifest_restores_whole_backup(self, tmp_dir, fernet_key):
        own_dir = await self._seed(tmp_dir, fernet_key)
        req = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER, source_path=_make_ios_fixture(tmp_dir), include_media=False
        )
        result = run_import(str(own_dir), fernet_key, req)
        for p in own_dir.iterdir():
            if p.name.endswith(".imported.json"):
                p.unlink()
        undo_import_from_backup(str(own_dir), result.backup_filename)
        conn = sqlite3.connect(own_dir / "messages.db")
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
        conn.close()

    async def test_undo_keeps_preview_of_existing_chat_without_messages(self, tmp_dir, fernet_key):
        own_dir = await self._seed(tmp_dir, fernet_key)
        conn = sqlite3.connect(own_dir / "messages.db")
        before = conn.execute(
            "SELECT t, last_message_json FROM chats WHERE jid = '5511988887777@s.whatsapp.net'"
        ).fetchone()
        conn.close()
        assert before[0] == 1710000000
        req = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER, source_path=_make_ios_fixture(tmp_dir), include_media=False
        )
        result = run_import(str(own_dir), fernet_key, req)
        undo_import_from_backup(str(own_dir), result.backup_filename)
        conn = sqlite3.connect(own_dir / "messages.db")
        after = conn.execute(
            "SELECT t, last_message_json FROM chats WHERE jid = '5511988887777@s.whatsapp.net'"
        ).fetchone()
        conn.close()
        assert after == before


class TestImportPeriodAndChatFilters:
    def _make_rich_ios_fixture(self, root) -> str:
        folder = root / "ios_rich_filters"
        media_dir = folder / "Media"
        media_dir.mkdir(parents=True)
        (media_dir / "old_audio.opus").write_bytes(b"old-audio")
        (media_dir / "new_audio.opus").write_bytes(b"new-audio")
        (media_dir / "grp_pic.jpg").write_bytes(b"grp-pic")

        conn = sqlite3.connect(folder / "ChatStorage.sqlite")
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INTEGER, ZMOVIEDURATION INTEGER);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL, ZSTARRED INTEGER, ZMEDIAITEM INTEGER
            );
        """)
        bidi_phone = "\u202a+55\u00a011\u00a098888\u20117777\u202c"
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511988887777@s.whatsapp.net', ?, 0)", (bidi_phone,))
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (2, '120363000123@g.us', 'Familia', 0)")
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (3, '12345@lid', 'Carlos LID', 0)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (10, 'Media/old_audio.opus', 'Old', 9, 2)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (11, 'Media/new_audio.opus', 'New', 9, 2)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (12, 'Media/grp_pic.jpg', 'Pic', 7, 0)")

        t_old = 1_650_000_000 - APPLE_CORE_DATA_EPOCH
        t_new = 1_750_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'OLD-MSG', 0, 3, '', ?, 0, 10)", (t_old,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 1, 'NEW-MSG', 0, 3, '', ?, 0, 11)", (t_new,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (3, 2, 'GRP-MSG', 0, 1, 'Hi group', ?, 0, 12)", (t_new + 10,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (4, 3, 'LID-MSG', 0, 0, 'Hi lid', ?, 0, NULL)", (t_new + 20,))
        conn.commit()
        conn.close()
        return str(folder)

    def test_list_source_chats_sanitizes_bidi_phone_and_counts(self, tmp_dir):
        folder = self._make_rich_ios_fixture(tmp_dir)
        req = ImportRequest(SOURCE_IOS_FOLDER, folder, include_media=False)
        chats = list_source_chats(
            req,
            lid_to_phone={"12345@lid": "5511999998888@s.whatsapp.net"},
        )
        by_jid = {c.jid: c for c in chats}
        assert len(chats) == 3
        assert by_jid["5511988887777@s.whatsapp.net"].display_name == "+5511988887777"
        assert by_jid["5511988887777@s.whatsapp.net"].message_count == 2
        assert by_jid["120363000123@g.us"].is_group is True
        assert by_jid["120363000123@g.us"].display_name == "Familia"
        assert by_jid["5511999998888@s.whatsapp.net"].display_name == "Carlos LID"
        assert all("@" not in c.display_name for c in chats)

    def test_preview_raises_specific_error_for_empty_period_or_filters(self, tmp_dir):
        folder = self._make_rich_ios_fixture(tmp_dir)
        req_empty_period = ImportRequest(
            SOURCE_IOS_FOLDER,
            folder,
            date_from_ts=1_800_000_000,
            date_to_ts=1_810_000_000,
        )
        with pytest.raises(LocalImportError) as exc:
            preview_import(req_empty_period)
        assert exc.value.code == "no_messages_in_period"
        assert exc.value.earliest_ts == 1_650_000_000
        assert exc.value.latest_ts == 1_750_000_020

        req_empty_chat = ImportRequest(
            SOURCE_IOS_FOLDER,
            folder,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("99999999999@s.whatsapp.net",),
        )
        with pytest.raises(LocalImportError) as exc2:
            preview_import(req_empty_chat)
        assert exc2.value.code == "no_messages_for_filters"
        assert exc2.value.earliest_ts == 1_650_000_000

    async def test_run_import_filters_by_period_groups_and_lid_alias(self, tmp_dir, fernet_key):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        db_path = str(own_dir / "messages.db")
        async with DatabaseManager(db_path, fernet_key):
            pass
        seed = sqlite3.connect(db_path)
        seed.execute(
            "INSERT INTO lid_mappings (lid_jid, phone_jid) VALUES (?, ?)",
            ("12345@lid", "5511999998888@s.whatsapp.net"),
        )
        seed.commit()
        seed.close()

        folder = self._make_rich_ios_fixture(tmp_dir)
        req_grp = ImportRequest(
            SOURCE_IOS_FOLDER,
            folder,
            include_media=True,
            chat_scope=CHAT_SCOPE_GROUPS,
        )
        res_grp = run_import(str(own_dir), fernet_key, req_grp)
        assert res_grp.added_messages == 1
        assert res_grp.added_chats == 1
        assert res_grp.copied_media == 1
        assert (own_dir / "media" / "GRP-MSG.wzmedia").is_file()
        assert not (own_dir / "voice_messages" / "NEW-MSG.msv").exists()

        # Import using the Brazilian 8-digit alias for Carlos (mapped from 12345@lid)
        req_sel = ImportRequest(
            SOURCE_IOS_FOLDER,
            folder,
            include_media=False,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("551199998888@s.whatsapp.net",),
        )
        res_sel = run_import(str(own_dir), fernet_key, req_sel)
        assert res_sel.added_messages == 1
        assert res_sel.added_chats == 1

        # Empty period raises and rolls back safety backup cleanly
        req_empty = ImportRequest(
            SOURCE_IOS_FOLDER,
            folder,
            date_from_ts=1_900_000_000,
        )
        backups_before = len(list_safety_backups(str(own_dir)))
        with pytest.raises(LocalImportError) as exc:
            run_import(str(own_dir), fernet_key, req_empty)
        assert exc.value.code == "no_messages_in_period"
        assert len(list_safety_backups(str(own_dir))) == backups_before

    async def test_second_pass_backfills_missing_media_without_duplicating_text_or_breaking_undo(
        self, tmp_dir, fernet_key
    ):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        db_path = str(own_dir / "messages.db")
        async with DatabaseManager(db_path, fernet_key):
            pass

        folder = self._make_rich_ios_fixture(tmp_dir)
        # Pass 1: all text, no media
        pass1 = run_import(
            str(own_dir),
            fernet_key,
            ImportRequest(SOURCE_IOS_FOLDER, folder, include_media=False),
        )
        assert pass1.added_messages == 4
        assert pass1.copied_media == 0
        assert not (own_dir / "voice_messages" / "NEW-MSG.msv").exists()

        # Pass 2: only recent audio messages (backfills NEW-MSG.msv, skips OLD-MSG.msv)
        pass2 = run_import(
            str(own_dir),
            fernet_key,
            ImportRequest(
                SOURCE_IOS_FOLDER,
                folder,
                include_media=True,
                media_kinds=(MEDIA_KIND_AUDIO,),
                date_from_ts=1_740_000_000,
                chat_scope=CHAT_SCOPE_PRIVATE,
            ),
        )
        assert pass2.added_messages == 0
        assert pass2.skipped_messages == 2
        assert pass2.copied_media == 1
        assert (own_dir / "voice_messages" / "NEW-MSG.msv").is_file()
        assert not (own_dir / "voice_messages" / "OLD-MSG.msv").exists()
        assert not (own_dir / "media" / "GRP-MSG.wzmedia").exists()

        # Undo pass 2 preserves all 4 messages from pass 1
        undo_import_from_backup(str(own_dir), pass2.backup_filename)
        conn = sqlite3.connect(db_path)
        count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        conn.close()
        assert count == 4

    def test_pending_import_round_trips_filters_and_accepts_legacy_payload(self, tmp_dir, fernet_key):
        own_dir = tmp_dir / "account"
        own_dir.mkdir()
        req = ImportRequest(
            SOURCE_IOS_FOLDER,
            "C:/dummy",
            date_from_ts=1_700_000_000,
            date_to_ts=1_750_000_000,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999991111@s.whatsapp.net",),
        )
        request_pending_import(str(own_dir), fernet_key, req)
        loaded = consume_pending_import(str(own_dir), fernet_key)
        assert loaded == req

        # Legacy payload without filter keys still loads cleanly
        legacy = {
            "source_kind": SOURCE_IOS_FOLDER,
            "source_path": "C:/old",
            "include_media": True,
            "media_kinds": ["audio"],
            "secret": "",
            "media_dir": "",
            "target_chat_jid": "",
            "target_chat_name": "",
            "own_sender_name": "",
        }
        token = Fernet(fernet_key).encrypt(json.dumps(legacy).encode("utf-8"))
        (own_dir / "pending_local_import.enc").write_bytes(token)
        legacy_loaded = consume_pending_import(str(own_dir), fernet_key)
        assert legacy_loaded is not None
        assert legacy_loaded.chat_scope == "all"
        assert legacy_loaded.date_from_ts == 0
        assert legacy_loaded.selected_chat_jids == ()

    def test_list_source_chats_fast_merges_lid_and_phone_and_supports_cancel(self, tmp_dir):
        folder = tmp_dir / "ios_merge_lid"
        folder.mkdir()
        conn = sqlite3.connect(folder / "ChatStorage.sqlite")
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL
            );
        """)
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511999998888@s.whatsapp.net', 'Carlos', 0)")
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (2, '12345@lid', 'Carlos LID', 0)")
        t1 = 1_700_000_000 - APPLE_CORE_DATA_EPOCH
        t2 = 1_750_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'M1', 0, 0, 'Hi', ?)", (t1,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 2, 'M2', 0, 0, 'Hey', ?)", (t2,))
        conn.commit()
        conn.close()

        req = ImportRequest(SOURCE_IOS_FOLDER, str(folder), include_media=False)
        chats = list_source_chats(req, lid_to_phone={"12345@lid": "5511999998888@s.whatsapp.net"})
        assert len(chats) == 1
        assert chats[0].jid == "5511999998888@s.whatsapp.net"
        assert chats[0].message_count == 2
        assert chats[0].last_ts == 1_750_000_000

        with pytest.raises(LocalImportError) as exc:
            list_source_chats(req, cancel_check=lambda: True)
        assert exc.value.code == "cancelled"

    def test_ios_backup_fast_summary_skips_media_rows(self, tmp_dir):
        import plistlib
        from core.local_history_import.models import SOURCE_IOS_BACKUP

        bkp = tmp_dir / "ios_bkp"
        bkp.mkdir()
        with open(bkp / "Manifest.plist", "wb") as stream:
            plistlib.dump({"IsEncrypted": False}, stream)

        chat_fid = "a" * 40
        media_fid = "b" * 40
        chat_sub = bkp / chat_fid[:2]
        chat_sub.mkdir()
        chat_path = chat_sub / chat_fid
        c = sqlite3.connect(chat_path)
        c.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL
            );
        """)
        c.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511988887777@s.whatsapp.net', 'Ana', 0)")
        t1 = 1_720_000_000 - APPLE_CORE_DATA_EPOCH
        c.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'A1', 0, 0, 'Oi', ?)", (t1,))
        c.execute("INSERT INTO ZWAMESSAGE VALUES (2, 1, 'A2', 1, 3, '', ?)", (t1 + 5,))
        c.commit()
        c.close()

        m = sqlite3.connect(bkp / "Manifest.db")
        m.execute("CREATE TABLE Files (fileID TEXT, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
        m.execute(
            "INSERT INTO Files VALUES (?, 'AppDomainGroup-group.net.whatsapp.WhatsApp.shared', 'ChatStorage.sqlite', 1, NULL)",
            (chat_fid,),
        )
        m.execute(
            "INSERT INTO Files VALUES (?, 'AppDomainGroup-group.net.whatsapp.WhatsApp.shared', 'Message/Media/1/photo.jpg', 1, NULL)",
            (media_fid,),
        )
        m.commit()
        m.close()

        from core.local_history_import.ios_backup_crypto import IosBackupExtractor

        with IosBackupExtractor(str(bkp)) as ext:
            _cdb, _contacts, media_idx = ext.extract_whatsapp_databases(include_media_index=False)
            assert media_idx == {}

        chats = list_source_chats(ImportRequest(SOURCE_IOS_BACKUP, str(bkp), include_media=False))
        assert len(chats) == 1
        assert chats[0].display_name == "Ana"
        assert chats[0].message_count == 2
        assert chats[0].last_ts == 1_720_000_005

    def test_android_fast_summary_modern_and_legacy(self, tmp_dir):
        from core.local_history_import.models import SOURCE_ANDROID_BACKUP

        modern_db = tmp_dir / "modern_msgstore.db"
        cm = sqlite3.connect(modern_db)
        cm.executescript("""
            CREATE TABLE jid (_id INTEGER PRIMARY KEY, raw_string TEXT);
            CREATE TABLE jid_map (lid_row_id INTEGER, jid_row_id INTEGER);
            CREATE TABLE chat (_id INTEGER PRIMARY KEY, jid_row_id INTEGER, subject TEXT, archived INTEGER);
            CREATE TABLE message (_id INTEGER PRIMARY KEY, chat_row_id INTEGER, message_type INTEGER, timestamp INTEGER);
        """)
        cm.execute("INSERT INTO jid VALUES (1, '5511999991111@s.whatsapp.net')")
        cm.execute("INSERT INTO jid VALUES (2, '12345@lid')")
        cm.execute("INSERT INTO jid VALUES (3, '120363000555@g.us')")
        cm.execute("INSERT INTO jid_map VALUES (2, 1)")
        cm.execute("INSERT INTO chat VALUES (1, 1, 'Bruno', 0)")
        cm.execute("INSERT INTO chat VALUES (2, 2, '', 0)")
        cm.execute("INSERT INTO chat VALUES (3, 3, 'Grupo Dev', 1)")
        cm.execute("INSERT INTO message VALUES (1, 1, 0, 1700000000000)")
        cm.execute("INSERT INTO message VALUES (2, 2, 2, 1710000000000)")
        cm.execute("INSERT INTO message VALUES (3, 3, 1, 1720000000000)")
        cm.commit()
        cm.close()

        modern_chats = list_source_chats(ImportRequest(SOURCE_ANDROID_BACKUP, str(modern_db)))
        by_jid = {c.jid: c for c in modern_chats}
        assert len(modern_chats) == 2
        assert by_jid["5511999991111@s.whatsapp.net"].message_count == 2
        assert by_jid["5511999991111@s.whatsapp.net"].last_ts == 1_710_000_000
        assert "12345@lid" in by_jid["5511999991111@s.whatsapp.net"].aliases
        assert "5511999991111@s.whatsapp.net" in by_jid["5511999991111@s.whatsapp.net"].aliases
        assert by_jid["120363000555@g.us"].is_group is True
        assert by_jid["120363000555@g.us"].display_name == "Grupo Dev"

        legacy_db = tmp_dir / "legacy_msgstore.db"
        cl = sqlite3.connect(legacy_db)
        cl.executescript("""
            CREATE TABLE chat_list (key_remote_jid TEXT, subject TEXT, archived INTEGER);
            CREATE TABLE messages (_id INTEGER PRIMARY KEY, key_remote_jid TEXT, media_wa_type INTEGER, timestamp INTEGER);
        """)
        cl.execute("INSERT INTO chat_list VALUES ('5511888882222@s.whatsapp.net', 'Duda', 0)")
        cl.execute("INSERT INTO messages VALUES (1, '5511888882222@s.whatsapp.net', 0, 1690000000000)")
        cl.commit()
        cl.close()

        legacy_chats = list_source_chats(ImportRequest(SOURCE_ANDROID_BACKUP, str(legacy_db)))
        assert len(legacy_chats) == 1
        assert legacy_chats[0].display_name == "Duda"
        assert legacy_chats[0].message_count == 1
        assert legacy_chats[0].last_ts == 1_690_000_000

    async def test_run_import_supports_3arg_and_4arg_progress_callbacks(self, tmp_dir, fernet_key):
        ios_folder = _make_ios_fixture(tmp_dir)
        req = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER,
            source_path=ios_folder,
            include_media=False,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("551177776666@s.whatsapp.net",),
        )

        own_3 = tmp_dir / "acc3"
        own_3.mkdir()
        async with DatabaseManager(str(own_3 / "messages.db"), fernet_key):
            pass
        calls_3: list[tuple[int, int, int]] = []
        run_import(str(own_3), fernet_key, req, progress_cb=lambda p, t, m: calls_3.append((p, t, m)))
        assert calls_3 and calls_3[-1][0] == calls_3[-1][1]

        own_4 = tmp_dir / "acc4"
        own_4.mkdir()
        async with DatabaseManager(str(own_4 / "messages.db"), fernet_key):
            pass
        calls_4: list[tuple[int, int, int, int]] = []
        run_import(
            str(own_4),
            fernet_key,
            req,
            progress_cb=lambda p, t, m, matched: calls_4.append((p, t, m, matched)),
        )
        assert calls_4 and calls_4[-1][3] == 1

    async def test_run_import_pushes_own_db_lid_aliases_into_source_filter(self, tmp_dir, fernet_key):
        ios_folder = tmp_dir / "ios_lid_push"
        ios_folder.mkdir()
        conn = sqlite3.connect(ios_folder / "ChatStorage.sqlite")
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL
            );
        """)
        t1 = 1_700_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '777666555@lid', 'Ana', 0)")
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (2, '5511888882222@s.whatsapp.net', 'Other', 0)")
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'LID-MSG', 0, 0, 'Via LID', ?)", (t1,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 2, 'OTH-MSG', 0, 0, 'Other', ?)", (t1 + 10,))
        conn.commit()
        conn.close()

        own = tmp_dir / "acc_lid_push"
        own.mkdir()
        db_path = str(own / "messages.db")
        async with DatabaseManager(db_path, fernet_key) as db:
            await db.set_lid_mapping("777666555@lid", "5511999991111@s.whatsapp.net")

        req = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER,
            source_path=str(ios_folder),
            include_media=False,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999991111@s.whatsapp.net",),
        )
        res = run_import(str(own), fernet_key, req)
        assert res.added_messages == 1
        assert res.skipped_messages == 0

        async with DatabaseManager(db_path, fernet_key) as db:
            msgs = await db.get_messages("5511999991111@s.whatsapp.net", limit=10)
            assert [m["key"]["id"] for m in msgs] == ["LID-MSG"]

    def test_preview_import_reports_only_selected_chat_period_and_media_kind(self, tmp_dir):
        folder = self._make_rich_ios_fixture(tmp_dir)
        # Add a photo in the same chat & period so we confirm only audio is counted.
        media_dir = tmp_dir / "ios_rich_filters" / "Media"
        (media_dir / "chat_pic.jpg").write_bytes(b"chat-pic")
        c = sqlite3.connect(tmp_dir / "ios_rich_filters" / "ChatStorage.sqlite")
        c.execute("INSERT INTO ZWAMEDIAITEM VALUES (13, 'Media/chat_pic.jpg', 'ChatPic', 8, 0)")
        t_new = 1_750_000_000 - APPLE_CORE_DATA_EPOCH
        c.execute("INSERT INTO ZWAMESSAGE VALUES (5, 1, 'NEW-PIC', 0, 1, '', ?, 0, 13)", (t_new + 5,))
        c.commit()
        c.close()

        req = ImportRequest(
            SOURCE_IOS_FOLDER,
            folder,
            include_media=True,
            media_kinds=(MEDIA_KIND_AUDIO,),
            date_from_ts=1_740_000_000,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511988887777@s.whatsapp.net",),
        )
        prev = preview_import(req)
        assert prev.chat_count == 1
        assert prev.message_count == 2  # NEW-MSG (audio) + NEW-PIC (image msg)
        assert prev.media_count == 1  # only NEW-MSG audio counted, not NEW-PIC or grp_pic
        assert prev.earliest_ts == 1_750_000_000
        assert prev.latest_ts == 1_750_000_005

    def test_resolve_chat_jid_maps_phone_to_existing_lid_chat(self):
        from core.local_history_import.jid_normalize import resolve_chat_jid, resolve_storage_jid

        lids = {"123456@lid": "5511999998888@s.whatsapp.net"}
        assert resolve_chat_jid(
            "5511999998888@s.whatsapp.net", {"123456@lid"}, lids
        ) == "123456@lid"
        assert resolve_chat_jid(
            "551199998888@s.whatsapp.net", {"123456@lid"}, lids
        ) == "123456@lid"
        # Canonical phone JID wins when already present in chats or messages.
        assert resolve_storage_jid(
            "5511999998888@s.whatsapp.net",
            {"5511999998888@s.whatsapp.net"},
            {"123456@lid"},
            lids,
        ) == "5511999998888@s.whatsapp.net"
        # When neither phone variant exists in chats/messages yet, existing @lid is used.
        assert resolve_storage_jid(
            "5511999998888@s.whatsapp.net",
            set(),
            {"123456@lid"},
            lids,
        ) == "123456@lid"

    async def test_run_import_stores_2021_phone_msgs_under_existing_lid_thread(self, tmp_dir, fernet_key):
        ios_folder = tmp_dir / "ios_2021_lid_merge"
        ios_folder.mkdir()
        conn = sqlite3.connect(ios_folder / "ChatStorage.sqlite")
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL
            );
        """)
        t_2021 = 1_620_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511999998888@s.whatsapp.net', 'Amiga', 0)")
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'OLD-2021', 0, 0, 'Oi 2021', ?)", (t_2021,))
        conn.commit()
        conn.close()

        own = tmp_dir / "acc_lid_thread"
        own.mkdir()
        db_path = str(own / "messages.db")
        async with DatabaseManager(db_path, fernet_key) as db:
            await db.set_lid_mapping("123456@lid", "5511999998888@s.whatsapp.net")
            await db.upsert_chat(
                "123456@lid",
                {"remoteJid": "123456@lid", "name": "Amiga", "t": 1_720_000_000},
            )
            await db.insert_message(
                "123456@lid",
                {
                    "key": {"id": "NEW-2024", "remoteJid": "123456@lid", "fromMe": False},
                    "messageTimestamp": 1_720_000_000,
                    "messageType": "conversation",
                    "message": {"conversation": "Oi 2024"},
                },
            )

        req = ImportRequest(
            source_kind=SOURCE_IOS_FOLDER,
            source_path=str(ios_folder),
            include_media=False,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999998888@s.whatsapp.net",),
        )
        res = run_import(str(own), fernet_key, req)
        assert res.added_messages == 1
        assert res.added_chats == 0

        check_conn = sqlite3.connect(db_path)
        try:
            chat_jids = [row[0] for row in check_conn.execute("SELECT jid FROM chats").fetchall()]
        finally:
            check_conn.close()
        assert chat_jids == ["123456@lid"]

        async with DatabaseManager(db_path, fernet_key) as db:
            msgs = await db.get_messages("123456@lid", limit=10)
            assert {m["key"]["id"] for m in msgs} == {"OLD-2021", "NEW-2024"}

    def test_fast_sql_preview_android_modern_filters_and_media(self, tmp_dir):
        from core.local_history_import.models import SOURCE_ANDROID_BACKUP

        media_dir = tmp_dir / "Media"
        media_dir.mkdir()
        (media_dir / "voice1.opus").write_bytes(b"1234567890")
        (media_dir / "pic1.jpg").write_bytes(b"123456")

        db_p = tmp_dir / "modern_prev.db"
        cm = sqlite3.connect(db_p)
        cm.executescript("""
            CREATE TABLE jid (_id INTEGER PRIMARY KEY, raw_string TEXT);
            CREATE TABLE chat (_id INTEGER PRIMARY KEY, jid_row_id INTEGER, subject TEXT, archived INTEGER);
            CREATE TABLE message (_id INTEGER PRIMARY KEY, chat_row_id INTEGER, message_type INTEGER, timestamp INTEGER);
            CREATE TABLE message_media (message_row_id INTEGER, file_path TEXT, file_size INTEGER);
        """)
        cm.execute("INSERT INTO jid VALUES (1, '5511999990001@s.whatsapp.net')")
        cm.execute("INSERT INTO jid VALUES (2, '5511999990002@s.whatsapp.net')")
        cm.execute("INSERT INTO chat VALUES (1, 1, 'Ana', 0)")
        cm.execute("INSERT INTO chat VALUES (2, 2, 'Bob', 0)")
        cm.execute("INSERT INTO message VALUES (1, 1, 2, 1700000000000)")
        cm.execute("INSERT INTO message VALUES (2, 1, 1, 1700000005000)")
        cm.execute("INSERT INTO message VALUES (3, 2, 0, 1710000000000)")
        cm.execute("INSERT INTO message_media VALUES (1, 'Media/voice1.opus', 10)")
        cm.execute("INSERT INTO message_media VALUES (2, 'Media/pic1.jpg', 6)")
        cm.commit()
        cm.close()

        prev = preview_import(
            ImportRequest(
                SOURCE_ANDROID_BACKUP,
                str(db_p),
                include_media=True,
                media_kinds=(MEDIA_KIND_AUDIO,),
                media_dir=str(media_dir),
                chat_scope=CHAT_SCOPE_SELECTED,
                selected_chat_jids=("5511999990001@s.whatsapp.net",),
            )
        )
        assert prev.chat_count == 1
        assert prev.message_count == 2
        assert prev.media_count == 1
        assert prev.earliest_ts == 1_700_000_000
        assert prev.latest_ts == 1_700_000_005

    async def test_run_import_prunes_safety_backups_to_max_limit_after_commit(
        self, tmp_dir, fernet_key
    ):
        from core.local_history_import.importer import MAX_SAFETY_BACKUPS, MANIFEST_SUFFIX

        assert MAX_SAFETY_BACKUPS == 3
        own = tmp_dir / "acc_prune"
        own.mkdir()
        async with DatabaseManager(str(own / "messages.db"), fernet_key):
            pass

        folder = self._make_rich_ios_fixture(tmp_dir)
        req = ImportRequest(SOURCE_IOS_FOLDER, folder, include_media=False)

        # Run 4 consecutive imports (including same-second collisions) and check pruning.
        results = [run_import(str(own), fernet_key, req) for _ in range(4)]
        backups = list_safety_backups(str(own))
        assert len(backups) == MAX_SAFETY_BACKUPS
        kept_names = {b.filename for b in backups}
        assert results[0].backup_filename not in kept_names
        assert not (own / results[0].backup_filename).exists()
        assert not (own / (results[0].backup_filename + MANIFEST_SUFFIX)).exists()
        for res in results[1:]:
            assert res.backup_filename in kept_names
            assert (own / (res.backup_filename + MANIFEST_SUFFIX)).is_file()

        # A failing import (empty period) must not prune or alter existing safety backups.
        req_empty = ImportRequest(SOURCE_IOS_FOLDER, folder, date_from_ts=1_900_000_000)
        with pytest.raises(LocalImportError) as exc:
            run_import(str(own), fernet_key, req_empty)
        assert exc.value.code == "no_messages_in_period"
        after_fail = {b.filename for b in list_safety_backups(str(own))}
        assert after_fail == kept_names

    def test_preview_import_reports_determinate_progress(self, tmp_dir):
        folder = self._make_rich_ios_fixture(tmp_dir)
        req = ImportRequest(SOURCE_IOS_FOLDER, folder, include_media=True)
        seen: list[int] = []

        prev = preview_import(req, progress_cb=seen.append)
        assert prev.message_count > 0
        assert seen, "Expected at least one progress callback during preview"
        assert seen[0] == 0
        assert seen[-1] == 100
        assert all(0 <= p <= 100 for p in seen)
        assert seen == sorted(seen)

    async def test_media_direction_filters_only_media_files_not_messages(
        self, tmp_dir, fernet_key
    ):
        from core.local_history_import import (
            MEDIA_DIRECTION_RECEIVED,
            MEDIA_DIRECTION_SENT,
        )

        folder = tmp_dir / "ios_dir"
        media_dir = folder / "Media"
        media_dir.mkdir(parents=True)
        (media_dir / "recv.opus").write_bytes(b"received-audio")
        (media_dir / "sent.jpg").write_bytes(b"sent-photo")

        conn = sqlite3.connect(folder / "ChatStorage.sqlite")
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INTEGER, ZMOVIEDURATION INTEGER);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL, ZSTARRED INTEGER, ZMEDIAITEM INTEGER
            );
        """)
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511988887777@s.whatsapp.net', 'Ana', 0)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (10, 'Media/recv.opus', 'Audio', 14, 3)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (11, 'Media/sent.jpg', 'Photo', 10, 0)")
        t1 = 1_700_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'RECV-AUDIO', 0, 3, '', ?, 0, 10)", (t1,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 1, 'SENT-PHOTO', 1, 1, 'Look', ?, 0, 11)", (t1 + 60,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (3, 1, 'SENT-TEXT', 1, 0, 'Hi', ?, 0, NULL)", (t1 + 120,))
        conn.commit()
        conn.close()

        req_recv = ImportRequest(
            SOURCE_IOS_FOLDER,
            str(folder),
            include_media=True,
            media_direction=MEDIA_DIRECTION_RECEIVED,
        )
        req_sent = ImportRequest(
            SOURCE_IOS_FOLDER,
            str(folder),
            include_media=True,
            media_direction=MEDIA_DIRECTION_SENT,
        )

        # Preview counts all 3 messages in both modes, but only 1 matching media file.
        prev_recv = preview_import(req_recv)
        assert prev_recv.message_count == 3
        assert prev_recv.media_count == 1
        prev_sent = preview_import(req_sent)
        assert prev_sent.message_count == 3
        assert prev_sent.media_count == 1

        # Pending queue preserves media_direction cleanly.
        own = tmp_dir / "acc_dir"
        own.mkdir()
        async with DatabaseManager(str(own / "messages.db"), fernet_key):
            pass
        request_pending_import(str(own), fernet_key, req_recv)
        loaded = consume_pending_import(str(own), fernet_key)
        assert loaded is not None and loaded.media_direction == MEDIA_DIRECTION_RECEIVED

        # Actual import keeps all 3 messages, copies only received audio (not sent photo).
        res = run_import(str(own), fernet_key, req_recv)
        assert res.added_messages == 3
        assert res.copied_media == 1
        assert (own / "voice_messages" / "RECV-AUDIO.msv").is_file()
        assert not (own / "media" / "SENT-PHOTO.wzmedia").exists()

        # Pre-existing media file must survive undo, while newly imported media is removed.
        pre_existing = own / "media" / "PREEXISTING.wzmedia"
        pre_existing.parent.mkdir(parents=True, exist_ok=True)
        pre_existing.write_bytes(b"keep-me")
        undo_pcts: list[int] = []
        undo_import_from_backup(str(own), res.backup_filename, progress_cb=undo_pcts.append)
        assert not (own / "voice_messages" / "RECV-AUDIO.msv").exists()
        assert pre_existing.is_file()
        assert undo_pcts[0] == 0 and undo_pcts[-1] == 100
        assert undo_pcts == sorted(undo_pcts)

    def test_list_source_chats_reports_determinate_progress_and_skips_excluded_media_refs(self, tmp_dir):
        from core.local_history_import import MEDIA_DIRECTION_RECEIVED
        from core.local_history_import.ios_reader import open_ios_folder_source

        folder = self._make_rich_ios_fixture(tmp_dir)
        req = ImportRequest(SOURCE_IOS_FOLDER, folder, include_media=False)
        seen: list[int] = []
        chats = list_source_chats(req, progress_cb=seen.append)
        assert chats
        assert seen[0] == 0 and seen[-1] == 100
        assert seen == sorted(seen)

        # Open folder source with only audio + received: excluded media keeps metadata
        # but skips disk loader resolution (loader is None).
        _chats, _contacts, _lids, msgs_iter, _w = open_ios_folder_source(
            folder,
            include_media=True,
            allowed_media_kinds=frozenset({MEDIA_KIND_AUDIO}),
            media_direction=MEDIA_DIRECTION_RECEIVED,
        )
        msgs = list(msgs_iter)
        assert msgs
        for m in msgs:
            if m.media is not None and m.media.loader is not None:
                assert m.media.kind == MEDIA_KIND_AUDIO
                assert m.from_me is False

    async def test_serialized_wpp_existing_message_is_not_duplicated_and_backfills_media(
        self, tmp_dir, fernet_key
    ):
        own = tmp_dir / "acc_serial"
        own.mkdir()
        db_path = str(own / "messages.db")
        jid = "5511988887777@s.whatsapp.net"
        serialized_id = "false_5511988887777@c.us_NEW-VOICE"

        async with DatabaseManager(db_path, fernet_key) as db:
            await db.upsert_chat(jid, {"remoteJid": jid, "name": "Ana", "unreadCount": 0, "t": 1700000000})
            await db.insert_message(jid, {
                "key": {"remoteJid": jid, "id": serialized_id, "fromMe": False},
                "message": {"audioMessage": {"ptt": True, "url": "", "mediaKey": ""}},
                "messageType": "audioMessage",
                "messageTimestamp": 1650000060,
            })

        folder = _make_ios_fixture(tmp_dir)
        req = ImportRequest(SOURCE_IOS_FOLDER, folder, include_media=True, media_kinds=(MEDIA_KIND_AUDIO,))
        res = run_import(str(own), fernet_key, req)
        assert res.copied_media == 1
        assert (own / "voice_messages" / "NEW-VOICE.msv").is_file()

        # Verify serialized NEW-VOICE was matched, not duplicated with bare NEW-VOICE.
        conn = sqlite3.connect(db_path)
        try:
            ids = [r[0] for r in conn.execute("SELECT message_id FROM messages WHERE remote_jid = ?", (jid,)).fetchall()]
        finally:
            conn.close()
        assert serialized_id in ids
        assert "NEW-VOICE" not in ids

    def test_media_sync_skips_locally_imported_messages(self):
        import time
        import types
        from main_window.media import MediaMixin

        stub = types.SimpleNamespace(
            settings={"storage": {"auto_download_media": True, "media_max_days": 30, "media_max_mb": 100}},
            _MEDIA_MAX_AGE_SECONDS=14 * 24 * 3600,
            _media_failed_ids={},
            _media_max_download_days=lambda: 30,
            _media_max_download_bytes=lambda: 100 * 1024 * 1024,
            is_media_cleaned=lambda _mid: False,
        )
        now = int(time.time())
        imported_msg = {
            "key": {"remoteJid": "5511999990001@s.whatsapp.net", "id": "IMP123", "fromMe": False},
            "messageType": "imageMessage",
            "messageTimestamp": now,
            "message": {"imageMessage": {"url": "", "mediaKey": ""}},
            "_imported_local": True,
        }
        live_msg = dict(imported_msg)
        live_msg.pop("_imported_local")
        assert MediaMixin._media_sync_candidate(stub, imported_msg) is None
        assert MediaMixin._media_sync_candidate(stub, live_msg) == "imageMessage"


def test_a_large_imported_media_is_encrypted_in_pieces(tmp_path, fernet_key, monkeypatch):
    """One native call over the whole file held the window (core/chunked_fernet.py)."""
    from core import chunked_fernet
    from core.local_history_import import importer
    sizes, real = [], chunked_fernet.encrypt
    monkeypatch.setattr(chunked_fernet, "encrypt",
                        lambda data, key: sizes.append(len(data)) or real(data, key))
    raw = b"v" * (chunked_fernet.LARGE + 7)
    created = []
    index = type("Index", (), {"contains": lambda self, media_id: False})()
    assert importer._store_imported_media(
        str(tmp_path), fernet_key, index, "M1", "videoMessage", lambda: raw, created) == (1, 0)
    assert sizes == [len(raw)]
    with open(created[0], "rb") as stream:
        assert Fernet(fernet_key).decrypt(stream.read()) == raw
