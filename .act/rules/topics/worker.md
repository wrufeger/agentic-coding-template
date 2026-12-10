# Worker details

summary: git probes, scripts a worker starts, scope checks and the Tests line: mechanics of R-role-worker

Detail page for `R-role-worker` (`.act/rules/shared/00-core.md`).
The prohibitions stay in the rules; this page holds the mechanics. The refused git forms and the checks
`worker-git-write` and `worker-run-watch` are in `checks.md` § `R-role-worker`.

## Git probe in a repository of its own

A git probe runs only in a repository of its own under the throwaway folder. The probe (a script; a worker's own
`git init` inside the project is refused) runs `git init` there first with `GIT_CEILING_DIRECTORIES` set to that
folder, and stops unless `git rev-parse --show-toplevel` names that folder. This holds for every git probe, whoever
starts it and where (main session, a clone). A probe script written in bash runs with strict options (`CR-bash-basics`).

## Scripts and programs a worker starts

A script, interpreter or program the worker starts writes only where the worker may write itself. After a call of a
script file, a module, Python or Node with inline code (`-c`, `-e`) or a program from standard input, or a script run
by path, `worker-run-watch` reports a commit, a ref change or a file outside every running worker's scope; the worker
names that in its result instead of undoing it.

## Scope checks

A script or worker that writes files checks its target files against the `Write scope:` before writing, and
`git status --short` against its own scope before its result.

## Tests and probes

Tests and probes run only when the assignment has a `Tests:` line, and in the tree it names. A probe the worker writes
for the assignment that reads and runs only its own throwaway material needs no `Tests:` line; running or importing the
project's code, or the project's tests or probes, also in a copy, needs one naming that tree.
