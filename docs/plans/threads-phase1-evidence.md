# Phase 1 — Field evidence

Source: the logs of the maintainer's local account (run from source,
`client/data/accounts/<account-id>/logs/`), collected on 2026-12-18. **No log
from an affected machine has been analyzed yet.** This machine is the healthy
reference.

## 1. `log.log` for the session from 2026-12-17 21:04 to 2026-12-18 09:26 (12 h 22 min)

| Measure | Value |
|---|---|
| `[ui-watchdog] UI thread unresponsive` (stall ≥ 2 s) | 0 |
| Main loop pings per 10-minute window | ~600 |
| Median / p95 of pings | 0.2–0.3 ms / 0.2–0.8 ms |
| Longest ping in the session | 165 ms |
| `main loop answered a ping late` (≥ 250 ms) | 0 |
| `handler ran long` (≥ 80 ms) | 0 |
| Python threads (`py_threads`) | 20–21, stable |
| OS thread handles | 74–80, stable |
| Windows / GDI / USER | 240 / 135 / 346, stable |

Conclusion: on this machine the main thread does not freeze. Any finding from
the static analysis becomes a proven cause only with the log from an affected
machine.

### 1.1 Windows handle growth tied to usage

`[process-census] handle types`, every 10 min:

| Time | Semaphore | Event | os_handles |
|---|---|---|---|
| 21:14 (start) | 49 | 158 | 735 |
| ~23:00 | 169 | 239 | 1027 |
| 01:00 → 08:00 (idle) | 225 | ~260 | ~1106 |
| 08:44 | 358 | 327 | — |
| 09:24 | 571 | 434 | 1528 |

Handles grow only while the program is in use (they are stable overnight).
They do not follow the number of threads, which stays stable. This is not a
cause of freezes within 12 h (the Windows limit is much higher). But over a
session of days, on a machine with little memory, it contributes. It is kept
as a class F finding (degradation over hours). See phase 5, item 3.

`py_objects` also rises in the last hour: +12,282 objects (tuple, dict, list,
function). This follows active use.

### 1.2 Constant background load, even when idle

Per hour, with the program not in use (04:00):

| Tag | Lines/h |
|---|---|
| `[api]` | ~2,200 |
| `[sync_chat_messages]` | ~2,040 |
| `[message-refresh]` | ~1,020 |
| `[sync_remote_chats]` | 240 |
| `[check_wa_connection_http]` | 120 |
| `[start_sync]` | 60 |

Every minute `periodic_contacts_sync` makes a full pass again. It fetches 12
chats classified as `missing-local-history` that always come back with 0
messages (`fetched=0 … persisted=True`). It also checks 5 `stale-recheck`
chats that never have anything new. Every 10 s, `POST /call/group/ongoing`.
Every 30 s, a connection and presence check. On this machine each pass takes
~150 ms in workers. On a larger account, on a slow disk, this is continuous
work competing for the GIL and for the single database queue (phase 5).

The 12 chats that are never satisfied are a defect of their own, close to
what `docs/traps/sync-completion.md` describes (`_delta_unsatisfied_chats`).

## 2. `fatal.log` (faulthandler, all runs since 2026-11-15)

On Windows, `faulthandler` records every SEH exception with the error bit
**at the moment it is raised** (first chance), even if it is handled later.
For this reason each entry was cross-checked against `shutdown_audit.log`.

| Run | Exception | Thread | Where | Ended normally? |
|---|---|---|---|---|
| 2026-11-15 pid 38804 | `0x8001010d` | main | `settings.py` `_check_quick_tip` (via `CallLater`) | **No** |
| 2026-12-02 pid 2848 | access violation | `aiosqlite` | `aiosqlite/core.py:63` | **No** (crash) |
| 2026-12-07 pid 15496 | `0x8001010d` | main | `group_invitation_links.py` `wx.MessageBox` inside `Ctrl+,` → OK | Yes |
| 2026-12-07 pid 25384 | `0x8001010d` | main | `transcription_flow.py` `_offer_settings` → `ShowModal`, opened from inside the context menu | Yes |

`0x8001010d` is `RPC_E_CANTCALLOUT_ININPUTSYNCCALL`: an outgoing COM call
made while the thread is serving an incoming synchronous call (the screen
reader querying the window). All three occurrences have the same shape: **a
native modal dialog opened synchronously inside a keyboard, menu or timer
handler**. Twice it was handled. Once the run ended with no recorded
shutdown. The code already knows about the problem in two places
(`main_window/neonize_bridge.py:171`, `main_window/port_notice.py:18`) and
works around it by opening the dialog with `wx.CallAfter`. It depends on the
screen reader and its version, so it depends on the machine. See phase 3,
section 3.3.

The 2026-12-02 crash happened in the `aiosqlite` thread (native SQLite code)
with three sync workers in the database queue (`set_metadata_json` ×2,
`insert_messages_batch`) and the main thread idle in `MainLoop`. There is no
evidence of a cause. An access violation in native code can come from another
native library corrupting memory. It is recorded here.

## 3. Provisional classification

| Class | Evidence on this machine |
|---|---|
| A. Long block that returns | none |
| B. Deadlock | none |
| C. Full queue | none |
| D. Repeated short delay | none (p95 < 1 ms) |
| E. At startup or shutdown | one run that ended with no recorded shutdown after `0x8001010d` |
| F. Degradation over hours | Semaphore/Event handles growing with use |
| G. Modal dialog | tied to `0x8001010d` |

## 4. What is still to be requested from the user

From each affected machine, right after a freeze and **before reopening**
WinZapp (`log.log` is truncated on every launch):

- `log.log`, `shutdown_audit.log` and `fatal.log` from the account's `logs`
  folder;
- screen reader and version; CPU (cores), RAM, disk type, antivirus;
  engine (WPPConnect or Neonize); number of chats; whether other accounts were
  open;
- what they were doing when it froze and how long it lasted.
