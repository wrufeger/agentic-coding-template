#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Creates the bridge GEMINI.md in a project that already lists `gemini` among its `tools` in docs/ai/config.md
#          but has no GEMINI.md. The template began to generate that file for Gemini CLI (like CLAUDE.md for Claude
#          Code); the update creates it by itself only when `gemini` newly joins `tools`, so a project that had `gemini`
#          before would never get it. What this does:
#            - `gemini` (or the older spelling `gemini-cli`) among the comma-separated `tools` and no GEMINI.md: the
#              file is written from .act/bridges/GEMINI.md (LF line endings) and its hash is entered into the key
#              `generated` of .act-lock.json, as init.py does it, so the session start can renew it while nobody has
#              edited it.
#            - A GEMINI.md that exists, whatever it holds or is (a project's own file, one an earlier run wrote, a link)
#              is never overwritten or changed; the description says that it was left alone. `gemini` not among the
#              tools, no docs/ai/config.md, no `tools` row, no .act/bridges/GEMINI.md or no .act-lock.json: nothing to
#              do, and the description says so. A second run finds the file and does nothing.
#            - An .act-lock.json that cannot be read (conflict marks, bytes that are not UTF-8, not a JSON object) or that
#              is a link: nothing is written and the run is refused with that reason (an exception), so update.py does not
#              record the migration as applied and runs it again once the lock is repaired. A path that is not safe to
#              write (a link or junction on the way) is left alone and named.
#          plan() only reads, never writes; it says "would create", apply() the same in the past tense. init records
#          every migration it ships as done for a new project, which gets the file through its own bridge step.
#
# Contract (.act/scripts/update.py step 8): plan(root) -> str, apply(root) -> (str, list[str]) of project-relative
# paths (posix separators) touched. Stdlib only; the link test lives in the sibling file _links.py (loaded below,
# shipped together with this file).

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path

CONFIG = "docs/ai/config.md"
LOCK = ".act-lock.json"
KEY = "generated"
TARGET = "GEMINI.md"
SOURCE = ".act/bridges/GEMINI.md"
TOOL = "gemini"
ALIASES = {"gemini-cli": "gemini"}


def _load_links():
    """The sibling _links.py (link test and safe writes), loaded by file name."""
    spec = importlib.util.spec_from_file_location("_act_migration_links", Path(__file__).with_name("_links.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LINKS = _load_links()


def _tools(root: Path) -> list[str] | None:
    """The normalized ids of the `tools` row of docs/ai/config.md (the last row wins); None when the file or the row is
    missing. The same reading as actlib.read_config: the first two cells of a table row."""
    try:
        text = (root / CONFIG).read_bytes().decode("utf-8", "replace").lstrip("﻿")
    except OSError:
        return None
    value = None
    for line in text.splitlines():
        stripped = line.strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            continue
        cells = stripped[1:-1].split("|")
        if len(cells) >= 2 and cells[0].strip().strip("`").strip() == "tools":
            value = cells[1]
    if value is None:
        return None
    ids = (part.strip().strip("`").strip().lower() for part in value.split(","))
    return sorted({ALIASES.get(name, name) for name in ids if name})


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _hash(data: bytes) -> str:
    """The hash actlib.generated_hash records: sha256 of the bytes with CRLF turned into LF (a file with a NUL byte as is)."""
    if b"\x00" not in data:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def _bytes(data: dict) -> bytes:
    """The same bytes actlib writes (indent 2, LF)."""
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _lock_refusal(root: Path) -> str:
    """Why an existing lock may not be written, "" when it may."""
    path = root / LOCK
    if _read_json(path) is None:
        return f"{LOCK} cannot be read (conflict marks, not UTF-8 or no JSON object)"
    return _LINKS.link_problem(root, path)


def _state(root: Path) -> tuple[str, str]:
    """(kind, text): kind is "none" (nothing to do), "left" (a GEMINI.md exists, left alone), "skip" (a path that is
    not safe to write) or "create"; text says why in the words of plan()."""
    tools = _tools(root)
    if tools is None:
        return "none", f"nothing to create: {CONFIG} has no `tools` row"
    if TOOL not in tools:
        return "none", f"nothing to create: `{TOOL}` is not among the tools"
    target = root / TARGET
    if os.path.lexists(target):
        recorded = (_read_json(root / LOCK) or {}).get(KEY)
        recorded = recorded.get(TARGET) if isinstance(recorded, dict) else None
        try:
            same = target.is_file() and not target.is_symlink() and recorded == _hash(target.read_bytes())
        except OSError:
            same = False
        if same:
            return "none", f"nothing to create: {TARGET} is there already"
        return "left", f"{TARGET} exists and is left alone (it is not overwritten)"
    source = root / SOURCE
    if not source.is_file():
        return "none", f"nothing to create: {SOURCE} is missing"
    if not (root / LOCK).is_file():
        return "none", f"nothing to create: there is no {LOCK}"
    reason = _LINKS.link_problem(root, target)
    if reason:
        return "skip", f"{TARGET} not created, left alone ({reason})"
    return "create", ""


def plan(root: Path) -> str:
    kind, text = _state(root)
    if kind != "create":
        return text
    refusal = _lock_refusal(root)
    if refusal:
        return f"would stop: {refusal}; repair it, then run the update again"
    return f"would create {TARGET} from {SOURCE} and enter its hash into {LOCK}"


def apply(root: Path) -> tuple[str, list[str]]:
    kind, text = _state(root)
    if kind != "create":
        return text, []
    refusal = _lock_refusal(root)
    if refusal:
        # not an ordinary return: update.py records a migration that returns as applied, and nothing was created
        raise RuntimeError(f"015-gemini-bridge: {refusal}; nothing was changed. Repair {LOCK}, then run the "
                           f"update again")
    data = (root / SOURCE).read_bytes().replace(b"\r\n", b"\n")
    target = root / TARGET
    if os.path.lexists(target):  # appeared since the check above: never overwritten
        return f"{TARGET} exists and is left alone (it is not overwritten)", []
    _LINKS.write_new(target, data)
    lock = _read_json(root / LOCK) or {}
    recorded = lock.get(KEY)
    recorded = dict(recorded) if isinstance(recorded, dict) else {}
    recorded[TARGET] = _hash(data)
    _LINKS.write_replace(root / LOCK, _bytes({**lock, KEY: dict(sorted(recorded.items()))}))
    return f"{TARGET} created from {SOURCE}, its hash entered into {LOCK}", [TARGET, LOCK]
