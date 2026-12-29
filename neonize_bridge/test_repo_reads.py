"""The guard that keeps CI's rule for running this suite true (repo_reads.py)."""
import os

import pytest

import repo_reads

ROOT = repo_reads.ROOT


@pytest.mark.parametrize("path, expected", [
    (ROOT / "client" / "main.py", "client/main.py"),
    (ROOT / "client" / "core" / "__pycache__" / "commerce.cpython-313.pyc", "client/core/commerce.py"),
    (ROOT / "neonize_bridge" / "server.py", None),
    (os.path.dirname(ROOT), None),
    (3, None),                      # a descriptor
])
def test_only_the_repository_outside_the_bridge_counts(path, expected):
    assert repo_reads.repository_path(path) == expected


def test_opening_a_file_is_noticed():
    # Not take(): what the modules read on import is still to be judged by the
    # fixture, and this may be the first test to run.
    with open(ROOT / "client" / "core" / "commerce.py", encoding="utf-8"):
        pass
    assert "client/core/commerce.py" in repo_reads._opened


@pytest.mark.skipif(not repo_reads.tracked_files(), reason="needs git")
def test_a_file_whose_change_would_not_run_the_suite_is_reported():
    rule = repo_reads.Rule()
    assert rule.uncovered({"client/main.py", "client/core/commerce.py",
                           "native/call_neteq/Cargo.toml", "not/tracked.txt"}) == ["client/main.py"]
    assert rule.uncovered({"client/main.py"}) == ["client/main.py"]     # every time, not once
