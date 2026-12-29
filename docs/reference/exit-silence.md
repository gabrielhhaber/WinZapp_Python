# Silence at a confirmed exit

A voice message kept playing for 5 to 10 seconds after Ctrl+Q: the window was
hidden at once, but nothing stopped the audio until the process ended, and the
teardown (closing the WhatsApp session, flushing writes, stopping helpers)
takes that long.

`main_window/exit_silence.py` is the one place that stops it. Every way out calls
`silence_for_exit(window)`:

- the Exit menu item and the tray Exit (`quit_all_accounts`), right after the
  unsent-messages question is answered Yes;
- closing the only running account and the hand-over to another one;
- `real_exit()` (the close button with no tray, account merge, pairing and
  update paths, the call and import dialogs), as its first statement;
- `_perform_shutdown()` (an IPC quit from another account) and
  `_run_windows_session_teardown()` (WM_ENDSESSION only, see below).

What it does, in this order and waiting for nothing:

1. Marks the window `_exit_requested` (idempotent: the second path returns).
2. `SoundSystem.silence_for_exit()`: `BASS_Stop()` on every initialised
   device, from any thread, and sets `silenced`.
   After it a play fails, `Sound.play()` returns False and
   `handle_playback_failure()` refuses to reopen the device, so nothing starts
   again.
3. On the UI thread (always queued with `wx.CallAfter`):
   the conversation panel's `_stop_audio()` (timers, the auto-chain to the next
   voice message, the decrypted copy) and `_hide_all_media_controls()` (video).
   With a call in progress its devices are closed on a thread of their own
   (see "Call audio").
4. One line in `shutdown_audit.log` with the time of step 2 (no ids, no content).

`_play_audio()` returns at once once `_exit_requested` is set, so a download that
finishes after the confirmation cannot start a voice message.

Decisions:

- While the unsent-messages question is open the sound keeps playing, as before:
  answering No leaves the app exactly as it was, with nothing to resume.
- Screen reader speech is not BASS and is not touched.
- Minimising and hiding in the tray are not exits and do not call it.

Measured on a real stream of BASS's silent "no sound" device (device 0; test
`test_bass_really_stops_every_stream_in_well_under_a_millisecond_budget`):
`BASS_Stop()` took 0.02 ms and the stream went from playing to stopped, and
could not be started again. That is the time of the stop call, not of the sound
leaving a speaker: the output buffer of the real device adds its own latency,
which could not be measured here. The teardown phases after it were not timed.

## Exits that can still be called off

Sound is silenced only when the exit can no longer be taken back. The
"install when I exit" prompt comes first (cancelling it keeps the app and its
sound), and a Windows shutdown silences at `WM_ENDSESSION`, not at
`WM_QUERYENDSESSION`, because another program can still refuse the query. Once
silenced, `SoundSystem._reinit_output_device` and `handle_playback_failure`
refuse to bring the output back; nothing un-silences, as nothing that silenced
is reversible.

## What `BASS_Stop` does and does not do

BASS documents `BASS_Stop` as stopping the output of the current device:
every channel on it is paused, not freed, and a later `BASS_ChannelPlay`
fails with `BASS_ERROR_START` until `BASS_Start`. It is per device: the one that is current for the calling thread. WinZapp
initialises the output device and, when the effects sound goes elsewhere, a
second one, so `SoundSystem.silence_for_exit` stops every initialised device
in turn and puts the thread's own device back. Voice messages, status audio,
video soundtracks and notification sounds are all BASS. Not covered:
the call audio (sounddevice, stopped by `_stop_voice_call_audio`, see "Call
audio"), and the screen reader's own speech. The paused streams
and the decrypted temporary copy are released by the panel's `_stop_audio`,
queued on the UI thread right after the engine is stopped. On a Windows session
end and on Ctrl+C the process usually ends before that queue is pumped, so the
decrypted temporary copy of a playing message stays until the 24 hour sweep (as
it did before this change). The status panel's player, the media viewer and the
recording previews are not stopped by this step either; BASS silences them, but
their files stay (pre-existing, a separate change).

## What was and was not measured

Measured: the engine stop (0.02 ms on the silent no-sound device) and, since
the later `exit_phase()` lines, nothing else yet: each run now writes
`[shutdown] phase ... +N ms` lines to `shutdown_audit.log` (wpp server
stopping and stopped, database closed, process exit begins), counted from the
confirmation. The total time of a teardown is not shortened by this change,
only what is audible during it; a run with the real app is needed to read
those lines.

The panel's own bookkeeping (`_stop_audio`, and the video player, whose ffmpeg
can take up to 2 s to be reaped) is queued with `wx.CallAfter`, so hiding the
window and the settings write come first. Not verified at runtime: a real
second device, and a real unplugged device.

Also gated after the confirmation: a prepared voice file or a video that
finishes preparing later is dropped (and its decrypted copy deleted) instead of
started. Switching the output device from Settings after the confirmation is
not gated; BASS_Free ends the old streams and every play path is refused.

## Rule

Closing the application must not leave an active playback: the moment the
exit is confirmed, every output device is stopped and nothing new starts.

## Call audio

Ringing and call tones are BASS sounds and stop with the rest. The other
person's voice and the user's microphone go through PortAudio, not BASS, and are
closed by `_stop_voice_call_audio()`, with the camera, the captions and the
translation. `silence_for_exit()` calls it on a thread of its own when there is a
call: with other accounts open this account's own teardown starts only after they
have closed, up to 90 s later, and the microphone would stay open that long. The
teardown makes the same call; `_take_call_audio_session()` hands the session to
whichever comes first, so it is closed once.

In `_perform_shutdown()` it is the first thing after
the call keys are released (each its own step, so a failure there does not keep
the voice playing), before the storage runtime, the presence timers and
the dialogs: the later steps hop to the UI thread and can wait up to
`TEARDOWN_UI_STEP_SECONDS` (5 s) each, which would have kept the voice playing.

## A confirmed exit is final

After `silence_for_exit()` nothing may start: `calls_closed(window)` (an exit was
confirmed; `_shutting_down` alone does not count, a Windows shutdown another
program vetoed sets it) refuses a ringing event, answering (button, key or
the dialog's own button), a new dialog, the ringing monitor, a call audio
session, a new outgoing call and a new voice recording; `restore_window()`
returns at once; a second Exit from the tray does nothing. The open incoming
call dialogs are closed on the UI thread with the playback bookkeeping.

## Every teardown step stands alone

`_perform_shutdown()` runs each step through `exit_step(name, fn)`, which logs
the type of a failure and goes on, so one failing step never skips the settings
write, the drafts, the writer drain or `db.close()`. `real_exit()` arms its hard
deadline before anything else; `_ipc_quit()` arms one too, always reaches
`_terminate_process()` and reports "released" only if the teardown is over (when
another path runs it and is not done within 80 s, nothing is reported).
Wx timers and the idle filter (`_stop_away`) are stopped in the UI step, not on
the shutdown thread. Decrypted voice messages and media are created with the
`winzapp-audio-` and `winzapp-media-` prefixes, which `temp_sweep` removes at the
next start (it also knows `winzapp-inc-` and `winzapp-mixed-`).

A voice recording in progress is asked about before the exit is confirmed
(`confirm_exit_with_unsent`), so nothing here touches it.

Known and left alone: a Ctrl+C in a development run
ends the process without the graceful teardown, and WM_QUERYENDSESSION during a
quit can spend its 4 s waiting while the teardown waits for the UI thread.

## Quitting every account

`quit_all_accounts()` asks the other running accounts to quit one after another
(`core/quit_peers.py`), within one shared budget of 90 s on the monotonic clock,
each request given its share of what is left (never more than the 85 s of
`request_quit`).
They are sequential on purpose: each account decides from the others' leases
whether it is the last client of the shared Neonize bridge, and the virtual
buffer keys are handed from one closing account to the next, so two closing at
once can leave the bridge running or kill it while the other closes. An account
that does not confirm is not asked again and not killed; it is logged as
unconfirmed and keeps running, and this account still exits. An account that is
still starting holds its lease before its pipe exists, so `ipc.request_quit`
retries the connection for its whole share instead of leaving that account
running in the background. Its read of the answer polls `PeekNamedPipe` up to the deadline (a blocking `ReadFile` used
to ignore it for good). Measured on real pipes: a peer that answers once and goes
silent, timeout 1 s: before, still blocked after 15 s; after, 1.0 s.
Simulated clocks, 10 accounts: all silent 850 s before, 90 s after; mixed 277 s
before, 90 s after; 10 healthy accounts 30 s, unchanged.

### What the numbers mean

- 85 s is `request_quit`'s own wait for one account: its teardown (status probe
  10 s, token wait, profile release, snapshot, the Node or bridge stop) is
  bounded by about 72 s (74 s when a save waits out SQLite's own busy timeout)
  plus the UI hops (the sum is in `ipc.py`, and
  `tests/test_exit_wiring.py` adds it up from the constants). The flush before the
  Node stop waits at most 1 s for each queue and 3 s for a running save; the one
  after it waits its full time. A lone peer still gets exactly that,
  never 90 s.
- 90 s is the shared budget for all peers together (`PEERS_BUDGET_SECONDS`).
- Each peer is given its fair share: what is left divided by the accounts still to
  ask, never below 30 s and never above 85 s; what a quick one does not use goes
  to the later ones. One silent account therefore cannot use up what the healthy
  ones after it need (measured with simulated clocks: silent, quick, quick
  gives 30 s to the silent one and both quick ones confirm).
- When the budget is used up, the accounts not yet asked are still handed their
  request for 1 s each: they start their own teardown when it arrives. One with no
  pipe yet at that point is not reached and keeps running. A silent
  account is never killed. Total: 90 s plus at most 1 s per leftover account.
- 4 s is the Windows session-end budget; 150 s is the forced end of a quit that
  did not finish, (`_ipc_quit` now arms it too; before, an IPC quit had no forced end).
- `taskkill`, `netstat` and `tasklist` in the stop path now have their own limits
  (10 s, 10 s, 5 s); the PowerShell chrome query had 15 s. They do not follow the
  4 s budget because they are lookups or kills that must complete or be skipped
  as a whole, not stretched; the Windows path skips the orphan sweep instead.

## Windows session end

The 4 s budget (`_WINDOWS_SHUTDOWN_BUDGET`) is now shared by what is inside
`_stop_wpp_server(budget=)`: the status probe and the token-file wait take what is
left (`_phase_timeout`), and the orphaned-session sweep of a custom server (optional
cleanup, tens of seconds) is skipped. Only the settings file is written before
the Node stop here; the other saves follow it (why: below). Still not clipped: the neonize bridge stop
(a shutdown request, its grace and a kill, in `core/neonize_bridge_process.py`),
the profile-release wait's PowerShell polls and `taskkill`/`netstat`; shortening the
bridge grace would end in a kill that can damage its encryption state, so it was
left. If Windows cancels the shutdown nothing changed for a running WinZapp: calls
are refused only once an exit is confirmed (`exit_requested`), not by
`_shutting_down`.

## What stays on the UI thread, what does not

BASS is thread-safe (its author states that in general it is; `BASS_Stop` acts on
the device selected for the calling thread, which `silence_for_exit` sets for each
device in turn), so the sound is cut from whichever thread asks, UI or not; it
is on the UI thread only because the exit is confirmed there, and it takes
0.02 ms. Off the UI thread now: waiting for ffmpeg to be gone and deleting the
decrypted copy it held (`video_player.hand_to_reaper`, one shared worker,
`stop()` 1.3 ms to 0.2 ms median on a real child process), closing the ringing
call's audio monitor (one thread at exit), discarding a staged update package.
Left on the UI thread because they touch wx: dialogs, timers, the tray icon, the
media controls.

## Why a 150 s deadline

`_QUIT_HARD_DEADLINE_SECONDS` (added with the "keep running on close" setting, #1070)
exists because a quit that never finishes leaves a windowless process holding the
instance lock: every later launch hands its request to it and returns, so WinZapp
"never opens again" until the machine restarts. It is well above the sum of the
graceful-stop bounds so a slow but healthy shutdown is not cut. When it fires,
`os._exit(0)` runs: atexit and the rest of `_stop_wpp_server()` are skipped and the
Node can outlive the process (the next launch adopts it). An ordinary exit does
not wait for it: the teardown ends and `_terminate_process()` (its own 8 s limit)
follows within seconds. The deadline was not shortened. A launch while the old
process is still ending hands its "activate" to it; the dying process no longer
shows its window (`restore_window` returns once an exit is confirmed, on the Mac
too), so that launch says WinZapp is still closing and waits
([start-after-closing-instance.md](start-after-closing-instance.md)).

The Windows session-end path flushes the pending saves only after the Node
stop, as it always did: the flush has its own waits (a locked database costs
seconds) that the 4 s budget does not count, and the Node stop must get its
share. Only the settings file, a local write, goes before it. The normal exit
(off the UI thread) flushes early as well as late. `ipc` no longer calls
`FlushFileBuffers` on the client: it blocks until the peer reads, so a frozen
peer ignored the deadline (measured: still blocked after 6 s with a server that
never reads; now within the deadline). `quit_all_accounts` and closing one
account with another running also arm a safety exit of the peer budget plus the
150 s deadline (`arm_exit_before_real_exit`): the window is hidden and silent
before `real_exit()` arms its own. The updater, on the Mac too, asks peers through
the same shared budget. On the Mac, closing one account while an update waits for
the app to end ends them all: that calls `quit_all_accounts(confirmed=True)`, which
asks nothing and is not stopped by the exit being confirmed already. Known and left: a seek still waits up to 2 s for the previous ffmpeg under a lock.

Windows session end and the budget: the process-list query inside the profile
release wait, the port lookup (netstat, tasklist, never below 2 s so a loaded
machine does not read as "no Node") and the Node `taskkill` (never below 2 s,
Node must still end) are clipped to what is left of the 4 s. Under a budget the
profile wait does not kill Chrome holders by session name; it relies on the tree
kill of Node, which misses a Chrome whose parent is already gone (rare, accepted).
The wait can overshoot its deadline by about 1.5 s (a 1 s query floor plus one
0.5 s sleep). Without a budget (Ctrl+Q) the same calls now carry fixed limits
(netstat 10 s, tasklist 5 s, taskkill 10 s) where they had none; a taskkill cut
off half way can leave part of the tree alive.

The Neonize bridge and other helper processes at a Windows session end:
- The last client out asks the bridge to exit and waits up to 10 s
  (`SHUTDOWN_GRACE`), and only then ends its process tree (`taskkill`, limit 10 s).
  This is not clipped to the 4 s: a shorter wait would turn a graceful close into a
  kill in the middle of a write, which can leave the encryption state behind what
  the other side saw. Every client that is not the last returns at once.
- So the real worst case of the session-end path on the Neonize engine is not 4 s
  but about 4 s of WinZapp's own steps plus up to 20 s for the last client's
  bridge. It is not guaranteed: if Windows ends the process sooner, the bridge is
  an ordinary process that Windows ends at the same session end, its database
  uses a journal, and nothing here adds a forced exit.
- ffmpeg, the voice recorder and other helper processes are not on this path;
  they are ended by the exit steps (reaper, `stop()`), each bounded on its own.

The forced exits, judged (the 150 s deadline and the one `_ipc_quit` arms):
- `os._exit(0)` skips atexit and the rest of the teardown. SQLite writes are
  atomic (journal or WAL): a write cut off by it is rolled back, never left
  half done, so no transaction stays open. What is lost is only what had not
  been written yet. The mandatory writes (settings file, chat rows, drafts) are
  done before the slow steps; the deadline is far beyond them.
- The timers are daemon threads: a normal end of the process ends them, nothing
  stays armed. More than one can be armed (`real_exit`, then the IPC path, or the
  last-saves guard): each fires at its own time and the earliest wins; they do not
  add up.
- A forced exit still reports exit code 0 (the launcher relies on it), but it
  leaves the line "forcing the process to exit" in log.log and in
  shutdown_audit.log, the one that survives the next launch.
- The IPC quit had no forced end before; without one a stuck teardown left a
  windowless process holding the account for good. That is the reason it has one,
  with the same 150 s. Not shortened, nothing added.
