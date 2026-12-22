<!-- act:template-changelog -->
# Changelog

Changes to the template itself, newest first. Each release opens with a summary line, its highlights and what to do
when upgrading; below that the changes follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html). The longer wording of earlier entries stays in the
Git history and in the release notes of each tag. A project set up from this template keeps its own changelog: `init`
removes this file (step 8, recognized by the marker on its first line, like the template's own README), and
`act-update` and `act-adopt` never bring it into a project.

## [Unreleased]

Commits of many files pass their checks in time, workers keep their scope after a resumed session, and a session keeps the project's name after `/clear`.

### Highlights
- **Commits of many files:** the secret, danger and dependency scans ask git once per group of paths, so a commit of hundreds of paths is no longer refused for lack of time.
- **Workers after a resumed session:** they keep write scope and cap when Remote Control keeps the transcript in a subfolder of the session folder; `worker_scopes.py --free` finds it too.
- **Tidying keeps what you use:** `act-local-tidy` no longer removes unknown env files, or entries directly under `.act-local/` that a document in `docs/` or the project root names, and lists why.
- **Session name:** a session without a title, such as after `/clear`, gets its name with the first message; a title set with `/rename` or `claude -n` stays, and `auto` still leaves naming to Claude Code.

### Changed
- Read-only workers (`Write scope: none`) no longer delete their throwaway folder; they name it and the orchestrator removes it after acceptance.
- `session-name`: the docs now say that a title set by the hook does not reach Remote Control or `ListAgents` (Claude Code 2.1.354); start with `claude -n` and the title for those.
- `R-code-commit`: a commit of documentation or records alone may skip lint, typecheck and tests, named in the commit report; the secret check always runs.
- `R-human-chat`: a run or wait still going is given with its expected end as a clock time, not only a duration.
- `act-commit` goes on only when `git add` succeeded and the index holds exactly this commit's paths; a path already staged as deleted stays out of `git add`.
- `act-local-tidy --folder` also takes `<task-id>-<slug>`, and the session-start line names the unknown entries it removes.
- The board says how many lines under "Own rules" are not read as rules, instead of only "none".
- `outside-root`: `curl -F name=<path` counts as reading the path.
- `CR-nuxt5-server`: a handler that returns a file stream answers `HEAD` itself, since h3 v2 drops the stream unread and leaves the file open.

### Fixed
- `config-scaffold`: a section under a translated heading is no longer reported as simply missing; rows and mark go into the existing section, never into a second one.
- `outside-root`: `tr` operands and a `/mnt/<x>/` variable used only in `wsl` calls are no longer refused; a refused `/mnt/` word names the allowed form.
- `secret-scan` and `danger-scan` read a conflict resolution that is not staged yet (`git add <file> && git commit` in a merge), so a secret in it is found.
- `git-discard`: restoring a single file after `git rm` is no longer refused.
- `update.py` and `init.py` fix the project folder at the start; if it vanishes while they run, they stop with a message instead of writing the lock or a commit into a project further up.
- `entries.py` archive, assign and compact take the same lock as `new`, so running them at the same time no longer hands out an id twice.

## [2.9.2] - 2026-12-18

Hook commands run in every POSIX shell, so a session on Debian or Ubuntu is no longer locked by 2.9.1; each hook starts Python once.

### Highlights
- **No locked sessions on Debian and Ubuntu:** the hook commands of 2.9.1 used text only bash reads, so `sh` (dash) blocked every prompt with `Bad substitution`. Locked now? Run `python3 .act/scripts/update.py` in a terminal in the project folder.
- **Faster hooks:** each hook starts Python once instead of twice, through the new `.act/hooks/start.py`, with `py -3` first on Windows; the PowerShell form for GitHub Copilot on Windows does the same.
- **Paths on another computer:** a call naming one (`//host/share`, `\\host\share`, `file://host/…`) is refused when a check still waits on it as the hook time runs out, instead of passing unchecked (Windows).

### Upgrading from v2.9.1
- A project whose session is locked (Debian, Ubuntu): run `python3 .act/scripts/update.py` in a terminal in the project folder; it needs no session. Until then `claude --settings '{"disableAllHooks": true}'` starts a session without any hook.
- The update rewrites the hook commands in `.claude/settings.json` (and `.github/hooks/act.json`); hooks of your own stay.
- Going back to 2.9.1 or older with `update.py` leaves the new hook entries beside the old ones; the next update to 2.9.2 or later cleans that up.
- The update changes rule files: start a new session or `/clear` after its follow-up work, as its `reload:` line says.

### Changed
- `topics/human.md`: in a question with several parts, the options of every part start again at a), so the answer reads `1b 2a`.
- `topics/test-env.md`: check a test server with `localhost`; some dev servers on Windows (`nuxt dev`) listen on `::1` only and refuse `127.0.0.1`.
- `topics/delegation.md` has a fixed list of boundary cases to go through before a `builder` assignment; `R-cost-delegate` and the doctor question on repeated rework point to it.

### Fixed
- `act-local-tidy` no longer clears the hook commands' own files in `.act-local/` after 7 days (`hook-timeouts.jsonl` and its offset, `hook-python`, `hook-stacks.log`).

## [2.9.1] - 2026-12-17

Hook commands get a time limit and an emergency exit, so a hanging Python never locks a session again; chat shortcuts work through the prompt hook, and incidents and tool reports leave the inbox.

### Highlights
- **Hooks never lock a session:** each Python candidate gets 3 s to start and the whole hook 9 s (session start 14 s); when time runs out, the step goes through with a plain message, a `hook-timeout` record and a troubleshooting request.
- **Chat shortcuts via the prompt hook:** shortcuts from `docs/ai/config.md` are recognised by the prompt hook, also before the session start line, after `/clear` or compaction; Copilot has no prompt event and keeps the start line.
- **Incidents as feedback:** incidents go out as feedback entries of kind `incident` (outbox, or a backlog entry with `feedback: local`) instead of an inbox report; names a project chose itself go out as `other`; a failed restore also files a todo.
- **Fewer inbox reports:** `doctor --inbox` findings without a decision go into one journal entry, the dependency scan after a merge files one todo, and work a tool files for the assistant becomes a task, not an inbox todo.

### Upgrading from v2.9.0
- The update rewrites the bash hook commands in `.claude/settings.json` (time limit and emergency exit, active where `/usr/bin/timeout` and bash 5 exist); Copilot's PowerShell hook commands keep their form for now.
- `secret-scan` now refuses a commit whose folder or message file lies on another computer (UNC network path); commit from a local clone, or set `secret-scan: warn` if that is intended.
- The first update asks once about open inbox reports of earlier versions and offers to move old assistant todos into tasks.
- The update changes rule files: start a new session or `/clear` after its follow-up work, as its `reload:` line says.

### Changed
- `act-update` strikes a copied refusal sentence itself when the rest of its line is only id brackets, naming `file:line` in its output and commit; every other form stays a question.
- `act-update` asks once about open inbox reports of earlier versions (the adoption report aside): what one still asks for becomes a question or todo, then the report is archived.

### Fixed
- A commit to a folder on another computer (UNC network path) is now refused with a clear message instead of stalling the hook.

## [2.9.0] - 2026-12-15

A whole-project security check, test servers on ports of their own, a smaller start context and check refusals that say what to do instead; the status line shows whether the session works, waits or idles.

### Highlights
- **Whole-project security check:** skill `act-security` scans every file for secrets, the dependencies and, when installed, runs Semgrep, then a `reviewer` pass; due every 90 days in the new `docs/ai/recurring.md`.
- **Smaller start context:** rules about 14 % shorter (details in the new topic pages `records.md`, `human.md`, `delegation.md`, `code-checks.md`, `worker.md`), skill descriptions about a third shorter.
- **Test servers on own ports:** `test_env.py` starts, stops, lists and tidies test servers on slots of the port range in `testing.md`; it ends only a process it started; ports `run` names count as the owner's.
- **Refusals say what to do instead:** `worker-write-scope`, `git-metadata-guard`, `ide-mcp`, `secret-read` and `outside-root` name the way out; a refused call is repeated only in the form its message names.
- **Status line shows activity:** it starts with `RUN`, `WAIT n (agent 1, shell 1)` or `IDLE`, from the session's hooks; no status where the state is unknown; switch `status-activity` (default `on`).

### Upgrading from v2.8.0
- Run the update while no worker runs: from this version on `update.py` and `packages.py` stop then, but the first update to this version is not checked yet.
- `context-hint` moves from `180000` to the new default `250000` (migration `019`); any other value or `off` stays. Under Claude Code it is capped at 80 % of the model's context window.
- New check `inline-substitution` (`block`): `python -c` or `node -e` code with a backtick or `$(` outside single quotes is refused; write the code to a file, or set the row to `warn`.
- With `tools` only Claude Code and Copilot, coding sets of 2,000+ characters with a `paths:` header load path-bound from `.claude/rules/act-<set>.md` (Copilot: `.github/instructions/`), written by the update; read one before working in its area.
- The update changes rule files: start a new session or `/clear` after its follow-up work, as its `reload:` line says.

### Added
- `act-a11y`: without `axe-core`, a fallback with the browser tool's own checks (accessibility tree, contrast walk, Tab walk), each proven once on a planted case, and one hint that axe can be added.
- `worker-cap` reads `Cap: ~120` as 120 and notes a `Cap:` line it cannot read, naming the cap that applies instead; no verdict changes.
- `security_secrets.py` scans every tracked or untracked, not ignored file with the patterns and exceptions of `secret-scan`; it prints path, line and kind, never any part of the value.
- Doctor check `entries-stale` (default 60 days, `off`): open tasks, backlog items, questions and todos without a dated sign of life, the ten oldest; planned ones and those waiting on an open entry are skipped.
- A note after the main session starts a worker at or past `context-hint`: size, limit and the `R-work-handover` sentence (no worker for a new topic; workers for the running task are fine); it never blocks.
- Large coding sets with a `paths:` header (2,000+ characters) load path-bound: `.claude/rules/act-<set>.md` (Copilot: `.github/instructions/`) instead of an `@` import, versioned with a lock hash; only when `tools` is Claude Code and Copilot alone.
- `(import)`/`(copy)` after a `use:` path forces a set's mode; `rules.py --sync-copies` writes the copies (also session start, init, update); doctor check `coding-copies` reports changed, outdated or foreign copies.
- `worker-write-scope`: a `Write scope:` or `Tests:` entry with glob escapes for square brackets that matches no path, while its literal form does, gets one hint naming the literal form; no verdict changes.
- `update.py` ends with a `reload:` line: after changed rules the session reads them only after `/clear` or a new session; otherwise no restart is needed (hooks, roles and skills reload live).
- `exclude` also takes a role a package brings and a role's `-high` variant (also of a template role alone): the copy is removed and not made again; an edited copy is kept and named.
- Rule `R-safe-access-refused`: a refused login or permission the work needs is reported at once with code and message, never retried with other values, hosts or encodings; no property of a secret value in a result, log or chat.
- Coding set `nuxt5`: sporadic 404 and `ECONNRESET` in E2E from a keep-alive race at the dev proxy's idle limit; check the server log first and keep it as a CI artefact.
- `AGENTS.md`: under Copilot CLI's autopilot the whole answer goes into the completion summary or a message without a tool call.
- Bridge: `StopFailure` and `Interrupt` hook entries (Claude Code only) and `statusLine.refreshInterval: 5`; a `refreshInterval` the project set on the template's status line entry is kept.
- New check `inline-substitution`: a Bash call whose `python -c`/`node -e` code holds a backtick or `$(` outside single quotes is refused, since the shell runs it first; write the code to a file and pass its path.
- The shared board (`board: shared`) drops the not-installed packages and the About text; an index row marked `red` shows `RED <text>` on the board (not-installed list, Update column).
- The board shows the template version, channel and newer tags in `## Status`, and gets a `## Feedback` and a `## Configuration` section (paths, addresses and commands appear only as "set").
- `act_local_tidy.py --folder <YYYYMMDD>-<slug>` removes a dated throwaway folder; `--task` stops that task's and every expired test server first, and a folder with a live registered test server stays.
- Session-start note for live test servers, and a note to the orchestrator when a worker ends while its test server still runs.
- `init.py` and `act-update` add the narrow `test_env.py` stop, list and tidy permission to `.claude/settings.json` (add-only, `start` never); the update plan names each entry.
- `act-doctor --inbox` asks when a role gets the same rework reason 3 times in 7 days, or when auto mode blocks calls 3 times in 7 days (counted silently, numbers only); options: check, rule, nothing / allow, change procedure, nothing.
- `packages.py install <id>` fetches and adds in one flow (a local source wins), `update` plans every newer package with one code, `list` is a table with installed, available, update and origin; the lock records `installed` and `from`.
- `act-doctor` check `entry-waits-done`: an open task or backlog item whose Open section (`## Open` or `## Offen`, after the last `---`) names an entry that is archived or `status: done`; ids in the history are not read. A note only.
- `act-doctor` check `decision-no-question`: a task, or with `inbox-decisions: immediate` a backlog item, with `decision: open` whose Open section names no open inbox question (`Q<n>` with `status: open`). A note only.
- `act-update` files one todo with the scaffold diff for each docs scaffold file the template changed whose project copy lost its `<!-- act:default -->` mark (a translation) or carries it but was changed.
- `watch_run.py` follows a test or probe log (file or stdin) and prints the first red line at once; the exit code follows the runner's summary, a log ending without one exits 2. Built-in patterns for Playwright, Vitest and pytest.
- Rule `R-cost-wait`: a test or probe run expected to take over about five minutes is watched with `watch_run.py`, and the first red attempt is reported at once, retries pending.
- Coding sets `nuxt`, `python`, `ci`: rerun the last failed tests first, keep dependent groups from dropping silently, stop-after-N only on purpose, `interruptible` branch pipelines.
- `update.py --plan` names sections and keys of the scaffold `config.md` that the project's `docs/ai/config.md` lacks (new line under `[8/10]`), found by key and mark, not by heading words; `act-update` has the assistant add them.
- `act-doctor` check `config-scaffold`: with `--inbox` one todo per scaffold state lists the settings `docs/ai/config.md` lacks, with default values; `## Chat shortcuts` in the scaffold now has the mark `<!-- act:chat-shortcuts -->`.
- Rule `R-human-chat`: a question answered in several places has all answers evaluated; the chat wins over the inbox file, a stark contradiction goes to the human first.
- `act-idea` checks the way back of a schema migration on the migrator itself; `act-deps` prefers a framework's own update command; `act-adopt` and `act-packages` note foreign ideas as bullets, never as sentences.
- `CR-javascript-toolchain`: own script options never take Node option names; an env file that must not change the environment is read with `util.parseEnv`.
- `CR-sql-migrations`: a migration that has run outside one's own development database is never edited; a fix is a new migration.
- `act-doctor` notes `docs-fixed-path-missing` (a file the template reads by path, such as `testing.md`, missing beside its folder) and `docs-line-long` (a line over 2,000 characters in such a file); both follow `docs-order`.
- Rule `R-code-test-level`: test logic on the cheapest level; an end-to-end test proves the wiring with one representative case; extend an existing test first; siblings sharing code get one test.
- `act-test-gap` gets a second mode, thin out: it proposes duplicate, mergeable and cheaper-level-covered tests as a list; only what you approve is deleted.
- `tools: grok` and `tools: grok-build` are accepted as aliases of `cursor` (Grok Build, formerly Cursor); the key and the `.cursor/` paths stay, the display name appears in the MCP catalog, the integrations catalog and the package format.
- MCP catalog: start form per package manager for stdio servers (`npx`, `pnpm --silent dlx`, `yarn dlx --quiet` only for Yarn 2+, `bunx --silent`); `act-integrations` picks it from `packageManager`, `devEngines` or the lock file.
- `docs/ai/recurring.md` lists recurring tasks (interval, last run, next due); `init` creates it with `act-doctor` every 14 days and `act-audit-docs` every 30, migration `016-recurring` adds it once. A file that exists is never touched.
- `recurring.py list|done <task>|add <task> <days>` reads and writes only `docs/ai/recurring.md`; the session start names each due task once a day (`[act] due: <task> since <day> (every <n> days)`); `act-doctor` and `act-audit-docs` end with `done`.
- `act-audit-docs`: every checker returns one table `Statement | Verdict | Evidence` (at most 40 rows, deviations first, one count line for the rest); a file it cannot read is a `not readable` row and is never worked around.
- `act-audit-docs` plans before it checks: a table of docs files with data-as-of line and age since the last commit, a files-to-sources table, and one checker per file group built from it.
- Config key `docs-audit-exclude` (default `none`): patterns (`*`, `**`) for files and folders `act-audit-docs` leaves out, such as result data; the plan names what was left out.
- `act-audit-docs` adds a contradiction pass over statements on one topic in several docs files (code and configuration outrank decisions, these outrank docs) and files each security observation as an inbox report.
- Rule `R-work-memory`: the tool's own memory holds only person- and machine-related facts; what holds for every clone becomes an own rule or a learning, and an outdated entry or learning is changed or deleted, never contradicted.
- `act-doctor` notes `memory-dead-ref` (a memory entry naming a file, script or rule the project lacks) and `memory-size` (over 50 entries) for `~/.claude/projects/<project>/memory`; read only when `outside-root-allow` covers it, never written.
- `act-update` files one inbox question when an own role file, rule or coding rule repeats, line for line, a refusal sentence the template now carries itself (marked list in `checks.md`); strike all, keep, or strike named lines.
- The `docs/ai/config.md` scaffold carries one default chat shortcut, `chat:...` for "continue (evaluate questions, tasks and whiteboard)", the same in every language; migration `017-chat-shortcut-rows` adds it once where it is missing.
- `update.py` ends with a note when the `act-update` skill changed with the update: read the installed skill again and carry out the steps after the run from it, not from the version loaded before.
- Todos a tool files for the assistant itself (such as `config-scaffold`, `translate-scaffold`) carry `by: assistant`; board and session start list them as its own work, not under 'Waiting for you'; migration `018-assistant-todos` marks open ones.
- `act-doctor` reports the project's Git Bash mirror path (`D:\d\...`) when it exists, which a program creates if it receives a `/d/...` path in file content or a heredoc; it deletes nothing.

### Changed
- `R-role-worker`: a worker's result comes in its reply, never as a file; its throwaway folder holds working material only.
- `R-work-handover`: an instruction that lifts the token limit up to a named end holds until then, recorded with date and hour in the task state; "no limit" means the most the context window allows (its 80 % cap).
- `R-cost-delegate`, `topics/delegation.md`: before a `builder` assignment, list where the code uses a shared type or function it alters; each such file joins the scope or is named.
- Roles: `explorer` gives its searches and hit counts for an absence finding (asked for in `act-idea`, `act-prepare`); `builder` runs formatters on named files and writes drive or relative paths into files under Git Bash.
- `CR-nuxt-tests`: local unit runs drop the variables the CI unit job does not set. `CR-nuxt5-channel`: `engines.node` and the peers follow the nightly instead of fixed Node minimums.
- `act-deps`: a high or critical finding already in the lockfile moves into the first step that touches it; only the human adds accepted findings. `act-compact`: the merge output goes to a throwaway file.
- `act-release` step 3 runs `act-security` with scope `since <latest tag>`; the blocking rule and the lower-severity list live in that skill now.
- The `cd-git` row in `config.md` names the rewrite of the plain form `cd <folder> && git …` to `git -C`.
- `cd-git`: in `block` mode under Claude Code, a call that is just `cd <folder> && git <arguments>` runs as `git -C <folder> <arguments>` once all other checks pass it, instead of being refused; any other form is refused as before.
- `outside-root`: a `for` loop whose variable is used only behind a written-out `<scheme>://<host>/<path>` keeps its words out of the read scan, as behind the host alone; refusing a loop that puts its variable into a URL names the way out.
- `R-code-commit`: within a step the affected tests run with lint and typecheck where set up, also for the orchestrator's own fixes after a BLOCK (`topics/code-checks.md`).
- `protected-watch` calls a file below `.claude/` or `.github/agents|instructions/` a "Claude settings, role, skill, rule or instruction file" in its messages and incident log.
- Rule `R-cost-wait`: the summary line also names checking the result of a worker that only announced waiting for background work that has ended.
- `CR-nuxt5-*`: `nitroContextDetection: false` also with the i18n release for Nuxt 5 (sharper exit check); typed locale targets; `useKV` from `nitro/kv`; keep-alive patch recipe. `CR-nuxt-tests`: prove once that the type check reads own types.
- `git-metadata-guard` and `protected-watch` also protect `.claude/rules/` (project and home) and `.github/instructions/` like the agents folders: workers never write them; the glob limit no longer cuts two-segment candidates.
- `R-safe-approval`: a target from an environment or credentials file is not shown to be local; name host and database before the first write, free only loopback (no tunnel) or a test target from `testing.md`.
- `R-safe-dev-server`: browser checks run headless; the browser tool's launch arguments are checked before the first browser step of a session.
- `act-update`: the long `update.py` output goes to `.act-local/tmp/<YYYYMMDD>-act-update/`, only the lines the steps need are read, and the folder is removed after the last step.
- Coding sets `nuxt` and `nuxt5` are about 30 % shorter at start: duplicates point to one text; reported cases and nightly-bound workarounds moved to `.act/coding/reference/`, not loaded at start, named by symptom and section.
- Rule `R-cost-wait`: when a worker drives a long run, the main session reads its log with the tool's watch (`Monitor`) and reports a red attempt, an abort, a stall or an overrun at once.
- `act-commit` step 7 compares the index with this commit's paths before committing, stops on anything staged outside them, and commits with `-- <paths>` (both sides of a rename).
- `context-hint` is capped at 80 % of the model's context window under Claude Code too, never raised; the status line shows a larger window in brackets (`ctx 125k/250k(1M)`), the session start names a smaller value to set.
- CI rules: only a fast pre-stage (critical tests, changed specs) aborts at the first failure; dependent Playwright projects run separately; clone depth keeps the comparison state. `CR-nuxt-tests`: seeding in `beforeAll` under `fullyParallel`.
- The default of `context-hint` is 250000 (was 180000); migration 019 moves a project that still has `180000` and leaves any other value or `off`.
- `act-doctor`'s repeated-rework question recommends a boundary-case catalogue in the assignment instead of a check when every reason is `edge-case`; mixed reasons get one hint sentence.
- The daily background check also reads each `packages-sources` index, so the board can show what is available.
- `packages.py update` leaves out a package refused at staging (bad signature, unreadable zip, unverified under `block`, `requires-template`) and updates the rest.
- `R-role-worker`: a writing script or worker checks its target files against the `Write scope:` before writing and `git status --short` before its result; every git probe is isolated, whoever starts it; a bash probe script runs with strict options.
- `R-human-ask` and `R-work-record-now`: a todo names the ways tried in one "Checked:" line, a partly done todo is cut to the rest, a new one holds only steps; package `homenet` `R-homenet-handoff` matches.
- `CR-sql-mariadb`: reported pitfall of a dump with history from MariaDB below 11.5 loaded into 11.5 or later (current rows land in the history); check the target version and current rows afterwards.
- `R-safe-dev-server` and `CR-nuxt-*` test rules point to `test_env.py` (`topics/test-env.md`) for projects with the test-env section.
- `act-doctor --inbox` no longer asks about checks that refuse workers; `act-update` closes an open, unanswered question of that kind with a note; where the feedback does not send usage, the report names the refusal counts in one line.
- Feedback with scope `c` also sends the checks' refusal counts (`refusals` per role, `refusal_classes` per class) as growth since the last send, kept per day so that pruned days are not counted twice.
- `act-update` replaces a docs scaffold file the template changed when the project copy still carries `<!-- act:default -->` and equals the installed template file; `--plan` names it. A changed or translated copy gets a todo.
- `entries.py state` also appends the state line, dated, to the task file's `## History` (`## Verlauf`), creating it when missing; with `state`, a BOM and CRLF now stay.
- A learning note under `docs/project/learnings/` carries `origin:` (task or bug id, or what happened) and `date:` in its head (`act-bug`, `act-commit`, `docs-order.md`); a statement that no longer holds is changed, not contradicted.
- `docs-line-long` says "a file every worker reads first" only for `testing.md`; for the other fixed-path files it says "a file the template reads by its path".
- `R-docs-order`: a file the template reads by its path (`testing.md`, `architecture.md`, `coding_rules.md` …) stays as the entry file when split, its parts in the folder of the same name; `docs-file-long` says so for it.
- `R-safe-dev-server`: the test port is the one `testing.md` names (used by this project alone); a setup reusing a running server checks a mark of its own app first.
- `CR-nuxt-tests`: close self-opened Playwright contexts in an auto-fixture; run folders only under the throwaway folder, removed by their maker once the server is gone.
- `testing.md` holds principles, commands, test server, test data, coverage and the latest result only, and `act-audit-docs` writes no run log there; `test-writer`: one behavior per test, the steps of one end-to-end flow in one test.
- `write_scope` counts a refusal of a target in the system temp directory or the scratchpad under the new class `system-temp`, with its own sentence in the doctor question; the verdict is unchanged. The reading roles carry the read-only sentence.
- `throwaway-place` also notes a worker's file written directly at the top level of `.act-local/tmp/` (never a refusal); a subfolder of `.act-local/tmp/` stays silent for a worker.
- `worker-scope-overlap`: a start with neither `Write scope:` nor `Tests:` counts as `Write scope: none` for `web-fetch`, `claude-code-guide` and a plain project agent that lists only reading tools; any doubt keeps everything.
- `packages.py remove <id>` for an active package lists before `--yes` where the project and other active packages name it (`path:line`; conversation files under `docs/ai/` skipped); a find, or git failing, refuses `--yes` unless `--despite-uses`.
- The scaffold translation todo names the whiteboard starting text in `docs/ai/README.md` as the one code block that is translated; its mark line and the `{identity}` placeholder stay unchanged.
- `act-audit-docs`: the explorer gives a verdict per statement of the docs (holds / does not hold / not found, with `path:line`); a data-as-of date moves only for a file whose statements were all verified, in the workflow script and the skill text.
- `worker-run-watch`: a finding marked `author uncertain` still notes the worker and orchestrator but no longer gets its own incident-log row; one count row `uncertain findings` per day shows the number. Certain findings are unchanged.
- `topics/checks.md`: the `R-cost-delegate` section is about a fifth shorter (repetitions merged, details the check scripts' headers state replaced by pointers) and shows an example of a narrow `Tests:` line; no rule or check changes.
- `CR-nuxt5-*`: drop the keep-alive `Connection: close` stopgap and the dev badge nonce workaround (dev draining stays); delete files after their last use, never empty them; run `nuxt prepare` by hand; new: start check, `staticRoutes`, fonts.
- `CR-nuxt-tests`: `nuxt typecheck` still reads `.nuxt/` with an own `buildDir`; the local way is `vue-tsc -b` over a solution tsconfig. `CR-nuxt-basics`: `vue-tsc` 3.4.1 breaks with TypeScript 7, keep `typescript` below 7.
- `R-code-checks-intact`: a test that ran red after a behaviour change the human decided is adapted without asking, as strict as before; reason and change go into the journal, the `reviewer` checks both; loosening stays forbidden.
- `R-human-chat`: a question the human asks in chat comes before all other work and is answered without waiting for running workers, the end of the task or a commit; `R-human-inbox-first` puts `by: assistant` todos after triage.
- `R-safe-no-shell-delete` bans only what its check sees, a recursive delete through a shell command; a fixed path or a guarded variable (`"${D:?}"`) in any other delete target is advice.
- `outside-root`: a refusal now lists the allowed places after "its allowed places": the project root, `outside-root-allow` entries (read-only ones marked), `additionalDirectories`; at most 6, then `+<n> more`.
- The refusal of a write outside the worker's write scope names its kind in the first sentence (shell write, file tool write, inline code, read-only assignment, system temp or scratchpad) and points to writing inside the allowed patterns.

### Fixed
- `CR-nuxt-tests`, `CR-python-tests`: after a red run the failed tests run alone, then the tiers of `R-code-commit`; the old "then everything" contradicted it.
- `handover.py`: `answered-inbox` also names an open question with an answer written in the file; `board.py` no longer counts a fence opener as answer text.
- `doctor.py`: the config-scaffold todo lists missing sections with the heading in backticks, not as a Markdown heading inside a list.
- `reference/nuxt5.md`: keeping the keep-alive stopgap is no safe default on a fixed nightly; it costs parallel clients their response.
- `worker-run-watch`: a writing call of the main session marks its activity at its start, so a finding whose worker call ends while that call still runs is `author uncertain`; a call spanning the whole window stays invisible.
- `commit-hashes`: a hash in backticks directly behind the word `Sitzung` or `session` (any case, spaces and at most one colon between) draws no note; any other hash, also a second one in the same text, keeps it.
- Board: an open `by: assistant` todo whose `for:` names another identity counts under "For others"; own-work todos no longer make a task they name count as waiting; migrations 014 and 017 show a purpose in `--plan`.
- `secret-scan`: a message file named by `-F` inside a short-option cluster (`-aF msg`, `-aFmsg`, `-aF - < msg`) is scanned, within the time limit, and matched against accept entries by its path from the repository top.
- `git-metadata-guard`: a `git config --get $KEY` line in a quoted heredoc that `cat >`, `tee` or `git commit -F -` only stores is no longer refused when nothing follows the end word; `'EOF'-` ends no heredoc.
- `git-metadata-guard`: a path built with a substitution or variable (`$(echo .claude/./rules)/a.md`), an 8.3 short name (`CLAUDE~1`) or a glob of three or more segments is judged like the written path; a glob too large to expand is refused.
- `outside-root`: after `sed -ep`/`-nep` the next word is a file, a script file in `--file=<f>` or `-f<f>` is judged as a path.
- `outside-root`: `eval` or `source` as a path segment (`src/eval/notes.md`) no longer makes a heredoc body count as run by the shell.
- `outside-root`: heredoc bodies that `eval "$(cat <<EOF` or `source <(...)` run are read as commands; more than 500 such lines are refused instead of slowing the hook past its time limit.
- `secret-scan`: `git commit -F - < file` scans the message file the redirection feeds in.
- Migration 017 adds the `chat:...` row only when no table row (with its closing `|`) has that key, in any letter case.
- `worker-cap`: the scope bracket hint reads the assignment first and sets its mark only for a non-empty prompt, created exclusively, so parallel calls give one hint.
- `act-doctor` `config-scaffold`: names the value that applies for each missing key, placeholder rows included; `language-docs`, `language-chat` and `board-others` show no fixed default.
- The `update.py` plan lists group IDs only for rule, coding and method sets; topic pages, coding references and READMEs show the file diff, and a set changed only in its header shows its diff instead of nothing.
- A package role copy whose frontmatter the project changed (other than `model`/`effort`) counts as edited: a package update keeps it and names it in the plan instead of overwriting it.
- The `/clear` hint (`context-hint`) and the `tips` reminders come in the same prompt: they run in the synchronous `UserPromptSubmit --act-check` hook, no longer one prompt late from the async one (after `/clear` in the new session).
- `update.py` (also `--catch-up`) and `packages.py add|remove|install|update` stop before writing while a worker runs, instead of leaving `.act/` new and settings and bridges old; the first update to this version runs unchecked.
- `act_local_tidy.py` keeps a folder whose registered test server's root process is gone while something still listens on its port (age run, `--folder`, `--task`), and says so.
- `worker-scope-overlap`: `SessionEnd` with a reason other than `clear` ends that session's entries, so its workers stop blocking a start in a new session before the 15-minute rule; `/clear` ends nothing.
- `packages.py`: install date of a package named like a lock key; a damaged `fetched.json` no longer turns zips local; the list time limit covers name resolution; `list --source <folder>` says `local`; old check values show as `legacy (…)`.
- `packages.py`: a changed `fetched.json` between plan and `--yes` stops the run (partial: a record deleted entirely is not caught).
- The `config-scaffold` todo names the value that applies while a key is missing and marks where the scaffold differs (`outside-root`); act-update enters such a row with that value and asks once, never changing a check silently.
- Status line under GitHub Copilot: the context segment reads Copilot's live context field, never a session total, and caps the limit at 80 % of Copilot's window, where Copilot compacts on its own.
- Under GitHub Copilot on Windows a writing worker binds to its `Write scope:` by claim (role, session, `agent_id`); an unbound one gets a note instead of the precaution block; `SubagentStop` ends its entry.
- `worker_scopes.py --free <id>` frees an entry registered under Copilot on Windows without `CLAUDE_CODE_SESSION_ID`; `worker-cap` finds the `Cap:` line of a claimed Copilot worker.
- The precaution block of `worker-write-scope` says that binding the worker failed and names the way out, instead of asking for a `Write scope:` line.
- `Write scope: none` followed by a bracket remark or `·`, `|`, `;`, `,` and more text means `none`; a pattern list ends before a separator followed by a header key (`Cap:`, `Tests:` …).
- `act-update` replaces Claude Code tool names in old Copilot role files by the Copilot aliases (only a list the template wrote); `act-doctor` notes such names.
- The incident log no longer opens a day's report from `uncertain findings` rows alone; they are entered only when a certain finding opens the report or a report of the day is already open.
- `act-doctor` no longer reports `memory-dead-ref` for a Windows path with spaces in backticks (e.g. `C:\Program Files\GitHub CLI\gh.exe`); project paths written with `/` after it are still checked.
- `config.py` and migration `011-packages-section` find `## Packages` and the Archive section by the marks `<!-- act:packages -->` and `<!-- act:archive -->`, so translated headings work; a file without marks falls back to the English headings.
- A role in `docs/ai/local/agents/` named like a template role is now reported as skipped and never read, with where additions go: the body of its bridge `.claude/agents/<role>.md`; the export and init texts say the same.
- `act-doctor` check `own-rules-size` now counts files that the "Own rules" sections import with `@` (nested too, each once); before, an imported file loaded at every start without counting towards `own-rules-budget`.
- The session start no longer reports "newer version … (have …)" for a package that rests unused and was never installed; `packages.py remove` of such a package deletes its folder and its zips with their signatures in one run.
- `outside-root` no longer reads the script of `sed -ne` or `--expression=`, a pattern literal in `python -c`/`node -e` or a pattern word in an unquoted heredoc as a path; `//host/share` literals and file APIs stay checked.
- `outside-root` judges a word that starts with an environment variable by its value in the shell's own form: Bash `$NAME` (capitals on Windows, never `$_`), PowerShell `$env:NAME`, `%NAME%` in `cmd /c`; a PowerShell `$path` passes.
- `git-metadata-guard` lets a read of a protected file with `Select-String`, `Get-Content`, `cat`, `grep` and the like pass, also behind `$var =` or in a script block; its refusal names `git config --get`; a write stays refused.
- `secret-scan` no longer takes the target of a redirection (`git add a 2> b`, `2>/dev/null`) behind `git add` or `git commit` for a pathspec.
- `worker-write-scope`: `-LiteralPath` of nine cmdlets (`Set-Content`, `Out-File` …), path literals in `python`/`node` inline code are no wildcard; `Remove-Item`, `Copy-Item`, `Move-Item` stay. Glob refusal: quote (Bash), `-LiteralPath` (PS).
- The note on an unreadable `Cap:` line now also comes for `Cap: 0` and `Cap: ~0`, which carry no number above 0.

## [2.8.0] - 2026-12-05

Security checks close the bypasses through git options, further git commands, `wsl`, `$(…)` and PowerShell; the teaching skills move into the package `teach`; the status line, worker refusals and `update.py --plan` get quieter and truer.

### Highlights
- **Teaching skills are a package:** `act-teach` and `act-slides` are now the package `teach` (`/act-packages add teach`); the `standard` profile no longer lists them.
- **Four bypasses closed:** a secret read via `git --attr-source`; worker git commands (`receive-pack`, `worktree`, `gc`, `fetch`, `clone`); `wsl` and `$(…)` detours; PowerShell forms (`. git reset`, `cmd /c git`). Older projects: one warning.
- **`update.py --plan` is truer:** it judges rule moves against the fetched template, so a `docs/ai/local/rules.md` that only a move would change is named as one the update writes into and leaves out of its commit.
- **Osv fix hints:** `security_scan --deps` and the deps-scan check show the smallest osv-scanner fix newer than the installed one; a finding without one is marked a likely range artifact, cross-checked by npm, pnpm, composer or pip-audit.
- **Quieter status line:** it shows only what is new, as in `act · new: 1 question, 2 todos, /act-update · ctx 220k/180k`: open questions, todos in their first 24 hours, a waiting update, the context with its limit.

### Upgrading from v2.7.0
- Using `act-teach` or `act-slides`: run `/act-packages add teach` after the update; an unedited copy of the two
  skills goes with the update, an edited one stays.
- The update adds a `PermissionDenied` hook entry to `.claude/settings.json`; start a new session so Claude Code reads it.
- Had `teach-lessons: docs`: the update removes the row from `docs/ai/config.md` and names the value; after
  `/act-packages add teach` run `python .act/scripts/packages.py settings teach teach-lessons=docs`.
- Every worker start is refused when its scope entry cannot be written, an unrestricted one behind a linked `.act-local` too.

### Added
- The bridge `GEMINI.md` for Gemini CLI, written while `gemini` is among `tools`, like `CLAUDE.md` for `claude-code`; migration `015` creates it in a project that already lists `gemini`; an existing file is never overwritten.
- The update offers the package `teach` to a project that used the teaching skills (`.act-local/learn/`,
  `docs/learn/`, `docs/presentation/*.md` or `teach-lessons: docs`); it only reads the project for that.
- A project with `copilot` and without `claude-code` in `tools` gets the template's hooks as
  `.github/hooks/act.json`; `update.py` renews and removes it, and `doctor.py` reports it missing, outdated,
  changed or running twice.
- `python .act/scripts/worker_scopes.py` lists this session's not-ended worker entries; `--free <id>` marks one ended only when the session's transcript proves that its worker ended, so no entry blocks until the time limit just for that.
- The board and the session-start excerpt say when a list was cut: `- … +N more (docs/ai/inbox/)` below a cut group or the answered list, and the excerpt's `+N more` counts every open entry not shown.
- `whiteboard.py --check` hints when a file has `###` headings but no `## ` entry (one block); the session-start whiteboard notes now wait for the owner to finish writing and treat an event reminder as due once it came.
- The session start names the project's chat shortcuts (`chat:<abbreviation>` rows of `docs/ai/config.md`, value = meaning) in one line next to the output depth.
- An own rule keeps its id also when written as `` `R-x` — text ``, bold (`` **`R-x`:** text ``, with a title too) or `` **`R-x`** — text ``; `rules.py --validate` notes an id-like start that is not read as an id.
- `rules.py --list` shows an own rule as `[+] <id> — <first sentence>` (the sentence alone without an id), cut at about 100 characters.

### Changed
- `update.py --plan` no longer expires. A real run applies the plan only if source, channel, `--ref` and installed commit match; otherwise it stops before fetching, keeps the file and asks for a new `--plan`. `--plan` clears the old file first.
- Rule `R-work-record-now`: an addition to an open entry goes into the section it changes; history and the open part sit at the bottom, headings in `language-docs`, the answer label stays last.
- Rule `R-work-record-now`: a point handed from one entry to another is written into the receiver, with its origin, in the same step; only then does the giver note the hand-over.
- Rule `R-human-ask`: before a step goes to the human for lack of access or knowledge, the set-up ways are checked (integrations doc, MCP servers, other sessions); the todo names what was checked.
- Rule `R-cost-wait`: when a worker's final message says it waits for its own background work and that work has ended, the orchestrator checks the result directly instead of waiting on.
- Assignment header `Tests:` names the files and folders the runs really read, no parent folder; the runs work in the throwaway folder, with `TEMP`/`TMP`/`TMPDIR` pointed there where the runner allows.
- An answered inbox question is the dated approval for exactly the step and text it names; after a refusal by the tool's permission check, no second attempt before a narrow permission is in place.
- Rule `R-work-handover`: from `context-hint` on no worker starts for a new topic; a request is only booked, running work is committed, then `/clear`. A higher limit needs the human's explicit number.
- The orchestrator's `PROTECTED FILES CHANGED` report adds that the change is expected and no error when the call ran the template's `update.py`, `packages.py`, `init.py` or `adopt.py`.
- Whiteboard entries are processed only once their owner says they are done writing, and then leave the file in the same step. An existing `docs/ai/README.md` keeps its text; the new one is `.act/skeleton/README.md`.
- `init.py --target`, and so `adopt.py --apply`, writes the scaffold `README.md` when the root has no README (any name or case: `readme.rst`, `README`); an existing one stays, `update.py` adds none.
- The refusal of an overlapping worker start also names a worker that already finished or never started: the fallback
  frees it after three hours (15 minutes of a quiet transcript in a later session), or the owner deletes its entry file.
- `worker-run-watch` now also watches every Python and Node call with inline code (`-c`, `-e`, `-p`) or a program from
  standard input (`python -`, a heredoc, a pipe), not only those that start a process; `R-role-worker` says so.
- The setting `teach-lessons` (`local` | `docs`, default `local`) moved into the package `teach`, which asks for it at
  install; the template's `act-audit-docs` no longer mentions it, the package adds that part.
- Migration `013-teach-lessons-row` removes the row `teach-lessons` and its paragraph from `docs/ai/config.md` (a
  package settings block stays) and names a value other than `local`; `012` only offers the package.
- When the context-size hint cannot save its state (`.act-local` is a link or leaves the project), it says so in
  one clause, since it then repeats on every prompt; other projects see no change.
- The reply to `idea:` names the kind the whiteboard reads from the heading (`Note:`, `Bug:`, `Reminder <date>:` …)
  and what follows, e.g. that the session start will not report a note; a plain idea is answered as before.
- Migration `009-whiteboard` names an old override `docs/ai/local/skeleton/concept/README.md` that has no counterpart
  at `docs/ai/local/skeleton/README.md` and tells you to move it by hand; nothing is moved.
- The dispatcher's hook time limit refusal and note now also give the seconds since the hook started and when its
  first check began, to tell a slow start from a slow check.
- The refusal of a recursive delete in a shell now names the ready form: `python -c "import shutil;
  shutil.rmtree(r'<literal path>')"`, or file by file.
- The hashes of generated files (`CLAUDE.md`, `AGENTS.md`, `docs/ai/local/rules.md`, `.github/hooks/act.json`) moved
  from `.act-local/cache.json` into `.act-lock.json`, so a fresh clone renews a stale bridge; migration `014` moves them.
- A refusal of a Bash or PowerShell call by `git-discard`, `commit-pathspec`, `worker-git-write`, `git-metadata-guard`, `recursive-delete`, `template-write-guard` or `worker-write-scope` ends with: nothing of the call ran.
- The refusals of `worker-git-write` and `worker-write-scope` end with a way out for a worker: name the git step, or
  the file and the change, in the result (read-only: return it); `worker-git-write` also points to the list of refused
  forms.
- The `write_scope` sentence for a read-only assignment (`Write scope: none`) now also names a redirect, `tee` and
  inline interpreter code as writing; `R-role-worker` points to the full list of refused git forms in `checks.md`.
- The worker rule on git in another folder now states the whole form: `git -C <folder written out>`, alone in its call, no `cd` or `pushd`, no script or interpreter with `cwd=` set to that folder; the rule no longer sends the worker to `checks.md`.
- The doctor question on counted refusals adds, to option a), the `read-only-scope` sentence for blocked roles that have no write tool and do not carry it yet, when refusals of that kind were counted; otherwise the text is unchanged.
- The refusal of an overlapping start says that a start without `Write scope:` counts as everything until its worker ends or the time limit passes, that `Write scope: none` without `Tests:` never blocks, and names `--free`.
- `worker-write-scope` refuses a start whose `Write scope:` or `Tests:` names an existing folder without `*` or a trailing `/` (`docs`), and names the way out: write `docs/`. A `Tests:` word dropped before stays dropped.
- `init.py --target` warns when the template checkout has changed, new or deleted files under `.act/`: they are copied as they are, the lock names `HEAD`.

### Fixed
- `outside-root` now reads a Bash read by input redirection without a program (`$(< F)`, `` `< F` ``, a statement `< F`, also in a shell's `-c` text) like `cat F`: a path outside the project and its allowed places is refused.
- `write-guard` now reads the `-c` code of `Start-Process pwsh -ArgumentList` (also `-FilePath`, a comma list with blanks, `@( )`) and perl's glued code (`perl -e'...'`) like `pwsh -c '...'` and `perl -e '...'`.
- `init.py` no longer ticks the coding sets `vue` and `nuxt` for a project below version 3 (`vue: ^2.7`, `nuxt: 2.x`, stack hint `Vue 2`) and names each set left out; the profile stays `full`.
- `outside-root` no longer reads `--regexp=`, `--expression=`, `-e<v>` or `git grep -e` values as paths, nor
  `--text` of the project's `.act/scripts/feedback.py` run by Python with no prior directory change.
- `secret-scan` no longer reports an unquoted value in a Markdown file that is one backtick-quoted call or member
  path; bare words, other file types and random-looking values keep their verdict.
- The doctor question on repeated `worker_git_write` blocks no longer assumes a template role file carries the
  sentence: it offers to adopt the sentence unless a file the worker reads already carries it, then a report.
- With `\\?\` on one real path only, `unit_copies`, `rules.py`, `board_refresh` and `security_scan` no longer judge a
  path inside the project as outside; `worker-git-write` grants no exemption when a real path cannot be read.
- When a migration fails after it changed files, the update names those paths and keeps them in
  `.act-local/migration-<id>-paths.json`; the next update commits them with the migration, and a path a migration
  forgot to return is committed too.
- `act-doctor` no longer reports `docs-link-dead` for a backtick path `docs/project/….md` that follows an example hint
  (`e.g.`, `z. B.`, `for example`, `zum Beispiel`) in the same sentence; Markdown link targets stay checked.
- `worker-git-write` no longer refuses `git apply --check`, `--stat`, `--numstat` or `--summary` for a worker, also with
  `--index`, `--cached`, `--ignore-whitespace`, `--ignore-space-change` or `--whitespace=<action>`; other options stay
  refused.
- `worker-git-write` decides a `-C` chain with an absolute folder from the last absolute one: `cd $X && git -C sub -C
  <absolute folder outside> commit` is no longer refused; a variable before it still is.
- `worker-git-write` no longer refuses `git apply -h` (it only prints the usage) for a worker; a bare `git apply` and
  `-h` next to other words stay refused.
- Windows extended `\\?\` real paths no longer count as outside the project, so parallel worker starts and
  `.act-local` writes are no longer refused at random.
- Windows extended `\\?\` real paths no longer let `worker-git-write` treat a folder inside the project as outside,
  make `secret-read` refuse a listed `.env`, or make `protected-watch` call a watched path linked and not restore it.
- With `\\?\` on one real path only, `act-adopt` no longer reports a plain file as a link, `worker-run-watch` no longer
  lists a repository twice, and an absolute `Write scope:` pattern inside the project is no longer refused.
- The refusal of a `Write scope:` or `Tests:` start whose scope cannot be recorded now names the reason (for example
  `.act-local is a link or junction`) and says to make `.act-local` a plain folder inside the project.
- `worker-scope-overlap` frees the entry of a worker that ran in the foreground when its call returns (its `meta.json`
  says `foreground` and `finished`); a finished `web-fetch` no longer blocks every start for three hours.
- `worker-scope-overlap` drops the entry of a start that auto mode refused (new hook event `PermissionDenied`).
- A start whose entry cannot be written (any scope, not only a link) is refused with `cannot be recorded` and the reason;
  in `warn` mode it is one note. Before, the worker ran unbound and unseen by the overlap check.
- The PowerShell readers no longer read the directory behind git's `-C` as a nested `-c` command
  text, so `git -C "<text>" status` is no longer refused for that text.
- `template-write-guard`: a target that names `.act-local` in an unknown folder (a loop variable) now asks to show the
  place instead of the text about moving or removing `.act-local`; the refusal itself is unchanged.
- The refusal of inline interpreter code with a Git-Bash drive path (`/d/x`) says on Windows how Python reads it and to write the path relative or as `D:/...`; the verdict is unchanged.
- `update.py` stops with exit 1 and changes nothing when `.act-lock.json` is there but cannot be read (conflict marks, broken JSON, a folder, a dangling link), also with `--plan`; a link to a readable lock and a missing lock behave as before.
- `update.py --versions` and the daily background check offer no update when the source's tip is an ancestor of the installed commit (read-only, no fetch, 2 s per git call); a recorded note is cleared. If git cannot tell, nothing changes.
- The `update.py` doctor step no longer subtracts refusal questions from the finding count of `doctor.py`; only the tier questions, which that count includes, are taken off.
- Migration `010` also finds the oldest wording of the `.gitattributes` comment ("Generated bridges (…)") in the file and in the lock; it keeps CRLF line ends.
- `config.py` skips fenced code blocks when it looks for `## Packages` or a settings block; migration `011` adds a missing blank line before the section it inserts.
- No script, hook or migration passes `newline` to `Path.write_text` (Python 3.10 and later only); they write the same bytes through `write_bytes`.
- A `replaces` line for a rule that an active package brings is no dead id any more in `doctor.py` and `rules.py --validate`; doctor keeps the `changed since` baseline for it. A removed package or an unknown id stays a finding.

### Security
- The git checks read a PowerShell variable assignment in every form (`$r=git commit`, `$x.y =`, `$a, $b =`, `??=`); the
  write guard frees a read-only git call behind `-C <dir>` or a git option without a value.
- `secret-scan`, `danger-scan` and `deps-scan` end a location change in the text of `bash -c`, `cmd /c` or
  `pwsh -Command` with that text; a commit inside the text still sees the change.
- In those scans `Set-Location -ErrorAction Stop ..\x` skips the option's value; an ambiguous abbreviation (`-e`) and a
  drive such as `HKLM:` or `1:` leave the folder unknown.
- The alias lookup for a commit's `-C` folder reads a PowerShell path.
- Git in a PowerShell call is read with PowerShell's own reader: a backslash path, backtick continuation, `.`, `&`, a
  script block, a group or `cmd /c` no longer hide a git call from the git checks; `.\` and `..\` anchor
  `worktree remove`/`move`.
- The git checks see a git call behind `wsl`/`wsl.exe` (`wsl git commit`, `wsl -e …`, `wsl bash -c "…"`);
  `worker-git-write` never exempts `wsl --cd <dir>`, `env -C <dir>` or a `cd` in the wsl line; `git-discard` refuses `wsl --cd`.
- `secret-scan`, `danger-scan` and `deps-scan` read git in a PowerShell call with PowerShell's own reader:
  `git -C ..\x commit` and `Set-Location ..\x; git commit` are checked in `x`, no longer in the start folder.
- The write guard reads a git list source behind `-C .`, `--no-pager`, `-P` or `--attr-source` as without it and
  refuses one behind any other global option, in PowerShell too; `worker-git-write` sees `.\git-lfs.exe pull`.
- `worker-git-write` refuses `worktree remove <name>` and `move <name> …` from outside unless the word is absolute or
  starts with `./` or `../` (git reads a bare word as the end of a path), and every `worktree repair` (it rewrites
  all `.git` files).
- `worker-git-write` judges every program `git-<name>` like `git <name>` (`git-commit`, `git-receive-pack`) and always
  refuses `update-git-for-windows`, which changes the Git installation.
- `secret-read` and the write-guard list reader skip all of git's global options that take a value (`--attr-source`,
  `--config-env` …): `git --attr-source HEAD show HEAD:.env` is refused.
- `git --attr-source <tree> <command>` is read with the tree as the option's value, so a write behind it is refused for
  a worker and the git-discard, secret-scan, commit-pathspec, git-metadata-guard and write-guard checks see the command.
- `worker-git-write` also refuses a worker's `receive-pack`, `index-pack`, `unpack-objects` (also `-n`) and `http-fetch`
  in every form; `upload-pack`, which only reads, stays free.
- `worker-git-write` also refuses `worktree add`, `move`, `remove` and `repair` from outside the project when a path
  lies inside it or cannot be resolved, and a relative `-C` when a `cd` leaves the working folder undeterminable.
- `worker-git-write` also refuses a worker's writing forms of `gc`, `prune`, `repack`, `notes`, `remote`, `reflog`,
  `worktree`, `history`, `hash-object -w` and more; reading forms (`notes list`, `remote -v`, `prune --dry-run`) stay
  free.
- `worker-git-write` also refuses a worker's `git fetch`, `clone` and `backfill`, and the writing forms of `submodule`
  and `lfs`; `submodule status`, `lfs ls-files` and the other reading forms stay free.
- `worker-git-write` also refuses a worker's `git-lfs` writes, `git lfs -X …`, `fetch-pack`, `send-pack`,
  `submodule--helper`, a `clone` or `init` from outside into the project, and a `-C` after a leading `cd` that leads
  into the project.
- The PowerShell reader of the write checks splits words like PowerShell: `a#b` is one word, a `<# #>` block comment,
  a lone carriage return and typographic quotes no longer hide a write behind them; `'a#b'` and `echo a #c` stay free.
- A PowerShell assignment to a variable named like a file, `${C:\dir\file} = x` (also `+=`), counts as a write to that
  file; `$env:X`, `${env:X}` and `$function:f` stay free. A drive made by `New-PSDrive` is not seen.
- An alias set earlier in the same PowerShell command (`Set-Alias cat Set-Content; cat .act/x y`) counts: a call is
  read as written and with every value its name had, so a failing or shadowing definition hides nothing. `pwsh -c`
  has none.
- PowerShell `saps`, `start` and `icm` are read like `Start-Process` and `Invoke-Command`. The path-like pieces of
  `perl|ruby -e` code count for write_guard and git_metadata_guard: `perl -e 'print ".git/config"'` is refused too.
- An unquoted `$(…)` or `@(…)` in a git call no longer cuts it short for the word readers: `git -C $(pwd) commit` is
  read whole, so worker-git-write, git-discard, git-metadata-guard, commit-pathspec, commit-hashes and secret-scan see
  the commit.
- Word readers see a script piped out of `echo '…' $(…) | sh` and the command in `git$(…) commit` or `rm$(…) -rf`;
  `wsl rm -rf`, `wsl cat .env`, `wsl python x.py`, `wsl git-lfs pull` are checked; secret-scan keeps a backtick
  span's `cd` in it.
- The checks that read the words of a command no longer slow down with the square of its length on thousands of `$(…)` words or `| cat` stages.
- A script piped into a shell is now seen when its text comes from a backtick span (`` echo `echo 'rm -rf d'` | sh ``) or passes `cat $(true)`; `cat` of any other substitution still reads a file.
- A `\$` inside the text of `bash -c "…"`, `eval "…"` or `wsl "…"` is read as the `$` it becomes (secret-scan's `-c` reader too), so `bash -c "echo 'rm -rf d' \$(true) | sh"` is no longer missed.
- `wsl ~ rm -rf build`, `wsl ~ -d Ubuntu rm -rf build`: a first word `~` is the start folder, as with `--cd ~`, and options may follow it, so the checks read the command behind it; `wsl ~` alone has no command.
- `secret-scan` reads `git$(echo) commit` as the call `git commit`, so a staged secret is found there too.

## [2.7.0] - 2026-11-25

Packages you add to a project after a plan and your yes and take out again, your rule file in `docs/ai/local/`, a
whiteboard per person, and GitHub Copilot on Windows usable again in projects with Claude Code hooks.

### Highlights
- **Packages:** `/act-packages` lists, fetches and installs a package (zip, folder or id) after its plan, a diff of
  every project file and your yes in chat; `remove` puts the project back byte for byte. Format:
  `.act/formats/package.md`.
- **Signed and scanned:** a package's origin is checked with `ssh-keygen -Y verify`; `packages-unverified` (`block`
  default, `scan`, `allow`) decides about one without a valid signature; `package_scan.py` lists what it can do.
- **Copilot on Windows works again:** in a project with Claude Code hooks, GitHub Copilot on Windows refused every
  tool call ("hook errored"); the hooks now run there in PowerShell, and a denial shows its reason.
- **Your rule file moves to `docs/ai/local/rules.md`:** next to your other own files; `act-update` moves it, keeps your
  own rules, boxes and package blocks, and points `CLAUDE.md`, `AGENTS.md` and `.gitattributes` at it.
- **A whiteboard per person:** `docs/ai/whiteboard-<identity>.md` replaces the ideas file, a heading names the kind
  (`Idea:`, `Bug:`, `Note:`, `Reminder <date>:` …); `act-update` moves each ideas file there byte for byte.

### Upgrading from v2.6.0
- If both `docs/ai/rules.md` and `docs/ai/local/rules.md` exist, `act-update` moves nothing: merge them by hand and
  delete the old one; until then every session start says `docs/ai/rules.md is still at its old place`.
- Read what migration 009 reports it left in `docs/ai/concept/` or `docs/ai/proposals/` and move it by hand; answer
  the inbox questions it made from open rule proposals.
- Own scripts or skills that call `ideas.py` or the topic `ideas` need `whiteboard.py` and the topic `whiteboard`.
- Workers can no longer run `git update-ref`, tag changes, a writing `git symbolic-ref` or `git config` writes; leave
  them to the orchestrator, or set `worker-git-write: warn` under § Checks.
- If `docs/ai/local/` overrides rule files of `.act/rules/`, copy in the new sentences of `R-role-worker`,
  `R-work-language`, `R-work-override`, `R-safe-foreign-text`, `R-work-record-now`, `R-human-chat`,
  `R-human-capture`, `R-cost-delegate`.

### Added
- Packages take effect at the next session: their rules are imported in marked blocks of `docs/ai/local/rules.md`,
  rules they disable are unchecked, skill and role copies and check modules follow; all of it goes with `remove`.
- `packages.py plan <zip|folder>` checks a package against the template and shows what installing it would do, with
  every reason when it is refused; `packages.py list` shows active and resting packages.
- Package names: ids may not start with `act`, settings keys carry the package id, and two packages may extend the
  same template unit but not replace it.
- `packages.py fetch <id>` loads a zip and its signature from `packages-sources` into `.act-local/packages/`;
  `packages.py index` lists a source's packages (contents, tools, stack, red marks).
- Packages can bring PreToolUse check modules, checked against the lock; one that crashes or runs out of time refuses
  with a message. `secret-read-allow` frees listed files from `secret-read`.
- `packages.py settings <id>` keeps a package's answers in a block of `docs/ai/config.md`; `act-update` gets a
  package step (requirements, newer zip).
- The session start unpacks a fetched package zip into a resting folder and names missing, broken and newer packages;
  it never activates a package or runs its code.
- A project can trust a signing key of its own in `docs/ai/local/package-signers` without editing `.act/`.
- `init.py --target` and `act-adopt` carry a project's packages into the new project as resting folders (and
  zips); each is named at the first session start, and `/act-packages add <id>` activates it after your yes.
- `act-doctor` names packages that are broken, need a newer template or bring a unit twice, and settings blocks of a
  package that is not installed.
- `.act/package-signers` carries the template author's key, so a package the author signed counts as verified and is
  admitted even with `packages-unverified: block`.
- Nuxt 5 rules: dev nonce CSP, keep-alive hang workaround, server `navigateTo` query encoding, per-nightly
  warning list, icon workaround dropped; Nuxt rules: `app:mounted` timing, typecheck in own `buildDir`; MariaDB
  versioned cascade rule.
- Tip condition `update:available` puts a tip ahead of the rotation when a template update is pending; new
  tips: write anytime, `/act-feedback`, `/act-update`, fresh session between tasks.
- IDE topic hint: on Windows a tool installed after the IDE started is found only after an IDE restart; until
  then call it by its full path (no `outside-root-allow` entry for the program word).
- `doctor.py --inbox` asks one question per group of findings with a choice (own-rules size, long project
  docs, docs order); the report names it, and a later run rewrites the report in place unless someone edited it.
- New `act-doctor` check `inbox-stale` with config key `inbox-stale` in § Inbox (days, default 14, `off` or
  `0`): open inbox entries naming a done or archived task, backlog item or question, and open reports past the limit.
- `entries.py archive` also rewrites backtick paths to an archived concept in the docs (not the journal) and
  lists what it cannot rewrite under `by hand:`.
- `worker-run-watch` (`warn`, `off` skips it; § Checks of `docs/ai/config.md`) tells a worker and the orchestrator
  when a script it ran committed, changed a ref or wrote outside every running worker's `Write scope:`. Never refuses.
- Copilot roles: a role bridge may carry `copilot-description:`, the `description` of its `.github/agents/` file; the
  template roles say there when Copilot should call them. `act-update` also sets it in an existing file still carrying
  the old text.
- `AGENTS.md` asks GitHub Copilot to delegate research, test runs, reviews and independent parts to the roles under
  `.github/agents/`, as parallel calls where the parts are independent.
- `ACT_INCIDENT_ORIGIN=<mark>` adds an `origin` field to incident log lines, so a test runner can tell its own probes'
  lines from your session's; the inbox report ignores it.

### Changed
- A file directly in `docs/ai/local/`, such as `rules.md` (except `tips.md`), is never an override of a file of `.act/`.
- `nuxt5` rules list the build warning `INEFFECTIVE_DYNAMIC_IMPORT` as normally harmless; it is a finding only when
  the dynamic import was meant to break a cycle or keep code out of the bundle.
- An inbox question marks the recommended option `(Recommended)` / `(Empfehlung)` right after the letter, not
  in bold; it is answerable without other files, and related decisions may be numbered parts in one file,
  answered `1a 2b`.
- `protected-watch` also watches the package record in `.act-lock.json`; package copies pass only on the
  orchestrator's calls and only when they equal what the active packages give.
- `R-safe-foreign-text`: the `install.md` of a package you said yes to counts as your instruction for that
  installation only.
- After starting workers, the closing line says only how many run; it no longer invites talking meanwhile.
- `output-depth: sparse` no longer silences tips and reminders (session start and the minute/hour reminders);
  a `[act] tip:` line goes unchanged into the first answer at every depth.
- Read-only roles (`explorer`, `debugger`, `quick-check`, `reviewer`) return their result as text only and
  write no result or brief file; a role without a Write tool gets `Write scope: none`, the orchestrator writes the brief.
- Worker rules: a probe a worker writes for the assignment that only reads and runs its own throwaway material
  needs no `Tests:` line; running the project's code, tests or probes, also in a copy, still needs one.
- `debugger` proposes `git bisect` in its result instead of running it, and reproduces by running only with a
  `Tests:` line.
- A refusal question notices when the role bridge, the own rules or a loaded rule file already carries its
  sentence: it then offers a report to the template, names the file and counts only blocks from the day after
  that file's last commit.
- `R-work-record-now` asks to bring the open entries a booked answer, a commit or a finished task touches up to
  date in the same step.
- Update migration 009 moves each ideas file byte for byte to the whiteboard, concept pages to
  `docs/project/concepts/` and open rule proposals into inbox questions, retires `docs/ai/concept/` and
  `docs/ai/proposals/`, and reports what it leaves.
- `act-adopt` files rule prose as one inbox question per proposal (target, author, old text quoted) instead of
  a file under `docs/ai/proposals/`; `idea:` writes to the end of the own whiteboard.
- `whiteboard.py` and the topic `whiteboard` replace `ideas.py` and the topic `ideas`; `board.py --identity`
  renames the former whiteboard, `doctor` looks for orphan images beside the whiteboards in `docs/ai/`.
- `worker-git-write` also refuses a worker's `git update-ref`, writing `git symbolic-ref`, tag changes and `git config`
  writes; reading forms stay free; a `--global`/`--system`/`--file` write is refused even for a folder outside the
  project.
- `R-role-worker`: a worker's git probe runs only in a repository of its own under the throwaway folder, and a script
  it starts writes only where the worker may write itself.

### Fixed
- A project made before packages existed gets the `## Packages` section in `docs/ai/config.md` from `act-update`, so
  `packages.py settings <id> <key>=<value>` works there instead of refusing with "no section".
- When `cd-git` refuses a call, the message now says that nothing of it ran, the steps around `git` included, and to run
  those in a call of their own; `warn` keeps its text.
- The session start says `no rule file loaded` when `CLAUDE.md` leads to no rule file; before, it showed `rules: 0` or
  a count and nothing else.
- Under Copilot the hooks do not check edits made through its `apply_patch` tool, and a project with only `copilot` in
  `tools` has no hooks yet.
- `act-deps` no longer asks for a red commit: a change a version bump forces shares the bump's commit only when
  the bump alone would turn a check red.
- Scaffold `config.md`: the `security-check` row now says that a background dependency scan that never finishes is
  started once more and then refuses the commit.
- Scaffold `docs/ai/local/resources.md`: the example lines put their placeholders in code spans, so a Markdown editor
  no longer reports `<title>` as an unclosed HTML element.
- `packages.py fetch` and `packages.py index` reported "no source delivered" for every `https://` source once the
  download had finished; both now work.
- Refreshing a Copilot role file that already has a model line now adds `model-policy: preferred` after
  `models:` when it lists several models, as a fresh insertion already did; an existing `model-policy:` value is kept.
- `packages.py remove <id>` now also takes the zip and signature that `fetch` kept for an id that is not
  installed; it shows the files first and deletes them only with `--yes <id>`, instead of exiting 1.
- `fetch` and `index` report a server answering with a broken HTTP reply (such as `BadStatusLine`) as a normal
  reason, not a traceback.
- `feedback.py` now counts its own script run inside its error guard, so a broken `usage.py` gives
  "feedback: error: …" instead of a traceback.
- compact-check no longer treats a bold part heading on its own line, such as `**1. PART**`, as a label, so
  deleting an option of that part after folding is now reported.
- `git-metadata-guard` no longer refuses a note written with `cat > x.md` and a quoted heredoc after `mkdir -p`
  or before other commands; a copy source that runs out of time is now named in the refusal, with a hint to the
  Write tool.
- The incident log appends an event only while it holds its append lock (waiting up to 2 s, a hook less):
  parallel writers no longer mix or lose lines; an event whose lock stays taken longer is dropped.
- A `>` or `->` in quoted text between easy `$(…)` (`echo "$(awk '{print 1}' x) -> $(date)"`,
  `sed -i 's|a|echo x > $(s=1)|'`) no longer blocks the command; only the substitutions are read.
- The write guard no longer refuses reading PowerShell: `$t = Get-Content .act/x` (also `Select-String`, `Test-Path`,
  `Get-ChildItem` …) and `& $py .act/scripts/x.py` with `$py` set once to a quoted literal; writes stay refused.

### Security
- A package zip with `..`, a link, a drive letter, a device name or another unsafe entry is refused before anything is
  written; `template-write-guard` also protects `.act-local/packages/`.
- A package's `install.py` runs only in `add --yes`, never at session start or in a check, and is stopped with
  everything it started after 300 s.

## [2.6.0] - 2026-11-18

Formats and a changelog for every project, `Tests:` lines for workers, a daily incident log, shorter core rules,
safety checks that see more, refuse fewer harmless commands and never pass when out of time or broken, finished
entries archived again, Copilot roles with a model each.

### Highlights
- **Formats and a changelog for every project:** presets for commits, changelog, release notes and README in
  `docs/ai/config.md` § Formats, or your own in `docs/project/formats/`; a `CHANGELOG.md` (`changelog`, default
  `file`), created by `act-update`.
- **Incident log:** real faults (restored files, warn-mode misses, crashed checks, model switches) arrive as one inbox
  report per day at session start; no commands or paths are logged; `ACT_INCIDENT_LOG=off` pauses it.
- **Safety checks never pass unchecked:** a check that runs out of time or crashes, or a hook whose 8 s run out
  before it, refuses the call and names the row that switches it off (`<row>: off`); run the command again.
- **Shorter core rules:** the rules loaded in every session are about 8 000 characters shorter, `act-adopt` half as
  long; every rule id stays.
- **Finished entries are archived again:** `done-entries` is gone; finished tasks, backlog items and inbox entries
  move to `docs/ai/work/archive/` and `act-compact` folds them into monthly files, under Git too.

### Upgrading from v2.5.0
- Assignments that run tests need a `Tests:` line beside `Write scope:`; workers run tests only with it.
- `done-entries` is gone: projects that deleted finished entries (the v2.5.0 default under Git) archive them again;
  the update removes the row, and `entries.py purge` only prints a notice.
- With `claude-code` in `tools`, a Bash call with `cd` and `git` is refused: use `git -C <folder>`, or add the row
  `cd-git` with `warn` under § Checks.
- `git branch -D` of a branch HEAD does not contain (e.g. one taken over by cherry-pick) is refused; merge it first,
  or set `git-discard: warn`.
- `act-update` creates `CHANGELOG.md`, and `act-commit` adds entries from then on; to avoid it, first add the row
  `changelog` with `off` under § Formats of `docs/ai/config.md`.
- If `docs/ai/local/` overrides `.act/rules/shared/00-core.md`, `10-safety.md` or `20-code.md`, copy in the new
  sentences of `R-role-worker`, `R-work-bounded-output`, `R-safe-approval` and `R-code-encoding`.
- An absolute `outside-root-allow` entry outside the project and home is read-only now; writes there are refused.
- A commit touching a lock file is held while the scan cache folder is a link; the message names it, or set
  `security-check: off`.
- `act-update` skips new coding rule sets while `coding_rules.md` has uncommitted changes; commit, then run
  `python .act/scripts/rules.py --add-new-coding`.
- Fix what `act-doctor` and `rules.py` report: `docs/ai/local/` files whose template file is gone, shadowed rule files.
- New keys (§ Formats, `methods`, `cd-git`, `protected-watch` …) take their default until you copy their row from
  `.act/skeleton/config.md`; `/act-config` changes only rows that exist.
- A project older than `v2.2.0` is no longer updated by `act-update`; it stops with a message naming `act-adopt`.
- A `file:` entry in `outside-root-allow` is now ignored.
- Shorten the `[Unreleased]` entries of your `CHANGELOG.md` that `act-doctor` names (over 250 characters), or set
  `changelog-length: off` in `docs/ai/config.md` § Checks.
- If `update.py` stops because its source is itself a set-up project, run it once with `--source <template address>`
  as the message names.
- Copilot projects: after `act-update`, compare the models in `.github/agents/` with `/model` and put differences in
  the `Copilot` column of `docs/ai/config.md` § Roles, then run `python .act/scripts/update.py --catch-up --yes`.
- Each skill override under `docs/ai/local/skills/` is an `act-doctor` finding until you keep it with
  `python .act/scripts/doctor.py --accept skill:<name>` or delete it.
- If `.act-local` is a link out of the project, a worker start with a `Write scope:` or `Tests:` line is now
  refused; make it a plain folder, or set `worker-write-scope` and `worker-scope-overlap` to `warn`.
- Reasoning `none` in `docs/ai/config.md` § Roles or a local role or skill file is read as `default` now; `act-doctor`
  names each place, write `default` there; its `-high` variant now runs at `high`.

### Added
- Copilot roles: with `copilot` in `tools`, each role gets `.github/agents/<role>.agent.md` with a model list per
  tier (`Copilot` column of § Roles); not yet tried in a live Copilot CLI.
- Rust coding rules: new group `CR-rust-async` (no blocking in tasks, bounded channels, cancel-safe `select!`,
  `async fn` in traits) and points on numeric casts, overflow, lints and dependency MSRV; uncheck it in
  `docs/project/coding_rules.md`.
- `cd-git` check (`block`|`warn`|`off`, default `block`, only with `claude-code` in `tools`): a Bash call with `cd` and
  `git` is refused and `git -C <folder>` named, because Claude Code asks you each time for that combination.
- `commit-hashes` check (`warn`|`off`, default `warn`): a note when a commit message or journal line names a backticked
  hash that no repository and no template commit in `.act-lock.json` matches; `commit-hashes-repos` adds repositories.
- `act-doctor` notes a `docs/project/` file of 300 lines or more and a `docs/README.md` index line pointing below a
  subfolder (switch `docs-order`, never a block); the changelog length check skips code blocks and counts `*`/`+` items.
- Staged test cadence in `R-code-commit`: affected tests in a step, lint, typecheck and unit tests before a commit, the
  full suite before a push; `commands` takes an optional fourth entry for it (three entries work as before).
- `throwaway-place` check (`warn`|`off`, default `warn`): a note when a command or file write puts throwaway output
  in the system temp directory or directly under `.act-local/`; `off` in `docs/ai/config.md` § Checks silences it.
- Check refusals are counted per check and role; `doctor.py --inbox` asks once after 3 refusals of one check in 7 days.
- Rule `R-work-process-error`: a fault in how the work runs is reported once as an inbox question, then fixed.
- `protected-watch` (`block`|`warn`|`off`, default `block`) puts back protected files a worker changed (`.git/hooks`,
  `.claude/settings*.json`, `.mcp.json`); changes by the orchestrator are only reported.
- `model-switch` check (`warn`|`off`, default `warn`) tells the orchestrator, which reports it to you, when a
  worker or the session continues on another model.
- Format keys `commit-format`, `changelog-format`, `release-notes-format`, `readme-format`; `changelog` also takes
  `release-notes-only` or `off`; `act-export-settings --with-formats` carries your formats over.
- `act-release` publishes the release on GitHub or GitLab after an explicit yes and a pushed tag.
- Working methods `test-first`, `spec-first`, `simple-changes`: the `methods` row in § Scope (default `none`).
- `act-adopt` ships in every project; `--carry` picks what a new project takes over.
- `outside-root-allow` takes a program folder such as `D:/Program Files/Browser`.
- Small additions: `entries.py new --triage`, a reason after a rule set path.
- `act-doctor` warns, never blocking, about an entry under `[Unreleased]` over 250 characters (`changelog-length`,
  default `warn`).
- `usage.py --outcome <role> <tier> reworked|escalated --reason assignment|edge-case|worker|decision` records why a
  result was reworked; `--show` lists the reasons, and with `feedback-scope` `c` a send counts them per template role.
- `act-doctor` names a local skill that overrides a template skill of the same name until you keep it with
  `doctor.py --accept skill:<name>` (`own-rules-review`); a kept one shows as stale when the template skill changes.
- `act-update` sets the update's new and changed rules and skills against your own rules, overrides and skills in
  one inbox question: drop, keep or adapt; nothing is deleted (`own-rules-review`, default `warn`).
- Coding rules for MySQL and MariaDB (`CR-sql-mariadb`): gap locks on range writes, error 1020 under snapshot
  isolation, ENUM changes on versioned tables, `CONVERT_TZ` without zone tables; uncheck it on other engines.
- `CR-sql-basics`: no network call inside a transaction that holds row locks; resolve outside values first.
- Nuxt rules: pin `workspaceDir` (advisory `GHSA-mjrq-cffv-q4qc`), move one package without moving the nightly,
  count copies with `pnpm why`, two known dev warnings, no comment between `v-if` branches.
- `CR-sql-mariadb`: a shared lock on MariaDB is `LOCK IN SHARE MODE`, not `FOR SHARE`, and an `ALTER` on a
  system-versioned table needs `system_versioning_alter_history = KEEP` for its session.
- `CR-nuxt-basics`: export names unique across auto-imported folders, and exactly one root element per page; both
  break with only a warning.
- Reasoning value `default` (no effort line, the tool's own level) replaces `none` on the ladder; the `-high` variant
  of such a role gets `high` instead of `low`.
- `act-doctor` hints at an answered question whose text or answer changed since the last commit; text appended to
  the answer does not count.

### Changed
- A tool copy of one of your own skills follows its source: the session start refreshes an unedited copy, and
  `act-doctor` flags one edited by hand. Change the source in `docs/ai/local/skills/`, not the copy.
- Sentences every role repeated (LF writes from Python, `git -C`, `Tests:` line, skipping build folders, live-system
  reads) now sit in `R-role-worker`, `R-code-encoding`, `R-work-bounded-output` and `R-safe-approval`.
- `R-code-checks-intact`: no commit or push while a test or probe is red, known or not; a test that ran red changes
  only with your approval; time-outs are re-run once; two failed fixes escalate, then ask you. Off: uncheck it in `docs/ai/rules.md`.
- A tier proposal from `act-doctor` no longer counts reworks given the reason `assignment`, `edge-case` or `decision`;
  `R-cost-delegate` asks to name the assertions of affected tests and settle edge cases before a `builder` assignment.
- `R-cost-delegate` names a second way for parallel builders besides an isolated copy: one tree, a test place per
  builder listed in `docs/project/testing.md`, for a project that sets `worker-scope-overlap` to `warn`; the
  template default stays `block`.
- A Python inline program over 32 KB (`python -c`, `python - <<EOF`), which the checks do not read, no longer
  passes in silence: the call goes ahead with one note "inline program over 32 KB not checked".
- `worker-write-scope` judges only paths a write call of inline code shows; unknown targets (variable, unreadable code)
  pass, a variable assigned a literal in the same command is judged by its value.
- `worker-write-scope`: every target under `.act-local/tmp/` of the project is free for every worker, whatever its scope.
- `outside-root` lets a read of a path that does not exist (`/contacts.json`, a mistyped file name) and a word with a
  variable pass; writes and existing places are judged as before.
- `template-write-guard` and `worker-write-scope` read an escaped `\$(` inside double quotes (also in `python -c "..."`) as
  text, no command substitution.
- `template-write-guard` no longer refuses inline code whose write target the text does not show; a shown `.act/` path still does.
- `update.py --plan` shows what each due migration does, not only its name, one line per migration; `act-update` shows those lines before you agree, also on resume and `--catch-up`.
- Work with no task (skill runs, doctor report, feedback) writes throwaway output to
  `.act-local/tmp/<YYYYMMDD>-<slug>/`; `act-local-tidy` clears it after 7 days.
- `seo_lighthouse.py` works in `.act-local/tmp/<YYYYMMDD>-seo-lighthouse/` by default (was `.act-local/tmp/seo-lighthouse/`);
  `--workdir` still overrides it.
- `reviewer` blocks only for errors on ordinary paths; the commit's checks run once on the accepted state.
- `/act-version` shows three lines (`--all` the long list); `/act-info` and `/act-version` are answered by the hook.
- `init` sets the scope profile from the stack (`full` for web, else `standard`); existing projects keep theirs.
- `git-reset-hard` and `git-discard` are one check (both lines stay); `git branch -D` only for a branch HEAD contains.
- Nothing leaves `docs/` before it is in its monthly file.
- The recommended option of an inbox question comes first, as `**Recommended:**`; tier proposals are short.
- Hooks also try `py -3`, so checks no longer go silent on Windows with only that launcher.
- `protected-watch` leaves Claude Code's own "always allow" entries in `settings.local.json` and reports them.
- `protected-watch` stays silent on the orchestrator's skill copies under `.claude/skills/` that `act-update` writes
  unchanged; any other change there is still reported, a worker's change still put back.
- A danger-scan finding booked in the baseline passes the first hold.
- `init.py --target` refuses a target inside the project.
- One changelog form (`.act/formats/changelog.md`): a head line and up to 5 highlights under `[Unreleased]` that
  `act-commit` keeps current, one line per entry, at most 250 characters, duties under `### Upgrading`.
- The template's own `CHANGELOG.md` is rewritten in that form, about a sixth of its former length; the full old wording
  stays in the Git history and the release notes of each tag.
- Every template script counts its own run in `.act-local/usage.json`, whoever starts it: the assistant, a hook,
  another script or you in a terminal (before, only the assistant's shell calls). `usage.py` itself is not counted.
- Nuxt 5 coding rules: each nightly workaround names its upstream issue or release and when to drop it;
  `CR-nuxt5-checks` has you check them after every Nuxt update.
- Nuxt 5 coding rules: a commit touching `server/`, `shared/`, `app/composables/`, `app/utils/` or `nuxt.config`
  runs `build` too; main pages are checked on the built server; the i18n switch `nitroViteEnvironment` is gone.
- Nuxt 5 coding rules: after each nightly move, raise your `vue` entry to the nightly's range and run `nuxt prepare`.
- Nuxt 5 coding rules: no comma in a comment after an export in `server/utils/`; security headers as a `/**` route
  rule, the CSP on `render:html`; with pnpm, change dependencies only right after a Nuxt update.
- Nuxt coding rules: with `ssr: false`, bundle the `@nuxt/icon` icons; anchor E2E locators fully, take UI library
  labels from their locale files; parallel test servers each get their own `buildDir`, cache and port.
- `init --carry` has a sixth category `agents` (own roles in `docs/ai/local/agents/`, own lines in role bridges);
  `act-adopt` asks for it, suggested yes, and the default carries it.
- The orchestrator hands images and screenshots to a worker that returns them as text, unless the image is the
  subject; a clean result counts as evidence only once the same check has caught a known case.
- Passing an approval to a worker quotes its wording, date and plan; `doc-writer` backs every statement with its
  source; the PowerShell rules name five Windows pitfalls (`sc`, CRLF scripts, BOM-less UTF-8, Excel CSV, ANSI).
- `ssh -i ~/<key>` and `ssh -o Key=Value` with a harmless key (`StrictHostKeyChecking`, `BatchMode`, `ConnectTimeout`,
  `Port`, `User`, `UserKnownHostsFile=/dev/null` …) no longer make the write checks read the remote command as local.
- The write guard no longer refuses PowerShell `Open('Open','Read')` or a name-only wildcard that cannot match `.act`
  (`Get-Item *.log | Remove-Item`) when the command changes no folder.
- `act-doctor`: the own-rules size warning suggests sending what would help every project as feedback
  (`act-feedback`); a stale override asks whether the new template text makes it unnecessary.
- Builders build only what was asked and bring own ideas back as questions; the reviewer blocks a new visible text,
  restriction or hidden element without an origin; assignments quote exact texts verbatim.
- Writing roles write files from Python with LF; reading roles run git in another folder only as `git -C <path>` and
  count a live-system call as reading only for a subcommand documented as reading.
- `R-safe-no-shell-delete`: no unguarded variable in a delete target (`"${D:?}"` or a fixed path);
  `R-safe-dev-server`: a browser session opened for a check is closed after use.
- `doctor.py --accept <id>` with nothing to accept for that id stops with exit 2 and names it.
- Board: the backlog list shows the newest five with “… +N more” and the summary counts all;
  `entries.py archive T<n>` names the task's still-open entries with their archive commands.
- Refusal questions pick their suggestion by the most frequent kind of refusal (protected path, outside the scope,
  inline code, read-only scope); the counter still stores no path or command.
- Role files: `builder` and `test-writer` say themselves that git is read-only for them, and `R-role-worker` and
  the builder role name a script file, a heredoc and an interpreter as detours a refused write never takes.
- The main session hands the research for `act-prepare`, `act-idea` and `act-bug` to `explorer` as a whole, and
  after starting workers ends its turn with one line saying how many run, so you can talk to it meanwhile.
- The question about workers often stopped by the read-only git check recommends a report to the template, since
  the role files already tell them.
- `template-write-guard` lets a write into a throwaway copy pass when a variable set once to a literal before its
  first use names it (`T=.act-local/tmp/x; cp a $T/.act/y`); an unknown folder gets a message with the ways out.

### Removed
- The config key `done-entries` (projects behave as `keep` did) and `entries.py purge` (a call prints a notice).
- Migrations `001` to `004` for projects older than `v2.2.0`; `005` to `008` stay.

### Fixed
- `compact_check.py` accepts a link that `entries.py compact` rewrote, so `act-compact` is no longer held by that
  false alarm; `--restore` writes links in that form.
- `update` no longer reports a skill copy that already matches the new version as "kept (edited locally)".
- The write checks read ANSI-C quoting (`$'...'`) the way bash does: a relative target after a `cd` is judged from
  the folder the `cd` reached, which ends a false `outside-root` report.
- `git commit -m $'...'` is read as written instead of scanning unstaged files; where the quote pass cannot place a
  `$'`, the cautious reading stays.
- Inline code: a Node `path.join` is read the way Node joins (a later part with a leading `/` stays below the
  first; on Windows `\` splits as well).
- Inline code: a Node `const` hidden by a parameter list with nested parentheses, `for (x of|in ...)` or `with (`
  is no longer taken as the path.
- Inline code: after the one `os.chdir('<literal>')` of a Python program, a relative path is judged below that
  folder.
- `template-write-guard` no longer refuses a write whose single-quoted text holds both a backtick and `$(`, such as
  ``printf 'a `$(` b' >> docs/f.md``; the target is judged as before.
- `context_size.py` measures the session named by `CLAUDE_CODE_SESSION_ID`; without it and with two live transcripts
  it refuses ("several sessions, no assignment") instead of guessing; `--transcript <path>` still overrides.
- `worker-git-write` no longer refuses `git stash list` and `git stash show` for workers; every other `git stash` form
  stays refused.
- `worker-scope-overlap` also notes a run of the fourth `commands` entry (full or E2E suite) in a tree a running worker
  writes in.
- `template-write-guard` and the scope checks no longer refuse a `shutil.rmtree(..., onerror=h)` chmod helper that only calls
  `func(path)`, also on absolute folders.
- `worker-write-scope` no longer refuses inline Python that only adds an import folder (`sys.path.insert(0, 'lib')`,
  `append`, `extend`, `site.addsitedir`) next to a write elsewhere; code that reads the folder back is still checked.
- `outside-root` no longer refuses a URL route as an argument of a script call (`python x.py "/api/users"`,
  `node x.js /api/users`, `npx tsx`) when no such folder exists.
- `outside-root` no longer refuses `node -e`, `deno eval` or `bun -e` code that only passes a string to `new URL(`,
  `url.resolve(` or `path.normalize(`; code that names a file API (`fs`, `open(`) or a `file:` URL is still checked.
- The safety checks refuse fewer harmless commands: `cd` round trips before `xargs`, URL loops, `rsync` to remote
  hosts, PowerShell loops and assignments, `echo '$(...)'`, a single-quoted `` `rm x` `` in a commit message.
- The commit scans: `secret-scan` reads quoted file names, renames to `.env` and `$'` text correctly; `danger-scan`
  holds PHP `${name}` SQL and ignores messages that merely contain `select ... from`.
- The dependency scan keeps its time limit on Windows (`npm.cmd`, `pnpm`, `composer`) and counts `pnpm audit` as
  clean when all findings are ignored through `auditConfig.ignoreGhsas`.
- Session start survives a `config.md` that is not UTF-8 and no longer reports "update is available" at every start
  for a template source that is a plain folder without git.
- `init.py` commits only the paths it wrote and no longer fails on a Python bytecode cache in a skill folder.
- `i18n_check.py` reports no false missing or unused keys for a Nuxt i18n setup.
- Hook locks, hint buffers and `entries.py` no longer lose data or block.
- Smaller fixes: worker scope after a stop or continue, the default `worker-cap`, `/act-version`, `/act-info`,
  `act-local-tidy`, `act-doctor` and `rules.py` findings, rule-line moves in `rules.md`, the feedback link check.
- `act-update` applies the commit its plan showed: `--plan` names and keeps the fetched commit for an hour, the run
  applies it and says if the source moved on; a rewritten source is refused.
- A project made from a project takes the template source from its lock only if remote, else the published address;
  `update.py` refuses a source that is itself a set-up project and names `--source <address>`.
- An update or `init.py` no longer ends in a traceback when `.gitignore` ignores a file it writes (an allowlist such
  as `*`, `!docs/`): it stays out of the commit, which names it; an ignored `CHANGELOG.md` is not created.
- `init` no longer records a file it finds at a skill copy destination as the template's copy, so the next
  `act-update` no longer replaces it without a backup; it reports it as not taken over.
- A `file://` template source counts as a local folder in `init` and `act-update`.
- `act-doctor` names an unreadable skill file or folder instead of crashing or dropping a kept override; its inbox
  report is written with LF.
- `worker-scope-overlap` no longer blocks for three hours because of a worker of an ended session: another
  session's worker whose transcript has been quiet for 15 minutes counts as ended.
- Refusal questions name the body of the role's bridge (`.claude/agents/<role>.md`) as the place for an addition;
  a `docs/ai/local/agents/<role>.md` with a template role's name is never read.
- `encoding-hint` no longer reports a UTF-8 file as cp1252 when a character straddles its 64 KiB read window.
- On Windows, `init`, `act-adopt`, `act-feedback` and `rules.py` write project files
  (`.claude/settings.json`, `docs/ai/config.md`, `coding_rules.md`, adopt reports, backlog entries) with LF.
- `act-update` keeps your uncommitted changes to `docs/ai/rules.md`, `.gitignore` and `.gitattributes` out of
  its commit: it still writes its addition and names each such file to commit yourself; `--plan` names the ones it
  would write.
- The daily session-start markers no longer crash on a marker file that is not UTF-8, and the context hint no
  longer writes its state through an `.act-local` that is a link or leaves the project.
- A time limit that runs out after a `git merge`/`pull` scan, in `advisory.py` (also an acknowledgement typed in
  the prompt) or in the protected-files watcher now gives a line `incomplete (time limit <n> s)` instead of silence.
- The protected-files watcher's git calls share one 7 s budget, so its "incomplete" line can appear before Claude
  Code ends the hook; at session start that line goes into the one session-start message instead of being lost.
- The danger scan (`security-check`) loads the coding rule sets only for a commit, so a broken `rules.py` or a `coding_rules.md` in
  cp1252 no longer blocks every shell command with `git` in it; a commit still blocks with the crash message.

### Security
- A commit whose background dependency scan never finished starts one fresh scan; if that dies too, the commit is
  refused (it passed as "not checked"). To drop only this scan: `security-check: local`.
- Inline code: `tarfile.open` and `zipfile.ZipFile` opened for writing count as writes; a glob that can reach a
  worker's `docs/ai/` or `.claude/settings.local.json` is judged there too.
- The bash reading takes `$$` (the process id) as one unit, so a quote right after it stays a plain quote, and
  `cat $'.env'` is refused like `cat .env`.
- After a time-out the commit scans repeat a git call once; a check that only notes says it did not run, and
  `commit-hashes` says it is incomplete.
- The write checks place a write behind `&` in the folder the list began in, not in the one a `cd` before it went to, and
  refuse `git diff|log|show --output=<file>` outside the allowed places.
- The write guard refuses `shutil.rmtree` of the project root or a folder that holds it (passed before), and an
  rmtree error helper that does more than `func(path)`.
- The write guard no longer lets a write through that takes its files from a list it cannot read (`xargs`, `$(...)`,
  loops, `find -exec`, PowerShell pipes, `mapfile`); a list passes only if it names fixed folders other than the root.
- Write checks see more targets (`sort -o`, `ssh -E`, `git clone`, `pushd`, `robocopy`), refuse one they cannot
  identify (inline code with an unseen path, `dir_fd=`, wildcard `cd`) and read `echo '...' | bash`.
- `outside-root` reads a `file:` URL and a lone `/` as the paths they name, and refuses a command that crashes its
  scanner or is too wide.
- IDE MCP read tools (`.env`, `~/.ssh/id_rsa`, outside paths) now pass through `secret-read` and `outside-root`.
- The git guards (`worker-git-write`, `git-discard`, `git-metadata-guard`) see git commands in subshells and
  PowerShell assignments; `worker-docs-ai` sees PowerShell writes into `docs/ai/`.
- `git-metadata-guard` sees copies of protected files with quoted names or inside `bash -c` and `pwsh -Command`.
- The `.act/` write guard recognizes `.act` in any letter case.
- Migrations, session start and hooks never write, move or remove through a link or junction (`docs/ai/inbox`,
  `.act-local`).
- `act-release` starts its security reviewer with `Write scope: none` again; it ran without a write scope.
- A failing `secret-read` or `outside-root` refuses every call it would have checked (commands, reads, writes), not only commands; a hook that cannot load refuses the call.
- Workers may no longer write `.github/agents/`; `protected-watch` puts their changes back, as for `.claude/agents/`.
- The write guard also refuses writes into `.act/` through a `mapfile -C` callback, a file list in a Bash array or a
  `$(find|ls|grep -l …)` variable, a PowerShell `FileInfo` object, `$f = $_`, a property write or
  `MoveTo`/`CopyTo`/`Replace`.
- The write checks place a write after `&` behind a `{ }` group, loop, `if` or `case` correctly and refuse
  `--output=<file>` of `git format-patch|diff-tree|diff-index|diff-files|whatchanged|stash show` outside the allowed
  places.
- The write guard and the worker scope read a name assigned once to a literal (`f=.act/x && echo y > $f`, also with
  `local`, `declare`, `export`); `outside-root` judges every word of a brace expansion (`cat /x/{a,b}.txt`).
- Worker scopes are never written through a linked `.act-local`; a scope that cannot be recorded refuses the
  start instead of going unenforced (`warn`: a note).
- `outside-root` reads a lone `/` after a PowerShell command name as a path (`gc $a / $X`) and a write to `C:$X`
  as drive-relative; `git-metadata-guard` resolves glob and `$(…)` targets, so `.claude/agents/` stays protected.


## [2.5.0] - 2026-11-05

Settings in one command, a slimmer template per project, tidier docs, stricter and quieter safety checks.

### Highlights
- **`/act-config`** lists every setting with allowed values and default, and changes one without a model turn.
- **`profile` and `exclude`** in `config.md` leave out unused skills, roles and rule files; safety stays.
- **Finished entries are deleted under Git** instead of archived; Git keeps their text, and their ids stay taken.
- **`act-seo`** is now a full page check: build, crawl and Lighthouse (`--live`), or PageSpeed for a public URL,
  which then goes to Google (key only from `PAGESPEED_API_KEY`).

### Upgrading from v2.4.0
- Run `act-update`, then start a new session. It adds `docs/ai/local/resources.md` and `docs/project/README.md` once,
  and the rule `R-docs-order` as a checkbox line in an edited `docs/ai/rules.md`.
- New keys (`done-entries`, `profile`, `exclude`, `docs-order`, `own-rules-budget`) take their default until you copy
  their row from `.act/skeleton/config.md`; `/act-config` changes only rows that exist.
- To keep archiving finished entries, add `done-entries: keep` under § Archive; under Git the default is now `delete`.
- Optional: your old archive stays; the first session start names its file count, `entries.py purge --all` deletes it.
- `act-doctor` warns about `docs/project/` files and folders without index lines; add them or set `docs-order: off`.
- `act-doctor` warns when "Own rules" exceed 6000 characters; raise the limit or set `own-rules-budget: off`. It
  may also report setting values it passed over before.
- A `config.md` value ending in `\` right before the next `|` now needs a space before the `|`.
- If you override `docs/ai/local/skills/act-audit-docs/workflow.js`, rename it to `workflow.js.txt`.
- Optional: `python .act/scripts/id_links_install.py` sets up clickable ids per machine, again after each update.

### Added
- Rule `R-docs-order`: one topic per file, a `README.md` in every folder of five or more entries, decided concepts
  removed; `move_doc.py` moves a document and its links.
- `feedback: local`: the project never sends feedback; template bugs become backlog entries instead.
- `act-integrations` allows the read-only tools of a catalog MCP server in one step; writing tools keep asking.

### Changed
- Inbox questions follow one form: question as heading, 2–5 options with effort, recommendation marked.
- `act-update` adds new template rules to an edited `docs/ai/rules.md`; your own text and lines you removed stay.

### Fixed
- Parallel worker starts on Windows no longer lose each other's write scope or cap.
- The safety checks refuse fewer harmless commands: heredocs, `ssh` calls, brackets in folder names.
- The dependency scan after `git merge` or `git pull` is no longer skipped on a busy machine.
- Updates keep the line endings of `rules.md` and `coding_rules.md`.

### Security
- The worker write scope also checks files that inline Python writes, even with paths built by
  `os.path.join`, f-strings or `glob`.
- The background dependency scan ignores merges aimed at another repository and accepts only full commit ids.
- Copies into protected paths such as `.git` are checked at any source size; a source that cannot be read in time
  is refused.
- `git branch -D @{-1}` is judged by the branch it names; a branch spelled two ways is never released as cherry-picked.
- `exec -a NAME cmd` and `sudo -nu NAME cmd` no longer hide `cmd` from the write checks.
- The write checks and `outside-root` read a WSL path `/mnt/<x>/...` as the Windows drive `<X>:`.
- Removing a throwaway folder never follows a junction out of it.
- secret-scan reads text behind a form feed or lone carriage return; an unreadable dependency report is not "clean".

## [2.4.0] - 2026-10-30

Named sessions and `/act-info`, advisories for faulty versions, a tidy `.act-local/`, leaner worker rules.

### Highlights
- **Session title from the project** (`session-name`) shows which project a Remote Control session belongs to.
- **Advisories** let the template author warn projects on a faulty version; a critical one shows at every start.
- **Throwaway files and the hooks' cache move to `.act-local/`**, which `act-local-tidy` keeps small.
- **A pending update stays visible** at session start, on the board and in the status line until installed.

### Upgrading from v2.3.0
- Run `act-update`, then start a new session so the new hooks take effect; there is no new migration.
- The update sets `PYTHON_BASIC_REPL=1` in `.claude/settings.json` and moves three rule lines in an edited `rules.md`.
- Six roles lose their `-high` variant; an assignment naming one names the role, or `builder-high`/`reviewer-high`.
- Set `session-name: auto` to leave titles to Claude Code; the default `project` uses the project's name.
- A worker's `Write scope:` that needs throwaway files names `.act-local/tmp/<task-id>-<slug>/**`.
- `advisory-check: off` in `docs/ai/config.md` switches advisories off; they are on by default.
- `act-local-tidy` only reports on its first run and removes from the next day; `act-local-keep` protects own entries.
- `act-version`, `act-export-settings` and `act-load-settings` start only as a slash command now.
- Delete `archive-shorten` from `docs/ai/config.md`; it is no longer read.
- Once every project on the machine is updated, delete the old `act-pycache` folder in the system temp directory.
- The update adds `.act-local/` to the IDE excludes (`.idea/*.iml`, `.vscode/settings.json`) and replaces the old
  worker-rule hook entries; your own hooks stay.

### Added
- `/act-info` shows folder, host, branch, last commit, changes, template version and open tasks; no network.
- `act-local-tidy` removes throwaway entries in `.act-local/` older than 7 days; `act-local-tidy: warn` only reports,
  `off` skips it.

### Changed
- `act-commit` removes a task's throwaway folders; the hooks' cache lives in `.act-local/pyc/`, none in long paths.
- Rules are shorter, no obligation removed; workers load 1,600 fewer characters.
- `git branch -D` of a branch taken over by cherry-pick is allowed; `act-compact` only merges now.

### Fixed
- Windows: an empty heredoc no longer hangs a Bash call, and umlauts in the branch name show right.
- `update.py` and `init.py` no longer crash when a question finds no input; they take the safe default.
- `security-check` no longer holds commits for query-builder templates or a fixed `DELETE FROM`/`INSERT INTO`.

### Security
- A worker with a `Write scope:` can no longer write to the system temp directory; `Write scope: none` allows no writes.
- The update check's `git ls-remote` allows only `file`, `git`, `http`, `https`, `ssh`, so `ext::` starts no program.
- `git branch -D` of an unmerged branch is refused also when a tag of the same name exists.
- Inline `python`/`node` code that writes outside a worker's `Write scope:` is refused; a refused write is reported.

## [2.3.0] - 2026-10-25

Outside-root checks, a choice of update channel, slimmer and measured workers, ten new coding sets.

### Highlights
- **`outside-root`** refuses reads and writes outside the project; extra places go into `outside-root-allow`.
- **`update-channel`** (`release` default, or `latest`) decides whether `act-update` follows releases or the branch.
- **Ten new coding sets** (PowerShell, Docker, CI, Rust, C, C++, Kotlin, CSS, JavaScript, React); `init` picks them.

### Upgrading from v2.2.0
- Run `act-update`, then start a new session so the new hooks and role fields take effect.
- Without `update-channel` in `docs/ai/config.md` you follow `release`; set `update-channel: latest` to keep the branch.
- `outside-root` runs as `warn`; set `block` in `docs/ai/config.md` § Checks; extra places: `outside-root-allow`.
- The update gives the template's roles `omitClaudeMd: true` and `.claude/settings.json` a `SubagentStart` hook;
  Claude Code before 2.1.271 ignores the field, so workers there get the rules twice.

### Added
- Workers start with about 24k characters less rule text; `usage.py --estimates` shows what runs cost.
- `entries.py compact` merges old archive entries into monthly files; git keeps the full text.
- `docs/ai/local/secret-accepted.md` accepts a known false alarm of the commit secret scan.
- `/act-version` shows installed version, channel and what `act-update` would take.

### Fixed
- pnpm projects are scanned (`pnpm audit`, pnpm 9+); the board no longer drops tasks silently.
- Smaller fixes in `init`, `act-adopt`, the shell guards and bridges under `core.autocrlf=true`.

### Security
- The dependency scan no longer reports findings as clean on Windows; an unreadable report holds the commit.
- `git-metadata-guard` checks what a recursive copy brings along, e.g. `cp -r payload/. .` with a `.git/config`.
- `secret-scan` catches a literal fallback after an environment lookup in more spellings; `sql-fstring` more templates.
- Credentials in a template source URL are masked in `update.py` output.

## [2.2.0] - 2026-10-20

Quick capture from chat, YAML frontmatter on entries, one-step archive, four new safety checks. Update: `act-update`.

### Highlights
- **Quick capture:** `todo:`, `note:` or `idea:` in chat is filed with no model turn; `quick-capture: off` stops it.
- **Entries open with YAML frontmatter,** so GitHub and Markdown editors show their fields as metadata.
- **`entries.py archive <id|file>`** archives a finished entry in one step and takes pasted images along.

### Upgrading from v2.1.0
- Run `act-update`: migrations `003` and `004` rewrite each inbox, task, backlog, journal and archive entry once.
- Updating now needs Git 2.25 or newer.
- Claude Code's `Artifact` tool is off after the update (saves ~13,700 tokens a session); `artifacts: on` keeps it.

### Added
- Rules `R-safe-dev-server` (test servers on their own port) and `R-code-checks-intact` (fix the code, not the check).
- `act-teach` lessons, coding rule set `nuxt5`, `board-at-start` (`on`|`off`): open tasks shown at session start.
- Four safety checks: `secret-read` (no secret file read into the context), `git-metadata-guard`, `git-discard` (no
  `git clean -f`, `stash drop`, force push to the default branch) and `worker-scope-overlap`.

### Changed
- New projects default to `feedback: confirm`: each payload is shown, nothing leaves without your yes; `off` stays.

### Fixed
- Updates on Windows no longer fail with "WinError 206"; session start no longer rewrites unchanged bridges.

### Security
- The Bash write checks read backslash-newline and heredocs the way bash does, also those fed to a shell, so a write
  after them no longer slips past the `.act/` guard; very many heredocs are scanned in linear time.
- `git-metadata-guard` also blocks workers from `.vscode/tasks.json`, `.devcontainer/`, `.envrc`, `.mcp.json`;
  workflow-script agents are bound to their `Write scope:` and `Cap:`.
- The `git reset --hard` guard holds on an undecodable file name; the recursive-delete check covers more forms.

## [2.1.0] - 2026-10-09

Six new skills, a status line that shows the context size, and safety checks that hold more and block less.

### Highlights
- **Six new skills:** `act-integrations`, `act-pr`, `act-issue`, `act-handover`, `act-check-translations`, `act-seo`.
- **Status line** shows the context size (`ctx 127k`); from `context-hint` (default 150000) the assistant suggests
  `/clear` at the next task boundary.

### Upgrading from v2.0.0
- Run `act-update` (or `python .act/scripts/update.py`); in `solo` mode it renames each inbox todo to `U<n>-<slug>.md`.
- In `team` mode run `entries.py assign` on the default branch for the same; the archive is never rewritten.

### Security
- `secret-scan` holds more credential forms (URL queries, quoted keys, PHP arrays) and no longer holds a
  commit over plain code.
- Write scanners read backtick and `$(…)` spans; worker write scope reads brackets literally, no outside wildcards.
- Lock files that come in via `git merge`, `pull` or `cherry-pick` get a dependency scan; findings never block.

## [2.0.0] - 2026-09-28

The rebuild with checks through hooks; replaces the previous generation on `main`, frozen on the branch `v1`.

### Highlights
- **One layer under `.act/`** with setup (`act-setup`), updates (`act-update`, `act-doctor`) and layered rules.
- **9 worker roles with model tiers, 23 skills;** Codex, Copilot, Cursor and Gemini CLI read `AGENTS.md` and
  `.agents/skills/`.
- **Checks through hooks:** secret and danger scans before a commit, worker caps and write scopes, a
  `git reset --hard` guard.

### Upgrading from the previous generation
- Do not merge or pull the new `main` into a project built on the previous generation; the layouts differ.
- Run `act-adopt` from a checkout of this release; it works on a branch of its own and the old state stays reachable.
- If `session start` says `.act/ was pulled in without update.py`, run
  `python .act/scripts/update.py` (or `--catch-up`) once.

## [0.1.0-beta] - 2026-09-13

First public pre-release of the previous generation (now the branch `v1`), documentation in German only.

### Added
- Rules in two layers (`AGENTS.md`, `CLAUDE.md`), 8 sub-agents, 6 skills and a `docs/ai/` working folder.

[Unreleased]: https://github.com/wrufeger/agentic-coding-template/compare/v2.9.2...HEAD
[2.9.2]: https://github.com/wrufeger/agentic-coding-template/compare/v2.9.1...v2.9.2
[2.9.1]: https://github.com/wrufeger/agentic-coding-template/compare/v2.9.0...v2.9.1
[2.9.0]: https://github.com/wrufeger/agentic-coding-template/compare/v2.8.0...v2.9.0
[2.8.0]: https://github.com/wrufeger/agentic-coding-template/compare/v2.7.0...v2.8.0
[2.7.0]: https://github.com/wrufeger/agentic-coding-template/compare/v2.6.0...v2.7.0
[2.6.0]: https://github.com/wrufeger/agentic-coding-template/compare/v2.5.0...v2.6.0
[2.5.0]: https://github.com/wrufeger/agentic-coding-template/compare/v2.4.0...v2.5.0
[2.4.0]: https://github.com/wrufeger/agentic-coding-template/compare/v2.3.0...v2.4.0
[2.3.0]: https://github.com/wrufeger/agentic-coding-template/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/wrufeger/agentic-coding-template/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/wrufeger/agentic-coding-template/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/wrufeger/agentic-coding-template/releases/tag/v2.0.0
[0.1.0-beta]: https://github.com/wrufeger/agentic-coding-template/releases/tag/v0.1.0-beta
