# CLAUDE.md

Only what applies to every task. Area traps load from `.claude/rules/` when
you open a matching file; the reasoning is in `docs/traps/` and
`docs/reference/`.

## Rules that protect users

1. **A plain `pytest` must never open a window** — the maintainers are blind
   and a test window stealing focus has crashed NVDA. Frames go through
   `hidden_frame()` (`tests/conftest.py`); a module building a real `Dialog`
   carries the `wxgui` marker. **`--run-wx-gui` and
   `WINZAPP_RUN_WX_GUI_TESTS=1` are CI-only**: never pass them, never hand
   them to an agent or script — background agents run on the user's own
   desktop — never run an ad-hoc script that creates a wx window or hooks
   WinEvents. Enforced by `tests/test_no_desktop_visible_windows.py`;
   history in `docs/traps/tests-never-open-windows.md`.
2. **Every user-facing string goes into every locale catalog**
   (`translations/<locale>/LC_MESSAGES/winzapp.po`, `client/changelog_<locale>.txt`; the
   list is `client/languages/language_map.json`). `I18n.t()` has no fallback:
   a missing key is shown as the raw key. Reuse the words that locale already
   uses (`docs/reference/i18n-terminology.md`). Skill: `i18n-ui-string`.
   For Polish wording, read
   [the reviewed Polish glossary](docs/reference/i18n-terminology-pl.md);
   for Arabic, [its rules](docs/reference/arabic-localization.md) (WinZapp
   stays in English, no plural entries).
   PO is authoritative: add stable `msgctxt` + English `msgid` to the en-US PO,
   run `uv run translations-update`, then translate/review the
   new or fuzzy entries in each locale. `uv run translations-check` and release builds
   reject missing/fuzzy entries. Run `uv run translations-compile`
   to refresh MO resources and the runtime key map.
   See `docs/reference/gettext-migration.md` for the complete workflow.
3. **A function or fix ships with its test in the same change**: pure logic
   extracted, or the unbound method called on a plain stub. Skill:
   `write-test`.
4. **Edit `client/api_patches/`, never `client/api/`** (vendored, overwritten
   by `setup_api.py`/`build.py`). Skill: `wppconnect-patch`. The same for
   neonize: change `neonize_bridge/neonize_patches/` through the workspace
   `build_neonize.py` prepares, never site-packages
   (`docs/reference/neonize-build.md`).
5. **All speech goes through `MainWindow.speak_output`**; plain wx controls
   only; lists and read-only combos are built with the
   `core/type_ahead_controls.py` classes (multi-letter type-ahead), except lists of
   messages; list
   mutations inside `Freeze()`/`Thaw()`; titles and rows show
   names, never raw JIDs. Skill: `accessible-ui`. **A new module holding a
   window, page or panel reached from Settings goes into `FILES` of
   `tests/settings_controls.py`** (hand-kept; every other window is found by
   `tests/window_mnemonics.py` on its own), or its controls' Alt letters are
   never checked by `tests/test_settings_mnemonics.py`.
6. **Never grow a file just because it is open.** Put code in the module that
   owns the responsibility (`client/main_window/`,
   `client/ui/conversation_panel/`, `client/core/`) or create one. Pure logic
   is a plain function with a direct test. A feature over ~150 lines is its
   own module. Delete dead helpers with the feature. Size budgets
   (`tests/test_god_file_split_structure.py`): split, don't raise.
   **One rule, one place:** search for an existing implementation before writing
   one, and let every entry point call the common code
   (`docs/development/reuse-and-single-source-of-truth.md`).
7. **Local sessions: one agent at a time, one serial test run at a time.**
   A local session runs on the maintainer's own machine, next to a live
   WinZapp (Chrome + Node). Several agents, or any agent running
   `pytest -n auto`, froze it (68 orphan xdist workers, 2026-10-02). Start the
   next agent only when the previous one is done; agents use the repo's
   `.venv` (no `uv sync`/new `.venv` in a worktree), run only the touched test
   files serially plus at most one serial full run, leave no background
   process, and commit WIP early. After an interruption look for stray
   `python.exe` under `.claude\worktrees\`.
   **Cloud sessions are exempt** (Claude Code on the web: a remote machine
   with no WinZapp and no screen reader to disturb). A session is a cloud
   one only when its environment has `CLAUDE_CODE_REMOTE=true` (Claude Code
   on the web sets it) and it is not running on Windows; anything else —
   the desktop app, a terminal, an IDE, a background agent — is local, and
   **when in doubt, it is local**. There, parallelize to go
   faster: several agents at once, `pytest -n auto` (with `--shard K/N` to
   split further, as CI does), and `uv sync` when the environment needs it.
   Rule 1 still holds there.

## Performance and resources (standing rules)

The full standard is imported below and applies to every change. In short:

- The GUI thread never waits: network, database beyond a point read, large
  files, encryption of more than a message, search over large sets, audio/video
  conversion, external processes, AI, sync and backup run off it, and nothing
  on it calls `Future.result()`, `Thread.join()`, `Event.wait()`,
  `subprocess.run()` or `time.sleep()`. `uv run python winzapp_tools/risky_patterns.py`
  lists them; `tests/test_development_standards.py` fails if a GUI file gains one.
- Loading or paging many items makes no per-row control call, scan or render of
  rows already shown (section 1 of the standard).
- Every resource has an owner and is released on success, error, cancel and exit;
  every cache, queue and per-id map has a bound and an invalidation rule.
- A stale result is dropped (account, conversation, newest request) and its
  resources freed; a write that must not be lost survives an exit.
- Accessibility counts as correctness; it is confirmed only by a screen reader
  test, otherwise the report says it was not run.
- Measure before and after on synthetic data; never hide growth with `gc.collect()`.
- Before calling a task done, answer the checklist in section 10 of the standard,
  and say which checks could not be run.

@docs/development/performance-and-resource-management.md

@docs/development/reuse-and-single-source-of-truth.md

## Testing by risk (standing rules)

Choose tests by the risk and reach of the change; the full rules are in
`docs/development/testing-strategy.md`. In short:

- Level 1, documentation, texts and translations: static and localization checks, plus the tests that read the files you changed.
- Level 2, a small isolated change: the tests of the changed components and their direct dependencies.
- Level 3, several components: their regression and integration tests.
- Level 4, architecture, migrations, shared infrastructure, security, final integration: the complete suite when justified or required (locally one serial run, rule 7).
- Read the diff and the real dependencies first, run the fastest relevant tests first, rerun only what a fix affects, and never repeat the full suite or an unchanged passing check for a small change.
- If the reach is unclear, test at the next level up. Report targeted and complete runs separately, and say what was not run.

## What this is

A free Windows desktop WhatsApp client built for accessibility
(NVDA/JAWS/Narrator). A Python 3.13 + wxPython process drives a local
WPPConnect Server (Node.js) over HTTP (`http://127.0.0.1:6300/api/...`) and
Socket.IO. One account per process, each with its own Node, port and window.
The experimental Neonize engine replaces Node and Chrome with a Python bridge
(`neonize_bridge/`, whatsmeow underneath) answering the same routes on port
6300 for every account (`docs/reference/neonize-client.md`).

## Commands

```powershell
uv sync; uv run setup-api              # fresh checkout; setup-api clones and builds client/api/
uv run setup-neonize                   # install Go/MinGW if needed and prepare the Neonize bridge
uv run winzapp                         # run the app
uv run pytest tests/test_database.py   # the test files for what you touched — the normal loop
uv run pytest                         # serial full suite, only for cross-cutting changes
uv run build-installer                 # WinZappInstaller.exe + WinZapp.zip
uv run build-onefile                   # single-file WinZapp.exe
uv run translations-update              # merge source messages into each PO
uv run translations-check-draft         # validate unfinished translator work
uv run translations-compile             # validate + compile MO resources
uv run translations-check               # release-ready catalog validation
```

- Run only the test files for what you changed; run the whole suite locally
  only for a cross-cutting change. `load` tests need `--run-load` (CI runs
  them).
- CI splits the suite into 6 jobs (`--shard K/N`) with `-n auto` in each
  (`tests/ci_shards.py`). `-n` is for CI and cloud sessions, never a local
  session (rule 7).
- **A changelog item is owed to the usage guide too.**
  `tests/test_user_guide_coverage.py` fails while an item of the unreleased
  version in `client/changelog_pt-BR.txt` is not in `docs/user-guide/coverage.json`.
  Describe the feature in `docs/user-guide/sections/<every locale>/` (a bug fix
  the guide already describes needs no text), add an "unreleased" row to each
  `99-*.html` (file names are in each guide's own language), then `python docs/user-guide/verify_guide.py . --registrar`
  and `python docs/user-guide/generate_guide.py .` (it writes the git-ignored
  `client/data/help_guide/`: `git add -f`). Shortcut tables come from the
  catalog; a new catalog scope needs a title in `docs/user-guide/i18n/<locale>.json`.
  Process: `docs/user-guide/PROCESS.md`.
- A dependency change goes into `pyproject.toml` and `requirements.txt`, then
  `uv lock` (`tests/test_requirements_in_sync.py`).
- **Never commit compiled or cache files** (`__pycache__/`, `*.pyc`, `*.pyo`,
  tool caches, `build/`, `dist/`). Before committing, look at `git status` and
  `git ls-files "*.pyc" "*.pyo"`; if such a file is tracked, untrack it with
  `git rm -r --cached` (the copy on disk stays) and, if `.gitignore` does not
  cover it, add it there in the same change. `.gitignore` alone does nothing
  for a file already tracked. What is committed on purpose stays: the vendored
  libraries, the compiled `.mo` catalogs and `client/data/help_guide/`.
  `tests/test_no_bytecode_tracked.py` checks the bytecode part.
- `client/api/` and `client/node/` are git-ignored and must exist before
  building. The Node version lives in `client/node_download_config.py`.
  Details: `docs/reference/build-and-setup.md`.
- The Neonize bridge's neonize (DLL included) is built from source:
  `neonize_bridge\.venv\Scripts\python.exe neonize_bridge\build_neonize.py all --install`
  (Go + 64-bit MinGW gcc; close WinZapp first). On macOS the same script
  builds the dylib (`docs/reference/neonize-build.md`, "macOS"). Approved upstream release in
  `neonize_bridge/neonize_upstream.json`; CI: `.github/workflows/neonize-dll.yml`.
- `macos/` is a Mac-only layer the Windows build never runs; what it asks of
  a Windows change: `docs/reference/macos.md`.
  A change to behaviour both platforms have covers both, with one shared rule and
  a thin adapter each; a system notification defines its whole life
  (`docs/development/system-notifications-and-platforms.md`).

## Architecture

- **`client/`** — Python/wxPython: all UI, logic, persistence, sounds.
- **`client/api/`** — WPPConnect Server, vendored and not committed; WinZapp's
  changes live in `client/api_patches/`.
- **node_modules patches**: five files patch the compiled
  `@wppconnect-team/wppconnect` — `client/core/wppconnect_host_layer_patch.py`,
  `client/core/wppconnect_status_layer_patch.py`,
  `client/core/wppconnect_sender_layer_patch.py`,
  `client/core/wppconnect_welcome_layer_patch.py`,
  `client/core/wppconnect_browser_layer_patch.py`. A sixth,
  `client/core/wppconnect_wa_js_patch.py`, patches `@wppconnect/wa-js`'s
  bundle, the script injected into the WhatsApp Web page; a seventh,
  `client/core/wppconnect_newsletter_chat_patch.py`, patches the same bundle
  so a post to a channel finds the channel's chat and its send job; an
  eighth, `client/core/wppconnect_wa_js_loader_patch.py`, keeps wa-js's
  module loader from saturating WhatsApp Web's login-only page (no QR code).
- **`neonize_bridge/neonize_patches/`** — WinZapp's patches on official
  neonize, whatsmeow and meowcaller (the Neonize engine's DLL);
  `build_neonize.py` applies them and builds into the git-ignored
  `neonize_bridge/neonize_build/`.
- **The big classes are split into mixins.**
  `client/main.py` (~2,300 lines) keeps `MainWindow.__init__`, `init_UI` and
  startup; its methods live under `client/main_window/`.
  `client/ui/conversations.py` (~1,200 lines, `ConversationsPanel`) is split
  into `client/ui/conversation_panel/`, and `client/status_panel.py` into
  `client/status_tab/`. Each package's `__init__.py` is the map — **grep
  those packages first**; the method you need very likely exists. A mixin
  never imports `main`.
- **Local transcription** (Whisper: faster-whisper, optional whisper.cpp) —
  `client/core/transcription/`; read `docs/traps/transcription.md` first.

### JID handling — the recurring source of bugs

- `@s.whatsapp.net` — canonical phone JID; normalize everything to it.
- `@c.us` — legacy phone form; normalized on load (`_normalize_jid`).
- `@lid` — linked-device id, **not a phone number**. Bridge through
  `_lid_to_phone`/`_phone_to_lid` (`client/main_window/identity.py`) before
  display, send or lookup. Brazilian numbers are 8/9-digit interchangeable.
- `@g.us` — group. A group JID's digits are never a participant's digits; a
  self-chat echo can carry a participant's `@lid` digits suffixed `@g.us`.
- `@broadcast` — statuses, never a conversation. `@newsletter` — ignored.
- Sends go to `@lid` when known (`_resolve_jid_for_send`), falling back to
  `@c.us` only on a definite refusal.

### Sync

**Only a genuine I/O fault belongs in `message_failures`.** A definite server
answer ("no messages", `chat not found`) is not a failure, or the account
stays "not synced" forever. Follow the two existing exceptions
(`_delta_unsatisfied_chats`, `_absent_chats`); never add a third mechanism.
`docs/traps/sync-completion.md`.

### Paths, data, logs

- Paths come from `client/app_paths.py` (`resource_path()`, `data_path()`,
  `log_path()`) — never hardcoded.
- WA_token only through `MainWindow._get_wa_token()`/`_set_wa_token()`
  (`client/core/token_vault.py`).
- Never log a JID, phone number or contact name unredacted
  (`docs/traps/log-pii.md`).
- For a user report ask for both `log.log` (truncated every launch) and
  `shutdown_audit.log` (the previous run's ending) —
  `docs/reference/diagnosing-from-logs.md`.
- **Inspecting a live session**: WPPConnect over CDP (WinZapp's
  `HeadlessChrome`); Neonize has no browser, so no CDP — use the bridge's own
  HTTP API on port 6300, `neonize_bridge/run/bridge.log` and a read-only
  `bridge.db`, never `session.db`. A bridge started before your commit runs
  the old code. Read freely, act only when the user asked:
  `docs/reference/live-inspection.md`.

## Finding code

**Search text with `git grep -n <text> [-- <path>]`, never `grep -r`, `rg -uuu`,
`find`, `du`, `glob("**")` or `Get-ChildItem -Recurse` over the root, `client/` or
`neonize_bridge/`**: those folders hold git-ignored trees (`client/api/` with its
`node_modules`, `client/node/`, the virtualenvs, `neonize_build/`) with hundreds
of thousands of files, and such a walk takes minutes and slows the machine down.
`git grep` reads only tracked files; add `--untracked` for new ones, a ref
(`git grep <text> <ref>`) for another branch, `git ls-files '<pattern>'` to find a
file by name. The editor's search tools that honour `.gitignore` are fine. To look
inside an ignored tree, name the exact folder or file
(`client/api/node_modules/@wppconnect/wa-js/dist`), never its parent.

The Serena MCP server (`mcp__serena__*`, when present) finds where a symbol is
defined and what refers to it. Use it to **find**, never to check less: read the
function, its comments, its callers and its tests, and search the text, as
much as you would without it. Its references miss calls through
`self.main_window`, between mixins, by `getattr` or by a string, so an empty
answer never proves that something is unused or does not exist. It only knows the
folder the session started in, not a pull request read by ref, another branch or
a worktree: search those with `git grep`. Without it, use the normal search. Its
instructions ask for an `initial_instructions` tool that is left out on purpose:
`docs/reference/serena-mcp.md`.

## Agent skills

The `mattpocock-skills` plugin provides `/grill-with-docs` → `/to-spec` →
`/to-tickets` → `/implement` → `/code-review`, plus `/triage` and
`/diagnosing-bugs`. WinZapp's bounds on it:

- Tests: the files for what changed, never `--run-wx-gui`.
- **Project agents not in your agent list (`winzapp-reviewer`,
  `winzapp-implementer`, `refactor-extractor`)?** Some sessions (cloud and
  project threads) do not register `.claude/agents/*.md`, although the files
  are valid. Do not skip the step: read `.claude/agents/<name>.md`, drop its
  frontmatter, and run a `general-purpose` subagent with the body as the
  prompt plus the task (for the reviewer: the PR number or the diff range).
  Its `tools:` line still applies; give it no more than that. The same goes
  for `.claude/skills/`: read the `SKILL.md` and follow it.
- Commit only when the user asks, whatever `/implement` says.
- **Write issues, PRs and commit messages in English**, to match the
  project, whatever language the conversation is in. The only exceptions are
  the three pinned issues of Claude's routines, which stay in Portuguese. This
  covers titles, bodies and comments; translate an issue you opened in
  another language.
- **Open every PR as a draft** and keep it a draft until the reviewer
  (the `winzapp-reviewer` agent) has finished and approved. Only
  then mark it ready for review or merge it. This applies to every developer
  and every Claude session, so nobody merges a PR while its review is still
  running.
- **Changelog entries missing from a PR you are merging: open a second PR.**
  When a PR is otherwise approved but its changelog entry is absent or wrong
  (outside the unreleased version's list, or not in every locale), recommend
  merging it as is and adding the entry in a separate follow-up PR from
  `main`, so a fork's branch is not edited. The entry goes in the unreleased
  version, as an item of the list, in every `client/changelog_<locale>.txt`.
- **A PR from a fork needs changes: never push to the author's fork.** Pushes
  to a fork are refused in agent sessions, so the thread stalls until the
  maintainer steps in. Instead: fetch the PR (`git fetch origin
  pull/<n>/head`), create a branch in this repository from it so the
  author's commits and authorship are kept, add the corrections on top, and
  open a new draft PR that credits the original author, links the old PR and
  thanks them. Run the reviewer on it and check its CI. The maintainer has
  authorised this flow in advance: once the reviewer approves and CI is green,
  merge the new PR (the old one is closed as soon as the new one is opened,
  see the next rule). Start as soon as the corrections are ready, without waiting
  for a push to be authorised. A missing changelog entry is not a reason for
  this flow; it follows the changelog rule above.
- **Close the old PR as soon as you open the one derived from it.** When a PR
  is recreated (fork PR moved into this repository, rebuilt branch, split),
  close the original without merging right away, with a comment pointing to the
  new one, so the PR list never shows several open PRs about the same change.
- **Always check a PR's CI result; never wait on it blindly.** After every push read the check runs on the current head. If a PR has a merge conflict or no checks started, fix that now; if CI failed, read the logs and keep working until it is green. A PR event may never arrive (conflicts and drafts skip CI), so a thread that ends its turn "waiting for CI" must have confirmed first that checks are actually running.
- **Clean up your own branches when the work ends.** A thread works on its
  own branch (`claude/...`, a worktree branch) and often opens the PR from a
  different one, which leaves two branches for one piece of work. The
  `delete-merged-branch.yml` workflow only removes the PR's head branch after
  a merge; it never sees the thread's leftover. When the work is done (PR
  merged or closed, or the thread abandoned), delete every branch the thread
  created that no open PR still uses — remote (`git push origin --delete
  <branch>`) and local — and its worktree (`ccd_host clean_up_worktrees`).
  Never delete a branch with unpushed commits or an open PR, `main`,
  `release/*`, `joaopr4` or `evolution_legacy`; look at the target first.
- The "coding standards" `/code-review` looks for are this file,
  `docs/traps/` and `.claude/skills/`.

Issues: GitHub Issues on `gabrielhhaber/WinZapp_Python` via `gh`
(`docs/agents/issue-tracker.md`). Triage labels: the five defaults
(`docs/agents/triage-labels.md`). Domain docs: `CONTEXT.md` + `docs/adr/`,
created by `/domain-modeling` (`docs/agents/domain.md`).
