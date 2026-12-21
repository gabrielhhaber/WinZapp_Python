"""Inventory of threads, timers, waits and blocking calls in the client, and the
paths from wx handlers to calls that can block the window.

Static only: the sources are parsed with ``ast``, nothing under ``client/`` is
imported and no window is created.

    uv run python winzapp_tools/thread_inventory.py summary
    uv run python winzapp_tools/thread_inventory.py sites --kind thread --csv out.csv
    uv run python winzapp_tools/thread_inventory.py ui-paths [--sink db] [--depth 4]
    uv run python winzapp_tools/thread_inventory.py worker-ui [--depth 2]

``ui-paths`` follows calls from every wx entry point (a ``Bind`` handler, a
``wx.CallAfter``/``wx.CallLater`` target, a ``run_on_main_thread`` target) to
the calls that wait: the database bridge, HTTP, ``subprocess``, ``time.sleep``,
waits on locks, events, futures and threads, and modal dialogs. ``worker-ui``
does the reverse: from every thread or executor target to wx calls made without
``wx.CallAfter``. Both resolve ``self.name()`` by method name across all
classes, because the window is one class made of many mixins: the paths are
leads to read, not proof.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import re
import sys
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOTS = ("client", "neonize_bridge")
#: Folders never scanned: vendored code, build output, caches.
SKIP_DIRS = {"api", "node", "node_modules", "neonize_build", "__pycache__",
             ".venv", "run", "data", "build", "dist"}
#: Only the bridge's own top-level modules, not its build tree.
SHALLOW_ROOTS = {"neonize_bridge"}

#: A ``self.x()`` with more definitions of x than this is not followed.
MAX_FANOUT = 4

#: A ``with x:`` whose last name matches this takes a lock.
LOCK_NAME = re.compile(r"lock|guard|_cond$|mutex", re.I)
#: Files whose classes are MainWindow mixins: ``self`` is the window.
MAIN_WINDOW_PATHS = ("client/main_window/", "client/main.py")
LOCK_TYPES = {"Lock", "RLock", "Condition", "Semaphore", "BoundedSemaphore"}
#: Lock helpers that are re-entrant for the thread holding them, so taking
#: one again is not a self-deadlock. Each says so where it is defined:
#: core/wa_version_lifecycle.tree_lock (a per-thread "owned" set) and
#: coord_locks.NamedLock behind models_lock() and the transcription
#: _hold_* helpers (an RLock with a recursion count per name).
REENTRANT_LOCK_HELPERS = {"tree_lock", "models_lock", "_hold_models_lock",
                          "hold_directory_lock", "_hold_runtime_lock"}
WAIT_METHODS = {"wait", "join", "result", "acquire"}
HTTP_HELPERS = {"api_get", "api_post", "api_request", "_api_request", "_api_post", "_get_json"}
HTTP_VERBS = {"get", "post", "put", "head", "delete", "patch", "request"}
SUBPROCESS_CALLS = {"run", "Popen", "check_output", "check_call", "call"}
DB_ATTRS = {"db", "_db"}
#: wx methods that must run on the wx thread.
WX_UI_METHODS = {
    "SetLabel", "SetLabelText", "SetValue", "ChangeValue", "Append", "AppendText",
    "SetItem", "InsertItem", "SetItemText", "DeleteAllItems", "DeleteItem", "Clear",
    "SetFocus", "Show", "Hide", "Enable", "Disable", "Refresh", "Layout",
    "SetSelection", "SetStringSelection", "Select", "Focus", "Freeze", "Thaw",
    "SetStatusText", "SetTitle", "Destroy", "Raise", "SetItemCount", "EnsureVisible",
    "ShowModal",
}
#: Sinks: what a call can wait on.
SINK_KINDS = ("db", "http", "subprocess", "sleep", "wait", "modal", "file", "main_wait")


@dataclass
class Site:
    kind: str
    path: str
    line: int
    function: str
    detail: str = ""
    timeout: str = ""   # "yes", "no" or "" when not a wait


@dataclass
class Func:
    path: str
    qualname: str
    name: str
    is_method: bool
    line: int
    calls: list = field(default_factory=list)      # (kind, name, line); kind self|plain|attr
    sinks: list = field(default_factory=list)      # (sink, detail, line)
    ui_calls: list = field(default_factory=list)   # (method, line)
    acquires: list = field(default_factory=list)   # (lock id, line, locks already held)
    imports: frozenset = frozenset()


def dotted(node) -> str:
    """'a.b.c' for a Name/Attribute chain; '' when the chain has a call or subscript."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def source_files(root: Path = ROOT, roots=DEFAULT_ROOTS):
    for top in roots:
        base = root / top
        if not base.is_dir():
            continue
        files = base.glob("*.py") if top in SHALLOW_ROOTS else base.rglob("*.py")
        for path in sorted(files):
            if SKIP_DIRS.intersection(path.relative_to(root).parts[:-1]):
                continue
            if path.name.startswith("test_"):
                continue
            yield path


class _Aliases(ast.NodeVisitor):
    """Local name → module path for ``import x as y`` and ``from x import y``."""

    def __init__(self):
        self.names = {}

    def visit_Import(self, node):
        for a in node.names:
            self.names[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]

    def visit_ImportFrom(self, node):
        for a in node.names:
            self.names[a.asname or a.name] = f"{node.module or ''}.{a.name}"


def resolve(name: str, aliases: dict) -> str:
    head, _, rest = name.partition(".")
    full = aliases.get(head, head)
    return f"{full}.{rest}" if rest else full


def _has_timeout(call: ast.Call) -> str:
    if any(k.arg in ("timeout", "blocking") for k in call.keywords):
        return "yes"
    return "yes" if call.args else "no"


def _is_thread_join(call: ast.Call) -> bool:
    """A str.join / os.path.join takes an iterable or paths; a thread join takes
    nothing or a number."""
    if isinstance(call.func.value, ast.Constant):
        return False
    if dotted(call.func.value).endswith("path"):
        return False
    if not call.args:
        return True
    return (len(call.args) == 1 and isinstance(call.args[0], ast.Constant)
            and isinstance(call.args[0].value, (int, float)))


#: Keywords only an HTTP call takes; a dict's .get() takes none of them.
REQUEST_KEYWORDS = {"timeout", "headers", "params", "json", "data", "stream", "verify"}


def _looks_like_request(call: ast.Call) -> bool:
    """``session.get(...)`` is an HTTP request, not ``dict.get``: it passes a
    request keyword, or a URL (an f-string, or a name that says url)."""
    if any(k.arg in REQUEST_KEYWORDS for k in call.keywords):
        return True
    if not call.args:
        return False
    first = call.args[0]
    if isinstance(first, ast.JoinedStr):
        return True
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value.startswith(("http://", "https://"))
    return "url" in (dotted(first) or "").lower()


def handler_names(node) -> list:
    """Method or function names a handler expression ends up calling."""
    if isinstance(node, ast.Attribute):
        return [node.attr]
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Lambda):
        return [n for c in ast.walk(node.body) if isinstance(c, ast.Call)
                for n in handler_names(c.func)]
    if isinstance(node, ast.Call) and dotted(node.func).endswith("partial") and node.args:
        return handler_names(node.args[0])
    return []


class _Scanner(ast.NodeVisitor):
    def __init__(self, path: str, aliases: dict):
        self.path = path
        self.aliases = aliases
        self.stack = []          # (name, is_class)
        self.funcs = []
        self.current = []        # Func stack
        self.sites = []
        self.entries = []        # (kind, handler name, path, line, function)
        self.held = []           # lock ids held at this point of the current function
        self.lock_types = {}     # lock id -> Lock, RLock, ...

    # -- scopes ------------------------------------------------------------
    def _qual(self):
        return ".".join(n for n, _ in self.stack) or "<module>"

    def visit_ClassDef(self, node):
        self.stack.append((node.name, True))
        self.generic_visit(node)
        self.stack.pop()

    def _visit_func(self, node):
        is_method = bool(self.stack) and self.stack[-1][1]
        self.stack.append((node.name, False))
        func = Func(self.path, self._qual(), node.name, is_method, node.lineno,
                    imports=frozenset(self.aliases))
        self.funcs.append(func)
        self.current.append(func)
        # A nested def runs later, not under the locks of the def around it.
        outer_held, self.held = self.held, []
        for child in node.body:
            self.visit(child)
        self.held = outer_held
        self.current.pop()
        self.stack.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = _visit_func

    def visit_Lambda(self, node):
        # A lambda runs when it is called, not where it is written: its calls
        # are not the enclosing function's (the entry point finder reads
        # handler lambdas itself), but its sites still count.
        self.current.append(None)
        self.generic_visit(node)
        self.current.pop()

    # -- locks -------------------------------------------------------------
    def _class_name(self):
        for name, is_class in reversed(self.stack):
            if is_class:
                return name
        return ""

    def lock_id(self, expr, require_name=True) -> str:
        """A stable name for the lock a ``with`` takes, or '' when it is not one.

        A lock taken by calling a helper with an argument (a file lock keyed
        on a path, ``exclusive_lock(os.path.join(d, _FETCH_LOCK_FILE))``) is
        named with that argument too: two lock files are two locks, and
        naming both after the helper reported a lock-order cycle that cannot
        exist.
        """
        target = expr.func if isinstance(expr, ast.Call) else expr
        name = dotted(target)
        if not name or (require_name and not LOCK_NAME.search(name.split(".")[-1])):
            return ""
        lid = self._lock_id_for_name(name)
        if (isinstance(expr, ast.Call) and expr.args
                and name.split(".")[-1] not in REENTRANT_LOCK_HELPERS):
            lid += f"({ast.unparse(expr.args[0])})"
        return lid

    def _lock_id_for_name(self, name) -> str:
        parts = name.split(".")
        owner = parts[0]
        if owner == "self":
            cls = self._class_name()
            window_self = cls == "MainWindow" or (
                cls.endswith("Mixin") and self.path.startswith(MAIN_WINDOW_PATHS))
            if window_self or (len(parts) > 2 and parts[1] == "main_window"):
                return "MainWindow." + parts[-1]
            return f"{cls}.{'.'.join(parts[1:])}"
        if owner in ("main_window", "mw", "window"):
            return "MainWindow." + parts[-1]
        if owner in self.aliases:          # an imported, module-level lock
            return resolve(name, self.aliases)
        return f"{self.path}:{name}"

    def _visit_with(self, node):
        ids = []
        for item in node.items:
            self.visit(item.context_expr)
            lid = self.lock_id(item.context_expr)
            if lid:
                func = self.current[-1] if self.current else None
                if func is not None:
                    func.acquires.append((lid, node.lineno, tuple(self.held)))
                self.held.append(lid)
                ids.append(lid)
        for child in node.body:
            self.visit(child)
        for _ in ids:
            self.held.pop()

    visit_With = visit_AsyncWith = _visit_with

    def visit_Assign(self, node):
        if isinstance(node.value, ast.Call):
            full = resolve(dotted(node.value.func), self.aliases) if dotted(node.value.func) else ""
            kind = full.split(".")[-1]
            if full.startswith("threading.") and kind in LOCK_TYPES:
                for target in node.targets:
                    lid = self.lock_id(target, require_name=False)
                    if lid:
                        self.lock_types[lid] = kind
        self.generic_visit(node)

    # -- calls -------------------------------------------------------------
    def _site(self, kind, node, detail="", timeout=""):
        self.sites.append(Site(kind, self.path, node.lineno, self._qual(), detail, timeout))

    def _sink(self, sink, detail, node):
        if self.current and self.current[-1] is not None:
            self.current[-1].sinks.append((sink, detail, node.lineno, tuple(self.held)))

    def visit_Call(self, node):
        name = dotted(node.func)
        full = resolve(name, self.aliases) if name else ""
        leaf = node.func.attr if isinstance(node.func, ast.Attribute) else (
            node.func.id if isinstance(node.func, ast.Name) else "")
        func = self.current[-1] if self.current else None
        kw = {k.arg: k.value for k in node.keywords}

        if full in ("threading.Thread",):
            target = kw.get("target")
            tname = handler_names(target) if target is not None else []
            detail = f"target={','.join(tname) or ast.unparse(target) if target is not None else '?'}"
            detail += f" name={'yes' if 'name' in kw else 'no'} daemon={ast.unparse(kw['daemon']) if 'daemon' in kw else 'no'}"
            self._site("thread", node, detail)
            for n in tname:
                self.entries.append(("thread", n, self.path, node.lineno, self._qual()))
        elif full == "threading.Timer":
            interval = ast.unparse(node.args[0]) if node.args else "?"
            fn = handler_names(node.args[1]) if len(node.args) > 1 else []
            self._site("threading_timer", node, f"interval={interval} target={','.join(fn)}")
            for n in fn:
                self.entries.append(("thread", n, self.path, node.lineno, self._qual()))
        elif full.endswith("ThreadPoolExecutor"):
            workers = ast.unparse(kw["max_workers"]) if "max_workers" in kw else (
                ast.unparse(node.args[0]) if node.args else "default")
            self._site("executor", node, f"max_workers={workers}")
        elif full.startswith("threading.") and full.split(".")[-1] in LOCK_TYPES:
            self._site("lock", node, full.split(".")[-1])
        elif full == "threading.Event":
            self._site("event", node)
        elif full == "wx.CallAfter":
            target = handler_names(node.args[0]) if node.args else []
            self._site("call_after", node, ",".join(target))
            for n in target:
                self.entries.append(("call_after", n, self.path, node.lineno, self._qual()))
        elif full == "wx.CallLater":
            delay = ast.unparse(node.args[0]) if node.args else "?"
            target = handler_names(node.args[1]) if len(node.args) > 1 else []
            self._site("call_later", node, f"delay={delay} target={','.join(target)}")
            for n in target:
                self.entries.append(("call_later", n, self.path, node.lineno, self._qual()))
        elif full == "wx.Timer":
            self._site("wx_timer", node)
        elif leaf == "Bind" and len(node.args) >= 2:
            evt = dotted(node.args[0]) or ast.unparse(node.args[0])
            for n in handler_names(node.args[1]):
                self.entries.append((f"bind:{evt.split('.')[-1]}", n, self.path, node.lineno, self._qual()))
        elif leaf == "submit" and node.args:
            for n in handler_names(node.args[0]):
                self.entries.append(("thread", n, self.path, node.lineno, self._qual()))
            self._site("submit", node, ",".join(handler_names(node.args[0])))
        elif leaf == "run_on_main_thread" and node.args:
            for n in handler_names(node.args[0]):
                self.entries.append(("run_on_main_thread", n, self.path, node.lineno, self._qual()))
            self._site("main_wait", node, ",".join(handler_names(node.args[0])), "no")
            self._sink("main_wait", "run_on_main_thread", node)

        # sinks (a call can be a site above and a sink too)
        if full == "time.sleep":
            arg = ast.unparse(node.args[0]) if node.args else "?"
            self._site("sleep", node, arg)
            self._sink("sleep", f"time.sleep({arg})", node)
        elif isinstance(node.func, ast.Attribute) and leaf in WAIT_METHODS and (
                leaf != "join" or _is_thread_join(node)) and not full.startswith(("asyncio.", "os.")):
            timeout = _has_timeout(node)
            recv = dotted(node.func.value) or ast.unparse(node.func.value)[:40]
            self._site("wait", node, f"{recv}.{leaf}", timeout)
            self._sink("wait", f"{recv}.{leaf}(timeout={timeout})", node)
        elif leaf in HTTP_HELPERS or (leaf in HTTP_VERBS and (
                full.startswith("requests.") or (
                    name.split(".")[-2:-1] in (["session"], ["_session"]) and _looks_like_request(node)))):
            self._site("http", node, name or leaf)
            self._sink("http", name or leaf, node)
        elif full.startswith("subprocess.") and leaf in SUBPROCESS_CALLS:
            self._site("subprocess", node, full)
            self._sink("subprocess", full, node)
        elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Attribute) \
                and node.func.value.attr in DB_ATTRS:
            self._site("db", node, leaf)
            self._sink("db", f"db.{leaf}", node)
        elif full == "sqlite3.connect":
            self._site("db", node, "sqlite3.connect")
            self._sink("db", "sqlite3.connect", node)
        elif leaf == "ShowModal" or full in ("wx.MessageBox",):
            self._site("modal", node, full or leaf)
            self._sink("modal", full or leaf, node)
        elif full in ("open", "io.open") or leaf in ("write_text", "read_text", "write_bytes", "read_bytes"):
            self._sink("file", full or leaf, node)

        if func is not None:
            if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                    and node.func.value.id == "self":
                func.calls.append(("self", leaf, node.lineno, tuple(self.held)))
            elif isinstance(node.func, ast.Name):
                func.calls.append(("plain", leaf, node.lineno, tuple(self.held)))
            elif isinstance(node.func, ast.Attribute):
                func.calls.append(("attr", leaf, node.lineno, tuple(self.held)))
            if leaf in WX_UI_METHODS and isinstance(node.func, ast.Attribute) and \
                    dotted(node.func.value).startswith("self.") or full == "wx.MessageBox":
                func.ui_calls.append((full or leaf, node.lineno))
            if full in ("wx.CallLater", "wx.Timer"):
                func.ui_calls.append((full, node.lineno))
        self.generic_visit(node)


@dataclass
class Inventory:
    sites: list
    funcs: list
    entries: list
    lock_types: dict = field(default_factory=dict)

    def __post_init__(self):
        self.by_name = defaultdict(list)
        for f in self.funcs:
            self.by_name[f.name].append(f)

    def callees(self, func: Func):
        """(callee Func, line) for the calls that can be resolved."""
        for kind, name, line, _held in func.calls:
            for d in self.resolve_call(func, kind, name):
                yield d, line

    def resolve_call(self, func: Func, kind: str, name: str) -> list:
        """The definitions a call of *name* from *func* can reach."""
        defs = self.by_name.get(name, [])
        if kind == "self":
            defs = [d for d in defs if d.is_method]
        elif kind == "plain":
            prefix = func.qualname + "."
            local = [d for d in defs if d.path == func.path and (
                not d.is_method and ("." not in d.qualname or d.qualname.startswith(prefix)))]
            defs = local or [d for d in defs if not d.is_method and name in func.imports]
        else:
            defs = [d for d in defs if d.is_method] if len(defs) == 1 else []
        return defs if 0 < len(defs) <= MAX_FANOUT else []

    def reach(self, start: Func, depth: int, leaf_of):
        """Breadth-first from *start*: [(path of qualnames, leaf)] for every
        function within *depth* calls whose ``leaf_of(func)`` is not empty.
        Each function is visited once, through its shortest path."""
        seen = {id(start)}
        queue = deque([(start, [f"{start.path}:{start.line} {start.qualname}"])])
        found = []
        while queue:
            func, path = queue.popleft()
            for leaf in leaf_of(func):
                found.append((path, leaf))
            if len(path) > depth:
                continue
            for callee, line in self.callees(func):
                if id(callee) in seen:
                    continue
                seen.add(id(callee))
                queue.append((callee, path + [f"{callee.path}:{callee.line} {callee.qualname} (from line {line})"]))
        return found

    def entry_funcs(self, kinds):
        """{(kind, Func)} for the entries of the given kinds ('ui' or 'thread')."""
        out = {}
        for kind, name, path, line, where in self.entries:
            is_ui = kind != "thread"
            if (kinds == "ui") != is_ui:
                continue
            defs = self.by_name.get(name, [])
            same_file = [d for d in defs if d.path == path]
            for d in (same_file or (defs if len(defs) <= MAX_FANOUT else [])):
                out.setdefault(id(d), (kind, d, f"{path}:{line}"))
        return list(out.values())


def scan(root: Path = ROOT, roots=DEFAULT_ROOTS, files=None) -> Inventory:
    sites, funcs, entries, lock_types = [], [], [], {}
    for path in files if files is not None else source_files(root, roots):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (SyntaxError, UnicodeDecodeError) as exc:
            print(f"skipped {path}: {exc}", file=sys.stderr)
            continue
        aliases = _Aliases()
        aliases.visit(tree)
        rel = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix()
        scanner = _Scanner(rel, aliases.names)
        scanner.visit(tree)
        sites += scanner.sites
        funcs += scanner.funcs
        entries += scanner.entries
        lock_types.update(scanner.lock_types)
    return Inventory(sites, funcs, entries, lock_types)


# -- reports -----------------------------------------------------------------

def summary(inv: Inventory) -> str:
    lines = []
    kinds = Counter(s.kind for s in inv.sites)
    files = defaultdict(set)
    for s in inv.sites:
        files[s.kind].add(s.path)
    lines.append(f"{'kind':<18}{'files':>7}{'sites':>8}")
    for kind, n in kinds.most_common():
        lines.append(f"{kind:<18}{len(files[kind]):>7}{n:>8}")
    threads = [s for s in inv.sites if s.kind == "thread"]
    lines.append("")
    lines.append(f"threads without name=: {sum('name=no' in s.detail for s in threads)} of {len(threads)}")
    lines.append(f"threads not daemon:    {sum('daemon=no' in s.detail for s in threads)}")
    waits = [s for s in inv.sites if s.kind in ("wait", "main_wait")]
    lines.append(f"waits without timeout: {sum(s.timeout == 'no' for s in waits)} of {len(waits)}")
    entries = Counter(k.split(":")[0] for k, *_ in inv.entries)
    lines.append("entry points: " + ", ".join(f"{k}={v}" for k, v in entries.most_common()))
    return "\n".join(lines)


def ui_paths(inv: Inventory, depth: int, sinks=SINK_KINDS):
    """[{entry, sink, detail, path}] from wx entry points to blocking calls."""
    rows = []
    for kind, func, where in inv.entry_funcs("ui"):
        for path, (sink, detail, line, _held) in inv.reach(
                func, depth, lambda f: [s for s in f.sinks if s[0] in sinks]):
            rows.append({"entry": kind, "registered_at": where, "sink": sink,
                         "detail": detail, "sink_line": line, "depth": len(path) - 1,
                         "path": path})
    rows.sort(key=lambda r: (r["sink"], r["depth"], r["path"][-1]))
    return rows


def worker_ui(inv: Inventory, depth: int):
    """[{entry, call, path}] from thread/executor targets to wx calls."""
    rows = []
    for kind, func, where in inv.entry_funcs("thread"):
        for path, (call, line) in inv.reach(func, depth, lambda f: f.ui_calls):
            rows.append({"entry": kind, "registered_at": where, "call": call,
                         "call_line": line, "depth": len(path) - 1, "path": path})
    rows.sort(key=lambda r: (r["depth"], r["path"][-1]))
    return rows


def _short(step: str) -> str:
    where, _, rest = step.partition(" ")
    return f"{rest.split(' (from')[0]}@{where.rsplit('/', 1)[-1]}"


def _lock_helper_name(lock_id: str) -> str:
    """``tree_lock`` for ``core.wa_version_lifecycle.tree_lock`` or
    ``client/x.py:_hold_models_lock``: the last name, before any argument."""
    return lock_id.split("(", 1)[0].replace(":", ".").split(".")[-1]


def lock_report(inv: Inventory, depth: int = 2) -> dict:
    """Edges "holding A, takes B", blocking calls made under a lock, and
    locks taken again by a path that already holds them.

    Each edge and finding keeps one example path. Through calls, ``self.x()``
    is resolved by name (see ``Inventory.callees``): read the path before
    believing it."""
    edges = {}        # (a, b) -> example path
    blocking = {}     # (lock, sink, detail) -> example path
    for func in inv.funcs:
        origin = f"{func.path}:{func.line} {func.qualname}"
        for lid, line, held in func.acquires:
            for h in held:
                edges.setdefault((h, lid), [f"{origin} line {line}"])
        for sink, detail, line, held in func.sinks:
            for h in held:
                blocking.setdefault((h, sink, detail), [f"{origin} line {line}"])
        for kind, name, line, held in func.calls:
            if not held:
                continue
            for callee in inv.resolve_call(func, kind, name):
                start = [f"{origin} line {line}"]
                for path, (lid, aline, _h) in inv.reach(callee, depth, lambda f: f.acquires):
                    for h in held:
                        edges.setdefault((h, lid), start + path + [f"line {aline}"])
                for path, (sink, detail, sline, _h) in inv.reach(
                        callee, depth, lambda f: [s for s in f.sinks if s[0] != "file"]):
                    for h in held:
                        blocking.setdefault((h, sink, detail), start + path + [f"line {sline}"])
    graph = defaultdict(set)
    for a, b in edges:
        if a != b:
            graph[a].add(b)
    cycles = []
    for a, b in edges:
        if a == b:
            continue
        # is there a way back from b to a?
        seen, todo = {b}, [b]
        while todo:
            n = todo.pop()
            if n == a:
                cycles.append((a, b))
                break
            for m in graph[n] - seen:
                seen.add(m)
                todo.append(m)
    reentry = [(a, inv.lock_types.get(a, "?"), p) for (a, b), p in edges.items()
               if a == b and inv.lock_types.get(a) != "RLock"
               and _lock_helper_name(a) not in REENTRANT_LOCK_HELPERS]
    return {"edges": edges, "cycles": cycles, "reentry": reentry, "blocking": blocking}


def print_lock_report(rep: dict, inv: Inventory) -> None:
    print(f"lock-order edges: {sum(a != b for a, b in rep['edges'])}")
    print(f"\n== cycles (A then B somewhere, B then A elsewhere): {len(rep['cycles'])}")
    for a, b in sorted(rep["cycles"]):
        print(f"  {a}  ->  {b}")
        print("     " + "  ->  ".join(_short(s) if not s.startswith("line") else s
                                     for s in rep["edges"][(a, b)]))
    print(f"\n== a lock taken again by a path that holds it (not an RLock): {len(rep['reentry'])}")
    for a, kind, path in sorted(rep["reentry"]):
        print(f"  {a} ({kind})")
        print("     " + "  ->  ".join(_short(s) if not s.startswith("line") else s for s in path))
    print(f"\n== blocking calls made while a lock is held: {len(rep['blocking'])}")
    for (lock, sink, detail), path in sorted(rep["blocking"].items()):
        if sink == "file":
            continue
        print(f"  [{sink}] {detail}  under {lock} ({inv.lock_types.get(lock, '?')})")
        print("     " + "  ->  ".join(_short(s) if not s.startswith("line") else s for s in path))


def _print_paths(rows, key):
    for r in rows:
        tail = r["path"][-1]
        print(f"[{r[key]}] {r.get('detail', '')} line {r.get('sink_line', r.get('call_line'))} "
              f"depth={r['depth']} entry={r['entry']} @ {r['registered_at']}")
        for step in r["path"]:
            print(f"    {step}")
        if tail:
            print()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("summary")
    p_sites = sub.add_parser("sites")
    p_sites.add_argument("--kind")
    p_sites.add_argument("--csv")
    p_ui = sub.add_parser("ui-paths")
    p_ui.add_argument("--sink", action="append", choices=SINK_KINDS)
    p_ui.add_argument("--depth", type=int, default=3)
    p_ui.add_argument("--json")
    p_w = sub.add_parser("worker-ui")
    p_w.add_argument("--depth", type=int, default=2)
    p_w.add_argument("--json")
    p_l = sub.add_parser("locks")
    p_l.add_argument("--depth", type=int, default=2)
    args = parser.parse_args(argv)

    inv = scan()
    if args.cmd == "summary":
        print(summary(inv))
    elif args.cmd == "sites":
        sites = [s for s in inv.sites if not args.kind or s.kind == args.kind]
        if args.csv:
            with open(args.csv, "w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(asdict(sites[0]) if sites else Site("", "", 0, "")))
                writer.writeheader()
                writer.writerows(asdict(s) for s in sites)
        else:
            for s in sites:
                print(f"{s.path}:{s.line}\t{s.kind}\t{s.function}\t{s.detail}\t{s.timeout}")
    elif args.cmd == "ui-paths":
        rows = ui_paths(inv, args.depth, tuple(args.sink or SINK_KINDS))
        if args.json:
            Path(args.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
        else:
            _print_paths(rows, "sink")
    elif args.cmd == "locks":
        print_lock_report(lock_report(inv, args.depth), inv)
    elif args.cmd == "worker-ui":
        rows = worker_ui(inv, args.depth)
        if args.json:
            Path(args.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
        else:
            _print_paths(rows, "call")


if __name__ == "__main__":
    main()
