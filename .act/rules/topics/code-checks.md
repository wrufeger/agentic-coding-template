# Checks, tests, commits and encoding — details

summary: forms of weakening a check, the decided-behaviour exception, time-outs and escalation, commit tiers and reviewer verdicts, test levels, line endings

Detail page for `R-code-checks-intact`, `R-code-test-level`, `R-code-encoding` (`.act/rules/shared/20-code.md`)
and `R-code-commit` (`.act/rules/orchestrator/30-cost.md`). The rules keep the prohibitions and thresholds.

## Weakening a check (`R-code-checks-intact`)

- Forms that count as weakening: a deleted or skipped test (`skip`, `xfail`, `.only`, `@Disabled` …), a loosened
  assertion, expected value, tolerance or timeout, a suppression (`# noqa`, `@ts-ignore`, `eslint-disable` …), a
  file, rule or threshold taken out of or lowered in a check's configuration. Allowed only where the assignment
  asks for exactly that.
- A test here is every test and probe the project keeps among its checks, not a throwaway probe.
- A check that is itself wrong is named in the report with the reason and changed as its own step, never
  inside the fix that needed it green.
- Once a test has run red, it is changed only with the human's approval for this case, or where an assignment
  written before it first ran red named that change. A change named only after the red run needs the approval; a
  worker without either hands the change back with its result.
- Exception: a test that ran red after a behaviour change the human has decided (the task names the decision) is
  adapted without asking, exactly as strict as before. The reason and the change go into the journal and the
  `reviewer` checks both; in doubt, a question. Loosening stays forbidden.
- A new test that does not yet fail for the reason it was written for (a typo, a missing import) is still being
  written, not red.
- A failure is expected only in a test written from the start as a negative test that asserts it. "Known" or
  "unrelated to the change" is no reason to commit or push on red.
- A first time-out or abort is no result — neither passed, red nor skipped. The run is repeated once, alone if it
  ran beside others; a second one is a failure like a red check.
- After two failed fix attempts the failure goes to the expert role with both attempts and their output
  (`R-role-escalate`); still red after that, it becomes an inbox question to the human (`R-human-ask`).

## Committing (`R-code-commit`)

- Tiers, each where the project has it set up (an IDE's own check counts as evidence, not as a configured lint):
  within a step the affected tests plus lint and typecheck; before each commit lint, typecheck and the test
  command (`commands` in `docs/ai/config.md`); the full or E2E suite (the fourth `commands` entry, if set) once
  before a push and after a framework or dependency update.
- A commit that changes only documentation or records (`docs/`, Markdown) and no code, test or configuration file may
  skip lint, typecheck and the test command; the commit report names the skip. Not where one of these commands checks
  the docs themselves (a link check, a docs build). `secret-scan` runs on every commit.
- Lint and typecheck belong to every step that changes code because they are cheap and catch what the affected
  tests miss: a fix can break the typecheck (a narrowing lost through a helper variable) while the tests stay
  green, and the failure would then show only in the full chain before the commit, after a build and smoke runs,
  so that chain runs twice. After a `BLOCK` the orchestrator checks the fixes itself at this tier, not with the
  tests alone; a second review only for a critical finding.
- A red test is re-run alone, never the whole suite.
- The `reviewer` runs once per task before acceptance, not after every step. Verdicts: `ALLOW`, `CONDITIONAL`,
  `BLOCK` (`act-commit`). For a trivial change (typo, docs only) the orchestrator skips the review and says so.
- `CONDITIONAL`: commit, file the condition in the same step as a `todo` or `question` in the inbox and name its
  id in the commit message.

## Test level (`R-code-test-level`)

- Cheapest level first: unit before integration before end-to-end. An end-to-end test proves the wiring of a
  behavior through the whole system with one representative case; boundary values and logic variants belong on the
  lower level.
- Before writing a test, look for one that already covers the behavior and extend it.
- Siblings that share one implementation (several fields, pages or endpoints behind the same code) get one
  representative test; siblings with copied code get one each.

## Encoding and line endings (`R-code-encoding`)

- Check a file's encoding before editing and keep it; do not let a UTF-8 write corrupt a Latin-1/Windows-1252
  file. Changing encoding on purpose is its own commit.
- A file the assistant writes from Python keeps the line ending the attributes ask for: `newline="\n"` or bytes
  (`write_bytes`) where they ask for LF, because text mode on Windows writes CRLF.
- Afterwards `git ls-files --eol --cached --others <files>` must show `w/lf` there (without `--others` a new,
  untracked file prints nothing).
