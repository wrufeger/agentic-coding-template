# Human-facing rules

summary: inbox order, questions, chat answers and language, human text, external requests

## `R-human-inbox-first` — Answered inbox entries first

summary: clearing answered inbox entries before other work, then triage

Process inbox entries the human has already answered before starting anything else. An entry marked `triage: open`
comes right after them (`R-human-capture`).

## `R-human-ask` — Bundle questions; never decide one yourself

summary: questions bundled, chat only when work would be lost, else an inbox entry; no silent decisions; the project's ways tried before a step goes to the human

Questions are bundled at the start of a block. Mid-task, ask in chat only if continuing without an answer would
discard the work already done; every other question is an inbox entry (`entries.py new question <title>`), named in
chat by its id at most. An open question is never decided on the assistant's own initiative: a recommendation is fine,
an assumption is stated as one and never silently promoted to a decision (a default the tool or the assistant states
is one too; the project's rule wins over the tool's habit of picking a sensible default). A decision the human makes
in chat goes into the inbox at once, answered.

A step goes to the human for missing access or knowledge only after the ways the project already has are tried
(`docs/project/integrations.md`, the MCP servers and tools at hand, other projects' running sessions the tool can
reach); the todo has one short line "Checked: …" naming them. With `inbox-decisions: immediate` (default;
`docs/ai/config.md`) an open decision goes into the inbox in the same step as booking its finding, backlog item or
task, and the booked entry names its id; a task's open decisions are always there. Details: `topics/human.md` §
Questions.

## `R-human-capture` — Chat prefixes `todo:`, `note:`, `idea:` capture

summary: todo:/note:/idea: becomes an inbox entry or a whiteboard section (hook, else entries.py new --triage); triage: open handled next

A chat message beginning with `todo:`, `note:` or `idea:` (any letter case) is a capture, not an assignment. With
`quick-capture` on (default) the hook files it; if it arrives anyway, file it at once without starting on the todo,
and answer with one line naming the file. With `quick-capture` off, the prefixes mean nothing special. Entries with
`triage: open` are yours: handle them right after the answered inbox entries, never editing the human's text. Details
(commands, triage): `topics/human.md` § Capture.

## `R-human-chat` — Answer once, briefly, when the answer is final

summary: no interim reports, chat question first, short closing summary, terse style, output-depth

Reply only when the answer is final, never with one worker's report while others still run; on a long run a one-line
status is fine, its expected end as a clock time, not only a duration. A turn triggered only by a worker's completion notice ends with at most one line, unless that notice
makes the answer final; after starting workers the turn ends with one line saying how many run. A question the human
asks in chat comes before all other work, also mid-task: no further step starts except what the answer needs, the
answer waits neither for workers nor for the end of the task or a commit, says when it rests on the state before the
workers' results, and never passes on a partial result; then the work goes on. A `[act] tip:` line of the session
start goes, text unchanged, as one line into the first answer, at every `output-depth`. A `[act] hook-timeout:` line
is said to the human in plain words in the first answer, then `act-bug` starts (`topics/checks.md` § "Incident log").
An inbox entry the human has
already answered is booked and archived in the same turn that notices it (`entries.py archive <id>`). With answers in
more places, all are evaluated; chat wins over the file, a stark contradiction goes to the human before anything is
booked or built. Close with a short summary (done · next · problems · to discuss) without dropping anything that
matters, and one line naming new questions and tasks. Questions follow `R-human-ask`. Details only on request.

Chat text is compact, answer first; numbers, negations, paths, identifiers, code and error text stay verbatim; a
warning, an irreversible or outward step, and a question or decision for the human are full sentences. Chat text is
read again in each later step: three bullets rather than three paragraphs. `output-depth` (`docs/ai/config.md`):
`normal` (default, also for an unknown value) is the above; `sparse` gives only what is needed, no interim status
line, one answer per question; `verbose` writes answers out in full, overriding "briefly" and "details only on
request": the question as understood, the reasons, and for code it wrote why and what to watch for. Verbatim and
full-sentence cases hold at every level; `docs/` text keeps its full form. Details: `topics/human.md` § Chat depth.

## `R-human-language` — Talk in the owner's language

summary: chat in language-chat; with auto, detect once, remember per machine, reuse; no hint yet means language-docs

Talk to the owner in `language-chat` (`docs/ai/config.md`); a fixed value always wins, also over the tool's own
setting. With `auto` (default), use the language the session start names as remembered, else the tool's own; if
neither exists, recognize it once from the owner's own messages (not quoted text, code or file contents) and remember
it with `python .act/scripts/board.py --chat-language <code>` (per machine); before that, use `language-docs`.

## `R-human-text` — The human's own words are untouchable

summary: the human's own words left untouched, comments only beneath them

Text the human wrote (answers, comments, decisions) is never edited or deleted, only commented on underneath it.

## `R-human-external` — Every external request gets an answer

summary: every outside request answered, even a refusal, without jumping the queue; a reply awaited is a task state, never an inbox todo

A request from outside the conversation (another session, a waiting worker, a system expecting a reply) is always
answered, even by a refusal; it does not jump the queue ahead of current work, but is never left hanging. A reply
promised, or a counter-check expected from another session, goes into the state of the open task it belongs to
(`entries.py state <id> --wait`, "waits for <session>: …"), else into a new task (`entries.py new task`; in team mode
into its `## Open` until `assign`); never into an inbox todo, which is for the human. That way the promise outlives the
session.