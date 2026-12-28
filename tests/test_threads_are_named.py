"""Every thread the app starts has a name.

When the UI freezes, the watchdog writes every thread's stack, each headed
by its name (core/stall_diagnostics.py). An unnamed thread shows as
"Thread-57 (_bg)", which says nothing about what it was doing or who started
it; 194 of the 341 thread sites had no name when this was written. This test
keeps it that way: a new ``threading.Thread(...)`` without ``name=`` fails
here. Convention: ``"<module>-<what it does>"``.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: Third-party, generated or vendored trees: not ours to name.
SKIP_DIRS = {"api", "node", "node_modules", "neonize_build", "__pycache__", ".venv", "venv",
             "run", "data", "build", "dist"}


def _sources():
    for path in sorted((ROOT / "client").rglob("*.py")):
        parts = path.relative_to(ROOT / "client").parts
        if not any(p in SKIP_DIRS for p in parts[:-1]):
            yield path
    yield from sorted((ROOT / "neonize_bridge").glob("*.py"))


def _thread_aliases(tree):
    """Names the module binds to ``threading`` (``import threading as _t``)."""
    aliases = {"threading"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update(a.asname for a in node.names if a.name == "threading" and a.asname)
    return aliases


def _is_thread_call(node, aliases):
    func = node.func
    if isinstance(func, ast.Attribute):
        return (func.attr == "Thread" and isinstance(func.value, ast.Name)
                and func.value.id in aliases)
    return isinstance(func, ast.Name) and func.id == "Thread"


def _unnamed_threads():
    missing = []
    for path in _sources():
        if path.name.startswith("test_"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        aliases = _thread_aliases(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not _is_thread_call(node, aliases):
                continue
            keywords = {kw.arg for kw in node.keywords}
            # name= given, or passed on through **kwargs / positionally.
            if "name" in keywords or None in keywords or len(node.args) >= 3:
                continue
            missing.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    return missing


def test_every_thread_has_a_name():
    missing = _unnamed_threads()
    assert not missing, (
        "threading.Thread(...) without name= (use \"<module>-<what it does>\", "
        "so a freeze's thread dump says who it is):\n  " + "\n  ".join(missing))


def test_the_check_sees_an_unnamed_thread():
    tree = ast.parse("import threading as _t\n_t.Thread(target=f, daemon=True)\n")
    call = tree.body[1].value
    assert _is_thread_call(call, _thread_aliases(tree))
    assert "name" not in {kw.arg for kw in call.keywords}
