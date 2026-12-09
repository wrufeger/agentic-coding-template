#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Claude Code's `statusLine` command: a persistent one-line status shown under the
#          chat. It shows only what is new -- open questions, todos younger than 24 hours, a waiting
#          template update -- and the context size with its limit; everything else (tasks, reports,
#          notes, older todos) stays on the board.
#          Reads the JSON Claude Code passes on stdin (see
#          https://code.claude.com/docs/en/statusline), uses its "cwd"/"workspace" fields to
#          find the project and its "context_window" (else "transcript_path") for the context size
#          (context_size.py), and prints exactly one line. The open entries come from board.py's
#          inbox reading, reused via import (board.py is only ever imported here, never edited or
#          reimplemented).
#
# Usage: not run directly by a person -- invoked by Claude Code itself, once per assistant message,
#        per the "statusLine" command bridge in .act/bridges/settings.hooks.json
#        (actlib.status_line_command()). Can be run by hand for a quick check:
#          echo '{"cwd": "."}' | python .act/hooks/statusline.py
#
# Output format: exactly one line on stdout, e.g.
#   "act · RUN · new: 1 question · ctx 127k/250k"
#                       -- the status field right after "act", from what checks/status_activity.py recorded for
#                          this session: RUN (working), "WAIT 2 (agent 1, shell 1)" (background tasks of the last
#                          Stop; types agent, shell first, then the others; or "WAIT 1 (worker 1)" for a running
#                          worker of this session) or IDLE (nothing of this session runs). No field without a
#                          recorded status or with `status-activity: off`. Examples below leave it out.
#   "act · new: 1 question, 2 todos, /act-update · ctx 260k/250k"
#                       -- the field "new:" lists, in this order and joined by ", ", only the parts
#                          that exist: open questions for this identity or "all" (any age), todos
#                          for them created less than 24 hours ago, "/act-update" while a template
#                          update waits to be installed; then the context size and its limit
#   "act · new: 1 todo · ctx 127k/250k"   -- singular for one; the limit is `context-hint`
#   "act · ctx 125k/250k(1M)"             -- the model's window (1M) is larger than the limit
#   "act · ctx 125k/160k"                 -- `context-hint` 250000 capped at 80 % of a 200k window (no bracket)
#   "act · ctx 127k"                      -- `context-hint` is `off`: no limit
#   "act · ⚠ A1 · new: 1 question"        -- a critical template advisory applies and is not
#                                            acknowledged (advisory.py): right after "act" (after the status field)
#   "act"                                 -- nothing new and no context size known
# The one thing it writes: the model's context window per session, to .act-local/session-state/<session_id>.json
# ({"window": 1000000, "at": <time>}, only when it changed; other keys of that file are kept), for the session
# start, the /clear hint and context_size.py. Nothing is written for a session id that is not plain letters,
# digits, "-" and "_", nor when .act-local is a link or leaves the project.
# Never writes to stderr, never a non-zero exit: any failure (malformed stdin JSON, no project
# found from cwd, an unreadable inbox/tasks directory, ...) prints an empty line and exits 0 — a
# broken status line must never show an error banner in Claude Code, per Claude Code's own
# statusLine contract, and this hook is deliberately never allowed to block anything (unlike
# PreToolUse's write_guard/write_scope/nesting_guard, it has no blocking channel to begin with).
#
# Performance: no git call, no subprocess -- only local file reads (docs/ai/, .act-local/), well under the < 200 ms budget this hook has
# to meet since it runs after every assistant message.

from __future__ import annotations

import json
import os
import stat
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

# Compiled caches go to <project>/.act-local/pyc, as dispatch.py does for the other hooks (this one is run
# straight from the settings, not through dispatch.py), instead of __pycache__/ folders under .act/. Same
# path budget: past it no cache is written at all. Must run before the imports below.
_PYC_PATH_BUDGET = 240  # keep equal to dispatch.py
_PYC_LONGEST_TAIL = 70  # keep equal to dispatch.py


def _pyc_way_is_clear(project_root: Path) -> bool:
    """False when `.act-local` or `.act-local/pyc` is a symbolic link, a Windows junction or another
    name-surrogate reparse point, or when the real path of the cache folder lies outside the project: Python
    would write the compiled caches through it. Keep equal to dispatch.py (standard library only: this runs
    before anything of .act/ is imported)."""
    folder = project_root
    for part in (".act-local", "pyc"):
        folder = folder / part
        try:
            info = os.lstat(folder)
        except OSError:
            return True  # not there yet: Python creates a real folder
        attributes = getattr(info, "st_file_attributes", 0)
        tag = getattr(info, "st_reparse_tag", 0)
        if stat.S_ISLNK(info.st_mode) or (attributes & 0x400 and (not tag or tag & 0x20000000)):
            return False
    try:
        real_root = os.path.normcase(os.path.realpath(project_root))
        real = os.path.normcase(os.path.realpath(folder))
        return os.path.commonpath([real_root, real]) == real_root
    except (OSError, ValueError):  # a path that cannot be resolved is not safe; ValueError: another drive
        return False


try:
    _project_root = Path(__file__).resolve().parents[2]
    _pyc_prefix = _project_root / ".act-local" / "pyc"
    _sources = (str(_project_root / ".act"), os.path.dirname(os.__file__))
    _longest_source = max(len(s) - 2 if s[1:2] == ":" else len(s) for s in _sources)
    if len(str(_pyc_prefix)) + _longest_source + _PYC_LONGEST_TAIL > _PYC_PATH_BUDGET or not _pyc_way_is_clear(_project_root):
        sys.dont_write_bytecode = True
    else:
        sys.pycache_prefix = str(_pyc_prefix)
except (IndexError, OSError, ValueError, RuntimeError):
    sys.dont_write_bytecode = True

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
try:
    # A broken or missing actlib.py/board.py (a half-updated .act/, an unreadable file) must not
    # crash at import time -- that would exit nonzero before main()'s own try/except ever runs,
    # showing an error banner in Claude Code (see the module docstring's "never a non-zero exit").
    # A name left None here still fails inside main()'s try, caught the same way as any other
    # runtime error, ending in the same empty-line, exit-0 fallback.
    import actlib  # noqa: E402 (sys.path setup above must run first)
    import board  # noqa: E402 -- read-only reuse of board.py's own inbox counting, never edited here
except Exception:
    actlib = None  # type: ignore[assignment]
    board = None  # type: ignore[assignment]
try:
    import advisory  # noqa: E402 -- the cached template advisories, files only; a failure only drops the segment
except Exception:
    advisory = None  # type: ignore[assignment]
try:
    # Separate from the imports above: without it the line still shows what is new.
    import context_size  # noqa: E402
except Exception:
    context_size = None  # type: ignore[assignment]

NEW_TODO_HOURS = 24  # a todo counts as new only while younger than this


def _cwd_from_stdin_json(data: dict) -> Optional[str]:
    """The directory to resolve the project from, per Claude Code's statusLine payload
    (https://code.claude.com/docs/en/statusline): "cwd" first, else "workspace" -- either
    "current_dir" or "project_dir" inside it, whichever is present. Every other field in `data`
    (model, transcript_path, output_style, ...) is deliberately ignored -- this hook only ever
    needs to find the project root."""
    cwd = data.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return cwd
    workspace = data.get("workspace")
    if isinstance(workspace, dict):
        for key in ("current_dir", "project_dir"):
            value = workspace.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return None


def _waiting_summary(root: Path) -> tuple[int, list[dict]]:
    """(total_count, entries) for every open inbox entry addressed to this identity or to "all" --
    the same two groups board.py's own "Waiting for you" list shows (board._group_by_recipient()),
    excluding entries addressed to someone else (board's separate "For others" count) since those
    are not, from this identity's own point of view, something to show as "waiting for you" here.
    `entries` is newest-first (board._sort_key()); _new_text() picks what the line shows."""
    inbox_entries = board.read_inbox_entries(root)
    if inbox_entries is None:
        return 0, []
    # Same split as the board: an entry for the assistant (triage pending, or answered and not a
    # note) is not waiting on a person; an answered note is.
    open_entries, _for_assistant = board.split_entries(inbox_entries)
    identity_data = actlib.read_identity(root)
    my_identity = identity_data.get("identity") if identity_data else None
    mine_open, all_open, _other_open = board._group_by_recipient(open_entries, my_identity)
    combined = mine_open + all_open
    return len(combined), combined


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _todo_is_new(created: Optional[str], now: datetime) -> bool:
    """True when the "created:" header value reads as a time less than NEW_TODO_HOURS before `now`
    (a time in the future counts). A naive value is local time, one with an offset is compared
    in UTC; a missing or unreadable value is not new."""
    if not created:
        return False
    text = created.strip()
    if text[-1:] in ("Z", "z"):
        text = text[:-1] + "+00:00"
    try:
        when = datetime.fromisoformat(text)
        if when.tzinfo is None:
            age = now.replace(tzinfo=None) - when
        else:
            age = now.astimezone(timezone.utc) - when
    except (ValueError, OverflowError, OSError):
        return False
    return age < timedelta(hours=NEW_TODO_HOURS)


def _new_text(root: Path, now: Optional[datetime] = None) -> Optional[str]:
    """"new: 1 question, 2 todos, /act-update" -- what is new for the human, else None: the open
    questions (any age) and the todos younger than NEW_TODO_HOURS from _waiting_summary(), and
    "/act-update" while a template update waits (actlib.pending_update(): files only). Each part
    fails on its own: a failure only drops that part."""
    now = now or datetime.now().astimezone()
    parts: list[str] = []
    try:
        _count, entries = _waiting_summary(root)
        questions = sum(1 for entry in entries if entry["kind"] == "question")
        todos = sum(1 for entry in entries if entry["kind"] == "todo" and _todo_is_new(entry["created"], now))
        if questions:
            parts.append(_plural(questions, "question"))
        if todos:
            parts.append(_plural(todos, "todo"))
    except Exception:
        pass
    try:
        info = actlib.pending_update(root)
        if info and info["pending"] and info["label"]:
            parts.append("/act-update")
    except Exception:
        pass
    return "new: " + ", ".join(parts) if parts else None


_SESSION_STATE_MAX_AGE = 30 * 24 * 3600  # session files older than this are removed when a new one is written


def _record_window(data: dict, root: Path) -> None:
    """Write the context window of this session to .act-local/session-state/<session_id>.json when it
    differs from what the file says. Keys other than `window` and `at` stay. Never raises."""
    try:
        session_id = data.get("session_id")
        window = context_size.window_limit(data)
        if not window or not context_size.valid_session_id(session_id):
            return
        path = context_size.session_state_path(root, session_id)
        existing: dict = {}
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            existing = loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            pass
        if existing.get("window") == window or not actlib.local_write_ok(root, path):
            return
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from checks.state_files import write_json_atomic  # noqa: E402
        fresh = not path.exists()
        write_json_atomic(path, {**existing, "window": window, "at": time.time()}, prefix=".session-", sort_keys=True)
        if fresh:
            for old in path.parent.glob("*.json"):
                try:
                    if old.is_symlink() or not old.is_file():
                        continue  # a link, a folder named *.json: never followed, never removed
                    if time.time() - old.stat().st_mtime > _SESSION_STATE_MAX_AGE:
                        old.unlink()
                except OSError:
                    continue  # one broken entry must not end the loop
    except Exception:
        pass


def _context_text(data: Optional[dict], root: Path) -> Optional[str]:
    """"ctx 127k/250k" -- the session's context size from the stdin JSON (or its transcript) and the
    `context-hint` limit ("ctx 127k" when that is `off`), else None. Also records the window (_record_window)."""
    if not data or context_size is None:
        return None
    _record_window(data, root)
    try:
        return context_size.status_segment(data, context_size.hint_threshold(root))
    except Exception:
        return None


def _advisory_text(root: Path) -> Optional[str]:
    """"⚠ A1 A3" -- the template advisories of critical severity that apply to this project and are not
    acknowledged (advisory.status_segment(): files only), else None. A failure only drops the field."""
    if advisory is None:
        return None
    try:
        return advisory.status_segment(root)
    except Exception:
        return None


_TYPE_ORDER = ("agent", "shell")  # the types listed first, in this order; the others follow alphabetically


def _type_name(kind: str) -> str:
    """"subagent" -> "agent"; any other type lower-case with spaces as "-" ("MCP task" -> "mcp-task")."""
    name = "-".join(kind.lower().split()) or "task"
    return "agent" if name == "subagent" else name


def _wait_text(counts: dict) -> Optional[str]:
    """"WAIT 2 (agent 1, shell 1)" for per-type counts, None when there is nothing to wait for."""
    merged: dict[str, int] = {}
    for kind, number in counts.items():
        if isinstance(kind, str) and isinstance(number, int) and not isinstance(number, bool) and number > 0:
            name = _type_name(kind)
            merged[name] = merged.get(name, 0) + number
    if not merged:
        return None
    names = [name for name in _TYPE_ORDER if name in merged] + sorted(name for name in merged if name not in _TYPE_ORDER)
    return f"WAIT {sum(merged.values())} (" + ", ".join(f"{name} {merged[name]}" for name in names) + ")"


def _activity_text(data: Optional[dict], root: Path) -> Optional[str]:
    """"RUN", "WAIT 2 (agent 1, shell 1)" or "IDLE" from the status the hooks recorded for this session
    (checks/status_activity.py), else None: no session id, no file, no status key, a recorded `unknown` state, or
    `status-activity: off`. A recorded IDLE shows "WAIT n (worker n)" while the worker register still holds a
    running worker of this session. A register folder that exists but cannot be listed shows no status; a missing
    or unreadable single entry file reads as no worker (the limit of the register reader)."""
    try:
        if not data or context_size is None:
            return None
        session_id = data.get("session_id")
        if not context_size.valid_session_id(session_id):
            return None
        if actlib.read_config(root).get("status-activity", "on").strip().strip("`").lower() == "off":
            return None
        state = json.loads(context_size.session_state_path(root, session_id).read_text(encoding="utf-8"))
        status = state.get("status") if isinstance(state, dict) else None
        if status == "RUN":
            return "RUN"
        if status not in ("WAIT", "IDLE"):
            return None
        background = state.get("background")
        counts = background.get("counts") if isinstance(background, dict) else None
        text = _wait_text(counts) if status == "WAIT" and isinstance(counts, dict) else None
        if text:
            return text  # the background list and the worker register are not added up
        import worker_block
        register = root / ".act-local" / "worker-scopes"
        if register.is_dir():
            os.listdir(register)  # an OSError here (no status) tells an unreadable folder from an empty one
        mine = [entry for _entry_id, entry in worker_block.running_workers(root) if entry.get("session") == session_id]
        return f"WAIT {len(mine)} (worker {len(mine)})" if mine else "IDLE"
    except Exception:
        return None


def status_line(root: Path, data: Optional[dict] = None) -> str:
    """The one line this hook prints for a project at `root`; `data` is the stdin JSON."""
    segments = ["act"]
    activity = _activity_text(data, root)
    if activity:
        segments.append(activity)  # right after "act": the first thing to look at before ending the session
    warning = _advisory_text(root)
    if warning:
        segments.append(warning)  # after the status field: a critical warning must not be missed
    new = _new_text(root)
    if new:
        segments.append(new)
    context = _context_text(data, root)
    if context:
        segments.append(context)
    return " · ".join(segments)


def main() -> int:
    # The line carries a middle dot (·); Windows' stdout otherwise defaults to the console's
    # legacy code page instead of UTF-8, which would corrupt it (same fix as board.py's main()).
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            data = {}
        cwd = _cwd_from_stdin_json(data) or "."
        root = actlib.repo_root(Path(cwd))
        line = status_line(root, data)
    except Exception:
        # Any failure (bad JSON, no project found, an unreadable file, ...) -> an empty line, never
        # an exception or a non-zero exit -- this hook must never surface as an error banner.
        line = ""
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
