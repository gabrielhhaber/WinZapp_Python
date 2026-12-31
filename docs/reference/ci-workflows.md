# CI workflows: what runs when, and what keeps them fast

The workflows are in `.github/workflows/`. Each file says what it does; this page
holds what spans several of them.

## Suites that run only when they can say something

`ci.yml`'s job `changes` asks `.github/scripts/suites_needed.py` which of two
suites a pull request can change the result of:

| Suite | Job | Depends on |
| --- | --- | --- |
| Neonize bridge: build, Go, Rust and Python tests | `neonize-bridge` (Python) and `neonize-native` (Go, Rust), side by side; `neonize` gives the verdict, under the name the ruleset asks for | `neonize_bridge/`, `native/`, `requirements-dev.txt`, and every client module the bridge's Python imports |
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
- The bridge's tests run with one worker per CPU, so a test that waits for another
  thread waits up to 30 seconds: two were not enough on a loaded runner.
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
| `ci.yml` | `neonize-bridge`, `neonize-native`, `wppconnect-jest` |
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
  every job that compiles neonize. `neonize-dll.yml`, the Mac and Linux apps and
  the alpha save it, only on `main`: pull requests restore it
  (`actions/cache/restore`) and never save. On 2026-12-30 one pull request that
  changed patches held 25 copies of 200 to 370 MB, about 8 of the 10 GB, readable
  by nobody else, and the repository was over the limit. The price is that each
  commit of such a pull request compiles its changed packages again. Until 2026-12-29
  the Mac app used a key of its own, which `main` never saved: each pull request
  compiled everything from nothing, at the same time as the rest of the build, and left
  two copies of 214 MB.
- **neonize, compiled** (9 MB): making it takes a minute or more on Windows, and gives
  the same library until something it is made of changes, which 12 of December 2026's
  337 merges did. `main` keeps the package it compiled under one value of everything
  that decides it: the patches, the pins, the build's scripts, the exact Go, the C
  compiler, the system it is linked for (`neonize_bridge/neonize_reuse.py`). On Windows
  the system is GitHub's image, so the first alpha on a new one compiles. The builds
  of the apps take it when that value is theirs, and `build_neonize.py all` installs it
  once every file has the SHA-256 it was kept with. Otherwise they restore Go's caches
  and compile, as before. A stable release always compiles
  (`docs/traps/release-integrity.md`), and so do `ci.yml`'s bridge job and
  `neonize-dll.yml`, which are there to try it.
- **`node_modules`** (Windows build): keyed by `client/api_patches/package.json` and
  `client/wpp_minimum_version.txt`.
- **Python on the Mac**: what pip downloads for the bridge, and the binaries
  PyInstaller already prepared and signed for it and for the app, keyed by the
  requirements and `macos/build_app.py`, saved only on `main` too. PyInstaller
  compares contents before it reuses one. The wheels a build makes stay out, also
  uv's: PyAudio's would hide that it no longer compiles.
  `build-macos.yml` runs on `main` too (since 2026-12-31), so every pull request
  finds them there.
- No npm cache on the Mac: the server is built beside PyInstaller and ends before it. A
  faster one gains nothing.

`tests/test_workflow_inputs.py` checks that a key names files that exist and that
the Go keys are the same everywhere.

## Releases

`alpha-release.yml` and `release.yml` build beside the test suite, and `publish`
needs both. A red suite costs a build nobody downloads and publishes nothing.
`test-build.yml` still builds after the suite: its artifact can be downloaded as
soon as it exists.

## Steps that run beside each other

- **In the workflows**: the steps of a `parallel` group run at the same time, and the
  job goes on when all of them ended. What a step puts out, or adds to the PATH, is
  there only after the group (`tests/test_workflow_inputs.py` fails when one asks
  another). The tools and caches of every build are one group: on the Mac they took
  147 s for the Intel app and now take 7. The checks after a build are another.
- A step whose key uses `hashFiles` is the first of its group. GitHub starts the steps
  one by one and works out a step's inputs as it starts it. On Windows, with the
  programs of the earlier ones starting, the hash sometimes came back empty (1 machine
  of 8 on 2026-12-31): `node_modules` was saved as `Windows-npm-`, the name every later
  empty hash finds. First of its group, none of 8.
- **Mac** (`macos/build_app.py`): Node, ffmpeg and Sparkle download while the
  packages are installed; the WPPConnect server is built, pruned and copied in one
  process (`macos/server_runtime.py`) while PyInstaller freezes the app; the Neonize
  bridge is frozen beside all of it. Their logs, `macos/build/api.log` and
  `bridge.log`, appear when they fail, the server's always. A job that fails or
  runs out of time uploads them (`build-logs-*`), Windows's from `build/` too.
- No build fetches a Chrome (`PUPPETEER_SKIP_DOWNLOAD`). Installing the server's packages
  brings two, to a folder of the machine that no app takes: each app downloads its own,
  at its first start.
- On CI the Mac and Linux builds start the server before the packages are there. It
  is then the pinned release, which takes Node and the standard library; elsewhere
  `setup_api.py` first asks which releases are approved, and that takes one of the
  packages (`builds_the_pinned_server` in `winzapp_tools/build_env.py`).
- **Windows** (`build.py`): the server is built and the bridge frozen beside the client,
  on CI only (a maintainer's machine also runs WinZapp and a screen reader), and the
  installer's payload and the portable zip are compressed at the same time.
- **Linux**: `pigz` writes the `.tar.gz` on every CPU. Python's own took 122 of
  the build's 261 s.
- The Linux tests start their X server with `-noreset`. wx opens the display once to
  see that it is there; Xvfb, left without a client, starts over, and GTK found nobody.
  Beside other tests that took long enough to happen (a crash on 2026-12-31).
- An artifact that is already compressed is uploaded with `compression-level: 0`.

## The tests

- The tests write their temporary files on the work folder's disk (`TEMP` and `TMP`
  name `runner.temp`). The disk Windows' own `TEMP` is on takes several times longer
  to commit a database: `test_message_page_query.py` went from 144 to 3 s, with its
  database filled once, and `test_global_settings_reconcile.py` from 71 to 18 s.
- A module that prepares something expensive in a module fixture carries an
  `xdist_group`. Without one its tests are spread over the workers, and each worker
  prepares it again.
- The suite is split into 6 shards: with 4 the longest took 118 s of pytest, with 6 it
  took 102 and 82 in the first two runs. Each ends its log with the seconds of every
  module, and `SHARD_SALT` in `tests/ci_shards.py` is chosen by them, so that no shard
  takes much longer than the others.
- A test that takes more than 180 seconds (`pytest.ini`) has the stack of every thread
  written out. CI ends its process there, so the log names it, and the other workers go
  on (tried 6 times; once they stood still until the job's own limit). A shard has 15
  minutes, where GitHub would give it 6 hours.
- The Mac layer tests run in two processes, beside the other checks of the app. As Intel
  processes on Apple Silicon the slower of the two took 28 to 42 s (6 builds), where one
  took 34 to 58 (12 builds, half of them over 49). Which files go in which is fixed by
  their names. Many of them install the Mac layer in their process for good, so what ran
  before a file matters: given to whichever process was free, one test failed.
- A test waits for the threads it starts, while its own stand-ins are in place. What one
  left running posts with `wx.CallAfter` runs in the next test that handles events, in
  the same process: a message of the pairing flow opened there and nobody closed it. It
  showed up when the split changed which modules share a worker.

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
the build itself) and 271 s on Apple Silicon.

On 2026-12-30 it took 958 s on Intel and 372 s on Apple Silicon. On Intel:
PyInstaller 323 s, the server 220 s, the macOS tests 66 s, compressing the app 57 s,
pip 53 s, Sparkle 34 s, one after the other. That is what the section above
overlaps.

## The Intel app of a pull request

It is built on an Apple Silicon machine, by processes Apple's Rosetta translates; `main`
and a run by hand use one of GitHub's Intel machines. The change of machine alone
gained nothing (824 s against 828). What the translation costs was measured on
2026-12-31, the same work as an Intel process and as the machine's own:

| Work | Translated | Native |
| --- | --- | --- |
| The first call of clang, and of the linker | 34.8 s, 18.5 s | 0.4 s, 0.2 s |
| Compiling PyAudio | 53.2 s | 6.1 s |
| Freezing the bridge with PyInstaller | 187.6 s | 62.8 s |
| The catalogues and PyInstaller, for the app | 256.2 s | 158.9 s |
| Signing the app | 7.7 s | 1.5 s |

So only what loads the app's own packages is an Intel process:

- `winzapp_tools/rosetta.py` runs PyInstaller itself natively and tells it that the
  machine is an Intel one. Its children, which import the packages, stay Intel. The
  app was compared with one frozen by an Intel PyInstaller: the same 1773 entries.
- `macos/intel_on_apple_silicon.sh` puts Apple's tools in the PATH as native
  processes, the compiler told to compile for Intel, and installs PortAudio or
  libmagic from Homebrew's own Intel packages, pinned by SHA-256. A second Homebrew
  took 39 to 100 s for the same two files.
- uv installs the app's packages (`winzapp_tools/app_packages.py`): 9.6 s against
  pip's 30.1 for Intel, 5.9 against 17.8 for Apple Silicon, the same versions. pip
  still does it on a machine without uv.
- An Apple Silicon Node, which stays out of the app, builds the server
  (`macos/server_runtime.py --build-with`), and npm is asked for the Intel packages
  (`npm_config_cpu`). Translated, the Intel Node broke down inside `npm install` in 1
  build of 11 on 2026-12-31 (`async hook stack has become corrupted`), never on one of
  GitHub's Intel machines. The server was compared, file by file, with the one an Intel
  machine builds. Two things differed: the order of the keys in `api/package.json`,
  which changes from run to run, and the bytecode npm's tools leave in the folder of the
  Node that runs them, which is no longer the app's. At the end the app's own Node loads
  the packages with compiled code, from the copy the app gets (`check_it_loads`): nothing
  else loads them with it, and npm can leave out in silence what sharp loads for its
  processor.
- Rosetta translates a library when an Intel process first loads it, and keeps the
  result: 20 s for PyAV's, 54 to 58 s for those of all the app's packages. PyInstaller
  loads every package it collects, so `translate_ahead()` in `macos/build_app.py` loads
  the largest beside the steps before it. Of four builds at the same time, the two with
  it took 233 and 256 s and the two without 296 and 320.
- It keeps the result for a file, not for a program: the app's Node takes 20 to 22 s the
  first time and 0.2 after it, and as long again as a copy in another folder.

On the same machine the job took 824 s before these. With them it took the 233 and 256
above when it found neonize already compiled. Compiling it too keeps the machine's three
processors busy, and less is gained: 347 and 345 s in the last two runs, 271 to 437 in the
seven that added all this piece by piece. The Intel dylib of `neonize-dll.yml` took 142 s
instead of 381. What the job waits for is PyInstaller.

**Compare only builds that ran at the same time.** GitHub's machines change more from one
hour to another than most commits do. On 2026-12-31 PyInstaller's analysis of the app
took 126 s at 06:30 UTC, and 174 and 189 s at 09:00 for the same commit. Beside those
two ran two of a commit with all but the last point above, also compiling neonize and
without the checks at the end: 135 and 162 s of analysis, but 300 and 353 s in all,
against 307 and 320. The older two had found PyInstaller's prepared files in the cache,
which is some 30 s of it.
