"""A name defined twice in one scope: the first definition is silently dead.

coord_locks.py carried two identical neonize_bridge_lock() functions; an edit
to the first would have done nothing.
"""

import ast
from pathlib import Path

import pytest

CLIENT = Path(__file__).resolve().parents[1] / "client"
SOURCES = sorted(p for p in CLIENT.rglob("*.py")
                 if p.relative_to(CLIENT).parts[0] not in ("api", "api_patches", "node", "venv"))


def duplicated(tree):
    """``scope.name`` for every plain function or class defined again in the
    same module or class body. Decorated definitions are skipped (property
    setters, overloads); definitions under if/try are a different body."""
    found = []
    scopes = [("", tree)] + [(n.name + ".", n) for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    for prefix, scope in scopes:
        seen = set()
        for node in scope.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if node.decorator_list:
                continue
            if node.name in seen:
                found.append(prefix + node.name)
            seen.add(node.name)
    return found


def test_the_check_sees_a_duplicate():
    assert duplicated(ast.parse("def a(): pass\nclass B:\n def c(self): pass\n def c(self): pass\ndef a(): pass\n")) \
        == ["a", "B.c"]


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.relative_to(CLIENT).as_posix())
def test_no_name_is_defined_twice(path):
    assert duplicated(ast.parse(path.read_text(encoding="utf-8"))) == []
