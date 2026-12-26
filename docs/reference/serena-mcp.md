# Serena: finding code by symbol

[Serena](https://github.com/oraios/serena) is an MCP server that answers "where
is this defined", "what refers to it" and "what does this file hold" from a
language server instead of a text search. The project starts it from `.mcp.json`.

## What it is for, and what it is not

It makes **finding** cheaper. It does not make the work smaller:

- Read as much as you would without it: the whole function, its comments (they
  say why a WhatsApp parameter is the way it is), its callers, the traps of the
  area and the tests.
- Search the text as well, before every change and before saying "nothing uses
  this", "this does not exist" or "these are all the entry points".
- Tokens saved on finding a place are for reading more of what matters, never a
  reason to check less.
- Not available (not approved, no `uvx`, no network on the first start)? Use the
  normal search and go on; nothing in the project depends on it.

## The tools

| Question | Tool |
| --- | --- |
| Where is this function, method or class? | `find_symbol` (`relative_path` narrows and speeds it up) |
| What does this file or class hold? | `get_symbols_overview`, `find_symbol` with `depth: 1` |
| Who refers to it? | `find_referencing_symbols`, **then the text search below** |
| Where does this name come from? | `find_declaration`, `find_implementations` |

Lines are counted from 0. It reads the files as they are now, uncommitted edits
included.

## What it misses here

References come from Pyright, which follows types. Much of WinZapp is reached in
ways it cannot type, so an empty answer proves nothing:

- **Mixins and the main window.** A method of `client/main_window/` called as
  `self.main_window.x()` or, from another mixin, `self.x()` is not found.
  Example: no reference is reported for `SendingMixin._on_message_unconfirmed`,
  which `client/core/message_queue.py` calls. A list can be short without
  looking so: for `SendingMixin._resolve_jid_for_send` it holds only `sending.py`,
  and four other modules of the package call it too.
- `getattr`, names in strings, `patch_main_global()` in the tests, attributes
  set on the instance (`speak_output` is one).
- Socket events, HTTP routes, translation keys, settings and shortcut ids: the
  link between the two sides is a string.
- Between languages: Python, the Node patches and the Neonize bridge.
- Files it does not read: `client/api/` and everything else git-ignored,
  `docs/`, `translations/`, and the Go patches in
  `neonize_bridge/neonize_patches/` (they are diffs).

`git grep -n "<name>"` finds all of these. Two answers that disagree are a reason
to read, not to pick one.

## How it is set up

- `.mcp.json` starts version 2.1.0 through `uvx`. The web dashboard, the log
  window and the usage report are off: **it must never open a window, a browser
  or a tray icon** (`CLAUDE.md`, rule 1).
- `.serena/winzapp-context.yml` replaces Serena's own `claude-code` context,
  which forbids reading and searching files with the assistant's tools. It also
  leaves only the five tools above. Its first message still asks for an
  `initial_instructions` tool: that tool is left out on purpose (it repeats
  "do not read whole files"), and this page takes its place.
- `.serena/project.yml` is read-only: edits go through the assistant's own
  tools. Its memories are off; what must be remembered goes into `docs/`.
- `tests/test_serena_config.py` holds all this in place.
- Claude Code asks each person once to approve the server of a project. The
  configuration is read when a session starts.

## The index and its cost

The first question of a session loads the index: about 10 to 15 seconds. The
index is `.serena/cache/` (git-ignored, about 180 MB); a file that changed is
read again on its own. Building it again from nothing takes about a minute:

```powershell
uvx --python 3.13 --from serena-agent==2.1.0 serena project index .
```

Measured on 2026-12-26 (3,011 Python and 152 TypeScript files): about 300 MB per
session while unused, 1.2 GB for Serena and 0.4 GB for Pyright after the first
question, all freed when the session ends. On a computer short of memory, create
`.serena/project.local.yml` (git-ignored) with the `ignored_paths` of
`project.yml` plus `"tests/**"`, delete the cache and index again: Serena falls to
0.6 GB, and which tests use a symbol is then only found by text search.
