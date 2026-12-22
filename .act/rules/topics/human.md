# Human-facing rules: details

summary: question form and set-up, capture commands and triage outcomes, output-depth levels

Detail page for `R-human-inbox-first`, `R-human-ask`, `R-human-capture` and `R-human-chat`
(`.act/rules/orchestrator/20-human.md`).

## Questions

An inbox question is created with `entries.py new question <title>` in the form of `docs/ai/inbox/README.md`. A task's
open decisions are always in the inbox. With `inbox-decisions` `immediate` (`docs/ai/config.md`, default) an open
decision goes into the inbox in the same step as booking the finding, backlog item or task, together with every step
only the human can take now, and the booked entry names its id. A todo for missing access or knowledge carries one
short line "Checked: …" naming the ways tried, without a reason for each.

A question with several parts numbers them (1, 2, …), and the options of every part start again at a). The answer then
reads `1b 2a`, and a tool that turns the letters into choices shows each part correctly.

## Capture

Without the hook: `todo:` and `note:` with `entries.py new todo|note --triage --for <writer> [--body-file <file>]
<title>` (first line of the wording as title, all of it as body); `idea:` as a new `## <title>` section at the end of
the writer's `docs/ai/whiteboard-<identity>.md`, text untouched. Triage: a `todo` gets its `for:` decided or becomes a
backlog entry that keeps the wording (inbox file archived); a `note` gets a reply below it in the block form of the
inbox README and `status: answered`. Finally the `triage:` line comes out. Work a tool files for the assistant
(such as `config-scaffold` or `translate-scaffold`) is a task, not a todo; the assistant does it itself.

## Chat depth

Chat is read again in each later step: three bullets rather than three paragraphs. `output-depth`:
- `normal` (default, also for an unknown value): the rule's form.
- `sparse`: only what is needed, no interim status line, one answer per question.
- `verbose`: answers in full, overriding "briefly" and "details only on request": the question as understood, the
  reasons, and for code written why and what to watch for.
Verbatim and full-sentence cases hold at every level. In the closing line, name new items like "New questions:
Q12–Q14, new task T7". The human may see a message much later. For anything still running or due, name the clock
time it should be finished ("done around 14:20"), checked against the system clock; without a basis for an estimate, say
so. A question answered in more than one place (chat, inbox file) has all answers and comments
evaluated; where they differ, the chat wins over the file.
