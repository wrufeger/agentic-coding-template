"""Observer: what this session is doing -- RUN, WAIT or IDLE -- for the status line (hooks/statusline.py).

Registered in dispatch.py's _OBSERVERS as ("status_activity", "observe"); dispatch.py also calls it itself where
an event never reaches the observers (the early exit of PostToolUse, the synchronous `UserPromptSubmit
--act-check` entry). It merges two keys into .act-local/session-state/<session_id>.json, next to `window` and `at`
(kept as they are): `status` ("RUN", "WAIT" or "IDLE") and `background` ({"tasks": [{"type", "id"}, ...],
"counts": {"<type>": <n>}}); never a command, description or name of a task.

  UserPromptSubmit (only the synchronous entry: the async one does not write, a late async run could set a wrong
  RUN after Stop), PreToolUse, PostToolUse, PostToolUseFailure -> RUN, background state kept
  Stop          -> WAIT when `background_tasks` is a non-empty list, IDLE when it is an empty list, `unknown`
                   (the line shows no status) when it is missing or not a list; background state from the payload;
                   an element that is not an object counts as one task of type `task`
  StopFailure, Interrupt -> a `background_tasks` list in the payload is used like Stop; else `unknown` when the
                   main session started background work since the last Stop (a PreToolUse with
                   `run_in_background: true`, or the tool Monitor; kept as the flag `bg_started`), else the last
                   known WAIT or IDLE (`settled`; none known: `unknown`)

A wrong IDLE is the dangerous error: where the state is not known, no status is shown.

A payload with `agent_id` (a sub-agent's own call or event) changes nothing. The file is written only when the
status or the background state changes. `status-activity: off` in docs/ai/config.md writes nothing. The common
case (status already RUN, event says RUN) needs only the standard library: one small file read. Never blocks,
never writes to stderr, swallows every error of its own.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

__all__ = ["observe", "observe_prompt"]

_RUN_EVENTS = frozenset({"PreToolUse", "PostToolUse", "PostToolUseFailure"})
_KEPT_EVENTS = frozenset({"StopFailure", "Interrupt"})
_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")
_MAX_TASKS = 50
_MAX_TEXT = 80


def _text(value: object) -> str:
    return str(value)[:_MAX_TEXT] if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def _background(tasks: object) -> dict:
    """The stored form of a `background_tasks` list: only `type` and `id` of each task and the count per type."""
    kept: list[dict] = []
    counts: dict[str, int] = {}
    for task in tasks if isinstance(tasks, list) else ():
        if len(kept) >= _MAX_TASKS:
            continue
        kind = (_text(task.get("type")) if isinstance(task, dict) else "") or "task"
        kept.append({"type": kind, "id": _text(task.get("id")) if isinstance(task, dict) else ""})
        counts[kind] = counts.get(kind, 0) + 1
    return {"tasks": kept, "counts": counts}


def _read(path: Path) -> dict:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        return {}


def _started_background(payload: dict) -> bool:
    if payload.get("tool_name") == "Monitor":
        return True
    tool_input = payload.get("tool_input")
    return isinstance(tool_input, dict) and tool_input.get("run_in_background") is True


def _project_root() -> Optional[Path]:
    """The project whose dispatcher runs this hook, as it was started: dispatch.py (or start.py, which imports it)
    two levels up, no link resolved, like the dispatcher's own queue folder. Never from this file's path: dispatch.py
    imports this module through the resolved hooks folder, so a linked .act would put the file beside the link
    target. None when no dispatcher runs: nothing is written."""
    main_file = getattr(sys.modules.get("__main__"), "__file__", None)
    if not isinstance(main_file, str):
        return None
    script = Path(os.path.abspath(main_file))
    if script.name not in ("dispatch.py", "start.py") or script.parent.name != "hooks" or script.parent.parent.name != ".act":
        return None
    return script.parents[2]


def _record(event: str, payload: dict, root: Optional[Path] = None) -> None:
    if event in _RUN_EVENTS or event == "UserPromptSubmit":
        kind = "run"
    elif event == "Stop":
        kind = "stop"
    elif event in _KEPT_EVENTS:
        kind = "kept"
    else:
        return  # an unrelated event reads nothing
    if payload.get("agent_id"):
        return
    session_id = payload.get("session_id")
    if not isinstance(session_id, str) or _ID_RE.fullmatch(session_id) is None:
        return
    if root is None:
        root = _project_root()
        if root is None:
            return
    path = root / ".act-local" / "session-state" / f"{session_id}.json"
    existing = _read(path)
    old_background = existing.get("background") if isinstance(existing.get("background"), dict) else None
    settled = existing.get("settled") if existing.get("settled") in ("WAIT", "IDLE") else None
    started = existing.get("bg_started") is True
    if kind == "run":
        status, background = "RUN", old_background
        if event == "PreToolUse" and _started_background(payload):
            started = True
    elif kind == "stop" or isinstance(payload.get("background_tasks"), list):
        tasks = payload.get("background_tasks")
        if isinstance(tasks, list):
            background = _background(tasks)
            status = "WAIT" if background["tasks"] else "IDLE"
        else:
            background, status = _background(None), "unknown"
        settled = status if status != "unknown" else None
        started = False
    else:  # Interrupt / StopFailure without a list
        background = old_background
        status = "unknown" if started or settled is None else settled
    wanted: dict = {"status": status}
    if settled is not None:
        wanted["settled"] = settled
    if started:
        wanted["bg_started"] = True
    if background is not None:
        wanted["background"] = background
    managed = ("status", "settled", "bg_started", "background")
    if all(existing.get(key) == wanted.get(key) for key in managed if key in wanted or key in existing):
        return  # nothing changed: the common case writes nothing
    scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.append(scripts_dir)  # the early exits of dispatch.py run before it sets this up
    import actlib
    import context_size
    from .state_files import write_json_atomic
    if actlib.read_config(root).get("status-activity", "on").strip().strip("`").lower() == "off":
        return
    if not context_size.valid_session_id(session_id) or not actlib.local_write_ok(root, path):
        return
    merged = {key: value for key, value in existing.items() if key not in ("settled", "bg_started")}
    merged.update(wanted)
    write_json_atomic(path, merged, prefix=".session-", sort_keys=True)


def observe(event: str, payload: dict) -> None:
    # UserPromptSubmit is left to observe_prompt(): only the synchronous hook entry may set RUN.
    if event == "UserPromptSubmit":
        return
    try:
        _record(event, payload)
    except Exception:  # noqa: BLE001 -- an observer never blocks and never speaks
        return


def observe_prompt(payload: dict, root: Optional[Path] = None) -> None:
    """The synchronous `UserPromptSubmit --act-check` entry: RUN."""
    try:
        _record("UserPromptSubmit", payload, root)
    except Exception:  # noqa: BLE001
        return
