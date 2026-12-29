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
