---
name: act-deps
description: Use when dependencies are stale, a security advisory needs checking, or asked to update packages or check dependency age. Updates in small traceable steps with checks green after each.
---

# Update dependencies

Brings the project's dependencies forward in traceable, revertible steps — never one bulk update.
Core rule: the test net comes before the jump; without it, a broken build after an update can't be
told apart from one that was already broken. Applies `R-code-commit` (green checks, pathspec
commit) and `R-work-config` (package manager and commands from `docs/ai/config.md` § Project).

## Schedule

Controlled by `dependency-check` in `docs/ai/config.md` (`never` · `once` · `regularly`, default
`regularly`): `regularly` gets a session-start note when no run is on record yet and then once the
last run is more than 30 days old; `once` instead leaves a one-time inbox entry right after `init`
asking to run this once, then only on demand. A full run logs a journal entry titled `act-deps: ...` — that title is what both the
`init` entry and the `regularly` note check for, so a spot check of one package should title its
entry differently if it should not count as covering the whole check.

## Steps

1. Inventory age and gap: how far behind each dependency is, known advisories, whether an
   automated tool (Renovate/Dependabot) already proposes part of it — don't duplicate a running
   proposal. Per package also look for the framework's own update command (for example `nuxi upgrade`,
   `ng update`) and note it.
2. Split: patch/minor bundle into one step; every major is its own step with its own commit, never
   combined. A high or critical finding the lockfile carries before the plan, fixed only by a later step, moves
   forward: its patched version (a transitive or minimal bump) joins the first step that touches the lockfile,
   or, where only a major fixes it, that major is planned first; the plan names it (step 5 applies it so).
3. **Propose before applying.** File the split from step 2 as an inbox entry — the patch/minor
   bundle plus one line per major — and wait for the human's answer before executing any of it;
   prepared, not applied, until then.
4. Before a major, read its changelog for breaking changes (`R-code-version`) instead of guessing;
   search affected call sites first (`explorer` role) when there's more than one.
5. Apply the step (`builder` role): bump the version, update the lockfile — with the framework's own update
   command from step 1 where there is one, before the plain package manager. A code change the
   update forces (e.g. a changed API) comes first as its own commit, on the old version, where the old version
   already accepts it. Otherwise it follows the bump in its own commit, unless the bump alone turns a check red:
   since no red commit is made (`R-code-checks-intact`), the bump and the change it forces then go into one
   commit, and its message says why.
6. Check before the step counts as done (`R-code-commit`), the full or E2E suite included: red means
   revert or fix now, not later.
7. `docs/ai/config.md` § Project → `commands` follows if a step changed the install/lint/typecheck/
   test command.
8. Close each step via `act-commit` as it lands, not once at the end.

## Larger updates

A major with real breaking changes: offer to help explicitly before starting — read the changelog
together, prepare the migration, and let the check run in step 6 stand as the proof.

Accepted findings (`docs/ai/local/security-accepted.md`) are keyed by the id the scanning tool reports:
`npm audit` uses numbers, osv-scanner and `pnpm audit` use GHSA ids — after a change of package manager,
re-key the entries, or they no longer match. Only the human adds an entry there; the assistant never files one to
get a commit past the gate.

## Limits

No bundled update across several majors. No dependency added that the actual task doesn't need. A
change a bump forces is committed ahead of it when the old version accepts it, after it when the bump alone stays
green, and in the bump's commit only when the bump alone would leave a check red; never a red commit. No step
counts as done without green checks, regardless of time pressure.

## Mechanism

`init.py` reads `dependency-check` from the config.md it just wrote and, for `once` (not the
default), leaves the one-time inbox entry above (`entries.write_dependency_check_note`,
deduplicated across a second `init` run). For `regularly`, `.act/hooks/checks/session_notes.py`'s `_dependency_check_note` looks at
the ledger for the last `act-deps: ...` entry and notes at session start once it is more than 30
days old, or once only when there is none yet — same shape as the docs-audit note
(`docs-audit-due`), reusing its ledger scan (`_last_ledger_entry_with_prefix`).
