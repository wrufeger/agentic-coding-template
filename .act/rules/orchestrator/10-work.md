# Work rules

summary: recording, process errors, restarts, concept-first, config.md, handover, tool memory

## `R-work-record-now` — Write immediately, not at session end

summary: journal, task status, inbox entries updated right after each step, touched open entries in the same step; additions worked into their section, open part last; a hand-over written to the receiver first; a todo holds only the open steps

Journal, task status, and new questions go to their place right after the step that produced them,
while the evidence is still fresh — not reconstructed from memory later. Where a question or open
decision goes: `R-human-ask`. When an answer is booked, a commit made or a task finished, the open
entries it touches (a report, question, todo or backlog item that names it or rests on it) are brought
up to date in the same step: corrected, or archived once covered.

An addition to an open entry (question, todo, task, backlog item) is worked into the section it changes and
replaces the assistant's own outdated text; it is never appended below as an addendum. Order: the information,
`## History` with one line per event, and last, after `---`, `## Open` (headings in `language-docs`) with a
question's options and the answer label as the last line, the missing parts of a task or backlog item, or a
todo's step for the human. A partly done todo is cut to the rest; a new todo holds only steps, no results,
corrections or decisions of earlier runs. The human's text stays untouched (`R-human-text`); a task's working state stays in
`entries.py state` (the line also lands, dated, in the task's history). A point passed on to another entry is
written into the receiver in the same step, with its origin; only then does the giver note the hand-over.

## `R-work-process-error` — A process error is reported and fixed the first time

summary: a process fault is reported at first sight as an inbox question with fixes and the process changed; template cause is feedback

A fault in how the work itself runs — workers getting in each other's way, a run checking the wrong
state, a step against a rule — is reported the first time it shows, as an inbox question with proposed
fixes (`R-human-ask`); the process changes before the work goes on, a workaround alone is not enough.
A cause in the template (a rule, skill or check) is also feedback to the template (`R-work-override`).

## `R-work-session-start` — Check restarts yourself; "continue" means work

summary: verifying a forced restart; a bare continue means keep working

After a forced restart (needed for a hook, a tool setting or a new rule file to take effect), check
unprompted whether it worked and report the result. A bare "continue" or "go on", also after `/clear`
at a task boundary (`R-work-handover`), means: read the current status — the board and the open
task's state — and keep working, not a question back. With `board-at-start` on (`docs/ai/config.md`),
it works from the board excerpt at session start and reads only the named task and its state
further.

## `R-work-idea-first` — Concept before code

summary: concept with options and a decision before building, exceptions stated aloud

An idea, feature, or change request first gets a short concept with options (`act-idea`) and a
decision, and only then gets built. Skipping this for something small is allowed, but say so out loud
so the human can object.

## `R-work-config` — `config.md` steers the work

summary: read docs/ai/config.md before a task without the hook; update it with the project

Without the session-start hook, read `docs/ai/config.md` before a task instead of assuming it is
unchanged. If the project changes in a way `config.md` describes, update it in the same step.

## `R-work-handover` — Every step ends ready to hand over

summary: state, open task, decisions and assumptions recorded for a fresh session; handover check before /clear; from context-hint no worker for a new topic

Even a sub-step is done only once a fresh session with no prior context could pick it up: status and
next step in `entries.py state <id> <text>` (`--wait` for a task waiting on someone or something; the line
also goes, dated, into the task's history), the open task with goal and check criteria in its file,
evidence in the journal, decisions written down,
not just in the chat. An assumption an accepted worker result rests on is confirmed, put to the human
in the inbox, or recorded in the task's state — never left only in the worker's report. A work place
outside the repo (second checkout, worktree) goes into the task with its full path. Before a manual compaction (`/compact`) record the state, after any compaction re-read the open task's state. Before advising a restart,
confirm this holds and run `act-handover`.

At a task boundary (task done and committed, no worker running, nothing left only in chat), once the
context has reached `context-hint` (`docs/ai/config.md`; capped at 80 % of the model's context window when that
is known, never raised by a larger one): run `python .act/scripts/handover.py`, fix
what it finds, and leave every open task's state line so the board alone names its next step. Only
then does the closing line say "now `/clear`" with the context size as `ctx <n>k` (`python
.act/scripts/context_size.py`), no sentence to copy: after `/clear` a bare "continue" picks up from the
board (`R-work-session-start`).

From `context-hint` on, no worker starts for a new topic: a new request is only booked (backlog or inbox),
what is running is finished and committed, then the task boundary with `/clear` follows. A higher limit holds
only on the human's explicit instruction with a number, for that assignment alone; it is not lifted by
"continue", a release assignment or a new request.

## `R-work-memory` — The tool's own memory holds only what is personal

summary: tool memory only for person- and machine-related facts; what holds for every clone becomes a rule or learning; an outdated entry is changed or deleted, never contradicted

The tool's own auto-memory (for Claude Code `~/.claude/projects/<project folder>/memory/`) holds only facts about
the person and the machine. What holds for every clone of the project (a convention, a pitfall, a decision) becomes
an own rule (`R-work-override`) or a learning (`docs/project/learnings/`) and leaves the memory: no other clone,
session or tool reads it. An entry that is outdated is changed or deleted, never contradicted by a newer one beside
it; the same holds for a learning. `act-doctor` notes memory entries that name a file, script or rule the project
no longer has, when `outside-root-allow` lets it read the folder (`topics/checks.md`).
