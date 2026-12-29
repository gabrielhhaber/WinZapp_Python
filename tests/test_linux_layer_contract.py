"""What the Linux layer (linux/winzapp_linux) relies on in WinZapp still exists.

Mirrors tests/test_macos_layer_contract.py: runs on every platform without
importing GTK/Gio/pyaudio so any rename or signature change in client/ fails
CI immediately rather than only when the Linux build runs.
"""

import ast
import pathlib
import re

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_CLIENT = _ROOT / "client"
_LAYER = _ROOT / "linux" / "winzapp_linux"
from tests.locales import load_strings, registered_locale_codes

_LOCALES = registered_locale_codes()

pytestmark = pytest.mark.skipif(not _LAYER.is_dir(), reason="no Linux layer in this checkout")


def _module_file(dotted):
    base = _CLIENT.joinpath(*dotted.split("."))
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.is_file():
            return path
    return None


_TREES = {}


def _tree(path):
    if path not in _TREES:
        _TREES[path] = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return _TREES[path]


def _bound_names(body):
    names = {}
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Name):
                        names[sub.id] = node
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names[(alias.asname or alias.name).split(".")[0]] = node
        elif isinstance(node, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
            for field in ("body", "orelse", "finalbody"):
                names.update(_bound_names(getattr(node, field, []) or []))
            for handler in getattr(node, "handlers", []) or []:
                names.update(_bound_names(handler.body))
    return names


def _module_globals(path):
    tree = _tree(path)
    names = dict(_bound_names(tree.body))
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            for name in node.names:
                names.setdefault(name, node)
    return names


def _resolve_class(module, expr):
    path = _module_file(module)
    if isinstance(expr, ast.Name):
        node = _module_globals(path).get(expr.id)
        if isinstance(node, ast.ClassDef):
            return module, node
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                if (alias.asname or alias.name) == expr.id and _module_file(node.module):
                    target = _module_globals(_module_file(node.module)).get(alias.name)
                    if isinstance(target, ast.ClassDef):
                        return node.module, target
    elif isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
        node = _module_globals(path).get(expr.value.id)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if (alias.asname or alias.name) != expr.value.id:
                    continue
                mod = alias.name if isinstance(node, ast.Import) else f"{node.module}.{alias.name}"
                if _module_file(mod):
                    target = _module_globals(_module_file(mod)).get(expr.attr)
                    if isinstance(target, ast.ClassDef):
                        return mod, target
    return None


def _class_has(module, cls_node, attr, seen=frozenset()):
    if attr in _bound_names(cls_node.body):
        return True
    for base in cls_node.bases:
        resolved = _resolve_class(module, base)
        if resolved is None:
            if attr[:1].isupper():
                return True
            continue
        key = (resolved[0], resolved[1].name)
        if key not in seen and _class_has(resolved[0], resolved[1], attr, seen | {key}):
            return True
    return False


def _missing(module, parts):
    path = _module_file(module)
    if not parts:
        return ""
    if _module_file(f"{module}.{parts[0]}"):
        return _missing(f"{module}.{parts[0]}", parts[1:])
    node = _module_globals(path).get(parts[0])
    if node is None:
        return f"{module}.{parts[0]} is not defined"
    if len(parts) > 1 and isinstance(node, ast.ClassDef):
        if not _class_has(module, node, parts[1]):
            return f"{module}.{parts[0]} has no attribute {parts[1]}"
    return ""


class _References(ast.NodeVisitor):
    def __init__(self):
        self.aliases = {}
        self.refs = []
        self.dynamic = []

    def visit_Import(self, node):
        for alias in node.names:
            if _module_file(alias.name):
                if alias.asname:
                    self.aliases[alias.asname] = (alias.name, [])
                elif "." not in alias.name:
                    self.aliases[alias.name] = (alias.name, [])

    def visit_ImportFrom(self, node):
        if node.level or not node.module:
            return
        for alias in node.names:
            local = alias.asname or alias.name
            if _module_file(f"{node.module}.{alias.name}"):
                self.aliases[local] = (f"{node.module}.{alias.name}", [])
            elif _module_file(node.module):
                self.aliases[local] = (node.module, [alias.name])
                self.refs.append((node.module, [alias.name], node.lineno))

    def _chain(self, node):
        attrs = []
        while isinstance(node, ast.Attribute):
            attrs.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name) and node.id in self.aliases:
            module, parts = self.aliases[node.id]
            return module, parts + attrs[::-1]
        return None

    def visit_Assign(self, node):
        chain = self._chain(node.value)
        if chain and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            self.aliases[node.targets[0].id] = chain
        self.generic_visit(node)

    def visit_Attribute(self, node):
        chain = self._chain(node)
        if chain:
            self.refs.append((chain[0], chain[1], node.lineno))
            return
        self.generic_visit(node)

    def visit_Call(self, node):
        if (isinstance(node.func, ast.Name) and node.func.id in ("setattr", "delattr")
                and node.args and self._chain(node.args[0])):
            name = node.args[1] if len(node.args) > 1 else None
            if isinstance(name, ast.Constant) and isinstance(name.value, str):
                module, parts = self._chain(node.args[0])
                self.refs.append((module, parts + [name.value], node.lineno))
            else:
                self.dynamic.append(node.lineno)
        self.generic_visit(node)


def _layer_files():
    return sorted(p for p in _LAYER.glob("*.py"))


def _scan(path):
    visitor = _References()
    visitor.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
    return visitor


def test_the_scan_sees_the_linux_layers_patches():
    found = {(m, ".".join(p)) for f in _layer_files() for m, p, _ in _scan(f).refs}
    assert ("main_window.wpp_server", "WppServerMixin._stop_wpp_server") in found
    assert ("core.locale_format", "_windows_date_strftime") in found
    assert ("ui.conversations", "ConversationsPanel.init_UI") in found
    assert len(found) > 35


@pytest.mark.parametrize("path", _layer_files(), ids=lambda p: p.name)
def test_everything_the_linux_layer_patches_or_reads_still_exists(path):
    problems = []
    for module, parts, line in _scan(path).refs:
        why = _missing(module, parts)
        if why:
            problems.append(f"{path.name}:{line}: {why}")
    assert not problems, (
        "The Linux layer relies on names WinZapp no longer has:\n" + "\n".join(problems)
    )


@pytest.mark.parametrize("path", _layer_files(), ids=lambda p: p.name)
def test_the_linux_layer_names_its_targets_literally(path):
    lines = _scan(path).dynamic
    assert not lines, (
        f"{path.name} lines {lines}: setattr() on a WinZapp object with a computed name "
        "cannot be checked here; assign each target explicitly."
    )


def _function(module, parts):
    if len(parts) > 1 and _module_file(f"{module}.{parts[0]}"):
        return _function(f"{module}.{parts[0]}", parts[1:])
    node = _module_globals(_module_file(module)).get(parts[0]) if parts else None
    if len(parts) == 2 and isinstance(node, ast.ClassDef):
        node = _bound_names(node.body).get(parts[1])
    elif len(parts) != 1:
        return None
    return node if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else None


def _refused_call(original, replacement):
    ours, theirs = replacement.args, original.args
    positional = [a.arg for a in theirs.posonlyargs + theirs.args]
    accepted = [a.arg for a in ours.posonlyargs + ours.args]
    if not ours.vararg and len(positional) > len(accepted):
        return f"takes {len(accepted)} positional arguments, WinZapp's takes {len(positional)}"
    required = len(accepted) - len(ours.defaults)
    if required > len(positional) - len(theirs.defaults):
        return "requires an argument that is optional or absent in WinZapp's"
    if not ours.kwarg:
        missing = {a.arg for a in theirs.kwonlyargs} - {
            a.arg for a in ours.kwonlyargs + ours.args}
        if missing:
            return f"does not accept {sorted(missing)}"
    return ""


def _replacements(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    visitor = _References()
    visitor.visit(tree)
    local = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            local.setdefault(node.name, []).append(node)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Attribute)):
            continue
        chain = visitor._chain(node.targets[0])
        original = _function(*chain) if chain else None
        if original is None:
            continue
        if isinstance(node.value, ast.Lambda):
            candidates = [node.value]
        elif isinstance(node.value, ast.Name):
            candidates = local.get(node.value.id, [])
        else:
            candidates = []
        if len(candidates) == 1:
            yield node.lineno, ".".join(chain[1]), original, candidates[0]


@pytest.mark.parametrize("path", _layer_files(), ids=lambda p: p.name)
def test_linux_replacements_accept_the_arguments_winzapp_passes(path):
    problems = [
        f"{path.name}:{line}: {target} {why}"
        for line, target, original, replacement in _replacements(path)
        if (why := _refused_call(original, replacement))
    ]
    assert not problems, (
        "The Linux layer replaces functions whose arguments do not match:\n" + "\n".join(problems)
    )


_T_CALL = re.compile(r"""\bt\(\s*["']([A-Za-z0-9_]+)["']\s*\)""")


def test_every_key_the_linux_layer_asks_for_exists():
    keys = {k for f in _layer_files() for k in _T_CALL.findall(f.read_text(encoding="utf-8"))}
    assert keys, "the pattern no longer finds the layer's t() calls"
    for locale in _LOCALES:
        missing = sorted(keys - set(load_strings(locale)))
        assert not missing, f"{locale}: {missing}"
