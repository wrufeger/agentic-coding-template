---
name: act-update
description: Use to check for or apply a newer template version, or when asked which template version is installed or newest ("update the template", "act-update"). Not for checking local drift - use act-doctor.
---

# Update the template

Wrapper around `python .act/scripts/update.py` (options and the ten steps: `--help` and its header). Nothing
fetched runs before consent. Asked which version is installed or newest, run `update.py --versions --short` (the
`/act-version` shortcut) — never answer from memory.

## Channel

`update-channel` in `docs/ai/config.md`: `release` (default) is the newest stable tag, `latest` the tip of the
source's default branch; `--channel` overrides it for one run, `--ref <tag-or-commit>` beats both. A project
already past the newest release keeps its state.

## Steps

1. Clean working tree first, and no worker running (the script refuses while one runs: its writes to settings and
   bridges would be undone); an unfinished task closes via `act-commit`. A project older than `v2.2.0` is refused
   with a message naming the way: set it up again with `act-adopt`.
2. `python .act/scripts/update.py --plan` and share its summary with the human. It changes nothing. The output can run
   to thousands of lines: send it to `.act-local/tmp/<YYYYMMDD>-act-update/` (never directly under `.act-local/`) and
   read only these: the `[n/10]` step lines, the migration lines printed after `[8/10]` (one `<id>: <effect>`
   line each), the `[act]   rules:` / `coding:` / `skills:` blocks with their `+`/`~`/`-` lines, and the closing lines
   (`reload:`, a skill-changed note). Show the migration lines as they stand before asking for consent; never describe a
   migration from its name. Keep the folder: step 6 reads this plan.
3. **Consent before step 5** (`.act/` is replaced): rerun without `--plan`, or with `--yes` only once the human
   agreed, its output into the same folder and read the same way. If the project edited `.act/` since the last update, ask what to do and pass
   `--on-local-changes rescue|discard|abort` (`rescue` moves the edits to `docs/ai/local/`).
   The consent covers the commit the plan showed (`[1/10]` names it), with no time limit, as long as nothing else
   was installed meanwhile: the real run applies that commit and says so when the source moved on since. A plan is
   applied only in the act-update run that made it; a new act-update always starts again with a fresh `--plan` for
   the newest state. A plan that no longer fits stops the real run before any fetch: run `--plan` again.
   If the run ends with the note that the act-update skill changed, read the installed file it names again and carry
   out steps 5 onward from that text, not from the version loaded before the run.
4. A project from before the changelog file is offered `CHANGELOG.md` by migration `007-changelog-file` (the plan
   lists it). Tell the human before step 3 that the row `changelog` = `off` under § Formats in `docs/ai/config.md`
   declines it; `config.py` cannot set a missing row, `.act/skeleton/config.md` shows its shape.
5. The script's findings never become a silent fix: the doctor step writes a journal entry for its findings
   (`docs/ai/work/ledger/`), an inbox question for what needs a decision, and a task in `docs/ai/work/tasks/` for work
   the assistant does itself; the commit is made unless `--no-commit`.
   Add a journal line with the base-commit change and the finding count (`R-work-record-now`).
   In a Copilot project (`copilot` in `tools`) the update also writes `.github/agents/<role>.agent.md`, and
   `update.py --catch-up --yes` refreshes them after a change in `docs/ai/config.md` § Roles; an own file there named
   like a role but without `model:`/`models:` stays unchanged and becomes an inbox question.
6. Unless `own-rules-review` (`docs/ai/config.md` § Checks) is `off`: if the plan of step 2 listed added or
   changed rules (ids with `+` or `~` under `rules:` and `coding:`) or skills (paths under `skills:`), run
   `act-doctor`'s content
   check (§ Content) on exactly those. All hits go into **one** inbox question for this update: one sub-item per
   hit, quoting both texts (cut to the matching lines), options drop · keep (name the difference) · adapt.
   Nothing is deleted or switched off (`R-work-override`). No such rule or skill in the plan: skip the step.
7. Refusal sentences copied into the project's own files. The run itself strikes a line that is only such a sentence,
   or the sentence plus brackets that hold only entry ids, such as `(<id>, <id>)`, one line each, never a file, and
   names every struck `file:line` in its `[6/10]` output and in the update commit (taking the commit back undoes it);
   name them in the summary. It leaves a line with other brackets or text, inside a code block, with deeper-indented text under it, in a
   file with changes not yet committed, or already answered "keep". It files at most one inbox question for the lines
   it left (title `Refusal sentences copied into your own files`, in a German project `Gesperrte Sätze in eigenen
   Dateien kopiert`): if it did, name it in the summary. When it is answered: a) remove exactly the quoted lines (the
   line only, never a file; skip a line that is already gone), c) only the ones the answer names, b) nothing; commit
   with the answer.
8. Old reports and todos of the assistant in the inbox. The run files at most one inbox question per kind; name each in
   the summary.
   - Open reports (title `Old reports in the inbox`, in a German project `Alte Berichte in der Inbox`; the
     adoption report is left out). When it is answered a) or c): for each report named, first turn what it still asks
     of someone into an inbox question or todo, then `python .act/scripts/entries.py archive <path>`; b) nothing.
     Commit with the answer.
   - Todos of the assistant (title `Inbox todos that look like work for the assistant`, in a German project
     `Inbox-Todos, die nach Arbeit für den Assistenten aussehen`): open todos with `by: assistant`, and open todos
     whose `for:` is neither `all` nor this checkout's own identity and that carry no `triage:` line. When it is
     answered a) or c) (the human strikes in the answer what is for a person): move each todo named into a task
     (`entries.py new task`), or into the state line of the open task it belongs to (`entries.py state <id> --wait` for
     one that waits on another session), then `entries.py archive` the todo; b) nothing. A todo for the own identity or
     for `all` is never moved. Commit with the answer.
9. Packages. With `packages-update` (`docs/ai/config.md` § Packages) `ask` and active packages
   (`python .act/scripts/packages.py list`): run `/act-packages update` (skill `act-packages`): one plan and diff over every
   package with a newer version (a local source first, else fetched from the sources; a source that cannot deliver is named
   in one line and skipped), the human's yes to that plan, only then `--yes` — one yes for the whole set. Nothing newer: one
   line saying so. `off`, or no active package: skip.
   `update.py`'s own package lines (a `requires-template` the new template no longer meets, a newer zip already there)
   come first and fetch nothing; show them with the rest.
10. Settings missing from `docs/ai/config.md`: when the plan's `[8/10]` or the doctor's task (a file in
   `docs/ai/work/tasks/` whose name ends in `-config-scaffold.md`) names scaffold sections or keys, add them at once
   in `language-docs`: rows into the matching section, a missing section with heading and explanation translated,
   marks (`<!-- act:... -->`) unchanged. Show the diff, complete the task (`entries.py archive <path>`) and commit the
   config.md change as its own commit right after the update's commit, its
   message naming the update. A gap that is only a missing mark gets only the mark under the existing heading.
   A section named as a whole may already stand under the same or a translated heading: look for it first, and then add only the
   rows and the mark line under that heading, never a second section.
   Each row of the task names the value that applies now; a row without `scaffold:` goes in as it stands, a row marked
   `scaffold: <value>` goes in with the value that applies now (behavior unchanged) and all of them get one bundled
   inbox question, per key: keep the value that applies now (recommended) · take the scaffold's value.
   After this step, and not before, remove the output folder with `python .act/scripts/act_local_tidy.py --folder
   <YYYYMMDD>-act-update` (steps 6 and 10 read the plan in it).
11. A template bug noticed along the way: an `act-feedback` entry right away (its immediate trigger).
12. The run's closing `reload:` line says whether the session must start over. Claude Code reloads hooks, roles and
    skills itself, but reads the rule texts only at session start. The reload comes only after steps 5–10, because
    that follow-up needs this session's plan: then `/clear` at the task boundary or a new session, as the line names
    it, and afterwards the restart check of `R-work-session-start`. A line saying no restart is needed: nothing more
    to do here.

## `.act/` pulled in some other way

If `.act/` was replaced by a plain `git pull` or a manual copy, a normal run notices it and resumes;
`--catch-up` does the same without a fetch and refuses when `.act/` no longer matches its `MANIFEST.json`.
