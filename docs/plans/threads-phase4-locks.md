# Phase 4 — Deadlocks and lock order

Tool: `thread_inventory.py locks`. For each `with <lock>:` it records the
locks already held and what is called inside, following up to 2 calls.
The result was then cross-checked against the locks the UI thread takes (up to
3 calls from a wx entry point): **55 locks** are taken by the UI.

## 4.1 Lock-order cycles

41 edges of the form "holding A, takes B". Two cycles, both outside the UI:

| A → B | B → A |
|---|---|
| `wa_version_refresh.py:exclusive_lock` → `wa_version_lifecycle.tree_lock` (`check_and_stage`, line 550) | `tree_lock` → `exclusive_lock` (`apply_staged`, line 694) |

This is the WhatsApp Web catalog update. It needs a human read: if the two
functions can run at the same time in different threads of the same process, it
is a real deadlock. If `exclusive_lock` is a cross-process file lock with a
timeout, it becomes a long wait instead of a deadlock. It does not affect the
UI thread directly.

## 4.2 Non-reentrant lock taken again on the same path

| Lock | Path |
|---|---|
| `transcription/cuda_runtime.py:_hold_runtime_lock` | `repair_cuda_runtime` (421) → `remove_cuda_runtime` (495) |
| `transcription/model_store.py:_hold_models_lock` | `repair_model` (428) → `remove_model_files` (504) |
| `model_store.hold_directory_lock` | `repair_build` (374) → `remove_build` (430) |
| `wa_version_lifecycle.tree_lock` | `swap_in_staged_api` (173) → `restore_previous_api` (229) |

These are context managers (`_hold_*`), not plain `threading.Lock` objects.
They may be reentrant by design (a per-thread counter) or they may be file
locks. Check each one. The first three only run in the transcription "repair"
flow. The fourth runs when the API is swapped after an update.

## 4.3 Blocking operation while holding a lock that the UI also takes

Of the 35 "lock held during a wait" combinations, these involve a lock that the
UI also takes:

| Lock | Who holds it, during what | How the UI reaches it | Assessment |
|---|---|---|---|
| `MainWindow._data_save_lock` | `save_data` → `db.save_full_state` (up to 120 s), called by the deferred `_do_save` (`threading.Timer`) and by the fallbacks | `on_new_message`/`on_historical_message` → `_extract_lid_mapping`/`register_jid_mapping` → fallback `save_data` | **Real.** See phase 3, 3.1 |
| `MainWindow._unlink_decision_lock` | `_act_on_unlink_decision` → `_still_linked_on_server` → `api_get` | F5 → `check_wa_connection_http` (`connection.py:2063`) | Real, but only on F5 and when the server rejects the session |
| `coord_locks.sessions_lock` (cross-process) | `_cleanup_abandoned_sessions_worker` → logout `api_post` | failed pairing → `_set_wa_token` (`session_tokens.py:166`) | Real and rare |
| `coord_locks.app_settings_lock` (cross-process) | `CredentialStore._atomic` with `time.sleep(_COLLISION_WAIT)` | `EVT_ACTIVATE` → `_pull_shared_shortcuts` → `AppSettings.get_snapshot` | **Already handled**: `get_snapshot` uses `timeout=0` and retries later |
| `VideoPlayer._pipe_lock` | ffmpeg `proc.wait(timeout)` | audio/video slider | Short, and per action |
| `Store._lock` | `db.delete_chat_messages_except`, `db.upsert_chat` | unread summary (AI route) | Rare |
| `IncrementalDenoiseController._lock` | — | `on_new_message` | False positive (it was a `dict.get`; fixed in the tool) |
| `groups.py` per-group lock | `get_group_info` (HTTP) | — | The UI only takes `_GROUP_INFO_GUARD`, which is held for an instant |

## 4.4 Patterns checked by hand

- **Worker holding a lock and calling `run_on_main_thread`**: the 7 calls are
  API startup/failure dialogs in `wpp_server.py` and
  `window_chrome.py:743`. None is made while holding a lock. The waits for API
  startup (`wait_for_api_start`) are in worker threads
  (`main.py:1223` in `_post_ui_init`, `account_link.py:54`,
  `session_tokens.py:573`, `sync.py:2262`). No deadlock found.
- **`_lid_mapping_lock`** (RLock) is contended by the Socket.IO thread, by the
  UI (`on_new_message`) and by the cache rebuild (sync). While it is held, only
  in-memory work is done. The large scan in
  `_build_lid_to_phone_cache` is outside it (`identity.py:156-220`). No blocking.
- **`logging` lock**: a single `FileHandler` (`main.py:1979`), which calls
  `flush` on every line. Every thread that logs contends for its lock,
  including the UI. On a slow disk, or with an antivirus scanning `log.log`, a
  burst of worker logging (sync writes ~2,000 lines per hour while idle, and
  much more on the first sync) delays every `logging.info` on the UI. This is a
  hypothesis, not measured (phase 6, item 5).
- **`DatabaseBridge.close()` against calls in flight**: already handled with
  `_state_lock` and `_inflight` (`database_bridge.py:105-122`).
- **Modal inside a `CallAfter` callback**: the nested modal loop runs other
  pending `CallAfter` calls. This is the same situation as the `0x8001010d`
  errors (phase 3, 3.3).
- **COM**: speech objects (JAWS, SAPI5) are created on the main thread and used
  from workers without marshalling (phase 3, 3.2). The toasts already have their
  own thread for the same reason (`notification_manager.py`).

No definite deadlock involving the UI thread was found. The freezes the code
allows are long waits that return (class A), not deadlocks (class B).
