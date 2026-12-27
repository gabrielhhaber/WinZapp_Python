# Phase 3 — What runs on the main thread and can block

`thread_inventory.py ui-paths --depth 3` found 1,207 paths from a wx entry
point to an operation that waits. The paths at depth 0–2 were read one by
one. What follows is what was confirmed in the code.

## 3.1 Database on the UI thread

**Mechanism.** `DatabaseBridge` (`core/database_bridge.py`) dispatches every
call to an asyncio thread and waits for the result (up to 20 s; 120 s for
batch operations). Underneath there is **a single** `aiosqlite` connection,
which runs everything on one thread. So a call made by the UI waits for all
the calls that the sync workers queued before it. The database runs in WAL
without `PRAGMA synchronous` (default FULL: `fsync` on every commit) and with
`secure_delete=ON` (`core/database.py:304-313`).

**Measured** with `winzapp_tools/bench_db_contention.py` (phase 7), SSD on
this machine, real database in a temporary folder:

| Scenario | Small UI write (`set_metadata_json`) | Page read (`get_messages`, 200) |
|---|---|---|
| No load | median 2.9 ms | 2.6 ms |
| 4 workers inserting batches of 200 | median 57 ms, max 93 ms | median 5 ms, max 35 ms |
| 6 workers | median 111 ms, max 144 ms | median 2.9 ms, max 16 ms |
| 6 workers, `synchronous=NORMAL` | median 62 ms, max 129 ms | p95 41 ms |

The wait for a write grows with the number of workers: it is the queue. On an
HDD, or with an antivirus scanning the `-wal` file, each `fsync` costs 10 to
100 times more than on an SSD. The same write then takes hundreds of
milliseconds to seconds. **This is the most likely machine factor for
"freezes on some computers".**

**Where the UI writes to or reads from the database synchronously**
(checked):

| Entry point | Calls | Frequency |
|---|---|---|
| `on_new_message` (`CallAfter` from `websocket_client.py:1624`, `2641`) → `register_jid_mapping` (`message_events.py:753`) | `set_lid_mapping`, `upsert_contacts_batch`, `delete_unresolvable_lid` (`identity.py:1254-1272`) | every new @lid mapping |
| `on_new_message` / `on_historical_message` → `_extract_lid_mapping` (`message_events.py:762`) | `set_lid_mapping`, `upsert_contacts_batch` (`identity.py:351-357`) | every new mapping; many on the first sync and in group history |
| `on_new_message` → `_learn_sender_name` | `delete_unresolvable_name` | every learned name |
| `navigate_to_conversation` → `_load_conversation_page_from_db` (`conversation_navigation.py:287`, `300`) | `get_messages`, `get_message_count` | **every chat opened** |
| `navigate_to_conversation` → `_note_conversation_opened` (`backfill.py:690`) | `set_metadata_json` | first opening of each chat |
| Chat events (archive, pin, mute, block, delete) via `CallAfter` | `set_metadata_json`, `upsert_chat`, `delete_chat` | per event |
| `message_list` up key at the top → `_load_older_messages` | `get_messages` | per page |
| Delete messages, lock chat, per-chat translation | `delete_message`, `set_metadata*` | per action |

**Aggravating factor: the fallback to a full save.** In
`register_jid_mapping` (`identity.py:1273-1276`) and `_extract_lid_mapping`
(`identity.py:358-360`), if the incremental write fails, the code calls
`self.save_data(self.chats, self.contacts)`. This writes **the whole state**
(`save_full_state`, 120 s timeout) while holding `_data_save_lock`. On a slow
machine the most likely failure is exactly `DatabaseBridgeTimeout` after
20 s. The sequence on the UI thread is then:

1. it waits 20 s for the small write, which times out;
2. it waits for `_data_save_lock`, which may be held by another identical
   fallback (the one on the Socket.IO thread, or `history.py:666`), since no
   current `get_remote_chats` call uses `persist_full=True`;
3. it writes the full state, up to 120 s, into a database queue that was
   already so slow that the small write timed out.

`_extract_lid_mapping` itself also runs on the Socket.IO thread
(`identity.py:232`). There the same fallback does not freeze the window, but
it holds `_data_save_lock`.

What is fine: `queue_message_status`, `queue_presence_names`,
`queue_message_drafts` and `queue_contacts` are already queued without
waiting (`core/event_writes.py`, `core/latest_metadata.py`). The pattern
exists. It still has to be applied to the paths above.

## 3.2 Synchronous speech (screen reader), dependent on the machine

`MainWindow.output` → `AccessibleSpeechOutput.output`
(`core/accessible_speech.py:93`) calls `accessible_output2` **on the calling
thread**, with no queue. Each speech call:

1. walks the drivers calling `is_active()` until it finds one, in this order:
   System Access → NVDA → JAWS → Window-Eyes → Dolphin → PC Talker → ZDSR →
   SAPI5 (`accessible_output2/outputs/__init__.py`, priorities in each
   module);
2. calls `speak()` on the chosen driver.

Cost per machine:

| Machine | Calls per speech |
|---|---|
| NVDA running | System Access DLL; `nvdaController_testIfRunning` + `nvdaController_speakText` (RPC to the NVDA process) |
| JAWS running | System Access DLL; NVDA test RPC (fails); **two cross-process COM calls to JAWS** (`SayString("", 0)` in `is_active`, then `SayString(text)`) |
| No screen reader | all drivers, then SAPI5 (COM) |

An RPC or COM call to another process waits for that process. When NVDA or
JAWS is busy (a slow add-on, a heavy application in focus), the speech waits,
and the UI thread waits with it. An outgoing COM call made by the UI thread
also runs a COM message loop. That loop dispatches messages sent to the window
in the middle of the handler (reentrancy).

This varies with the installed screen reader and its version. It explains
"only on some computers" well. There is no measurement of how long each
speech call takes (phase 6, item 3).

Speech also comes from worker threads (e.g. `websocket_client.py:1008`,
`1026`, `2284`, `2352`). For NVDA (a DLL with RPC) this works. For JAWS and
SAPI5 the COM object was created on the main thread (`main.py:571`), and using
it from another thread without marshalling is invalid in COM. The `except` in
`Jaws.is_active` swallows the error, and the speech falls to the next driver
(SAPI) or is lost.

## 3.3 Modal dialogs opened inside handlers (`0x8001010d`)

The three occurrences of `RPC_E_CANTCALLOUT_ININPUTSYNCCALL` in `fatal.log`
(phase 1) are inside `ShowModal`/`wx.MessageBox` opened synchronously by menu,
keyboard or timer handlers:

| Stack | Today |
|---|---|
| `_check_quick_tip` (via `CallLater`) | `main_window/settings.py` |
| `Ctrl+,` → `_on_ok` → `_apply_whatsapp_link_association` → `wx.MessageBox` | `main_window/group_invitation_links.py:216-226` |
| context menu → `transcribe_inline` → `_offer_settings` → `ShowModal` | `ui/transcription_flow.py:1219-1230` |

There are 391 modal dialogs in the code. The inventory lists 308 paths from
handlers to one of them. The safe pattern already exists in
`main_window/neonize_bridge.py:171` and `main_window/port_notice.py:18`:
speak first, then open the dialog with `wx.CallAfter`, outside the screen
reader's synchronous call. In the only run with no recorded shutdown
(2026-11-15), the exception was the last thing recorded.

## 3.4 HTTP on the UI thread

| Entry point | Calls | Worst case |
|---|---|---|
| F5 / Shift+F5 (`sync.py:99`, `_on_menu_resync_conversation`) → `check_wa_connection_http` | `status-session` (10 s), `HEAD web.whatsapp.com` (6 s, `connection.py:1282`), `host-device` (5 s), `start-session` (10 s) | ~31 s with a slow Node or a filtered network |
| Disconnect / failed pairing → `_reset_credentials_and_show_pairing` → `_set_wa_token` | `coord_locks.sessions_lock` (cross-process), held by another worker during the logout HTTP call | depends on the other process |
| `Connect.on_switch_to_qrcode` → `start_qrcode_connection` | `api_get`, `time.sleep(delay)` in `connect_websocket` | user click |

The `_SYNC_GATE` gate (`core/api_client.py`) and the HTTP pool
(`main_window/http_pool.py`, `pool_block=False`) do **not** make the UI wait
behind the sync. This was verified.

## 3.5 `subprocess` on the UI thread

`switch_to_account` (`account_launcher.py:69-75`, `Popen` + `time.sleep`),
opening media (`media_files.py:125`, `subprocess.call`), show in folder,
listing cameras (`call_video.py:62`, `subprocess.run`), stopping the server on
exit. All are triggered by a user action. Creating a process is slow with an
antivirus, but this does not explain a spontaneous freeze.

## 3.6 Workers touching the UI without `CallAfter`

`thread_inventory.py worker-ui` found few cases. The real ones:

| Where | What |
|---|---|
| `main_window/contacts.py:391` | `get_remote_contacts`, called by the background loop `start_periodic_contacts_sync._loop` (`contacts.py:446`), opens `wx.MessageBox` **from the worker thread** on the exception path |
| `main_window/window_lifecycle.py:705-746` | `_perform_shutdown` runs on the `winzapp-shutdown` thread. It stops `wx.Timer`s, removes the tray icon and closes call dialogs. Shutdown has a hard deadline (`_arm_hard_exit`, 150 s), so it does not hang forever |

## 3.7 CPU work on the UI thread

On this machine, `populate_messages` rebuilds 200 rows in 47–63 ms, and
`_do_scheduled_refresh_active_messages` takes 10 ms on average (max 71 ms).
On a CPU five times slower, the rebuild goes over 250 ms (a noticeable delay
in speech), but it does not reach 2 s.
