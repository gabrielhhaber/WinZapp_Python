"""The standing development rules stay wired in and enforced.

* CLAUDE.md imports the central standard, and the standard exists, so every
  session (and every compaction, which re-reads CLAUDE.md) gets it.
* The standard keeps the sections the agents and the completion checklist refer
  to, and stays short enough to be read at every start.
* GUI-side code does not gain new calls that can block the window's thread
  (winzapp_tools/risky_patterns.py; baseline in docs/development).
* Project agents are well formed and point at the standard.
"""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STANDARD = ROOT / "docs" / "development" / "performance-and-resource-management.md"
IMPORT_LINE = "@docs/development/performance-and-resource-management.md"

sys.path.insert(0, str(ROOT / "winzapp_tools"))
import risky_patterns  # noqa: E402


def _outside_code(text: str) -> str:
    """Markdown without fenced blocks and code spans, as import parsing sees it."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def test_claude_md_imports_the_standard_outside_any_code():
    lines = _outside_code((ROOT / "CLAUDE.md").read_text(encoding="utf-8")).splitlines()
    assert any(line.strip() == IMPORT_LINE for line in lines)
    assert STANDARD.is_file()


def test_the_import_path_is_relative_to_claude_md_and_resolves():
    assert (ROOT / "CLAUDE.md").parent.joinpath(IMPORT_LINE[1:]).resolve() == STANDARD.resolve()


def test_the_standard_is_short_enough_to_load_every_session():
    lines = STANDARD.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 200, "it is imported into every session: move detail to performance-reference.md"


@pytest.mark.parametrize("heading", [
    "## 1. The window's thread stays free", "## 2. Resource ownership",
    "## 3. Data: SQLite, writes, order", "## 4. Search and text", "## 5. Concurrency",
    "## 6. Accessibility is part of correct", "## 7. Accounts, privacy, dependencies",
    "## 8. Tests that keep this true", "## 9. Measure, do not guess",
    "## 10. Before calling a task done"])
def test_the_standard_keeps_the_sections_others_refer_to(heading):
    assert heading in STANDARD.read_text(encoding="utf-8")


def test_the_standard_carries_no_private_paths_or_names():
    text = STANDARD.read_text(encoding="utf-8") + (
        ROOT / "docs" / "development" / "performance-reference.md").read_text(encoding="utf-8")
    assert not re.search(r"[A-Za-z]:\\\\Users|/Users/|/home/", text)
    assert "@gmail" not in text


def test_no_gui_file_gains_a_call_that_can_block_the_window():
    baseline = json.loads(risky_patterns.BASELINE.read_text(encoding="utf-8"))
    grown = []
    for path, kinds in risky_patterns.scan().items():
        for kind, count in kinds.items():
            allowed = baseline.get(path, {}).get(kind, 0)
            if count > allowed:
                grown.append(f"{path}: {kind} {allowed} -> {count}")
    assert not grown, (
        "new call(s) that can block the GUI thread; move them off it, or, if they "
        "run on a worker, refresh the baseline on purpose "
        "(python winzapp_tools/risky_patterns.py --write):\n" + "\n".join(grown))


def test_the_scanner_recognises_the_patterns(tmp_path, monkeypatch):
    sample = tmp_path / "client" / "ui"
    sample.mkdir(parents=True)
    (sample / "x.py").write_text(
        "import time, subprocess, requests\n"
        "def f(fut, t, ev, lock, parts):\n"
        "    fut.result(); t.join(); ev.wait(2); time.sleep(1)\n"
        "    subprocess.run(['x']); requests.get('u')\n"
        "    ', '.join(parts); '-'.join(['a'])\n", encoding="utf-8")
    monkeypatch.setattr(risky_patterns, "ROOT", tmp_path)
    monkeypatch.setattr(risky_patterns, "SCANNED", ("client/ui",))
    counts = risky_patterns.scan()["client/ui/x.py"]
    assert counts == {"future_result": 1, "thread_join": 1, "event_wait": 1, "sleep": 1,
                      "subprocess_run": 1, "network_call": 1}


AGENTS = sorted((ROOT / ".claude" / "agents").glob("*.md"))


@pytest.mark.parametrize("path", AGENTS, ids=lambda p: p.stem)
def test_every_project_agent_is_well_formed(path):
    text = path.read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n", text.replace("\r\n", "\n"), flags=re.S)
    assert match, "front matter missing"
    fields = dict(line.split(":", 1) for line in match.group(1).splitlines() if ":" in line)
    assert fields["name"].strip() == path.stem
    assert fields["description"].strip() and fields["tools"].strip()


@pytest.mark.parametrize("name", ["memory-resource-auditor", "performance-auditor",
                                  "dead-code-auditor", "winzapp-reviewer"])
def test_the_agents_that_judge_resources_point_at_the_standard(name):
    text = (ROOT / ".claude" / "agents" / f"{name}.md").read_text(encoding="utf-8")
    assert "performance-and-resource-management.md" in text


def test_agents_run_third_party_tools_at_a_pinned_version():
    """`uvx tool@latest` makes two runs of an audit disagree for no code reason."""
    agents = ROOT / ".claude" / "agents"
    offenders = [p.name for p in agents.glob("*.md") if "@latest" in p.read_text(encoding="utf-8")]
    assert offenders == []


STRATEGY = ROOT / "docs" / "development" / "testing-strategy.md"
STRATEGY_REF = "docs/development/testing-strategy.md"


def test_the_testing_strategy_has_its_four_levels_and_is_referred_to():
    text = STRATEGY.read_text(encoding="utf-8")
    for level in ("1. **", "2. **", "3. **", "4. **"):
        assert level in text
    assert "## Standing rules" in text and "## Reporting" in text
    assert STRATEGY_REF in (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert STRATEGY_REF in STANDARD.read_text(encoding="utf-8")


@pytest.mark.parametrize("agent", ["winzapp-implementer", "winzapp-reviewer", "performance-auditor",
                                   "memory-resource-auditor", "dead-code-auditor"])
def test_the_agents_that_run_or_judge_tests_follow_the_strategy(agent):
    assert STRATEGY_REF in (ROOT / ".claude" / "agents" / f"{agent}.md").read_text(encoding="utf-8")


def test_the_testing_strategy_is_tool_neutral_and_carries_no_private_data():
    text = STRATEGY.read_text(encoding="utf-8").lower()
    for word in ("claude", "anthropic", "gpt", "copilot", "cursor"):
        assert word not in text
    assert not re.search(r"[a-z]:\\\\users|/users/|/home/", text)
