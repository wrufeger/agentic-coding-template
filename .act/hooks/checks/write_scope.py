#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Check 1c — per-worker write scope (R-cost-delegate, PreToolUse).
#
# R-cost-delegate (.act/rules/orchestrator/30-cost.md) has the orchestrator name a `Write scope:`
# line in every assignment — one or more comma-separated glob patterns (project-root-relative,
# "/" as the separator; a bullet prefix and backticks around a pattern are both tolerated, see
# _parse_write_scope), or the literal `none` for a read-only assignment. Missing the line at all
# means "unrestricted" (no scope beyond the template's own .act/ write-guard, check 1) — a
# project that never writes the line never sees this check do anything beyond bookkeeping. Exception: a start of
# a type that can only read counts as `none` (_implied_read_only).
#
# Binding a worker's tool call back to the scope its assignment named runs through the harness's
# own bookkeeping (2026-09-23 live-probe, see the comment above _WORKER_TOOL_NAMES in
# checks/nesting_guard.py for the file): the orchestrator's PreToolUse for "Agent"/"Task" carries
# "tool_use_id" and "tool_input.prompt"; the harness then writes <transcript_path-without-
# ".jsonl">/subagents/agent-<agent_id>.meta.json for that spawned worker, whose "toolUseId" field
# is exactly that same tool_use_id, and agent-<agent_id>.jsonl, whose first line is the worker's
# own initial user message (message.content == the assignment prompt verbatim). So: record the
# scope parsed from the assignment prompt, in its own file keyed by tool_use_id (see
# _worker_scope_file — one file per id, not a shared JSON document, so N parallel Agent/Task
# starts never race each other into a lost update), when the orchestrator starts a worker; look
# it up again, keyed by agent_id -> meta.json -> toolUseId, when that worker later tries to write
# something. A second path (reading the assignment prompt straight out of the worker's own first
# transcript line) covers a missing/unreadable meta.json. If neither works, the binding is
# unresolved for *this* call — see _resolve_worker_scope and check_worker_write_scope's docstring
# for what happens then (it is fail-closed only when scoping is demonstrably in use nearby, not
# unconditionally).
#
# Where those files are (_worker_files_folder, _worker_files_folders; every reader of them uses these): normally
# <transcript_path-without-".jsonl">/subagents/. That place is looked at first. After a resumed session (reported
# for a remote-control one) the transcript the payload names may lie in a subfolder of the session folder, and the
# files elsewhere below it. Only when nothing is at the first place: the session folder is the nearest folder above
# the transcript that is named like the session (payload session_id, else the transcript's name), else the folder of
# that name beside the transcript; a `subagents` folder at most _SEARCH_DEPTH levels below it that holds this agent's
# files is taken when exactly one does. No link is followed, nothing outside the session folder is read, and the
# search is bounded (_SEARCH_ENTRIES, _SEARCH_SECONDS); a spent limit or an unreadable folder leaves the worker
# unbound, as two hits or none do.
#
# Copilot writes none of those files and puts no transcript path into the payload of a worker's call (only
# `agent_id`, `agent_type` and `session_id`). There a start also stores its role and host (_registration_scope),
# and the first call of the worker claims the one open entry of its session that names its role and has no
# `agent_id` yet and is younger than the overlap TTL (_claim_worker_entry); with several such entries the worker stays
# unbound. An entry that carries an `agent_id` binds only a call of the session that stored it.
#
# A start whose `Write scope:` or `Tests:` line names an existing folder as a bare word (`docs`: no glob character,
# no trailing "/") is refused (block mode; warn mode says it): the entry would match that one path and nothing below
# it, and the way out is the folder with a "/" (`docs/`, _bare_folder_message). It runs before the scope is recorded.
#
# An entry outlives its worker's stop: the observer in worker_scope_overlap.py only marks it "ended" (a worker
# the orchestrator continues with a message starts again under the same agent id, with no new Agent/Task
# call, and must find its entry again), and a restart clears the mark. An ended entry still binds a call of
# that agent id to its scope; it is not a "restricted scope registered" for the fail-closed fallback, as an
# entry removed at the stop was not, and the overlap check does not count it as running.
#
# Agents started by a workflow script (Claude Code `Workflow`, `agent()`) have no Agent/Task start,
# so nothing is recorded and there is no meta.json "toolUseId" (live-probe 2026-10-10). Their
# transcript lives one level deeper, <session>/subagents/workflows/<run>/agent-<agent_id>.jsonl; the
# assignment is the record headed "[Workflow harness - computed task]" (its body indented by two
# spaces), while the record before it only forwards the human's request and is never read.
# _agent_assignment_text finds it (exactly one run must hold the agent_id, the id is checked
# against _SAFE_ID_RE first) and is shared with worker_cap.py. No such record: unbound.
#
# Inline interpreter code (`python - <<'EOF' ... Path('x').write_text(...)`, `python -c`, `node -e`, a
# literal piped into `python -`) is read for a restricted worker only: shell_targets.py /
# powershell_targets.py find the call, its code and its directory, inline_code.py finds the paths a write
# call of the code shows, and _inline_target_offends judges each like a write target (but not as a shell
# word). A check refuses only what the command text shows to be wrong: a target the text does not show (a
# variable, a substitution, unreadable code, a relative path whose directory is unknown) passes, a shell
# variable the same command assigns exactly once, as a simple literal (`f=v`, behind `export`, `local`,
# `declare`, `typeset`, `readonly` with the flags `-r -x -g`, several names in one assignment-only command;
# not a prefix assignment of a command), is judged by that value (_known_target), a name assigned more than
# once stays unknown, and every target under `.act-local/tmp/` of the project is free (_is_throwaway_target).
# Limit: the assignment is read wherever it stands in the text, so one that bash does not run before the write
# (inside `( ... )`, in a later pipeline stage, in a branch that does not run, after `unset`, in a heredoc body
# or a quoted string, `local` outside a function, a name only a child `bash -c` sees, a quoted `'$f'` or `\$f`
# target, a non-ASCII name) can be taken as the value: a possible false block on a constructed command.
#
# A Bash target's quoting travels with it up to the judgment (shell_targets._Word.live): a glob
# character bash takes literally - quoted or escaped - expands nothing, so `mkdir -p 'server/api/[id]'`
# is the folder `[id]` and is not refused for a neighbour the unquoted word would hit; the unquoted
# word, and a word whose quoting is not known (a nested shell, `eval`, `$(...)`,
# PowerShell), is expanded as before (_live_glob_pattern, _shell_expansion_escapes). Two PowerShell forms
# are the exception: the argument of `-LiteralPath` of a cmdlet that reads its one target from `-Path` or
# `-LiteralPath`, and a string literal of `python -c` / `node -e` code, name one path each and expand
# nothing (powershell_targets._PsTargets.literal; a Bash call's inline code is judged literally apart,
# _inline_target_offends). A refusal for an expanding glob character says to quote the path or use
# -LiteralPath.

from __future__ import annotations

import fnmatch
import glob
import json
import os
import re
import stat
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

import actlib

from . import inline_code as _inline_code
from .brace_expand import literal_brace_variants
from .command_parse import parse_for
from .common import (
    MODES_SEEN, _SHELL_TOOL_NAMES, _TOOL_PATH_FIELDS, _WORKER_TOOL_NAMES, _check_mode, _is_unplaced_target,
    _note_refusal_class, hook_host, with_nothing_ran,
)
from .shell_targets import (
    _GIT_WRITES_WORKER_SCOPE,
    _Word,
    _is_absolute_target,
    _is_dynamic_target,
    _resolve_path,
    _to_native_path,
)

__all__ = [
    "_WORKER_SCOPES_DIRNAME", "_SCOPE_ENTRY_TTL", "_SAFE_ID_RE", "_SCOPE_LINE_RE", "_TESTS_LINE_RE",
    "_strip_backticks", "_split_glob_prefix", "_root_relative_pattern", "_external_directories",
    "_external_pattern", "_scope_pattern", "_parse_write_scope", "_parse_pattern_list", "_parse_tests_scope", "_assignment_scope", "_worker_scopes_dir",
    "_worker_scope_file", "_read_json_object", "_entry_is_fresh", "_scope_file_is_prunable",
    "_prune_worker_scope_files", "_store_worker_scope_entry", "_store_worker_scope_entry_problem", "_entry_has_ended",
    "_record_worker_scope", "_record_worker_scope_problem", "_refuse_unrecorded_start", "_UNRECORDED_TOLD",
    "_unrecordable_scope_message", "_bare_folder_message", "_bracket_hint", "_read_worker_scope_entry", "_recent_restricted_scope_registered",
    "_scope_via_meta", "_scope_via_transcript", "_resolve_worker_scope", "_tool_use_id_via_meta",
    "_claim_worker_entry", "_registration_scope", "_OVERLAP_ENTRY_TTL", "_start_role",
    "_WORKFLOW_TASK_RE", "_WORKFLOW_SCAN_LINES", "_record_content", "_workflow_task_text",
    "_agent_assignment_text", "_worker_files_folder", "_worker_files_folders",
    "_normalize_candidate_path", "_within_scratchpad", "_names_throwaway_place", "_throwaway_way_out", "_offending_hint", "_matches_scope", "_live_glob_pattern", "_shell_expansion_escapes",
    "_write_scope_message", "_INLINE_DYNAMIC_RE", "_inline_target_offends", "_inline_hint",
    "check_worker_write_scope",
]

_WORKER_SCOPES_DIRNAME = "worker-scopes"
_SCOPE_ENTRY_TTL = timedelta(hours=24)
# Shorter than the freshness window above: a crashed worker or a start refused by a later check leaves an entry that
# would otherwise lock its area for a day; longer than a normal assignment. Kept here (worker_scope_overlap re-exports
# it, as it imports this module) so the claim of a Copilot worker looks at the same age.
_OVERLAP_ENTRY_TTL = timedelta(hours=3)

# A tool_use_id becomes an entry's filename (see _worker_scope_file), so it is validated first —
# the harness's own ids look like "toolu_01Ab...", but nothing here may assume that without
# checking, since the string ultimately lands in a Path().
_SAFE_ID_RE = re.compile(r"\A[A-Za-z0-9_-]+\Z")  # \Z, not $: "$" would accept a trailing newline

# The first line of a workflow agent's assignment record; the separator character after "harness"
# is not fixed, hence \W+. Matched at the very start of the content, nowhere else.
_WORKFLOW_TASK_RE = re.compile(r"^\[Workflow harness\W+computed task\]")
_WORKFLOW_SCAN_LINES = 5  # records at the top of a workflow transcript searched for that header

# "Write scope: <patterns>" — one line, read top to bottom (first match wins, same as a human
# skimming the assignment). An optional leading "- "/"* " bullet is tolerated (assignments are
# often written as a bulleted list), and so is Markdown bold around the key (`**Write scope:**`,
# `**Write scope**:`, also with `__`). "none" (case-insensitive) means read-only; anything else is a
# comma-separated pattern list, each pattern optionally wrapped in backticks (`` `src/**` ``) and/or
# ending in "/" (read as "/**", i.e. a bare directory name means "everything under it"). A prompt
# with no such line at all is "unrestricted", which is deliberately a different value than an
# (impossible) empty pattern list — see _parse_write_scope.
_SCOPE_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*]\s+)?(?:\*\*|__)?Write scope(?:\*\*|__)?:(?:\*\*|__)?\s*(.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)

# "Tests: <patterns>" — the tree an assignment that runs tests or probes reads, as its own line in the
# same shapes as the `Write scope:` line (bullet, bold key, backticks, trailing "/"). It is bookkeeping for
# worker_scope_overlap only: no write is ever judged by it.
_TESTS_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*]\s+)?(?:\*\*|__)?Tests(?:\*\*|__)?:(?:\*\*|__)?\s*(.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def _strip_backticks(text: str) -> str:
    if len(text) >= 2 and text[0] == "`" and text[-1] == "`":
        return text[1:-1].strip()
    return text


_GLOB_CHARS = frozenset("*?[")


def _split_glob_prefix(native_pattern: str) -> tuple[str, str]:
    """(literal prefix, glob remainder without a leading "/") split at the last "/" before the
    first "*", "?" or "[" in `native_pattern` — the prefix itself holds no glob character, so it is
    safe to pass to Path.resolve() (on Python 3.9/Windows, Path("D:/…/src/**").resolve() can
    raise OSError — WinError 123, "The filename, directory name, or volume label syntax is
    incorrect" — for the glob part alone, which the caller then mistook for "outside the project
    root" and refused every write). No glob character at all: the whole pattern is the prefix,
    remainder "". A glob character in the first path segment (no "/" before it): prefix "",
    remainder the whole pattern unchanged — resolving is not attempted there either."""
    idx = next((i for i, ch in enumerate(native_pattern) if ch in _GLOB_CHARS), None)
    if idx is None:
        return native_pattern, ""
    cut = native_pattern.rfind("/", 0, idx)
    if cut == -1:
        return "", native_pattern
    return native_pattern[:cut], native_pattern[cut + 1:]


def _plain_resolve(path: "str | Path") -> Path:
    """`path` resolved like `Path.resolve()`, but without the Windows extended prefix `realpath` may keep on one
    of two paths (actlib.plain_real_path), and with a `..` the prefix kept collapsed: two results of it compare
    by `relative_to` whether or not one of them kept the prefix, and a path that leaves the project still does."""
    return Path(os.path.normpath(actlib.plain_real_path(path)))


def _root_relative_pattern(pattern: str, root: Path) -> tuple[Optional[str], Optional[str]]:
    """A single `Write scope:` pattern (already "/"-normalized, no trailing "/"), turned
    project-root-relative if it is written as an absolute path (Windows drive letter, POSIX, or a
    Git-Bash `/d/...` form via _to_native_path): drive letter/case and "\\" vs "/" are normalized
    the same way _normalize_candidate_path does it for a write target, since that is what a
    pattern is ultimately matched against (_matches_scope always compares against a root-relative
    path). A pattern left as-is (already relative) comes back unchanged, (pattern, None).
    An absolute pattern that resolves inside `root` comes back as (root-relative, None). One that
    does not — genuinely outside the project — comes back as (None, message), the message naming
    the pattern and stating that patterns are root-relative. Only the glob-free part of the
    pattern is ever given to Path.resolve() (see _split_glob_prefix) — a pattern with no
    glob-free prefix at all (a glob character in its very first segment) is passed through
    unresolved, since there is nothing safe left to resolve."""
    if not _is_absolute_target(pattern):
        return pattern, None
    native = _to_native_path(pattern)
    prefix, remainder = _split_glob_prefix(native)
    if not prefix:
        return pattern, None
    try:
        rel = _plain_resolve(prefix).relative_to(_plain_resolve(root))
    except (OSError, ValueError):
        message = (
            f"[act] write scope pattern is outside the project root: {pattern} "
            "(a Write scope pattern is always project-root-relative, R-cost-delegate; syntax: "
            ".act/rules/topics/checks.md)"
        )
        return None, message
    rel_str = rel.as_posix()
    if not remainder:
        return rel_str, None
    return (remainder if rel_str == "." else f"{rel_str}/{remainder}"), None


def _external_directories(root: Path) -> list[Path]:
    """Every directory named in `permissions.additionalDirectories`, read from `.claude/
    settings.json` and `.claude/settings.local.json` under `root` (both, local's own entries added
    to the project's — the same two files Claude Code itself reads its own additionalDirectories
    from), each resolved to an absolute path — a relative entry (the usual case: `../sibling`) the
    same way Claude Code reads it itself, relative to the project root. Best-effort: a
    missing, unreadable or malformed settings file simply contributes nothing; this is read fresh
    on every call rather than cached, matching how little else in this module caches project state."""
    directories: list[Path] = []
    for name in ("settings.json", "settings.local.json"):
        data = _read_json_object(root / ".claude" / name)
        if data is None:
            continue
        permissions = data.get("permissions")
        entries = permissions.get("additionalDirectories") if isinstance(permissions, dict) else None
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, str) or not entry:
                continue
            native = _to_native_path(entry.replace("\\", "/"))
            try:
                candidate = Path(native)
                resolved = candidate.resolve() if candidate.is_absolute() else (root / native).resolve()
            except OSError:
                continue
            directories.append(resolved)
    return directories


def _external_pattern(native_pattern: str, root: Path) -> Optional[str]:
    """A `Write scope:` pattern's resolved absolute-POSIX form (glob remainder kept, see
    _split_glob_prefix) if its glob-free prefix resolves inside one of `root`'s own
    `permissions.additionalDirectories` — a worker's assignment can then name a path in a
    sibling checkout, e.g. `../template-next/.act/**` (written relative to the project root, same
    as any other Write scope pattern) or the equivalent absolute path. None if it resolves inside
    none of them — deliberately not an error on its own; the caller still has its own out-of-root
    message to fall back to. `native_pattern` is resolved from `root` when it is not already
    absolute, same as a Write scope pattern always is."""
    prefix, remainder = _split_glob_prefix(native_pattern)
    if not prefix:
        return None
    try:
        prefix_path = Path(prefix)
        resolved_prefix = prefix_path.resolve() if prefix_path.is_absolute() else (root / prefix).resolve()
    except OSError:
        return None
    for directory in _external_directories(root):
        try:
            resolved_prefix.relative_to(directory)
        except ValueError:
            continue
        rel_str = str(resolved_prefix).replace("\\", "/")
        return rel_str if not remainder else f"{rel_str}/{remainder}"
    return None


def _scope_pattern(pattern: str, root: Path) -> tuple[Optional[str], Optional[str]]:
    """One `Write scope:` pattern (already "/"-normalized, no trailing slash), turned into the form
    _matches_scope compares a write target against: project-root-relative for the ordinary case, or
    — the pattern's own resolved absolute-POSIX form when it names a directory listed
    in `root`'s `permissions.additionalDirectories` instead (a worker's assignment reaching into a
    sibling checkout pulled in that way). Tried in order: _root_relative_pattern for an absolute
    pattern (unchanged); left unchanged, without touching the filesystem, for a relative
    pattern that plainly stays inside the project root (the overwhelmingly common case — anything
    not starting with ".."); _external_pattern for an absolute pattern _root_relative_pattern
    refused, or a relative one starting with ".."; an out-of-root error otherwise, naming both ways
    a pattern is accepted (project-root-relative, or under additionalDirectories)."""
    if _is_absolute_target(pattern):
        rel, error = _root_relative_pattern(pattern, root)
        if not error:
            return rel, None
        external = _external_pattern(_to_native_path(pattern), root)
        if external is not None:
            return external, None
    elif not pattern.startswith("..") or (len(pattern) > 2 and pattern[2] not in "/\\"):
        return pattern, None  # relative, stays inside the project root -- unchanged, as always
    else:
        external = _external_pattern(pattern, root)
        if external is not None:
            return external, None
    message = (
        f"[act] write scope pattern is outside the project root: {pattern} "
        "(a Write scope pattern is project-root-relative, or leads into a directory listed in "
        "permissions.additionalDirectories, R-cost-delegate; syntax: .act/rules/topics/checks.md)"
    )
    return None, message


def _parse_write_scope(prompt: str, root: Optional[Path] = None) -> Optional[dict]:
    """Parse the first `Write scope: ...` line out of an assignment prompt (see _SCOPE_LINE_RE for
    the accepted line shapes: an optional bullet, patterns optionally backtick-wrapped and/or
    ending in "/"). Returns None if no such line is present at all ("unrestricted" — deliberately
    distinct from a scope that names zero patterns, which cannot happen: an empty pattern list
    falls back to None too). Otherwise {"mode": "none"}, {"mode": "patterns", "patterns": [...]},
    or — when `root` is given and a pattern is an absolute path outside it —
    {"mode": "error", "message": <str>}, one message for the first such pattern found; that mode is
    only ever surfaced by the caller at the point of an actual write attempt, not at worker start
    (see check_worker_write_scope), since a bad scope is otherwise only recorded, never enforced,
    when nothing is ever written under it. Without `root` (a caller that has none reachable), an
    absolute pattern is passed through unchanged, same as before."""
    match = _SCOPE_LINE_RE.search(prompt)
    if not match:
        return None
    return _parse_pattern_list(match.group(1), root)


# Where the value of a `Write scope:` line ends when other header fields follow on the same line
# (`Write scope: src/**, docs/** · Cap: 30`, `Write scope: none, Tests: x`): before a separator (`·`, `|`, `;`, `,`)
# that is followed by one of these keys and a colon (bold marks allowed, as for the key itself).
_NEXT_HEADER_KEY_RE = re.compile(
    r"\s*[·|;,]\s*(?=(?:\*\*|__)?(?:Cap|Tests|Tier|Depends on)(?:\*\*|__)?:)", re.IGNORECASE
)
# `none` as the start of the value, then the end, a `(` (`none (read-only)`) or a separator (`none · Cap: 20`):
# read-only, whatever stands behind it. `none` followed by any other word (`none of these`) is a pattern.
_NONE_START_RE = re.compile(r"none\s*(?:$|\(|[·|;,])", re.IGNORECASE)


def _scope_value(text: str) -> str:
    """The value of one `Write scope:` line without the header fields that follow it on the same line
    (_NEXT_HEADER_KEY_RE): the text up to the first separator that is followed by a header key."""
    raw = text.strip()
    found = _NEXT_HEADER_KEY_RE.search(raw)
    return raw[:found.start()].strip() if found else raw


def _value_is_none(value: str) -> bool:
    """True when the value (_scope_value) reads as `none` (_NONE_START_RE), also written in backticks."""
    return bool(_NONE_START_RE.match(value) or _NONE_START_RE.match(_strip_backticks(value)))


def _parse_pattern_list(text: str, root: Optional[Path]) -> Optional[dict]:
    """The pattern list of one scope line (the text after its key), read as _parse_write_scope documents:
    None for an empty list, else {"mode": "none"}, {"mode": "patterns", ...} or {"mode": "error", ...}.
    A value that was not empty but that _scope_value cuts to nothing (`· Cap: 30`, `, Tests: x`: only header fields
    follow the key) names no pattern and is read-only (`none`), never unrestricted: an assignment that wrote a
    scope line must not end up with more rights than one that wrote a pattern."""
    raw = _scope_value(text)
    if _value_is_none(raw):
        return {"mode": "none"}
    parts = [_strip_backticks(p.strip()) for p in raw.split(",")]
    parts = [p for p in parts if p]
    if not parts:
        return {"mode": "none"} if (text.strip() and not raw) else None  # a value like `,` stays as it was
    patterns = []
    for part in parts:
        pattern = part.replace("\\", "/")
        trailing_slash = pattern.endswith("/")
        if trailing_slash:
            pattern = pattern[:-1]
        if root is not None:
            pattern, error = _scope_pattern(pattern, root)
            if error:
                return {"mode": "error", "message": error}
        if trailing_slash:
            pattern += "/**"
        patterns.append(pattern)
    return {"mode": "patterns", "patterns": patterns}


def _plausible_tests_pattern(pattern: str, root: Optional[Path]) -> bool:
    """A word of a `Tests:` line counts as a pattern only if it looks like a path: it holds no white space
    and has a `/` or a glob character (`*`, `?`, `[`), or it names an existing path below the project root.
    Prose after the key (`Tests: run the suite`, `Tests: python tests/run.py`) is not a tree."""
    if pattern.lower() == "none":
        return False
    if not any(char.isspace() for char in pattern) and any(char in pattern for char in "/*?["):
        return True
    if root is None:
        return False
    try:
        return (root / pattern).exists()
    except (OSError, ValueError):
        return False


def _parse_tests_scope(prompt: str, root: Optional[Path] = None) -> list[str]:
    """The patterns of the first `Tests: ...` line of an assignment prompt, normalized like `Write scope:`
    patterns (see _parse_write_scope). Each comma-separated word is judged on its own: one that is no
    plausible path (_plausible_tests_pattern) or lies outside the project and its additionalDirectories is
    dropped and the others are kept. [] if there is no such line or nothing valid remains (the line then
    counts as absent)."""
    match = _TESTS_LINE_RE.search(prompt)
    if not match:
        return []
    patterns: list[str] = []
    for part in match.group(1).split(","):
        pattern = _strip_backticks(part.strip()).replace("\\", "/")
        if not pattern or not _plausible_tests_pattern(pattern, root):
            continue
        trailing_slash = pattern.endswith("/")
        if trailing_slash:
            pattern = pattern[:-1]
        if root is not None:
            pattern, error = _scope_pattern(pattern, root)
            if error:
                continue
        if trailing_slash:
            pattern += "/**"
        patterns.append(pattern)
    return patterns


# Agent types that can only read: `web-fetch` and `claude-code-guide` (the tool's own types, which hold WebFetch and
# WebSearch and read files at most) and a project type whose file lists nothing but these tools.
_READER_TYPES = frozenset({"web-fetch", "claude-code-guide"})
_READER_TOOLS = frozenset({"Read", "Grep", "Glob", "WebFetch", "WebSearch"})
_AGENT_TYPE_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")  # a type becomes a file name: nothing else passes
_AGENT_FILE_LIMIT = 65536  # bytes of an agent file read; a larger one is not read (no loosening)
_FRONTMATTER_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:[ \t](.*))?$")  # `tools:Read` (no space) is no key
# The front matter keys of an agent file that cannot widen what it may do: any other key (`mcpServers`,
# `disallowedTools`, `hooks`, `permissionMode` ...) keeps the project type at "everything".
_AGENT_KEYS = frozenset({"name", "description", "tools", "model", "effort", "color", "omitClaudeMd"})
_AGENT_SCAN_LIMIT = 500  # entries looked at below the agent folders; more (or a link loop) is not read (no loosening)
_ODD_CHARS_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]")  # line breaks a YAML reader sees


def _front_matter(path: Path) -> Optional[dict[str, tuple[str, bool]]]:
    """The top-level keys of the front matter of an agent file as {key: (value, has continuation lines)}, else None:
    unreadable, over 64 KiB, not UTF-8, odd control characters, no front matter or one never closed, a line that is
    no `key: value` (also `tools:Read`), a key twice, an indented line before the first key."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(_AGENT_FILE_LIMIT + 1)
        if len(data) > _AGENT_FILE_LIMIT:
            return None
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    if _ODD_CHARS_RE.search(text) or "\r" in text:
        return None
    lines = text.split("\n")
    if not lines or lines[0].rstrip() != "---":
        return None
    keys: dict[str, tuple[str, bool]] = {}
    last: Optional[str] = None
    for line in lines[1:]:
        stripped = line.rstrip()
        if stripped == "---":
            return keys
        if not stripped.strip() or stripped.startswith("#"):
            continue
        if line[0] in " \t":
            if last is None:
                return None
            keys[last] = (keys[last][0], True)  # a continuation line: the value is not read from its first line
            continue
        found = _FRONTMATTER_KEY_RE.match(stripped)
        if not found or found.group(1) in keys:
            return None
        last = found.group(1)
        keys[last] = ((found.group(2) or "").strip(), False)
    return None  # the front matter is never closed


def _plain_name(value: str) -> str:
    """A `name:` value without a trailing comment and quotes."""
    return re.sub(r"\s+#.*$", "", value).strip().strip("'\"").strip()


def _agent_file_tools(path: Path, agent_type: str) -> Optional[list[str]]:
    """The entries of the one `tools:` line (a comma list, with or without `[ ]` and quotes) of the project agent file
    for `agent_type`, else None (nothing is loosened): no such file, an unreadable or unparsable one (_front_matter),
    a key outside _AGENT_KEYS, a `name:` that differs from the type (or is empty or continued), no `tools:` line, a
    `tools:` value that is empty or continued over further lines, an empty entry (an agent without a list holds every
    tool)."""
    front = _front_matter(path)
    if front is None or any(key not in _AGENT_KEYS for key in front):
        return None
    if "name" in front:
        name, continued = front["name"]
        if continued or _plain_name(name) != agent_type:
            return None
    if "tools" not in front:
        return None
    value, continued = front["tools"]
    if continued or not value:
        return None
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    entries = [entry.strip().strip("'\"").strip() for entry in value.split(",")]
    return entries if all(entries) else None


def _is_absent(path: Path) -> bool:
    """True only when the file system says the path does not exist; any other answer (a permission error, an
    odd name) counts as "exists"."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return False


def _raise_walk_error(error: OSError) -> None:
    raise error


def _agent_files(root: Path) -> Optional[list[str]]:
    """Every `*.md` below (subfolders included, links followed) the project's `.claude/agents/`, the user's
    `~/.claude/agents/` and `$CLAUDE_CONFIG_DIR/agents/` when that variable is set; a folder that does not exist adds
    nothing. A name ending in `.md` that is a folder counts too (it cannot be read: no loosening). None when a folder
    cannot be listed, the home folder is unknown or more than _AGENT_SCAN_LIMIT entries are met."""
    home = os.path.expanduser("~")
    if not home or home == "~":
        return None
    folders = [root / ".claude" / "agents", Path(home) / ".claude" / "agents"]
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    if config:
        folders.append(Path(config) / "agents")
    found: list[str] = []
    seen = 0
    for folder in folders:
        if _is_absent(folder):
            continue
        try:
            for here, subfolders, names in os.walk(folder, followlinks=True, onerror=_raise_walk_error):
                seen += len(subfolders) + len(names)
                if seen > _AGENT_SCAN_LIMIT:
                    return None
                found.extend(os.path.join(here, name) for name in subfolders + names if name.lower().endswith(".md"))
        except OSError:
            return None
    return found


def _claims_type(path: str, agent_type: str) -> bool:
    """True unless the agent file at `path` surely does not name `agent_type`: its file name (without `.md`) or its
    front matter `name:` equals the type (case folded), or it cannot be read or parsed, or its `name:` is empty or
    continued. A file without a `name:` and another file name does not claim the type."""
    wanted = agent_type.casefold()
    if os.path.basename(path)[:-3].casefold() == wanted:
        return True
    front = _front_matter(Path(path))
    if front is None:
        return True
    if "name" not in front:
        return False
    name, continued = front["name"]
    return continued or not _plain_name(name) or _plain_name(name).casefold() == wanted


def _same_file(first: str, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _implied_read_only(prompt: str, root: Optional[Path], subagent_type: object) -> bool:
    """True when a start without a `Write scope:` line counts as `Write scope: none`: only if ALL hold -- (1) the
    assignment has neither a `Write scope:` nor a `Tests:` line; (2) its `subagent_type` is `web-fetch` or
    `claude-code-guide`, or the project's `.claude/agents/<type>.md` is a parsable agent file (_agent_file_tools) with
    one `tools:` line whose every entry is one of _READER_TOOLS; (3) no agent file claims the type besides: for
    `web-fetch` and `claude-code-guide` no `*.md` file below the agent folders (_agent_files) is named `<type>.md` or has
    `name: <type>` (one of them would replace the tool's own type); for a project type no OTHER file does. Every other
    start (a missing or odd type, a type without a project file, a list with any other tool, a read that fails)
    stays "everything"."""
    if root is None or _SCOPE_LINE_RE.search(prompt) or _TESTS_LINE_RE.search(prompt):
        return False
    if not isinstance(subagent_type, str) or not _AGENT_TYPE_RE.match(subagent_type):
        return False
    project_file = root / ".claude" / "agents" / f"{subagent_type}.md"
    if subagent_type not in _READER_TYPES:
        tools = _agent_file_tools(project_file, subagent_type)
        if tools is None or not all(tool in _READER_TOOLS for tool in tools):
            return False
    files = _agent_files(root)
    if files is None:
        return False
    return not any(_claims_type(path, subagent_type) for path in files if not _same_file(path, project_file)
                   or subagent_type in _READER_TYPES)


def _assignment_scope(prompt: str, root: Optional[Path] = None, subagent_type: object = None) -> dict:
    """What an Agent/Task start records for its worker: the `Write scope:` scope (unrestricted without
    the line, except for a start _implied_read_only reads as `none`: marked "implied") and, when the
    assignment has a `Tests:` line, its patterns under "tests"."""
    scope = _parse_write_scope(prompt, root)
    if scope is None:
        scope = {"mode": "none", "implied": True} if _implied_read_only(prompt, root, subagent_type) else {
            "mode": "unrestricted"}
    tests = _parse_tests_scope(prompt, root)
    if tests:
        scope = dict(scope, tests=tests)
    return scope


def _is_below(path: str, base: str) -> bool:
    """True if `path` lies strictly below `base` (both normalized absolute paths; case folded on Windows)."""
    path, base = os.path.normcase(path), os.path.normcase(base)
    return path != base and path.startswith(base.rstrip("/\\") + os.sep)


def _bare_folder_entry(entry: str, root: Path) -> Optional[str]:
    """The folder one entry of a `Write scope:` or `Tests:` line names (backticks stripped, a backslash read as `/`),
    relative to the project, when the entry has no glob character and no trailing `/` yet the folder exists below the
    project root: such an entry matches that path only, never what lies below it. Else None."""
    if not entry or entry.endswith("/") or any(char in entry for char in _GLOB_CHARS):
        return None
    try:
        native = _to_native_path(entry) if _is_absolute_target(entry) else entry
        lexical = Path(os.path.normpath(os.path.join(str(root), native)))
        if not lexical.is_dir():
            return None
        bases = (os.path.normpath(str(root)), str(_plain_resolve(root)))
        for candidate in (str(lexical), str(_plain_resolve(lexical))):
            for base in bases:
                if _is_below(candidate, base):
                    return os.path.relpath(candidate, base).replace(os.sep, "/")
    except (OSError, ValueError):
        return None
    return None


def _bare_folder_message(prompt: str, root: Path) -> Optional[str]:
    """A message when an entry of the assignment's `Write scope:` or `Tests:` line is a folder written without
    a `/` at its end and without a glob character (`docs`): it would match that path alone, so the worker could
    write nothing below it (or the overlap check would never see its tree). The message names each such entry
    and the way out (`docs/`). None when there is none. A file or path that does not exist, `none`, an entry with
    a glob character or a trailing `/`, and a `Tests:` word that is no plausible path (_plausible_tests_pattern)
    are no such entry."""
    entries: list[tuple[str, str]] = []
    match = _SCOPE_LINE_RE.search(prompt)
    if match:
        value = _scope_value(match.group(1))  # the same value _parse_pattern_list reads
        if not _value_is_none(value):
            parts = [_strip_backticks(part.strip()).replace("\\", "/") for part in value.split(",")]
            entries += [("Write scope", part) for part in parts if part]
    match = _TESTS_LINE_RE.search(prompt)
    if match:
        for part in match.group(1).split(","):
            word = _strip_backticks(part.strip()).replace("\\", "/")
            if word and _plausible_tests_pattern(word, root):
                entries.append(("Tests", word))
    if not entries:
        return None
    found = [(key, entry, folder) for key, entry in entries if (folder := _bare_folder_entry(entry, root)) is not None]
    if not found:
        return None
    way_out = "; ".join(
        f"the `{key}:` entry `{entry}` is a folder: write `{folder}/` for everything below it"
        for key, entry, folder in found
    )
    return (
        f"[act] {way_out} (an entry without a `/` at its end or a `*` names only that path itself); fix the "
        "assignment line and start the worker again"
    )


# The hint's walk stays below the project root, skips these folders and looks at no more than this many entries.
_HINT_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".nuxt", ".output",
                             ".next", "target", ".act-local"})
_HINT_WALK_LIMIT = 20000


def _literal_path_exists(entry: str, root: Path) -> bool:
    """True when something below the project root matches the entry read as a pattern whose brackets are literal
    (`*` and `?` still wildcards, `*` crossing folders). An entry with `..` or an absolute path never matches (no
    hint for it). The walk skips _HINT_SKIP_DIRS and stops after _HINT_WALK_LIMIT entries (no match then)."""
    entry = entry.rstrip("/")
    if not entry or entry.startswith("/") or re.match(r"^[A-Za-z]:", entry) or ".." in entry.split("/"):
        return False
    pattern = entry.replace("[", "[[]")
    seen = 0
    try:
        for folder, dirs, files in os.walk(root):
            dirs[:] = [name for name in dirs if name not in _HINT_SKIP_DIRS]
            rel_folder = Path(folder).relative_to(root).as_posix()
            for name in dirs + files:
                seen += 1
                if seen > _HINT_WALK_LIMIT:
                    return False
                rel = name if rel_folder == "." else f"{rel_folder}/{name}"
                if fnmatch.fnmatchcase(rel, pattern):
                    return True
    except (OSError, ValueError):
        return False
    return False


def _bracket_hint(prompt: str, root: Path) -> Optional[str]:
    """A hint (never a verdict) for an entry of `Write scope:` or `Tests:` that spells a bracket as a glob escape
    (`[[]`, `[]]`): brackets are literal in a pattern, so the entry matches nothing, while the same entry with the
    escapes removed names an existing path. The text names that literal form. None for any other entry: a real class
    (`[abc]`), an entry that matches, or one whose unescaped form does not exist either."""
    entries: list[tuple[str, str]] = []
    match = _SCOPE_LINE_RE.search(prompt)
    if match:
        value = _scope_value(match.group(1))
        if not _value_is_none(value):
            entries += [("Write scope", _strip_backticks(part.strip()).replace("\\", "/")) for part in value.split(",")]
    match = _TESTS_LINE_RE.search(prompt)
    if match:
        for part in match.group(1).split(","):
            word = _strip_backticks(part.strip()).replace("\\", "/")
            if word and _plausible_tests_pattern(word, root):
                entries.append(("Tests", word))
    found = []
    for key, entry in entries:
        if "[[]" not in entry and "[]]" not in entry:
            continue
        literal = entry.replace("[[]", "[").replace("[]]", "]")
        if not _literal_path_exists(entry, root) and _literal_path_exists(literal, root):
            found.append(f"the `{key}:` entry `{entry}` matches nothing: write `{literal}`")
    if not found:
        return None
    return (
        "[act] " + "; ".join(found) + " (brackets in a pattern are literal and need no escape; "
        "this is a hint, nothing was refused)"
    )


def _worker_scopes_dir(root: Path) -> Path:
    return root / ".act-local" / _WORKER_SCOPES_DIRNAME


def _worker_scope_file(root: Path, tool_use_id: str) -> Optional[Path]:
    """Path for one worker's recorded scope — one file per tool_use_id, so N parallel Agent/Task
    starts each own their own file and never race each other into a lost update the way a single
    shared JSON file did under concurrent read-modify-write (2026-09-23 review, t26_race.py: 8
    parallel starts lost 6 of 8 entries against the old single-file scheme). None if `tool_use_id`
    is not a safe filename (see _SAFE_ID_RE) — such an id is simply never recorded, not written
    somewhere unsafe."""
    if not isinstance(tool_use_id, str) or not _SAFE_ID_RE.match(tool_use_id):
        return None
    return _worker_scopes_dir(root) / f"{tool_use_id}.json"


def _read_json_object(path: Path) -> Optional[dict]:
    """actlib._read_json with the short Windows retry: a scanner holding a just-renamed entry open
    must not make a worker's own scope or cap entry look absent."""
    return actlib._read_json(path, retry=True)


def _entry_is_fresh(entry: dict, ttl: timedelta = _SCOPE_ENTRY_TTL) -> bool:
    ts = entry.get("ts")
    try:
        when = datetime.fromisoformat(ts) if isinstance(ts, str) else None
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)  # a naive time is read as UTC
        return when is not None and when >= datetime.now(timezone.utc) - ttl
    except (ValueError, TypeError):
        return False


def _scope_file_is_prunable(path: Path) -> bool:
    """True if a file in the shared scope/cap storage may be deleted by a prune pass: it is older
    than _SCOPE_ENTRY_TTL, or its content is not a JSON object (this includes bytes that are not valid
    UTF-8, treated exactly like text that is not JSON). A file that cannot be *read* (on
    Windows a scanner or indexer holds a just-renamed file open for a moment, and the read fails with
    PermissionError) says nothing about its content, so it is judged by its modification time alone —
    it stays unless it is old. Taking it for damaged deleted the fresh entry of a parallel start. A
    file that is already gone is nothing to delete."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except UnicodeDecodeError:
        return True  # not valid UTF-8: damaged like text that is not JSON
    except OSError:
        try:
            modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        except (OSError, OverflowError, ValueError):
            return False  # no usable time either: it stays
        return modified < datetime.now(timezone.utc) - _SCOPE_ENTRY_TTL
    try:
        entry = json.loads(text)
    except json.JSONDecodeError:
        return True
    return not isinstance(entry, dict) or not _entry_is_fresh(entry)


def _prune_worker_scope_files(dir_path: Path, skip: Path) -> None:
    """Delete every scope file older than _SCOPE_ENTRY_TTL, or malformed (not a JSON object, or not valid UTF-8) — a file that
    cannot be read stays until it is that old (_scope_file_is_prunable) — run
    opportunistically on each write rather than on a schedule, so no separate cleanup process is
    needed. `skip` is the file just written in this same call, left alone unconditionally (it
    cannot be stale — it was just stamped with the current time)."""
    try:
        if not actlib.local_write_ok(actlib.repo_root(), dir_path):
            return  # behind a link out of the project nothing is removed
        candidates = list(dir_path.glob("*.json"))
    except (OSError, RuntimeError):
        return
    for path in candidates:
        if path == skip:
            continue
        if _scope_file_is_prunable(path):
            try:
                path.unlink()
            except OSError:
                pass


def _write_failure_text(exc: Exception) -> str:
    """One short reason for a failed entry write: the exception's class and, when it has one, the system's own
    words (never a path or a value)."""
    detail = getattr(exc, "strerror", None)
    return f"the entry could not be written ({type(exc).__name__}{': ' + detail if isinstance(detail, str) and detail else ''})"


def _store_worker_scope_entry(path: Path, entry: dict) -> bool:
    """True if _store_worker_scope_entry_problem wrote the entry, False if it could not be written."""
    return not _store_worker_scope_entry_problem(path, entry)


def _store_worker_scope_entry_problem(path: Path, entry: dict) -> str:
    """Write one worker-scopes entry to `path`, via a temp file plus os.replace in the same directory, so a
    concurrent reader never observes a partially written file -- os.replace is an atomic rename on both POSIX
    and Windows. "" when it was written. Else one short reason: it could not be written (the temp file is removed
    again), or `.act-local` leads out of the project (actlib.local_write_problem names the link): nothing is
    written through a link."""
    try:
        problem = actlib.local_write_problem(actlib.repo_root(), path)
        if problem:
            return problem
        path.parent.mkdir(parents=True, exist_ok=True)
        # suffix ".tmp", not ".json": _prune_worker_scope_files globs "*.json", and a temp file
        # that matched that pattern was briefly visible (between creation and the os.replace
        # below) to a *concurrent* writer's own prune pass — which could delete it before this
        # replace runs, dropping this write silently (2026-09-23 review, t26_race.py: 8 parallel
        # starts sometimes wrote as few as 4 of 8 files under the old ".json"-suffixed temp name).
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".tmp", dir=str(path.parent))
    except (OSError, RuntimeError) as exc:
        return _write_failure_text(exc)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, indent=2, ensure_ascii=False) + "\n")
        actlib.replace_file(tmp_name, path)
    except OSError as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return _write_failure_text(exc)
    return ""


def _entry_has_ended(entry: dict) -> bool:
    """True if the entry is marked as ended: its worker stopped (SubagentStop, or the orchestrator's
    TaskStop), see worker_scope_overlap.observe. A restart clears the mark."""
    return bool(entry.get("ended"))


def _record_worker_scope_problem(root: Path, tool_use_id: str, scope: dict) -> str:
    """Record one Agent/Task start's write scope in its own file (see _worker_scope_file), so a
    worker's later call can look it up via its meta.json's "toolUseId" (_scope_via_meta). Always
    called — even for "unrestricted" — so _recent_restricted_scope_registered can tell "a start was
    registered here and named no restriction" from "nothing has run against this check yet" (see
    that function and check_worker_write_scope's fail-closed fallback), and because the overlap check
    needs the entry of every start. "" when the entry stands (an id that is not a safe filename is never
    recorded and is no error), else the reason it could not be written: the caller refuses the start then
    (_refuse_unrecorded_start), since a worker without an entry is bound to no scope and unseen by the overlap
    check.

    Written by _store_worker_scope_entry_problem (atomic, see there)."""
    path = _worker_scope_file(root, tool_use_id)
    if path is None:
        return ""  # unsafe id -- never recorded, not an error
    entry = dict(scope)
    entry["ts"] = datetime.now(timezone.utc).isoformat()
    previous = _read_json_object(path) if path.is_file() else None
    claimed = previous.get("agent_id") if previous else None
    if isinstance(claimed, str) and claimed and not entry.get("agent_id"):
        entry["agent_id"] = claimed  # a second registration of the same start (the overlap check) keeps the claim
    problem = _store_worker_scope_entry_problem(path, entry)
    if not problem:
        _prune_worker_scope_files(path.parent, skip=path)
    return problem


def _start_role(tool_input: dict) -> Optional[str]:
    """The role a sub-agent start names: `subagent_type`, else `agent_type`, else `agent` of the call's arguments (the
    Copilot name of that argument is not documented, so each is tried), stripped; None when none is a non-empty
    string. Shared by every check that records a start (the entry, the cap)."""
    for key in ("subagent_type", "agent_type", "agent"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _registration_scope(scope: dict, tool_input: dict) -> dict:
    """`scope` with what a start stores for the host that gives no worker files (Copilot, see
    _claim_worker_entry): the role the start names (`subagent_type`, else `agent_type`, else `agent` of the call's
    arguments; the Copilot name of that argument is not documented, so each is tried) and the host
    (hook_host(), only when it is set: an entry of Claude Code stays as it was). Both registrars of a start
    (this check and worker_scope_overlap) write the same content."""
    extra: dict = {}
    role = _start_role(tool_input)
    if role:
        extra["role"] = role
    host = hook_host()
    if host:
        extra["host"] = host
    return dict(scope, **extra) if extra else scope


def _record_worker_scope(root: Path, tool_use_id: str, scope: dict) -> bool:
    """True if the entry of this start stands (_record_worker_scope_problem), False if it could not be written."""
    return not _record_worker_scope_problem(root, tool_use_id, scope)


# Starts this process has already told the human cannot be recorded: the write-scope check and the overlap check
# each record the entry within one hook run and must not say it twice.
_UNRECORDED_TOLD: set[str] = set()


def _refuse_unrecorded_start(mode: str, row: str, tool_use_id: str, problem: str) -> int:
    """What a check does when the entry of a start could not be written, in every kind of scope (the overlap
    check needs an entry for every start): `block` prints the message on stderr and returns 2, `warn` prints it
    once per start and process and returns 0 (the start goes on). `row` is the switch of the calling check."""
    first = tool_use_id not in _UNRECORDED_TOLD
    _UNRECORDED_TOLD.add(tool_use_id)
    consequence = (
        "the start is refused" if mode == "block"
        else "the start goes ahead without an entry: the worker is bound to no scope and the overlap check does "
        "not see it"
    )
    message = (
        f"[act] the entry of this worker start cannot be recorded: {problem} -- the write-scope and overlap "
        f"checks need one for every start, so {consequence}. Make `.act-local/worker-scopes/` a plain, writable "
        "folder inside the project, or switch the row off for one run (`worker-write-scope`, "
        "`worker-scope-overlap` in docs/ai/config.md § Checks)."
    )
    if mode == "block":
        print(message, file=sys.stderr)
        return 2
    if first:
        print(message)
    return 0


def _unrecordable_scope_message(root: Path, tool_use_id: str, scope: dict) -> Optional[str]:
    """A message when this start names a restricted `Write scope:` (or a `Tests:` line) that cannot be
    recorded because the entry may not be written (actlib.local_write_problem): the scope would then go
    unenforced without a word. The message names the reason `actlib.link_problem` gives (for example
    `.act-local is a link or junction`), and the reason is kept for the session-start line as `local_write_ok`
    keeps it. None when the scope is unrestricted or can be recorded."""
    if scope.get("mode") == "unrestricted" and not scope.get("tests"):
        return None
    path = _worker_scope_file(root, tool_use_id)
    if path is None:
        return None
    problem = actlib.local_write_problem(root, path)
    if not problem:
        return None
    if scope.get("implied"):
        what = "this start counts as `Write scope: none` (a read-only agent type, no `Write scope:` or `Tests:` line)"
    else:
        what = "this assignment names a `Write scope:` or `Tests:` line"
    return (
        f"[act] {what}, but worker scopes cannot be recorded "
        f"({problem}), so the scope would not be enforced: make `.act-local` a plain folder inside the project, "
        "or switch the row off for one run (`worker-write-scope`, `worker-scope-overlap` in docs/ai/config.md "
        "§ Checks)."
    )


def _read_worker_scope_entry(root: Path, tool_use_id: str) -> Optional[dict]:
    """The scope recorded for one tool_use_id, or None if it was never recorded, is unreadable, or
    has aged past _SCOPE_ENTRY_TTL. An entry marked ended is returned like any other: a worker the
    orchestrator continued with a message is bound to its scope again before (or without) any restart event."""
    path = _worker_scope_file(root, tool_use_id)
    if path is None:
        return None
    entry = _read_json_object(path)
    if entry is None or not _entry_is_fresh(entry):
        return None
    return entry


def _recent_restricted_scope_registered(root: Path) -> bool:
    """True if any worker-scopes file, within _SCOPE_ENTRY_TTL, holds an entry of a worker that has not
    ended whose mode is "none" or "patterns" (i.e. an assignment actually named a restriction) — as
    opposed to only "unrestricted" entries, ended ones or none at all. Used by check_worker_write_scope's fail-closed fallback:
    a binding failure is only treated as suspicious when scoping is demonstrably in active use
    nearby.

    A damaged file (unreadable, not JSON, not valid UTF-8, no usable "mode") does not count as "restricted" — so if
    such files are all there is, an unbound worker is allowed. Deliberate: a broken bookkeeping file
    must not lock every worker out; a file that is not JSON or not valid UTF-8 is pruned on the orchestrator's next Agent/Task
    start (_prune_worker_scope_files), one that cannot be read stays until it is older than
    _SCOPE_ENTRY_TTL, and a bound worker is unaffected either way."""
    try:
        candidates = list(_worker_scopes_dir(root).glob("*.json"))
    except OSError:
        return False
    for path in candidates:
        entry = _read_json_object(path)
        if entry is None or entry.get("mode") not in ("none", "patterns") or _entry_has_ended(entry):
            continue  # an ended worker's entry counts for nothing, as when it was removed at the stop
        if entry.get("implied"):
            continue  # a start read as `none` (_implied_read_only) named no restriction: as before, it is no sign of scoping
        if _entry_is_fresh(entry):
            return True
    return False


_SEARCH_DEPTH = 3           # folder levels below the session folder a `subagents` folder may lie in
_SEARCH_ENTRIES = 20_000    # directory entries one search lists at most
_SEARCH_SECONDS = 2.0       # and its time limit: it runs inside a hook


def _session_folder(transcript: Path, session_id: object) -> Optional[tuple[Path, bool]]:
    """(the session folder of `transcript`, True when the transcript lies below it): the nearest folder above the
    transcript named like the session (`session_id`, else the transcript's stem), else the folder of that name beside
    it. None when neither name is a session id."""
    for session in (session_id, transcript.stem):
        if isinstance(session, str) and _SAFE_ID_RE.match(session):
            break
    else:
        return None
    wanted = os.path.normcase(session)
    for folder in transcript.parents:
        if os.path.normcase(folder.name) == wanted:
            return folder, True
    return transcript.parent / session, False


def _search_subagents_folders(session_folder: Path) -> tuple[list[Path], bool]:
    """(the `subagents` folders at most _SEARCH_DEPTH levels below `session_folder`, True when all of it was looked
    at). No link or junction is entered (the session folder itself neither), a `subagents` folder is not searched
    further. A folder that cannot be listed or a spent limit makes the result incomplete; a missing folder holds
    nothing."""
    try:
        info = os.lstat(session_folder)
    except (FileNotFoundError, NotADirectoryError):
        return [], True
    except OSError:
        return [], False
    if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
        return [], True
    deadline = time.monotonic() + _SEARCH_SECONDS
    found: list[Path] = []
    level, listed, complete = [session_folder], 0, True
    for _depth in range(_SEARCH_DEPTH):
        below: list[Path] = []
        for folder in level:
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        listed += 1
                        if listed > _SEARCH_ENTRIES or time.monotonic() > deadline:
                            return found, False
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except FileNotFoundError:  # gone since the listing: the rest of the folder still counts
                            continue
                        if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
                            continue
                        is_target = os.path.normcase(entry.name) == "subagents"
                        (found if is_target else below).append(Path(entry.path))
            except FileNotFoundError:
                continue
            except OSError:
                complete = False
        level = below
    return found, complete


def _is_plain(path: Path, kind: Callable[[int], bool]) -> bool:
    """True when `path` itself (no link) is of `kind` (stat.S_ISREG, stat.S_ISDIR); False when it is not there.
    Any other OSError is raised: it cannot be told."""
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return kind(info.st_mode) and not actlib.is_redirect(info)


def _holds_agent(subagents: Path, agent_id: str) -> bool:
    """Whether a searched `subagents` folder holds files of this agent: agent-<id>.meta.json or .jsonl, directly or
    in a workflow run folder (workflows/<run>/). A link counts for nothing. OSError: it cannot be told."""
    folders = [subagents]
    workflows = subagents / "workflows"
    if _is_plain(workflows, stat.S_ISDIR):
        with os.scandir(workflows) as runs:
            for listed, run in enumerate(runs):
                if listed >= _SEARCH_ENTRIES:
                    raise OSError("too many workflow runs")
                if _is_plain(Path(run.path), stat.S_ISDIR):
                    folders.append(Path(run.path))
    names = (f"agent-{agent_id}.meta.json", f"agent-{agent_id}.jsonl")
    return any(_is_plain(folder / name, stat.S_ISREG) for folder in folders for name in names)


def _worker_files_folder(transcript_path: object, session_id: object, agent_id: str) -> Optional[Path]:
    """The `subagents` folder that holds the files of the worker `agent_id` of the session whose transcript is
    `transcript_path` (see this module's header): the one beside the transcript when it holds any of them, else the
    only one below the session folder that does. None when none does, several do or the search could not finish. An
    agent id that is no safe file name is never searched for."""
    if not isinstance(transcript_path, str) or not transcript_path:
        return None
    transcript = Path(transcript_path)
    first = transcript.with_suffix("") / "subagents"
    if not isinstance(agent_id, str) or not _SAFE_ID_RE.match(agent_id):
        return first
    if any(os.path.isfile(first / f"agent-{agent_id}{suffix}") for suffix in (".meta.json", ".jsonl")) \
            or glob.glob(os.path.join(glob.escape(str(first / "workflows")), "*", f"agent-{agent_id}.jsonl")):
        return first
    session = _session_folder(transcript, session_id)
    if session is None:
        return None
    folders, complete = _search_subagents_folders(session[0])
    try:
        hits = [folder for folder in folders if _holds_agent(folder, agent_id)]
    except OSError:
        return None
    return hits[0] if complete and len(hits) == 1 else None


def _worker_files_folders(transcript: Path, session_id: object, first: Path,
                          search: bool = False) -> tuple[list[Path], bool]:
    """(the `subagents` folders of one session, True when none can have been missed) for a reader that looks at every
    worker of it; `first` is the folder where it looks first. `first` alone when it is there and the transcript lies
    beside the session folder (the normal layout: nothing is searched, unless `search` asks for it), else `first` (when there) and every one found
    below the session folder."""
    session = _session_folder(transcript, session_id)
    present = os.path.lexists(first)
    if session is None or (present and not session[1] and not search):
        return ([first] if present else []), True
    folders, complete = _search_subagents_folders(session[0])
    if present:
        wanted = os.path.normcase(str(first))
        folders = [first] + [folder for folder in folders if os.path.normcase(str(folder)) != wanted]
    return folders, complete


def _tool_use_id_via_meta(transcript_path: object, agent_id: str, session_id: object = None) -> Optional[str]:
    """The tool_use_id of this worker's start, from its agent-<id>.meta.json's "toolUseId" (see this module's
    docstring; the folder: _worker_files_folder); shared with worker_cap.py and worker_run_watch.py. None if the
    meta.json is missing/unreadable or has no usable "toolUseId"."""
    folder = _worker_files_folder(transcript_path, session_id, agent_id)
    if folder is None:
        return None
    meta = _read_json_object(folder / f"agent-{agent_id}.meta.json")
    if not meta:
        return None
    tool_use_id = meta.get("toolUseId")
    return tool_use_id if isinstance(tool_use_id, str) and tool_use_id else None


def _scope_via_meta(root: Path, transcript_path: object, agent_id: str, session_id: object = None) -> Optional[dict]:
    """Look up the scope recorded for this worker via <session>/subagents/agent-<id>.meta.json's
    "toolUseId" (see this module's docstring). None if the meta.json is missing/unreadable, has
    no usable "toolUseId", or nothing was ever recorded under that id."""
    tool_use_id = _tool_use_id_via_meta(transcript_path, agent_id, session_id)
    return _read_worker_scope_entry(root, tool_use_id) if tool_use_id else None


def _claim_worker_entry(root: Path, payload: dict) -> Optional[tuple[str, dict]]:
    """(tool_use_id, entry) of the start this worker belongs to, for a host that writes none of the files the other
    two ways read (Copilot: hook_host() == "copilot", and the payload has an `agent_id`); None otherwise or when it
    is not known. An entry that already carries this `agent_id` is the worker's (also one marked ended: a worker
    that runs again keeps its scope). Else, among the entries of the payload's own `session_id` that are fresh,
    not ended, carry no `agent_id` yet and name the role equal to the payload's `agent_type`, exactly one is
    claimed: this `agent_id` is written into it (the same atomic write as every entry; the time of the start stays)
    and it binds from then on. Only an entry younger than _OVERLAP_ENTRY_TTL is a candidate (the overlap check no
    longer counts an older one as running, so an abandoned start must not keep every later worker of its role
    unbound); an entry that already carries this `agent_id` binds only a call of the session that stored it, when both
    name one (an agent id seen in another session is another worker). No such entry or several (two starts of one
    role not yet claimed cannot be told apart): None, the call stays unbound. An entry that cannot be written does
    not unbind the call: it binds for this call by the scope of the entry found, and the claim is just not stored (the
    next call claims again)."""
    if hook_host() != "copilot":
        return None
    agent_id = payload.get("agent_id")
    session, role = payload.get("session_id"), payload.get("agent_type")
    if not isinstance(agent_id, str) or not agent_id:
        return None
    try:
        files = sorted(_worker_scopes_dir(root).glob("*.json"))
    except OSError:
        return None
    candidates: list[tuple[Path, dict]] = []
    for path in files:
        entry = _read_json_object(path)
        if entry is None or not _entry_is_fresh(entry):
            continue
        carried = entry.get("agent_id")
        if carried == agent_id:
            stored = entry.get("session")
            if isinstance(stored, str) and stored and isinstance(session, str) and session and stored != session:
                continue  # the same id in another session: not this entry's worker
            return path.stem, entry
        if carried or _entry_has_ended(entry) or not _entry_is_fresh(entry, _OVERLAP_ENTRY_TTL):
            continue
        if isinstance(session, str) and session and entry.get("session") == session \
                and isinstance(role, str) and role and entry.get("role") == role:
            candidates.append((path, entry))
    if len(candidates) != 1:
        return None
    path, entry = candidates[0]
    latest = _read_json_object(path)  # another call of this worker, or of another, may have claimed it just now
    if latest is None or (latest.get("agent_id") and latest.get("agent_id") != agent_id):
        return None
    claimed = dict(entry, agent_id=agent_id)
    # A claim that cannot be stored (the entry is read-only, the disk full) still binds this call: the worker is bound to
    # the scope of the entry found, which is exactly what the stored claim would give it; only the claim itself is not
    # kept, so the next call of this worker finds the entry unclaimed again and takes the same one (or, with another
    # start registered meanwhile, stays unbound as before).
    _store_worker_scope_entry_problem(path, claimed)
    return path.stem, claimed


def _record_content(line: str, user_only: bool = False) -> Optional[str]:
    """message.content (a string) of one transcript line, else None; with `user_only` only if the
    record is a user record."""
    try:
        record = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(record, dict):
        return None
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    if user_only and record.get("type") != "user" and message.get("role") != "user":
        return None
    content = message.get("content")
    return content if isinstance(content, str) else None


def _workflow_task_text(agent_transcript: Path) -> Optional[str]:
    """The assignment of a workflow agent: the body of the "computed task" record near the top of
    its transcript, without the header line. The record before it (the harness's "user request")
    only forwards the human's own request and is never read for assignment lines. None if no such
    record is found (the agent stays unbound); an empty string if the record has no body."""
    try:
        with open(agent_transcript, "r", encoding="utf-8") as handle:
            for _ in range(_WORKFLOW_SCAN_LINES):
                line = handle.readline()
                if not line:
                    break
                content = _record_content(line, user_only=True)
                if content is not None and _WORKFLOW_TASK_RE.match(content):
                    return content.partition("\n")[2]
    except OSError:
        return None
    return None


def _agent_assignment_text(transcript_path: object, agent_id: str, session_id: object = None) -> Optional[str]:
    """The assignment text of one worker, read from its own transcript. A worker started by an
    Agent/Task call: message.content of the first record of <session>/subagents/agent-<id>.jsonl.
    An agent started by a workflow script (no Agent/Task call, so nothing recorded at start):
    <session>/subagents/workflows/<run>/agent-<id>.jsonl, the "computed task" record only
    (_workflow_task_text) -- found only when exactly one run holds that agent_id and the id is a
    safe filename (_SAFE_ID_RE), since it goes into a glob. The folder: _worker_files_folder. None if there is no
    usable transcript or text."""
    subagents = _worker_files_folder(transcript_path, session_id, agent_id)
    if subagents is None:
        return None
    agent_transcript = subagents / f"agent-{agent_id}.jsonl"
    if agent_transcript.is_file():
        try:
            with open(agent_transcript, "r", encoding="utf-8") as handle:
                first_line = handle.readline()
        except OSError:
            return None
        return _record_content(first_line)
    if not isinstance(agent_id, str) or not _SAFE_ID_RE.match(agent_id):
        return None
    try:
        found = [p for p in (subagents / "workflows").glob(f"*/agent-{agent_id}.jsonl") if p.is_file()]
    except OSError:
        return None
    if len(found) != 1:
        return None
    return _workflow_task_text(found[0])


def _scope_via_transcript(transcript_path: object, agent_id: str, root: Path,
                          session_id: object = None) -> Optional[dict]:
    """Fallback for _scope_via_meta: read the assignment prompt straight out of the worker's own
    transcript (_agent_assignment_text) and parse a `Write scope:` line out of it directly -- no
    tool_use_id round-trip needed. None if there is no usable transcript or text."""
    content = _agent_assignment_text(transcript_path, agent_id, session_id)
    if content is None:
        return None
    return _parse_write_scope(content, root) or {"mode": "unrestricted"}


def _resolve_worker_scope(root: Path, payload: dict) -> Optional[dict]:
    """Bind this PreToolUse call's agent_id to the scope its assignment named: meta.json first,
    the worker's own transcript as fallback (see this module's docstring), and under Copilot, which writes
    neither file, the entry the worker is claimed to (_claim_worker_entry; no transcript path needed). None if
    none resolves — a genuinely unbound call, handled by the fail-closed fallback in the caller."""
    agent_id = payload.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id:
        return None
    transcript_path, session_id = payload.get("transcript_path"), payload.get("session_id")
    try:
        entry = _scope_via_meta(root, transcript_path, agent_id, session_id)
    except Exception:
        entry = None
    if entry is not None:
        return entry
    try:
        entry = _scope_via_transcript(transcript_path, agent_id, root, session_id)
    except Exception:
        entry = None
    if entry is not None:
        return entry
    try:
        claimed = _claim_worker_entry(root, payload)
    except Exception:
        claimed = None
    return claimed[1] if claimed is not None else None


def _normalize_candidate_path(raw: str, root: Path, base: str) -> Optional[str]:
    """Turn a write-target path (absolute Windows, forward-slash, or Git-Bash `/d/...` form, or
    one already relative — resolved against `base`, not always `root`: a Bash target is relative to
    the tool call's own `cwd`, tracked forward through any `cd` the command made, see
    `Parse.bash_write_targets`) into the form _matches_scope compares against: project-root-
    relative POSIX when it resolves under `root`, same as always; its own resolved absolute-POSIX
    form otherwise — still out of scope by definition (shell_targets' module docstring step
    4) unless the scope's own patterns include a matching absolute-POSIX one, which only happens for
    a pattern resolved under `permissions.additionalDirectories` (_external_pattern); every other
    out-of-root target still matches nothing there either. None only if the path cannot be resolved
    to an absolute path at all. Both the target and `root` go through shell_targets._resolve_path
    (the shared normalization — a `\\\\?\\D:\\...` or `\\\\localhost\\D$\\...` spelling of an in-scope
    path is judged as the in-scope path it is, review finding M-c). The worker's own
    scratchpad has no exemption: it is judged like any other path outside the root."""
    if not raw:
        return None
    resolved = _resolve_path(raw, base)
    if resolved is None:
        return None
    root_resolved = _resolve_path(str(root)) or root.resolve()
    try:
        return resolved.relative_to(root_resolved).as_posix()
    except ValueError:
        return str(resolved).replace("\\", "/")


# A glob character in a path the scratchpad test (_within_scratchpad) would judge: the shell may expand
# it to names the path text does not show -- with `globskipdots` off (bash before 5.2, or `shopt -u`)
# `.*` matches `.` and `.?` matches `..`, so `<scratchpad>/.*/../<project>/x` writes into the project
# while its text resolves inside the scratchpad. Such a path never counts as inside it.
_GLOB_CHAR_RE = re.compile(r"[*?\[]")


def _within_scratchpad(raw: str, scratchpad_dir: str, base: Optional[str] = None) -> bool:
    """True if `raw` resolves under the worker's own scratchpad_dir (from the hook payload). The
    worker write scope no longer exempts it (a scratchpad write is judged like any path outside the
    scope); it serves the docs/ai/ guard (worker_docs_ai.py), which only asks whether a target lies
    in docs/ai/. A relative `raw` counts
    only with a known `base` (the directory a shell command's `cd` led to) it resolves against.
    Without a `base` a relative path stays unplaceable. Neither is a path with a glob
    character (see `_GLOB_CHAR_RE`)."""
    if _GLOB_CHAR_RE.search(raw):
        return False
    if not _is_absolute_target(raw) and base is None:
        return False
    target = _resolve_path(raw, base)
    scratchpad = _resolve_path(scratchpad_dir)
    if target is None or scratchpad is None:
        return False
    try:
        target.relative_to(scratchpad)
        return True
    except ValueError:
        return False


# One form a write target is judged in: the path, and whether it is the literal name of a brace list
# (`src/{a,b}` as the one name bash writes with brace expansion off), whose `{` is then part of the
# name, not an expansion left to resolve.
_TargetForm = tuple[str, bool]


def _system_temp_roots() -> list[Path]:
    """The resolved system temp directories: `tempfile.gettempdir()` and, off Windows, `/tmp`. The
    worker write scope opens none of them; outside_root.py allows them, and a refused write names
    the way out when it lies in one (_names_throwaway_place)."""
    roots: list[Path] = []
    candidates = [tempfile.gettempdir()]
    if sys.platform != "win32":
        candidates.append("/tmp")
    for candidate in candidates:
        resolved = _resolve_path(candidate)
        if resolved is not None and resolved not in roots:
            roots.append(resolved)
    return roots


def _target_forms(tool_name: str, raw: str) -> list[_TargetForm]:
    """The paths a Bash write target stands for, as (path, is the literal name of a brace list). A
    brace list the lexer knows to be live (`app/{css,js}`, `shell_targets._Word.live`) stands for
    every word it expands to *and* for its literal name: with brace expansion switched off (`set +B`,
    `set +o braceexpand`, a sourced file that does so) bash writes that one name instead, and nothing
    in the text says reliably which it will be — so both have to lie inside the scope. On Windows a
    leading `/tmp`, which Git Bash maps to the temp directory, becomes that directory (so a refused
    target is named and judged as the place it is). Any other tool's target stays as it is, and so
    does a target whose quoting is not known or that came out of a nested shell, `eval` or `$(...)`
    (no `live`): its `{` keeps it dynamic. A variable is never replaced, whatever its name: `$TEMP`,
    `$TMPDIR`, `$env:TEMP` stay dynamic."""
    if tool_name != "Bash":
        return [(raw, False)]
    text = str(raw)
    live = getattr(raw, "live", None)
    variants = literal_brace_variants(text, live)
    # The word itself stays the lexer's `_Word`: what it knew about the quoting of each character
    # (`live`) travels with it up to the judgment (_shell_expansion_escapes). A brace variant is a
    # rebuilt text and carries no such knowledge.
    forms: list[_TargetForm] = (
        [(raw, False)] if variants is None else [(variant, False) for variant in variants] + [(raw, True)]
    )
    if sys.platform == "win32":
        roots = _system_temp_roots()
        if roots:
            forms = [(_with_temp_root(path, str(roots[0])), literal) for path, literal in forms]
    return forms


def _with_temp_root(path: str, temp_root: str) -> str:
    """`path` with a leading `/tmp` replaced by the system temp directory (Git Bash on Windows maps it
    there); any other path comes back as it is. A lexer word keeps its `live` marks for the unchanged
    tail, the inserted directory counting as quoted text."""
    if path != "/tmp" and not path.startswith("/tmp/"):
        return path
    text = temp_root + path[4:]
    live = getattr(path, "live", None)
    if live is None:
        return text
    return _Word(text, getattr(path, "subs", ()), None, "." * len(temp_root) + live[4:])


def _matches_scope(rel_posix: str, patterns: list[str]) -> bool:
    """True if `rel_posix` matches one of `patterns` — but an absolute target (one
    _normalize_candidate_path could not resolve under the project root) is only ever compared
    against a pattern that is itself absolute, i.e. one _external_pattern already resolved under
    `permissions.additionalDirectories`. Without this split, `fnmatch` cannot tell "*.py" (an
    ordinary, project-root-relative pattern) from a path with slashes in it — `*` matches "/" too —
    so an absolute target the caller never meant to allow (`D:/dev/rufeger/elsewhere/evil.py`, a
    sibling checkout never listed in additionalDirectories) matched a plain `*.py`/`*.md` scope
    outright (found in review, 2026-09-25). A relative target is likewise only compared against
    relative patterns, for the same reason in the other direction.

    A pattern `dir/**` (also written `dir/`) means "everything under dir", and the directory `dir`
    itself belongs to that: a worker whose scope is `dir/**` must be able to create it
    (`mkdir dir`, `mkdir -p dir/sub`), so the bare root also matches. Only the root itself, never
    its parent or a sibling."""
    is_absolute_target = _is_absolute_target(rel_posix)
    for pattern in patterns:
        if _is_absolute_target(pattern) != is_absolute_target:
            continue
        # A pattern with a "[" is read literally only: framework route folders are named `[id]` or
        # `[...slug]`, and to fnmatch `[id]` is a character class ("i" or "d"). Escaping every "["
        # makes `server/api/[id]/**` name exactly the folder `[id]`; "*" and "?" stay wildcards.
        glob_pattern = pattern.replace("[", "[[]") if "[" in pattern else pattern
        if fnmatch.fnmatch(rel_posix, glob_pattern):
            return True
        if pattern.endswith("/**") and len(pattern) > 3:
            root = glob_pattern[:-3]
            # Literal root only: a `*`/`?` in the prefix (`src/*/**`) would let the root match
            # loosen to files directly under the parent. A bracket root is literal, so
            # `server/api/[id]/**` lets `mkdir -p server/api/[id]` through, nothing else.
            if not any(ch in root for ch in "*?") and fnmatch.fnmatch(rel_posix, root):
                return True
    return False


def _live_glob_pattern(raw: str) -> Optional[str]:
    """`raw` as the pattern the shell expands it to: a glob character the lexer saw quoted or escaped
    (`shell_targets._Word.live` "."), which bash takes literally, is bracketed so that glob reads it
    literally too (`'server/api/[id]'` -> `server/api/[[]id]`); None when nothing is left for the shell
    to expand - no glob character at all, or every one of them quoted (`mkdir -p 'server/api/[id]'`
    creates the folder `[id]`, whatever neighbours exist). A word without `live` (one from a nested
    shell, `eval` or `$(...)`, a PowerShell target) keeps every glob character
    live, as before."""
    text = str(raw)
    if not any(char in text for char in "*?["):
        return None
    live = getattr(raw, "live", None)
    if live is None:
        return text
    pattern: list[str] = []
    expands = False
    for index, char in enumerate(text):
        if char in "*?[" and live[index] != "L":
            pattern.append(f"[{char}]")
        else:
            expands = expands or char in "*?["
            pattern.append(char)
    return "".join(pattern) if expands else None


def _shell_expansion_escapes(raw: str, base: Optional[str], root: Path, patterns: list[str]) -> bool:
    """True if a shell (Bash, PowerShell) target holding "[", "*" or "?" expands, at run time, to an
    existing path outside `patterns`. The shell reads `[id]` as a wildcard class even where the scope
    reads it literally, so `echo x > server/api/[id]/f` writes `server/api/d/f` when that folder
    exists - but only where the word is unquoted: a quoted or escaped glob character is literal to
    bash and expands nothing (_live_glob_pattern). Python's glob understands the same classes as bash;
    PowerShell's `-Path` wildcards are approximated the same way (quoted or not, as `-Path` reads
    them); the caller does not ask for a `-LiteralPath` argument or the string literal of inline code,
    which name one path. No existing match leaves the literal reading standing (bash without nullglob keeps the word
    as typed). Limit: only paths existing when the hook runs are seen; a match created earlier in the
    same command is not."""
    pattern = _live_glob_pattern(raw)
    if pattern is None:
        return False
    resolved = _resolve_path(pattern, base) if (base is not None or _is_absolute_target(raw)) else None
    if resolved is None:
        return False
    try:
        matches = glob.glob(str(resolved))
    except (OSError, ValueError):
        return False
    for match in matches:
        rel = _normalize_candidate_path(match, root, str(root))
        if rel is None or not _matches_scope(rel, patterns):
            return True
    return False


def _write_scope_message(target: str, scope: dict, hint: str = "", kind: str = "") -> str:
    if scope.get("mode") == "none":
        allowed = "none (read-only assignment)"
    else:
        allowed = ", ".join(scope.get("patterns") or []) or "none"
    shown = target if len(target) <= 200 else f"{target[:200]}..."  # a long command text stays out of the message
    message = (
        f"[act] outside this assignment's write scope{f' ({kind})' if kind else ''}: {shown} (allowed: {allowed}; "
        "Write scope patterns are project-root-relative). The assignment names its scope as one line "
        "`Write scope: <glob>[, <glob> ...]`, e.g. `Write scope: src/**, tests/*.py` (`dir/` means everything "
        "under dir, `none` means read-only); syntax: .act/rules/topics/checks.md"
    )
    return f"{message} -- {hint}" if hint else message


def _block_text(message: str, tool_name: str, scope: Optional[dict] = None) -> str:
    """The text of a refusal that denies the call: the way out (a refusal of a write against the scope) and, for a
    shell call, that nothing of the call ran. A warning, where the call runs, has neither."""
    if scope is not None:
        message += ("; return the content or the change in your result" if scope.get("mode") == "none"
                    else "; write inside the allowed patterns, or name the file and the change it needs "
                    "in your result")
    return with_nothing_ran(message) if tool_name in _SHELL_TOOL_NAMES else message


def _names_throwaway_place(
    raw: str, base: Optional[str], root: Path, scratchpad_dir: object = None, literal_brace: bool = False
) -> bool:
    """True if `raw` is a path written out that lies in the system temp directory or the worker's
    scratchpad (and not under the project root): the places a worker used to write throwaway
    material, which its scope no longer opens. Used for the hint of a refusal only, never for a
    verdict. A variable or expansion in `raw` is not knowable and does not count."""
    if _is_dynamic_target(raw) and not literal_brace:
        return False
    if not _is_absolute_target(raw) and base is None:
        return False
    literal = _GLOB_CHAR_RE.split(raw, maxsplit=1)[0] or raw
    target = _resolve_path(literal, base)
    root_resolved = _resolve_path(str(root)) or root.resolve()
    if target is None:
        return False
    try:
        target.relative_to(root_resolved)
        return False
    except ValueError:
        pass
    if isinstance(scratchpad_dir, str) and scratchpad_dir:
        scratchpad = _resolve_path(scratchpad_dir)
        if scratchpad is not None and (target == scratchpad or scratchpad in target.parents):
            return True
    return any(target == temp_root or temp_root in target.parents for temp_root in _system_temp_roots())


_THROWAWAY_FOLDER = ".act-local/tmp/<task-id>-<slug>/"
# The way out of a refusal for a glob character that expands, at run time, to a path outside the scope.
_GLOB_HIT_HINT = "a `[`, `*` or `?` in the path matches an existing path outside the scope when the shell expands it"


def _glob_hit_hint(tool_name: str, via_path_cmdlet: bool) -> str:
    """The text for a refused glob character: Bash is told to quote the path; PowerShell is pointed to `-LiteralPath`
    only where the target comes from a cmdlet that has that parameter (`via_path_cmdlet`), else nothing is added."""
    if tool_name == "Bash":
        return f"{_GLOB_HIT_HINT}: quote the path"
    if via_path_cmdlet:
        return f"{_GLOB_HIT_HINT}: use -LiteralPath"
    return _GLOB_HIT_HINT
# The end of a block text for a worker with no bound write scope (a worker-only message): no other way, say so.
_UNBOUND_WAY_OUT = "; do not retry another way: say so in your result and name the file and the change it needs"
_THROWAWAY_ROOT = ".act-local/tmp"


def _is_throwaway_target(rel: Optional[str]) -> bool:
    """True for a project-root-relative target (_normalize_candidate_path) in the throwaway place
    `.act-local/tmp/` of the project root: open to every worker, whatever its scope says."""
    return rel is not None and (rel == _THROWAWAY_ROOT or rel.startswith(_THROWAWAY_ROOT + "/"))


def _throwaway_way_out(scope: dict, in_throwaway_place: bool) -> str:
    """The way out of a refusal that concerns throwaway material: the system temp directory and the
    worker's scratchpad are not open to a worker with a `Write scope:` line, whatever the scope says;
    what is open to every worker is the project's throwaway place `.act-local/tmp/`. Empty when the
    refused path is no throwaway material (a path in the project)."""
    if in_throwaway_place:
        return (
            "the system temp directory and the worker's scratchpad are not open to a worker with a `Write scope:` "
            f"line; throwaway material belongs in `{_THROWAWAY_FOLDER}`, which every worker may write"
        )
    if scope.get("mode") == "none":
        return f"read-only assignment: nothing outside `{_THROWAWAY_FOLDER}` is writable"
    return ""


def _refusal_class(scope: dict, in_throwaway_place: bool, kind: str) -> str:
    """The class a refusal is counted under (never a verdict): `read-only-scope` for a read-only assignment,
    `system-temp` for a target in the system temp directory or the worker's scratchpad (the refusals whose message
    points to `.act-local/tmp/`), else `kind` (`outside-scope` for a shell target, `inline-code` for inline code)."""
    if scope.get("mode") == "none":
        return "read-only-scope"
    return "system-temp" if in_throwaway_place else kind


def _refusal_kind(
    scope: dict, in_throwaway_place: bool, tool_name: str, language: Optional[str] = None
) -> str:
    """The kind a refusal names in the head of its message, from the same class as _refusal_class: `read-only
    assignment`, `system temp or scratchpad`, `inline <language> code` (inline interpreter code), `file tool write`
    (a tool that names its path) or `shell write`."""
    if scope.get("mode") == "none":
        return "read-only assignment"
    if in_throwaway_place:
        return "system temp or scratchpad"
    if language:
        return f"inline {language} code"
    return "file tool write" if tool_name in _TOOL_PATH_FIELDS else "shell write"


# A target that starts with a temp-directory variable (`$TEMP`, `${TMPDIR}`, `$env:TMP`, `%TEMP%`); read by
# throwaway_place.py.
_TEMP_VARIABLE_RE = re.compile(r"""^["']?(?:\$\{?(?:env:)?(?:TEMP|TMP|TMPDIR)\}?(?![A-Za-z0-9_])|%(?:TEMP|TMP)%)""", re.IGNORECASE)


def _offending_hint(
    target: str,
    write_targets: list[tuple[str, Optional[str], bool]],
    scope: dict,
    literal_brace: bool = False,
    in_throwaway_place: bool = False,
) -> str:
    """How to get a refused target through, where the refusal is a limit of the reading rather than
    a verdict on the path: the literal name of a brace list (`literal_brace`) is judged next to its
    expansions, and a relative target that resolves against several directories (a `cd` on an earlier
    line may have failed) has no single place to be judged in. A target in the system temp directory
    or the scratchpad (`in_throwaway_place`) and every target of a read-only assignment (`Write scope:
    none`) get the way out from _throwaway_way_out; with a read-only assignment none of the other ways
    out helps."""
    if scope.get("mode") == "none":
        return _throwaway_way_out(scope, in_throwaway_place)
    hints: list[str] = []
    if literal_brace:
        hints.append(
            "a brace list counts as every path it expands to and as the one literal name bash writes with "
            "brace expansion off (`set +B`), so both must lie in the scope: put the list after the scope "
            "directory (`dir/{a,b}`)"
        )
    if not _is_absolute_target(target) and len({base for raw, base, _literal in write_targets if raw == target}) > 1:
        hints.append(
            "a `cd` on an earlier line can fail, so the directory is uncertain: name an absolute path, "
            "chain with `&&` on the same line, or use Write/Edit"
        )
    way_out = _throwaway_way_out(scope, in_throwaway_place)
    if way_out:
        hints.insert(0, way_out)
    return "; ".join(hints)


# A path literal of inline interpreter code that holds a `$` or a backtick: the shell left it unexpanded
# (or it is literal text in the code) and the real path is unknown. Other characters the shell treats
# specially (`{`, a leading `~`) are plain characters to the interpreter and not dynamic here.
_INLINE_DYNAMIC_RE = re.compile(r"[$`]")
# A UNC share path: `\\host\share\...` (or `//host/share/...`), host and share named; `\\?\` and `\\.\` are not.
_UNC_SHARE_RE = re.compile(r"^(?:\\\\|//)(?![?.][\\/])[^\\/\s]+[\\/]+[^\\/\s]")


def _inline_literal_path(raw: str, base: Optional[str], root: Path) -> str:
    """A path literal of inline interpreter code as the interpreter itself resolves it. On Windows a
    rooted literal without a drive (`/d/x`, `/tmp/x`, or one that starts with a single backslash) lies
    on the drive of the directory the program runs in (`/d/x` is the folder `d` there) - it is not the
    Git-Bash spelling of drive D, which only a shell maps, so it gets that drive here and the shared
    `_to_native_path` finds nothing left to map. Anywhere else, and for a relative, UNC or
    drive-qualified literal, it comes back unchanged."""
    if sys.platform != "win32" or not raw.startswith(("/", "\\")) or raw[1:2] in ("/", "\\"):
        return raw
    drive = Path(base if base is not None else str(root)).drive
    return f"{drive}{raw}" if drive else raw


def _inline_target_offends(raw: str, base: Optional[str], root: Path, scope: dict) -> bool:
    """True if a path literal of inline interpreter code (`python - <<EOF ... Path('x').write_text(...)`)
    lies outside what the worker may write: judged like any other write target (it must match the
    scope; `Write scope: none` allows nothing; the system temp directory and the scratchpad are no
    exception), except that the literal is not a shell word - no `/tmp` mapping, no brace or tilde
    expansion, no wildcard escape check. Only a literal the code shows is judged: one with a `$` or a
    backtick, an unplaced one and a relative one without a known directory are unknown and pass (unless
    the assignment is read-only: then any shown write offends). A literal is judged as written: see
    _inline_literal_path for the one Windows case where that takes a drive."""
    raw = _inline_literal_path(raw, base, root)
    if _INLINE_DYNAMIC_RE.search(raw) is not None or _is_unplaced_target(raw) or (
        base is None and not _is_absolute_target(raw)
    ):
        return False
    rel = _normalize_candidate_path(raw, root, base if base is not None else str(root))
    if rel is None or _is_throwaway_target(rel):
        return False  # the throwaway place is open to every worker
    return scope.get("mode") == "none" or not _matches_scope(rel, scope.get("patterns") or [])


# A path literal that starts with a single drive-letter segment (`/d/work/x`): the Git-Bash spelling of a drive,
# which Python on Windows does not read that way.
_GITBASH_DRIVE_LITERAL_RE = re.compile(r"^/([A-Za-z])/")


def _inline_hint(language: str, scope: dict, in_throwaway_place: bool = False, literal: str = "") -> str:
    """How to proceed after a refusal of inline interpreter code: what was found, how a Git-Bash drive
    spelling (`/d/...`, only on Windows) is read there, and the way out. Text only: the verdict does not depend
    on it. `literal` is the path literal as the code shows it."""
    hint = (
        f"inline {language} code with a write call names a path outside the write scope: write the file with "
        "Write/Edit"
    )
    drive = _GITBASH_DRIVE_LITERAL_RE.match(literal) if sys.platform == "win32" else None
    if drive is not None:
        letter = drive.group(1)
        hint += (
            f"; {language.capitalize()} on Windows reads `/{letter}/...` as `<drive>:/{letter}/...` (the folder "
            f"`{letter}` on the current drive), not as drive {letter.upper()}: write the path relative or as `{letter.upper()}:/...`"
        )
    way_out = _throwaway_way_out(scope, in_throwaway_place)
    return f"{hint}; {way_out}" if way_out else hint


# A value a shell variable is bound to as a plain literal: one unquoted word, a single-quoted text, or a
# double-quoted text with no expansion in it.
_LITERAL_VALUE = r"""(?:"[^"$`\\\n]*"|'[^'\n]*'|[\w./:+@%-]+)"""
_ASSIGN_WORD = rf"[A-Za-z_]\w*={_LITERAL_VALUE}"
# An assignment-only command - `NAME=value` words, optionally behind `export`, `local`, `declare`, `typeset` or
# `readonly` with plain flags (`-r -x -g`), up to the end of the command (`f=server/x.ts && sed -i ... $f`,
# `f=a g=other/y; ...`). A prefix assignment of a command (`g=x cmd $g`) is no such command: bash expands `$g`
# before the assignment is made, so it binds nothing the command sees.
_ASSIGNMENT_COMMAND_RE = re.compile(
    rf"""(?:^|[;&|\n])[ \t]*((?:(?:export|local|declare|typeset|readonly)[ \t]+(?:-[rxg]+[ \t]+)*)?{_ASSIGN_WORD}(?:[ \t]+{_ASSIGN_WORD})*)(?=[ \t]*(?:&&|\|\||;|\n|$))"""
)
_ASSIGN_PART_RE = re.compile(rf"(?:^|[ \t])([A-Za-z_]\w*)=({_LITERAL_VALUE})(?=[ \t]|$)")
# A word that changes the directory a Bash command runs in; without one a relative target resolves against the
# directory the call started in, even where the scanner lost track of it (a quote it could not read).
_CHDIR_RE = re.compile(r"(?<![\w.-])(?:cd|pushd|popd|chdir|sl|Set-Location)(?![\w.-])|\s-C\b|--chdir|--directory", re.IGNORECASE)
_VARIABLE_USE_RE =re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})")
_NAME_ASSIGNED_RE = re.compile(r"(?:^|[;&|(\n\s])(?:export[ \t]+)?([A-Za-z_]\w*)\+?=")
# Other ways a shell name gets bound: a loop or `select` variable, and the names after `read`, `getopts`,
# `mapfile`, `readarray` - such a name is never resolved. The declaring words `local`, `declare`, `typeset` and
# `readonly` bind a name to a literal in an assignment-only command; with another flag (`declare -i`, `-n`,
# `-a` ...), without a value or with a value that is no literal their names are never resolved either.
_NAME_LOOP_RE = re.compile(r"\b(?:for|select)[ \t]+([A-Za-z_]\w*)")
_NAME_READ_RE = re.compile(r"\b(?:read|getopts|mapfile|readarray)\b([^;&|\n]*)")
_NAME_DECLARED_RE = re.compile(r"\b(?:local|declare|typeset|readonly)\b([^;&|\n]*)")
_PLAIN_FLAG_RE = re.compile(r"-[rxg]+")


def _known_target(raw: str, literal_brace: bool, command: str) -> Optional[str]:
    """The text of a shell write target as it can be judged, or None where the command text does not show it:
    a variable is replaced by the value the command assigns it once as a simple literal (_with_assigned_values),
    one it does not, a substitution, and a brace list of unknown quoting stay unknown."""
    if _is_unplaced_target(raw):
        return None
    if _INLINE_DYNAMIC_RE.search(raw):
        text = _with_assigned_values(raw, command)
        return None if _INLINE_DYNAMIC_RE.search(text) else text
    return raw if literal_brace or not _is_dynamic_target(raw) else None


def _with_assigned_values(target: str, command: str) -> str:
    """`target` with each variable that `command` assigns exactly once, as a simple literal, replaced by its
    value (`f=server/x.ts && sed -i s/a/b/ $f`: `$f` is `server/x.ts`). A variable assigned any other way, more
    than once or not at all stays; the caller treats a target that still holds one as unknown."""
    if "$" not in target:
        return target
    counts: dict[str, int] = {}
    for match in _NAME_ASSIGNED_RE.finditer(command):
        counts[match.group(1)] = counts.get(match.group(1), 0) + 1
    for match in _NAME_LOOP_RE.finditer(command):
        counts[match.group(1)] = counts.get(match.group(1), 0) + 2
    for match in _NAME_READ_RE.finditer(command):
        for name in re.findall(r"[A-Za-z_]\w*", match.group(1)):
            counts[name] = counts.get(name, 0) + 2
    for match in _NAME_DECLARED_RE.finditer(command):
        words = match.group(1).split()
        plain_flags = all(_PLAIN_FLAG_RE.fullmatch(word) for word in words if word.startswith("-"))
        for word in (word for word in words if not word.startswith("-")):
            parsed = re.match(r"([A-Za-z_]\w*)=(.*)$", word)
            if plain_flags and parsed is not None and re.fullmatch(_LITERAL_VALUE, parsed.group(2)):
                continue  # a literal binding, counted by _NAME_ASSIGNED_RE
            for name in re.findall(r"[A-Za-z_]\w*", word):
                counts[name] = counts.get(name, 0) + 2
    values: dict[str, str] = {}
    for command_match in _ASSIGNMENT_COMMAND_RE.finditer(command):
        for part in _ASSIGN_PART_RE.finditer(command_match.group(1)):
            if counts.get(part.group(1)) == 1:
                value = part.group(2)
                values[part.group(1)] = value[1:-1] if value[:1] in ("'", '"') else value

    def value_of(match: "re.Match[str]") -> str:
        name = match.group(1) or match.group(2)
        return values.get(name, match.group(0))

    return _VARIABLE_USE_RE.sub(value_of, target)


def check_worker_write_scope(payload: dict) -> int:
    """Check 1c: a worker may only write where its assignment's `Write scope:` line allows
    (R-cost-delegate). See this module's docstring for the binding mechanism. Unlike check 1
    (the template write-guard), this one is *not* unconditionally fail-closed: when a call's
    agent_id cannot be bound to a recorded scope at all, it is denied only if a restricted scope
    was demonstrably registered recently (_recent_restricted_scope_registered) — i.e. only when
    scoping is in active use nearby. With no restricted scope registered anywhere recently (the
    common case for a project that never writes a `Write scope:` line), an unresolved binding is
    allowed, same as an explicit "unrestricted" scope would be. Under Copilot (hook_host()) that denial is a
    warning instead, as in mode `warn`: the host gives no worker files, and a worker is bound only through
    _claim_worker_entry, which several open starts of one role leave open. The orchestrator's Agent/Task start is refused
    (block; warn says it) before its scope is recorded when a `Write scope:` or `Tests:` entry is an existing
    folder written without a glob character and without a trailing "/" (_bare_folder_message)."""
    config = actlib.read_config()
    mode = _check_mode(config, "worker-write-scope", default="block")
    if mode == "off":
        return 0

    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
        return 0

    try:
        root = actlib.repo_root()
    except RuntimeError:
        return 0  # not inside a template-managed project — nothing to enforce against

    if not payload.get("agent_id"):
        # The orchestrator's own call: never write-scope-restricted itself (check 1 already
        # guards .act/). If this is an Agent/Task start, record the scope it names for the
        # worker it is about to spawn.
        if tool_name in _WORKER_TOOL_NAMES:
            tool_use_id = payload.get("tool_use_id")
            prompt = tool_input.get("prompt")
            if isinstance(tool_use_id, str) and tool_use_id and isinstance(prompt, str):
                bare_folder = _bare_folder_message(prompt, root)
                if bare_folder is not None:
                    if mode == "block":
                        print(bare_folder, file=sys.stderr)
                        return 2
                    print(bare_folder)
                scope = _assignment_scope(prompt, root, tool_input.get("subagent_type"))
                scope = _registration_scope(scope, tool_input)  # as worker_scope_overlap records it
                session = payload.get("session_id")
                if isinstance(session, str) and _SAFE_ID_RE.match(session):
                    scope = dict(scope, session=session)  # as worker_scope_overlap records it
                transcript = payload.get("transcript_path")
                if isinstance(transcript, str) and transcript:
                    scope = dict(scope, transcript_path=transcript)
                unrecordable = _unrecordable_scope_message(root, tool_use_id, scope)
                if unrecordable is not None:
                    if mode == "block":
                        print(unrecordable, file=sys.stderr)
                        return 2
                    print(unrecordable)
                    _UNRECORDED_TOLD.add(tool_use_id)  # said once: the refusal below stays silent in warn mode
                problem = _record_worker_scope_problem(root, tool_use_id, scope)
                if problem:
                    return _refuse_unrecorded_start(mode, "worker-write-scope", tool_use_id, problem)
        return 0

    write_targets: list[tuple[str, Optional[str]]] = []
    literal_targets: frozenset = frozenset()  # PowerShell: targets read as one literal path, no wildcard
    path_cmdlet_targets: frozenset = frozenset()  # PowerShell: targets of a cmdlet that has -LiteralPath too
    # A Bash or PowerShell command whose inline interpreter code is read further down, once the
    # worker's scope is known to be restricted (an unrestricted worker runs none of that reading):
    # (tool, command, directory it runs in).
    inline_source: Optional[tuple[str, str, str]] = None
    if tool_name in _TOOL_PATH_FIELDS:
        for field in _TOOL_PATH_FIELDS[tool_name]:
            value = tool_input.get(field)
            if isinstance(value, str) and value:
                write_targets.append((value, str(root)))
    elif tool_name == "Bash":
        command = tool_input.get("command")
        if isinstance(command, str):
            cwd_raw = payload.get("cwd")
            base_cwd = cwd_raw if isinstance(cwd_raw, str) and cwd_raw else str(root)
            write_targets = parse_for(payload, command).write_targets(
                base_cwd, _GIT_WRITES_WORKER_SCOPE, inline=False)
            inline_source = (tool_name, command, base_cwd)
    elif tool_name == "PowerShell":
        command = tool_input.get("command")
        if isinstance(command, str):
            cwd_raw = payload.get("cwd")
            base_cwd = cwd_raw if isinstance(cwd_raw, str) and cwd_raw else str(root)
            # One parse for the three readings: without the dispatcher's parse each parse_for call is a fresh
            # one, which would read the command again for the literal and path-cmdlet marks.
            ps_parse = parse_for(payload, command)
            ps_targets = ps_parse.write_targets(base_cwd, _GIT_WRITES_WORKER_SCOPE)
            if ps_targets is None:
                ps_targets = ps_parse.ps_raw_redirects()
            else:
                # The targets that only a `-LiteralPath` argument or a string literal of `python -c` / `node -e`
                # code names: one path each, no wildcard (powershell_targets._PsTargets.literal).
                literal_targets = ps_parse.literal_write_targets(base_cwd, _GIT_WRITES_WORKER_SCOPE)
                path_cmdlet_targets = ps_parse.path_cmdlet_write_targets(base_cwd, _GIT_WRITES_WORKER_SCOPE)
            # powershell_targets already resolves what it can to an absolute path itself (a
            # PowerShell script has exactly one current directory at any point, unlike Bash's
            # possibly-several); pairing every target with base=None below still resolves
            # correctly in the loop further down — an absolute target ignores `base` entirely
            # (_normalize_candidate_path), and a non-absolute one (unresolved/dynamic) falls into
            # the same "base is None and not absolute -> offending" branch a Bash target with an
            # unknown base would.
            write_targets = [(target, None) for target in ps_targets]
            inline_source = (tool_name, command, base_cwd)
    if not write_targets and inline_source is None:
        return 0  # not a tool/shape this check understands as a write

    scope = _resolve_worker_scope(root, payload)
    if scope is None and not _recent_restricted_scope_registered(root):
        return 0  # scoping is not demonstrably in use nearby — nothing to fail closed against
    if scope is not None and scope.get("mode") == "unrestricted":
        return 0
    # Path literals of inline interpreter code that holds a write call (inline_code.py), judged apart
    # from the shell targets: (path, base directory or None, language).
    inline_targets: list[tuple[str, Optional[str], str]] = []
    if inline_source is not None:
        _source_tool, source_command, source_cwd = inline_source
        try:
            inline_targets = parse_for(payload, source_command).inline_targets(source_cwd)
        except _inline_code.ReaderFailure as failure:
            # A program error of the reader (not a text it cannot read): the inline code was not judged,
            # so the call is not let through as if it had no write call.
            message = (
                "[act] the inline interpreter code of this command could not be checked against the write "
                f"scope: {failure}. That is an error of the check, not of the command; run "
                ".act/scripts/doctor.py or ask the human to run the command"
            )
            if mode == "warn":
                print(message)
                return 0
            print(_block_text(message, tool_name), file=sys.stderr)
            return 2
    if not write_targets and not inline_targets:
        return 0  # nothing this check reads as a write

    if scope is None:
        copilot = hook_host() == "copilot"
        # Where a claim runs (Copilot) the binding can fail for two reasons; elsewhere no claim runs and the only
        # reason is that the host gave no worker files.
        causes = (
            "the host gave no worker files, or several unbound open assignments of the same role are not told apart"
            if copilot else "the host gave no worker files"
        )
        unbound = (
            f"[act] could not bind this worker to its assignment's write scope ({causes}), and a restricted scope "
            "was registered recently"
        )
        way = (
            "; start writers of the same role one at a time"
            if copilot else ""
        )
        warning = (
            f"{unbound} — this call goes ahead without a write scope (R-cost-delegate{way}; "
            ".act/rules/topics/checks.md)"
        )
        if mode == "warn":
            print(warning)
            return 0
        if copilot:
            # Copilot gives no worker files to bind through: the precaution is a warning there, as in mode `warn`
            # (the row counts as `warn` for the incident log). Every other refusal stays as configured.
            MODES_SEEN["worker-write-scope"] = "warn"
            print(warning)
            return 0
        message = (
            f"{unbound} — denying as a precaution (R-cost-delegate; set `worker-write-scope: warn` in "
            "docs/ai/config.md § Checks while the host allows no binding; see .act/rules/topics/checks.md)"
        )
        _note_refusal_class("scope-unbound")
        print(_block_text(message + _UNBOUND_WAY_OUT, tool_name), file=sys.stderr)
        return 2

    if scope.get("mode") == "error":
        # An absolute pattern outside the project root — refused here, at the first write
        # attempt, rather than at worker start (_record_worker_scope only records the bad scope,
        # see _parse_write_scope's docstring): a scope nothing is ever written under would
        # otherwise never surface the problem.
        message = scope.get("message") or "[act] invalid write scope"
        if mode == "warn":
            print(message)
            return 0
        _note_refusal_class("scope-unbound")
        print(_block_text(message + _UNBOUND_WAY_OUT, tool_name), file=sys.stderr)
        return 2

    scratchpad_dir = payload.get("scratchpad_dir")
    # A target is judged as the paths it stands for: a live brace list (`app/{css,js}`) as every path
    # it expands to and as its literal name (what bash writes with brace expansion off). Every variable
    # keeps the target dynamic, a temp-directory variable (`$TEMP`, `$env:TEMP`) too.
    checked_targets: list[tuple[str, Optional[str], bool]] = []
    seen_forms: set[tuple] = set()
    for raw_target, base in write_targets:
        for path, literal_brace in _target_forms(tool_name, raw_target):
            # Two words of the same text are two targets when their quoting differs (`'[id]'` next to
            # `[id]`): only the unquoted one expands, so each is judged on its own.
            key = (str(path), base, literal_brace, getattr(path, "live", None))
            if key not in seen_forms:
                seen_forms.add(key)
                checked_targets.append((path, base, literal_brace))
    command_text = inline_source[1] if inline_source is not None and tool_name == "Bash" else ""
    for raw_target, base, literal_brace in checked_targets:
        offending = raw_target
        glob_hit = False
        # `~` shows the home directory; a UNC share path (`\\host\share\...`, not the `\\?\` form) is a shown
        # target that is no project path as written: refused without a lookup, whatever the scope says.
        if not str(raw_target).startswith("~") and not _UNC_SHARE_RE.match(str(raw_target)):
            judged = _known_target(raw_target, literal_brace, command_text)
            if base is None and command_text and not _CHDIR_RE.search(command_text):
                base = inline_source[2]  # nothing changes the directory: the call runs where it started
            if judged is None or (base is None and not _is_absolute_target(judged)):
                continue  # a target the text does not show passes
            rel = _normalize_candidate_path(judged, root, base if base is not None else str(root))
            patterns = scope.get("patterns") or []
            if _is_throwaway_target(rel) and not (".." in judged and _GLOB_CHAR_RE.search(judged)):
                continue  # the throwaway place is open to every worker
            in_scope = scope.get("mode") != "none" and rel is not None and _matches_scope(rel, patterns)
            # Inside the scope as written, but a glob character may expand to a path outside it. A PowerShell
            # target only a `-LiteralPath` argument or inline interpreter code names is that one path.
            glob_hit = in_scope and tool_name in ("Bash", "PowerShell") and not (
                tool_name == "PowerShell" and str(raw_target) in literal_targets
            ) and _shell_expansion_escapes(judged, base, root, patterns)
            if in_scope and not glob_hit:
                continue
            offending = judged
        in_throwaway_place = _names_throwaway_place(offending, base, root, scratchpad_dir, literal_brace)
        hint = _offending_hint(offending, checked_targets, scope, literal_brace, in_throwaway_place)
        if glob_hit:
            glob_hint = _glob_hit_hint(tool_name, str(raw_target) in path_cmdlet_targets)
            hint = "; ".join(part for part in (hint, glob_hint) if part)
        message = _write_scope_message(offending, scope, hint, _refusal_kind(scope, in_throwaway_place, tool_name))
        if mode == "warn":
            print(message)
            return 0
        _note_refusal_class(_refusal_class(scope, in_throwaway_place, "outside-scope"))
        print(_block_text(message, tool_name, scope), file=sys.stderr)
        return 2
    for raw_path, base, language in inline_targets:
        if not _inline_target_offends(raw_path, base, root, scope):
            continue
        in_throwaway_place = _names_throwaway_place(
            _inline_literal_path(raw_path, base, root), base, root, scratchpad_dir, literal_brace=True
        )
        message = _write_scope_message(
            raw_path, scope, _inline_hint(language, scope, in_throwaway_place, raw_path),
            _refusal_kind(scope, in_throwaway_place, tool_name, language),
        )
        if mode == "warn":
            print(message)
            return 0
        _note_refusal_class(_refusal_class(scope, in_throwaway_place, "inline-code"))
        print(_block_text(message, tool_name, scope), file=sys.stderr)
        return 2
    return 0
