"""Archive 50 chats while a sync writes, and separate three times.

    python -X utf8 winzapp_tools/bench_archive_chats.py [client-dir]

1. handler time: how long the window's thread is held by the 50 calls (what
   the user feels);
2. durable time: until the last archived list is readable from the database
   (the background writes finished);
3. consistency afterwards: memory, the stored list and the saved chat rows.

Synthetic data, temporary database, a thread inserting batches the whole time
(the slow case that held the window for 16 s before the writes moved off it).
The chat-row save that the real window schedules (`_schedule_save`) is counted,
not run: it needs the whole main window.
"""
import os
import statistics
import sys
import tempfile
import threading
import time

CLIENT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else
                         os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "client"))
sys.path.insert(0, CLIENT)
from cryptography.fernet import Fernet
from core.database_bridge import DatabaseBridge
from main_window.chat_actions import ChatActionsMixin

work = tempfile.mkdtemp()
db = DatabaseBridge(os.path.join(work, "t.db"), Fernet.generate_key())


class Window:
    _set_archived_state = ChatActionsMixin._set_archived_state

    def __init__(self):
        self.db = db
        self._archived_chats = set()
        self.chats = {f"{i}@s.whatsapp.net": {"remoteJid": f"{i}@s.whatsapp.net"} for i in range(50)}
        self._lid_to_phone, self._phone_to_lid = {}, {}
        self.saved = set()

    def _normalize_jid(self, jid):
        return jid

    def _schedule_save(self, dirty_jid=None, contacts_dirty=False):
        if dirty_jid:
            self.saved.add(dirty_jid)

    def _schedule_set_chats(self):
        pass


window = Window()
stop = threading.Event()


def backfill():
    i = 0
    while not stop.is_set():
        db.insert_messages_batch("3@s.whatsapp.net", [
            {"key": {"id": f"z{i + j}"}, "messageTimestamp": i + j, "message": {"conversation": "x" * 200}}
            for j in range(500)])
        i += 500


thread = threading.Thread(target=backfill, daemon=True)
thread.start()
time.sleep(0.3)

per_call = []
started = time.perf_counter()
for jid in list(window.chats):
    t0 = time.perf_counter()
    window._set_archived_state(jid, True)
    per_call.append((time.perf_counter() - t0) * 1e3)
handler_ms = (time.perf_counter() - started) * 1e3

expected = set(window.chats)
deadline = time.time() + 120
while set(db.get_metadata_json("archived_chats", [])) != expected and time.time() < deadline:
    time.sleep(0.005)
durable_ms = (time.perf_counter() - started) * 1e3
stored = set(db.get_metadata_json("archived_chats", []))
stop.set()
thread.join(10)
db.close()

per_call.sort()
print(f"handler time, 50 calls: {handler_ms:.1f} ms (median {statistics.median(per_call):.3f}, "
      f"max {per_call[-1]:.3f} per call)")
print(f"until the stored list is complete: {durable_ms:.1f} ms")
print(f"memory == stored list: {window._archived_chats == stored} ({len(stored)} chats)")
print(f"chat rows scheduled for saving: {len(window.saved)} of 50; "
      f"flags set in memory: {sum(1 for c in window.chats.values() if c.get('archived'))}")
