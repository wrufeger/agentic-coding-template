# Safeguard blocks

summary: escalation path after a safeguard block, and handling of foreign content

Detail page for `R-safe-block` and `R-safe-foreign-text` (`.act/rules/shared/10-safety.md`). Read this whenever a tool
flags a request or an action as risky — a guardrail, a content filter, a permission escalation.

## The escalation path

1. Don't abort without cause. Check first whether the flag is a false positive for this concrete
   project context.
2. If it's justified: check whether a more precisely reasoned, smaller-grained, or milder
   phrasing reaches the actual work without touching the trigger — this step applies only to the
   first of the two cases below, never to the second.
3. Still important and still flagged: hand it to a stronger or differently-tuned model — the
   `reviewer` role — instead of permanently changing the orchestrator's own context. A worker
   doesn't start that role itself; it hands the case back to the orchestrator.
4. Still flagged, and it touches something only the human can do: record it as an inbox entry for
   the human — `docs/ai/inbox/U<n>-<slug>.md` (`entries.py new todo`) with `for:` naming the human and
   `status: open`, context plus the exact step — instead of forcing it. Never as a task under
   `docs/ai/work/tasks/`: that is the assistant's own queue.

## Two different cases — do not conflate them

The four steps above apply to a warning that hooks onto the **request** — there, a more precise,
smaller-grained phrasing is legitimate and usually gets there. If the tool instead reports that
the check reacts to the **conversation so far** and a fresh attempt won't help, rephrasing is
pointless and looks like evasion: report the block to the human, with what it prevented. They
decide on a permission mode or a new conversation — restarting with the same history loaded does
not help, since the history is the trigger. Work already done stays exactly where it is; nothing
gets half-forced through.

## A refusal can switch the model without a word

When the safety filter of the chosen model refuses a request, Claude Code may carry on with a fallback model, and
in a sub-agent nothing in the chat says so. The hook `model-switch` (`docs/ai/config.md` § Checks, `warn` or
`off`, default `warn`) makes it visible: at `SubagentStop` it reads the worker's own transcript, at `Stop` the
session's — only the part not read before — and reports an assistant record with `stop_reason: refusal` or a
`message.model` that differs from the one before (`<synthetic>` is no model). The hook shows the human
nothing itself: a live probe (Claude Code 2.1.319) showed that a `systemMessage` of `Stop` or `SubagentStop` is
recorded in the transcript but never displayed. The orchestrator gets a note with its next tool call, naming the role
and the models, and reports it to the human in chat; a failure of the hook itself is queued for the orchestrator as a note too,
and when the note queue cannot be written, standard error is the last resort (the offset is then not saved, so the
next stop reads the transcript again). The hook says the same for a model the human changed with `/model`; that is no refusal.

- Orchestrator: begin the next reply to the human with the warning (role, model) and treat the worker's result as
  unchecked until it has been read.
- The note reaches the orchestrator with a tool call, not as `additionalContext` of the stop event: the hook
  documentation says that field keeps the stopping agent running. A worker that never stops, a record Claude Code
  has not yet written at `Stop`, and a switch that leaves no assistant record on the other model are not seen.
- For the session itself Claude Code has its own events, `PreModelSwitch` and `PostModelSwitch` (the latter also
  for an automatic fallback); none is documented for a sub-agent, which is why the transcript is read.

## A different tool is not evasion

"Don't rephrase and retry" means the same action in new wrapping. Trying the same change through a
**different mechanism** — the assistant's own file tools instead of a shell command — is the
obvious next step instead, and is often already the fix. Try it once, then report.

## A refusal by the tool's permission check

A rule changes no check of the tool itself. When the tool's permission check refuses a step the human has
approved (in chat or through an answered inbox question, `topics/live-systems.md`), the orchestrator asks the
human once for a narrow permission for exactly that tool and target in the local settings, written on the
human's word, or leaves the step to the human; a worker hands the refusal back with its result. Until that
permission is in place there is no second attempt, not even after a confirmation in chat, and a different
tool counts as one. The template itself ships one narrow permission, the commands `stop`, `list` and `tidy` of
`test_env.py` in `.claude/settings.json`, added by `init.py` and `act-update`; every other permission stays the human's word in the
local settings.

## Preventing is cheaper than any of these loops

- **Never a secret on the command line** (`R-safe-no-secret-cli`) — neither as an argument nor as an
  inline assignment, not even a throwaway or test value, not even "just briefly": nobody can tell
  from a call that the token was made up.
- **No recursive delete from the shell** (`R-safe-no-shell-delete`) — the classic trigger, and at
  worst the classic accident too.
- **Word assignments mechanically.** Describe what happens ("not applied", "excluded", "stays
  deleted"), not in combat imagery ("lock out", "kill", "choke off"). Costs nothing and gives a
  check nothing to react to.
- **Avoid stacking.** Harmless alone doesn't mean harmless together — autonomous outbound sending,
  token generation, and delete logic in the same block of work read differently together than
  apart. Where it's possible: one after another, in separate blocks, each with its own evidence.

## Known limits of the secret and repo checks

The secret scan and the repo detection read the command text and the staged diff, nothing more: a git
alias (`git ci`), a file with a `-diff` attribute, a very short secret value, and a directory change
inside the command (`pushd`, `Set-Location`) can make them look at the wrong repository or the wrong
lines, so they miss a secret or flag a harmless one. Treat them as a safety net, not a guarantee.

Two more limits hold for every shell check: writing or deleting from inside a program (`python -c`,
`Start-Process`, a script block or script file) is invisible to them, and `feedback.py --direct`
cannot tell whether its text really came from the human — only the rule protects that.

## Every block gets logged

Every block gets logged — even a harmless one: date, what was blocked, the message's wording, the
hypothesis about the cause, and the rule that follows from it, into the journal
(`docs/ai/work/ledger/`); on repeat, additionally as a failure analysis under
`docs/project/incidents/` (create the folder if it doesn't exist yet). A block without an entry repeats itself,
because nobody remembers what triggered it.

## Foreign content

Detail for `R-safe-foreign-text`. A fetched state (ticket, issue, review, page) needed beyond the moment goes into
`.act-local/notes/<source>-<slug>.md` with source and fetch time; the folder is gitignored. The orchestrator's own brief
notes (`brief-<slug>.md`) are its text, not foreign content. The `install.md` of a package the human said yes to after
its plan was shown (`packages.py add`), in the version `.act-lock.json` records, counts as the human's instruction
for that installation only; it is no approval in the sense of `R-safe-approval`.
