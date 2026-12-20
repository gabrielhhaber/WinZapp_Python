# Investigation plan: UI freezes and thread usage in WinZapp

Working document for the model that will run the investigation. It is not a
fix plan. The expected result is a report with proven causes and proposed
fixes, in priority order.

Base: commit `7269189fd`, branch `performance` (same as `main` at that commit).
The line numbers below are valid for that commit. Confirm them before use.

## 1. Problem

The program freezes on some computers and not on others. The suspicion is
incorrect use of threads, timers and the event queue, mainly affecting the main
window (the wx thread).

We do not yet know:

- whether "freezes" means a long freeze (seconds), a repeated short delay
  (hundreds of ms, the screen reader speaks late), a permanent hang (deadlock),
  or a hang on startup or on shutdown;
- what the affected machines have in common.

Phase 1 exists to answer these two questions before reading any code.

## 2. Repository rules that limit the investigation

Read `CLAUDE.md` in full before starting. The rules that matter most here:

1. **No test and no script may open a wx window** or install WinEvent hooks.
   Never use `--run-wx-gui` or `WINZAPP_RUN_WX_GUI_TESTS=1`. The maintainers
   are blind, and a window stealing focus has already knocked NVDA down. Every
   measurement with the real interface is done by the user, running the normal
   application, and read afterwards from the log.
2. **Local session: one agent at a time, one serial `pytest` at a time.** No
   `pytest -n auto`, no parallel subagents running tests, no process left
   running in the background. Use the repository's `.venv`.
3. **Logs without personal data**: never a JID, phone number, name or message
   text. Only counts, milliseconds, function names and thread names
   (`docs/traps/log-pii.md`).
4. New code goes in the module that owns the responsibility, with a test in the
   same change (extracted pure logic, or a method called on a stub). File size
   budget is in `tests/test_god_file_split_structure.py`.
5. Do not edit `client/api/` or `neonize_bridge/neonize_build/`.
6. Commit only when the user asks. Issues, PRs and commits are in English.
7. Do not start or stop the user's WinZapp. If you need a real run, ask the
   user.

## 3. What already exists (do not rebuild)

| Piece | Where | What it does |
|---|---|---|
| UI watchdog | `client/main_window/chat_list.py`, `start_ui_watchdog` (~line 560) | The `ui-watchdog` thread sends one `wx.CallAfter` per second. With no answer in 2 s, it writes `[ui-watchdog] UI thread unresponsive` with the stack of **the main thread only**, and later `responsive again after X s`. |
| Short latency | `client/core/ui_latency.py` | Ping answered above 250 ms and focus/key handler above 80 ms, with a summary every 30 s. |
| Window and handle census | `client/core/ui_census.py`, `client/core/bind_census.py` | A `[ui-census]` line every 10 min: windows, GDI/USER handles, Python threads. |
| Process census | `client/core/process_census.py` | Memory, handles and the object types that grow. |
| Abrupt death | `client/core/abrupt_exit.py` | `faulthandler` with all threads in case of a native crash. |
| Database bridge | `client/core/database_bridge.py` | Synchronous calls to SQLite (asyncio in its own thread) with a bounded wait: 20 s, 120 s for batch operations. The file itself says this is the most reported symptom of "stopped responding". |
| Deferred writes | `client/core/write_behind.py` | Moves writes to `global/app.json` and to the key vaults off the wx thread (cross-process lock with a 10 s wait). |
| Timer from a worker | `_start_debounce_timer` in `chat_list.py` | `wx.CallLater` can only be created on the main thread. |
| Tests for this area | `tests/test_ui_watchdog.py`, `test_ui_latency.py`, `test_ui_census.py`, `test_shutdown_paths_off_main_thread.py`, `test_edit_message_off_ui_thread.py`, `test_wpp_update_not_on_main_thread.py`, `test_debounce_timer_off_main_thread.py` | They show the accepted test pattern. |

History: issue #992 (screen reader speaking late) and the watchdog comments,
which record two earlier wrong theories (storm of list updates; pagination
window too large). Read #992 and the linked issues with `gh issue view` before
forming hypotheses.

Known gaps in this instrumentation, which phase 6 proposes to close:

- the recorded stack is only the main thread's, so a deadlock shows who waits,
  but not who holds the lock;
- nothing measures the depth of the `CallAfter` queue or who fills it;
- nothing measures lock wait time;
- 241 of the 352 thread creations have no `name=`, which makes a thread dump
  almost unreadable.

## 4. Size of the surface (measured in `client/`, without `api/` and `node/`)

| Pattern | Files | Occurrences |
|---|---|---|
| `threading.Thread(` | 178 | 352 (340 with `daemon=True`, 241 without `name=`) |
| `threading.Timer(` | 16 | 19 |
| `ThreadPoolExecutor` | 8 | 19 |
| `Lock/RLock/Condition/Semaphore` | 103 | 151 |
| `threading.Event(` | 56 | 114 |
| `wx.CallAfter(` | 204 | 744 |
| `wx.CallLater(` | 46 | 59 |
| `wx.Timer(` | 15 | 16 |
| `time.sleep(` | 53 | 116 |
| `.result(` / `.wait(` | 52 | 99 |
| `.join(` of a thread | 18 | 25 |
| `asyncio.run` / `run_coroutine_threadsafe` / new loop | 41 | 50 |
| `subprocess.*` | 25 | 50 |
| `requests`/`session` HTTP | 23 | 93 |
| `ShowModal(` | 123 | 230 |
| `wx.IsMainThread` / `main_thread()` | 15 | 18 |
| COM (`comtypes`, `CoInitialize`) | 8 | 34 |

There is no `EVT_IDLE`, `wx.Yield` or `wx.PostEvent`: all passing of work from
a worker to the UI is done with `wx.CallAfter`.

Heaviest files:

- `wx.CallAfter`: `core/websocket_client.py` (37), `main_window/calls.py` (30),
  `main_window/sync.py` (29), `updater.py` (21).
- Threads: `main_window/calls.py` (13), `ui/dialogs/conversation_data_dialog.py`
  (11), `ui/dialogs/connect.py` (11), `ui/conversation_panel/voice_recording.py`
  (11), `main_window/identity.py` (7).
- `time.sleep`: `main_window/connection.py` (10), `main_window/sync.py` (8).
- Synchronous database: `main_window/sync.py`, `identity.py`, `chats_store.py`,
  `message_events.py`, `chat_actions.py`.

Periodic wx timers: audio playback at 30 ms
(`ui/conversation_panel/audio_playback.py`, `audio_seek.py`, `media_files.py`),
status bar (`main_window/status_bar.py`, `_TICK_MS`), presence at 20 s
(`main.py:1594`, `window_lifecycle.py:220`), away (`main_window/away.py`),
storage at 30 s (`main_window/storage_runtime.py`), call link waiting room
(`main_window/call_links.py`), voice recording at 300 ms, media viewer at
250 ms, video player (`core/video_player.py`).

Long-lived pools: `_msg_bg_executor` and `_transcription_write_queue`
(`main.py:1184` and `1196`), `ai-media` with 2 workers
(`core/ai_media/service.py:22`). Per-operation pools: `backfill.py:1139` and
`1661`, `sync.py:2649`, `groups.py:485`, `bulk_read_state.py:92`.

Log: one synchronous `logging.FileHandler` on the root logger (`main.py:1979`).
Every thread that writes a log competes for the same handler lock, including
the main thread.

## 5. Phases

Mandatory order: 1 → 2 → 3. Phases 4 and 5 depend on the phase 2 inventory.
Phase 6 starts only when the hypotheses from phases 3 to 5 are written.

### Phase 1 — Field evidence and symptom classification

Goal: learn what kind of freeze it is and what the affected machines have in
common. Without this, the static audit turns into a list of 700 suspects.

1. Ask the user, from at least one affected machine and one unaffected machine,
   for: `log.log` and `shutdown_audit.log`
   (`docs/reference/diagnosing-from-logs.md`; `log.log` is truncated on every
   start, so it must be copied before reopening the program).
2. Extract from each log:
   - all `[ui-watchdog]` lines: the duration of each freeze and the stack;
     group by the innermost frame that belongs to `client/`;
   - the `ui_latency` summaries (slow pings and handlers);
   - the `[ui-census]` lines and the process census: threads, handles and
     memory over time;
   - what the workers wrote inside each freeze window.
3. Classify each occurrence:
   - **A. Long block that returns**: stack stopped on I/O, a lock or a wait.
   - **B. Deadlock**: `responsive again` never appears.
   - **C. Full queue**: the stack changes at each sample, always inside
     `CallAfter` or timer callbacks.
   - **D. Repeated short delay**: no 2 s stall, but many pings above 250 ms.
   - **E. Only on startup or only on shutdown.**
   - **F. Degradation over hours**: growing census.
   - **G. Modal dialog**: known false positive of the watchdog.
4. Build the machine table (ask the user for what the log does not say):

   | Factor | Why it matters |
   |---|---|
   | CPU cores and frequency | GIL contention with many threads; Node and Chrome competing. |
   | RAM and paging use | Long pauses on any memory access. |
   | Disk (HDD, SSD, encrypted) | Synchronous database, log and configuration files. |
   | Antivirus | Delays file open, process creation and DLL loading. |
   | Screen reader and version | Speech and accessibility calls on the main thread. |
   | Engine (WPPConnect or Neonize) | Two different network and process paths. |
   | Account size (chats, groups) | Event volume and cost of rebuilding lists. |
   | Audio devices (Bluetooth, USB, virtual) | Device enumeration and opening can block for seconds. |
   | Several accounts open | Cross-process locks (`coord_locks.py`, `app.json`). |
   | Windows version, power plan, laptop on battery | Efficiency mode and background process throttling. |
   | Proxy, VPN, IPv6 | Calls to `127.0.0.1:6300` and to external servers. |
   | WinZapp version, installer or zip | Compare the same version. |

Output: `docs/plans/threads-phase1-evidence.md` with the classification and the
table. If the user has no logs, go on to phase 2 and leave phase 6
(instrumentation) ready for the next collection.

### Phase 2 — Complete static inventory

Goal: a catalog of every use of threads, timers and synchronization, generated
by a tool and reproducible.

1. Write an `ast` analysis script in `winzapp_tools/` (only reads code, without
   importing `wx` or modules from `client/`), with a test. It walks `client/`
   (except `api/`, `node/`, `__pycache__`) and the top-level `.py` files of
   `neonize_bridge/`, and emits CSV or JSON with one row per occurrence: file,
   line, containing function, kind, and the fields below.
2. Tables to produce:
   - **Threads**: target, `name`, `daemon`, who starts it (UI handler, worker,
     initialization), whether it is a long-lived loop or a short task, how it
     ends (`Event`, flag, `join`), whether it can be created in a burst (one per
     event or one per list item).
   - **`threading.Timer`**: interval, whether it is recreated on each fire,
     whether the callback touches the UI. Pay attention to
     `chats_store.py:1960` (0.15 s timer for `_do_save`) and the two in
     `updater.py`.
   - **Executors**: `max_workers`, lifetime, who waits for the result and in
     which thread.
   - **`wx.Timer` and `wx.CallLater`**: interval, owner, handler, where it
     stops, whether it keeps running with the window hidden or minimized, cost
     of the handler.
   - **`wx.CallAfter`**: source function, target, whether the source is a loop
     or a network event handler (burst candidate), whether coalescing exists
     (`core/coalesced_callback.py`, `core/debounce.py`).
   - **Locks**: attribute name, type, where it is created, all acquisition
     points, and what is called while it is held.
   - **Blocking waits**: `time.sleep`, `.join`, `.result`, `.wait`, `.acquire`,
     `event.wait`, with or without a timeout. Without a timeout today, by rough
     search: 8 `.acquire()`, 5 `.wait()`, 7 `.result()`, plus the
     `event.wait()` in `run_on_main_thread` (`connection.py:1240`).
   - **Synchronous I/O**: calls to `self.db.*`/`DatabaseBridge`, HTTP
     (`core/api_client.py`, `core/bounded_http.py`, `main_window/http_pool.py`),
     `subprocess`, file open and write, `token_vault`, `coord_locks`.
   - **asyncio loops**: how many loops exist, in which threads, who calls
     `run_coroutine_threadsafe(...).result()` and from where.
   - **COM**: who calls `CoInitialize`, in which thread, with which apartment
     model.
3. Compare the counts with the table in section 4. A large difference means the
   script is missing cases (calls spread over several lines, import aliases,
   `Thread` passed as a variable).

Output: the script, its test and `docs/plans/threads-phase2-inventory.md` with
the summarized tables (the full CSV stays outside the repository or ignored by
Git).

### Phase 3 — What runs on the main thread and can block

Goal: an ordered list of the paths where the wx thread reaches a blocking
operation. This is the most important phase.

1. Determine the entry points of the main thread:
   - every method attached with `Bind(...)` and every menu or shortcut handler;
   - every target of `wx.CallAfter` and `wx.CallLater`;
   - every `wx.Timer` handler;
   - every target of `run_on_main_thread` (9 calls);
   - `MainWindow.__init__`, `init_UI` and the startup sequence in `main.py`
     (line ~891: the API modules and the WPPConnect server are checked and
     started synchronously before the window);
   - the shutdown paths (`main_window/window_lifecycle.py`,
     `session_lifecycle.py`, `close_action.py`).
2. For each entry point, follow the calls three or four levels deep and mark
   when it reaches:
   - `DatabaseBridge` (wait of up to 20 s or 120 s);
   - HTTP to `127.0.0.1:6300` or to the outside (note the timeout used);
   - `subprocess` (process creation is slow with antivirus);
   - `time.sleep`;
   - lock acquisition, `Event.wait`, `join`, `Future.result`;
   - file read or write, including configuration JSON (`app_settings.py:335`
     and `core/ai_credentials.py:172` already treat the UI thread specially;
     check that all callers go through there);
   - cross-process locks (`coord_locks.py`, `node_coord.py`,
     `update_coord.py`);
   - speech and screen reader (`core/accessible_speech.py`,
     `core/speech_backend.py`, `accessible_output2`): each call is synchronous
     into the screen reader and can take a different time on each machine;
   - audio: device enumeration and opening (`core/audio_devices.py`,
     `core/default_audio_endpoints.py`, `core/sound_system.py`, PyAudio,
     sounddevice, sound_lib);
   - Windows notifications (`core/notification_manager.py`, winrt);
   - token vault and encryption (`core/token_vault.py`, Fernet over many rows);
   - CPU work proportional to account size: rebuilding the chat list
     (`main_window/chat_list.py`, `chat_lists.py`), message rendering
     (`ui/conversation_panel/message_rendering.py`, `list_refresh.py`,
     `message_list.py`), sorting, JID normalization in a loop, missing
     `Freeze`/`Thaw` around list mutations.
3. Check the opposite direction: **workers touching the UI without
   `CallAfter`**. Any wx object method called off the main thread can hang or
   corrupt state, intermittently and depending on the machine. Look, in the
   targets of `threading.Thread`, of executors and in the handlers of
   `websocket_client.py`, for access to control attributes (`SetLabel`,
   `GetValue`, `Append`, `SetItem`, `Show`, `Enable`, `wx.MessageBox`,
   `ShowModal`, `wx.CallLater`, `wx.Timer`).
4. Classify each finding: frequency (on every key, on every received message,
   every minute, once), worst-case duration, and whether it depends on a
   machine factor from the phase 1 table.
5. Cross-check with the watchdog stacks from phase 1: whatever appears in both
   is top priority.

Output: `docs/plans/threads-phase3-main-thread.md`.

### Phase 4 — Deadlocks and lock order

Goal: prove or rule out a permanent hang.

1. From the lock inventory, build the graph "while holding X, it acquires Y".
   Any cycle is a deadlock candidate. Record both code paths.
2. Patterns to look for, one by one:
   - **A worker holds a lock and calls `run_on_main_thread`** (waits with no
     timeout, `connection.py:1240`), while the main thread tries to take the
     same lock. Examine the 9 calls and what each caller holds.
   - **The main thread waits for a worker** (`join`, `result`, `Event.wait`)
     that in turn did a `wx.CallAfter` and waits for the result.
   - **Lock held during I/O**: database, HTTP, file, `subprocess`. It is not a
     deadlock, but it turns a slow disk into a UI freeze if the main thread
     competes for the same lock.
   - **The `logging` lock**: a worker writing to a slow disk holds the
     `FileHandler` lock; the main thread stops at the next `logging.info`.
     Count the logs emitted on the hot UI paths.
   - **`DatabaseBridge`**: the asyncio loop thread must never call back into
     the bridge synchronously; `close()` against calls in flight
     (`_closing`/`_inflight`); `Future` callbacks that touch the UI.
   - **Non-reentrant `Lock`** reacquired on the same path (callback called
     while the lock is held).
   - **Modal dialog opened from inside a `CallAfter` callback**: the nested
     modal loop runs other pending callbacks, which can re-enter the same code
     with half-done state.
   - **Shutdown**: non-daemon threads, `join` without a timeout, `atexit`
     (`write_behind` waits up to 10 s), shutdown of Node, Chrome or the
     Neonize bridge on the main thread.
   - **COM**: an object created in one thread and used in another; a COM call
     entering the main thread while it waits for a lock.
3. For each cycle or pattern found, write the exact sequence of events that
   leads to the hang and say whether it depends on timing (race), which
   explains why it shows up only on some machines.

Output: `docs/plans/threads-phase4-locks.md`.

### Phase 5 — Event queue, timers and CPU contention

Goal: cover the freezes that have no single blocking call (classes C and D).

1. **`CallAfter` bursts**. For the producers in `websocket_client.py`,
   `sync.py`, `backfill.py`, `conversation_sync.py`, `message_events.py`,
   `chat_events.py`, `identity.py`, `contact_presence*.py` and
   `main_window/backlog_flood.py`: how many callbacks per network event,
   whether there is coalescing, and the cost of each callback. A 5 ms callback
   at 400 per second fills the whole main thread. Pay attention to reconnection,
   the first sync and the return from computer suspend.
2. **Timers**. For each `wx.Timer`: handler cost, whether it stops when what it
   serves is not in use, and whether two timers can be active together. The
   30 ms audio timer is the most frequent; confirm that it stops at the end of
   playback on every exit path.
3. **Thread bursts**. Places that create one thread per item or per event
   (instead of using a pool): how many can exist at the same time with a large
   account. Compare with the thread count in `[ui-census]`.
4. **GIL**. List the workers that do pure-Python CPU work for long periods:
   Fernet decryption in a loop, large JSON, JID normalization over thousands of
   items, building the state to save, numpy without releasing the GIL. On a
   2-core machine, with Node and Chrome alongside, this delays the main thread
   without it being blocked on anything. Also check local transcription and
   call audio processing.
5. **Busy-wait loops**: `while` with a short `time.sleep` (below 100 ms) and
   polling loops; add up the cost.
6. **Garbage collector**: with large object graphs, a generation 2 collection
   pauses all threads. There is only one use of `gc` in the client
   (`process_census.py`); consider measuring collection duration with
   `gc.callbacks`.
7. **Child processes**: Node, windowless Chrome and the Neonize bridge. Confirm
   which are created with below-normal priority
   (`core/background_priority.py`) and which are not. On a weak machine, the
   "freeze" may be a lack of CPU for the Python process.

Output: `docs/plans/threads-phase5-queue-and-cpu.md`.

### Phase 6 — Instrumentation to confirm in the field

Goal: that the next log from an affected machine states the cause without
inference. Everything permanent, cheap, free of personal data and tested.
Propose to the user before implementing; each item is a small, separate change.

1. **Dump of all threads on a stall**: when the watchdog detects the first
   stall (and again if it goes past, for example, 10 s), write the stack of all
   threads via `sys._current_frames()` with the name of each one, limited in
   size and frequency. This is what shows who holds the lock.
2. **Name the threads**: give `name=` to the 241 unnamed creations, starting
   with the heaviest files. A mechanical change; it can have a structure test
   that prevents new unnamed threads.
3. **Depth and origin of the `CallAfter` queue**: a single wrapper (for example
   in `client/core/`) that counts pending callbacks, measures the time between
   scheduling and running and the duration of each callback, and writes a
   periodic summary with the N most expensive targets (qualified function name,
   count, total ms). Migrating the 744 sites can be gradual, starting with the
   phase 5 producers.
4. **Lock wait and hold time**: a wrapper for the locks that phase 4 identifies
   as contended by the main thread, logging waits above a threshold.
5. **Log latency**: measure the `emit` time of the `FileHandler` and write a
   summary when it passes the threshold. If confirmed, the fix is
   `QueueHandler`/`QueueListener`.
6. **I/O on the main thread**: in `DatabaseBridge._call`, HTTP and
   `subprocess`, log a warning when the call comes from the wx thread and takes
   more than, for example, 100 ms, with the operation name.
7. **Environment line at the start of the log**: cores, RAM, Windows version,
   engine, detected screen reader, number of open accounts. Machine data only,
   nothing personal.
8. **Garbage collector pauses** above a threshold.

Reuse `ui_latency.LatencyReporter` for the rate limit and follow the format of
the existing tests (`tests/test_ui_watchdog.py`, `tests/test_ui_latency.py`).

### Phase 7 — Controlled reproduction

Goal: reproduce at least the two main hypotheses without opening a window.

1. **Pure-logic tests** that prove the defect: lock order with real threads and
   barriers, `run_on_main_thread` with a fake dispatcher, the database bridge
   with a slow loop. Repository pattern: unbound method on a stub.
2. **Slowness injection** through an environment variable, for diagnosis only:
   artificial delay in the database, in local HTTP, in file writes and in
   speech. It lets the user confirm, in the real application, that the
   reproduced symptom is the same one they see.
3. **Simulate a weak machine** in a run done by the user: affinity set to 1 or
   2 cores and below-normal priority on the Python process, slow disk (HDD or
   USB stick profile), large account.
4. **Event load**: the tests marked `load` (`--run-load`) and
   `main_window/backlog_flood.py` show how the project already simulates
   bursts; use them to measure the per-event cost of the phase 5 callbacks.
5. If the user agrees to install an external tool on the affected machine,
   `py-spy dump --pid <pid>` during the freeze gives the stacks of all threads
   with GIL ownership. It is optional; phase 6 item 1 gives almost the same
   without installing anything.

### Phase 8 — Final report

File `docs/plans/threads-report.md` with:

1. Symptom classification and confirmed machine factors.
2. Findings in priority order. For each one: file and line, the sequence that
   leads to the freeze, evidence (watchdog stack, measurement, test that
   reproduces it), frequency, worst case, machine factor, and confidence level
   (proven, probable, hypothesis).
3. Proposed fix for each finding, with estimated size and risk, in the form the
   project accepts: extracted logic plus a test. Likely directions: take I/O off
   the main thread, limit and coalesce `CallAfter`, timeouts and a single lock
   order, a pool instead of a thread per event, logging through a queue, timers
   stopped when idle.
4. What was examined and ruled out, so nobody repeats it.
5. What remained unanswered and which log or measurement would answer it.

The fixes become separate issues (in English) only after the user approves the
report.

## 6. Initial hypotheses, for phase 1 to confirm or knock down

Ordered by what the code suggests, not by field evidence:

1. Synchronous database call on the main thread, slow on a slow disk or with
   antivirus (`database_bridge.py` itself points to this as the most common
   report).
2. Burst of `wx.CallAfter` from the WebSocket and from sync on large accounts.
3. GIL contention with many workers on a machine with few cores, plus Node and
   Chrome.
4. Speech and screen reader called synchronously, with a cost that varies by
   reader and version.
5. The log `FileHandler` lock held by a worker on a slow disk.
6. Audio device enumeration or opening (Bluetooth, virtual devices).
7. Deadlock from `run_on_main_thread` without a timeout while a lock is held.
8. Cross-process locks with several accounts open.
9. Timers running with no need (audio at 30 ms).
10. Growth of threads or handles over hours.

## 7. Completion criteria

- Phase 2 inventory generated by script, with counts consistent with
  section 4.
- Every main thread entry point classified for blocking.
- Lock graph with no unexplained cycles.
- At least one cause at the "proven" level (field stack or reproduction), or
  the phase 6 instrumentation delivered and the exact list of what to ask the
  user for at the next occurrence.
- Phase 8 report written and no process left running.
