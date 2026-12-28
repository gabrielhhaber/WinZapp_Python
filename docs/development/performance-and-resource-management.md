# Performance, responsiveness and resource management

Standing rules for every change to WinZapp. They come from a full audit of the
code base (database, search, message path, GUI thread, memory, build) and are
written so they apply to code that does not exist yet. `CLAUDE.md` imports this
file, so it is read at the start of every session: keep it short. Reasons,
measurements and examples live in `docs/development/performance-reference.md`.

The users are blind. A window that stops answering stops the screen reader with
it, so responsiveness is a correctness property, not polish.

## 1. The window's thread stays free

Anything that can wait runs off the GUI thread: network, database access that is
not a single indexed point read, files that can be large, encryption of more
than a message, search and filtering over a large set, audio/video conversion
and any external process, AI, transcription, translation, sync, backup and
restore. A call is blocking if its duration depends on something other than the
CPU time of a few statements: a busy database, a disk, a peer, a child process.

- The GUI thread never waits for a background result: no `Future.result()`,
  `Thread.join()`, `Event.wait()`, `subprocess.run()`, `time.sleep()`, blocking
  lock or synchronous network/disk call on it. The handler starts the work,
  returns, and the result comes back with `wx.CallAfter`.
- Use the executors and writers that exist (`_msg_bg_executor`, the database
  bridge's queues, the single-writer queues). Bounded pools only: no thread per
  event, per keystroke or per message.
- Typing and navigation are debounced only where a measurement shows a cost; a
  stale run is cancelled, not queued.
- Before applying a result on the GUI thread check, in this order: the
  component still exists, the account is the same, the conversation is the same,
  the request is still the newest (a token or epoch). A result that fails any of
  these is dropped and its resources are released.
- Every background operation has a defined error path, order, cancellation and
  shutdown behaviour. Failures are logged by type, never with ids or content.
- A change that loads, pages or refreshes many items is checked along the whole
  path, from the source to the screen reader: query, decoding, rendering, the
  diff, the writes into the control and the events they raise. Count the work
  per pass on the GUI thread: renders, control calls and scans must not grow
  with the rows already shown (building one map of them per pass may).
  A lookup per row is a map built once per pass; a control call that raises a
  screen reader event (selection, focus) never sits in a per-row loop, rows go
  in as a block; the whole list is read back in one call. Measure at 100, 1000
  and 5000 rows, and report the longest single hold of the thread. Data already
  shown is not processed again for new data (a page added above costs the page,
  not the list), and a pass that cannot be cut down is done in steps with the
  event loop between them. Test the number of operations, not the wording of
  the code: how many rows were rendered, how many control calls were made.
- `winzapp_tools/risky_patterns.py` counts blocking calls per GUI file;
  `tests/test_development_standards.py` fails if a file gains one. A new hit is
  either moved off the thread or added to the baseline on purpose, in review.

## 2. Resource ownership

For every resource (file, temp file, connection, cursor, thread, process, timer,
executor, Future, handle, GDI/USER object, native buffer) the change states: who
creates it, who owns it, how long it lives, when it is released, how it is
released after an error, on cancellation and when the application closes.

- Release deterministically: `with`, `try/finally`, `contextlib`. Never rely on
  `__del__`, garbage collection, or an exit hook that may not run (`os._exit`).
- A temporary file made for a job is removed by the code that made it, on
  success, failure and cancellation, even when the window already dropped the
  job. A child process started for a job is killed when the job is cancelled.
- Every cache, queue, history list, dict keyed by message/chat/account and
  "seen" set has a bound and an invalidation rule (edit, delete, lock, logout,
  account change). Repeating a user action must not make memory, threads,
  handles or files grow without limit.
- A callback that outlives its owner holds no strong reference to GUI objects:
  unbind handlers, stop timers, and check existence before touching a control.
- Decrypted or converted copies of media (a video to play, a file to copy, a
  pasted image) are plaintext on disk: give the temporary name a prefix that
  `core/transcription/temp_sweep.py` removes after a crash, and delete the
  copy when its playback or use ends. `winzapp_tools/temp_file_sites.py` lists
  functions that create a temporary and never remove one.
- A component that creates throw-away files names, in the same change, its
  owner, folder, lifetime and who removes them after a crash. A leftover in the
  system temporary folder joins the shared sweeps (`update_temp_sweep.py`,
  `core/transcription/temp_sweep.py`); the Storage manager's Leftovers tab
  (`core/storage_manager/leftovers.py`) calls their finders: no second list.
- Windows handles, GDI and USER objects are resources too: a window, dialog or
  bitmap created per action is destroyed with its action.
- Never "fix" growth with `gc.collect()`, trimming the working set or similar;
  find what holds the reference. Measure first (section 9).

## 3. Data: SQLite, writes, order

- Index-backed queries with a deterministic `ORDER BY` that ends in a unique
  tie-break; page with keys, not growing `OFFSET`, when the set can be large.
  Look at `EXPLAIN QUERY PLAN` for a new query on a large table.
- Do not query or decrypt more than the screen needs; never decrypt to filter
  if a plain indexed column can do it. Do not weaken encryption, store decrypted
  content, or add unprotected indexes of private text.
- Group writes where the order and the read-your-writes guarantee allow it
  (coalescing queues exist for latest-wins values). A write that must not be
  lost goes through a durable path; one that can be rebuilt may be dropped.
- A change a server event or user action asks for that is applied to memory
  first must also reach the database in the same order, survive an exit or
  crash, and never let an older write overwrite newer state. Readers must not
  bring back what a pending write is about to remove.
  Apply that filter on every read path that fills memory, including the pages of
  a chat's other JID forms that a worker reads; a path left out brings a row back.
- Closing is bounded and loses nothing: stop accepting work, finish what is
  running for a limited time, leave the rest recoverable (journal, retry at
  start). Never raise a timeout or swallow an exception to make shutdown "fast".
- Do not change `PRAGMA synchronous` or the schema for ordering without an
  explicit decision recorded in `docs/adr/`.

## 4. Search and text

- Normalize a query once, not per candidate; skip folding for ASCII; reuse
  tables that depend only on the character. Keep results and order identical to
  the reference implementation: add a differential test against it for any
  change to matching.
- UTF-8 encoding, Unicode normalization (NFC/NFD/NFKC/NFKD), `lower()` and
  `casefold()` are different things; do not add encode/decode round trips.
  `đ`, `ł`, `ß` have no decomposition: transliteration or phonetic matching is a
  product decision, never a side effect of an optimisation.
- Logs and caches never hold queries, names or message text.

## 5. Concurrency

- State shared between threads has one owner and one lock, or is handed over by
  message. Do not hold a lock while calling the database, the network or a user
  callback. Document the order when two locks exist.
- Events can arrive in any order (an echo before the API reply, an ack before
  the id is stamped, an edit before the original, a sync after a local change).
  Design for it and test the reversed order.
- Every identifier set that bounds itself evicts the oldest, deterministically.

## 6. Accessibility is part of correct

- Everything works by keyboard with the existing shortcuts; focus, selection
  and the cursor position survive refreshes. Update changed rows, not whole
  lists, where the control allows it; list changes inside `Freeze()/Thaw()`.
- All speech goes through `MainWindow.speak_output`; no duplicated or stale
  announcements, no interruption of speech that is still relevant, no focus
  moved without a user action.
- Accessibility is "confirmed" only after a test with a screen reader. If it
  was not run, the report says so and lists what to try (see the NVDA plans in
  PRs). Unit tests never open a window (`CLAUDE.md`, rule 1).

## 7. Accounts, privacy, dependencies

- One account per process; data, journals, caches and temp files are per
  account. A record carries or lives under its account and is never applied to
  another.
- Never log JIDs, numbers, names, queries or message text. Never weaken
  validation, certificate checks or authentication.
- A new dependency needs a reason, a licence check, a size and import-time
  measurement and a place in `pyproject.toml`, `requirements.txt`, `uv.lock`.
  Remove code and packages that nothing uses, with the feature that used them.
  Do not duplicate what the standard library or an existing module does.
- Every user-visible string is in every catalog (`CLAUDE.md`, rule 2).

## 8. Tests that keep this true

Ship with the change, as far as it is relevant: a test that the GUI thread does
not call the blocking function (stub it to raise), a lifecycle test (thread,
file and temp-file counts after N repetitions and after cancellation), a bound
test for every cache and queue, a reversed-order test for events, a close-during
operation test, a differential Unicode test, a data-integrity test. Keep them
deterministic: drive time and threads with events and gates, not sleeps and
wall-clock limits. Long or hardware-dependent checks (soak, profiling, handle
counts) live in `winzapp_tools/` and run on demand, not in the default suite.
How much to run for a given change: `docs/development/testing-strategy.md`.

## 9. Measure, do not guess

Before and after any optimisation, on synthetic data and a temporary database:
median, p95 and p99 over enough runs, cold and warm, for the case the user
feels (time the GUI thread is held), not only the total. For memory distinguish
growth from allocator behaviour and cache warm-up: sample after warm-up, repeat
the action 100/1000/3000 times, and compare plateaus (RSS or USS, Python heap
with `tracemalloc`, live objects, threads, handles, GDI/USER objects).
`winzapp_tools/` holds the harnesses (`soak_resources.py` repeats operations
and samples private bytes, heap, threads, handles, GDI/USER and temporary
files; `growth_candidates.py` lists containers that only grow; `risky_patterns.py`,
`temp_file_sites.py`, the `bench_*.py` scripts); reuse and extend them. State what needs
the real application and was not measured.

## 10. Before calling a task done

Answer each point or say why it does not apply, and say what could not be run:

1. It works (tests chosen by risk and reach, `docs/development/testing-strategy.md`; not `--run-wx-gui`).
2. The GUI thread is not held longer than before; blocking-call baseline holds.
3. Memory and handles do not grow with repetition; caches and queues are bound.
4. Every resource is released on success, error, cancel and close.
5. Order and concurrency: reversed events, rapid repeats, a stale result.
6. Cancellation and shutdown behave and lose nothing.
7. Accessibility: keyboard, focus, speech; what needs a screen reader test.
8. Data integrity and privacy: encryption, logs, account isolation.
9. Dependencies and compatibility; dead code removed.
10. Strings in every catalog; documentation and user guide updated.
    A mechanism with guarantees and limits gets a page in `docs/reference/`, like
    `server-event-writes.md`.
11. Regression tests and, for performance work, before/after numbers.
12. Independent review for anything touching threads, the database, shutdown or
    the message path.


## Every resource has a release, and every job a way to end

A component that creates a resource while running (a thread, executor, timer,
process, pipe, stream, file, temporary or decrypted copy, connection, handle,
window) defines, when it is written, how that resource is released on a normal
end, on failure, after a partly finished start, on cancellation and when the
window or the application closes. A background job states in advance how it is
cancelled, how it ends and what happens to it if the window or the app closes
meanwhile. Teardown steps are independent: a failure releasing one resource must
not stop the release of the others (see `exit_step` in
`client/main_window/exit_silence.py`). A decrypted copy carries a `winzapp-`
prefix that `temp_sweep` knows, so a crash cannot leave it forever.
