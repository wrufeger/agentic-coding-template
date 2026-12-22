#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Free the recorded write scope of a worker of THIS session that demonstrably ended. The orchestrator's
#          Agent/Task start records an entry under .act-local/worker-scopes/<tool_use_id>.json, and a later start whose
#          scope overlaps a running worker's entry is refused (checks/worker_scope_overlap.py). The hook frees an entry
#          by itself only where the worker's end is visible to it; an entry whose worker ended in a way it cannot read
#          stays until its time limit. This script frees such an entry when the session's own transcript proves the end.
#
# Usage:
#   python .act/scripts/worker_scopes.py                  # list the not-ended entries of this session; changes nothing
#   python .act/scripts/worker_scopes.py --free <id>      # mark one entry ended, only with a proof of the worker's end
#
# The session is the one in CLAUDE_CODE_SESSION_ID. `--free` refuses (reason on stderr, exit 1, nothing changed) unless
# every one of these holds:
#   1. <id> is a tool_use_id of the form the entry files are named by.
#   2. The entry `.act-local/worker-scopes/<id>.json` exists, is readable and is not marked ended.
#   3. The entry's `session` is the session in CLAUDE_CODE_SESSION_ID.
#   4. The entry's `transcript_path` is `<session>.jsonl` in this project's folder under ~/.claude/projects/ (~ is
#      %USERPROFILE% on Windows) or anywhere below that folder's `<session>/` (a resumed session), links resolved, an
#      existing file.
#   5. That transcript proves the worker's end, one of two shapes (anything else, a start receipt included, proves
#      nothing):
#        - a `tool_result` of the Agent/Task call <id> whose sibling `toolUseResult` is an object with the status
#          `completed` and no `isAsync` (a foreground worker's result);
#        - a harness line `type: queue-operation`, `operation: enqueue` whose content starts as a task notification naming
#          <id> in its `tool-use-id` and one of the statuses `completed`, `failed`, `stopped` ahead of the notification's
#          summary and result (a background worker's end).
#      The latest such line counts, and only when it is not older than the entry's start time and the worker's own
#      transcript (`<session>/subagents/agent-<agent id of that line>.jsonl`, found as the hooks find it,
#      write_scope._worker_files_folder) exists and no copy of it changed after it: a message resumes a worker that has
#      ended, and it then writes there.
#   6. The entry is only marked ended (the mark the hook's own end events set); nothing is deleted, and the output names
#      the entry and the proof with its timestamp.
#   7. The transcript is read within limits: at most 300 MB and 30 seconds. A spent limit refuses, with that message.
# A line that is truncated or not JSON is skipped. Another worker running this script frees only what is proven ended,
# so it needs no lock of its own. Stdlib only.
#
# One exception, for a host that has no such variable and no such transcript: without CLAUDE_CODE_SESSION_ID (unset
# or empty; a value that is set but is no session id is refused as before),
# `--free <id>` frees an entry that was registered under Copilot (its `host` is `copilot`, stored by the start) and
# is not marked ended, when <id> is named on the command line. There is no proof of the worker's end to read, so the
# call itself is the owner's word that it ended; the action is the same mark. An entry of Claude Code (no `host`),
# and every call with the variable set, goes by the rules above.

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import actlib  # noqa: E402

MAX_TRANSCRIPT_BYTES = 300 * 1024 * 1024
MAX_READ_SECONDS = 30.0
_QUIET_SLACK_SECONDS = 1.0  # a worker's last own line is written before the line that reports its end
_LINE_CAP = 8 * 1024 * 1024  # one transcript line longer than this is skipped, not held in memory
_END_STATUSES = ("completed", "failed", "stopped")  # of a background worker's task notification
_NOTIFICATION_ID_RE = re.compile(r"<tool-use-id>\s*([A-Za-z0-9_-]+)\s*</tool-use-id>")
_NOTIFICATION_AGENT_RE = re.compile(r"<task-id>\s*([A-Za-z0-9_-]+)\s*</task-id>")
_NOTIFICATION_STATUS_RE = re.compile(r"<status>\s*([A-Za-z_-]+)\s*</status>")
_NOTIFICATION_BODY_RE = re.compile(r"<(?:summary|result)>")


class Refusal(Exception):
    """A reason the script does not go on; main() prints it and exits 1 with nothing changed."""


@dataclass(frozen=True)
class Proof:
    agent: str  # the worker's agent id, as the line names it
    kind: str  # what showed the end
    timestamp: str  # the transcript line's own timestamp ("" when it has none)


@dataclass(frozen=True)
class Helpers:
    """The hook modules' own helpers: the script reads and marks entries exactly as the hooks do."""
    safe_id: "re.Pattern[str]"
    has_ended: Callable[..., Any]
    read_json: Callable[..., Any]
    scope_file: Callable[..., Any]
    scopes_dir: Callable[..., Any]
    mark: Callable[..., Any]
    files_folder: Callable[..., Any]
    files_folders: Callable[..., Any]


def _load_helpers(root: Path) -> Helpers:
    hooks_dir = root / ".act" / "hooks"
    if not hooks_dir.is_dir():
        raise Refusal(f"{hooks_dir} not found: the hook helpers cannot be loaded")
    hooks_path = str(hooks_dir)
    added = hooks_path not in sys.path
    if added:
        sys.path.insert(0, hooks_path)
    try:
        from checks.worker_scope_overlap import _mark_worker_scope
        from checks.write_scope import (
            _SAFE_ID_RE,
            _entry_has_ended,
            _read_json_object,
            _worker_files_folder,
            _worker_files_folders,
            _worker_scope_file,
            _worker_scopes_dir,
        )
    except Exception as exc:  # noqa: BLE001 - any import failure is a refusal with its cause
        raise Refusal(f"the hook helpers cannot be loaded ({type(exc).__name__}: {exc})") from exc
    finally:
        if added:
            sys.path.remove(hooks_path)
    return Helpers(_SAFE_ID_RE, _entry_has_ended, _read_json_object, _worker_scope_file, _worker_scopes_dir,
                   _mark_worker_scope, _worker_files_folder, _worker_files_folders)


def _own_session(helpers: Helpers) -> str:
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    if not session or not helpers.safe_id.match(session):
        raise Refusal("CLAUDE_CODE_SESSION_ID is not set (or not a session id): the entries of this session cannot be told")
    return session


def _project_transcript_folders(root: Path) -> list[Path]:
    """The folders Claude Code keeps this project's transcripts in: every character but letters and digits of the
    project path (or of the directory the script runs in) replaced by '-'."""
    projects = Path.home() / ".claude" / "projects"
    names = {re.sub(r"[^A-Za-z0-9]", "-", str(root)), re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd()))}
    return [projects / name for name in sorted(names)]


def _lies_for_session(resolved: Path, folder: Path, session: str) -> bool:
    """Whether a resolved transcript path lies directly in the project's transcript `folder`, or is a
    `<session>.jsonl` anywhere below `<folder>/<session>/` (not resolved: a link there that leads out does not pass)."""
    if os.path.normcase(str(resolved.parent)) == os.path.normcase(str(folder)):
        return True
    below = os.path.normcase(str(folder / session)) + os.sep
    return (os.path.normcase(str(resolved)).startswith(below)
            and os.path.normcase(resolved.name) == os.path.normcase(f"{session}.jsonl"))


def _entry_transcript(entry: dict, session: str, root: Path) -> Path:
    """The transcript an entry names, when it is `<session>.jsonl` in this project's folder under
    ~/.claude/projects/ or below that folder's `<session>/` and exists; else a Refusal naming what is wrong."""
    stored = entry.get("transcript_path")
    if not isinstance(stored, str) or not stored:
        raise Refusal("the entry stores no transcript path: its worker's end cannot be looked up")
    path = Path(stored)
    if path.stem != session:
        raise Refusal(f"the entry's transcript {path.name} is not the transcript of session {session}")
    try:
        resolved = path.resolve()
        folders = [folder.resolve() for folder in _project_transcript_folders(root) if folder.is_dir()]
    except OSError as exc:
        raise Refusal(f"the entry's transcript path cannot be resolved ({type(exc).__name__})") from exc
    if not any(_lies_for_session(resolved, folder, session) for folder in folders):
        raise Refusal("the entry's transcript lies outside this project's folder under ~/.claude/projects/")
    if not resolved.is_file():
        raise Refusal(f"the entry's transcript {resolved.name} does not exist")
    return resolved


def _notification(text: str) -> Optional[tuple[str, str, str]]:
    """(tool-use-id, status, agent id) of `text` when it is a task notification, read from the part before its summary
    and result (those may quote anything), else None."""
    if not text.startswith("<task-notification>"):
        return None  # a message that quotes one
    body = _NOTIFICATION_BODY_RE.search(text)
    head = text[:body.start()] if body is not None else text
    found = [pattern.search(head) for pattern in (_NOTIFICATION_ID_RE, _NOTIFICATION_STATUS_RE, _NOTIFICATION_AGENT_RE)]
    if any(match is None for match in found):
        return None
    return tuple(match.group(1) for match in found)  # type: ignore[union-attr, return-value]


def _line_proofs(entry: object, wanted: set[str]) -> dict[str, Proof]:
    """The end proofs one parsed transcript line gives for the ids in `wanted` (see the header, point 5)."""
    if not isinstance(entry, dict) or entry.get("isSidechain"):
        return {}
    stamp = entry.get("timestamp")
    timestamp = stamp if isinstance(stamp, str) else ""
    if entry.get("type") == "queue-operation":
        content = entry.get("content")
        parsed = _notification(content) if entry.get("operation") == "enqueue" and isinstance(content, str) else None
        if parsed is not None and parsed[0] in wanted and parsed[1] in _END_STATUSES:
            return {parsed[0]: Proof(parsed[2], f"task notification, status {parsed[1]}", timestamp)}
        return {}
    if entry.get("type") != "user":
        return {}
    result = entry.get("toolUseResult")
    message = entry.get("message")
    blocks = message.get("content") if isinstance(message, dict) else None
    if not isinstance(result, dict) or not isinstance(blocks, list):
        return {}
    if result.get("status") != "completed" or result.get("isAsync"):
        return {}  # a start receipt (async_launched, isAsync), an error text or any other state proves nothing
    results = [block for block in blocks if isinstance(block, dict) and block.get("type") == "tool_result"]
    if len(results) != 1 or results[0].get("is_error"):
        return {}  # `toolUseResult` belongs to one result; with several it is not known which
    tool_use_id, agent = results[0].get("tool_use_id"), result.get("agentId")
    if not isinstance(tool_use_id, str) or tool_use_id not in wanted or not isinstance(agent, str):
        return {}
    return {tool_use_id: Proof(agent, "foreground result, status completed", timestamp)}


def _when(stamp: object) -> Optional[datetime]:
    """An ISO timestamp as an aware datetime (a naive one is read as UTC), else None."""
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00")) if isinstance(stamp, str) else None
    except ValueError:
        return None
    return when.replace(tzinfo=timezone.utc) if when is not None and when.tzinfo is None else when


def _stayed_quiet(transcript: Path, proof: Proof, helpers: Helpers) -> bool:
    """Whether the worker's own transcript exists and no copy of it below the session folder changed after the line
    that reports its end. A search that could not finish proves nothing."""
    ended = _when(proof.timestamp)
    if ended is None or not re.fullmatch(r"[A-Za-z0-9_-]+", proof.agent):
        return False
    try:
        folder = helpers.files_folder(str(transcript), transcript.stem, proof.agent)
        if folder is None:
            return False
        name = f"agent-{proof.agent}.jsonl"
        changed = (folder / name).stat().st_mtime
        folders, complete = helpers.files_folders(transcript, transcript.stem, folder, search=True)
        if not complete:
            return False
        for other in folders:
            try:
                changed = max(changed, (other / name).stat().st_mtime)
            except FileNotFoundError:
                continue
    except OSError:
        return False
    return changed <= ended.timestamp() + _QUIET_SLACK_SECONDS


def find_end_proofs(transcript: Path, started: dict[str, object],
                    helpers: Helpers) -> dict[str, Proof]:
    """The end proof of each id in `started` (id -> the entry's `ts`) that `transcript` shows: the latest one, not
    older than that time, of a worker that wrote nothing after it. A truncated or unparsable line is skipped. Refusal when the file is larger than MAX_TRANSCRIPT_BYTES or the reading takes longer than MAX_READ_SECONDS."""
    try:
        size = transcript.stat().st_size
    except OSError as exc:
        raise Refusal(f"the transcript cannot be read ({type(exc).__name__}: {transcript.name})") from exc
    if size > MAX_TRANSCRIPT_BYTES:
        raise Refusal(f"the transcript {transcript.name} is {size // (1024 * 1024)} MB, over the limit of "
                      f"{MAX_TRANSCRIPT_BYTES // (1024 * 1024)} MB: nothing was read")
    deadline = time.monotonic() + MAX_READ_SECONDS
    proofs: dict[str, Proof] = {}
    wanted = set(started)
    try:
        with transcript.open("r", encoding="utf-8", errors="replace") as handle:
            while True:
                if time.monotonic() > deadline:
                    raise Refusal(f"reading the transcript {transcript.name} took longer than "
                                  f"{int(MAX_READ_SECONDS)} seconds: stopped, nothing freed")
                line = handle.readline(_LINE_CAP)
                if not line:
                    break
                if not line.endswith("\n") and len(line) >= _LINE_CAP:
                    while True:  # an over-long line: skip the rest of it
                        rest = handle.readline(_LINE_CAP)
                        if not rest or rest.endswith("\n"):
                            break
                    continue
                if not any(tool_use_id in line for tool_use_id in wanted):
                    continue
                try:
                    parsed = json.loads(line)
                except ValueError:
                    continue  # truncated or not JSON
                for tool_use_id, proof in _line_proofs(parsed, wanted).items():
                    ended, start = _when(proof.timestamp), _when(started[tool_use_id])
                    known = _when(proofs[tool_use_id].timestamp) if tool_use_id in proofs else None
                    if ended is not None and start is not None and ended >= max(start, known or start):
                        proofs[tool_use_id] = proof
    except OSError as exc:
        raise Refusal(f"the transcript cannot be read ({type(exc).__name__}: {transcript.name})") from exc
    return {tool_use_id: proof for tool_use_id, proof in proofs.items()
            if _stayed_quiet(transcript, proof, helpers)}


def _describe_entry(entry: dict) -> str:
    mode = entry.get("mode")
    if mode == "unrestricted":
        write = "no `Write scope:` line (everything)"
    elif mode == "none":
        write = "`Write scope: none`"
    elif mode == "patterns":
        write = "`Write scope: " + ", ".join(str(p) for p in entry.get("patterns") or []) + "`"
    else:
        write = f"scope mode {mode!r}"
    tests = entry.get("tests")
    if isinstance(tests, list) and tests:
        write += ", `Tests: " + ", ".join(str(p) for p in tests) + "`"
    return write


def _list(root: Path, helpers: Helpers) -> int:
    session = _own_session(helpers)
    folder = helpers.scopes_dir(root)
    rows: list[tuple[str, str, str, dict]] = []  # (start, id, path name, entry)
    unreadable = 0
    try:
        files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    except OSError as exc:
        raise Refusal(f"{folder} cannot be listed ({type(exc).__name__})") from exc
    for path in files:
        if not helpers.safe_id.match(path.stem):
            continue
        entry = helpers.read_json(path)
        if entry is None:
            unreadable += 1
            continue
        if helpers.has_ended(entry) or entry.get("session") != session:
            continue
        stamp = entry.get("ts")
        rows.append((stamp if isinstance(stamp, str) else "", path.stem, path.name, entry))
    rows.sort()
    by_transcript: dict[Path, dict[str, object]] = {}
    reasons: dict[str, str] = {}
    for _start, tool_use_id, _name, entry in rows:
        try:
            transcript = _entry_transcript(entry, session, root)
        except Refusal as exc:
            reasons[tool_use_id] = str(exc)
            continue
        by_transcript.setdefault(transcript, {})[tool_use_id] = entry.get("ts")
    proofs: dict[str, Proof] = {}
    for transcript, started in by_transcript.items():
        proofs.update(find_end_proofs(transcript, started, helpers))
    for start, tool_use_id, _name, entry in rows:
        proof = proofs.get(tool_use_id)
        if proof is not None:
            ended = f"end proven ({proof.kind}, {proof.timestamp or 'no timestamp'})"
        else:
            ended = "end not proven" + (f" ({reasons[tool_use_id]})" if tool_use_id in reasons else "")
        print(f"{tool_use_id}  started {start or 'unknown'}  {_describe_entry(entry)}  {ended}")
    if not rows:
        print("no running entries of this session")
    else:
        print(f"{len(rows)} running entries of this session; free one with proven end: "
              "python .act/scripts/worker_scopes.py --free <id>")
    if unreadable:
        print(f"{unreadable} entry files could not be read and are not listed")
    return 0


def _free_unproven(root: Path, helpers: Helpers, path: Path, tool_use_id: str) -> int:
    """Mark the entry of a Copilot worker ended on the owner's named id alone (no session variable, no transcript
    that shows the end). Same action as a proven free: the entry is marked ended, never deleted."""
    helpers.mark(root, tool_use_id, True)
    after = helpers.read_json(path)
    if after is None or not helpers.has_ended(after):
        raise Refusal(f"the entry for {tool_use_id} could not be marked ended (it may not be writable); it stays")
    print(f"freed {tool_use_id}: marked ended, not deleted; no proof: the entry was registered under Copilot, which "
          "keeps no transcript this script reads, and the id was named explicitly")
    return 0


def _free(root: Path, helpers: Helpers, tool_use_id: str) -> int:
    if not helpers.safe_id.match(tool_use_id):
        raise Refusal(f"{tool_use_id!r} is not a tool_use_id (letters, digits, '_' and '-' only)")
    path = helpers.scope_file(root, tool_use_id)
    if path is None or not path.is_file():
        raise Refusal(f"there is no entry for {tool_use_id} under .act-local/worker-scopes/")
    entry = helpers.read_json(path)
    if entry is None:
        raise Refusal(f"the entry for {tool_use_id} cannot be read")
    if helpers.has_ended(entry):
        raise Refusal(f"the entry for {tool_use_id} is already marked ended")
    try:
        session = _own_session(helpers)
    except Refusal:
        if entry.get("host") != "copilot" or os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip():
            raise  # an entry of Claude Code, or a variable that is set but no session id: refused as before
        return _free_unproven(root, helpers, path, tool_use_id)
    if entry.get("session") != session:
        raise Refusal(f"the entry for {tool_use_id} belongs to another session: it keeps its time limit "
                      "(and, in a later session, the rule that its worker's transcript must be quiet)")
    transcript = _entry_transcript(entry, session, root)
    proof = find_end_proofs(transcript, {tool_use_id: entry.get("ts")}, helpers).get(tool_use_id)
    if proof is None:
        raise Refusal(f"the end of the worker {tool_use_id} is not proven in {transcript.name}: no result of the "
                      "call and no task notification with an end status since it started (a start receipt is no end), or "
                      "the worker's own transcript is missing or changed after it (it may run again); the entry stays")
    helpers.mark(root, tool_use_id, True)
    after = helpers.read_json(path)
    if after is None or not helpers.has_ended(after):
        raise Refusal(f"the entry for {tool_use_id} could not be marked ended (it may not be writable); it stays")
    print(f"freed {tool_use_id}: marked ended, not deleted; proof: {proof.kind}, {proof.timestamp or 'no timestamp'}, "
          f"in {transcript.name}")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        description="List the not-ended worker entries of this session, or free one whose worker's end the "
                    "session's transcript proves (nothing is deleted; an entry without proof stays).")
    parser.add_argument("--free", metavar="ID", help="tool_use_id of the entry to free (only with a proof of its end)")
    args = parser.parse_args(argv)
    try:
        root = actlib.repo_root()
        helpers = _load_helpers(root)
        if args.free is not None:
            return _free(root, helpers, args.free)
        return _list(root, helpers)
    except Refusal as exc:
        print(f"worker_scopes: refused: {exc}", file=sys.stderr)
        return 1
    except RuntimeError as exc:  # actlib.repo_root: not inside a project
        print(f"worker_scopes: refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main())
