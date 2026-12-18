<!-- act:template-readme -->
# act — agentic coding template

**Documentation:** [English][docs-en] · [Deutsch][docs-de]

A thin, versioned layer that gives any project the same working agreement with its AI assistant:
rules, coding rule sets, a session dispatcher, and the scripts that keep them in sync.

**Getting started, in short:** clone this, open the folder in your AI assistant, and say what you
want — it checks for Python, asks whether the project goes right here or in another folder, and
does the rest (`.act/skills/act-setup/SKILL.md`; commands below are the by-hand path).

This file and `.github/README.md` (the GitHub-facing description) are the template's own: `init`
(step 8) replaces this one with a short project skeleton and removes the other, as long as the first
line still carries the `<!-- act:template-readme -->` marker and the text is unedited since cloning.

## What is in here

| Path | Contents |
| :--- | :--- |
| `.act/rules/` | core rules, `shared/` for every role and `orchestrator/` for the main session |
| `.act/coding/` | coding rule sets (`CR-<set>-<group>`), one file per language or framework |
| `.act/scripts/` | `init.py` (set up or adopt a project), `rules.py` (read the effective rules), more helpers |
| `.act/hooks/dispatch.py` | one entry point per session event: write guard for `.act/**`, session start |
| `.act/bridges/` | the files `init.py` generates in a project (`CLAUDE.md`, `AGENTS.md`, rules file, hooks) |
| `.act/skeleton/` | starting files for `docs/ai/` — config, whiteboard rules, inbox, working memory |
| `CHANGELOG.md` | changes to the template; `init` removes it under the same condition as this README |

## Getting started

```bash
python .act/scripts/init.py --plan          # show what would happen
python .act/scripts/init.py                 # set up the current folder
python .act/scripts/init.py --target ../my-project
python .act/scripts/init.py --language-docs de   # docs in the owner's language (default en)
```

Where `python` is not on the PATH, use `python3` or, on Windows, `py -3`. The Claude Code hooks look for
the interpreter in this order: on Windows `py -3`, then `python3`, then `python`; elsewhere `python3`,
then `python`, then `py -3`. Each hook starts the first one it finds directly with `.act/hooks/start.py`;
when that one does not start (Python older than 3.9, not runnable), the next one is tried.

Read the effective rules of a project:

```bash
python .act/scripts/rules.py                # what applies, for the assistant
python .act/scripts/rules.py --list         # overview for a human
python .act/scripts/rules.py CR-python-basics
python .act/scripts/rules.py --validate     # check the project's rule files
```

## Packages

A package bundles rules, skills, roles and checks that not every project needs. A project adds one from
[act-packages][act-packages] with `/act-packages`, which shows the plan and the diff first and installs only after
your yes. What exists: [package overview][packages]; how to use, create and submit one: [packages guide][guide].

## License

MIT — see `LICENSE`.

[docs-en]: https://wrufeger.github.io/agentic-coding-template-docs/
[docs-de]: https://wrufeger.github.io/agentic-coding-template-docs/de/
[act-packages]: https://github.com/wrufeger/act-packages
[packages]: https://wrufeger.github.io/agentic-coding-template-docs/packages/
[guide]: https://wrufeger.github.io/agentic-coding-template-docs/guides/packages/
