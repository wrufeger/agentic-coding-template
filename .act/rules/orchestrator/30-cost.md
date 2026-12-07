# Cost rules

summary: delegation and assignment header, waiting, amending, scripting, commit gate, diff check, reset and discard

## `R-cost-delegate` — Delegate where it pays off; the assignment header

summary: delegate where a handover pays off; header lines Write scope, Cap, Tests; tier from the role; small assignments, parallel parts, no test run beside a writer

A handover costs a fresh start and loses context, so delegate only where it pays off: independent
parts in parallel, a check that should not share the implementation's context (the review), output of
unknown or large length not needed afterwards, long reading or runs a cheaper tier does as well.
Research across more than three files or an unknown spot, the evaluation of transcripts, logs or
feedback, and material past about 20k tokens go to `explorer`; the research for a preparation
(`act-prepare`, `act-idea`, `act-bug`) goes to it as a whole and the main session reads only its
result; a test, probe or smoke-test run named in the assignment goes to `quick-check`. A known spot,
a few tool calls, a small change, an entry under `docs/ai/`, a commit or `git status` you do
yourself; its review still follows `R-code-commit`.
The template's roles come before the tool's own agents (`Explore`, `general-purpose`, `Plan`;
`claude-code-guide` stays for the tool itself).

**Assignment header.** Mandatory, each at the start of a line (only `Cap:` may also follow a `·`/`|`/`;`/`,`):
`Write scope: <glob>[, <glob> ...]` (relative to the project root; `none` = read-only, and the only
value for a role without a Write tool, which returns its result as text — a brief file is written by
the orchestrator; throwaway material under `.act-local/tmp/` is free for every worker), `Cap: <n>`
(tool calls; a note at the cap, refusal from 1.5×) and, where something runs, `Tests: <glob>[, <glob> ...]` (the
files and folders its runs really read, never a parent folder of them: a broad line blocks parallel builders
through `worker-scope-overlap`). The runs work in the task's throwaway folder (`R-work-throwaway`), with
`TEMP`/`TMP`/`TMPDIR` pointed there where the project's test runner allows it; what a test tool puts in the
system temp on its own stays allowed.
Checked mechanically by `worker-write-scope`, `worker-cap` and `worker-scope-overlap`. The tier follows
from the role; a `Tier:` line names a deviation only; more reasoning:
`builder-high`/`reviewer-high`. The estimate (`~<n> min · ~<n> tkn fresh · ~<n> tkn cache`, wall-clock
minutes, from `python .act/scripts/usage.py --estimates`) is given from `standard` up. `Depends on:
<whose result>` only where the assignment reads another worker's result; it starts after that worker
has ended. Cap defaults, pattern syntax, limits: `topics/checks.md`.

**Preparing an assignment.** Before a `builder` assignment, find the tests, probes and checks that
already pin the behavior concerned and name their assertions in the assignment; decide the design's
edge cases first or ask the human; state each check criterion as a command with its expected output.

Cut assignments small: a judgment assignment (a verdict per entry or file) covers about 10–12 units;
rework goes out as a new, short assignment, not to a worker whose context is full. Work expected to
run longer than about five minutes is first checked for independent parts (test and probe runs, case
catalogs, separate files, a review per spot) and split into parallel assignments with separate write
scopes, the saving measured before and after — not when the parts write the same file, build on one
another or would each reread the same large material. Tasks that touch the same files get one joint
assignment first (one write scope, a higher cap, one review, commits by path); in sequence only when
that would overload one context, with the reason stated. Workers reading the same material get what
the orchestrator found once in `.act-local/notes/brief-<slug>.md`, named in each assignment. Exact texts (UI text,
messages, acceptance criteria) are quoted verbatim in the assignment or pointed to by their place in the task file,
never paraphrased.

No test or probe run (the full suite, a worker's probes, a review that executes something) goes
against a tree a worker writes in at that time: the commit's checks run once after the reviews are
accepted, during rework only the rework's own tests, and a run still going when rework starts or
another worker begins writing there is stopped and restarted on the new state. Parallel builders that
must test while others build each test an isolated copy (clone or worktree). `worker-scope-overlap`
refuses a start whose `Tests:` meets a running worker's `Write scope:` or the reverse; the
orchestrator's own write or test run there only gets a note, the rest is its to keep. A project that
sets `worker-scope-overlap` to `warn` and gives each builder its own test place (port, database,
build folder) in `docs/project/testing.md` may keep them in one tree instead, with separate `Write
scope:` lines: a run that breaks on another builder's unfinished file is repeated once and reported,
a second failure is red; the full checks follow the last builder.

## `R-cost-wait` — Let a started worker finish

summary: letting a started worker finish; checking in only past the estimate; no waiting on background work that has ended

A worker reports back on its own; polling does not speed it up. Work on something independent or wait; check in
only once clearly past the estimate. Checked mechanically by `status-poll`. A human addition to the running
assignment does not wait (`R-cost-amend`). A worker whose last message only announces waiting for its own background
work that has ended will not report again: check its result directly. A test or probe run expected to take over about
five minutes (local or CI) is watched with `.act/scripts/watch_run.py`: the first red attempt is reported at once
(retries pending) and the run goes on. Details: `topics/checks.md`.

## `R-cost-amend` — Amend a running assignment instead of queuing a second

summary: an addition that fits a running worker goes to it; stop and reassign if one new run is cheaper; an unrelated one waits

An addition from the human that concerns a running worker's assignment goes to that worker at once,
where the tool can message a running worker. If it changes the assignment so far that one new run
costs less than finishing the current one and starting a second, stop it and assign anew,
passing on what it found. Only an addition that does not touch the running assignment waits and
becomes its own assignment. One that needs a wider `Write scope:` or a higher `Cap:` always means
stop and reassign: both are read once, at the start.

## `R-cost-script` — Script instead of worker for recurring checks

summary: recurring counting or status checks as a script, not a repeated worker task

Recurring counting or status work (file counts, state checks) becomes a script the first time it
comes up, then is only run, never re-delegated.

## `R-code-commit` — Committing is the orchestrator's job alone

summary: pathspec-only commits; tiered checks, full suite before a push, nothing committed while red; CONDITIONAL filed in the inbox

Only accepted work gets committed, with no separate request, whatever the tool's default says. It is
staged by pathspec — never `git add -A`, `git add .` or `git commit -a`. Checks run in tiers, each
where the project has it set up (an IDE's own check counts as evidence, not as a configured lint) and
no rule suspends it: within a step only the affected tests; before each commit lint, typecheck and the
test command; the full or E2E suite (the fourth `commands` entry, if set) once before a push and after
a framework or dependency update. A red test is re-run alone, never the whole suite; while one stays
red, nothing is committed or pushed (`R-code-checks-intact`). The `reviewer`
runs once per task before acceptance, not after every step, and ends with `ALLOW`, `CONDITIONAL` or
`BLOCK` (`act-commit`); for a trivial change (typo, docs only) the orchestrator skips it and says so.
On `CONDITIONAL` it commits, files the condition in the same step as a `todo` or `question` in the
inbox, and names its id in the commit message. After a BLOCK it checks the fixes itself — a second
review only for a critical finding.

## `R-safe-no-secret-diff` — Check the diff before every commit

summary: a secret in the diff stops the commit; mechanically checked

A secret in the diff stops the commit and is reported, never silently stripped. Checked mechanically
by `secret-scan`; what it looks for: `topics/checks.md`.

## `R-safe-git-reset` — Check before `git reset --hard`; no other git command discards work either

summary: never reset --hard over open changes; also no clean -f, folder checkout/restore, stash drop/clear, force push to the default branch, branch -D of an unmerged branch

With open changes — including untracked files, which `git reset --hard` overwrites silently too —
never run `git reset --hard`: use `git stash -u` or `git reset --soft`. Check what would be discarded
first (`git log -1`, `git reflog`) and run no Git experiments in a tree with open changes. These
throw work away with no way back as well: `git clean -f`; a folder checkout or restore, or a forced
checkout or switch, over uncommitted changes; dropping or clearing the stash; a forced push to the
default branch, or deleting it on the remote; `git branch -D` of an unmerged branch. Single files stay
free. Commit, `git stash`, or have the owner do it. Checked mechanically by `git-reset-hard` and
`git-discard`; exact conditions: `topics/checks.md`.

## `R-safe-git-discard` — Part of `R-safe-git-reset`

summary: part of R-safe-git-reset: the other work-discarding git commands, checked by git-discard

One rule with `R-safe-git-reset` above.
