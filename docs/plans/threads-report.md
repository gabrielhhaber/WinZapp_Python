# Report — UI freezes and thread usage

Execution of the plan `threads-investigation-plan.md`, on 2026-12-18, on
commit `7269189fd`. Details of each phase:
[evidence](threads-phase1-evidence.md) ·
[inventory](threads-phase2-inventory.md) ·
[main thread](threads-phase3-main-thread.md) ·
[locks](threads-phase4-locks.md) ·
[queue and CPU](threads-phase5-queue-and-cpu.md).

## 1. State of the evidence

- There were only logs from one machine, the maintainer's, which **does not
  freeze**: 12 h without any watchdog stall, maximum ping 165 ms, p95 below 1 ms.
- No log from an affected machine has been analyzed. The findings below come
  from code analysis and local measurements. None is yet "proven" as the
  cause of the reported freezes. Section 5 says what to ask for.
- The `fatal.log` on this machine has three `0x8001010d` errors (a COM call
  during a synchronous screen reader call) inside modal dialogs, and one native
  crash in the SQLite thread.

Probable classification, from what the code allows: **long waits that return on
the UI thread (class A)**, made worse by machine factors (disk, screen reader,
RAM). No definite deadlock involving the UI was found.

## 2. Findings in priority order

Certainty: **proven** (measured or reproduced), **confirmed in the code**
(mechanism read, no measurement on an affected machine), **hypothesis**.

### 1. The UI waits for the database behind sync writes

**Update (2026-12-19): partly fixed.** The LID mapping writes that
`register_jid_mapping` and `_extract_lid_mapping` make on the UI thread (a
new message bringing a new mapping) now run on an ordered worker,
`identity-db-writes` (`core/ordered_writer.py`), created with the database
and drained before it closes at shutdown. Also fixed: the startup
misfiled-group repair remembers when it is done (about 1 s on every launch);
startup contact writes, `_learn_sender_name` and the opened-conversations
list no longer wait for the database; opening a chat makes one database
call instead of two. Still open: moving the open-chat read off the UI thread
(it changes the focus announcement order; needs a screen-reader check) and
`synchronous=NORMAL`, which `docs/traps/sync-completion.md` rules out
("never ... dropping SQLite's durability guarantees"): a maintainer
decision. The `database call on the UI thread` log line names what is left.

- **Where**: `core/database_bridge.py` (one `aiosqlite` connection,
  synchronous calls of up to 20 s); UI calls in `identity.py:1254-1272`,
  `identity.py:351-357`, `conversation_navigation.py:287-300`,
  `backfill.py:690`, chat events (phase 3, 3.1).
- **Sequence**: sync runs up to 6 workers writing batches of 200
  messages. The UI receives a message from a new participant
  (`on_new_message` → `register_jid_mapping`/`_extract_lid_mapping`) or opens
  a chat, and the call goes to the end of the queue.
- **Evidence**: `bench_db_contention.py`, SSD: a small UI write goes from
  2.9 ms to a median of 111 ms (max. 144 ms) with 6 workers. It grows with the
  number of workers. On an HDD, or with an antivirus scanning the `-wal`, the
  `fsync` of each commit is 10 to 100 times more expensive.
- **Machine factor**: disk and antivirus. **Certainty**: proven (the
  queueing); hypothesis (that it is the cause in the field).
- **Proposed fix**: move the UI writes to the path that already exists and does
  not wait (`EventWritesMixin`/`LatestMetadataWrite`: `queue_*`), starting
  with `set_lid_mapping`, `upsert_contacts_batch`, `delete_unresolvable_*` and
  `set_metadata_json` called from handlers. The read when opening a chat
  can go to a worker, with a `CallAfter` at the end. Also evaluate
  `PRAGMA synchronous=NORMAL` (safe against corruption in WAL; it only loses
  the last transactions on a power failure): in the test, +27% throughput and
  median wait from 111 ms to 62 ms. Size: medium. Risk: medium (write order and
  sync tests).

### 2. Fallback to a full save on the UI thread

**Update (2026-12-19): fixed.** Every fallback runs on one worker
(`ChatsStoreMixin._save_data_in_background`), and failures during a save
ask for one more pass, not one each. It saves the LID mappings too, which
`_schedule_save` would not have.

- **Where**: `identity.py:1273-1276` and `identity.py:358-360` call
  `save_data()` when the incremental write fails; `save_data`
  (`chats_store.py:1840`) holds `_data_save_lock` and writes the whole state
  (120 s timeout).
- **Sequence**: on a slow disk the incremental write times out (20 s,
  `DatabaseBridgeTimeout`). The fallback waits for `_data_save_lock` (which
  another identical fallback, from the Socket.IO thread, may be holding) and
  writes everything into the same slow queue. Up to 20 s + the lock wait + 120 s
  with the window frozen.
- **Certainty**: confirmed in the code. **Factor**: disk.
- **Proposed fix**: never do the fallback on the UI thread. Instead of
  `save_data`, mark dirty and call `_schedule_save` (which already writes on a
  worker). Size: small. Risk: low. Test: the method called on a stub with a `db`
  that raises `DatabaseBridgeTimeout` does not call `save_full_state`.

### 3. Synchronous speech, with a cost that depends on the screen reader

- **Where**: `core/accessible_speech.py:93`; `accessible_output2` drivers.
- **Sequence**: each `output()` tests the drivers in order (System Access,
  NVDA, JAWS…) and speaks, all on the calling thread. With JAWS there are two
  cross-process COM calls per utterance. With NVDA, two RPC calls. Busy screen
  reader = UI waiting. COM objects created on the main thread are also used
  from workers.
- **Certainty**: confirmed in the code; time per utterance not measured.
- **Factor**: screen reader, version, add-ons. This explains "only on some
  computers" well.
- **Proposed fix**: measure first (section 3, item 3). If confirmed: one speech
  thread that owns the COM objects, with a queue (utterances with `interrupt`
  discard the pending ones), and the active driver cached for a few seconds
  instead of calling `is_active()` on every driver for every utterance. Size:
  medium. Risk: medium (speech order and interruption are part of
  accessibility).

### 4. Modal dialogs opened inside handlers (`0x8001010d`) — not a freeze cause

**Update (2026-12-19): ruled out, no code change.** A fourth entry appeared
on 2026-12-18 23:59 (pid 45244, `add_member_dialog.py` `_finish` showing a
`wx.MessageBox`). That process kept running for 16 hours afterwards with no
watchdog stall. Two of the four entries were already inside a
`wx.CallAfter` callback, so opening the dialogs with `CallAfter` would not
change anything. `0x8001010d` is a first-chance COM exception that Windows
raises and handles while a screen reader reads a native message box;
Python's `faulthandler` writes every exception code with the high bit set,
handled or not. The original analysis is kept below.

- **Where**: 391 dialogs; the three in `fatal.log` are in `settings.py`
  (`_check_quick_tip`), `group_invitation_links.py:216-226`,
  `transcription_flow.py:1219-1230`.
- **Certainty**: proven that it happens (`fatal.log`); one run ended with no
  close recorded right after. **Factor**: screen reader.
- **Proposed fix**: the pattern in `neonize_bridge.py:171` (speak first and
  open the dialog with `wx.CallAfter`) at the three points. Then, in the dialogs
  opened by menu/keyboard handlers that the inventory lists. Size:
  small per point.

### 5. WPPConnect Node at normal priority and a heap of up to 4 GB

**Update (2026-12-19): measured first, priority unchanged.** Chrome inherits
Node's priority, and calls run their audio and video in that Chrome
(`api_patches/src/util/callMediaBridge.ts`), so a lower priority could break
calls on a busy machine. Every census (10 min) now writes
`[ui-census] engine processes: n=… working_set=…MB private=…MB cpu=… cores
since the last line; system ram_free=…MB ram_load=…%` (`core/engine_census.py`):
every process WinZapp started (Node and its Chrome, or the Neonize bridge)
plus any running from WinZapp's folder. Decide on the priority and the heap
cap from those lines on an affected machine.

- **Where**: `wpp_server.py:1316` (`--max-old-space-size=4096`, without
  `background_creationflags`, which the other child processes use).
- **Sequence**: on a machine with 4 GB of RAM or a 2-core CPU, Node +
  Chrome compete for CPU on equal terms with the UI thread and can push the
  system into paging.
- **Certainty**: confirmed in the code; effect not measured. **Factor**: RAM and
  CPU.
- **Proposed fix**: measure Node's memory use on large accounts; evaluate
  below-normal priority for Node (Chrome inherits it) and a heap cap
  proportional to RAM. Risk: medium (WhatsApp Web latency).

### 6. F5/Shift+F5 do up to ~31 s of HTTP on the UI thread

**Update (2026-12-19): fixed.** The check runs on
`sync-resync_connection_check` and each shortcut continues with
`wx.CallAfter`, checking again for a sync or Shift+F5 that started meanwhile.

- **Where**: `sync.py:99`/`_on_menu_resync_conversation` →
  `check_wa_connection_http` (`connection.py:1960`), with timeouts of 10, 6, 5
  and 10 s, and `_unlink_decision_lock` held by another path during HTTP.
- **Certainty**: confirmed in the code. **Factor**: slow Node, network filtered
  for `web.whatsapp.com`.
- **Proposed fix**: run the check on a worker and continue with
  `CallAfter`. Small.

### 7. Message bursts: full work per event on the UI

- **Where**: `on_new_message`/`on_historical_message` via `CallAfter`; up to 12
  threads/timers and 9 database calls within 2 calls (phase 5,
  5.1).
- **Certainty**: confirmed in the code; cost per event not measured.
- **Proposed fix**: measure (section 3, item 3). Then group history events into
  batches in a single `CallAfter`, as `CoalescedCallback` already does for
  progress.

### 8. Continuous background load while the program is idle

**Update (2026-12-19): fixed.** `missing-local-history` now honours
`_verified_activity` like the other planner rules
(`incremental_sync.activity_already_fetched`): a chat is asked again only
when its activity moves, and once per launch.

- 12 `missing-local-history` chats fetched again every minute, always empty;
  plus polling every 10 and 30 s (phase 1, 1.2). Small here, larger on large
  accounts and weak CPUs. A defect of the sync gate
  (`docs/traps/sync-completion.md`), separate from this report.

### 9. Handles leaking on every notification

- ~2 Semaphore and ~1 Event per toast (phase 5, 5.4). **Proven** by the
  correlation in the log. It does not freeze the UI. It degrades sessions that
  last days. Probable cause: `on_activated` delegates of the WinRT objects. Fix:
  remove the handlers (keep the tokens) when the toast leaves or is replaced.

### 10. Minor

- `contacts.py:391`: `wx.MessageBox` opened from the contacts loop thread in
  the exception path. Replace with `wx.CallAfter`. **Fixed 2026-12-19**, with `get_contacts`.
- The 30 ms audio timer updates the slider 33 times per second (events for the
  screen reader) and keeps running when `_audio_stream is None`. **Fixed
  2026-12-19**: the slider is set only when it moves; an idle timer stops.
- `_perform_shutdown` touches a `wx.Timer` and the tray icon from the
  `winzapp-shutdown` thread (limited by the 150 s deadline). **Fixed
  2026-12-19**: those steps run on the UI thread, at most 5 s each.
- Two lock cycles in the WhatsApp Web catalog updater and four reentries in
  `_hold_*` (phase 4). **Checked 2026-12-19: none is real.** The cycle
  joined two different lock files (`_FETCH_LOCK_FILE`, `_APPLY_LOCK_FILE`)
  under one name, and both are non-blocking anyway. `tree_lock` and the
  `NamedLock` behind the `_hold_*` helpers are re-entrant for their thread.
  `thread_inventory.py` now names a lock taken by a call with its argument
  and knows those helpers; it reports 0 cycles and 0 re-entries.
- 194 of 340 threads have no name. **Fixed 2026-12-19**; a test keeps it so.
- Native crash of 2026-12-02 in the `aiosqlite` thread: no identifiable cause
  with what exists.

## 3. Instrumentation (phase 6)

### Implemented (items 1 to 4 on 2026-12-19; items 5 to 7 later)

What to look for in the `log.log` of an affected machine:

| Line | What it says | Where the code is |
|---|---|---|
| `[ui-watchdog] other threads at N.Ns into the stall (K threads):` | the stack of each thread, with its name, at the start of the stall and again at 10 s; not written for a modal dialog | `core/stall_diagnostics.py`, `chat_list.py` (`start_ui_watchdog`) |
| `[ui-latency] database call on the UI thread [DatabaseManager.metodo] (N other calls in flight when it started)` | a database call made by the UI that took more than 100 ms, and how many other calls were already in the queue when it entered | `core/database_bridge.py` (`_run_scheduled`) |
| `[ui-latency] speech call ran long [speak Jaws, UI thread]` | speech that took more than 100 ms, by driver and thread (also `silence`) | `core/accessible_speech.py` |
| `[ui-latency] event handler ran long [new message]` / `[history message]` | `on_new_message`/`on_historical_message` above 100 ms | `message_events.py` |
| `[environment] app=… engine=… cpus=… ram_total=… ram_free=… power=… data_disk=ssd/nvme data_free=… screen_readers=NVDA 2026.3.2…` | the machine, once per startup, on its own thread | `core/environment_report.py`, `main.py` |
| `[ui-latency] log write ran long [UI thread\|worker]` | a log write that took more than 50 ms (lock wait + format + write) | `client/core/log_timing.py` (`TimedFileHandler`, used by `setup_logging` in `client/main.py`) |
| `[ui-latency] garbage collection paused [generation N, UI thread\|worker] (K objects freed)` | a garbage collector pause of more than 100 ms, via `gc.callbacks` | `client/core/gc_pauses.py`, wired in `start_ui_watchdog` (`client/main_window/chat_list.py`) |

Each latency line is limited to one every 30 s per key and adds up the
occurrences in the interval. None has a JID, name, text or path. Tests in
`tests/test_freeze_instrumentation.py`. The log write and garbage collector
lines have their tests in `tests/test_log_timing.py` and
`tests/test_gc_pauses.py`.

Known limits:
- In the packaged executable without the `.py` files, the stack has no code
  lines, so a modal dialog is not recognized and produces both full stacks.
- Named screen readers: NVDA, JAWS and Narrator. Others appear only as
  `screen_reader_flag=on`.
- Antivirus and the number of open accounts are not in the environment line.

### Implemented later

Items 5, 6 and 7 of the original proposal were implemented after items 1 to 4:

5. **Log write time** above 50 ms (lock wait + format + write), reported as
   `[ui-latency] log write ran long [UI thread|worker]`. Code in
   `client/core/log_timing.py` (`TimedFileHandler`, used by `setup_logging` in
   `client/main.py`). Tests in `tests/test_log_timing.py`.
6. **Garbage collector pauses** above 100 ms, via `gc.callbacks`, reported as
   `[ui-latency] garbage collection paused [generation N, UI thread|worker] (K objects freed)`.
   The gc callback only queues the sample. It must not log, because it can run
   under the log handler's lock. The ui-watchdog thread writes the queue once a
   second. Code in `client/core/gc_pauses.py`, wired in `start_ui_watchdog`
   (`client/main_window/chat_list.py`). Tests in `tests/test_gc_pauses.py`.
7. **Thread names**: all 194 unnamed `threading.Thread(...)` calls now have
   `name="<module>-<what it does>"`. `tests/test_threads_are_named.py` fails on
   a new unnamed one.

## 4. Reproduction (phase 7)

- `winzapp_tools/bench_db_contention.py`: measures the UI's database wait
  during parallel writes, with and without `synchronous=NORMAL`. It accepts
  `--dir` to run on a slow disk. It is the cheapest way to confirm
  finding 1 on an affected machine without opening WinZapp.
- `winzapp_tools/thread_inventory.py` (with `tests/test_thread_inventory.py`):
  redoes the whole inventory and the paths after each fix.
- Measured: creating 500 threads/timers does not leak handles on Python 3.13.15,
  which ruled out threads as the source of the handle growth.

## 5. What to ask the user for

From one or more affected machines, right after a freeze and before
reopening WinZapp: `log.log`, `shutdown_audit.log` and `fatal.log` from the
account's `logs` folder; screen reader and version; CPU, RAM, disk type,
antivirus; engine (WPPConnect or Neonize); number of chats; other open
accounts; what they were doing and how long it froze. If possible, the output of
`bench_db_contention.py --dir <WinZapp data folder>` on that machine.

## 6. Examined and ruled out

- `_SYNC_GATE` and the HTTP pool making the UI wait for sync: the lock only
  applies to workers and the pool does not block.
- `app_settings_lock` on window activation: it already uses `timeout=0`.
- `_lid_mapping_lock` held during heavy work: only in-memory work.
- `run_on_main_thread` deadlocking with startup: the waits are in workers.
- Thread leak: `py_threads` and thread handles stable over 12 h.
- `IncrementalDenoiseController._lock` with HTTP: it was a `dict.get`.
