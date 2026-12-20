# Phase 5 — Event queue, timers and CPU contention

## 5.1 `CallAfter` bursts

Each received message becomes a `wx.CallAfter(on_new_message)`
(`websocket_client.py:1624`, `2641`) or `CallAfter(on_historical_message)`
(`1594`). `main_window/backlog_flood.py` already recognizes the flood (1,500
events in 4 min, reported on 2026-11-13) and holds back the rebuild of the chat
list, but each event still runs in full on the UI thread. Within 2
calls, `on_new_message` reaches 9 synchronous database operations
(phase 3, 3.1) and creates up to 12 threads or timers:

| Creation | Where |
|---|---|
| `threading.Timer(0.15, _do_save)`, recreated on every call | `chats_store.py:1960` via `_schedule_save` |
| thread `resolve_phones_in_bg` | `identity.py:453` |
| thread `_bg_merge_chat` | `identity.py:144` |
| group name and group subject threads | `groups.py:168`, `401` |
| thread `_fetch_group_participants` | `groups.py:247` |
| thread `_do_api` (mark as read) | `read_state.py:382` |
| others (Meta AI, call log, status) | `meta_ai_replies.py:52`, `calls.py:2382`, `chats_store.py:94`, `102` |

Measured: creating and ending 500 threads or 500 `Timer` objects does **not**
leak handles in this Python version (3.13.15). The cost is CPU time and GIL
contention during a flood, not a leak.

During a flood, the real per-event cost on the UI is unknown: it needs
measurement (phase 6, item 3).

## 5.2 wx timers

| Timer | Interval | Note |
|---|---|---|
| Status bar | 1 s | only repaints if visible |
| Presence | 20 s | stopped at shutdown |
| Storage | 30 s | exits early if nothing is scheduled |
| Away | `AWAY_CHECK_MS` | — |
| **Audio playback** | **30 ms** | while playing, `audio_slider.SetValue` + `Refresh` 33 times per second (`audio_playback.py:603`) |
| Voice recording, media viewer | 300 ms / 250 ms | — |

The 30 ms timer is the only expensive one. Each `SetValue` on a slider raises a
value-change event for the screen reader. With the slider focused, the screen
reader gets 33 notifications per second. This is a hypothesis and depends on
the screen reader and its version: in some, this makes the screen reader
itself slow, and WinZapp's synchronous speech (phase 3, 3.2) waits for it. When
`_audio_stream is None`, the handler returns without stopping the timer
(`audio_playback.py:608`). The timer only stops on the explicit stop paths.

## 5.3 Continuous background load

Even when idle (phase 1, 1.2), every minute `periodic_contacts_sync` does a
full pass again and fetches 12 `missing-local-history` chats again, which
always come back empty, plus 5 `stale-recheck` chats. Every 10 s there is a
`POST /call/group/ongoing`. Every 30 s there is a connection and presence check.
On this machine that is ~150 ms per minute in workers. On a large account, with
Node on a weak CPU, this is continuous work competing for the GIL, the database
queue and the CPU with Node and Chrome.

The 12 chats that are never satisfied are a defect of their own (the sync gate,
`docs/traps/sync-completion.md`).

## 5.4 Windows handles growing with notifications

Window-by-window correlation over 10 min in `log.log` (phase 1, 1.1): the
increase in `Semaphore` handles equals the number of `[notif-timing]` lines,
which are two per notification. Each toast shown leaves ~2 `Semaphore` and ~1
`Event` handles open:

| Window | +Semaphore | `notif-timing` lines |
|---|---|---|
| 08:44 | 46 | 46 |
| 08:54 | 71 | 70 |
| 09:04 | 83 | 84 |
| 09:14 | 64 | 64 |
| 09:24 | 66 | 67 |

In the periods without notifications, there is no growth. The toasts run on the
`NotificationManager`'s own thread (`notification_manager.py:881`), so this does
not freeze the UI. It is degradation over days (class F). Probable cause: the
`on_activated` handlers registered on each `Toast`
(`notification_manager.py:1337-1356`) keep the WinRT objects of each
notification alive.

## 5.5 GIL and child processes

- CPU work in workers: Fernet decryption of whole pages on the database
  thread, building the full state in `save_data`, JID normalization in a loop
  during the cache rebuild. All of it holds the GIL and delays the UI on
  2-core machines, without the UI being "blocked".
- `core/background_priority.py` puts transcription (whisper.cpp) at
  `BELOW_NORMAL`. The WPPConnect Node process and the windowless Chrome do
  **not** appear with reduced priority in the `subprocess` inventory
  (`wpp_server.py:1316`). On a weak machine, Chrome rendering
  WhatsApp Web competes for CPU on equal terms with the UI thread.
- Garbage collector: 146–158 thousand live Python objects. A generation 2
  collection pauses all threads. Not measured (phase 6, item 8).
