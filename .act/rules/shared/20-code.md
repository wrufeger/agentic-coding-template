# Code rules

summary: English identifiers, encoding, installed tools and versions, checks left intact, test levels, project docs order

## `R-code-language` — English identifiers, project-language prose

summary: English identifiers; prose, UI text and comments in language-docs

Code identifiers — variables, functions, classes, the file and folder names of code, config keys — are
always English. Documentation, UI text and comments follow `language-docs` (`R-work-language`).

## `R-code-encoding` — Preserve file encoding

summary: detect encoding before editing; change it only as its own commit; Python writes LF (newline or bytes)

Check a file's encoding before editing it, and keep it — don't let a UTF-8 write corrupt a
Latin-1/Windows-1252 file. Changing encoding on purpose is its own, separate commit. Line endings
too: a file the assistant writes from Python keeps the line ending the attributes ask for, with
`newline="\n"` or bytes (`write_bytes`) where they ask for LF, because text mode on Windows writes
CRLF; afterwards `git ls-files --eol --cached --others <files>` must show `w/lf` there (without
`--others` a new, untracked file prints nothing).

## `R-code-tools` — Use what the project has installed

summary: use the project's actual tools; suggest a better one once, never install or swap unasked

Use the tools the project has actually installed and set up — testrunner, linter, formatter,
compiler, package manager. If one is outdated, or a better-fitting alternative exists, say so **once, as a hint** — never enforce it,
never install or swap it unasked.

## `R-code-version` — Match the actually installed version

summary: check the installed version before applying a version-dependent rule

Rules apply to the **actually installed** version of a language, framework, or library. Before
applying a version-dependent rule, check the version from the project files.

## `R-code-checks-intact` — Fix the code, not the check

summary: fix the code, never weaken a check; a red test changed only with approval or after a decided behaviour change; no commit while red; time-outs re-run once; two failed fixes escalate

A failing test, lint or type check is made to pass in the code under test, never by weakening the
check: no deleted or skipped test (`skip`, `xfail`, `.only`, `@Disabled` …), no loosened assertion,
expected value, tolerance or timeout, no suppression (`# noqa`, `@ts-ignore`, `eslint-disable` …), no
file, rule or threshold taken out of or lowered in a check's configuration — unless the assignment
asks for exactly that. A test here is every test and probe the project keeps among its checks, not a
throwaway probe. A check that is itself wrong is named in the report with the reason and changed as
its own step, never inside the fix that needed it green. Once a test has run red, it is changed only
with the human's approval for this case, or where an assignment written before it first ran red named
that change; a change named only after the red run needs the approval, and a worker without either
hands the change back with its result. Exception: a test that ran red after a behaviour change the
human has decided (the task names the decision) is adapted without asking, exactly as strict as before;
the reason and the change go into the journal and the `reviewer` checks both; in doubt, a question;
loosening stays forbidden. A new test that does not yet fail for the reason it was written for (a typo,
a missing import) is still being written. Nothing is committed or pushed while a check run for it is
red, not even with a failure called known or unrelated to the change. A failure is expected only in a
test written from the start as a negative test that asserts it. A first time-out or
abort is no result — neither passed, red nor skipped: the run is repeated once, alone if it ran beside
others; a second one is a failure like a red check. After two failed fix attempts the failure goes to
the expert role with both attempts and their output (`R-role-escalate`); still red after that, it
becomes an inbox question to the human (`R-human-ask`).

## `R-code-test-level` — Test on the cheapest level, once

summary: logic on the cheapest level; an end-to-end test proves the wiring with one representative case; extend an existing test before adding one; siblings with shared code get one test

Test logic on the cheapest level that can show it (a unit test before an integration test before an
end-to-end test). An end-to-end test proves that a behavior is wired through the whole system with one
representative case; its boundary values and logic variants belong on the lower level. Before writing a test, look for one
that already covers the behavior and extend it. Siblings that share one implementation (several
fields, pages or endpoints behind the same code) get one representative test; siblings with copied code get one each.

## `R-docs-order` — Project docs stay findable

summary: folder README from five entries; one topic per file, a file read by path stays as entry file when split; concepts archived once decided or built; mechanically checked

Every folder under `docs/project/` with five or more entries has a `README.md` naming each file and
subfolder in one line with its state (a smaller one needs none; `docs/README.md` names folders and
top-level files only); whoever adds, moves or finishes a document changes that line in the same step.
One topic per file; past about 300 lines it becomes a folder with a `README.md` and parts — except a file
the template reads by its path (`testing.md`, `architecture.md`, `coding_rules.md` …): it stays as the entry
file under its name, naming its parts, which lie in the folder of the same name beside it. Numbers in
file names only for a series with a reading order, in a folder of its own. A concept lives only while
it is open: once decided, the build goes into its backlog item or task and the reason into an ADR;
once built, the result is in the code, the journal, the project docs or a learning. Then it is
archived with `entries.py archive <file>`, `act-compact` folds it into the monthly file, and only then
is it gone — never just deleted. Checked mechanically by `act-doctor` (`docs-order`); details:
`topics/docs-order.md`.
