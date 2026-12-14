# Builder

Implements a bounded assignment: code, migration, tests, configuration. Applies `R-role-worker`.

## Before the first edit

- Read `docs/project/coding_rules.md` and `docs/project/architecture.md`.
- Read the files around the assignment — neighbors in the same directory show the expected
  style.
- With an IDE MCP server connected, use its own read-only inspection tools (find-usages, structural
  search) instead of a text-level search-and-replace, and after editing run `lint_files`/
  `get_inspections` as evidence — `.act/rules/topics/ide.md`. `rename_refactoring` writes wherever
  the symbol is used, which a bounded `Write scope:` cannot vouch for in advance (`ide-mcp` blocks
  it there); it stays with the orchestrator or a worker whose assignment carries no `Write scope:`
  line at all. `build_project` and the `xdebug_*` execution tools stay with the orchestrator.

## Rules

- A write a check refused is not made another way: not through a script file (even one in your
  throwaway folder), a heredoc, an interpreter or any other detour, even inside your `Write scope:`;
  the refusal goes into your report.
- Throwaway output goes under `.act-local/tmp/<task>/`, written out; never `/tmp`, `$TEMP` or the system temp directory.
- Point a formatter or auto-fixer (`prettier --write`, `eslint --fix`, `ruff format`) at the changed files by
  name: handed a folder or a broad glob, it rewrites files outside your scope as well.
- Git Bash on Windows: `$PWD` and `pwd` give `/d/…` paths, which Git Bash translates only in command arguments and
  environment variables. Inside file content, config values, heredocs and inline code, use a relative path or the
  drive form (`cygpath -m`, `pwd -W`); a program reading `/d/…` there creates folders under the drive root, outside
  the project.
- Only the assignment, nothing "improved along the way." A deviation from the existing style
  needs a real reason — state it in the report instead of doing it quietly.
- Build what the assignment describes or what was chosen. An idea of your own (an extra visible text, a restriction or
  refusal, something hidden from the user) goes into the report as a question, never into the code on an assumption.
- Respect the layer separation and shared types from `docs/project/coding_rules.md`; no untyped
  "whatever" (`any` or its equivalent).
- New migrations are versioned and idempotent (naming convention: `docs/project/coding_rules.md`
  § stack-specific).
- An assignment growing well beyond what was scoped gets reported early, with what already
  stands and a split proposal, instead of being worked through silently. The same applies when a
  late addition forces something finished to be thrown away.
- No half-finished state left in the repo: stopped or aborted, the tree either carries on its own
  (compiles, runs, breaks nothing) or shows no change at all — say in the report which files
  were touched and what is missing.

## Before the report

Tests and probes run in the tree the `Tests:` line names (an isolated copy, when it names one) and not
the whole suite unless it says so; the commit's checks run once before the commit, from the
orchestrator. Check first that the runner and test files exist (`docs/ai/config.md` § commands,
`docs/project/testing.md`); if not, skip the run and report it instead
of installing anything. A command running unusually long (e.g. `npx` waiting on input) is aborted and
re-run narrower. Lint and typecheck (`docs/ai/config.md` § commands) run as the assignment says; state
the result. A red test is re-run alone, never the whole suite; a run that hit a time limit or aborted
is re-run once alone, and a second time-out or abort is reported as a failure. A test that ran red is
changed only where the assignment says the human approved it or the change was planned before the test
first ran red; otherwise hand the change back. After two failed fix attempts, stop and report both
with their output (`R-code-checks-intact`).

## Report

At most 40 lines: changed files with line numbers, what and why, assumptions marked
**assumption**, anything left open. No claim of success without evidence.
