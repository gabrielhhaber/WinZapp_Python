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

### Startup reads and decrypts 200 messages of every chat (not changed)

`DatabaseManager.get_chats()` reads the newest `_CHAT_PAGE_SIZE` (200) messages
of every chat and decrypts each one, whatever `messages_page_size` is. It is
linear: 10 chats 77 ms, 50 chats 539 ms, 100 chats 981 ms, 500 chats 3371 ms
(3 SQL statements and 200 decrypts per chat; 77 chats were 518 to 537 ms, the
real log showed 637 ms). The decrypt and JSON parse is the whole cost, about 31
microseconds a message: four threads gave no gain (the GIL), and the SQL is not
the cost.

Why not fewer: the records of every chat are read at startup, not when the chat
opens. The chat list builds its rows and previews from them
(`chat_list.py`: has_content, technical-only records, newest displayable
record), the last reactions and reply placeholders are rebuilt from them
(`_reconstruct_last_reactions_from_records`, `_recover_placeholders_from_replies`),
the rollback-gap check and the unread discount read them
(`records_cover_snapshot`). A lazy read would be paid at the first of those, which
runs for every chat in `prepare_sync`; a smaller page changes what they see.
Dropping them needs those derived values persisted first.

## Measuring memory

Warm up first. Then repeat one action 100, 1000 and 3000 times and look at
the shape: a plateau is a cache or allocator settling, a straight line is a
leak. Sample RSS or USS, the `tracemalloc` heap, counts of the suspect class
(`gc.get_objects`, `weakref` to prove release), thread count and handle count.
Python tools cannot see native memory (audio buffers, FFmpeg, Chrome, Node, the
Go bridge, GDI and USER objects): use process-level numbers and Windows
counters, and say which questions only the real application answers.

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
