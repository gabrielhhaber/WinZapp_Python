"""The value a CI job's result is remembered by (.github/scripts/suite_inputs.py):
it changes with anything the job depends on, and only with that."""
import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location(
        "_suite_inputs", ROOT / ".github" / "scripts" / "suite_inputs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FILES = {
    "neonize_bridge/server.py": "from core import contract\n",
    "neonize_bridge/neonize_patches/whatsmeow/0001-a.patch": "patch\n",
    "native/lib.rs": "fn main() {}\n",
    "client/core/contract.py": "import core.deeper\n",
    "client/core/deeper.py": "X = 1\n",
    "client/api_patches/a.ts": "1\n",
    "client/ui/window.py": "1\n",
    "client/changelog_en-US.txt": "- one\n",
    "setup_api.py": "1\n",
    "macos/build_app.py": "1\n",
    "macos/intel_on_apple_silicon.sh": "1\n",
    "macos/tests/test_strings.py": "from tests.helper import x\n",
    "tests/helper.py": "1\n",
    "tests/test_a.py": "1\n",
    "docs/a.md": "1\n",
    ".python-version": "3.13\n",
    ".github/workflows/ci.yml": "1\n",
    ".github/workflows/neonize-dll.yml": "1\n",
    ".github/workflows/build-macos.yml": "1\n",
    ".github/workflows/release.yml": "1\n",
    ".github/scripts/suite_inputs.py": "1\n",
    ".github/scripts/suites_needed.py": "1\n",
    ".github/scripts/suite_passed.py": "1\n",
    ".github/scripts/suite_outside.py": "1\n",
    ".github/actions/suite-result/action.yml": "1\n",
}
ALL = {"neonize", "wppconnect", "neonize_dll", "mac_app"}


class _Repo:
    def __init__(self, folder):
        self.folder = folder

    def make(self):
        self.git("init", "-q")
        for name, value in (("user.name", "t"), ("user.email", "t@example.invalid"),
                            ("core.autocrlf", "false"), ("commit.gpgsign", "false")):
            self.git("config", name, value)
        for path, text in FILES.items():
            self.write(path, text)
        self.commit()

    def git(self, *command):
        subprocess.run(["git", *command], cwd=self.folder, check=True, capture_output=True)

    def write(self, path, text):
        target = self.folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "x")


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    folder = tmp_path_factory.mktemp("made")
    _Repo(folder).make()
    return folder


@pytest.fixture
def repo(made, tmp_path):
    shutil.copytree(made, tmp_path, dirs_exist_ok=True)
    return _Repo(tmp_path)


def _values(script, repo):
    return {name: script.inputs(name, repo.folder) for name in ALL}


def _changed(script, repo, change):
    before = _values(script, repo)
    change()
    repo.commit()
    after = _values(script, repo)
    return {name for name in ALL if before[name] != after[name]}


NEONIZE = {"neonize", "neonize_dll", "mac_app"}


@pytest.mark.parametrize("path, runs", [
    ("neonize_bridge/server.py", NEONIZE),
    ("neonize_bridge/neonize_patches/whatsmeow/0001-a.patch", NEONIZE),
    ("native/lib.rs", NEONIZE),
    ("client/core/deeper.py", NEONIZE),                 # through an import
    ("client/api_patches/a.ts", {"wppconnect", "mac_app"}),
    ("setup_api.py", {"wppconnect", "mac_app"}),
    ("client/ui/window.py", {"mac_app"}),
    ("client/changelog_en-US.txt", {"mac_app"}),
    ("macos/build_app.py", {"mac_app"}),
    ("macos/intel_on_apple_silicon.sh", {"mac_app", "neonize_dll"}),
    ("macos/tests/test_strings.py", {"mac_app"}),
    ("tests/helper.py", {"mac_app"}),                   # the Mac tests import it
    (".python-version", ALL),
    (".github/workflows/neonize-dll.yml", {"neonize_dll"}),
    (".github/workflows/build-macos.yml", {"mac_app"}),
    (".github/scripts/suite_inputs.py", ALL),
    (".github/scripts/suite_passed.py", ALL),
    (".github/scripts/suite_outside.py", ALL),
    (".github/actions/suite-result/action.yml", ALL),
    ("tests/test_a.py", set()),
    ("docs/a.md", set()),
    (".github/workflows/release.yml", set()),
])
def test_a_change_makes_exactly_these_run_again(script, repo, path, runs):
    assert _changed(script, repo, lambda: repo.write(path, FILES[path] + "# more\n")) == runs


@pytest.mark.parametrize("change", ["add", "delete", "rename"])
def test_files_that_come_and_go_count(script, repo, change):
    old, new = "neonize_bridge/neonize_patches/whatsmeow/0001-a.patch", "native/new.go"

    def apply():
        if change == "add":
            repo.write(new, "x\n")
        else:
            repo.git(*(["rm", "-q", old] if change == "delete" else ["mv", old, "native/0001-a.patch"]))
    assert _changed(script, repo, apply) == NEONIZE


def test_going_back_to_what_passed_is_the_same_value(script, repo):
    """A commit and its revert: nothing new to run."""
    first = _values(script, repo)
    repo.write("neonize_bridge/server.py", "broken\n")
    repo.commit()
    assert _values(script, repo) != first
    repo.write("neonize_bridge/server.py", FILES["neonize_bridge/server.py"])
    repo.commit()
    assert _values(script, repo) == first


def test_the_commit_counts_and_not_the_folder(script, repo):
    before = _values(script, repo)
    repo.write("neonize_bridge/server.py", FILES["neonize_bridge/server.py"] + "y = 1\n")
    repo.write("neonize_bridge/neonize_build/out.txt", "built\n")
    assert _values(script, repo) == before


def test_a_suite_that_depends_on_nothing_is_an_error(script, repo, monkeypatch):
    monkeypatch.setattr(script, "rule", lambda name, root: lambda path: False)
    with pytest.raises(SystemExit):
        script.inputs("neonize", repo.folder)


def test_every_file_the_gate_would_run_a_suite_for_is_in_its_value(script):
    """The two rules are one: suites_needed.py decides for both."""
    needed = script.suites_needed
    paths = [path for path, _ in script.tree(ROOT)]
    for name, suite in needed.SUITES.items():
        imported, depends = needed.reached(suite), script.rule(name, ROOT)
        assert [p for p in paths if needed.needed([p], suite, imported) and not depends(p)] == []
