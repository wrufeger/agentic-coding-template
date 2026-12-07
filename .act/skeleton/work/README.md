<!-- act:default -->
The assistant's shared working memory — tasks, backlog items, journal entries — not personal
notes. Only the assistant writes here, one file per entry; overviews are generated from these
files, never hand-maintained. Every file `entries.py new` creates carries `created: <timestamp>`
in its header — without it, two branches filing the same title on the same day could produce two
byte-identical files that Git then merges into one silently instead of flagging a conflict. The header
fields stand as YAML frontmatter, between two `---` lines at the very top, followed by a blank line and
the `# Title`, so GitHub, GitLab and Markdown editors show them as metadata. An older file whose fields
stand straight at the top is read the same way; `act-update` rewrites the existing ones once (the
legacy archive, `archive/legacy/`, and every `README.md` stay as they are).

- `tasks/` — one open task per file, only the assistant's own work; goal and check criteria; read
  by `board.py` for the board. The header carries `for: <identity>` (whose task it is;
  `entries.py new task` writes the current workspace identity, `--for` changes it, `all` or no
  field = shared); the board lists other people's tasks apart (`board-others` in `config.md`).
  Working state (`Stand ...`) goes to `.act-local/state/` (`entries.py state <id> <text>`); the
  same call adds one dated line to the task file's history section.
- `backlog/` — ideas and change requests not yet built, one per file.
- `ledger/` — journal entries, one per step, named `YYYY-MM-DD-<slug>.md`; read by `board.py` for
  the board's recent history.
- `archive/` — finished business moved out of the three folders above, archived concept files, the journal
  collections, `legacy/` and `proposals/` (rule proposals of older template versions); `act-compact` folds the
  single files; see its own `README.md`.
- `reserved-ids.json` — ids that stay taken without an entry file: written by `act-adopt` for old ids it
  takes over without an entry, and by the retired `done-entries: delete` of older template versions;
  `entries.py` no longer writes it, `entries.py new` still reads it so no id is handed out twice. Not edited by
  hand.
