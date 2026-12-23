"""The reuse standard stays wired in: imported by CLAUDE.md, short enough to be
read each session, and named by the agents that implement, review and clean up."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STANDARD = ROOT / "docs" / "development" / "reuse-and-single-source-of-truth.md"
IMPORT_LINE = "@docs/development/reuse-and-single-source-of-truth.md"


def _outside_code(text: str) -> str:
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def test_claude_md_imports_the_standard_outside_any_code():
    lines = _outside_code((ROOT / "CLAUDE.md").read_text(encoding="utf-8")).splitlines()
    assert any(line.strip() == IMPORT_LINE for line in lines)
    assert STANDARD.is_file()


def test_the_standard_is_short_enough_to_load_every_session():
    assert len(STANDARD.read_text(encoding="utf-8").splitlines()) <= 140


@pytest.mark.parametrize("heading", [
    "## 1. Look before writing", "## 2. One place for each rule", "## 3. Layers",
    "## 4. Fixing and adding", "## 5. Limits of the rule", "## 6. Tests",
    "## 7. Consistency a user can perceive", "## 8. Before calling the change done"])
def test_the_standard_keeps_its_sections(heading):
    assert heading in STANDARD.read_text(encoding="utf-8")


@pytest.mark.parametrize("agent", ["winzapp-implementer", "winzapp-reviewer", "dead-code-auditor"])
def test_the_agents_that_write_review_and_clean_point_at_it(agent):
    text = (ROOT / ".claude" / "agents" / f"{agent}.md").read_text(encoding="utf-8")
    assert "docs/development/reuse-and-single-source-of-truth.md" in text


def test_the_standard_names_no_tool_and_carries_no_private_path():
    text = STANDARD.read_text(encoding="utf-8").replace("CLAUDE.md", "")
    assert not re.search(r"[A-Za-z]:\\\\Users|/Users/|/home/", text)
    assert not re.search(r"claude|anthropic|copilot|chatgpt", text, flags=re.I)
