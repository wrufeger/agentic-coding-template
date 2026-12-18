# Delegation, waiting, amending — details

summary: preparing and cutting assignments, parallel splits, test runs beside a writer, the brief note, watching a long run, amending a running assignment

Detail page for `R-cost-delegate`, `R-cost-wait`, `R-cost-amend`
(`.act/rules/orchestrator/30-cost.md`). The rules keep the header lines, the prohibitions and the thresholds;
the checks' parsing details stand in `topics/checks.md` § `R-cost-delegate` and § `R-cost-wait`.

## Header lines (detail)

- `Write scope: <glob>[, <glob> ...]` is relative to the project root. `none` means read-only and is the only
  value for a role without a Write tool, which returns its result as text; a brief file is then written by the
  orchestrator. Throwaway material under `.act-local/tmp/` is free for every worker.
- `Cap: <n>` counts tool calls; a note comes at the cap, a refusal from 1.5x. Only `Cap:` may also follow a
  `·`, `|`, `;` or `,` in a line; the other header lines start at the start of a line.
- `Tests: <glob>[, <glob> ...]` names the files and folders the runs really read, never a parent folder of them:
  a broad line blocks parallel builders through `worker-scope-overlap`. The runs work in the task's throwaway
  folder (`R-work-throwaway`), with `TEMP`/`TMP`/`TMPDIR` pointed there where the project's test runner allows
  it; what a test tool puts in the system temp on its own stays allowed.
- Tier: it follows from the role; a `Tier:` line names a deviation only; more reasoning is
  `builder-high`/`reviewer-high`. The estimate (`~<n> min · ~<n> tkn fresh · ~<n> tkn cache`, wall-clock minutes,
  from `python .act/scripts/usage.py --estimates`) is given from `standard` up.
- `Depends on: <whose result>` only where the assignment reads another worker's result; the orchestrator
  starts it after that worker has ended.
- Cap defaults, pattern syntax and limits: `topics/checks.md` § `R-cost-delegate`.

## Preparing an assignment

Before a `builder` assignment, find the tests, probes and checks that already pin the behavior concerned and name
their assertions in the assignment; decide the design's edge cases first or ask the human; state each check
criterion as a command with its expected output. When the assignment alters a shared type or the signature of a
function, look up where the code uses it (skip generated output, installed packages and caches) and list each use
as `path:line`; a file found there either joins the `Write scope:` or the assignment says why it stays out.

### Boundary cases

Go through this list before each `builder` assignment. Name every case that can occur there, with the result you want;
leave out what cannot occur. Most rework for a missing boundary case comes from one of these lines.

- **Input values:** empty, missing or null; exactly on a limit, one below and one above it; twice the same; another type
  than expected; marks or sections missing or in another order; non-ASCII text, a BOM, CRLF line ends.
- **Files and repositories:** file or folder missing, empty, or with a space in its path; a link; a submodule or
  worktree; uncommitted changes; a file someone else writes at the same time.
- **Shell and parser forms**, for everything that reads or builds a command: heredoc, bundled short options (`-xzf`),
  `--name=value` beside `--name value`, globs, `..`, variables and substitutions, quoting, several commands in one call,
  Bash and PowerShell.
- **Runs:** the second run on the same state, an abort halfway, two runs at once, an expired time limit, a process
  of somebody else that holds the port, the file or the lock.
- **Frame of the assignment:** every folder the work has to read is named, test folders and a second repository
  included; environment and versions; a `Cap:` that leaves room for the test runs; the tests and probes the change
  touches, also those it turns red; no sentence that contradicts another one or the `Write scope:`.

## Cutting assignments

- A judgment assignment (a verdict per entry or file) covers about 10-12 units; rework goes out as a new, short
  assignment, not to a worker whose context is full.
- Work expected to run longer than about five minutes is first checked for independent parts (test and probe
  runs, case catalogs, separate files, a review per spot) and split into parallel assignments with separate
  write scopes, the saving measured before and after. Not split: parts that write the same file, build on one
  another or would each reread the same large material.
- Tasks that touch the same files get one joint assignment first (one write scope, a higher cap, one review,
  commits by path); in sequence only when that would overload one context, with the reason stated.
- Workers reading the same material get what the orchestrator found once in `.act-local/notes/brief-<slug>.md`,
  named in each assignment.
- Exact texts (UI text, messages, acceptance criteria) are quoted verbatim in the assignment or pointed to by
  their place in the task file, never paraphrased.

## Test runs beside a writer

- No test or probe run (the full suite, a worker's probes, a review that executes something) goes against a tree
  a worker writes in at that time. The commit's checks run once after the reviews are accepted; during rework
  only the rework's own tests; a run still going when rework starts or another worker begins writing there is
  stopped and restarted on the new state.
- Parallel builders that must test while others build each test an isolated copy (clone or worktree).
- `worker-scope-overlap` refuses a start whose `Tests:` meets a running worker's `Write scope:` or the reverse;
  the orchestrator's own write or test run there only gets a note, the rest is its to keep.
- A project that sets `worker-scope-overlap` to `warn` and gives each builder its own test place (port,
  database, build folder) in `docs/project/testing.md` may keep them in one tree instead, with separate
  `Write scope:` lines: a run that breaks on another builder's unfinished file is repeated once and reported, a
  second failure is red; the full checks follow the last builder.

## Waiting for a worker (`R-cost-wait`)

- A worker reports back on its own; checking in before the estimate has clearly passed does not speed it up
  (`status-poll`, `topics/checks.md` § `R-cost-wait`).
- A worker that only announced waiting for background work that has ended will not report again: check its
  result.
- A run over about five minutes is watched with `.act/scripts/watch_run.py`; its first red attempt, an abort, a
  stall or an overrun is reported at once. When a worker drives it, the main session reads the log the assignment
  names with the tool's watch (`Monitor`); a tool without one runs it in the main session or splits it. The
  full form: `topics/checks.md` § `R-cost-wait`.

## Amending a running assignment (`R-cost-amend`)

- An addition from the human that concerns a running worker's assignment goes to that worker at once, where the
  tool can message a running worker.
- If it changes the assignment so far that one new run costs less than finishing the current one and starting a
  second, stop the worker and assign anew, passing on what it found.
- Only an addition that does not touch the running assignment waits and becomes its own assignment.
- An addition that needs a wider `Write scope:` or a higher `Cap:` always means stop and reassign: both are
  read once, at the start.
