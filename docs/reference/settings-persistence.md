# Saving settings.json and global/app.json

Code: `client/core/settings_file.py` (file work), `client/main_window/settings.py`
(`save_settings`, `_schedule_save_settings`, the reconciliation),
`client/main_window/global_settings_writer.py` (the shared file's writer),
`client/core/write_behind.py` (writes of `global/app.json` and the AI key
vaults), `_flush_pending_settings_save` in
`client/main_window/window_lifecycle.py`.

## The rule

On the wx thread of a running window (`write_behind.on_wx_thread()`), nothing
waits for the disk or for another account: writes are queued and made on
another thread. Off it, and before the main loop starts, a write is on disk
when the call returns and its error is the caller's.

## Which call to use

- `save_settings()`: saves and reports a failure; it does not raise. On the
  window it queues an immediate write.
- `save_settings(durable=True)`: written when it returns, also on the window.
  For a value something else is about to read (the Node port, under
  `node_port_lock`; the exit flush).
- `_schedule_save_settings(delay)`: the change is already in `self.settings`,
  only the write waits. For preferences that change in bursts. A crash inside
  the delay loses that change.
- `choose_global_settings()`: an install-wide value of settings.json the user
  picked.
- `AppSettings.set()` / `update()`, `CredentialStore.apply()` / `reset()`: the
  same calls everywhere. See below.

## The shared files never block the window

`global/app.json` and the AI key vaults are behind a cross-process lock that
waits up to 10 s. Two mechanisms keep the window away from it.

The install-wide keys of settings.json are reconciled by one thread
(`winzapp-global-settings`). Until written, a chosen key is pending: it is
written as explicit, never pulled over, and `install_wide_values()` shows it.

Everything else written to those files (shortcuts, buffer keys, the AI page and
consents, the models folder, AI keys) goes through `core/write_behind.py` when
made on the window:

- `update()` runs `change` once and keeps what it altered (see "Changes as
  data" below); the writer thread applies that to the file.
- Every read of this process includes what is still held. Other accounts see it
  once written; `on_done` is the place to tell them.
- Any write of the file, from any thread, first applies the held changes, so a
  later write is never overtaken by an older one.
- A failed write is spoken once, kept and tried again (1, 5, 15, then every
  30 s), and once more at exit.
- What can be known at once is still raised at once: a malformed key or an
  unreadable vault keeps the dialog open.

A read on the main thread does not wait: with the lock taken it reads without
it, since a write replaces the file atomically. Windows refuses to replace or
delete a file that is being read, so writers and readers try again.

## Ownership and locks

- `self.settings` is the current value; the files follow it.
- `_save_lock`: one write of settings.json. Not re-entrant. The window takes it
  only for a `durable` save and in the exit flush, so never take it to guard a
  change of `self.settings`.
- `_global_lock`: one reconciliation. May be held for the cross-process wait, so
  the UI thread takes it only in the exit flush.
- `_choices_lock`: memory only, never held across I/O. The pending choices, the
  pull that must not overwrite them, a change of several keys and the snapshot
  a save takes.
- `_data_save_lock`: `save_data()` (the database). Never merge it with
  `_save_lock`.
- `_save_timer_lock`: the pending-timer state only.
- Order: `_save_lock` or `_global_lock` first, then `_choices_lock`.
- The snapshot is taken inside `_save_lock`, when the write happens, so an older
  value cannot land after a newer one.

## Life of a pending save

One `threading.Timer` per burst. Later requests move its deadline, never past
`_SETTINGS_SAVE_MAX_WAIT`; a shorter delay is not postponed by a longer one.
A failed write leaves `_settings_unsaved` set and is not retried on a loop: the
next change or the exit flush tries again. A save somebody asked for always
reports its failure; scheduled background ones at most once per
`_SETTINGS_ERROR_DIALOG_COOLDOWN`.

## Exit

`_flush_pending_settings_save()` writes a pending or failed settings.json, waits
for a write in progress, finishes the shared file and writes what
`write_behind` still holds, on the calling thread. It runs from
`_perform_shutdown()`, from the Windows session end (`WM_QUERYENDSESSION` and
`WM_ENDSESSION`) and, for `sys.exit()` paths, from `atexit`. Both teardowns
write settings.json before stopping Node, so the shared files are written while
Node stops and not after. A killed process runs none of this: its changes to
the shared files are already in `pending_changes/`, and a settings.json save
still waiting out its debounce is lost.

## Still waits on the window

- The first read of settings and the shared file at startup.
- The exit flush, for as long as another account holds a lock (10 s at most).
- Reading a shared file takes as long as the disk takes.
- `node_port_lock`, `registry_lock` and `virtual_buffer_lock`, which this does
  not cover.

## Changes as data (`core/shared_changes.py`)

A change is not replayed as a function. `update()` runs it once on the value it
sees and records what it altered: operations on single values (dicts key by key;
the sets (consents, disabled providers, external models) member by member; every
other list and each key binding as one value). On the wx thread the operations
are first written to `global/pending_changes/` and then put in the file by the
writer thread, so:

- nothing chosen is lost with the process, even when the file was busy until
  exit; reads apply pending changes at once, any account's next write carries
  them out, and startup retries them. Keys are encrypted there, with a key of
  their own;
- a removal or a withdrawn consent is also flushed to the disk before the
  dialog is told it succeeded. Other changes are not (one fsync per change is
  what this design keeps off the window), so a power cut can lose them;
- an install-wide choice the reconciliation could not write by exit is kept the
  same way (`_keep_unwritten_choices()`).

## Which change wins

- app.json keeps `_changed`, a time per value; the vaults keep theirs in
  `<vault>.stamps` (an older build rejects unknown names inside a vault). An
  older change never replaces a newer one, including on a retry.
- The time only goes up (`next_time()`): later than everything the change was
  made over, so a clock set back reorders nothing.
- A value never stamped that no longer is what the person saw was written by a
  build that records no times, and is left alone.

## Known limits

- A build that records no times keeps the times already in app.json, so its
  change to a value this one has stamped can still be overwritten by a change
  waiting here. The key vaults have no protection against such a build at all.
  It takes a pending change, a downgrade (or two builds on one data folder), the
  same value changed there, and then this build again.
- The build before this one kept removals in `pending_removals/`; they are
  still read and applied.
- An older build does not read `pending_changes/`: after a downgrade, changes
  still waiting there are applied only once a newer build runs again.

## Checks

`tests/test_settings_persistence.py`, `tests/test_shared_files_write_behind.py`;
`uv run python winzapp_tools/bench_settings_save.py` for timings.
