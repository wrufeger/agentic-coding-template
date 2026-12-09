#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Context size of the running Claude Code session, for the status line ("ctx 127k/250k": size
#          and `context-hint` limit; "ctx 127k/250k(1M)" when the model's window is larger than the limit,
#          "ctx 127k/160k" when the limit is capped at 80 % of a 200k window) and for the one-time /clear hint (checks/context_hint.py). Every model call of the main
#          session is recorded in its transcript (~/.claude/projects/<project>/<session>.jsonl;
#          ~ is %USERPROFILE% on Windows) with `usage`: fresh input, cache creation and cache read
#          together are the context that call sent along. The last such call of the main session
#          (sub-agent entries are marked `isSidechain` and skipped) shows how large the context is
#          right now. The status line also gets the same numbers on stdin as
#          `context_window.current_usage`, which is the cheaper source and wins; the transcript is the
#          status line's source only for an older Claude Code without `context_window` on stdin.
#
# Usage:
#   python .act/scripts/context_size.py                  # own transcript (CLAUDE_CODE_SESSION_ID), else the newest of the project
#   python .act/scripts/context_size.py --transcript P   # a specific transcript
#   python .act/scripts/context_size.py --report [--json] # whole session: base load, cache hit rate, cache breaks
#   python .act/scripts/context_size.py --suggest-hint   # min(250000, 80 % of the window) rounded down to 1000, else exit 1
#   As a module: tokens_from_status(), last_context_tokens(), status_segment(), hint_threshold(),
#   effective_limit(), session windows (read_session_window(), newest_session_window()).
#
# The effective limit is min(`context-hint`, 80 % of the model's context window), never higher than `context-hint`.
# The window comes from the status line's stdin (`context_window.context_window_size`, Copilot's
# `displayed_context_limit`); the status line writes it per session to .act-local/session-state/<session id>.json,
# where this script (run without a status line), the /clear hint and the session start read it back.
#
# Read-only; the status line reads only the tail of a transcript, --report streams the whole file line by
# line; a bad line never raises. Stdlib only. The report's method (hit rate, cache breaks, base load from
# the transcript's usage fields) is modelled on claude-context-optimizer (MIT).

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator, Optional

DEFAULT_THRESHOLD = 250_000
_TAIL_SIZES = (256_000, 1_000_000, 4_000_000)  # grow only when the smaller tail holds no main-session call
_RECENT_SECONDS = 600  # a second transcript this fresh means a parallel session
_USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def _sum_usage(usage: object) -> Optional[int]:
    """Context of one call: input + cache creation + cache read; None when `usage` is no usable dict."""
    if not isinstance(usage, dict):
        return None
    total = 0
    for key in _USAGE_KEYS:
        value = usage.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            value = 0
        total += int(value)
    return total


_LIVE_FIELD = "current_context_tokens"  # Copilot: the live context size
_LIMIT_FIELDS = ("displayed_context_limit", "context_window_size")  # the model's context window
# Only these mark Copilot; `context_window_size`, `used_percentage` and `total_*` are Claude Code's own fields too
# (the window is read for both).
_COPILOT_FIELDS = (_LIVE_FIELD, "current_context_used_percentage", "displayed_context_limit")
_COMPACT_FRACTION = 0.8  # the tool compacts the context itself at about 80 % of its window; the limit never passes it


def _number(value: object) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return int(value)


def tokens_from_status(payload: dict) -> Optional[int]:
    """Context tokens from the status line's stdin JSON: `context_window.current_context_tokens` (Copilot)
    first; `current_usage` (Claude Code) only when no Copilot field is present, because Copilot fills it with
    a session sum. `total_*` fields are session sums and never used. None when absent."""
    try:
        window = payload.get("context_window")
        if not isinstance(window, dict):
            return None
        live = _number(window.get(_LIVE_FIELD))
        if live is not None:
            return live
        if any(key in window or key in payload for key in _COPILOT_FIELDS):
            return None
        return _sum_usage(window.get("current_usage"))
    except Exception:  # noqa: BLE001 — a status segment must never raise
        return None


def window_limit(payload: dict) -> Optional[int]:
    """The context window size the input reports (`context_window_size` or Copilot's `displayed_context_limit`,
    in `context_window` first, then at the top), else None."""
    try:
        for source in (payload.get("context_window"), payload):
            if isinstance(source, dict):
                for key in _LIMIT_FIELDS:
                    value = _number(source.get(key))
                    if value:
                        return value
    except Exception:  # noqa: BLE001
        pass
    return None


def effective_limit(limit: Optional[int], window: Optional[int]) -> Optional[int]:
    """`limit` (the `context-hint`) capped at 80 % of `window` when that is known; never raised. None stays None."""
    if limit is None or not window:
        return limit
    return min(limit, int(window * _COMPACT_FRACTION))


def format_window(window: int) -> str:
    """`1M`, `1.5M` from a million up (one decimal only when not whole), `400k` below."""
    if window >= 1_000_000:
        millions = window / 1_000_000
        return f"{millions:.0f}M" if millions == int(millions) else f"{round(millions, 1)}M"
    return format_tokens(window)


_SESSION_STATE = "session-state"
_SESSION_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")


def valid_session_id(value: object) -> bool:
    """Letters, digits, `-` and `_` only, at most 100 characters: safe as a file name."""
    return isinstance(value, str) and _SESSION_ID_RE.fullmatch(value) is not None


def session_state_path(root: Path, session_id: str) -> Path:
    return Path(root) / ".act-local" / _SESSION_STATE / f"{session_id}.json"


def _window_of(path: Path) -> Optional[int]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return _number(data.get("window")) or None if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def read_session_window(root: Path, session_id: str) -> Optional[int]:
    """The window the status line recorded for a session, None without a valid id or file."""
    try:
        if not valid_session_id(session_id):
            return None
        return _window_of(session_state_path(root, session_id))
    except Exception:  # noqa: BLE001
        return None


def newest_session_window(root: Path) -> Optional[int]:
    """The window of the most recently written session file of the project, None when there is none."""
    try:
        files = sorted(Path(root).joinpath(".act-local", _SESSION_STATE).glob("*.json"),
                       key=lambda path: path.stat().st_mtime, reverse=True)
        for path in files:
            window = _window_of(path)
            if window:
                return window
    except Exception:  # noqa: BLE001
        pass
    return None


def _tail_text(transcript: Path, size: int) -> tuple[str, bool]:
    """(last `size` bytes decoded, whether that is the whole file)."""
    with transcript.open("rb") as handle:
        handle.seek(0, 2)
        length = handle.tell()
        handle.seek(max(0, length - size))
        data = handle.read()
    return data.decode("utf-8", "replace"), length <= size


def _last_in_text(text: str) -> Optional[int]:
    found: Optional[int] = None
    for line in text.splitlines():
        if '"usage"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # the first line of a tail is usually cut off; any bad line is skipped
        if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        tokens = _sum_usage(message.get("usage"))
        if tokens is not None:
            found = tokens
    return found


def last_context_tokens(transcript: Path) -> Optional[int]:
    """Context of the main session's last model call, read from the transcript's tail; None if unknown."""
    try:
        for size in _TAIL_SIZES:
            text, whole = _tail_text(Path(transcript), size)
            found = _last_in_text(text)
            if found is not None:
                return found
            if whole:
                break
    except (OSError, ValueError):
        pass
    return None


def format_tokens(tokens: int) -> str:
    return f"{round(tokens / 1000)}k" if tokens >= 1000 else str(tokens)


def status_segment(payload: dict, limit: Optional[int] = None, window: Optional[int] = None) -> Optional[str]:
    """`ctx 127k` for the status line from stdin, `ctx 127k/250k` when `limit` (the `context-hint`
    threshold, see hint_threshold()) is given; the transcript is read only when the stdin JSON has no
    `context_window` at all (older Claude Code) or when it carries Copilot fields but no live size. A window the
    input reports (else `window`, e.g. from the session state) caps the limit at 80 % of it: `ctx 125k/160k`;
    a window larger than the limit stands behind it: `ctx 125k/250k(1M)`.
    `context_window` with a null `current_usage` (session start, right after /compact) gives None: the
    transcript would show the size from before the compaction."""
    try:
        tokens = tokens_from_status(payload)
        context = payload.get("context_window")
        if tokens is None and (context is None or (isinstance(context, dict) and any(
                key in context for key in _COPILOT_FIELDS))):  # older Claude Code, or Copilot without a live size
            path = payload.get("transcript_path")
            if isinstance(path, str) and path:
                tokens = last_context_tokens(Path(path))
        if tokens is None:
            return None
        text = f"ctx {format_tokens(tokens)}"
        if limit is None:
            return text
        known = window_limit(payload) or window
        capped = effective_limit(limit, known)
        text += f"/{format_tokens(capped)}"
        if known and known > capped and capped == limit:
            text += f"({format_window(known)})"
        return text
    except Exception:  # noqa: BLE001
        return None


def suggested_hint(window: Optional[int]) -> Optional[int]:
    """`min(DEFAULT_THRESHOLD, 80 % of window)` rounded down to a multiple of 1000; None without a window."""
    if not window:
        return None
    return min(DEFAULT_THRESHOLD, int(window * _COMPACT_FRACTION) // 1000 * 1000)


def hint_threshold(root: Path) -> Optional[int]:
    """`context-hint` from docs/ai/config.md: a token count, default 250000; `off` -> None; malformed -> default."""
    try:
        import actlib
        value = str(actlib.read_config(Path(root)).get("context-hint", "")).strip().strip("`").lower()
    except Exception:  # noqa: BLE001
        return DEFAULT_THRESHOLD
    if value == "off":
        return None
    if value.isdigit() and int(value) > 0:
        return int(value)
    return DEFAULT_THRESHOLD


def session_limit(root: Path, session_id: object = None) -> Optional[int]:
    """The effective limit for a session of the project at `root`: `context-hint` capped at 80 % of the window the
    status line recorded for that session (see effective_limit()); `context-hint` alone without an id or a file.
    None when `context-hint` is `off`."""
    limit = hint_threshold(root)
    if limit is None or not isinstance(session_id, str):
        return limit
    return effective_limit(limit, read_session_window(root, session_id))


def _project_root() -> Optional[Path]:
    try:
        import actlib
        return actlib.repo_root()
    except Exception:  # noqa: BLE001
        return None


def project_transcripts(cwd: Path) -> Path:
    """Folder of a project's transcripts: Claude Code replaces every character but letters and digits with '-'."""
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def pick_transcript(folder: Path, session_id: str, now: Optional[float] = None) -> tuple[Optional[Path], str]:
    """(transcript, "") or (None, reason). `session_id` (CLAUDE_CODE_SESSION_ID) names the own transcript
    `<id>.jsonl`. Without it the newest file counts, unless a second one changed within the last
    10 minutes: then the own session is unknown and nothing is guessed."""
    if session_id:
        own = folder / f"{session_id}.jsonl"
        if own.is_file():
            return own, ""
        return None, (f"no transcript for this session: pass --transcript <path> "
                      f"(CLAUDE_CODE_SESSION_ID={session_id} has no transcript under {folder})")
    try:
        candidates = sorted(folder.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
        if not candidates:
            return None, f"no transcript under {folder}"
        if len(candidates) > 1 and (time.time() if now is None else now) - candidates[-2].stat().st_mtime < _RECENT_SECONDS:
            return None, f"several sessions, no assignment: pass --transcript <path> (2 or more under {folder} changed in the last 10 minutes)"
    except OSError as error:
        return None, f"cannot list transcripts under {folder}: {error}"
    return candidates[-1], ""


def _usage_fields(usage: dict) -> dict:
    out = {}
    for key in _USAGE_KEYS + ("output_tokens",):
        value = usage.get(key, 0)
        out[key] = 0 if isinstance(value, bool) or not isinstance(value, (int, float)) else int(value)
    return out


def iter_calls(transcript: Path) -> Iterator[dict]:
    """Model calls of the main session, in order, one per `message.id`. The transcript writes one line per
    content block of a response, all with the same id; their `usage` is identical in practice, so the last
    line of an id wins (a streamed partial `output_tokens` could only be smaller in an earlier line).
    Sub-agent lines (`isSidechain`), non-assistant lines, lines without a usable `usage` and bad lines are
    skipped. The file is streamed; only the calls themselves are kept. Yields dicts with `id`, `time` (the
    first line's timestamp or None), the usage fields and `context` (input + cache creation + cache read)."""
    calls: dict = {}
    with Path(transcript).open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if '"usage"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain"):
                continue
            message = entry.get("message")
            if not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
                continue
            if message.get("model") == "<synthetic>":
                continue  # a client-side API error line, not a model call
            call_id = message.get("id")
            if not isinstance(call_id, str) or not call_id:
                call_id = f"line-{len(calls)}"  # no id: the line counts as its own call
            fields = _usage_fields(message["usage"])
            fields["context"] = sum(fields[key] for key in _USAGE_KEYS)
            fields["id"] = call_id
            timestamp = entry.get("timestamp")
            fields["time"] = calls[call_id]["time"] if call_id in calls else (timestamp if isinstance(timestamp, str) else None)
            calls[call_id] = fields  # a dict keeps the first insertion position of an id
    yield from calls.values()


def _seconds_between(earlier: Optional[str], later: Optional[str]) -> Optional[int]:
    try:
        first = datetime.fromisoformat(str(earlier).replace("Z", "+00:00"))
        second = datetime.fromisoformat(str(later).replace("Z", "+00:00"))
        return int((second - first).total_seconds())
    except (ValueError, TypeError):  # TypeError: one timestamp with a zone, one without
        return None


def build_report(transcript: Path) -> dict:
    """Whole-session numbers. A cache break is a call whose `cache_read` fell below half of its
    predecessor's although the context did not shrink (pause past the cache lifetime, changed prefix)."""
    steps = base = total_in = cache_read = cache_creation = output = 0
    breaks: list = []
    prev: Optional[dict] = None
    for call in iter_calls(transcript):
        steps += 1
        if prev is None:
            base = call["context"]
        elif call["cache_read_input_tokens"] < prev["cache_read_input_tokens"] / 2 and call["context"] >= prev["context"]:
            breaks.append({"step": steps, "cache_read_before": prev["cache_read_input_tokens"],
                           "cache_read_after": call["cache_read_input_tokens"],
                           "seconds_since_previous": _seconds_between(prev["time"], call["time"])})
        total_in += call["context"]
        cache_read += call["cache_read_input_tokens"]
        cache_creation += call["cache_creation_input_tokens"]
        output += call["output_tokens"]
        prev = call
    return {"transcript": Path(transcript).name, "steps": steps, "base_load": base, "input_total": total_in,
            "cache_read": cache_read, "cache_hit_rate": round(cache_read / total_in, 4) if total_in else None,
            "cache_creation": cache_creation, "cache_breaks": len(breaks), "breaks": breaks, "output_total": output}


def format_report(report: dict) -> str:
    rate = report["cache_hit_rate"]
    rate_text = "n/a" if rate is None else f"{rate * 100:.1f}%"
    lines = [f"transcript: {report['transcript']}", f"steps: {report['steps']}",
             f"base load (first call): {report['base_load']} tokens",
             f"input total: {report['input_total']} tokens",
             f"cache hit rate: {rate_text} (cache_read {report['cache_read']})",
             f"cache creation: {report['cache_creation']} tokens", f"cache breaks: {report['cache_breaks']}"]
    for item in report["breaks"]:
        gap = item["seconds_since_previous"]
        gap_text = "gap unknown" if gap is None else f"{gap} s after the previous call"
        lines.append(f"  step {item['step']}: cache_read {item['cache_read_before']} -> {item['cache_read_after']}, {gap_text}")
    lines.append(f"output total: {report['output_total']} tokens")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="Context size of the running session, from its transcript.")
    parser.add_argument("--transcript", type=Path, help="path of a transcript (.jsonl); default: this session's (CLAUDE_CODE_SESSION_ID), else the newest of this project")
    parser.add_argument("--report", action="store_true", help="whole-session report: base load, cache hit rate, cache breaks")
    parser.add_argument("--json", action="store_true", help="print the whole-session report as JSON (implies --report)")
    parser.add_argument("--suggest-hint", action="store_true", help="print min(250000, 80 %% of this session's window) rounded down to 1000; exit 1 and print nothing when the window is unknown")
    args = parser.parse_args(argv)
    if args.json:
        args.report = True
    root = _project_root()
    if args.suggest_hint:
        session = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip() or (args.transcript.stem if args.transcript else "")
        value = suggested_hint(read_session_window(root, session)) if root is not None else None
        if value is None:
            return 1
        print(value)
        return 0

    transcript = args.transcript
    if transcript is None:
        folder = project_transcripts(Path.cwd())
        transcript, problem = pick_transcript(folder, os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip())
        if transcript is None:
            print(problem, file=sys.stderr)
            return 1
    if args.report:
        try:
            report = build_report(transcript)
        except OSError as error:
            print(f"cannot read {transcript}: {error}", file=sys.stderr)
            return 1
        if report["steps"] == 0:
            print(f"no main-session model call with usage in {transcript}", file=sys.stderr)
            return 1
        print(json.dumps(report, indent=2) if args.json else format_report(report))
        return 0
    tokens = last_context_tokens(transcript)
    if tokens is None:
        print(f"no main-session model call with usage in {transcript}", file=sys.stderr)
        return 1
    limit = hint_threshold(root) if root is not None else None  # status_segment applies the cap
    window = read_session_window(root, transcript.stem) if root is not None else None
    segment = status_segment({"context_window": {"current_usage": {"input_tokens": tokens}}}, limit, window)
    print(f"context: {tokens} tokens · {segment} · {transcript.name}")
    return 0


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main())
