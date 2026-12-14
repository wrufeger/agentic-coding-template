#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Gives an existing project the recurring task `act-security` (every 90 days, the whole-project security
#          check). A new project gets the row from init.py (recurring.py DEFAULTS); a project whose
#          docs/ai/recurring.md was made before the row existed does not have it. What this does:
#            - docs/ai/recurring.md missing: nothing, on purpose: migration 016 creates it once from the defaults (which
#              hold the row), and a file the owner deleted stays deleted.
#            - A row `act-security` is already there: nothing, whatever its interval or dates.
#            - Otherwise the row is appended the way `recurring.py add act-security 90` does it: first due today
#              plus 90 days, last run `-`, the line endings of the file kept, every other line untouched.
#            - A file recurring.py cannot read (no table, a bad row, not UTF-8) is left as it is: plan() and apply()
#              name the problem, nothing is written, nothing is raised.
#            - A symbolic link or junction at the path, or on the way to it, is never written through ("skipped:
#              ... is a link or junction"). If .act/scripts/recurring.py is missing or does not load, nothing is done.
#          Re-running apply() changes nothing (the row exists by then). plan() only reads, never writes.
#
# Contract (.act/scripts/update.py step 8): plan(root) -> str, apply(root) -> (str, list[str]) of
# project-relative paths (posix separators) touched. Stdlib only. The link test lives in the sibling file
# _links.py (loaded below, shipped together with this file).

from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path

TASK = "act-security"
DAYS = 90
TARGET = "docs/ai/recurring.md"
SOURCE = ".act/scripts/recurring.py"


def _load_links():
    """The sibling _links.py (link test), loaded by file name."""
    spec = importlib.util.spec_from_file_location("_act_migration_links", Path(__file__).with_name("_links.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LINKS = _load_links()


def _load_source(root: Path):
    """The project's .act/scripts/recurring.py, loaded by path; None when it is missing or does not load."""
    path = root / SOURCE
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("_act_migration_recurring", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception:  # noqa: BLE001 - a script that does not load only means nothing is added
        return None
    return module if hasattr(module, "add_task") and hasattr(module, "read") else None


def _state(root: Path) -> tuple[str, str]:
    """(state, detail): "linked", "missing", "no-source", "present", "broken" (detail names the problem) or "add"."""
    problem = _LINKS.link_problem(root, root / TARGET)
    if problem:
        return "linked", problem
    if not (root / TARGET).exists():
        return "missing", ""
    module = _load_source(root)
    if module is None:
        return "no-source", ""
    try:
        found = module.read(root)
    except module.RecurringError as exc:
        return "broken", str(exc)
    if found is None:
        return "missing", ""
    if any(row.task == TASK for row in found[1]):
        return "present", ""
    return "add", ""


def plan(root: Path) -> str:
    """Describes what apply() would do, writes nothing."""
    state, detail = _state(root)
    if state == "linked":
        return f"skipped: {detail} — nothing is written through it, {TARGET} is left as it is"
    if state == "missing":
        return f"{TARGET} does not exist — nothing to do (the migration for the recurring file creates it with the row)"
    if state == "no-source":
        return f"{SOURCE} is missing or unusable — nothing to do"
    if state == "broken":
        return f"skipped: {TARGET} cannot be used ({detail}) — left as it is, add the row `{TASK}` by hand once it is fixed"
    if state == "present":
        return f"{TARGET} already lists {TASK} — nothing to do"
    return f"would add the row {TASK} (every {DAYS} days, first due {DAYS} days from today) to {TARGET}"


def apply(root: Path) -> tuple[str, list[str]]:
    """Adds the row as described above. Returns (description, touched project-relative paths)."""
    state, _detail = _state(root)
    if state != "add":
        return plan(root), []
    module = _load_source(root)
    try:
        message = module.add_task(root, TASK, DAYS, date.today())
    except module.RecurringError as exc:
        return f"skipped: {TARGET} could not be changed ({exc})", []
    except OSError as exc:
        return f"skipped: {TARGET} could not be changed ({exc.__class__.__name__}: {exc})", []
    return f"{TARGET}: {message}", [TARGET]
