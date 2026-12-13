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

- `update()` runs `change` once for the value it returns and again on the value
  then on disk, so **`change` must not read a control or anything that moves
  on**: take the values first, as `AISettingsPage.apply()` does.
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
Node stops and not after. A killed process runs none of this.

## Still waits on the window

- The first read of settings and the shared file at startup.
- The exit flush, for as long as another account holds a lock (10 s at most).
- Reading a shared file takes as long as the disk takes.
- `node_port_lock`, `registry_lock` and `virtual_buffer_lock`, which this does
  not cover.

## When each value was chosen (`core/shared_changes.py`)

A held or retried write can reach the file long after the person acted, so every
change carries the time of the action and an older one never replaces a newer
one:

- app.json keeps `_changed`, one time per value: dicts key by key, the lists
  that are sets (consents, disabled providers, external models) member by
  member, every other list and each key binding as one value. A withdrawal is
  stamped even when the file holds no grant yet. The vaults keep their times in
  `<vault>.stamps`, a file of its own because an older build rejects unknown
  names inside a vault.
- A reconciliation passes the time of the choice (`_pending_global`, or the
  first save request that saw the change), so its retry is not "newer".
- A stamp in the future is ignored (a clock set back).

## Removals survive the process

A removed key or a withdrawn consent is first written to
`global/pending_removals/` (no shared lock, one fsync on the window, no secret
in it). Reads apply it at once, any account's next write of that file carries it
out and clears it, and startup retries it. If even that file cannot be written,
the dialog says the save failed. New keys are not journalled: one still held at
exit is lost, and was announced if a write had failed.

## Known limits

- A clock set back between two changes can let the older one through, or hold
  the newer one back, for as long as the step.
- An account running a build without these times writes without recording them,
  so its change can still be replaced by an older held one.
- A value that another account saved again unchanged records no new time.

## Checks

`tests/test_settings_persistence.py`, `tests/test_shared_files_write_behind.py`;
`uv run python winzapp_tools/bench_settings_save.py` for timings.
