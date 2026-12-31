"""One value for everything a suite's result depends on: the same value, the same
result.

    python suite_inputs.py neonize wppconnect

prints, for $GITHUB_OUTPUT, `neonize_inputs=<hash>` and the like. The
hash covers the name, the mode and the content of every file the suite depends on,
in the merged commit that is checked out. A job records its pass under that
value; a later commit of the same pull request with the same value does not run a
job that passed again (.github/actions/suite-result/action.yml,
docs/reference/ci-workflows.md).

It is a comparison of contents and not of commits on purpose. "What did this push
change" answers wrongly after a force push, a merge of main, a push that cancelled
the run before it, or a run that failed; here each of those is simply a value that
never passed, and the job runs.

What the files do not say is the other half: the versions nothing here pins
(suite_outside.py) and the image of the runner (the workflows' job `images`).
"""
import hashlib
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import suites_needed  # noqa: E402

#: What the Mac app is not made of. Everything else counts: the app carries the
#: whole client. What its tests import from these folders counts too (rule()).
NOT_IN_THE_MAC_APP = ("tests/", "docs/", ".claude/", ".serena/", ".github/")

#: The tests build-macos.yml runs; some borrow a module of tests/.
MAC_TESTS = suites_needed.Suite(watched=(), entries=("macos/tests/*.py",))

#: Read by a workflow of its own, besides what the suite itself depends on.
WORKFLOW = {
    "neonize_dll": (".github/workflows/neonize-dll.yml", "macos/intel_on_apple_silicon.sh"),
    "mac_app": (".github/workflows/build-macos.yml",),
}

ALWAYS = (".github/scripts/suite_inputs.py", ".github/scripts/suites_needed.py",
          ".github/scripts/suite_passed.py", ".github/scripts/suite_outside.py",
          ".github/actions/suite-result/action.yml")


def _suite(name, root):
    suite = suites_needed.SUITES[name]
    imported = suites_needed.reached(suite, root)
    return lambda path: suites_needed.needed([path], suite, imported)


def rule(name: str, root: Path):
    """Which paths *name* depends on, as a function."""
    if name == "mac_app":
        imported = suites_needed.reached(MAC_TESTS, root)

        def covered(path):
            return path in imported or not path.startswith(NOT_IN_THE_MAC_APP)
    else:
        # neonize-dll.yml builds and tests the same folders as ci.yml's job.
        covered = _suite("neonize" if name == "neonize_dll" else name, root)
    own = ALWAYS + WORKFLOW.get(name, ())
    return lambda path: path in own or covered(path)


def tree(root: Path) -> list:
    """(path, "mode type blob") of every file of the commit checked out."""
    listing = subprocess.run(["git", "ls-tree", "-r", "-z", "HEAD"], cwd=root,
                             capture_output=True, check=True).stdout.decode("utf-8")
    return [tuple(reversed(entry.split("\t", 1))) for entry in listing.split("\0") if entry]


def inputs(name: str, commit: list, root: Path = suites_needed.ROOT) -> str:
    """*commit*: what tree() lists."""
    depends = rule(name, root)
    files = [f"{path}\0{blob}" for path, blob in sorted(commit) if depends(path)]
    if not files:
        raise SystemExit(f"{name}: depends on nothing in this commit")
    return hashlib.sha256("\n".join(files).encode("utf-8")).hexdigest()


if __name__ == "__main__":
    checked_out = tree(suites_needed.ROOT)
    for argument in sys.argv[1:]:
        print(f"{argument}_inputs={inputs(argument, checked_out)}")
