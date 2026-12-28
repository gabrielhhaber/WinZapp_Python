"""Serena (docs/reference/serena-mcp.md) opens no window, edits nothing and does
not tell the assistant to read less."""
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
PAGE = "docs/reference/serena-mcp.md"
LOCATORS = {"find_symbol", "get_symbols_overview", "find_referencing_symbols",
            "find_declaration", "find_implementations"}


def _server():
    return json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["serena"]


def _option(name):
    args = _server()["args"]
    return args[args.index(name) + 1]


def _yaml(name):
    return yaml.safe_load((ROOT / ".serena" / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("option", ["--enable-web-dashboard", "--open-web-dashboard",
                                    "--enable-gui-log-window"])
def test_the_server_never_opens_a_window(option):
    """A dashboard brings a browser tab, an app window or a tray icon with it."""
    assert _option(option) == "false"


def test_the_server_is_pinned_and_reports_nothing():
    version = re.fullmatch(r"serena-agent==([\d.]+)", _option("--from")).group(1)
    assert _server()["env"]["SERENA_USAGE_REPORTING"] == "false"
    page = (ROOT / PAGE).read_text(encoding="utf-8")
    assert set(re.findall(r"serena-agent==([\d.]+)", page)) == {version}
    assert set(re.findall(r"--exclude-newer (\S+)", page)) == {_option("--exclude-newer")}


def test_the_project_context_is_used_and_only_locates():
    """Serena's own "claude-code" context forbids reading and searching files."""
    context = ROOT / _option("--context")
    assert context.is_file()
    assert set(_yaml(context.name)["fixed_tools"]) == LOCATORS
    # project.yml is applied after the context: a tool named there is added.
    project = _yaml("project.yml")
    assert not _yaml(context.name)["included_optional_tools"]
    assert not project["included_optional_tools"] and not project["fixed_tools"]
    assert project["read_only"] is True
    assert _option("--agent-interface") == "tools"
    assert _option("--mode") == "no-memories"


def test_the_index_is_never_committed():
    ignored = (ROOT / ".serena" / ".gitignore").read_text(encoding="utf-8").split()
    assert "/cache" in ignored and "/project.local.yml" in ignored


@pytest.mark.parametrize("path", sorted((ROOT / ".claude" / "agents").glob("*.md")), ids=lambda p: p.stem)
def test_every_agent_has_the_locators_beside_its_own_search(path):
    """An agent only gets the tools it lists."""
    text = path.read_text(encoding="utf-8")
    tools = {t.strip() for t in re.search(r"^tools: (.*)$", text, flags=re.M).group(1).split(",")}
    assert {f"mcp__serena__{name}" for name in LOCATORS} <= tools
    assert {"Read", "Grep", "Glob"} <= tools
    assert PAGE in text


def test_claude_md_points_at_the_limits():
    assert PAGE in (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
