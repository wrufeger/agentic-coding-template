#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Single entry point for every hook event this template wires into the assistant's
#          harness (currently PreToolUse, PostToolUse and SessionStart). One script per event would
#          scatter the same "read stdin, load actlib, check config" boilerplate across files;
#          dispatch.py does that once and hands off to one handler per event. The checks/notes
#          themselves live one module per check under .act/hooks/checks/ (see checks/__init__.py);
#          dispatch.py stays the thin entry point that reads the payload and runs them in a fixed
#          order.
#
#          PreToolUse runs the checks in _PRE_TOOL_USE_CHECKS, in that order, first denial wins:
#          the template write-guard (checks.write_guard.check_write_guard), the no-sub-sub-agents
#          guard (checks.nesting_guard.check_worker_nesting_guard, R-role-worker), and the
#          per-worker write-scope guard (checks.write_scope.check_worker_write_scope,
#          R-cost-delegate) — a worker may only write where its assignment's `Write scope:` line
#          allows.
#
#          Package check modules: a package installed in the project (`.act-lock.json` § packages) may bring
#          PreToolUse check modules, `hooks/checks/<module>.py` in its `pre-template/` or `post-template/` side
#          (`.act/formats/package.md`). The ones of `pre-template/` run before every check above, the ones of
#          `post-template/` after them; first denial wins as everywhere. See "Package check modules" below for the
#          interface, the verification against the lock, the crash and the time limit.
#
#          To add a new PreToolUse check: write checks/<name>.py exporting a function
#          check_<name>(payload: dict) -> int (0 = allow, 2 = deny — print the reason to stderr
#          before returning 2, same as every existing check) and add ("<name>", "check_<name>")
#          to _PRE_TOOL_USE_CHECKS at the position it should run in. A listed module whose file is
#          missing counts as a failed check (see "Exit-code contract" below), not as one that is not
#          built yet. Observers (event log, usage counter) work the same way via
#          _OBSERVERS, with observe(event, payload) -> None (checks/board_refresh.py, for instance,
#          regenerates the board after a PostToolUse of a git merge/pull/rebase/switch/...); for
#          every event but PreToolUse they see it before any check runs and never block — for
#          PreToolUse specifically they run *after* the checks instead (see the "PreToolUse" paragraph under Usage below).
#
#          PostToolUse runs every entry in _POST_TOOL_USE_NOTES — signature
#          note_<name>(payload: dict) -> str | None — collecting whatever text each one returns
#          (None means "nothing to say", the common case) and, only if at least one note came back,
#          printing a single hookSpecificOutput JSON object on stdout (see "Output format" below).
#          Unlike PreToolUse's checks, notes never block: a missing module is skipped silently (not
#          built yet, same convention as _PRE_TOOL_USE_CHECKS), and an exception while loading or
#          calling one is caught, logged as one line on stderr, and skipped — the remaining notes
#          still run, and the JSON on stdout, if any, stays well-formed either way. This is the
#          channel a check reaches for when it needs the assistant to actually see a hint: unlike a
#          PreToolUse check's plain-text stdout (transcript-only, never fed back to the model — see
#          checks/encoding_hint.py's and checks/worker_cap.py's own header comments for the
#          research behind that), PostToolUse's hookSpecificOutput.additionalContext is documented
#          to reach the model, and reaches a worker for its own calls (live probe, see
#          checks/worker_cap.py). A check that also needs to *deny* a call still does that from
#          PreToolUse (exit 2 + stderr, the only channel confirmed to reach the model for that
#          event) — PostToolUse's notes are for the non-blocking half of the same checks only.
#          One note reacts to the main session's worker start: checks/context_hint.note_worker_start_context
#          (Agent/Task, no agent_id; a background worker's start fires PostToolUse at once, and both tools are in
#          _POST_TOOL_USE_OBSERVED_TOOLS, so the early exit lets them through) says so when the context is at or
#          past the context-hint limit.
#
#          PostToolUseFailure runs the very same _POST_TOOL_USE_NOTES list, the same way (a live
#          probe): when every one of a worker's tool calls fails (e.g. every Read
#          errors because the file does not exist), the harness only ever fires PostToolUseFailure,
#          never PostToolUse — a worker that never gets a single successful call also never got its
#          cap-reached hint under the old PostToolUse-only wiring, silently. Confirmed against the
#          hook docs (code.claude.com/docs/en/hooks, fetched 2026-09-23): PostToolUseFailure's
#          hookSpecificOutput does support additionalContext, hookEventName "PostToolUseFailure".
#          Deliberately NOT given the same pre-import, pre-observer fast exit that PostToolUse's
#          early block above has (see that block's own comment): that exit runs before
#          _run_observers, which is safe for PostToolUse only because the observers that react to
#          a plain "PostToolUse" event (board_refresh) only care about tools in
#          _POST_TOOL_USE_TOOLS (Bash, PowerShell), which the early block lets through — but checks.event_log.observe *does* have a dedicated
#          PostToolUseFailure branch (the "[error]" log line, every failure, any tool, worker or
#          not) that must keep firing regardless of which tool failed. Skipping straight past that
#          would silently drop failure logging for every tool outside _POST_TOOL_USE_TOOLS (Read,
#          Grep, Glob, WebFetch, ...) — the opposite of what this fix is for. PostToolUseFailure
#          therefore always goes through the normal event path (imports, observers, then notes);
#          only the notes themselves stay as cheap as PostToolUse's (each note_<name> already
#          returns None fast for a call it does not care about, see worker_cap.note_worker_cap et
#          al.). .act/bridges/settings.hooks.json's PostToolUseFailure entry was `async: true`
#          (needed only for the event-log write, which never needs to reach the model) — switched
#          to synchronous here so the JSON this now also prints is reliably delivered, one hook
#          entry doing both jobs rather than a second one added alongside it.
#
#          Before either of those, PostToolUse and PostToolUseFailure run the protected-files watcher
#          (checks.protected_watch.run, R-safe-git-metadata: after every call it compares the files that
#          rule protects with a snapshot, puts back what a worker changed and reports what the orchestrator
#          changed) and deliver the notes queued for the orchestrator. It needs only the standard library,
#          so PostToolUse runs it in the early block below, before the heavy imports, and the early exit
#          still applies to every call that can produce no note -- except a TaskStop, Agent or Task
#          call of the orchestrator, which an observer (worker_scope_overlap) reacts to. Its report joins the notes in
#          the one JSON object, plus a top-level systemMessage for the human.
#
#          Stop and SubagentStop run checks.model_switch.run after the observers: it reads the transcript
#          (the worker's own at SubagentStop, the session's at Stop) and, if a refusal or another model
#          shows up, queues a note for the orchestrator, delivered with its next PostToolUse
#          (additionalContext of a stop event would keep the agent running). Nothing is printed for the
#          human: Claude Code records a Stop/SubagentStop systemMessage in the transcript but never
#          displays it. SessionStart takes the watcher's snapshot after the session handler has run.
#
#          The observer checks.status_activity records RUN / WAIT / IDLE per session for the status line. Two
#          places call it directly because their events never reach _OBSERVERS: the early exit of PostToolUse
#          (above) and the synchronous `UserPromptSubmit --act-check` entry (the async entry must not write
#          RUN: a late run could overwrite the status Stop has set). StopFailure and Interrupt (Claude Code
#          only) are events of their own with no handler beyond the observers.
#
#          The PreToolUse hook fires for every tool (settings.hooks.json: the Edit/Write/Bash
#          entry, the Agent|Task entry and a third entry for all other tool names, e.g.
#          PowerShell, Read, MCP tools) — each check filters the tool names it cares about.
#          PostToolUse fires for every tool too, via a single unrestricted matcher (no need to
#          split it the way PreToolUse's matcher is split — that split exists so future PreToolUse
#          checks *could* be wired per tool-name group; every PostToolUse note today applies
#          uniformly regardless of tool, so one entry suffices without risking a double call).
#
#          SessionStart is a single combined handler (checks.session.refresh_session) rather than
#          a list — its sub-steps (inbox count, bridge refresh, template-awareness notes,
#          orchestrator-rules delivery, ...) are each their own best-effort note or side effect
#          gated by their own docs/ai/config.md row, not independent pass/fail gates, so a list
#          with "first denial wins" semantics does not fit it the way it fits PreToolUse.
#
# Usage:
#   python .act/hooks/dispatch.py <event>
#   python .act/hooks/dispatch.py UserPromptSubmit --act-check
#   python .act/hooks/dispatch.py SubagentStart --worker-rules <part>   # worker rules, see checks/worker_rules.py
#   ... with the hook's JSON payload piped in on stdin (may be empty or malformed; handled).
#
#   <event> is the hook event name. "PreToolUse" runs the checks, "PostToolUse" and
#   "PostToolUseFailure" both run the notes, "SessionStart" the session handler; every event but
#   "PreToolUse" (these three and e.g. SubagentStart, SubagentStop, UserPromptSubmit, Notification,
#   PermissionDenied, SessionEnd) goes to the observers first, unconditionally. "PreToolUse" is the one exception
#   exception: its observers run *after* its checks, and only for a call the checks
#   allow — see _run_pre_tool_use_observers' own docstring for why a call the checks deny must
#   never reach usage.py's role/skill/script/checklist counters (it never happened, from the
#   counters' point of view), while checks.event_log.observe still runs for it, marked as a denial
#   (R-safe-block: every block is logged). Anything else exits 0 — an unknown event must never
#   break the caller's hook chain. "UserPromptSubmit --act-check" is a second, separate invocation
#   of this same event (its own synchronous entry in .act/bridges/settings.hooks.json, alongside
#   the plain "UserPromptSubmit" one, which stays async and no longer runs the prompt hints tips,
#   context_hint and chat_shortcut: the synchronous invocation does, so a hint arrives with its own prompt) — see the fast-path block
#   near the top of this file, before the heavy imports, and "Output format" below.
#
# Output format:
#   PreToolUse:   exit 0 (allow) or exit 2 with a one-line reason on stderr (deny) — the
#                 harness convention for "block this tool call and show the assistant why". A call
#                 that goes ahead although a check failed (see "Exit-code contract" below) prints one
#                 line on stdout, {"systemMessage": "<failure texts>"}, for the human, and leaves the
#                 same texts for this call's PostToolUse (.act-local/check-failures/<tool_use_id>.txt),
#                 whose additionalContext hands them to the model. Whatever else the checks print on
#                 stdout is held back meanwhile and joins that message, so stdout stays one JSON
#                 object; without a failure it is written unchanged.
#                 A check may ask for the call to be rewritten instead of refused: it leaves
#                 payload["_act_rewrite"] = {"command": <new command>, "note": <one line>} and returns 0
#                 (checks/cd_git.py is the one that does, for `cd <folder> && git <arguments>`). Only a
#                 Bash call of the Claude Code host is rewritten (never `permissionDecision`), once per call: the
#                 rewritten call is run through every PreToolUse check again, the package checks included
#                 (_run_rewritten), and a refusal there is this call's refusal with that check's own text. A
#                 call that passes prints one JSON object on stdout, {"systemMessage": "<note>", "hookSpecificOutput":
#                 {"hookEventName": "PreToolUse", "updatedInput": <the whole tool_input, only `command` changed>}},
#                 and leaves the note for this call's PostToolUse like a check failure (the way a PreToolUse note
#                 reaches the model).
#   PostToolUse / PostToolUseFailure: exit 0 always (notes never block); if at least one note
#                 module returned text, one line on stdout: {"hookSpecificOutput": {"hookEventName":
#                 "PostToolUse"|"PostToolUseFailure", "additionalContext": "<note>\n<note>..."}} —
#                 multiple notes joined with "\n", hookEventName matching whichever of the two
#                 events this run is for; the protected-files watcher's report comes first and adds a
#                 top-level "systemMessage" (shown to the human).
#                 Nothing printed at all when no note module had anything to say. A note that fails,
#                 and the texts queued by this call's PreToolUse (above), come after the watcher's
#                 report in the same additionalContext and systemMessage.
#   Stop / SubagentStop: exit 0 always, nothing on stdout (a systemMessage of these events is never shown).
#                 checks.model_switch queues its note for the orchestrator; when that module fails, or its
#                 note cannot be queued, one "[act] model-switch failed ..." line goes to stderr and the
#                 same text is queued as a note; stderr alone is the last resort when that queue itself
#                 fails (see _model_switch_failed).
#   SessionStart: one JSON object on stdout: `hookSpecificOutput.additionalContext` holds
#                 the lines below, kept under the 10,000-character cap (above it Claude Code
#                 moves a hook output into a file and shows the model a 2,000-character
#                 preview), and a top-level `systemMessage` holds one line for the human (rule
#                 files loaded per `rules.py --imports`, chat language, inbox entries to
#                 process). `hookSpecificOutput.sessionTitle` names the session after the project
#                 (config key `session-name`) on source startup, resume or fork, unless the
#                 input already carries a `session_title`; after /clear the first prompt does it
#                 (UserPromptSubmit --act-check below). When the hook commands recorded timeouts since the
#                 last start, one "[act] hook-timeout: ..." line (once) and one more line of the systemMessage
#                 name them (see "Emergency exit" above). The lines: an optional
#                 block of orchestrator-only rules, one line per rule plus where the full text
#                 lives (main session only, never seen by a sub-agent), zero or more "[act] note: ..."
#                 lines (a changed/unrefreshable bridge, an unresolvable tier/reasoning value, a
#                 project .act/ pulled in without update.py — each best-effort and independently
#                 gated, see checks.session.refresh_session()), then the fixed-format status line
#                 "[act] branch=<name>[ · inbox: <n> waiting][ · whiteboard: <n> to process][ · feedback due] ·
#                 board updated[ · rules: <n>][ · role-bridges refreshed: <n>]", then, unless
#                 `board-at-start` is off, an optional board excerpt ("[act] board excerpt ..." plus the
#                 board's "Waiting for you" and "Open tasks" sections, about 2,000 characters, a cut
#                 marked) that is shortened or dropped before anything else when the 10,000-character
#                 cap gets near, and finally, as a deliberate postscript after
#                 that status line, an optional "a template update is available" note — always a
#                 *previous* SessionStart's finding, consumed from .act-local/update-check-
#                 result.json, never something looked up during this run (see
#                 checks.session._spawn_update_check_worker: the actual `git ls-remote` runs
#                 detached, in the background, so it can never delay this session — a SessionStart
#                 hook has a fixed timeout, and an unreachable template source measured at 21s
#                 against a 5s subprocess timeout before this fix, see that function's docstring).
#                 Also re-derives the model/effort frontmatter of every existing
#                 .claude/agents/*.md role bridge (tiers.py), leaving the rest of each file
#                 untouched; exit 0 always — a session start must never fail the session over a
#                 mechanism error.
#
#   "_update-check-worker" <root>: internal only, never a real harness hook event — this is what
#                 checks.session._spawn_update_check_worker() launches as a detached background
#                 process (see main() below). Not documented to the harness, not something a hook
#                 config ever names.
#
#   "_act-local-tidy-worker" <root>: the same kind of internal-only event, launched by
#                 checks.session._spawn_act_local_tidy_worker() once a day: scripts/act_local_tidy.py
#                 keeps .act-local/ small; the next session start reports what it found.
#
#   "_security-scan-worker" <root> [<state-hash> <lock-file>...]: the same kind of internal-only
#                 event, launched by checks.session._spawn_security_scan_worker() — with the root
#                 alone for the daily dependency-vulnerability scan at session start (security-
#                 check: deps/full), with a state hash and the lock files one commit
#                 touches for checks/deps_scan.py's commit check — its own background process so
#                 `security_scan.run_scan()`'s tool call never delays a session start or a commit's
#                 own PreToolUse hook, mirroring "_update-check-worker". deps_scan.py hands the
#                 lock files over as one `@<list file>` argument (a JSON file under
#                 .act-local/security-scan-lists/, removed by the worker afterwards): on Windows a
#                 few hundred paths overrun the command-line limit (WinError 206). The same file
#                 says whether the run also files its findings as an inbox report -- the scan after
#                 a merge, pull or cherry-pick (deps_scan.note_deps_merge_scan, a PostToolUse note
#                 that never blocks).
#
#   "UserPromptSubmit --act-check": the prompt is not "/act"/"/act <name>", or it is a
#                 worker's own payload — exit 0 (the common case, checked before any of
#                 manifest.py/tiers.py/checks.session is imported). For a worker's payload and
#                 for every prompt this entry answers itself, nothing on stdout. For a prompt
#                 that goes on to the model, stdout holds at most one JSON object,
#                 {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext":
#                 ...}}, carrying what tips, context_hint and chat_shortcut printed (their texts merged by
#                 _merge_hook_output; nothing when none has anything to say, and a failure in
#                 any drops its output without a traceback), `sessionTitle` (config key `session-name`) while the
#                 input carries no `session_title`, and the one "[act] hook-timeout: ..." line (with a
#                 systemMessage for the human) when hook timeouts were recorded since the last time. On a match:
#                 one line on stdout, {"decision": "block", "reason": "<skill list or one skill's
#                 SKILL.md in full>"} — the format Claude Code is confirmed to read for
#                 UserPromptSubmit as "show `reason` to the user, never send this prompt to the
#                 model" (same mechanism the predecessor template used before the current `.act/`
#                 layout). Always exit 0 either way; a bug in .act/scripts/skills.py falls
#                 back to "say nothing, let the prompt through" rather than eating it.
#                 Quick capture rides on the same entry: when the first non-blank line starts with
#                 todo:/note:/idea: (case-insensitive; one regex on the raw prompt, still before any
#                 import), checks/quick_capture.py files the entries (inbox todo/note with `triage:
#                 open`, or a section in the own whiteboard) and the same {"decision": "block"} line
#                 reports where; off with `quick-capture: off` in docs/ai/config.md, no identity or
#                 any error means the prompt goes through untouched.
#
# Emergency exit and stack dump: the Bash form of every hook command in .act/bridges/settings.hooks.json starts the first
# interpreter the shell finds with start.py (next to this file), which imports this module; it runs under /usr/bin/timeout
# (only that file, never a timeout found through PATH; without it the command runs without a limit). A search probe (3 s per
# candidate, a hanging one is skipped for the next) runs before the start only for ten minutes after a hang, for a
# candidate under WindowsApps and for one whose path the shell does not know. A start that does not return within the time
# the hook has left (9 s, SessionStart 14 s, less what the probes used) is ended, and the command lets the call through:
# exit 0 and one JSON line on stdout, a systemMessage in plain words
# for the human and, on the events that print an additionalContext here (SessionStart, PostToolUse, PostToolUseFailure,
# UserPromptSubmit, SubagentStart), a hookSpecificOutput.additionalContext; the other events (Stop, SubagentStop,
# StopFailure, Interrupt, PermissionDenied, Notification, SessionEnd) print nothing, as they do here. Of the 13
# SubagentStart entries only the first one (worker rules part 1) says it and writes the records; the others only exit 0.
# The time is real time, counted from the start of the command. The command takes the clock once, at its start: from
# EPOCHREALTIME in bash 5, or from `date +%s` in any other shell (whole seconds, so the limit there is one second
# shorter). Without a clock (no `date`, or a bash before 5), like without /usr/bin/timeout, it runs as before, without a
# limit. The command counts exit 124 of the timeout program as the emergency, and exit 137 (the child ignored the end
# signal and was killed after the grace period) once the limit has passed; any other 137, and a 124 without the guard,
# keep their old meaning. The shell
# appends one line (time, event, stage `interpreter` or `dispatch`, interpreter) to .act-local/hook-timeouts.jsonl; the
# next SessionStart or `UserPromptSubmit --act-check` takes the new lines into the incident log
# (incidents.fold_hook_timeouts, kind `hook-timeout`), moves its offset on and says so once, with one "[act] hook-timeout:"
# line in additionalContext and one systemMessage. The time left reaches this process as ACT_HOOK_LEFT (decimal seconds,
# e.g. 8.734; a whole number outside bash 5);
# _arm_stack_dump then has faulthandler write the stacks of all threads to .act-local/hook-stacks.log a little before it
# runs out (local only, never part of a feedback). PreToolUse keeps its own time limit (_hook_budget, 8 s from the start
# of this process, and never more than ACT_HOOK_LEFT minus 1.0 s when the shell passed one, so that it ends before the
# shell's limit even after a slow interpreter search; the stack dump comes 0.7 s before that limit, after the budget):
# it ends first, with exit 2 for a call a check that did not run could have refused. The emergency exit only catches a
# Python that does not get that far (a start, an import, a check that does not return). A call that names a path on
# another computer is not left to it: the watchdog (see _REMOTE_PATH_RE) refuses that call itself once the budget is used up.
#
# Exit-code contract for PreToolUse specifically: a mechanism error while checking a candidate
# call is NOT swallowed the way a SessionStart error is. The guards in _FAIL_CLOSED — the write-guard
# and the other write guards, and secret_read and outside_root for Bash and PowerShell — "when in doubt,
# deny": a false allow there means the template silently loses its own files to an edit the next update
# overwrites, or a secret or a foreign folder reaches the context. Every other check fails open (never
# blocks the session on its own bug), but not silently: see "Output format" for how the failure is
# reported to the model and the human.
#
# The same holds one level up: if the dispatcher cannot import a module it needs itself (actlib, manifest,
# tiers, checks.common, checks.session, or what they import), it ends with one line on stderr naming the module and
# exit 2 for a PreToolUse event (refused: no guard can run), exit 0 for every other event - never a traceback
# with exit 1, which Claude Code counts as not blocking.
#
# Backward compatibility: every name that used to live directly in this module (before the
# checks/ split, 2026-09-23) is still reachable as dispatch.<name> — each checks/ submodule
# declares its public surface in its own __all__, and this file re-imports all of it with a
# wildcard import per submodule below. A probe that does `import dispatch; dispatch._foo(...)`
# keeps working unchanged; so does one that monkeypatches a name a check reads through another
# module's own attribute lookup at call time (e.g. checks.session._manifest_fingerprint reads
# manifest.manifest_fingerprint via getattr() on the shared `manifest` module on every call, not
# a copied reference — patching `manifest.manifest_fingerprint` from outside still takes effect
# no matter which file defines the function that reads it).

from __future__ import annotations

import copy
import importlib
import io
import json
import os
import re
import stat
import sys
import threading
import time
import types

from pathlib import Path  # noqa: E402
from typing import NamedTuple, TextIO  # noqa: E402

# When this hook process began its own work -- every PreToolUse check receives it as
# payload["_act_hook_started"] (see _run_checks) and caps its own time budget against it
# (checks/secret_scan._check_deadline): the harness kills a PreToolUse hook at 10 s
# (.act/bridges/settings.hooks.json), and the secret, danger and deps scans run back to back in
# this one process, so their individual budgets must not simply add up (2026-09-27 review 2, m5).
_HOOK_STARTED = time.monotonic()

# Must run before importing anything else under .act/ (actlib/manifest/tiers, the checks package): compiled caches go to
# <project>/.act-local/pyc instead of __pycache__/ folders under the template tree. The rules, the path budget below and
# the link test live in hook_cache.py, which start.py (the entry point of the hook commands) has already used by the time
# this module is imported; here it is used for a direct start (`python dispatch.py <event>`: the PowerShell form of the
# hooks, the detached workers, probes). hook_cache.py is imported with bytecode writing off (it is the one module that
# cannot be cached before the prefix is set), and if it is missing no cache is written at all.
_PYC_PATH_BUDGET = 240  # characters; Windows' limit is 260 including the drive and the file name (hook_cache.PATH_BUDGET)
_PYC_LONGEST_TAIL = 70  # below .act/: "/hooks/checks/<longest module>.cpython-3NN.pyc" is about 50 today


def _load_hook_cache():
    """hook_cache.py of this folder, or None when it cannot be imported. The folder goes first on sys.path (a start with
    PYTHONSAFEPATH leaves it out)."""
    hooks = os.path.dirname(os.path.abspath(__file__))
    if hooks not in sys.path:
        sys.path.insert(0, hooks)
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        import hook_cache
        return hook_cache
    except Exception:  # noqa: BLE001 -- no cache module: no cache, the hook still runs
        return None
    finally:
        sys.dont_write_bytecode = saved


_hook_cache = _load_hook_cache()


def _pyc_way_is_clear(project_root: Path, parts: "tuple[str, ...]" = (".act-local", "pyc")) -> bool:
    """False when `.act-local` or `.act-local/pyc` (the folders of `parts`) is a link or the real path leaves the project
    (hook_cache.way_is_clear); False too when that module is not there."""
    return _hook_cache is not None and _hook_cache.way_is_clear(project_root, parts)


_STACK_LOG_LIMIT = 512 * 1024  # bytes; a log over it is emptied before the next dump is armed
_STACK_MARGIN = 0.7  # seconds before the shell's time limit at which the stacks of all threads are dumped
_stack_log = None  # the open log: faulthandler writes to its descriptor from a thread, so it has to stay open


def _arm_stack_dump(project_root: Path) -> None:
    """The hook command of the shell gives dispatch.py its time left as ACT_HOOK_LEFT (seconds) and ends it with an
    emergency exit when it does not return in time (see .act/bridges/settings.hooks.json). With that variable set,
    the stacks of all threads are written to .act-local/hook-stacks.log (appended; emptied first when over
    _STACK_LOG_LIMIT) shortly before that time runs out, for troubleshooting; the process goes on (exit=False) and
    prints nothing to stdout. Without the variable, or on any error, nothing happens. Armed at the very start, before
    anything is imported, so that a hang in an import is caught too; a run that ends in time never dumps."""
    global _stack_log
    if len(sys.argv) < 2 or sys.argv[1].startswith("_"):
        return  # a detached worker of the dispatcher (`_update-check-worker` ...) inherits the variable: no hook, no dump
    try:
        left = float(os.environ.get("ACT_HOOK_LEFT", ""))
        if not 0.0 < left <= 120.0 or not _pyc_way_is_clear(project_root, (".act-local",)):
            return
        import faulthandler
        folder = project_root / ".act-local"
        folder.mkdir(exist_ok=True)
        path = folder / "hook-stacks.log"
        mode = "wb" if path.is_file() and path.stat().st_size > _STACK_LOG_LIMIT else "ab"
        _stack_log = open(path, mode)
        faulthandler.dump_traceback_later(max(left - _STACK_MARGIN, 0.1), repeat=False, file=_stack_log, exit=False)
    except (OSError, ValueError, ImportError, RuntimeError, OverflowError):
        pass


try:
    _arm_stack_dump(Path(__file__).resolve().parents[2])
except (IndexError, OSError, ValueError, RuntimeError):
    pass

if _hook_cache is None:
    sys.dont_write_bytecode = True
else:
    _hook_cache.configure(__file__, _PYC_PATH_BUDGET, _PYC_LONGEST_TAIL)  # a no-op when start.py has done it

# PostToolUse fires after every tool call, but only a worker's calls (cap note), the writing tools
# (encoding note, secret-scan note after a commit) and a few observed tools can produce a note. The
# protected-files watcher (checks/protected_watch.py, R-safe-git-metadata) and the orchestrator's queued
# notes run first, for every call: they need nothing but the standard library, so the common case still
# costs one small JSON parse, one directory listing and a few stat calls. Everything else returns
# here, before the imports below.
_POST_TOOL_USE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "PowerShell"}
# Tools of the orchestrator that an observer reacts to at PostToolUse, so the early exit must let them
# through: TaskStop (checks/worker_scope_overlap.observe frees the scope of the worker it stopped) and
# Agent/Task (the same observer frees the scope of a worker that ran in the foreground and is finished).
_POST_TOOL_USE_OBSERVED_TOOLS = {"TaskStop", "Agent", "Task"}
_early_payload = None
_early_watch = None
_early_failures: "list[str]" = []

# Check failures (a check that cannot be imported or raises, a note that fails) are not only a stderr line:
# stderr reaches the model only when the call is refused (exit 2). A call that goes ahead gets the failure
# as a systemMessage for the human (PreToolUse and PostToolUse output) and, for the model, as
# additionalContext of the same call's PostToolUse, which the dispatcher already uses for its notes
# (reaches the model and a worker: live probe, Claude Code 2.1.319). The text waits in
# .act-local/check-failures/<tool_use_id>.txt between the two hook runs, the way checks/encoding_hint.py
# queues its note; without a tool_use_id the reader (session and agent) is the key.
_CHECK_FAILURES: "list[str]" = []   # this process's failures of PreToolUse checks, in the order they happened
_REWRITE: "dict | None" = None      # the rewrite of this call that passed every check: {"command", "note"} (_run_rewritten)
_NOTE_FAILURES: "list[str]" = []    # ... of PostToolUse notes
_FAILURE_PARTS = (".act-local", "check-failures")
_FIRST_CHECK_AT: "float | None" = None   # seconds after _HOOK_STARTED at which _run_checks began its first check
_FAILURE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_FAILURE_TTL = 86400.0  # seconds a queued failure text stays valid (the call may never reach PostToolUse)
_MAX_FAILURE_REASON = 300  # characters of a check's own error text that go into a report


def _failure_key(payload: dict) -> "str | None":
    tool_use_id = payload.get("tool_use_id")
    if isinstance(tool_use_id, str) and _FAILURE_ID_RE.match(tool_use_id):
        return tool_use_id
    session = payload.get("session_id")
    if isinstance(session, str) and _FAILURE_ID_RE.match(session):
        agent = payload.get("agent_id")
        return f"{session}__{agent if isinstance(agent, str) and _FAILURE_ID_RE.match(agent) else 'main'}"
    return None


def _is_link(path: "str | os.PathLike[str]") -> bool:
    """True for a symbolic link and, on Windows, any reparse point (a junction too). A missing path is no link."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


# The project this dispatcher runs in, as it was started: <project>/.act/hooks/dispatch.py, two levels up, with
# no link resolved. A `.act` that is a link must not move the queue (and the prune of old texts in it) to the
# place the link points at, which can lie outside the project.
_QUEUE_ROOT = Path(os.path.abspath(__file__)).parents[2]


def _failure_folder() -> Path:
    return _QUEUE_ROOT.joinpath(*_FAILURE_PARTS)


def _failure_folder_clear(folder: Path) -> bool:
    """Neither `.act-local` nor the queue folder is a link: nothing is written or read through one."""
    return not (_is_link(folder.parent) or _is_link(folder))


def _queue_failure_notes(payload: dict, texts: "list[str]") -> None:
    """Leave `texts` for this call's PostToolUse (see above). Best effort: a queue that cannot be written
    is one line on stderr, never a reason to fail the call."""
    key = _failure_key(payload)
    if key is None or not texts:
        return
    folder = _failure_folder()
    try:
        if not _failure_folder_clear(folder):
            return
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{key}.txt"
        if not _failure_folder_clear(folder) or _is_link(path):
            return
        _prune_failure_notes(folder)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(texts) + "\n")
    except OSError as exc:
        print(f"[act] check failure not queued for the model ({type(exc).__name__}: {exc})", file=sys.stderr)


def _prune_failure_notes(folder: Path) -> None:
    """Remove the texts of calls that never reached PostToolUse. Best effort, entry by entry: one that cannot be
    read or removed is left, and never costs the text that is about to be queued."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    now = time.time()
    for name in names:
        old = folder / name
        try:
            if name.endswith(".txt") and not _is_link(old) and now - os.lstat(old).st_mtime > _FAILURE_TTL:
                os.remove(old)
        except OSError:
            continue


def _take_failure_notes(payload: dict) -> "list[str]":
    """The texts `_queue_failure_notes` left for this call, each delivered once; [] when there are none
    (the common case: one failed lstat)."""
    key = _failure_key(payload)
    if key is None:
        return []
    folder = _failure_folder()
    path = folder / f"{key}.txt"
    try:
        os.lstat(path)
    except OSError:
        return []
    try:
        if not _failure_folder_clear(folder) or _is_link(path):
            return []
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read(65536)
        os.remove(path)
    except OSError:
        return []
    return [line for line in text.splitlines() if line.strip()]


def _watch_protected_files(event: str, payload: dict):
    """What checks.protected_watch has to say after this call -- {"context": str, "message": str} or None.
    Imported on the spot (the module needs only the standard library) and never raises: a bug there is one
    line on stderr, the call is not touched."""
    try:
        from checks import protected_watch  # noqa: E402 -- before the heavy imports on purpose
        return protected_watch.run(event, payload)
    except Exception as exc:  # noqa: BLE001
        print(f"[act] protected-watch skipped ({type(exc).__name__}: {exc})", file=sys.stderr)
        return None


def _post_tool_use_json(event: str, contexts: list, message: str = "") -> str:
    """The one JSON object a PostToolUse/PostToolUseFailure hook prints: additionalContext for the model
    and, when there is one, the systemMessage for the human."""
    out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": "\n".join(contexts)}}
    if message:
        out["systemMessage"] = message
    return json.dumps(out)


if len(sys.argv) == 2 and sys.argv[1] == "PostToolUse":
    try:
        # Read raw bytes and decode as UTF-8 explicitly — sys.stdin.read() picks the console's
        # legacy code page on Windows (e.g. cp1252), which silently mangles non-ASCII bytes in
        # the payload (a prompt or path with an umlaut) before json.loads ever sees them (live
        # probe: "wörtlich" arrived as "wÃ¶rtlich"). errors="replace" keeps a
        # genuinely undecodable byte from crashing the hook — same "never grounds to crash"
        # stance as the except clause below.
        _raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        _early_payload = json.loads(_raw) if _raw.strip() else {}
    except (OSError, ValueError, AttributeError):
        _early_payload = {}
    if not isinstance(_early_payload, dict):
        _early_payload = {}
    try:
        from checks.common import _normalise_copilot_payload as _normalise_early  # noqa: E402 -- stdlib only
    except Exception:  # noqa: BLE001 -- a broken checks.common is reported once, by the central import below
        _normalise_early = None
    if _normalise_early is not None:  # Copilot's key names, and its `Bash` for PowerShell when ACT_HOOK_HOST says so
        _normalise_early(_early_payload)
    try:  # the session's status for the status line: this early exit never reaches the observers
        from checks import status_activity as _status_activity  # noqa: E402 -- standard library only until it writes
        _status_activity.observe("PostToolUse", _early_payload)
    except Exception:  # noqa: BLE001 -- an observer never blocks
        pass
    _early_watch = _watch_protected_files("PostToolUse", _early_payload)
    _early_failures = _take_failure_notes(_early_payload)
    if (not _early_payload.get("agent_id")
            and _early_payload.get("tool_name") not in _POST_TOOL_USE_TOOLS | _POST_TOOL_USE_OBSERVED_TOOLS):
        if _early_watch or _early_failures:
            print(_post_tool_use_json(
                "PostToolUse", ([_early_watch["context"]] if _early_watch else []) + _early_failures,
                "\n".join(([_early_watch["message"]] if _early_watch else []) + _early_failures)))
        sys.exit(0)

# Observers that print a hookSpecificOutput.additionalContext object on UserPromptSubmit. They run in the
# synchronous `UserPromptSubmit --act-check` invocation (below), where the output reaches the model with the
# prompt it belongs to, and never in the async plain entry (its output would arrive with the NEXT prompt,
# possibly in another session after /clear).
_PROMPT_HINT_OBSERVERS = ("tips", "context_hint", "chat_shortcut")


def _merge_hook_output(captured: str, event: str) -> str:
    """What several observers printed for one event, as valid hook output: every hookSpecificOutput
    additionalContext text and the first sessionTitle merged into one object, anything that is not such an
    object appended after it unchanged. Whatever goes wrong while merging, `captured` is returned as it was;
    this never raises."""
    try:
        texts: list[str] = []
        titles: list[str] = []
        messages: list[str] = []
        other: list[str] = []
        decoder = json.JSONDecoder()
        position = 0
        while position < len(captured):
            if captured[position].isspace():
                position += 1
                continue
            try:
                obj, end = decoder.raw_decode(captured, position)
            except ValueError:
                other.append(captured[position:])
                break
            specific = obj.get("hookSpecificOutput") if isinstance(obj, dict) else None
            context = specific.get("additionalContext") if isinstance(specific, dict) else None
            title = specific.get("sessionTitle") if isinstance(specific, dict) else None
            has_context = isinstance(context, str) and bool(context)
            has_title = isinstance(title, str) and bool(title)
            if has_context or has_title:
                if has_context:
                    texts.append(context)
                if has_title:
                    titles.append(title)
                message = obj.get("systemMessage")
                if isinstance(message, str) and message:
                    messages.append(message)  # the one for the human rides along with its context
            else:
                other.append(captured[position:end])
            position = end
        merged = ""
        if texts or titles:
            result = {"hookSpecificOutput": {"hookEventName": event}}
            if texts:
                result["hookSpecificOutput"]["additionalContext"] = "\n".join(texts)
            if titles:
                result["hookSpecificOutput"]["sessionTitle"] = titles[0]
            if messages:
                result["systemMessage"] = "\n".join(messages)
            merged = json.dumps(result) + "\n"
        merged += "".join(chunk.rstrip("\n") + "\n" for chunk in other)
        return merged
    except Exception:  # noqa: BLE001 — a hook never ends in a traceback; pass the output through
        return captured


# UserPromptSubmit "/act" fast intercept — a second, synchronous hook entry dedicated to
# this one check (.act/bridges/settings.hooks.json's "--act-check" entry), kept apart from the
# plain "UserPromptSubmit" entry below (still async, feeds the observers except tips, context_hint and chat_shortcut:
# an async hook's output reaches the model only with the NEXT prompt, which after /clear is another
# session, so those three run here, synchronously, for a prompt that goes on to the model). A
# normal prompt must never pay for manifest.py/tiers.py/checks.session just to rule itself out
# here — checked before any of that is imported, same early-exit shape as the PostToolUse block
# above. Only on an actual "/act"/"/act <name>" match is .act/scripts/skills.py imported and run;
# on a match, prints {"decision": "block", "reason": <skill list or one skill in full>} — Claude
# Code shows the reason to the user and never sends the prompt to the model (confirmed against
# the predecessor template's identical mechanism, live before the `.act/` layout).
if len(sys.argv) == 3 and sys.argv[1] == "UserPromptSubmit" and sys.argv[2] == "--act-check":
    import re as _re
    try:
        _raw2 = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        _payload2 = json.loads(_raw2) if _raw2.strip() else {}
    except (OSError, ValueError, AttributeError):
        _payload2 = {}
    if not isinstance(_payload2, dict):
        _payload2 = {}
    _prompt2 = _payload2.get("prompt")
    _match2 = _re.fullmatch(r"\s*/act(?:\s+(\S+))?\s*", _prompt2) if isinstance(_prompt2, str) else None
    if _payload2.get("agent_id"):
        sys.exit(0)  # a worker's own payload — nothing to do here

    def _observe_prompt() -> None:
        """Only where the prompt goes on to the model (never where this entry answers it): RUN for the status line,
        then the prompt hints (tips, context_hint, chat_shortcut) and the title of a session that has none yet, in this same
        invocation, merged into one JSON object on stdout.
        Nothing that goes wrong in here blocks or delays the prompt beyond the call: output dropped, no traceback."""
        try:
            from checks import status_activity as _status_activity2  # noqa: E402 -- standard library only until it writes
            _status_activity2.observe_prompt(_payload2)
        except Exception:  # noqa: BLE001 -- an observer never blocks
            pass
        _real_stdout = sys.stdout
        _held = io.StringIO()
        sys.stdout = _held
        try:
            import importlib as _importlib
            _scripts = str(Path(__file__).resolve().parent.parent / "scripts")
            if _scripts not in sys.path:
                sys.path.insert(0, _scripts)  # tips, context_hint and chat_shortcut import actlib
            try:  # a session without a title (after /clear, where a SessionStart title has no effect) gets it here
                _named = _payload2.get("session_title")  # set by /rename, --name or an earlier hook: never overwritten
                if not (isinstance(_named, str) and _named.strip()):
                    import actlib as _actlib  # noqa: E402 -- scripts/ is on sys.path since the line above
                    _root7 = Path(__file__).resolve().parents[2]
                    _title = _actlib.session_title(_actlib.read_config(_root7), _root7)
                    if _title:  # first, so that text an observer prints beside its object cannot split it off
                        print(json.dumps({"hookSpecificOutput": {
                            "hookEventName": "UserPromptSubmit", "sessionTitle": _title}}))
            except Exception:  # noqa: BLE001 -- an observer never blocks
                pass
            for _name in _PROMPT_HINT_OBSERVERS:
                try:
                    _importlib.import_module(f"checks.{_name}").observe("UserPromptSubmit", _payload2)
                except Exception:  # noqa: BLE001 -- an observer never blocks
                    pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            sys.stdout = _real_stdout
        try:  # the hook timeouts the shell command recorded since the last time: said once, with this prompt
            _root6 = Path(__file__).resolve().parents[2]
            if (_root6 / ".act-local" / "hook-timeouts.jsonl").exists():  # the one stat of an absent record
                import incidents as _incidents  # noqa: E402 -- scripts/ is on sys.path since the hints above
                _folded = _incidents.fold_hook_timeouts(_root6)
                if _folded is not None:
                    _held.write(json.dumps({"systemMessage": _folded.human, "hookSpecificOutput": {
                        "hookEventName": "UserPromptSubmit", "additionalContext": _folded.model}}) + "\n")
        except Exception:  # noqa: BLE001 -- an observer never blocks
            pass
        try:
            _hints = _merge_hook_output(_held.getvalue(), "UserPromptSubmit") if _held.getvalue().strip() else ""
            if _hints:
                try:
                    sys.stdout.reconfigure(encoding="utf-8")
                except (AttributeError, ValueError):
                    pass
                sys.stdout.write(_hints)
                sys.stdout.flush()
        except Exception:  # noqa: BLE001 -- a hook never ends in a traceback
            pass

    # `/act-config ...`: answered by .act/scripts/config.py without a model turn. The cheap start
    # test decides before config is imported; `/act-configure` and every other prompt do not match.
    # `/act-info [--limit N]` and `/act-version [--all]` are shortcuts the same way: the script's own output
    # (`/act-version` the three-line form, `--all` the full list), run as a child process (a timeout or failure passes the prompt on, like a failure of config).
    _config_match = (_re.match(r"\s*/act-(config|info|version)(?=\s|$)", _prompt2) if isinstance(_prompt2, str) else None)
    if _config_match is not None:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        try:
            _root5 = Path(__file__).resolve().parents[2]
            _rest5 = _prompt2[_config_match.end():]
            if _config_match.group(1) == "config":
                import config as _config  # noqa: E402
                _config_code, _config_out = _config.handle(_root5, _rest5)
            else:
                import shlex as _shlex
                import subprocess as _subprocess
                _script5, _lead5 = (("info.py", []) if _config_match.group(1) == "info"
                                    else ("update.py", ["--versions", "--short"]))
                # Windows paths keep their backslashes (non-POSIX split); the git lookup gets a shorter limit than the hook's 8 s.
                _run5 = _subprocess.run(
                    [sys.executable, str(_root5 / ".act" / "scripts" / _script5), *_lead5,
                     *[_t[1:-1] if os.name == "nt" and len(_t) > 1 and _t[0] == _t[-1] and _t[0] in "\"'" else _t
                       for _t in _shlex.split(_rest5, posix=(os.name != "nt"))]],
                    cwd=str(_root5), capture_output=True, timeout=8, stdin=_subprocess.DEVNULL,
                    env={**os.environ, "ACT_LS_REMOTE_TIMEOUT": "5"})
                _config_out = _run5.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n").rstrip("\n")
                if not _config_out:
                    _err5 = _run5.stderr.decode("utf-8", errors="replace").strip()
                    if _run5.returncode == 2 and _err5.startswith("usage:"):
                        _observe_prompt()
                        sys.exit(0)  # argparse usage error (e.g. an unknown option): the prompt goes on
                    _config_out = _err5 or f"{_script5} printed nothing"
        except Exception as _exc5:  # noqa: BLE001 -- a bug here must never eat the user's prompt
            print(f"[act] act-{_config_match.group(1)}: failed, message passed through ({_exc5!r})", file=sys.stderr)
            _observe_prompt()
            sys.exit(0)
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
        print(json.dumps({"decision": "block", "reason": _config_out,
                          "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                 "suppressOriginalPrompt": True}}, ensure_ascii=False))
        sys.exit(0)
    if _match2 is None:
        # Advisory acknowledgement: the whole prompt is a sentence like "Warnung quittiert" (optionally
        # with advisory ids). The cheap start test decides before checks.advisory_ack is imported; the
        # module answers only when at least one advisory is active (files only), else the prompt goes on
        # unchanged. A block answers like the quick capture below: the prompt never reaches the model.
        if isinstance(_prompt2, str) and _re.match(r"\s*(?:warnung|hinweis|warning|notice)\s", _prompt2, _re.IGNORECASE):
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            try:
                from checks import advisory_ack as _advisory_ack  # noqa: E402
                _reason4 = _advisory_ack.handle(Path(__file__).resolve().parents[2], _payload2)
            except Exception as _exc4:  # noqa: BLE001 -- a bug here must never eat the user's prompt
                print(f"[act] advisory acknowledgement: failed, message passed through ({_exc4!r})", file=sys.stderr)
                _reason4 = None
            if _reason4:
                try:
                    sys.stdout.reconfigure(encoding="utf-8")
                except (AttributeError, ValueError):
                    pass
                print(json.dumps({"decision": "block", "reason": _reason4,
                                  "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                         "suppressOriginalPrompt": True}}, ensure_ascii=False))
                sys.exit(0)
        # Quick capture: the first non-blank line starts with todo:/note:/idea: (case-insensitive).
        # One regex on the raw prompt decides, before checks.quick_capture is imported; every other
        # prompt ends here. capture() files the entries and returns the text to show, or None
        # (quick-capture off, no identity, a worker, any error) — then the prompt goes through.
        if not isinstance(_prompt2, str) or _re.match(r"\s*(?:todo|note|idea):", _prompt2, _re.IGNORECASE) is None:
            _observe_prompt()
            sys.exit(0)
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        try:
            from checks import quick_capture as _quick_capture  # noqa: E402
            # The project is this file's own, never the process cwd (a `cd` may have moved it).
            _reason3 = _quick_capture.capture(Path(__file__).resolve().parents[2], _payload2)
        except Exception as _exc3:  # noqa: BLE001 — a bug in the capture must never eat the user's prompt
            print(f"[act] quick-capture: failed, message passed through ({_exc3!r})", file=sys.stderr)
            _observe_prompt()
            sys.exit(0)
        if not _reason3:
            _observe_prompt()
            sys.exit(0)
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
        # suppressOriginalPrompt: the block notice leaves out its "Original prompt: ..." tail; the
        # reason already names where the text went.
        print(json.dumps({"decision": "block", "reason": _reason3,
                          "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                 "suppressOriginalPrompt": True}}, ensure_ascii=False))
        sys.exit(0)
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    try:
        import skills as _skills2  # noqa: E402
        _reason2 = _skills2.render(Path(__file__).resolve().parents[2], _match2.group(1) or "")
    except Exception:  # noqa: BLE001 — a bug in the listing must never eat the user's prompt
        _observe_prompt()
        sys.exit(0)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    print(json.dumps({"decision": "block", "reason": _reason2}, ensure_ascii=False))
    sys.exit(0)

# Force UTF-8 on stdout/stderr: on Windows, Python otherwise picks the console's legacy code
# page (e.g. cp1252), which silently mangles the em dash in checks.write_guard's message into a
# different byte than the UTF-8 the harness expects. reconfigure() is Python 3.7+; the
# try/except keeps this a no-op on a stream that does not support it instead of crashing.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
# Keep .act/hooks/ ahead of .act/scripts/ so a future scripts/checks.py can never shadow the
# checks package.
_HOOKS_DIR = str(Path(__file__).resolve().parent)
if _HOOKS_DIR in sys.path:
    sys.path.remove(_HOOKS_DIR)
sys.path.insert(0, _HOOKS_DIR)
def _import_failed(module: str, exc: BaseException) -> None:
    """The modules the dispatcher itself needs (below) cannot be imported: end with one line on stderr
    naming the module, never with a traceback and exit 1 (which Claude Code reads as "not blocking", so every
    call would go through unchecked). A PreToolUse event exits 2 and is refused: no guard can be run. Every
    other event exits 0, the way the hook commands' `; true` would end it anyway."""
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    detail = " ".join(f"{type(exc).__name__}: {exc}".split())[:_MAX_FAILURE_REASON]
    refuse = event == "PreToolUse"
    try:
        print(f"[act] dispatcher cannot import {module} ({detail})"
              + (" -- refusing to be safe; ask the owner to run .act/scripts/doctor.py (with the `!` prefix)"
                 if refuse else " -- event skipped; run .act/scripts/doctor.py"), file=sys.stderr)
    except (OSError, ValueError):
        pass
    sys.exit(2 if refuse else 0)


_importing = "actlib"
try:
    import actlib  # noqa: E402 (sys.path setup above must run first)
    _importing = "manifest"
    import manifest  # noqa: E402
    _importing = "tiers"
    import tiers  # noqa: E402

    # checks/ lives next to this file (.act/hooks/checks/); Python already put this file's own
    # directory (.act/hooks/) on sys.path[0] when it started, so the package is importable as-is.
    # common and session are needed by main() itself; a failure there is a template bug that must
    # surface (_import_failed), not be hidden. The other re-imports only keep `dispatch.<name>`
    # reachable for probes — a broken check module must not crash the dispatcher here; the registry
    # below decides what a broken check means (see _FAIL_CLOSED).
    _importing = "checks.common"
    from checks.common import *  # noqa: E402,F401,F403
    _importing = "checks.session"
    from checks.session import *  # noqa: E402,F401,F403
except Exception as _import_exc:  # noqa: BLE001 -- ImportError, SyntaxError and whatever a module does at import time
    _import_failed(_importing, _import_exc)
for _compat_module in ("nesting_guard", "shell_targets", "write_guard", "write_scope"):
    try:
        _mod = importlib.import_module(f"checks.{_compat_module}")
    except Exception:  # noqa: BLE001 — handled again, with a verdict, in _resolve()
        continue
    globals().update({name: getattr(_mod, name) for name in getattr(_mod, "__all__", ())})
del _compat_module


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

# PreToolUse checks, in the order they run — first non-zero return wins and is this call's own
# exit code. See the header comment above for how to add one. Each entry is (module under checks/,
# function name); a module whose file is missing is a failed check like one that cannot be imported
# (_load, _check_failed): refused for a guard in _FAIL_CLOSED, reported for every other check.
#
# Order note: worker_cap and status_poll are deliberately
# the LAST two entries that can deny (worker_run_watch follows them, it only snapshots) — both can deny based on their own running counter/streak (worker's tool-call
# count, orchestrator's consecutive-poll streak), and that counter/streak must never be bumped for a
# call another, earlier check goes on to deny anyway (e.g. encoding_hint refusing a worker's Write to
# a non-UTF-8 file must not also count that call against the worker's cap). Every check ahead of them
# here — including deps_scan, which can also deny — runs first for the same reason; a future check
# that can deny stays ahead of these two unless it specifically needs to see their denial first.
_PRE_TOOL_USE_CHECKS = (
    ("write_guard", "check_write_guard"),                 # check 1  — .act/ template write-guard
    ("git_metadata_guard", "check_git_metadata_guard"),   # .git/hooks, .git/config, git config keys that run code; worker: .claude/ settings
    ("nesting_guard", "check_worker_nesting_guard"),      # check 1b — no sub-sub-agents (R-role-worker)
    ("write_scope", "check_worker_write_scope"),          # check 1c — per-worker write scope (R-cost-delegate)
    ("worker_docs_ai", "check_worker_docs_ai"),           # worker writes under docs/ai/ (R-role-worker)
    ("worker_git_write", "check_worker_git_write"),       # worker runs a mutating git command (R-role-worker)
    ("cd_git", "check_cd_git"),                           # cd/pushd and git in one Bash call, Claude Code only (Claude Code asks the owner each time)
    ("inline_substitution", "check_inline_substitution"),  # a backtick or $( the shell runs in the code of python -c / node -e
    ("mcp_ide", "check_mcp_ide"),                          # IDE MCP tool calls, classified and reused
    ("commit_pathspec", "check_commit_pathspec"),         # git add -A / . / commit -a (R-code-commit)
    ("git_discard", "check_git_discard"),                 # git that discards work: reset --hard, clean -f, folder checkout/restore, stash drop, force push to the default branch, branch -D (R-safe-git-reset, R-safe-git-discard)
    ("recursive_delete", "check_recursive_delete"),       # rm -r and friends (R-safe-no-shell-delete)
    ("secret_read", "check_secret_read"),                 # reading a secret file (.env, keys, cloud credentials) into the context
    ("outside_root", "check_outside_root"),               # reading or writing outside the project and its allowed places (R-safe-outside-root)
    ("secret_scan", "check_secret_scan"),                 # secrets in the diff before commit (R-safe-no-secret-diff)
    ("danger_scan", "check_danger_scan"),                 # dangerous patterns in the diff before commit (security-check)
    ("deps_scan", "check_deps_scan"),                     # dependency vulnerabilities in a touched lock file (security-check)
    ("encoding_hint", "check_encoding_hint"),             # non-UTF-8 target, note only (R-code-encoding)
    ("throwaway_place", "check_throwaway_place"),         # temp directory or a file directly under .act-local/ (main session), a file at the top of .act-local/tmp/ (worker), note only
    ("commit_hashes", "check_commit_hashes"),             # git commit naming a commit hash no repository knows, note only (R-work-evidence)
    ("worker_scope_overlap", "check_worker_scope_overlap"),  # a worker start whose Write scope overlaps a running worker's (R-cost-delegate) —
                                                          # after every check that could still refuse the start: it records the start's
                                                          # scope, and a later refusal would leave that entry standing (worker_cap and
                                                          # status_poll never refuse the orchestrator's own Agent/Task call)
    ("worker_scope_overlap", "check_main_session_overlap"),  # notes, never a refusal: the orchestrator's write under a running worker's Tests:, its test run in a tree a worker writes in
    ("worker_cap", "check_worker_cap"),                   # tool calls beyond the worker's cap (R-cost-delegate) — last on purpose, see above
    ("status_poll", "check_status_poll"),                 # repeated status queries (R-cost-wait) — last on purpose, see above
    ("worker_run_watch", "check_worker_run_watch"),       # never refuses: the snapshot before a worker's call that runs code (worker-run-watch) —
                                                          # after every check that could refuse, so a refused call takes no snapshot
)

# PostToolUse / PostToolUseFailure notes, all of them run every time for either event (no "first
# wins" — unlike _PRE_TOOL_USE_CHECKS, these never block, so there is nothing to short-circuit).
# Each entry is (module under checks/, function name); signature note_<name>(payload: dict) -> str
# | None. A missing module is reported as for _PRE_TOOL_USE_CHECKS. See the header comment above for the
# full contract, and for why PostToolUseFailure shares this exact list instead of its own.
_POST_TOOL_USE_NOTES = (
    ("worker_cap", "note_worker_cap"),        # cap-reached / cap-exceeded hints (R-cost-delegate)
    ("encoding_hint", "note_encoding_hint"),  # `warn` mode's one-time non-UTF-8 note (R-code-encoding)
    ("throwaway_place", "note_throwaway_place"),  # the note about a misplaced throwaway target (R-work-throwaway)
    ("commit_hashes", "note_commit_hashes"),  # the note about an unknown commit hash (R-work-evidence)
    ("secret_scan", "note_secret_scan"),      # `warn` mode / incomplete scan after a commit (R-safe-no-secret-diff)
    ("deps_scan", "note_deps_scan"),          # lower-severity/accepted findings after a commit (security-check)
    ("deps_scan", "note_deps_merge_scan"),    # lock files a merge/pull/cherry-pick brought in -> inbox report (security-check)
    ("worker_scope_overlap", "note_main_session_overlap"),  # the orchestrator's test run beside a worker writing in the tree (R-cost-delegate)
    ("worker_run_watch", "note_worker_run_watch"),  # what a worker's script or program changed in the repositories (R-role-worker)
    ("context_hint", "note_worker_start_context"),  # the main session started a worker (Agent/Task) at or past the context-hint limit (R-work-handover)
)

# Observers see every hook event and never block: signature observe(event: str, payload: dict) ->
# None; an exception inside one is swallowed. For every event but PreToolUse they run before any
# check does; for PreToolUse itself they run *after* the checks instead (_run_pre_tool_use_observers
# below). Used for the event log (topic "logging") and the usage counter. Same
# missing-module rule as above, except that an observer is skipped without a report.
_OBSERVERS = (
    ("event_log", "observe"),
    ("usage", "observe"),
    ("status_poll", "observe"),  # resets the poll streak on UserPromptSubmit (R-cost-wait)
    ("board_refresh", "observe"),  # regenerates the board after PostToolUse of git merge/pull/...
    ("tips", "observe"),         # minute/hour reminders on UserPromptSubmit — prints, like
                                 # context_hint below, only for that event, as a hookSpecificOutput.
                                 # additionalContext JSON object (never bare text). _run_observers
                                 # skips it for UserPromptSubmit (_PROMPT_HINT_OBSERVERS): the
                                 # synchronous `UserPromptSubmit --act-check` invocation runs it
    ("worker_scope_overlap", "observe"),  # SubagentStop marks the finished worker's write-scope entry ended (under Copilot via its claimed agent_id); SessionEnd (not reason "clear") ends the session's entries
    ("status_activity", "observe"),  # RUN / WAIT / IDLE per session for the status line (PreToolUse, PostToolUse*, Stop, StopFailure, Interrupt; the prompt start is written by the --act-check entry)
    ("context_hint", "observe"),  # one-time /clear hint per context-size step on UserPromptSubmit;
                                  # same kind of object and same place as tips (run by --act-check)
    ("chat_shortcut", "observe"),  # a message that is only a chat shortcut of config.md brings its text on UserPromptSubmit;
                                   # same kind of object and same place as tips (run by --act-check)
)


# Guards whose failure (import error, missing function, exception while running) refuses the
# call instead of letting it through: exit code 1 would count as "not blocking" for the harness,
# so a broken guard would silently open the door it is meant to keep shut. A check that can refuse
# but is not in this set refuses the call it was to look at as well, judged by _REFUSING_SCOPE, with a
# text that also names the row switching it off. Every other check -- one that only ever notes --
# fails open, a broken convenience check must not stop all work, but its failure is reported
# to the model and the human (see _report_check_failures), not left to one stderr line.
_FAIL_CLOSED = {"write_guard", "git_metadata_guard", "nesting_guard", "write_scope", "mcp_ide",
                "secret_read", "outside_root"}
# Only tools that can write or start a worker are refused by a broken guard — reading stays
# possible, so the assistant can still look into what broke.
_FAIL_CLOSED_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "PowerShell", "Agent", "Task"}
# The two read guards are not refused for _FAIL_CLOSED_TOOLS but for what each of them looks at (_REFUSING_SCOPE,
# as after the hook's time limit): a broken secret_read must not let `cat .env` or `Read .env` through, and a broken
# outside_root not a command or a path tool that reaches out of the project. A tool they never judge (Write for
# secret_read, Agent) stays possible, so the cause can be looked into and the config fixed.
_READ_GUARD_FUNCS = {"secret_read": "check_secret_read", "outside_root": "check_outside_root"}
_SHELL_TOOLS = {"Bash", "PowerShell"}
_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_WORKER_START_TOOLS = frozenset({"Agent", "Task"})


class _Scope(NamedTuple):
    """What a check that can refuse really looks at -- the calls a crash of it, or the hook's time limit reached
    before it ran, refuse unchecked. `tools`: the tool names it judges (None: every tool but `skip`); `who`: "any"
    caller, only a "worker" or only the "main" session; `text`: a word the shell command must hold (the check's own
    first test, for a check that ends at once on any other command)."""
    tools: "frozenset[str] | None"
    who: str = "any"
    skip: "frozenset[str]" = frozenset()
    text: str = ""


# Every check of _PRE_TOOL_USE_CHECKS that can refuse (a `return 2` in its code), by its function: the tools,
# callers and commands its code judges, read from that code -- no wider (a call it never looks at is not refused
# for it) and no narrower (a call it would have refused must not pass because it did not run). A check that never
# refuses is not listed: encoding_hint's once-only stop and throwaway_place's note stay open, and
# check_main_session_overlap only notes. mcp_ide judges an `mcp__` call by its own rule (_mcp_call_needs_mcp_ide).
_REFUSING_SCOPE: "dict[str, _Scope]" = {
    "check_write_guard": _Scope(_WRITE_TOOLS | _SHELL_TOOLS),
    "check_git_metadata_guard": _Scope(_WRITE_TOOLS | _SHELL_TOOLS),
    "check_worker_nesting_guard": _Scope(_WORKER_START_TOOLS | {"Bash"}, "worker"),
    "check_worker_write_scope": _Scope(_WRITE_TOOLS | _SHELL_TOOLS | _WORKER_START_TOOLS),  # a start records the scope
    "check_secret_read": _Scope(frozenset({"Read", "Grep"}) | _SHELL_TOOLS),
    "check_outside_root": _Scope(frozenset({"Read", "NotebookRead", "Grep", "Glob"}) | _WRITE_TOOLS | _SHELL_TOOLS),
    "check_worker_docs_ai": _Scope(_WRITE_TOOLS | _SHELL_TOOLS, "worker"),
    "check_worker_git_write": _Scope(frozenset(_SHELL_TOOLS), "worker"),
    "check_cd_git": _Scope(frozenset({"Bash"})),
    "check_inline_substitution": _Scope(frozenset({"Bash"})),
    "check_commit_pathspec": _Scope(frozenset(_SHELL_TOOLS)),
    "check_git_discard": _Scope(frozenset(_SHELL_TOOLS)),
    "check_recursive_delete": _Scope(frozenset(_SHELL_TOOLS)),
    "check_secret_scan": _Scope(frozenset(_SHELL_TOOLS)),
    "check_danger_scan": _Scope(frozenset(_SHELL_TOOLS)),
    "check_deps_scan": _Scope(frozenset(_SHELL_TOOLS)),
    "check_commit_hashes": _Scope(frozenset(_SHELL_TOOLS), "main", text="commit"),
    "check_worker_scope_overlap": _Scope(_WORKER_START_TOOLS, "main"),
    "check_worker_cap": _Scope(None, "worker", frozenset({"SubagentHandback"})),  # a worker can always hand back
    "check_status_poll": _Scope(frozenset({"ReadNotifications", "ListAgents", "TaskOutput"}), "main"),
}

# The row of docs/ai/config.md § Checks that switches a check off, for the texts that name it.
_CHECK_KEYS = {
    "write_guard": "template-write-guard", "git_metadata_guard": "git-metadata-guard",
    "nesting_guard": "worker-nesting-guard", "write_scope": "worker-write-scope", "mcp_ide": "ide-mcp",
    "secret_read": "secret-read", "outside_root": "outside-root", "worker_docs_ai": "worker-docs-ai",
    "worker_git_write": "worker-git-write", "cd_git": "cd-git", "inline_substitution": "inline-substitution",
    "commit_pathspec": "commit-pathspec",
    "git_discard": "git-discard", "recursive_delete": "recursive-delete", "secret_scan": "secret-scan",
    "danger_scan": "security-check", "deps_scan": "security-check", "encoding_hint": "encoding-hint",
    "throwaway_place": "throwaway-place", "commit_hashes": "commit-hashes",
    "worker_scope_overlap": "worker-scope-overlap", "worker_cap": "worker-cap", "status_poll": "status-poll",
    "worker_run_watch": "worker-run-watch",
}


def _judges_call(module_name: str, func_name: str, payload: dict) -> bool:
    """True when the check `func_name` of `module_name` is one that can refuse and judges this very call (its tool,
    its caller, its command: _REFUSING_SCOPE) -- the call that a crash of the check, or the hook's time limit
    reached before the check ran, refuses unchecked."""
    tool_name = payload.get("tool_name")
    if module_name == "mcp_ide":
        # Unlike a crash of mcp_ide (_mcp_call_needs_mcp_ide: a read tool is free), a read tool that takes a path
        # counts here: the running check hands that path to secret-read and outside-root as a plain Read.
        return isinstance(tool_name, str) and (_mcp_call_needs_mcp_ide(tool_name, payload)
                                               or _mcp_read_tool_has_path(tool_name))
    scope = _REFUSING_SCOPE.get(func_name)
    if scope is None or not isinstance(tool_name, str):
        return False
    if scope.tools is None:
        if tool_name in scope.skip:
            return False
    elif tool_name not in scope.tools:
        return False
    if scope.who != "any" and _is_worker(payload) != (scope.who == "worker"):
        return False
    if scope.text:
        tool_input = payload.get("tool_input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        return isinstance(command, str) and scope.text in command
    return True


def _switch_text(module_name: str) -> str:
    """`key: off` for the row that switches the check off, in the words of the refusal texts."""
    key = _CHECK_KEYS.get(module_name)
    return f"`{key}: off`" if key else "its row to `off`"


def _mcp_read_tool_has_path(tool_name: str) -> bool:
    """True for an `mcp__` call of a read-class tool that names a file, a folder or a search root (the tables'
    _READ_TOOL_PATHS, by the tool's name whatever the server, as mcp_ide.py itself reads them). False when the
    tables cannot be used: the crash rule of _mcp_call_needs_mcp_ide decides there."""
    suffix = tool_name[len("mcp__"):].partition("__")[2] if tool_name.startswith("mcp__") else ""
    if not suffix:
        return False
    try:
        tables = importlib.import_module("checks.mcp_ide_tables")
        return tables._tool_class(suffix) == "read" and suffix in tables._READ_TOOL_PATHS
    except Exception:  # noqa: BLE001 -- no tables: nothing to classify with
        return False


def _mcp_call_needs_mcp_ide(tool_name: str, payload: dict) -> bool:
    """True when a *working* checks.mcp_ide.check_mcp_ide could have denied this call -- i.e.
    whether _check_failed's fallback below (mcp_ide broken) must deny it too, rather than letting
    it through the way mcp_ide.py's own final `return 0` would for anything it does not classify
    (review finding 4b: a broken mcp_ide used to deny *every* `mcp__` call, even a plainly
    read-only one on an unrelated server, which is a strictly worse outcome than the bug this check
    exists to guard against). A server with no IDE evidence at all (Gmail, Docs, ...) must stay
    untouched here exactly as it would with a working mcp_ide.

    Judged from checks.mcp_ide_tables -- the class tables mcp_ide.py itself reads, kept in a module
    of their own with nothing in it that can fail -- so a runtime error inside check_mcp_ide() and
    an import error of mcp_ide.py come out the same (the two used
    to differ, exit 2 vs. 0 for the orchestrator's own `create_new_file`): a shell- or
    write-classified tool denies for everyone (a working check can deny the orchestrator there,
    via the .act/ write-guard); an exec-classified one for a worker only (a working check never
    denies the orchestrator there, it only prints a note); a read tool never; an unlisted tool on an
    IDE-named server (checks.session._is_ide_server_name, already loaded by this module's own
    wildcard import above -- the one part of the definition that never depends on mcp_ide.py) for
    a worker only, as the working check would. Only if even the tables module cannot be used is
    every call on an IDE-named server refused, worker or not, reads included: with no table left to
    tell `read_file` from `create_new_file`, "cannot evaluate" denies, and the message names
    doctor.py."""
    if not tool_name.startswith("mcp__"):
        return False
    rest = tool_name[len("mcp__"):]
    server, sep, suffix = rest.partition("__")
    if not sep or not server or not suffix:
        return False  # not even shaped like an MCP tool call
    ide_named = _is_ide_server_name(server)
    try:
        tables = importlib.import_module("checks.mcp_ide_tables")
        tool_class = tables._tool_class(suffix)
    except Exception:  # noqa: BLE001 — not even the tables are usable: nothing left to classify with
        return ide_named
    if tool_class in ("shell", "write"):
        return True
    if tool_class == "exec":
        return _is_worker(payload)
    if tool_class == "read":
        return False
    return ide_named and _is_worker(payload)


def _load(module_name: str, func_name: str):
    """(func, None) when the check is available, (None, reason) when it cannot be used: its module file is
    missing, it fails to import, or the function is not there. A missing file is a failure like the others
    -- a guard whose file was deleted must not be taken for one that is not built yet."""
    try:
        module = importlib.import_module(f"checks.{module_name}")
    except ModuleNotFoundError as exc:
        if exc.name == f"checks.{module_name}":
            return None, f"module file checks/{module_name}.py missing"
        return None, f"import failed: {exc}"
    except Exception as exc:  # noqa: BLE001
        return None, f"import failed: {type(exc).__name__}: {exc}"
    func = getattr(module, func_name, None)
    if not callable(func):
        return None, f"function {func_name} missing"
    return func, None


def _incident_wait() -> float:
    """How long an incident event may wait for the log's append lock: at most the log's own wait, and never so long
    that the hook passes its own time limit (the refusal or exit code that follows is worth more than the event);
    0 when little is left, so the lock is tried once."""
    import incidents  # noqa: E402 -- .act/scripts/ is on sys.path
    remaining = _hook_budget() - (time.monotonic() - _HOOK_STARTED)
    return max(0.0, min(incidents._APPEND_WAIT, remaining - 0.5))


def _note_incident(kind: str, source: str, payload: dict, detail: str = "") -> None:
    """Append one event to the incident log (.act/scripts/incidents.py), handed on as feedback at the next session
    start (names a project chose itself are reduced to `other` there). Identifiers only: the tool name, a shell command's first word when it is a plain word.
    Never raises."""
    try:
        import incidents  # noqa: E402 -- .act/scripts/ is on sys.path
        tool = payload.get("tool_name")
        parts = [detail, tool if isinstance(tool, str) else ""]
        if tool in _SHELL_TOOLS:
            tool_input = payload.get("tool_input")
            parts.append(incidents.command_word(tool_input.get("command") if isinstance(tool_input, dict) else None))
        role = "worker" if payload.get("agent_id") else "main"
        incidents.record(actlib.repo_root(), kind, source, " ".join(part for part in parts if part), role,
                        wait=_incident_wait())
    except Exception:  # noqa: BLE001 -- the log must never change a verdict
        pass


_SLOW_NOTED = False


def _modes_seen() -> "dict[str, str]":
    """checks.common.MODES_SEEN, or an empty dict while that module is not loaded or lacks it (a new
    dispatch.py next to an old common.py in the middle of an update). Never raises."""
    modes = getattr(sys.modules.get("checks.common"), "MODES_SEEN", None)
    return modes if isinstance(modes, dict) else {}


def _hits_seen() -> "dict[str, dict]":
    """checks.common.HITS (what a check in `warn` mode reported about a hit), or an empty dict while that module
    is not loaded or lacks it. Never raises."""
    hits = getattr(sys.modules.get("checks.common"), "HITS", None)
    return hits if isinstance(hits, dict) else {}


# The checks whose `warn` hit means the call went through AND wrote, deleted or committed something: the incident
# log keeps those. A check that reports its hit itself (checks.common._note_hit) decides for its own call; a hint
# to the main session, a worker-count note or a read-only notice is no entry.
_ACTING_CHECKS = frozenset({
    "write_guard", "git_metadata_guard", "write_scope", "worker_docs_ai", "worker_git_write",
    "commit_pathspec", "git_discard", "recursive_delete", "secret_read", "secret_scan",
})


def _payload_target(payload: dict) -> str:
    """The masked class of the file a file tool names (`project/d2`), else "-". Never a name."""
    try:
        tool_input = payload.get("tool_input")
        raw = next((tool_input[key] for key in ("file_path", "notebook_path") if isinstance(tool_input, dict)
                    and isinstance(tool_input.get(key), str)), "")
        common = importlib.import_module("checks.common")
        return common._target_class(raw, actlib.repo_root()) if raw else "-"
    except Exception:  # noqa: BLE001 -- the log must never change a verdict
        return "-"


def _note_check_outcome(module_name: str, payload: dict, result: int, printed: str, modes: "dict[str, str]",
                        hits: "dict[str, dict] | None" = None) -> None:
    """Incident log entries for one finished check: a `warn` hit that let the call through and wrote, deleted or
    read a secret file (the check's own report, else a plain-text note from a check whose row was `warn` and that
    is in _ACTING_CHECKS), a check that ended past 8 s of the harness' 10 s hook limit. A refusal is not an
    incident: the caller sees it at once, and it is only counted (_count_refusal)."""
    if result != 0:
        return
    text = printed.strip()
    hits = hits or {}
    if hits or (text and not text.startswith("{") and "warn" in modes.values()):
        acting = [info for info in hits.values() if isinstance(info, dict) and info.get("acts")]
        if acting:
            _note_incident("warn", module_name, payload, f"{acting[0].get('reason', 'warned')} {acting[0].get('target', '-')}")
        elif not hits and module_name in _ACTING_CHECKS:
            _note_incident("warn", module_name, payload, f"warned {_payload_target(payload)}")
    global _SLOW_NOTED
    if not _SLOW_NOTED and time.monotonic() - _HOOK_STARTED > 8.0:
        _SLOW_NOTED = True  # one row per hook call: the first check that ends past 8 s is the one named
        _note_incident("check-slow", module_name, payload)


def _refusal_class_seen() -> str:
    """checks.common.REFUSAL_CLASS's word for the refusal just returned, or "" (a check that names none, or a
    module not loaded or lacking it). Never raises."""
    classes = getattr(sys.modules.get("checks.common"), "REFUSAL_CLASS", None)
    word = classes.get("class") if isinstance(classes, dict) else None
    return word if isinstance(word, str) else ""


def _count_refusal(module_name: str, payload: dict) -> None:
    """Count one refusal of a check, silently, per check, role and day in usage.json (identifiers only: the
    check's module name and the worker's role name or `main`; no command, no path). A refusal is no incident; the counts go
    out with the feedback or into one line of the act-doctor report. Never raises and never changes the verdict."""
    try:
        import incidents
        if incidents.is_off():
            return  # the switch of the test suites: the project's own counters stay clean
        import usage
        role = "main"
        if payload.get("agent_id"):
            agent_type = payload.get("agent_type")
            role = agent_type if isinstance(agent_type, str) and agent_type else "worker"
        usage.record_refusal(actlib.repo_root(), module_name, role, _refusal_class_seen())
    except Exception:  # noqa: BLE001 -- counting must never change a verdict
        pass


def _is_reader_failure(exc: BaseException) -> bool:
    """True for the failure of the reader of inline interpreter code (checks.inline_code.ReaderFailure): a command
    it could not read to the end is refused by every check that reads write targets, fail-closed guard or not."""
    reader_failure = getattr(sys.modules.get("checks.inline_code"), "ReaderFailure", None)
    return isinstance(reader_failure, type) and isinstance(exc, reader_failure)


def _inline_size_notes() -> "list[str]":
    """The notes of inline programs too large to be read (checks.inline_code.take_size_notes), once per call; []
    when that module was not loaded in this process. Never raises."""
    take = getattr(sys.modules.get("checks.inline_code"), "take_size_notes", None)
    try:
        return list(take()) if callable(take) else []
    except Exception:  # noqa: BLE001 -- a note that fails is no reason to touch the verdict
        return []


def _guard_applies(module_name: str, payload: dict) -> bool:
    """True when a guard of _FAIL_CLOSED that cannot be used refuses this call: the mcp_ide rule for an `mcp__` call,
    what the guard itself judges (_REFUSING_SCOPE, as for the hook's time limit) for the two read guards, else a tool
    of _FAIL_CLOSED_TOOLS."""
    tool_name = payload.get("tool_name")
    if module_name == "mcp_ide":
        # mcp_ide is only ever this check's business for an actual `mcp__...` call (see
        # mcp_ide.check_mcp_ide's own early `return 0` for anything else) — an unrelated Bash/
        # Write/Agent call must never be denied just because this one, unrelated check is broken
        # (review finding 4a). Within an MCP call, fail closed only where a working check would
        # actually have looked at all (_mcp_call_needs_mcp_ide, review finding 4b) — a plainly
        # read-only or unrecognized MCP tool passes through the same as mcp_ide.py's own final
        # `return 0` would for it, broken check or not.
        return isinstance(tool_name, str) and _mcp_call_needs_mcp_ide(tool_name, payload)
    if module_name in _READ_GUARD_FUNCS:
        return _judges_call(module_name, _READ_GUARD_FUNCS[module_name], payload)
    return tool_name in _FAIL_CLOSED_TOOLS


def _check_failed(module_name: str, reason: str, payload: dict, reader_failure: bool = False,
                  func_name: str = "", crashed: bool = False) -> int:
    """The verdict for a check that could not be used: refused when it is a guard of _FAIL_CLOSED, or a check that
    can refuse and judges this call (_judges_call); otherwise let through with a report. `crashed`
    is an exception raised by a check that loaded (its class is named, never its text, which may hold part of the
    command); a check that could not be loaded is named with its whole reason."""
    tool_name = payload.get("tool_name")
    if module_name in _FAIL_CLOSED:
        applies = _guard_applies(module_name, payload)
    else:
        applies = tool_name in _FAIL_CLOSED_TOOLS  # only meant for a reader failure, below
    reason = " ".join(str(reason).split())[:_MAX_FAILURE_REASON]
    _note_incident("check-error", module_name, payload, reason.split(":")[0])  # the exception class only, never its text
    if (module_name in _FAIL_CLOSED or reader_failure) and applies:
        switch = ""
        if crashed and module_name in _READ_GUARD_FUNCS:  # the row can switch it off while it can be loaded
            switch = f"; to switch it off set {_switch_text(module_name)} in docs/ai/config.md § Checks"
        print(f"[act] check {module_name} failed ({reason}) — refusing to be safe; "
              f"{tool_name} stays refused until the check works again{switch}, ask the owner to run "
              ".act/scripts/doctor.py (with the `!` prefix)", file=sys.stderr)
        return 2
    if module_name not in _FAIL_CLOSED and not reader_failure and _judges_call(module_name, func_name, payload):
        if crashed:
            detail = f"{reason.split(':')[0]}; switch it off with {_switch_text(module_name)} in docs/ai/config.md § Checks"
        else:
            detail = f"{reason}; `off` does not help while it cannot be loaded"
        print(f"[act] check {module_name} failed ({detail}) — the {tool_name} call it was to look at is refused "
              "unchecked; run it again once the check works, or ask the owner to run .act/scripts/doctor.py "
              "(with the `!` prefix)", file=sys.stderr)
        return 2
    text = (f"[act] check {module_name} skipped ({reason}) — it did not look at this "
            f"{tool_name if isinstance(tool_name, str) else 'tool'} call; run .act/scripts/doctor.py")
    print(text, file=sys.stderr)
    _CHECK_FAILURES.append(text)
    return 0


def _build_parse(payload: dict) -> "object | None":
    """The checks.command_parse.Parse of a Bash or PowerShell call, else None. A module that cannot be
    imported or a construction that raises gives None: the checks then read the command themselves."""
    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if tool_name not in ("Bash", "PowerShell") or not isinstance(command, str):
        return None
    try:
        module = importlib.import_module("checks.command_parse")
        return module.Parse(tool_name, command)
    except Exception:  # noqa: BLE001 - never fails the dispatcher
        return None


_BUDGET_MARGIN = 1.0  # seconds before the shell's time limit (ACT_HOOK_LEFT) after which no further check starts


def _fixed_hook_budget() -> float:
    """checks.common._HOOK_BUDGET (8 s of the harness' 10), or 8.0 while that module is not loaded or lacks it:
    the budget the checks derive their own deadlines from when the shell passed no time limit."""
    value = getattr(sys.modules.get("checks.common"), "_HOOK_BUDGET", 8.0)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 8.0


def _hook_budget() -> float:
    """Seconds of this hook call after which no further check starts: _fixed_hook_budget(); with the time the shell
    gave this process (ACT_HOOK_LEFT, decimal seconds, a positive number) never more than that minus _BUDGET_MARGIN
    (the interpreter start before _HOOK_STARTED eats into the margin), so that the budget ends the checks (exit 2 for
    a call a check that did not run could have refused) before the shell ends this process (and lets the call
    through). The stack dump (_STACK_MARGIN) comes later than that."""
    budget = _fixed_hook_budget()
    try:
        left = float(os.environ.get("ACT_HOOK_LEFT", ""))
    except ValueError:
        return budget
    return min(budget, left - _BUDGET_MARGIN) if 0.0 < left < float("inf") else budget


def _checks_started() -> float:
    """The start time handed to the checks as payload["_act_hook_started"]: _HOOK_STARTED, moved back by what the
    shortened budget (_hook_budget) lacks of the fixed one, so that every deadline a check derives from it (its start
    plus a fixed budget) ends at the shortened budget as well. Without ACT_HOOK_LEFT it is _HOOK_STARTED itself."""
    return _HOOK_STARTED - max(0.0, _fixed_hook_budget() - _hook_budget())


def _hook_time_limit(remaining: "tuple[tuple[str, str], ...]", payload: dict) -> int:
    """The hook's own time is used up, so the checks in `remaining` do not run. Returns the exit code: 2 when one
    of them can refuse and would have looked at this call (refused unchecked, naming the checks that did not run
    and how to switch one off), else 0 with one line naming the checks that did not run, reported with the check
    failures of the call (_CHECK_FAILURES) -- a spent budget is never a silent pass."""
    names = list(dict.fromkeys(module for module, _func in remaining))
    budget = _hook_budget()
    refusing = [module for module, func in remaining if _judges_call(module, func, payload)]
    timing = _timing_text()
    if not refusing:
        # Not a plain print: PreToolUse's stdout is transcript-only on an allowed call. Like a skipped check it is
        # reported to the human as systemMessage and left for this call's PostToolUse (_report_check_failures).
        _CHECK_FAILURES.append(f"[act] {', '.join(names)} not run (hook time limit {budget:g} s) -- {timing}")
        return 0
    refusing = list(dict.fromkeys(refusing))
    tool_name = payload.get("tool_name")
    switches = ", ".join(f"{module} {_switch_text(module)}" for module in refusing)
    print(f"[act] hook time limit {budget:g} s used up before these checks ran: {', '.join(names)}; the "
          f"{tool_name if isinstance(tool_name, str) else 'tool'} call is refused unchecked. Run the command again. "
          f"To switch a check off, set its row in docs/ai/config.md § Checks ({switches}). Timing: {timing}.",
          file=sys.stderr)
    return 2


# Watchdog for a path to another computer. On Windows a file access to `//host/share/...` (stat, realpath, resolve,
# exists, a git call in that folder) waits for the network, about 21 s for a host that does not answer, and the hook
# has 10 s: a check that waits there ends in the shell's emergency exit, which lets the call through unchecked. So when
# the call itself names such a path (PreToolUse only, Windows only), one daemon thread waits until the hook's budget
# (_hook_budget) is used up; if a check (or its preparation) still runs then, it refuses the call and ends the process
# at once (os._exit works from a thread while the main thread waits in the file system). A call that names no such
# path starts no thread. Output goes to the real descriptors 1 and 2: the main thread has replaced sys.stdout and
# sys.stderr by then. The thread and the regular end exclude each other with _WATCH_LOCK, so never both write.
_REMOTE_PATH_RE = re.compile(
    # a `//` run starts a path after `file:`, `FileSystem::`, a single-letter option (`-C//host/x`) or a character that
    # cannot end a word of a URL or path; after any other (`https:`, `a`, `$X`, `~`, `.`) it is no path to another computer
    r"(?:(?i:\bfile:|\bFileSystem::)|(?<=\s-[A-Za-z])|(?<=\A-[A-Za-z])|(?<![\w.~$:)\]}/\\-]))"
    r"[/\\]{2,}(?:[?.][/\\](?i:unc)[/\\])?"  # `//`, `\\`, and the `\\?\UNC\` form
    r"(?P<host>\w[\w.\-]*|\[[\w:.%]{1,64}\])"  # a name, or an address in square brackets
    r"(?:@(?i:ssl|\d{1,5})){0,2}"  # `\\host@SSL\share`, `\\host@8080\share`
    r"[/\\][^\s\"'`<>|;&()]{0,120}")
_WATCH_MAX_CANDIDATES = 200  # candidates of one text whose host is looked at
_WATCH_MAX_NODES = 50000  # values of tool_input that are looked at
_WATCH_POLL = 0.05  # seconds between two looks at the state once the budget is used up
_WATCH_LOCK = threading.Lock()
_WATCH_STOP = threading.Event()  # set under _WATCH_LOCK at the regular end: the thread does nothing any more
_WATCH_ARMED = False
_WATCH_CHECK: "str | None" = None  # what runs now (a check, or the preparation of the checks); None between two checks
_WATCH_VERDICT: "int | None" = None  # None while the checks run, then 0 (allowed) or 2 (refused)
_WATCH_SINK: "tuple[_StderrTee | None, io.StringIO] | None" = None  # (Copilot's stderr copy, held stdout) of main()


def _watch_running(what: "str | None") -> None:
    global _WATCH_CHECK
    _WATCH_CHECK = what


def _host_is_remote(host: str) -> bool:
    """checks.shell_targets._is_remote_unc for the host of a path found in the text; False when that module cannot be
    used (the watchdog then does not arm)."""
    try:
        from pathlib import PureWindowsPath
        from checks import shell_targets
        return bool(shell_targets._is_remote_unc(PureWindowsPath("\\\\" + host + "\\share")))
    except Exception:  # noqa: BLE001 -- never changes the verdict of the call
        return False


def _remote_path_in(text: str) -> "str | None":
    """The first path to another computer that `text` shows (`//host/x`, `\\\\host\\x`, `\\\\?\\UNC\\host\\x`,
    `file://host/x`), else None. A URL with another scheme, `//localhost/...` and this computer's own name are no
    such path (shell_targets._is_remote_unc decides over the host). Linear in the length of `text`; never raises."""
    try:
        if "//" not in text and "\\\\" not in text and "/\\" not in text and "\\/" not in text:
            return None
        verdicts: "dict[str, bool]" = {}
        for count, match in enumerate(_REMOTE_PATH_RE.finditer(text)):
            if count >= _WATCH_MAX_CANDIDATES:
                break
            host = match.group("host").lower()
            if host not in verdicts:
                verdicts[host] = _host_is_remote(host)
            if verdicts[host]:
                return match.group(0)
    except Exception:  # noqa: BLE001
        pass
    return None


def _remote_path_in_input(tool_input: object) -> "str | None":
    """The first path to another computer in any text value of `tool_input`, lists and objects inside included."""
    pending: "list[object]" = [tool_input]
    seen = 0
    while pending and seen < _WATCH_MAX_NODES:
        item = pending.pop()
        seen += 1
        if isinstance(item, str):
            found = _remote_path_in(item)
            if found is not None:
                return found
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
    return None


def _arm_watchdog(payload: dict) -> None:
    """Start the watchdog thread once per hook run when the call names a path to another computer (Windows). Never
    raises; a failure here leaves the call as it was."""
    global _WATCH_ARMED
    if _WATCH_ARMED or sys.platform != "win32":
        return
    try:
        path = _remote_path_in_input(payload.get("tool_input"))
        if path is None:
            return
        budget = _hook_budget()
        thread = threading.Thread(target=_watchdog_run, args=(path, budget, _HOOK_STARTED + budget),
                                  name="act-watchdog", daemon=True)
        thread.start()
        _WATCH_ARMED = True
    except Exception:  # noqa: BLE001 -- the call goes on without the watchdog
        pass


def _watch_verdict(result: int) -> None:
    """The checks have ended with `result`: from now on the thread sees a verdict instead of a running check."""
    global _WATCH_VERDICT, _WATCH_CHECK
    if not _WATCH_ARMED:
        return
    with _WATCH_LOCK:
        _WATCH_VERDICT = 0 if result == 0 else 2
        _WATCH_CHECK = None


def _watch_disarm() -> None:
    """The regular end of the hook run: after this the thread never writes or exits."""
    if _WATCH_ARMED:
        with _WATCH_LOCK:
            _WATCH_STOP.set()


def _write_fd(descriptor: int, text: str) -> None:
    data = text.encode("utf-8", "replace")
    try:
        while data:
            data = data[os.write(descriptor, data):]
    except OSError:
        pass


def _watchdog_run(path: str, budget: float, due: float) -> None:
    """The thread: waits until `due` (the budget is used up), then acts once, or never."""
    try:
        while True:
            left = due - time.monotonic()
            if left > 0:
                if _WATCH_STOP.wait(left):
                    return
                continue
            with _WATCH_LOCK:
                if _WATCH_STOP.is_set() or _WATCH_VERDICT == 0:
                    return  # the call ended in time, or it is allowed and the shell's emergency exit decides as before
                if _WATCH_VERDICT is not None or _WATCH_CHECK is not None:
                    _watchdog_fire(path, budget)
            if _WATCH_STOP.wait(_WATCH_POLL):  # between two checks: the chain ends by itself within moments
                return
    except Exception:  # noqa: BLE001 -- a failure of the watchdog never changes the verdict
        return


def _watchdog_fire(path: str, budget: float) -> None:
    """Called under _WATCH_LOCK: refuse the call and end the process (exit 2). Does not return."""
    tee, held = _WATCH_SINK if _WATCH_SINK is not None else (None, None)
    try:
        if _WATCH_VERDICT is None:
            what = _WATCH_CHECK or "a check"
            shown = " ".join(path.split())[:160]
            text = (f"[act] hook time limit {budget:g} s ran out while {what} was still running, and this call names a "
                    f"path on another computer ({shown}): reaching it can take longer than the hook has, so the call is "
                    "refused unchecked. Run it without that path, or from a computer that can reach it; the owner can "
                    "also run the command with the `!` prefix.")
            _write_fd(2, text + "\n")
            if tee is not None:
                _write_fd(1, json.dumps({"permissionDecision": "deny", "permissionDecisionReason": text}) + "\n")
        else:  # refused already, and something after the verdict (an observer) hangs: the refusal stays one
            try:
                sys.stderr.flush()
            except Exception:  # noqa: BLE001
                pass
            if tee is not None:
                reason = _copilot_reason(tee.text(), held.getvalue() if held is not None else "", 2)
                _write_fd(1, json.dumps({"permissionDecision": "deny", "permissionDecisionReason": reason}) + "\n")
            elif held is not None and held.getvalue():
                _write_fd(1, held.getvalue())
        _watchdog_dump()
    finally:
        os._exit(2)


def _watchdog_dump() -> None:
    """The stacks of all threads into the open stack log (_arm_stack_dump), when there is one."""
    try:
        if _stack_log is None:
            return
        import faulthandler
        os.write(_stack_log.fileno(), f"[act] watchdog ended the hook while {_WATCH_CHECK or 'a verdict was out'}\n".encode())
        faulthandler.dump_traceback(file=_stack_log, all_threads=True)
    except Exception:  # noqa: BLE001
        pass


def _copilot_reason(stderr_text: str, held_text: str, code: int) -> str:
    """Copilot's `permissionDecisionReason`: what the checks said on stderr, then what they printed on stdout."""
    parts = (stderr_text.strip(), held_text.strip())
    return "\n".join(part for part in parts if part) or f"blocked by an act check (exit code {code})"


def _timing_text() -> str:
    """The seconds since the hook started and when this call's first check began (one decimal), for the
    time-limit messages: '<e> s since the hook started, the first check began at <f> s', or '... before any check
    began' while _FIRST_CHECK_AT is still None."""
    elapsed = time.monotonic() - _HOOK_STARTED
    if _FIRST_CHECK_AT is None:
        return f"{elapsed:.1f} s since the hook started, before any check began"
    return f"{elapsed:.1f} s since the hook started, the first check began at {_FIRST_CHECK_AT:.1f} s"


def _mark_first_check() -> None:
    """Remember, once per call, the time (relative to _HOOK_STARTED) at which the first check began."""
    global _FIRST_CHECK_AT
    if _FIRST_CHECK_AT is None:
        _FIRST_CHECK_AT = time.monotonic() - _HOOK_STARTED


# ---------------------------------------------------------------------------
# Package check modules
# ---------------------------------------------------------------------------
#
# A package installed in the project (an entry in `.act-lock.json` § packages, folder `.act-local/packages/<id>/`)
# may bring check modules: `<side>/hooks/checks/<module>.py`, <side> being `pre-template` or `post-template`, the
# module named `<id with _ for ->_<name>`. Only the files the lock entry lists under `files` count; a folder without
# a lock entry (a package that is only resting there) is never read.
#
# Interface, the same as a template PreToolUse check: the module defines `check_<module>(payload: dict) -> int`
# (<module> as in the file name, e.g. `acme_deny.py` defines `check_acme_deny`), 0 = allow, anything else = refuse
# the call. Text the check prints to stderr is the reason shown to the model (print it before returning a refusal);
# text on stdout is a note, as for a template check. The payload is a deep copy of the hook payload (tool_name,
# tool_input, cwd, session_id, ...): changing it changes nothing for any other check. A package check can refuse
# or note, never allow: the template guards its verdict against the module's return value (0 never overrules a
# template check; the first refusal ends the call) and against changes to the payload copy. It does not guard
# against what code can do: a package check module is code the owner installed, trusted like `install.py` (it can
# end the process, replace a module, set the environment). The guarantee before that is the plan, the static scan
# and the signature of `packages.py`.
#
# Loading: the file is read once, its hash (the lock's, over the LF form) compared with the lock's, and exactly
# those bytes are compiled and run, as module `actpkg_<id>_<module>` (never a name a template import finds). A
# module that is missing, differs from the lock, or whose package folder is gone is not loaded; one note per module
# reaches the model at the first call of each session (the incident of a broken package, not a refusal), naming the
# package, the module and the fix (the owner runs `! python .act/scripts/packages.py remove <id>`, or `add <id>` again).
#
# Failure: an exception while compiling, importing or running a module, a missing function or a return value that
# is no int refuses the call with a message naming the package, the module and the exception class (never a
# value of the payload). A module runs in a daemon thread with a time limit of _PACKAGE_CHECK_LIMIT seconds, and
# never past the hook's budget; past it the call is refused with "timed out" and the dispatcher goes on at once,
# it never waits for the module. A package check that could not run is never a pass.

_PACKAGE_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
_PACKAGE_MODULE_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_PACKAGE_SIDES = ("pre-template", "post-template")
_PACKAGE_CHECK_LIMIT = 2.0  # seconds one package check may take (never more than the hook budget still left)
_PACKAGE_NOTE_DIR = "package-notes"  # .act-local/<this>/<session id>.json: the broken modules already noted
_PACKAGE_NOTE_TTL = 7 * 86400.0  # seconds a session's note file stays
_PACKAGE_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_PACKAGE_NOTES: "list[tuple[str, str]]" = []  # (key, text) of the broken package modules found by this call


class _PackageLockUnusable(Exception):
    """The lock cannot be read, or its `packages` is no object, while package folders exist: the call is refused
    (what the package check modules would have judged cannot be told). The text names the folders."""


class _PackageCheck(NamedTuple):
    package: str
    module: str
    path: str
    source: bytes


def _package_fix(package_id: str) -> str:
    # the owner types it into the session himself: the `!` prefix runs it even while every tool call is refused
    return (f"the owner runs `! python .act/scripts/packages.py remove {package_id}` "
            f"(or `add {package_id}` again)")


def _package_folders(root: Path) -> "list[str]":
    """The names of the package folders in `.act-local/packages/` of `root` (a folder whose name does not start
    with a dot; `.staging` and the like are no package); [] when there is none or the folder cannot be listed
    because it does not exist. Never raises for a missing folder."""
    folder = root / ".act-local" / "packages"
    try:
        return sorted(entry.name for entry in folder.iterdir() if not entry.name.startswith(".") and entry.is_dir())
    except FileNotFoundError:
        return []
    except NotADirectoryError:
        return []


def _load_package_checks(root: Path) -> "tuple[list[_PackageCheck], list[_PackageCheck]]":
    """The package check modules of the project at `root`, (pre-template ones, post-template ones), each verified
    against the lock and holding the bytes that were verified. A module that cannot be loaded adds its note to
    _PACKAGE_NOTES and is left out. Reads only what the lock lists, from folders that have a lock entry."""
    pre: "list[_PackageCheck]" = []
    post: "list[_PackageCheck]" = []
    raw = actlib._raw_packages(root)
    if raw is None and os.path.lexists(root / ".act-lock.json"):
        # The lock is there but unreadable (a merge conflict, a broken edit), or its `packages` is no object: which
        # packages are active is unknown. Package folders in the project make that a refusal, as for a loader crash;
        # a project with none loses nothing by it and gets one note per session.
        folders = _package_folders(root)
        if folders:
            raise _PackageLockUnusable(", ".join(folders))
        _PACKAGE_NOTES.append((".act-lock.json", (
            "[act] .act-lock.json cannot be read, or its `packages` entry is not an object, so the package check "
            "modules of this project cannot be told; no package folder is in .act-local/packages/, so nothing is "
            "refused. The owner repairs the file (resolve a merge conflict, or restore it with "
            "`! git checkout -- .act-lock.json`).")))
    packages = {str(key): value for key, value in (raw or {}).items() if isinstance(value, dict)}
    for package_id in sorted(packages):
        files = packages[package_id].get("files")
        if not isinstance(files, dict):
            continue
        modules = []
        for rel, recorded in sorted(files.items()):
            parts = str(rel).split("/")
            if (len(parts) == 4 and parts[0] in _PACKAGE_SIDES and parts[1] == "hooks" and parts[2] == "checks"
                    and parts[3].endswith(".py")):
                modules.append((parts[0], str(rel), parts[3][:-3], recorded))
        if not modules:
            continue
        folder = root / ".act-local" / "packages" / package_id
        if not _PACKAGE_ID_RE.match(package_id) or not folder.is_dir():
            _PACKAGE_NOTES.append((package_id, (
                f"[act] package {package_id}: its folder .act-local/packages/{package_id}/ is missing, so its check "
                f"modules are not loaded and the calls they would judge are not checked by them; "
                f"{_package_fix(package_id)}")))
            continue
        for side, rel, module, recorded in modules:
            reason = ""
            data = b""
            if not _PACKAGE_MODULE_RE.match(module) or not isinstance(recorded, str):
                reason = "its lock entry is not valid"
            else:
                try:
                    data = (folder / rel).read_bytes()
                except OSError:
                    reason = "its file is missing or cannot be read"
                else:
                    if actlib.lock_hash(data) != recorded:
                        reason = "its file differs from the lock"
            if reason:
                _PACKAGE_NOTES.append((f"{package_id}/{module}", (
                    f"[act] package {package_id}: check module {module} is not loaded ({reason}), so the calls it "
                    f"would judge are not checked by it; {_package_fix(package_id)}")))
                continue
            (pre if side == "pre-template" else post).append(
                _PackageCheck(package_id, module, str(folder / rel), data))
    return pre, post


def _run_package_check(check: _PackageCheck, payload: dict) -> int:
    """Run one package check on a copy of `payload`: 0 = allow, 2 = refused (reason on stderr). Never raises."""
    who = f"package {check.package} check {check.module}"
    name = f"actpkg_{check.package.replace('-', '_')}_{check.module}"
    left = _hook_budget() - (time.monotonic() - _HOOK_STARTED)
    if left <= 0.1:
        print(f"[act] {who} did not run: the hook time limit of {_hook_budget():g} s is used up; the call is "
              "refused unchecked. Run it again.", file=sys.stderr)
        return 2
    limit = min(_PACKAGE_CHECK_LIMIT, left)
    outcome: dict = {}
    call_payload = copy.deepcopy(payload)

    def work() -> None:
        try:
            program = compile(check.source, check.path, "exec", dont_inherit=True)
            module = types.ModuleType(name)
            module.__file__ = check.path
            sys.modules[name] = module
            exec(program, module.__dict__)  # noqa: S102 -- the verified bytes of a package the owner installed
            func = getattr(module, f"check_{check.module}", None)
            if not callable(func):
                outcome["missing"] = True
                return
            outcome["result"] = func(call_payload)
        except BaseException as exc:  # noqa: BLE001 -- SystemExit and the like end the module, never the dispatcher
            outcome["error"] = type(exc).__name__

    real_stdout, real_stderr = sys.stdout, sys.stderr
    out, err = io.StringIO(), io.StringIO()
    thread = threading.Thread(target=work, name=name, daemon=True)
    started = False
    sys.stdout, sys.stderr = out, err
    try:
        thread.start()
        started = True
        thread.join(limit)
    except RuntimeError as exc:
        outcome["error"] = type(exc).__name__
    finally:
        sys.stdout, sys.stderr = real_stdout, real_stderr
    fix = _package_fix(check.package)
    if started and thread.is_alive():
        _note_incident("check-error", name[:40], payload, "timeout")
        print(f"[act] {who} timed out after {limit:g} s -- the call is refused unchecked; {fix}", file=sys.stderr)
        return 2
    sys.modules.pop(name, None)
    if "error" in outcome or outcome.get("missing") or "result" not in outcome:
        reason = (f"raised {outcome['error']}" if "error" in outcome
                  else f"has no function check_{check.module}" if outcome.get("missing") else "did not finish")
        _note_incident("check-error", name[:40], payload, outcome.get("error", "failed"))
        print(f"[act] {who} failed ({reason}) -- the call is refused unchecked; {fix}", file=sys.stderr)
        return 2
    result = outcome["result"]
    if not isinstance(result, int):
        print(f"[act] {who} failed (returned {type(result).__name__}, not an int) -- the call is refused "
              f"unchecked; {fix}", file=sys.stderr)
        return 2
    if result == 0:
        sys.stdout.write(out.getvalue())
        sys.stderr.write(err.getvalue())
        return 0
    reason_text = " ".join((err.getvalue() or out.getvalue()).split())[:1500]
    print(f"[act] {who} refused this call" + (f": {reason_text}" if reason_text else " (it gave no reason)"),
          file=sys.stderr)
    return 2


def _package_checks_not_run(checks: "list[_PackageCheck]") -> int:
    """The hook's time is used up before these package checks could run: they can refuse, so the call is refused
    unchecked (2); 0 when there are none."""
    if not checks:
        return 0
    names = ", ".join(f"{check.package}:{check.module}" for check in checks)
    print(f"[act] hook time limit {_hook_budget():g} s used up before the package checks ran: {names}; the "
          "call is refused unchecked. Run it again.", file=sys.stderr)
    return 2


def _deliver_package_notes(payload: dict, refused: bool) -> None:
    """The notes of broken package modules (_PACKAGE_NOTES), once per session: on an allowed call they go with the
    check failures (the human's systemMessage and, from this call's PostToolUse, the model's context), on a refused
    one to stderr, which the model reads for a refusal. A session that has no usable id gets them on every call.
    Never raises."""
    if not _PACKAGE_NOTES:
        return
    try:
        marker = None
        noted: set = set()
        session = payload.get("session_id")
        if isinstance(session, str) and _PACKAGE_SESSION_RE.match(session):
            candidate = _QUEUE_ROOT / ".act-local" / _PACKAGE_NOTE_DIR / f"{session}.json"
            if actlib.local_write_ok(_QUEUE_ROOT, candidate):
                marker = candidate
                try:
                    data = json.loads(marker.read_text(encoding="utf-8"))
                    noted = set(data.get("noted", [])) if isinstance(data, dict) else set()
                except (OSError, ValueError):
                    noted = set()
        fresh = [(key, text) for key, text in dict(_PACKAGE_NOTES).items() if key not in noted]
        if not fresh:
            return
        texts = [text for _key, text in fresh]
        if refused:
            print("\n".join(texts), file=sys.stderr)
        else:
            _CHECK_FAILURES.extend(texts)
        if marker is not None:
            from checks.state_files import write_json_atomic
            write_json_atomic(marker, {"noted": sorted(noted | {key for key, _text in fresh})})
            _prune_package_notes(marker.parent)
    except Exception as exc:  # noqa: BLE001 -- a note that cannot be kept must never change a verdict
        print(f"[act] package notes not kept ({type(exc).__name__})", file=sys.stderr)


def _prune_package_notes(folder: Path) -> None:
    """Remove the session note files older than _PACKAGE_NOTE_TTL; best effort."""
    try:
        for entry in folder.glob("*.json"):
            if time.time() - entry.stat().st_mtime > _PACKAGE_NOTE_TTL:
                entry.unlink()
    except OSError:
        pass


def _run_rewritten(payload: dict, rewrite: object, module_name: str, already: bool) -> "tuple[int, str | None]":
    """A check asked for the call to be rewritten (payload["_act_rewrite"]): run the rewritten call through every
    PreToolUse check from the start, the package checks included, and hand the rewrite back only when all of them let
    it pass (_REWRITE); a refusal there is the refusal of the call, with that check's own text. Once per call: a
    rewrite asked for by a run that is itself the rewritten one is refused, and so is one that is no well-formed
    command or that the host of this hook does not take (only Claude Code reads `updatedInput`)."""
    global _REWRITE
    command = rewrite.get("command") if isinstance(rewrite, dict) else None
    note = rewrite.get("note") if isinstance(rewrite, dict) else None
    tool_input = payload.get("tool_input")
    if already or hook_host() != "" or not isinstance(tool_input, dict) or not isinstance(command, str) \
            or not command.strip() or not isinstance(note, str):
        print(f"[act] check {module_name} asked to rewrite the call, which is not possible here (a second rewrite, "
              "another host or no command) -- the call is refused unchanged; run it in the form the check names",
              file=sys.stderr)
        return 2, module_name
    rewritten = dict(payload, tool_input=dict(tool_input, command=command))
    _arm_watchdog(rewritten)  # the rewritten call may name a path the first one did not (a no-op when armed already)
    code, denied_by = _run_checks(rewritten, rewritten_run=True)
    if code == 0:
        _REWRITE = {"command": command, "note": note}
    return code, denied_by


def _run_checks(payload: dict, rewritten_run: bool = False) -> "tuple[int, str | None]":
    """(exit code, denying module's name) — the name is None on allow (exit code 0), and passed on
    to _run_pre_tool_use_observers so checks.event_log.observe can name the check that denied
    instead of only recording that *some* check did. `rewritten_run`: this is the run of a call a check rewrote
    (_run_rewritten); the checks see payload["_act_rewritten"] and rewrite nothing again."""
    _watch_running("the preparation of the checks")
    # a copy, never the caller's own dict (same stance as _run_pre_tool_use_observers): the checks
    # see the hook's own start for their shared time budget, the observers and the log do not
    checked_payload = dict(payload, _act_hook_started=_checks_started())
    if rewritten_run:
        checked_payload["_act_rewritten"] = True
    parse = _build_parse(payload)
    if parse is not None:
        checked_payload["_act_parse"] = parse  # one reading of the command for all checks of this call
    package_pre: "list[_PackageCheck]" = []
    package_post: "list[_PackageCheck]" = []
    _PACKAGE_NOTES.clear()
    try:
        package_pre, package_post = _load_package_checks(_QUEUE_ROOT)
    except _PackageLockUnusable as exc:
        _note_incident("check-error", "package_loader", payload, "LockUnusable")
        print("[act] .act-lock.json cannot be read, or its `packages` entry is not an object, while package folders "
              f"are in .act-local/packages/ ({exc}) -- which packages are active is unknown, so the call is refused "
              "unchecked. The owner repairs the lock (resolve the merge conflict, or restore it with "
              "`! git checkout -- .act-lock.json`, or by hand), or moves the folders out of .act-local/packages/ if "
              "the packages are no longer wanted",
              file=sys.stderr)
        return 2, "package_loader"
    except Exception as exc:  # noqa: BLE001 -- a crashed loader refuses, like a crashed check: never a silent pass
        _note_incident("check-error", "package_loader", payload, type(exc).__name__)
        print(f"[act] package check modules could not be loaded ({type(exc).__name__}) -- the call is refused "
              "unchecked; the owner runs `! python .act/scripts/packages.py list`, then "
              "`! python .act/scripts/packages.py remove <id>` (or `add <id>` again) for the package at fault",
              file=sys.stderr)
        return 2, "package_loader"
    global _FIRST_CHECK_AT
    _FIRST_CHECK_AT = None
    _watch_running(None)
    for check in package_pre:
        _mark_first_check()
        _watch_running(f"package check {check.package}:{check.module}")
        result = _run_package_check(check, payload)
        _watch_running(None)
        if result != 0:
            return result, f"package:{check.package}:{check.module}"
    for position, (module_name, func_name) in enumerate(_PRE_TOOL_USE_CHECKS):
        if time.monotonic() - _HOOK_STARTED >= _hook_budget():
            code = _hook_time_limit(_PRE_TOOL_USE_CHECKS[position:], payload) or _package_checks_not_run(package_post)
            return (code, "hook_time_limit") if code else (0, None)
        _mark_first_check()
        _watch_running(f"check {module_name}")
        func, reason = _load(module_name, func_name)
        failed = False
        if func is None:
            failed = True
            result = _check_failed(module_name, reason or "check not available", payload, func_name=func_name)
        else:
            _modes_seen().clear()
            _hits_seen().clear()
            getattr(sys.modules.get("checks.common"), "REFUSAL_CLASS", {}).clear()
            real_stdout, printed = sys.stdout, io.StringIO()
            sys.stdout = printed  # what the check prints is passed on below, and looked at for a `warn` hit
            try:
                result = func(checked_payload)
            except Exception as exc:  # noqa: BLE001
                failed = True  # _check_failed has logged check-error; a refusal row on top would double it
                result = _check_failed(module_name, f"{type(exc).__name__}: {exc}", payload, _is_reader_failure(exc),
                                       func_name, crashed=True)
            finally:
                sys.stdout = real_stdout
            sys.stdout.write(printed.getvalue())
            if not failed:
                _note_check_outcome(module_name, payload, result, printed.getvalue(), dict(_modes_seen()),
                                    dict(_hits_seen()))
        _watch_running(None)
        if result != 0:
            if not failed:
                _count_refusal(module_name, payload)
            return result, module_name
        asked = checked_payload.pop("_act_rewrite", None)
        if asked is not None and not failed:
            return _run_rewritten(payload, asked, module_name, rewritten_run)
    for check in package_post:
        _watch_running(f"package check {check.package}:{check.module}")
        result = _run_package_check(check, payload)
        _watch_running(None)
        if result != 0:
            return result, f"package:{check.package}:{check.module}"
    return 0, None


def _run_observers(event: str, payload: dict) -> None:
    for module_name, func_name in _OBSERVERS:
        if event == "UserPromptSubmit" and module_name in _PROMPT_HINT_OBSERVERS:
            continue  # run by the synchronous `UserPromptSubmit --act-check` invocation, once per prompt
        func, _reason = _load(module_name, func_name)
        if func is None:
            continue
        try:
            func(event, payload)
        except Exception:  # noqa: BLE001 — an observer must never break the hook chain
            pass


def _run_observers_merged(event: str, payload: dict) -> None:
    """UserPromptSubmit of the plain (async) entry: an observer may print a hookSpecificOutput JSON object;
    two objects back to back would not be valid output. (tips and context_hint, the two that do, run in the
    `--act-check` invocation and are skipped by _run_observers.) Capture what the observers
    print, merge every additionalContext text into one object (_merge_hook_output), print that. Anything that is not such
    an object (plain text, JSON of another shape) is printed after it unchanged. Whatever goes wrong
    while merging, the captured output is printed as it was; this never raises."""
    real = sys.stdout
    buffer = io.StringIO()
    sys.stdout = buffer
    try:
        _run_observers(event, payload)
    finally:
        sys.stdout = real
    captured = buffer.getvalue()
    if not captured.strip():
        return
    merged = _merge_hook_output(captured, event)
    try:
        sys.stdout.write(merged)
    except Exception:  # noqa: BLE001
        pass


def _run_pre_tool_use_observers(payload: dict, denied: bool, denied_by: "str | None" = None) -> None:
    """PreToolUse's own observer run: a call one of _PRE_TOOL_USE_CHECKS
    denies must never be counted by usage.py's role/skill/script/checklist counters, nor logged as
    an unqualified success — the fix is to run the observers *after* _run_checks, for this one
    event only, and skip every counting observer outright when the call was denied.

    Allowed call (denied=False): unchanged behavior, every observer in _OBSERVERS runs exactly as
    it always has (_run_observers(event, payload)).

    Denied call (denied=True): only checks.event_log.observe still runs (R-safe-block: every
    block is logged, even a harmless one) — with payload["_act_denied"] = True and, when known,
    payload["_act_denied_by"] = denied_by (the module name from _run_checks, e.g. "encoding_hint")
    set on a *copy* of payload (never mutate the caller's own dict) so it can log the line as a
    denial naming which check denied it, rather than as a "delegate"/DEBUG "tool" line or an
    unqualified "denied". usage.observe, status_poll.observe and tips.observe are skipped
    entirely: none of them has any business seeing a call that never actually happened. (status_
    poll.observe/tips.observe only react to UserPromptSubmit anyway, so skipping them here changes
    nothing for PreToolUse — spelled out because _OBSERVERS is a shared list, not to imply either
    one used to fire here.)

    Considered and rejected: passing `denied` as a third argument to every observer's own
    observe(event, payload) — this module's own header documents that signature as
    "observe(event: str, payload: dict) -> None" for every registered observer, a contract other
    checks/notes also rely on (see the header's "Backward compatibility" paragraph); widening it
    everywhere for the sake of the one observer that needs the flag would be a bigger, riskier
    change than reusing the payload dict already every observer's only channel."""
    if not denied:
        _run_observers("PreToolUse", payload)
        return
    func, _reason = _load("event_log", "observe")
    if func is None:
        return
    extra = {"_act_denied": True}
    if denied_by:
        extra["_act_denied_by"] = denied_by
    try:
        func("PreToolUse", dict(payload, **extra))
    except Exception:  # noqa: BLE001 — an observer must never break the hook chain
        pass


def _note_failed(module_name: str, reason: str) -> None:
    reason = " ".join(str(reason).split())[:_MAX_FAILURE_REASON]
    text = f"[act] note {module_name} skipped ({reason}) — its hint for this call is missing; run .act/scripts/doctor.py"
    print(text, file=sys.stderr)
    _NOTE_FAILURES.append(text)


def _run_post_tool_use_notes(payload: dict) -> list[str]:
    """Every note module's text, in _POST_TOOL_USE_NOTES order, skipping None. A module that does
    not exist is reported like one that fails to load or raises while called: skipped, logged as one
    stderr line and kept in _NOTE_FAILURES for the report to the model and the human — never blocks,
    never corrupts the stdout JSON main() builds from the list this returns."""
    notes: list[str] = []
    timed = dict(payload, _act_hook_started=_checks_started())  # the notes' waits stay inside the hook's own time
    for module_name, func_name in _POST_TOOL_USE_NOTES:
        func, reason = _load(module_name, func_name)
        if func is None:
            if reason is not None:
                _note_failed(module_name, reason)
            continue
        try:
            note = func(timed)
        except Exception as exc:  # noqa: BLE001 — a broken note must never block or corrupt the JSON
            _note_failed(module_name, f"{type(exc).__name__}: {exc}")
            continue
        if isinstance(note, str) and note:
            notes.append(note)
    return notes


def _emit_post_tool_use_notes(event: str, payload: dict, watch: "dict | None" = None,
                              queued: "list[str] | None" = None) -> None:
    """Shared by the "PostToolUse" and "PostToolUseFailure" branches of main(): run
    _POST_TOOL_USE_NOTES and, only if at least one note (or a watcher report, see
    _watch_protected_files) came back, print the single hookSpecificOutput JSON object both events use,
    with hookEventName set to whichever of the two this call is for (see this module's header, "Output
    format"). The watcher's report comes first; its message for the human rides along as the top-level
    systemMessage. After it come the check failures of this call's PreToolUse (`queued`, see
    _queue_failure_notes) and of the notes just run, for the model as context and for the human as the
    systemMessage; then the notes themselves."""
    notes = _run_post_tool_use_notes(payload)
    failures = list(queued or []) + _NOTE_FAILURES + _take_observer_notes()  # the last: lines of the observers
    notes = failures + notes
    messages = ([watch["message"]] if watch and watch["message"] else []) + failures
    if watch:
        notes.insert(0, watch["context"])
    if notes:
        print(_post_tool_use_json(event, notes, "\n".join(messages)))


def _model_switch_failed(event: str, reason: str) -> None:
    """The model-switch report could not be made (module missing, raising, or its note not queued): one stderr
    line and the same text as a note for the orchestrator. A stop event has no channel to the human (Claude Code
    records a systemMessage of Stop/SubagentStop in the transcript without showing it) nor to the model that
    would not keep the agent running, so the text goes where the orchestrator's next tool call delivers it: the
    note queue of checks/protected_watch.py. The check-failure queue is not used: its key for a stop event is
    never read by a real PostToolUse. When the note queue itself fails, stderr is the last resort."""
    reason = " ".join(str(reason).split())[:_MAX_FAILURE_REASON]
    text = (f"[act] model-switch failed ({reason}) — a model change in this {event} may not have been reported; "
            "run .act/scripts/doctor.py")
    print(text, file=sys.stderr)
    try:
        from checks import protected_watch
        protected_watch.queue_orchestrator_note(str(_QUEUE_ROOT).replace("\\", "/"), text)
    except Exception:  # noqa: BLE001 -- a hook never ends in a traceback; stderr above is all that is left
        pass


def _model_switch_output(event: str, payload: dict) -> None:
    """Stop / SubagentStop: checks.model_switch reads the part of the transcript not read before and, on a
    refusal or a changed model, queues the note for the orchestrator (see that module). Prints nothing on
    stdout. A module that cannot be loaded, raises or cannot queue its note is reported by
    _model_switch_failed. Never raises, never blocks."""
    func, reason = _load("model_switch", "run")
    if func is None:
        if reason is not None:
            _model_switch_failed(event, reason)
        return
    try:
        func(event, payload)
    except Exception as exc:  # noqa: BLE001 -- a hook never ends in a traceback
        _model_switch_failed(event, f"{type(exc).__name__}: {exc}")


def _snapshot_protected_files(payload: dict) -> list[str]:
    """SessionStart: the reference state for checks.protected_watch, taken after the session handler has
    refreshed the bridges (so its own writes are not reported as a change). Returns the lines about git
    calls that ran out of time, for the caller to put into the one SessionStart object."""
    try:
        from checks import protected_watch
        protected_watch.begin_run()
        protected_watch.snapshot(session=payload.get("session_id"))
        return protected_watch.take_limit_notes()
    except Exception as exc:  # noqa: BLE001
        print(f"[act] protected-watch snapshot skipped ({type(exc).__name__}: {exc})", file=sys.stderr)
        return []


def _add_notes_to_session_output(written: str, notes: list[str]) -> str:
    """The SessionStart object in `written` with `notes` appended to additionalContext and systemMessage;
    `written` unchanged when there are no notes or it is not one JSON object (the notes then go to stderr)."""
    if not notes:
        return written
    try:
        output = json.loads(written)
        specific = output["hookSpecificOutput"]
        specific["additionalContext"] = "\n".join([specific.get("additionalContext", ""), *notes]).lstrip("\n")
        output["systemMessage"] = "\n".join([output.get("systemMessage", ""), *notes]).lstrip("\n")
        return json.dumps(output, ensure_ascii=False) + "\n"
    except (ValueError, KeyError, TypeError, AttributeError):
        print("\n".join(notes), file=sys.stderr)
        return written


def _run_worker_rules(part_arg: str) -> int:
    """`dispatch.py SubagentStart --worker-rules <i>`: one of the fixed SubagentStart hook entries
    (.act/bridges/settings.hooks.json) that hand a worker whose role says `omitClaudeMd: true`
    part <i> of the rules CLAUDE.md would have loaded (checks/worker_rules.py). Always returns 0 —
    SubagentStart blocks nothing, and a failure prints a fixed sentence instead (first entry only)."""
    try:
        part = int(part_arg)
    except ValueError:
        return 0
    try:
        payload = _read_payload()
        from checks import worker_rules
        worker_rules.emit(part, payload if isinstance(payload, dict) else {})
    except Exception:  # noqa: BLE001 — a missing or broken module must not break the worker start
        if part == 1:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": (
                "Worker rules could not be assembled: read CLAUDE.md, docs/ai/local/rules.md and the files it "
                "imports from .act/rules/shared/ before your first step; skip .act/rules/orchestrator/.")}}))
    return 0


class _StderrTee:
    """stderr that also remembers what was written to it: under Copilot a denied PreToolUse call repeats its
    stderr reason as `permissionDecisionReason` on stdout, because Copilot shows the model only that."""

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        self._parts: "list[str]" = []

    def write(self, text: str) -> int:
        self._parts.append(text)
        return self.stream.write(text)

    def flush(self) -> None:
        self.stream.flush()

    def text(self) -> str:
        return "".join(self._parts)


def _report_check_failures(payload: dict, held: str) -> None:
    """A PreToolUse call goes ahead although a check failed (it was skipped, see _check_failed), or with a
    note such as an inline program too large to read (_inline_size_notes): tell the
    human with a systemMessage now and leave the same text for this call's PostToolUse, which hands it to
    the model as additionalContext (_queue_failure_notes). `held` is what the checks printed meanwhile;
    it joins the message instead of standing in front of the JSON object. Nothing here can raise."""
    try:
        parts = ([held.strip()] if held.strip() else []) + list(_CHECK_FAILURES)
        print(json.dumps({"systemMessage": "\n".join(parts)}))
    except Exception as exc:  # noqa: BLE001 -- a hook never ends in a traceback
        print(f"[act] check failure not reported ({type(exc).__name__}: {exc})", file=sys.stderr)
        sys.stdout.write(held)
    _queue_failure_notes(payload, list(_CHECK_FAILURES))


def _report_rewrite(payload: dict, held: str, rewrite: dict) -> bool:
    """A PreToolUse call goes ahead rewritten (_run_rewritten): one JSON object on stdout with `updatedInput` (the
    whole tool input as it was sent, only `command` changed; never a permissionDecision, so the permission rules
    judge the new call) and, for the human, the systemMessage; the note for the model is left for this call's
    PostToolUse like a check failure (_queue_failure_notes). `held` is what the checks printed meanwhile, and the
    texts of checks that failed join the note. Nothing here can raise; False when the rewrite could not be handed
    back (the caller then refuses the call: the original form must not run)."""
    try:
        texts = list(dict.fromkeys(_CHECK_FAILURES)) + [rewrite["note"]]
        tool_input = dict(payload["tool_input"], command=rewrite["command"])
        parts = ([held.strip()] if held.strip() else []) + texts
        print(json.dumps({"systemMessage": "\n".join(parts),
                          "hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": tool_input}}))
    except Exception as exc:  # noqa: BLE001 -- a hook never ends in a traceback
        print(f"[act] rewrite not handed back ({type(exc).__name__}) -- the call is refused unchanged; run the form "
              "the check names", file=sys.stderr)
        return False
    _queue_failure_notes(payload, texts)
    return True


def main(argv: list[str]) -> int:
    # "_update-check-worker" is the one exception to the "exactly one arg" harness contract
    # below: it is never a harness hook event, only what checks.session._spawn_update_check_
    # worker() launches (argv[1] is the project root as a string). Checked first so a stray
    # extra argv entry here can never fall through to "no event named".
    if len(argv) == 2 and argv[0] == "_update-check-worker":
        return _run_update_check_worker(Path(argv[1]))
    if len(argv) == 2 and argv[0] == "_act-local-tidy-worker":
        return _run_act_local_tidy_worker(Path(argv[1]))  # internal event, as above: the daily .act-local/ tidy
    if len(argv) >= 2 and argv[0] == "_security-scan-worker":
        # argv[1] the project root; optionally argv[2] a state hash and argv[3:] the lock files a
        # commit touches, for checks/deps_scan.py (see checks.session._run_security_scan_worker).
        # checks/deps_scan.py passes the list as one `@<list file>` argument instead, because a
        # long list overruns the Windows command-line limit.
        state_hash = argv[2] if len(argv) >= 3 else None
        if state_hash is not None and len(argv) == 4 and argv[3].startswith("@"):
            from checks import deps_scan as _deps_scan  # noqa: E402 -- only this worker needs it
            return _deps_scan.run_list_worker(Path(argv[1]), state_hash, Path(argv[3][1:]))
        return _run_security_scan_worker(Path(argv[1]), state_hash, [Path(arg) for arg in argv[3:]])

    if len(argv) == 3 and argv[0] == "SubagentStart" and argv[1] == "--worker-rules":
        return _run_worker_rules(argv[2])

    if len(argv) != 1:
        return 0  # no event named — nothing to dispatch, never an error for the caller

    event = argv[0]
    payload = _early_payload if _early_payload is not None else _read_payload()

    if event == "PreToolUse":
        # Checks run first, observers second — the reverse of every other event, and
        # the reverse of this module's own order before this fix. See _run_pre_tool_use_observers'
        # own docstring for why a denied call must never reach a counting observer at all.
        # What the checks and observers print on stdout is held back: a call that goes ahead with a failed check
        # prints one JSON object (the failure report), and plain text in front of it would make it unreadable.
        real_stdout = sys.stdout
        held = io.StringIO()
        sys.stdout = held
        reason_tee = _StderrTee(sys.stderr) if hook_host() == "copilot" else None
        global _WATCH_SINK
        _WATCH_SINK = (reason_tee, held)  # for the watchdog, which writes to the real descriptors itself
        try:
            if reason_tee is not None:
                sys.stderr = reason_tee  # what the checks say on stderr is the denial reason Copilot wants on stdout
            try:
                _arm_watchdog(payload)  # only a hook run arms it, never a program that calls _run_checks itself
                result, denied_by = _run_checks(payload)
            finally:
                if reason_tee is not None:
                    sys.stderr = reason_tee.stream
            _watch_verdict(result)  # from here a hang is one after the verdict (an observer), not in a check
            _run_pre_tool_use_observers(payload, denied=(result != 0), denied_by=denied_by)
        finally:
            sys.stdout = real_stdout
        if reason_tee is not None:
            sys.stderr = reason_tee
        try:
            _deliver_package_notes(payload, result != 0)
        finally:
            if reason_tee is not None:
                sys.stderr = reason_tee.stream
        _watch_disarm()  # the regular end: from here only the code below writes
        if result == 0:
            _CHECK_FAILURES.extend(_inline_size_notes())  # a note, not a failure: same way to the model
        copilot_deny = result != 0 and reason_tee is not None
        if result == 0 and _REWRITE is not None:
            if not _report_rewrite(payload, held.getvalue(), _REWRITE):
                result = 2
        elif result == 0 and _CHECK_FAILURES:
            _report_check_failures(payload, held.getvalue())
        elif held.getvalue() and not copilot_deny:
            sys.stdout.write(held.getvalue())
        if copilot_deny and reason_tee is not None:
            # Copilot reads stdout as one JSON document: held text (a warn note) joins the reason instead.
            reason = _copilot_reason(reason_tee.text(), held.getvalue(), result)
            print(json.dumps({"permissionDecision": "deny", "permissionDecisionReason": reason}))
        return result

    if event == "UserPromptSubmit":
        _run_observers_merged(event, payload)
    else:
        _run_observers(event, payload)
    if event in ("PostToolUse", "PostToolUseFailure"):
        # PostToolUse was watched in the early block above (when it came through there), the failure event is not
        watch = _early_watch if _early_payload is not None else _watch_protected_files(event, payload)
        queued = _early_failures if _early_payload is not None else _take_failure_notes(payload)
        _emit_post_tool_use_notes(event, payload, watch, queued)
        return 0  # notes never block
    if event == "SessionStart":
        real_stdout = sys.stdout
        held = io.StringIO()
        sys.stdout = held  # the one SessionStart object is held until the snapshot has said what ran out of time
        try:
            code = refresh_session(payload)
            notes = _snapshot_protected_files(payload)
        finally:
            sys.stdout = real_stdout
        sys.stdout.write(_add_notes_to_session_output(held.getvalue(), notes))
        return code
    if event in ("SubagentStop", "Stop"):
        _model_switch_output(event, payload)
        return 0
    return 0  # any other event (SubagentStart, UserPromptSubmit, ...) only feeds the observers


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
