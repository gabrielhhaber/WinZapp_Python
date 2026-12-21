"""Source reader tests for iOS ChatStorage.sqlite, Android msgstore.db, and TXT/ZIP exports."""

from __future__ import annotations

import os
import sqlite3
import zipfile

import pytest

from core.local_history_import.android_reader import open_android_source
from core.local_history_import.ios_reader import APPLE_CORE_DATA_EPOCH, open_ios_folder_source
from core.local_history_import.models import LocalImportError
from core.local_history_import.txt_export_reader import open_txt_export_source


def _create_ios_folder(root: str) -> str:
    folder = os.path.join(root, "ios_container")
    media_dir = os.path.join(folder, "Media", "123")
    os.makedirs(media_dir, exist_ok=True)
    with open(os.path.join(media_dir, "pic.jpg"), "wb") as stream:
        stream.write(b"fake-jpg-data")
    with open(os.path.join(root, "outside.jpg"), "wb") as stream:
        stream.write(b"secret-outside")

    chat_db = os.path.join(folder, "ChatStorage.sqlite")
    conn = sqlite3.connect(chat_db)
    conn.executescript("""
        CREATE TABLE ZWACHATSESSION (
            Z_PK INTEGER PRIMARY KEY,
            ZCONTACTJID TEXT,
            ZPARTNERNAME TEXT,
            ZARCHIVED INTEGER DEFAULT 0
        );
        CREATE TABLE ZWAGROUPMEMBER (
            Z_PK INTEGER PRIMARY KEY,
            ZMEMBERJID TEXT,
            ZCONTACTNAME TEXT
        );
        CREATE TABLE ZWAPROFILEPUSHNAME (
            ZJID TEXT,
            ZPUSHNAME TEXT
        );
        CREATE TABLE ZWAMEDIAITEM (
            Z_PK INTEGER PRIMARY KEY,
            ZMEDIALOCALPATH TEXT,
            ZTITLE TEXT,
            ZFILESIZE INTEGER,
            ZMOVIEDURATION INTEGER,
            ZLATITUDE REAL,
            ZLONGITUDE REAL,
            ZVCARDSTRING TEXT
        );
        CREATE TABLE ZWAMESSAGE (
            Z_PK INTEGER PRIMARY KEY,
            ZCHATSESSION INTEGER,
            ZSTANZAID TEXT,
            ZISFROMME INTEGER,
            ZMESSAGETYPE INTEGER,
            ZTEXT TEXT,
            ZMESSAGEDATE REAL,
            ZFROMJID TEXT,
            ZGROUPMEMBER INTEGER,
            ZSTARRED INTEGER,
            ZPUSHNAME TEXT,
            ZMEDIAITEM INTEGER,
            ZPARENTMESSAGE INTEGER
        );
    """)
    conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511999998888@s.whatsapp.net', 'Alice', 0)")
    conn.execute("INSERT INTO ZWACHATSESSION VALUES (2, '120363000111@g.us', 'Family', 0)")
    conn.execute("INSERT INTO ZWAGROUPMEMBER VALUES (10, '551188887777@s.whatsapp.net', 'Bob')")
    conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (5, 'Media/123/pic.jpg', 'Photo', 13, 0, NULL, NULL, '')")
    conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (6, '../outside.jpg', 'Traversal', 14, 0, NULL, NULL, '')")
    t1 = 1_700_000_000 - APPLE_CORE_DATA_EPOCH
    t2 = 1_700_000_100 - APPLE_CORE_DATA_EPOCH
    conn.execute(
        "INSERT INTO ZWAMESSAGE VALUES (1, 1, 'STANZA-1', 0, 0, 'Hello', ?, '', NULL, 1, 'Alice', NULL, NULL)",
        (t1,),
    )
    conn.execute(
        "INSERT INTO ZWAMESSAGE VALUES (2, 2, 'STANZA-2', 0, 1, 'Look!', ?, '', 10, 0, 'Bob', 5, 1)",
        (t2,),
    )
    conn.execute(
        "INSERT INTO ZWAMESSAGE VALUES (3, 1, '', 1, 1, 'Escaped', ?, '', NULL, 0, '', 6, NULL)",
        (t2 + 10,),
    )
    conn.commit()
    conn.close()

    contacts_db = os.path.join(folder, "ContactsV2.sqlite")
    cconn = sqlite3.connect(contacts_db)
    cconn.execute("CREATE TABLE ZWAADDRESSBOOKCONTACT (ZWHATSAPPID TEXT, ZFULLNAME TEXT)")
    cconn.execute("INSERT INTO ZWAADDRESSBOOKCONTACT VALUES ('5511999998888@s.whatsapp.net', 'Alice Silva')")
    cconn.commit()
    cconn.close()
    return folder


class TestIosFolderReader:
    def test_reads_messages_contacts_quotes_and_blocks_path_traversal(self, tmp_dir):
        folder = _create_ios_folder(str(tmp_dir))
        chats, contacts, _lids, msgs_iter, _warnings = open_ios_folder_source(folder)
        msgs = list(msgs_iter)

        assert len(chats) == 2
        assert any(c.name == "Alice Silva" for c in contacts)
        assert len(msgs) == 3

        assert msgs[0].msg_id == "STANZA-1"
        assert msgs[0].timestamp == 1_700_000_000
        assert msgs[0].starred is True
        assert msgs[0].text == "Hello"

        assert msgs[1].is_group is True
        assert msgs[1].participant_jid == "551188887777@s.whatsapp.net"
        assert msgs[1].participant_name == "Bob"
        assert msgs[1].quoted_id == "STANZA-1"
        assert msgs[1].quoted_text == "Hello"
        assert msgs[1].media is not None and msgs[1].media.loader is not None
        assert msgs[1].media.loader() == b"fake-jpg-data"

        # Traversal media path must never resolve outside the container folder
        assert msgs[2].msg_id.startswith("LOCALIMP_")
        assert msgs[2].media is not None and msgs[2].media.loader is None


class TestAndroidReader:
    def test_modern_android_schema_with_lid_map_and_media(self, tmp_dir):
        media_dir = tmp_dir / "Media" / "WhatsApp Audio"
        media_dir.mkdir(parents=True)
        (media_dir / "AUD-1.opus").write_bytes(b"oggopus")

        db_path = tmp_dir / "msgstore.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE jid (_id INTEGER PRIMARY KEY, raw_string TEXT);
            CREATE TABLE jid_map (lid_row_id INTEGER, jid_row_id INTEGER);
            CREATE TABLE chat (_id INTEGER PRIMARY KEY, jid_row_id INTEGER, subject TEXT, archived INTEGER);
            CREATE TABLE message (
                _id INTEGER PRIMARY KEY,
                chat_row_id INTEGER,
                from_me INTEGER,
                key_id TEXT,
                sender_jid_row_id INTEGER,
                message_type INTEGER,
                text_data TEXT,
                timestamp INTEGER,
                starred INTEGER,
                origin INTEGER
            );
            CREATE TABLE message_media (
                message_row_id INTEGER PRIMARY KEY,
                file_path TEXT,
                mime_type TEXT,
                file_size INTEGER,
                media_duration INTEGER,
                media_caption TEXT
            );
        """)
        conn.execute("INSERT INTO jid VALUES (1, '5511999990000@s.whatsapp.net')")
        conn.execute("INSERT INTO jid VALUES (2, '999888777@lid')")
        conn.execute("INSERT INTO jid_map VALUES (2, 1)")
        conn.execute("INSERT INTO chat VALUES (1, 2, 'Carlos', 0)")
        conn.execute(
            "INSERT INTO message VALUES (1, 1, 0, 'AND-1', 2, 2, '', 1700000000000, 0, 1)"
        )
        conn.execute(
            "INSERT INTO message_media VALUES (1, 'Media/WhatsApp Audio/AUD-1.opus', 'audio/ogg; codecs=opus', 7, 4, '')"
        )
        conn.commit()
        conn.close()

        chats, _contacts, lids, msgs_iter, _w = open_android_source(str(db_path))
        msgs = list(msgs_iter)
        assert lids == {"999888777@lid": "5511999990000@s.whatsapp.net"}
        assert len(chats) == 1
        assert len(msgs) == 1
        assert msgs[0].message_type == "audioMessage"
        assert msgs[0].timestamp == 1_700_000_000
        assert msgs[0].media is not None
        assert msgs[0].media.is_ptt is True
        assert msgs[0].media.loader() == b"oggopus"

    def test_legacy_android_schema(self, tmp_dir):
        db_path = tmp_dir / "msgstore.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE chat_list (key_remote_jid TEXT, subject TEXT, archived INTEGER);
            CREATE TABLE messages (
                _id INTEGER PRIMARY KEY,
                key_remote_jid TEXT,
                key_from_me INTEGER,
                key_id TEXT,
                data TEXT,
                timestamp INTEGER,
                media_wa_type INTEGER
            );
        """)
        conn.execute("INSERT INTO chat_list VALUES ('5511888881111@s.whatsapp.net', 'Ana', 0)")
        conn.execute(
            "INSERT INTO messages VALUES (1, '5511888881111@s.whatsapp.net', 1, 'LEG-1', 'Oi Ana', 1650000000000, 0)"
        )
        conn.commit()
        conn.close()

        chats, _contacts, _lids, msgs_iter, _w = open_android_source(str(db_path))
        msgs = list(msgs_iter)
        assert len(chats) == 1
        assert len(msgs) == 1
        assert msgs[0].from_me is True
        assert msgs[0].text == "Oi Ana"


class TestTxtExportReader:
    def test_reads_zip_with_ios_format_multiline_and_attachment(self, tmp_dir):
        zip_path = tmp_dir / "WhatsApp Chat - Maria.zip"
        chat_txt = (
            "[25/12/2025, 10:15:30 AM] Maria: Hello there\n"
            "Second line\n"
            "[25/12/2025, 10:16:00 AM] Gustavo: <attached: 0001-PHOTO.jpg>\n"
        )
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("_chat.txt", chat_txt)
            zf.writestr("0001-PHOTO.jpg", b"photo-bytes")

        chats, _contacts, _lids, msgs_iter, _w = open_txt_export_source(
            str(zip_path),
            target_chat_jid="5511999991234@s.whatsapp.net",
            target_chat_name="Maria",
            own_sender_name="Gustavo",
        )
        msgs = list(msgs_iter)
        assert chats[0].jid == "5511999991234@s.whatsapp.net"
        assert len(msgs) == 2
        assert msgs[0].from_me is False
        assert msgs[0].text == "Hello there\nSecond line"
        assert msgs[1].from_me is True
        assert msgs[1].message_type == "imageMessage"
        assert msgs[1].media is not None and msgs[1].media.loader() == b"photo-bytes"

    def test_requires_target_chat_jid(self, tmp_dir):
        txt = tmp_dir / "chat.txt"
        txt.write_text("12/05/2024, 14:30 - Maria: Oi\n", encoding="utf-8")
        with pytest.raises(LocalImportError) as exc:
            open_txt_export_source(str(txt), target_chat_jid="")
        assert exc.value.code == "target_chat_required"


class TestImportedNameSanitization:
    def test_ios_bidi_phone_partner_name_uses_real_push_name_or_blank(self, tmp_dir):
        folder = tmp_dir / "ios_bidi"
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
        bidi_phone_2 = "\u202a+1\u00a0(555)\u00a0123\u20114567\u202c"
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511999999999@s.whatsapp.net', ?, 0)", (bidi_phone_1,))
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (2, '15551234567@s.whatsapp.net', ?, 0)", (bidi_phone_2,))
        conn.execute("INSERT INTO ZWAPROFILEPUSHNAME VALUES ('5511999999999@s.whatsapp.net', 'Carlos')")
        t1 = 1_700_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'MSG-1', 0, 0, 'Oi', ?, 0)", (t1,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 2, 'MSG-2', 0, 0, 'Hi', ?, 0)", (t1 + 10,))
        conn.commit()
        conn.close()

        chats, contacts, _lids, msgs_iter, _w = open_ios_folder_source(str(folder))
        msgs = list(msgs_iter)

        chats_by_jid = {c.jid: c for c in chats}
        contacts_by_jid = {c.jid: c for c in contacts}
        msgs_by_id = {m.msg_id: m for m in msgs}

        assert chats_by_jid["5511999999999@s.whatsapp.net"].name == ""
        assert chats_by_jid["5511999999999@s.whatsapp.net"].push_name == "Carlos"
        assert contacts_by_jid["5511999999999@s.whatsapp.net"].name == ""
        assert contacts_by_jid["5511999999999@s.whatsapp.net"].push_name == "Carlos"
        assert msgs_by_id["MSG-1"].participant_name == "Carlos"

        assert chats_by_jid["15551234567@s.whatsapp.net"].name == ""
        assert chats_by_jid["15551234567@s.whatsapp.net"].push_name == ""
        assert "15551234567@s.whatsapp.net" not in contacts_by_jid
        assert msgs_by_id["MSG-2"].participant_name == ""


class TestSummarizeColumnGuards:
    def test_ios_summary_guards_missing_date_and_session_columns(self, tmp_dir):
        from core.local_history_import.ios_reader import summarize_ios_storage_chats

        no_date_db = tmp_dir / "ios_no_date.sqlite"
        conn = sqlite3.connect(no_date_db)
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT);
            CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZMESSAGETYPE INTEGER);
        """)
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511999991111@s.whatsapp.net', 'Ana')")
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 0)")
        conn.commit()
        conn.close()

        stats, _contacts, _lids = summarize_ios_storage_chats(str(no_date_db))
        assert len(stats) == 1
        assert stats[0][1] == 1
        assert stats[0][2] == 0

        no_session_db = tmp_dir / "ios_no_session.sqlite"
        conn = sqlite3.connect(no_session_db)
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT);
            CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZTEXT TEXT);
        """)
        conn.commit()
        conn.close()

        with pytest.raises(LocalImportError) as exc:
            summarize_ios_storage_chats(str(no_session_db))
        assert exc.value.code == "unsupported_format"

    def test_android_summary_guards_missing_timestamp_and_chat_columns(self, tmp_dir):
        from core.local_history_import.android_reader import summarize_android_chats

        modern_no_ts = tmp_dir / "android_modern_no_ts.db"
        conn = sqlite3.connect(modern_no_ts)
        conn.executescript("""
            CREATE TABLE jid (_id INTEGER PRIMARY KEY, raw_string TEXT);
            CREATE TABLE chat (_id INTEGER PRIMARY KEY, jid_row_id INTEGER, subject TEXT);
            CREATE TABLE message (_id INTEGER PRIMARY KEY, chat_row_id INTEGER, message_type INTEGER);
        """)
        conn.execute("INSERT INTO jid VALUES (1, '5511999991111@s.whatsapp.net')")
        conn.execute("INSERT INTO chat VALUES (1, 1, 'Bruno')")
        conn.execute("INSERT INTO message VALUES (1, 1, 0)")
        conn.commit()
        conn.close()

        stats, _contacts, _lids = summarize_android_chats(str(modern_no_ts))
        assert len(stats) == 1 and stats[0][1] == 1 and stats[0][2] == 0

        legacy_no_ts = tmp_dir / "android_legacy_no_ts.db"
        conn = sqlite3.connect(legacy_no_ts)
        conn.executescript("""
            CREATE TABLE messages (_id INTEGER PRIMARY KEY, key_remote_jid TEXT, media_wa_type INTEGER);
        """)
        conn.execute("INSERT INTO messages VALUES (1, '5511888882222@s.whatsapp.net', 0)")
        conn.commit()
        conn.close()

        stats_leg, _contacts, _lids = summarize_android_chats(str(legacy_no_ts))
        assert len(stats_leg) == 1 and stats_leg[0][1] == 1 and stats_leg[0][2] == 0

        legacy_bad = tmp_dir / "android_legacy_bad.db"
        conn = sqlite3.connect(legacy_bad)
        conn.executescript("CREATE TABLE messages (_id INTEGER PRIMARY KEY, data TEXT);")
        conn.commit()
        conn.close()

        with pytest.raises(LocalImportError) as exc:
            summarize_android_chats(str(legacy_bad))
        assert exc.value.code == "unsupported_format"


class TestStreamingPushdown:
    def test_ios_backup_pushdown_filters_media_index_and_preserves_ranges(self, tmp_dir, monkeypatch):
        import plistlib

        from core.local_history_import import ios_backup_crypto
        from core.local_history_import.ios_reader import open_ios_backup_source
        from core.local_history_import.models import CHAT_SCOPE_SELECTED

        bkp = tmp_dir / "ios_pushdown_bkp"
        bkp.mkdir()
        with open(bkp / "Manifest.plist", "wb") as stream:
            plistlib.dump({"IsEncrypted": False}, stream)

        chat_fid = "c" * 40
        pic1_fid = "d" * 40
        pic2_fid = "e" * 40
        for fid, data in ((pic1_fid, b"pic-ana"), (pic2_fid, b"pic-bob")):
            sub = bkp / fid[:2]
            sub.mkdir(exist_ok=True)
            (sub / fid).write_bytes(data)

        sub = bkp / chat_fid[:2]
        sub.mkdir(exist_ok=True)
        conn = sqlite3.connect(sub / chat_fid)
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INTEGER, ZMOVIEDURATION INTEGER);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL, ZMEDIAITEM INTEGER
            );
        """)
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511999990001@s.whatsapp.net', 'Ana', 0)")
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (2, '5511999990002@s.whatsapp.net', 'Bob', 0)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (10, 'Media/ana/pic1.jpg', 'AnaPic', 7, 0)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (20, 'Media/bob/pic2.jpg', 'BobPic', 7, 0)")
        t1 = 1_700_000_000 - APPLE_CORE_DATA_EPOCH
        t2 = 1_710_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'A1', 0, 1, 'Ana', ?, 10)", (t1,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 2, 'B1', 0, 1, 'Bob', ?, 20)", (t2,))
        conn.commit()
        conn.close()

        m = sqlite3.connect(bkp / "Manifest.db")
        m.execute("CREATE TABLE Files (fileID TEXT, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
        domain = "AppDomainGroup-group.net.whatsapp.WhatsApp.shared"
        m.executemany(
            "INSERT INTO Files VALUES (?, ?, ?, 1, NULL)",
            [
                (chat_fid, domain, "ChatStorage.sqlite"),
                (pic1_fid, domain, "Message/Media/ana/pic1.jpg"),
                (pic2_fid, domain, "Message/Media/bob/pic2.jpg"),
            ],
        )
        m.commit()
        m.close()

        load_calls = []
        orig_load = ios_backup_crypto.IosBackupExtractor.load_media_index

        def _spy_load(self, needed_rel_paths=None, cancel_check=None, *, include_blobs=True):
            res = orig_load(
                self,
                needed_rel_paths=needed_rel_paths,
                cancel_check=cancel_check,
                include_blobs=include_blobs,
            )
            load_calls.append((needed_rel_paths, set(res.keys())))
            return res

        monkeypatch.setattr(ios_backup_crypto.IosBackupExtractor, "load_media_index", _spy_load)

        # include_media=False must never scan Manifest.db for media
        _c, _ct, _l, it_nomedia, _w = open_ios_backup_source(
            str(bkp),
            include_media=False,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999990001@s.whatsapp.net",),
        )
        msgs_nm = list(it_nomedia)
        assert [m.msg_id for m in msgs_nm] == ["A1"]
        assert load_calls == []
        # Non-empty filtered reads defer the full-table aggregate.
        assert it_nomedia.source_message_count == 0

        # include_media=True loads only Ana's media path
        _c, _ct, _l, it_media, _w = open_ios_backup_source(
            str(bkp),
            include_media=True,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999990001@s.whatsapp.net",),
        )
        msgs_m = list(it_media)
        assert [m.msg_id for m in msgs_m] == ["A1"]
        assert msgs_m[0].media is not None and msgs_m[0].media.loader() == b"pic-ana"
        assert len(load_calls) == 1
        assert load_calls[0][0] == {"Media/ana/pic1.jpg"}
        assert "Media/bob/pic2.jpg" not in load_calls[0][1]

        # Empty period reports source bounds and period_has_matches=False
        _c, _ct, _l, it_empty, _w = open_ios_backup_source(
            str(bkp),
            include_media=False,
            date_from_ts=1_600_000_000,
            date_to_ts=1_600_001_000,
        )
        assert list(it_empty) == []
        assert it_empty.source_message_count == 2
        assert it_empty.source_earliest_ts == 1_700_000_000
        assert it_empty.source_latest_ts == 1_710_000_000
        assert it_empty.period_has_matches is False

        # Matching period but empty selected chat sets period_has_matches=True
        _c, _ct, _l, it_filter_empty, _w = open_ios_backup_source(
            str(bkp),
            include_media=False,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999990002@s.whatsapp.net",),
            date_from_ts=1_699_999_000,
            date_to_ts=1_700_001_000,
        )
        assert list(it_filter_empty) == []
        assert it_filter_empty.period_has_matches is True

    def test_android_modern_and_legacy_pushdown_and_cancel(self, tmp_dir):
        from core.local_history_import.models import CHAT_SCOPE_SELECTED

        modern_db = tmp_dir / "android_push_modern.db"
        cm = sqlite3.connect(modern_db)
        cm.executescript("""
            CREATE TABLE jid (_id INTEGER PRIMARY KEY, raw_string TEXT);
            CREATE TABLE chat (_id INTEGER PRIMARY KEY, jid_row_id INTEGER, subject TEXT, archived INTEGER);
            CREATE TABLE message (_id INTEGER PRIMARY KEY, chat_row_id INTEGER, from_me INTEGER, key_id TEXT, message_type INTEGER, text_data TEXT, timestamp INTEGER);
        """)
        cm.execute("INSERT INTO jid VALUES (1, '5511999990001@s.whatsapp.net')")
        cm.execute("INSERT INTO jid VALUES (2, '5511999990002@s.whatsapp.net')")
        cm.execute("INSERT INTO chat VALUES (1, 1, 'Ana', 0)")
        cm.execute("INSERT INTO chat VALUES (2, 2, 'Bob', 0)")
        cm.execute("INSERT INTO message VALUES (1, 1, 0, 'M1', 0, 'Oi', 1700000000000)")
        cm.execute("INSERT INTO message VALUES (2, 2, 0, 'M2', 0, 'Hi', 1710000000000)")
        cm.commit()
        cm.close()

        _c, _ct, _l, it_m, _w = open_android_source(
            str(modern_db),
            include_media=False,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999990001@s.whatsapp.net",),
        )
        assert [m.msg_id for m in it_m] == ["M1"]
        # Non-empty filtered reads defer the full-table aggregate.
        assert it_m.source_message_count == 0

        _c, _ct, _l, it_m_all, _w = open_android_source(
            str(modern_db),
            include_media=False,
        )
        assert len(list(it_m_all)) == 2
        assert it_m_all.source_message_count == 2
        assert it_m_all.source_earliest_ts == 1_700_000_000
        assert it_m_all.source_latest_ts == 1_710_000_000

        _c, _ct, _l, it_cancel, _w = open_android_source(
            str(modern_db),
            include_media=False,
            cancel_check=lambda: True,
        )
        with pytest.raises(LocalImportError) as exc:
            list(it_cancel)
        assert exc.value.code == "cancelled"

        legacy_db = tmp_dir / "android_push_legacy.db"
        cl = sqlite3.connect(legacy_db)
        cl.executescript("""
            CREATE TABLE messages (_id INTEGER PRIMARY KEY, key_remote_jid TEXT, key_from_me INTEGER, key_id TEXT, data TEXT, timestamp INTEGER, media_wa_type INTEGER);
        """)
        cl.execute("INSERT INTO messages VALUES (1, '5511999990001@s.whatsapp.net', 0, 'L1', 'Oi', 1700000000000, 0)")
        cl.execute("INSERT INTO messages VALUES (2, '5511999990002@s.whatsapp.net', 0, 'L2', 'Hi', 1710000000000, 0)")
        cl.commit()
        cl.close()

        _c, _ct, _l, it_l, _w = open_android_source(
            str(legacy_db),
            include_media=False,
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999990002@s.whatsapp.net",),
        )
        assert [m.msg_id for m in it_l] == ["L2"]
        assert it_l.source_message_count == 0

        _c, _ct, _l, it_l_empty, _w = open_android_source(
            str(legacy_db),
            include_media=False,
            date_from_ts=1_900_000_000,
        )
        assert list(it_l_empty) == []
        assert it_l_empty.source_message_count == 2
        assert it_l_empty.source_earliest_ts == 1_700_000_000
        assert it_l_empty.source_latest_ts == 1_710_000_000

    def test_ios_backup_zero_copy_sha1_pk_lookup_and_allowed_media_kinds(self, tmp_dir):
        import hashlib
        import plistlib

        from core.local_history_import.ios_backup_crypto import IosBackupExtractor, WHATSAPP_DOMAINS
        from core.local_history_import.ios_reader import open_ios_backup_source
        from core.local_history_import.models import CHAT_SCOPE_SELECTED

        bkp = tmp_dir / "ios_zerocopy_bkp"
        bkp.mkdir()
        with open(bkp / "Manifest.plist", "wb") as stream:
            plistlib.dump({"IsEncrypted": False}, stream)

        domain = WHATSAPP_DOMAINS[0]
        chat_fid = hashlib.sha1(f"{domain}-ChatStorage.sqlite".encode("utf-8")).hexdigest()
        contacts_fid = hashlib.sha1(f"{domain}-ContactsV2.sqlite".encode("utf-8")).hexdigest()
        audio_rel = "Message/Media/5511999990001@s.whatsapp.net/a.opus"
        photo_rel = "Message/Media/5511999990001@s.whatsapp.net/p.jpg"
        audio_fid = hashlib.sha1(f"{domain}-{audio_rel}".encode("utf-8")).hexdigest()
        photo_fid = hashlib.sha1(f"{domain}-{photo_rel}".encode("utf-8")).hexdigest()
        synth_rel = "Message/Media/5511999990001@s.whatsapp.net/synth.opus"
        synth_fid = "c" * 40  # non-SHA1 synthetic ID to verify exact relativePath fallback

        def _blob_path(fid: str):
            p = bkp / fid[:2] / fid
            p.parent.mkdir(parents=True, exist_ok=True)
            return p

        chat_blob_path = _blob_path(chat_fid)
        cc = sqlite3.connect(chat_blob_path)
        cc.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INTEGER, ZMOVIEDURATION INTEGER);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL, ZSTARRED INTEGER, ZMEDIAITEM INTEGER
            );
        """)
        cc.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511999990001@s.whatsapp.net', 'Ana', 0)")
        cc.execute("INSERT INTO ZWACHATSESSION VALUES (2, '5511999990002@s.whatsapp.net', 'Bob', 0)")
        cc.execute("INSERT INTO ZWAMEDIAITEM VALUES (10, 'Media/5511999990001@s.whatsapp.net/a.opus', 'Aud', 11, 2)")
        cc.execute("INSERT INTO ZWAMEDIAITEM VALUES (11, 'Media/5511999990001@s.whatsapp.net/p.jpg', 'Pic', 22, 0)")
        t1 = 1_720_000_000 - APPLE_CORE_DATA_EPOCH
        cc.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'A1', 0, 3, '', ?, 0, 10)", (t1,))
        cc.execute("INSERT INTO ZWAMESSAGE VALUES (2, 1, 'P1', 0, 1, '', ?, 0, 11)", (t1 + 5,))
        cc.execute("INSERT INTO ZWAMESSAGE VALUES (3, 2, 'B1', 0, 0, 'Hi', ?, 0, NULL)", (t1 + 10,))
        cc.commit()
        cc.close()

        contacts_blob_path = _blob_path(contacts_fid)
        ct = sqlite3.connect(contacts_blob_path)
        ct.execute("CREATE TABLE ZWAADDRESSBOOKCONTACT (ZWHATSAPPID TEXT, ZFULLNAME TEXT)")
        ct.commit()
        ct.close()

        _blob_path(audio_fid).write_bytes(b"audio-bytes")
        _blob_path(photo_fid).write_bytes(b"photo-bytes")
        _blob_path(synth_fid).write_bytes(b"synth-bytes")

        mc = sqlite3.connect(bkp / "Manifest.db")
        mc.execute(
            "CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)"
        )
        mc.executemany(
            "INSERT INTO Files VALUES (?, ?, ?, 1, ?)",
            [
                (chat_fid, domain, "ChatStorage.sqlite", b"dummy"),
                (contacts_fid, domain, "ContactsV2.sqlite", b"dummy"),
                (audio_fid, domain, audio_rel, b"blob-audio"),
                (photo_fid, domain, photo_rel, b"blob-photo"),
                (synth_fid, domain, synth_rel, b"blob-synth"),
            ],
        )
        mc.commit()
        mc.close()

        with IosBackupExtractor(str(bkp)) as ext:
            chat_dest, contacts_dest, _m = ext.extract_whatsapp_databases(include_media_index=False)
            assert ext._uses_apple_sha1_ids is True
            assert os.path.samefile(chat_dest, chat_blob_path)
            assert os.path.samefile(contacts_dest, contacts_blob_path)

            idx = ext.load_media_index(
                {
                    "Media/5511999990001@s.whatsapp.net/a.opus",
                    "Media/5511999990001@s.whatsapp.net/deleted_missing.opus",
                },
                include_blobs=False,
            )
            assert idx["Media/5511999990001@s.whatsapp.net/a.opus"] == (audio_fid, None)
            # Non-SHA1 synthetic entry is NOT scanned via unindexed fallback on real Apple SHA-1 backups.
            assert "Media/5511999990001@s.whatsapp.net/synth.opus" not in idx
            assert "Media/5511999990001@s.whatsapp.net/p.jpg" not in idx

        # Non-empty WAL (>32 bytes) extracts once and reuses session cache across openings.
        from core.local_history_import.ios_backup_crypto import clear_ios_extracted_db_cache

        bkp_wal = tmp_dir / "ios_wal_cached_bkp"
        bkp_wal.mkdir()
        with open(bkp_wal / "Manifest.plist", "wb") as stream:
            plistlib.dump({"IsEncrypted": False}, stream)
        wal_fid = hashlib.sha1(f"{domain}-ChatStorage.sqlite-wal".encode("utf-8")).hexdigest()
        for fid, src_p in ((chat_fid, chat_blob_path),):
            dst_p = bkp_wal / fid[:2] / fid
            dst_p.parent.mkdir(parents=True, exist_ok=True)
            dst_p.write_bytes(src_p.read_bytes())
        wal_p = bkp_wal / wal_fid[:2] / wal_fid
        wal_p.parent.mkdir(parents=True, exist_ok=True)
        wal_p.write_bytes(b"\x00" * 64)  # >32B non-empty WAL placeholder (valid 0-frame header prefix)
        mw = sqlite3.connect(bkp_wal / "Manifest.db")
        mw.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
        mw.executemany(
            "INSERT INTO Files VALUES (?, ?, ?, 1, NULL)",
            [
                (chat_fid, domain, "ChatStorage.sqlite"),
                (wal_fid, domain, "ChatStorage.sqlite-wal"),
            ],
        )
        mw.commit()
        mw.close()

        clear_ios_extracted_db_cache()
        try:
            with IosBackupExtractor(str(bkp_wal)) as ext1:
                c1, ct1, _ = ext1.extract_whatsapp_databases(
                    include_media_index=False, include_contacts=False
                )
                assert ct1 == ""
                assert not os.path.samefile(c1, bkp_wal / chat_fid[:2] / chat_fid)
            with IosBackupExtractor(str(bkp_wal)) as ext2:
                c2, _ct2, _ = ext2.extract_whatsapp_databases(
                    include_media_index=False, include_contacts=False
                )
                assert c2 == c1 and os.path.isfile(c2)
        finally:
            clear_ios_extracted_db_cache()
        assert not os.path.exists(c1)

        _c, _ct, _l, it_audio, _w = open_ios_backup_source(
            str(bkp),
            include_media=True,
            allowed_media_kinds=frozenset({"audio"}),
            chat_scope=CHAT_SCOPE_SELECTED,
            selected_chat_jids=("5511999990001@s.whatsapp.net",),
            for_preview=True,
        )
        rows = list(it_audio)
        assert [r.msg_id for r in rows] == ["A1", "P1"]
        # Photo media path must not have been loaded from Manifest.db when only audio is allowed.
        by_id = {r.msg_id: r for r in rows}
        assert by_id["A1"].media is not None and by_id["A1"].media.loader is not None
        assert by_id["P1"].media is not None and by_id["P1"].media.loader is None
        # Filtered non-empty reads defer the full-table aggregate.
        assert it_audio.source_message_count == 0

    def test_ios_media_metadata_preserves_mimetype_extension_and_non_ptt_audio(self, tmp_path):
        from core.local_history_import.ios_reader import open_ios_folder_source

        folder = tmp_path / "ios_mime"
        media = folder / "Media"
        media.mkdir(parents=True)
        (media / "doc1.pdf").write_bytes(b"%PDF-1.4")
        (media / "song.mp3").write_bytes(b"ID3mp3")
        (media / "voice.opus").write_bytes(b"OggS")

        conn = sqlite3.connect(folder / "ChatStorage.sqlite")
        conn.executescript("""
            CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, ZARCHIVED INTEGER);
            CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZFILESIZE INTEGER, ZMOVIEDURATION INTEGER, ZVCARDSTRING TEXT);
            CREATE TABLE ZWAMESSAGE (
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZSTANZAID TEXT, ZISFROMME INTEGER,
                ZMESSAGETYPE INTEGER, ZTEXT TEXT, ZMESSAGEDATE REAL, ZSTARRED INTEGER, ZMEDIAITEM INTEGER
            );
        """)
        conn.execute("INSERT INTO ZWACHATSESSION VALUES (1, '5511999990001@s.whatsapp.net', 'Ana', 0)")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (10, 'Media/doc1.pdf', 'Boleto', 8, 0, 'application/pdf')")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (11, 'Media/song.mp3', 'Musica', 6, 120, 'audio/mpeg')")
        conn.execute("INSERT INTO ZWAMEDIAITEM VALUES (12, 'Media/voice.opus', '', 4, 5, '')")
        t1 = 1_700_000_000 - APPLE_CORE_DATA_EPOCH
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (1, 1, 'D1', 0, 8, '', ?, 0, 10)", (t1,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (2, 1, 'M1', 0, 3, '', ?, 0, 11)", (t1 + 10,))
        conn.execute("INSERT INTO ZWAMESSAGE VALUES (3, 1, 'V1', 0, 3, '', ?, 0, 12)", (t1 + 20,))
        conn.commit()
        conn.close()

        _c, _ct, _l, it, _w = open_ios_folder_source(str(folder), include_media=True)
        by_id = {m.msg_id: m for m in it}
        assert by_id["D1"].media.filename == "Boleto.pdf"
        assert by_id["D1"].media.mimetype == "application/pdf"
        assert by_id["M1"].media.filename == "Musica.mp3"
        assert by_id["M1"].media.mimetype == "audio/mpeg"
        assert by_id["M1"].media.is_ptt is False
        assert by_id["V1"].media.mimetype == "audio/ogg; codecs=opus"
        assert by_id["V1"].media.is_ptt is True

    def test_android_crypt15_session_cache_reuses_decrypted_db_and_clears(self, tmp_path, monkeypatch):
        from core.local_history_import import android_reader as ar

        ar.clear_android_decrypted_db_cache()
        fake_crypt = tmp_path / "msgstore.db.crypt15"
        fake_crypt.write_bytes(b"not-sqlite-crypt15-payload")

        decrypt_calls = []

        def _fake_decrypt(src, dst, _key):
            decrypt_calls.append((src, dst))
            conn = sqlite3.connect(dst)
            conn.executescript("""
                CREATE TABLE jid (_id INTEGER PRIMARY KEY, raw_string TEXT);
                CREATE TABLE chat (_id INTEGER PRIMARY KEY, jid_row_id INTEGER, subject TEXT, archived INTEGER);
                CREATE TABLE message (_id INTEGER PRIMARY KEY, chat_row_id INTEGER, from_me INTEGER, key_id TEXT, timestamp INTEGER, message_type INTEGER, text_data TEXT);
                CREATE TABLE message_media (message_row_id INTEGER, file_path TEXT, file_size INTEGER);
            """)
            conn.execute("INSERT INTO jid VALUES (1, '5511999990001@s.whatsapp.net')")
            conn.execute("INSERT INTO chat VALUES (1, 1, 'Ana', 0)")
            conn.execute("INSERT INTO message VALUES (1, 1, 0, 'M1', 1700000000000, 0, 'oi')")
            conn.commit()
            conn.close()

        monkeypatch.setattr(ar, "decrypt_crypt15", _fake_decrypt)
        key = "0" * 64
        chats, _contacts, _lids = ar.summarize_android_chats(str(fake_crypt), hex_key=key)
        assert len(chats) == 1
        preview = ar.summarize_android_preview(str(fake_crypt), hex_key=key)
        assert preview is not None and preview[1] == 1
        # Decrypted only once across both calls!
        assert len(decrypt_calls) == 1

        # Clearing cache forces a fresh decryption on the next call.
        ar.clear_android_decrypted_db_cache()
        ar.summarize_android_chats(str(fake_crypt), hex_key=key)
        assert len(decrypt_calls) == 2
        ar.clear_android_decrypted_db_cache()

    def test_release_decrypted_caches_deletes_the_decrypted_android_copy(self, tmp_path, monkeypatch):
        from core.local_history_import import android_reader as ar
        from core.local_history_import import importer

        ar.clear_android_decrypted_db_cache()
        fake_crypt = tmp_path / "msgstore.db.crypt15"
        fake_crypt.write_bytes(b"payload")

        def _fake_decrypt(_src, dst, _key):
            sqlite3.connect(dst).close()

        monkeypatch.setattr(ar, "decrypt_crypt15", _fake_decrypt)
        decrypted = ar._get_or_decrypt_android_db(str(fake_crypt), "0" * 64)
        assert os.path.isfile(decrypted)

        importer.release_decrypted_caches()

        assert not os.path.exists(os.path.dirname(decrypted))

    def test_release_decrypted_caches_never_raises(self, monkeypatch):
        from core.local_history_import import importer

        released = []

        def _boom():
            raise OSError("locked")

        monkeypatch.setattr(importer, "clear_ios_extracted_db_cache", _boom)
        monkeypatch.setattr(importer, "clear_android_decrypted_db_cache", lambda: released.append(1))

        importer.release_decrypted_caches()

        assert released == [1]
