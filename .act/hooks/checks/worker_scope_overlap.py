#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Check 1d — parallel workers never share write scope (R-cost-delegate, PreToolUse
#          Agent/Task of the orchestrator) plus the observer that frees a finished worker's entry.
#
# The orchestrator starts a worker with a `Write scope:` line (see checks/write_scope.py, which
# parses it and records one file per start under .act-local/worker-scopes/<tool_use_id>.json).
# Two workers running at the same time must not write into the same files, so a start whose scope
# overlaps the scope of a worker that is still running is refused (or only reported, mode warn).
#
# A test or probe run reads a tree and must not run next to a worker that writes in it, so an assignment
# that runs tests also names the tree it reads as its own line `Tests: <glob>[, <glob> ...]` (same
# patterns and normalization as `Write scope:`, see write_scope._parse_tests_scope); it is recorded in the
# start's entry under "tests". A starting worker's `Tests:` patterns are compared with the `Write scope:` of
# every running worker, and its `Write scope:` with the `Tests:` of every running worker, with the same
# overlap test as below. Two `Tests:` lines never clash (two readers), and a worker's own `Tests:` against
# its own `Write scope:` is no conflict (a worker is only compared with the others).
#
# Rules: `Write scope: none` never overlaps anything (read-only), a `Tests:` line included. A start without
# the line counts as "everything" — it overlaps every scope except none; against a `Tests:` line it overlaps
# that line too (it may write anywhere), and a running worker without the line likewise overlaps a starting
# `Tests:` line. One kind of start without the line counts as `Write scope: none` (write_scope._implied_read_only,
# recorded with "implied": true): an assignment with neither a `Write scope:` nor a `Tests:` line whose
# `subagent_type` is `web-fetch` or `claude-code-guide` and has no agent file of that name in the project's
# `.claude/agents/` or the user's `~/.claude/agents/`, or whose project agent file names a `tools:` list of
# `Read`, `Grep`, `Glob`, `WebFetch` and `WebSearch` only; every other start without the line stays "everything".
# Two pattern lists overlap when one pair of
# patterns may match the same path. An exact path is compared with the other pattern by matching it
# (write_scope._matches_scope). Two glob patterns are compared as the matching reads them — `*` any run
# of characters, `/` included, `?` any one character, every other character (a `[` too) itself — and
# overlap when one string can match both: `src/lib/alpha/**` and `src/lib/beta*` do not (the literal
# `alpha` and `beta` part them), `src/lib/**` and `src/lib/beta*` do, and so do a pattern that starts
# with a wildcard and any other that it can reach (`*.md` and `docs/**`). `dir/**` also counts as the
# directory `dir`, which a worker with that scope may create. Patterns longer than _TABLE_LIMIT
# (as a product of their lengths) count as overlapping. Patterns are normalized by
# write_scope._parse_write_scope (a trailing "/" means "/**", absolute paths and `../sibling/...`
# resolve the same way).
#
# "Still running" = an entry exists, the observer has not marked it ended, and it is younger than
# _OVERLAP_ENTRY_TTL. The harness reports a stop only with an agent_id; the entry is found through
# <session>/subagents/agent-<id>.meta.json ("toolUseId"), as write_scope does (where that folder is, also after a
# resumed session: write_scope._worker_files_folder and _worker_files_folders). The harness also fires
# SubagentStop for its own helper agents, which never had an entry — those are passed over silently (see
# checks/event_log.py). These events reach observe():
#   - SubagentStop, and PostToolUse of the orchestrator's TaskStop (its tool_input.task_id is the agent id;
#     a worker stopped that way is not seen ending through SubagentStop): the entry is marked ended, not
#     deleted. The worker no longer counts as running. Under Copilot, which writes no meta.json, a SubagentStop
#     whose agent id the meta.json lookup does not find marks the entry that carries that `agent_id`
#     (write_scope._claim_worker_entry wrote it at the worker's first call); an entry never claimed ends with
#     its time limit.
#   - PostToolUse of an Agent/Task call: a worker that ran in the foreground returns with that event and gets
#     no SubagentStop the check could read, but its meta.json in the session's subagents/ folder says
#     "requestShape": "foreground" and "finished": true. Only that exact pattern (and an entry of this
#     tool_use_id that is not ended, with a stored transcript path) marks the entry ended; a background worker
#     gets the same PostToolUse right at its start and keeps its entry, as does every call whose meta.json is
#     missing, unreadable or says anything else (_end_foreground_worker).
#   - PostToolUseFailure and PermissionDenied of an Agent/Task call: the start did not run (it failed, or auto
#     mode refused it before it ran), and its entry is deleted.
#   - SubagentStart: a worker the orchestrator continues with a message (SendMessage) starts again under
#     the same agent id, and no new Agent/Task call records anything. If its entry is marked ended, the mark
#     is cleared and the entry's time renewed: the worker runs again. write_scope finds its scope either
#     way (an ended entry still binds a call of that agent id to its scope).
# When an entry is marked ended, the orchestrator gets a note (protected_watch.queue_orchestrator_note, so it
# reaches it with its next call) for every live test server that test_env.py registered under
# .act-local/test-env/ for that worker: its `worker` equals the worker's agent id or role, or it names no worker and
# was started after the worker's start (the entry's "ts"). Only a PID check (test_env.entry_alive), nothing is stopped.
# The note never changes the verdict of the check, and any failure in it is swallowed (_note_worker_servers).
# Why marked, not deleted: a deleted entry is gone for the resume, and the restricted scopes of workers
# started in the meantime then make write_scope's fail-closed fallback refuse the resumed worker's own writes.
# A worker that crashed without a stop, finished without one the observer can read, or never started (a dialog
# the owner declined has no event) leaves its entry until the TTL (or, in a later session, until its transcript
# has been quiet for _OTHER_SESSION_QUIET); the message names the ways to free it sooner (stop it with TaskStop,
# or the owner deletes the entry file; for an entry of the current session also `scripts/worker_scopes.py --free`,
# which frees it only when the session's transcript shows the worker's end). The message of an entry without a
# `Write scope:` line says that it counts as everything until its worker demonstrably ends or the time limit passes,
# and that a reading worker with `Write scope: none` and no `Tests:` line never blocks.
#
# A session that ends takes its workers with it: SessionEnd with any reason but "clear" marks every entry whose stored
# session equals the event's session_id as ended (observe), the same mark SubagentStop sets. A /clear (SessionEnd
# reason "clear", SessionStart source "clear") ends nothing: background workers may go on after it. A session
# that dies without that event (a closed console, a restart of the machine) leaves its entries, and TaskStop of a later
# session does not know them. An entry stores the session id of its start ("session"). In another session an entry counts as ended
# when its worker's transcript (<project folder>/<session>/subagents/agent-<id>.jsonl, the worker found through
# its meta.json "toolUseId") does not exist or has not grown for _OTHER_SESSION_QUIET; a folder or file that
# cannot be read counts as still running (fail closed) and the refusal says so. An entry of the current session,
# or one without a stored session (older code), counts as before (the TTL).
#
# The orchestrator gets a note, never a refusal (check_main_session_overlap, same switch; `off` silences it, a
# `block` row counts as `warn` for it): a Write/Edit/MultiEdit/NotebookEdit path, or a write target of its
# Bash/PowerShell command (the scanners write_scope uses), that falls under the `Tests:` of a running worker, and
# a command that runs the project's test command or full suite (third and fourth entry of `commands`) in a tree a running worker writes in.
# A target that is dynamic (`$VAR`, `~`), or relative with no known directory, cannot be placed and passes; inline
# code the reader fails on is not looked at. The note is printed (it is a hint, not an entry of the incident log) and
# queued under .act-local/worker-scopes/hints/<tool_use_id>.json, because PreToolUse text never reaches the model:
# note_main_session_overlap delivers it with this call's PostToolUse (registered in dispatch.py's
# _POST_TOOL_USE_NOTES).
#
# This check records the start's own entry too (same file and content write_scope writes), so it
# works when `worker-write-scope` is off, and so a second start right behind the first already
# sees it. An entry that cannot be written (a link, a full or locked folder) is no silent loss: the start is
# refused with the reason in every kind of scope (block mode; warn mode says it and goes on), because the check
# needs the entry of every start (write_scope._refuse_unrecorded_start; one message when both checks fail). Two starts racing within the same instant can still both pass: each reads before the
# other has written.

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import actlib

from . import inline_code as _inline_code
from .command_parse import Parse, parse_for
from .common import _TOOL_PATH_FIELDS, _WORKER_TOOL_NAMES, _check_mode, _pop_pending_notes, _queue_pending_note
from .shell_targets import (
    _GIT_WRITES_WORKER_SCOPE,
    _command_name,
    _is_absolute_target,
    _is_dynamic_target,
    _resolve_path,
)
from .write_scope import (
    _INLINE_DYNAMIC_RE,
    _OVERLAP_ENTRY_TTL,
    _SAFE_ID_RE,
    _UNRECORDED_TOLD,
    _assignment_scope,
    _entry_has_ended,
    _inline_literal_path,
    _matches_scope,
    _normalize_candidate_path,
    _read_json_object,
    _record_worker_scope_problem,
    _refuse_unrecorded_start,
    _registration_scope,
    _split_glob_prefix,
    _store_worker_scope_entry,
    _target_forms,
    _unrecordable_scope_message,
    _session_folder,
    _worker_files_folder,
    _worker_files_folders,
    _worker_scope_file,
    _worker_scopes_dir,
)

__all__ = [
    "_OVERLAP_ENTRY_TTL", "_entry_time", "_patterns_overlap", "_scopes_overlap", "_tests_overlap", "_remove_worker_scope",
    "_mark_worker_scope", "check_worker_scope_overlap", "check_main_session_overlap", "note_main_session_overlap",
    "observe",
]

# _OVERLAP_ENTRY_TTL (3 h, shorter than write_scope's 24 h: a crashed worker or a start refused by a later check
# leaves an entry that would otherwise lock its area for a day; longer than a normal assignment) is defined in
# write_scope, which the claim of a Copilot worker needs as well, and re-exported here.
_FUTURE_SLACK = timedelta(minutes=5)  # a timestamp further ahead is invalid, not "running"
_OTHER_SESSION_QUIET = timedelta(minutes=15)  # an other-session worker whose transcript has not grown this long ended
_TABLE_LIMIT = 250_000  # pattern length product up to which two globs are compared exactly


def _glob_forms(pattern: str) -> list[str]:
    """What a pattern matches as write_scope._matches_scope reads it: the pattern itself and, for
    `dir/**`, the directory `dir` as well (a worker with that scope may create it)."""
    root = pattern[:-3] if pattern.endswith("/**") and len(pattern) > 3 else None
    if root is not None and not any(char in root for char in "*?"):
        return [pattern, root]
    return [pattern]


def _globs_intersect(first: str, second: str) -> bool:
    """True if some path matches both patterns, read the way write_scope._matches_scope matches
    (fnmatch): `*` is any run of characters, `/` included, `?` is any one character, everything else —
    `[` too — stands for itself. Two such patterns are compared character by character, so a literal
    part that cannot match (`t194-*` against `t195-*`) keeps them apart wherever the glob sits. Patterns
    too long to tabulate count as meeting (the cautious answer)."""
    rows, cols = len(first), len(second)
    if rows * cols > _TABLE_LIMIT:
        return True
    # meet[i][j]: the tails first[i:] and second[j:] have a common match. A `*` matches nothing or
    # eats one character of the other pattern's tail (a `*` of its own included, which is the same as
    # skipping it); any other pair of characters must agree, `?` agreeing with every one.
    meet = [[False] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows, -1, -1):
        for j in range(cols, -1, -1):
            if i == rows and j == cols:
                meet[i][j] = True
            elif i < rows and first[i] == "*":
                meet[i][j] = meet[i + 1][j] or (j < cols and meet[i][j + 1])
            elif j < cols and second[j] == "*":
                meet[i][j] = meet[i][j + 1] or (i < rows and meet[i + 1][j])
            elif i < rows and j < cols:
                meet[i][j] = (first[i] == "?" or second[j] == "?" or first[i] == second[j]) and meet[i + 1][j + 1]
    return meet[0][0]


def _patterns_overlap(first: str, second: str) -> bool:
    """True if two normalized Write scope patterns may match the same path (cautious)."""
    first_abs, second_abs = _is_absolute_target(first), _is_absolute_target(second)
    if first_abs != second_abs:
        return False  # project-relative vs. sibling-checkout (absolute) patterns never meet
    if os.name == "nt" or first_abs:
        first, second = first.casefold(), second.casefold()  # Windows paths ignore case
    first_prefix, first_glob = _split_glob_prefix(first)
    second_prefix, second_glob = _split_glob_prefix(second)
    if not first_glob and not second_glob:
        return first == second
    if not first_glob:
        return _matches_scope(first, [second])
    if not second_glob:
        return _matches_scope(second, [first])
    return any(
        _globs_intersect(one, other)
        for one in _glob_forms(first)
        for other in _glob_forms(second)
    )


def _describe(scope: dict) -> str:
    if scope.get("mode") == "unrestricted":
        return "everything (no `Write scope:` line)"
    return ", ".join(scope.get("patterns") or [])


def _scopes_overlap(new: dict, other: dict) -> Optional[tuple[str, str]]:
    """None if the two scopes cannot collide, else a pair of readable descriptions (new, other)."""
    new_mode, other_mode = new.get("mode"), other.get("mode")
    if new_mode not in ("patterns", "unrestricted") or other_mode not in ("patterns", "unrestricted"):
        return None  # none (read-only) and error (writes nothing) never overlap
    if new_mode == "unrestricted" or other_mode == "unrestricted":
        return _describe(new), _describe(other)
    for pattern in new.get("patterns") or []:
        for existing in other.get("patterns") or []:
            if isinstance(pattern, str) and isinstance(existing, str) and _patterns_overlap(pattern, existing):
                return pattern, existing
    return None


def _write_line(scope: dict, shown: str) -> str:
    """How a message names the `Write scope:` of a scope: its line with the matching pattern, or the missing line."""
    if scope.get("mode") == "unrestricted":
        return "no `Write scope:` line (counts as everything)"
    return f"`Write scope: {shown}`"


def _tests_overlap(reader: dict, writer: dict) -> Optional[tuple[str, str]]:
    """None if the tree `reader` runs tests in (its `Tests:` patterns) cannot meet what `writer` writes (its
    scope), else a pair of readable descriptions (a Tests pattern, the writer's scope). A writer without a
    `Write scope:` line may write anywhere; `none` and an unusable scope write nothing."""
    tests = [pattern for pattern in reader.get("tests") or [] if isinstance(pattern, str)]
    if not tests or writer.get("mode") not in ("patterns", "unrestricted"):
        return None
    if writer.get("mode") == "unrestricted":
        return tests[0], _describe(writer)
    for pattern in tests:
        for existing in writer.get("patterns") or []:
            if isinstance(existing, str) and _patterns_overlap(pattern, existing):
                return pattern, existing
    return None


def _entry_time(entry: dict) -> Optional[datetime]:
    """The entry's timestamp as an aware datetime (a naive one is read as UTC), else None."""
    ts = entry.get("ts")
    try:
        when = datetime.fromisoformat(ts) if isinstance(ts, str) else None
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None
    return when


def _entry_is_running(entry: dict) -> bool:
    """Not marked ended, younger than the TTL and not more than 5 minutes in the future (then it is
    invalid)."""
    if _entry_has_ended(entry):
        return False
    when = _entry_time(entry)
    if when is None:
        return False
    now = datetime.now(timezone.utc)
    try:
        return now - _OVERLAP_ENTRY_TTL <= when <= now + _FUTURE_SLACK
    except TypeError:
        return False


def _worker_transcript_state(entry: dict, tool_use_id: str, payload: dict) -> tuple[str, str]:
    """("running" | "ended" | "unreadable", detail) of an entry that is running by its time. Only an entry that
    stores another session than the payload's is looked at (the transcripts of that session are found next to the
    transcript of the start that stored the entry, else next to the payload's); every other entry is "running",
    detail "". Within _OTHER_SESSION_QUIET of the entry's time the worker counts as running, detail "young": its
    transcript and meta.json appear seconds after the entry. Later: "ended" when that session's own transcript
    exists (the session is known here) and the worker has no meta.json or transcript, or its transcript's mtime
    (not older than the entry) is older than _OTHER_SESSION_QUIET; a session transcript that is missing is "running".
    "unreadable": a folder or file that failed with anything but "not found", or a meta.json that is not valid
    JSON while no other one is the worker's; detail names it. A running other-session worker has detail
    "other"."""
    stored = entry.get("session")
    current = payload.get("session_id")
    stored_path = entry.get("transcript_path")
    transcript = stored_path if isinstance(stored_path, str) and stored_path else payload.get("transcript_path")
    if (
        not isinstance(stored, str)
        or not _SAFE_ID_RE.match(stored)
        or not isinstance(current, str)
        or stored == current
        or not isinstance(transcript, str)
        or not transcript
    ):
        return "running", ""
    now = datetime.now(timezone.utc)
    when = _entry_time(entry)
    if when is not None and now - when <= _OTHER_SESSION_QUIET:
        return "running", "young"
    project_dir = Path(transcript).parent
    first = project_dir / stored / "subagents"
    folders, complete = _worker_files_folders(Path(transcript), stored, first)
    damaged = ""
    listed = matched = False
    latest: Optional[datetime] = None  # the newest transcript of this worker (a resumed session may hold two)
    pending = list(folders)
    searched = folders != [first]
    while pending or not (matched or searched):
        if not pending:  # not in the usual folder: the binding looks below the session folder then, so does this
            searched = True
            folders, complete = _worker_files_folders(Path(transcript), stored, first, search=True)
            pending = [folder for folder in folders if folder != first]
            continue
        folder = pending.pop(0)
        try:
            names = sorted(n for n in os.listdir(folder) if n.startswith("agent-") and n.endswith(".meta.json"))
        except FileNotFoundError:
            continue
        except OSError as exc:
            return "unreadable", f"{folder}: {type(exc).__name__}"
        listed = True
        for name in names:
            try:
                with open(folder / name, "r", encoding="utf-8") as handle:
                    meta = json.load(handle)
            except (ValueError, UnicodeDecodeError):
                damaged = damaged or f"{folder / name}: not valid JSON"  # may be this worker's own: not "ended"
                continue
            except OSError as exc:
                return "unreadable", f"{folder / name}: {type(exc).__name__}"
            if not isinstance(meta, dict) or meta.get("toolUseId") != tool_use_id:
                continue
            matched = True
            agent_file = folder / (name[: -len(".meta.json")] + ".jsonl")
            try:
                modified = datetime.fromtimestamp(agent_file.stat().st_mtime, timezone.utc)
            except FileNotFoundError:
                continue
            except (OSError, OverflowError, ValueError) as exc:
                return "unreadable", f"{agent_file}: {type(exc).__name__}"
            latest = modified if latest is None else max(latest, modified)
    if latest is not None:
        if when is not None:
            latest = max(latest, when)
        if now - latest <= _OTHER_SESSION_QUIET:
            return "running", "other"
    if not complete:  # a copy that is still written may be where the search did not get
        session = _session_folder(Path(transcript), stored)
        return "unreadable", f"{session[0] if session else first}: not all of the session folder could be searched"
    if matched:
        return "ended", ""
    if not listed:
        # the session folder may be missing for a session that never had workers on disk: ended only if the
        # session itself is known in this project folder
        return ("ended", "") if (project_dir / f"{stored}.jsonl").is_file() else ("running", "")
    if damaged:
        return "unreadable", damaged
    return "ended", ""


def check_worker_scope_overlap(payload: dict) -> int:
    """Check 1d: refuse an Agent/Task start whose write scope overlaps a running worker's
    (R-cost-delegate). Only the orchestrator's own calls are looked at. Parallel starts of one
    message really run at the same time, so the start first writes its own entry and only then
    reads the others; of two overlapping starts the one with the later (ts, tool_use_id) yields —
    it removes its own entry and is refused, the earlier one stays. Never both pass, never both
    refused."""
    config = actlib.read_config()
    mode = _check_mode(config, "worker-scope-overlap", default="block")
    if mode == "off":
        return 0
    if payload.get("agent_id") or payload.get("tool_name") not in _WORKER_TOOL_NAMES:
        return 0
    tool_input = payload.get("tool_input")
    tool_use_id = payload.get("tool_use_id")
    prompt = tool_input.get("prompt") if isinstance(tool_input, dict) else None
    if not isinstance(prompt, str) or not isinstance(tool_use_id, str) or not tool_use_id:
        return 0
    try:
        root = actlib.repo_root()
    except RuntimeError:
        return 0

    new = _registration_scope(_assignment_scope(prompt, root, tool_input.get("subagent_type")), tool_input)
    session = payload.get("session_id")
    if isinstance(session, str) and _SAFE_ID_RE.match(session):
        new = dict(new, session=session)  # kept in the entry: a later session tells a dead worker from a live one
        transcript_path = payload.get("transcript_path")
        if isinstance(transcript_path, str) and transcript_path:
            new = dict(new, transcript_path=transcript_path)  # where that session's transcripts live
    unrecordable = _unrecordable_scope_message(root, tool_use_id, new)
    if unrecordable is not None:
        if mode == "block":
            print(unrecordable, file=sys.stderr)
            return 2
        print(unrecordable)
        _UNRECORDED_TOLD.add(tool_use_id)  # said once: the refusal below stays silent in warn mode
    problem = _record_worker_scope_problem(root, tool_use_id, new)  # claim first, then look at the others
    if problem:
        refused = _refuse_unrecorded_start(mode, "worker-scope-overlap", tool_use_id, problem)
        if refused:
            _remove_worker_scope(root, tool_use_id)  # a refused start leaves no entry, also not the one written before
            return refused
    own_file = _worker_scope_file(root, tool_use_id)
    own_entry = _read_json_object(own_file) if own_file is not None else None
    own_when = _entry_time(own_entry) if own_entry else None
    own_key = (own_when or datetime.now(timezone.utc), tool_use_id)
    try:
        candidates = sorted(_worker_scopes_dir(root).glob("*.json"))
    except OSError:
        candidates = []
    for path in candidates:
        if path == own_file:
            continue
        entry = _read_json_object(path)
        if entry is None or not _entry_is_running(entry):
            continue
        other_when = _entry_time(entry)
        if other_when is None or (other_when, path.stem) > own_key:
            continue  # started after this one: that start yields, not this one
        state, detail = _worker_transcript_state(entry, path.stem, payload)
        if state == "ended":
            continue  # a worker of an earlier session that is no longer writing
        quiet = int(_OTHER_SESSION_QUIET.total_seconds() // 60)
        free = (
            "If that worker is no longer wanted, stop it with TaskStop: that frees it at once. A worker that has "
            "already finished or never started (or crashed without any stop) leaves its entry behind: it frees it "
            f"after {_OVERLAP_ENTRY_TTL}, in a later session once that worker's transcript has been quiet for "
            f"{quiet} minutes; to free it sooner the owner deletes the entry of worker {path.stem} under "
            "`.act-local/worker-scopes/`."
        )
        session_now = payload.get("session_id")
        if isinstance(session_now, str) and session_now and entry.get("session") == session_now:
            free += (
                " If that worker's transcript shows that it ended, `python .act/scripts/worker_scopes.py --free "
                f"{path.stem}` frees the entry now (without a transcript proof of its end it refuses)."
            )
        if state == "unreadable":
            free = (
                "That worker belongs to an earlier session and its transcript could not be read "
                f"({detail}), so it counts as still running: wait until the problem is gone, or test/write an "
                "isolated copy (a clone or worktree)."
            )
        elif detail == "young":
            free = (
                "That worker belongs to an earlier session and started less than "
                f"{int(_OTHER_SESSION_QUIET.total_seconds() // 60)} minutes ago (its transcript may not exist "
                "yet), so it counts as still running: wait until that time has passed, or test/write an isolated "
                "copy (a clone or worktree)."
            )
        elif detail == "other":
            free = (
                "That worker belongs to an earlier session whose transcript changed less than "
                f"{int(_OTHER_SESSION_QUIET.total_seconds() // 60)} minutes ago, so it counts as still running: "
                "wait until the transcript has been quiet that long (the worker ended with its session), or "
                "test/write an isolated copy (a clone or worktree)."
            )
        if "unrestricted" in (new.get("mode"), entry.get("mode")):
            free += (
                " An assignment without a `Write scope:` line counts as everything until its worker demonstrably "
                "ends or the time limit passes; a reading worker with `Write scope: none` and no "
                "`Tests:` line never blocks (every assignment carries that head, also for the tool-owned worker types; "
                "only a `web-fetch` or `claude-code-guide` start, or one whose project agent file lists nothing but "
                "reading tools, counts as `Write scope: none` without the line, see .act/rules/topics/checks.md)."
            )
        clash = _scopes_overlap(new, entry)
        reads = _tests_overlap(new, entry)
        writes = None if reads else _tests_overlap(entry, new)
        if clash is not None:
            message = (
                f"[act] write scope overlaps a running worker's: {clash[0]} vs. {clash[1]} "
                f"(worker {path.stem}) — parallel workers need separate write scopes (R-cost-delegate): give "
                "each assignment its own line `Write scope: <glob>[, <glob> ...]`, e.g. `Write scope: "
                "src/api/**` (syntax: .act/rules/topics/checks.md); or merge both tasks into one assignment "
                "with one write scope; or start this one after the other has ended. " + free
            )
        elif reads is not None:
            message = (
                f"[act] the tree this assignment runs tests in is written by a running worker: `Tests: "
                f"{reads[0]}` vs. that worker's {_write_line(entry, reads[1])} (worker {path.stem}) — a test or "
                "probe run never runs against a tree a worker writes in at the same time (R-cost-delegate): "
                "start this one after that worker has ended, or test an isolated copy (a clone or worktree) and "
                "name the copy in `Tests:` (syntax: .act/rules/topics/checks.md). " + free
            )
        elif writes is not None:
            message = (
                f"[act] a running worker runs tests in the tree this assignment writes: "
                f"{_write_line(new, writes[1])} vs. that worker's `Tests: {writes[0]}` (worker {path.stem}) — a test or "
                "probe run never runs against a tree a worker writes in at the same time (R-cost-delegate): "
                "start this one after that test run has ended, or let that worker test an isolated copy (a "
                "clone or worktree) and name the copy in its `Tests:` line (syntax: .act/rules/topics/checks.md). "
                + free
            )
        else:
            continue
        if mode == "warn":
            print(message)
            return 0
        _remove_worker_scope(root, tool_use_id)
        print(message, file=sys.stderr)
        return 2
    return 0


_TMP_PREFIX = ".act-local/tmp/"  # a worker scope below it is an isolated copy (a clone, a throwaway project)
_HINTS_DIRNAME = "hints"  # below .act-local/worker-scopes/: notes owed to one tool call, by tool_use_id
_CD_NAMES = frozenset({"cd", "pushd", "chdir", "set-location", "sl"})
_MAX_TREE_WORDS = 60  # words of one test command line looked at as paths


def _running_entries(root: Path) -> list[tuple[str, dict]]:
    """(tool_use_id, entry) of every worker that is running now (_entry_is_running). An unreadable registry
    or entry counts as no worker, as in check_worker_scope_overlap."""
    try:
        candidates = sorted(_worker_scopes_dir(root).glob("*.json"))
    except OSError:
        return []
    found: list[tuple[str, dict]] = []
    for path in candidates:
        entry = _read_json_object(path)
        if entry is not None and _entry_is_running(entry):
            found.append((path.stem, entry))
    return found


def _tests_of(entry: dict) -> list[str]:
    tests = entry.get("tests")
    return [pattern for pattern in tests if isinstance(pattern, str)] if isinstance(tests, list) else []


def _first_tests_hit(target: str, running: list[tuple[str, dict]]) -> Optional[tuple[str, str]]:
    """(worker id, pattern) of the first running worker whose `Tests:` pattern may match `target`, a path in
    the form write_scope._normalize_candidate_path gives (project-relative, else absolute)."""
    for worker_id, entry in running:
        for pattern in _tests_of(entry):
            if _patterns_overlap(target, pattern):
                return worker_id, pattern
    return None


def _main_write_paths(
    payload: dict, root: Path
) -> tuple[list[tuple[str, Optional[str], bool]], list[tuple[str, Optional[str]]]]:
    """What a call of the main session writes, read with the scanners write_scope uses for a worker's call:
    ([(raw target, directory it resolves against or None, literal name of a brace list)], [(path literal of
    inline interpreter code, directory or None)]). Raises inline_code.ReaderFailure like write_scope does."""
    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
        return [], []
    pairs: list[tuple[str, Optional[str]]] = []
    inline: list[tuple[str, Optional[str], str]] = []
    if tool_name in _TOOL_PATH_FIELDS:
        for field in _TOOL_PATH_FIELDS[tool_name]:
            value = tool_input.get(field)
            if isinstance(value, str) and value:
                pairs.append((value, str(root)))
    elif tool_name in ("Bash", "PowerShell"):
        command = tool_input.get("command")
        if not isinstance(command, str):
            return [], []
        cwd_raw = payload.get("cwd")
        base_cwd = cwd_raw if isinstance(cwd_raw, str) and cwd_raw else str(root)
        parse = parse_for(payload, command)
        if tool_name == "Bash":
            pairs = list(parse.bash_write_targets(base_cwd, _GIT_WRITES_WORKER_SCOPE))
            inline = parse.inline_targets(base_cwd)
        else:
            ps_targets = parse.write_targets(base_cwd, _GIT_WRITES_WORKER_SCOPE)
            if ps_targets is None:
                ps_targets = parse.ps_raw_redirects()
            pairs = [(target, None) for target in ps_targets]
            inline = parse.inline_targets(base_cwd)
    forms: list[tuple[str, Optional[str], bool]] = []
    seen: set[tuple] = set()
    for raw, base in pairs:
        for path, literal_brace in _target_forms(tool_name, raw):
            key = (str(path), base, literal_brace)
            if key not in seen:
                seen.add(key)
                forms.append((path, base, literal_brace))
    return forms, [(raw, base) for raw, base, _language in inline]


def _placed(raw: str, base: Optional[str], root: Path, dynamic: bool) -> Optional[str]:
    """The target as a path to compare (project-relative, else absolute), or None where it cannot be placed:
    still expanded by the shell (`dynamic`), or relative with no known directory."""
    if dynamic or (base is None and not _is_absolute_target(raw)):
        return None
    return _normalize_candidate_path(raw, root, base if base is not None else str(root))


def _write_note(shown: str, pattern: str, worker_id: str) -> str:
    return (
        f"[act] note: a running worker runs tests in this tree: {shown} falls under that worker's `Tests: {pattern}` "
        f"(worker {worker_id}) — a write there can fail its run without saying anything about the code "
        "(R-cost-delegate). Not refused; the way out: wait until that worker has ended (or stop it with TaskStop), "
        "or work in an isolated copy (a clone or worktree)"
    )


def _split_commands_cell(value: str) -> list[str]:
    """The `commands` cell of docs/ai/config.md as its entries. A cell with backticks is read by them: entries are
    split at a comma outside backticks and an entry that holds a backtick span is that span's text (a note after
    the closing backtick is dropped). A cell without any is split at a comma outside quotes (`'`, `"`)."""
    backticks = "`" in value
    parts: list[str] = []
    buffer: list[str] = []
    quote = ""
    for char in value:
        if backticks:
            if char == "`":
                quote = "" if quote else "`"
        elif quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        if char == "," and not quote:
            parts.append("".join(buffer).strip())
            buffer = []
        else:
            buffer.append(char)
    parts.append("".join(buffer).strip())
    if backticks:
        parts = [re.sub(r"^[^`]*`([^`]*)`.*$", r"\1", part, flags=re.DOTALL).strip() for part in parts]
    return parts


def _test_command_words(config: dict) -> list[list[str]]:
    """The words of each configured test command: the third entry of `commands` (the test command) and the
    fourth (the full or end-to-end suite); an entry that is not set is left out, [] when neither is set."""
    parts = _split_commands_cell(config.get("commands", ""))
    found: list[list[str]] = []
    for part in parts[2:4]:
        command = part.strip("`").strip()
        if command.lower() not in ("", "(not set)", "none"):
            found.append(command.split())
    return found


def _normal_program(word: str) -> str:
    name = _command_name(word)
    return "python" if name in ("python3", "py") else name


# Interpreter options that do not change which script runs: `-u`, `-B`, `-I`, `-E`, `-O`, `-s`, `-S`, `-q`,
# `-v`, `-X <opt>` / `-Xopt`, `-W <arg>` / `-Warg`, and the launcher's version `-3`, `-3.12`, `-3-64`.
# Anything else (`-m`, `-c`, an unknown option) ends the list and counts as part of the command.
_PYTHON_OPTION_RE = re.compile(r"-(?:[BEIOsSuqv]+|[XW].+|\d(?:\.\d+)?(?:-\d+)?)")


def _without_python_options(words: list[str]) -> list[str]:
    """`words` of a Python call with the options of _PYTHON_OPTION_RE between the program and the script
    removed; any other command is returned as it is."""
    if not words or _normal_program(str(words[0])) != "python":
        return words
    index = 1
    while index < len(words):
        word = str(words[index])
        if word in ("-X", "-W") and index + 1 < len(words):
            index += 2
        elif _PYTHON_OPTION_RE.fullmatch(word):
            index += 1
        else:
            break
    return [words[0], *words[index:]]


def _runs_test_command(words: list[str], test: list[str]) -> bool:
    """True if the simple command `words` starts with the words of the test command. The program is compared
    by name (`python3` = `python`, directory and `.exe` dropped); a later word of the test command that is a
    path (`tests/run.py`) also matches the same path spelled with a longer directory in front
    (`D:/clone/tests/run.py`), since a run in a copy is the same run in another tree. Interpreter options in
    front of the script (`py -3 tests/run.py`, `python -X utf8 tests/run.py`) do not change the run."""
    words, test = _without_python_options(words), _without_python_options(test)
    if len(words) < len(test) or _normal_program(str(words[0])) != _normal_program(test[0]):
        return False
    for word, wanted in zip(words[1:], test[1:]):
        have = str(word).replace("\\", "/")
        want = wanted.replace("\\", "/").removeprefix("./")
        if have != want and not ("/" in want and have.endswith("/" + want)):
            return False
    return True


def _test_run_trees(
    command: str, cwd: str, root: Path, tests: list[list[str]], parse: Optional[Parse] = None,
) -> list[tuple[str, bool]]:
    """(path, is a directory) of the tree each run of a test command (`tests`) in `command` reads: the directory it
    runs in (the call's cwd, moved by a literal `cd` in front of it) and every word of the run that names an
    existing file or directory. Paths are in the form write_scope._normalize_candidate_path gives. `parse` is
    the dispatcher's reading of `command`; without it the command is read here."""
    if parse is None:
        parse = Parse("Bash", command)
    trees: list[tuple[str, bool]] = []
    current = cwd
    for words in parse.stripped():
        if not words:
            continue
        if _command_name(str(words[0])) in _CD_NAMES:
            operands = [str(word) for word in words[1:] if not str(word).startswith("-")]
            if operands and not _INLINE_DYNAMIC_RE.search(operands[0]):
                resolved = _resolve_path(operands[0], current)
                if resolved is not None:
                    current = str(resolved)
            continue
        if not any(_runs_test_command(words, test) for test in tests):
            continue
        places: list[tuple[str, bool]] = [(current, True)]
        for word in [str(one) for one in words[:_MAX_TREE_WORDS]]:
            if word.startswith("-") and "=" in word:
                word = word.split("=", 1)[1]
            if not word or word.startswith("-") or _INLINE_DYNAMIC_RE.search(word) or any(c in word for c in "*?"):
                continue
            resolved = _resolve_path(word, current)
            try:
                if resolved is not None and resolved.exists():
                    places.append((str(resolved), resolved.is_dir()))
            except OSError:
                continue
        for place, is_dir in places:
            rel = _normalize_candidate_path(place, root, current)
            if rel is not None and (rel, is_dir) not in trees:
                trees.append((rel, is_dir))
    return trees


def _tree_meets_scope(tree: str, is_dir: bool, scope: dict) -> Optional[str]:
    """The pattern of a worker's `Write scope:` (or a description of it) that meets the tree a test run reads,
    else None. A pattern below .act-local/tmp/ is an isolated copy: it counts only for a tree that is itself
    below .act-local/tmp/ (the copy, a part of it or a folder inside it), never for the project root or a
    folder that merely contains the area. A worker without a `Write scope:` line writes everywhere."""
    if scope.get("mode") == "unrestricted":
        return _describe(scope)
    if scope.get("mode") != "patterns":
        return None
    in_tmp = tree.startswith(_TMP_PREFIX)
    region = "**" if tree in (".", "") else (f"{tree}/**" if is_dir else tree)
    for pattern in scope.get("patterns") or []:
        if not isinstance(pattern, str) or (pattern.startswith(_TMP_PREFIX) and not in_tmp):
            continue
        if _patterns_overlap(pattern, region):
            return pattern
    return None


def _hint_file(root: Path, tool_use_id: str) -> Optional[Path]:
    if not isinstance(tool_use_id, str) or not _SAFE_ID_RE.match(tool_use_id):
        return None
    return _worker_scopes_dir(root) / _HINTS_DIRNAME / f"{tool_use_id}.json"


def _queue_hint(root: Path, tool_use_id: object, text: str, payload: "dict | None" = None) -> None:
    """Owe `text` to this call's PostToolUse (note_main_session_overlap); old leftovers (a call refused by a later
    check never gets one) are removed on the way. Without a usable tool_use_id nothing is queued."""
    path = _hint_file(root, tool_use_id) if isinstance(tool_use_id, str) else None
    if path is None or not actlib.local_write_ok(root, path):  # behind a link out of the project: nothing queued
        return
    _queue_pending_note(path, text, payload)
    try:
        limit = time.time() - _OVERLAP_ENTRY_TTL.total_seconds()
        for old in path.parent.glob("*.json"):
            if old != path and old.stat().st_mtime < limit:
                old.unlink()
    except OSError:
        pass


def _main_session_mode(config: dict) -> str:
    """`off` when the switch is off, else `warn`: the main session is never refused, so a `block` row counts as
    `warn` here. Its notes are hints to the main session, never an entry of the incident log."""
    if _check_mode(config, "worker-scope-overlap", default="block") == "off":
        return "off"
    return "warn"


def _say(root: Path, payload: dict, text: str) -> None:
    """The note: on stdout like any warn check (transcript) and queued for the model."""
    print(text)
    _queue_hint(root, payload.get("tool_use_id"), text, payload)


def check_main_session_overlap(payload: dict) -> int:
    """The orchestrator gets notes, never a refusal (R-cost-delegate), under the switch of
    check_worker_scope_overlap. (1) A path it writes, with a file tool or as a write target of a shell command, that
    falls under the `Tests:` of a running worker. (2) A shell command that runs the configured test command or full suite
    (third and fourth entry of `commands`) in a tree a running worker writes in. Always returns 0. A worker's own call is not looked at (write_scope does)."""
    config = actlib.read_config()
    if _main_session_mode(config) == "off" or payload.get("agent_id"):
        return 0
    tool_name = payload.get("tool_name")
    if tool_name not in _TOOL_PATH_FIELDS and tool_name not in ("Bash", "PowerShell"):
        return 0
    try:
        root = actlib.repo_root()
    except RuntimeError:
        return 0
    running = _running_entries(root)
    if not running:
        return 0

    testers = [(worker_id, entry) for worker_id, entry in running if _tests_of(entry)]
    if testers:
        try:
            targets, inline = _main_write_paths(payload, root)
        except _inline_code.ReaderFailure:
            targets, inline = [], []  # inline code the reader fails on is not looked at (named limit)
        candidates = [(raw, _placed(raw, base, root, _is_dynamic_target(raw) and not literal))
                      for raw, base, literal in targets]
        candidates += [
            (raw, _placed(_inline_literal_path(raw, base, root), base, root, _INLINE_DYNAMIC_RE.search(raw) is not None))
            for raw, base in inline
        ]
        for raw, placed in candidates:
            hit = _first_tests_hit(placed, testers) if placed is not None else None
            if hit is not None:
                _say(root, payload, _write_note(raw, hit[1], hit[0]))
                return 0

    shell = payload.get("tool_input") if tool_name in ("Bash", "PowerShell") else None
    command = shell.get("command") if isinstance(shell, dict) else None
    tests = _test_command_words(config) if isinstance(command, str) else []
    if tests:
        cwd_raw = payload.get("cwd")
        cwd = cwd_raw if isinstance(cwd_raw, str) and cwd_raw else str(root)
        for tree, is_dir in _test_run_trees(command, cwd, root, tests, parse_for(payload, command)):
            for worker_id, entry in running:
                shown = _tree_meets_scope(tree, is_dir, entry)
                if shown is None:
                    continue
                writer = (
                    "a worker with no `Write scope:` line (it counts as writing everywhere)"
                    if entry.get("mode") == "unrestricted" else f"that worker's `Write scope: {shown}`"
                )
                _say(root, payload, (
                    f"[act] note: a running worker writes in the tree this test run reads: "
                    f"{'the project root' if tree in ('.', '') else tree} meets {writer} "
                    f"(worker {worker_id}) — a failure may come from a half-written file (R-cost-delegate). Not "
                    "refused; the way out: run it after that worker has ended, or against an isolated copy (a clone "
                    "or worktree)"
                ))
                return 0
    return 0


def note_main_session_overlap(payload: dict) -> Optional[str]:
    """PostToolUse counterpart: the hint check_main_session_overlap queued for this very call (matched by
    tool_use_id), once; None when there is none. Registered in dispatch.py's _POST_TOOL_USE_NOTES."""
    tool_use_id = payload.get("tool_use_id")
    if payload.get("agent_id") or not isinstance(tool_use_id, str):
        return None
    try:
        path = _hint_file(actlib.repo_root(), tool_use_id)
    except RuntimeError:
        return None
    if path is None or not path.is_file() or not actlib.local_write_ok(actlib.repo_root(), path):
        return None  # behind a link out of the project nothing is read or removed
    # a row switched off after the hint was queued: nothing is said, the file still goes
    notes = [] if _main_session_mode(actlib.read_config()) == "off" else _pop_pending_notes(path, payload)
    try:
        path.unlink()
    except OSError:
        pass
    return "\n".join(notes) if notes else None


def _remove_worker_scope(root: Path, tool_use_id: str) -> None:
    path = _worker_scope_file(root, tool_use_id)
    if path is None or not actlib.local_write_ok(root, path):  # behind a link out of the project: nothing removed
        return
    for _attempt in range(20):
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.05)  # Windows: briefly held open by a concurrent reader; the TTL is the last resort


def _moment_of(text: object) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if moment is not None and moment.tzinfo is None:
        moment = moment.astimezone()  # a naive time is local time (test_env writes its own with an offset)
    return moment


def _note_worker_servers(root: Path, entry: dict, agent_id: object) -> None:
    """A worker ended: for each live test server registered for it (test_env.py, `.act-local/test-env/`) one note
    to the orchestrator that names the port and the stop command. Registered for it: `worker` equals the agent id or
    the role of the start, or, with no `worker`, the server was started after the worker's start (the entry's "ts").
    Never raises, never changes a verdict; only when the folder exists, and only a PID check."""
    try:
        if not (root / ".act-local" / "test-env").is_dir():
            return
        import test_env
        names = {name for name in (agent_id, entry.get("agent_id"), entry.get("role")) if isinstance(name, str) and name}
        begun = _moment_of(entry.get("ts"))
        label = agent_id if isinstance(agent_id, str) and agent_id else entry.get("role") or "?"
        for server in test_env.live_entries(root):
            started = _moment_of(server.started)
            if server.worker:
                if server.worker not in names:
                    continue
            elif begun is None or started is None or started <= begun:
                continue
            from . import protected_watch
            protected_watch.queue_orchestrator_note(
                str(root).replace("\\", "/"),
                f"[act] note: worker {label} ended while its registered test server on port {server.port} "
                f"(slot {server.slot}) still runs -- python .act/scripts/test_env.py stop {server.port}")
    except Exception:  # noqa: BLE001 - a note must never break the check or the event
        return


def _mark_worker_scope(root: Path, tool_use_id: str, ended: bool, agent_id: object = None) -> None:
    """Mark the entry of one Agent/Task start as ended (the worker stopped), or clear that mark and renew
    the entry's time (the worker runs again). Nothing else of the entry changes; an entry that is missing,
    unreadable or already in that state is left alone, and none is created. Marking an entry ended also
    queues the note on the worker's live test servers (_note_worker_servers)."""
    path = _worker_scope_file(root, tool_use_id)
    entry = _read_json_object(path) if path is not None else None
    if path is None or entry is None or _entry_has_ended(entry) == ended:
        return
    now = datetime.now(timezone.utc).isoformat()
    if ended:
        entry["ended"] = now
    else:
        entry.pop("ended", None)
        entry["ts"] = now
    stored = _store_worker_scope_entry(path, entry)
    if ended and stored:
        _note_worker_servers(root, entry, agent_id)


def _mark_agent_scope(payload: dict, agent_id: object, ended: bool) -> bool:
    """Find the entry of the worker `agent_id` through its meta.json ("toolUseId") in the session's
    subagents folder (payload transcript_path, _worker_files_folder) or next to the worker's own transcript
    (agent_transcript_path) and mark it (_mark_worker_scope). An id that is not a safe filename, a meta.json
    that is missing or has no toolUseId: nothing happens. True when a meta.json named a toolUseId (the entry is
    marked if there is one), False when nothing was found that way."""
    if not isinstance(agent_id, str) or not _SAFE_ID_RE.match(agent_id):
        return False
    metas: list[Path] = []
    transcript = payload.get("transcript_path")
    folder = _worker_files_folder(transcript, payload.get("session_id"), agent_id)
    if folder is not None:
        metas.append(folder / f"agent-{agent_id}.meta.json")
    agent_transcript = payload.get("agent_transcript_path")
    if isinstance(agent_transcript, str) and agent_transcript:
        metas.append(Path(agent_transcript).with_suffix(".meta.json"))
    root = actlib.repo_root()
    for meta_path in metas:
        meta = _read_json_object(meta_path)
        tool_use_id = meta.get("toolUseId") if meta else None
        if isinstance(tool_use_id, str) and tool_use_id:
            _mark_worker_scope(root, tool_use_id, ended, agent_id)
            return True
    return False


def _end_session_scopes(session: object) -> None:
    """SessionEnd with a reason other than "clear": the session's workers end with it, so mark every entry that
    stores exactly this session id as ended (_mark_worker_scope, as SubagentStop does). An entry that stores another
    session, none, or whose "session" is not a string equal to `session`, is left alone, and so is an empty or
    missing `session`: it matches nothing."""
    if not isinstance(session, str) or not session:
        return
    root = actlib.repo_root()
    try:
        files = sorted(_worker_scopes_dir(root).glob("*.json"))
    except OSError:
        return
    for path in files:
        entry = _read_json_object(path)
        if entry is None or entry.get("session") != session:
            continue
        _mark_worker_scope(root, path.stem, True, entry.get("agent_id"))


def _mark_claimed_scope(agent_id: object, session: object = None) -> None:
    """SubagentStop of a worker whose end the meta.json mapping could not find (Copilot writes none): mark the entry
    that carries this `agent_id` (written by write_scope._claim_worker_entry) as ended. Entries of other workers,
    and an entry nobody claimed, are left alone (the latter ends with its time limit). An entry that stores another
    session than the stop's (both set) is another worker's: the same id in another session ends nothing here."""
    if not isinstance(agent_id, str) or not agent_id:
        return
    root = actlib.repo_root()
    try:
        files = sorted(_worker_scopes_dir(root).glob("*.json"))
    except OSError:
        return
    for path in files:
        entry = _read_json_object(path)
        if entry is None or entry.get("agent_id") != agent_id:
            continue
        stored = entry.get("session")
        if isinstance(stored, str) and stored and isinstance(session, str) and session and stored != session:
            continue
        _mark_worker_scope(root, path.stem, True, agent_id)


_FOREGROUND_META_LIMIT = 100  # meta.json files of one session looked at for a finished foreground worker
_FOREGROUND_LISTING_LIMIT = 2000  # directory entries listed for that, before the newest are picked
_FOREGROUND_META_BYTES = 65_536  # a meta.json larger than this is not the harness's (skipped)


def _end_foreground_worker(payload: dict) -> None:
    """PostToolUse of an Agent/Task call: mark the call's entry ended when its worker ran in the foreground and
    has finished, which the harness shows in the worker's meta.json and nowhere in the hook payload (a background
    start gets the same PostToolUse right at its start, with a response that looks alike). Only this positive
    pattern frees the entry: an entry for exactly this tool_use_id exists and is not ended, it stored the
    transcript path of the session that started it, and in that session's `subagents/` folder (after a resumed
    session there may be several: _worker_files_folders) a meta.json has "toolUseId" equal to this tool_use_id,
    "requestShape" exactly "foreground" and "finished" exactly true. Anything else keeps the entry: no stored path,
    no or unreadable folder or meta.json, a background worker, a meta.json without "finished" or with another value,
    another "toolUseId", an empty response. The look-up is bounded (the folder search by its own limits): at most
    _FOREGROUND_LISTING_LIMIT names listed and the _FOREGROUND_META_LIMIT newest meta.json files read (each of at
    most _FOREGROUND_META_BYTES), so a session with very many workers costs a bounded time."""
    tool_use_id = payload.get("tool_use_id")
    if not isinstance(tool_use_id, str) or not tool_use_id or payload.get("agent_id"):
        return
    root = actlib.repo_root()
    path = _worker_scope_file(root, tool_use_id)
    entry = _read_json_object(path) if path is not None else None
    if entry is None or _entry_has_ended(entry):
        return
    stored = entry.get("transcript_path")
    if not isinstance(stored, str) or not stored:
        return
    folders, _complete = _worker_files_folders(Path(stored), entry.get("session"),
                                               Path(stored).with_suffix("") / "subagents")
    found: list[tuple[float, str, str]] = []
    listed = 0
    for folder in folders:
        try:
            with os.scandir(folder) as listing:
                for item in listing:
                    if listed >= _FOREGROUND_LISTING_LIMIT:  # every name counts, whatever its kind
                        break
                    listed += 1
                    if item.name.startswith("agent-") and item.name.endswith(".meta.json"):
                        try:
                            info = item.stat()
                        except OSError:
                            continue
                        if info.st_size <= _FOREGROUND_META_BYTES:
                            found.append((info.st_mtime, item.name, item.path))
        except OSError:
            continue  # a missing or unreadable folder frees nothing
    for _modified, _name, meta_path in sorted(found, reverse=True)[:_FOREGROUND_META_LIMIT]:
        try:
            with open(meta_path, "r", encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict) and meta.get("toolUseId") == tool_use_id:
            if meta.get("requestShape") == "foreground" and meta.get("finished") is True:
                _mark_worker_scope(root, tool_use_id, True)
            return


def observe(event: str, payload: dict) -> None:
    """SubagentStop and the orchestrator's TaskStop (PostToolUse): mark the stopped worker's entry ended.
    SessionEnd with a reason other than "clear" (a missing reason too): mark every entry stored with that event's
    session id ended (_end_session_scopes); SessionEnd "clear" and every SessionStart change nothing.
    SubagentStart: clear that mark when a stopped worker is continued. PostToolUse of an Agent/Task call: mark
    the entry ended when that worker ran in the foreground and has finished (_end_foreground_worker; a
    background agent gets the same PostToolUse right at its start and keeps its entry). PostToolUseFailure of an
    Agent/Task call and PermissionDenied of one (auto mode refused the start): drop the entry of a start that
    did not run. Never raises; an agent without an entry (the harness's own helper agents) is passed over
    silently."""
    try:
        if event in ("PostToolUseFailure", "PermissionDenied"):
            tool_use_id = payload.get("tool_use_id")
            if (
                payload.get("tool_name") in _WORKER_TOOL_NAMES
                and not payload.get("agent_id")
                and isinstance(tool_use_id, str)
                and tool_use_id
            ):
                _remove_worker_scope(actlib.repo_root(), tool_use_id)
            return
        if event == "PostToolUse":
            if payload.get("tool_name") == "TaskStop" and not payload.get("agent_id"):
                tool_input = payload.get("tool_input")
                _mark_agent_scope(payload, tool_input.get("task_id") if isinstance(tool_input, dict) else None, True)
            elif payload.get("tool_name") in _WORKER_TOOL_NAMES:
                _end_foreground_worker(payload)
            return
        if event in ("SubagentStop", "SubagentStart"):
            found = _mark_agent_scope(payload, payload.get("agent_id"), event == "SubagentStop")
            if event == "SubagentStop" and not found:
                _mark_claimed_scope(payload.get("agent_id"), payload.get("session_id"))
            return
        if event == "SessionEnd" and payload.get("reason") != "clear":
            _end_session_scopes(payload.get("session_id"))
    except Exception:  # noqa: BLE001 — an observer must never break the event
        return
