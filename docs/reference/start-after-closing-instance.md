# Starting WinZapp while the previous instance is closing

The account's single-instance mutex is held until the previous process really
ends. A second launch used to reach it, be acknowledged by a window that was about
to disappear ("activate" answered, nothing shown) and exit, so the person had to
start WinZapp twice.

Now (`core/startup_handoff.py`, `ipc.py`, `autostart.reacquire_single_instance_mutex`):

- A process that has confirmed its exit (`_exit_requested` (the same flag the shutdown change reads), set by `real_exit`,
  `quit_all_accounts` after the confirmation, and `_ipc_quit`) answers an activation
  or link request with "closing" instead of an acknowledgement, and shows nothing.
- A launch that finds the mutex held first asks with a probe (`ipc.probe_instance`,
  which brings nothing forward, so a minimised or background launch does not wake a
  window). Running normally: the old handling, activate or open the link. No answer:
  the old "not answering" notice. Closing: it waits.
- Waiting polls the mutex (a few times a second, holding no handle between polls)
  and the instance (once a second), for at most 45 s. The mutex is released when
  the process ends, whether it ends normally or unexpectedly, and the first
  waiting launch takes it and starts normally. Launches that arrive meanwhile find
  it held and a running instance and are handled as any second launch.
- After the 45 s it falls back to the "not answering" notice and exits; the
  closing process forces its own end after 150 s at the latest.
- Nothing else changes: a second launch of a running instance, the updater (it
  waits for the peers to end on its own), and the portable edition (same mutex
  keyed on the data folder) behave as before. A launch that finds an older
  WinZapp (which does not know the probe) activates it, as before.
- Measured with real processes (previous instance holding the mutex and a closing
  listener for 3 s, three launches at once): exactly one took over, after 2.3 s
  from its start, the other two found it running; no busy loop.

Not covered: waiting is silent (no new spoken message, which would need a
string in every locale); the person simply sees WinZapp open when the old one is done.

## The spoken notice

A launch that has waited a second for the closing instance says "WinZapp is
still closing. It will start automatically when ready." through the screen reader
(or SAPI), once, from a background thread. It is not a dialog: nothing to answer,
nothing takes focus, the start goes on by itself. It is skipped for a quick
hand-over, for a background launch (autostart, an update restart), and when
another waiting launch already said it (the account's "closing notice" mutex).
There is no visible text: no window exists yet, and a message box would stop the
start. Whether NVDA reads it was not checked here: that is in the manual test.

## Why 45 seconds

An ordinary exit finishes in seconds. A stuck account is ended by the process
itself at 150 s; a launch is not asked to wait that long for a window that did
not open, so after 45 s the old "not answering" box appears. The wait ends the
moment the old process ends (its mutex is released): the check is a short poll
every 0.25 s on the mutex, which is the only reliable signal, not a long probe.

## Versions

- Old instance running, new launch: the new one sends "probe"; an older listener
  does not know the word and does not answer, so the launch falls back to the
  old activation, which that listener understands (measured with the real
  listener of the previous release: probe, no answer in 0.01 s; activation
  acknowledged).
- Old instance closing, new launch: an older instance never says "closing"; the
  new launch behaves as before this change (activation acknowledged, nothing
  opens). Only an instance with this change waits.
- New running, old launch: the old launch activates it as it always did.
- Both new: as described above. Portable and installed copies have different
  data paths, so different mutexes: they do not wait for each other.

## Speech from the worker thread

A thread has no COM apartment of its own. Measured with SAPI5 (silent volume): without
`CoInitialize` creating the voice fails (`OutputError`) and the notice would be
lost without a trace when no screen reader runs; with it the voice works. The
notice therefore initialises COM in its thread, keeps a system voice's object until
the sentence is done (SAPI speaks asynchronously and stops when released; waits at
most 15 s), and uninitialises COM only after those objects are gone. With no output
available at all it does nothing. A real screen reader's sentence was not heard
in this check.
