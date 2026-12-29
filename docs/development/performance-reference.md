# Performance reference

Background for `performance-and-resource-management.md`: what was measured, with
what, and the patterns that kept coming up. All figures are from synthetic data
and temporary databases on one development machine; use them as orders of
magnitude, and re-measure rather than quote them.

## Tools (`winzapp_tools/`)

All are heuristics or harnesses on synthetic data: a clean report is not proof.

- `risky_patterns.py`: counts calls that can block the GUI thread per file (a
  lower bound: it sees `x.result()`, `x.join()`, `x.wait()`, `subprocess.*`,
  `time.sleep()`, `requests.*`, not aliases or direct database calls); baseline
  in `docs/development/risky-patterns-baseline.json`.
- `growth_candidates.py`: containers that are only added to, by syntax.
- `temp_file_sites.py`: functions that create a temporary file or folder and
  call nothing that removes one.
- `soak_resources.py`: repeats operations and samples private bytes, heap,
  threads, handles, GDI/USER objects and leftover temporary files.
- `bench_search_typing.py`: the cost of one search and what typing does.
- Database, history-search, archive and ordering benchmarks (`bench_*.py`,
  `sim_*.py`) come with the changes that introduced them; extend those rather
  than writing a new one.

## Pinned third-party tools

Agents and docs that run a tool through `uvx` name its version: `ruff@0.17.7` and
`vulture@2.16` (dead-code-auditor). The procedure to move a pin is in
`.claude/agents/dead-code-auditor.md`; never a floating "latest" tag.

## What the audit found, as rules of thumb

- **A write from the GUI thread is only cheap while the database is idle.** A
  metadata or chat-row write took about 2.3 ms idle and about 140 ms while a
  sync was writing batches (p95 above 200 ms). Archiving 50 chats one by one
  held the window for 16 s. After moving the writes off the thread the same
  action held it for under a millisecond.
- **One commit per message is about 16 times the cost of a batch** (2.6 ms
  against 0.165 ms). It matters for history sync on a worker, not for the
  window; batching it has to keep read-your-writes, pending-merge Futures,
  ack-after-row and star merging.
- **Reads do not wait for writers.** Opening a conversation page took 6 to 7 ms
  both idle and during a backfill (WAL). Do not move reads off the thread to
  fix a write problem.
- **Search normalization.** ASCII text needs no folding (about 30 times
  faster once skipped); other text folds about 2 times faster with a lazily
  filled `str.translate` table than with a per-character scan; a compiled
  regex over the combining marks was about 2 times slower. Per-character
  decomposition is context free, which is why the table is exact; verify any
  such change against the reference implementation for every code point.
- **Unicode is not transliteration.** NFD/NFKD do not touch `đ`, `ł`, `ß`,
  `æ`, `œ`; `İ` lowercases to `i` plus a combining dot. Treat any change to what
  matches as a product decision.
- **Bounded structures must evict deterministically.** `discard(next(iter(set)))`
  removes the first element in hash order; in a simulation one of the 10 newest
  ids was already gone in most runs. Use insertion-ordered structures.
- **Child processes and temp files follow the job, not the window.** An FFmpeg
  conversion that nobody wants any more must be killed, with its partial output
  and its decrypted source removed, by the code that started it. A job token
  checked when the result comes back keeps stale results from playing.
- **Shutdown is a sum of bounded waits.** Each wait is fine alone; list them
  when adding one. Nothing may be dropped to make the sum shorter: park the
  work in something durable and finish it at the next start.
- **Idle cost.** Always-on diagnostics (a once-a-second watchdog ping) are the
  largest source of wakeups while minimised. Changing them is a behaviour
  decision.

### A closed loopback port is slow to answer on Windows

Windows tries a refused connection again for about 2 s before it reports it, so
a probe of a closed local port lasts its whole timeout: 0.5 s with a 0.5 s
timeout. A listening one answered in 11 ms (median) and 15 ms (longest of 150
probes). Starting the Neonize bridge made four closed probes of 0.5 s and then
polled about once a second; a real start log showed 3.5 s. The probes that may
be wrong without harm now last 0.15 s, the one that decides whether to start a
bridge is confirmed with 0.5 s, and the poll is every 0.1 s: about 1.1 s of
closed probes instead of 2 s, read from the code. The real start was not timed
again. Do not shorten the confirming probe: a missed listener is a second bridge
on the same session.

## Measuring memory

Warm up first. Then repeat one action 100, 1000 and 3000 times and look at
the shape: a plateau is a cache or allocator settling, a straight line is a
leak. Sample RSS or USS, the `tracemalloc` heap, counts of the suspect class
(`gc.get_objects`, `weakref` to prove release), thread count and handle count.
Python tools cannot see native memory (audio buffers, FFmpeg, Chrome, Node, the
Go bridge, GDI and USER objects): use process-level numbers and Windows
counters, and say which questions only the real application answers.

## Case: paging older messages into a long list

Holding Home in a long chat loaded a page of about 900 older messages again and
again; the log's `[_sync_message_rows]` lines and the UI watchdog's stacks showed
the window thread held for two to four seconds per page, and the screen reader,
which waits on the window for its accessibility calls, froze for ten seconds.
Nothing in it was a blocking call, so the blocking-call baseline saw nothing.
The cost sat in the path after the query:

- every row was rendered on each page, and each reply scanned every row for its
  quoted message, so a pass grew with the square of the rows shown;
- the list box restored its selection and focus after each inserted row, 900
  events for the screen reader per page;
- the whole list was read back one row at a time to find rows to rewrite.

The fix, as first written (the paragraphs below say what changed since):

- one id map per pass for the lookups of replies and of unresolved sender names;
- rows written to the list box in blocks (`insert_rows`, `delete_rows`), and the
  list read back in one call (`get_row_texts`);
- from 200 deleted rows the list box content is replaced in one call, because
  the Windows list box costs about 120 microseconds per deleted row, with or
  without wx (5718 rows, 4794 deleted: 649 ms row by row, 13 ms replaced);
- a page added above the shown rows does not render again the rows that only
  depend on their own message: the render reports, through `note_list_read`,
  when it read the list (a selection, an upload, a name searched in the rows; the
  position and the concise profile are handled apart, see below), and a reply is rendered again only if the
  message it quotes is among the new rows. The page goes in as steps of 150
  rows (`prepend_steps.py`), with the event loop running between them. The first
  step is a probe of 40 rows; each next step is sized from the time the last one
  took (target 40 ms, at most double or half, 10 to 450 rows), so long rows on a
  slow computer cost one short hold before the size is corrected;
- an open conversation past five times the resident cap lets go of a block of
  its oldest rows (`head_release.py`): only those are deleted and at most the
  new first row is rendered, whatever the number of rows that stay (tested at
  100, 1000 and 5000; before, all of them were rendered). By the measure below, 500 deletes
  in the classic list are about 100 ms (not measured on their own);
- the first fill of the classic list control is frozen (3000 rows: 821 to 302
  ms). Its deletes stay row by row, although writing the rows that stay into an
  emptied list is faster (4794 of 5718 rows: about 1000 against 43 ms): emptying
  the list under a refresh reads the focused row again (`list_bulk.py`).

Synthetic, five pages of 900 into a list box that starts with 974 rows, with
30 percent replies: each page 322, 592, 906, 1310 and 1796 ms before, in one
hold; after, 98, 94, 154, 134 and 155 ms per page in steps, the longest single
hold 60 ms and 1 hold of 30 over 50 ms. Trimming 5474 rows to 924: 1455 ms before,
65 ms after. A lookup per reply over 5000 rows: 462 ms before, 2 ms after.
None of this was measured with a screen reader attached; the live log showed
800 to 2300 ms for the inserts where a hidden window needs 16 ms.

Measured later, same synthetic setting: a first open of 200 rows (the default
page) holds 36 ms at the median and 40 ms at the worst of 30 runs; 1000 rows 161
ms, 5000 rows 638 ms (classic list 5000 rows: 1146 to 494 ms with the freeze). Five pages of 900 with the
probe: median hold 28 ms, worst 40 ms, first step 10 ms. Fifty open and close
cycles of 2000 rows: Python objects, traced memory and threads did not grow. A
new message, a receipt or a reaction on 5350 rows takes 8 to 20 ms through the
existing incremental refresh (`_append_new_tail_rows`,
`_repaint_changed_rows_in_place`), 1 to 100 of them alike; the lookup behind a
jump, a quoted message or a search result is under 1 ms (3 ms at 20000 rows).

Found while measuring keys: steps chained with `wx.CallAfter` ran back to back,
because a pending event queued while pending events run is run in the same
batch; a Home or Escape posted during the load waited for several steps (P95
130 to 150 ms, against holds of 22 ms). Steps are now scheduled with a short
`wx.CallLater`, and the same keys wait P95 21 to 26 ms, at most 34 ms. To let
input through between pieces of work, never chain `wx.CallAfter`.

The position in a row's text (", 12 of 900", opt-in) and the concise profile
no longer force every row to render again. A row records what it read: the ids
it looked up, whether it read the row above, and the position clause of its
text. After a page above, a row that read the row above is rendered again only
if it is the old first row, and a row with a position keeps its text with the
clause replaced. The list box then takes all rewritten rows in one call
(`replace_rows`). Steps are not used when each step would rewrite every row or
for the classic list, where one write measured cheaper. Longest hold, five
pages of 900 into a window that grows from 974 to 5474 rows, main against now:
list box 1830 to 107 ms; with the position 5850 to 406 ms; concise 2042 to 104
ms (4184 to 268 ms with the position); classic list 2606 to 243 ms.

Filling a list box without Freeze() is the larger part of a first open: 1000
rows took 92 ms with redraws and 17 ms frozen, the same strings, measured on
the real control. The first fill and `replace_rows` are frozen now; first open
of 1000 rows went from P50 180 to 46 ms, of 5000 rows to 248 ms (classic list
80 and 390 ms). Any new full write to a list control goes between Freeze and
Thaw.

A page is reused only where the caller says it is one (`older_page=True`). A
refresh that finds new rows at the top may carry an edited or starred message
below them, and its diff of ids looks the same.

The steps raise no event of their own: the Windows list box moves its selected
row when rows are inserted above it, so nothing is selected again, and the last
step raises one focus event for the row the user is on. How NVDA and JAWS read
that was not tested.

Steps are merged into one only when a prediction from the last two steps says
the rest holds the window no longer than a step already did (`merge_is_no_worse`);
two small steps alone do not mean the rest is cheap.

Not solved: rendering a big window the first time it opens (about 0.15 ms a row)
and a refresh that is not a plain prepend or one of those incremental cases (a
removal found by a sync) still render every row in one hold; skipping them
needs every caller that changes a row in place to say so. The log lines
`render=`, `apply=` and `not rendered again` of `[_sync_message_rows]` are what
to read.

## Review checklist for GUI-thread changes

Search the diff for `.result(`, `.join(`, `.wait(`, `subprocess.`,
`time.sleep(`, `requests.`, `open(` on large data, and direct `self.db.` calls.
For each hit on the GUI thread: why can it not wait, who runs it instead, what
drops a stale result, what happens on error, cancel and exit.

## Checking that your tool loads the standard

`CLAUDE.md` imports `docs/development/performance-and-resource-management.md`
with `@path` (resolved against the file that contains the import, inside the
repository). Tools that read `CLAUDE.md` expand the import when they load it,
and load it again whenever they refresh their instructions.

To check, start a new session of your tool in the repository root:

1. Confirm that `CLAUDE.md` and the standard are listed among the loaded
   instruction files, if your tool shows them.
2. Ask: "Which rules must a change follow before I call it done?" The answer
   should name the completion checklist (section 10) without reading a file.
3. Ask: "May a handler on the GUI thread call `Future.result()`?" The answer
   should be no, with the reasons of section 1.
4. Repeat step 2 after the tool has compacted or refreshed its context.

`tests/test_development_standards.py` checks the parts that need no session: the
import line sits outside any code span, resolves to the file, the file stays
short and keeps its numbered sections, and the agents point at it.

## Rules moved out of the standard

(The standard is imported into every session and may not grow; the detail lives here.)

- Every periodic job (a `wx.Timer`, a `wx.CallLater` chain, a polling thread)
  has a defined life: what starts it, what stops it (the end of its purpose,
  not only the owner's destruction), and what it does after an error, a
  cancellation or the close of its conversation or window. A tick that finds
  nothing left to do stops its own timer. A state the job shows (a playing
  voice message) is ended by the event that ends the operation, read from the
  operation's owner, not inferred from a position that may never be reached
  (a slowed BASS channel stops short of its length). Do not make a late state
  true sooner by shortening the interval.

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

## The exit path

Ctrl+Q until the last process is gone is one more place where every rule above
applies. The inventory of what waits there, and the reasons, is
[exit-timeouts.md](../reference/exit-timeouts.md); it is edited in the same change
as any wait added to, or removed from, the teardown.

- Ownership: a component that owns a thread, process, pipe, stream or temporary
  file names, when it is written, the step that ends it at exit. `atexit` and
  `__del__` do not run after `os._exit`, so an `atexit.register` is only a second
  chance, never the release. The step goes in `_perform_shutdown` through
  `exit_step` (a process: `client/main_window/exit_helpers.py`), and only if the
  module was loaded this run (`sys.modules.get`): an exit does not import code to
  find nothing to stop. The exception is a stop that also refuses the next start.
- Init: a component that starts work checks, at its entry, that the exit has not
  begun (`exit_requested`, `_shutting_down`, or its own `_closing`), and refuses
  with a result its caller does not turn into a fallback (a cancellation, not
  "unavailable", which starts the slower program).
- Cancel: what is stopped before an exit can still be called off (a question
  open) is not stopped; the stop starts at `silence_for_exit`, and nothing
  un-stops. Answering No leaves sound, sync, microphone and recording as they were.
- Finish: a wait on the exit path has a maximum, taken from the monotonic clock,
  and says what happens on expiry. Waits that run one after another share one
  deadline, or are added in the inventory. A call with its own minimum timeout is
  written down as an overshoot of the shared budget, with the reason.
- Release: a process is stopped only when it is proven to be this instance's
  (a pid file with its creation stamp, a lease, a session name in the command
  line), never by image name alone, and never when another live account uses it.
- Behaviour at exit: nothing allocates for the exit. No reload, no copy of a big
  structure, no new helper process (PowerShell, WMI) that a handle already held
  could answer; saves write what is dirty, not everything.
- After an exception: each step stands alone (`exit_step`), the mandatory writes
  come before the long waits, and the process always ends (the hard deadlines).
- Twice: every way out can be reached twice; the second does nothing
  (`window_lifecycle.first_time`).
