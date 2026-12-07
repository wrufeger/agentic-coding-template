<!-- act:default -->
One task per file, created with `python .act/scripts/entries.py new task <title>`. The header
carries the assigned `id: T<n>` once one exists (`docs/ai/config.md` § `mode` decides when — see
`docs/ai/work/README.md`); the body states the goal and the check criteria. An optional header
field `issue: <URL>` links the task to an issue of the repo host — set by `act-issue` when it cuts
an issue into tasks, read by `act-pr` for the reference in the description. Once an id exists the
file is named `T<n>-<slug>.md`; in team mode, before that, `T-<identity>-<YYYYMMDD-HHMM>-<slug>.md`,
renamed by `entries.py assign`. Read by `.act/scripts/board.py` for the board; moved to
`docs/ai/work/archive/` once accepted (`docs/ai/work/archive/README.md`) and folded from there by
`act-compact`. The current working
state ("Stand ...") goes to the gitignored `.act-local/state/<this file's name>` via
`python .act/scripts/entries.py state <T-id> <text>`, which the board then shows next to the task
title; the same call appends one dated line to this file's history section (`## History`), which
the board does not read. The first `state` also writes
`started: <timestamp>` into this header (`entries.py start <T-id>` does it without a state line):
the board marks the task "(running)" and counts running and new tasks apart — so a
note on a task not begun yet belongs in this file, not in `state`. `entries.py archive` adds
`finished: <timestamp>` below `started:` (else below `created:`) when the accepted task moves to
the archive. The header also carries `for: <identity>` (whose
task it is; `entries.py new task` writes the current identity, `--for` changes it, `all` or no
field = shared); the board lists tasks for others apart (`board-others` in `docs/ai/config.md`). A size in
the body is written as duration and tokens, never person-days: `~45 min · ~600k tkn fresh · ~15M tkn cache` plus
the assumption behind it, worked out from `python .act/scripts/usage.py --estimates` (runs × median, up to the
80th percentile) or, without measured runs, from experience in the same form.

An addition to the goal or the check criteria is worked into them, not appended below; what is still
missing stands last, after `---`, under `## Open` (`R-work-record-now`).
