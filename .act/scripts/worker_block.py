#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: one test, shared by update.py and packages.py, for "a worker is running in this project".
#
# Why: a script that rewrites .act/, .claude/ or the skill bridges beside a running worker has its writes
# attributed to that worker by the hook check `protected-watch`, which puts the old files back before the script
# commits. So a run that writes stops before its first write while an entry under .act-local/worker-scopes/ counts
# as running. "Running" is decided by the hook's own `_entry_is_running` (not marked ended, younger than the time
# limit, not in the future), loaded from .act/hooks/checks/worker_scope_overlap.py the way worker_scopes.py loads
# its hook helpers; there is no second copy of the rule. The transcript look-up of the hook is not used: an entry
# of another session counts. There is no bypass switch.
#
# Use: `message = refusal(root, "update.py")`; None means go on, else print the text to stderr and exit non-zero.

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import actlib  # noqa: E402,F401  (the hook modules import it by this name)

_SCOPES_REL = ".act-local/worker-scopes"


def running_workers(root: Path) -> list[tuple[str, dict]]:
    """(entry id, entry) of every worker that counts as running in `root`, oldest first. Raises ImportError or
    OSError when the hook helpers cannot be loaded."""
    hooks_dir = root / ".act" / "hooks"
    if not hooks_dir.is_dir():
        raise ImportError(f"{hooks_dir} not found")
    hooks_path = str(hooks_dir)
    added = hooks_path not in sys.path
    if added:
        sys.path.insert(0, hooks_path)
    no_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True  # a refused run leaves .act/ as it was: no __pycache__ in the hooks
    try:
        from checks.worker_scope_overlap import _entry_time, _running_entries
    finally:
        sys.dont_write_bytecode = no_bytecode
        if added:
            sys.path.remove(hooks_path)
    found = _running_entries(root)
    found.sort(key=lambda item: (str(_entry_time(item[1]) or ""), item[0]))
    return found


def _has_entry_files(root: Path) -> bool:
    try:
        return any((root / _SCOPES_REL).glob("*.json"))
    except OSError:
        return True  # cannot be read: fail closed


def refusal(root: Path, script: str) -> Optional[str]:
    """None when no worker runs in `root`; else the refusal text (English): the reason, each running entry (id,
    role, start time) and the way out."""
    way_out = (
        "Wait for the running workers to finish, then start again. An entry left by a crashed session is released "
        "with `python .act/scripts/worker_scopes.py --free <id>`."
    )
    try:
        running = running_workers(root)
    except Exception as error:  # noqa: BLE001 - whatever stops the hook helpers loading is a refusal with its cause
        if not _has_entry_files(root):
            return None
        return (
            f"{script}: stopped before writing anything: worker entries exist under {_SCOPES_REL}/ and the hook "
            f"helpers that tell a running one cannot be loaded ({type(error).__name__}: {error}). {way_out}"
        )
    if not running:
        return None
    lines = [
        f"{script}: stopped before writing anything: a worker is running in this project, and the check "
        "protected-watch would take this run's writes to .claude/ and the skill bridges for that worker's and "
        "put the old files back, leaving .act/ new and the rest old. Running entries:"
    ]
    for entry_id, entry in running:
        role = entry.get("role")
        started = entry.get("ts")
        lines.append(
            f"  - id {entry_id}, role {role if isinstance(role, str) and role else '?'}, "
            f"started {started if isinstance(started, str) and started else '?'}"
        )
    lines.append(way_out)
    return "\n".join(lines)
