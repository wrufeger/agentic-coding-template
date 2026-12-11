#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Gives the chat shortcuts section of docs/ai/config.md the one default row (key `chat:...`) the scaffold
#          now carries, in a project whose section has none. What this does: it adds that one row and changes
#          nothing else. Details: the section is the one under the mark
#          `<!-- act:chat-shortcuts -->`, from the mark to the next line starting with `## ` (or the end of the
#          file); its heading may be in any language. It acts only when the mark is in the file exactly once and
#          the section has no table row (a line starting and ending with `|`) whose key (cell 1, backticks stripped,
#          letter case ignored) is `chat:...`; the row is
#          written exactly as the scaffold has it, whatever the project's language.
#            | `chat:...` | continue (evaluate questions, tasks and whiteboard) |
#          It goes directly under the separator line of the section's table, above any other row; the project's own
#          `chat:` rows stay untouched. A section without a table gets a blank line, the header `| Key | Value |`,
#          a separator line and the row directly under the mark. With no mark, the mark twice or more, or a
#          `chat:...` row already there (the project's own, or a first run of this migration), nothing changes and
#          the text says why. The file is read and written as bytes: encoding, BOM and the line ending of the mark
#          line (LF or CRLF) stay, nothing else in the file is touched; a second run finds the row and does
#          nothing. No other file is touched. The file is replaced through a temporary file created exclusively
#          next to it; when docs/ai/config.md, or a folder on its way, is a symbolic link or a Windows junction,
#          nothing is written: the text says "skipped: ... is a link or junction".
#          Why a migration and not a step of update.py: the file belongs to the project, so update.py lists the
#          change in its plan before applying it. init records every migration it ships as done for a new project,
#          whose config already has the row. plan() only reads, never writes; it says "would add", apply() reports
#          the same in the past tense.
#
# Contract (.act/scripts/update.py step 8): plan(root) -> str, apply(root) -> (str, list[str]) of
# project-relative paths (posix separators) touched. Stdlib only; the link test lives in the sibling file _links.py
# (loaded below, shipped together with this file).

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path


def _load_links():
    """The sibling _links.py (link test, exclusive temporary file), loaded by file name."""
    spec = importlib.util.spec_from_file_location("_act_migration_links", Path(__file__).with_name("_links.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LINKS = _load_links()

CONFIG = "docs/ai/config.md"
BOM = b"\xef\xbb\xbf"
ROWS = [b"| `chat:...` | continue (evaluate questions, tasks and whiteboard) |"]
TABLE_HEAD = [b"| Key | Value |", b"| :--- | :--- |"]
_LINE_RE = re.compile(rb"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+")
_FENCE_RE = re.compile(rb"[ \t]*(`{3,}|~{3,})")
_MARK_RE = re.compile(rb"<!--\s*act:chat-shortcuts\s*-->")
_SEPARATOR_RE = re.compile(rb"\|[ \t:|-]*-[ \t:|-]*")


def _body(line: bytes) -> bytes:
    return line.rstrip(b"\r\n")


def _key(line: bytes) -> bytes | None:
    """Cell 1 of a table row (backticks and blanks stripped), None for a line that is no table row."""
    text = _body(line).strip()
    if not text.startswith(b"|") or not text.endswith(b"|") or len(text) < 2:
        return None
    return text[1:].split(b"|", 1)[0].strip().strip(b"`").strip()


def _ending(line: bytes) -> bytes:
    return line[len(_body(line)):]


def _read(root: Path) -> bytes | None:
    try:
        return (root / CONFIG).read_bytes()
    except OSError:
        return None


def _decide(data: bytes | None) -> tuple[bytes, str]:
    """(new bytes, reason). New bytes equal `data` and the reason says why when nothing is to be done; the reason
    is empty when rows were added."""
    if data is None:
        return b"", f"no {CONFIG} — nothing to add"
    bom = data.startswith(BOM)
    lines = _LINE_RE.findall(data[len(BOM):] if bom else data)
    marks: list[int] = []
    fence: bytes | None = None
    for n, line in enumerate(lines):
        text = _body(line)
        found = _FENCE_RE.match(text)
        if fence is not None:
            if found and found.group(1)[:1] == fence[:1] and len(found.group(1)) >= len(fence) \
                    and not text[found.end():].strip():
                fence = None
        elif found:
            fence = found.group(1)
        elif _MARK_RE.fullmatch(text.strip()):
            marks.append(n)
    if not marks:
        return data, f"no mark `<!-- act:chat-shortcuts -->` in {CONFIG} — nothing to add"
    if len(marks) > 1:
        return data, f"the mark `<!-- act:chat-shortcuts -->` is in {CONFIG} {len(marks)} times — nothing to add"
    start = marks[0]
    end = next((n for n in range(start + 1, len(lines)) if lines[n].startswith(b"## ")), len(lines))
    if any((_key(line) or b"").lower() == b"chat:..." for line in lines[start + 1:end]):
        return data, "the chat shortcuts section already has a `chat:...` row — nothing to add"
    eol = _ending(lines[start]) or next((_ending(line) for line in lines if _ending(line)), b"\n")
    sep = next((n for n in range(start + 1, end) if _body(lines[n]).strip().startswith(b"|")
                and _SEPARATOR_RE.fullmatch(_body(lines[n]).strip())), None)
    if sep is not None:
        at, new = sep, list(ROWS)
    else:
        at, new = start, [b"", *TABLE_HEAD, *ROWS]
    last_ends = bool(_ending(lines[at]))
    out = lines[:at] + [_body(lines[at]) + (_ending(lines[at]) or eol)]
    out += [row + eol for row in new]
    rest = lines[at + 1:]
    if sep is None and rest and _body(rest[0]).strip():
        out.append(eol)
    out += rest
    if not rest and not last_ends:
        out[-1] = _body(out[-1])
    return (BOM if bom else b"") + b"".join(out), ""


def _skipped(root: Path) -> str:
    """The description of a skipped file when `docs/ai/config.md` (or a folder on its way) is a link or junction,
    else "": nothing is written through a link."""
    problem = _LINKS.link_problem(root, root / CONFIG)
    if not problem:
        return ""
    return f"skipped: {problem} — nothing is written through it, {CONFIG} is left as it is"


def _describe(root: Path, data: bytes | None, applying: bool) -> str:
    new, reason = _decide(data)
    if reason:
        return reason
    skipped = _skipped(root)
    if skipped:
        return skipped
    return (f"{'added' if applying else 'would add'} the row `chat:...` to the chat shortcuts "
            f"section of {CONFIG}")


def plan(root: Path) -> str:
    """Describes what apply() would do, writes nothing."""
    return _describe(root, _read(root), False)


def apply(root: Path) -> tuple[str, list[str]]:
    """Adds the row. Returns (description, touched project-relative paths)."""
    data = _read(root)
    new, reason = _decide(data)
    if data is None or reason or new == data or _skipped(root):
        return _describe(root, data, True), []
    description = _describe(root, data, True)
    _LINKS.write_replace(root / CONFIG, new)
    return description, [CONFIG]


if __name__ == "__main__":
    project = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    print(plan(project))
