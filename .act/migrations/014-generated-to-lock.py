#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Moves the hashes of the generated files from the local .act-local/cache.json into the versioned
#          .act-lock.json, so a second machine knows which bridge files are stale.
#          What this does: the files are CLAUDE.md, AGENTS.md, docs/ai/local/rules.md, the Copilot hooks file ...; the
#          hashes move from the key `generated` of .act-local/cache.json, a file of this checkout only, into the key
#          `generated` of .act-lock.json. Why: in a fresh clone or on a second machine the
#          hashes were missing, so a stale bridge nobody had touched counted as edited by the owner and was never
#          renewed. Details:
#            - A lock without the key `generated` takes the whole old map, written with its keys sorted, LF line
#              endings, every other key of the lock as it was. A lock that already has the key gets nothing: its
#              map is the record, and paths only the old map holds may be stale (a removed bridge, an old file).
#            - The key `generated` is then taken out of .act-local/cache.json; every other key stays (the file is
#              rewritten with the same format actlib writes).
#          Nothing to do (and the text says so): no .act-local/cache.json, one that cannot be read, or one without
#          the key; no .act-lock.json. A second run finds nothing. An .act-lock.json that cannot be read (conflict
#          marks, bytes that are not UTF-8, not a JSON object) or that is a link: nothing is changed and the run is
#          refused with that reason (an exception), so update.py does not record the migration as applied and runs
#          it again once the lock is repaired. Files that are not safe to write (a link or junction on the way) are
#          left alone and named. plan() only reads, never writes; it says "would move", apply() the same in the past
#          tense. init records every migration it ships as done for a new project, whose hashes are written into
#          the lock from the start.
#          Why a migration and not only the move actlib.write_generated makes on its first write: update.py lists a
#          migration in its plan, and a project that never writes a hash would otherwise keep the old map for good.
#          The earlier migration that moves the rule file reads and writes the old place and runs before this one.
#
# Contract (.act/scripts/update.py step 8): plan(root) -> str, apply(root) -> (str, list[str]) of
# project-relative paths (posix separators) touched. Stdlib only; the link test lives in the sibling file _links.py
# (loaded below, shipped together with this file).

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

CACHE = ".act-local/cache.json"
LOCK = ".act-lock.json"
KEY = "generated"


def _load_links():
    """The sibling _links.py (link test and safe writes), loaded by file name."""
    spec = importlib.util.spec_from_file_location("_act_migration_links", Path(__file__).with_name("_links.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LINKS = _load_links()


def _read_json(path: Path) -> dict | None:
    """The JSON object in `path` (a UTF-8 BOM accepted, as actlib does), None when it is missing, cannot be read or
    is no object."""
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _map(data: dict | None) -> dict[str, str]:
    raw = (data or {}).get(KEY)
    if not isinstance(raw, dict):
        return {}
    return {str(path): value for path, value in raw.items() if isinstance(value, str)}


def _bytes(data: dict) -> bytes:
    """The same bytes actlib writes (indent 2, LF)."""
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _lock_refusal(root: Path) -> str:
    """Why an existing lock may not be written, "" when it may (or when there is none)."""
    path = root / LOCK
    if not path.is_file():
        return ""
    if _read_json(path) is None:
        return f"{LOCK} cannot be read (conflict marks, not UTF-8 or no JSON object)"
    return _LINKS.link_problem(root, path)


def plan(root: Path) -> str:
    cache = _read_json(root / CACHE)
    if cache is None or KEY not in cache:
        return f"nothing to move: {CACHE} holds no `{KEY}` map"
    if not (root / LOCK).is_file():
        return f"nothing to move: there is no {LOCK}"
    refusal = _lock_refusal(root)
    if refusal:
        return f"would stop: {refusal}; repair it, then run the update again"
    lock = _read_json(root / LOCK) or {}
    if KEY in lock:
        return (f"{LOCK} already holds `{KEY}`: nothing is copied, `{KEY}` would be taken out of {CACHE}")
    return f"would move {len(_map(cache))} generated hash(es) from {CACHE} into {LOCK} and take `{KEY}` out of {CACHE}"


def apply(root: Path) -> tuple[str, list[str]]:
    cache = _read_json(root / CACHE)
    if cache is None or KEY not in cache:
        return f"nothing to move: {CACHE} holds no `{KEY}` map", []
    lock_path = root / LOCK
    if not lock_path.is_file():
        return f"nothing to move: there is no {LOCK}", []
    refusal = _lock_refusal(root)
    if refusal:
        # not an ordinary return: update.py records a migration that returns as applied, and nothing was moved
        raise RuntimeError(f"014-generated-to-lock: {refusal}; nothing was changed. Repair {LOCK}, then run the "
                           f"update again")
    lock = _read_json(lock_path) or {}
    touched: list[str] = []
    done: list[str] = []
    moved = dict(sorted(_map(cache).items()))
    if KEY not in lock and moved:
        _LINKS.write_replace(lock_path, _bytes({**lock, KEY: moved}))
        touched.append(LOCK)
        done.append(f"{len(moved)} generated hash(es) moved into {LOCK}")
    # the lock holds the map now: the old copy goes (a crash between the two writes leaves both, the next run finishes)
    reason = _LINKS.link_problem(root, root / CACHE)
    if reason:
        done.append(f"`{KEY}` not taken out of {CACHE} ({reason}); the lock's map is used where it has one")
    else:
        rest = {name: value for name, value in cache.items() if name != KEY}
        _LINKS.write_replace(root / CACHE, _bytes(rest))
        done.append(f"`{KEY}` taken out of {CACHE}")
    return "; ".join(done), touched
