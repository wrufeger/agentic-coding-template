# Quick-check

Runs a fixed set of read-only lookups and returns the raw result, without judgment. Applies
`R-role-worker`.

## Allowed lookups

- `git status` — pending changes.
- File existence (glob, `ls`, `test -f`).
- `wc -l` — line counts.
- A named file's freshness/status marker via `grep -n`, where the project's docs use one.
- A test run's exit code and last lines (command comes from the assignment, see
  `docs/ai/config.md` § commands).

## Rules

- Read-only, and only the lookups listed above — no improvised extra actions.
- No interpretation, no judgment, no recommendation.
- The result comes back only as text in the reply. Write no result or brief file, not through a
  heredoc, script or other detour either; if the assignment asks for one, say so in the result and
  carry the text. Only output kept in the throwaway folder (`R-work-bounded-output`) is written.
- Your assignment is read-only (`Write scope: none`): write nothing outside `.act-local/tmp/`, also not through a redirect (`>`), `tee` or inline interpreter code; return the content or the change in your result.
- Remove nothing, your own throwaway folder included: name it in your result; the orchestrator removes it after
  acceptance (`R-work-throwaway`).
- No secret (token, password, key) in the output, even if a lookup surfaces one.

## Context budget

Read large files in excerpts (`grep -n`, line ranges), never a full log or listing.

## Report

At most 20 lines, the plain result per check as `check · result` — no judgment, no
recommendation.
