"""What the workflows depend on, and that they say so.

A cache key made of a file that is not there gives every build the same key,
and two keys for one cache fill it twice and share nothing: both went unnoticed
for months, because a build with a useless cache is only slow."""
import fnmatch
import importlib.util
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.workflow_steps import flat_steps

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
#: The builds of the apps, which carry neonize's compiled library.
APPS = ("build-linux.yml", "build-macos.yml", "build-windows.yml")


def _tracked(pattern=None):
    command = ["git", "ls-files"] + (["--", f":(glob){pattern}"] if pattern else [])
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")[:-1]


def _load(path):
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def _path_filters():
    for path in WORKFLOWS:
        for event, settings in (_load(path).get("on") or {}).items():
            if isinstance(settings, dict) and settings.get("paths"):
                yield pytest.param(settings["paths"], id=f"{path.stem}-{event}")


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.stem)
def test_a_cache_key_is_made_of_files_that_exist(path):
    """The Windows build hashed client/api/package.json, which is cloned later."""
    keys = "\n".join(re.findall(r"^\s*key: (.*)$", path.read_text(encoding="utf-8"), re.M))
    for call in re.findall(r"hashFiles\(([^)]*)\)", keys):
        for pattern in re.findall(r"'([^']+)'", call):
            assert _tracked(pattern), f"{path.name}: nothing matches {pattern}"


@pytest.mark.parametrize("paths", list(_path_filters()))
def test_a_path_filter_names_paths_that_exist(paths):
    assert [p for p in paths if not _tracked(p.lstrip("!"))] == []


def test_every_job_that_compiles_neonize_shares_one_cache_per_system():
    """The Mac build had a key of its own that main never saved."""
    keys = set()
    for path in WORKFLOWS:
        workflow = _load(path)
        for job in workflow["jobs"].values():
            legs = ((job.get("strategy") or {}).get("matrix") or {}).get("include") or [{}]
            for step in flat_steps(job):
                if not str(step.get("uses", "")).startswith("actions/cache/restore@") \
                        or "go/pkg/mod" not in step["with"]["path"]:
                    continue
                for leg in legs:
                    key = step["with"]["key"].replace("${{ env.GO_VERSION }}",
                                                      workflow.get("env", {}).get("GO_VERSION", ""))
                    for name, value in leg.items():
                        key = key.replace("${{ matrix.%s }}" % name, value)
                    folders = step["with"]["path"]
                    arch = leg.get("go-arch") or leg.get("arch") or (
                        "linux" if "~/.cache/go-build" in folders else "windows")
                    keys.add((arch, folders, key))
    assert sorted(arch for arch, _, _ in keys) == ["amd64", "arm64", "linux", "windows"], keys
    assert not any("matrix." in key for _, _, key in keys)


def test_only_main_keeps_a_go_cache():
    """A pull request that changed patches left 25 copies nobody else could read,
    8 of the repository's 10 GB, and GitHub dropped main's caches for them."""
    kept = set()
    for path in WORKFLOWS:
        for name, job in _load(path)["jobs"].items():
            steps = [s for s in flat_steps(job) if "go/pkg/mod" in str((s.get("with") or {}).get("path"))]
            restores = [s for s in steps if s["uses"].startswith("actions/cache/restore@")]
            saves = [s for s in steps if s["uses"].startswith("actions/cache/save@")]
            assert len(steps) == len(restores) + len(saves), f"{path.name} {name}: actions/cache saves everywhere"
            for step in saves:
                # an app that found neonize compiled restored no Go cache
                compiled = "steps.neonize-build.outputs.cache-hit != 'true' && " * (path.name in APPS)
                assert step["if"] == ("${{ github.ref == 'refs/heads/main' && " + compiled +
                                      "steps.go-cache.outputs.cache-hit != 'true' }}")
                assert step["with"]["key"] == "${{ steps.go-cache.outputs.cache-primary-key }}"
                assert [(r["id"], r["with"]["path"]) for r in restores] == [("go-cache", step["with"]["path"])]
                kept.add((path.name, name))
    assert kept == {("neonize-dll.yml", "build"), ("neonize-dll.yml", "build-macos"),
                    ("build-windows.yml", "build"), ("build-linux.yml", "build"),
                    ("build-macos.yml", "build")}


def _app_steps(workflow):
    return flat_steps(_load(ROOT / ".github" / "workflows" / workflow)["jobs"]["build"])


@pytest.mark.parametrize("workflow", APPS)
def test_an_app_takes_the_neonize_main_compiled(workflow):
    """Its key holds everything the package is made of (neonize_bridge/neonize_reuse.py),
    so an entry with nearly the same name is never taken. main keeps what it had to
    compile, only when that is a build the next one may install."""
    steps = _app_steps(workflow)
    at = {step.get("id") or step.get("name"): index for index, step in enumerate(steps)}
    made_of, taken, go, keep = (steps[at[name]] for name in (
        "neonize", "neonize-build", "go-cache", "Keep the compiled neonize"))
    # Go's version and the C compiler's are in the answer: the ones of the build
    tools = [index for index, step in enumerate(steps) if "/setup-go@" in str(step.get("uses"))
             or re.search(r"ucrt64/bin\)|intel_on_apple_silicon", str(step.get("run")))]
    assert max(tools) < at["neonize"] < at["neonize-build"] < at["go-cache"]
    assert made_of["run"].startswith("python neonize_bridge/build_neonize.py inputs >>")
    assert taken["with"]["key"] == "neonize-built-${{ runner.os }}-${{ steps.neonize.outputs.inputs }}"
    assert "restore-keys" not in taken["with"]
    assert go["if"] == "${{ steps.neonize-build.outputs.cache-hit != 'true' }}"
    source = (ROOT / "neonize_bridge" / "neonize_reuse.py").read_text(encoding="utf-8")
    record = re.search(r'^RECORD = "(.+)"$', source, re.M)[1]
    dist = "neonize_bridge/neonize_build/dist/"
    assert taken["with"]["path"].split() == [
        dist + name for name in ("neonize", "BUILD_INFO.json", "SHA256SUMS.txt", record)]
    assert keep["with"] == {"path": taken["with"]["path"],
                            "key": "${{ steps.neonize-build.outputs.cache-primary-key }}"}
    assert keep["if"] == ("${{ github.ref == 'refs/heads/main' && "
                          "steps.neonize-build.outputs.cache-hit != 'true' && "
                          f"hashFiles('{dist}{record}') != '' }}}}")


def test_a_stable_release_compiles_its_own_neonize():
    """In its own run, from the sources (docs/traps/release-integrity.md)."""
    asked = {path.name: (job.get("with") or {}).get("compile-neonize", "false")
             for path in WORKFLOWS for job in _load(path)["jobs"].values()
             if job.get("uses") == "./.github/workflows/build-windows.yml"}
    assert asked == {"release.yml": "true", "alpha-release.yml": "false", "test-build.yml": "false"}
    steps = {step.get("id"): step for step in _app_steps("build-windows.yml")}
    assert steps["neonize"]["if"] == steps["neonize-build"]["if"] == "${{ !inputs.compile-neonize }}"


def test_nobody_elses_code_runs_with_the_caches_of_main():
    """These start on main for a pull request of anybody: what they run could leave
    main's builds a neonize of its own (docs/traps/release-integrity.md)."""
    for path in WORKFLOWS:
        workflow = _load(path)
        events = workflow.get("on", workflow.get(True))
        assert not {"pull_request_target", "issue_comment", "workflow_run"} & set(events), path.name


def test_the_x_server_of_the_tests_does_not_start_over():
    runs = [str(step.get("run")) for path in WORKFLOWS for job in _load(path)["jobs"].values()
            for step in flat_steps(job) if "xvfb-run" in str(step.get("run"))]
    assert runs and all(" -noreset" in run for run in runs)


def test_the_windows_build_sets_up_the_server_without_a_chrome():
    """build.py runs setup_api.py beside PyInstaller: npm would fetch 680 MB nobody ships."""
    steps = _app_steps("build-windows.yml")
    build, = [step for step in steps if step.get("run") == "uv run python build.py"]
    assert build["env"]["PUPPETEER_SKIP_DOWNLOAD"] == "1"
    assert not [step for step in steps if "setup_api.py" in step.get("run", "")]


@pytest.mark.parametrize("workflow", ["build-linux.yml", "build-macos.yml"])
def test_main_saves_the_caches_the_pull_requests_restore(workflow):
    """A pull request reads its own caches and main's, never another one's."""
    on = _load(ROOT / ".github" / "workflows" / workflow)["on"]
    assert on["push"]["branches"] == ["main"]
    assert on["push"]["paths"] == on["pull_request"]["paths"]


def _jobs():
    for path in WORKFLOWS:
        for name, job in _load(path)["jobs"].items():
            yield pytest.param(job, id=f"{path.stem}-{name}")


@pytest.mark.parametrize("job", list(_jobs()))
def test_a_step_asks_nothing_of_the_ones_that_run_beside_it(job):
    """What a step of a `parallel` group puts out, or adds to the environment, is there
    for the steps after the group: beside it the answer is empty and nothing fails."""
    for group in [step["parallel"] for step in job.get("steps") or [] if "parallel" in step]:
        text = yaml.safe_dump(group)
        assert [step["id"] for step in group if "id" in step and f"steps.{step['id']}." in text] == []
        assert len(group) <= 10, "GitHub runs ten at a time"
        installed = {tool for step in group for tool in ("python", "go", "uv")
                     if re.search(rf"/setup-{tool}@", str(step.get("uses", "")))}
        used = {word for step in group for word in re.findall(r"^\s*(python|go|uv)\s", step.get("run", ""), re.M)}
        assert not installed & used


@pytest.mark.parametrize("job", list(_jobs()))
def test_a_key_is_hashed_before_anything_runs_beside_it(job):
    """GitHub starts the steps of a `parallel` group one by one. While the programs of the
    earlier ones start, hashFiles sometimes comes back empty on Windows: node_modules was
    saved under a name without its hash, the one of every later empty answer."""
    for group in [step["parallel"] for step in job.get("steps") or [] if "parallel" in step]:
        assert [step.get("name") for step in group[1:] if "hashFiles(" in str(step)] == []


@pytest.mark.parametrize("job", list(_jobs()))
def test_a_job_that_tests_or_builds_has_a_limit(job):
    """One that stands still keeps its machine for GitHub's own limit, 6 hours."""
    runs = "\n".join(step.get("run", "") for step in flat_steps(job))
    if re.search(r"pytest|cargo |go test|npm |npx |setup_api|build\w*\.py", runs):
        assert int(job["timeout-minutes"]) <= 60


def test_the_mac_build_caches_where_its_scripts_write():
    """A cache of a folder nobody fills is only slow, and nothing else says so."""
    steps = flat_steps(_load(ROOT / ".github" / "workflows" / "build-macos.yml")["jobs"]["build"])
    cache, = [s for s in steps if s.get("name") == "Python package caches"]
    keep, = [s for s in steps if s.get("name") == "Keep the Python package caches"]
    assert keep["with"]["path"] == cache["with"]["path"]
    assert keep["if"].startswith("${{ github.ref == 'refs/heads/main' &&")
    folders = cache["with"]["path"].split("\n")
    # pip's own wheels would hide a PyAudio that no longer compiles
    assert "~/Library/Caches/pip" not in folders
    freeze = (ROOT / "winzapp_tools" / "bridge_freeze.py").read_text(encoding="utf-8")
    assert "macos/build/bridge-pyinstaller" in folders and '"bridge-pyinstaller"' in freeze
    assert "restore-keys" not in cache["with"]
    # So would uv's, which its action keeps unless told not to.
    uv, = [s for s in steps if str(s.get("uses", "")).startswith("astral-sh/setup-uv@")]
    assert uv["with"]["enable-cache"] == "false"


@pytest.mark.parametrize("workflow, scripts", [
    # macos/ is whole in the filter. What build_app.py runs outside it is followed from
    # each script, not from build_app.py, which reaches the client itself through
    # winzapp_mac: a client change starts no Mac on purpose.
    ("build-macos.yml", (
        "setup_api.py", "winzapp_tools/translations.py", "winzapp_tools/bridge_build.py",
        "winzapp_tools/background_command.py", "winzapp_tools/app_packages.py",
        "client/core/api_dependencies.py")),        # runtime_prune.py loads it by path
    ("neonize-dll.yml", ("neonize_bridge/build_neonize.py",)),
])
def test_a_change_to_what_a_build_runs_starts_it(workflow, scripts):
    spec = importlib.util.spec_from_file_location(
        "_suites_needed", ROOT / ".github" / "scripts" / "suites_needed.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    run = script.modules(script.Suite((), scripts))
    for event in ("pull_request", "push"):
        filters = _load(ROOT / ".github" / "workflows" / workflow)["on"][event]["paths"]
        covered = {path for pattern in filters if not pattern.startswith("!") for path in _tracked(pattern)}
        assert sorted(run - covered) == [], event


def _steps(job, action):
    return [step for step in flat_steps(job) if str(step.get("uses", "")).startswith(action)]


def _legs(job):
    """The strings of *job* with each leg of its matrix filled in, in a pull request."""
    for leg in ((job.get("strategy") or {}).get("matrix") or {}).get("include") or [{}]:
        def fill(text, leg=leg):
            for name, value in leg.items():
                text = text.replace("${{ matrix.%s }}" % name, value)
            return re.sub(r"\$\{\{ github\.event_name == 'pull_request' && '([^']*)' \|\| '[^']*' \}\}",
                          r"\1", text)
        yield fill


RESULT = "./.github/actions/suite-result"

#: (workflow, the output that skips the job, the job, the output with its inputs)
REUSED = [("ci.yml", "neonize", "neonize-bridge", "neonize_inputs"),
          ("ci.yml", "neonize", "neonize-native", "neonize_inputs"),
          ("ci.yml", "wppconnect", "wppconnect-jest", "wppconnect_inputs"),
          ("neonize-dll.yml", "windows", "build", "inputs"),
          ("neonize-dll.yml", "macos", "build-macos", "inputs"),
          ("build-macos.yml", "app", "build", "inputs")]


@pytest.mark.parametrize("workflow, output, name, inputs", REUSED,
                         ids=[f"{w}-{n}" for w, _, n, _ in REUSED])
def test_a_job_is_repeated_unless_it_passed_with_these_inputs(workflow, output, name, inputs):
    jobs = _load(ROOT / ".github" / "workflows" / workflow)["jobs"]
    job, changes = jobs[name], jobs["changes"]
    assert job["needs"] == "changes"
    # suite_passed.py takes a run that succeeded for one without a failed job in it.
    assert "continue-on-error" not in job
    # In doubt it runs: only a plain "false" skips it, also after a failed `changes`.
    assert job["if"].startswith("${{ !cancelled() && needs.changes.outputs.%s != 'false'" % output)

    # The pass is the very last step, under the name and value `changes` looks up,
    # one lookup per leg.
    record, = _steps(job, RESULT)
    assert job["steps"][-1] is record and "if" not in record
    assert record["with"] == {"record": "passed", "name": record["with"]["name"],
                              "value": "${{ needs.changes.outputs.%s }}" % inputs}
    lookups = {step["with"]["name"]: step for step in _steps(changes, RESULT)}
    answer = changes["outputs"][output]
    legs = [(fill(record["with"]["name"]), fill(job["name"])) for fill in _legs(job)]
    # The system `images` asked about is the one the leg runs on.
    images = jobs["images"]
    asked = {fill(images["runs-on"]): fill("${{ matrix.system }}") for fill in _legs(images)}
    if "strategy" not in images:
        asked = dict.fromkeys(asked, *images["outputs"])
    assert sorted(asked.values()) == sorted(images["outputs"])
    systems = {fill(record["with"]["name"]): asked[fill(job["runs-on"])] for fill in _legs(job)}
    # Both halves or nothing: files alone would reuse a pass earned with other versions.
    halves = re.fullmatch(r"\$\{\{ (\S+_inputs) && (\S+_outside) && "
                          r"format\('\{0\}-\{1\}', (\S+), (\S+)\) \|\| '' \}\}", changes["outputs"][inputs])
    assert halves.group(1, 2) == halves.group(3, 4)
    assert halves[1].rpartition(".")[2][:-7] == halves[2].rpartition(".")[2][:-8]
    for leg, shown in legs:
        look = lookups[leg]
        # The name GitHub's history knows the job by: another one confirms nothing.
        image = "${{ needs.images.outputs.%s }}" % systems[leg]
        assert look["with"] == {"name": leg, "value": changes["outputs"][inputs],
                                "image": image, "job": shown, "workflow": workflow}
        assert look["if"] == "${{ env.MAY_REUSE == 'true' }}"
        assert f"steps.{look['id']}.outputs.passed != 'true'" in answer
    # Every leg has to have passed, of every job the output skips.
    if workflow == "ci.yml":
        assert answer.startswith("${{ steps.decide.outputs.%s != 'false' && " % output)
        assert answer.count("(") == answer.count("||")
    skipped = [row for row in REUSED if row[:2] == (workflow, output)]
    assert answer.count("||") == len(skipped) * len(legs) - 1


def test_the_bridge_has_one_verdict_under_the_name_the_ruleset_requires():
    """Its two halves run side by side. A half that failed or was cancelled is a red
    verdict, and one with nothing to say skips it (which GitHub counts as passed)."""
    jobs = _load(ROOT / ".github" / "workflows" / "ci.yml")["jobs"]
    halves = [job for w, output, job, _ in REUSED if (w, output) == ("ci.yml", "neonize")]
    verdict, = [job for job in jobs.values() if job["name"] == "Neonize bridge tests"]
    assert verdict["needs"] == ["changes", *halves]
    assert verdict["if"] == "${{ always() && needs.changes.outputs.neonize != 'false' }}"
    results = " ".join("${{ needs.%s.result }}" % half for half in halves)
    assert [step["run"] for step in verdict["steps"]] == [
        f'test "{results}" = "{" ".join("success" for _ in halves)}"']


def test_what_the_dll_build_leaves_to_ci_is_what_ci_runs():
    """In a pull request to main the two workflows build the same DLL at the same
    time. Only what ci.yml runs too is left out, and only there."""
    flows = {name: _load(ROOT / ".github" / "workflows" / name) for name in ("ci.yml", "neonize-dll.yml")}
    assert flows["ci.yml"]["on"] == {"pull_request": {"branches": ["main"]}}
    ci = [step for job in ("neonize-bridge", "neonize-native") for step in flat_steps(flows["ci.yml"]["jobs"][job])]
    left = [step for step in flat_steps(flows["neonize-dll.yml"]["jobs"]["build"]) if "github.base_ref" in step.get("if", "")]
    assert {step["if"] for step in left} == {"${{ github.event_name != 'pull_request' || github.base_ref != 'main' }}"}
    commands = [step["run"] for step in left]
    assert len(commands) == 4 and [run for run in commands if run not in [step.get("run") for step in ci]] == []


def test_a_record_alone_never_skips_a_job():
    """The cache says that these inputs passed; only GitHub's history says that
    nothing went wrong since (suite_passed.py)."""
    action = _load(ROOT / ".github" / "actions" / "suite-result" / "action.yml")
    look, = _steps(action["runs"], "actions/cache/restore@")
    keep, = _steps(action["runs"], "actions/cache/save@")
    confirm, = [step for step in action["runs"]["steps"] if step.get("id") == "confirm"]
    assert action["outputs"]["passed"]["value"] == "${{ steps.confirm.outputs.passed }}"
    assert 'suite_passed.py "$RECORD" "$JOB" "$WORKFLOW"' in confirm["run"]
    assert confirm["env"]["RECORD"] == "${{ steps.%s.outputs.cache-matched-key }}" % look["id"]
    prefix = "suite-${{ inputs.name }}-${{ inputs.value }}-${{ %s }}-"
    # The prefix ends after the whole value. The exact key must not exist, or it
    # would win over a newer record.
    assert look["with"]["restore-keys"] == prefix % "inputs.image"
    assert look["with"]["key"] == prefix % "inputs.image" + "look"
    assert keep["with"]["key"] == (
        prefix % "steps.write.outputs.image" + "${{ github.run_id }}-${{ github.run_attempt }}-${{ inputs.record }}")
    # Same path and flag, or one system never finds what another one saved.
    for option in ("path", "enableCrossOsArchive"):
        assert look["with"][option] == keep["with"][option]
    # Without a value or an image nothing is looked up or recorded: every such job
    # would share it.
    write, = [step for step in action["runs"]["steps"] if step.get("id") == "write"]
    assert all("inputs.value != ''" in step["if"] for step in (look, write))
    assert "inputs.image != ''" in look["if"]
    assert keep["if"] == "${{ steps.write.outputs.image != '' }}"


@pytest.mark.parametrize("workflow", ["ci.yml", "neonize-dll.yml", "build-macos.yml"])
def test_who_may_reuse_a_result(workflow):
    changes = _load(ROOT / ".github" / "workflows" / workflow)["jobs"]["changes"]
    may = changes["env"]["MAY_REUSE"]
    for condition in ("github.event_name == 'pull_request'", "github.run_attempt == 1",
                      "github.event.pull_request.head.repo.full_name == github.repository"):
        assert condition in may
    assert "||" not in may
    assert changes["permissions"] == {"contents": "read", "actions": "read"}
    # A skipped job would skip what needs the jobs after it (the draft release); one
    # that failed must not skip this one.
    assert changes["if"] == "${{ !cancelled() }}" and changes["needs"] == "images"
    images = _load(ROOT / ".github" / "workflows" / workflow)["jobs"]["images"]
    assert "if" not in images and "needs" not in images
    # Nor may a Mac runner that failed to answer hold the Windows release.
    assert images["continue-on-error"] == "true"


def test_a_pull_request_builds_for_intel_macs_in_intel_processes():
    """On Apple Silicon machines, which are faster than GitHub's Intel ones. Python
    builds for the processor it runs as, so one step with a shell of its own, or Go
    without its GOARCH, would test what the other leg already does."""
    script = "macos/intel_on_apple_silicon.sh"
    pinned = re.findall(r"^    (\w+)\) version=[\d.]+ sha=[0-9a-f]{64} ;;$",
                        (ROOT / script).read_text(encoding="utf-8"), re.M)
    for workflow, name, process, go in (("build-macos.yml", "build", "arch", "go-arch"),
                                        ("neonize-dll.yml", "build-macos", "process", "arch")):
        job = _load(ROOT / ".github" / "workflows" / workflow)["jobs"][name]
        assert {(leg[process], leg[go]): leg["runner"] for leg in job["strategy"]["matrix"]["include"]} == {
            ("arm64", "arm64"): "macos-15",
            ("x86_64", "amd64"): "${{ github.event_name == 'pull_request' && 'macos-15' || 'macos-15-intel' }}"}
        assert job["defaults"]["run"]["shell"].startswith("arch -${{ matrix.%s }} /bin/bash " % process)
        steps = flat_steps(job)
        assert [step for step in steps if "shell" in step] == []
        assert [step["env"].get("GOARCH") for step in steps if "go test" in step.get("run", "")] == (
            ["${{ matrix.%s }}" % go] if name == "build-macos" else [])
        # The image's Homebrew installs what an Intel process cannot load: there the
        # script does, the same libraries, itself a native process.
        homebrew, = [step for step in steps if "brew install" in step.get("run", "")]
        instead, = [step for step in steps if script in step.get("run", "")]
        libraries = homebrew["run"].removeprefix("brew install ")
        assert instead["run"] == f"arch -arm64 bash {script} {libraries}"
        assert set(libraries.split()) <= set(pinned)
        intel, = [leg["arch"] for leg in job["strategy"]["matrix"]["include"] if leg[process] == "x86_64"]
        assert instead["if"] == "${{ matrix.arch == '%s' && runner.arch == 'ARM64' }}" % intel
        assert homebrew["if"] == "${{ matrix.arch != '%s' || runner.arch != 'ARM64' }}" % intel


def test_every_file_of_the_mac_tests_runs_in_one_of_the_two_halves():
    build = _load(ROOT / ".github" / "workflows" / "build-macos.yml")["jobs"]["build"]
    left_out = [re.search(r"--ignore-glob='([^']+)'", step["run"])[1] for step in flat_steps(build)
                if "pytest macos/tests" in step.get("run", "")]
    halves = [[path for path in _tracked("macos/tests/test_*.py") if not fnmatch.fnmatchcase(path, glob)]
              for glob in left_out]
    assert len(halves) == 2 and all(halves)
    assert sorted(halves[0] + halves[1]) == sorted(_tracked("macos/tests/test_*.py"))


def test_what_the_mac_tests_borrow_from_this_suite_starts_and_repeats_them():
    """macos/tests imports modules of tests/, which the app itself is not made
    of: left out, a change to one skipped the only tests it could break there."""
    spec = importlib.util.spec_from_file_location(
        "_suite_inputs", ROOT / ".github" / "scripts" / "suite_inputs.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    run = script.suites_needed.modules(script.MAC_TESTS)
    borrowed = {path for path in run if path.startswith(script.NOT_IN_THE_MAC_APP)}
    assert "tests/locales.py" in borrowed
    depends = script.rule("mac_app", ROOT)
    assert sorted(path for path in run if not depends(path)) == []
    filters = _load(ROOT / ".github" / "workflows" / "build-macos.yml")["on"]["pull_request"]["paths"]
    assert sorted(borrowed - set(filters)) == []


@pytest.mark.parametrize("workflow", ["alpha-release.yml", "release.yml"])
def test_nothing_is_published_unless_the_suite_passed(workflow):
    """The build runs beside the suite; only this keeps a red one from users."""
    jobs = _load(ROOT / ".github" / "workflows" / workflow)["jobs"]
    assert {"test", "build"} <= set(jobs["publish"]["needs"])
    assert "if" not in jobs["publish"], "an `if` could run it after a failed `test`"
    writers = [name for name, job in jobs.items() if "write" in str(job.get("permissions", ""))]
    assert writers == ["publish"]
