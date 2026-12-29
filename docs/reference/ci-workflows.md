# CI workflows: what runs when, and what keeps them fast

The workflows are in `.github/workflows/`. Each file says what it does; this page
holds what spans several of them.

## Suites that run only when they can say something

`ci.yml`'s job `changes` asks `.github/scripts/suites_needed.py` which of two
suites a pull request can change the result of:

| Suite | Job | Depends on |
| --- | --- | --- |
| Neonize bridge: build, Go, Rust and Python tests | `neonize-bridge` | `neonize_bridge/`, `native/`, ffmpeg, `requirements-dev.txt`, and every client module the bridge's Python imports |
| WPPConnect Server (Jest) | `wppconnect-jest` | `client/api_patches/`, the pinned versions, `setup_api.py` and what it imports |

- Imported modules are read from the source on each run, so a new import needs no
  edit. Every path an import could be found at counts, file or not: a pull request
  that deletes or renames a module leaves no file to follow, and that is when the
  suite fails. What a test opens without importing it is listed in the script.
- `neonize_bridge/conftest.py` (through `repo_reads.py`) fails a bridge test that
  opens a file of this repository the rule does not cover. The rule therefore
  cannot fall behind the tests.
- The guard sees what Python opens. It does not see what a child process reads or
  the listing of a folder; the folders the build reads are listed whole.
- On Windows the bridge's tests run one at a time: with one worker per CPU a test
  that waits two seconds for another thread failed on a loaded runner.
- A suite is skipped only on a plain `false`. A failed decision job, or a diff
  with no path, runs both. A skipped job counts as passed for the branch ruleset.
- The root `tests/` always run whole, the ones that compare the client with the
  bridge included.

`build-macos.yml` has a path filter instead. It lists what the build runs and what
the bridge in the app is made of. `tests/test_workflow_inputs.py` follows the
imports and fails when one is missing. The bridge's own tests are left out: the app
does not carry them and that workflow does not run them.

## A later commit of the same pull request

The rule above looks at the whole pull request, as it must: the last commit is what
gets merged. On its own it repeats the engine's builds for every commit, also one
that only touches a text. So the jobs below record what they passed with:

| Workflow | Jobs |
| --- | --- |
| `ci.yml` | `neonize-bridge`, `wppconnect-jest` |
| `neonize-dll.yml` | the Windows DLL, the two macOS dylibs |
| `build-macos.yml` | the two apps |

- `.github/scripts/suite_inputs.py` makes one value of the content of every file the
  job depends on, in the merged commit. The files are the ones of the rule above; for
  the Mac app, which carries the whole client, everything but `tests/`, `docs/`,
  `.claude/`, `.serena/` and the other workflows, plus the modules of `tests/` that
  `macos/tests` imports.
- `.github/scripts/suite_outside.py` makes a second value of the versions no file here
  pins, as they would be installed now: the newest Go and Python of their series, the
  Homebrew packages, the test tools, the Mac app's PyObjC, what neonize's code generator
  needs, the server's commit and each of its npm packages (pip and npm resolve them
  without installing). It writes them all to the log. MSYS2's gcc is not there: the
  pinned action brings its own.
- The job `images` asks a runner of each system which image it carries. Its name says
  little (`windows-latest` was `windows-2025-vs2026` in December 2026).
- As its last step a job records its pass, a small cache entry named after both values,
  its runner's image, the run and the attempt (`.github/actions/suite-result`). `changes`
  looks for one with exactly these values and the image in use now. So a new image or a
  new version of a package runs the job again, and so does a question without an answer.
- The record is not enough to skip the job. `.github/scripts/suite_passed.py` asks
  GitHub's own history of runs whether that attempt did succeed and whether any
  execution of the same job in the branch's pull request runs ended otherwise since: a
  failure, a cancellation, a lost runner, one still going. GitHub records those by
  itself, so a pass is taken back also when the cache was down at that moment.
- A later failure with other inputs counts against the pass too: the job runs once more
  than it had to. So does a pass that takes more than 60 questions to confirm.
- A notice names the run that passed; its artifact is there, for as long as GitHub
  keeps it (14 days for the Mac app).
- It compares contents, not commits. A force push, a merge of `main` that brings an
  engine change, a run cancelled by the next push and a failed run need no rule of
  their own: their value never passed, so the job runs.
- One package is left out on purpose: `@wppconnect/wa-version`, WhatsApp Web's documents.
  It is published four or five times a day, no test loads it and the installed app renews
  it by itself. The Mac build does read it, and stops when the newest version came without
  a document; that shows on the next build and not at once. Counting it, almost nothing
  would be reused. `@aws-sdk` changes on most
  weekdays, so Jest and the Mac app run about once a day in a busy pull request.
- A pass has no expiry of its own; GitHub drops an entry nobody read for 7 days. All of
  this happens on a push: a pull request nobody pushes to keeps its green checks.
- Never reused: a run repeated by hand, a push to `main`, a run started by hand, and a
  pull request from a fork, where the code of an earlier commit could have written the
  record itself. An entry GitHub dropped, a lookup that fails or a history that cannot
  be read runs the job.
- The Mac app's runtime carries the commit it was built from (`STAMP`), so the
  artifact of the earlier run names that commit. Everything else in it is the same.
- The two Mac builds of a workflow go together: if one did not pass, both run.
- The root `tests/` run whole on every commit.

## Caches

A cache saved by a pull request is seen by that pull request only; one saved on
`main` is seen by all. The repository has 10 GB, and past that GitHub drops the
least recently used entry.

- **Go** (neonize, whatsmeow, SQLite): one key per system and architecture, used by
  every job that compiles neonize. `neonize-dll.yml` and the alpha save it on
  `main`. A pull request that changes no patch finds an exact match and saves
  nothing. Until 2026-12-29 the Mac app used a key of its own, which `main` never
  saved: each pull request compiled everything from nothing, at the same time as
  the rest of the build, and left two copies of 214 MB.
- **`node_modules`** (Windows build): keyed by `client/api_patches/package.json` and
  `client/wpp_minimum_version.txt`.
- No pip or npm cache on the Mac: that workflow never runs on `main`, so each pull
  request would start without one and save its own.

`tests/test_workflow_inputs.py` checks that a key names files that exist and that
the Go keys are the same everywhere.

## Releases

`alpha-release.yml` and `release.yml` build beside the test suite, and `publish`
needs both. A red suite costs a build nobody downloads and publishes nothing.
`test-build.yml` still builds after the suite: its artifact can be downloaded as
soon as it exists.

## Why the Intel Mac build was slow

Measured on 2026-12-28: 543 to 1663 s on Intel, 355 to 538 s on Apple Silicon. The
Intel runners are slower and vary a lot, which nothing here changes. What did
depend on us, in one slow Intel run of 1663 s:

| Step | Time | What was done |
| --- | --- | --- |
| Compiling the translation catalogues | 188 s | polib compared every entry with every other, twice; now linear, once |
| Copying `node_modules`, then deleting its 879 development packages | 138 s | `macos/runtime_prune.py` copies only the others |
| Python packages into `.pydeps` | 131 s | no longer compiled to bytecode there (PyInstaller does it) |
| Compiling neonize beside all of the above | the whole build slower | the shared Go cache |

The next run of the same build, with these in place, took 825 s on Intel (676 s in
the build itself) and 271 s on Apple Silicon. What is left is downloads, PyInstaller,
the server's own `npm install` and compressing the app.
