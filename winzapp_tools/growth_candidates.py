"""List containers that only ever grow, as candidates for a leak review.

    python winzapp_tools/growth_candidates.py [client-dir]

Heuristic, by syntax. For each ``self.<name>`` or module-level name that is
assigned an empty ``{}``/``[]``/``set()``/``dict()``/``list()``/``deque()``/
``OrderedDict()`` in a file (attributes of ``self`` and module-level names; local
variables die with their function and are ignored), it counts the statements that add to it
(``[k] = v``, ``.add``, ``.append``, ``.extend``, ``.update``, ``.setdefault``,
``.appendleft``) and the statements that remove from or reset it (``.pop``,
``.popitem``, ``.discard``, ``.remove``, ``.clear``, ``.popleft``, ``del x[k]``,
or assigning it again outside ``__init__``). A name with additions and no
removal anywhere in its file is a candidate. A bounded ``deque(maxlen=...)`` is
skipped. A name that another file removes from or resets is not listed. Annotated assignments and ``+=`` are not seen, and a removal is matched by
attribute name across files, so a clean list is not evidence. A candidate is a
place to look, not a leak: many such containers hold a
handful of entries for the process's life.
"""
import ast
import sys
from pathlib import Path

ADD = {"add", "append", "extend", "update", "setdefault", "appendleft", "insert"}
REMOVE = {"pop", "popitem", "discard", "remove", "clear", "popleft"}
EMPTY_CALLS = {"dict", "list", "set", "deque", "OrderedDict", "defaultdict"}


def _name(node):
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
        return "self." + node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def _is_empty_container(value):
    if isinstance(value, (ast.Dict, ast.List, ast.Set)) and not getattr(value, "elts", None) \
            and not getattr(value, "keys", None):
        return True
    if isinstance(value, ast.Call):
        func = value.func
        fname = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if fname in EMPTY_CALLS:
            return not any(k.arg == "maxlen" for k in value.keywords)
    return False


def scan_file(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    created, adds, removes = {}, {}, set()
    for node in tree.body:       # module-level containers are created outside any function
        if isinstance(node, ast.Assign) and _is_empty_container(node.value):
            for target in node.targets:
                if _name(target):
                    created.setdefault(_name(target), node.lineno)
    for func in ast.walk(tree):
        in_init = isinstance(func, ast.FunctionDef) and func.name == "__init__"
        for node in ast.walk(func) if isinstance(func, ast.FunctionDef) else ():
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    name = _name(target)
                    if name and _is_empty_container(node.value):
                        if in_init or name not in created:
                            created.setdefault(name, node.lineno)
                        else:
                            removes.add(name)      # reset somewhere else
                    elif isinstance(target, ast.Subscript):
                        name = _name(target.value)
                        if name:
                            adds[name] = adds.get(name, 0) + 1
                    elif name and not in_init:
                        removes.add(name)
            elif isinstance(node, ast.Delete):
                for target in node.targets:
                    if isinstance(target, ast.Subscript):
                        removes.add(_name(target.value))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                name = _name(node.func.value)
                if name:
                    if node.func.attr in ADD:
                        adds[name] = adds.get(name, 0) + 1
                    elif node.func.attr in REMOVE:
                        removes.add(name)
    module_level = {_name(t) for node in tree.body if isinstance(node, ast.Assign)
                    for t in node.targets if _is_empty_container(node.value)}
    return [(name, line, adds[name]) for name, line in created.items()
            if adds.get(name) and name not in removes
            and (name.startswith("self.") or name in module_level)]


def removed_elsewhere(root, name, own_path):
    """Files other than *own_path* that remove from or reset ``self.<name>``:
    the methods of one object are spread over mixins in different files."""
    import re
    bare = re.escape(name.split(".")[-1])
    pattern = re.compile(rf"(\.{bare}\.(pop|popitem|discard|remove|clear|popleft)\(|del [\w.]*\.{bare}\[|"
                         rf"\.{bare}\s*=\s*(\{{\}}|set\(\)|\[\]|dict\(\)|OrderedDict\(\)))")
    return sorted({p.relative_to(root).as_posix() for p in root.rglob("*.py")
                   if p != own_path and pattern.search(p.read_text(encoding="utf-8", errors="ignore"))})


def main(root):
    root = Path(root)
    total = 0
    for path in sorted(root.rglob("*.py")):
        if "api" in path.relative_to(root).parts[:1]:
            continue
        try:
            found = scan_file(path)
        except (SyntaxError, UnicodeDecodeError):
            continue
        for name, line, adds in found:
            other = removed_elsewhere(root, name, path) if name.startswith("self.") else []
            if other:
                continue        # removed in another file of the same object
            total += 1
            print(f"{path.relative_to(root).as_posix()}:{line}  {name}  ({adds} additions, no removal)")
    print(f"{total} candidate(s)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "client")
