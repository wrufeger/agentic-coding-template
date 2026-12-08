#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Marks the open todos that the assistant does itself as its own work, so the board lists them apart
#          and no longer counts them as waiting for you. A todo of the settings check (`*-config-scaffold.md`) or
#          of the scaffold translation (`*-translate-scaffold.md`) written by an older template carries no
#          `by:` header line; the newer ones carry `by: assistant`. What this does:
#            - In docs/ai/inbox/ (that folder only, no subfolder) it looks at each file whose name ends in
#              `-config-scaffold.md` or `-translate-scaffold.md`.
#            - A file is changed only when its header (the lines between the two `---` lines at the top) says
#              `status: open`, has no `kind:` line or `kind: todo`, and has no `by:` line yet. The line
#              `by: assistant` is then inserted after the `for:` line, without one after the `kind:` line,
#              and without that after the `id:` line.
#            - Every other file, and every other line of a changed file, stays as it is; the line ending of the
#              file and its encoding (UTF-8, with or without a byte order mark) stay too.
#            - A symbolic link or a Windows junction at the file or on the way to it is never written through:
#              the migration says so and leaves that file.
#          A second run changes nothing (the `by:` line is there by then). plan() only reads, never writes.
#
# Contract (.act/scripts/update.py step 8): plan(root) -> str, apply(root) -> (str, list[str]) of
# project-relative paths (posix separators) touched. Stdlib only, apart from the file-name ending of the
# translation todo, which is read from `actlib` (.act/scripts/). The link test and the safe write live in the
# sibling file _links.py (loaded below, shipped together with this file).

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Optional


def _load_links():
    """The sibling _links.py (link test, exclusive temporary file), loaded by file name."""
    spec = importlib.util.spec_from_file_location("_act_migration_links", Path(__file__).with_name("_links.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LINKS = _load_links()

INBOX = "docs/ai/inbox"
BY_LINE = "by: assistant"
CONFIG_SCAFFOLD_SUFFIX = "-config-scaffold.md"  # the settings check files its todo under this ending (no constant)
_FIELD_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):[ \t]*(.*?)[ \t]*$")
_LINE_RE = re.compile(r"[^\n]*\n|[^\n]+")


def _suffixes(root: Path) -> Optional[tuple[str, str]]:
    """The two file-name endings; None when `actlib` of the project cannot be loaded (nothing is then changed)."""
    scripts = str(root / ".act" / "scripts")
    try:
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import actlib
        return CONFIG_SCAFFOLD_SUFFIX, str(actlib.TRANSLATE_NOTE_SUFFIX)
    except (ImportError, AttributeError):
        return None


def _insert_by(data: bytes) -> Optional[bytes]:
    """`data` with the line `by: assistant` inserted into the header, or None when the file is not to be changed:
    no header in `---` lines, not an open todo, a `by:` line there already, or not UTF-8."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    lines = _LINE_RE.findall(text[len(bom):])
    if not lines or lines[0].rstrip() != "---":
        return None
    closing = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
    if closing is None:
        return None
    fields: dict[str, tuple[int, str]] = {}  # key -> (line index, value) of the first line with that key
    for index in range(1, closing):
        stripped = lines[index].rstrip("\r\n")
        if not stripped.strip():
            continue
        match = _FIELD_RE.match(stripped)
        if match is None:
            return None  # not a header: a line that is no field
        fields.setdefault(match.group(1).lower(), (index, match.group(2)))
    if "by" in fields or fields.get("status", (0, ""))[1].lower() != "open":
        return None
    if "kind" in fields and fields["kind"][1].lower() != "todo":
        return None
    for anchor in ("for", "kind", "id"):
        if anchor in fields:
            position = fields[anchor][0]
            break
    else:
        position = 0  # nothing to follow: directly below the opening `---`
    newline = "\r\n" if lines[position].endswith("\r\n") else "\n"
    lines.insert(position + 1, BY_LINE + newline)
    return (bom + "".join(lines)).encode("utf-8")


def _candidates(root: Path, suffixes: tuple[str, str]) -> list[Path]:
    inbox = root / INBOX
    if not inbox.is_dir():
        return []
    return sorted(path for path in inbox.iterdir() if path.name.endswith(suffixes) and path.is_file())


def _scan(root: Path) -> tuple[list[tuple[Path, bytes]], list[str]]:
    """(the files to change with their new bytes, the files left alone because of a link, with the reason)."""
    suffixes = _suffixes(root)
    if suffixes is None:
        return [], []
    changes: list[tuple[Path, bytes]] = []
    skipped: list[str] = []
    check = _LINKS.LinkCheck(root)
    for path in _candidates(root, suffixes):
        problem = check.problem(path)
        rel = path.relative_to(root).as_posix()
        if problem:
            skipped.append(f"{rel} left as it is ({problem})")
            continue
        try:
            new = _insert_by(path.read_bytes())
        except OSError as exc:
            skipped.append(f"{rel} left as it is ({exc.__class__.__name__}: {exc})")
            continue
        if new is not None:
            changes.append((path, new))
    return changes, skipped


def _describe(root: Path, changes: list[tuple[Path, bytes]], skipped: list[str], future: bool) -> str:
    if not changes and not skipped:
        return f"no open todo of the settings check or the scaffold translation in {INBOX}/ lacks `{BY_LINE}` — nothing to do"
    verb = "would add" if future else "added"
    parts = [f"{verb} `{BY_LINE}` to {path.relative_to(root).as_posix()} (an open todo the assistant does itself)"
             for path, _new in changes]
    return "; ".join([*parts, *skipped])


def plan(root: Path) -> str:
    """Describes what apply() would do, writes nothing."""
    changes, skipped = _scan(root)
    return _describe(root, changes, skipped, True)


def apply(root: Path) -> tuple[str, list[str]]:
    """Adds the line as described above. Returns (description, touched project-relative paths)."""
    changes, skipped = _scan(root)
    touched: list[str] = []
    for path, new in changes:
        _LINKS.write_replace(path, new)
        touched.append(path.relative_to(root).as_posix())
    return _describe(root, changes, skipped, False), touched
