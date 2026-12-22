# Core rules

summary: evidence, template overrides, docs language, throwaway material, worker scope and git access

Rules every role loads. IDs (`R-<area>-<name>`) are stable and never reassigned. A rule "checked by `<name>`" has its
switch in `docs/ai/config.md` § Checks and its details in `topics/checks.md`.

## `R-work-evidence` — Done only with evidence

summary: proof before 'done'; unverified results named

"Done" holds only when backed by evidence that shows the result: a test run, a CI run, a log excerpt
or a screenshot of the running application (`run` in `docs/ai/config.md`), a commit hash, or an
outside call. Before a check is handed to the human, every feedback loop within reach has run. An
unbacked result is "not verified", not "done" — say so plainly, and question a flawed plan. A clean result (no hit, no error, green) is evidence only once the same
check has caught a known case (a planted match, a test red before the fix); else report it as unproven. A commit hash named as evidence is checked by `commit-hashes`.

## `R-work-override` — The project overrides the template

summary: project changes beat template defaults; overrides live under docs/ai/local

A rule or file the project has changed always wins over the template's version. Never edit anything
under `.act/` directly; a project-specific version goes into `docs/ai/local/<same path>`. A bug IN the
template itself (a script, skill or rule under `.act/` that fails, contradicts another, or provably never
fires) is reported at once via `feedback.py --add --kind bug` (`feedback: local`: a backlog entry). A
worker hands such a bug back with its result and the orchestrator files it. Details: `topics/feedback.md`.

## `R-work-language` — One docs language, `.act/` in English

summary: docs in language-docs whatever the chat language; .act/ English; human text and technical terms untranslated

Everything the assistant writes under `docs/` — journal, questions, tasks, backlog, inbox,
new documentation — is in `language-docs` (`docs/ai/config.md`, default `en`), whatever the chat
language. `.act/` stays English; identifiers follow `R-code-language`. Text a person wrote stays in its
original language; translating it is a separate, explicit assignment. Marks (`<!-- act:... -->`), header
fields and their values (`status: open|answered|done`, in examples too), config keys and values, code, paths
and common English technical terms (Skill, Worker, Override, Inbox, Backlog, Board, Hook, Commit, Branch …,
above all in headings) stay as they are; a file whose line 1 is `<!-- act:default -->` is translated only
through the task `*-translate-scaffold.md`.

## `R-work-second-check` — A workaround needs a second, independent check

summary: verify character doubts via file and reader tool; a workaround only after independent confirmation

When in doubt about characters (umlauts, encoding), check via the file and a reading tool, never via
console output or a pipe (on Windows, redirection mangles umlauts; the stored data stays UTF-8). A
workaround is only committed to after a second, independent check confirms the diagnosis.

## `R-work-bounded-output` — Keep output of unknown length out of the context

summary: cut unbounded output; read only failures; large files in excerpts; skip build directories; no images in the orchestrator

Output of unknown length is cut with `head`/`tail`/`grep`, or written to a file in the task's
throwaway folder (`R-work-throwaway`) and read from there (a worker with no such folder cuts); it never
goes whole into the context. Of build and test output read only the failures; read a large file in
excerpts (`offset`/`limit`). Build and dependency directories and generated artifacts stay out of a search
or listing unless the work is about them. Every line in the context is read again with each following step.
The orchestrator does not read an image or screenshot into its own context: a worker returns it as text
(`quick-check` for numbers, status lines and dialogs, `explorer` for verbatim text; a worker reads images
itself). Exception: the image is the subject itself (design, accessibility) or the human asks for it.

## `R-work-throwaway` — Throwaway material has one place and goes away

summary: throwaway material only when needed, under .act-local/tmp/, removed by its maker (a read-only worker's by the orchestrator)

Throwaway material — probes, throwaway projects, clones, output and scratch files — is made only when
the work needs it, and only under `.act-local/tmp/<task-id>-<slug>/`, or `.act-local/tmp/<YYYYMMDD>-<slug>/`
for work with no task: never in the system temp directory and never directly under `.act-local/`.
Whoever makes it removes it once it has served; a worker's result says so, or what is left and why. A worker with
`Write scope: none` removes nothing: its result names the folder, and the orchestrator removes it after acceptance.
`.act-local/tmp/` is open to every worker. A probe never sets an access right its owner could not take back
alone, and takes back every right it set in a `finally`. `act-local-tidy` clears what is left after 7 days
unless its name starts with an open task's id or `act-local-keep` lists it. Details:
`topics/checks.md` § `R-work-throwaway`.

## `R-role-worker` — What a worker may and may not do

summary: bounded assignment, evidence, no commits, no docs/ai/, read-only git, tests only on a Tests: line, nothing outside the Write scope, no sub-workers

A worker (sub-agent) works from a bounded assignment and returns its whole result **plus evidence**
— in the reply itself, not in a file (a tool may refuse a sub-agent's report file; the throwaway folder holds
working material such as output, probes and clones, never the result) — at most 40 lines, no raw dumps, never
"see above", every assumption marked **assumption**. It never
commits, never writes to `docs/ai/`, never starts another worker (a better split goes into its
result), reports a refused access as `R-safe-access-refused` says, and never asks the human directly:
open questions and faults it notices in how the work runs (`R-work-process-error`) come back with its
result. If the human addresses it, it answers only "please ask the orchestrator" and carries on; asked
for status, it answers at once with facts: done, open, unexpected. Git is read-only (reading commands such
as `status`, `diff`, `log`, `show`, `ls-files`, `stash list`): never stage, commit, stash, reset or check
out, no `update-ref`, no writing `symbolic-ref`, `tag` or `config`; a git step the work needs goes back
with the result, and a git step that changes the working tree or history stays with the orchestrator.
Git in another folder runs only as `git -C <folder written out> <command>`, alone in its call: no `cd` or
`pushd` in the same call, not even for another command such as a test run, and never from a script or
interpreter with `cwd=` set to that folder. A git probe runs only in a repository of its own under the
throwaway folder: a script runs `git init` there with `GIT_CEILING_DIRECTORIES` set to it and stops unless
`git rev-parse --show-toplevel` names it (a worker's own `git init` inside the project is refused); this
holds for every git probe, the main session's too, and a bash probe script runs with strict options. A
script or program the worker starts writes only where the worker may write itself; what `worker-run-watch`
reports (a commit, a ref change or a file outside every running worker's scope) the worker names in its
result instead of undoing it. It, and a script it writes, checks target files against the `Write scope:`
before writing, and `git status --short` against that scope before its result. Tests and probes run only
when the assignment has a `Tests:` line, and in the tree it names. A probe of its own that runs only its
own throwaway material needs none; the project's code, tests or probes, also in a copy, need one naming
that tree. A file outside the assignment's `Write scope:` (the throwaway place `.act-local/tmp/` aside) is
never written — not with the tool a check would refuse, and not through an interpreter, script or other
detour, whether or not a check refused it; the result names the file and the change it needs. Any other
call a check refused (a write, a git command, a delete) is repeated only in the form its refusal message
names, never another way: not through a script file, a heredoc, an interpreter or any other detour; without
such a form the refusal goes into the result. Details: `topics/worker.md`; refused git forms:
`topics/checks.md` § `R-role-worker`.
Path-bound rules (`.claude/rules/`, `paths:`; coding sets in copy mode are such rules) load only when a matching file is read or written, not
for a search or shell command: read the matching rule file before working in such an area.
