# Testing by risk

Test enough to trust the change, and no more. The depth of testing follows the
risk and the reach of the change, not habit. These rules apply to every
contributor, human or automated, and to every tool.

## Levels

1. **Documentation, comments, texts and translations.** Run only the static
   checks and the localization checks that cover what changed (catalog update,
   compile and check for strings), plus the tests that read the files you
   changed (instruction files, agent definitions, documents, changelogs,
   catalogs).
2. **A small, isolated functional change.** Run the tests of the changed
   components and of their direct dependencies: the test files that import the
   module, and the guard tests that read it.
3. **A change that spans several components.** Run the regression and
   integration tests of every component it touches, including the shared
   helpers they call.
4. **A broad architectural change, a migration, shared infrastructure, a
   security-sensitive change, or the final integration.** Run the complete
   suite when that is technically justified or required by the project's rules.
   Where the project limits local runs, this is one serial run; parallel runs
   and shards are for the continuous integration and for remote machines.

When the reach of a change is not clear, test at the next level up.

## Standing rules

- Read the diff and follow the real dependencies (imports, callers, tests that
  read source text, generated files) before choosing tests.
- Run the fastest and most relevant tests first, so a failure shows early.
- After fixing one failure, rerun the test that failed and the checks related to
  the fix. Do not rerun everything.
- Do not repeat the complete suite for a small isolated change. Do not repeat a
  check that passed on unchanged code in an identical environment; reuse the
  result and say that it was reused.
- Group related tests in one run. Do not start a separate interpreter per test
  without a reason such as isolation that the test needs.
- Avoid waiting in tests: no sleeps, no wall-clock limits. Drive time and
  threads with events and gates. Avoid duplicated setup and expensive fixtures.
- Run stress, soak and load tests only when the change can affect what they
  measure.
- Do not duplicate what the continuous integration reliably runs, such as the
  graphical tests that only it may run. Do not reduce coverage, weaken a test
  or skip a check the project requires.
- Keep to the project's limits on parallel runs and on windows opened by tests.

## Reporting

- Before a long run, say why it is needed and, if known, how long it takes.
- Keep targeted and complete results apart in a report: say which files or
  groups ran, and never describe a targeted run as a full run.
- Say what was not run and why.
