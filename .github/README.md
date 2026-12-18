<!-- act:template-readme -->
# act — agentic coding template

**Documentation:** [English][english] · [Deutsch][deutsch]

> [!IMPORTANT]
> **Claude Code blocks every prompt after the update to 2.9.1?** Debian, Ubuntu and other systems whose `sh` is dash show
> `Bad substitution` and the session is locked. The way out needs no session: open a terminal in the project folder, run
> `python3 .act/scripts/update.py` and confirm; it installs 2.9.2 or later. To work without any hook until then, start
> `claude --settings '{"disableAllHooks": true}'`. Windows is not affected.

**Nothing is built before you decide, and nothing counts as done before it is proven.**

Turns your AI coding assistant into a reliable member of the team — in a new project or one that
already exists. You set the goals and decide; the assistant plans, hands the work to specialized
sub-agents, proves its results, and keeps the project's state in the repository, so every session
picks up where the last one stopped. Setting it up takes one sentence in the chat.

What you get:

- **Ready-made skills and agents.** More than twenty skills — idea to task, bug fixes with a failing
  test first, refactoring, releases, pull requests, design, accessibility — and nine sub-agent
  roles, each with its own model and effort tier.
- **A structured process with sensible rules.** Concept before code, "done" only with evidence,
  nothing irreversible without your yes, no secrets in commands, commits, or logs; in Claude Code,
  hooks enforce the mechanical ones before every action. Coding rules for many languages and
  frameworks, switched on to match the stack it detects.
- **Documentation, tests, and a record of the work.** Every step lands in a journal, tasks and
  decisions in `docs/ai/`; the project docs in `docs/project/` are kept in line with the code; bugs
  get a test before the fix, and the project's tests run before every commit.
- **Template updates and feedback.** `act-update` brings in a newer template state with a diff and
  your consent, never touching your own settings or docs. Optional, privacy-filtered feedback tells
  the template what worked and what was missing.
- **Yours to configure and extend.** One file, `docs/ai/config.md`, steers workflow, checks, roles,
  and languages. Every rule can be switched off or replaced; your own rules, skills, and agent roles
  sit next to the template's. Questions and tasks wait in one inbox.

**What it costs, and when it pays off.** The rules load at the start of every session — roughly
8,000–9,000 tokens with one coding rule set (an estimate; after the first turn most of it comes from
the prompt cache) — and about as much again for each sub-agent. On top of that, the assistant does
more per task: tests as evidence, a review before acceptance, a journal entry. That pays off once a
project lives longer than one session — when work is handed over, when existing code gets changed or
fixed, or when a leaked secret or an irreversible step would be expensive. For a one-off script or a
throwaway prototype, it costs more than it saves.

## Getting started

Clone this repository (or use **Use this template**), open the folder in your assistant — Claude
Code, Codex, GitHub Copilot, Grok Build (formerly Cursor), or Gemini CLI — and say what you want.
Whatever the first message is, the assistant starts the setup: it checks for Python, asks where the
project goes, shows the plan, and runs it. For example:

```text
Set up a new project right here.
Set up a new project in ../shop-api.
Take over my existing project in ~/dev/shop — it already has a CLAUDE.md and its own docs.
```

Any language works. Right here means the clone becomes the project: the link to the template is
cut and the project starts on a fresh `main`. A folder that already holds a project is taken over
with `act-adopt`. Step by step: [new project][new project], [existing project][existing project],
[project structure][project structure].

The setup, the scripts, and the hooks need **Python 3.9+**, standard library only (found as `python3`,
`python` or, on Windows, `py -3`); the assistant walks you through installing it if it is missing.
Without an assistant, a new project is set up by hand:

```bash
python .act/scripts/init.py --plan                    # show what would happen, change nothing
python .act/scripts/init.py                           # turn this clone into the project
python .act/scripts/init.py --target ../my-project    # set up a new, empty folder instead
```

For an existing project, `init.py --target <dir>` never overwrites a file; `act-adopt` moves its docs over.

Everyday work then runs in plain sentences: `continue`, `Idea: export the orders as CSV`, `Bug: login fails`,
`Close out T12`, `Check for a template update`, `Which skills are there?`.

## Skills

Recurring work comes as skills — plain instructions in a `SKILL.md` each, so any assistant can
follow them; Claude Code also calls them by name (`/act-bug`). All of them, with details:
[skills reference][skills reference].

| For | Skills |
|:--|:--|
| Planning | `act-idea` · `act-prepare` (a larger block, all questions up front) |
| Building and fixing | `act-bug` (failing test first) · `act-refactor` · `act-perf` · `act-test-gap` · `act-deps` |
| Checking | `act-a11y` · `act-audit-docs` (docs against the code) · `act-security` (whole-project security check, every 90 days) |
| Design | `act-design-ideas` · `act-design-build` · `act-design-assets` |
| Handing over | `act-handover` (can the session be left now, and the sentence for the new one) |
| Shipping | `act-commit` · `act-release` · `act-pr` · `act-issue` · `act-integrations` |
| The template itself | `act-setup` · `act-adopt` · `act-update` · `act-version` · `act-info` · `act-config` |
| Upkeep | `act-doctor` (drift check) · `act-feedback` |

## Stays current

`act-update` shows the diff per rule, asks for your consent, and never touches the project's own settings
or docs ([updating][updating]); `act-doctor` checks for drift. Changes between versions: [CHANGELOG.md][changelog.md].

## Packages

A package bundles rules, skills, roles and checks that not every project needs. A project adds one from
[act-packages][act-packages] with `/act-packages`, which shows the plan and the
diff first and installs only after your yes. Which packages exist and what each contains:
[package overview][package overview]; how to use, create and submit one:
[packages guide][packages guide]; how a package is built:
[building a package][building a package].

## Feedback

A project can report back what helped or was missing in the working method — never anything about
the project itself. By default (`confirm`) nothing is sent before you have seen it; `off` in
`docs/ai/config.md` stops it. Only a short summary leaves the project, after a privacy filter, logged
locally in full. Details: [feedback guide][feedback guide].

## What's inside

- **`.act/`** — the template layer: rules, coding rule sets, skills, sub-agent roles, hooks, and
  scripts. Never edited in the project (a project version goes to `docs/ai/local/`), replaced as a
  whole by `act-update`.
- **`docs/ai/`** — the working state, versioned with the code: settings (`config.md`), the rules in
  effect, whiteboards, inbox, tasks, backlog, journal, and the generated board.
- **`docs/project/`** — the project's own documentation, including which coding rule sets apply.

Around them sit the small files each tool reads (`CLAUDE.md`, `AGENTS.md`, `.claude/`,
`.agents/skills/`) and `.act-local/`, which stays on your machine. Layers explained: [layers][layers].
Everything under `.act/` is English; `docs/` follows the language chosen at setup (`language-docs`), and
the assistant talks to you in yours.

## Tools

- **Claude Code** gets everything: rules by import, skills by name, sub-agent roles with a model and
  effort tier per role, hooks that enforce the checks, a status line, the board at session start.
- **GitHub Copilot** gets rules and skills as instructions, a role file per role, and the same hooks,
  with gaps: no worker checks, and `apply_patch` edits are not checked.
- **Codex, Grok Build, Gemini CLI** get rules and skills as instructions; no hooks, no roles.
- **Any other assistant:** tell it to read `docs/ai/local/rules.md`; every skill is a plain `SKILL.md`.

In Claude Code, each hook check can be set to `block`, `warn`, or `off` in `docs/ai/config.md` §
Checks: no writes into `.act/`, commits scanned for secrets and dangerous patterns, no
`git reset --hard` on a dirty tree, workers kept to their cap and write scope. All checks:
[checks][checks].

## Contributing

This repository holds nothing but `.act/`; the template's own backlog and journal live in a separate
repository. Maintainers: in a development checkout (marker `.act-local/template-dev`), `init.py` runs
only with `--target <dir>`.

## License

MIT — see [LICENSE](../LICENSE). For a project's own code, that project's own license applies.

[english]: https://wrufeger.github.io/agentic-coding-template-docs/
[deutsch]: https://wrufeger.github.io/agentic-coding-template-docs/de/
[new project]: https://wrufeger.github.io/agentic-coding-template-docs/getting-started/new-project/
[existing project]: https://wrufeger.github.io/agentic-coding-template-docs/getting-started/existing-project/
[project structure]: https://wrufeger.github.io/agentic-coding-template-docs/getting-started/project-structure/
[skills reference]: https://wrufeger.github.io/agentic-coding-template-docs/reference/skills/
[updating]: https://wrufeger.github.io/agentic-coding-template-docs/getting-started/update/
[changelog.md]: https://github.com/wrufeger/agentic-coding-template/blob/main/CHANGELOG.md
[act-packages]: https://github.com/wrufeger/act-packages
[package overview]: https://wrufeger.github.io/agentic-coding-template-docs/packages/
[packages guide]: https://wrufeger.github.io/agentic-coding-template-docs/guides/packages/
[building a package]: https://wrufeger.github.io/agentic-coding-template-docs/technical/packages/building/
[feedback guide]: https://wrufeger.github.io/agentic-coding-template-docs/guides/feedback/
[layers]: https://wrufeger.github.io/agentic-coding-template-docs/concepts/layers/
[checks]: https://wrufeger.github.io/agentic-coding-template-docs/technical/safety-and-isolation/checks/
