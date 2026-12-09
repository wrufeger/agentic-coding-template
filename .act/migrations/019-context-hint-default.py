#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Moves the default of the setting `context-hint` (the session length at which the status line and the
#          context hint advise a fresh session) from 180000 to 250000 in a project that still has the old default.
#          What this does:
#            - In docs/ai/config.md it looks for the table row of `context-hint` (a row inside a fenced code block
#              is an example, not a setting) and changes its value only when that value is exactly `180000`; any
#              other value (`200000`, `off`, ...) stays, and so does a project without that row.
#            - Every other line of the file stays as it is; the line ending of each line and the encoding (UTF-8,
#              with or without a byte order mark) stay too. A file that is not UTF-8 is not touched.
#            - A symbolic link or a Windows junction at the file or on the way to it is never written through: the
#              migration says so and leaves the file.
#          A second run changes nothing (the value is 250000 by then). plan() only reads, never writes.
#
# Contract (.act/scripts/update.py step 8): plan(root) -> str, apply(root) -> (str, list[str]) of
# project-relative paths (posix separators) touched. Stdlib only. The link test and the safe write live in the
# sibling file _links.py (loaded below, shipped together with this file).

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType
from typing import Optional


def _load_links() -> ModuleType:
    """The sibling _links.py (link test, exclusive temporary file), loaded by file name."""
    spec = importlib.util.spec_from_file_location("_act_migration_links", Path(__file__).with_name("_links.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LINKS = _load_links()

CONFIG = "docs/ai/config.md"
OLD, NEW = "180000", "250000"
_LINE_RE = re.compile(r"[^\n]*\n|[^\n]+")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_ROW_RE = re.compile(r"^(\|[ \t]*`context-hint`[ \t]*\|[ \t]*)" + OLD + r"([ \t]*\|[ \t]*)$")


def _change(data: bytes) -> Optional[bytes]:
    """`data` with the value of the `context-hint` row changed, or None when nothing is to change (no such row, another
    value, only rows inside fences, or not UTF-8)."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    lines = _LINE_RE.findall(text)
    fence: Optional[tuple[str, int]] = None
    changed = False
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        eol = line[len(body):]
        marker = _FENCE_RE.match(body.lstrip("\ufeff"))
        if fence is not None:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= fence[1] and not marker.group(2).strip():
                fence = None
            continue
        if marker and not (marker.group(1)[0] == "`" and "`" in marker.group(2)):
            fence = (marker.group(1)[0], len(marker.group(1)))
            continue
        row = _ROW_RE.match(body)
        if row:
            lines[index] = f"{row.group(1)}{NEW}{row.group(2)}{eol}"
            changed = True
    return "".join(lines).encode("utf-8") if changed else None


def _scan(root: Path) -> tuple[Optional[bytes], str]:
    """(the new bytes or None, a note about a file left alone)."""
    path = root / CONFIG
    if not path.is_file() and not path.is_symlink():
        return None, ""
    problem = _LINKS.LinkCheck(root).problem(path)
    if problem:
        return None, f"{CONFIG} left as it is ({problem})"
    try:
        return _change(path.read_bytes()), ""
    except OSError as exc:
        return None, f"{CONFIG} left as it is ({exc.__class__.__name__}: {exc})"


def _describe(new: Optional[bytes], note: str, future: bool) -> str:
    if note:
        return note
    if new is None:
        return f"no `context-hint` row with the value {OLD} in {CONFIG} — nothing to do"
    verb = "would change" if future else "changed"
    return f"{verb} `context-hint` in {CONFIG} from {OLD} to {NEW} (the new default)"


def plan(root: Path) -> str:
    """Describes what apply() would do, writes nothing."""
    new, note = _scan(root)
    return _describe(new, note, True)


def apply(root: Path) -> tuple[str, list[str]]:
    """Changes the value as described above. Returns (description, touched project-relative paths)."""
    new, note = _scan(root)
    touched: list[str] = []
    if new is not None:
        _LINKS.write_replace(root / CONFIG, new)
        touched.append(CONFIG)
    return _describe(new, note, False), touched
