<!-- act:template-readme -->
# act — agentic coding template

A thin, versioned layer that gives any project the same working agreement with its AI assistant:
rules, coding rule sets, a session dispatcher, and the scripts that keep them in sync.

**Getting started, in short:** clone this, open the folder in your AI assistant, and say what you
want — it checks for Python, asks whether the project goes right here or in another folder, and
does the rest (`.act/skills/act-setup/SKILL.md`; commands below are the by-hand path).

**Documentation:** https://wrufeger.github.io/agentic-coding-template-docs/ (English and German).

This file is the template's own — `init` (step 8) replaces it with a short project skeleton once a
project is set up from here, recognized by the `<!-- act:template-readme -->` marker on its first
line and by its content still matching the template's own version at the commit the project was
cloned from (an edit made after cloning, marker or not, is kept and noted instead); a project's own
`README.md` never carries that marker and is left untouched either way. The GitHub-facing
description of the template itself lives in `.github/README.md` (GitHub shows that one in
preference to this one), removed by the same step under the same condition.

## What is in here

| Path | Contents |
| :--- | :--- |
| `.act/rules/` | core rules, `shared/` for every role and `orchestrator/` for the main session |
| `.act/coding/` | coding rule sets (`CR-<set>-<group>`), one file per language or framework |
| `.act/scripts/` | `init.py` (set up or adopt a project), `rules.py` (read the effective rules), `board.py`, `manifest.py`, `actlib.py` |
| `.act/hooks/dispatch.py` | one entry point per session event: write guard for `.act/**`, session start |
| `.act/bridges/` | the files `init.py` generates in a project (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `docs/ai/local/rules.md`, hooks, git files) |
| `.act/skeleton/` | starting files for `docs/ai/` — config, whiteboard rules, inbox, working memory |
| `CHANGELOG.md` | changes to the template itself; `init` removes it under the same condition as this README, a project keeps its own |

## Getting started

```bash
python .act/scripts/init.py --plan          # show what would happen
python .act/scripts/init.py                 # set up the current folder
python .act/scripts/init.py --target ../my-project
python .act/scripts/init.py --language-docs de   # docs in the owner's language (default en)
```

Where `python` is not on the PATH, use `python3` or, on Windows, `py -3`. The Claude Code hooks look for
the interpreter the same way: `python3`, then `python`, then `py -3`, the first one that really runs
Python 3.9 or newer.

Read the effective rules of a project:

```bash
python .act/scripts/rules.py                # what applies, for the assistant
python .act/scripts/rules.py --list         # overview for a human
python .act/scripts/rules.py CR-python-basics
python .act/scripts/rules.py --validate     # check the project's rule files
```

## Packages

A package bundles rules, skills, roles and checks that not every project needs. A project adds one from
[act-packages](https://github.com/wrufeger/act-packages) with `/act-packages`, which shows the plan and the diff first
and installs only after your yes. Which packages exist and what each contains:
[package overview](https://wrufeger.github.io/agentic-coding-template-docs/packages/); how to use, create and submit
one: [packages guide](https://wrufeger.github.io/agentic-coding-template-docs/guides/packages/).

## License

MIT — see `LICENSE`.
