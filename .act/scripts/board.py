#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Generate the board — a fully derived snapshot (current branch, last commit, dirty
#          state, recent journal entries, one "Waiting for you" list drawn from the single inbox
#          at docs/ai/inbox/, open tasks, open decisions
#          in the backlog, backlog items). Nothing here is hand-maintained; every run overwrites
#          the file from scratch. Where it goes is the `board` key in docs/ai/config.md:
#          `docs` (default) docs/ai/board.md, gitignored, heading names the branch;
#          `local` .act-local/board-<branch>.md; `shared` keeps the same local view in
#          docs/ai/board.md and never rewrites a versioned file on a plain run — only
#          `--shared` (called by act-commit) also writes docs/ai/board-<identity>.md, versioned,
#          without volatile lines (no last commit, no working tree, no timestamp: two runs
#          without content change are byte-identical).
#          Tasks carry `for: <identity>`: "Open tasks" lists this identity's, `all` and
#          unassigned ones; with `board-others` on (default with `mode: team`) a section
#          "Others" lists the tasks for other people and, in the `shared` local view, the open
#          tasks from every other docs/ai/board-*.md. Stdlib only.
#
#          Alongside the board, every run also (re)writes .act-local/inbox-<identity>.md: a
#          generated, read-only view collecting the full text of every open or answered inbox
#          entry addressed to this identity or to "all", so reading one file is enough — replying
#          still happens in the entry file itself.
#
#          An open entry with the header line `by: assistant` (a todo a tool filed for the assistant to do
#          itself) is listed in its own block below "Answered" and counts as waiting nowhere, except one whose
#          `for:` names another identity, which counts under "For others".
#
#          `--chat-language` instead remembers the chat language recognized for this person on
#          this machine while `language-chat` is `auto` (R-human-language) — per checkout in
#          .act-local/identity.json, never versioned; the session start names it again.
#
#          `--identity` sets or changes the identity of this checkout (the short form of the name
#          given); the session start creates it from `git config user.name` when it is missing. A
#          change renames the whiteboard docs/ai/whiteboard-<former>.md to the new name (unless that is
#          taken); board files of the former identity stay as they are and are named.
#
# Usage:
#   python .act/scripts/board.py
#   python .act/scripts/board.py --shared             # `board: shared`: also the versioned board
#   python .act/scripts/board.py --chat-language de   # remember the owner's chat language here
#   python .act/scripts/board.py --identity "Jane Doe" # identity `jane-doe` for this checkout
#
# Output format:
#   Writes the view chosen by `board` (docs/ai/board.md, or .act-local/board-<branch>.md for
#   `local`) and .act-local/inbox-<identity>.md (gitignored), then prints one summary line to
#   stdout, e.g. "board: wrote docs/ai/board.md (mode=docs, branch=next, ledger=3, waiting=2,
#   tasks=5, backlog=1)". `--shared` adds docs/ai/board-<identity>.md (a second summary line);
#   without an identity it writes none and says so on stderr. An unknown `board` value behaves
#   as `docs` and prints one note to stderr. All files are written with LF line endings.
#   --chat-language: one line "board: chat language '<code>' remembered ..."; exit 2 if the value
#   is no language code.
#
# Filename encoding for the branch name: branch names may contain "/" (e.g. "feature/login"),
# which is not valid inside a single path segment on any platform this template targets. The
# branch name is therefore percent-encoded before it is used in the filename, applied in this
# order so the substitution stays unique and reversible:
#   1. "%" -> "%25"
#   2. "/" -> "%2F"
# ("feature/login" -> "board-feature%2Flogin.md"). This is why a plain `git switch` never shows
# the other branch's board: each branch gets its own file, keyed by this encoding. The identity
# used for the inbox view filename gets the same treatment (see sanitize_identity()) — a raw
# identity string is free-form and may itself contain characters not safe in a filename.
#
# Missing sources are not an error: if there is no git repository, no journal and no inbox, the
# corresponding section of the board is left out and the file is still written.

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import actlib

LEDGER_DIR = Path("docs/ai/work/ledger")
LEDGER_FALLBACK = Path("docs/ai/work/ledger.md")
LEDGER_FILENAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)\.md$")
TASKS_DIR = Path("docs/ai/work/tasks")
BACKLOG_DIR = Path("docs/ai/work/backlog")
BOARD_MODES = ("docs", "shared", "local")
DECISION_RE = re.compile(r"(?im)^decision:\s*(\S+)\s*$")
OTHERS_LIMIT = 10     # per list in the "Others" section
# A task's working state ("Stand ...") lives here (entries.py state), gitignored, never in
# the versioned task file itself — read_task_titles() shows the last non-blank line next to the
# task's title.
STATE_DIR = Path(".act-local/state")
FOR_RE = re.compile(r"(?im)^for:\s*(.+?)\s*$")
# A task's "started:" header (entries.py state / start): with it the task counts as running or
# waiting (classify_task()), without it as new — the board marks and counts all three.
STARTED_RE = re.compile(r"(?im)^started:\s*(\S+)\s*$")
STATUS_RE = re.compile(r"(?im)^status:\s*(\S+)\s*$")
ID_RE = re.compile(r"(?im)^id:\s*(\S+)\s*$")
# A header line "triage: open" marks an entry captured from a chat prefix (todo:/note:) that the
# assistant has not yet looked at; it removes the line once it has dealt with the entry.
TRIAGE_RE = re.compile(r"(?im)^triage:\s*open\s*$")
# A header line "by: assistant" marks a todo a tool filed for the assistant to do itself (config-scaffold,
# translate-scaffold, scaffold-<file>): nothing for the human, so it is listed apart and never counted as waiting,
# except one whose `for:` names another identity, which counts under "For others". Tools now file such work as a
# task (entries.create_assistant_task); this block stays for the entries an older template left in the inbox.
ASSISTANT_BY = "assistant"
BY_RE = re.compile(r"(?im)^by:\s*(\S+)\s*$")
# A working-state line as entries.py state writes it: "State 2026-10-09 14:30: text", or with the
# waiting marker "State 2026-10-09 14:30 (wait): text". A line in any other shape still parses as
# a state line, it just carries no stamp and no marker.
STATE_LINE_RE = re.compile(r"^State (\d{4}-\d{2}-\d{2} \d{2}:\d{2})( \(wait\))?:")
STATE_STAMP_FORMAT = "%Y-%m-%d %H:%M"
# A file name that starts with a task id ("T<n>-title.md", "T<n>a-title.md"), for a task whose header
# has no id: line.
FILENAME_ID_RE = re.compile(r"^([A-Za-z]\d+[a-z]?)-")
# Hours after which a started task with no newer state line counts as waiting (config key
# task-wait-hours); a missing, malformed or non-positive value counts as this default.
DEFAULT_TASK_WAIT_HOURS = 12.0
CREATED_RE = re.compile(r"(?im)^created:\s*(\S+)\s*$")
# The label a question ends with (`**Answer:**`, `**Antwort:**`), also with a note before the colon; as
# in entries.py, case-sensitive and not indented by four spaces (that is an indented code line).
ANSWER_LABEL_RE = re.compile(r"^ {0,3}\*\*(?:Answer|Antwort)\b[^*\n]*:\*\*(.*)$")
ANSWER_IN_FILE_NOTE = "answer in file, status still open"
_CREATED_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# A team-mode filename carries its timestamp as "-YYYYMMDD-HHMM-" (actlib.entry_stamp(), between
# the identity slug and the title slug); an older or hand-adopted entry instead carries a leading
# "YYYY-MM-DD-" date. Both are read-only fallbacks for _timeline_key() below, used when "created:"
# is missing or unparseable.
_FILENAME_TEAM_STAMP_RE = re.compile(r"-(\d{8})-(\d{4})-")
_FILENAME_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})-")

LEDGER_LIMIT = 10
TASKS_LIMIT = 5
BACKLOG_LIMIT = 5
OPEN_LIMIT = 10       # per recipient group ("mine", "all") in the "Waiting for you" list
ANSWERED_LIMIT = 10
OWN_WORK_LIMIT = 10   # entries in the "The assistant's own work" list
OWN_WORK_HEADING = "### The assistant's own work — nothing for you to do"


# ---------------------------------------------------------------------------
# Filename encoding
# ---------------------------------------------------------------------------

def sanitize_branch(branch: str) -> str:
    """Percent-encode a branch name into a single, filesystem-safe path segment. See the header
    comment for the exact rule and why it is reversible."""
    return branch.replace("%", "%25").replace("/", "%2F")


def sanitize_identity(identity: Optional[str]) -> str:
    """Turn an identity string into a filesystem-safe name for .act-local/inbox-<identity>.md:
    keep letters, digits, dot, dash and underscore, fold every other run of characters into a
    single "_". Returns "unknown" for a missing/empty identity (no .act-local/identity.json yet,
    or an identity that folds to nothing) — the view is still written in that case, just under a
    fixed name, so a fresh checkout gets *a* file to read rather than none."""
    if not identity or not identity.strip():
        return "unknown"
    safe = re.sub(r"[^A-Za-z0-9.-]+", "_", identity.strip())
    return safe.strip("_") or "unknown"


# ---------------------------------------------------------------------------
# Git
# ---------------------------------------------------------------------------

def run_git(args: list[str], root: Path) -> Optional[str]:
    """Run `git <args>` in `root`. Returns stdout on success, None on any failure (git missing,
    not a repository, command exits non-zero) — callers treat that as "source unavailable"."""
    try:
        result = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout


def get_branch(root: Path) -> Optional[str]:
    """Return the current branch name, or None if this is not a git repository. Works even
    before the first commit (git symbolic-ref only reads the ref pointer, not its target)."""
    output = run_git(["symbolic-ref", "--quiet", "--short", "HEAD"], root)
    if output and output.strip():
        return output.strip()
    output = run_git(["rev-parse", "--abbrev-ref", "HEAD"], root)
    if output and output.strip() and output.strip() != "HEAD":
        return output.strip()
    return None


def get_last_commit(root: Path) -> Optional[dict[str, str]]:
    """Return {"hash", "subject", "date"} for the last commit, or None if there is no commit yet
    (or no repository)."""
    output = run_git(["log", "-1", "--format=%h\x1f%s\x1f%as"], root)
    if not output:
        return None
    line = output.strip("\n")
    parts = line.split("\x1f")
    if len(parts) != 3:
        return None
    short_hash, subject, date = parts
    return {"hash": short_hash, "subject": subject, "date": date}


def has_changes(root: Path) -> Optional[bool]:
    """True if the working tree has uncommitted changes, False if clean, None if this is not a
    git repository."""
    output = run_git(["status", "--porcelain"], root)
    if output is None:
        return None
    return bool(output.strip())


# ---------------------------------------------------------------------------
# Sources under docs/ai/
# ---------------------------------------------------------------------------

def _first_heading(path: Path) -> Optional[str]:
    """Return the text of the first Markdown heading ("# ...") in `path`, or None if there is
    none (or the file cannot be read, or is not valid UTF-8)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            return stripped.lstrip("#").strip()
    return None


def _ledger_sort_key(path: Path) -> tuple:
    """Ascending key for a ledger file (the caller sorts in reverse, newest first): the date prefix,
    then the time of day of the "created:" header field when it names that same day, else of the
    file's modification time when that falls on the day, else none (an untimed entry sorts last
    within its day), and last the filename, so the order stays deterministic."""
    day = LEDGER_FILENAME_RE.match(path.name).group(1)  # type: ignore[union-attr]
    when = _parse_created(_read_created(path))
    if when is None or when.date().isoformat() != day:
        try:
            when = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            when = None
        if when is not None and when.date().isoformat() != day:
            when = None
    seconds = -1 if when is None else when.hour * 3600 + when.minute * 60 + when.second
    return (day, seconds, path.name)


def read_ledger_entries(root: Path, limit: int = LEDGER_LIMIT) -> Optional[list[str]]:
    """
    Return up to `limit` "<date> — <title>" strings, newest first, or None if neither ledger
    source exists.

    Primary source: one file per entry under docs/ai/work/ledger/, named YYYY-MM-DD-<slug>.md.
    The date prefix orders the days; within a day the entries go by the time of their "created:"
    field (_ledger_sort_key()), not by slug. The title is the file's first Markdown heading, or the slug with hyphens turned into spaces if
    the file has none.

    Fallback: if docs/ai/work/ledger/ does not exist but docs/ai/work/ledger.md does, its first
    `limit` non-blank lines are taken verbatim (the single-file ledger already lists newest-first).
    """
    ledger_dir = root / LEDGER_DIR
    if ledger_dir.is_dir():
        files = sorted(
            (p for p in ledger_dir.glob("*.md") if LEDGER_FILENAME_RE.match(p.name)),
            key=_ledger_sort_key,
            reverse=True,
        )
        entries = []
        for path in files[:limit]:
            match = LEDGER_FILENAME_RE.match(path.name)
            date, slug = match.group(1), match.group(2)
            title = _first_heading(path) or slug.replace("-", " ")
            entries.append(f"{date} — {title}")
        return entries

    fallback = root / LEDGER_FALLBACK
    if fallback.is_file():
        try:
            lines = fallback.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []
        non_blank = [line.strip() for line in lines if line.strip()]
        return non_blank[:limit]

    return None


def _read_created(path: Path) -> Optional[str]:
    """The "created:" header value of `path`, or None if it is missing or the file cannot be read
    — the same field read_inbox_entries() already reads, reused here so tasks/backlog sort the
    same way the inbox does (_timeline_key())."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    match = CREATED_RE.search(actlib.header_block(text))
    return match.group(1).strip() if match else None


def _last_state_line(root: Path, task_filename: str) -> Optional[str]:
    """The last non-blank line of .act-local/state/<task_filename> (entries.py state), or
    None if that file does not exist, is empty, or cannot be read as UTF-8 — the same, ungenerated
    working-state note a fresh session would otherwise have to reconstruct from the task file
    alone."""
    try:
        text = (root / STATE_DIR / task_filename).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in reversed(text.splitlines()):
        if line.strip():
            return line.strip()
    return None


def read_task_titles(root: Path, limit: int = TASKS_LIMIT) -> Optional[list[str]]:
    """Return up to `limit` "<title>" or "<title> — <last state line>" strings from
    docs/ai/work/tasks/, oldest first by "created:" (_timeline_key(), same normalization the inbox
    uses), or None if the directory does not exist. Filename order alone no longer sorts
    chronologically once an id is embedded in the name ("T1-..." .. "T5-..." then
    "T10-..-T13-.." would otherwise sort ahead of "T2-..", and a team-mode name awaiting an id
    sorts by its identity prefix, not by when it was written). Title is the file's first Markdown
    heading, or the filename stem if there is none; a task with a working state recorded via
    `entries.py state` gets that state's last line appended."""
    tasks = read_tasks(root)
    if tasks is None:
        return None
    return [_task_text(task) for task in tasks[:limit]]


def _task_text(task: dict) -> str:
    suffix = {"run": " (running)", "wait": " (waiting)"}.get(task.get("status", ""), "")
    if not suffix and task.get("started"):
        suffix = " (running)"
    title = f"{task['title']}{suffix}"
    return f"{title} — {task['state']}" if task["state"] else title


def _order_tasks(tasks: list[dict]) -> list[dict]:
    """Most recently worked first: the latest dated state line leads, started tasks come before
    unstarted ones at equal stamps, the rest keeps its created order (the sorts are stable)."""
    ordered = list(tasks)
    ordered.sort(key=lambda t: not t["started"])
    ordered.sort(key=lambda t: parse_state_line(t["state"])[0] or datetime.min, reverse=True)
    return ordered


def _task_line(task: dict) -> str:
    """One task as shown on the board: its id before the text when it has one."""
    return f"{task['id']} {_task_text(task)}" if task.get("id") else _task_text(task)


def task_wait_hours(config: dict[str, str]) -> float:
    """The `task-wait-hours` config value as a number of hours; a missing, malformed or non-positive
    value (or one that is not a finite number) counts as DEFAULT_TASK_WAIT_HOURS."""
    raw = config.get("task-wait-hours", "").strip().strip("`").strip()
    try:
        hours = float(raw)
    except ValueError:
        return DEFAULT_TASK_WAIT_HOURS
    if not (0 < hours < float("inf")):  # also false for nan
        return DEFAULT_TASK_WAIT_HOURS
    return hours


def parse_state_line(line: Optional[str]) -> tuple[Optional[datetime], bool]:
    """(stamp, waiting) of one working-state line: the line's "YYYY-MM-DD HH:MM" stamp (local time)
    or None, and whether it carries the "(wait)" marker. A line in an older or hand-written shape
    gives (None, False)."""
    match = STATE_LINE_RE.match(line or "")
    if not match:
        return None, False
    try:
        stamp: Optional[datetime] = datetime.strptime(match.group(1), STATE_STAMP_FORMAT)
    except ValueError:
        stamp = None
    return stamp, match.group(2) is not None


def _task_id(header: str, filename: str) -> Optional[str]:
    """The task's id from its header `id:` line, else from the file name's prefix, else None (a
    task in team mode that has not been given an id yet)."""
    match = ID_RE.search(header)
    if match:
        return match.group(1).strip()
    name_match = FILENAME_ID_RE.match(filename)
    return name_match.group(1) if name_match else None


def _inbox_waiting_texts(root: Path) -> list[str]:
    """Title and body of every open inbox todo and question (not one with `by: assistant`) — the text a task id
    is looked for in when deciding whether a task waits on the human."""
    entries = read_inbox_entries(root) or []
    return [e["title"] + " " + e["body"] for e in entries
            if e["status"] == "open" and e["kind"] in ("todo", "question")
            and e.get("by") != ASSISTANT_BY]  # the assistant's own work makes no task wait


def classify_task(task: dict, now: datetime, wait_hours: float, inbox_texts: list[str]) -> str:
    """"new" (no `started:` header), "wait" or "run". A started task waits when its last state line
    carries the "(wait)" marker, when that line's stamp (else the `started:` time, when there is no
    state line) is older than `wait_hours`, or when an open inbox todo or question names the task's
    id as a whole word; every other started task runs. `now` is a parameter so a test can fix it."""
    if not task["started"]:
        return "new"
    stamp, waiting = parse_state_line(task["state"])
    if waiting:
        return "wait"
    if stamp is None:  # no dated state line: the `started:` time stands in for its age
        stamp = task.get("started_at")
    try:
        if stamp is not None and now - stamp > timedelta(hours=wait_hours):
            return "wait"
    except TypeError:  # a time that cannot be compared with `now` counts as no time
        pass
    task_id = task.get("id")
    if task_id:
        pattern = re.compile(rf"\b{re.escape(task_id)}\b")
        if any(pattern.search(text) for text in inbox_texts):
            return "wait"
    return "run"


def read_tasks(root: Path, now: Optional[datetime] = None) -> Optional[list[dict]]:
    """Every task under docs/ai/work/tasks/ as {"title", "for", "state", "started", "id", "status"},
    oldest first (same order as read_task_titles()), or None if the directory does not exist. "for"
    is the header's `for:` value or None; "state" the last working-state line or None; "started"
    whether the header carries `started:`; "id" the task's id or None; "status" the classification
    of classify_task() — "new", "run" or "wait". `now` defaults to the current local time."""
    tasks_dir = root / TASKS_DIR
    if not tasks_dir.is_dir():
        return None
    now = now or datetime.now()
    wait_hours = task_wait_hours(actlib.read_config(root))
    inbox_texts = _inbox_waiting_texts(root)
    files = sorted(
        (p for p in tasks_dir.glob("*.md") if p.name.lower() != "readme.md"),
        key=lambda p: _timeline_key(_read_created(p), p.name, newest_first=False),
    )
    tasks: list[dict] = []
    for path in files:
        try:
            header = actlib.header_block(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            header = ""
        for_match = FOR_RE.search(header)
        started_match = STARTED_RE.search(header)
        started_at: Optional[datetime] = None
        if started_match:
            try:
                started_at = datetime.fromisoformat(started_match.group(1).replace("Z", "+00:00"))
                if started_at.tzinfo is not None:  # an offset: convert to local naive time like `now`
                    started_at = started_at.astimezone().replace(tzinfo=None)
            except (ValueError, OverflowError, OSError):
                started_at = None
        task = {
            "title": _first_heading(path) or path.stem,
            "for": for_match.group(1).strip() if for_match else None,
            "state": _last_state_line(root, path.name),
            "started": started_match is not None,
            "started_at": started_at,
            "id": _task_id(header, path.name),
        }
        task["status"] = classify_task(task, now, wait_hours, inbox_texts)
        tasks.append(task)
    return tasks


def _is_own_task(task: dict, identity: Optional[str]) -> bool:
    """A task is this person's (or shared) if it names this identity or `all`, carries no `for:`,
    or if this checkout has no identity at all (nothing to tell it apart from). Short-form
    comparison like _group_by_recipient()."""
    target = (task["for"] or "").strip().lower()
    if not target or target == "all" or not identity:
        return True
    return actlib.recipient_slug(target) == actlib.recipient_slug(identity)


def read_open_decisions(root: Path) -> list[str]:
    """"<id> — <title>" for every backlog entry whose header says `decision: open` 
    (used with `inbox-decisions: at-start`), sorted by file name; an empty list if there is none
    (the board then leaves the section out)."""
    backlog_dir = root / BACKLOG_DIR
    if not backlog_dir.is_dir():
        return []
    found: list[str] = []
    for path in sorted(backlog_dir.glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        try:
            header = actlib.header_block(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        match = DECISION_RE.search(header)
        if not match or match.group(1).strip().lower() != "open":
            continue
        id_match = ID_RE.search(header)
        title = _first_heading(path) or path.stem
        found.append(f"{id_match.group(1)} — {title}" if id_match else title)
    return found


def read_other_boards(root: Path, own_name: str) -> list[tuple[str, list[str]]]:
    """For `shared` mode: (person, open tasks) from every other docs/ai/board-*.md — the lines of
    its "## Open tasks" section, "(none)" dropped. `own_name` is this board's own file, skipped.
    Sorted by file name; a file that cannot be read is skipped."""
    found: list[tuple[str, list[str]]] = []
    for path in sorted((root / "docs" / "ai").glob("board-*.md")):
        if path.name == own_name:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        tasks: list[str] = []
        inside = False
        for line in lines:
            if line.startswith("## "):
                inside = line.strip() == "## Open tasks"
                continue
            if inside and line.startswith("- ") and line.strip() != "- (none)" and not line.startswith("- … +"):
                tasks.append(line[2:].strip())
        found.append((path.stem[len("board-"):], tasks))
    return found


def _backlog_files(root: Path) -> Optional[list[Path]]:
    """Every backlog entry file, newest first by "created:" or, failing that, the timestamp in the file name
    (_timeline_key(); an entry with neither sorts last); None without the folder."""
    backlog_dir = root / BACKLOG_DIR
    if not backlog_dir.is_dir():
        return None
    return sorted(
        (p for p in backlog_dir.glob("*.md") if p.name.lower() != "readme.md"),
        key=lambda p: _timeline_key(_read_created(p), p.name, newest_first=True),
    )


def read_backlog_titles(root: Path, limit: int = BACKLOG_LIMIT) -> Optional[list[str]]:
    """Same idea as read_task_titles(), for docs/ai/work/backlog/: the newest `limit` titles. A list cut short
    ends with a `… +N more` line that names the folder, so the cut is never silent."""
    files = _backlog_files(root)
    if files is None:
        return None
    titles = [(_first_heading(path) or path.stem) for path in files[:limit]]
    if len(files) > limit:
        titles.append(f"… +{len(files) - limit} more ({BACKLOG_DIR.as_posix()}/)")
    return titles


def count_backlog(root: Path) -> int:
    """How many backlog entries there are, whatever the list shows."""
    return len(_backlog_files(root) or [])


# ---------------------------------------------------------------------------
# The one inbox (docs/ai/inbox/)
# ---------------------------------------------------------------------------

def answer_in_file(body: str) -> bool:
    """True when text stands under the last answer label (`**Answer:**`, `**Antwort:**`) outside a fenced
    code block: on the label's own line after it, or on a later line. Blank lines and spaces are no answer, nor
    is the line that opens a fence."""
    fence: actlib.FenceState = None
    found = False
    last = ""
    for line in body.split("\n"):
        line = line.rstrip("\r")
        after = actlib.fence_step(fence, line)
        if fence is None and after is None:
            match = ANSWER_LABEL_RE.match(line)
            if match:
                found, last = True, match.group(1).strip()
                continue
            if found and line.strip():
                last += line.strip()
        fence = after
    return found and bool(last)


def read_inbox_entries(root: Path) -> Optional[list[dict]]:
    """
    Return every open or answered entry in actlib.INBOX_DIR as a dict, or None if that directory
    does not exist. A "done" entry is never returned.

    Each dict carries:
      - "path": the Path to the file
      - "kind": actlib.inbox_kind(text) — "question"/"todo"/"report"/"note"
      - "label": the entry's "id:" value whenever it has one (e.g. "Q101", "U4"), else the kind word
      - "for": the "for:" header value, lowercased comparisons are the caller's job, or None
      - "by": the "by:" header value lowercased ("assistant": a todo the assistant does itself), or None
      - "status": "open" (default when the field is missing or unrecognized) or "answered"
      - "created": the "created:" header value, or None if missing (sort fallback: the caller
        uses the filename instead — entries are named so that sorts chronologically too)
      - "title": the file's first Markdown heading, or its filename stem
      - "answer_in_file": True for an open entry with text under its last answer label (answer_in_file())
      - "body": the file's text with the leading header (plain or frontmatter, and the blank line
        separating it from the rest) stripped, kept verbatim otherwise — used only by the generated inbox view
    """
    inbox_dir = root / actlib.INBOX_DIR
    if not inbox_dir.is_dir():
        return None

    entries: list[dict] = []
    for path in inbox_dir.glob("*.md"):
        if path.name.lower() == "readme.md":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        header = actlib.header_block(text)
        status_match = STATUS_RE.search(header)
        status = status_match.group(1).strip().lower() if status_match else "open"
        if status not in ("open", "answered"):
            continue  # "done" (or anything unrecognized) never shows up as waiting

        kind = actlib.inbox_kind(text)
        for_match = FOR_RE.search(header)
        recipient = for_match.group(1).strip() if for_match else None
        id_match = ID_RE.search(header)
        label = id_match.group(1) if id_match else kind
        created_match = CREATED_RE.search(header)
        created = created_match.group(1).strip() if created_match else None
        by_match = BY_RE.search(header)
        by = by_match.group(1).strip().lower() if by_match else None
        title = _first_heading(path) or path.stem

        rest_lines = actlib.split_header(text)[1].splitlines()
        while rest_lines and not rest_lines[0].strip():
            rest_lines.pop(0)
        body = "\n".join(rest_lines).rstrip("\n")

        entries.append({
            "path": path, "kind": kind, "label": label, "for": recipient,
            "by": by, "status": status, "created": created, "title": title, "body": body,
            "triage": bool(TRIAGE_RE.search(header)),
            "answer_in_file": kind == "question" and status == "open" and answer_in_file(body),
        })
    return entries


def for_assistant(entry: dict) -> bool:
    """True when the entry is the assistant's to process: it carries `triage: open` (any kind, any
    status), or it is answered and not a note. An answered note waits for the human instead."""
    if entry.get("triage") or entry.get("answer_in_file"):
        return True
    return entry["status"] == "answered" and entry["kind"] != "note"


def own_work(entry: dict) -> bool:
    """True when the entry is the assistant's own work, nothing a person waits on: it carries `by: assistant` and is
    not for the assistant to process in the other sense (`triage: open`, or answered), which wins."""
    return entry.get("by") == ASSISTANT_BY and not for_assistant(entry)


def split_inbox(inbox_entries: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """(waiting for the human, answered or triage-pending for the assistant, the assistant's own work), each newest
    first. Everything else is waiting for the human: an open entry, or an answered note."""
    ordered = sorted(inbox_entries, key=_sort_key)
    return (
        [e for e in ordered if not for_assistant(e) and not own_work(e)],
        [e for e in ordered if for_assistant(e)],
        [e for e in ordered if own_work(e)],
    )


def split_entries(inbox_entries: list[dict]) -> tuple[list[dict], list[dict]]:
    """(waiting for the human, for the assistant), each newest first: split_inbox() without the assistant's own
    work, which belongs to neither list. Every count of what waits for a person reads this."""
    waiting, assistant, _own = split_inbox(inbox_entries)
    return waiting, assistant


def _parse_created(value: Optional[str]) -> Optional[datetime]:
    """`value` (a "created:" header field) as a datetime, tolerant of a date-only value ("some
    older or hand-written entries have no time component) by treating it as midnight. None if
    `value` is missing or not parseable as an ISO date/datetime at all."""
    if not value:
        return None
    text = value.strip()
    if _CREATED_DATE_ONLY_RE.match(text):
        text += "T00:00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _filename_timestamp(name: str) -> Optional[datetime]:
    """A timestamp read straight from `name`, for an entry whose "created:" field is missing or
    unparseable: a team-mode stamp ("-YYYYMMDD-HHMM-") if present, else a leading date prefix
    ("YYYY-MM-DD-"). None if neither pattern matches."""
    match = _FILENAME_TEAM_STAMP_RE.search(name)
    if match:
        try:
            return datetime.strptime(f"{match.group(1)}{match.group(2)}", "%Y%m%d%H%M")
        except ValueError:
            pass
    match = _FILENAME_DATE_RE.match(name)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            pass
    return None


def _timeline_key(created: Optional[str], name: str, *, newest_first: bool) -> tuple:
    """A comparable, ascending-sort key built from `created` (a "created:" header value) or,
    failing that, a timestamp read from the filename itself (_filename_timestamp()) — an entry
    with neither sorts after every timed one, in either direction, so it never jumps to the front
    just because `newest_first` flips the rest of the order. Entries tied on time (including two
    untimed ones) fall back to the filename, for a still-deterministic order."""
    when = _parse_created(created) or _filename_timestamp(name)
    if when is None:
        return (1, name)
    ordinal = when.timestamp()
    return (0, -ordinal if newest_first else ordinal, name)


def _sort_key(entry: dict) -> tuple:
    """Newest first: _timeline_key() on "created:"/the filename — an entry with neither always sorts last, never first
    just because this list itself reads newest-first."""
    return _timeline_key(entry["created"], entry["path"].name, newest_first=True)


def _own_for_others(other_own: list[dict]) -> int:
    """How many of the assistant's own open todos (`by: assistant`) are for another identity: only those whose
    `for:` names one; an older own todo without a `for:` line counts nowhere, as before."""
    return len([entry for entry in other_own if entry["status"] == "open" and (entry["for"] or "").strip()])


def _group_by_recipient(entries: list[dict], identity: Optional[str]) -> tuple[list[dict], list[dict], list[dict]]:
    """Split `entries` (already sorted newest-first) into (mine, all, other) — an entry with no
    "for:" field at all falls into "other", same as a value that names neither this
    identity nor "all"."""
    mine: list[dict] = []
    all_entries: list[dict] = []
    other: list[dict] = []
    for entry in entries:
        target = (entry["for"] or "").strip().lower()
        # Compare in the short form on both sides, so a hand-written `for: Wolfgang Rufeger`
        # finds the identity `wolfgang-rufeger`. "all" and an empty value keep their meaning.
        if target and target != "all":
            target = actlib.recipient_slug(target)
        if identity and target and target == actlib.recipient_slug(identity):
            mine.append(entry)
        elif target == "all":
            all_entries.append(entry)
        else:
            other.append(entry)
    return mine, all_entries, other


def _format_entry(entry: dict) -> str:
    note = f" ({ANSWER_IN_FILE_NOTE})" if entry.get("answer_in_file") else ""
    return f"{entry['label']} — {entry['title']}{note}"


# ---------------------------------------------------------------------------
# Rendering — board
# ---------------------------------------------------------------------------

def read_update_line(root: Path) -> Optional[str]:
    """"Template update available: 2.4.0 — run `python .act/scripts/update.py`" while the project is
    behind the state the background check found (actlib.pending_update(): files only), else None."""
    try:
        info = actlib.pending_update(root)
    except Exception:
        return None
    if not info or not info["pending"] or not info["label"]:
        return None
    return f"Template update available: {info['label']} — run `python .act/scripts/update.py`"


def read_advisory_lines(root: Path) -> list[str]:
    """One line per template advisory of critical severity that applies to this project and is not
    acknowledged (advisory.board_lines(): files only), for the top of the board; empty when there is none
    or advisory.py cannot be used."""
    try:
        import advisory
        return advisory.board_lines(root)
    except Exception:
        return []


def read_template_line(root: Path, config: dict[str, str]) -> Optional[str]:
    """The template line under "Status" (board_sections.template_line(): files only); None when it cannot be made."""
    try:
        import board_sections
        return board_sections.template_line(root, config)
    except Exception:
        return None


def read_setup_lines(root: Path, config: dict[str, str], shared: bool, part: str) -> Optional[list[str]]:
    """The body of the "Feedback" (`part` feedback) or "Configuration" (`part` configuration) section; `shared`
    for the versioned board, which leaves out what differs per machine. None when board_sections.py cannot be used."""
    try:
        import board_sections
        if part == "feedback":
            return board_sections.feedback_lines(root, config, shared)
        return board_sections.configuration_lines(root, config, shared)
    except Exception:
        return None


def _more_inbox(count: int) -> str:
    return f"… +{count} more (docs/ai/inbox/)"


def render_board(
    branch_label: str,
    commit: Optional[dict[str, str]],
    dirty: Optional[bool],
    ledger_entries: Optional[list[str]],
    waiting_mine: Optional[list[str]],
    waiting_all: Optional[list[str]],
    waiting_other_count: int,
    answered_entries: Optional[list[str]],
    task_titles: Optional[list[str]],
    backlog_titles: Optional[list[str]],
    generated_at: Optional[str],
    *,
    heading: Optional[str] = None,
    decisions: Optional[list[str]] = None,
    others: Optional[list[str]] = None,
    footer: bool = True,
    update_line: Optional[str] = None,
    advisory_lines: Optional[list[str]] = None,
    hidden_mine: int = 0,
    hidden_all: int = 0,
    hidden_answered: int = 0,
    own_entries: Optional[list[str]] = None,
    hidden_own: int = 0,
    template_line: Optional[str] = None,
    feedback_lines: Optional[list[str]] = None,
    config_lines: Optional[list[str]] = None,
) -> str:
    """`hidden_mine`, `hidden_all`, `hidden_answered` and `hidden_own` (entries cut from the lists above) each add one
    `… +N more (docs/ai/inbox/)` line below their list; nothing is added when they are 0. `own_entries` (the
    assistant's own work) is its own list below "Answered"; without any, the block is left out.
    `update_line` (a pending template update) goes under "Status" when that section is shown, `template_line` (the
    installed template and the newer tags the background check saw) right above it. `feedback_lines` make the section
    "Feedback" after "Status", `config_lines` the section "Configuration" at the end (board_sections.py); each is
    left out when None.
    `advisory_lines` (active critical template advisories) go right below the title, whatever sections follow.
    `footer` False leaves the closing "Generated" lines out (the session-start excerpt).
    `generated_at` None (mode `shared`) leaves the timestamp out; with `commit` and `dirty` None
    as well the output holds nothing volatile. `heading` replaces the branch in the title;
    `decisions` (open decisions in the backlog) and `others` (section "Others", None = off) are
    left out when empty/None respectively."""
    lines: list[str] = [f"# Board — {heading or branch_label}", ""]
    if advisory_lines:
        lines.extend(advisory_lines)
        lines.append("")

    if commit is not None or dirty is not None:
        lines.append("## Status")
        lines.append(f"- Branch: `{branch_label}`")
        if commit:
            lines.append(f"- Last commit: `{commit['hash']}` — {commit['subject']} ({commit['date']})")
        else:
            lines.append("- Last commit: n/a (no commits yet)")
        if dirty is not None:
            lines.append(f"- Working tree: {'has uncommitted changes' if dirty else 'clean'}")
        if template_line:
            lines.append(f"- {template_line}")
        if update_line:
            lines.append(f"- {update_line}")
        lines.append("")

    if feedback_lines:
        lines.append("## Feedback")
        lines.extend(feedback_lines)
        lines.append("")

    if ledger_entries is not None:
        lines.append("## Recent activity")
        if ledger_entries:
            lines.extend(f"- {entry}" for entry in ledger_entries)
        else:
            lines.append("- (none yet)")
        lines.append("")

    if waiting_mine is not None or answered_entries is not None:
        lines.append("## Waiting for you")
        combined = list(waiting_mine or []) + list(waiting_all or [])
        lines.extend(f"- {entry}" for entry in waiting_mine or [])
        if hidden_mine:
            lines.append(f"- {_more_inbox(hidden_mine)}")
        lines.extend(f"- {entry}" for entry in waiting_all or [])
        if hidden_all:
            lines.append(f"- {_more_inbox(hidden_all)}")
        if waiting_other_count:
            lines.append(f"- For others: {waiting_other_count} waiting")
        if not combined and not waiting_other_count and not hidden_mine and not hidden_all:
            lines.append("- (none)")
        lines.append("")
        lines.append("### Answered — the assistant processes these")
        if answered_entries:
            lines.extend(f"- {entry}" for entry in answered_entries)
            if hidden_answered:
                lines.append(f"- {_more_inbox(hidden_answered)}")
        else:
            lines.append("- (none)")
        lines.append("")
        if own_entries:
            lines.append(OWN_WORK_HEADING)
            lines.extend(f"- {entry}" for entry in own_entries)
            if hidden_own:
                lines.append(f"- {_more_inbox(hidden_own)}")
            lines.append("")

    if task_titles is not None:
        lines.append("## Open tasks")
        if task_titles:
            lines.extend(f"- {title}" for title in task_titles)
        else:
            lines.append("- (none)")
        lines.append("")

    if others is not None:
        lines.append("## Others")
        if others:
            lines.extend(f"- {entry}" for entry in others)
        else:
            lines.append("- (none)")
        lines.append("")

    if decisions:
        lines.append("## Open decisions in backlog")
        lines.extend(f"- {entry}" for entry in decisions)
        lines.append("")

    if backlog_titles is not None:
        lines.append("## Backlog")
        if backlog_titles:
            lines.extend(f"- {title}" for title in backlog_titles)
        else:
            lines.append("- (none)")
        lines.append("")

    if config_lines:
        lines.append("## Configuration")
        lines.extend(config_lines)
        lines.append("")

    if footer:
        lines.append("---")
        stamp = f"Generated {generated_at}." if generated_at else "Generated."
        lines.append(f"{stamp} This file is generated — edits here are lost on the next run.")
        lines.append("")
    return "\n".join(lines)


EXCERPT_LIMIT = 2000      # characters of the session-start board excerpt
EXCERPT_LINE_LIMIT = 300  # characters per excerpt line


def _excerpt_section(header: list[str], items: list[str], room: int, more_line: str,
                     extra: int = 0, tail: Optional[str] = None) -> list[str]:
    """`header` plus as many of `items` as fit in `room` characters; the rest, plus `extra` entries that
    never made it into `items`, becomes one `+N more` line (itself counted). `tail` is a closing line that
    is no entry: always shown after the `+N more` line, never part of N. With nothing at all: `- (none)`.
    Never less than the header."""
    lines = list(header)
    used = sum(len(ln) + 1 for ln in lines)
    tail_line = f"- {tail}" if tail else ""
    if not items and not extra:
        return lines + ([tail_line] if tail_line else ["- (none)"])
    if tail_line:
        used += len(tail_line) + 1
    kept: list[str] = []
    for index, item in enumerate(items):
        line = f"- {item}"
        left = len(items) - index - 1 + extra
        reserve = 0 if left == 0 else len(more_line.format(n=left)) + 1
        if used + len(line) + 1 + reserve > room:
            break
        kept.append(line)
        used += len(line) + 1
    if len(kept) < len(items) or extra:
        kept.append(more_line.format(n=len(items) - len(kept) + extra))
    if tail_line:
        kept.append(tail_line)
    return lines + kept


def render_excerpt(root: Path, limit: int = EXCERPT_LIMIT, board_file: str = "docs/ai/board.md") -> str:
    """The board's "Open tasks", "Waiting for you" and "Answered" sections for the session start,
    built from the same readers as the board file itself. Open tasks carry their id and come most
    recently worked first (the latest state line, started ones before the rest), so the task a bare
    "continue" resumes is at the top. Within `limit` characters the budget goes to open tasks first,
    then answered entries, and "Waiting for you" fills the rest (lines cut at EXCERPT_LINE_LIMIT);
    whatever does not fit becomes a `+N more (full board: <board_file>)` line, and no section is left out. "" when neither inbox nor tasks directory exists or nothing is waiting,
    answered or open."""
    identity_data = actlib.read_identity()
    my_identity = identity_data.get("identity") if identity_data else None
    inbox_entries = read_inbox_entries(root)
    all_tasks = read_tasks(root)
    if inbox_entries is None and all_tasks is None:
        return ""

    def cut(value: str) -> str:
        return value if len(value) <= EXCERPT_LINE_LIMIT - 2 else value[:EXCERPT_LINE_LIMIT - 3] + "…"

    waiting: list[str] = []
    waiting_extra = 0
    answered_extra = 0
    others_line: Optional[str] = None
    answered: list[str] = []
    own_lines: list[str] = []
    own_extra = 0
    tasks: list[str] = []
    if inbox_entries is not None:
        open_entries, answered_all, own_all = split_inbox(inbox_entries)
        mine_open, all_open, other_open = _group_by_recipient(open_entries, my_identity)
        mine_own, all_own, other_own = _group_by_recipient(own_all, my_identity)
        other_count = len(other_open) + _own_for_others(other_own)
        own_lines =[_format_entry(e) for e in (mine_own + all_own)[:OWN_WORK_LIMIT]]
        own_extra = max(len(mine_own) + len(all_own) - OWN_WORK_LIMIT, 0)
        waiting = [_format_entry(e) for e in mine_open[:OPEN_LIMIT] + all_open[:OPEN_LIMIT]]
        waiting_extra = max(len(mine_open) - OPEN_LIMIT, 0) + max(len(all_open) - OPEN_LIMIT, 0)
        if other_count:
            others_line = cut(f"For others: {other_count} waiting")
        answered = [_format_entry(e) for e in answered_all[:ANSWERED_LIMIT]]
        answered_extra = max(len(answered_all) - ANSWERED_LIMIT, 0)
    if all_tasks is not None:
        own = [t for t in all_tasks if _is_own_task(t, my_identity)]
        tasks = [_task_line(t) for t in _order_tasks(own)]
    if not (waiting or answered or own_lines or tasks or others_line):
        return ""
    more = f"… +{{n}} more (full board: {board_file})"
    # Each later section keeps its fixed lines (heading, a `+N more` line, for the waiting section the
    # `For others` line, and the blank line before it) out of what an earlier section may take.
    more_cost = len("- " + more.format(n=9999)) + 1
    parts = [
        ("tasks", ["## Open tasks"], [cut(x) for x in tasks], 0, None),
        ("answered", ["### Answered — the assistant processes these"], [cut(x) for x in answered],
         answered_extra, None),
        *([("own", [OWN_WORK_HEADING], [cut(x) for x in own_lines], own_extra, None)] if own_lines else []),
        ("waiting", ["## Waiting for you"], [cut(x) for x in waiting], waiting_extra, others_line),
    ]
    fixed = [len(header[0]) + 1 + more_cost + 1 + (len(tail) + 3 if tail else 0) for _, header, _, _, tail in parts]
    built: dict[str, list[str]] = {}
    used = 0
    for position, (name, header, items, extra, tail) in enumerate(parts):
        later = sum(fixed[position + 1:])
        built[name] = _excerpt_section(header, items, max(limit - used - later, 0), "- " + more, extra, tail)
        used += sum(len(ln) + 1 for ln in built[name]) + 1
    out: list[str] = []
    # shown in this order; budgeted tasks, answered, own work, waiting
    for name in ("tasks", "waiting", "answered", "own"):
        if name not in built:
            continue
        if out:
            out.append("")
        out.extend(built[name])
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Rendering — the generated inbox read view (.act-local/inbox-<identity>.md)
# ---------------------------------------------------------------------------

def render_inbox_view(entries: list[dict], root: Path) -> str:
    """
    The full text of every open or answered entry addressed to this identity or "all", newest
    first, one section per entry — a single file to read; replying still happens in the entry
    file itself. `entries` is expected
    already filtered (mine + all, open + answered) and sorted newest-first by the caller.
    """
    lines: list[str] = [
        "Generated, read-only -- answer in the entry file itself.",
        "",
    ]
    if not entries:
        lines.append("Nothing waiting.")
        lines.append("")
        return "\n".join(lines)

    for entry in entries:
        lines.append(f"## {_format_entry(entry)}")
        lines.append("")
        lines.append(f"`{entry['path'].relative_to(root).as_posix()}`")
        lines.append("")
        if entry["body"]:
            lines.append(entry["body"])
            lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    # Board content can carry an em dash (ledger entries, commit subjects); on Windows,
    # stdout/stderr otherwise default to the console's legacy code page instead of UTF-8, which
    # would corrupt it. Same fix as .act/scripts/rules.py.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        prog="board.py",
        description="Write the board view chosen by `board` in docs/ai/config.md: docs/ai/board.md (docs, "
                    "shared) or .act-local/board-<branch>.md (local).")
    parser.add_argument("--chat-language", metavar="CODE",
                        help="remember the chat language recognized for this person on this machine "
                             "(.act-local/identity.json) while language-chat is auto, then exit")
    parser.add_argument("--identity", metavar="NAME",
                        help="set or change this checkout's identity (the short form of NAME, "
                             ".act-local/identity.json), keep its other keys, then exit; the whiteboard of "
                             "a former identity is renamed, its board files are not")
    parser.add_argument("--shared", action="store_true",
                        help="with `board: shared`: also write the versioned docs/ai/board-<identity>.md "
                             "(act-commit calls it; a plain run never touches that file)")
    args = parser.parse_args(argv)

    root = actlib.repo_root()

    if args.identity is not None:
        if not args.identity.strip():
            print("board: --identity needs a name", file=sys.stderr)
            return 2
        try:
            previous, data = actlib.set_identity(root, args.identity)
        except ValueError as exc:
            print(f"board: --identity: {exc}; give a name with letters or digits (a-z, 0-9)", file=sys.stderr)
            return 2
        blocked = actlib.link_problem(root, root / ".act-local" / "identity.json")
        if blocked:
            print(f"board: --identity: {data['identity']!r} was not stored: {blocked}", file=sys.stderr)
            return 1
        print(f"board: identity {data['identity']!r} set for this checkout in .act-local/identity.json"
              + (f" (was {previous!r})" if previous and previous != data["identity"] else ""))
        if previous and previous != data["identity"]:
            old_files = [p for p in (root / ".act-local" / f"board-{previous}.md",
                                     root / ".act-local" / f"inbox-{previous}.md",
                                     root / "docs" / "ai" / f"board-{previous}.md")
                         if p.is_file()]
            try:
                import whiteboard
                renamed = whiteboard.rename_whiteboard(root, previous, data["identity"])
            except OSError as exc:
                print(f"board: the whiteboard of the former identity was not renamed ({exc!r}): rename it by hand",
                      file=sys.stderr)
                renamed = None
            if renamed and renamed[2]:
                print(f"board: renamed {renamed[0]} -> {renamed[1]}")
            elif renamed:
                old_files.append(root / renamed[0])
            if old_files:
                print("board: files of the former identity stay as they are (rename or merge them by hand): "
                      + ", ".join(p.relative_to(root).as_posix() for p in old_files))
        return 0

    if args.chat_language is not None:
        code = actlib.normalize_language(args.chat_language)
        if code is None:
            print(f"board: {args.chat_language!r} is no language code (e.g. de, en, pt-br)", file=sys.stderr)
            return 2
        try:
            actlib.write_identity({"chat_language": code})
        except (ValueError, OSError) as exc:
            print(f"board: chat language not remembered: {exc}", file=sys.stderr)
            return 2
        chat = actlib.language_settings(actlib.read_config())[0]
        suffix = "" if chat == "auto" else f" (inactive while config.md fixes language-chat {chat!r})"
        print(f"board: chat language {code!r} remembered for this checkout in .act-local/identity.json{suffix}")
        return 0

    branch = get_branch(root)
    commit = get_last_commit(root) if branch is not None else None
    dirty = has_changes(root) if branch is not None else None
    branch_label = branch if branch is not None else "(no git)"

    config = actlib.read_config(root)
    board_mode = config.get("board", "").strip().lower() or "docs"
    if board_mode not in BOARD_MODES:
        print(f"board: unknown board value {config.get('board', '').strip()!r} in docs/ai/config.md "
              f"(docs | shared | local) — using docs", file=sys.stderr)
        board_mode = "docs"
    others_value = config.get("board-others", "").strip().lower()
    if others_value not in ("on", "off"):
        others_value = "on" if config.get("mode", "").strip().lower() == "team" else "off"

    identity_data = actlib.read_identity()
    my_identity = identity_data.get("identity") if identity_data else None

    ledger_entries = read_ledger_entries(root)
    inbox_entries = read_inbox_entries(root)
    all_tasks = read_tasks(root)
    task_titles: Optional[list[str]] = None
    task_count = 0
    others: Optional[list[str]] = None
    if all_tasks is not None:
        own_tasks = [t for t in all_tasks if _is_own_task(t, my_identity)]
        ordered_tasks = _order_tasks(own_tasks)
        task_titles = [_task_line(t) for t in ordered_tasks[:TASKS_LIMIT]]
        task_count = len(task_titles)
        if len(ordered_tasks) > TASKS_LIMIT:
            task_titles.append(f"… +{len(ordered_tasks) - TASKS_LIMIT} more")
    known_titles = [t["title"] for t in (all_tasks or [])]
    known_titles += [f"{t['id']} {t['title']}" for t in (all_tasks or []) if t.get("id")]
    other_tasks = [t for t in (all_tasks or []) if not _is_own_task(t, my_identity)]
    others_own_files: list[str] = []
    if others_value == "on":
        others_own_files = [f"{t['title']} — for {t['for']}" for t in other_tasks[:OTHERS_LIMIT]]

    def others_with_boards(skip_name: str) -> list[str]:
        merged = list(others_own_files)
        for person, person_tasks in read_other_boards(root, skip_name):
            for text in person_tasks[:OTHERS_LIMIT]:
                if any(text == title or text.startswith(f"{title} — ") for title in known_titles):
                    continue  # already known from a task file (own, shared or someone else's)
                merged.append(f"{text} — {person}")
        return merged

    backlog_titles = read_backlog_titles(root)
    decisions = read_open_decisions(root)

    slug = actlib.recipient_slug(my_identity) if my_identity else ""
    own_board_name = f"board-{slug}.md" if slug and slug != "unknown" else ""
    versioned_name: Optional[str] = None
    if board_mode == "shared" and args.shared:
        if own_board_name:
            versioned_name = own_board_name
        else:
            print("board: no usable identity in .act-local/identity.json — the versioned "
                  "docs/ai/board-<identity>.md is not written, only the local view", file=sys.stderr)
    if board_mode == "local":
        board_rel = Path(".act-local") / f"board-{sanitize_branch(branch) if branch is not None else 'no-git'}.md"
    else:
        board_rel = Path("docs") / "ai" / "board.md"
    if others_value == "on":
        # the local view of `shared` mode also lists what the others committed; the versioned file
        # (written below) stays free of it, so it depends on this person's own files only
        others = others_with_boards(own_board_name) if board_mode == "shared" else others_own_files
    else:
        others = None

    if inbox_entries is not None:
        open_entries, answered_all, own_all = split_inbox(inbox_entries)

        mine_open, all_open, other_open = _group_by_recipient(open_entries, my_identity)
        mine_answered, all_answered, _other_answered = _group_by_recipient(answered_all, my_identity)
        mine_own, all_own, other_own = _group_by_recipient(own_all, my_identity)
        own_shown = mine_own + all_own
        hidden_own = max(len(own_shown) - OWN_WORK_LIMIT, 0)
        own_entries = [_format_entry(e) for e in own_shown[:OWN_WORK_LIMIT]]

        hidden_mine = max(len(mine_open) - OPEN_LIMIT, 0)
        hidden_all = max(len(all_open) - OPEN_LIMIT, 0)
        hidden_answered = max(len(answered_all) - ANSWERED_LIMIT, 0)
        waiting_mine = [_format_entry(e) for e in mine_open[:OPEN_LIMIT]]
        waiting_all = [_format_entry(e) for e in all_open[:OPEN_LIMIT]]
        # The summary's own count below is the full "open" total (mine + all + other), not the
        # length of these two lists — they are capped at OPEN_LIMIT for the rendered board, and a
        # cap must never shrink what the summary line reports.
        waiting_mine_total = len(mine_open)
        waiting_all_total = len(all_open)
        # An open own-work todo for another identity is that identity's assistant's work: for this one it is
        # "for others".
        waiting_other_count = len(other_open) + _own_for_others(other_own)
        answered_entries = [_format_entry(e) for e in answered_all[:ANSWERED_LIMIT]]

        view_entries = sorted(mine_open + all_open + mine_answered + all_answered, key=_sort_key)
    else:
        waiting_mine = waiting_all = answered_entries = None
        own_entries = None
        hidden_mine = hidden_all = hidden_answered = hidden_own = 0
        waiting_mine_total = waiting_all_total = 0
        waiting_other_count = 0
        view_entries = []

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    content = render_board(
        branch_label, commit, dirty, ledger_entries, waiting_mine, waiting_all,
        waiting_other_count, answered_entries, task_titles, backlog_titles, generated_at,
        heading=None, decisions=decisions, others=others, update_line=read_update_line(root),
        advisory_lines=read_advisory_lines(root),
        hidden_mine=hidden_mine, hidden_all=hidden_all, hidden_answered=hidden_answered,
        own_entries=own_entries, hidden_own=hidden_own,
        template_line=read_template_line(root, config),
        feedback_lines=read_setup_lines(root, config, False, "feedback"),
        config_lines=read_setup_lines(root, config, False, "configuration"),
    )

    board_path = root / board_rel
    local_blocked: list[str] = []  # why a write below .act-local was left out (a link, or a path leaving the project)
    if board_rel.parts[0] == ".act-local" and not actlib.local_write_ok(root, board_path):
        local_blocked.append(actlib.link_problem(root, board_path))
    else:
        actlib.write_text_lf(board_path, content)

    if versioned_name is not None:
        versioned_content = render_board(
            branch_label, None, None, ledger_entries, waiting_mine, waiting_all,
            waiting_other_count, answered_entries, task_titles, backlog_titles, None,
            heading=my_identity, decisions=decisions,
            others=others_own_files if others_value == "on" else None,
            hidden_mine=hidden_mine, hidden_all=hidden_all, hidden_answered=hidden_answered,
            own_entries=own_entries, hidden_own=hidden_own,
            feedback_lines=read_setup_lines(root, config, True, "feedback"),
            config_lines=read_setup_lines(root, config, True, "configuration"),
        )
        actlib.write_text_lf(root / "docs" / "ai" / versioned_name, versioned_content)

    # Written on every run, even when the inbox directory does not exist yet (view_entries is
    # then simply empty) — a fresh checkout still gets a file to read, "Nothing waiting.".
    view_filename = f"inbox-{sanitize_identity(my_identity)}.md"
    view_path = root / ".act-local" / view_filename
    if actlib.local_write_ok(root, view_path):
        actlib.write_text_lf(view_path, render_inbox_view(view_entries, root))
    elif actlib.link_problem(root, view_path) not in local_blocked:
        local_blocked.append(actlib.link_problem(root, view_path))

    ledger_count = len(ledger_entries) if ledger_entries is not None else 0
    waiting_total = (
        waiting_mine_total + waiting_all_total + waiting_other_count if waiting_mine is not None else 0
    )
    backlog_count = count_backlog(root)
    rel = board_path.relative_to(root).as_posix()
    if board_rel.parts[0] == ".act-local" and local_blocked:
        print(f"board: wrote nothing to {rel} ({local_blocked[0]})", file=sys.stderr)
    else:
        print(
            f"board: wrote {rel} (mode={board_mode}, branch={branch_label}, ledger={ledger_count}, "
            f"waiting={waiting_total}, tasks={task_count}, backlog={backlog_count})"
        )
    if local_blocked and board_rel.parts[0] != ".act-local":
        print(f"board: wrote nothing below .act-local ({local_blocked[0]})", file=sys.stderr)
    if versioned_name is not None:
        print(f"board: wrote docs/ai/{versioned_name} (versioned, mode=shared)")
    return 0


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main(sys.argv[1:]))
