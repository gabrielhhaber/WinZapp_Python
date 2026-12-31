"""A package `main` compiled is installed instead of compiled again, only when
nothing it is made of changed and it arrived whole (neonize_reuse.py)."""
import sys
from types import SimpleNamespace

import pytest

import build_neonize as bn
import build_neteq
import neonize_platform as platforms
import neonize_reuse as reuse

LINUX = platforms.Target("linux", "amd64")
TOOLS = {"go": "go1.27.5", "gcc": "gcc (Ubuntu 13.3.0) 13.3.0", "clang": "clang version 20.1.8"}


def _inputs(target=LINUX, tools=TOOLS, environ=None, system="glibc 2.39"):
    return reuse.inputs(target, ask=lambda name, *_: tools[name], environ=environ or {},
                        system=lambda: system)


@pytest.mark.parametrize("change", [
    {"target": platforms.Target("linux", "arm64")},
    {"tools": {**TOOLS, "go": "go1.27.6"}},
    {"tools": {**TOOLS, "gcc": "gcc (Ubuntu 14.2.0) 14.2.0"}},
    {"environ": {"CC": "clang"}},
    {"environ": {"CGO_CFLAGS": "-O1"}},
    {"system": "glibc 2.41"},
], ids=["processor", "Go", "compiler", "CC", "setting", "system"])
def test_another_tool_system_or_setting_is_another_build(change):
    assert _inputs(**change) != _inputs()


def test_what_the_build_does_not_read_changes_nothing():
    assert _inputs(environ={"HOME": "/elsewhere"}) == _inputs()


def test_a_patch_a_pin_or_a_source_is_another_build(monkeypatch):
    before = _inputs()
    monkeypatch.setattr(reuse.upstream, "checkout_identity", lambda folder: "another")
    assert _inputs() != before


@pytest.mark.parametrize("script", reuse.SCRIPTS)
def test_a_change_to_what_builds_it_is_another_build(monkeypatch, script):
    before, read = _inputs(), reuse._read
    monkeypatch.setattr(reuse, "_read", lambda *path: read(*path) + b" " * (path[-1] == script))
    assert _inputs() != before


@pytest.mark.parametrize("macos, libc, expected", [
    ("15.7.2", ("", ""), "15"),
    ("", ("glibc", "2.39"), "glibc 2.39"),
    ("", ("", ""), "20261221.77.1"),
], ids=["macOS", "Linux", "Windows"])
def test_what_the_library_takes_from_the_system(monkeypatch, macos, libc, expected):
    """No tool answers with the version of the C runtimes linked into the Windows DLLs."""
    monkeypatch.setattr(reuse.platform, "mac_ver", lambda: (macos, ("", "", ""), ""))
    monkeypatch.setattr(reuse.platform, "libc_ver", lambda: libc)
    monkeypatch.setenv("ImageVersion", "20261221.77.1")
    assert reuse._system() == expected


def test_the_versions_are_what_the_tools_answer():
    assert reuse._answer(sys.executable, "--version").startswith("Python 3")


@pytest.fixture
def builds(tmp_path, monkeypatch):
    """Runs the real build(), the compilers replaced; it leaves its dist/ behind."""
    machine = SimpleNamespace(rust=True, exported=True, dist=tmp_path / "dist")
    tree = tmp_path / "tree"
    (tree / "neonize" / "proto").mkdir(parents=True)
    (tree / "neonize" / "proto" / "Neonize_pb2.py").write_text("generated")

    def compiled(cmd, cwd=None, env=None, capture=False):
        with open(cmd[cmd.index("-o") + 1], "wb") as library:
            library.write(b"go library")
    monkeypatch.setattr(bn, "TARGET", platforms.Target("windows", "amd64"))
    monkeypatch.setattr(bn, "DIST", str(machine.dist))
    monkeypatch.setattr(bn, "tree_path", lambda name: str(tree))
    monkeypatch.setattr(bn, "check_compilers", lambda: None)
    monkeypatch.setattr(bn, "_uncommitted", lambda tree: not machine.exported)
    monkeypatch.setattr(bn, "matches_patches", lambda name: True)
    monkeypatch.setattr(bn, "git", lambda tree, *args, capture=False: "0.15.0")
    monkeypatch.setattr(bn, "run", compiled)
    monkeypatch.setattr(build_neteq, "build", lambda package, system: machine.rust)
    monkeypatch.setattr(reuse, "inputs", lambda target: "made of this")
    machine.build = lambda: bn.build(bn.manifest())
    machine.reusable = lambda: reuse.already_built(bn.DIST, bn.TARGET)
    return machine


def test_a_build_is_there_for_the_next_one(builds, monkeypatch):
    assert not builds.reusable()                        # nothing yet
    builds.build()
    assert builds.reusable()
    monkeypatch.setattr(reuse, "inputs", lambda target: "made of something else")
    assert not builds.reusable()


@pytest.mark.parametrize("lacks", ["rust", "exported"])
def test_a_build_that_is_not_the_checkouts_is_never_reused(builds, lacks):
    """Without Rust it has no NetEq; with work not exported it is somebody's own."""
    builds.build()
    setattr(builds, lacks, False)
    builds.build()
    assert not (builds.dist / reuse.RECORD).exists()
    assert not builds.reusable()


@pytest.mark.parametrize("damage", ["changed", "missing", "no sums"])
def test_a_package_that_is_not_whole_is_built_again(builds, damage):
    builds.build()
    library = builds.dist / "neonize" / platforms.library_name(bn.TARGET)
    if damage == "changed":
        library.write_bytes(b"go librar")
    else:
        (library if damage == "missing" else builds.dist / "SHA256SUMS.txt").unlink()
    assert not builds.reusable()


def test_a_missing_tool_leaves_the_refusal_to_the_build(builds, monkeypatch):
    builds.build()

    def no_go(target):
        raise FileNotFoundError("go")
    monkeypatch.setattr(reuse, "inputs", no_go)
    assert not builds.reusable()


@pytest.fixture
def commands(tmp_path, monkeypatch):
    """The steps main() runs, in order; dist/ holds a reusable package."""
    ran = []
    for name in ("prepare", "generate", "build", "install"):
        monkeypatch.setattr(bn, name, lambda *args, name=name: ran.append(name))
    monkeypatch.setattr(bn, "WORK", str(tmp_path))
    monkeypatch.setattr(bn, "workspace_ready", lambda: False)
    monkeypatch.setattr(bn, "moved_trees", lambda: [])
    monkeypatch.setattr(bn, "git", lambda *args, **kwargs: "commit")
    monkeypatch.setattr(reuse, "already_built", lambda dist, target: True)
    return ran


def test_what_is_already_built_is_only_installed(commands):
    bn.main(["all", "--install"])
    assert commands == ["install"]


def test_without_install_there_is_nothing_left_to_do(commands):
    bn.main(["all"])
    assert commands == []


def test_what_is_not_there_is_built(commands, monkeypatch):
    monkeypatch.setattr(reuse, "already_built", lambda dist, target: False)
    bn.main(["all", "--install"])
    assert commands == ["prepare", "generate", "build", "install"]


@pytest.mark.parametrize("asked", [["--force"], ["--ref", "0.16.0"]])
def test_who_asks_for_another_build_gets_one(commands, asked):
    bn.main(["all", *asked])
    assert commands == ["prepare", "generate", "build"]


def test_whoever_has_a_workspace_builds_what_is_in_it(commands, monkeypatch):
    monkeypatch.setattr(bn, "workspace_ready", lambda: True)
    bn.main(["all", "--install"])
    assert commands == ["generate", "build", "install"]


def test_the_workflows_read_the_inputs_as_an_output(commands, monkeypatch, capsys):
    monkeypatch.setattr(reuse, "inputs", lambda target: "0a1b")
    bn.main(["inputs"])
    assert capsys.readouterr().out == "inputs=0a1b\n"
