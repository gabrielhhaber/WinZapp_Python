"""List functions that create a temporary file or folder and never remove one.

    python -X utf8 winzapp_tools/temp_file_sites.py [client-dir]

Static, by syntax: a call to tempfile.NamedTemporaryFile(delete=False),
mkstemp, mkdtemp or a bare NamedTemporaryFile, in a function that has no
os.unlink/os.remove/Path.unlink/shutil.rmtree/TemporaryDirectory/with-block
around it. Heuristic both ways: any call named remove/unlink in the function
counts as cleanup, and a bare NamedTemporaryFile (which deletes itself) is
listed. A hit is a place to read: the file may be handed to a caller or
removed by a cleanup elsewhere (the report says nothing about that).
"""
import ast
import sys
from pathlib import Path

CREATE = {"mkstemp", "mkdtemp", "NamedTemporaryFile", "TemporaryFile"}
REMOVE = {"unlink", "remove", "rmtree", "rmdir", "TemporaryDirectory", "removedirs", "discard_prepared", "_remove"}


def hits(root: Path):
    for path in sorted(root.rglob("*.py")):
        if path.relative_to(root).parts[0] == "api":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            created, removed, in_with = [], False, set()
            for node in ast.walk(func):
                if isinstance(node, ast.With):
                    for item in node.items:
                        in_with.add(id(item.context_expr))
                if isinstance(node, ast.Call):
                    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                    if name in CREATE:
                        created.append((node.lineno, name, id(node)))
                    if name in REMOVE:
                        removed = True
            created = [c for c in created if c[2] not in in_with]
            if created and not removed:
                yield path.relative_to(root).as_posix(), func.name, created[0][0], created[0][1]


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "client")
    found = list(hits(root))
    for file, func, line, name in found:
        print(f"{file}:{line}  {func}()  {name}")
    print(f"{len(found)} function(s)")
