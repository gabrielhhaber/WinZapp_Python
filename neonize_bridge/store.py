"""The bridge's storage (SQLite): neonize has no chat list nor on-demand history
reading, so the bridge stores what arrives (history packages and live messages)
and answers list-chats / get-messages from here."""
import contextlib
import json
import sqlite3
import threading
import time

import msgmap
import unread_rule


def _is_channel(jid):
    """A channel (newsletter) is not a conversation: the store keeps nothing of it,
    whichever path (live message, history, phone state notice) brings it."""
    return str(jid or "").endswith("@newsletter")

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats(
    jid TEXT PRIMARY KEY, name TEXT DEFAULT '', ts INTEGER DEFAULT 0,
    unread INTEGER DEFAULT 0, archived INTEGER DEFAULT 0,
    pinned INTEGER DEFAULT 0, muted INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS contacts(
    jid TEXT PRIMARY KEY, name TEXT DEFAULT '', pushname TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS msgs(
    chat TEXT NOT NULL, id TEXT NOT NULL, ts INTEGER NOT NULL, data TEXT NOT NULL,
    raw BLOB, PRIMARY KEY(chat, id));
CREATE INDEX IF NOT EXISTS msgs_by_date ON msgs(chat, ts);
-- receipts, reactions, edits and message-ack look a message up by id alone;
-- without this each lookup scanned every message (300 ms on 228k), under the
-- store's lock, and the routes waiting on it stalled the bridge's loop
CREATE INDEX IF NOT EXISTS msgs_by_id ON msgs(id);
CREATE TABLE IF NOT EXISTS pinned(
    msg TEXT PRIMARY KEY, chat TEXT NOT NULL, ts INTEGER DEFAULT 0, duration INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS votes(
    msg TEXT NOT NULL, who TEXT NOT NULL, ids TEXT NOT NULL, ts INTEGER DEFAULT 0,
    PRIMARY KEY(msg, who));
CREATE TABLE IF NOT EXISTS event_secrets(
    msg TEXT PRIMARY KEY, chat TEXT NOT NULL, senders TEXT NOT NULL, secret BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS event_responses(
    msg TEXT NOT NULL, who TEXT NOT NULL, response INTEGER NOT NULL,
    guests INTEGER DEFAULT 0, ts INTEGER DEFAULT 0, PRIMARY KEY(msg, who));
CREATE TABLE IF NOT EXISTS reactions(
    msg TEXT NOT NULL, who TEXT NOT NULL, emoji TEXT NOT NULL, ts INTEGER DEFAULT 0,
    PRIMARY KEY(msg, who));
CREATE TABLE IF NOT EXISTS receipts(
    msg TEXT NOT NULL, who TEXT NOT NULL, stage TEXT NOT NULL, ts INTEGER DEFAULT 0,
    PRIMARY KEY(msg, who, stage));
CREATE TABLE IF NOT EXISTS comments(
    chat TEXT NOT NULL, id TEXT NOT NULL, parent_id TEXT NOT NULL,
    author TEXT DEFAULT '', ts INTEGER DEFAULT 0, type TEXT NOT NULL,
    body TEXT DEFAULT '', from_me INTEGER DEFAULT 0, parent_serial TEXT DEFAULT '',
    PRIMARY KEY(chat, id));
CREATE INDEX IF NOT EXISTS comments_by_parent ON comments(chat, parent_id, ts);
-- a channel's updates, as a cache of what WhatsApp answered (channel_updates.py):
-- never chats/msgs, so a channel never becomes a conversation
CREATE TABLE IF NOT EXISTS channel_posts(
    channel TEXT NOT NULL, id TEXT NOT NULL, server_id INTEGER NOT NULL,
    ts INTEGER DEFAULT 0, data TEXT NOT NULL, raw BLOB, upto INTEGER DEFAULT 0,
    PRIMARY KEY(channel, id));
CREATE INDEX IF NOT EXISTS channel_posts_by_server_id ON channel_posts(channel, server_id);
CREATE TABLE IF NOT EXISTS lid_map(
    lid TEXT PRIMARY KEY, pn TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS lid_map_by_pn ON lid_map(pn);
-- messages WhatsApp holds to reveal later (scheduled_messages.py): never in msgs
-- until the server reveals them; the list and the unschedule survive a restart
CREATE TABLE IF NOT EXISTS scheduled_messages(
    rkid TEXT PRIMARY KEY, chat TEXT NOT NULL, id TEXT NOT NULL, text TEXT NOT NULL,
    due INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending');
CREATE INDEX IF NOT EXISTS scheduled_messages_by_chat ON scheduled_messages(chat, status);
-- stickers this account sent, from any of its devices: the "Recent" list of
-- the sticker picker (stickers.py), newest first, by the sticker's filehash.
-- An empty `raw` is one taken out of the list at `ts`: older messages that come
-- back from the history do not bring it back, a newer send does
CREATE TABLE IF NOT EXISTS recent_stickers(
    filehash TEXT PRIMARY KEY, ts INTEGER NOT NULL, raw BLOB NOT NULL);
-- what each sticker seen shows (emojis, label, animated), as JSON, by filehash:
-- a favourite in the app state has none of it (stickers.py)
CREATE TABLE IF NOT EXISTS sticker_words(
    filehash TEXT PRIMARY KEY, ts INTEGER NOT NULL, words TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS sticker_words_by_ts ON sticker_words(ts, filehash);
-- what each member of a group says of themselves (member_tags.py); an empty tag
-- is one that was removed at `ts`
CREATE TABLE IF NOT EXISTS member_tags(
    chat TEXT NOT NULL, who TEXT NOT NULL, tag TEXT NOT NULL, ts INTEGER NOT NULL,
    PRIMARY KEY(chat, who));
"""

# Databases written before the bridge's names were in English use these table and
# column names; they are renamed in place, so no stored message is lost.
LEGACY_TABLES = {"fixadas": "pinned", "votos": "votes", "reacoes": "reactions",
                 "recibos": "receipts", "comentarios": "comments"}
LEGACY_COLUMNS = {"pinned": {"duracao": "duration"}, "votes": {"quem": "who"},
                  "reactions": {"quem": "who"}, "receipts": {"quem": "who", "etapa": "stage"},
                  "comments": {"serial_pai": "parent_serial"}}
LEGACY_INDEXES = ("msgs_por_data", "comentarios_por_pai")


#: stickers whose words are kept, the oldest dropped first (~100 bytes each)
STICKER_WORDS_KEPT = 20000
#: recent stickers kept, the ones taken out of the list included (30 are shown)
RECENT_STICKERS_KEPT = 200
#: what a sticker says about itself beyond its file
STICKER_WORDS = ("emojis", "accessibilityLabel", "isAnimated", "isAvatar", "isAiSticker")


def sticker_words_of(sticker) -> dict:
    """The STICKER_WORDS a sticker (stored message or descriptor) has."""
    return {k: sticker[k] for k in STICKER_WORDS if sticker.get(k)}


def sticker_words_rows(rows):
    """(filehash, ts, words) of the stickers among stored rows that say
    something about themselves, sent or received."""
    return [(row[1]["filehash"], int(row[1].get("t") or 0), sticker_words_of(row[1]))
            for row in rows
            if isinstance(row[1], dict) and row[1].get("type") == "sticker"
            and row[1].get("filehash") and sticker_words_of(row[1])]


def recent_sticker_rows(rows):
    """(filehash, ts, raw) of the stickers among stored rows that this account
    sent and whose keys are kept: what the "Recent" stickers list holds."""
    out = []
    for row in rows:
        wpp = row[1]
        raw = row[2] if len(row) > 2 else None
        if (raw and isinstance(wpp, dict) and wpp.get("type") == "sticker"
                and wpp.get("fromMe") and wpp.get("filehash")):
            out.append((wpp["filehash"], int(wpp.get("t") or 0), raw))
    return out


def migrate_legacy_schema(conn):
    """Renames the tables, columns and indexes of a database created with the
    old names. Safe to run on a database that has the new names already."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for old, new in LEGACY_TABLES.items():
        if old in tables and new not in tables:
            conn.execute(f"ALTER TABLE {old} RENAME TO {new}")
    for table, columns in LEGACY_COLUMNS.items():
        present = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for old, new in columns.items():
            if old in present and new not in present:
                conn.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in ("votes", "reactions"):    # the own account used to be stored as "eu"
        if table in tables:
            conn.execute(f"UPDATE OR IGNORE {table} SET who='me' WHERE who='eu'")
    for index in LEGACY_INDEXES:
        conn.execute(f"DROP INDEX IF EXISTS {index}")
    conn.commit()

# Messages the bridge makes up from events (system_messages.py):
# nobody's to read nor to mark as read.
SYSTEM_TYPES = ("gp2", "call_log")

def _phone_key(jid):
    text = str(jid or "").strip()
    if text.endswith("@c.us"):
        return text[:-len("@c.us")] + "@s.whatsapp.net"
    return text


CHAT_FIELDS = {"name", "ts", "unread", "marked_unread", "archived", "pinned", "muted", "locked",
               "ephemeral", "ephemeral_ts", "history_end", "omitted", "account_lid"}


#: receipt stage -> WhatsApp Web ack
STAGE_ACK = {"delivered": 2, "read": 3, "played": 4}


def _row_of(rows, chat):
    """The (chat, message) of `rows` filed under `chat`, else the list copy of
    the contact that `chat` is an address of; None if neither."""
    address = msgmap.jid_wpp(chat)
    return (next((r for r in rows if r[0] == chat), None)
            or next((r for r in rows if address in (r[1].get("broadcastRecipient") or ())), None))


def receipts_ack(receipts):
    """The highest ack among the receipts [(who, stage, ts)]; 1 (sent) if none
    arrived."""
    return max([1] + [STAGE_ACK.get(stage, 1) for _, stage, _ in receipts])


def _not_activity(alias):
    """SQL: the row is a group notice (`gp2`) or a 'delete for everyone' notice
    (`revoked` naming its target; the deleted original does not name one)."""
    return (f"(IFNULL(json_extract({alias}.data, '$.type'), '') = 'gp2' OR "
            f"(IFNULL(json_extract({alias}.data, '$.type'), '') = 'revoked' AND "
            f"json_extract({alias}.data, '$.protocolMessageKey') IS NOT NULL))")


def lower_dates_raised_by_notices(conn):
    """A chat whose date came from a group notice (`gp2`: someone joined, left,
    was promoted...) or from a 'delete for everyone' notice goes back to the
    date of its newest real message, which is where the client sorts it; with no
    real message stored, to 0, and the client sorts it by the messages it holds
    itself (it never lowers a chat below those, chats_store). Only when the
    notice is the newest thing stored: a date from elsewhere (a history sync) is
    left alone. Returns how many chats moved."""
    cursor = conn.execute(f"""
        UPDATE chats SET ts = IFNULL((
            SELECT MAX(m.ts) FROM msgs m
            WHERE m.chat = chats.jid AND NOT {_not_activity("m")}), 0)
        WHERE EXISTS (SELECT 1 FROM msgs g WHERE g.chat = chats.jid AND g.ts = chats.ts
                      AND {_not_activity("g")})
          AND NOT EXISTS (SELECT 1 FROM msgs r WHERE r.chat = chats.jid AND r.ts >= chats.ts
                          AND NOT {_not_activity("r")})""")
    conn.commit()
    return cursor.rowcount


class Store:
    def __init__(self, path):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._batch_depth = 0       # batch() blocks open on the thread holding the lock
        with self._lock:
            # Offline delivery performs thousands of small durable commits.
            # WAL avoids recreating/flushing a rollback journal for each one
            # and lets snapshot readers proceed while the bridge is writing.
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=FULL")
            migrate_legacy_schema(self._conn)
            self._conn.executescript(SCHEMA)
            try:    # databases created before the locked column
                self._conn.execute("ALTER TABLE chats ADD COLUMN locked INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            try:    # databases created before the raw column
                self._conn.execute("ALTER TABLE msgs ADD COLUMN raw BLOB")
            except sqlite3.OperationalError:
                pass
            for column in ("kind TEXT NOT NULL DEFAULT 'text'", "payload BLOB"):
                try:    # scheduled photos and videos (scheduled_messages.py)
                    self._conn.execute(f"ALTER TABLE scheduled_messages ADD COLUMN {column}")
                except sqlite3.OperationalError:
                    pass
            try:    # databases created before this column
                self._conn.execute("ALTER TABLE chats ADD COLUMN read_ts INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            try:    # "mark as unread": what only a state notice undoes (read_receipts.py)
                self._conn.execute("ALTER TABLE chats ADD COLUMN marked_unread INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            # the chat's temporary-messages timer, in seconds (chat_timers.py)
            for column in ("ephemeral", "ephemeral_ts"):
                try:
                    self._conn.execute(f"ALTER TABLE chats ADD COLUMN {column} INTEGER DEFAULT 0")
                except sqlite3.OperationalError:
                    pass
            for column in ("privacy", "privacy_ts"):    # advanced_privacy.py
                try:
                    self._conn.execute(f"ALTER TABLE chats ADD COLUMN {column} INTEGER DEFAULT 0")
                except sqlite3.OperationalError:
                    pass
            try:    # the chat's endOfHistoryTransferType, from the history (older_history.py)
                self._conn.execute("ALTER TABLE chats ADD COLUMN history_end INTEGER")
            except sqlite3.OperationalError:
                pass
            try:    # the anchor the phone answered with nothing new (older_history.py)
                self._conn.execute("ALTER TABLE chats ADD COLUMN history_exhausted TEXT")
            except sqlite3.OperationalError:
                pass
            try:    # omitted metadata history flag + account LID (omitted_history.py)
                self._conn.execute("ALTER TABLE chats ADD COLUMN omitted INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            try:
                self._conn.execute("ALTER TABLE chats ADD COLUMN account_lid TEXT DEFAULT ''")
            except sqlite3.OperationalError:
                pass
            try:    # newest message known to exist but not stored (chat_actions.chat_range)
                self._conn.execute("ALTER TABLE chats ADD COLUMN seen_ts INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            try:    # how far up a cached channel update's answer reached (channel_updates.py)
                self._conn.execute("ALTER TABLE channel_posts ADD COLUMN upto INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            lower_dates_raised_by_notices(self._conn)

    def close(self):
        """Releases the file (on Windows a folder with an open database cannot be deleted)."""
        with self._lock:
            self._conn.close()

    # ---------------------------------------------------------- chats
    def chat(self, jid, **fields):
        """Creates the chat if it does not exist and writes only the given fields."""
        if _is_channel(jid):
            return
        fields = {k: v for k, v in fields.items() if k in CHAT_FIELDS}
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO chats(jid) VALUES (?)", (jid,))
            if fields:
                sets = ", ".join(f"{k}=?" for k in fields)
                self._conn.execute(f"UPDATE chats SET {sets} WHERE jid=?",
                                   (*fields.values(), jid))
            self._commit()

    def chat_timer(self, jid):
        """(seconds, setting timestamp) of the chat's temporary messages; None
        when the chat is not stored. (0, ...) is off."""
        with self._lock:
            r = self._conn.execute(
                "SELECT ephemeral, ephemeral_ts FROM chats WHERE jid=?", (jid,)).fetchone()
        return None if r is None else (int(r["ephemeral"] or 0), int(r["ephemeral_ts"] or 0))

    def chat_privacy(self, jid):
        """(on, setting timestamp in ms) of the chat's advanced privacy; None
        when nothing ever told it."""
        with self._lock:
            r = self._conn.execute(
                "SELECT privacy, privacy_ts FROM chats WHERE jid=? AND privacy_ts>0", (jid,)).fetchone()
        return None if r is None else (bool(r["privacy"]), int(r["privacy_ts"]))

    def set_chat_privacy(self, rows):
        """Rows (jid, on, ms) of chats already stored. An older setting never
        replaces a newer one, whatever the order they arrive in."""
        with self._lock:
            self._conn.executemany(
                "UPDATE chats SET privacy=?2, privacy_ts=?3 WHERE jid=?1 AND "
                "coalesce(privacy_ts, 0)<?3", [(jid, int(on), ts) for jid, on, ts in rows])
            self._commit()

    def member_tags(self, chat):
        """(who, tag, seconds) of the group's member tags, the removed ones too."""
        with self._lock:
            return [tuple(r) for r in self._conn.execute(
                "SELECT who, tag, ts FROM member_tags WHERE chat=?", (chat,))]

    def set_member_tags(self, rows):
        """Rows (chat, who, tag, seconds). An older change never replaces a
        newer one, whatever the order they arrive in."""
        with self._lock:
            self._conn.executemany(
                "INSERT INTO member_tags(chat, who, tag, ts) VALUES (?,?,?,?) "
                "ON CONFLICT(chat, who) DO UPDATE SET tag=excluded.tag, ts=excluded.ts "
                "WHERE member_tags.ts<=excluded.ts", rows)
            self._commit()

    def drop_member_tags(self, chat, who=None):
        """Forgets the tags of the members `who`, or all of the group's."""
        with self._lock:
            if who is None:
                self._conn.execute("DELETE FROM member_tags WHERE chat=?", (chat,))
            else:
                self._conn.executemany("DELETE FROM member_tags WHERE chat=? AND who=?",
                                       [(chat, w) for w in who])
            self._commit()

    def chats_in_batch(self, rows):
        """Rows (jid, fields) as `chat` writes them, in one transaction: a
        history block brings up to two thousand chats, and a commit for each
        held the lock long enough to stall every route behind it."""
        with self._lock:
            for jid, fields in rows:
                if _is_channel(jid):
                    continue
                fields = {k: v for k, v in fields.items() if k in CHAT_FIELDS}
                self._conn.execute("INSERT OR IGNORE INTO chats(jid) VALUES (?)", (jid,))
                if fields:
                    sets = ", ".join(f"{k}=?" for k in fields)
                    self._conn.execute(f"UPDATE chats SET {sets} WHERE jid=?",
                                       (*fields.values(), jid))
            self._commit()

    def copy_state(self, source, destination):
        """Puts in `destination` the archived/pinned/muted of `source`: the same
        chat stored under two addresses (number and LID) changes together."""
        with self._lock:
            r = self._conn.execute(
                "SELECT archived, pinned, muted FROM chats WHERE jid=?", (source,)).fetchone()
            if r is not None:
                self._conn.execute(
                    "UPDATE chats SET archived=?, pinned=?, muted=? WHERE jid=?",
                    (r["archived"], r["pinned"], r["muted"], destination))
                self._commit()

    def revocation(self, chat, wpp):
        """A 'delete for everyone' notice: the original becomes deleted. Returns
        False, storing nothing, when neither the original nor the chat is known,
        so a stray notice never makes up a conversation (issue #762). The
        statuses are not one: their notice is always kept, so that an original
        that is only decrypted later is known to be deleted."""
        target = wpp["protocolMessageKey"]["id"]
        with self.batch():      # the count and the deletion commit together
            self._date_as_original(chat, wpp)
            self._uncount_unread(chat, target)  # while it still has its own type
            found = self.change_message(target, type="revoked", body="")
            if not found and chat != "status@broadcast" and not self.chat_exists(chat):
                return False
            self.message(chat, wpp)
        return True

    def _date_as_original(self, chat, notice):
        """The notice takes the time of the message it deletes, as WhatsApp Web's
        deleted message keeps its own: with the time of the deletion the app
        listed the chat as just active. A status keeps its own time. Changes
        `notice` in place; True when it did."""
        if chat == "status@broadcast":
            return False
        original = self.wpp_message(notice["protocolMessageKey"]["id"], chat)
        if not original or not original.get("t") or original["t"] == notice.get("t"):
            return False
        notice["t"] = original["t"]
        return True

    def _uncount_unread(self, chat, msg_id):
        """A message about to be deleted for everyone leaves its chat's unread
        count, when it is one of the unread: fewer counted messages than the
        count arrived after it (client/core/unread_types.py has the same rule).
        A chat marked unread by hand keeps its mark.
        Called with the lock held."""
        r = self._conn.execute(
            "SELECT m.chat, m.ts, m.rowid AS n, m.data, c.unread, "
            "c.marked_unread FROM msgs m JOIN chats c ON c.jid=m.chat "
            "WHERE m.id=? ORDER BY m.chat=? DESC", (msg_id, chat)).fetchone()
        if r is None or not r["unread"] or (r["marked_unread"] and r["unread"] <= 1) or not unread_rule.counted(json.loads(r["data"])):
            return
        later = self._conn.execute(
            "SELECT data FROM msgs WHERE chat=? AND (ts, rowid) > (?, ?)",
            (r["chat"], r["ts"], r["n"]))
        newer = 0
        for row in later:
            newer += unread_rule.counted(json.loads(row["data"]))
            if newer >= r["unread"]:
                return
        self._conn.execute("UPDATE chats SET unread=unread-1 WHERE jid=?", (r["chat"],))
        self._commit()

    def _commit(self):
        """Commits now, or at the end of the batch() this thread has open.
        Called with the lock held."""
        if not self._batch_depth:
            self._conn.commit()

    @contextlib.contextmanager
    def batch(self):
        """Every write inside ends in one commit instead of one commit each.

        synchronous=FULL makes each commit a disk sync, and one incoming
        message wrote and committed 2 to 4 times (the message, the chat's date
        and unread count, the sender's nickname under both addresses): 1.8 ms
        a message where one commit takes 0.9 ms, measured on an NVMe disk, and
        a multiple of that on a slow one, for each of the thousands of
        messages an offline delivery brings. The block commits when it ends,
        also when it raises, so what was written stays written as before.
        It holds the store's lock until then: keep it to one event's work."""
        with self._lock:
            self._batch_depth += 1
            try:
                yield self
            finally:
                self._batch_depth -= 1
                if not self._batch_depth:
                    self._conn.commit()

    def on_arrival(self, jid, ts, from_me):
        """New message: raises the chat's date and counts an unread."""
        if _is_channel(jid):
            return
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO chats(jid) VALUES (?)", (jid,))
            self._conn.execute(
                "UPDATE chats SET ts=MAX(ts, ?), unread=unread+? WHERE jid=?",
                (ts, 0 if from_me else 1, jid))
            self._commit()

    def channels(self):
        """The channels history stored before the store kept nothing of them,
        still without a name."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT jid FROM chats WHERE jid LIKE '%@newsletter'"
                " AND (name IS NULL OR name = '')").fetchall()
        return [r["jid"] for r in rows]

    def channel_name(self, jid, name):
        """A stored channel's name: `chat` writes nothing for a channel."""
        with self._lock:
            self._conn.execute("UPDATE chats SET name=? WHERE jid=?", (name, jid))
            self._commit()

    def chats(self):
        """Every chat, newest first. A chat the history gave no date (0) takes the
        date of its newest real message, and keeps it: history leaves 0 on most
        conversations (132 of 145 private chats of a real account) and the client
        takes a chat with no date, no last message and no unread count for a
        "phantom" and does not keep it. A group notice (`gp2`) is not a real
        message here, as in `lower_dates_raised_by_notices`; a date the history
        did give is left alone."""
        with self._lock:
            rows = [dict(r) for r in self._conn.execute("SELECT * FROM chats")]
            # The newest real message of every dateless chat, in ONE query.
            # It was one query per chat, from Python: a real account had 6,760
            # dateless chats (almost all without a message) and list-chats
            # spent 1.1 s here, holding the store's lock, which stalled the
            # bridge's loop and everything behind it, sends included. Calls and
            # deleted messages still count as activity; group and deletion
            # notices do not.
            newest = {chat: int(ts) for chat, ts in self._conn.execute(
                "SELECT m.chat, MAX(m.ts) FROM msgs m "
                "WHERE m.chat IN (SELECT jid FROM chats WHERE IFNULL(ts, 0) <= 0) "
                f"AND NOT {_not_activity('m')} "
                "GROUP BY m.chat") if ts}
            dated = []
            for row in rows:
                if int(row["ts"] or 0) > 0 or row["jid"] not in newest:
                    continue
                row["ts"] = newest[row["jid"]]
                dated.append((row["ts"], row["jid"]))
            if dated:
                self._conn.executemany("UPDATE chats SET ts=? WHERE jid=?", dated)
                self._commit()
        rows.sort(key=lambda row: int(row["ts"] or 0), reverse=True)
        return rows

    # ----------------------------------------------------------- contacts
    def contact(self, jid, name=None, pushname=None):
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO contacts(jid) VALUES (?)", (jid,))
            if name:
                self._conn.execute("UPDATE contacts SET name=? WHERE jid=?", (name, jid))
            if pushname:
                self._conn.execute("UPDATE contacts SET pushname=? WHERE jid=?",
                                   (pushname, jid))
            self._commit()

    def set_contact_name(self, jid, name):
        """The address-book name as the phone has it now: unlike `contact`, an
        empty name clears it (the contact was removed from the address book)."""
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO contacts(jid) VALUES (?)", (jid,))
            self._conn.execute("UPDATE contacts SET name=? WHERE jid=?", (name or "", jid))
            self._commit()

    def contacts_in_batch(self, rows, keep_pushname=False):
        """Rows (jid, name, pushname), in one transaction. Like `contact`, an empty
        field keeps what is stored; only what differs is written. Returns how many
        saved names (`name`) are new or changed.

        `keep_pushname`: a nickname already stored is not replaced (a history
        block's names are a snapshot, older than what live messages stored)."""
        changed = 0
        with self._lock:
            for jid, name, pushname in rows:
                r = self._conn.execute(
                    "SELECT name, pushname FROM contacts WHERE jid=?", (jid,)).fetchone()
                if r is None:
                    self._conn.execute(
                        "INSERT INTO contacts(jid, name, pushname) VALUES (?,?,?)",
                        (jid, name or "", pushname or ""))
                    changed += bool(name)
                    continue
                if name and name != r["name"]:
                    self._conn.execute("UPDATE contacts SET name=? WHERE jid=?", (name, jid))
                    changed += 1
                if pushname and pushname != r["pushname"] and not (keep_pushname and r["pushname"]):
                    self._conn.execute("UPDATE contacts SET pushname=? WHERE jid=?",
                                       (pushname, jid))
            self._commit()
        return changed

    def contact_of(self, *jids):
        """Name and nickname of a contact (merges the given forms of the JID)."""
        found = {}
        with self._lock:
            for jid in [j for j in jids if j]:
                r = self._conn.execute("SELECT name, pushname FROM contacts WHERE jid=?", (jid,)).fetchone()
                if r:
                    found.update({k: r[k] for k in ("name", "pushname") if r[k]})
        return found

    def contacts(self):
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM contacts")]

    # ---------------------------------------------------------- messages
    def message(self, chat, wpp, raw=None):
        """Stores (or replaces) a message in the WhatsApp Web format; `raw` is the
        media record (serialized proto) to download it later."""
        self.messages_in_batch([(chat, wpp, raw)])

    def messages_in_batch(self, rows):
        """Rows (chat, wpp) or (chat, wpp, raw)."""
        rows = [r for r in rows if not _is_channel(r[0])]
        if not rows:
            return
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO msgs(chat, id, ts, data, raw) VALUES (?,?,?,?,?)",
                [(l[0], l[1]["id"]["id"], l[1]["t"], json.dumps(l[1]),
                  l[2] if len(l) > 2 else None) for l in rows])
            sent = recent_sticker_rows(rows)
            if sent:
                self._conn.executemany(
                    "INSERT INTO recent_stickers(filehash, ts, raw) VALUES (?,?,?) "
                    # the history brings older messages after newer ones: their
                    # link is the older one too
                    "ON CONFLICT(filehash) DO UPDATE SET ts=excluded.ts, raw=excluded.raw "
                    "WHERE excluded.ts > ts OR (excluded.ts = ts AND length(raw) > 0)",
                    sent)
                self._conn.execute(
                    "DELETE FROM recent_stickers WHERE filehash IN (SELECT filehash "
                    "FROM recent_stickers ORDER BY ts DESC, filehash LIMIT -1 OFFSET ?)",
                    (RECENT_STICKERS_KEPT,))
            self._keep_sticker_words(sticker_words_rows(rows))
            self._commit()

    def _keep_sticker_words(self, rows):
        """Rows (filehash, ts, words). Called with the lock held."""
        if not rows:
            return
        self._conn.executemany(
            "INSERT INTO sticker_words(filehash, ts, words) VALUES (?,?,?) "
            "ON CONFLICT(filehash) DO UPDATE SET ts=excluded.ts, words=excluded.words "
            "WHERE excluded.ts >= ts",
            [(filehash, ts, json.dumps(words)) for filehash, ts, words in rows])
        self._conn.execute(
            "DELETE FROM sticker_words WHERE filehash IN (SELECT filehash FROM sticker_words "
            "ORDER BY ts DESC, filehash DESC LIMIT -1 OFFSET ?)", (STICKER_WORDS_KEPT,))

    def keep_sticker_words(self, filehash, ts, sticker):
        """Remembers what `sticker` (a descriptor) shows, if it says anything."""
        words = sticker_words_of(sticker)
        if filehash and words:
            with self._lock:
                self._keep_sticker_words([(filehash, int(ts), words)])
                self._commit()

    def sticker_words(self, filehashes):
        """{filehash: words} of the stickers among `filehashes` seen before."""
        found = {}
        with self._lock:
            for filehash in filehashes:
                r = self._conn.execute(
                    "SELECT words FROM sticker_words WHERE filehash=?", (filehash,)).fetchone()
                if r:
                    found[filehash] = json.loads(r["words"])
        return found

    def recent_stickers(self, limit=30):
        """[(filehash, raw)] of the stickers this account sent, newest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT filehash, raw FROM recent_stickers WHERE length(raw) > 0 "
                "ORDER BY ts DESC, filehash LIMIT ?",
                (int(limit),)).fetchall()
        return [(r["filehash"], bytes(r["raw"])) for r in rows]

    def remove_recent_sticker(self, filehash):
        """Takes a sticker out of the recent ones; False if it was not there."""
        with self._lock:
            done = self._conn.execute(
                "UPDATE recent_stickers SET raw=x'', ts=max(ts, ?) "
                "WHERE filehash=? AND length(raw) > 0",
                (int(time.time()), filehash)).rowcount
            self._commit()
        return bool(done)

    def change_message(self, msg_id, *, only_chat=None, **fields):
        """Changes fields of a stored message's JSON (star, type...), in every
        chat that holds it (each keeps its own key), or only in `only_chat`."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT chat, data FROM msgs WHERE id=?", (msg_id,)).fetchall()
            changed = []
            for r in rows:
                if only_chat and r["chat"] != only_chat:
                    continue
                data = json.loads(r["data"])
                data.update(fields)
                changed.append((json.dumps(data), r["chat"], msg_id))
            if not changed:
                return False
            self._conn.executemany("UPDATE msgs SET data=? WHERE chat=? AND id=?", changed)
            self._commit()
        return True

    def copies(self, msg_id):
        """[(chat, message)] of an id: one, except for a message of my own
        broadcast list, filed in each recipient's chat (own_broadcasts.py)."""
        with self._lock:
            return [(r["chat"], json.loads(r["data"])) for r in self._conn.execute(
                "SELECT chat, data FROM msgs WHERE id=?", (msg_id,))]

    def is_list_copy(self, msg_id):
        """Whether the id is a message of my own broadcast list already filed in
        some recipient's chat (whichever address it is asked by)."""
        return any(w.get("broadcastRecipient") for _, w in self.copies(msg_id))

    def copy_chat(self, msg_id, chat):
        """Where a change made in `chat` applies: None (every row) unless
        `msg_id` is a broadcast list copy; then only the copy of that contact,
        asked by any of their addresses. A contact with no copy gets `chat`
        itself, which changes nothing: never somebody else's copy."""
        rows = self.copies(msg_id)
        if chat.endswith("@broadcast") or not any(w.get("broadcastRecipient") for _, w in rows):
            return None
        found = _row_of(rows, chat)
        return found[0] if found else chat

    def apply_revocations(self):
        """Marks as deleted, in place, the original message of each stored 'delete
        for everyone' notice (until now only the notice was stored, and the
        message came back when the app reloaded the chat), and gives a notice
        stored with the time of the deletion the time of its original."""
        with self._lock:
            notices = [(r["chat"], json.loads(r["data"])) for r in self._conn.execute(
                "SELECT chat, data FROM msgs WHERE json_extract(data,'$.type')='revoked'")]
        done = 0
        with self.batch():
            for chat, notice in notices:
                target = (notice.get("protocolMessageKey") or {}).get("id")
                if not target:
                    continue
                if self.change_message(target, type="revoked", body=""):
                    done += 1
                if self._date_as_original(chat, notice):
                    self._conn.execute(
                        "UPDATE msgs SET ts=?, data=? WHERE chat=? AND id=?",
                        (notice["t"], json.dumps(notice), chat, notice["id"]["id"]))
                    self._commit()
        return done

    def react(self, msg_id, who, emoji, ts=0):
        """Stores `who`'s reaction to a message; an empty emoji removes the reaction."""
        with self._lock:
            if emoji:
                self._conn.execute(
                    "INSERT OR REPLACE INTO reactions(msg, who, emoji, ts) VALUES (?,?,?,?)",
                    (msg_id, who, emoji, ts))
            else:
                self._conn.execute("DELETE FROM reactions WHERE msg=? AND who=?", (msg_id, who))
            self._commit()

    def pin_message(self, msg_id, chat, pin, ts=0, duration=0):
        """Pins (or unpins) a message in the chat. `duration` in seconds; 0 =
        no known end."""
        with self._lock:
            if pin:
                self._conn.execute(
                    "INSERT OR REPLACE INTO pinned(msg, chat, ts, duration) VALUES (?,?,?,?)",
                    (msg_id, chat, ts, duration))
            else:
                self._conn.execute("DELETE FROM pinned WHERE msg=?", (msg_id,))
            self._commit()

    def pinned_of(self, chats, now):
        """Messages (WhatsApp Web format) pinned in the given chats, without the
        ones past their deadline."""
        found = []
        with self._lock:
            rows = [r for chat in chats for r in self._conn.execute(
                "SELECT msg, ts, duration FROM pinned WHERE chat=? ORDER BY ts", (chat,))]
        for r in rows:
            if r["duration"] and r["ts"] and r["ts"] + r["duration"] <= now:
                continue
            w = self.wpp_message(r["msg"])
            if w is not None:
                found.append(w)
        return found

    def vote(self, msg_id, who, indexes, ts=0):
        """Stores `who`'s vote in a poll (positions of the options); an empty list
        removes the vote."""
        with self._lock:
            if indexes:
                self._conn.execute(
                    "INSERT OR REPLACE INTO votes(msg, who, ids, ts) VALUES (?,?,?,?)",
                    (msg_id, who, json.dumps(list(indexes)), ts))
            else:
                self._conn.execute("DELETE FROM votes WHERE msg=? AND who=?", (msg_id, who))
            self._commit()

    def votes_of(self, msg_id):
        """[(who, [positions])] of a poll's votes."""
        with self._lock:
            return [(r["who"], json.loads(r["ids"])) for r in self._conn.execute(
                "SELECT who, ids FROM votes WHERE msg=? ORDER BY ts, rowid", (msg_id,))]

    def reactions_of(self, msg_id):
        """[(who, emoji)] of the reactions to a message, from the oldest to the newest."""
        with self._lock:
            return [(r["who"], r["emoji"]) for r in self._conn.execute(
                "SELECT who, emoji FROM reactions WHERE msg=? ORDER BY ts, rowid", (msg_id,))]

    def delete_message(self, msg_id, only_chat=None):
        with self._lock:
            self._conn.execute("DELETE FROM msgs WHERE id=? AND chat=IFNULL(?, chat)",
                               (msg_id, only_chat))
            self._commit()

    # ------------------------------------------------------------ events
    def event_secret(self, msg_id, chat=None, senders=None, secret=None):
        """Keeps (with *secret*) or reads the message secret of an event and
        the addresses its creator may be known by (events.py). Reading
        answers (chat, [senders], secret) or None."""
        with self._lock:
            if secret is not None:
                self._conn.execute(
                    "INSERT OR REPLACE INTO event_secrets(msg, chat, senders, secret) VALUES (?,?,?,?)",
                    (msg_id, chat or "", json.dumps(list(senders or ())), bytes(secret)))
                self._commit()
                return None
            r = self._conn.execute("SELECT chat, senders, secret FROM event_secrets WHERE msg=?",
                                   (msg_id,)).fetchone()
        return (r["chat"], json.loads(r["senders"]), bytes(r["secret"])) if r else None

    def event_response(self, msg_id, who, response, guests=0, ts=0):
        """One person's answer to an event (the last one counts)."""
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO event_responses(msg, who, response, guests, ts) "
                "VALUES (?,?,?,?,?)", (msg_id, who, int(response), int(guests or 0), int(ts or 0)))
            self._commit()

    def event_responses_of(self, msg_id):
        """[(who, response, guests)] of an event's answers."""
        with self._lock:
            return [(r["who"], r["response"], r["guests"]) for r in self._conn.execute(
                "SELECT who, response, guests FROM event_responses WHERE msg=? ORDER BY ts, rowid",
                (msg_id,))]

    # ---------------------------------------------------- scheduled messages
    def scheduled_put(self, rkid, chat, msg_id, text, due, status="pending",
                      kind="text", payload=None):
        """`kind` is "text", "image" or "video"; for a media `text` is its
        caption and `payload` the serialized message to show once revealed."""
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO scheduled_messages(rkid, chat, id, text, due, status, "
                "kind, payload) VALUES (?,?,?,?,?,?,?,?)",
                (rkid, chat, msg_id, text, int(due), status, kind, payload))
            self._commit()

    def scheduled_list(self, chat, status="pending"):
        """[{rkid, chat, id, text, due, status, kind, payload}] of a chat, soonest first."""
        with self._lock:
            return [dict(r) for r in self._conn.execute(
                "SELECT rkid, chat, id, text, due, status, kind, payload FROM scheduled_messages "
                "WHERE chat=? AND status=? ORDER BY due, rowid", (chat, status))]

    def scheduled_get(self, rkid=None, msg_id=None):
        with self._lock:
            r = self._conn.execute(
                "SELECT rkid, chat, id, text, due, status, kind, payload FROM scheduled_messages WHERE "
                + ("rkid=?" if rkid is not None else "id=?"),
                (rkid if rkid is not None else msg_id,)).fetchone()
        return dict(r) if r else None

    def scheduled_expire(self, before):
        """Marks 'expired' the pending ones due before `before` whose
        notification this bridge never saw (it was off when WhatsApp revealed them)."""
        with self._lock:
            self._conn.execute(
                "UPDATE scheduled_messages SET status='expired' WHERE status='pending' AND due<?",
                (int(before),))
            self._commit()

    def scheduled_status(self, rkid, status):
        with self._lock:
            self._conn.execute("UPDATE scheduled_messages SET status=? WHERE rkid=?", (status, rkid))
            self._commit()

    def wpp_message(self, msg_id, chat=None):
        """The message (WhatsApp Web format) of an id, in any chat (the one of
        `chat`, by either address of the contact, first), or None."""
        rows = self.copies(msg_id)
        if not rows:
            return None
        return ((_row_of(rows, chat) if chat else None) or rows[0])[1]

    def set_media_record(self, msg_id, raw):
        """Keeps `raw` as the media record of a stored message, changing nothing
        else of it (its stars, edits and reactions stay). False if there is none
        to keep or the message is not stored."""
        if not raw:
            return False
        with self._lock:
            done = self._conn.execute(
                "UPDATE msgs SET raw=? WHERE id=?", (raw, msg_id)).rowcount
            self._commit()
        return bool(done)

    def media_record(self, msg_id):
        """The media record of a message (any chat, or a cached channel
        update) or None."""
        with self._lock:
            r = self._conn.execute("SELECT raw FROM msgs WHERE id=? AND raw IS NOT NULL",
                                   (msg_id,)).fetchone()
            if r is None:
                r = self._conn.execute(
                    "SELECT raw FROM channel_posts WHERE id=? AND raw IS NOT NULL",
                    (msg_id,)).fetchone()
        return bytes(r["raw"]) if r else None

    # ---------------------------------------------------- channel updates
    def channel_posts_save(self, channel, rows):
        """Rows (wpp, server id, raw, upto) of *channel*, replacing what was
        cached. *upto* is the highest server id the WhatsApp answer that brought
        the row covered with no hole (channel_updates.contiguous); a row seen
        again keeps the higher of the two, since both answers were whole."""
        if not rows:
            return
        with self._lock:
            self._conn.executemany(
                "INSERT INTO channel_posts(channel, id, server_id, ts, data, raw, upto) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(channel, id) DO UPDATE SET "
                "server_id=excluded.server_id, ts=excluded.ts, data=excluded.data, "
                "raw=excluded.raw, upto=max(upto, excluded.upto)",
                [(channel, w["id"]["id"], int(sid), int(w.get("t") or 0), json.dumps(w), raw,
                  int(upto or 0))
                 for w, sid, raw, upto in rows])
            self._commit()

    def channel_posts_forget(self, channel, ids):
        """Drops cached updates WhatsApp says were deleted."""
        ids = [i for i in ids if i]
        if not ids:
            return
        with self._lock:
            self._conn.executemany("DELETE FROM channel_posts WHERE channel=? AND id=?",
                                   [(channel, i) for i in ids])
            self._commit()

    def channel_posts(self, channel, count, before_server_id=0):
        """[(wpp, server id, upto)] of the *count* newest cached updates (or the
        ones before *before_server_id*), in chronological order."""
        with self._lock:
            if before_server_id:
                rows = self._conn.execute(
                    "SELECT data, server_id, upto FROM channel_posts WHERE channel=? "
                    "AND server_id<? ORDER BY server_id DESC LIMIT ?",
                    (channel, int(before_server_id), int(count))).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT data, server_id, upto FROM channel_posts WHERE channel=? "
                    "ORDER BY server_id DESC LIMIT ?", (channel, int(count))).fetchall()
        return [(json.loads(r["data"]), int(r["server_id"]), int(r["upto"] or 0))
                for r in reversed(rows)]

    def channel_post(self, msg_id):
        """(channel, wpp, server id) of a cached update, or None."""
        with self._lock:
            r = self._conn.execute(
                "SELECT channel, data, server_id FROM channel_posts WHERE id=?",
                (msg_id,)).fetchone()
        return (r["channel"], json.loads(r["data"]), int(r["server_id"])) if r else None

    def channel_post_change(self, msg_id, **fields):
        """Changes fields of a cached update's JSON (an edit's new body)."""
        with self._lock:
            r = self._conn.execute("SELECT data FROM channel_posts WHERE id=?",
                                   (msg_id,)).fetchone()
            if r is None:
                return
            data = json.loads(r["data"])
            data.update(fields)
            self._conn.execute("UPDATE channel_posts SET data=? WHERE id=?",
                               (json.dumps(data), msg_id))
            self._commit()

    def messages(self, chat, quantity=20, before=None):
        """The `quantity` most recent (or the ones before `before`, a message
        id), in chronological order. `chat` is one key or several (the two
        addresses, number and LID, of the same chat). An unknown anchor returns
        [] and never the newest: the client would read as a previous page what
        is actually the end of the chat."""
        chats = (chat,) if isinstance(chat, str) else tuple(chat)
        marks = ",".join("?" * len(chats))
        with self._lock:
            limit = None
            if before:
                r = self._conn.execute(
                    f"SELECT ts FROM msgs WHERE chat IN ({marks}) AND id=?",
                    (*chats, before)).fetchone()
                if r is None:       # the anchor may be under another address of the chat
                    r = self._conn.execute("SELECT ts FROM msgs WHERE id=? LIMIT 1",
                                           (before,)).fetchone()
                if r is None:
                    return []
                limit = r["ts"]
            if limit is None:
                rows = self._conn.execute(
                    f"SELECT data FROM msgs WHERE chat IN ({marks}) "
                    "ORDER BY ts DESC, rowid DESC LIMIT ?", (*chats, quantity)).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT data FROM msgs WHERE chat IN ({marks}) "
                    "AND (ts<? OR (ts=? AND id<?)) ORDER BY ts DESC, rowid DESC LIMIT ?",
                    (*chats, limit, limit, before, quantity)).fetchall()
        return [json.loads(r["data"]) for r in reversed(rows)]

    def for_response(self, messages, ack_of=None):
        """Copies of the messages in the format that get-messages and message-by-id
        return: `star` always boolean (without it the client never reconciles
        the local stars) and, on mine, `ack` (1 sent, 2 delivered, 3 read,
        4 played) coming from the stored receipts, at least 1: the client builds
        the ticks only from `ack` and the sync replaces the local record with the
        one read. `ack_of(message)` (optional) decides the ack of group messages
        (all members, group_receipts.py); None = the receipts' one stands."""
        out = []
        replies = self.comment_counts()
        for w in messages:
            w = {**w, "star": bool(w.get("star"))}
            if w["id"]["id"] in replies:
                w["replyCount"] = replies[w["id"]["id"]]
            if w.get("fromMe"):
                ack = ack_of(w) if ack_of else None
                if ack is None:
                    receipts = self.receipts_of(w["id"]["id"])
                    mine = w.get("broadcastRecipient")     # a list copy: only its contact's
                    if mine:
                        receipts = [r for r in receipts if r[0] in mine]
                    ack = receipts_ack(receipts)
                w["ack"] = ack
            out.append(w)
        return out

    # -------------------------------------------- announcement comments
    _COUNTED = "type IN ('comment','ciphertext')"     # the deleted one does not count

    def store_comment(self, msg_id, parent_id, chat, author, ts, kind, body, from_me,
                      parent_serial=""):
        """Stores an announcement comment. A repeated one (the server redelivers)
        changes nothing, unless the stored one was unreadable and this one opens."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO comments(chat, id, parent_id, author, ts, type, body, from_me,"
                " parent_serial) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(chat, id) DO UPDATE SET"
                " type=excluded.type, body=excluded.body, author=excluded.author"
                " WHERE comments.type='ciphertext' AND excluded.type='comment'",
                (chat, msg_id, parent_id, author, int(ts), kind, body, int(bool(from_me)),
                 parent_serial))
            self._commit()

    def comment_author(self, chat, msg_id):
        """(author, from_me) of a comment not yet deleted, or None."""
        with self._lock:
            r = self._conn.execute(
                "SELECT author, from_me FROM comments WHERE chat=? AND id=?"
                " AND type!='revoked'", (chat, msg_id)).fetchone()
        return None if r is None else (r["author"], bool(r["from_me"]))

    def revoke_comment(self, chat, msg_id):
        """Marks the comment as deleted. (id of the commented message, its serial)
        if there was a not yet deleted comment with that id; otherwise None."""
        with self._lock:
            r = self._conn.execute(
                "SELECT parent_id, parent_serial FROM comments WHERE chat=? AND id=?"
                " AND type!='revoked'", (chat, msg_id)).fetchone()
            if r is None:
                return None
            self._conn.execute("UPDATE comments SET type='revoked', body='' WHERE chat=? AND id=?",
                               (chat, msg_id))
            self._commit()
        return r["parent_id"], r["parent_serial"]

    def comments_of(self, chat, parent_id):
        """A message's comments, from the oldest to the newest."""
        with self._lock:
            return [dict(r) for r in self._conn.execute(
                "SELECT * FROM comments WHERE chat=? AND parent_id=? ORDER BY ts, rowid",
                (chat, parent_id))]

    def count_comments(self, chat, parent_id):
        with self._lock:
            return self._conn.execute(
                f"SELECT COUNT(*) FROM comments WHERE chat=? AND parent_id=? AND {self._COUNTED}",
                (chat, parent_id)).fetchone()[0]

    def comment_counts(self):
        """{id of the commented message: how many comments} of everything there is."""
        with self._lock:
            return {r[0]: r[1] for r in self._conn.execute(
                f"SELECT parent_id, COUNT(*) FROM comments WHERE {self._COUNTED}"
                " GROUP BY parent_id")}

    def last_comment(self, chat):
        """The newest comment of the chat that was not deleted, or None."""
        with self._lock:
            r = self._conn.execute(
                f"SELECT * FROM comments WHERE chat=? AND {self._COUNTED}"
                " ORDER BY ts DESC, rowid DESC LIMIT 1", (chat,)).fetchone()
        return dict(r) if r else None

    def received_to_read(self, chat, limit=3000):
        """The last received messages that count as unread: as many as the chat's
        counter says (the history ones and the live ones).
        Returns [(id, sender_wpp, ts, broadcast_list_or_empty)] and zeroes the
        chat."""
        with self._lock:
            r = self._conn.execute("SELECT unread FROM chats WHERE jid=?", (chat,)).fetchone()
            n = min(int(r["unread"] or 0), limit) if r else 0
            found = []
            if n > 0:
                rows = self._conn.execute(
                    "SELECT data FROM msgs WHERE chat=? ORDER BY ts DESC, rowid DESC LIMIT ?",
                    (chat, n * 3 + 50)).fetchall()
                for row in rows:
                    w = json.loads(row["data"])
                    if not w.get("fromMe") and w.get("type") not in SYSTEM_TYPES:
                        found.append((w["id"]["id"], w.get("broadcastSender") or w.get("author")
                                      or w.get("from") or chat, w["t"],
                                      w.get("broadcastList", "")))
                        if len(found) == n:
                            break
                found.reverse()
            self._conn.execute("UPDATE chats SET unread=0, marked_unread=0 WHERE jid=?", (chat,))
            self._commit()
        return found

    def counts(self):
        with self._lock:
            c = self._conn.execute("SELECT COUNT(*) FROM chats").fetchone()[0]
            m = self._conn.execute("SELECT COUNT(*) FROM msgs").fetchone()[0]
        return {"chat": c, "message": m}

    def state_counts(self):
        """(archived, pinned): only to see whether a copy of the state changed anything."""
        with self._lock:
            a = self._conn.execute("SELECT COUNT(*) FROM chats WHERE archived=1").fetchone()[0]
            f = self._conn.execute("SELECT COUNT(*) FROM chats WHERE pinned>0").fetchone()[0]
        return a, f

    def history_ends_of_existing(self, rows):
        """Rows (jid, endOfHistoryTransferType) written only to chats already
        stored: an older-history answer under the chat's other address (number
        vs LID) must not add a dateless row holding only old messages."""
        with self._lock:
            self._conn.executemany("UPDATE chats SET history_end=? WHERE jid=?",
                                   [(int(end), jid) for jid, end in rows])
            self._commit()

    def mark_history_exhausted(self, chats, anchor_id):
        """The phone's answer to a request anchored on `anchor_id` brought
        nothing new: that anchor is not asked again (older_history.py)."""
        chats = [c for c in (chats or ()) if c]
        if not chats or not anchor_id:
            return
        with self._lock:
            self._conn.executemany("UPDATE chats SET history_exhausted=? WHERE jid=?",
                                   [(str(anchor_id), c) for c in chats])
            self._commit()

    def history_exhausted(self, chats):
        """The anchor ids the phone already answered with nothing new."""
        chats = [c for c in (chats or ()) if c]
        if not chats:
            return set()
        marks = ",".join("?" * len(chats))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT history_exhausted FROM chats WHERE jid IN ({marks}) "
                "AND history_exhausted IS NOT NULL", chats).fetchall()
        return {r["history_exhausted"] for r in rows}

    def oldest_real(self, chats):
        """The oldest stored message of the chat (its keys `chats`) that the
        phone also has, as {chat, id, fromMe, ts}, or None: the anchor of an
        older-history request. A notice the bridge made up (SYSTEM_TYPES) is
        not a message the phone knows, and a deletion notice is not the message:
        it ties with its original's time."""
        chats = [c for c in (chats or ()) if c]
        if not chats:
            return None
        marks = ",".join("?" * len(chats))
        types = ",".join("?" * len(SYSTEM_TYPES))
        with self._lock:
            r = self._conn.execute(
                f"SELECT chat, id, ts, json_extract(data, '$.fromMe') AS mine FROM msgs "
                f"WHERE chat IN ({marks}) AND ts > 0 "
                f"AND IFNULL(json_extract(data, '$.type'), '') NOT IN ({types}) "
                f"AND NOT {_not_activity('msgs')} "
                "ORDER BY ts ASC, rowid ASC LIMIT 1", (*chats, *SYSTEM_TYPES)).fetchone()
        if r is None:
            return None
        return {"chat": r["chat"], "id": r["id"], "fromMe": bool(r["mine"]), "ts": int(r["ts"])}

    def history_end(self, chats):
        """The endOfHistoryTransferType the history gave the chat (any of its
        keys `chats`), or None when it never said."""
        chats = [c for c in (chats or ()) if c]
        if not chats:
            return None
        marks = ",".join("?" * len(chats))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT history_end FROM chats WHERE jid IN ({marks}) "
                "AND history_end IS NOT NULL", chats).fetchall()
        values = [int(r["history_end"]) for r in rows]
        return max(values) if values else None

    def chat_omitted_info(self, chats):
        """Returns {'chat': jid, 'account_lid': lid} when any key in `chats`
        represents a chat known only from OmittedConversationMetadata."""
        chats = [c for c in (chats or ()) if c]
        if not chats:
            return None
        marks = ",".join("?" * len(chats))
        with self._lock:
            r = self._conn.execute(
                f"SELECT jid, IFNULL(account_lid, '') AS account_lid FROM chats "
                f"WHERE jid IN ({marks}) AND IFNULL(omitted, 0) != 0 "
                "ORDER BY rowid ASC LIMIT 1", chats).fetchone()
        if r is None:
            return None
        return {"chat": r["jid"], "account_lid": r["account_lid"] or ""}

    def put_lid_mappings(self, pairs):
        """Persists (lid, pn) mappings learned from history sync metadata."""
        cleaned = []
        for lid, pn in pairs or ():
            l = str(lid or "").strip()
            p = _phone_key(pn)
            if l.endswith("@lid") and p.endswith("@s.whatsapp.net"):
                cleaned.append((l, p))
        if not cleaned:
            return
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO lid_map(lid, pn) VALUES (?, ?)", cleaned)
            self._commit()

    def phone_of_lid(self, lid):
        """Returns mapped phone JID for `lid`, or '' if unknown."""
        l = str(lid or "").strip()
        if not l:
            return ""
        with self._lock:
            r = self._conn.execute("SELECT pn FROM lid_map WHERE lid=?", (l,)).fetchone()
        return str(r["pn"]) if r and r["pn"] else ""

    def lid_of_phone(self, pn):
        """Returns mapped LID JID for `pn`, or '' if unknown."""
        p = _phone_key(pn)
        if not p:
            return ""
        with self._lock:
            r = self._conn.execute(
                "SELECT lid FROM lid_map WHERE pn=? LIMIT 1", (p,)).fetchone()
        return str(r["lid"]) if r and r["lid"] else ""

    def chat_exists(self, jid):
        with self._lock:
            return self._conn.execute("SELECT 1 FROM chats WHERE jid=?", (jid,)).fetchone() is not None

    def last_received(self, chat):
        """The id of the chat's most recent received message, or ''."""
        for w in reversed(self.messages(chat, 60)):
            if not w.get("fromMe") and w.get("type") not in SYSTEM_TYPES:
                return w["id"]["id"]
        return ""

    def unread(self, chat):
        with self._lock:
            r = self._conn.execute("SELECT unread FROM chats WHERE jid=?", (chat,)).fetchone()
        return int(r["unread"] or 0) if r else 0

    def archived(self, chat):
        with self._lock:
            r = self._conn.execute("SELECT archived FROM chats WHERE jid=?", (chat,)).fetchone()
        return bool(r and r["archived"])

    def marked_unread(self, chat):
        """Whether the chat was marked unread by hand, here or on the phone."""
        with self._lock:
            r = self._conn.execute(
                "SELECT marked_unread FROM chats WHERE jid=?", (chat,)).fetchone()
        return bool(r and r["marked_unread"])

    def raw_last(self, chat):
        """The most recent stored message (any author), or None."""
        items = self.messages(chat, 1)
        return items[0] if items else None

    def heard_of(self, jid, ts):
        """A message of `jid` at `ts` (seconds) exists on the phone and is not
        stored here (it could not be decrypted): kept in `seen_ts`, never
        going back. A chat that is not stored is not created."""
        with self._lock:
            self._conn.execute(
                "UPDATE chats SET seen_ts=? WHERE jid=? AND IFNULL(seen_ts, 0)<?",
                (int(ts), jid, int(ts)))
            self._commit()

    def known_until(self, chats):
        """Seconds of the newest activity known in a chat (`chats`: its
        addresses), stored message or not; 0 when nothing is known."""
        chats = tuple(chats)
        marks = ",".join("?" * len(chats))
        with self._lock:
            r = self._conn.execute(
                "SELECT MAX(MAX(IFNULL(ts, 0), IFNULL(seen_ts, 0))) AS t "
                f"FROM chats WHERE jid IN ({marks})", chats).fetchone()
        return int(r["t"] or 0)

    def unstored_until(self, chats):
        """Seconds of the newest message heard of and not stored (`heard_of`)
        in a chat (`chats`: its addresses); 0 when there is none."""
        chats = tuple(chats)
        marks = ",".join("?" * len(chats))
        with self._lock:
            r = self._conn.execute(
                f"SELECT MAX(IFNULL(seen_ts, 0)) AS t FROM chats WHERE jid IN ({marks})",
                chats).fetchone()
        return int(r["t"] or 0)

    def last(self, chat):
        items = self.messages(chat, 1)
        return items[0] if items else None

    # ------------------------------------------- clear / delete chat
    def clear_chat(self, jid, keep_starred=True, until=0):
        """Deletes the chat's stored messages (only the unstarred ones, if
        `keep_starred`; only those up to `until` seconds, when given: a clear
        from another device covers the messages it had) and zeroes the unread
        counter. Returns how many messages went away."""
        with self._lock:
            filter_ = " AND COALESCE(json_extract(data,'$.star'),0)=0" if keep_starred else ""
            params = (jid,)
            if until:
                filter_ += " AND ts<=?"
                params = (jid, int(until))
            deleted = self._conn.execute(
                "DELETE FROM msgs WHERE chat=?" + filter_, params).rowcount
            self._conn.execute(
                "DELETE FROM pinned WHERE chat=? AND msg NOT IN (SELECT id FROM msgs WHERE chat=?)",
                (jid, jid))
            self._conn.execute("UPDATE chats SET unread=0 WHERE jid=?", (jid,))
            self._commit()
        return deleted

    def delete_chat(self, jid):
        """Removes the chat from the list, with all its messages (starred too)."""
        with self._lock:
            self.clear_chat(jid, keep_starred=False)
            self._conn.execute("DELETE FROM chats WHERE jid=?", (jid,))
            self._commit()

    # ----------------------------------------------------------- receipts
    def receipt(self, msg_id, who, stage, ts=0):
        """Stores that `who` reached `stage` ("delivered", "read", "played") of a
        message of ours. The first time the stage was seen is kept."""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO receipts(msg, who, stage, ts) VALUES (?,?,?,?)",
                (msg_id, who, stage, ts))
            self._commit()

    def receipts(self, msg_ids, who, stage, ts=0):
        """`receipt` for every message of one receipt event, in one transaction:
        an event names many messages, and a commit for each (a disk sync,
        ~6 ms) held the lock long enough, in a busy group, to stall the
        bridge's loop. All or none is written, as each one was before."""
        with self._lock:
            self._conn.executemany(
                "INSERT OR IGNORE INTO receipts(msg, who, stage, ts) VALUES (?,?,?,?)",
                [(msg_id, who, stage, ts) for msg_id in msg_ids])
            self._commit()

    def receipts_of(self, msg_id):
        """[(who, stage, ts)] of a message's stored receipts."""
        with self._lock:
            return [(r["who"], r["stage"], r["ts"]) for r in self._conn.execute(
                "SELECT who, stage, ts FROM receipts WHERE msg=? ORDER BY rowid", (msg_id,))]
