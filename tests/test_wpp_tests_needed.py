"""When CI runs the WPPConnect Server's Jest suite (.github/scripts/wpp_tests_needed.py)."""
import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location(
        "_wpp_tests_needed", ROOT / ".github" / "scripts" / "wpp_tests_needed.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
    ".github/workflows/ci.yml",
])
def test_a_change_to_what_the_server_is_made_of_runs_the_suite(script, path):
    assert script.needed(["README.md", path], script.setup_modules())


def test_a_change_to_anything_else_does_not(script):
    changed = ["client/main.py", "client/ui/conversations.py", "docs/adr/0001.md",
               "translations/pt-BR/LC_MESSAGES/winzapp.po", "neonize_bridge/server.py",
               "client/changelog_pt-BR.txt", "tests/test_database.py"]
    assert not script.needed(changed, script.setup_modules())


def test_no_answer_about_the_changes_runs_the_suite(script):
    assert script.needed(["", "\n"], set())


def test_every_watched_path_exists(script):
    """One that was renamed would silently stop counting."""
    assert [path for path in script.WATCHED if not (ROOT / path).exists()] == []


def test_an_import_inside_a_function_is_followed(script, tmp_path):
    (tmp_path / "client" / "core").mkdir(parents=True)
    (tmp_path / "setup_api.py").write_text("def f():\n    from core import one\n", encoding="utf-8")
    (tmp_path / "client" / "core" / "one.py").write_text("import core.two\n", encoding="utf-8")
    (tmp_path / "client" / "core" / "two.py").write_text("import os\n", encoding="utf-8")
    assert script.setup_modules(tmp_path) == {
        "setup_api.py", "client/core/one.py", "client/core/two.py"}


def test_the_suite_is_skipped_only_on_a_plain_no():
    """A decision job that failed leaves its answer empty: the suite runs."""
    jobs = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    condition = jobs["wppconnect-jest"]["if"]
    assert "!cancelled()" in condition
    assert "needs.wppconnect-changes.outputs.run != 'false'" in condition
