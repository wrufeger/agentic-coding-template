"""Observer: a one-time note per threshold step to suggest /clear at the next task boundary.

Listed in dispatch.py's _OBSERVERS as ("context_hint", "observe"); for UserPromptSubmit it is called from the
synchronous `UserPromptSubmit --act-check` invocation (so the hint comes with the prompt it is about, never with
the next one in another session), only for a prompt that goes on to the model. On UserPromptSubmit only, it
reads the context size of the session's last model call from the transcript (hook payloads carry no
token counts, but every one carries `transcript_path`), compares step = tokens // threshold with the step
already noted for this session and, when higher, prints one hookSpecificOutput.additionalContext JSON
object (dispatch.py merges it with tips' output for the same prompt). The noted step per
session lives in .act-local/context-hint.json. Threshold: `context-hint` in docs/ai/config.md (`off`
disables), capped at 80 % of the session's context window when the status line has recorded it. Silent on any error, never blocks.

Also listed in _POST_TOOL_USE_NOTES as note_worker_start_context: right after the main session starts a worker
(PostToolUse of Agent/Task, no `agent_id`), one line when the context is at or past the same limit — on every such
start, not once per step, since inside one long turn no prompt carries the hint. Same size source and limit as
observe(); silent on any error, on `context-hint: off` and for a worker's own call. Never blocks.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import actlib

from .common import _is_harness_message
from .state_files import write_json_atomic

__all__ = ["observe", "note_worker_start_context"]

_MAX_SESSIONS = 50
_MAX_AGE_SECONDS = 14 * 24 * 3600


def _state_path(root: Path) -> Path:
    return root / ".act-local" / "context-hint.json"


def _read_state(root: Path) -> dict:
    try:
        data = json.loads(_state_path(root).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"version": 1, "sessions": {}}
    sessions = data.get("sessions") if isinstance(data, dict) else None
    return {"version": 1, "sessions": sessions if isinstance(sessions, dict) else {}}


def _prune(sessions: dict) -> dict:
    now = time.time()
    kept = {key: value for key, value in sessions.items()
            if isinstance(value, dict) and isinstance(value.get("step"), int)
            and now - float(value.get("at", now)) < _MAX_AGE_SECONDS}
    newest = sorted(kept.items(), key=lambda item: float(item[1].get("at", 0)), reverse=True)[:_MAX_SESSIONS]
    return dict(newest)


def _write_state(root: Path, state: dict) -> bool:
    """Save the noted steps; False when `.act-local` is a link or leaves the project, so nothing was written."""
    path = _state_path(root)
    if not actlib.local_write_ok(root, path):
        return False  # nothing is written through it
    write_json_atomic(path, state, prefix=".context-hint-", sort_keys=True)
    return True


def note_worker_start_context(payload: dict) -> str | None:
    """PostToolUse note: the main session started a worker (Agent/Task) with its context at or past the limit. A
    background worker's start fires PostToolUse at once, a foreground worker's only after it ended. Fires on every
    such start (no step state), never for a worker's own call nor for a failed start (PostToolUseFailure, which
    shares the note list). None on any error."""
    try:
        if payload.get("agent_id") or payload.get("tool_name") not in ("Agent", "Task"):
            return None
        if payload.get("hook_event_name") == "PostToolUseFailure":
            return None
        session_id = payload.get("session_id")
        transcript = payload.get("transcript_path")
        if not isinstance(session_id, str) or not session_id or not isinstance(transcript, str) or not transcript:
            return None
        import context_size
        root = actlib.repo_root()
        configured = context_size.hint_threshold(root)
        threshold = context_size.session_limit(root, session_id)
        if threshold is None or configured is None:
            return None
        tokens = context_size.last_context_tokens(Path(transcript))
        if tokens is None or tokens < threshold:
            return None
        hint_text = (f"context-hint {configured}" if threshold == configured else
                     f"context-hint {configured}, capped to {threshold} by the context window")
        return (f"[act] worker started at context ~{round(tokens / 1000)}k tokens ({hint_text}): from context-hint "
                "on, no worker starts for a new topic (R-work-handover); workers for the running task (next step, "
                "rework, review) and a higher limit the human named are fine; then the task boundary.")
    except Exception:  # noqa: BLE001 — a note never blocks
        return None


def observe(event: str, payload: dict) -> None:
    if event != "UserPromptSubmit" or payload.get("agent_id"):
        return
    try:
        if _is_harness_message(payload.get("prompt")):
            return
        session_id = payload.get("session_id")
        transcript = payload.get("transcript_path")
        if not isinstance(session_id, str) or not session_id or not isinstance(transcript, str) or not transcript:
            return
        import context_size
        root = actlib.repo_root()
        configured = context_size.hint_threshold(root)
        threshold = context_size.session_limit(root, session_id)  # context-hint capped at 80 % of the session's window
        if threshold is None or configured is None:
            return
        tokens = context_size.last_context_tokens(Path(transcript))
        if tokens is None:
            return
        step = tokens // threshold
        state = _read_state(root)
        entry = state["sessions"].get(session_id)
        noted = entry.get("step", 0) if isinstance(entry, dict) else 0  # a malformed entry counts as empty
        if step < 1 or not isinstance(noted, int) or step <= noted:
            return
        state["sessions"][session_id] = {"step": step, "at": time.time()}
        state["sessions"] = _prune(state["sessions"])
        saved = _write_state(root, state)
        hint_text = (f"context-hint {configured}" if threshold == configured else
                     f"context-hint {configured}, capped to {threshold} by the context window")
        line = (f"[act] context ~{round(tokens / 1000)}k tokens ({hint_text}): at the next task "
                "boundary — task done and committed, no worker running, nothing left only in chat — run "
                "python .act/scripts/handover.py, fix what it finds and leave each open task's state line, "
                "then say \"now /clear\" in the closing line "
                "and name the current size there as \"ctx <n>k\" (python .act/scripts/context_size.py); a bare \"continue\" picks up after it "
                "(R-work-handover)."
                + ("" if saved else " (State not saved: .act-local is a link or leaves the project, so this note repeats on every prompt.)"))
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": line}}))
    except Exception:  # noqa: BLE001 — an observer never blocks
        return
