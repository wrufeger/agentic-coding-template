# Project docs order — details

summary: what `R-docs-order` asks for, what `act-doctor` reports, how to switch it, how to move a document

Detail page for `R-docs-order`. The rule keeps the requirement; the numbers, the check and the way to
move a document stand here.

## The layout

- `docs/README.md` lists the folders and the top-level files of `docs/` and nothing below them.
- Every folder under `docs/project/` with five or more entries (Markdown files and subfolders, not counting
  its `README.md`) has a `README.md`: its purpose, the format of its files and one line per file and
  subfolder with the state (open, decided, current, data as of a date). A smaller folder needs none; the
  `README.md` above it lists the folder, and `docs/project/README.md` is the top of that chain. A folder that has a `README.md` is held to it whatever its size.
- One topic per file. Past about 300 lines a file becomes a folder with a `README.md` and parts. A
  subfolder is for a series only, at most two levels below `docs/project/`.
- **A file the template reads by its path stays when it is split.** These files are named by path in the
  template's rules, roles, skills and scripts: `architecture.md`, `coding_rules.md`, `decisions.md`,
  `glossary.md`, `integrations.md` and `testing.md` (and `README.md`, the index of its folder). Moving one to
  `<name>/README.md` leaves every reader without it; `testing.md` is read for the test server's port, so the
  server then falls back to its default plus 100 without a word. So the file stays as the entry file under its
  name, short, and names its parts; the parts go into the folder of the same name beside it (`testing.md`
  with `testing/unit.md`, `testing/e2e.md`); the folder is held to the rest of this page like any other
  (five or more entries need their `README.md`). A `decisions/` folder of single records may also stand
  without `decisions.md`, which the template reads in that form too.
- **What `testing.md` holds:** the principles, the commands, the test server (its port per
  `R-safe-dev-server`), the test data, the coverage and only the latest result. The history of runs (numbers
  and notes per task) goes into the journal entry of that task; a log kept in `testing.md` grows until a line
  alone burdens every worker, since each reads the file before its first test.
- A number in a file name only for a series with a reading order, in a folder of its own; otherwise a
  speaking name.
- No archive folder under `docs/project/`. What is finished goes to `docs/ai/work/archive/` and, folded by
  `act-compact` into the monthly files, stays there; the journal under `docs/ai/work/` is the lasting record.
- A concept under `docs/project/concepts/` lives while it is open. Decided: the build goes into its backlog
  item or task, the reason into a decision record. Built: the result stands in the code, the journal, the
  project docs or a learning. Then the file is archived with `python .act/scripts/entries.py archive <file>`;
  `act-compact` folds it into the monthly file (`other-<YYYY-MM>.md`), and only then is it gone. A concept is
  never just deleted.
- A learning under `docs/project/learnings/` carries its origin (task or bug id, or what happened) and its date in
  its head. An outdated learning is changed or deleted, never contradicted by a newer note beside it
  (`R-work-memory`).

## What `doctor.py` reports

All eight kinds are findings like any other (exit 1); none rewrites a file.

- `docs-index-missing` — a folder with five or more entries and no `README.md`, or a file or subfolder that
  its folder's `README.md` does not name. A name counts as named when it appears in the README outside a
  fenced code block, alone or as the end of a path or link; a folder counts only as `name/` or in backticks,
  not as a plain word. Only Markdown files and subfolders count; pasted images are reached through the
  document that shows them. Folders and files that Git ignores are skipped everywhere (without Git, none is).
- `docs-index-stale` — an index line (table row or list item) in a folder `README.md` whose first path (in
  backticks or as a link target, ending in `.md` or `/`) names nothing. Paths are read relative to the
  folder, or to the project root when they start with `docs/`.
- `docs-link-dead` — in `docs/README.md` and every Markdown file under `docs/project/`: a relative Markdown
  link or `<img src>` whose target does not exist, and a path in backticks that starts with `docs/project/`
  and ends in `.md` and does not exist (not checked in `decisions.md`: decision records name files that were
  deleted later). A path in backticks is no finding when it is a placeholder form (`<name>`, `YYYY`, `NNN`) or
  when an example hint (`e.g.`, `z. B.`, `for example`, `zum Beispiel`) stands before it in the same sentence (a
  Markdown link or `<img src>` is always checked). Code blocks are skipped; a link whose text holds code is still
  checked. Limits: a path broken over two lines, a path without a folder in front of it (a bare file name) and an
  anchor inside a file are not seen.
- `docs-concept-decided` — a file under `docs/project/concepts/` that names questions (as `Q<number>` in
  backticks; a bare quarter name in running text is not a question) when none of them is still open: each is answered or
  done (also in the archive or a monthly file), or its entry is gone and its number is reserved (left from the
  retired `done-entries: delete`). A concept
  that names no question is not reported, and neither is one that names an open one. The report is a
  prompt to apply the lifecycle above, not a judgement that the concept is finished.
- `docs-file-long` — a Markdown file under `docs/project/` of 300 lines or more: split it into a folder with a
  `README.md` and parts. For a file the template reads by its path (the list above) the message names the other
  way instead: keep the file as the entry file and put the parts into the folder of the same name. A note
  only, whatever the file holds.
- `docs-fixed-path-missing` — one of those files (not `decisions.md`) is missing while the folder of the same
  name exists beside it, the sign of a split that moved the entry file into the folder. Restore the entry file
  and name the parts in it. A note only.
- `docs-line-long` — a line of more than 2,000 characters in one of those files, usually a run log pasted
  into `testing.md`: break it up, or move what it holds into the journal entry of the task. A note only.
- `docs-index-deep` — an index line of `docs/README.md` whose first path has two or more parts below `docs/`
  (`docs/project/x.md`, `project/x.md`, `project/sub/`); only a folder (`docs/project/`) or a top-level file
  (`docs/top.md`) belongs there, the rest in that folder's `README.md`. A link is read relative to `docs/`, a path
  in backticks only when it starts with `docs/`; whatever resolves outside `docs/` and everything under `docs/ai/`
  (the scaffold index lists that area in depth) is skipped.

## Switch

`docs-order` in `docs/ai/config.md` § Checks: `warn` (the default, also while the row is missing), `block`
(counts as `warn`, since the check only reports) or `off` (nothing is reported). A project that orders its
docs differently switches the check off, or replaces the rule in `docs/ai/local/rules.md`.

## Moving a document

Do not move a document by hand: links break where nobody looks.
`python .act/scripts/move_doc.py <from> <to>` shows what it would do;
`--apply` does it. It moves the file or folder (anything below `docs/`, `docs/ai/` excluded), rewrites the
relative links in every Markdown file under `docs/` and in the Markdown files at the project root, writes
the new path where the old one stood with its folder (`docs/project/old.md`) in the files under `docs/`, and
moves the index line to the `README.md` of the new folder, its links recomputed. The journal and the Markdown
files at the project root (`CHANGELOG.md`) keep old paths on purpose. A byte order mark and the line endings
stay; a file that is not UTF-8 is not touched and is listed when it names the file. What the script cannot know it
prints for a manual look: the bare file name mentioned somewhere, an index line it could not place. Stage
both the old and the new path; afterwards run `doctor.py`.
