"""Observer: a message that is only a chat shortcut of docs/ai/config.md brings its text along.

Listed in dispatch.py's _OBSERVERS as ("chat_shortcut", "observe"); for UserPromptSubmit it is called from the
synchronous `UserPromptSubmit --act-check` invocation (_PROMPT_HINT_OBSERVERS), so the text arrives with the
message it is about, whenever it is sent: before the session start line was read, after /clear or after a
compaction. When the whole message (stripped, letter case folded) equals a `chat:<shortcut>` row, one
hookSpecificOutput.additionalContext JSON object carries `[act] chat shortcut: <shortcut> = <text>`
(dispatch.py merges it with the output of the other prompt hints). U+2026 counts as `...` when `...` is a
shortcut; on a collision after folding the first row wins; the text is cut at 2000 characters. Nothing for a
harness message, a worker's own payload, a longer message or a missing config.md. No subprocess, no network;
silent on any error, never blocks.
"""
from __future__ import annotations

import json

import actlib

from .common import _is_harness_message
from .session_context import _chat_shortcut_map

__all__ = ["observe"]

_TEXT_LIMIT = 2000


def _fold(value: str) -> str:
    folded = value.strip()
    return "..." if folded == "\u2026" else folded.casefold()  # U+2026 alone stands for `...`


def observe(event: str, payload: dict) -> None:
    if event != "UserPromptSubmit" or payload.get("agent_id"):
        return
    try:
        prompt = payload.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or _is_harness_message(prompt):
            return
        wanted = _fold(prompt)
        found: tuple[str, str] | None = None
        for short, text in _chat_shortcut_map(actlib.read_config(actlib.repo_root())):
            if _fold(short) == wanted:
                found = (short, text)
                break  # the first row wins
        if found is None:
            return
        line = f"[act] chat shortcut: {found[0]} = {found[1][:_TEXT_LIMIT]}"
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": line}}))
    except Exception:  # noqa: BLE001 — an observer never blocks
        return
