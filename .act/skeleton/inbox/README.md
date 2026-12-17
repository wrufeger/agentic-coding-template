<!-- act:default -->
One file per entry — everything waiting on a person: questions, tasks for a human, tool reports,
and human notes. Both the user and the assistant add entries; nothing is deleted, only answered
and archived.

| `kind` | id | who creates it | lifecycle |
| :--- | :--- | :--- | :--- |
| `question` | `Q<n>` | assistant (`entries.py new question`); form below | `open` -> `answered` (answer below its `**Answer:**` line) -> `done` -> archive |
| `todo` | `U<n>` | assistant or human; a task for a human, filed only once it is actionable (code pushed, questions answered) — also a tool's own action item for a person: `init` (open points), settings import (`setup-required`, a contradiction), `update` (locally-edited files it reset); also a chat message starting `todo:` (filed by the `UserPromptSubmit` hook, `quick-capture` in `config.md`) | `open` -> `done` -> archive |
| `report` | none | a tool's own read-only report, only where a person asked for one: `act-adopt` (adoption report); `doctor --inbox` writes its findings to the journal instead, and the incident log goes out as feedback | `open` -> `done` (read) -> archive |
| `note` | none | human; the assistant replies below it; also a chat message starting `note:` (filed by the hook, `quick-capture` in `config.md`) | `open` -> `answered` -> `done` -> archive |

An entry without `kind:` counts as `todo`.

An entry with `triage: open` was captured from a chat message beginning `todo:` or `note:` and is the
assistant's to process, whatever its status: a `todo` gets its `for:` decided (or becomes a backlog entry), a
`note` gets a reply below it and `status: answered`; then the `triage:` line is removed. An answered `note`
waits for the human.

Work a tool files for the assistant (such as `config-scaffold` or `translate-scaffold`), and a reply the assistant
waits for, is a task in `docs/ai/work/tasks/`, not a todo: a todo is for a person. An older todo with `by: assistant`
stays listed as the assistant's own work until it is archived; `act-update` offers to move it into a task.

Which kind a tool writes follows what it asks of the reader, not who wrote it: a person has to act (configure,
decide) -> `todo`; the assistant has to act -> a task; nothing but reading -> the journal, or a `report` where a
person asked for one.

Each file opens with header fields as YAML frontmatter — between two `---` lines, then a blank line and
the `# Title` — in this order (a field a given entry does not use is left out):

```text
---
id: Q<n>            # questions (Q<n>) and todos (U<n>) only
formerly: T<n>        # an id the entry had in an older numbering (adoption, --formerly)
kind: todo          # question | todo | report | note; omitted = todo
for: all            # or a workspace identity - who it is addressed to
by: assistant       # only on an older todo a tool filed for the assistant (now a task instead)
status: open        # open -> answered -> done
triage: open        # only on an entry captured from a chat prefix (todo:/note:); the assistant removes it once it has dealt with the entry
created: 2026-09-25T18:30
---
```

An older entry without the two `---` lines (header fields straight at the top) is read the same way;
`act-update` converts every entry still in the inbox once, and tasks, backlog, journal and archive entries under
`docs/ai/work/` the same way.

File names: an entry with an id is `<ID>-<slug>.md` (e.g. `Q<n>-...md`, `U<n>-...md`); one without
(report, note) is `<kind>-<YYYYMMDD-HHMM>-<slug>.md` (e.g. `report-20260925-1830-adoption.md`). A
question or todo gets its id at once in `solo` mode. In `team` mode, before an id is assigned, it is
named `<P>-<identity>-<YYYYMMDD-HHMM>-<slug>.md` (`P` = `Q` or `U`), renamed by `entries.py assign`
on the default branch. A todo from before ids existed (`todo-<YYYYMMDD-HHMM>-<slug>.md`) is numbered
by the same `assign`.

`done` is finished and gets archived to `docs/ai/work/archive/`, whatever its `kind` —
questions included. Archive with `python .act/scripts/entries.py archive <id|file>`: it sets
`status: done`, moves the entry, and takes along the files it links beside itself (an image pasted
into the entry lands next to it as `img.png`). A generic or already taken name gets the id in front
(`Q<n>-img.png`) and the links are rewritten. The entry and those files stay in the archive until
`act-compact` folds the entry into its monthly file. `doctor` reports a file here that no
Markdown file under `docs/` links.

An open question or todo that grows (a new finding, a step done) is worked over, not added to at the end
(`R-work-record-now`): an addition goes into the section it changes and replaces the assistant's own outdated
text. Once there is a history, the order is the information, `## History` with one line per event, and last,
after a blank line and a `---` line, `## Open` with what is still open: a question's options and its answer
label, which stays the last line, or a todo's next step for the human. Headings follow `language-docs`; the
human's own text stays as it is.

## `question` entries

One question per file; decisions that belong together may stand in it as numbered parts (see below),
any other decision is a question of its own.
`entries.py new question <title>` writes the header and the heading and ends the file with an empty
answer label, `**Answer:**` (`**Antwort:**` when `language-docs` is `de`). The question goes between
the heading and that label, which stays the last line:

```text
# THE QUESTION ITSELF, ENDING IN A QUESTION MARK?

A HINT OF AT MOST THREE SENTENCES, NO LIST: WHAT IS TO BE DECIDED, WHY NOW, WHERE THE BACKGROUND IS

- **a)** (Recommended) OPTION — CONSEQUENCE, EFFORT. REASON

- **b)** OPTION — CONSEQUENCE, EFFORT

- **c)** OPTION — CONSEQUENCE, EFFORT

**Answer:**
```

The heading is the question itself, so the title alone says what is asked. The hint below it stays
short — at most three sentences, no list; background and reasons go into the concept or backlog entry
the hint names, not into the question. Two to five options, one or two lines each with the effort,
plus the bullets of the points it covers.
A recommended option is always the first, a), marked `(Recommended)` right after the letter
(`(Empfehlung)` when `language-docs` is `de`), so the reader sees it first; its reason closes the
line in one sentence. There is no separate line above the options naming the recommendation. A
blank line before, between and after the options keeps the file readable in an editor and a Markdown
preview, not only in a tool that renders it as a form. A question without sensible options stays
free text: the hint, then the answer label.

A question can be answered without reading anything else: what an option decides is in the option
itself. When it covers several points, it names each of them as a bullet below it, never only numbers
or names from a concept, a backlog entry or an earlier question.

Decisions that belong together may stand as numbered parts in one file: per part a bold line
`**1. PART**`, its options below it in the form above. The answer then reads `Q<n> 1a 2b`.

Options are always lines `- **a)** …`, never a numbered list: the answer then reads `Q<n> a`, and a
tool that shows the question elsewhere (a web form, say) can offer the letters as choices. Other
lists in the question are bullets too. The human writes the answer on the lines below the label, or
gives it in chat. Before booking an answer, read the file again: an answer already below the label
stays as it is, and one from chat or another tool goes below the existing label as well — never under
a second one. Then set `status: answered`.

## `note` entries

Only the human writes the entry itself; the assistant replies below it in one appended block of
fixed form, never editing the human's own text — with a blank line above the block, so its leading
`---` stays a divider instead of turning the human's own last line into a Markdown heading:

```text

---
DD.MM.YYYY HH:MM - TITLE
TEXT
TEXT
TEXT
-> questions Q<n>, Q<m> - tasks T<k> (references only where they apply)
```

At most three lines of text, the last line naming any questions or tasks it produced. At most
three blocks per entry — past that, bundle into one block instead of appending a fourth. "Draft" (or
its German `Entwurf`) in the title means a short first take only, no full analysis — the human is
still thinking it through. Once processed, the entry moves to `done` and archive like any other.
