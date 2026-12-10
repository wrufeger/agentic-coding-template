# Records: open entries, outcomes, handover, memory

summary: section order of an open entry, usage.py outcome reasons, session start and board excerpt, handover command and closing line, tool memory location

Detail page for `R-work-record-now`, `R-work-session-start`, `R-work-handover` (`.act/rules/orchestrator/10-work.md`),
`R-work-memory` (same file) and `R-role-outcome` (`.act/rules/orchestrator/00-role.md`).

## Open entries

Section order of an open entry (question, todo, task, backlog item): the information, `## History` with one line
per event, and last, after `---`, `## Open` (headings in `language-docs`). `## Open` holds a question's options and
the answer label as the last line, the missing parts of a task or backlog item, or a todo's step for the human. A
task's working state stays in `entries.py state`; the line also lands, dated, in the task's history. With
`entries.py state <id> <text>`, `--wait` marks a task waiting on someone or something.

## Worker outcome

`python .act/scripts/usage.py --outcome <role> <tier> accepted|reworked|escalated`. `<tier>` is the role's own tier or
the deviation the assignment named, `""` if neither is known. With `reworked` or `escalated`, add the reason:
`--reason assignment` (the assignment was unclear), `edge-case` (it lacked an edge case), `worker` (the worker erred)
or `decision` (the orchestrator changed its own decision). `doctor.py --inbox` turns the recorded pattern into an
inbox question for a higher tier, counting only `worker` and outcomes without a reason; the human decides, nothing
changes live.

## Session start

With `board-at-start` on (`docs/ai/config.md`), the session works from the board excerpt shown at its start and reads
only the named task and its state further.

## Handover

The check before advising a restart: `act-handover`. At a task boundary past `context-hint`: `python
.act/scripts/handover.py`. The closing line says "now `/clear`" with the context size as `ctx <n>k` (`python
.act/scripts/context_size.py`), no sentence to copy; after `/clear` a bare "continue" picks up from the board
(`R-work-session-start`). A hook notes it when the main session starts a worker at or past `context-hint`: no
worker starts for a new topic then (`R-work-handover`).

## Tool memory

For Claude Code the auto-memory lives in `~/.claude/projects/<project folder>/memory/`. No other clone, session or
tool reads it, hence only personal facts belong there. `act-doctor` notes memory entries that name a file, script or
rule the project no longer has, when `outside-root-allow` lets it read the folder (`topics/checks.md`).
