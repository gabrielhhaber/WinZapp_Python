"""When CI runs the WPPConnect Server's Jest suite and the Neonize bridge's
build and tests (.github/scripts/suites_needed.py)."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "suites_needed.py"

# One worker follows the imports of each suite; spread out, each of them would.
pytestmark = pytest.mark.xdist_group("suites_needed")


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("_suites_needed", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def reached(script):
    return {name: script.reached(suite) for name, suite in script.SUITES.items()}


def _needed(script, reached, name, changed):
    return script.needed(changed, script.SUITES[name], reached[name])


@pytest.mark.parametrize("path", [
    "client/api_patches/src/util/functions.ts",
    "client/api_patches/src/tests/controller/stickersController.test.ts",
    "client/api_patches/package.json",
    "client/wpp_minimum_version.txt",
    "client/node_download_config.py",
    "setup_api.py",
    "client/core/wppconnect_host_layer_patch.py",
    "client/core/wa_version_dependencies.py",
    "client/core/npm_environment.py",
    "uv.lock",
    ".python-version",
    ".github/workflows/ci.yml",
])
def test_a_change_to_what_the_server_is_made_of_runs_its_suite(script, reached, path):
    assert _needed(script, reached, "wppconnect", ["README.md", path])


@pytest.mark.parametrize("path", [
    "neonize_bridge/server.py",
    "neonize_bridge/test_server_events.py",
    "neonize_bridge/neonize_patches/whatsmeow/0010-anything.patch",
    "neonize_bridge/neonize_upstream.json",
    "neonize_bridge/build_neonize.py",
    "neonize_bridge/requirements.lock",
    "neonize_bridge/pytest.ini",
    "native/call_neteq/src/lib.rs",
    "native/call_neteq/Cargo.lock",
    "native/something_new/lib.go",
    "client/core/commerce.py",              # both ends of a contract
    "client/core/reply_failure.py",         # loaded by its path
    "client/core/whatsapp_privacy.py",
    "client/core/api_client.py",            # only through commerce.py
    "client/core/__init__.py",
    "client/lib/ffmpeg.exe",
    "requirements-dev.txt",
    ".python-version",
    ".gitattributes",                       # the patches are applied byte for byte
    ".github/workflows/ci.yml",
    ".github/scripts/suites_needed.py",
])
def test_a_change_to_what_the_bridge_is_made_of_runs_its_suite(script, reached, path):
    assert _needed(script, reached, "neonize", ["README.md", path])


def test_a_change_to_anything_else_runs_neither(script, reached):
    changed = ["client/main.py", "client/ui/conversations.py", "docs/adr/0001.md",
               "translations/pt-BR/LC_MESSAGES/winzapp.po", "macos/build_app.py",
               "client/changelog_pt-BR.txt", "tests/test_database.py"]
    for name in script.SUITES:
        assert not _needed(script, reached, name, changed), name


def test_a_change_to_one_engine_does_not_run_the_other(script, reached):
    assert not _needed(script, reached, "wppconnect", ["neonize_bridge/server.py"])
    assert not _needed(script, reached, "neonize", ["client/api_patches/start.js"])


def test_no_answer_about_the_changes_runs_both(script, reached):
    for name in script.SUITES:
        assert _needed(script, reached, name, ["", "\n"]), name


def test_every_watched_path_exists(script):
    """One that was renamed would silently stop counting."""
    for name, suite in script.SUITES.items():
        assert [p for p in script.ALWAYS + suite.watched if not (ROOT / p).exists()] == [], name
        assert [e for e in suite.entries if not list(ROOT.glob(e))] == [], name


def test_an_import_inside_a_function_is_followed(script, tmp_path):
    (tmp_path / "client" / "core").mkdir(parents=True)
    (tmp_path / "bridge").mkdir()
    (tmp_path / "bridge" / "a.py").write_text("def f():\n    from core import one\n", encoding="utf-8")
    (tmp_path / "bridge" / "b.py").write_text("import a\n", encoding="utf-8")
    (tmp_path / "client" / "core" / "one.py").write_text("from core.two import x\n", encoding="utf-8")
    (tmp_path / "client" / "core" / "two.py").write_text("import os\n", encoding="utf-8")
    assert script.modules(script.Suite((), ("bridge/b.py",)), tmp_path) == {
        "bridge/a.py", "bridge/b.py", "client/core/one.py", "client/core/two.py"}


def test_a_module_that_was_deleted_or_renamed_still_counts(script, tmp_path):
    """The checkout is the merged tree: the old path has no file there, and the
    suite is about to fail to import it."""
    core = tmp_path / "client" / "core"
    core.mkdir(parents=True)
    (tmp_path / "bridge").mkdir()
    (tmp_path / "bridge" / "a.py").write_text("from core import one\nimport core.gone\n", encoding="utf-8")
    (core / "one.py").write_text("from core.renamed import x\n", encoding="utf-8")
    suite = script.Suite((), ("bridge/a.py", "client/core/by_path.py"))
    paths = script.reached(suite, tmp_path)
    for path in ("client/core/gone.py", "client/core/renamed.py", "client/core/by_path.py"):
        assert script.needed([path], suite, paths), path
    assert not script.needed(["client/core/other.py"], suite, paths)
    assert script.modules(suite, tmp_path) == {"bridge/a.py", "client/core/one.py"}


def test_a_relative_import_is_followed(script, tmp_path):
    package = tmp_path / "client" / "core" / "parts"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("from .one import x\n", encoding="utf-8")
    (package / "one.py").write_text("from . import two\nfrom ..beside import y\n", encoding="utf-8")
    (package / "two.py").write_text("", encoding="utf-8")
    (tmp_path / "client" / "core" / "beside.py").write_text("", encoding="utf-8")
    (tmp_path / "a.py").write_text("import core.parts\n", encoding="utf-8")
    assert script.modules(script.Suite((), ("a.py",)), tmp_path) == {
        "a.py", "client/core/beside.py", "client/core/parts/__init__.py",
        "client/core/parts/one.py", "client/core/parts/two.py"}


def test_it_answers_for_both_suites_under_the_names_ci_reads():
    run = subprocess.run([sys.executable, str(SCRIPT)], input="neonize_bridge/server.py\n",
                         capture_output=True, text=True, check=True)
    assert run.stdout.split() == ["wppconnect=false", "neonize=true"]


@pytest.mark.parametrize("job, output, passed", [
    ("wppconnect-jest", "wppconnect", "steps.wppconnect_passed.outputs.passed != 'true'"),
    *((job, "neonize", "(steps.neonize_passed.outputs.passed != 'true' || "
                       "steps.neonize_native_passed.outputs.passed != 'true')")
      for job in ("neonize-bridge", "neonize-native"))])
def test_a_suite_is_skipped_only_on_a_plain_no(job, output, passed):
    """A decision job that failed leaves its answers empty: the suite runs. The
    second reason to skip, the same inputs already passed, is
    tests/test_workflow_inputs.py's."""
    jobs = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    assert jobs["changes"]["outputs"][output] == (
        "${{ steps.decide.outputs.%s != 'false' && %s }}" % (output, passed))
    assert jobs[job]["needs"] == "changes"
    assert "!cancelled()" in jobs[job]["if"]
    assert f"needs.changes.outputs.{output} != 'false'" in jobs[job]["if"]
