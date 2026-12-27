"""Count calls that can block the window's thread, per file.

    python winzapp_tools/risky_patterns.py            # print the counts
    python winzapp_tools/risky_patterns.py --write    # refresh the baseline

The scanned code is the GUI side of the client (client/ui, client/main_window,
client/status_tab, client/main.py, client/status_panel.py). Many hits are in
worker threads and are fine; a count is not a verdict, and the counts are lower
bounds (aliased imports and direct database calls are not seen). tests/test_development_
standards.py fails when a file has MORE hits than the baseline records, so new
blocking calls are noticed and either moved off the window's thread or added to
the baseline on purpose, in review.

Patterns (by syntax, no type information):
  future_result  x.result(...)         waits for a Future
  thread_join    x.join() / x.join(5)  a Thread.join (str.join has a non-numeric argument; a
                 variable timeout is not seen)
  event_wait     x.wait(...)           Event/Condition/Future wait
  subprocess_run subprocess.run/call/check_output/check_call
  sleep          time.sleep(...)
  network_call   requests.get/post/put/delete/head/request, urlopen
"""
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("client/ui", "client/main_window", "client/status_tab",
           "client/main.py", "client/status_panel.py")
BASELINE = ROOT / "docs" / "development" / "risky-patterns-baseline.json"
NETWORK = {"get", "post", "put", "delete", "head", "request", "patch"}
SUBPROCESS = {"run", "call", "check_output", "check_call"}


def _kinds(node: ast.Call):
    func = node.func
    if not isinstance(func, ast.Attribute):
        if isinstance(func, ast.Name) and func.id == "urlopen":
            yield "network_call"
        return
    name = func.attr
    owner = func.value.id if isinstance(func.value, ast.Name) else ""
    if name == "result":
        yield "future_result"
    elif name == "join":
        args = node.args
        numeric = (not args or (len(args) == 1 and isinstance(args[0], ast.Constant)
                                and isinstance(args[0].value, (int, float))))
        timeout_kw = any(k.arg == "timeout" for k in node.keywords)
        if not args and not node.keywords or numeric or timeout_kw:
            yield "thread_join"
    elif name == "wait":
        yield "event_wait"
    elif owner == "subprocess" and name in SUBPROCESS:
        yield "subprocess_run"
    elif owner == "time" and name == "sleep":
        yield "sleep"
    elif owner == "requests" and name in NETWORK:
        yield "network_call"
    elif name == "urlopen":
        yield "network_call"


def scan() -> dict:
    counts = {}
    for entry in SCANNED:
        base = ROOT / entry
        files = [base] if base.is_file() else sorted(base.rglob("*.py"))
        for path in files:
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue
            found = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    for kind in _kinds(node):
                        found[kind] = found.get(kind, 0) + 1
            if found:
                counts[path.relative_to(ROOT).as_posix()] = dict(sorted(found.items()))
    return counts


if __name__ == "__main__":
    counts = scan()
    if "--write" in sys.argv:
        BASELINE.write_text(json.dumps(counts, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    totals = {}
    for kinds in counts.values():
        for kind, n in kinds.items():
            totals[kind] = totals.get(kind, 0) + n
    print(f"{len(counts)} files with hits; totals: {totals}")
