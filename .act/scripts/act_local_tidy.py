#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Keeps `.act-local/` small. Throwaway material (probes, scratch projects, old backups,
#          leftovers of earlier versions) piles up there without limit; this module decides what
#          goes and removes it. Rules:
#            - `.act-local/tmp/`: every entry older than 7 days that belongs to no open task;
#            - `.act-local/backup/`: all but the newest 5 backups;
#            - `.act-local/pyc/`: a folder of the compiled-module cache whose source folder no longer exists
#              (a moved project, a replaced Python install), when nothing in it is newer than 7 days; and a
#              single `<name>.cpython-NNN.pyc` (or `.opt-N`) file of another interpreter version than the
#              running one, when it is older than 7 days;
#            - every other entry directly under `.act-local/` that no template script creates
#              (KNOWN_ENTRIES below): same conditions as a `tmp/` entry. Known entries are never
#              removed by this rule. Two kinds of unknown entry stay whatever their age: an env file (`.env`,
#              `.env.<x>`, `<x>.env`, any letter case) or a folder holding one at any depth, and an entry whose
#              path `.act-local/<name>` stands in a document (*.md in the project root and below docs/, but not
#              docs/ai/work/ or docs/ai/inbox/, nor node_modules or dot folders). An unreadable document or folder keeps the entry. The listing
#              names each with its reason; `tmp/` entries are not covered.
#          "Age" is the newest mtime of anything inside an entry (links are not followed), so an
#          entry that is still written to stays. An entry "belongs to an open task" when its name
#          equals an open task id or starts with it followed by a non-digit (`<id>-x` belongs to the
#          task, `<id>0-x` does not; case-insensitive). `act-local-keep` in docs/ai/config.md § Checks
#          lists patterns (relative to `.act-local/`) that are never removed; `act-local-tidy`
#          there switches the check: `block` removes, `warn` only reports, `off` skips. Removal is
#          allowed only on a calendar day after the day a report-only result was shown to the human
#          (state key `reported`): until then a run only reports. If `.act-local` is itself a link
#          nothing is touched. A task without an `id:` line in its header (team mode before
#          `assign`) protects no folder.
#          A folder under `.act-local/tmp/` that is, or contains, the `dir` of a live test server registered by
#          test_env.py (`.act-local/test-env/`) is never removed, whatever the age and whichever way it is asked for:
#          a line names the folder, the port and the command that stops the server. The same holds when the registered
#          process is gone but something still listens on the entry's port (the line says so; only that port is asked).
#          `--task` also keeps the folder of an entry that was dead with a listening port before its own tidy dropped
#          the entry; `--folder` runs no tidy, so it needs no such memory.
#          Only when `.act-local/test-env/`
#          exists is test_env imported; if that fails, a line says so and every folder stays (its state is unknown),
#          the run itself goes on.
#          The session start runs this once a day in a detached process (hooks/checks/session.py); that run also drops
#          the registered test servers whose process is gone, and ends no process. The CLI does the same by hand;
#          `--task` stops the registered test servers of that task and every expired one first and then removes the
#          task's folders after its commit; `--folder` removes one dated or task folder, also of an open task.
# Usage:   python .act/scripts/act_local_tidy.py            (= --list: the plan, writes nothing)
#          python .act/scripts/act_local_tidy.py --apply    (remove per plan, as the config allows)
#          python .act/scripts/act_local_tidy.py --task <id>  (stop the task's and every expired test server, then
#                                                              remove tmp/<id> and tmp/<id>-*, any age)
#          python .act/scripts/act_local_tidy.py --folder <YYYYMMDD>-<slug>|<task-id>-<slug>
#                                                             (remove exactly tmp/<name>, any age)
# Writes:  removes entries under .act-local/ only; state, result and lock files in .act-local/
#          (act-local-tidy.json, act-local-tidy-result.json, act-local-tidy.lock). Never touches
#          anything outside. `--task` ends the test servers of that task and the expired ones (through test_env.py) and
#          drops dead entries of `.act-local/test-env/`, as does the daily run (it ends nothing).
# Exit:    0 normally, 1 when an entry could not be removed, 2 on a usage error (a `--folder` name that is neither
#          `<YYYYMMDD>-<slug>` nor `<task-id>-<slug>`, a `--task` value that is not a task id).

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import stat
import sys
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import actlib  # noqa: E402

MAX_AGE_DAYS = 7
KEEP_BACKUPS = 5
STATE_NAME = "act-local-tidy.json"
RESULT_NAME = "act-local-tidy-result.json"
LOCK_NAME = "act-local-tidy.lock"
LOCK_STALE_SECONDS = 3600
LINK_NOTE = "skipped: .act-local is a link"

# Entries directly under .act-local/ that template scripts create (fnmatch, case-insensitive). Anything
# else there is "unknown". Where each one comes from:
KNOWN_ENTRIES: tuple[str, ...] = (
    "tmp",                      # this module: throwaway folders per task (handled by the tmp rule)
    "backup",                   # update.py: <YYYYmmdd-HHMMSS>/ copies of reset skill/role files (newest 5 kept)
    "notes",                    # rules: briefs and fetched notes (R-cost-delegate, R-safe-foreign-text)
    "state",                    # entries.py / board.py: working-state lines per task
    "adopt",                    # adopt*.py: state, tables, rescued and aborted copies
    "import", "export",         # import/export scripts
    "feedback",                 # feedback.py: state, outbox entries, sent protocol
    "learn",                    # learning record per topic, kept for the `teach` package's act-teach skill (owner data)
    "packages",                 # packages.py: package folders resting before they are installed
    "package-notes",            # hooks/dispatch.py: once-per-session marker folder of the package notes (it prunes it itself)
    "usage",                    # hooks/checks/usage.py: event files
    "session-state",            # hooks/statusline.py: <session id>.json per session (window; it prunes old ones itself)
    "incidents.*",              # incidents.py: the incident log (events and the delivered offset)
    "update-channel-hint",      # update.py: marker for the release-channel hint
    "update-plan.json",         # update.py: what --plan showed (commit), read by the next real run, removed after it
    "migration-*-paths.json",   # update.py: paths an aborted migration changed, committed by the next update, then removed
    "done-entries-hint",        # retired marker of an old session-start note; stays known so old files are not "unknown"
    "*.template.md",            # init.py: rescue copies of root entry files (<stem>.template.md)
    "outside-allow",            # adopt scripts: marker read by the outside-root check
    "status-poll",              # hooks/checks/status_poll.py
    "worker-caps",              # hooks/checks/worker_cap.py
    "worker-scopes",            # hooks/checks/write_scope.py, worker_scope_overlap.py
    "protected-watch",          # hooks/checks/protected_watch.py: snapshot, copies, kept versions, queued notes
    "worker-run-watch",         # hooks/checks/worker_run_watch.py: per-call snapshots, main-session activity marker
    "test-env",                 # test_env.py: one entry (slot-<n>.json) and one log per started test server
    "model-switch",             # hooks/checks/model_switch.py: read offsets per transcript
    "danger-scan-hints",        # hooks/checks/danger_scan.py
    "encoding-hints",           # hooks/checks/encoding_hint.py
    "throwaway-hints",          # hooks/checks/throwaway_place.py
    "commit-hash-hints",        # hooks/checks/commit_hashes.py
    "secret-scan-notes",        # hooks/checks/secret_scan.py
    "deps-scan-notes",          # hooks/checks/deps_scan.py
    "merge-heads",              # hooks/checks/deps_scan.py
    "security-scan-cache",      # security_scan.py
    "security-scan-lists",      # hooks/checks/deps_scan.py
    "security-scan-check.json", "security-scan-result.json",   # hooks/checks/session.py
    "update-check.json", "update-check-result.json",           # hooks/checks/session.py
    "update-check-timeout.json",                               # hooks/checks/session_update.py (time-limit marker)
    "update-check-cache.json",                                 # hooks/checks/session_update.py: tags and package indexes, read by board.py
    "advisories.git",           # advisory.py: bare repository the advisories branch is fetched into
    "advisories.json", "advisories-state.json",                # advisory.py: cache and check state
    "advisories-seen.json", "advisories-ack.json",             # advisory.py: todos/warnings shown, acknowledgements
    "update-tmp",               # update.py
    "pyc",                      # hooks/hook_cache.py (start.py, dispatch.py): compiled-module cache (sys.pycache_prefix)
    "hook-timeouts.jsonl", "hook-timeouts.offset", "hook-python",  # hook commands: records of a time limit, mark of a hang
    "hook-stacks.log",          # hooks/dispatch.py: stack dump shortly before the time limit
    "check-failures",           # hooks/dispatch.py: failure texts of skipped checks, queued for PostToolUse
    "template-dev",             # marker: this checkout builds the template (init.py refuses to convert it)
    "identity.json", "cache.json", "last-applied.json",        # actlib.py
    "tips.json", "usage.json", "context-hint.json",            # hooks/checks/tips.py, usage.py, context_hint.py
    "whiteboard-seen.json", "ideas-seen.json",                 # whiteboard.py (ideas-seen.json: its former name)
    "tier-proposals.json",                                     # doctor.py
    "config-scaffold.json",                                    # doctor.py: scaffold state whose missing settings were filed
    "rework-proposals.json", "denial-proposals.json",   # doctor.py: the day the rework-reason / auto-mode question was last filed
    "outside-root-note.json",   # hooks/checks/session.py
    "session-start.txt",        # hooks/checks/session.py: the whole session-start output
    "log-state.json", "log-state.lock", "entries.lock",        # log.py, entries.py
    "board-*.md", "inbox-*.md",  # board.py: generated views per branch / identity
    STATE_NAME, RESULT_NAME, LOCK_NAME,    # this module
)

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_FOLDER_RE = re.compile(r"^\d{8}-[a-z0-9][a-z0-9-]*$")
_TASK_FOLDER_RE = re.compile(r"^[TBQUtbqu][0-9]+[A-Za-z]?-[A-Za-z0-9][A-Za-z0-9-]*$")
_ENV_NAME_RE = re.compile(r"^(?:\.env(?:\..+)?|.+\.env)$", re.IGNORECASE | re.DOTALL)
_DOC_FOLDER = "docs"
_DOC_SKIPPED = ("docs/ai/work", "docs/ai/inbox")    # an entry is mentioned there in passing
_DOC_SKIPPED_NAMES = ("node_modules",)              # and folders whose name starts with a dot: not the project's text
_NAMES_SHOWN = 5
_NAME_SHOWN_LENGTH = 60
TEST_ENV_FOLDER = "test-env"
STOP_COMMAND = "python .act/scripts/test_env.py stop"
_BACKUP_NAME_RE = re.compile(r"^(\d{8}-\d{6})(?:-(\d+))?$")
_TASK_ID_RE = re.compile(r"^[A-Za-z]+\d+[A-Za-z]?$")
_ID_LINE_RE = re.compile(r"^id:\s*(\S+)", re.IGNORECASE | re.MULTILINE)
_STATUS_LINE_RE = re.compile(r"^status:\s*(\S+)", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class TidyItem:
    path: Path      # absolute, inside .act-local/
    kind: str       # "tmp" | "backup" | "pyc" | "unknown"
    files: int
    size: int       # bytes
    newest: float   # newest mtime inside, epoch seconds


# ---------------------------------------------------------------------------
# Filesystem helpers (links are never followed)
# ---------------------------------------------------------------------------

def _fs(path: Path | str) -> str:
    """Path for filesystem calls; on Windows with the extended-length prefix so deep trees (node_modules)
    do not hit the 260-character limit."""
    text = os.path.abspath(str(path))
    if sys.platform == "win32" and not text.startswith("\\\\?\\"):
        text = "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text
    return text


def _is_link_stat(st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _scan(path: Path, stop_after: Optional[float] = None) -> tuple[int, int, float]:
    """(files, bytes, newest mtime) of `path`; a link counts as one file of size 0 and is not entered.
    With `stop_after` the walk ends as soon as something newer than it is found: the entry is kept then, so
    the counts (incomplete in that case) are not needed and `newest` alone is meaningful."""
    try:
        st = os.lstat(_fs(path))
    except OSError:
        return 0, 0, 0.0
    if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
        return 1, (0 if _is_link_stat(st) else st.st_size), st.st_mtime
    files, size, newest = 0, 0, st.st_mtime
    if stop_after is not None and newest > stop_after:
        return files, size, newest
    stack = [_fs(path)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            try:
                est = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            newest = max(newest, est.st_mtime)
            if stop_after is not None and newest > stop_after:
                return files, size, newest
            if _is_link_stat(est):
                files += 1
            elif stat.S_ISDIR(est.st_mode):
                stack.append(entry.path)
            else:
                files += 1
                size += est.st_size
    return files, size, newest


def _clear_readonly(path: str) -> None:
    """Clears the read-only bit of a file or folder; never of a link (chmod would follow it to the target,
    possibly outside the project)."""
    try:
        if _is_link_stat(os.lstat(path)):
            return
        if os.chmod in os.supports_follow_symlinks:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD, follow_symlinks=False)
        else:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        _clear_readonly(path)
        os.unlink(path)
    except IsADirectoryError:
        os.rmdir(path)
    except OSError:
        # a directory link on Windows
        try:
            os.rmdir(path)
        except OSError:
            _clear_readonly(path)
            os.rmdir(path)


def _remove_tree(path: str) -> None:
    """Remove `path` (already an extended, absolute string). Links are removed as links."""
    st = os.lstat(path)
    if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
        _unlink(path)
        return
    with os.scandir(path) as it:
        children = list(it)
    errors: list[str] = []
    for child in children:
        try:
            _remove_tree(child.path)
        except OSError as exc:
            errors.append(f"{child.name}: {exc.__class__.__name__}")
    if errors:
        raise OSError("; ".join(errors[:3]))
    try:
        os.rmdir(path)
    except PermissionError:
        _clear_readonly(path)
        os.rmdir(path)


def _pyc_sources(root: Path) -> list[str]:
    """Absolute paths of the sources whose compiled cache lives under `.act-local/pyc/`: the project and
    the running Python."""
    return [os.path.abspath(source) for source in (str(root), sys.prefix, sys.executable, os.__file__)]


def _source_roots(root: Path) -> list[str]:
    """The roots a compiled-cache path is resolved against: on Windows the drives of the project and of
    the running Python (the cache drops the drive letter, so a folder is looked up on each), plus `\\\\`
    when one of them is a UNC share (the cache keeps `server/share` and drops only the leading
    separators), else `/`. Only these drives are asked: a disconnected network drive can stall a lookup
    for seconds."""
    if sys.platform != "win32":
        return ["/"]
    roots: list[str] = []
    for source in _pyc_sources(root):
        drive = os.path.splitdrive(source)[0].upper()
        if not drive:
            continue
        candidate = "\\\\" if drive.startswith("\\\\") else drive + "\\"
        if candidate not in roots:
            roots.append(candidate)
    return roots


def _live_pyc_prefixes(root: Path) -> set[str]:
    """Every leading part, as a path relative to `pyc/` (lower case, `/`), of the sources in
    _pyc_sources(): such a folder is never stale, even where the part alone is no folder (a UNC server
    name `\\\\server` without its share)."""
    prefixes: set[str] = set()
    for source in _pyc_sources(root):
        drive, tail = os.path.splitdrive(source)
        if sys.platform == "win32" and drive.startswith("\\\\"):
            tail = drive + tail
        parts = [part for part in tail.replace("\\", "/").split("/") if part]
        for end in range(1, len(parts) + 1):
            prefixes.add("/".join(parts[:end]).lower())
    return prefixes


def _stale_pyc_dirs(root: Path) -> list[tuple[Path, str]]:
    """(folder, path relative to pyc/) of the topmost folders under `.act-local/pyc/` whose source folder
    (the same path below a root of _source_roots()) does not exist. Links are not entered."""
    base = root / ".act-local" / "pyc"
    roots = _source_roots(root)
    live = _live_pyc_prefixes(root)
    stale: list[tuple[Path, str]] = []
    stack: list[tuple[Path, str]] = [(base, "")]
    while stack:
        folder, rel = stack.pop()
        try:
            children = sorted(os.scandir(_fs(folder)), key=lambda e: e.name)
        except OSError:
            continue
        for child in children:
            try:
                st = child.stat(follow_symlinks=False)
            except OSError:
                continue
            if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
                continue
            child_rel = f"{rel}/{child.name}" if rel else child.name
            if child_rel.lower() in live or any(os.path.isdir(os.path.join(r, child_rel)) for r in roots):
                stack.append((folder / child.name, child_rel))
            else:
                stale.append((folder / child.name, child_rel))
    return stale


_PYC_FILE_RE = re.compile(r"^.+\.(cpython-\d+)(?:\.opt-\d+)?\.pyc$")


def _foreign_pyc_files(root: Path, skip: Iterable[Path], limit: float) -> list[TidyItem]:
    """Compiled files under `.act-local/pyc/` written by another CPython version than the running one
    (`sys.implementation.cache_tag`) and not newer than `limit`; they stay behind after an interpreter
    upgrade. Links are neither entered nor taken, folders in `skip` (removed whole) are not entered."""
    tag = sys.implementation.cache_tag
    skipped = {str(p) for p in skip}
    found: list[TidyItem] = []
    stack: list[Path] = [root / ".act-local" / "pyc"]
    while stack:
        folder = stack.pop()
        try:
            children = sorted(os.scandir(_fs(folder)), key=lambda e: e.name)
        except OSError:
            continue
        for child in children:
            try:
                st = child.stat(follow_symlinks=False)
            except OSError:
                continue
            if _is_link_stat(st):
                continue
            path = folder / child.name
            if stat.S_ISDIR(st.st_mode):
                if str(path) not in skipped:
                    stack.append(path)
                continue
            match = _PYC_FILE_RE.match(child.name)
            if match and match.group(1) != tag and st.st_mtime <= limit:
                found.append(TidyItem(path, "pyc", 1, st.st_size, st.st_mtime))
    return found


def base_is_link(root: Path) -> bool:
    """True when `.act-local` itself is a link or junction: the tidy then does nothing, since every path
    below it would lead outside the project."""
    try:
        return _is_link_stat(os.lstat(_fs(root / ".act-local")))
    except OSError:
        return False


def _base_usable(root: Path) -> bool:
    """`.act-local` is a real directory (not a link)."""
    try:
        st = os.lstat(_fs(root / ".act-local"))
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not _is_link_stat(st)


def _inside_tidy_dir(root: Path, path: Path) -> bool:
    """True when `path` is a direct or deeper child of .act-local/ (its parent resolved, the entry itself
    not: a link is judged by where it sits, never by where it points). False when `.act-local` itself is
    a link: it must resolve to where it sits."""
    plain = root.resolve() / ".act-local"
    try:
        base = (root / ".act-local").resolve()
        if base != plain:
            return False
        parent = path.parent.resolve()
    except OSError:
        return False
    if path.name in ("", ".", ".."):
        return False
    return parent == base or base in parent.parents


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def _keep_patterns(config: dict[str, str]) -> list[str]:
    raw = config.get("act-local-keep", "").strip().strip("`").strip()
    if not raw or raw.lower() == "none":
        return []
    return [p.strip().strip("`").strip().replace("\\", "/").strip("/").lower() for p in raw.split(",") if p.strip()]


def _real(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(path))


class _LiveServers:
    """The live test servers registered under `.act-local/test-env/` (test_env.py), read at the first question.
    Only when that folder exists is test_env imported. A failure there is told once and from then on every folder
    counts as held: its state is unknown, so it stays. Lines go into `notes` (dropped when it is None)."""

    def __init__(self, root: Path, notes: Optional[list[str]],
                 earlier: Optional[list[tuple[str, int]]] = None) -> None:
        self._root = root
        self._notes = notes
        self._earlier = earlier or []  # (dir, port) of entries found orphaned before a tidy dropped them
        self._loaded = False
        self._unknown = False
        self._dirs: list[tuple[str, int, bool]] = []  # (dir, port, registered process gone but port in use)

    def _say(self, line: str) -> None:
        if self._notes is not None:
            self._notes.append(line)

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not (self._root / ".act-local" / TEST_ENV_FOLDER).is_dir():
            return
        try:
            import test_env
            for entry in test_env.load_entries(self._root):
                if not entry.dir.strip():
                    continue
                orphan = False
                if not test_env.entry_alive(entry):
                    # the registered process is gone: the folder still stays while something listens on the
                    # entry's port (a child of the root may serve on); only that one port is asked
                    if not test_env.port_listening(entry.port):
                        continue
                    orphan = True
                path = Path(entry.dir)
                self._dirs.append((_real(path if path.is_absolute() else self._root / path), entry.port, orphan))
            for directory, port in self._earlier:
                # the entry is gone (a tidy dropped it), the port may still be served by a child of its root
                if test_env.port_listening(port) and all(d != directory or p != port for d, p, _ in self._dirs):
                    self._dirs.append((directory, port, True))
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - whatever goes wrong there must not stop the run
            self._unknown = True
            self._say(f"act-local-tidy: .act-local/{TEST_ENV_FOLDER} cannot be read ({exc.__class__.__name__}: {exc}): "
                      "a folder whose state is unknown stays")

    def holds(self, folder: Path, label: str) -> bool:
        """True when a live registered server runs from `folder` (its `dir` is the folder or lies inside it), or when
        the servers cannot be read. Names the folder, the port and the stop command in `notes`."""
        self._load()
        if self._unknown:
            return True
        here = _real(folder)
        held = False
        for directory, port, orphan in self._dirs:
            if directory == here or directory.startswith(here + os.sep):
                held = True
                what = ("the registered process is gone, but the port is still in use" if orphan
                        else "a registered test server runs from it")
                self._say(f"act-local-tidy: kept {label}: {what} (port {port}); "
                          f"stop it with: {STOP_COMMAND} {port}")
        return held


def _tidy_servers(root: Path, task: Optional[str], stop: bool) -> list[str]:
    """`test_env.tidy` for the registered test servers, only when `.act-local/test-env/` exists: with `stop`, a
    task's servers (and the expired ones) are ended by the script's own checks; without it only entries whose
    process is gone are dropped. The report lines; a failure becomes one line, never an exception."""
    if not (root / ".act-local" / TEST_ENV_FOLDER).is_dir():
        return []
    try:
        import test_env
        return [f"act-local-tidy: test-env: {line}" for line in test_env.tidy(root, task=task, stop=stop)]
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - see _LiveServers._load
        return [f"act-local-tidy: .act-local/{TEST_ENV_FOLDER} could not be tidied ({exc.__class__.__name__}: {exc})"]


def _orphans_before_tidy(root: Path) -> list[tuple[str, int]]:
    """(real dir, port) of the registered entries whose process is gone while their port still listens. Taken before
    a tidy drops such entries: a child of a dead root is no longer provably the script's own, so it is not stopped,
    yet it still serves from the entry's `dir`. Empty when nothing is registered or the entries cannot be read."""
    if not (root / ".act-local" / TEST_ENV_FOLDER).is_dir():
        return []
    found: list[tuple[str, int]] = []
    try:
        import test_env
        for entry in test_env.load_entries(root):
            if not entry.dir.strip() or test_env.entry_alive(entry) or not test_env.port_listening(entry.port):
                continue
            path = Path(entry.dir)
            found.append((_real(path if path.is_absolute() else root / path), entry.port))
    except (Exception, SystemExit):  # noqa: BLE001 - the later read says so when the entries cannot be read
        return []
    return found


def _kept(rel: str, patterns: Iterable[str]) -> bool:
    """True when a pattern matches the entry's relative path or any parent of it (`tmp` keeps `tmp/x`), or
    names something below it (`mydata/important` keeps all of `mydata`: removing the entry would delete it)."""
    parts = rel.lower().split("/")
    prefixes = ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]
    for pattern in patterns:
        if any(fnmatch.fnmatchcase(prefix, pattern) for prefix in prefixes):
            return True
        segments = pattern.split("/")
        if len(segments) > len(parts) and fnmatch.fnmatchcase(prefixes[-1], "/".join(segments[:len(parts)])):
            return True
    return False


def _is_known(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name.lower(), pattern.lower()) for pattern in KNOWN_ENTRIES)


def open_task_ids(root: Path) -> list[str]:
    """Ids of the open tasks: task files under docs/ai/work/tasks/ whose header has an id and no
    `status: done`."""
    folder = root / "docs" / "ai" / "work" / "tasks"
    # Known limit: a task file without an `id:` header line (team mode before `assign`) protects nothing.
    ids: list[str] = []
    if not folder.is_dir():
        return ids
    for path in folder.glob("*.md"):
        if path.name.lower() == "readme.md":
            continue
        try:
            header = actlib.header_block(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        found = _ID_LINE_RE.search(header)
        status = _STATUS_LINE_RE.search(header)
        if found and not (status and status.group(1).lower() == "done"):
            ids.append(found.group(1).strip().lower())
    return ids


def _belongs_to_open_task(name: str, ids: Iterable[str]) -> bool:
    lowered = name.lower()
    for task_id in ids:
        if lowered == task_id:
            return True
        if lowered.startswith(task_id) and not lowered[len(task_id)].isdigit():
            return True
    return False


def _backup_key(name: str, mtime: float) -> tuple:
    match = _BACKUP_NAME_RE.match(name)
    if match:
        return (1, match.group(1), int(match.group(2) or 1), name)
    return (0, f"{mtime:020.3f}", 0, name)


def _env_reason(path: Path) -> Optional[str]:
    """Why an unknown entry stays because of env files: it is one, or it is a folder holding one at any depth
    (links are judged by their name, never entered). A folder that cannot be listed keeps the entry too."""
    try:
        st = os.lstat(_fs(path))
    except OSError:
        return None
    if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
        return "an env file" if _ENV_NAME_RE.match(path.name) else None
    top = _fs(path)
    stack = [top]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except OSError:
            return "it holds a folder that cannot be searched for env files"
        for entry in entries:
            try:
                est = entry.stat(follow_symlinks=False)
            except OSError:
                return "it holds an entry that cannot be checked for being an env file"
            if not _is_link_stat(est) and stat.S_ISDIR(est.st_mode):
                stack.append(entry.path)
            elif _ENV_NAME_RE.match(entry.name):
                return f"it holds the env file {os.path.relpath(entry.path, top).replace(os.sep, '/')}"
    return None


class _Documents:
    """The project documents that can name a path under `.act-local/`, read at the first question: *.md in the
    project root and below docs/. The work and inbox folders are never read (an entry is mentioned there in
    passing), nor are node_modules and folders whose name starts with a dot."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._texts: Optional[list[tuple[str, str]]] = None
        self._unreadable = ""

    def _paths(self) -> list[Path]:
        found: list[Path] = []

        def failed(exc: OSError) -> None:
            self._unreadable = self._unreadable or "a folder of documents"

        try:
            found += [self._root / n for n in sorted(os.listdir(self._root)) if n.lower().endswith(".md")]
        except OSError:
            self._unreadable = "the project root"
        top = self._root / _DOC_FOLDER
        if os.path.isdir(top):
            skipped = {self._root / folder for folder in _DOC_SKIPPED}
            for current, dirs, files in os.walk(top, onerror=failed):
                dirs[:] = [n for n in dirs if not n.startswith(".") and n not in _DOC_SKIPPED_NAMES
                           and Path(current) / n not in skipped]
                found += [Path(current) / n for n in sorted(files) if n.lower().endswith(".md")]
        return found

    def _load(self) -> list[tuple[str, str]]:
        if self._texts is None:
            self._texts = []
            for path in self._paths():
                if os.path.isdir(path):
                    continue
                label = path.relative_to(self._root).as_posix()
                try:
                    with open(_fs(path), "rb") as handle:
                        text = handle.read().decode("utf-8-sig")
                except FileNotFoundError:
                    continue
                except (OSError, UnicodeDecodeError):
                    self._unreadable = self._unreadable or label
                    continue
                self._texts.append((label, unicodedata.normalize("NFC", text)))
        return self._texts

    def reason(self, name: str) -> Optional[str]:
        """Why the entry `name` directly under `.act-local/` stays: a document names its path, or a document
        cannot be read (it might). Either slash style; a longer name (`foo` in `foobar`) does not count."""
        texts = self._load()
        pattern = re.compile(r"(?<![\w-])\.act-local[\\/]+" + re.escape(unicodedata.normalize("NFC", name))
                             + r"(?![\w~+@$%=-]|\.[\w-])", re.IGNORECASE)
        for label, text in texts:
            if pattern.search(text):
                return f"{label} names .act-local/{name}"
        if self._unreadable:
            return f"{self._unreadable} cannot be read, so it may name .act-local/{name}"
        return None


def plan(root: Path, now: Optional[float] = None, notes: Optional[list[str]] = None) -> list[TidyItem]:
    """What would be removed. Pure: reads the config, the task files and the registered test servers, writes
    nothing. A folder that holds the `dir` of a live test server is left out, as is an unknown entry that is or
    holds an env file or that a document names; `notes` receives a line for each."""
    import time
    now = time.time() if now is None else now
    base = root / ".act-local"
    if not _base_usable(root):
        return []
    config = actlib.read_config(root)
    patterns = _keep_patterns(config)
    ids = open_task_ids(root)
    limit = now - MAX_AGE_DAYS * 86400
    items: list[TidyItem] = []
    servers = _LiveServers(root, notes)
    documents = _Documents(root)

    def old_enough(path: Path, rel: str, name: str) -> Optional[TidyItem]:
        if _kept(rel, patterns) or _belongs_to_open_task(name, ids):
            return None
        files, size, newest = _scan(path, limit)  # stops early on the first recent file: the entry stays
        if newest > limit or servers.holds(path, rel):
            return None
        return TidyItem(path, "tmp" if rel.startswith("tmp/") else "unknown", files, size, newest)

    try:
        top = sorted(os.scandir(_fs(base)), key=lambda e: e.name)
    except OSError:
        return []
    for entry in top:
        name = entry.name
        path = base / name
        lowered = name.lower()
        if lowered == "tmp":
            try:
                st = os.lstat(_fs(path))
                if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
                    continue
                children = sorted(os.scandir(_fs(path)), key=lambda e: e.name)
            except OSError:
                continue
            for child in children:
                item = old_enough(path / child.name, f"tmp/{child.name}", child.name)
                if item is not None:
                    items.append(item)
        elif lowered == "backup":
            try:
                st = os.lstat(_fs(path))
                if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
                    continue
                children = [(c.name, c.stat(follow_symlinks=False).st_mtime) for c in os.scandir(_fs(path))]
            except OSError:
                continue
            children.sort(key=lambda c: _backup_key(c[0], c[1]), reverse=True)
            for child_name, _mtime in children[KEEP_BACKUPS:]:
                if _kept(f"backup/{child_name}", patterns):
                    continue
                files, size, newest = _scan(path / child_name)
                items.append(TidyItem(path / child_name, "backup", files, size, newest))
        elif lowered == "pyc":
            try:
                st = os.lstat(_fs(path))
                if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
                    continue
            except OSError:
                continue
            stale_dirs: list[Path] = []
            for folder, rel in _stale_pyc_dirs(root):
                stale_dirs.append(folder)
                if _kept(f"pyc/{rel}", patterns):
                    continue
                files, size, newest = _scan(folder, limit)
                if newest <= limit:
                    items.append(TidyItem(folder, "pyc", files, size, newest))
            for item in _foreign_pyc_files(root, stale_dirs, limit):
                if not _kept(f"pyc/{item.path.relative_to(path).as_posix()}", patterns):
                    items.append(item)
        elif not _is_known(name):
            item = old_enough(path, name, name)
            if item is None:
                continue
            reason = _env_reason(path) or documents.reason(name)
            if reason is None:
                items.append(item)
            elif notes is not None:
                notes.append(f"act-local-tidy: kept {name}: {reason}; keep it for good with `act-local-keep` in "
                             "docs/ai/config.md")
    return items


# ---------------------------------------------------------------------------
# State, summary
# ---------------------------------------------------------------------------

def state_path(root: Path) -> Path:
    return root / ".act-local" / STATE_NAME


def result_path(root: Path) -> Path:
    return root / ".act-local" / RESULT_NAME


def read_state(root: Path) -> dict:
    try:
        data = json.loads(state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(root: Path, **fields: str) -> None:
    if not _base_usable(root) or not actlib.local_write_ok(root, state_path(root)):
        return  # `.act-local` is no real folder, or the state file is a link: nothing is written through it
    data = read_state(root)
    data.update(fields)
    try:
        state_path(root).parent.mkdir(parents=True, exist_ok=True)
        state_path(root).write_text(json.dumps(data) + "\n", encoding="utf-8")
    except OSError:
        pass


def _valid_date(value: object) -> Optional[date]:
    """The date in a state value, None for anything that is not an ISO date (treated as missing)."""
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def is_first_run(root: Path) -> bool:
    """True while no run has been recorded: the next run only reports."""
    return _valid_date(read_state(root).get("first_run")) is None


def removal_allowed(root: Path, today: date) -> bool:
    """Removal starts on a calendar day after the day a report-only result was shown (`reported`)."""
    reported = _valid_date(read_state(root).get("reported"))
    return reported is not None and reported < today


def record_reported(root: Path, today: Optional[date] = None) -> None:
    """A report-only result was shown to the human today: removal may start on a later day."""
    write_state(root, reported=(today or date.today()).isoformat())


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def _shown_name(name: str) -> str:
    """A file name as it goes into a one-line message: no control characters, not endless."""
    clean = "".join(c if c.isprintable() else "?" for c in name)
    return clean if len(clean) <= _NAME_SHOWN_LENGTH else clean[:_NAME_SHOWN_LENGTH - 3] + "..."


def _unknown_names(items: list[TidyItem]) -> tuple[list[str], int]:
    """(the first names, the number) of the unknown entries among `items`."""
    names = [i.path.name for i in items if i.kind == "unknown"]
    return names[:_NAMES_SHOWN], len(names)


def _line(count: int, size: int, kinds: dict[str, int], verb: str, tail: str,
          unknown: tuple[list[str], int] = ([], 0)) -> str:
    """Count, size, kinds and the names of unknown entries (nothing else says what is about to go); the names of
    the other kinds stay out (`python .act/scripts/act_local_tidy.py` lists them)."""
    split = ", ".join(f"{kind} {n}" for kind, n in sorted(kinds.items()))
    names, total = unknown
    if names:
        more = f", +{total - len(names)}" if total > len(names) else ""
        split += f"; unknown: {', '.join(_shown_name(n) for n in names)}{more}"
    return f"act-local-tidy: {verb} {count} entr{'y' if count == 1 else 'ies'} in .act-local/ ({_human_size(size)}; {split}){tail}"


def _names(items: list[TidyItem]) -> list[str]:
    return [i.path.parent.name + "/" + i.path.name if i.kind != "unknown" else i.path.name for i in items]


def _kinds(items: list[TidyItem]) -> dict[str, int]:
    kinds: dict[str, int] = {}
    for item in items:
        kinds[item.kind] = kinds.get(item.kind, 0) + 1
    return kinds


_KEEP_HINT = " - keep an entry with `act-local-keep` in docs/ai/config.md"
_LIST_HINT = " - list them with `python .act/scripts/act_local_tidy.py`"


def format_summary(items: list[TidyItem], first_run: bool) -> str:
    """One line for the human about what the plan would remove; "" when nothing."""
    if not items:
        return ""
    tail = (" - report only, nothing removed; removal starts on a later day, after this has been shown at a "
            "session start" if first_run else "") + _LIST_HINT + _KEEP_HINT
    return _line(len(items), sum(i.size for i in items), _kinds(items), "would remove", tail)


def format_result(data: dict, shown: Optional[date] = None) -> str:
    """The session-start line for a result file written by `run_daily`; "" when it holds nothing. `shown` is
    the day the line is shown (default today): a report-only line names the next day removal may start."""
    try:
        count = int(data.get("count", 0))
        failures = [str(f) for f in data.get("failures", [])]
        if not count and not failures:
            return ""
        parts = []
        if count:
            removed = data.get("mode") == "removed"
            first = ((shown or date.today()) + timedelta(days=1)).isoformat()
            tail = "" if removed else (
                f" - report only, nothing removed; removal starts on a later day, the first start on or after {first}"
                if data.get("pending_removal") else " - report only") + _LIST_HINT
            names = [str(n) for n in data.get("unknown", [])]
            parts.append(_line(count, int(data.get("bytes", 0)), dict(data.get("kinds", {})),
                               "removed" if removed else "would remove", tail + _KEEP_HINT,
                               (names, int(data.get("unknown_count", len(names))))))
        if failures:
            parts.append(f"act-local-tidy: could not remove {len(failures)}: {'; '.join(failures[:3])}")
        return " | ".join(parts)
    except (TypeError, ValueError, KeyError):
        return ""


# ---------------------------------------------------------------------------
# Removal
# ---------------------------------------------------------------------------

def _apply_items(root: Path, items: list[TidyItem]) -> tuple[list[TidyItem], int, list[str]]:
    removed: list[TidyItem] = []
    freed = 0
    failures: list[str] = []
    base = root / ".act-local"
    if base_is_link(root):
        return removed, freed, failures
    for item in items:
        label = item.path.relative_to(base).as_posix() if base in item.path.parents else str(item.path)
        if not _inside_tidy_dir(root, item.path):
            failures.append(f"{label}: outside .act-local, not touched")
            continue
        try:
            _remove_tree(_fs(item.path))
        except OSError as exc:
            failures.append(f"{label}: {exc}"[:200])
            continue
        removed.append(item)
        freed += item.size
    return removed, freed, failures


def apply(root: Path, items: list[TidyItem]) -> tuple[int, int, list[str]]:
    """Removes the items. Returns (removed count, bytes freed, failures as "<entry>: <reason>")."""
    removed, freed, failures = _apply_items(root, items)
    return len(removed), freed, failures


def _remove_tmp(root: Path, matches: Callable[[str], bool], notes: Optional[list[str]],
                earlier: Optional[list[tuple[str, int]]] = None) -> list[Path]:
    """Removes the folders of `.act-local/tmp/` whose name `matches`, any age, except one that holds the `dir` of a
    live registered test server (a line in `notes`)."""
    folder = root / ".act-local" / "tmp"
    removed: list[Path] = []
    if not _base_usable(root):
        return removed
    try:
        st = os.lstat(_fs(folder))
        if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
            return removed
        children = sorted(os.scandir(_fs(folder)), key=lambda e: e.name)
    except OSError:
        return removed
    servers = _LiveServers(root, notes, earlier)
    for child in children:
        if matches(child.name):
            target = folder / child.name
            if not _inside_tidy_dir(root, target):
                continue
            if servers.holds(target, f"tmp/{child.name}"):
                continue
            try:
                _remove_tree(_fs(target))
                removed.append(target)
            except OSError as exc:
                print(f"act-local-tidy: could not remove {target}: {exc}", file=sys.stderr)
    return removed


def remove_task(root: Path, task_id: str, notes: Optional[list[str]] = None,
                earlier: Optional[list[tuple[str, int]]] = None) -> list[Path]:
    """Removes .act-local/tmp/<id> and .act-local/tmp/<id>-*, any age; never the folders of a longer id
    (`<id>0-x`). A folder that holds the `dir` of a live test server stays (a line in `notes`); so does one whose
    server entry a tidy dropped while its port still listens (`earlier`, from `_orphans_before_tidy`)."""
    if not _TASK_ID_RE.match(task_id.strip()):
        raise ValueError(f"not a task id: {task_id!r}")
    wanted = task_id.strip().lower()
    return _remove_tmp(root, lambda name: name.lower() == wanted or name.lower().startswith(wanted + "-"), notes,
                       earlier)


def remove_folder(root: Path, name: str, notes: Optional[list[str]] = None) -> list[Path]:
    """Removes exactly .act-local/tmp/<name>, any age and also of an open task (its maker asks). The name must
    be `<YYYYMMDD>-<slug>` or `<task-id>-<slug>`. A folder that holds the `dir` of a live test server stays (a
    line in `notes`)."""
    if not (_FOLDER_RE.fullmatch(name) or _TASK_FOLDER_RE.fullmatch(name)):
        raise ValueError(f"not a throwaway folder name: {name!r}; expected <YYYYMMDD>-<slug> (eight digits, a hyphen, "
                         "then lowercase letters, digits and hyphens), e.g. 20261209-audit, or <task-id>-<slug> "
                         "(T, B, Q or U, digits, an optional letter, a hyphen, then letters, digits and hyphens), "
                         "e.g. T12-probe")
    return _remove_tmp(root, lambda child: child == name, notes)


# ---------------------------------------------------------------------------
# The daily run (session start worker) and the shared decision
# ---------------------------------------------------------------------------

def tidy_mode(root: Path) -> str:
    value = actlib.read_config(root).get("act-local-tidy", "").strip().strip("`").lower()
    return value if value in ("block", "warn", "off") else "block"


def _lock_token(root: Path) -> str:
    try:
        return (root / ".act-local" / LOCK_NAME).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _take_lock(root: Path) -> str:
    """Exclusive lock file so two session starts at the same moment do not both run the worker. Returns the
    token written into the lock ("" = not taken). A lock older than LOCK_STALE_SECONDS is left over from a
    killed process: it is replaced atomically by one carrying our token, and we own it only if a re-read
    still shows that token."""
    import time
    import uuid
    token = f"{os.getpid()}-{uuid.uuid4().hex}"
    lock = _fs(root / ".act-local" / LOCK_NAME)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        pass
    except OSError:
        return ""
    else:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token)
        return token
    tmp = f"{lock}.{token}"
    try:
        if time.time() - os.stat(lock).st_mtime < LOCK_STALE_SECONDS:
            return ""
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(token)
        os.replace(tmp, lock)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return ""
    return token if _lock_token(root) == token else ""


def _release_lock(root: Path, token: str) -> None:
    """Removes the lock only while it still carries our token (a run that outlived the stale limit must not
    delete the lock of the run that took over)."""
    if token and _lock_token(root) == token:
        try:
            os.unlink(_fs(root / ".act-local" / LOCK_NAME))
        except OSError:
            pass


def run_daily(root: Path, now: Optional[float] = None) -> dict:
    """One run as the session-start worker does it: at most once per calendar day, honouring the config
    value and the report-first rule (removal only on a day after a report-only result was shown). Writes
    the state file and, when there is anything to say, the result file the next session start reports.
    Returns the result (empty dict when skipped or nothing to do; {"skipped": ...} for a linked
    `.act-local`)."""
    import time
    now = time.time() if now is None else now
    today = datetime.fromtimestamp(now).date()
    mode = tidy_mode(root)
    if mode == "off":
        return {}
    if base_is_link(root):
        return {"skipped": LINK_NOTE}
    if not _base_usable(root):
        return {}
    token = _take_lock(root)
    if not token:
        return {}
    try:
        return _run_daily_locked(root, now, today, mode)
    finally:
        _release_lock(root, token)


def _run_daily_locked(root: Path, now: float, today: date, mode: str) -> dict:
    state = read_state(root)
    if state.get("last_run") == today.isoformat():
        return {}
    if mode == "block":
        _tidy_servers(root, None, False)  # drops the entries of test servers whose process is gone; ends nothing
    items = plan(root, now)
    allowed = mode == "block" and removal_allowed(root, today)
    result: dict = {}
    failures: list[str] = []
    if items:
        shown = items
        if allowed:
            done, freed, failures = _apply_items(root, items)
            shown = done
            result = {"mode": "removed", "count": len(done), "bytes": freed}
        elif _valid_date(state.get("reported")) == today:
            shown = []  # already reported today by the start that spawned this run: removal starts tomorrow
        else:
            result = {"mode": "would", "count": len(items), "bytes": sum(i.size for i in items),
                      "pending_removal": mode == "block"}
        if result:
            # `names` is kept for diagnosis in the result file only; the session-start line shows `unknown`.
            unknown, unknown_count = _unknown_names(shown)
            result.update({"kinds": _kinds(shown), "names": _names(shown)[:5], "failures": failures[:5],
                           "unknown": unknown, "unknown_count": unknown_count,
                           "day": today.isoformat()})
    fields = {"last_run": today.isoformat()}
    if is_first_run(root):
        fields["first_run"] = today.isoformat()
    write_state(root, **fields)
    if result and (result["count"] or failures) and actlib.local_write_ok(root, result_path(root)):
        try:
            result_path(root).write_text(json.dumps(result, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError:
            pass
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_plan(items: list[TidyItem], root: Path) -> None:
    base = root / ".act-local"
    for item in items:
        print(f"{item.kind:8} {item.files:7} files {_human_size(item.size):>10}  "
              f"{item.path.relative_to(base).as_posix()}")
    print(f"total: {len(items)} entries, {sum(i.files for i in items)} files, {_human_size(sum(i.size for i in items))}")


def main(argv: Optional[list[str]] = None) -> int:
    # Entry names can carry non-ASCII; on Windows stdout/stderr otherwise use the console's legacy code page.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        description="Keep .act-local/ small: removes tmp/ entries older than 7 days that belong to no open task, "
                    "all but the newest 5 backups, and unknown old entries. Without an option the plan is listed "
                    "and nothing is written.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--list", action="store_true", help="list what would be removed (default); writes nothing")
    group.add_argument("--apply", action="store_true",
                       help="remove per the plan, honouring `act-local-tidy` (block|warn|off) in docs/ai/config.md "
                            "and the report-first rule (removal only on a calendar day after a report-only "
                            "result was shown; a hand run that only reports counts as shown)")
    group.add_argument("--task", metavar="ID",
                       help="stop the registered test servers of task <ID> and every expired one, then remove "
                            ".act-local/tmp/<ID> and .act-local/tmp/<ID>-* of any age (the act-commit step)")
    group.add_argument("--folder", metavar="NAME",
                       help="remove exactly .act-local/tmp/<NAME> of any age; <YYYYMMDD>-<slug> or <task-id>-<slug> "
                            "(a folder its maker no longer needs)")
    args = parser.parse_args(argv)
    try:
        root = actlib.repo_root()
    except RuntimeError as exc:
        print(f"act-local-tidy: {exc}", file=sys.stderr)
        return 2

    if base_is_link(root):
        print(f"act-local-tidy: {LINK_NOTE}")
        return 0

    if args.task is not None or args.folder is not None:
        notes: list[str] = []
        try:
            if args.task is not None:
                earlier: list[tuple[str, int]] = []
                if _TASK_ID_RE.match(args.task.strip()):
                    earlier = _orphans_before_tidy(root)
                    notes += _tidy_servers(root, args.task.strip(), True)
                removed = remove_task(root, args.task, notes, earlier)
            else:
                removed = remove_folder(root, args.folder, notes)
        except ValueError as exc:
            print(f"act-local-tidy: {exc}", file=sys.stderr)
            return 2
        for line in notes:
            print(line)
        for path in removed:
            print(f"act-local-tidy: removed {path.relative_to(root).as_posix()}")
        if not removed:
            what = args.task if args.task is not None else args.folder
            print(f"act-local-tidy: nothing removed under .act-local/tmp/ for {what}")
        return 0

    notes = []
    items = plan(root, notes=notes)
    _print_plan(items, root)
    for line in notes:
        print(line)
    if not args.apply:
        return 0
    mode = tidy_mode(root)
    today = date.today()
    if mode == "off":
        print("act-local-tidy: `off` in docs/ai/config.md - nothing removed")
        return 0
    if mode == "warn" or not removal_allowed(root, today):
        reason = "`warn` in docs/ai/config.md" if mode == "warn" else "removal starts on a calendar day after this report"
        print(f"act-local-tidy: report only ({reason}) - nothing removed")
        if mode == "block" and items:
            fields = {"reported": today.isoformat()}
            if is_first_run(root):
                fields["first_run"] = today.isoformat()
            write_state(root, **fields)
        return 0
    count, freed, failures = apply(root, items)
    print(f"act-local-tidy: removed {count} of {len(items)} entries, {_human_size(freed)}")
    for failure in failures:
        print(f"act-local-tidy: could not remove {failure}", file=sys.stderr)
    write_state(root, last_run=today.isoformat())
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main())
