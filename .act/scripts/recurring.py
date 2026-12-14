#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Recurring tasks with a due date. The project keeps them in one versioned file,
#          docs/ai/recurring.md: a Markdown table with the task, its interval in days, the day it last
#          ran and the day it is next due. The session start names every task that is due (once a day);
#          a skill records its own run with `done` as its last step. Created by init.py, and for a
#          project from before the file existed by a migration; a file that exists is never replaced.
# Rules:   Standard library only. Reads and writes only docs/ai/recurring.md of the project this script
#          sits in (.act/scripts/ below its root); a link or junction at that path, or on the way to
#          it, is refused. Only the first table of the file is read; every other line is kept as it is,
#          also the line endings and a byte order mark. A row changes only through `done` and `add`
#          (edit it by hand otherwise). Dates are YYYY-MM-DD, local time; a task is due from its "next
#          due" day on. A missing file is no error for `list` and `done` (a project may delete it: they
#          say so and exit 0); a malformed one is: one message with the line number, exit 1, never a
#          traceback. Nothing is ever run from the file; it is read as text only.
# Call:    python .act/scripts/recurring.py list              # what is due today (exit 0)
#          python .act/scripts/recurring.py done <task>       # last run = today, next due = today + interval
#          python .act/scripts/recurring.py add <task> <days> # a new row, first due <days> days from today
#
# Output:  list: one line per due task, `due: <task> since <day> (every <n> days)` plus `: run /<task>` when
#          the task is a skill of the project; `recurring: nothing is due today` otherwise.
#          done: `recurring: <task> done <today>, next due <day>`. add: `recurring: added <task> ...`.
#          Messages on stderr start with `recurring:`.

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple, Optional

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:  # loaded by path (a migration) or run with -I: the folder of actlib is not on the path then
    sys.path.insert(0, _HERE)
import actlib  # noqa: E402

FILE = "docs/ai/recurring.md"
MARK = "<!-- act:default -->"
DEFAULTS: tuple[tuple[str, int], ...] = (("act-doctor", 14), ("act-audit-docs", 30), ("act-security", 90))
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SEPARATOR_RE = re.compile(r"^[\s|:-]*-[\s|:-]*$")
_SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_NEVER = "-"


class RecurringError(Exception):
    """The file cannot be used as it is; the message says what is wrong and where."""


class Row(NamedTuple):
    task: str
    days: int
    last: str  # "-" until the first run
    due: str   # YYYY-MM-DD
    index: int  # index of the line in the file


def default_text(today: date) -> str:
    """The file a new project starts with: the English explanation, the table with the default tasks, each
    first due one interval from `today` (a new project is not reminded on its first day)."""
    rows = "".join(f"| {task} | {days} | {_NEVER} | {(today + timedelta(days=days)).isoformat()} |\n"
                   for task, days in DEFAULTS)
    return (
        f"{MARK}\n"
        "# Recurring tasks\n"
        "\n"
        "Tasks that come back after a number of days. At a session start the assistant names each one that is due\n"
        "(at most once a day); the skill or you record a run with `python .act/scripts/recurring.py done <task>`,\n"
        "which sets the last run to today and the next due day to today plus the interval. A new row:\n"
        "`python .act/scripts/recurring.py add <task> <days>`. You may edit the table by hand: keep the four\n"
        "columns and write days as `YYYY-MM-DD`; a script reads the rows, so task names and dates stay as they are\n"
        "when the text is translated. Delete a row to stop a reminder.\n"
        "\n"
        "| Task | Every (days) | Last run | Next due |\n"
        "| --- | --- | --- | --- |\n"
        f"{rows}"
    )


def _cells(line: str) -> list[str]:
    parts = line.strip().split("|")
    if parts and parts[0].strip() == "":
        parts = parts[1:]
    if parts and parts[-1].strip() == "":
        parts = parts[:-1]
    return [part.strip() for part in parts]


def _is_date(text: str) -> bool:
    if not _DATE_RE.match(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def parse(text: str) -> tuple[list[str], list[Row], int]:
    """(lines with their endings, the rows of the first table, index after its last line). Raises
    RecurringError for a file with no table or a row that cannot be read."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.lstrip("\ufeff").lstrip().startswith("|")), None)
    if start is None:
        raise RecurringError(f"{FILE} has no table (a line starting with `|`): expected | Task | Every (days) | Last run | Next due |")
    end = start
    while end < len(lines) and lines[end].lstrip("\ufeff").lstrip().startswith("|"):
        end += 1
    if end - start < 2 or not _SEPARATOR_RE.match(lines[start + 1].strip()):
        raise RecurringError(f"{FILE} line {start + 1}: the table needs a header row and a `| --- |` separator row below it")
    rows: list[Row] = []
    seen: dict[str, int] = {}
    for i in range(start + 2, end):
        cells = _cells(lines[i])
        where = f"{FILE} line {i + 1}"
        if len(cells) != 4:
            raise RecurringError(f"{where}: expected 4 columns (task, days, last run, next due), found {len(cells)}")
        task, days_text, last, due = cells
        if not task:
            raise RecurringError(f"{where}: the task name is empty")
        if not days_text.isdigit() or int(days_text) < 1:
            raise RecurringError(f"{where}: the interval must be a whole number of days, 1 or more, found `{days_text}`")
        if last not in (_NEVER, "") and not _is_date(last):
            raise RecurringError(f"{where}: the last run must be `-` or a date YYYY-MM-DD, found `{last}`")
        if not _is_date(due):
            raise RecurringError(f"{where}: the next due day must be a date YYYY-MM-DD, found `{due}`")
        if task in seen:
            raise RecurringError(f"{where}: task `{task}` is listed twice (first at line {seen[task] + 1})")
        seen[task] = i
        rows.append(Row(task, int(days_text), last or _NEVER, due, i))
    return lines, rows, end


def _path(root: Path) -> Path:
    return root / FILE


def _problem(root: Path) -> Optional[str]:
    """Why the file may not be read or written: a symlink, a junction or another reparse point on the way to
    it, or a path that leaves the project (the same test the migrations use: actlib.link_problem)."""
    reason = actlib.link_problem(root, _path(root))
    return f"{FILE}: {reason}: not used" if reason else None


def read(root: Path) -> Optional[tuple[list[str], list[Row], int]]:
    """None when the file does not exist. Raises RecurringError when it cannot be used."""
    problem = _problem(root)
    if problem:
        raise RecurringError(problem)
    path = _path(root)
    if not path.is_file():
        return None
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RecurringError(f"{FILE} cannot be read as UTF-8 text ({exc.__class__.__name__})") from exc
    return parse(text)


def due_rows(root: Path, today: date) -> list[Row]:
    """The rows due on `today` (next due day today or earlier), in file order; [] without a file."""
    found = read(root)
    if found is None:
        return []
    return [row for row in found[1] if row.due <= today.isoformat()]


def due_line(root: Path, row: Row) -> str:
    """`due: <task> since <day> (every <n> days)`, with `: run /<task>` for a task that is a skill here."""
    line = f"due: {row.task} since {row.due} (every {row.days} day{'s' if row.days != 1 else ''})"
    if _SKILL_NAME_RE.match(row.task):
        for base in (root / ".act" / "skills", root / "docs" / "ai" / "local" / "skills"):
            if (base / row.task / "SKILL.md").is_file():
                return f"{line}: run /{row.task}"
    return line


def _write(root: Path, lines: list[str]) -> None:
    """Replaces the file through a temporary file in its folder; bytes, so the line endings stay as they are."""
    path = _path(root)
    handle, temp_name = tempfile.mkstemp(prefix=".recurring-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "wb") as out:
            out.write("".join(lines).encode("utf-8"))
        os.replace(temp_name, path)
    except OSError as exc:
        raise RecurringError(f"{FILE} could not be written ({exc.__class__.__name__}: {exc})") from exc
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _ending(line: str) -> str:
    return "\r\n" if line.endswith("\r\n") else "\n"


def _render(task: str, days: int, last: str, due: str, ending: str) -> str:
    return f"| {task} | {days} | {last} | {due} |{ending}"


def mark_done(root: Path, task: str, today: date) -> str:
    found = read(root)
    if found is None:
        return f"{FILE} does not exist: nothing recorded for {task}"
    lines, rows, _end = found
    row = next((r for r in rows if r.task == task), None)
    if row is None:
        return f"{task} is not listed in {FILE}: nothing recorded (`add {task} <days>` lists it)"
    due = (today + timedelta(days=row.days)).isoformat()
    lines[row.index] = _render(row.task, row.days, today.isoformat(), due, _ending(lines[row.index]))
    _write(root, lines)
    return f"{task} done {today.isoformat()}, next due {due}"


def add_task(root: Path, task: str, days: int, today: date) -> str:
    task = task.strip()
    if not task or "|" in task or "\n" in task or "\r" in task:
        raise RecurringError("the task name must not be empty and must not contain `|` or a line break")
    if days < 1:
        raise RecurringError(f"the interval must be 1 day or more, got {days}")
    found = read(root)
    if found is None:
        raise RecurringError(f"{FILE} does not exist: nothing added (init.py and the update create it once)")
    lines, rows, end = found
    if any(r.task == task for r in rows):
        raise RecurringError(f"task `{task}` is already listed in {FILE} (line {next(r.index for r in rows if r.task == task) + 1}): edit that row by hand")
    due = (today + timedelta(days=days)).isoformat()
    last_line = lines[end - 1]
    ending = _ending(last_line)
    if not last_line.endswith(("\n", "\r")):
        lines[end - 1] = last_line + ending
    lines.insert(end, _render(task, days, _NEVER, due, ending))
    _write(root, lines)
    return f"added {task} (every {days} day{'s' if days != 1 else ''}), first due {due}"


def _root() -> Path:
    return Path(__file__).resolve().parents[2]


def _positive_days(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"`{text}` is not a whole number of days, 1 or more")
    return int(text)


def main(argv: Optional[list[str]] = None) -> int:
    # Messages name dates and paths; on Windows stdout/stderr otherwise use the console's legacy code page.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        prog="recurring.py",
        description=f"Recurring tasks with a due date, kept in {FILE}.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="name what is due today (exit 0)")
    done = sub.add_parser("done", help="record a run: last run = today, next due = today + interval")
    done.add_argument("task", help="the task name as in the table, e.g. act-doctor")
    add = sub.add_parser("add", help="add a task to the table")
    add.add_argument("task", help="the task name (no `|`)")
    add.add_argument("days", type=_positive_days, help="the interval in days, 1 or more")
    args = parser.parse_args(argv)
    root = _root()
    today = date.today()
    try:
        if args.command == "list":
            found = read(root)
            if found is None:
                print(f"recurring: {FILE} does not exist: nothing to list")
                return 0
            due = [r for r in found[1] if r.due <= today.isoformat()]
            for row in due:
                print(due_line(root, row))
            if not due:
                print("recurring: nothing is due today")
            return 0
        if args.command == "done":
            print(f"recurring: {mark_done(root, args.task, today)}")
            return 0
        print(f"recurring: {add_task(root, args.task, args.days, today)}")
        return 0
    except RecurringError as exc:
        print(f"recurring: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main())
