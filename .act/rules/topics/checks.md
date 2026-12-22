# Mechanically checked rules — details

Detail page for the rules that name `topics/checks.md`. A rule in `.act/rules/` says what is forbidden or required;
this page adds, per check, what it blocks, how it is switched and the limits an owner must know. How a check reads
a command (parser allow-lists, time budgets, failure handling) is documented at its code in `.act/hooks/checks/`
(header comment of the module); the block messages name the syntax and point here. The checks are switched in
`docs/ai/config.md` § Checks (`block`, `warn` or `off`).

**Hook command.** Each hook entry in `.claude/settings.json` has a `command` in Bash form that starts
`.act/hooks/start.py`, which loads `dispatch.py` in the same process (under `/usr/bin/timeout` where it exists, see
`hook-timeout` in "Incident log"), and also a `powershell` form for GitHub Copilot on Windows (for `UserPromptSubmit` it
starts nothing). The Bash form is plain POSIX text and runs in any POSIX shell: Claude Code starts a hook command with
`sh -c` on Linux and macOS whatever the entry's `shell` field says, and `sh` is dash on Debian and Ubuntu. What only
bash can read (the clock from `EPOCHREALTIME`, the date of a record from `printf`, the path of a candidate from
`BASH_CMDS`) stands inside one `eval '...'`. The command decides once, at its start, whether its shell is bash
(`$BASH_VERSION` is set and `$-` holds `B`, the option bash sets itself: a bash version in the environment of a dash
does not count) and runs that text only then. An error that happens while the command runs never blocks: the body is a
function, which bash calls directly and any other shell runs in a subshell; there a refused call ends with 42, which
the command turns back into exit 2 at `PreToolUse`; an exit 2 that the shell ended with on its own (an expansion it
cannot read) ends with exit 1 and one line on stderr saying the checks did not run because the shell could not run the
hook command, and every other code of `PreToolUse` passes on; every other event ends with exit 0. A syntax error in
the text is another case: the shell finds it before anything runs and ends with exit 2 in every shell, so a probe of
the template reads every command with `dash -n`. The dispatcher always reads Copilot's keys (`path`, `file_text`,
`old_str`, `new_str`) where Claude Code's are
missing; the `powershell` form sets `ACT_HOOK_HOST=copilot`, and then Copilot's key wins over a
Claude Code key, its shell tool reported as `Bash` is judged as `PowerShell`, and a denial reason goes to standard
output as well. The `powershell` form starts the first interpreter it finds (`py -3`, `python3`, `python`, every hit of
each) with `start.py`, once, and goes on with the next candidate only when one did not start. That differs from the
Bash form in a few places: only a hit with a program extension (`.exe`, `.com`, `.cmd`, `.bat`) is tried, a file
without one is skipped unstarted; a command that cannot be started at all counts as not started, and so does a program
whose DLLs are missing or cannot be loaded (the Windows loader codes for a missing DLL, a missing entry point, a failed
DLL initialisation and the wrong bitness); every other crash code of Windows counts as started, and so does exit 3
(an aborted Python), which is passed on. The call is also shielded from a session profile that turns a failing native
command into an exception, so a refused call (exit 2) stays exit 2. A silent search probe comes first only for a hit
under `WindowsApps`. It has no time limit of its own, because Copilot lets a call through when its own limit runs out.

**Incident log.** Only real faults are noted in `.act-local/incidents.jsonl` (time, kind, source, role, a short message,
and an origin mark when `ACT_INCIDENT_ORIGIN` is set; never a command or a path):

- `restored` / `restore-failed`: `protected-watch` put a worker's change to a protected file back, or could not (tool,
  kinds of file such as `git-hook`, their number);
- `check-error` / `check-slow`: a check crashed (exception class only) or ran past 8 s of the hook's 10 s limit
  (past 8 s no further check starts, see "When a check itself fails" below);
- `warn`: a check in `warn` mode let a call through that wrote, deleted or read a secret file, with a reason class and a
  masked target class (`outside-write other/d3`, `secret-file project/d1`; never a name) and the tool and the first word
  of the command (a class such as `(assign)` or `(path)` when there is no plain word). A read outside the project
  (`outside-root`), a note of `ide-mcp` and a hint to the main session (`worker-scope-overlap`) are not logged. The
  environment overrides `ACT_OUTSIDE_ROOT` and `ACT_SECRET_READ` count like the config row; `encoding-hint: warn`
  counts although it prints nothing;
- `escalated` (`usage.py --outcome <role> <tier> escalated`) and `model-switch` (a refusal that made the session or a
  worker switch model);
- `hook-timeout`: a hook run that hit its time limit, source the hook event, message the stage and the interpreter
  (`stage dispatch candidate python3`). The Bash hook command starts the first interpreter the shell
  finds (Windows: `py -3`, `python3`, `python`; elsewhere `python3`, `python`, `py -3`) with `start.py`, once. Exit 0, 2,
  98, 120 and 128 or more mean it ran (98 is a crash of `dispatch.py`, at `PreToolUse` passed on as exit 1); any other code,
  such as 97 from a Python before 3.9, means it did not start, and the next candidate follows. A silent search probe (3 s)
  comes before the start only for a candidate under `WindowsApps` (the Store placeholder), in a bash before 4, and for ten
  minutes after a hang or after a start that ended with anything but 0, 2, 97, 98 or 120. All of it runs under
  `/usr/bin/timeout` (that path only; a `timeout` found through `PATH` is never used, and without it, or without a clock
  (a bash before 5 with no `EPOCHREALTIME`, a shell without `date`), the command has no limit; the start time is taken
  once at the start of the command, and every budget counts real milliseconds in bash 5, which reads the clock without
  starting a process; any other shell (dash) takes it from `date +%s`, whole seconds, so there the limit is one second
  shorter (8 s, 13 s at `SessionStart`), the time handed to `timeout` is a whole number of seconds with a grace period
  of 1 s, and a search in which every probe hangs may end one probe sooner). A marker time with a leading zero counts as
  no marker. When the start does not return within the
  time the hook has left (9 s, 14 s at `SessionStart`, less what the probes used), or no time is left after the search, the
  call goes through: exit 0 and one JSON line with a systemMessage in plain words (and an additionalContext on the events
  that take one; `Stop` and `SubagentStop` print nothing). The shell appends one line (time, event, stage `interpreter` or
  `dispatch`, interpreter; never a payload) to `.act-local/hook-timeouts.jsonl` and writes `.act-local/hook-python`: the
  time and `probe` after a hanging start, else the candidate that ran after another one had hung or failed; for ten minutes
  it switches the search probes on, with that candidate first. `dispatch.py` writes the stacks of all
  threads shortly before its time runs out to `.act-local/hook-stacks.log` (kept local, emptied over 512 KB, never part of a
  feedback). The next `SessionStart` or prompt takes the new lines into the log (the file `.act-local/hook-timeouts.offset`
  marks what was taken), before the delivery of the same start, and says so once: one `[act] hook-timeout:` line for the
  model (tell the human in plain words, then `act-bug`) and one line for the human. With `ACT_INCIDENT_LOG=off` nothing is
  recorded, the line still shows. The delivered entry names the event and the stage, never a path.

  One kind of call does not go through (Windows): one that names a path on another computer (`//host/share/…`,
  `\\host\share`, `\\?\UNC\host\share`, `file://host/share`, in any text value of the tool input; this computer's own names do
  not count), because a check that touches such a path waits about 21 s when the host does not answer. `dispatch.py` then
  runs a watchdog thread: if a check still runs when the hook's budget is used up (1 s before the shell's limit, else 8 s),
  it refuses the call with exit 2 and names the check and the path. A refusal whose observer hangs afterwards stays a
  refusal. Spellings put together at run time (a variable, quotes inside the path) are not seen. Nothing is logged.

A check's refusal is not logged: whoever made the call sees it at once; it is counted instead (below). The next session
start hands the new lines on as feedback, no inbox report: equal lines are one key with a count, and each key becomes one
feedback entry of kind `incident` in the outbox (`.act-local/feedback/entries/`), made from kind, source, role and the
message only when the privacy check lets them through (a key it refuses is not delivered and is counted in the start
line); a name a project chose itself (a package's check module, its own role or tier) is written as `other`, only what
the template knows is named; nothing is sent from the hook, the outbox goes out the usual way (`topics/feedback.md`). At most 10 entries per
delivery, the rest as one entry "N more". With `feedback: local` each key is a backlog entry instead (slug
`incident-<kind>-<source>`; an open one of the same slug gets a history line with the count); with `feedback: off`
(or no `feedback` row) nothing is delivered, the offset stays and the start says `N incident(s) kept in
.act-local/incidents.jsonl`. A `restore-failed` key is also a todo for the human, in every mode, once. The start says
what happened in one line and is silent when nothing is new. Keys `uncertain findings` are not delivered, they stay only
in the log. Delivered lines are kept 30 days. It is written by
`session-start-refresh: block`; with `warn` the start only says how many events wait. There is no config row of its own,
but `ACT_INCIDENT_LOG=off` in the environment writes, counts and delivers nothing for one run (a test suite that drives
the hooks).
`ACT_INCIDENT_ORIGIN=<mark>` adds the field `origin` to each line written in that run (a test runner marks its own
probes' lines with it; delivery ignores it). Limits: two appends at
the same instant are serialised by a short lock file (`.act-local/incidents.lock`), also held while a delivery cuts old
lines out; an event is appended only while the lock is held, waiting up to two seconds for it; when the lock cannot
be taken in that time the event is not written (never an unlocked append, which could mix two lines), and a stale lock is
broken. A hook passes a shorter wait, down to none, so that its own time limit holds; when the offset cannot be written
after a delivery, the same events come again.

**Refusals counted.** Every refusal of a check is counted silently in `.act-local/usage.json` (`checks.<check>.refusals`,
per day and role, `main` for the main session; the check's module name and the role name only, never a command or a
path; days older than 30 are dropped). Next to it a class per refusal is counted (`checks.<check>.classes`, per day): a
word of a fixed set the check names itself (`protected-path`, `outside-scope`, `inline-code`, `read-only-scope`,
`scope-unbound`, `system-temp`; a check that names none is counted without one), never text of the call. Counting never changes a check's verdict, also when it fails.
`doctor.py --inbox` files no question about a refusing check: a question of an earlier version about one (file name
`Q<n>-worker-refusals-<check>.md`) that is still open and has no text under its answer label gets a note that the
template no longer asks, is set to `status: done` and archived, in the docs language; one with an answer is left as it is.
Where the counts do not go out with the feedback (`feedback: off` or `local`, or a `feedback-scope` without `c`, the
scope that sends `usage`), the `doctor.py` report names them in one line, never as an inbox entry: `Check refusals (30
days): write_scope 4 (builder 3, main 1), cd_git 1 (explorer 1)`, every counted role including `main`, by count
descending, then name. With a setting that sends `usage`, the counts go out with the feedback and the line is absent.
What each sentence asks for now stands in the refusal message of its check and in `R-role-worker`; the list stays word for word as reference for the update's comparison, the sentences are these:

<!-- act:refusal-sentences-start -->
- `cd_git`: Git in another folder runs only as `git -C <folder written out> <command>`, alone in its call: no `cd` or `pushd` in the same call, not even for another command such as a test run, and never from a script or interpreter with `cwd=` set to that folder.
- `write_guard`: Never write under `.act/` of this project (the template's own files); a project-specific version goes into `docs/ai/local/<same path>`. In a throwaway copy under `.act-local/tmp/`, show the place in the command: the path written out, or a variable set once to a literal before its first use; `cd` only to a folder written out.
- `write_scope` (`inline-code`): Write a file with the Write or Edit tool inside your `Write scope:`, not through inline interpreter code; name any other file and the change it needs in your result.
- `write_scope` (`read-only-scope`): Your assignment is read-only (`Write scope: none`): write nothing outside `.act-local/tmp/`, also not through a redirect (`>`), `tee` or inline interpreter code; return the content or the change in your result.
- `write_scope` (`scope-unbound`): If a write is refused because no write scope is bound to you, do not retry another way; say so in your result and name the file and the change it needs.
- `write_scope` (`system-temp`): Throwaway output goes under `.act-local/tmp/<task>/`, written out; never `/tmp`, `$TEMP` or the system temp directory.
- `git_metadata_guard`: Never write `.git/hooks`, `.git/config` or a git config key that starts a program, nor Claude settings, agents, skills or commands, Copilot roles under `.github/agents/`, `.vscode/tasks.json`, `.devcontainer`, `.envrc` or `.mcp.json`; name the change you need in your result.
- `write_scope`: Write only inside the `Write scope:` of your assignment, also through a script, an interpreter or a redirect; name any other file and the change it needs in your result.
- `worker_docs_ai`: Never write under `docs/ai/`; the orchestrator records it, return your result instead.
- `worker_git_write`: Git is read-only for you (`status`, `diff`, `log`, `show`, `stash list`, `stash show`, `tag -l`, `config --get`, `notes list`, `remote -v`, `reflog`, `worktree list`, `apply --check` (also with `--index`, `--cached` or `--whitespace=nowarn`), `submodule status`, `lfs ls-files` with no option before the subcommand): never stage, commit, stash, reset or check out, never run `update-ref`, write `symbolic-ref`, create or delete a tag or write `config`, never run a maintenance, plumbing or notes/remote/worktree/reflog command that writes (`gc`, `prune`, `notes add`, `remote add`, `worktree add`, `hash-object -w` …), leave `fetch`, `clone`, `backfill`, `fetch-pack`, `send-pack`, `submodule--helper` and the writing forms of `submodule` and `lfs` to the orchestrator, and never `clone`, `init` or a `worktree` command into a folder of the project from a `-C` or `cd` outside it; every program `git-<name>` counts as `git <name>`, and `update-git-for-windows` is never yours.
- `nesting_guard`: Never start another worker; name a better split in your result.
- `mcp_ide`: Do not use IDE tools that write, run a shell or run a program; use the standard tools inside your `Write scope:`.
- `commit_pathspec`: Never stage with `git add -A`, `git add .` or `git commit -a`; name each path.
- `git_discard`: Never run a git command that discards work (`reset --hard`, `clean -f`, a folder checkout or restore, `stash drop`, `branch -D`).
- `recursive_delete`: Never delete recursively with a shell command (`rm -rf`); use the language's own means on a literal path under your throwaway folder.
- `secret_read`: Never read `.env`, private keys or credential files with any read, grep or command; read `.env.example` or ask for the non-secret values in your result.
- `outside_root`: Read and write only inside the project and the places your assignment names; a path outside, also in a `cd`, is refused, so name it in your result instead.
- `encoding_hint`: Before writing to an existing file that is not UTF-8, keep its encoding; the first write to such a file is refused once.
- `worker_cap`: Keep to the `Cap:` of your assignment: past it you are refused, so report what is done and what is left.
<!-- act:refusal-sentences-end -->

**When a check itself fails.** `secret-read` and `outside-root` fail closed: if the module cannot be imported or
raises on a call, every tool they otherwise look at is refused (`secret-read`: Read, Grep, Bash and PowerShell;
`outside-root`: the path tools Read, Grep, Glob, Write and Edit, Bash and PowerShell) and the failure is named on
standard error, so a broken check does not let `cat .env` or `Read .env` through (`off` does not help when the module
cannot be imported; `warn` does not soften it). A tool they never look at stays possible, so the cause can be looked
into; the owner starts `.act/scripts/doctor.py` with the `!` prefix. If the
dispatcher cannot import its own helpers, every tool is refused (PreToolUse). Every other check that can refuse
(`secret-scan`, the danger and dependency scans of `security-check`, `git-discard`, `commit-hashes`, `cd-git`,
`inline-substitution`, `commit-pathspec`, `recursive-delete`, the `worker-*` checks, `status-poll`)
refuses the call it was to look at as well:
the tools and callers it judges are listed in `_REFUSING_SCOPE` of `dispatch.py` (the shell checks only Bash and
PowerShell; `commit-hashes` only a `git commit` of the main session; `worker-cap` every call of a worker but its
`SubagentHandback`, which always goes through). The text names the check, the exception class, the row that switches
it off (`<row>: off` in `docs/ai/config.md` § Checks, which helps only while the check can be loaded) and
`.act/scripts/doctor.py`; for `commit-hashes` that means a crash refuses the commit although the check otherwise only
notes. `security-check` also refuses when the coding rule sets cannot be read (a broken `rules.py`); a missing
`docs/project/coding_rules.md` is an empty list and free. Only a check that never refuses (`encoding-hint`,
`throwaway-place`, the notes) fails open, but not silently: the failure goes to standard error, to the human as
`systemMessage` and to the model as `additionalContext` of the call's PostToolUse (see `dispatch.py`).

**When a check runs out of time.** A spent time limit is never a pass. `secret-scan` and the danger and dependency
scans of `security-check` repeat a git call that ran past its limit once, for its own limit or what is left of the
check's deadline, when at least half a second is left (`secret-scan`, `danger-scan`: 4.5 s, shortened by what the hook
has used; the hook as a whole has 8 s of the harness' 10). `git-discard` does not repeat: one git call may take its
whole budget. Otherwise, and when a loop stops at the deadline with work open or a git alias cannot be looked up for
want of time, the call is refused (exit 2): `[act] <check>: time budget used up, not finished after <n> s, so the call
is refused unchecked. Run the command again; to switch this check off, set `<row>: off` in docs/ai/config.md §
Checks.` (`security-check` for the danger and dependency scans; in `warn` mode the text is a note and the commit goes
ahead). "Not a repository" and "nothing to check" are no time-out and stay free; the size limit of `secret-scan` (a
file over 2 MB) stays a note. A check or hook that only notes says `[act] <name> incomplete (time limit <n> s);
<what is missing>` instead of staying silent (`commit-hashes`, the board refresh and the git lookups of the session
start, `tips`, `protected-watch`; the template update lookup runs detached and reports it at the next start). Those
lines are in the JSON the hook prints, which Claude Code shows: `systemMessage` for the human and `additionalContext`
for the model (PostToolUse; the session start's JSON for `tips`), never only on standard error, which nobody sees on
exit 0. The dispatcher starts no further check once 8 s of the hook are used: if one that can refuse and judges this
call is left, the call is refused `[act] hook time limit 8 s used up before these checks ran: <checks>; the <tool>
call is refused unchecked. Run the command again. ... Timing: <e> s since the hook started, the first check began at
<f> s.` (or `... before any check began.`). What a check judges is the table above, not wider and not
narrower: `secret-read` a Read, a Grep and the shell, `outside-root` every tool with a path and the shell, `ide-mcp` an
`mcp__` call of a write, shell or exec tool of an IDE server and a read tool that takes a path (`read_file`, which
`ide-mcp` hands to `secret-read` and `outside-root` as a Read). Otherwise
(only notes are left, or a call none of them judges) one line `[act] <checks> not run (hook time limit 8 s) -- <e> s
since the hook started, the first check began at <f> s` (or `... before any check began`) goes
to the human as `systemMessage` and to the model as `additionalContext` of the call's PostToolUse, and the call goes
ahead. Assumption, not verified: that Claude Code displays the `systemMessage` of a PreToolUse or PostToolUse hook (a
live probe, 2026-11-07, showed it is never displayed for Stop and SubagentStop).

## `R-safe-no-secret-read` — Never read a secret file into the context

Checks: secret-read.

Blocks a Read, Grep or shell reading command (`cat`, `grep`, `Get-Content`, `< file`, `git show HEAD:<file>` …) that
names a secret file; path list and exceptions (`.env.example`, `*.pub` …) in the header of `secret_read.py`. For a `git`
call, git's global options that take a value (`-C`, `-c`, `--git-dir`, `--work-tree`,
`--namespace`, `--exec-path`, `--config-env`, `--attr-source`; the list is shared with the other git checks) are skipped
before the subcommand is read, so `git --attr-source HEAD show HEAD:.env` is a `show` of `.env`. Switch
`secret-read` (`block`, `warn`, `off`); `ACT_SECRET_READ` in the environment for one run. Limits: a program that
opens the file itself (`python script.py`, `docker run --env-file`) is invisible, and so is an MCP tool that takes a
path, unless it is a read tool of the IDE server's known list (`ide-mcp`; each path argument of those is checked as a
Read). A word that merely looks like a secret name (`grep .env README`) is refused as well.

**`secret-read-allow`** (§ Checks, default `none`) lists files that may be read although they look like secrets: a
comma-separated list, each entry a file relative to the project root, starting with `~`, or absolute. A `*` is allowed
only in the last part of the path (`config/.env.*`). An entry is ignored, so it allows nothing, when it holds `**`, `?`,
`[`, `{`, a `*` before the last part, a last part that is only `*`, a trailing slash, or when it names a folder. A target
equal to an entry, read the way every target is (relative paths against the call's working directory, `~`, `..`, either
slash style; the case is folded on Windows and macOS only), is not refused; every other secret file stays refused, also
one next to a listed file or below it. A Grep `glob` is never matched against the list, and neither is the value of
grep's `--include` or of rg's `-g`, `--glob`, `--iglob` (any spelling: `=`, a separate argument, the glued short form):
it names files by pattern anywhere below the search path, so `grep -r KEY . --include=.env` stays refused with `.env`
listed. The real path counts too: a target that reaches another file through a link (`link/../.env` with `link`
leading elsewhere, a listed name that is itself a link to another secret file) is refused, a listed real file is read,
and so is a listed name that links to a file that is no secret. Only the owner writes this row in `docs/ai/config.md`:
a package cannot set it (its `## checks` line is refused).

## `R-safe-no-secret-diff` — Check the diff before every commit

Checks: secret-scan (and danger-scan, same commit trigger).

Before a `git commit` (also inside a chain or a nested shell) `secret-scan` scans what the commit would take — the
staged diff, plus unstaged changes or new files where the call stages them itself (`-a`, `git add -A`). Only added
lines count: key/token formats, private keys, an added `.env` file (`.env.example`, `.env.sample`, `.env.template`
excepted) and assignments to a credential-like name with a long, high-entropy value. A match stops the commit and is
reported without the value. Exempt: a line carrying `act:allow-secret`, a value that reads as a placeholder, and for a
file that cannot carry a comment (JSON) a line listed in `docs/ai/local/secret-accepted.md` as `- <path> <hash>:
<reason>` (the hold message prints the finished entry); also a line of `.act-lock.json` at the project root that holds
only a rule ID and a 64-digit hex digest (an override hash). Switch: `secret-scan` (`block`, `warn`, `off`).

The pathspecs of `git add` and `git commit` that `secret-scan` follows leave out the target of a redirection: a word
that follows an operator (`>`, `>>`, `2>`, `2>>`, `&>`, `&>>`, `>|`, `<`) or is joined to one (`2>/dev/null`) is no
pathspec, so `git add a 2> b` scans `a` only.

Limit: each added line is checked on its own, so a SQL string continued on the next line is not seen by danger-scan.
`danger-scan` (switch `security-check`; `act:allow-danger` exempts a line) holds the first commit per reader, file and
pattern and lets the second attempt through; its patterns, PHP file types and SQL heuristics are in `danger_scan.py`.

Adopted project: `adopt_baseline.py --book` (skill `act-adopt`, step 7b) books the dangerous patterns of the existing
code as backlog entries and lists their keys `file|rule-id` in `.act-local/danger-scan-hints/baseline.json`; a
danger-scan finding with exactly such a key passes without the first hold. Limit: the key has no line number and no
expiry, so a new hit of a booked rule in a booked file passes too, until the owner removes the key from the list or
deletes the file. Secrets are never covered by it.

## `R-safe-outside-root` — Stay inside the project

Checks: outside-root.

Allowed places: the project root, the folders in `permissions.additionalDirectories`, the system temp directory, Claude
Code's own folder for this project, its plan folder `~/.claude/plans/`, read-only its plugin and skill folders
(`~/.claude/plugins/`, `~/.claude/skills/`), and the entries of `outside-root-allow` (`docs/ai/config.md` § Checks;
`(read)` after a path allows reading only). Any other place — a neighbouring repository, another project, the home
directory — only on the owner's word for this case, as an entry in `outside-root-allow` or `additionalDirectories`,
never as a one-off workaround. Applies to every role and tool. Switch `outside-root` (`block`, `warn`, `off`);
`ACT_OUTSIDE_ROOT` in the environment for one run.

Entry forms. A program folder outside the project and the home directory (browser, compiler, SDK) is entered as an
absolute path in either slash style (`D:/Program Files/Browser`, `/opt/browser`); it is read-only with or without
`(read)` and needs the owner's word for this folder. A write the shared write-target scanners recognise is refused
there; one they do not see (a `cd` into the folder followed by a relative write, a clone, `xargs`, `robocopy`,
`chmod`, code behind `-c`/`-e`) passes. An absolute entry with a glob character keeps the glob behaviour and is
writable unless `(read)` stands behind it. An entry that is a drive root, `/` or a folder above the project or the home
directory opens everything below it: name the program folder itself. A `file:` URL entry is ignored. The program word
of a command is no path (`"D:/Program Files/Browser/browser.exe" --headless` needs no entry); a `cd` into the folder,
a path argument or a wrapper (`xvfb-run`, `bash -c`) does.

Inline code of a JavaScript runtime (`node -e`, `deno eval`, `bun -e`): a string literal that is the direct argument of
`new URL(`, `URL(`, `url.resolve(`, `path.normalize(` or `path.posix.normalize(` (also behind `require('path')`) is no
read. Any other literal, one inside a call nested in such an argument, and a `file:` URL are still paths, and the whole
exception is off when the command line names a file API (`fs`, `open(`, `readFile`, `fetch`, `import.meta`, a `file:`
...).
A file API the list does not know makes a literal look harmless.

A URL route handed to a script is no read either: a word with a leading `/` behind the script file of `python`, `node`,
`deno run`, `bun`, `tsx`, `ts-node`, `ruby`, `php`, `perl`, `lua`, `bash`/`sh`/`zsh`/`dash`/`ksh`, behind the package of
`npx`, `bunx`, `npm exec`/`x`, `pnpm exec`/`dlx` or `yarn exec`/`dlx`, or behind a relative program (`./run.sh`,
`./.venv/bin/python`) is left out of the read scan when its first segment names nothing (`python scripts/replace.py
"/api/users" "/api/v2/users"`). It stays a path when its first segment exists (`/etc`, `/usr`, `/home`), when it holds
`..`, `~`, a variable, `%` or an expanding brace group (`{a,b}`), is a drive, `file:` or UNC form, follows a file option
(`-o`, `-vo`, `--output`, `--file`, `--config`, `--out-dir`, `--save-to` ...), is the script itself, or belongs to inline
code (`-c`, `-e`); a known file command (`cat "/api/users"`) is judged as ever, and so is everything inside `wsl`
(the check cannot see the distribution's folders). On Windows the first segment counts as existing when any reading of
it does: the drive form (`/q/x` as `Q:`), a folder of the working drive, a name every POSIX root has, or a folder of a
Git for Windows root (looked up in its usual install places only). A script that opens such a path itself is not seen:
the exception trades some safety for comfort and holds only while nothing lies at the first segment.

More generally a read names nothing, and is left out, where the command text does not show a place: a path that does not exist on the disk (`cat /contacts.json`,
`grep x /de/link-collection`, `C:/nothing/x`, a mistyped file `D:/dev/proj/tests/x.ts` under an existing folder; on
Windows a POSIX-rooted word counts as existing when one reading of its first segment does), and a shell word with a
variable or substitution (`cat /etc/$f`), except a word that begins with an environment variable in the form its shell
expands (next paragraph). A write is never left out this way: it can create the place. Limit: a file
created between the check and the read is read unseen. A brace expansion in a read word (`cat /x/{a,b}.txt`,
`{1..3}`) is judged as every word it stands for, up to 63 words; a range is counted before it is built, and a larger
one stays an unexpanded word. A word with a quoted or escaped brace, a value cut out of such a word
(`--in='/x/{a,b}'`) and a string literal of inline code (`python -c "open('/x/{a,b}')"`) are not expanded. The
refusal names the word as typed and the expanded word.

A shell word that begins with an environment variable is judged as the path it expands to, with the value from the
environment of the hook, when the variable has a non-empty value and the word has the form its shell expands: in Bash
`$NAME` or `${NAME}` with exactly that name (on Windows only a name in capitals, because the environment ignores case
there; never `$_`), in PowerShell `$env:NAME` or `${env:NAME}` (a `$name` there is a session variable), and `%NAME%` only
in the text of `cmd /c`. Every other form (a variable in the middle of a word, `$HOME` and the other home tokens, which
are resolved as always, a single-quoted or escaped `$`, a variable without a value, a variable the command sets itself)
keeps the verdict above: the value is the hook's, which can differ from the shell's.

Words that are text, not places: the script of `sed` is the word behind `-e`, `--expression`, `--expression=`, or a
bundle of no-value short options that ends in `e` (`-ne`, `-Ee`; not `-ie`), else the first word that is no option when
none of `-e`, `--expression`, `-f`, `--file` is there; the file words behind it are judged as ever. In the inline code of
`python -c` and `node -e`/`-p`, a string literal that starts with `/` and holds a character of a pattern (a backslash, one
of `^ * + ? ( ) [ ] { } |`, a blank, or a `$` that no letter, `_` or `{` follows) is the text of a pattern, no place
(`re.sub(r'/usr/(bin|lib)/', ...)`); a literal that starts with `//` is one only with such a character of its own
(`//nas/share/x.csv` is a place). The same words in the body of an unquoted heredoc that `cat`, `tee`, `git` or `gh`
reads, alone on its line apart from output redirections, are no places either; a body line with `$(` or a backtick, a
heredoc a shell may run and a heredoc followed by a pipe stay judged. All of it is off when the command line names a
file API (see above).

Two scripts write outside the project, only when the human explicitly asks: `id_links_install.py` to `~/.act/id-links/`
and `act-export-settings --profile` to the user's config folder (`settings.md`; an existing file is first copied to
`settings.md.bak-<stamp>`). `act-adopt` is the one exception: the owner starts the first scan with the `!` prefix,
which opens the target folder for 24 hours or until `--abort` through a marker under `.act-local/outside-allow/` that
only the adopt scripts write.
The write-target scanners shared by the write guard, the worker write scope and `outside-root` see a `cd`/`pushd`
into a folder before a relative write (a folder an earlier top-level `mkdir`/`New-Item -ItemType Directory` with a
literal path makes counts as existing), `git clone` and the other git commands that write a target (also `git diff|log|show|diff-tree|diff-index|diff-files|whatchanged|stash show --output=<file>`,
`--output <file>` and an abbreviation from `--ou`, and `git format-patch --output=<file>`, where any `--ou...`
abbreviation counts as a target), `robocopy`, the
source of a PowerShell move, `perl`/`ruby -i`, `chmod`/`chown`, `xargs` with literal input and the literal file names
a `-c`/`-e` interpreter argument opens for writing; not a path built at run time, archives `tar`/`zip` create, or
`find -exec`. A relative write behind more than 24 possible folders, or past the work bound of one command, is
refused by all three as a write they cannot place (any mode short of `off`): split the command. A folder made again
after something took it away (`mv build old; mkdir build; cd build`, `Remove-Item build; New-Item -ItemType Directory
build; Set-Location build`) counts as existing again, what lies below it does not, and a removal or move after the
creation wins. A name a command made a file at (a move or copy to it, `ln`, `touch`, a redirection, `Set-Content`)
does not count so: the `mkdir` fails there, the `cd` after it stays where it was, and the write is also placed in the
old folder (`mv a.txt out; mkdir out; cd out; touch .act/x`). The shell may be in two places after `cd .act && ls && cd ..; echo x > out.txt` (and with `pushd`/`popd`): a
failing `ls` skips the `cd ..` while the `;` goes on, so the write is also placed in `.act`, and the guard refuses it. That
is a limit, not a bug: write the command with `;` between the steps, or as two calls. A list that ends in `&` runs as
one background job, so what follows the `&` is placed where the list began, not in the folder of a `cd` inside it
(`cd out && A & B`: B runs in the starting folder). When the list holds a `{ }` group, a loop, an `if` or a
`case` with an inner `;` (`cd out && { A; } & B`), B is judged in the starting folder and, to be safe, in the
folder of the `cd` too; `--output` is read from the words before `--`, and a value that
`git` takes for another option is not told apart.

Write-guard lists. A write whose files come from a list (loop, `read`, `mapfile`/`readarray` array, array assignment,
assignment, `find -exec`, PowerShell pipeline) is refused unless the list names fixed folders. A Bash scalar
`X=$(...)` or an array `a=($(...))` (an assignment is recognized only as a command of its own, never inside `[[ ...
]]` or as an argument) is a list only when a substitution in it lists files. Its pipeline must start with a lister in
name mode and go on only with `head`, `tail`, `sort`, `uniq` or `grep`. The listers are `find`, `ls`, `fd`, `locate`;
`git ls-files` without `-s`/`--stage`; `grep`, `rg` and `git grep` with `-l`/`-L` (also in a cluster such as `-rl`),
`--files-with-matches`, `--files-without-match`, `--files` or `--name-only`; and `git diff
--name-only`/`--name-status`. A git list command is found behind any global option (`-C`, `-c`, `--git-dir`,
`--work-tree`, `--namespace`, `--exec-path`, `--config-env`, `--attr-source`, `--no-pager` ... are skipped before the
subcommand), in Bash and in PowerShell (`git -C . ls-files .act | ForEach-Object { Remove-Item $_ }` is a list that
names `.act`). The folders it names count as shown only when every option in front of it is one that changes neither
the folder nor what is printed nor how the operands match: `-C .`, `-C ./`, `--no-pager`, `-P`, `--attr-source <tree>`
and `--attr-source=<tree>`, each word matched on its own; behind any other (`-C sub`, `-c core.worktree=…`,
`--git-dir`, `--work-tree`, `--*-pathspecs`, `--namespace` ...) the list is not shown and the write is refused, also
for `git rev-parse`, whose printed folder is read the same way. The command word is matched whole, so
`./find-version.sh` is no `find`. An `ls` whose
path operands are all name-only globs that cannot match `.act` (`f=$(ls -t *.log | head -1)`; no `/` or backslash,
`[!…]` counting as a match) lists names of the current folder and binds nothing, in a scalar and in an array
assignment; a `for` loop over such a substitution keeps its list. Anything else (`grep -m1 ... | cut`, `ls | wc -l`,
`git diff | sha256sum`, `basename "$f"`) prints text and binds nothing; so does a lister behind another first stage
(`cat x | grep -rl y .`, a limit). A `mapfile -C <callback>` runs per line like `find -exec`; a variable-only callback
is unknown. In PowerShell the literal destination of `MoveTo`/`CopyTo` and the destination and backup of an item's
`Replace` are write targets; `Open` is free only as mode `Open` plus access `Read`. A name-only wildcard that cannot
match `.act` (`gi *.log | Remove-Item`) is relieved only for a write on the item itself, never
`MoveTo`/`CopyTo`/`Replace`, and only when the command holds no location change (`location`, `cd`, `sl`, `chdir`,
`pushd`, `popd`), no `iex`, no `&` or `.` call operator (literal names too), no word ending `.ps1`, no
`[scriptblock]`, no `Invoke-Command`/`icm` and no `.Invoke(`. A write target unrelated to the item (`Move-Item $_ $d`)
is judged as anywhere else. Limits: a junction or link matched by name, compound assignment operators, symbolic-link
and handle calls, casts and typed variables, item objects built with `-ArgumentList (,'x')`; `[IO.File]::Copy`/`Move`
written `.Invoke(` is missed by the literal reader, not by the list reader.

Limits: the shell check is best effort. A program that opens files itself (`python script.py`, `docker run -v`) is
invisible; an MCP tool that takes a path is checked only if it is a read tool of the IDE server's known list. A command
line with more than 150 `cd`-like statements, one that may run in more than 8 directories, or a path of more than
200 segments is refused as unknown: split it. A word of only slashes (`//`), and a lone `/` as a
shell word of its own (`ls /`, `du -sh /`), is the file system root and refused; as text, an option value, a
delimiter or the operator of an arithmetic expression it is not (allow-list in `outside_root.py`; in PowerShell
`Get-ChildItem $dir / 2` passes). The words of a literal `for` loop (`for p in / /api; do curl -s https://host/v1$p; done`)
are no paths when every use of the loop variable stands directly behind a written-out `<scheme>://<host>` or
`<scheme>://<host>/<path>` (http, https, ftp, ftps, ws, wss) and the body has no heredoc, command substitution,
`eval` or nested loop; a base address in a variable, a variable or quote inside the path part or any other use of the
variable keeps the words as paths. When the variable is used only inside URL words, also behind a variable assigned a
`<scheme>://` value (`base=https://host; ... "$base$p"`), the refusal names the way out before the owner's ways: write
whole URLs as the loop words, or write the address out before the variable.

## `R-safe-git-reset` — Check before `git reset --hard`

Checks: git-reset-hard (the same module as git-discard; each row keeps its own mode).

The rule text carries everything the check enforces; there is nothing further to add.

## `R-safe-git-discard` — Don't discard work with other git commands either

Checks: git-discard.

Next to `git reset --hard`, these git commands throw work away with no way back: `git clean -f` when `git clean -n`
with the same switches lists something; `git checkout -- <folder>`, `git checkout .`, `git restore <folder>`,
`git checkout -f`, `git switch -f` while the target has uncommitted changes; `git stash drop` and `git stash clear`; a
forced push or a delete of the default branch on the remote; `git branch -D` and `git branch -M`/`-C` over a branch
HEAD does not contain (a branch only cherry-picked into HEAD counts as not contained). A call whose repository cannot
be determined, too long to check in time (the text says "time budget used up") or whose check fails is refused (run
smaller calls), except a `branch` that
only lists and a `reset` without `--hard`. Switches: `git-reset-hard` and `git-discard`. The full table is `_TABLE`
in `git_discard.py`.

## `R-safe-git-metadata` — No writing of hooks, repository config or Claude settings

Checks: git-metadata-guard, protected-watch.

`git-metadata-guard` (switch `git-metadata-guard`) refuses a write to `.git/hooks/**` or `.git/config` (also
`config.worktree` and the git directories of submodules and linked worktrees), also by copying into them, with a file
tool, a shell command, or `git config`, `git -c` or `GIT_CONFIG_KEY_<n>` for a key that starts a program
(`core.hooksPath`, `core.fsmonitor`, `core.sshCommand`, a `!` alias, a filter, textconv or credential helper, an
`ext::` remote URL …; the full list is in `git_metadata_guard.py`); `git init --template` too. A worker also never
writes `.claude/settings*.json`, `.claude/agents`, `.claude/skills`, `.claude/commands`, `.claude/rules` (the whole
folders, the generated path-bound `act-*.md` rule files too; project and `~/.claude`), the Copilot role files
`.github/agents/**` and instruction files `.github/instructions/**` of the project (only those folders; there is no
home counterpart), `.vscode/tasks.json`,
`.devcontainer/**`, `.devcontainer.json`, `.envrc` or `.mcp.json`; nobody adds a `folderOpen` task to
`.vscode/tasks.json` or a `*.code-workspace` with a file tool, or writes `.vscode/tasks.json` with a shell command; the
human writes such a file themselves.

A read of a protected file (`.git/config` included, also of an embedded repository) is no write when the program is
`Select-String`, `sls`, `Get-Content`, `gc`, `type`, `cat`, `head`, `tail`, `grep`, `rg` or `findstr`, the file is an
input operand of it and no target of a redirection (`>`, `>>`, `Out-File`, `Set-Content`, `Add-Content`,
`Tee-Object`), and no other link of the chain writes there. A PowerShell read behind `$var =` or inside a script block
is no write either. The text of the refusal names `git config --get <key>` as the way to read a value.

The body of a quoted heredoc is read as commands (a line `cp x .git/hooks/p` is a copy) unless the whole command only
stores it as text; `cat > <note>` into a plain relative `.md`, `.txt`, `.json`, `.log` or `.csv` file outside every
protected place counts as storing even behind a `mkdir -p <paths> &&` or before further commands, as long as those do
not name or glob that file (they stay read as commands). A copy source is read from disk for at most 4 s; one that
cannot be read in that time refuses the call and names the source, since a copy whose landing places are unknown is
not let through. Text for a note or another file is better written with the Write tool than with a heredoc.

Limits. The checks read the text of a call and run nothing: what a program or script file writes itself
(`pre-commit install`, `python script.py`) is invisible; a Python program handed to `python` (`-c`, heredoc,
here-string) is read for literal paths and literal command lines, not for computed ones (a variable, an f-string).
Code that becomes a script only when the command runs (`bash <<< '…'`, `source /dev/stdin`, `[scriptblock]::Create`)
is not followed, and a target that depends on an earlier command is judged on what the text says — for every shell
check that reads write targets. An unquoted `$(…)` or `@(…)` in a call (`git -C $(pwd) commit`) is one word of that
call with the words glued to it, a value no check can determine, and the commands inside it are read as commands of
their own, in front of the call for `secret-scan` (a `cd` inside moves no directory outside it), behind it for the
other checks; without a closing `)`, or with a `case` block inside that has no `esac`, the call is cut at the `$` as
before. A name with such a word glued to it (`git$(echo) commit`, `rm$(echo) -rf d`) is also read by the text in
front of the substitution, in every check that reads the words of a call, `secret-scan` included. The source of a pipe
into a shell (`echo 'rm -rf d' | sh`) is the stage before it and every command inside the `$(…)` and backtick spans of
that stage; a `cat` with only options, `-` or a substitution that prints nothing (`$(true)`, `$(:)`, `$()`) hands its
input on, any other substitution may be a file name. Inside the text that `eval`, a shell's `-c` or `wsl` hands on, a
`\$` that double quotes kept is a plain `$` (`bash -c "echo 'rm -rf d' \$(true) | sh"` runs the substitution); the
reader of `secret-scan` does the same for the `-c` text of a shell (`bash -c "git\$(true) commit -m x"`). The checks
are a guard rail against mistakes, not a wall against intent.

### The watcher after every call: `protected-watch`

Because the guard cannot see a script file, `protected-watch` compares the protected files with a snapshot (taken at
session start, kept under `.act-local/protected-watch/`) after every tool call of the orchestrator and of workers:
`.git/hooks/**` and `.git/config` (only the keys that start code) of the repository and its linked git directories,
`.claude/settings*.json`, `.claude/agents/**`, `.claude/skills/**`, `.claude/commands/**`, `.claude/rules/**`,
`.github/agents/**`, `.github/instructions/**`, and
`.mcp.json`, `.envrc`, `.devcontainer.json`, `.devcontainer/**`, `.vscode/tasks.json` at the project root. It never follows a link.
`.act-lock.json` is watched on two keys only, `packages` and `package_copies` (what the installed packages are and what
they copied); the rest of the lock is never touched. A worker's change of those keys is put back, the orchestrator's is
reported with the way to restore the previous state, and a lock that cannot be read is skipped.

Switch `protected-watch`: `block` (default), `warn` (reports every change, restores nothing), `off` (no snapshot, no
comparison); `ACT_PROTECTED_WATCH` in the environment for one run. On a change:

- **A worker's call, `block`:** the file is put back at once from the snapshot (not from git), a new file is removed,
  the changed version is kept under `.act-local/protected-watch/kept/` for 30 days; the worker, the human and the
  orchestrator are told. One exception: a change of `.claude/settings.local.json` that only adds entries to
  `permissions.allow` is Claude Code writing the owner's "always allow" answer; it is reported, not put back (the
  exact form is in `protected_watch.py`; any other change there is put back). Limit: an entry a worker adds to
  `permissions.allow` itself is only reported too; the file does not tell it from the owner's answer.
- **The orchestrator's call, or `warn`:** reported only, with the commands that put the previous version back; the new
  state becomes the reference. One exception, the orchestrator's call only: a file under `.claude/skills/` that the
  copy step (`init`, `act-update`, session start) writes for this project (exact path, not removed by you) and whose
  bytes equal what it writes is not reported; a deleted file, any other path and any difference is. Limit: a skill
  changed through its source (`.act/skills/`, `docs/ai/local/skills/`) is not reported, the source is versioned. The
  same exception covers the copies the active packages make (skill and role files under `.claude/`): the orchestrator's
  call passes one only when its bytes equal what the lock and the package folders give, worked out afresh and never
  from a note some script left behind; a deleted file is passed only where the packages give none. A worker gets no
  such exception: its change of a package copy is put back like any other.

Limits: it reports after the call and prevents nothing. A change made between two calls by someone else (the human,
Claude Code, another session) is attributed to the next call; a worker's change first seen in the orchestrator's call
is reported as the orchestrator's and not put back. A write that leaves size and modification time unchanged is not
seen; a file over 2 MB cannot be restored; at most 4000 files are listed. `~/.claude`, `*.code-workspace` files and a
`.git` file above the project root are not watched. A git directory first seen in a snapshot taken during a worker's
call and not below the project root in fact is reported, not restored. Nothing runs where hooks do not run. The
remaining limits and the rules for links are in the header of `protected_watch.py`.

## `R-role-worker` — Git and scripts of a worker

Checks: worker-git-write, worker-run-watch.

`worker-git-write` (`block` default, `warn`, `off`) refuses a worker's git command that changes the tree or history:
`commit`, `add`, `stash` (but `stash list` / `stash show`), `checkout`, `switch`, `reset`, `restore`, `merge`, `rebase`,
`clean`, `push`, `pull`, `cherry-pick`, `revert`, `am`, `apply`, `rm`, `mv`, `init`, `branch` (but listing), and the
forms that change refs and configuration: `update-ref` in every form, `symbolic-ref` with two names, `-d` or `-m`, `tag`
that creates, changes or deletes a tag (a name without `-l`/`--list`/`-v`/`--verify`, `-d`, `-a`, `-s`, `-u`, `-f`, `-m`,
`-F`, `-e`, `--create-reflog`) and `config` that writes (`--add`, `--unset`, `--unset-all`, `--replace-all`,
`--rename-section`, `--remove-section`, `-e`, the new syntax `set`, `unset`, `rename-section`, `remove-section`, `edit`,
or a key with a value). Reading stays free: `symbolic-ref <name>`, `tag`, `tag -l`, `tag -v`, `config <key>`, `--get*`,
`--list`, `config get`. Git run against a folder outside the project (`git -C <folder>`, a leading `cd <folder>`) is
exempt (a `-C` after a leading `cd` counts from the folder of that `cd`, inside the project too, so
`cd src && git -C .. commit` is refused; a `-C` that leads back into the project, or cannot be resolved, ends the
exemption, and so does a `-C` chain without an absolute value when the folder the call runs in is not determinable: a leading `cd` to a
variable, a substitution, a leading `~` or with no operand, a later `cd`, `Set-Location`, `Push-Location` or
`Pop-Location`, a group such as `(cd $X) && git …`, or a `cd` inside the text of `pwsh -c '…'`, `powershell -Command
"…"` or `bash -c '…'`, which counts like a later `cd`). A `-C` chain with an absolute value does not depend on that
folder: it is decided from the last absolute `-C` on, whatever literal value came before it and wherever the call runs,
and is free only when it ends outside the project (`cd $X && git -C sub -C <absolute folder outside> commit` is free,
`git -C <absolute folder outside> -C ../project commit` is refused); a variable or a substitution before the last
absolute `-C` (`git -C $D -C <absolute folder outside> commit`) takes that away and the call is refused. Two limits
stay on purpose. A directory change that is not
determinable counts also behind the git call (`git -C ../x commit -m y && cd src` is refused): a loop may run the `cd`
before the next git call, and the check knows no loops; a `-C` chain with an absolute value keeps the exemption there. And `/tmp/x`
as a `-C` value is no absolute path on Windows, where it names a folder of the current drive and not the system temp:
behind such a directory change it counts as relative and is refused (without one it counts from the working folder and
stays free); throwaway material belongs under `.act-local/tmp/`. A `config` write with `--global`, `--system` or
`--file` is refused there too: it writes the user's, the machine's or a named file, not that repository, and so is
`update-git-for-windows` in every form (it replaces the Git installation of the machine, also with `-C`, a leading `cd`
or as the program `git-update-git-for-windows`). The refusal ends with the way out for a worker (name the git step in the
result; the orchestrator runs it) and a pointer to this section's list of refused forms. The block text of the checks
that refuse a Bash or PowerShell call (`git-reset-hard`, `git-discard`, `commit-pathspec`, `worker-git-write`,
`git-metadata-guard`, `recursive-delete`, `template-write-guard`, `worker-write-scope`) ends with the sentence "Nothing
of this call ran, not the steps before or after the refused one either.", also for a call of one step; a `warn` text
(the call runs) and the refusal of a Write or Edit call do not have it.

It also refuses the typed writing forms of further commands. Refused in every form, because they have no reading form:
`gc`, `repack`, `pack-refs`, `maintenance`, `filter-branch`, `fast-import`, `update-index`, `read-tree`, `write-tree`,
`commit-tree`, `mktag`, `mktree`, `checkout-index`, `receive-pack`, `index-pack`, `unpack-objects` (also with `-n`) and
`http-fetch` (they write objects, an index file or a ref); `upload-pack` only reads and stays free. Refused except for
the reading forms named here (any other form is a write): `notes` (free: bare, `list`, `show`, `get-ref`), `replace`
(bare, `-l`/`--list`, `--format`), `worktree` (`list`), `remote` (bare, `-v`, `show`, `get-url`, and `prune` with
`-n`/`--dry-run`), `reflog` (every form except `expire`, `delete`, `drop` and `write`; `expire` and `delete` are free
as a dry run), `prune` (only as a dry run), `hash-object` (only without `-w`; in a bundle `-wt` sets it, `-tw` is the
type `w`), `history` (bare, `-h`, or a form with `--dry-run`; it has no `-n`), `sparse-checkout` (`list`), `bisect`
(bare, `log`, `visualize`/`view`, `terms`, `help`), `rerere` (`status`, `diff`, `remaining`). `apply` is free when it
only analyses a patch: one of `--check`, `--stat`, `--numstat` or `--summary`, and every other word is
`-v`/`--verbose`, `-q`/`--quiet`, `-z`, `-R`/`--reverse`, `--recount`, `--allow-empty`, `--unidiff-zero`, `--index`,
`--cached`, `--ignore-whitespace`, `--ignore-space-change`, `--whitespace=<action>` (`nowarn`, `warn`, `fix`, `error`
or `error-all`, glued with `=`; a separate value is refused like `-p 1`), `-p<n>`, `-C<n>`, `--include=`, `--exclude=`,
`--directory=`, `-` or a patch file; `--apply`, `--reject`, `--build-fake-ancestor`, `--3way`, any `--no-…` word or an
abbreviation keeps it refused. `git apply -h` with no other word prints the usage and is free; a bare `apply` is not.
A dry run is a word exactly `-n` or `--dry-run` before any `--` or `--end-of-options`, with no word that starts with
`--no-` (git reads `--no-dry-run` as the write); an abbreviation such as `--dry` is refused, and so is a `-n` that is
the value of `--expire`. Options before the subcommand (`git notes --ref=x add`, `git -C <folder> …`,
`git --attr-source <tree> …`) are skipped when the subcommand is found; `--attr-source` takes the next word as its
value, so `git --attr-source commit status` is a `status`. The commands that work with a remote are refused too:
`fetch`, `clone`, `backfill`, `fetch-pack` and `send-pack` in every form (the orchestrator provides a remote's state),
`submodule` except bare, `status` and `summary` (`submodule--helper`, git's internal helper, in every form), and `lfs`
except `ls-files`, `status`, `env`, `version` and `locks` as the very first word after `lfs` (a bare `git lfs` and an
option before the subcommand, `git lfs -X ls-files pull`, are refused); every program `git-<name>` (also with `.exe`,
a directory in front, in any case, and in PowerShell wherever a command can stand, read the way PowerShell reads it
(see the end of this section): `.\git-lfs.exe`, `& ..\bin\git-lfs.exe`, behind a variable assignment or the dot operator
(`. .\git-lfs.exe pull`), inside a script block (`ForEach-Object { .\git-lfs.exe pull }`) or a group `( )`, behind
`cmd /c`) is judged exactly like `git <name>`, without global options: `git-lfs pull` is `git lfs pull`, `git-commit -m x` is `git commit -m x`,
`git-receive-pack` is `git receive-pack`, and a `-C` after it is that command's own option, not a folder; programs
that name no write subcommand (`git-credential-manager`, `git-askpass`, `git-upload-pack`) stay free.
`update-git-for-windows` (as `git update-git-for-windows` or `git-update-git-for-windows`) is refused in every form, a
folder outside the project included, because it changes the Git installation of the machine and no repository.
The exemption for a folder outside the project
does not cover a `clone` or `init` whose target folder or `--separate-git-dir` value, resolved against the `-C`/`cd`
folder, lies inside the project or holds a variable or a leading `~`; without a target (the folder comes from the URL,
a bare `init`) it stays. The same holds for `worktree add`, `move` and `remove`: every path word (for `add`
only the first positional, not the commit-ish behind it, and without the values of `-b`, `-B` and `--reason`) is
resolved the same way; `worktree lock`, `unlock` and `prune` stay exempt. Two more cases refuse there. git reads the
`<worktree>` word of `remove` and the first word of `move` (`git worktree remove <worktree>`, `move <worktree>
<new-path>`; the second word of `move` is a path) also as the last path components
of any worktree of the repository (`ghi` names `/abc/def/ghi`), so a bare relative word may reach a worktree inside
the project: those words keep the exemption only when they are absolute or start with `./` or `../` (in PowerShell also
`.\` and `..\`, which that reading keeps; in Bash a backslash form is no anchor, since the shell consumes the backslash,
so write `./`) and lead outside the project; `.` and `..` alone
and every other relative word are refused. And every `worktree repair` is refused there, with or without a path: besides
the paths named it repairs the `.git` file of every linked worktree, wherever it lies (a probe in a repository of its own
rewrote the broken file of a third worktree when run for another one), so it also writes into a worktree inside the
project. `lock`, `unlock`, `prune` and `list` keep the rules above. The check reads the words typed: an alias
from the repository's or the user's git configuration (`alias.zz = commit`, then `git zz`) is invisible to it, as is a
variable that expands to an option, and a dynamic word (`$(…)`, a variable) where the subcommand stands hides the
subcommand behind it (`git $(…) commit` passes: the check refuses only what the text shows); only a `-c alias.<name>=…`
on the call itself is refused.

Git in a PowerShell call is read with PowerShell's own reader, not the Bash one, by every check that looks at a git
call (`worker-git-write`, `git-discard`, `git-metadata-guard`, `commit-pathspec`, `commit-hashes`, the board refresh,
and the three scans that follow a commit or a merge, `secret-scan`, `danger-scan` and `deps-scan`): a
backslash stays in a word (`git -C ..\proj commit` names the folder `..\proj`, and `Set-Location ..\proj` is followed
the same way), a backtick at the end of a line continues the command and a backtick in a word escapes one character
(``..\p`roj`` is `..\proj`), `--%` is not handed to git and the words behind it are still cut at `;` and `|` (stricter
than PowerShell), `&` and the dot operator in front of a command are taken off, and a call counts wherever a command
can stand: at the start, behind `;`, `|`, `&&`, `||`, behind a variable assignment (the operators `=`, `+=`, `-=`, `*=`,
`/=`, `%=` and `??=`, glued to the target or to the command as in `$r=git commit`, a typed target, a braced name, a
property, an index or a list of targets of up to 63 names, written with a blank after each comma: `[string]$r=`,
`${x} =`, `$x.y =`, `$x[0] =`, `$a, $b =`), after `{`, `(`, `$(` and `@(` (a
group that holds git leaves one dynamic word in the call around it, so `git -C $(Get-Location) commit` is refused like
any folder that cannot be resolved), and inside the double-quoted text `"$(git commit)"`. `cmd /c`, `cmd /k` and
`cmd /r` (also `cmd.exe`, any spelling) hand the words behind them on as a call, a single text behind them read as
PowerShell; `Invoke-Expression`/`iex` read their text the same way; `bash -c '…'` and `find -exec` keep their reading.
Besides this, every git call the Bash reader finds is kept (a string piped into `powershell -` or `iex`, which the
PowerShell reading does not read), unless a PowerShell call is the same call: the words are compared with every
backslash and backtick taken off, and a PowerShell call stands for one Bash call only. So a call the Bash reader saw
is never lost, and one that both readers see is read as PowerShell reads it; `secret-scan`, `danger-scan` and
`deps-scan` are the exception (below). A line that does not tokenize is read by
the Bash reader alone. Unchanged: a dynamic word in place of the subcommand.

`secret-scan`, `danger-scan` (which share one reader of the commits in a call) and `deps-scan` (the note after a
`git merge`, `pull` or `cherry-pick`) also need the folder a git call runs in, and read it from the PowerShell words:
`git -C ..\x commit` is the folder `..\x`, and `cd`, `chdir`, `Set-Location`, `sl`, `Push-Location` and `pushd` (any
case, the folder as the operand or behind `-Path`/`-LiteralPath`, written with `\` or `/`) move the folder of every call
behind them. PowerShell keeps one location per session, so a move inside `{ }`, `( )` or `$( )` holds after it. One
place keeps its folder change to itself: the text a call hands to another shell (`bash -c`, `sh -c`, `cmd /c`,
`cmd /k`, `pwsh -Command`, `powershell -Command`) runs as a child process, so the calls behind that text are back at the
folder from before, as `$(...)` does in Bash; a commit inside the text still sees the change before it
(`bash -c 'cd ../x && git commit'` is the folder `x`). Known limit: a location change inside a script block moves
the folder of the three scans (`secret-scan`, `danger-scan`, `deps-scan`) already when the block is only assigned and
never run (`$v = { Set-Location ..\x }; git commit ...`), so a commit right after it is read in the block's folder:
a finding in the start folder can be missed, and one only in the block's folder blocks wrongly. `Push-Location`/`pushd`
push the folder they leave and then move like `Set-Location`; `Pop-Location`/`popd` return to the folder on top of that
stack (one stack: a `-StackName` is not told apart). The parameters of `Set-Location` and `Push-Location` that take a
value (`-ErrorAction`, `-StackName`, `-OutVariable`, `-ProgressAction` and the other common ones, written in full, as an
alias or as the one prefix that fits) are skipped with their value, which is no folder; the `-Name:Value` form is one
word. An abbreviation that fits several parameters (`-e`, `-O`, `-W`, `-I`) is refused by PowerShell, which moves
nowhere: the folder is unknown. With an empty stack, and for `-`, a bare drive, a drive that is not a single letter
(`HKLM:`, `Env:`, `1:`, a drive of its own) or a provider-qualified path (`::`), a variable, a wildcard or `~` as the
folder, the commit scans stay where they
were (an unclear `cd` reads the same in Bash) and `deps-scan`
makes the folder unknown (no note, as in Bash). A folder that does not exist is skipped without a word, as before: in
Bash git refuses it itself. What a `bash -c`, `cmd /c` or `pwsh -Command` text hands on is read once, from the
PowerShell words, not again as Bash. All three scans read only the PowerShell reading of a line that tokenizes: a git
call that only the Bash reader finds (see above, a string piped into `powershell -`, `'git pull' | iex`) is not added
there. A line that does not tokenize is read as Bash, with the raw-text fallback of the commit scans.

Git behind `wsl` (`wsl`/`wsl.exe`, any case, a path in front; Bash and PowerShell) is read by the same checks, except
`secret-scan`, `danger-scan` and `deps-scan`, as a git call of its own: `wsl git commit -m x`, `wsl -d Ubuntu -- git …`, `wsl "git commit -m x"`, `wsl bash -c "git commit -m
x"`, `wsl --exec git …`. The options are the ones the outside-root and write checks read (`-d`/`--distribution`,
`-u`/`--user`, `--cd`, `--shell-type` with a value, `-e`/`--exec`, `--system`, `--` ends them; a first word after them that
is exactly `~` is the start folder, as `--cd ~` — `wsl ~ git commit -m x`, and `wsl ~` alone has no command); a management command
(`wsl --list`, `-l -v`, `--shutdown`) or no word behind the options is no call. Without `--exec` wsl hands the words,
joined with blanks, to the distribution's shell, so the line is read anew like the text of an `eval` (one nesting
level), in Bash rules also for a PowerShell call: `\` is an escape there, `wsl git -C ..\x commit` names `..x`, a folder
inside the project. A word that holds a blank is read once more as the one word it was, so `wsl bash -c "git commit -m
x"` is seen as that commit. With `--exec` the words are the call as they stand. In the git words `/mnt/<x>/…` is the
drive `<X>:` (on Windows). The wsl words stand in the prefix of the git call. `worker-git-write` never exempts a call
whose prefix holds `wsl --cd <dir>` or `env -C`/`--chdir <dir>`: the folder it runs in is not followed (`git -C
<literal folder>` is the way); the `--cd` folder never holds for a command after the wsl call. `git-discard` refuses
a `reset --hard` or `clean` behind `wsl --cd <dir>` as not determinable, like `env -C`, and a `cd`, `pushd` or `chdir` inside
the wsl line counts as `--cd` for the git calls of that line. The commands of the line are read the same way
(`Parse.wsl_lines`, options dropped, `/mnt/<x>/…` the drive) by four more checks, Bash and PowerShell: `recursive-delete`
(`wsl rm -rf build`), `secret-read` (`wsl cat .env`), `worker-run-watch` (`wsl python x.py` is a script run) and
`worker-git-write` for a program `git-<name>` (`wsl git-lfs pull`, the wsl words in its prefix). Limits: `outside-root` and
`write-guard` read the line themselves, `secret-scan`, `danger-scan`, `deps-scan`, `cd-git` and `inline-substitution`
do not follow it (`cd-git` sees a command `wsl`).

`worker-run-watch` (`warn` default, `off` skips it, `block` counts as `warn`; it never refuses and never resets)
reports what a worker's script or program changed, because the other checks read the text of a call and cannot see what
a program does. A call is watched when a worker runs an interpreter with a script file or a module (`python x.py`,
`py -3 x.py`, `python -m <module>`, `node x.js`, `node --test`, `bash x.sh`, `pwsh -File x.ps1`; behind `uv run`,
`poetry run`, `pipenv run`, `pdm run`, `hatch run` or `conda run` the wrapped command counts), a path run directly
(`./x.sh`, `./gradlew`, `.\x.ps1`, `& .\x.ps1`), or Python or Node with inline code (`-c`, `-e`, `-p`, `--eval`,
`--print`) or a program from standard input (`python -`, `python <<EOF`, `cat x.py | python`), whatever the code does;
`env`, `timeout` and the wrappers above follow the command they wrap. `python --version`, `python -V`, `py -0p`,
`bash -n x.sh`, `source .venv/bin/activate`, a heredoc to a program that is no interpreter (`cat <<EOF > f`), `bash -c`,
`sh -c`, `pwsh -Command` (their text is read as commands of its own), `ruby`, `perl`, `php`, `git status` and `ls` are
not watched and cost nothing. Before such a call it
takes a snapshot of the project's repository and of the repositories named by the worker's `Write scope:` outside the
project (at most 3): HEAD, every ref, and the changed paths with size and modification time
(`.act-local/worker-run-watch/`). After the call, a failed one too, it compares, and the worker gets a note headed
`worker-run-watch:` among its next notes when it finds a `new commit` (HEAD's branch unchanged, the new id on top of
the old one), a `ref changed` (a switch of HEAD's branch, a branch added, moved elsewhere or removed, a tag) or a file
`outside every running worker's Write scope` (paths under `.act-local/` and paths that match the `Write scope:` of any
running worker are left out). The orchestrator gets the same facts with the worker's id and, for a `new commit` in the
project repository, the way back (`git reset --soft <old id>` after looking at what the commit holds); for a `ref
changed` it gets the old targets and ids and no such command. The incident log gets identifiers only: a certain finding
(no other writer in the call's window) one row naming its kinds and counts, a finding marked `author uncertain` no row
of its own but one count row `uncertain findings`, which stays in the log and is not handed on as feedback.
The note to the worker and the orchestrator is the same either way. The worker must
not undo a commit or ref change itself and names it in its result. Time: the git calls of one event, and the loops that
read the changed paths, share 3 s and never more than the hook has left; a time-out, a git error or a call whose
snapshot is missing is reported as `comparison not possible` with the reason, never passed silently.

Limits: paths ignored by git and paths under `.act-local/` are not seen; a background process that writes after the
call has ended is not seen; a program outside the selection (an unknown binary, `npm run`, `make`) is not watched;
when another worker runs, or the main session wrote meanwhile (a writing call of the main session counts from its start,
also when it ends after the comparison), the note says `author uncertain`, but a main-session call that began before the
snapshot and ended after the comparison stays invisible, and a main-session call refused after its start (permission
prompt, auto mode, a package check) still counts; staging inside a scope is not
reported; a call that a package check refuses after this check leaves a snapshot, pruned after 24 h; a project inside a
larger repository is compared as that repository; at most 2000 changed paths and 5000 refs are compared (more: the part
says so once per session and repository, the rest still runs).

## `R-work-throwaway` — Throwaway material under `.act-local/tmp/`

Checks: act-local-tidy, throwaway-place.

Throwaway material (probes, scratch projects, clones, output files) goes into `.act-local/tmp/<task-id>-<slug>/`, never
into the system temp directory and never directly under `.act-local/`. Work with no task (a skill run, a doctor
report, feedback intake) takes `.act-local/tmp/<YYYYMMDD>-<slug>/` (date in digits, no hyphens); `act-local-tidy`
clears it after 7 days like any entry whose name does not start with an open task's id. The orchestrator removes a task's folders when
it commits the task (`python .act/scripts/act_local_tidy.py --task <id>`); whoever made a folder removes it earlier
(the folder of a worker with `Write scope: none`: the orchestrator, after acceptance, so the evidence can still be checked
and no read-only worker has to delete), a dated or task folder with `python .act/scripts/act_local_tidy.py --folder <YYYYMMDD>-<slug>` or `--folder <task-id>-<slug>`
(exactly that folder, any age, also while the task is open; `<task-id>` is T, B, Q or U, digits and an optional letter;
another name, a bare id included, is a usage error, exit 2).
An entry directly under `.act-local/` that no template script creates is cleared after 7 days as well, except an env
file (`.env`, `.env.<x>`, `<x>.env`, any letter case), a folder holding one at any depth, and an entry whose path
`.act-local/<name>` stands in a document (*.md in the project root and below `docs/`, without
`docs/ai/work/`, `docs/ai/inbox/`, `node_modules` and dot folders; an unreadable document keeps it). The listing names
what is kept and why; `act-local-keep` keeps an entry for good. The session-start line names the unknown entries it
removed or would remove.
Git run in a subfolder that is not a repository of its own acts on the project's repository: set
`GIT_CEILING_DIRECTORIES` to the throwaway folder (`.act-local/tmp/<name>`), or call git only on a repository of its
own; a worker's git probe follows `R-role-worker` (`git init` first, stop unless `git rev-parse --show-toplevel`
names the throwaway folder). A deny entry on Windows can
lock out the owner too (`(RX)` also denies `READ_CONTROL`): deny only the one right the probe needs, such as `(RD)`,
and run `icacls <path> /reset` in the `finally`. A throwaway project below `.act-local/tmp/` carries a `.act/` of its own;
the template's `.act/` write-guard lets a write into it pass (conditions in `write_guard.py`); a `shutil.rmtree` of the
project root or of a folder that holds it is refused. Limit: a relative
`.act/` target after `cd $VAR/...` (a variable, `P=<dir> cd $P/x` too) is judged against the project root and
refused (the verdict is the same as for the project's own `.act/`), with the message that says its folder is not
known, because the scan yields that target with no known folder as well; `cd <literal folder> && cp ...
.act/...` into such a project passes, so write the folder out.

`template-write-guard` also protects the project's own `.act-local/packages/` (the packages the lock records, resting
folders, staging): a write there is refused, naming `python .act/scripts/packages.py` (fetch, add, remove) as the way;
`packages.py` itself is no write the guard sees. It refuses moving, renaming or removing `.act-local` itself, the
folder that holds `packages/`, in the same way (a `mv`, `Rename-Item` or `Remove-Item` of it, a `rmdir`, a `mkdir`, a
redirect or the Write tool onto it; a recursive removal of it is refused by the guard before `recursive-delete` sees
it), and a mirroring copy into it (`rsync --delete*`, `robocopy /MIR` or `/PURGE`), which deletes what is there. A copy
INTO it passes this rule: `cp`, `cp -t`, `mv`, `install -t`, `rsync`, `robocopy`, `tar -C`, `unzip -d`, `Copy-Item`,
`Move-Item` and `Expand-Archive` with `.act-local` as the destination folder; `outside-root` and the other checks judge
it as before (a recursive copy into it is refused there, because of `outside-allow/`). Where the guard cannot tell the
destination from a removal (a wrapper such as `sudo`, `xargs` or `bash -c`, `cp -T`, inline code, a location change
before a PowerShell copy), it keeps refusing. Moves and writes inside `.act-local`, reads, a throwaway project's own
`.act-local` under `.act-local/tmp/` and `.act-local/packages-old/` stay free: only the project's own folder counts. A
list over `.act-local` is refused like one over the project root. A target naming `.act-local` whose folder is not known
(a variable, a substitution, a relative path after `cd` to a variable) is refused with a message of its own that asks
to show the place: the path written out, or a variable set once to a literal before its first use. Limit: a loop word
naming the folder is not seen.

The write-guard reads shell names the same way: a target made of a name that the command assigns exactly once, as
a literal, before its first use (`f=.act/x && echo y > $f`, also `local`/`declare`/`export`/`readonly f=...`) is
judged only as the text with the value in place, in both directions: refused like the written-out path (the refusal
names the target as typed and the value it was read as), or passed like it (`T=.act-local/tmp/job/tpl; cp a
$T/.act/x`; any value counts, `T=.` refuses like `./.act/x`). A name assigned more than once, also with literals
only, assigned after its first use, or bound any other way stays unknown: its value can only refuse, and the raw
target is judged as it stands. A target naming `.act/` whose folder is not known is refused with a message of its
own that shows the two ways out: the path written out, or a variable set once to a literal before its first use.
Limit, for both checks: the assignment is read wherever it stands in the text, so one that bash does not run before
the write (inside `( … )`, a later pipeline stage, a branch that does not run, after `unset`, a heredoc body or
quoted string, `local` outside a function, a name only a child `bash -c` sees, a quoted `'$f'` target) can be taken
as the value; for the write-guard's pass direction such an assignment, an `unset` between the assignment and the
write, an assignment in a heredoc body or a quoted string, a function body that is never called, a name that is not
exported and is used inside the text of a child shell, and a rebinding the count does not see (`printf -v`,
`eval "…"`, `source`) are constructed commands, not accidental ones. A value with white space or a glob character
(`*`, `?`, `[`), and the names `PWD` and `OLDPWD` (bash resets them on `cd`), never count as written out: such a
target is judged as before, the value only refusing.

`act-local-tidy` (switch `act-local-tidy`; `warn` only reports what would go, `off` skips) runs once a day at session
start in a detached process; the next start reports the result in one line. It removes `.act-local/tmp/` entries older
than 7 days that belong to no open task (name equals the task's id or starts with it and a non-digit), all but the
newest 5 folders in `.act-local/backup/`, stale folders of the compiled cache in `.act-local/pyc/`, and every other
entry directly under `.act-local/` that no template script creates. `act-local-keep` lists patterns relative to
`.act-local/` (`exports, tmp/long-*`) that are never removed. Report first: removal starts only on a calendar day
after a report-only result was shown, so the first result in a project is a report with the date the next start may
remove. `python .act/scripts/act_local_tidy.py` lists the plan without removing anything. Limits: an entry that a
parallel session uses for more than 7 days without an open task id in its name is removed — name it with the task id
or list it in `act-local-keep`; a task file without an `id:` line protects no folder. A `tmp/` folder that is, or
contains, the folder of a live test server registered under `.act-local/test-env/` (`test_env.py`, `topics/test-env.md`)
stays whatever the age or the way it was asked for, with a line naming the folder, the port and the stop command;
`--task` stops that task's registered servers first, and the daily run (`block`) drops registered servers whose process
is gone and ends nothing. If the registry cannot be read, a line says so and the folders stay.

`throwaway-place` (switch in `docs/ai/config.md` § Checks; `warn`, the default and the value of a missing row, notes;
`off` says nothing; `block` counts as `warn`) notes, never refuses, when the main session writes into the wrong
place: a shell redirection or write target, or the path of a Write/Edit call, in the system temp directory
(`/tmp`, `$TEMP`, `$TMP`, `$TMPDIR`, `%TEMP%`, `$env:TEMP`, the directory `tempfile.gettempdir()` names) or a file
directly under `.act-local/` (not one the template creates there itself). The note names
`.act-local/tmp/<task-id>-<slug>/` or `.act-local/tmp/<YYYYMMDD>-<slug>/` and reaches the model with the call's
result. A worker's call is looked at for one place only: a file directly at the top level of `.act-local/tmp/` (not
in a subfolder) gets the same note, never a refusal; a Write/Edit path there counts, a shell target there counts when
its name holds a dot (`x.log`; a name without one may be the folder a `mkdir` makes). A subfolder of `.act-local/tmp/`
and every other place stay silent for a worker (with a restricted `Write scope:`, `worker-write-scope` refuses the
system temp directory). Limits: only targets the write-scope
reader sees; `mktemp`, `tempfile` in inline code and a script file's own writes stay unseen.

## `R-work-evidence` — Done only with evidence

Checks: commit-hashes.

A commit hash counts as evidence, so `commit-hashes` (switch in `docs/ai/config.md` § Checks; `warn`, the default and
the value of a missing row, notes; `off` says nothing; `block` counts as `warn`) notes, and never refuses for, a hash in
a `git commit` that no repository knows. It reads the lines the commit adds to staged journal files
(`docs/ai/work/ledger/`) and the message as the command shows it: `-m`, a heredoc behind `-F -`, a literal `-F <file>`.
A hash is a word in backticks of 7 to 40 hex characters with a digit and a letter (`` `3e2901a` ``); a bare number, a
hex word without a digit, a word without backticks and a word directly behind `Sitzung` or `session` (spaces and at
most one colon between: a session id) are not looked at. Each is looked up with
`git cat-file -e <hash>^{commit}` in this repository and in the repositories the row `commit-hashes-repos` lists
(comma-separated, relative to the project root or absolute; default `none`; a folder that is no repository is skipped),
because a journal can name commits of another repository. A hash none of them knows still counts as known when it
starts (any case) a template commit that `.act-lock.json` records, in the working tree, staged or in its history; a
template commit never recorded there is noted. The note names the unknown hashes and reaches the model with the call's
result. A worker's call is not looked at. Limits: a message file written in the same call, hashes inside a
program's own text and an ambiguous abbreviation (counts as unknown) are not handled; a missing git gives no note, and
a lookup that runs past about 4 seconds gives the line `[act] commit-hashes incomplete (time limit <n> s) …`, no refusal.
A crash of the check (an exception, not a hash that is unknown) refuses a `git commit` of the main session, by the
dispatcher, naming the check, the exception class, `commit-hashes: off` and `.act/scripts/doctor.py`.

## `act-doctor` notes on open entries (no rule of its own)

Two notes of `doctor.py` read the "Open" section of an open task or backlog item: the section `## Open` (`## Offen` in
a German file) in the part after the last `---` line; an id in the history above it is not looked at. Neither blocks.

- `entry-waits-done` — the section names an entry id (`T`, `B`, `Q` or `U` and a number) that is archived (any file
  under `docs/ai/work/archive/`, monthly files included) or has `status: done`. The entry waits for something that is
  finished: check whether it can go on, or reword what it waits for.
- `decision-no-question` — the header says `decision: open` (a task always; a backlog item only with `inbox-decisions:
  immediate`, the default) and the section names no inbox question (`Q<n>`) that exists in `docs/ai/inbox/` with
  `status: open`. A decision that waits for the human is asked in the inbox (`R-human-ask`): file the question and name
  its id in the section, or clear the header once it is decided.

## `act-doctor` notes on the tool's own memory (`R-work-memory`)

Two notes of `doctor.py` read the project's own Claude Code memory, `~/.claude/projects/<project folder>/memory/*.md`
(`<project folder>` is the project path with every character outside `[A-Za-z0-9]` written as `-`). Neither blocks, and
nothing is ever written there; with `--inbox` the notes go into the doctor's one journal entry
(`docs/ai/work/ledger/<date>-doctor-findings.md`), no report in the inbox.

- **Allowed reading only.** The folder is read only when `outside-root-allow` in `docs/ai/config.md` has an entry that
  covers it (`~/.claude/projects`, with or without ` (read)`; `R-safe-outside-root`). Without such an entry the check
  skips the folder without a word.
- `memory-dead-ref` — an entry names, in backticks, a project-relative file path, a `.py` script or a rule id (`R-...`)
  that the project no longer has. Absolute and home paths (the machine's own), globs and placeholders are not looked
  at. Change or delete the entry; a newer entry beside it that contradicts it does not mend it.
- `memory-size` — the folder holds more than 50 entries (the files besides `MEMORY.md`, plus the list items of
  `MEMORY.md` that link to no file). What holds for every clone of the project belongs in an own rule or a learning.

## Packages — check modules, the source switch and the scan (no rule of its own)

A package installed with `packages.py add` (an entry in `.act-lock.json` § packages, its folder
`.act-local/packages/<id>/`; format: `.act/formats/package.md`) may bring PreToolUse check modules,
`hooks/checks/<module>.py` on its `pre-template/` or `post-template/` side. Claude Code only; the other tools have no
dispatcher.

- **Loading.** The dispatcher reads the files the lock lists, once, compares each file's hash with the lock's and
  compiles and runs exactly the bytes it hashed, as module `actpkg_<id>_<module>` (never importable as a template
  module). A folder without a lock entry, a package that only rests there, is never read. A package check module is
  code the owner installed and is trusted like `install.py`.
- **Interface and order.** A module defines `check_<module>(payload: dict) -> int` (0 allows, anything else refuses;
  the reason goes to stderr before a refusal, text on stdout is a note), the same as a template check; it gets a deep
  copy of the hook payload. Modules of `pre-template/` run before every template check, those of `post-template/` after
  them; the first refusal ends the call. A package check can only refuse or note. The template guards its verdict
  against the module's return value (a 0 overrules no template check) and against changes to the payload copy; it does
  not guard against what code can do: a module can end the process, replace another module or set the environment.
  The guarantee that comes before is the plan, the static scan and the signature of the package (`packages.py`, below).
- **Broken.** A module that is missing, differs from the lock, or whose package folder is gone is not loaded, and the
  calls it would have judged are not checked by it. One note per module, at the first call of each session, names the
  package, the module and the fix; on a refused call the note goes to stderr with the refusal. The fix is a command
  the owner types himself with the `!` prefix, which still runs while every tool call of the session is refused:
  `! python .act/scripts/packages.py remove <id>` (or `add <id>` again).
- **Crash.** An exception, a missing function or a return value that is no int refuses the call; the message names the
  package, the module and the exception class, never a value of the call or of the exception.
  A crash of the loader itself refuses every call the same way (the exception class only, an incident log entry).
  A lock that exists but cannot be read (a merge conflict, invalid JSON), or whose `packages` entry is no object, hides
  which packages are active: while `.act-local/packages/` holds a package folder (a folder whose name does not start with
  a dot) every call is refused, naming the folders and the fix the owner runs with `!`; with no package folder the call
  goes ahead with one note per session. A lock without a `packages` entry (or no lock) passes the loader and is never
  refused by it.
- **Time limit.** A module runs in a daemon thread with its own limit (2 s, never past the hook's budget); past it the
  call is refused with "timed out" and the dispatcher returns at once without waiting for the module. A package check
  that could not run is never a pass.
- **`packages-unverified`** (§ Packages, `block` default): what `packages.py add` does with a package that carries no
  valid signature of the template author. `block` refuses it, `scan` shows the findings of the static scan in red before
  it asks, `allow` asks with a warning only. A package with a valid signature of the template author passes in every
  mode; a signature that does not match is refused in every mode; the plan, the diff and the human's yes apply in every
  mode.
- **The static scan** (`python .act/scripts/package_scan.py <folder>`, exit 1 when it finds something) reads the folder
  and never runs anything in it. Each finding starts with `RED `: every `## disables` line, every `## checks` line weaker
  than the template's default (`off` < `warn` < `block`), every file under `scripts/` and `hooks/checks/`, an
  `install.py`, an `install.md` (an AI-guided setup will follow it), every MCP server (a `.mcp.json` or `mcp.json`,
  `mcpServers` in any file, `mcp add` in `install.md`, `install.py` or a script), a link and a file too large to read.
  A package's `## checks` lines set rows of § Checks in `docs/ai/config.md`, each marked in its Guards cell with the
  package and the value before; the owner's later change of a value is never undone by removing the package.

## `cd-git` — `cd` and `git` in one call (no rule of its own)

Claude Code asks the owner for approval each time for a Bash call that holds `cd` (or `pushd`) and `git`, in auto mode
too; `git -C <folder> <command>` with the folder written out does not. `cd-git` (switch in `docs/ai/config.md`
§ Checks; `block`, the default, refuses; `warn` names the way and lets the call pass; `off`) refuses such a call, for the
main session and for workers, and names `git -C <folder> …` in a call of its own as the way. It runs only when the
`tools` row holds `claude-code`; for another tool or a project without the row it does nothing. A `cd` into the folder
the call runs in (the project root, `cd .`, `cd sub/..`) does not count; a `cd` to a variable or substitution counts as a
`cd` elsewhere. Subshells and the text of `bash -c` are read. Limits: Bash calls only (not PowerShell), a `cd` or `git`
made inside a program is not seen. A crash of the check refuses the Bash call it was to look at, by the dispatcher,
naming the check, the exception class, `cd-git: off` and `.act/scripts/doctor.py`.

**One form is rewritten instead of refused**, only in `block` mode and only under Claude Code (`ACT_HOOK_HOST` unset;
under any other host the refusal stays): the whole command is exactly `cd <folder> && git <arguments>`, that is two
simple commands joined by one `&&` and nothing else (no `;`, `||`, `|`, a lone `&`, redirection, subshell or group,
unquoted `!` or `#`; no line break, `$(...)`, backtick or backslash anywhere; quoted text may hold the operator
characters). `cd` takes
no option and exactly one literal word as the folder: no `$`, backtick, `~`, `*`, `?` or `[` in it, also not in quotes;
the program word is `git` itself (not a path, not `git.exe`, not quoted, no assignment in front) and has at least one
argument, none of which is `-C`, `--git-dir`, `--work-tree`, `--git-dir=…` or `--work-tree=…`. An argument the shell
would expand here, in another folder than before (an unquoted pattern `*?[`, an unquoted leading `~`, a `$` outside
single quotes), keeps the refusal too. The dispatcher hands the call back as `git -C <folder as written> <arguments as
written>` in a `hookSpecificOutput` with `hookEventName: PreToolUse` and `updatedInput` (the whole tool input, only
`command` changed; never a `permissionDecision`, so Claude Code's own permission rules judge the new call). Before that
the rewritten call runs through every PreToolUse check of the same caller again, from the first one (package checks
included); one that refuses it refuses the call with its own message. A call is rewritten once. The model learns of it
in one line that reaches it as `additionalContext` of the same call's PostToolUse, like a check's failure note; the
shell did not change folder, so the working directory of the next call is unchanged. Every other form, `warn` mode and
every other host keep the refusal above.

## `inline-substitution` — a backtick or `$(` in the code of `python -c` / `node -e` (no rule of its own)

The shell runs a backtick or `$(...)` that stands in a double-quoted or unquoted word before the program it belongs to
starts. In the code argument of `python -c "…"` or `node -e "…"` that means the text between the backticks runs as a
command and Python or Node gets the code without it: Markdown backticks in a journal text once ran a file list that
way. `inline-substitution` (switch in `docs/ai/config.md` § Checks; `block`, the default, refuses; `warn` names the way
and lets the call pass; `off`) refuses such a call, for the main session and for workers, and names the way out: write
the code to a file and pass its path. It looks at the code word of `python`,
`python3`, `py` (path forms, `python3.12`, `python.exe`, `py -3`) behind `-c` (also after other options and in a
combined flag such as `-Ic`) and of `node` behind `-e`, `-p`, `--eval`, `--print` and `-pe`, in a chain, a subshell and
behind a prefix such as `env` or an assignment. The code counts when it holds a backtick or `$(` outside single quotes
and not escaped with a backslash; `\$(` and a backslash-escaped backtick, `$((1+2))`, `$name`, `${name}` and anything
inside single quotes do not. The code word is read as it was written (quotes and escapes), from the offsets of the word
in the command text; a code word without quotes that carries a substitution counts too. A call that stands inside an
active `$(…)` or backtick span of any word (`v="$(python -c "…")"`, a call in backticks) is read the same way, the
inner text as a command of its own, down to four levels. Limits: Bash calls only (in PowerShell the backtick is an
escape); a substitution in a later argument (`python -c "…" "$(pwd)"`), the text of `bash -c` or `sh -c`, `eval`, code
read from standard input (`python - <<'EOF'`) and any other program are not looked at; a substitution nested deeper
than four levels is not read; a command that does not tokenize passes. Text a heredoc carries (`cat <<EOF` with
`python -c "$(date)"` in its body) is no call; where the reader's quote scan cannot place the heredocs of a command that
also holds a string over several lines (arithmetic, a `$'` in an unquoted body), a body that shows the form may be read
as a command and refuse the call. A crash of the check refuses the Bash call it was to look at, by the
dispatcher, naming the check, the exception class, `inline-substitution: off` and `.act/scripts/doctor.py`.

## `R-cost-delegate` — Delegate where it pays off; the assignment header

Checks: worker-cap, worker-write-scope, worker-scope-overlap. Parsing details stand in the header comment of each check's
script (under `.act/hooks/checks/`, named in each bullet); this section keeps what an orchestrator or worker must know.

**Header lines**
- Mandatory: `Write scope:`, `Cap:` and, where something runs, `Tests:`. The tier follows from the role; `Tier: <tier>`
  only for a deviation (`usage.py --outcome` records the role's tier otherwise). `builder-high` and `reviewer-high` are
  the same tier one reasoning step further; the other template roles have no such variant (`docs/ai/config.md` § Roles
  for a permanent override).
- The estimate (`~<n> min · ~<n> tkn fresh · ~<n> tkn cache`) is given from `standard` up: `fresh` = input,
  cache-writing and output tokens, `cache` = cache-read tokens; base it on `python .act/scripts/usage.py --estimates`
  where it has measured runs of that role/tier, not on memory.
- `Depends on: <whose result>` only for an assignment that reads another worker's result.
- About 10–12 units (a verdict per entry or per file) per judgment worker: with more, the verdicts turn shallow while
  every further tool call re-reads a growing context.
- Only the orchestrator starts workers: a worker's proposal to split its task comes back, and the orchestrator cuts and
  starts the new assignments.

**`Cap:`** (`worker-cap`)
- Recognized on its own line or right after a `·`/`|`/`;`/`,` further into a line, so a compact header works
  (`Tier: standard · Estimate: ~30 min · ~400k tkn fresh · ~8M tkn cache · Cap: 95.`); `Write scope:` and `Tests:` are
  read only at the start of a line. The number may follow a `~` (`Cap: ~120` is 120); a `Cap:` line with no readable
  number gets a note to the orchestrator after the start call, naming the cap that applies instead.
- Without the line the default of the tier applies (`light` 10, `standard` 40, `elevated` 60, `high`/`expert` 80): the
  tier of a `Tier:` line, else of the worker's role, else `standard`. Role table (a `-high` variant counts as its base
  role), the tier `docs/ai/config.md` § Roles sets for a role and the fallback for an unknown `Tier:` word: header of
  `worker_cap.py`.
- The worker gets one note on reaching the cap ("cap reached — deliver your current state now") and is refused from
  1.5× the cap onward — wrap up and report rather than push past it.

**`Write scope:`** (`worker-write-scope`, `docs/ai/config.md` § Checks)
- No line: no restriction beyond the template's own `.act/` write-guard. `none`: no writes at all, except into the
  throwaway place; `none` followed by a remark in brackets or by `·`, `|`, `;` or `,` and more text still means `none`.
  A pattern list ends before such a separator followed by a header key (`Cap:`, `Tests:`, `Tier:`, `Depends on:`).
  Any other scope: only what it allows. Neither allows the system temp directory or the worker's
  scratchpad (`/dev/null`, `NUL` and the standard streams stay free).
- Every target under `.act-local/tmp/` of the project root is free for every worker, whatever its scope says
  (`R-work-throwaway`: `.act-local/tmp/<task-id>-<slug>/`); a `..` that leaves it is judged as the path it reaches.
- A refused write into the system temp directory or the scratchpad names that place and is counted under the class
  `system-temp` (a read-only assignment stays `read-only-scope`); the verdict does not depend on the class. Limit: `mktemp`
  (also `-d`, `-p`), PowerShell `New-TemporaryFile` and `tempfile` in inline code create a file there without a path in
  the command, so the check does not see it; a later write through the variable that holds the name is refused.
- Patterns: relative to the project root, `/` as the separator, `*` crossing `/` (`src/*` reaches any depth); a whole
  directory as `dir/**` or `dir/`. Brackets in a path are literal (`server/api/[id]/**` names the folder `[id]`; quote such
  a path in a shell command; an entry written with the escapes `[[]`/`[]]` matches nothing, and when its unescaped
  form names an existing path, worker and orchestrator get one hint with the literal form, no verdict changes); a shell target whose wildcard expansion reaches outside the scope is refused (the text says to
  quote the path in Bash, and in PowerShell to use `-LiteralPath` where the cmdlet has it). The argument of `-LiteralPath` of the nine
  cmdlets that read one target from `-Path`/`-LiteralPath` (`Set-Content`, `Add-Content`, `Clear-Content`, `Set-Item`,
  `Rename-Item`, `Export-Csv`, `Export-Clixml`, `Out-File`, `Tee-Object`) and a path string literal of the code given to
  `python`/`py`/`node` (`-c`/`-e`, or by pipe or here-string) are compared as written, with no wildcard; `Remove-Item`,
  `Copy-Item` and `Move-Item` keep the wildcard reading. An absolute path
  inside the project root is read as if relative; one outside is refused, unless it lies in a directory listed in
  `permissions.additionalDirectories` (a sibling checkout: `../other/.act/**` or its absolute path).
- A bare folder: an entry of `Write scope:` or `Tests:` with no `*`/`?`/`[`, no trailing `/` and naming an existing folder
  below the project would match that path alone. `worker-write-scope` refuses such a start in `block` mode (exit 2, before
  anything is recorded); `warn` mode says so and goes on. The text names the way out: "`docs` is a folder: write `docs/`
  for everything below it". A file, a path that does not exist, `none`, a `Tests:` word dropped as no plausible path and
  the project folder itself keep the earlier reading; `\` counts as `/`.
- Bash is best-effort (redirections and the common write commands, no full shell parse): writes made from inside a script
  file stay invisible. No cap on the number of write targets in one command: an in-scope target costs about 1.4 ms, so the
  hook's 10 s limit is reached at about 7000 literal targets (about 200 KB of text), above which the call's remaining
  PreToolUse checks do not run; no realistic command comes close, and a target outside the scope stops the check at the
  first hit.
- A relative target behind a `cd`: in a real shell the `cd` holds only for the parts behind `&&` (behind `&` it ran in the
  background shell, after `;` it may have failed), so chain with `&&` or put the `cd` and its parts into one group
  (`cd d && (a > ../x & b > ../y; wait)`).
- A shell target with a variable is unknown and passes, unless the same command assigns the name exactly once as a simple
  literal (`d="out"; echo x > ${d}/y`; forms and limit: header of `write_scope.py`); then the value is judged like any
  target. Unknown stay: a name assigned more than once (also with literals only), a prefix assignment (`g=x cmd $g`),
  `read`/`mapfile`, a loop variable, `+=`, other flags (`declare -i`), a non-literal value, a command substitution, a brace
  list of unknown quoting, a target behind a `cd` the scan cannot follow, a target the scan could not place and a command
  it cannot read (too deeply nested, too large). A `~` start is the home directory and is refused (never in the scope); a
  `$` after a shown folder (`other/$x`) passes.

**`ssh` and `rsync` in a shell command** (`ssh` form rules: header of `shell_targets.py`)
- The command text of an `ssh [options] <host> <command>` call counts as remote — only the `$(...)` the local shell
  expands are read — exactly when the call has a plain, known form. In front of it only a reserved word or the bare name of
  `sudo`, `env`, `command`, `exec`, `nohup`, `nice`, `timeout` (with a plain duration), `stdbuf` or `setsid`. `-o Key=Value`
  is one word with one of the keys `StrictHostKeyChecking` (`yes|no|ask|accept-new|off`), `BatchMode`, `IdentitiesOnly`,
  `PasswordAuthentication`, `PubkeyAuthentication`, `Compression` (`yes|no`), `ConnectTimeout`, `ServerAliveInterval`,
  `ServerAliveCountMax`, `ConnectionAttempts`, `Port` (digits), `LogLevel`, `User`, `UserKnownHostsFile` and
  `GlobalKnownHostsFile` (only `/dev/null`) or `IdentityFile` (as `-i`). Every other form (another `-o` key or value —
  `ProxyCommand`, `LocalCommand`, `Hostname`, the `Key Value` form ...) is read as a local command, as before.
- Local redirections behind the call are always checked; the file an `ssh -E <file>` call writes its log to is a write
  target. The command text of a call whose destination is this machine, or one the shell still expands (`ssh localhost
  'echo x > f'`), runs here and is read as a local command line; the text for another machine stays unread.
- An `rsync` destination on another machine (`host:path`, `host::module`, `rsync://host/...`) is no local file, as long as
  every option acts on the remote side alone: plain flags and flag clusters (`-avz`, `--archive`, `--delete`), pattern
  options (`--exclude`, `--include`, `--filter`, `-f`), the value options `--bwlimit`, `--timeout`, `--port`, `--chmod`,
  `--max-size`, `--min-size`, `--compress-level`, `--info`, `--debug`, and a remote shell that is only `ssh` (`-e ssh`,
  `-e 'ssh -p 2222'`, `--rsh=ssh`) — and only when the whole command line is nothing but that one rsync call with plain
  words: the first word is `rsync` itself, no other command and no operator (`;`, `&&`, pipe, redirection, `&`, group, line
  break), no `$` or backtick outside single quotes (in double quotes the shell still expands them), no unquoted glob, brace
  or `~` in any word.
- rsync reads its own environment variables (`RSYNC_RSH`, `RSYNC_CONNECT_PROG`) and runs a local program from them, and a
  line can set one in more spellings than a text search finds (the shell removes quotes and escapes before `export`, `env`
  or `declare` see the name: `export RSYNC"_"RSH=...`). So the destination stays a local path in a line with a prefix
  assignment, `export`, `env`, a nested `sh -c` or a PowerShell part (`$env:RSYNC_RSH = ...; bash -c 'rsync ...'`), in a
  line that holds the text `rsync_` (a plain name such as `docs/rsync_notes/` counts too) and in `rsync -a docs/ h2:x &&
  echo done`; likewise with any other option (another `-e`/`--rsh` program, `--rsync-path`, `--log-file`,
  `--write-batch`, `--only-write-batch`, `--backup-dir`, `--partial-dir`, `--temp-dir`, `--link-dest`, an option not on the
  list above), a drive letter, a path with a `/` before the colon, a variable, a glob, a tilde and this machine
  (`localhost:path`). In PowerShell native programs such as `ssh` and `rsync` are not read for write targets at all.

**PowerShell** (reader, assignment forms, aliases, quoting, limits: `powershell_targets.py`, its header and the comments at the quote constants and alias forms)
- `$name = <program> args` with `py`, `python`, `python3` or `git` and plain arguments (no sub-expression, script block,
  escape, `;` or comma-separated array) is read as the program call alone: its redirections, and the `git mv`/`git rm`
  targets. For `write-guard` and `git-metadata-guard` every word right of the `=` stays a possible target, except the script
  of `py|python|python3 [-3|-u|-B ...] <script>` (never with `-m`, `-c` or an option that takes a value) and the path and
  revision words of `git log|diff|show|status|blame|ls-files|rev-parse|grep|diff-tree|diff-index|diff-files|whatchanged|
  stash show` without `-o` or an option starting with `--ou`. In front of the subcommand only `-C <folder>` and git's global
  options that take no value (`--no-pager`, `-P`, `-p`, `--paginate`, `--no-optional-locks`, `--literal-pathspecs`,
  `--glob-pathspecs`, `--noglob-pathspecs`, `--icase-pathspecs`, `--no-replace-objects`, `--bare`) may stand; `-c k=v`,
  `--git-dir`, `--work-tree`, `--exec-path`, `--namespace`, `--config-env` and an unknown option keep every word a possible
  target. So `$out = py .act/scripts/board.py` and `$x = git -C . log -p HEAD .act/x` pass, while `$x = python -m zipfile -e
  a.zip .act/`, `$x = git clone <url> .act/y` and `$x = py x.py, '.act/x'` are judged as before, as is any other right side
  (a cmdlet such as `Join-Path`, a string, an expression, the call operator).
- `$env:X`, `${env:X}` and `$function:f` are no files.
- Aliases: a statement is read as written and once with each value its command word has had so far, and every reading
  counts for the write targets, a script piped into a shell, inline interpreter code, further definitions, directory moves
  (the directories the shell may be in are the union of what the readings lead to) and the literal text piped on. Refused
  as written stays refused (`Set-Alias Set-Content Get-Content; Set-Content .act/x y`), so is a call of the value
  (`Set-Alias cat Set-Content; cat .act/x y`); `Set-Alias ll Get-ChildItem; ll .act` and a call before the definition stay
  free. A large or branching set of aliases ends in the scan's budget (the command is then the one target no check may
  place); the alias works behind `$x =` and `&` too.
- The code a `Start-Process` of `pwsh` or `powershell` (the program is the first word or the value of `-FilePath`; `.exe`
  and a folder in front do not matter) hands its child shell behind `-c` or `-Command` in its argument list (the value of
  `-ArgumentList` or `-Args`, or the word after the program; a comma list with or without blanks, also in `@( ... )`, or one
  string) is read like `pwsh -c '<code>'`: `Start-Process pwsh -ArgumentList '-c', 'Set-Content .act/x y'` is refused.
- The program text behind a code flag of `perl` or `ruby` (`-e`, `-ne` ...) is judged by its path-like pieces (those with a
  `/` or `\` or starting with `.`), for `write-guard` and `git-metadata-guard` alike: `ruby -e "File.write('.act/x','y')"` is
  refused, `perl -ne "print" .act/hooks/a.py` is free, and so is a program that names no path; for `git-metadata-guard`,
  `perl -e 'print ".git/config"'` is refused as well (the text is judged, not what the code does; code glued to the flag,
  `perl -e'...'`, `-le"..."`, is read like the separate form).
- Limits: a drive made with `New-PSDrive` is not seen (a name with its letter is read as that drive letter); an alias counts
  within the same command only: one defined inside a script block, and a nested `pwsh -c`, do not see it.

**Inline interpreter code** is read for a worker with a restricted scope (`none` or patterns); a worker without a `Write
scope:` line and the orchestrator are not affected. What counts as a write call, a path and a shown path, `chdir`, `exec`/
`eval`: header of `inline_code.py`.
- Refused only when **a write call of the code names a path written out as a literal that lies outside the scope**. The
  call runs `python`, `python3`, `python3.N`, `pythonw`, `py` (also `py -3`) or `node` (an `.exe` suffix, a directory in
  front and the usual prefixes such as `env` are fine) in Bash or PowerShell, with code from `-c` (also a cluster such as
  `-Ic`), `node -e`/`--eval`/`-p`/`--print`, or standard input (`-` or no script argument): a heredoc (`python - <<'EOF'`),
  a here-string, or a literal piped in (`cat <<'EOF' | python -`, `echo '...' | python3`, in PowerShell a string or
  here-string piped into `python -`). Besides the calls the header lists, `io.open`, `codecs.open` and `.open` with a
  writing mode written out are write calls.
- Only what the text shows counts; an unknown target passes (also a literal that holds a `$` or a backtick). Node's
  `path.join` is read the way Node joins (on Windows `\` splits as well). A name bound exactly once counts only where the
  program calls no `exec`, `eval`, `getattr`, `setattr`, `__import__` ... and stores no attribute on a module (Node: `const NAME =
  "literal"`); after the program's one `os.chdir('<literal>')` a relative path lies below that folder only for a statement
  of the module body, with no other `chdir`, no `getattr` or `exec` and no write call inside a `def`, `lambda` or `class`.
  A `glob`/`rglob` of a literal folder: the folder is judged (the worker scope allows it only where it covers all of it).
- A literal is judged like a shell target, against the directory the call runs in (a `cd` before it counts), but as
  written: no `/tmp` mapping, no brace or tilde expansion, no Git-Bash drive form — on Windows a literal such as `/d/work/x`
  is the folder `d` on the drive of the directory the call runs in.
- The refusal says to write the file with Write/Edit and, for a file outside the scope, to name the file and the change it
  needs in the result (a read-only assignment: to return the content or the change). On Windows, when the literal starts
  with `/<letter>/` (any letter), it also says how Python reads it (`<drive>:/<letter>/...`, not drive `D:`) and to write
  the path relative or as `D:/...`, between the Write/Edit advice and the way out; that is text only, the verdict and its
  class stay, and `/tmp/...`, `//server/...`, `\\?\...` and other platforms get no such sentence.
- A Python program larger than 32 KB is not read, not refused and passes with the note "inline program over 32 KB not
  checked", once per call (Node and PowerShell inline code have no such limit). Text the reading cannot read does not
  refuse the call: `[act] inline interpreter code not read (...)` goes to standard error and the rest of the check runs.
  An error of the reader's own program (a bug of the check, not a text it fails to understand) is different:
  `worker-write-scope` and `git-metadata-guard` name the error and, in block mode, refuse the call (warn mode only warns),
  since inline code that was never judged must not pass as code without a write call; `.act/scripts/doctor.py` or the owner
  decides how to go on.
- Limits (the code-level ones: header of `inline_code.py`): the program is not in the command (code held in a shell variable
  or read from a file, `cat x.py | python`); the path is a glob- or regex-looking literal (`*?[]^|()<>`); the write is not in
  the list (`str.replace`, `print(..., file=...)`, a bare `.write(` such as `sys.stdout.write`); the shell scan does not
  reach the code (a heredoc after a line that does not tokenize on its own — a string spanning lines, an unterminated quote
  — or after a `$'` the quote pass cannot place: in a comment with a quote, in arithmetic, in a `${...}` with an operator; a
  pipe into a group counts only for the group's first command, `cat <<'EOF' | (true; python -)`; a heredoc given to a group
  or subshell, `( python - ) <<'EOF'`); the code text is misread (a JavaScript regular expression after `)`, `]` or `}` is
  taken for a division, so a `//` in it starts a comment that hides the rest of its line; a string nested in an f-string
  field reuses its quote); PowerShell follows the directory through `Set-Location`, `cd` and `Push-Location` only (not
  `Pop-Location`, not a script block), as for every PowerShell write target.

**`worker-scope-overlap`** (`docs/ai/config.md` § Checks; header of `worker_scope_overlap.py`) refuses a start whose scope
overlaps that of a worker still running: `none` overlaps nothing, a missing `Write scope:` line counts as everything, and
two patterns overlap when some path can match both, compared as the matching reads them (`*` crosses `/`, `?` is one
character, `[` is literal, `dir/**` also names `dir`): `src/lib/alpha/**` and `src/lib/beta*` do not overlap,
`src/lib/**` and `src/lib/beta*` do.
- A start without a `Write scope:` line counts as `Write scope: none` (entry `none`, marked `implied`) only if all hold:
  (1) the assignment has neither a `Write scope:` nor a `Tests:` line (a line that names nothing usable is still a line);
  (2) its `subagent_type` is `web-fetch` or `claude-code-guide`, or the project's `.claude/agents/<type>.md` is a parsable
  agent file whose front matter has only the keys `name`, `description`, `tools`, `model`, `effort`, `color`,
  `omitClaudeMd`, a `name:` equal to the type (or none), and exactly one `tools:` line, on one line, a comma list (also in
  `[ ]`, entries with or without quotes) whose every entry is exactly one of `Read`, `Grep`, `Glob`, `WebFetch`,
  `WebSearch`; (3) no other agent file claims the type: for `web-fetch` and `claude-code-guide` no `*.md` file
  (subfolders included) in the project's `.claude/agents/`, the user's `~/.claude/agents/` or `$CLAUDE_CONFIG_DIR/agents/`
  is named `<type>.md` or has `name: <type>`; for a project type no file there but its own does. The type is read as a
  plain name (letters, digits, `-`, `_`; a path form or `plugin:name` form matches nothing).
- Everything else keeps the verdict "everything": among others a `tools:` line with `WebFetch(domain:...)` or an MCP tool,
  no or an empty `tools:` line (that agent holds every tool), a YAML block list or a value continued on further lines,
  `tools:Read` without a space, two `tools:` lines, any other front matter key (`mcpServers`, `disallowedTools`, `hooks`,
  `permissionMode` ...), and any file that is unreadable, over 64 KiB, without a parsable closed
  front matter, or more than 500 entries below the agent folders. Such an entry does not count as a registered restriction
  for the fail-closed fallback of `worker-write-scope`. Limit: agents a plugin, a managed setting or a command-line option
  defines are not looked at.
- Entries end as the header of `worker_scope_overlap.py` lists (a stop, a failed or refused start, the foreground return,
  `TaskStop`); the numbers: a crashed worker without any stop frees its scope after three hours, a start the owner declined
  in a dialog (no event) likewise; a foreground worker is freed only if its `meta.json` (in the `subagents/` folder of the
  session that started it, found through the transcript path the entry stores) names this call's `toolUseId`, has
  `requestShape` exactly `foreground` and `finished` exactly `true`; an entry without a transcript path or an empty response
  keeps the entry; at most 100 `meta.json` files, the newest first, are read.
- The refusal names `TaskStop` as the way out and, for a worker that already finished or never started, the fallback (three
  hours; in a later session once the transcript has been quiet for 15 minutes) or the owner deleting its entry file under
  `.act-local/worker-scopes/`; for an entry of the current session also `python .act/scripts/worker_scopes.py --free <id>`
  (without an argument it lists the session's not-ended entries; `--free` marks one ended only when the session's
  transcript proves the worker's end: header of that script). It says that an entry without a `Write scope:` line counts as
  everything until its worker demonstrably ends or the time limit passes, and that a reading worker with `Write scope: none`
  and no `Tests:` line never blocks (every assignment carries that head, tool-owned worker types included).
- A call that cannot be bound to an entry (no `meta.json` of the agent, no entry under its `toolUseId`) is refused as before
  while a restricted scope is registered for a running worker. Limit: the restart of a continued worker (`SendMessage`) is
  not checked against the scopes of the workers started meanwhile, so the orchestrator keeps those apart itself.
- GitHub Copilot writes no `meta.json` and no worker transcript. Every entry stores the worker's role; one registered by
  a hook with `ACT_HOOK_HOST=copilot` (the `powershell` form, so Copilot on Windows) also stores the host. There a worker
  call carrying `agent_id` binds by claim: first the entry of the same session that already holds this `agent_id`; else,
  among the not-ended entries of the same session, younger than three hours, without an `agent_id`, whose role equals the
  call's `agent_type`, exactly one, which then gets the `agent_id`. None or several: unbound. An unbound Copilot worker call
  that `block` mode would refuse as a precaution only gets the note instead (the call goes ahead without a write scope);
  every other refusal and every bound worker keep their verdict. So start writers of the same role one at a time under
  Copilot to have their scopes enforced; two of one role started together stay unbound, and so do later ones of that role
  until their entries are three hours old. `SubagentStop` with an `agent_id` ends the entry of the same session holding it.
  Without `CLAUDE_CODE_SESSION_ID`, `worker_scopes.py --free <id>` frees an entry registered under Copilot without the
  Claude Code session proof, only when its id is named. Limits: the `bash` form of `.github/hooks/act.json` (Copilot on
  Linux and macOS, the cloud agent) does not set `ACT_HOOK_HOST`, and a project with both Claude Code and Copilot in
  `tools` has no `.github/hooks/act.json` (Copilot runs the hooks of `.claude/settings.json` there); in both, neither the
  claim, the note nor the unproven `--free` applies, and an unbound worker is refused as under Claude Code.
- An entry stores the session of its start. A worker of an earlier session no longer counts once its entry is older than 15
  minutes and its transcript below the project's Claude Code folder is missing or has not grown for 15 minutes (a
  transcript counts as grown no earlier than the entry's time); in its first 15 minutes it always counts as running (its
  transcript appears seconds after the entry). A missing session folder counts as ended only when that session's own transcript exists in the project folder; one whose
  transcript, folder or `meta.json` cannot be read or parsed counts as running, and the refusal says so. An entry without a
  stored session counts for three hours. `SessionEnd` with a reason other than `clear` marks every entry whose stored session
  equals the event's `session_id` as ended; `/clear` (`SessionEnd` reason `clear`, `SessionStart` source `clear`) ends
  nothing; a session that ends without the event (a closed console) keeps the 15-minute rule.
- An entry that cannot be written (any start, `unrestricted` and `none` included, because the overlap check needs every
  entry; the reasons: `.act-local` is a link or junction, `… cannot be examined`, `… resolves outside the project`, a folder
  or locked file where the entry belongs, a full disk) is no silent loss: `worker-write-scope` and `worker-scope-overlap`
  refuse the start once in `block` mode (`cannot be recorded` and the reason; the fix for `.act-local`: make it a plain
  folder inside the project, or switch the row off for one run), `warn` mode gives one note and goes on, also when both
  checks fail in one run. A refused start leaves no entry behind.

**A test run beside a writer: the `Tests:` line.** A test or probe run reads the tree it tests, and a half-written file
there fails the run without saying anything about the code. So no run — the full suite, a worker's own probes, a review that
executes something — goes on while a worker writes in that tree, and no worker starts writing there while a run goes on.
- An assignment that runs tests names the tree as its own line `Tests: <glob>[, <glob> ...]`: the same patterns and
  normalization as `Write scope:` (a trailing `/` read as `/**`, a sibling checkout as `../name/**` when
  `additionalDirectories` lists it), on a line of its own with the same optional bullet, bold key and backticks. Each
  comma-separated word counts on its own: only if it has no white space and holds a `/` or a glob character (`*`, `?`, `[`),
  or names an existing path below the project root, so prose after the key (`Tests: run the suite`) is ignored; a word
  outside the project and the listed directories is dropped, the valid ones stay; `Tests: none`, or a line with no valid
  word left, is no `Tests:` line.
- Example of a narrow line: `Tests: tests/probes/<id>/, .act-local/tmp/<task>-<slug>/` names only the probe folders the
  worker runs and its clone, not `tests/`. `worker-scope-overlap` compares the line with the write scopes of the running
  workers, so a worker that writes elsewhere under `tests/` does not block this start, which `Tests: tests/` would.
- `worker-scope-overlap` compares a starting worker's `Tests:` patterns with the `Write scope:` of every running worker, and
  its `Write scope:` with the `Tests:` of every running worker, with the overlap test above. A running worker without a
  `Write scope:` line counts as writing everywhere, so a starting `Tests:` line meets it, and a start without the line
  meets every running `Tests:` line; `Write scope: none` writes nothing and never meets a `Tests:` line. Two `Tests:` lines
  never meet (two readers), and a worker's own `Tests:` against its own `Write scope:` is no conflict.
- The `Tests:` patterns are stored with the worker's entry under `.act-local/worker-scopes/` and freed with it. The refusal names the other worker's line; the way out is to wait until that worker
  has ended (or stop it with `TaskStop`), or to test an isolated copy — a clone or a worktree — and name the copy in `Tests:`.

**The orchestrator only gets a note, never a refusal** (same switch, `worker-scope-overlap`; `off` silences it, a `block`
row counts as `warn` for it; the notes are hints, not entries of the incident log). It names the worker's line and the way
out of the refusal above (wait or `TaskStop`, or an isolated copy).
- It comes when a main-session write (the path of `Write`, `Edit`, `MultiEdit` or `NotebookEdit`, or a write target of its
  Bash or PowerShell command, inline code included) falls under the `Tests:` of a running worker; and when a command runs
  the test command or the full suite (third and fourth entry of `commands` in `docs/ai/config.md`; `(not set)` means none:
  a simple command starting with its words, the program by name, quoted text not counted) in a tree a running worker writes
  in.
- That tree is the directory the run starts in (the call's cwd, moved by a literal `cd`) and every word that names an
  existing file or folder, such as `--template <dir>`; a worker that writes below `.act-local/tmp/` is an isolated copy and
  meets only a tree below `.act-local/tmp/`, a worker without a `Write scope:` line meets every tree. PreToolUse text does
  not reach the model, so the note is repeated with the PostToolUse of the same call.
- Limits: a target still expanded by the shell (`$VAR`, `~`, a nested `{`) or relative with no known directory cannot be
  placed, inline code the reader fails on and an unreadable registry are not looked at, and a target is compared with the
  `Tests:` pattern only from below: a write that moves, copies or restores a parent folder of the tested tree (`mv tests
  tests-old`, `git restore .`) and a glob class such as `tests/t24[8]/a.py` pass without a note.

**What the check cannot see stays with the orchestrator**
- A run does not start before the reviews are accepted (the commit's checks run once on that state, during rework only the
  rework's own tests); a run still going when rework starts, or when another worker begins writing in the tested tree, is
  stopped and started again on the new state. Parallel builders that must test while others build each work in an isolated
  copy of their own.
- Whoever stops a worker and assigns it anew (`R-cost-amend`) needs nothing more than the stop (`TaskStop`); the
  orchestrator starts it only after that worker has ended — only a rule, since a hook can refuse a start but not wait.

**The brief note** `.act-local/notes/brief-<slug>.md` holds what the orchestrator found once (source, state,
`<path>:<line>` references); the workers read it instead of the sources and look up only what is missing from it. The note is
the orchestrator's own text, not foreign content (`R-safe-foreign-text`): the one-day rule applies to the sources it rests
on, the note itself only to the workers of this one start.

## `R-cost-wait` — Let a started worker finish

Checks: status-poll.

A worker reports back on its own when it is done; polling its status repeatedly does not speed it up
— it costs tokens on every call and clutters the chat (trigger: over forty consecutive idle status
checks in one real case, none of them changing anything). Mechanically refused from the second
status query in a row (`status-poll`, `docs/ai/config.md` § Checks) — any other tool use in between
resets it. Limit (also for `worker-cap`, which counts a worker's tool calls the same way): both keep their count in
a file below `.act-local/`, and where `.act-local` or its `status-poll` / `worker-caps` folder is a link or junction out
of the project they write nothing and track nothing, so neither refuses a call there (they fail open: cost checks, no
safety); the session start names the link.

**A long run a worker drives:** a worker reports only at its end, so the main session watches the run itself. The
assignment names the log file (under the task's throwaway folder) that the run writes; the main session follows it
with the tool's own watch, under Claude Code `Monitor` on a `tail -f` of the log filtered to every way the run can end
or go wrong: a failed or red line, an abort or traceback, the summary line, not only the first red one. A `Monitor`
watch ends on its own timeout: when it expires before the run does, start it again from the same log. Reading a log
this way is no status query: `status-poll` counts only `ReadNotifications`, `ListAgents` and `TaskOutput`, never
`Monitor` or a shell `tail`. A tool without such a watch runs the long run in the main session, with
`.act/scripts/watch_run.py` (local or CI; retries pending are reported at once), or splits it into runs shorter than
about five minutes. After a first red attempt the run goes on to its end (retries pending); meanwhile the main
session works on something independent or waits, and checks in only once clearly past the estimate.
