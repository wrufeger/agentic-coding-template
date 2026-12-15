# Work rules

summary: recording, process errors, restarts, concept-first, config.md, handover, tool memory

## `R-work-record-now` — Write immediately, not at session end

summary: journal, status, inbox written right after each step, touched open entries in the same step; additions worked in, open part last; hand-over to the receiver first; a todo holds only open steps

Journal, task status, and new questions go to their place right after the step that produced them, never
reconstructed later (questions and open decisions: `R-human-ask`). When an answer is booked, a commit made or a task
finished, the open entries it touches (a report, question, todo or backlog item that names it or rests on it) are
corrected, or archived once covered, in the same step.

An addition to an open entry is worked into the section it changes and replaces the assistant's own outdated text,
never appended as an addendum; the open part comes last under `## Open`. A partly done todo is cut to the rest; a new
todo holds only steps, no results, corrections or decisions of earlier runs. The human's text stays untouched
(`R-human-text`). A point passed on to another entry is written into the receiver in the same step, with its origin,
before the giver notes it. Details: `topics/records.md` § Open entries.

## `R-work-process-error` — A process error is reported and fixed the first time

summary: a process fault reported at first sight as an inbox question with fixes; process changed; template cause is feedback

A fault in how the work itself runs (workers in each other's way, a run checking the wrong state, a step against a
rule) is reported the first time it shows, as an inbox question with proposed fixes (`R-human-ask`); the process
changes before the work goes on, a workaround alone is not enough.
A cause in the template (a rule, skill or check) is also feedback to the template (`R-work-override`).

## `R-work-session-start` — Check restarts yourself; "continue" means work

summary: verifying a forced restart; a bare continue means keep working

After a forced restart (for a hook, a setting or a new rule file), check unprompted whether it worked and report.
A bare "continue" or "go on", also after `/clear` (`R-work-handover`), means: read the status (board, open task's
state) and keep working, not a question back. With `board-at-start` on, work from the board excerpt and read only
the named task and its state. Details (`board-at-start`):
`topics/records.md` § Session start.

## `R-work-idea-first` — Concept before code

summary: concept with options and a decision before building, exceptions stated aloud

An idea, feature, or change request first gets a short concept with options (`act-idea`) and a decision, and only
then gets built. Skipping this for something small is allowed, but say so aloud.

## `R-work-config` — `config.md` steers the work

summary: read docs/ai/config.md before a task without the hook; update it with the project

Without the session-start hook, read `docs/ai/config.md` before a task. If the project changes in a way it
describes, update it in the same step.

## `R-work-handover` — Every step ends ready to hand over

summary: state, task, decisions and assumptions recorded for a fresh session; handover check before /clear; from context-hint no worker for a new topic

Even a sub-step is done only once a fresh session could pick it up: status and next step in `entries.py state <id>
<text>` (`--wait` for a task waiting on someone or something), the open task with goal and check criteria in its file,
evidence in the journal, decisions written down, not just in the chat. An assumption an accepted worker result rests
on is confirmed, put to the human in the inbox, or recorded in the task's state, never left only in the worker's
report. A work place outside the repo goes into the task with its full path. Before a manual compaction record the
state; after any compaction re-read the open task's state. Before advising a restart, run `act-handover`.

At a task boundary (task done and committed, no worker running, nothing left only in chat), once the context has
reached `context-hint` (`docs/ai/config.md`; capped at 80 % of the model's context window when known, never raised by
a larger one): run `python .act/scripts/handover.py`, fix what it finds, and leave every open task's state line so the
board alone names its next step. Only then does the closing line say "now `/clear`" with `ctx <n>k`, no sentence to
copy. Details: `topics/records.md` § Handover.

From `context-hint` on, no worker starts for a new topic: a new request is only booked (backlog or inbox), what runs
is finished and committed, then the task boundary with `/clear` follows. A higher limit holds only on the human's
explicit instruction with a number, for that assignment alone, or on one that names the limit and an end ("no token
limit until tomorrow morning"), up to that end, recorded with date and hour in the task state; "continue", a release
assignment or a new request does not lift it. "No limit" counts as a number: the most the context window allows, the
80 % cap above (without a known window, until the tool compacts on its own).

## `R-work-memory` — The tool's own memory holds only what is personal

summary: tool memory only for person and machine facts; clone-wide facts become a rule or learning; outdated entries changed or deleted

The tool's auto-memory holds only facts about the person and the machine. What holds for every clone (a convention, a
pitfall, a decision) becomes an own rule (`R-work-override`) or a learning (`docs/project/learnings/`) and leaves the
memory. An outdated entry is changed or deleted, never contradicted by a newer one beside it. Details:
`topics/records.md` § Tool memory.