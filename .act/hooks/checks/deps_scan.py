#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Check — dependency-vulnerability scan before a commit (PreToolUse), the "deps"/"full"
#          part of the security check (a decided concept): "Art B" of three. Runs only with
#          `security-check: deps` or `full` in docs/ai/config.md (`actlib.security_check_level`:
#          one place decides the level), and only when this commit's own diff actually touches a lock
#          file (`.act/scripts/security_scan.py`'s `LOCK_FILE_NAMES`) — a commit that never
#          touches
#          one costs nothing beyond the same `git commit`-detection walk
#          `danger_scan.py`/`secret_scan.py` already do (reused here too,
#          `secret_scan._git_commit_invocations`, rather than a third copy of "which commit-like
#          call, in which directory").
#
#          What is judged: exactly the lock files this commit touches — staged; unstaged with `-a`
#          or a prior all-staging `git add`; modified or brand-new under a `git add <path>` earlier
#          in the same chain; brand-new anywhere in the tree after a `git add -A` (the whole-tree
#          entry `secret_scan._WHOLE_TREE_PATHSPEC` carries) — and nothing else: a finding in a lock
#          file the commit leaves alone never holds it (2026-09-27 review 2, m7); the daily
#          session-start scan (`checks/session.py`) keeps covering every lock file the project has.
#          Every name git reports is root-relative and joined onto the repository's top level
#          (`secret_scan._repo_toplevel`), never onto the commit's own directory. A touched name
#          that no longer exists on disk (`git rm go.mod`) is dropped, one that exists but cannot
#          be read is dropped with a note — neither ever leaves the check waiting on a digest that
#          can never come (review 2, M3).
#
#          The scan never runs inside this hook's own short timeout (a PreToolUse hook is killed at
#          ~10 s, a real network lookup takes 60-90 s). On a cache miss the check writes a running
#          marker (`security_scan.write_running_marker`) and spawns `checks/session.py`'s detached
#          "_security-scan-worker" with exactly the touched files and their state hash
#          (`security_scan.lock_set_digest`: paths plus content digests), waits up to `_WAIT_BUDGET`
#          — capped by the hook-wide deadline, `secret_scan._check_deadline`, so the secret, danger
#          and deps scans together stay inside the hook's timeout (review 2, m5) — for
#          `<state-hash>.json` to land in `.act-local/security-scan-cache/`, and if it has not,
#          denies once with "dependency scan running — commit again in a moment" (exit 2). The
#          retry reads the finished result — recorded by the worker only if the files had not
#          changed while the tool ran (digest before and after, review 2 C1). A marker past its
#          own `stale_after` (the tools' own timeouts, `security_scan.scan_time_limit`, plus
#          `_WORKER_MARGIN_SECONDS` — never a fixed guess a multi-tool scan could outrun, review 2
#          m6) is a dead worker. The marker counts attempts: the first death clears it and starts
#          one fresh attempt (marker with attempt 2, same wait, the "running" denial says it is a
#          fresh attempt); the death of that attempt too clears the marker, caches nothing and
#          refuses the commit unchecked (exit 2: started twice, never finished,
#          `security_scan.py --deps`, `security-check: local` to drop only this scan), so no silent
#          pass; the commit after that starts afresh at attempt 1. A spawn that fails clears its
#          marker at once and refuses the commit unchecked (what crashed, how to switch the check off, doctor.py),
#          rather than leaving every later commit waiting on a worker that never existed (m6). With
#          no scan tool installed at all the engine cannot start a subprocess anyway, so its
#          missing-tool answer is taken directly, without a worker.
#
#          Cache: `<state-hash>.json` answers for the rest of the day when it is clean (no tool
#          error, no missing tool — `ScanResult.is_clean`); a result that never really looked is
#          reused for `_ERROR_RETRY_SECONDS` at most (an immediate retry of the same commit re-reads
#          the note rather than re-running a failing tool) and is a miss after that, so a tool
#          installed or fixed later gets a fresh scan (review 2, M4). A result from an earlier day
#          is always a miss — the tools' databases move on.
#
#          Verdict: an unaccepted finding at severity high/critical holds the commit
#          (package, version, advisory id, severity, fixed version, how to accept it — the same
#          shape secret_scan.py/danger_scan.py already use for their own block message); a lower or
#          "unknown" severity, or one already accepted (`docs/ai/local/security-accepted.md`, see
#          `security_scan.load_accepted`), only notes, via the same PostToolUse-note queue
#          secret_scan.py established (`_pending_file`/`_queue_note`/`note_deps_scan`, own
#          directory under `.act-local/`) — a plain PreToolUse stdout line on an allowed call is
#          transcript-only, never reaching the model (see secret_scan.py's own header for the
#          research behind that). A missing tool notes once per machine (remembered in
#          `.act-local/cache.json`, same file `checks/session.py` already keeps its own once-only
#          notes in) with the install command; a tool/network failure notes every time, never
#          blocks (fail-open, same stance `security_scan.py`'s own docstring documents for its
#          runners). Every note is queued for PostToolUse too.
#
#          Registration (dispatch.py): `("deps_scan", "check_deps_scan")` in `_PRE_TOOL_USE_CHECKS`
#          right after danger_scan, `("deps_scan", "note_deps_scan")` in `_POST_TOOL_USE_NOTES`;
#          `check_deps_scan` in `checks/mcp_ide.py`'s `_SHELL_REUSE_CHECKS` — an IDE terminal's own
#          `git commit` gets the same check. An exception in `check_deps_scan`'s own body is not
#          caught here: the dispatcher refuses the call it was to check (dispatch.py's
#          `_REFUSING_SCOPE`), and reached via mcp_ide's shell-reuse path it surfaces as
#          `check_mcp_ide` itself failing, which is fail-closed too.
#
#          Time: a git call past its limit is repeated once when at least half a second is left before the
#          check's deadline, for its own limit or what is left (secret_scan._run_git), otherwise -- like a
#          loop that stops at the deadline with work open, a git alias that cannot be looked up, and less
#          than `_MIN_DETECTION_SECONDS` left once a commit is recognised -- the commit is refused unchecked (exit 2, "time budget
#          used up", the seconds, run again, `security-check: off`). "Not a repository" and a commit
#          that touches no lock file are no time-out and stay free.
#
#          After `git merge`, `git pull` and `git cherry-pick` (also `pull --rebase`, `merge
#          --no-commit`, a merge that stops on conflicts) the lock files the command brought in are
#          checked too, but only afterwards (`note_deps_merge_scan`, a PostToolUse note, also run for
#          PostToolUseFailure, which is how a merge that stops on conflicts arrives): before the
#          call the tree has not changed yet. Nothing is held; a finding goes into the inbox as one
#          todo for the human (`entries.create_todo`, slug `dependency-scan-after-merge`), once per lock-file
#          state; while that todo is open or answered, a later merge's findings are appended to it. A clean result,
#          a missing scan tool or a tool error writes nothing. The command is recognised through
#          `command_words` (`git -C dir pull` and `cd x && git merge y` included); a PowerShell call is
#          read from PowerShell's own words (Parse.commands, a backslash kept): `Set-Location ..\x; git merge y`
#          and `git -C ..\x pull` name `x`, `cd`, `chdir`, `Set-Location`, `sl`, `Push-Location` and `pushd` move
#          the folder of the calls behind them (`Push-Location`/`pushd` push the folder they leave,
#          `Pop-Location`/`popd` return to the one on top of that stack), a `Pop-Location` with an empty stack and
#          a folder that is not literal make it unknown (no note); a folder change inside a handed-on text
#          (`bash -c`, `cmd /c`, `pwsh -Command`) carries over to the calls behind it; the changed lock
#          files come from git: ORIG_HEAD..HEAD for merge and pull, the picked commits for
#          cherry-pick (only when HEAD moved in the last minutes), plus everything the tree differs
#          from HEAD in while an operation is open (MERGE_HEAD, CHERRY_PICK_HEAD, REBASE_HEAD,
#          `--no-commit`). Unmerged lock files are left out (conflict markers; the commit that ends
#          the merge is checked by the commit check). The scan itself reuses the cache and the
#          detached worker, which files the report when it is done, so the hook stays fast.
#
#          Listing the lock files with git is the only slow part of that, and it runs inside a short
#          time budget (`_NOTE_TIME_BUDGET`). On a busy machine, or after a merge that brings in
#          hundreds of lock files, the budget can run out before git has answered. The hook then
#          does not drop the scan silently: it throws the half-read listing away and hands the whole
#          listing to a detached worker (the same list-file mechanism, a "discover" request instead
#          of a path list). The worker lists the lock files without the short budget but within a
#          limit of its own (`_DISCOVER_TIME_LIMIT`), then scans and reports them like the hook
#          would have. Past that limit the worker's list stays empty and leaves no trace. If even
#          the worker cannot be started, nothing more can be done from inside a hook; the commit
#          check and the daily scan still cover those lock files. The worker trusts nothing in its
#          list file: it keeps only calls aimed at this project and only full commit ids as heads.
#
#          The worker gets its lock-file list through a file under `.act-local/security-scan-lists/`
#          (unique per run, removed afterwards), never through argv: a few hundred absolute paths
#          overrun the Windows command-line limit (WinError 206).
#
# Known limits:
#   - the state hash covers each touched lock file's *current on-disk content*, not the exact
#     staged blob a partially staged commit would record — a lock file staged and then edited
#     further, unstaged, is hashed by its edited state; accepted as rare (a lock file is staged
#     whole, not partially);
#   - same tokenizer/alias/nested-shell limits as `danger_scan.py`/`secret_scan.py`, since this
#     reuses their own commit-detection walk verbatim;
#   - two commits racing on the very same lock-file state can each spawn a worker (the marker check
#     is best-effort, not a lock) — wasteful, never wrong: both compute the same answer;
#   - the wait budget is shared with the other commit checks through the hook-wide deadline: when
#     they have used the hook's time up, a commit is refused unchecked instead of passing;
#   - the detached worker outlives the hook's own end and the end of the session (live probe,
#     Claude Code 2.1.319 on Windows, 2026-11-06: hook processes run in no job object). On Windows a
#     hook that Claude Code ends at its timeout takes its whole process tree with it, this worker
#     included (not probed elsewhere, where the worker runs in a session of its own): the running
#     marker then waits out `stale_after`, the next commit starts one fresh attempt and, if that one
#     dies too, is refused unchecked. Spawning the worker so that it escapes that tree would gain
#     little: a PreToolUse hook that times out lets its call through anyway (non-blocking error, same
#     probe); a surviving worker would only fill the cache for the next commit;
#   - the merge scan after a tool call (`note_deps_merge_scan`) only notes: it clears a dead marker
#     and returns whatever its attempt count, which resets the count (a commit after it starts again
#     at attempt 1).

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import date
from pathlib import Path
from typing import Optional, TypedDict

import actlib
import security_scan

from . import session
from .board_refresh import _base_cwd, _targets_own_project
from .command_parse import parse_for
from .command_words import _strip_command_prefix
from .common import (
    _is_worker, _pop_pending_notes, _queue_pending_note, _shell_command, _time_limit_note, _time_limit_refusal,
)
from .secret_scan import (
    _GitTimedOut,
    _check_deadline,
    _git_commit_invocations,
    _group_add_paths,
    _repo_toplevel,
    _run_git,
    _run_git_grouped,
    _GIT_TIMEOUT,
    _SAFE_SESSION_ID_RE,
    _TIME_BUDGET,
    _WHOLE_TREE_PATHSPEC,
    _resolve_dir,
)
from .powershell_targets import _ps_dir, _PsLocation
from .shell_targets import _command_name
from .worker_git_write import _first_operand, _parse_git_invocation, _resolve_dash_c_chain

__all__ = [
    "_NOTES_DIRNAME", "_ALL_LOCK_BASENAMES", "_WAIT_BUDGET", "_POLL_INTERVAL",
    "_ERROR_RETRY_SECONDS", "_WORKER_MARGIN_SECONDS", "_MIN_DETECTION_SECONDS",
    "_Outcome", "_touched_lock_files", "_readable_lock_files", "_current_cache", "_resolve_scan",
    "_note", "_note_once", "_pending_file", "_queue_note",
    "_format_finding", "_build_block_message", "_build_note_message", "_judge",
    "check_deps_scan", "note_deps_scan",
    "_LISTS_DIRNAME", "_write_list_file", "_read_list_file", "_remove_list_file", "_spawn_scan_worker",
    "run_list_worker", "_IntegrationCall", "_integration_calls", "_integration_lock_files", "_report_result",
    "note_deps_merge_scan", "_NOTE_TIME_BUDGET", "_DISCOVER_TIME_LIMIT", "_read_discovery",
]

_NOTES_DIRNAME = "deps-scan-notes"

_ALL_LOCK_BASENAMES = frozenset(
    name for names in security_scan.LOCK_FILE_NAMES.values() for name in names
)

# Time (seconds) to wait for a freshly spawned background scan's result once lock-file detection
# is done -- always capped by the hook-wide deadline (secret_scan._check_deadline), never added on
# top of what the earlier commit checks already spent (2026-09-27 review 2, m5).
_WAIT_BUDGET = 4.0
_POLL_INTERVAL = 0.15
# Below this much detection time left, the check does not even start looking (a git call that is
# cut off halfway only means fewer touched names -- better to say "not checked" plainly).
_MIN_DETECTION_SECONDS = 0.5
# A result that never really looked (tool error, missing tool) answers an immediate retry of the
# same commit for this long, then counts as a cache miss again (review 2, M4).
_ERROR_RETRY_SECONDS = 60.0
# Added to the tools' own summed timeouts (security_scan.scan_time_limit) for the running marker's
# `stale_after`: interpreter start-up, digesting and the JSON write of the worker itself.
_WORKER_MARGIN_SECONDS = 60.0


@dataclasses.dataclass
class _Outcome:
    """What `_resolve_scan` found out for one commit's touched lock files: `status` is "result"
    (with `result` set), "running" (a scan is in flight, deny once; `detail` is "retried" when a marker
    that outlived its stale limit was replaced by a fresh second attempt), "dead" (the marker of a second
    attempt outlived its stale limit too -- cleared, the commit refused unchecked), "spawn_failed" (no
    worker could be started, the commit refused) or "unhashable" (a file changed between being listed
    and being digested, fail open) or "linked" (the running marker cannot be written because
    `.act-local` or its scan-cache folder is a link or junction, `detail` names it; a scan cannot be
    handed to a worker and the hook's own time does not suffice for one, so the commit is held, not
    let through unchecked)."""
    status: str
    result: Optional[security_scan.ScanResult] = None
    detail: str = ""


def _touched_lock_files(invocation: dict, deadline: float) -> "list[str]":
    """Every **absolute, resolved path** this one commit-like invocation would actually commit
    whose basename is a known lock file (`_ALL_LOCK_BASENAMES`): staged names always; unstaged
    tracked ones too when the invocation is `-a`-shaped or follows an all-staging `git add`; for
    every `git add <path>` earlier in the same chain both a tracked file modified under that path
    and an untracked new file under it; for a `git add -A` (the whole-tree entry) every untracked
    new file in the tree. Every name git reports (`--name-only`, `ls-files --full-name`) is
    repo-root-relative and joined onto the repository's own top level, never onto the commit's
    directory, which may be a subdirectory. A commit's own `-a` never takes an untracked file, so
    none is listed for it. A git call that runs past its limit raises secret_scan._GitTimedOut (after
    the one repeat), as `danger_scan.py`/`secret_scan.py` do: fewer touched names would be a pass."""
    cwd = invocation["cwd"]
    if not Path(cwd).is_dir():
        return []

    def budget() -> float:
        return min(_GIT_TIMEOUT, deadline - time.monotonic())

    toplevel = _repo_toplevel(cwd, budget(), deadline)
    if toplevel is None:
        return []  # not a repository (git commit itself would fail): free
    base = Path(toplevel)

    # every git call runs from the top level, never from `cwd`: with `diff.relative=true` a diff
    # from a subdirectory names only the files under it -- a staged root `go.mod` would silently
    # vanish from a `cd sub && git commit` (2026-09-27 review 3, m3); the pathspecs handed in are
    # absolute or top-anchored, so the result is otherwise the same
    candidates: list[str] = []
    staged = _run_git(["diff", "--cached", "--name-only"], toplevel, budget(), deadline)
    if staged:
        candidates.extend(str(base / name) for name in staged.splitlines())

    if invocation["all"]:
        unstaged = _run_git(["diff", "--name-only"], toplevel, budget(), deadline)
        if unstaged:
            candidates.extend(str(base / name) for name in unstaged.splitlines())

    # one git call per group of add paths, never one per operand (secret_scan._group_add_paths); each
    # operand is absolute (secret_scan._resolve_pathspec) or a `:`-magic pathspec
    for forced, paths in _group_add_paths(invocation["add_paths"]):
        if paths != [_WHOLE_TREE_PATHSPEC]:
            # a magic pathspec (`:/src`) is not a file name of its own
            candidates.extend(path for path in paths if not path.startswith(":"))
            for path_diff in _run_git_grouped(["diff", "--name-only"], paths, toplevel, budget, deadline):
                if path_diff:
                    candidates.extend(str(base / name) for name in path_diff.splitlines())
        # --full-name plus the top level: the whole tree from a subdirectory too (2026-09-27
        # review 2, C2 -- a bare `ls-files` from a subdirectory stops at that subdirectory)
        ls_args = ["ls-files", "--others", "--full-name", "-z"]
        if not forced:
            ls_args.insert(2, "--exclude-standard")
        for untracked in _run_git_grouped(ls_args, paths, toplevel, budget, deadline):
            if untracked:
                candidates.extend(str(base / rel) for rel in filter(None, untracked.split("\0")))

    touched: list[str] = []
    for name in candidates:
        if Path(name).name not in _ALL_LOCK_BASENAMES:
            continue
        try:
            touched.append(str(Path(name).resolve()))  # one spelling per file, whichever git call named it
        except OSError:
            touched.append(name)
    return touched


def _readable_lock_files(
    root: Path, names: "list[str]", deadline: Optional[float] = None,
) -> "tuple[list[Path], list[str]]":
    """(`paths` to scan, root-relative names that exist but cannot be read). A name that no longer
    exists on disk -- a deleted or renamed-away lock file -- is dropped silently: there is nothing
    to scan, and waiting for a digest of it would never end (2026-09-27 review 2, M3). Past
    `deadline` (a monotonic instant, when given) nothing is returned at all: a partial list would
    be scanned and cached as if it were the whole set."""
    paths: list[Path] = []
    unreadable: list[str] = []
    for name in names:
        if deadline is not None and time.monotonic() >= deadline:
            return [], []
        path = Path(name)
        if not path.is_file():
            continue
        if security_scan.lock_file_digest(path) is None:
            unreadable.append(_display(path, root))
            continue
        paths.append(path)
    return paths, unreadable


def _display(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return str(path)


def _current_cache(root: Path, state_hash: str, today: str) -> Optional[security_scan.ScanResult]:
    """The cached answer for `state_hash` if it may still be used: from today, and either clean or
    younger than `_ERROR_RETRY_SECONDS` (review 2, M4). None for a miss -- including a record whose
    finding entries no longer match `security_scan.Finding` (an older template's cache file)."""
    data = security_scan.read_result_cache(root, state_hash)
    if data is None or data["day"] != today:
        return None
    if not data["cacheable"] and time.time() - float(data["written"]) > _ERROR_RETRY_SECONDS:
        return None
    try:
        return security_scan.result_from_dict(data["result"])
    except TypeError:
        return None


def _resolve_scan(root: Path, paths: "list[Path]", payload: dict) -> _Outcome:
    """This commit's own dependency-vulnerability answer for exactly `paths` -- see `_Outcome` for
    the possible statuses and the module docstring for the design. Never runs a scan tool in this
    process: a cache hit answers at once; otherwise the detached worker is spawned (or an already
    running one waited for) up to `_WAIT_BUDGET`, capped by the hook-wide deadline."""
    state_hash = security_scan.lock_set_digest(paths)
    if state_hash is None:
        return _Outcome("unhashable")
    today = date.today().isoformat()

    cached = _current_cache(root, state_hash, today)
    if cached is not None:
        return _Outcome("result", cached)

    lock_files = security_scan.lock_files_from_paths(paths)
    if not security_scan.available_tools():
        # nothing installed: run_scan cannot start a subprocess, it only names what is missing --
        # answered here directly, no worker (never cached either: is_clean() is False)
        return _Outcome("result", security_scan.run_scan(root, lock_files))

    now = time.time()
    marker = security_scan.read_running_marker(root, state_hash)
    attempt = 1
    retried = False
    if marker is not None and now > marker["stale_after"]:
        security_scan.clear_running_marker(root, state_hash)
        if marker["attempt"] >= 2:
            return _Outcome("dead")  # started twice, never finished: the marker is gone, the next commit starts afresh
        attempt = 2  # first death: one fresh attempt, spawned below like a first one
        retried = True
        marker = None
    if marker is None:
        stale_after = now + security_scan.scan_time_limit(lock_files) + _WORKER_MARGIN_SECONDS
        if not security_scan.write_running_marker(root, state_hash, stale_after, attempt):
            linked = actlib.link_problem(root, security_scan.running_marker_path(root, state_hash))
            if linked:
                return _Outcome("linked", detail=linked)
            return _Outcome("spawn_failed")  # a worker nobody can see would be waited for by no one
        if not _spawn_scan_worker(root, state_hash, paths, report=False):
            security_scan.clear_running_marker(root, state_hash)
            return _Outcome("spawn_failed")

    wait_until = _check_deadline(payload, _WAIT_BUDGET)
    while time.monotonic() < wait_until:
        time.sleep(min(_POLL_INTERVAL, max(0.0, wait_until - time.monotonic())))
        cached = _current_cache(root, state_hash, today)
        if cached is not None:
            return _Outcome("result", cached)
    return _Outcome("running", detail="retried" if retried else "")


# ---------------------------------------------------------------------------
# The worker gets its lock-file list through a file, never through argv: on Windows a command line
# is capped at 32,767 characters (WinError 206), and a few hundred absolute lock-file paths pass
# that. The file lives under .act-local/security-scan-lists/, is named after the state hash (for a
# "discover" request: a random request id standing in for it) plus a
# random suffix (unique per run), is read by dispatch.py's "_security-scan-worker" event and
# removed when the run is over; a leftover from a killed worker is pruned the next time one is
# written.
# ---------------------------------------------------------------------------

class _DiscoverCall(TypedDict):
    subcommand: str
    args: "list[str]"
    target: str


class _Discover(TypedDict):
    """The "discover" request of a list file: the calls to list the lock files of, and the heads
    recorded before them."""
    calls: "list[_DiscoverCall]"
    recorded: "dict[str, str]"


_HEAD_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _valid_head(value: object) -> bool:
    """True for a full commit id (SHA-1 or SHA-256) -- the only form that reaches a git call."""
    return isinstance(value, str) and _HEAD_RE.fullmatch(value) is not None


_LISTS_DIRNAME = "security-scan-lists"
_LIST_FILE_RE = re.compile(r"^[0-9a-f]{64}-[0-9a-f]{32}\.json$")
_LIST_MAX_AGE_SECONDS = 86400.0


def _lists_dir(root: Path) -> Path:
    return root / ".act-local" / _LISTS_DIRNAME


def _prune_list_files(directory: Path) -> None:
    cutoff = time.time() - _LIST_MAX_AGE_SECONDS
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for path in entries:
        try:
            if _LIST_FILE_RE.match(path.name) and path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue


def _write_list_file(
    root: Path, state_hash: str, paths: "list[Path]", report: bool, discover: Optional[_Discover] = None,
) -> Optional[Path]:
    """Writes the worker's input (`paths`, and whether the run reports its findings to the inbox)
    and returns the file, or None when it cannot be written. `discover` (see
    `_hand_off_discovery`) asks the worker to list the lock files itself instead of being given
    them."""
    directory = _lists_dir(root)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        _prune_list_files(directory)
        path = directory / f"{state_hash}-{uuid.uuid4().hex}.json"
        content: dict = {"paths": [str(item) for item in paths], "report": report}
        if discover is not None:
            content["discover"] = discover
        path.write_text(json.dumps(content, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        return None
    return path


def _own_list_file(root: Path, state_hash: str, list_file: Path) -> bool:
    """True only for a file this module wrote for `state_hash` -- a worker never reads or removes
    anything else, whatever its argv names."""
    try:
        same_dir = list_file.resolve().parent == _lists_dir(root).resolve()
    except OSError:
        return False
    return same_dir and bool(_LIST_FILE_RE.match(list_file.name)) and list_file.name.startswith(state_hash)


def _read_list_file(root: Path, state_hash: str, list_file: Path) -> "Optional[tuple[list[Path], bool]]":
    if not _own_list_file(root, state_hash, list_file):
        return None
    try:
        data = json.loads(list_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("paths"), list):
        return None
    return [Path(str(item)) for item in data["paths"]], bool(data.get("report"))


def _read_discovery(
    root: Path, state_hash: str, list_file: Path,
) -> "Optional[tuple[list[_IntegrationCall], dict[str, str]]]":
    """The integration calls and recorded heads of a "discover" list file, or None for an ordinary
    list file (or one that cannot be read). The file is not trusted: a call stays only when its
    target lies in this project (as for the hook), a recorded head only when it is a full commit id,
    so a forged file never makes the worker run git in another repository or with an option."""
    if not _own_list_file(root, state_hash, list_file):
        return None
    try:
        data = json.loads(list_file.read_text(encoding="utf-8"))
        discover = data["discover"]
        calls = [
            _IntegrationCall(str(item["subcommand"]), [str(arg) for arg in item["args"]], Path(str(item["target"])))
            for item in discover["calls"]
            if str(item["subcommand"]) in _INTEGRATION_SUBCOMMANDS
        ]
        recorded = {str(key): value for key, value in discover["recorded"].items() if _valid_head(value)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return [call for call in calls if call.target is not None and _targets_own_project(call.target, root)], recorded


def _remove_list_file(root: Path, state_hash: str, list_file: Path) -> None:
    if _own_list_file(root, state_hash, list_file):
        try:
            list_file.unlink()
        except OSError:
            pass


def _spawn_scan_worker(
    root: Path, state_hash: str, paths: "list[Path]", report: bool, discover: Optional[_Discover] = None,
) -> bool:
    """Starts the detached scan worker for `paths` with the list in a file. The launcher
    (`session._spawn_security_scan_worker`) appends its lock-path arguments to the command line as
    they are, so one argument `@<list file>` stands in for the whole list; dispatch.py reads that
    form. False (and no file left behind) when nothing could be started."""
    list_file = _write_list_file(root, state_hash, paths, report, discover)
    if list_file is None:
        return False
    if session._spawn_security_scan_worker(root, state_hash, [Path("@" + str(list_file))]):
        return True
    _remove_list_file(root, state_hash, list_file)
    return False


def run_list_worker(root: Path, state_hash: str, list_file: Path) -> int:
    """Body of the worker started with `@<list file>` (dispatch.py): reads the list, runs the same
    scan as the argv form (`session._run_security_scan_worker`), reports to the inbox when the list
    says so, and always removes the list file and the running marker afterwards. A "discover" list
    (see `_hand_off_discovery`) holds merge/pull/cherry-pick calls instead of paths: the worker lists
    the lock files itself (within `_DISCOVER_TIME_LIMIT`), scans and reports them. Always exits 0
    -- nothing observes this process's own exit code."""
    if not security_scan.is_state_hash(state_hash):
        return 0
    try:
        loaded = _read_list_file(root, state_hash, list_file)
        discovery = _read_discovery(root, state_hash, list_file) if loaded is not None else None
        if discovery is not None:
            calls, recorded = discovery
            deadline = time.monotonic() + _DISCOVER_TIME_LIMIT
            touched = _list_integration_touched(calls, deadline, recorded)
            found, _unreadable = _readable_lock_files(root, sorted(touched), deadline)
            _scan_touched(root, found, inline=True)
        elif loaded is not None:
            paths, report = loaded
            if not (report and _current_cache(root, state_hash, date.today().isoformat()) is not None):
                session._run_security_scan_worker(root, state_hash, paths)  # no answer cached yet
            if report:
                result = _current_cache(root, state_hash, date.today().isoformat())
                if result is not None:
                    _report_result(root, state_hash, result, paths)
    except Exception:  # noqa: BLE001 -- nothing else can observe a detached worker's failure
        pass
    finally:
        _remove_list_file(root, state_hash, list_file)
        security_scan.clear_running_marker(root, state_hash)
    return 0


def _note(payload: dict, message: str) -> None:
    """A note on an allowed call: printed (transcript) and queued for PostToolUse (the model)."""
    print(message)
    _queue_note(payload, message)


def _note_once(payload: dict, key: str, message: str) -> None:
    """`_note`, but only the first time this exact `key` is seen on this machine -- remembered in
    `.act-local/cache.json` (same file `checks/session.py` already keeps its own once-only notes
    in), same as e.g. `_docs_audit_note`'s "no full docs audit on record yet" note."""
    cache = actlib.read_cache()
    noted = set(cache.get("deps_scan_noted", []))
    if key in noted:
        return
    noted.add(key)
    actlib.write_cache({"deps_scan_noted": sorted(noted)})
    _note(payload, message)


def _pending_file(root: Path, session_id: str) -> Optional[Path]:
    if not _SAFE_SESSION_ID_RE.match(session_id):
        return None
    path = root / ".act-local" / _NOTES_DIRNAME / f"{session_id}.pending.json"
    return path if actlib.local_write_ok(root, path) else None  # behind a link out of the project: nothing queued


def _queue_note(payload: dict, note: str) -> None:
    """Best-effort, same reasoning as secret_scan.py's own `_queue_note`: a failed write here only
    means note_deps_scan() finds nothing later, never a reason to change what check_deps_scan
    itself decided."""
    session_id = payload.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return
    try:
        root = actlib.repo_root()
    except RuntimeError:
        return
    pending_path = _pending_file(root, session_id)
    if pending_path is not None:
        _queue_pending_note(pending_path, note, payload)


def _format_finding(finding: security_scan.Finding, accepted: "dict[str, str]") -> str:
    fixed = f" -> fix: {finding.fixed_version}" if finding.fixed_version else ""
    accepted_note = f" [accepted: {accepted[finding.advisory_id]}]" if finding.advisory_id in accepted else ""
    return (
        f"{finding.package} {finding.version} ({finding.advisory_id}, {finding.severity}){fixed}"
        f"{security_scan.range_artifact_note(finding)}{accepted_note}"
    )


def _build_block_message(findings: "list[security_scan.Finding]") -> str:
    shown = findings[:5]
    rest = len(findings) - len(shown)
    more = f" (+{rest} more)" if rest > 0 else ""
    return (
        "[act] commit held: unaccepted dependency vulnerability in "
        + "; ".join(_format_finding(f, {}) for f in shown) + more
        + " -- update the package, or accept it with a reason in "
        "docs/ai/local/security-accepted.md (a line `- <advisory-id>: <reason>`); repeating the "
        "commit unchanged does not let it through (security-check, deps)"
    )


def _build_note_message(findings: "list[security_scan.Finding]", accepted: "dict[str, str]") -> str:
    shown = findings[:5]
    rest = len(findings) - len(shown)
    more = f" (+{rest} more)" if rest > 0 else ""
    return "[act] security-check (deps): " + "; ".join(_format_finding(f, accepted) for f in shown) + more


def _judge(payload: dict, root: Path, result: security_scan.ScanResult) -> int:
    """The verdict for a finished scan: missing tools note once per machine, tool errors
    note every time, an unaccepted high/critical finding holds (exit 2), and so does a tool that
    signalled findings but whose report could not be read (`ScanResult.unreadable_reports`): nobody
    can tell what was found. A timeout or a tool that would not start stays a note, so a machine
    without network can still commit. Everything else notes."""
    accepted = security_scan.load_accepted(root)
    for missing in result.missing_tools:
        _note_once(payload, f"missing_tool:{missing}", f"[act] security-check (deps): {missing}")
    for error in result.errors:
        if error not in result.unreadable_reports:
            _note(payload, f"[act] security-check (deps): {error}")

    if result.unreadable_reports:
        print(
            "[act] commit held: dependency scan could not read a report with findings -- "
            + "; ".join(result.unreadable_reports)
            + ". See them with `python .act/scripts/security_scan.py --deps`; fix the tool, or the owner"
            " lowers `security-check` in docs/ai/config.md.",
            file=sys.stderr,
        )
        return 2

    unaccepted_high = [
        finding for finding in result.findings
        if finding.severity in ("critical", "high") and not security_scan.is_accepted(finding.advisory_id, accepted)
    ]
    if unaccepted_high:
        print(_build_block_message(unaccepted_high), file=sys.stderr)
        return 2

    other = [finding for finding in result.findings if finding not in unaccepted_high]
    if other:
        _note(payload, _build_note_message(other, accepted))
    return 0


def _check(payload: dict, root: Path, command: str) -> int:
    cwd_raw = payload.get("cwd")
    base_cwd = cwd_raw if isinstance(cwd_raw, str) and cwd_raw else str(root)
    started = time.monotonic()
    deadline = _check_deadline(payload, _TIME_BUDGET)

    def refuse_for_time() -> int:
        print(_time_limit_refusal("security-check (deps)", max(deadline - started, 0.0), "security-check"),
              file=sys.stderr)
        return 2

    try:
        shared = parse_for(payload, command)
        invocations = _git_commit_invocations(
            command, base_cwd, deadline, {}, chain_tokens=shared.chain_tokens(), parse=shared,
        )
    except _GitTimedOut:
        return refuse_for_time()  # a git alias could not be looked up in time: the call may be a commit
    if not invocations:
        return 0
    if deadline - time.monotonic() < _MIN_DETECTION_SECONDS:
        return refuse_for_time()  # a commit, and no time left to look at what it touches

    touched: set[str] = set()
    try:
        for invocation in invocations:
            if time.monotonic() >= deadline:
                return refuse_for_time()  # an invocation is still unlisted
            touched.update(_touched_lock_files(invocation, deadline))
    except _GitTimedOut:
        return refuse_for_time()
    if not touched:
        return 0  # this commit does not touch a lock file -- nothing for Art B to look at

    paths, unreadable = _readable_lock_files(root, sorted(touched))
    if unreadable:
        _note(payload, f"[act] security-check (deps): could not read {', '.join(unreadable)} -- not checked")
    if not paths:
        return 0

    outcome = _resolve_scan(root, paths, payload)
    if outcome.status == "running":
        names = ", ".join(_display(path, root) for path in paths)
        fresh = (
            " (a fresh attempt: the previous one never finished)" if outcome.detail == "retried" else ""
        )
        print(
            f"[act] security-check (deps): dependency scan running for {names}{fresh} -- commit again in a moment",
            file=sys.stderr,
        )
        return 2
    if outcome.status == "linked":
        names = ", ".join(_display(path, root) for path in paths)
        print(
            f"[act] security-check (deps): {names} cannot be scanned: {outcome.detail}, so no scan can be recorded "
            "through it -- make it a real folder, or set `security-check` to `off` in docs/ai/config.md",
            file=sys.stderr,
        )
        return 2
    if outcome.status == "dead":
        names = ", ".join(_display(path, root) for path in paths)
        print(
            f"[act] security-check (deps): the dependency scan for {names} was started twice and never finished "
            "(most likely ended together with a hook that ran out of time, or the tool hangs), so the commit is "
            "refused unchecked. Commit again to start a fresh scan; run .act/scripts/security_scan.py --deps to see "
            "whether the tool finishes on its own; to switch only the dependency scan off, set "
            "`security-check: local` in docs/ai/config.md § Checks.",
            file=sys.stderr,
        )
        return 2
    if outcome.status == "spawn_failed":
        print(
            "[act] security-check (deps): the dependency scan could not be started, so the commit is refused "
            "unchecked. Run .act/scripts/doctor.py to see what is wrong; to switch this check off, set "
            "`security-check: off` in docs/ai/config.md § Checks.",
            file=sys.stderr,
        )
        return 2
    if outcome.result is None:
        _note(payload, "[act] security-check (deps): a touched lock file changed while being read -- not checked this time")
        return 0
    return _judge(payload, root, outcome.result)


def check_deps_scan(payload: dict) -> int:
    """A `git commit`-like call is held once an unaccepted high/critical dependency vulnerability
    sits in a lock file this commit touches -- see the module docstring for the full contract.
    Applies to the orchestrator and every worker alike (no `_is_worker` gate, same as
    danger_scan.py/secret_scan.py: a vulnerable dependency is no less real coming from a worker).
    An exception below is not caught here: dispatch.py refuses the call it was to check and names the
    check (see the module docstring)."""
    config = actlib.read_config()
    level = actlib.security_check_level(config)
    if level not in ("deps", "full"):
        return 0

    shell = _shell_command(payload)
    if shell is None:
        return 0
    _tool_name, command = shell
    if "git" not in command:
        return 0

    try:
        root = actlib.repo_root()
    except RuntimeError:
        return 0

    try:
        _record_integration_heads(payload, root, command)
    except Exception:  # noqa: BLE001 -- best effort: without a record the post-call scan falls back to the reflog
        pass

    return _check(payload, root, command)


def note_deps_scan(payload: dict) -> Optional[str]:
    """PostToolUse companion for check_deps_scan's own notes -- see secret_scan.py's
    note_secret_scan for why a plain PreToolUse stdout line cannot reach the model on its own.
    Registered in dispatch.py's own _POST_TOOL_USE_NOTES."""
    session_id = payload.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None
    try:
        root = actlib.repo_root()
    except RuntimeError:
        return None
    pending_path = _pending_file(root, session_id)
    if pending_path is None:
        return None
    notes = _pop_pending_notes(pending_path, payload)
    if not notes:
        return None
    return "\n".join(notes)


# ---------------------------------------------------------------------------
# After `git merge`, `git pull` and `git cherry-pick` (PostToolUse): the lock files the command
# brought in are scanned like a commit's, but nothing is held -- the tree has already changed. A
# finding goes into the inbox as one todo for the human (only one at a time; a later merge's findings
# are appended to it); a clean result, a missing tool or a tool error
# writes nothing (the commit check and the daily scan keep reporting those). PostToolUseFailure
# runs the same note, which covers a merge that stops on conflicts.
# ---------------------------------------------------------------------------

_INTEGRATION_SUBCOMMANDS = frozenset({"merge", "pull", "cherry-pick"})
# flags that end or inspect an operation instead of bringing anything in
_INTEGRATION_SKIP_FLAGS = frozenset({"--abort", "--quit", "--skip", "--help", "-h"})
# `-n` is `--no-stat` for merge and pull, `--no-commit` only for cherry-pick
_INTEGRATION_NO_COMMIT_FLAGS = {
    "merge": frozenset({"--no-commit"}),
    "pull": frozenset({"--no-commit"}),
    "cherry-pick": frozenset({"-n", "--no-commit"}),
}
# Without a HEAD recorded before the call, only a reflog entry this young belongs to the command
# that just ran (HEAD did not move for an "Already up to date" or a merge that stopped on
# conflicts). Only the fallback: a call with a record does not depend on it.
_FRESH_SECONDS = 660.0
_REFLOG_LIMIT = 50
# HEAD recorded before a call (PreToolUse), read and removed after it, keyed by the tool call's id
_HEADS_DIRNAME = "merge-heads"
_HEADS_MAX_AGE_SECONDS = 86400.0
_RECORD_TIME_BUDGET = 2.0
_STATE_HEADS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REBASE_HEAD")
_MERGE_SUBJECT_PREFIXES = ("merge", "pull", "rebase", "commit (merge)")
_NOTE_TIME_BUDGET = 4.0
# The detached worker that took over the listing (see the module docstring) has no user waiting.
_DISCOVER_TIME_LIMIT = 120.0
_CD_NAMES = frozenset({"cd", "pushd", "chdir"})
_SEVERITY_ORDER = {name: index for index, name in enumerate(security_scan.SEVERITY_LEVELS)}


@dataclasses.dataclass
class _IntegrationCall:
    """One `git merge|pull|cherry-pick` of a command: `target` is the directory git works in -- the
    call's directory moved by every earlier `cd` of the chain, then by the call's own `-C`
    options -- or None when it cannot be told (a dynamic directory)."""
    subcommand: str
    args: "list[str]"
    target: Optional[Path]


def _integration_calls(command: str, base_cwd: str, payload: Optional[dict] = None) -> "list[_IntegrationCall]":
    """Every `git merge|pull|cherry-pick` in `command`. Found through the shared command-word
    tokenizer, never by a regex over the raw string. A PowerShell call whose line PowerShell's own reader
    tokenizes is read from its commands (Parse.commands: a backslash kept, a call inside `( )`, `$( )` or
    `{ }` a call): `cd`, `Set-Location`, `sl`, `chdir`, `Push-Location` and `pushd` move the folder of the calls
    behind them (powershell_targets._PsLocation); `Push-Location`/`pushd` push the folder they leave and
    `Pop-Location`/`popd` return to the folder on top of that stack; a `Pop-Location` with an empty stack, a folder
    that is not literal, a drive that is no single letter (`HKLM:`, `1:`) and an ambiguous parameter abbreviation
    (`Set-Location -e x`) leave it unknown (target None), as an unclear `cd` does in Bash. A location change in the text
    a call hands to `bash -c`, `cmd /c` or `pwsh -Command` (a child process) does not move the folder of the calls
    behind that place (powershell_targets._ScopedWords, the `scope` of the commands); a call inside the place sees
    it. A script block has no place of its own: a location change in its body moves the folder also when the block is
    only assigned and never run (a known limit)."""
    calls: "list[_IntegrationCall]" = []
    cwd: Optional[str] = base_cwd
    parse = parse_for(payload or {}, command)
    powershell = parse.tool_name == "PowerShell" and bool(parse.ps_words())
    location = _PsLocation(base_cwd)
    commands: list[list[str]]
    if powershell:
        commands = parse.commands()
    else:
        commands = [_strip_command_prefix(words) for words, _separator in parse.words()]
    for stripped in commands:
        if not stripped:
            continue
        if powershell:
            location.sync_scope(stripped)
            cwd = location.cwd
            if location.follow(stripped, _resolve_dir, False):
                cwd = location.cwd
                continue
        name = _command_name(stripped[0])
        if not powershell and name in _CD_NAMES:
            operand = _first_operand(stripped[1:])
            cwd = _resolve_dir(operand, cwd) if operand is not None and cwd is not None else None
            continue
        if name != "git":
            continue
        subcommand, sub_args, dash_c_dirs, _override, _alias = _parse_git_invocation(stripped[1:])
        if powershell:
            dash_c_dirs = [_ps_dir(directory) for directory in dash_c_dirs]
        if subcommand not in _INTEGRATION_SUBCOMMANDS or _INTEGRATION_SKIP_FLAGS & set(sub_args):
            continue
        if cwd is None:
            target = None
        elif dash_c_dirs:
            target = _resolve_dash_c_chain(dash_c_dirs, cwd)
        else:
            target = Path(cwd)
        calls.append(_IntegrationCall(subcommand, list(sub_args), target))
    return calls


def _git_names(args: "list[str]", toplevel: str, budget: float) -> "list[str]":
    # -z goes before `--end-of-options` (git takes options only ahead of it)
    split = args.index("--end-of-options") if "--end-of-options" in args else len(args)
    output = _run_git([*args[:split], "-z", *args[split:]], toplevel, budget)
    return [name for name in output.split("\0") if name] if output else []


def _fresh_reflog(toplevel: str, budget: float) -> "list[tuple[str, str, bool]]":
    """HEAD's newest reflog entries as (commit, subject, fresh), newest first."""
    output = _run_git(
        ["reflog", "-n", str(_REFLOG_LIMIT), "--date=unix", "--format=%H%x09%gd%x09%gs", "HEAD"],
        toplevel, budget,
    )
    entries: "list[tuple[str, str, bool]]" = []
    now = time.time()
    for line in (output or "").splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        stamp = re.search(r"\{(\d+)\}", parts[1])
        age = now - float(stamp.group(1)) if stamp else float("inf")
        entries.append((parts[0], parts[2], age <= _FRESH_SECONDS))
    return entries


def _heads_file(root: Path, tool_use_id: object) -> Optional[Path]:
    if not isinstance(tool_use_id, str) or not _SAFE_SESSION_ID_RE.match(tool_use_id):
        return None
    return root / ".act-local" / _HEADS_DIRNAME / f"{tool_use_id}.json"


def _prune_heads(directory: Path) -> None:
    cutoff = time.time() - _HEADS_MAX_AGE_SECONDS
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for entry in entries:
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink()
        except OSError:
            continue


def _record_integration_heads(payload: dict, root: Path, command: str) -> None:
    """PreToolUse side of the post-call scan: HEAD of every repository an integration call of
    `command` works in, written under the tool call's id (the harness hands the same id to the
    PostToolUse hook). With it the scan diffs against the real starting point, however long the
    command ran or whether it was started in the background -- the reflog window is only the
    fallback for a call without a record."""
    if _is_worker(payload) or not any(word in command for word in _INTEGRATION_SUBCOMMANDS):
        return
    path = _heads_file(root, payload.get("tool_use_id"))
    if path is None:
        return
    calls = _integration_calls(command, _base_cwd(payload), payload)
    if not calls:
        return
    deadline = time.monotonic() + _RECORD_TIME_BUDGET
    heads: "dict[str, str]" = {}
    for call in calls:
        if call.target is None or not _targets_own_project(call.target, root):
            continue
        toplevel = _repo_toplevel(str(call.target), min(_GIT_TIMEOUT, deadline - time.monotonic()))
        if toplevel is None or toplevel in heads:
            continue  # a chain's first call in a repository holds the starting point for all of them
        head = _run_git(["rev-parse", "-q", "--verify", "HEAD"], toplevel, min(_GIT_TIMEOUT, deadline - time.monotonic()))
        if head and head.strip():
            heads[toplevel] = head.strip()
    if time.monotonic() >= deadline:  # git was not asked (or not answered) in time: the post-call scan uses the reflog
        _queue_note(payload, _time_limit_note(
            "deps_scan", _RECORD_TIME_BUDGET,
            "the HEAD before this merge, pull or cherry-pick was not recorded for every repository; the scan "
            "of the lock files it brings in falls back to the reflog"))
    if heads and actlib.local_write_ok(root, path):
        _prune_heads(path.parent)
        security_scan._write_json(root, path, {"heads": heads, "written": time.time()})


def _take_recorded_heads(root: Path, tool_use_id: object) -> "dict[str, str]":
    """The record `_record_integration_heads` wrote for this tool call (removed on reading), or {}."""
    path = _heads_file(root, tool_use_id)
    if path is None:
        return {}
    data = actlib._read_json(path)
    if actlib.local_write_ok(root, path):  # nothing is removed through a link
        try:
            path.unlink()
        except OSError:
            pass
    heads = data.get("heads") if data else None
    if not isinstance(heads, dict):
        return {}
    return {str(key): value for key, value in heads.items() if _valid_head(value)}


def _git_dir_has_state_head(toplevel: str, budget: float) -> bool:
    """True while a merge, cherry-pick or rebase is open in `toplevel` (one git call, then plain
    file checks in the repository's own git directory -- worktrees included)."""
    output = _run_git(["rev-parse", "--git-dir"], toplevel, budget)
    if not output or not output.strip():
        return False
    git_dir = Path(toplevel) / output.strip()  # an absolute answer replaces the top level
    return any((git_dir / head).exists() for head in _STATE_HEADS)


def _integration_lock_files(
    call: _IntegrationCall, toplevel: str, deadline: float, recorded_head: Optional[str] = None,
) -> "list[str]":
    """Absolute paths of the lock files one merge/pull/cherry-pick brought into the tree at
    `toplevel`: the committed change plus, while an operation is still open (MERGE_HEAD,
    CHERRY_PICK_HEAD, REBASE_HEAD, or `--no-commit`), everything the tree differs from HEAD in. The
    committed change is HEAD against the HEAD recorded before the call when there is one;
    otherwise it comes from the reflog and only when HEAD moved within `_FRESH_SECONDS`
    (ORIG_HEAD..HEAD for merge and pull, the picked commits for cherry-pick). A lock file that is
    unmerged is left out: it holds conflict markers, no tool can read it, and the commit that
    concludes the merge is checked by the commit check."""
    def budget() -> float:
        # no per-call cap below the deadline: a git call that returns nothing then means either a
        # real failure or the deadline, and the caller tells the deadline apart by the clock
        return deadline - time.monotonic()

    names: "set[str]" = set()
    base: Optional[str] = None
    if recorded_head:
        base = recorded_head
    else:
        entries = _fresh_reflog(toplevel, budget())
        if entries and entries[0][2]:
            subject = entries[0][1]
            if call.subcommand == "cherry-pick":
                picked = 0
                while picked < len(entries) and entries[picked][2] and entries[picked][1].startswith("cherry-pick"):
                    picked += 1
                if picked and picked < len(entries):
                    base = entries[picked][0]
                elif picked:  # every fetched entry is a pick: the entry before the first one
                    before = _run_git(["rev-parse", "-q", "--verify", f"HEAD@{{{picked}}}"], toplevel, budget())
                    base = before.strip() if before and before.strip() else None
            elif subject.startswith(_MERGE_SUBJECT_PREFIXES):
                origin = _run_git(["rev-parse", "-q", "--verify", "ORIG_HEAD"], toplevel, budget())
                base = origin.strip() if origin and origin.strip() else (entries[1][0] if len(entries) > 1 else None)
    if base is not None:
        names.update(_git_names(["diff", "--name-only", "--end-of-options", base, "HEAD"], toplevel, budget()))

    state_open = _git_dir_has_state_head(toplevel, budget())
    in_progress = state_open or bool(_INTEGRATION_NO_COMMIT_FLAGS[call.subcommand] & set(call.args))
    unmerged: "set[str]" = set()
    if in_progress:
        names.update(_git_names(["diff", "--name-only", "HEAD"], toplevel, budget()))
    if state_open:
        unmerged = set(_git_names(["diff", "--name-only", "--diff-filter=U"], toplevel, budget()))

    base_path = Path(toplevel)
    found: "list[str]" = []
    for name in sorted(names - unmerged):
        if Path(name).name not in _ALL_LOCK_BASENAMES:
            continue
        path = base_path / name
        try:
            found.append(str(path.resolve()))
        except OSError:
            found.append(str(path))
    return found


def _reported_marker(root: Path, state_hash: str) -> Path:
    return security_scan.cache_dir(root) / f"{state_hash}.reported.json"


def _unaccepted_findings(root: Path, result: security_scan.ScanResult) -> "list[security_scan.Finding]":
    """The findings of `result` no accepted advisory covers, most severe first."""
    accepted = security_scan.load_accepted(root)
    return sorted(
        (f for f in result.findings if not security_scan.is_accepted(f.advisory_id, accepted)),
        key=lambda f: _SEVERITY_ORDER.get(f.severity, len(_SEVERITY_ORDER)),
    )


def _claim_reported_marker(marker: Path) -> bool:
    """Creates the marker atomically (O_EXCL): True for the one caller that made it, False when it
    exists already or cannot be created -- two hooks on the same state never both report."""
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:  # FileExistsError included
        return False
    try:
        os.write(fd, (json.dumps({"written": time.time()}) + "\n").encode("ascii"))
    except OSError:
        pass  # an empty marker still claims the state
    finally:
        os.close(fd)
    return True


_SCAN_TODO_SLUG = "dependency-scan-after-merge"
_SCAN_TODO_SUFFIX = f"-{_SCAN_TODO_SLUG}.md"


def _open_scan_todo(root: Path) -> Optional[Path]:
    """The todo of this kind in the inbox whose header status is open or answered (first by name), else
    None -- a todo with status done is finished and does not block a new one."""
    inbox = root / actlib.INBOX_DIR
    for path in sorted(inbox.glob(f"*{_SCAN_TODO_SUFFIX}")) if inbox.is_dir() else []:
        try:
            head = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found = re.search(r"^status:\s*(\w+)", head, re.MULTILINE)
        if found and found.group(1) in ("open", "answered"):
            return path
    return None


def _append_section(path: Path, section: str) -> None:
    """Appends `section` to the entry as UTF-8, its line endings kept."""
    raw = path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    if not raw.endswith("\n"):
        raw += newline
    path.write_bytes((raw + section.replace("\n", newline)).encode("utf-8"))


def _report_result(root: Path, state_hash: str, result: security_scan.ScanResult, paths: "list[Path]") -> bool:
    """One inbox todo for the human for the unaccepted findings in `result`; False (nothing written) for
    a clean result, only accepted findings, a state already reported (the marker never expires: the
    same lock-file state is reported once), or a failed write -- which releases the marker again. A todo
    of this kind that is open or answered (found by its name's ending) gets the findings as a dated
    section appended instead of a second todo; one with status done does not count. A
    tool that signalled findings with an unreadable report is reported like a finding."""
    findings = _unaccepted_findings(root, result)
    unreadable = result.unreadable_reports
    if not findings and not unreadable:
        return False
    marker = _reported_marker(root, state_hash)
    # behind a link out of the project no marker is made (actlib.local_write_ok): the state is then reported
    # without one, so it may be reported again after a later merge, never lost
    if marker.exists() or (actlib.local_write_ok(root, marker) and not _claim_reported_marker(marker)):
        return False
    try:
        import entries  # deferred: only a run that has something to report needs it
        names = [_display(path, root) for path in paths]
        shown_files = ", ".join(names[:10]) + (f" (+{len(names) - 10} more)" if len(names) > 10 else "")
        lines = "\n".join(f"- {_format_finding(finding, {})}" for finding in findings[:20])
        more = f"\n- (+{len(findings) - 20} more)" if len(findings) > 20 else ""
        unread = (
            "Reports with findings that could not be read (the tool's exit code means findings):\n"
            + "\n".join(f"- {report}" for report in unreadable) + "\n\n"
        ) if unreadable else ""
        body = (
            "The lock files that `git merge`, `git pull` or `git cherry-pick` just brought in were scanned "
            "for known vulnerabilities (`security-check: deps`). Nothing was blocked.\n\n"
            f"Lock files checked: {shown_files}\n\n"
            + (f"Unaccepted findings:\n{lines}{more}\n\n" if findings else "")
            + unread +
            "Update the package, or accept an advisory with a reason in "
            "`docs/ai/local/security-accepted.md` (a line `- <advisory-id>: <reason>`). "
            "The commit check holds an unaccepted high or critical finding in a lock file a commit touches. "
            "Rescan with `python .act/scripts/security_scan.py --deps`.\n"
        )
        count = len(findings)
        unread_count = (
            f", {len(unreadable)} unreadable report{'s' if len(unreadable) != 1 else ''}" if unreadable else ""
        )
        existing = _open_scan_todo(root)
        if existing is not None:
            section = (
                f"\n## Later merge ({date.today().isoformat()}): {shown_files}, "
                f"{count} unaccepted finding{'s' if count != 1 else ''}{unread_count}\n\n"
                + (f"{lines}{more}\n\n" if findings else "") + unread
            )
            with entries._EntriesLock(root):  # the lock entries.py takes for a write
                _append_section(existing, section)
            return True
        entries.create_todo(
            root,
            f"Dependency scan after merge: {count} unaccepted finding{'s' if count != 1 else ''}{unread_count}",
            body=body, slug=_SCAN_TODO_SLUG,
        )
    except Exception:  # noqa: BLE001 -- best effort: a failed report must never disturb the hook chain
        try:
            if actlib.local_write_ok(root, marker):
                marker.unlink()
        except OSError:
            pass
        return False
    return True


def _list_integration_touched(
    calls: "list[_IntegrationCall]", deadline: float, recorded: "dict[str, str]",
) -> "set[str]":
    """The lock files `calls` brought into their repositories. Past `deadline` git is not asked any
    more and the answer is incomplete -- the caller reads the clock to know."""
    touched: "set[str]" = set()
    for call in calls:
        if call.target is None:
            continue
        toplevel = _repo_toplevel(str(call.target), deadline - time.monotonic())
        if toplevel is None:
            continue
        touched.update(_integration_lock_files(call, toplevel, deadline, recorded.get(toplevel)))
    return touched


def _hand_off_discovery(root: Path, calls: "list[_IntegrationCall]", recorded: "dict[str, str]") -> bool:
    """The listing did not finish inside the hook's budget: the detached worker redoes it from the
    calls, with no short budget, and goes on to scan and report. The request id stands in for the
    state hash the worker normally gets (the real one is not known before the listing). False when
    no worker could be started."""
    request_id = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    discover: _Discover = {
        "calls": [
            {"subcommand": call.subcommand, "args": call.args, "target": str(call.target)} for call in calls
        ],
        "recorded": recorded,
    }
    return _spawn_scan_worker(root, request_id, [], report=True, discover=discover)


def _scan_touched(root: Path, paths: "list[Path]", inline: bool) -> None:
    """Scans `paths` (cache first, then a running marker, then a scan) and reports an unaccepted
    finding. `inline` runs the scan in this process -- for the detached worker; the hook hands the
    scan and the report to a further worker instead."""
    if not paths:
        return
    state_hash = security_scan.lock_set_digest(paths)
    if state_hash is None or _reported_marker(root, state_hash).exists():
        return

    cached = _current_cache(root, state_hash, date.today().isoformat())
    if cached is not None:
        if _unaccepted_findings(root, cached) or cached.unreadable_reports:
            if inline:
                _report_result(root, state_hash, cached, paths)
            else:
                # the inbox write can wait on the entries lock: the detached worker does it, not this hook
                _spawn_scan_worker(root, state_hash, paths, report=True)
        return
    now = time.time()
    marker = security_scan.read_running_marker(root, state_hash)
    if marker is not None:
        if now > marker["stale_after"]:
            security_scan.clear_running_marker(root, state_hash)
        return  # a scan of exactly this state is in flight (or was dead -- the next call spawns afresh)
    lock_files = security_scan.lock_files_from_paths(paths)
    stale_after = now + security_scan.scan_time_limit(lock_files) + _WORKER_MARGIN_SECONDS
    if not security_scan.write_running_marker(root, state_hash, stale_after):
        return
    if inline:
        try:
            session._run_security_scan_worker(root, state_hash, paths)
            result = _current_cache(root, state_hash, date.today().isoformat())
            if result is not None:
                _report_result(root, state_hash, result, paths)
        finally:
            security_scan.clear_running_marker(root, state_hash)
    elif not _spawn_scan_worker(root, state_hash, paths, report=True):
        security_scan.clear_running_marker(root, state_hash)


def _scan_after_integration(payload: dict) -> Optional[str]:
    """The scan after an integration call; the note of a time limit nothing could take over, else None."""
    if _is_worker(payload):
        return None  # a worker's git access is read-only; it never brings anything in
    shell = _shell_command(payload)
    if shell is None:
        return None
    command = shell[1]
    if "git" not in command or not any(word in command for word in _INTEGRATION_SUBCOMMANDS):
        return None
    if actlib.security_check_level(actlib.read_config()) not in ("deps", "full"):
        return None
    try:
        root = actlib.repo_root().resolve()
    except (RuntimeError, OSError):
        return None
    recorded = _take_recorded_heads(root, payload.get("tool_use_id"))
    calls = _integration_calls(command, _base_cwd(payload), payload)
    if not calls or not security_scan.available_tools():
        return None
    own = [call for call in calls if call.target is not None and _targets_own_project(call.target, root)]
    if not own:
        return None

    deadline = time.monotonic() + _NOTE_TIME_BUDGET
    touched = _list_integration_touched(own, deadline, recorded)
    paths, _unreadable = _readable_lock_files(root, sorted(touched), deadline)
    if time.monotonic() >= deadline:
        # git may not have answered in time: the listing above can be incomplete, so it is not used
        if _hand_off_discovery(root, own, recorded):
            return None  # the detached worker redoes the listing and reports a finding in the inbox
        return _time_limit_note(
            "deps_scan", _NOTE_TIME_BUDGET,
            "the lock files this merge, pull or cherry-pick brought in were not looked at and no background scan "
            "could be started")
    _scan_touched(root, paths, inline=False)
    return None


def note_deps_merge_scan(payload: dict) -> Optional[str]:
    """PostToolUse (and PostToolUseFailure) companion for a `git merge|pull|cherry-pick`: scans the
    lock files it brought in, in the background, and files a finding as a todo in the inbox. Returns a
    note only when the time limit ran out and no background worker could take over -- the inbox is
    the channel otherwise -- and never blocks. Registered in dispatch.py's own
    _POST_TOOL_USE_NOTES; an exception here is logged and skipped by the caller."""
    return _scan_after_integration(payload)
