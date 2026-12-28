"""docs/development/shared-code.md: every module and name it sends people to exists."""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "docs" / "development" / "shared-code.md"


def _entries():
    for line in INDEX.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| ") or line.startswith(("| ---", "| You need")):
            continue
        path = None
        for code in re.findall(r"`([^`]+)`", line.rsplit(" | ", 1)[1]):
            if code.endswith(".py"):
                path = code
                yield path, None
            else:
                yield path, code


@pytest.mark.parametrize("path, name", list(_entries()))
def test_what_the_index_names_exists(path, name):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8-sig"))
    defined = {node.name for node in tree.body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    assert name is None or name in defined
