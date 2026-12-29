"""What a CI job uses that no file here pins (.github/scripts/suite_outside.py)."""
import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _script(name):
    spec = importlib.util.spec_from_file_location(
        "_" + name, ROOT / ".github" / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script():
    return _script("suite_outside")


def _manifest(*versions):
    return lambda url: [{"version": version, "stable": "-" not in version} for version in versions]


@pytest.mark.parametrize("series, expected", [("1.27.x", "go@1.27.10"), ("1.2", "go@1.2.9")])
def test_the_newest_of_a_series_is_found_by_number(script, series, expected):
    found = script.newest("go", series, _manifest("1.28.1", "1.27.9", "1.27.10", "1.27.11-rc1", "1.2.9"))
    assert found == [expected]


def test_a_series_nobody_publishes_is_not_an_answer(script):
    with pytest.raises(LookupError):
        script.newest("go", "1.99.x", _manifest("1.27.1"))


def test_a_formula_counts_with_what_it_needs_and_with_its_rebuilds(script):
    def formula(url):
        name = url.rpartition("/")[2].removesuffix(".json")
        return {"versions": {"stable": "2.0"}, "revision": 1, "bottle": {"stable": {"rebuild": 3}},
                "dependencies": ["base"] if name == "top" else []}
    assert script.brew("top", formula) == ["brew:top@2.0_1.3", "brew:base@2.0_1.3"]


def test_every_npm_package_counts_except_the_catalogue(script):
    lock = {"packages": {
        "": {"version": "1.0.0"},
        "node_modules/a": {"version": "1.0.0"},
        "node_modules/b/node_modules/@scope/a": {"version": "2.0.0"},
        "node_modules/@wppconnect/wa-version": {"version": "1.5.1"},
        "node_modules/@wppconnect/wa-js": {"version": "4.8.6"}}}
    assert sorted(script.locked(lock)) == [
        "npm:@scope/a@2.0.0", "npm:@wppconnect/wa-js@4.8.6", "npm:a@1.0.0"]


def test_where_npm_places_a_package_does_not_count(script):
    one = script.locked({"packages": {"node_modules/a": {"version": "1"}}})
    other = script.locked({"packages": {"node_modules/b/node_modules/a": {"version": "1"},
                                        "node_modules/a": {"version": "1"}}})
    assert script.value(one) == script.value(other) != script.value([*one, "npm:b@1"])


def _answers(script, monkeypatch, capsys, names, sources):
    monkeypatch.setattr(script, "OUTSIDE", sources)
    script.main(names)
    out = capsys.readouterr().out
    return dict(line.split("=") for line in out.splitlines())


def test_one_unanswered_question_leaves_only_its_jobs_without_a_value(script, monkeypatch, capsys):
    """Without a value a job runs and records nothing."""
    def down():
        raise OSError("down")

    def noisy():
        print("setup_api talks")            # must not reach $GITHUB_OUTPUT
        return ["x@1"]
    found = _answers(script, monkeypatch, capsys, ["a", "b"], {"a": (noisy, down), "b": (noisy,)})
    assert found == {"b_outside": script.value(["x@1"])}


def test_a_new_version_is_a_new_value_and_the_order_is_none(script):
    assert script.value(["a@1", "b@1"]) == script.value(["b@1", "a@1", "a@1"])
    assert script.value(["a@1", "b@1"]) != script.value(["a@1", "b@2"])


def test_the_server_is_resolved_as_setup_api_installs_it(script, monkeypatch):
    """Its rule for the tag and for package.json, not a second one."""
    import setup_api
    commands = []

    def run(command, folder=None):
        commands.append(command)
        if command[0] == "git":
            Path(command[-1], "package.json").write_text('{"dependencies": {}}', encoding="utf-8")
        else:
            assert '"@wppconnect/wa-js"' in Path(folder, "package.json").read_text(encoding="utf-8")
            Path(folder, "package-lock.json").write_text(
                '{"packages": {"node_modules/a": {"version": "1"}}}', encoding="utf-8")
    monkeypatch.setattr(script, "_run", run)
    monkeypatch.setattr(script.shutil, "which", lambda name: name)
    monkeypatch.setattr(setup_api, "CLIENT_API_DIR", setup_api.CLIENT_API_DIR)
    assert script.server_packages() == ["npm:a@1"]
    clone, npm = commands
    assert clone[clone.index("--branch") + 1] == setup_api.tag_to_install(
        setup_api.homologated_wpp_tag(str(ROOT / "client" / "wpp_minimum_version.txt")))
    flags = set(re.findall(r'\[npm_bin, "install", (.+?)\]', (ROOT / "setup_api.py").read_text(
        encoding="utf-8"))[0].replace('"', "").split(", "))
    assert flags <= set(npm)


def test_every_job_that_can_be_reused_has_its_outside(script):
    inputs = _script("suite_inputs")
    assert set(script.OUTSIDE) == set(inputs.suites_needed.SUITES) | set(inputs.WORKFLOW)


@pytest.mark.parametrize("workflow, name", [("neonize-dll.yml", "neonize_dll"),
                                            ("build-macos.yml", "mac_app"), ("ci.yml", "neonize")])
def test_what_homebrew_installs_is_counted(script, monkeypatch, workflow, name):
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    installed = {formula for line in re.findall(r"brew install ([\w@ -]+)", text) for formula in line.split()}
    asked = set()
    monkeypatch.setattr(script, "brew", lambda formula: asked.add(formula) or [])
    for source in script.OUTSIDE[name]:
        if source.__name__ == "<lambda>":
            source()
    assert asked == installed


@pytest.mark.parametrize("workflow", ["ci.yml", "neonize-dll.yml", "build-macos.yml"])
def test_the_series_asked_about_are_the_ones_installed(workflow):
    settings = yaml.load((WORKFLOWS / workflow).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert {"GO_VERSION", "PYTHON_VERSION"} <= set(settings["env"])
    for job in settings["jobs"].values():
        for step in job.get("steps") or []:
            for tool in ("go", "python"):
                if str(step.get("uses", "")).startswith(f"actions/setup-{tool}@"):
                    assert step["with"][f"{tool}-version"] == "${{ env.%s_VERSION }}" % tool.upper()
