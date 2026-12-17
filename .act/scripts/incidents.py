#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: The incident log. Hooks and scripts note what went wrong without stopping anyone and that the
#          human should see later: a protected file a worker changed that `protected-watch` put back
#          (`restored`) or could not put back (`restore-failed`), a check that crashed or ran out of time
#          (`check-error`, `check-slow`), a `warn` hit where the call went through and wrote, deleted or
#          read a secret file (`warn`), a worker outcome `escalated`, a refusal that made the session or a
#          worker switch model (`model-switch`), a hook run that hit its time limit (`hook-timeout`: source the hook
#          event, message the stage and the interpreter; the shell command of the hook writes it to
#          .act-local/hook-timeouts.jsonl without Python and fold_hook_timeouts() takes the new lines over at the next
#          session start or prompt). Not in it: a refusal (the caller sees it at once; it is
#          only counted, see usage.py), a read-only hint, a hint to the main session.
#          One line per event is appended to .act-local/incidents.jsonl (per machine, never
#          versioned); the next session start delivers the new ones as feedback and says so in one
#          line. Equal events (same kind, source, role and message) are one key with a count. Per key
#          one feedback entry of kind `incident` goes into the outbox (never sent from here: no network
#          from a hook), with `feedback: local` one backlog entry instead (an open one of the same slug
#          gets a history line with the count), with `feedback: off` nothing is delivered and the offset
#          stays. `restore-failed` is also a todo for the human, in every mode. Keys `uncertain findings`
#          are not delivered: they stay in the log only.
# Privacy: a delivered entry names no word a project chose itself: kind, source, role and message are reduced to
#          what the template knows (its own hook and script modules and agent roles from .act/MANIFEST.json, the
#          tool names, tiers, reason classes and the built-in exception classes); any other word
#          becomes `other`. The raw key must also pass the privacy check of feedback.py, else it is not delivered.
# Library: record(root, kind, source, message, role) -- append one event, never raises.
#          deliver(root) -- hand the events not delivered yet on as feedback; a Delivery or None.
#          pending(root) -- how many events wait for delivery (reads only).
#          fold_hook_timeouts(root) -- take the new lines of .act-local/hook-timeouts.jsonl (past the offset in
#          .act-local/hook-timeouts.offset) into the log as `hook-timeout` events and return the two lines that
#          name them once (for the model and for the human); None when there is nothing new. An absent file costs
#          one stat. With ACT_INCIDENT_LOG=off nothing is recorded, the lines still come.
# Switch:  ACT_INCIDENT_LOG=off in the environment: both write and deliver nothing for that run
#          (a test suite that drives the hooks keeps the project's own log clean); is_off() tells.
#          ACT_INCIDENT_ORIGIN=<mark> adds the key `origin` to a line (a test runner sets it to tell its own
#          probes' lines from the session's); delivery ignores it.
# Safety:  a line holds identifiers only (a check's module name, a tool name, a role/tier, a reason and a
#          masked target class, the first word of a command when it is a plain word, else a class such as
#          `(path)`) -- never a command, a path or a value that could be a secret; message and source are
#          cut and stripped of anything but plain text.
# Files:   .act-local/incidents.jsonl (events), .act-local/incidents.offset (bytes already
#          delivered), .act-local/incidents.todo-offset (bytes whose `restore-failed` lines already became a
#          todo while the offset was held back: `feedback: off`, or a failure after the todo),
#          .act-local/incidents.lock (held for the instant of one append: on Windows an append is not atomic,
#          two at once could mix a line). Delivered lines stay for KEEP_DAYS days, then the next delivery drops them.
# Limit:   an event appended while a delivery rewrites the file (only when delivered lines are older than
#          KEEP_DAYS) waits for the append lock; it is lost only when that wait runs out; two session starts at the same instant may both
#          deliver the same events; when the offset cannot be written after a delivery, the same events
#          come again with the next one. An event is appended only while the append lock is held:
#          a lock not taken within two seconds means the event is not written (never an unlocked append, which
#          could mix two lines); a stale lock is broken. Worst added wait per call: two seconds.

from __future__ import annotations

import builtins
import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple, Optional

import actlib

INCIDENTS_FILE = Path(".act-local") / "incidents.jsonl"
HOOK_TIMEOUTS_FILE = Path(".act-local") / "hook-timeouts.jsonl"
HOOK_TIMEOUTS_OFFSET = Path(".act-local") / "hook-timeouts.offset"
OFFSET_FILE = Path(".act-local") / "incidents.offset"
APPEND_LOCK = Path(".act-local") / "incidents.lock"
KEEP_DAYS = 30
OFF_ENV = "ACT_INCIDENT_LOG"  # "off" turns the log off for one run
ORIGIN_ENV = "ACT_INCIDENT_ORIGIN"  # a non-blank value is written as the sixth key `origin` (cut to 80)
_LOCK_WAIT = 1.0  # seconds to wait for entries.lock: SessionStart has a hard time limit
_APPEND_WAIT = 2.0  # seconds to wait for the append lock; after that the event is not written
_DENIED_GIVE_UP = 0.25  # seconds of PermissionError in a row after which the lock is given up
_APPEND_STALE = 5.0  # a lock older than this belongs to a process that died
TODO_OFFSET_FILE = Path(".act-local") / "incidents.todo-offset"
MAX_KEYS = 10  # feedback entries (or backlog entries) of one delivery; the rest is one "N more" entry
_UNCERTAIN_MSG = "uncertain findings"  # the message of an event that only counts findings whose author is uncertain
_WORD_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9_.-]{0,30}\Z")  # a plain command word: no `=`, path or quote
_ASSIGN_RE = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\+?=")
_DRIVE_RE = re.compile(r"\A[A-Za-z]:[\\/]")


def command_word(command: object) -> str:
    """The first word of a command if it is a plain word (`git`, `python3`), else a class in
    parentheses that says why there is none: `(assign)` for `NAME=value`, `(path)`, `(quoted)`,
    `(subshell)`, `(none)` for no text at all, `(other)`. An assignment's value, a path or a quoted
    text is never kept."""
    words = command.split(None, 1) if isinstance(command, str) else []
    if not words:
        return "(none)"
    word = words[0]
    if _WORD_RE.match(word):
        return word
    if _ASSIGN_RE.match(word):
        return "(assign)"
    if word[0] in "\"'":
        return "(quoted)"
    if word[0] in "$(`{":
        return "(subshell)"
    if word[0] in "/.~\\" or _DRIVE_RE.match(word):
        return "(path)"
    return "(other)"


def _clean(text: object, limit: int) -> str:
    """One short line of plain text: whitespace folded, table and code marks removed, cut."""
    folded = " ".join(str(text).split())
    return re.sub(r"[|`\x00-\x1f]", "/", folded)[:limit]


def _off() -> bool:
    """True when ACT_INCIDENT_LOG=off is set for this run."""
    return os.environ.get(OFF_ENV, "").strip().lower() == "off"


def is_off() -> bool:
    """The same, for the other places that write bookkeeping this switch keeps clean (usage.py's refusal counter)."""
    return _off()


class _AppendLock:
    """A lock held for the instant of one append (an exclusively created file). Best effort: a lock that does
    not come free within _APPEND_WAIT is not held (`held` stays False), a stale one is removed. A caller that
    appends checks `held` first.
    The file holds its owner's token and only the owner removes it; a stale one is renamed away first, so only one
    waiter takes it, and put back when what was taken is fresh (the same as the note lock in checks/common.py;
    that one cannot be imported here)."""

    def __init__(self, path: Path, wait: Optional[float] = None) -> None:
        self.path = path
        self.wait = _APPEND_WAIT if wait is None else wait
        self.held = False
        self.token = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"

    def _break_stale(self) -> bool:
        """True once the stale lock was renamed away (the caller tries to take the lock again at once); False
        when it could not be, so that the caller's wait runs out as usual."""
        claim = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex[:8]}.stale")
        try:
            os.rename(self.path, claim)
        except OSError:
            return False
        try:
            if time.time() - claim.stat().st_mtime <= _APPEND_STALE:
                os.link(claim, self.path)  # fails when a new lock was made meanwhile: that one stays
        except OSError:
            pass
        try:
            claim.unlink()
        except OSError:
            pass
        return True

    def __enter__(self) -> "_AppendLock":
        deadline = time.monotonic() + self.wait
        denied_since: Optional[float] = None  # start of the current streak of PermissionError
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                self.held = True
                denied_since = None
                try:
                    os.write(fd, self.token.encode("ascii"))
                finally:
                    os.close(fd)
                return self
            except FileExistsError:
                denied_since = None
                try:
                    if time.time() - self.path.stat().st_mtime > _APPEND_STALE and self._break_stale():
                        continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    return self
                time.sleep(0.005)
            except PermissionError:
                # Windows reports a lock its owner is deleting like this: busy, so retried. A streak longer than
                # _DENIED_GIVE_UP is a permanent refusal (a read-only folder, an ACL; POSIX gives EACCES too).
                now = time.monotonic()
                if denied_since is None:
                    denied_since = now
                if now >= deadline or now - denied_since > _DENIED_GIVE_UP:
                    return self
                time.sleep(0.005)
            except OSError:
                return self

    def __exit__(self, *_exc: object) -> None:
        if self.held:
            try:
                if self.path.read_text(encoding="ascii", errors="replace") == self.token:
                    self.path.unlink()
            except OSError:
                pass


def record(root: Path, kind: str, source: str, message: str = "", role: str = "",
           wait: Optional[float] = None) -> bool:
    """Append one event. Never raises and writes nothing through a linked .act-local or with
    ACT_INCIDENT_LOG=off. `wait` is the longest wait for the append lock (default _APPEND_WAIT; 0 tries it
    once): a caller with a time limit of its own passes less. False only when the event was not written because
    the lock did not come free in time (a caller that can try again later knows it should); True otherwise."""
    try:
        if _off():
            return True
        path = root / INCIDENTS_FILE
        if not actlib.local_write_ok(root, path.parent):
            return True
        event = {"t": actlib.created_stamp(), "kind": _clean(kind, 20), "source": _clean(source, 40),
                 "role": _clean(role, 30), "msg": _clean(message, 100)}
        origin = os.environ.get(ORIGIN_ENV, "").strip()
        if origin:
            event["origin"] = _clean(origin, 80)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = (json.dumps(event, ensure_ascii=True) + "\n").encode("ascii")
        with _AppendLock(root / APPEND_LOCK, wait) as lock:
            if not lock.held:
                return False  # an unlocked append could mix two lines: the event is not written
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o666)
            try:
                os.write(fd, line)
            finally:
                os.close(fd)
    except Exception:  # noqa: BLE001 -- a log that cannot be written must never break a hook or script
        pass
    return True


def _read_offset(root: Path) -> int:
    try:
        return max(0, int((root / OFFSET_FILE).read_text(encoding="ascii").strip()))
    except (OSError, ValueError):
        return 0


def _new_events(data: bytes) -> list[dict]:
    events: list[dict] = []
    for line in data.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and isinstance(event.get("t"), str) and isinstance(event.get("kind"), str):
            events.append(event)
    return events


def _undelivered(root: Path) -> tuple[bytes, int, int, list[dict]]:
    """(file content, offset, end, events) -- `end` is the end of the last complete line: a line still being
    written is left for the next time."""
    data = (root / INCIDENTS_FILE).read_bytes()
    offset = _read_offset(root)
    if offset > len(data):
        offset = 0  # the file was replaced by a shorter one
    end = data.rfind(b"\n") + 1
    return data, offset, end, (_new_events(data[offset:end]) if end > offset else [])


def pending(root: Path) -> int:
    """How many events wait for delivery. Reads only; 0 on any trouble or with ACT_INCIDENT_LOG=off."""
    try:
        path = root / INCIDENTS_FILE
        if _off() or not path.is_file() or actlib.link_problem(root, path):
            return 0
        return len(_undelivered(root)[3])
    except Exception:  # noqa: BLE001 -- informational only
        return 0


class HookTimeouts(NamedTuple):
    """The two lines that name new hook timeouts once: `model` for the model (`[act] hook-timeout: ...`), `human`
    for the human (a systemMessage)."""
    model: str
    human: str


_HOOK_STAGES = ("interpreter", "dispatch")
_HOOK_CANDIDATES = ("python3", "python", "py -3")
_HOOK_FOLD_BYTES = 1 << 20  # at most this much of the record is read per fold; the rest comes with the next one
_HOOK_FOLD_RECORDS = 50  # at most this many lines of one fold become events of their own
_HOOK_FOLD_WAIT = 1.0  # seconds in all that one fold waits for the append lock of the log; what is not folded stays


def _hook_timeout_rows(data: bytes) -> list[tuple[str, str, str, str, int]]:
    """(time, event, stage, candidate, end) of every line of `data` that is a JSON object with those text fields, `end`
    being the offset in `data` just after the line (its line end included); an event, stage or candidate the template
    does not write becomes `other` (a hand-made line never brings its own words in)."""
    rows: list[tuple[str, str, str, str, int]] = []
    position = 0
    for line in data.splitlines(keepends=True):
        position += len(line)
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in ("t", "event", "stage")):
            continue
        event, stage, candidate = item["event"], item["stage"], item.get("candidate")
        rows.append((_clean(item["t"], 20), event if event in _HOOK_EVENTS else "other",
                     stage if stage in _HOOK_STAGES else "other",
                     candidate if candidate in _HOOK_CANDIDATES else "-", position))
    return rows


def fold_hook_timeouts(root: Path) -> Optional[HookTimeouts]:
    """Take the lines the shell command of a hook appended to .act-local/hook-timeouts.jsonl since the offset
    (.act-local/hook-timeouts.offset) into the incident log, one `hook-timeout` event per line (at most
    _HOOK_FOLD_RECORDS, source the hook event, message `stage <stage> candidate <interpreter>`), and move the offset on
    first, so that a failure never reports the same lines twice. The waits for the log's append lock add up to at
    most _HOOK_FOLD_WAIT seconds in all: when the lock does not come free in that time, the offset goes back to the end
    of the last line that was folded and the rest stays for the next time. Returns the lines that name the folded
    ones once, or None: no file (one stat), nothing new, an unreadable or linked file, an offset that cannot be
    written, no line that reads as a timeout, or none folded. Never raises."""
    path = root / HOOK_TIMEOUTS_FILE
    try:
        size = path.stat().st_size  # the one stat an absent file costs
    except OSError:
        return None
    try:
        if actlib.link_problem(root, path):
            return None
        try:
            offset = max(0, int((root / HOOK_TIMEOUTS_OFFSET).read_text(encoding="ascii").strip()))
        except (OSError, ValueError):
            offset = 0
        if offset > size:
            offset = 0  # the file was replaced by a shorter one
        if size <= offset:
            return None
        with open(path, "rb") as stream:
            stream.seek(offset)
            data = stream.read(_HOOK_FOLD_BYTES)
        end = data.rfind(b"\n") + 1
        if end == 0:
            if len(data) < _HOOK_FOLD_BYTES:
                return None  # a line still being written is left for the next time
            end = len(data)  # no line end in all that: not a record, skipped
        rows = _hook_timeout_rows(data[:end])
        actlib.write_text_atomic(root / HOOK_TIMEOUTS_OFFSET, str(offset + end))
        deadline = time.monotonic() + _HOOK_FOLD_WAIT
        folded = 0
        for _when, event, stage, candidate, _line_end in rows[:_HOOK_FOLD_RECORDS]:
            if not record(root, "hook-timeout", event, f"stage {stage} candidate {candidate}",
                          wait=max(0.0, deadline - time.monotonic())):
                break
            folded += 1
        if folded < min(len(rows), _HOOK_FOLD_RECORDS):  # the lock did not come free: the rest is for the next time
            rows = rows[:folded]
            actlib.write_text_atomic(root / HOOK_TIMEOUTS_OFFSET, str(offset + (rows[-1][4] if rows else 0)))
    except Exception:  # noqa: BLE001 -- a log that cannot be read must never break a hook
        return None
    if not rows:
        return None
    counts: dict[tuple[str, str], int] = {}
    for _when, event, stage, _candidate, _line_end in rows:
        counts[(event, stage)] = counts.get((event, stage), 0) + 1
    named = ", ".join(f"{event} {stage} x{number}" for (event, stage), number in list(counts.items())[:6])
    if len(counts) > 6:
        named += ", ..."
    since = min(row[0] for row in rows).replace("T", " ")[:16] + " UTC"
    return HookTimeouts(
        model=(f"[act] hook-timeout: {len(rows)} hook run(s) of the template hit a time limit ({named}), the first at "
               f"{since}. Stage dispatch: the call went through without the template's checks; stage interpreter: a start "
               "of Python hung (the next interpreter ran when time was left). Tell the human in plain words that the "
               "template's checks stalled, then run act-bug for troubleshooting. The records are in "
               ".act-local/hook-timeouts.jsonl, the stack dumps in .act-local/hook-stacks.log."),
        human=(f"The template's checks stalled {len(rows)} time(s) since {since}; where needed the session went on "
               "without them. Troubleshooting follows."))


def _event_row(event: dict) -> list:
    when = str(event["t"]).replace("T", " ")[:19]
    return [when, *[_clean(event.get(key, ""), 100) or "-" for key in ("kind", "source", "role", "msg")], 1]


def _merge(rows: list[list]) -> list[list]:
    """Rows with the same kind, source, role and message become one: the latest time, the counts added."""
    merged: dict[tuple, list] = {}
    for row in rows:
        key = tuple(row[1:5])
        if key in merged:
            merged[key][0] = max(merged[key][0], row[0])
            merged[key][5] += row[5]
        else:
            merged[key] = list(row)
    return list(merged.values())


def _prune_plan(root: Path, end: int) -> tuple[Optional[bytes], int]:
    """(new file content, offset after the cut) when delivered lines older than KEEP_DAYS are to go, else
    (None, end). Nothing is written here."""
    data = (root / INCIDENTS_FILE).read_bytes()
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    kept = b"".join(line for line in data[:end].splitlines(True)
                    if (_new_events(line) or [{"t": ""}])[0]["t"] >= cutoff)
    if len(kept) == end:
        return None, end
    return kept + data[end:], len(kept)


_TOOL_NAMES = frozenset({"Bash", "PowerShell", "Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep", "LS",
                         "Agent", "Task", "TodoWrite", "WebFetch", "WebSearch", "Skill", "SlashCommand", "BashOutput",
                         "KillShell", "ExitPlanMode", "AskUserQuestion"})
_COMMANDS = frozenset({"git", "gh", "python", "python3", "py", "pip", "pip3", "node", "npm", "npx", "pnpm", "yarn", "bash",
                       "sh", "zsh", "pwsh", "powershell", "cmd", "cat", "ls", "dir", "type", "rm", "del", "cp", "copy", "mv",
                       "move", "mkdir", "rmdir", "touch", "echo", "grep", "rg", "find", "sed", "awk", "head", "tail", "sort",
                       "wc", "diff", "tee", "curl", "wget", "make", "cargo", "go", "dotnet", "docker", "php", "composer",
                       "ruff", "pytest", "tar", "unzip", "chmod", "cd", "sleep", "env", "export", "set", "test"})
# The words the template's own hooks and scripts put into a message: reason classes, the kinds of protected file,
# the rows of the worker run watch, what a crashed or unloadable check says, the classes of a target and of a command
# word, the tiers. A word of a message that is none of these, no template module or role, no tool, no usual command, no
# model of the vendor (in a model-switch only) and no built-in exception class becomes `other`.
_FIXED_WORDS = frozenset({
    "-", "other", "project", "home", "relative", "main", "worker",
    "light", "standard", "elevated", "high", "expert",
    "non-utf8-target", "tool-not-checkable", "reused-warn", "reserved-folder", "outside-write", "outside-read", "secret-file",
    "git-pointer", "git-hook", "git-config", "claude-files", "package-record", "startup-file",
    "commit", "ref", "outside-scope", "unchecked", "uncertain", "findings", "too-many-changes", "time", "git-error", "no-git",
    "no-snapshot", "unreadable",
    "timeout", "failed", "warned", "raised", "crashed", "LockUnusable", "module", "file", "function", "import", "missing",
    "did", "not", "finish", "has", "no", "checks",
    "stage", "candidate", "interpreter", "dispatch", "-3",
    "(none)", "(assign)", "(path)", "(quoted)", "(subshell)", "(other)",
})
_KINDS = frozenset({"restored", "restore-failed", "check-error", "check-slow", "warn", "escalated", "model-switch",
                    "worker-run-watch", "hook-timeout"})
# The hook events of .act/bridges/settings.hooks.json: the source of a `hook-timeout` event is one of them.
_HOOK_EVENTS = frozenset({"SessionStart", "PreToolUse", "PostToolUse", "PostToolUseFailure", "SubagentStart",
                          "SubagentStop", "Stop", "StopFailure", "Interrupt", "UserPromptSubmit", "PermissionDenied",
                          "Notification", "SessionEnd"})
_NUMBER_RE = re.compile(r"[xd]\d+\Z")  # a count (`x3`) or the depth of a target class (`d2`)
# a model of the vendor in its shape: `claude-`, a family word, version digits and an optional date; the family words
# come from tiers.json (the one place model names live under .act/), so an unreadable table lets no model word pass
_TIERS_FILE = Path(__file__).resolve().parent.parent / "tiers.json"
_model_re_cache: list[Optional["re.Pattern[str]"]] = []


def _model_re() -> Optional["re.Pattern[str]"]:
    if not _model_re_cache:
        families: set[str] = set()
        try:
            table = json.loads(_TIERS_FILE.read_text(encoding="utf-8"))
            for tier in (table.get("claude-code", {}).get("tiers", {}) or {}).values():
                for name in [tier.get("model", "")] + list(tier.get("models", []) or []):
                    if isinstance(name, str) and re.fullmatch(r"[a-z]+", name):
                        families.add(name)
        except (OSError, ValueError, AttributeError):
            families = set()
        _model_re_cache.append(re.compile(
            r"claude-(?:\d+(?:[.-]\d+)*-)?(?:" + "|".join(sorted(re.escape(f) for f in families)) + r")"
            r"(?:-\d+(?:[.-]\d+)*)?(?:[-@]\d{8})?\Z") if families else None)
    return _model_re_cache[0]


class _Known(NamedTuple):
    sources: frozenset  # module names of the template's hooks, checks and scripts
    roles: frozenset  # the template's agent roles (and their `-high` forms), `main` and `worker`


def _known(root: Path) -> _Known:
    """What the template knows, read from .act/MANIFEST.json (its keys are paths below .act/). Without a manifest
    nothing is known, so every name becomes `other`."""
    sources = {"package_loader"}  # the dispatcher's name for the loader of package checks
    try:
        data = json.loads((root / ".act" / "MANIFEST.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    for rel in data if isinstance(data, dict) else ():
        parts = str(rel).split("/")
        if parts[0] in ("hooks", "scripts") and 2 <= len(parts) <= 3 and parts[-1].endswith(".py"):
            sources.add(parts[-1][:-3])
    import feedback  # deferred: feedback imports a lot
    return _Known(frozenset(sources), frozenset(feedback._template_roles(root)) | {"main", "worker"})


def _public_source(source: str, known: _Known) -> str:
    return (source if source == "-" or source in known.sources or source in _HOOK_EVENTS
            or source.removesuffix(".py") in known.sources else "other")


def _public_word(word: str, known: _Known, kind: str = "") -> str:
    candidate = getattr(builtins, word, None)
    if (word in _FIXED_WORDS or word in _TOOL_NAMES or word in _COMMANDS or word in known.roles or word in known.sources
            or _NUMBER_RE.match(word) or (kind == "model-switch" and (_model_re() or re.compile(r"(?!)")).match(word))
            or (isinstance(candidate, type) and issubclass(candidate, BaseException))
            or (word.endswith(".py") and word[:-3] in known.sources)):
        return word
    return "mcp" if word.startswith("mcp__") else "other"


def _public_row(row: list, known: _Known) -> list:
    """The row with every word a project may have chosen replaced by `other`: source and role unless the template knows
    them, each word of the message unless it is template vocabulary (see _FIXED_WORDS)."""
    kind, source, role, message = row[1:5]
    return [row[0], kind if kind in _KINDS else "other", _public_source(source, known),
            role if role == "-" or role in known.roles else "other",
            re.sub(r"[^\s/+]+", lambda match: _public_word(match.group(), known, kind), message), row[5]]


class Delivery(NamedTuple):
    """What one delivery did, for the session start's single line."""
    mode: str  # the `feedback` mode the events were handed on under
    events: int  # new events seen
    written: int = 0  # feedback entries in the outbox, or backlog entries written or extended
    refused: int = 0  # keys held back by the privacy check (not delivered)
    more: int = 0  # keys left over after MAX_KEYS, named in one "N more" entry
    kept: int = 0  # events left undelivered because `feedback` is off
    todo: bool = False  # a todo for the human was filed (a protected file could not be put back)

    def summary(self) -> str:
        if self.mode == "off":
            text = f"{self.kept} incident(s) kept in {INCIDENTS_FILE.as_posix()}"
        else:
            where = "in the backlog" if self.mode == "local" else "in the feedback outbox"
            text = f"{self.events} new event(s): {self.written} entr{'y' if self.written == 1 else 'ies'} {where}"
            if self.more:
                text += f", {self.more} more in one summary entry"
            if self.refused:
                text += f", {self.refused} not delivered (privacy check)"
        if self.todo:
            text += ", 1 todo for you: a protected file could not be put back"
        return text


def _read_todo_offset(root: Path, size: int) -> int:
    try:
        value = max(0, int((root / TODO_OFFSET_FILE).read_text(encoding="ascii").strip()))
    except (OSError, ValueError):
        return 0
    return value if value <= size else 0


def _file_todo(entries, root: Path, language: str, rows: list[list]) -> bool:
    """One todo for the human naming the `restore-failed` keys (lock of entries.py held by the caller)."""
    title = actlib.localized(language, "A protected file could not be put back",
                             "Eine geschützte Datei konnte nicht zurückgesetzt werden")
    lines = [actlib.localized(language,
                              "`protected-watch` found a protected file changed and could not restore it. Check the file "
                              "and put it back by hand; the incident log lists the events (`.act-local/incidents.jsonl`).",
                              "`protected-watch` fand eine geschützte Datei verändert und konnte sie nicht zurücksetzen. "
                              "Datei prüfen und von Hand zurücksetzen; das Vorfallsprotokoll nennt die Ereignisse "
                              "(`.act-local/incidents.jsonl`)."), ""]
    lines += [f"- {row[2]} ({row[3]}): {row[4]}, {row[5]}x, {row[0]}" for row in rows]
    try:
        entries.create_entry(root, "todo", title, body="\n".join(lines) + "\n", slug="incident-restore-failed",
                             lock_timeout=0.0)
    except OSError:
        return False
    return True


def _backlog_note(entries, root: Path, language: str, slug_text: str, title: str, body: str, history: str) -> None:
    """A backlog entry for one incident key; an open one (it lies in the backlog folder) of the same slug gets
    the history line instead of a second entry. The lock of entries.py is held by the caller."""
    folder = root / entries.KIND_DIR["backlog"]
    suffix = f"-{entries._slugify(slug_text)}.md"
    found = sorted(item for item in folder.glob(f"*{suffix}")
                   if item.is_file() and not actlib.link_problem(root, item)) if folder.is_dir() else []
    if not found:
        entries.create_entry(root, "backlog", title, body=body, slug=slug_text, lock_timeout=0.0)
        return
    raw = found[0].read_bytes().decode("utf-8")  # a file that is not UTF-8 raises: the session start says so
    bom = "\ufeff" if raw.startswith("\ufeff") else ""
    content = entries._append_history(raw.removeprefix("\ufeff").replace("\r\n", "\n"), history, language)
    if "\r\n" in raw:
        content = content.replace("\n", "\r\n")
    actlib.write_text_atomic(found[0], bom + content)


def _hand_on(entries, root: Path, mode: str, language: str, keys: list[list]) -> tuple[int, int, int]:
    """(entries written, keys held back, keys over the limit) -- one feedback entry per key into the outbox, or with
    `feedback: local` one backlog entry. A key with a field check_text refuses is not delivered; of the others only
    what the template knows is named (see _public_row), keys that become equal are one key with the counts added."""
    import feedback
    import feedback_privacy
    endpoint = feedback._endpoint()
    repo = feedback._template_repo(feedback._read_lock_at(root))
    passed = [row for row in keys
              if not any(feedback_privacy.check_text(value, endpoint, template_repo=repo)
                         for value in row[1:5] if value != "-")]
    known = _known(root)
    clean = _merge([_public_row(row, known) for row in passed])
    shown, rest = clean[:MAX_KEYS], clean[MAX_KEYS:]
    day = time.strftime("%Y-%m-%d")
    written = 0
    for row in shown:
        kind, source, role, message, count = row[1], row[2], row[3], row[4], row[5]
        title = actlib.localized(language, f"Incident {kind}" + ("" if source == "-" else f" from {source}"),
                                 f"Vorfall {kind}" + ("" if source == "-" else f" von {source}"))
        parts = [f"Kind: {kind}.", f"Source: {source}.", f"Role: {role}.", f"Message: {message}.", f"Count: {count}."]
        text = "A hook or script of the template noted this. " + " ".join(parts)
        if mode == "local":
            body = actlib.localized(language, text, f"Ein Hook oder Script der Vorlage hat das vermerkt. Art: {kind}. "
                                    f"Quelle: {source}. Rolle: {role}. Meldung: {message}. Anzahl: {count}.") + "\n"
            history = "- " + actlib.localized(language, f"{row[0][:10]}: again, {count} time(s), last {row[0]}",
                                              f"{row[0][:10]}: erneut, {count} Mal, zuletzt {row[0]}")
            _backlog_note(entries, root, language, f"incident-{kind}-{source}", title, body, history)
        else:
            feedback._write_entry(root, {"kind": "incident", "title": title, "text": text, "date": day})
        written += 1
    if rest:
        title = f"{len(rest)} more incident kinds"
        text = f"{len(rest)} more kinds of incident were noted and are not listed one by one."
        if mode == "local":
            history = "- " + actlib.localized(language, f"{day}: again, {len(rest)} more", f"{day}: erneut, {len(rest)} weitere")
            _backlog_note(entries, root, language, "incident-more",
                          actlib.localized(language, title, f"{len(rest)} weitere Arten von Vorfällen"),
                          actlib.localized(language, text, f"{len(rest)} weitere Arten von Vorfällen wurden vermerkt und "
                                           "nicht einzeln aufgeführt.") + "\n", history)
        else:
            feedback._write_entry(root, {"kind": "incident", "title": title, "text": text, "date": day})
        written += 1
    return written, len(keys) - len(passed), len(rest)


def deliver(root: Path) -> Optional[Delivery]:
    """Hand the events not delivered yet on (see the header). Returns what was done, or None when there was nothing
    to deliver, the inbox cannot be written, the entries lock is busy (the events stay for the next start),
    ACT_INCIDENT_LOG=off, or nothing worth saying happened (only `uncertain findings` keys). With `feedback: off`
    nothing is delivered and the offset stays; a `restore-failed` key still becomes a todo (once: the bytes it
    came from are noted in the todo offset). Otherwise the new offset is written first, then the delivered lines older
    than KEEP_DAYS are cut (a failure there changes nothing that was delivered)."""
    path = root / INCIDENTS_FILE
    if _off() or not path.is_file() or actlib.link_problem(root, path):
        return None
    data, offset, end, events = _undelivered(root)
    if not events:
        return None
    if actlib.link_problem(root, root / actlib.INBOX_DIR):
        return None
    import entries  # deferred: entries imports actlib
    import feedback
    mode = feedback._mode(actlib.read_config(root))
    language = actlib.docs_language(root)
    todo_from = max(offset, _read_todo_offset(root, len(data)))
    failed = _merge([_event_row(event) for event in _new_events(data[todo_from:end]) if event["kind"] == "restore-failed"]) \
        if end > todo_from else []
    keys = [row for row in _merge([_event_row(event) for event in events]) if row[4] != _UNCERTAIN_MSG]
    written = refused = more = 0
    with entries._EntriesLock(root, _LOCK_WAIT) as lock:
        if not lock._held:
            return None  # the lock is busy: the events stay undelivered for the next start
        todo = bool(failed) and _file_todo(entries, root, language, failed)
        if todo:
            try:  # at once and in every mode: a failure further down must not file this todo a second time
                actlib.write_text_atomic(root / TODO_OFFSET_FILE, str(end))
            except OSError:
                pass  # the todo comes again with the next start
        if mode == "off":
            return Delivery("off", len(events), kept=len(events), todo=todo)
        try:
            written, refused, more = _hand_on(entries, root, mode, language, keys)
        except OSError:
            return None  # nothing marked delivered: the events come again
    with _AppendLock(root / APPEND_LOCK):  # no append lands between reading the file and rewriting it
        try:
            data, new_end = _prune_plan(root, end)
        except OSError:
            data, new_end = None, end
        try:
            actlib.write_text_atomic(root / OFFSET_FILE, str(new_end))
        except OSError:
            return Delivery(mode, len(events), written, refused, more, todo=todo)  # these events come again
        try:
            (root / TODO_OFFSET_FILE).unlink(missing_ok=True)  # the offset has passed it
        except OSError:
            pass
        if data is not None:
            try:
                actlib.write_text_atomic(path, data.decode("ascii", "replace"))
            except OSError:
                try:
                    actlib.write_text_atomic(root / OFFSET_FILE, str(end))  # the file was not cut: the old offset fits it
                except OSError:
                    pass
    if not (written or refused or todo):
        return None  # only keys that stay in the log: delivered silently
    return Delivery(mode, len(events), written, refused, more, todo=todo)
