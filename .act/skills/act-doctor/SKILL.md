---
name: act-doctor
description: Use to check for drift against the template, after an update, or when asked whether local overrides still make sense. Cheap mechanical checks by default. Not for performing an update - use act-update.
---

# Reconcile against the template

Two parts, kept apart because of cost: the mechanical half is cheap and runs on its own; the content half needs a
model and runs only on request or for what an update just touched.

## Mechanical (always, cheap)

`python .act/scripts/doctor.py` — what it checks and its options (`--inbox`, `--json`, `--accept ID`,
`--accept-all`): `--help` and the script's header. `update.py` runs it as its step 8; running it again afterwards
is redundant unless something was fixed in between. A stale override is accepted (`--accept`) only once the human
has read the changed template text; a local skill override is kept with `--accept skill:<name>`.

Optional: `agnix`, an external linter for agent files, may be run as a second opinion, never installed unasked
(`R-code-tools`). Its stock rules `XML-001`, `REF-001`, `CDX-AG-005` and `CC-AG-019` raise known false alarms
here (placeholders, `.act/bridges/` sources, the role fields `tier`, `reasoning`, `variant-of`); switch them off
and read the rest as hints. `doctor.py` decides.

## Content (on request, or for rules and skills an update just changed)

For each new or changed template rule ID **and skill**, compare it against the project's own rules (the sections
marked `act:own-rules` and `act:overrides` in `docs/ai/local/rules.md` and `docs/project/coding_rules.md`, `replaces`
entries), its overrides under `docs/ai/local/` and its own skills — only that cross-product. After an update,
`act-update` bundles all hits into one question (its step 6). Same comparison, other direction, for two
projects' own rules on `act-load-settings`. Three findings, three offers, **never a silent fix**:

- **matches** the template rule → offer to drop the project's own rule and check the template one.
- **goes beyond** it → offer to trim the project's rule to the remainder (diff proposed, the wording stays the
  human's).
- **contradicts** it → report only; the project's rule still wins, but the human should know.

Also flag a widely applicable own rule as a template candidate (never sent on its own — `act-feedback`'s consent
and the `feedback` setting govern any send).

## Result

Never a rewritten file (`R-work-record-now`). What needs the human's choice is an entry in `docs/ai/inbox/`: a
finding of the content half, one entry per kind with a list (the fix needs the human's choice per item); from
`doctor.py --inbox` one question per group of findings with a choice and one per tier proposal, with the role's
numbers in the question. Findings without a decision are no inbox report: `--inbox` writes them as one journal entry,
`docs/ai/work/ledger/<YYYY-MM-DD>-doctor-findings.md`, only when the set of findings changed since the last run (an
unchanged set writes nothing and says so). Settings the scaffold has and `docs/ai/config.md` lacks become one task for
the assistant, not a todo.

For `entries-stale` findings, read each named entry and propose per entry one of: keep (still valid: add a dated
history line), update (bring it up to date), archive (`entries.py archive`), or ask. Put all of them into one inbox
question (`entries.py new question …`); never archive before it is answered.

## Last step

Record the run: `python .act/scripts/recurring.py done act-doctor` (sets the next due day in
`docs/ai/recurring.md`; it says so and changes nothing when the project does not list the task).
