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
