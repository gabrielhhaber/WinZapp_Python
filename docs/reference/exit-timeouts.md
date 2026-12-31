# Every wait on the exit path

An audit of Ctrl+Q until the last process is gone, from the code of the commit
the audit started on. It lists plain facts: what waits, why, the most it can
wait, and what happens when the time is up. The mechanisms are explained in
[exit-silence.md](exit-silence.md) and [exit-with-recording.md](exit-with-recording.md);
this file is only the inventory, so that a new wait is added to it and a sum is
not guessed.

How to read an entry: "max" is the longest the call can block; "always" means it
is waited in full whatever happens; an entry without "always" ends as soon as the
condition is met. Every number is a constant in the code named beside it.

## Order of the teardown (`_perform_shutdown`, one thread, nothing in parallel)

1. Call keys, ringing sound, call audio (own threads, nothing waited).
2. Storage runtime, typing sound, presence timers (UI hop, max 5 s each).
3. Call dialogs (UI hop, max 5 s), tray icon (UI hop, max 5 s).
4. Message queue stop.
5. Update checkers, background WPPConnect build, transcription runs.
6. Settings file, drafts, first flush of pending saves.
7. Whisper.cpp server, noise reducer, hardware probe, model processes
   (`exit_helpers.py`), after the writes: a driver may hold a killed process.
8. `_stop_wpp_server` (close-session, flush wait, token wait, profile release,
   Node kill or Neonize bridge stop).
9. Second flush, drafts again, server-event writes, `db.close()`.
10. `_terminate_process`: hide, `ExitMainLoop`, `os._exit(0)`.

Steps add up: a wait in step 4 and one in step 8 are both spent before step 10.

## Waits, in the order they are spent

- The UI hop: `run_teardown_step_on_ui_thread`, 5 s each, three uses
  (presence timers, call dialogs, tray icon). Max 15 s in all, only when the UI
  loop no longer answers. On expiry the step is skipped.
- Message queue stop (`MessageQueue._STOP_DRAIN_SECONDS`): 4 s for a send in
  flight, so a message that is already leaving is not cut. Ends at once with
  nothing in flight. On expiry: logged, the exit goes on.
- Transcription runs (`auto_transcription._SHUTDOWN_JOIN_SECONDS`): 2 s for all
  cancelled runs together and the list of the ones still owed
  (`pending-transcriptions.md`), one shared deadline.
- First flush (`EARLY_FLUSH_QUEUE_WAIT_SECONDS` 1 s per queue, session-end round
  wait 3 s, bridge writes 3 s). Ends at once when nothing is owed. A save meeting
  another program's lock waits SQLite's own busy timeout (5 s).
- Whisper.cpp server (`stop_for_exit`): no wait for a request in flight;
  kill then process wait max 5 s (`_fileops.kill_process`), then its folder.
- Noise reducer (`noise_worker_host.stop_for_exit`): quit request 1 s plus
  process wait 1 s, then a kill. Max about 2 s.
- Hardware probe (`probe_worker._kill`): kill then wait 5 s per child.
- Model processes (`model_process.KILL_SECONDS`): kill then wait 5 s per
  process, one after another. Not counted in the 72 s of `ipc.py`.
- Yield to a session restart in progress (`_SELF_RESTART_YIELD_SECONDS`): max
  5 s, only while a restart runs, skipped under the Windows budget.
- Status probe before the close (`_raw_session_status`): max 10 s, answered in
  milliseconds on a live Node. A dead Node refuses at once.
- Close-session request (`_WPP_GRACEFUL_STOP_SECONDS`): max 10 s. WPPConnect
  answers after its own close; the Neonize bridge after the session stopped.
- Flush wait (`_SHUTDOWN_FLUSH_TIMEOUT`): max 15 s polling status every 0.3 s,
  each poll at most 5 s. Skipped when the close request raised (no answer); an HTTP
  error is logged and waited for all the same. Ends at the first answer that is
  CLOSED (and, on Neonize, notLogged or terminalFailure).
- Token file wait (`_TOKEN_PERSIST_GRACE_SECONDS`): max 5 s, only for a session
  that looked connected, and only for the Node engine.
- Orphaned-session sweep (custom server only, never Neonize, never under the
  Windows budget): up to 10 s per request, 8 s per close, tens of seconds in all.
- Port lookup for a reused Node (`netstat` 10 s, `tasklist` 5 s per candidate).
- Profile release (`wait_for_profile_release`): max 15 s, one PowerShell query
  per 0.5 s (each max 15 s, never below 1 s). With holders left after 15 s:
  another query (15 s), one `taskkill` per holder (10 s each), then up to 5 s of
  re-checks.
- Node kill (`taskkill /F /T`): max 10 s, never below 2 s.
- Neonize bridge, last client only: shutdown request max 15 s (answered after
  all sessions stopped), then up to `SHUTDOWN_GRACE` 10 s of polling the process
  every 0.25 s, then `taskkill` max 10 s. Other clients leave at once.
- Second flush: the same constants, but round wait 6 s and queue wait 5 s.
- Server-event writes close: max 5 s.
- `db.close()`: 5 s for calls in flight, 5 s for the closing call, 2 s joining
  the loop thread. Max 12 s, only with a stuck database.
- Exit by IPC: 0.3 s always, so the reply "released" can be sent.
- `_terminate_process`: hide and `ExitMainLoop` from a thread; 8 s hard deadline.

## Deadlines that bound the rest

- Windows session end: 4 s for the Node stop (`_WINDOWS_SHUTDOWN_BUDGET`), shared
  by the status probe, close request, flush wait, token wait, port lookup and
  kill through `_phase_timeout`. Each phase gets at least 0.5 s; the port lookup
  and the kill at least 2 s. The Neonize bridge stop is not clipped.
- Hard deadlines (`os._exit(0)`): 150 s for a quit (`real_exit`, IPC quit), 8 s
  once the exit begins (`_terminate_process`), peers budget plus 150 s for an
  exit that first asks other accounts.
- Waiting for another path's teardown: 80 s (`_TEARDOWN_OWNED_ELSEWHERE_WAIT_SECONDS`).
- IPC release poll: 75 s (`ipc._QUIT_RELEASE_POLL_SECONDS`); request 85 s.
- Other accounts: 90 s in all, each peer its share (30 s to 85 s), one at a time.

## What adds up

- A healthy WPPConnect exit spends milliseconds in the probes, a few seconds in
  close-session and the Chrome release, and under one second in the saves. The
  waits above are maxima that only run out when something is wrong; no wait on
  the path is a fixed sleep except the 0.3 s IPC pause and the poll intervals.
- The worst case that the standard teardown accepts is the 72 s counted in
  `ipc.py`. Its comment names what is left out: the helper processes (whisper.cpp
  server 5 s, noise reducer 2 s, hardware probe and model processes 5 s each),
  the cancelled transcriptions 2 s, the server-event writes 5 s and the UI hops
  15 s. With those used up the account answers `released: False` and still ends
  by itself.
- Two waits of the same length in a row are a real addition: the status probe
  (10 s) and the close request (10 s) both run against a Node that hangs and
  answers nothing, 20 s before the flush wait even starts. A refusing Node
  (crashed, port closed) fails both at once.
- A Neonize account that was unlinked from the phone or was banned (status
  notLogged or terminalFailure) held the exit for the whole 15 s of the flush wait
  before this audit: the bridge keeps those states after a close-session instead of
  CLOSED, and the wait looked for CLOSED only. Found by reading; the
  `[shutdown] phase` lines of `shutdown_audit.log` show whether an exit met it.
  Pairing such an account again waits through the same function
  (`ui/dialogs/connect.py`), so that no longer takes the 15 s either.

## Resources and how each ends

- Ended by an explicit step: sound (BASS, `silence_for_exit`), call audio,
  call hotkeys, virtual-buffer hotkeys, presence timers, tray icon, message
  queue, update checkers, WPPConnect background build, transcription runs,
  whisper.cpp server, noise reducer, probe, model processes, decrypted phone
  backups, drafts, pending saves, server-event writes, the database, Node (tree
  kill), the Neonize bridge (last client).
- Ended only by the operating system at `os._exit`: daemon threads, open sockets
  (Socket.IO, HTTP sessions), the mutex and instance lock, IPC pipe, the job
  object that holds the whisper.cpp server, plain temporary files that the next
  start's sweeps remove (`winzapp-audio-`, `winzapp-media-`, `winzapp-whisper-`).
- Never ended by `atexit`: it does not run after `os._exit`, so every helper
  process has its own explicit stop above (the `atexit.register` lines of the
  noise reducer, the model processes, the whisper.cpp server and the Neonize
  bridge exist for a normal interpreter end only).
- Late work after the exit started: about 200 places check `_shutting_down` or
  `exit_requested` before starting a call, a download, a sync step or a save, and a
  save retry is not re-armed once `_shutting_down` is set. Not audited one by one;
  a timer armed after the last flush is lost with the process (stated in
  `_flush_pending_debounced_saves`).

## Idempotence and a cancelled exit

- The exit that cannot be taken back starts at `silence_for_exit`; it returns
  False the second time. Before it (the question about unsent messages, the
  recording question) nothing is stopped, so No leaves sound, sync, the
  microphone and the recording as they were.
- `real_exit()` run twice used to arm a second 150 s deadline, start a second
  teardown thread, and let that thread end the process while the first was still
  removing an account. It now acts once (`first_time`); an overlapping exit by
  IPC still waits for the teardown in progress. Because a second request is not
  heard, the first one cannot be lost: with no thread to be had, the teardown runs
  on the thread that asked (`start_exit_thread`).

## Multi-account

- The Neonize bridge is stopped only by the last client out (`_live_clients`
  leases); an account that is not last leaves at once.
- WPPConnect Node is per account, on its own port. The kill by port finds the
  listener by `netstat` and `tasklist` name `node.exe` only. Left as it is: a
  stricter proof (the image path of WinZapp's own node.exe, as the updater uses)
  needs a run on a development machine that starts Node from the PATH.
- Chrome is killed by session name in its `--user-data-dir`, never by image name.

## What was proven and what was not

- Proven by tests (`tests/test_exit_audit_fixes.py`): the two Neonize states count
  as closed only for the Neonize engine and the flush wait ends at the first
  answer; the token wait is not made on Neonize; a second `real_exit` starts
  nothing; the account is removed once; the whisper.cpp server is stopped
  without waiting for a request, nothing starts after it, and the teardown calls
  it after the transcription runs and the first writes and before the Node stop; an
  exit with no thread to be had still ends.
- Read in the code only: every maximum above, the order of the teardown, what
  the OS ends at `os._exit`.
- Needs a real run: how long each phase takes on a given machine
  (`[shutdown] phase ... +N ms` lines in `shutdown_audit.log`), whether a Chrome with a large profile spends the
  profile-release maximum, and the real cost of the PowerShell query.
