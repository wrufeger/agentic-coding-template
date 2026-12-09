---
name: act-audit-docs
description: Use after a feature wave, before a handover, or when docs/project might be stale or contradict the code (architecture, coding rules, testing, features, decisions). Brings outdated entries in line with the actual code. Not for template drift - use act-doctor.
---

# Audit docs/project against the code

`docs/project/` describes the actual state, not the plan — this skill closes the gap between the
two. Whether the project still matches the template's own `.act/` is a separate concern, covered
by `act-doctor`.

1. `git status` and `git diff --stat -- docs/project`: sight open changes from earlier sessions
   first.
2. **Plan, check, compare, correct.** Each lettered part finishes before the next one starts.
   - a. *Leave out.* Read `docs-audit-exclude` (`python .act/scripts/config.py docs-audit-exclude`; no row counts as
     `none`): `none`, or comma-separated patterns relative to the project root (`*` within a name, `**` for any
     depth; a pattern also covers everything below a match). Matching files and folders are not audited, not
     compared and not corrected. Name in the plan which ones were left out.
   - b. *Planning table.* List the docs files (`docs/project/` and `docs/README.md`, minus what a. left out) with, per
     file, its data-as-of line (`grep -n -i -E "data as of|datenstand"`; none when absent) and the age since its last
     commit (`git log -1 --format=%cs -- <file>`, in days from today). Show the table before the first checker starts.
   - c. *Files -> sources.* Make a table of docs file -> the code, configuration and decisions (ADRs) it describes.
     Group the files by that table (files sharing sources go together; one group per doc area on a larger project).
   - d. *Check.* One `explorer` per group, built from the table rows of that group: what actually exists (modules,
     endpoints, tables, commands, tests, configuration), each claim backed by `<path>:<line>` (`R-role-worker`).
     The groups may run in parallel. Every checker returns the same fixed format, nothing else: a table
     `Statement | Verdict | Evidence`, verdict `holds` / `does not hold` / `not found` / `not readable`, evidence
     `<path>:<line>`, at most 40 rows, deviations first. With more than 40 deviations: the 40 most important and one
     last line with the count of the rest. A statement without a row counts as not found. After the table a
     section `Security observations` (see step 7).
   - e. *Unreadable files.* A file a checker cannot read (blocked, unreadable encoding, missing) is a row with
     verdict `not readable` and the reason, not a detour: no second try with other words, another tool or another
     path (`R-safe-block`; a blocked call is logged as `topics/safeguards.md` says). Its statements stay unverified:
     the file is neither corrected nor given a new date.
   - f. *Contradictions.* One more `explorer`, after all groups have reported, compares statements about the same
     topic across the docs files, also across groups, and lists each contradiction with both places (`path:line`).
     Source of truth in this order: code and configuration, then decisions (ADRs), then the docs themselves; a
     contradiction only docs are left for is reported as such, not decided. A contradiction is a finding of its own.
   - g. *Correct.* `doc-writer` per group compares that group's table (and the contradictions that touch its files)
     against its docs and corrects them directly; where the source of truth settles a contradiction with
     `path:line`, the place in the group's files changes, otherwise it stays and is reported. Per group the
     checker comes first, then its doc-writer, never both within the same group at once; groups may run in parallel
     with each other.
3. Fold in what the wave produced: a new interface or table into `architecture.md`/`features.md`,
   a newly learned convention into `coding_rules.md`, changed test commands, conventions and coverage into
   `testing.md` (no run log: the history of runs belongs in the journal entry of the task, `testing.md` keeps at
   most the latest result), a severe failure into `docs/project/incidents/`. Maintaining `testing.md`: check that
   the runner it names actually exists and that its command isn't interactive (no unattended install prompt), same
   check as before any test run (`.act/agents/builder.md`). When the wave produced something that has no document yet
   (a decision, an interface, a deployment way), `.act/formats/documents/README.md` says which scaffold fits. Also check `glossary.md`: add terms the wave
   introduced, drop or correct entries the code no longer matches.
4. **Structure** (`R-docs-order`, details `.act/rules/topics/docs-order.md`). Run `python .act/scripts/doctor.py`
   and read the `docs-*` findings: a folder or file without its index line, an index line without a file,
   a dead link, a decided concept still lying around. Fix them in this order: a file that sits in the wrong
   place is moved with `python .act/scripts/move_doc.py <from> <to>` (plan first, then again
   with `--apply`) - never by hand, the script pulls links, paths and the index line along and lists what it
   cannot know (a bare file name, a README.md that is missing); then `doc-writer` writes the missing index
   lines and `README.md` files (one line per file with its state), and a decided concept is archived with
   `entries.py archive <file>` once its build and reason stand in the backlog item, the task or a decision
   record (`act-compact` later folds it into the monthly file). A file past about 300
   lines is split into a folder with a `README.md` — except one the template reads by its path
   (`testing.md`, `architecture.md`, `coding_rules.md` …), which stays as the entry file and names its parts in the
   folder of the same name beside it. Run `doctor.py` again and stage the old and the new
   path of every move.
5. `doc-writer` updates `docs/README.md` (folders and top-level files only, data-as-of dates). A data-as-of date moves
   only for a file whose statements were all checked against the code (holds, with `path:line`); when a statement
   stayed unverified (not found, not readable, or not covered by the report), the date stays as it was.
6. **README against its format.** The project `README.md` is compared with the README format:
   `docs/project/formats/project-readme.md` when it exists, else the preset `readme-format` names in
   `docs/ai/config.md` § Formats (`.act/formats/project-readme.md`; no row or an unknown name: `standard`).
   Report the sections that are missing or out of order, a table of contents the format asks for that is absent
   or no longer matches the headings, and one it does not ask for. `doc-writer` fixes what is a plain format
   deviation; what the README says about the project stays the human's text.

7. **Security observations.** The report closes with a section `Security observations`: every bullet the checkers
   and the contradiction pass listed under that heading (a secret in a file, an open permission, an unsafe
   default, a missing check), each with `path:line`, never the secret value; `none` when there were none. File each
   observation as its own inbox report so it gets checked: write the text (what, where, why it matters) to a file
   under `.act-local/tmp/<YYYYMMDD>-audit-docs/` and run
   `python .act/scripts/entries.py new report "<short title>" --body-file <that file>`. Fixing one is a separate task
   (`act-bug` once it is confirmed as a defect), never part of this audit. When the observations are filed, remove the folder:
   `python .act/scripts/act_local_tidy.py --folder <YYYYMMDD>-audit-docs`.

In Claude Code, steps 2 (a to g), 3 and 5 can also run as the workflow script `workflow.js.txt` beside this file — only
when the human asks for that variant explicitly; it has no Structure and no README step, so run steps 4 and 6 by hand, and
step 7 from the script's `security` result. Read `references/workflow.md` before starting it.

A full pass across all doc areas logs a journal entry whose title starts with `act-audit-docs`
(`entries.py new ledger "act-audit-docs: ..."`); a spot check of one area skips the entry — this is
how session start tells how long ago the last full pass ran.

## Limits

Nothing here touches code. A finding that needs a code change becomes a task, not a doc edit
worked around it. No doc entry without a code check first — docs describe the actual state, never
the wish (`R-work-evidence`).

After a full pass, record it: `python .act/scripts/recurring.py done act-audit-docs` (sets the next due day in
`docs/ai/recurring.md`; it says so and changes nothing when the project does not list the task). A spot check skips it.

Close with `act-commit`.
