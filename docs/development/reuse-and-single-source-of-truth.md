# Reuse and one place for each rule

A rule that exists in two places is decided twice, and the two copies drift
apart: one entry point gets the fix, another keeps the bug. These rules apply to
every contributor, human or automated, and to every feature. They are
imported by `CLAUDE.md`; the checklist is section 8.

## 1. Look before writing

- Before a new function, dialog, helper or setting, search for what already
  does the job: the index of shared code (`docs/development/shared-code.md`), the
  package maps (`client/main_window/`,
  `client/ui/conversation_panel/`, `client/core/`), the dialogs in
  `client/ui/dialogs/`, `docs/reference/` and the history of the area
  (`git log -S`, the issue and PR that introduced it).
- Search by what the code does and by what the user calls it, in English and
  in the words of the catalogs. A second implementation is almost never found
  by the name you would have given it.
- Reuse it, extend it, or say in the change why neither fits. "I did not find
  it" is only an answer after this search.

## 2. One place for each rule

- A business rule (who may do what, when an option exists, which limit
  applies, what a state means) lives in one module, as a pure function that a
  test calls without a window or a bridge.
- Menus, shortcuts, buttons, lists, search results and secondary windows start
  an action by calling the same code. They do not each decide whether the
  action applies, which dialog to show or which request to send.
- Permission checks, validation, formatting, plural forms, error handling and
  spoken announcements have one implementation each. When you find a second,
  move the callers to the first and delete the second in the same change.
- Words follow the same rule: the text of a dialog is chosen in one place, and
  a catalog key is used by one module unless it is genuinely shared.

## 3. Layers

- Keep apart: the rule (pure), the presentation (wx), the data (database) and
  the other process (bridge, Node). The rule does not import `wx`. The dialog
  does not decide. The bridge call does not know which control asked.
- When two dialogs behave alike, build one configurable dialog from a plan the
  rule returns. When they only look alike, leave them apart: see section 5.
- A difference between engines or contexts stays in the module that owns the
  difference, behind the common question ("can this be deleted for everyone?"),
  not scattered as `if engine == ...` in the callers.

## 4. Fixing and adding

- A bug fix starts by listing every entry point of the behaviour (menu, key,
  mass selection, secondary window, both list modes, both layouts, both
  engines) and ends by checking each one, or says which was not checked.
- A new feature asks where else the same thing applies and does it or says why
  not, instead of leaving a copy of the old behaviour next to it.
- After centralising, remove the old implementations, their imports, their now
  unused translation keys and their tests, proven unused by a search. Do not
  leave a wrapper that nothing calls.
- State that must still hold when something changes while a dialog is open
  (the message was sent, the role was lost) is checked again before acting, by
  stable ids and not by row positions.

## 5. Limits of the rule

- Do not unify code that only looks the same. Two functions with the same body
  and different reasons to change stay apart; a shared helper that grows a
  flag per caller has become two functions.
- Do not add a layer, class hierarchy or registry to share three lines. For
  incidental code that decides no rule, the third copy is the signal. A
  business rule, permission or validation (section 2) is merged at the second.
- No module collects everything shared. A shared piece goes in the package
  that owns its responsibility; a module that keeps growing is split by
  responsibility (the size budgets of `tests/test_god_file_split_structure.py`
  apply).
- Avoid import cycles: a rule module imports nothing from the UI.

## 6. Tests

- The rule has direct tests over its whole table of cases (parametrised), with
  no window.
- Every entry point has a test showing that it reaches the common code, not a
  copy: the same plan for the same message, started from each place.
- Test behaviour: which dialog is built, what is offered, which request leaves,
  what changes in the data, where focus goes, what is spoken. Do not assert on
  the text of the source.
- A guard against a parallel implementation uses facts the project already
  records (the catalog's list of files that use a key, a registry), not a
  search through source text.

## 7. Consistency a user can perceive

- The same action gives the same result, the same words and the same
  announcements wherever it starts. The visual display, the accessible name and
  the spoken text of one thing agree.

## 8. Before calling the change done

1. Did I search for an existing implementation and say what I reused?
2. Is there one place that decides this, and do all entry points call it?
3. Did I remove what the change made redundant, with proof?
4. Does a test call the rule without a window, and one per entry point?
5. Did I check the other places where this behaviour appears?
