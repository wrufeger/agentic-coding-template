#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Security check Art B: a live library-vulnerability lookup against the lock
#          files an ecosystem actually has, run either as a manual command (`--deps`) or from
#          `checks/deps_scan.py` before a commit and `checks/session.py` once a day (both reuse
#          `run_scan`/`available_tools` from here rather than shelling out a second time). Art A
#          (dangerous patterns) is `checks/danger_scan.py`; Art C (Semgrep, `act-release`) is
#          `security_deep.py`, a separate script.
#
#          One tool for everything, chosen once per call to `run_scan` (never mixed within one
#          run): `osv-scanner` first -- one database (OSV/GHSA and friends) covering every
#          ecosystem this module detects a lock file for, so it is preferred whenever installed
#          even if an ecosystem-specific tool is *also* installed. Without it, one tool per
#          ecosystem instead, each independent (a missing/broken tool in one ecosystem never hides
#          a finding in another): `npm audit --json` (npm's own `package-lock.json`), `pnpm audit
#          --json` (`pnpm-lock.yaml`, pnpm 9 or newer), `composer
#          audit --format=json` (`composer.lock`), `pip-audit --disable-pip --no-deps -r
#          <requirements.txt>` (a *pinned* requirements file only -- see "pip-audit mode" below).
#          `yarn.lock`/`go.mod`/`Cargo.lock` have no ecosystem-specific fallback
#          coded here at all; without `osv-scanner` they are named in `missing_tools` and simply
#          not scanned, same as `poetry.lock`/`Pipfile.lock` (pip-audit's own `--no-deps` mode only
#          takes a plain requirements file, not a lock format of its own).
#
#          osv-scanner CLI form (2026-09-27 review): osv-scanner not installed on this machine —
#          the two invocation shapes below are read off the tool's own documentation, not verified
#          against a real run, and are stated here as an assumption rather than a confirmed fact.
#          v1 takes `-L <lockfile>` directly after `--format json`; v2 moved every scan mode under
#          a `scan` subcommand (`osv-scanner scan source --lockfile=<path> ...`). `_run_osv_scanner`
#          tries the v1 shape first (the common case today) and falls back to the v2 shape only
#          when the first attempt's own stderr looks like a "no such flag"/usage complaint rather
#          than a real scan failure — see `_looks_like_cli_mismatch`.
#
#          pip-audit mode: `--disable-pip --no-deps -r <file>` reads the pinned versions straight
#          out of the file and looks each one up against its own vulnerability database -- it never
#          installs a package, builds one, or executes anything from the project (`--disable-pip`
#          drops pip-audit's own default "resolve missing pins by installing them" behaviour,
#          `--no-deps` keeps it from walking a package's own dependency tree either). A
#          requirements file with an unpinned line (`requests` with no `==`) is passed through
#          unchanged -- pip-audit itself decides what it can and cannot look up from that, this
#          module does not pre-filter it.
#
#          `available_tools()` is the one place that decides what is actually installed --
#          `checks/deps_scan.py`, `checks/session.py`'s daily note, and `.act/scripts/init.py`'s
#          setup-time offer (`security-check: deps` when a tool exists) all call this instead of
#          probing `shutil.which` themselves, so a fourth caller never drifts from what this module
#          already knows how to run.
#
#          Scan cache (`.act-local/security-scan-cache/`, section "Scan cache" below): the commit
#          check never runs a tool inside its own hook call; it asks checks/session.py's detached
#          "_security-scan-worker" to scan exactly the lock files the commit touches and reads the
#          answer back from `<state-hash>.json` here -- `state-hash` = `lock_set_digest()` over
#          those files' paths and contents, so a result only ever answers for the very content it
#          scanned (the worker digests before and after its run and writes nothing when the two
#          differ). `<state-hash>.running.json` marks a scan in flight, with a `stale_after`
#          derived from the tools' own timeouts (`scan_time_limit()`), never a fixed guess. Both
#          the check (`checks/deps_scan.py`) and the worker (`checks/session.py`) go through the
#          helpers here rather than spelling the file names out twice.
#
#          Accepted exceptions: `docs/ai/local/security-accepted.md`, one line per advisory id --
#          `- <advisory-id>: <reason>` (a Markdown list item, the same shape every other project
#          doc uses for a list; `#`-comments and blank lines ignored). `load_accepted()` never
#          raises on a missing or malformed file -- an empty result there just means nothing is
#          accepted yet, not an error.
#
# Known limits:
#   - severity is read as each tool already reports it (`database_specific.severity` for
#     osv-scanner, falling back to its own `groups[].max_severity` CVSS score when that is absent —
#     see `_osv_group_severity`/`_severity_from_cvss`: >=9 critical, >=7 high, >=4 moderate, else
#     low — and `severity` for npm/composer) and only normalized to
#     critical/high/moderate/low/unknown -- a raw CVSS *vector string* (osv-scanner's own
#     `severity[].score` field, as opposed to the numeric `groups[].max_severity`) is not parsed
#     into a numeric score here;
#   - pip-audit's default JSON output carries no severity field at all -- every pip-audit finding
#     is "unknown" severity, never "high"/"critical", until pip-audit itself starts reporting one.
#     This means a pip-audit finding can never hold a commit on its own (only `deps_scan.py`'s own
#     high/critical check does that, and "unknown" never qualifies) -- it only ever notes;
#   - `composer audit` names no fixed version in its own JSON output -- `fixed_version` is always
#     None for a composer finding;
#   - `detect_lock_files` walks the whole project tree (skipping `.git`, `.act`, `node_modules`,
#     `vendor`, `.venv`/`venv`, `__pycache__`, `dist`, `build`, any dot-directory, and any
#     sub-directory with a `.git` of its own, i.e. another repository's checkout) and drops lock
#     files `git check-ignore` reports as ignored -- a lock file placed somewhere else this list
#     does not skip is still found, one placed *inside* one of these directories on purpose (an
#     unusual layout) is not;
#   - every tool call is a real subprocess with argument lists, never a shell string -- a tool that
#     needs network access (osv-scanner's own database lookup, if not run with a local database)
#     reaches it itself; this module never opens a connection of its own;
#   - an osv-scanner finding marked "likely range artifact" names a fix version that is not newer
#     than the installed one (an advisory with an open range for an older release line); the
#     ecosystem's own audit tool is run as a cross-check and the mark says whether it reports the
#     package too or could not be asked -- the finding stays in the output and still holds a commit
#     like any other high/critical one, so accept it in `security-accepted.md` once confirmed harmless.

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Optional

import actlib

__all__ = [
    "LOCK_FILE_NAMES", "PIP_AUDIT_LOCK_NAMES", "TOOL_NAMES", "INSTALL_HINTS",
    "SEVERITY_LEVELS", "Finding", "ScanResult", "CACHE_DIRNAME",
    "normalize_severity", "detect_lock_files", "lock_files_from_paths", "available_tools",
    "lock_file_digest", "lock_set_digest", "scan_time_limit",
    "cache_dir", "result_cache_path", "running_marker_path", "is_state_hash",
    "write_running_marker", "read_running_marker", "clear_running_marker",
    "write_result_cache", "read_result_cache", "result_from_dict", "range_artifact_note",
    "accepted_list_path", "load_accepted", "is_accepted",
    "run_scan", "main",
]

# ---------------------------------------------------------------------------
# Lock-file detection and tool table
# ---------------------------------------------------------------------------

LOCK_FILE_NAMES: dict[str, tuple[str, ...]] = {
    "npm": ("package-lock.json",),
    "yarn": ("yarn.lock",),
    "pnpm": ("pnpm-lock.yaml",),
    "composer": ("composer.lock",),
    "python": (
        "requirements.txt", "requirements-lock.txt", "requirements.lock",
        "poetry.lock", "Pipfile.lock",
    ),
    # osv-scanner reads the module graph from `go.mod`, not the checksum-only `go.sum` (2026-09-27
    # review, item 11) -- unverified: osv-scanner is not installed on this machine, this is read
    # off its own documented lockfile parsers, not confirmed by a real run.
    "go": ("go.mod",),
    "cargo": ("Cargo.lock",),
}
# The only python lock names pip-audit's own --disable-pip --no-deps -r mode can read at all
# (a plain, pinned requirements file) -- poetry.lock/Pipfile.lock are detected (for osv-scanner)
# but never handed to the pip-audit fallback, see the module docstring.
PIP_AUDIT_LOCK_NAMES = frozenset({"requirements.txt", "requirements-lock.txt", "requirements.lock"})

TOOL_NAMES = ("osv-scanner", "npm", "pnpm", "composer", "pip-audit")
INSTALL_HINTS: dict[str, str] = {
    "osv-scanner": "install osv-scanner (https://google.github.io/osv-scanner/installation/)",
    "npm": "install Node.js/npm (https://nodejs.org/)",
    "pnpm": "install pnpm 9 or newer (https://pnpm.io/installation)",
    "composer": "install Composer (https://getcomposer.org/download/)",
    "pip-audit": "pip install pip-audit",
}

_SKIP_DIR_NAMES = frozenset({
    ".git", ".act", "node_modules", "vendor", ".venv", "venv", "__pycache__", "dist", "build",
})


def _git_ignored(root: Path, paths: "list[Path]") -> set[str]:
    """The subset of `paths` (as `str(path)`) that git reports as ignored in `root`'s repository --
    empty when `root` is no git work tree, git is missing, or the call fails: a scan that cannot ask
    git simply keeps every path (the own-`.git` rule in `detect_lock_files` still applies)."""
    if not paths or shutil.which("git") is None:
        return set()
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "-z", "--stdin"],
            input="\0".join(str(path) for path in paths) + "\0",
            capture_output=True, text=True, encoding="utf-8", timeout=30.0, check=False,
            errors="surrogateescape",  # exact round trip: a non-UTF-8 name equals os.walk's name on POSIX, never a real one elsewhere
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):  # a name that cannot be encoded: keep every path
        return set()
    if proc.returncode not in (0, 1):  # 1 = nothing ignored; anything else = git could not answer
        return set()
    return {entry for entry in proc.stdout.split("\0") if entry}


def detect_lock_files(root: Path) -> dict[str, list[Path]]:
    """Every lock file `root` actually holds, grouped by ecosystem -- absolute paths. A directory
    name in `_SKIP_DIR_NAMES`, any dot-directory, and any sub-directory that holds a `.git` of its
    own (a separate checkout of another repository) is never walked into; a lock file that git
    reports as ignored is left out too (see the module docstring's "Known limits")."""
    name_to_ecosystems: dict[str, list[str]] = {}
    for ecosystem, names in LOCK_FILE_NAMES.items():
        for name in names:
            name_to_ecosystems.setdefault(name, []).append(ecosystem)

    candidates: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames
            if d not in _SKIP_DIR_NAMES and not d.startswith(".")
            and not (Path(dirpath) / d / ".git").exists()
        ]
        for filename in filenames:
            for ecosystem in name_to_ecosystems.get(filename, ()):
                candidates.append((ecosystem, Path(dirpath) / filename))
    ignored = _git_ignored(root, [path for _, path in candidates])
    found: dict[str, list[Path]] = {}
    for ecosystem, path in candidates:
        if str(path) not in ignored and path.as_posix() not in ignored:
            found.setdefault(ecosystem, []).append(path)
    return found


def lock_files_from_paths(paths: "Iterable[Path]") -> dict[str, list[Path]]:
    """`paths` (explicit lock files, e.g. the ones one commit touches) grouped by ecosystem the same
    way `detect_lock_files` groups a walk -- by file name alone, no directory skip list: a file the
    caller names is scanned wherever it lies (`build/requirements.txt` included), which is what
    lets checks/deps_scan.py judge exactly the touched files instead of the whole project. A name
    no ecosystem claims is dropped; duplicates are folded."""
    name_to_ecosystems: dict[str, list[str]] = {}
    for ecosystem, names in LOCK_FILE_NAMES.items():
        for name in names:
            name_to_ecosystems.setdefault(name, []).append(ecosystem)
    grouped: dict[str, list[Path]] = {}
    seen: set[str] = set()
    for path in paths:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        for ecosystem in name_to_ecosystems.get(path.name, ()):
            grouped.setdefault(ecosystem, []).append(path)
    return grouped


_DIGEST_MAX_BYTES = 5 * 1024 * 1024  # a lock file past this size only contributes its size to the
# digest, not its full content -- cheap enough for the huge, rare outlier, still distinguishes one
# lock-file state from another for the common case (shared by checks/deps_scan.py's own cache key
# and checks/session.py's daily background scan, 2026-09-27 review, item 2).


def lock_file_digest(path: Path) -> Optional[str]:
    """sha256 of `path`'s current on-disk content (or, past `_DIGEST_MAX_BYTES`, its size) -- None
    if the file cannot be read at all (never a reason to raise). The one place both
    checks/deps_scan.py (its per-commit cache key) and checks/session.py (its daily background
    scan's own "what did I actually scan" record) compute this, so the two can compare notes
    without duplicating the read logic."""
    try:
        size = path.stat().st_size
    except OSError:
        return None
    hasher = hashlib.sha256()
    try:
        if size > _DIGEST_MAX_BYTES:
            hasher.update(f"size:{size}".encode("ascii"))
        else:
            hasher.update(path.read_bytes())
    except OSError:
        return None
    return hasher.hexdigest()


def lock_set_digest(paths: "Iterable[Path]") -> Optional[str]:
    """One sha256 over every path in `paths` (its own string, so two same-named files in two
    directories never collide) plus its content digest (`lock_file_digest`), order-independent --
    the "state hash" both checks/deps_scan.py (cache key for one commit's touched lock files) and
    checks/session.py's worker (digest before *and* after its scan, result recorded only when both
    agree) compute, in this one place. None as soon as one file cannot be read: a hash that does not
    describe the real content is never handed out."""
    hasher = hashlib.sha256()
    for path in sorted({str(path) for path in paths}):
        digest = lock_file_digest(Path(path))
        if digest is None:
            return None
        hasher.update(path.encode("utf-8", "replace"))
        hasher.update(b"\0")
        hasher.update(digest.encode("ascii"))
        hasher.update(b"\n")
    return hasher.hexdigest()


# Per-call subprocess timeouts of the tool runners below -- `scan_time_limit` derives the "is this
# background scan dead or just slow" limit from these, so a longer-running multi-tool scan is never
# mistaken for a dead one by a fixed number chosen independently of them.
_OSV_TIMEOUT = 90.0   # one osv-scanner call over every lock file; tried at most twice (v1, v2 shape)
_TOOL_TIMEOUT = 60.0  # npm audit / composer audit / pip-audit, one call per lock file


def scan_time_limit(lock_files: dict[str, list[Path]]) -> float:
    """Upper bound (seconds) on the tool time one `run_scan(root, lock_files)` can spend before
    every subprocess in it has timed out on its own: the osv-scanner path (two invocation shapes,
    then one cross-check call per lock file holding a range-artifact finding) or the per-ecosystem
    path (one call per lock file). The sum covers the longer of the two."""
    count = sum(len(paths) for paths in lock_files.values())
    return 2 * _OSV_TIMEOUT + _TOOL_TIMEOUT * max(count, 1)


# ---------------------------------------------------------------------------
# Scan cache -- .act-local/security-scan-cache/<state-hash>.json (a finished scan of exactly the
# lock files whose `lock_set_digest` is <state-hash>) and <state-hash>.running.json (that scan
# still in flight). Written by checks/session.py's worker, read by checks/deps_scan.py; every
# helper here is best-effort and never raises on I/O (a failed write only costs a repeated scan).
# ---------------------------------------------------------------------------

CACHE_DIRNAME = "security-scan-cache"
_STATE_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def is_state_hash(value: object) -> bool:
    """True for a hex sha256 as `lock_set_digest` returns it -- the only shape ever used as a cache
    file name (a worker's own argv is checked against this before it touches the file system)."""
    return isinstance(value, str) and bool(_STATE_HASH_RE.match(value))


def cache_dir(root: Path) -> Path:
    return root / ".act-local" / CACHE_DIRNAME


def result_cache_path(root: Path, state_hash: str) -> Path:
    return cache_dir(root) / f"{state_hash}.json"


def running_marker_path(root: Path, state_hash: str) -> Path:
    return cache_dir(root) / f"{state_hash}.running.json"


def _write_json(root: Path, path: Path, data: dict) -> bool:
    if not actlib.local_write_ok(root, path):
        return False  # .act-local or the cache folder is a link or leaves the project: nothing goes through it
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        return False
    return True


def write_running_marker(root: Path, state_hash: str, stale_after: float, attempt: int = 1) -> bool:
    """Marks a scan of <state_hash> as in flight; `stale_after` (epoch seconds) is when a reader
    may treat it as dead -- the writer derives it from `scan_time_limit`, the reader only compares.
    `attempt` counts how often a scan of this state was started (1 = the first; a retry after a dead
    marker writes 2). False when the marker could not be written (the caller then does not spawn: a
    worker nobody can see would only be waited for by no one)."""
    return _write_json(
        root, running_marker_path(root, state_hash),
        {"started": time.time(), "stale_after": stale_after, "attempt": attempt},
    )


def read_running_marker(root: Path, state_hash: str) -> Optional[dict]:
    """{"started": float, "stale_after": float, "attempt": int} for a scan of <state_hash> still
    marked as running, None when there is no (readable, well-formed) marker. A marker without an
    attempt, or with one that is not a positive int (an older version wrote it), counts as attempt 1."""
    data = actlib._read_json(running_marker_path(root, state_hash))
    if data is None:
        return None
    started = data.get("started")
    stale_after = data.get("stale_after")
    if not isinstance(started, (int, float)) or not isinstance(stale_after, (int, float)):
        return None
    attempt = data.get("attempt")
    if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
        attempt = 1
    return {"started": float(started), "stale_after": float(stale_after), "attempt": attempt}


def clear_running_marker(root: Path, state_hash: str) -> None:
    if not actlib.local_write_ok(root, running_marker_path(root, state_hash)):
        return  # nothing is removed through a link
    try:
        running_marker_path(root, state_hash).unlink()
    except OSError:
        pass


def prune_cache(root: Path) -> int:
    """Deletes the scan cache's files (finished results and markers of dead runs) last modified
    before today, so the directory does not grow by one entry per lock-file state forever. A
    cached answer never outlives its day anyway, and a marker from before today belongs to a run
    long past its time limit. Best-effort like every helper here: returns how many files were
    removed and never raises on I/O."""
    start_of_today = datetime.combine(date.today(), datetime.min.time()).timestamp()
    removed = 0
    if not actlib.local_write_ok(root, cache_dir(root)):
        return 0  # .act-local or the cache folder is a link or leaves the project: nothing is removed through it
    try:
        entries = list(cache_dir(root).iterdir())
    except OSError:
        return 0
    for path in entries:
        if not path.name.endswith(".json"):
            continue
        try:
            if path.is_file() and path.stat().st_mtime < start_of_today:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def write_result_cache(root: Path, state_hash: str, result: "ScanResult", files: "list[str]") -> bool:
    """Records `result` as the answer for the lock-file state <state_hash>: `day` (a cached answer
    never outlives the day -- the tools' databases move on), `written` (epoch seconds, so a reader
    can apply a short retry interval to a failed run), `cacheable` (`result.is_clean()`: no tool
    error, no missing tool -- a reader treats anything else as a miss once the retry interval is
    over), `files` (what was scanned, for a human reading the file)."""
    return _write_json(root, result_cache_path(root, state_hash), {
        "day": date.today().isoformat(),
        "written": time.time(),
        "cacheable": result.is_clean(),
        "files": list(files),
        "result": dataclasses.asdict(result),
    })


def read_result_cache(root: Path, state_hash: str) -> Optional[dict]:
    """The raw record `write_result_cache` stored for <state_hash>, shape-checked (`day` str,
    `written` number, `cacheable` bool, `result` dict), or None -- the caller decides whether it is
    still current (`result_from_dict` turns its `result` back into a `ScanResult`)."""
    data = actlib._read_json(result_cache_path(root, state_hash))
    if data is None:
        return None
    if not isinstance(data.get("day"), str) or not isinstance(data.get("written"), (int, float)):
        return None
    if not isinstance(data.get("cacheable"), bool) or not isinstance(data.get("result"), dict):
        return None
    return data


def result_from_dict(data: dict) -> "ScanResult":
    """`ScanResult` back from `dataclasses.asdict(result)` -- a finding entry whose keys no longer
    match `Finding` raises TypeError, which the reading check treats as a cache miss."""
    findings = [Finding(**item) for item in data.get("findings", []) if isinstance(item, dict)]
    return ScanResult(
        findings=findings,
        tools_used=[str(item) for item in data.get("tools_used", [])],
        missing_tools=[str(item) for item in data.get("missing_tools", [])],
        errors=[str(item) for item in data.get("errors", [])],
        scanned_files=[str(item) for item in data.get("scanned_files", [])],
        unreadable_reports=[str(item) for item in data.get("unreadable_reports", [])],
    )


def available_tools() -> dict[str, str]:
    """Installed path for every tool name in `TOOL_NAMES` actually found on `PATH` (`shutil.which`,
    which also finds a `.cmd`/`.exe`/`.bat` wrapper on Windows via `PATHEXT`) -- the one place
    every caller (this module's own `run_scan`, `checks/deps_scan.py`, `checks/session.py`,
    `init.py`'s setup-time offer) reads "what is installed" from, so a test's fake tool placed on
    `PATH` (no separate environment variable needed) is found the same way a real install would
    be."""
    return {name: path for name in TOOL_NAMES if (path := shutil.which(name))}


# ---------------------------------------------------------------------------
# Findings and severity
# ---------------------------------------------------------------------------

SEVERITY_LEVELS = ("critical", "high", "moderate", "low", "unknown")
_SEVERITY_ALIASES = {
    "critical": "critical",
    "high": "high",
    "moderate": "moderate", "medium": "moderate",
    "low": "low",
    "info": "low", "informational": "low", "informational only": "low",
}


def normalize_severity(raw: object) -> str:
    """`raw` (whatever string a tool's own JSON calls its severity) folded onto
    `SEVERITY_LEVELS` -- "unknown" for anything empty or not recognized, never an exception; see
    the module docstring's "Known limits" for pip-audit (no severity field at all) and a raw CVSS
    vector (not parsed)."""
    if not raw:
        return "unknown"
    return _SEVERITY_ALIASES.get(str(raw).strip().lower(), "unknown")


@dataclasses.dataclass(frozen=True)
class Finding:
    ecosystem: str
    package: str
    version: str
    advisory_id: str
    severity: str
    fixed_version: Optional[str]
    lock_file: str
    summary: str = ""
    # osv-scanner finding whose fix version is not newer than the installed one, and what the
    # ecosystem's own tool said about it: "reports:<tool>", "absent:<tool>" or "none:<reason>"
    range_artifact: bool = False
    cross_check: str = ""


@dataclasses.dataclass
class ScanResult:
    findings: "list[Finding]" = dataclasses.field(default_factory=list)
    tools_used: "list[str]" = dataclasses.field(default_factory=list)
    missing_tools: "list[str]" = dataclasses.field(default_factory=list)
    errors: "list[str]" = dataclasses.field(default_factory=list)
    scanned_files: "list[str]" = dataclasses.field(default_factory=list)
    # The `errors` entries whose tool signalled findings but whose report could not be read
    # (`UnreadableReport`): each counts like an unaccepted high finding -- the run holds a commit and
    # the command line exits 1 -- since nobody can tell what was found.
    unreadable_reports: "list[str]" = dataclasses.field(default_factory=list)

    def is_clean(self) -> bool:
        """True when every lock file was actually looked at by a working tool -- no tool error, no
        missing tool. Only such a result may answer for its content for the rest of the day; a
        result that never really looked is reused for a short retry interval at most (see
        `write_result_cache`/checks/deps_scan.py), so a tool installed or fixed later gets a fresh
        scan on the next commit."""
        return not self.errors and not self.missing_tools


# ---------------------------------------------------------------------------
# Accepted exceptions -- docs/ai/local/security-accepted.md
# ---------------------------------------------------------------------------

_ACCEPTED_LINE_RE = re.compile(r"^-\s*([^\s:]+)\s*:\s*(.+)$")


def accepted_list_path(root: Path) -> Path:
    return root / "docs" / "ai" / "local" / "security-accepted.md"


def load_accepted(root: Path) -> dict[str, str]:
    """advisory id -> reason, from `accepted_list_path(root)` -- {} for a missing, unreadable, or
    entirely non-matching file, never an exception (same fail-open stance every other best-effort
    read in this template takes for a project file it did not itself write yet)."""
    path = accepted_list_path(root)
    accepted: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return accepted
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _ACCEPTED_LINE_RE.match(stripped)
        if match:
            advisory_id = match.group(1).strip()
            if not advisory_id or advisory_id == "?":
                continue  # never a real advisory id (2026-09-27 review, item 7) -- accepting it
                # would silently accept every unresolved/parent-package finding at once
            accepted[advisory_id] = match.group(2).strip()
    return accepted


def is_accepted(advisory_id: str, accepted: dict[str, str]) -> bool:
    return advisory_id in accepted


# ---------------------------------------------------------------------------
# Subprocess helper -- argument lists only, never a shell string (R-safe-no-secret-cli's own
# reasoning applies here too: a shell string is one more place a path or argument could be
# misparsed).
# ---------------------------------------------------------------------------

def _run(
    args: "list[str]", cwd: Path, timeout: float = 60.0,
) -> "tuple[Optional[str], Optional[int], Optional[str], Optional[str]]":
    """(stdout, returncode, stderr, start_error). `start_error` is set only when the tool itself
    could not be run at all (timeout, executable missing/not executable) -- npm audit/composer
    audit/pip-audit all exit non-zero exactly when they *found* something, which is the normal,
    expected case here, not a failure by itself; the caller decides what a given `returncode`
    means for its own tool (2026-09-27 review, item 5: blank stdout plus an unexpected exit code
    used to come back as a silent "clean" result -- `returncode`/`stderr` are now handed back so
    each runner can tell that apart from a real "nothing found").

    At the time limit the whole process tree is ended (`actlib.end_process_tree`): on Windows
    `npm`, `pnpm` and `composer` are batch wrappers whose grandchild keeps the output pipes open,
    and `subprocess.run(timeout=...)` used to wait for it -- an `npm audit` given 3 s came back
    after 15 s, when its node child ended on its own."""
    try:
        # Every tool here prints UTF-8 JSON. Without an explicit encoding Python reads it in the
        # locale's code page (cp1252 on many Windows machines): a byte that code page lacks kills the
        # reader thread, stdout comes back empty, and a tool that exits 1 *because* it found
        # something looked like a tool that printed nothing.
        proc = subprocess.Popen(
            args, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", start_new_session=(os.name != "nt"),
        )
    except OSError as exc:
        return None, None, None, f"failed to start ({args[0]}): {exc}"
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        actlib.end_process_tree(proc)
        return None, None, None, f"timed out after {timeout:.0f}s"
    except BaseException:  # Ctrl+C in a manual run: never leave the tool behind, as subprocess.run did
        actlib.end_process_tree(proc)
        raise
    return stdout, proc.returncode, stderr, None


def _relative(path_value: object, root: Path) -> str:
    if not path_value:
        return "?"
    try:
        return str(Path(actlib.plain_real_path(str(path_value))).relative_to(Path(actlib.plain_real_path(root))))
    except (OSError, ValueError):
        return str(path_value)


# ---------------------------------------------------------------------------
# Tool runners -- each returns (findings, error); `error` never stops the other ecosystems' own
# runs in run_scan(), it is only carried into ScanResult.errors for the caller to report. An error
# text names what happened, never the tool -- run_scan() prefixes the tool (and lock file) exactly
# once when it records it (2026-09-27 review 2: the prefix used to appear twice).
# ---------------------------------------------------------------------------

def _severity_from_cvss(score: object) -> Optional[str]:
    """critical/high/moderate/low from a numeric CVSS score (osv-scanner's own `groups[].
    max_severity`, a plain number as a string) -- >=9 critical, >=7 high, >=4 moderate, else low
    (2026-09-27 review, item 8). None for anything that does not parse as a number at all, never
    an exception."""
    try:
        value = float(score)
    except (TypeError, ValueError):
        return None
    if value >= 9:
        return "critical"
    if value >= 7:
        return "high"
    if value >= 4:
        return "moderate"
    return "low"


def _osv_group_severity(vuln_id: str, groups: object) -> Optional[str]:
    """The CVSS-derived severity of `vuln_id` from `package_entry["groups"]` (each group names the
    aliased vulnerability ids it covers plus their shared `max_severity`) -- None if `groups` does
    not name this id at all, or names it with no usable score."""
    if not isinstance(groups, list):
        return None
    for group in groups:
        if not isinstance(group, dict):
            continue
        ids = group.get("ids")
        if isinstance(ids, list) and vuln_id in ids:
            severity = _severity_from_cvss(group.get("max_severity"))
            if severity:
                return severity
    return None


def _osv_severity(vuln: dict, groups: object) -> str:
    database_specific = vuln.get("database_specific")
    if isinstance(database_specific, dict) and database_specific.get("severity"):
        return normalize_severity(database_specific["severity"])
    # a raw CVSS *vector* string in vuln["severity"] is not parsed (see the module docstring) --
    # but package_entry["groups"][].max_severity is a plain numeric CVSS score, read here instead
    # (2026-09-27 review, item 8)
    group_severity = _osv_group_severity(str(vuln.get("id", "?")), groups)
    return group_severity or "unknown"


_RELEASE_NUMBER = re.compile(r"^v?\d+(\.\d+)*$")


def _release_key(text: object) -> "Optional[tuple[int, ...]]":
    """`text` as a tuple of ints when it is a plain release number (`1.2`, `v2.0.1`), else None
    (pre-release, PEP 440 suffix, hash ...). Trailing zeros are dropped so `1.2` equals `1.2.0`."""
    value = str(text).strip()
    if not _RELEASE_NUMBER.match(value):
        return None
    numbers = [int(part) for part in value.lstrip("v").split(".")]
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def _normalize_package(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _osv_fixed_info(
    vuln: dict, package: str = "", installed: str = "", ecosystem: str = "",
) -> "tuple[Optional[str], bool]":
    """(fix version to show, range-artifact mark) for one OSV record. Only the `affected` entries
    naming `package` count (all of them when none names a package or none matches it). A fixed event newer than the
    installed version wins (the smallest such one, no mark); the mark is set only when the
    installed version and every fixed event are plain release numbers and none is newer."""
    raw = vuln.get("affected")
    entries = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []

    def entry_name(entry: dict) -> str:
        info = entry.get("package")
        return str(info.get("name") or "") if isinstance(info, dict) else ""

    if any(entry_name(entry) for entry in entries):
        pypi = ecosystem.lower() == "pypi"
        named = [
            entry for entry in entries
            if entry_name(entry) == package
            or (pypi and entry_name(entry) and _normalize_package(entry_name(entry)) == _normalize_package(package))
        ]
        if named:  # none naming this package: every entry counts, as when no entry names one
            entries = named
    fixed: list[str] = []
    for entry in entries:
        for value_range in entry.get("ranges", []) if isinstance(entry.get("ranges"), list) else ():
            if not isinstance(value_range, dict):
                continue
            for event in value_range.get("events", []) if isinstance(value_range.get("events"), list) else ():
                if isinstance(event, dict) and event.get("fixed"):
                    fixed.append(str(event["fixed"]))
    if not fixed:
        return None, False
    installed_key = _release_key(installed)
    if installed_key is None:
        return fixed[0], False
    keys = [(_release_key(item), item) for item in fixed]
    newer = [(key, item) for key, item in keys if key is not None and key > installed_key]
    if newer:
        return min(newer, key=lambda pair: pair[0])[1], False
    if all(key is not None for key, _item in keys):
        return max(keys, key=lambda pair: pair[0])[1], True
    return fixed[0], False


def range_artifact_note(finding: "Finding") -> str:
    """The text (with its leading space) that marks a finding as a likely range artifact, or ""
    for an unmarked finding -- one wording for `security_scan` and the commit check."""
    if not finding.range_artifact:
        return ""
    head = f"fix {finding.fixed_version} is not newer than installed {finding.version}"
    kind, _sep, detail = finding.cross_check.partition(":")
    if kind == "reports":
        return f" [{head}, but {detail} reports this package too]"
    if kind == "absent":
        return f" [likely range artifact: {head}; {detail} does not report it]"
    return f" [likely range artifact: {head}; no cross-check: {detail or 'not run'}]"


def _looks_like_cli_mismatch(stderr: Optional[str]) -> bool:
    """True when `stderr` reads like "this flag/command does not exist" rather than a real scan
    failure -- the signal `_run_osv_scanner` uses to retry with the v2 (`scan source`) invocation
    shape after the v1 one fails (2026-09-27 review, item 11; see the module docstring for why this
    is an assumption, not a confirmed behaviour)."""
    if not stderr:
        return False
    lowered = stderr.lower()
    return any(
        phrase in lowered
        for phrase in ("unknown command", "unknown flag", "unrecognized", "flag needs an argument")
    )


def _unexpected_empty_output(returncode: Optional[int]) -> bool:
    """True when a tool printed nothing at all *and* exited with a code that is not the plain
    "ran cleanly" 0 -- the signal that this is a real failure (crashed, misconfigured, no network),
    not the ordinary "found nothing" case (2026-09-27 review, item 5): a real vulnerability report
    always carries JSON, so blank stdout together with a non-zero exit is never a clean run."""
    return returncode is not None and returncode != 0


# The exit codes a tool uses for "found something", per runner: 1 for osv-scanner (127/128 are its
# own failures) and npm/pnpm audit (a failure there prints a JSON `error`), composer audit's bit 1
# ("vulnerable") as 1 or 3 (with bit 2, "abandoned"). pip-audit exits 1 for findings *and* for its
# own fatal errors (no network, a traceback), both times with empty stdout -- so for pip-audit only
# a non-empty but unreadable report counts, an empty one stays a plain error.
_FINDINGS_EXIT_1 = frozenset({1})
_COMPOSER_FINDINGS_EXIT = frozenset({1, 3})
_NO_FINDINGS_EXIT: "frozenset[int]" = frozenset()


class UnreadableReport(str):
    """A tool error whose tool exited with its "found something" code (`_FINDINGS_EXIT_1` and its
    siblings, per runner) but whose report could not be read (no output, or no valid JSON). It is
    never a clean result: there
    may be findings nobody has seen. A `str`, so every caller that prints errors keeps working;
    `run_scan` lists it in `ScanResult.unreadable_reports` as well."""


def _tool_error(returncode: Optional[int], message: str, findings_codes: "frozenset[int]") -> str:
    if returncode in findings_codes:
        return UnreadableReport(f"{message} -- the exit code means findings, the report is unreadable")
    return message


def _silent_findings_error(
    returncode: Optional[int], findings_codes: "frozenset[int]", detail: str,
) -> Optional[str]:
    """An `UnreadableReport` for a report that parsed but yielded no finding although the tool exited with
    its "found something" code -- `null`, a changed schema, npm 6's `advisories` form: the findings are
    there, nobody has read them. None when the exit code is not one of `findings_codes` (a clean run)."""
    if returncode in findings_codes:
        return UnreadableReport(f"{detail} -- the exit code means findings, none could be read from the report")
    return None


def _empty_output_error(returncode: Optional[int], stderr: Optional[str], findings_codes: "frozenset[int]") -> str:
    detail = (stderr or "").strip().splitlines()[:1]
    return _tool_error(
        returncode, f"exited {returncode} with no output" + (f" ({detail[0]})" if detail else ""), findings_codes,
    )


def _unparsable_output_error(
    returncode: Optional[int], exc: json.JSONDecodeError, findings_codes: "frozenset[int]",
) -> str:
    return _tool_error(returncode, f"could not parse its own JSON output ({exc})", findings_codes)


# osv-scanner is given every lock file as an argument. A few hundred absolute paths overrun the
# Windows command-line limit (32,767 characters; a `.cmd` shim only 8,191), so the files go to it in
# chunks whose arguments stay below this many characters.
_OSV_ARGV_BUDGET = 6000


def _osv_chunks(lock_paths: "list[Path]") -> "list[list[Path]]":
    chunks: "list[list[Path]]" = []
    current: "list[Path]" = []
    size = 0
    for path in lock_paths:
        cost = len(str(path)) + 20  # the path, its `-L`/`--lockfile=` flag and the separators
        if current and size + cost > _OSV_ARGV_BUDGET:
            chunks.append(current)
            current, size = [], 0
        current.append(path)
        size += cost
    if current:
        chunks.append(current)
    return chunks


def _run_osv_scanner(
    tool_path: str, root: Path, lock_paths: "list[Path]",
) -> "tuple[list[Finding], Optional[str]]":
    """One osv-scanner run over `lock_paths`, split into several calls when the list would not fit
    on one command line; the findings are joined, the first error wins -- an `UnreadableReport` wins
    over a plain error, so a later chunk's unread findings are never hidden behind an earlier note."""
    findings: "list[Finding]" = []
    error: Optional[str] = None
    for chunk in _osv_chunks(lock_paths) or [[]]:
        chunk_findings, chunk_error = _run_osv_scanner_chunk(tool_path, root, chunk)
        findings.extend(chunk_findings)
        if error is None or (isinstance(chunk_error, UnreadableReport) and not isinstance(error, UnreadableReport)):
            error = chunk_error or error
    return findings, error


def _run_osv_scanner_chunk(
    tool_path: str, root: Path, lock_paths: "list[Path]",
) -> "tuple[list[Finding], Optional[str]]":
    args_v1 = [tool_path, "--format", "json"]
    for path in lock_paths:
        args_v1 += ["-L", str(path)]
    stdout, returncode, stderr, start_error = _run(args_v1, root, timeout=_OSV_TIMEOUT)
    if start_error:
        return [], start_error
    if (not stdout or not stdout.strip()) and _looks_like_cli_mismatch(stderr):
        # v2 moved every scan mode under `scan` -- retry once with that shape (item 11, unverified)
        args_v2 = [tool_path, "scan", "source", "--format", "json"]
        args_v2 += [f"--lockfile={path}" for path in lock_paths]
        stdout, returncode, stderr, start_error = _run(args_v2, root, timeout=_OSV_TIMEOUT)
        if start_error:
            return [], start_error
    if not stdout or not stdout.strip():
        if _unexpected_empty_output(returncode):
            return [], _empty_output_error(returncode, stderr, _FINDINGS_EXIT_1)
        return [], None
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return [], _unparsable_output_error(returncode, exc, _FINDINGS_EXIT_1)

    findings: list[Finding] = []
    for scan_result in data.get("results", []) if isinstance(data, dict) else ():
        if not isinstance(scan_result, dict):
            continue
        source = scan_result.get("source")
        lock_file = _relative((source or {}).get("path") if isinstance(source, dict) else None, root)
        for package_entry in scan_result.get("packages", []) if isinstance(scan_result.get("packages"), list) else ():
            if not isinstance(package_entry, dict):
                continue
            package_info = package_entry.get("package") or {}
            name = str(package_info.get("name", "?"))
            version = str(package_info.get("version", "?"))
            ecosystem = str(package_info.get("ecosystem", "?"))
            groups = package_entry.get("groups")
            for vuln in package_entry.get("vulnerabilities", []) if isinstance(package_entry.get("vulnerabilities"), list) else ():
                if not isinstance(vuln, dict):
                    continue
                fixed_version, artifact = _osv_fixed_info(vuln, name, version, ecosystem)
                findings.append(Finding(
                    ecosystem=ecosystem, package=name, version=version,
                    advisory_id=str(vuln.get("id", "?")),
                    severity=_osv_severity(vuln, groups),
                    fixed_version=fixed_version,
                    lock_file=lock_file,
                    summary=str(vuln.get("summary") or "")[:200],
                    range_artifact=artifact,
                ))
    if not findings:
        return [], _silent_findings_error(returncode, _FINDINGS_EXIT_1, "osv-scanner JSON holds no vulnerability")
    return findings, None


def _run_npm_audit(tool_path: str, root: Path, lock_path: Path) -> "tuple[list[Finding], Optional[str]]":
    stdout, returncode, stderr, start_error = _run([tool_path, "audit", "--json"], lock_path.parent, timeout=_TOOL_TIMEOUT)
    if start_error:
        return [], start_error
    if not stdout or not stdout.strip():
        if _unexpected_empty_output(returncode):
            return [], _empty_output_error(returncode, stderr, _FINDINGS_EXIT_1)
        return [], None
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return [], _unparsable_output_error(returncode, exc, _FINDINGS_EXIT_1)
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        # npm's own top-level {"error": {...}} shape (bad lockfile, network, ...) -- not a
        # vulnerability report at all (2026-09-27 review, item 5)
        error_info = data["error"]
        message = error_info.get("summary") or error_info.get("code") or "unknown npm error"
        return [], str(message)

    findings: list[Finding] = []
    vulnerabilities = data.get("vulnerabilities") if isinstance(data, dict) else None
    if isinstance(vulnerabilities, dict):
        for name, entry in vulnerabilities.items():
            if not isinstance(entry, dict):
                continue
            severity = normalize_severity(entry.get("severity"))
            fix_available = entry.get("fixAvailable")
            fixed_version = fix_available.get("version") if isinstance(fix_available, dict) else None
            via = entry.get("via") if isinstance(entry.get("via"), list) else []
            # a `via` entry that is a plain string names a parent package, not an advisory of its
            # own -- and a dict entry with none of these three fields identifies no real advisory
            # either (2026-09-27 review, item 7); either way it is skipped rather than falling
            # back to a synthetic "?" id, which used to slip past load_accepted's own id check too
            advisory_ids = [
                str(item.get("source") or item.get("url") or item.get("title"))
                for item in via
                if isinstance(item, dict) and (item.get("source") or item.get("url") or item.get("title"))
            ]
            for advisory_id in advisory_ids:
                findings.append(Finding(
                    ecosystem="npm", package=str(name), version=str(entry.get("range", "?")),
                    advisory_id=advisory_id, severity=severity, fixed_version=fixed_version,
                    lock_file=_relative(lock_path, root),
                ))
    if not findings:
        return [], _silent_findings_error(returncode, _FINDINGS_EXIT_1, "npm audit JSON holds no advisory")
    return findings, None


_PNPM_MIN_MAJOR = 9


def _pnpm_too_old(tool_path: str, root: Path) -> Optional[str]:
    """A message when `pnpm --version` names a major below `_PNPM_MIN_MAJOR` (older audit output
    and endpoint), else None -- an unreadable version is not held against the tool."""
    stdout, _returncode, _stderr, start_error = _run([tool_path, "--version"], root, timeout=_TOOL_TIMEOUT)
    if start_error or not stdout:
        return None
    match = re.match(r"\s*v?(\d+)\.", stdout)
    if match and int(match.group(1)) < _PNPM_MIN_MAJOR:
        return f"pnpm {stdout.strip()} is older than {_PNPM_MIN_MAJOR}"
    return None


def _run_pnpm_audit(tool_path: str, root: Path, lock_path: Path) -> "tuple[list[Finding], Optional[str]]":
    # Output shape: pnpm audit --json prints npm's classic audit report,
    # {"advisories": {"<id>": {"module_name", "severity", "vulnerable_versions", "patched_versions",
    # "github_advisory_id", "url", "title"}}, "metadata": ...}; the id kept is the GHSA one, the same
    # key osv-scanner reports. Checked against pnpm 12 (assumption for older majors); the npm-style
    # "vulnerabilities" map is read too, in case a newer pnpm prints that form.
    stdout, returncode, stderr, start_error = _run([tool_path, "audit", "--json"], lock_path.parent, timeout=_TOOL_TIMEOUT)
    if start_error:
        return [], start_error
    if not stdout or not stdout.strip():
        if _unexpected_empty_output(returncode):
            return [], _empty_output_error(returncode, stderr, _FINDINGS_EXIT_1)
        return [], None
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return [], _unparsable_output_error(returncode, exc, _FINDINGS_EXIT_1)
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        error_info = data["error"]
        message = error_info.get("message") or error_info.get("summary") or error_info.get("code") or "unknown pnpm error"
        return [], str(message)

    findings: list[Finding] = []
    advisories = data.get("advisories") if isinstance(data, dict) else None
    if isinstance(advisories, dict):
        for key, entry in advisories.items():
            if not isinstance(entry, dict):
                continue
            advisory_id = str(entry.get("github_advisory_id") or entry.get("id") or key or "")
            if not advisory_id or advisory_id == "?":
                continue
            patched = str(entry.get("patched_versions") or "").strip()
            installed = ""
            entry_findings = entry.get("findings")
            if isinstance(entry_findings, list):
                for found in entry_findings:
                    if isinstance(found, dict) and found.get("version"):
                        installed = str(found["version"])
                        break
            findings.append(Finding(
                ecosystem="pnpm", package=str(entry.get("module_name", "?")),
                version=installed or str(entry.get("vulnerable_versions", "?")),
                advisory_id=advisory_id, severity=normalize_severity(entry.get("severity")),
                fixed_version=patched if patched and patched != "<0.0.0" else None,
                lock_file=_relative(lock_path, root),
                summary=str(entry.get("title") or "")[:200],
            ))
    vulnerabilities = data.get("vulnerabilities") if isinstance(data, dict) else None
    if isinstance(vulnerabilities, dict) and not findings:
        for name, entry in vulnerabilities.items():
            if not isinstance(entry, dict):
                continue
            via = entry.get("via") if isinstance(entry.get("via"), list) else []
            for item in via:
                if isinstance(item, dict) and (item.get("url") or item.get("source")):
                    advisory_id = str(item.get("url") or item.get("source")).rstrip("/").rsplit("/", 1)[-1]
                    findings.append(Finding(
                        ecosystem="pnpm", package=str(name), version=str(entry.get("range", "?")),
                        advisory_id=advisory_id, severity=normalize_severity(entry.get("severity")),
                        fixed_version=None, lock_file=_relative(lock_path, root),
                    ))
    if not isinstance(data, dict) or not (isinstance(advisories, dict) or isinstance(vulnerabilities, dict)):
        keys = sorted(str(k) for k in data) if isinstance(data, dict) else type(data).__name__
        return [], _tool_error(returncode, f"unexpected pnpm audit JSON (keys: {keys})", _FINDINGS_EXIT_1)
    if (not findings and returncode == 0 and isinstance(advisories, dict) and not advisories
            and ("vulnerabilities" not in data or vulnerabilities == {})):
        # Exit 0 with an empty advisory map is clean whatever the counters say: pnpm 12 still counts a
        # finding that the project's audit settings ignore (`auditConfig.ignoreGhsas`) in
        # metadata.vulnerabilities, but leaves it out of the advisories and exits 0. A report that
        # lists nothing and exits 1, or a report with an npm-style vulnerabilities map, stays as below.
        return [], None
    if not findings:
        metadata = data.get("metadata")
        counts = metadata.get("vulnerabilities") if isinstance(metadata, dict) else None
        if isinstance(counts, dict):
            total = sum(v for v in counts.values() if isinstance(v, int) and not isinstance(v, bool))
            if total > 0:
                return [], _tool_error(
                    returncode, f"pnpm audit reports {total} vulnerabilities but none could be read from its JSON",
                    _FINDINGS_EXIT_1,
                )
            if any(isinstance(v, int) and not isinstance(v, bool) for v in counts.values()):
                # The report itself counts zero: clean, whatever the exit code.
                return [], None
    if not findings:
        return [], _silent_findings_error(returncode, _FINDINGS_EXIT_1, "pnpm audit JSON holds no advisory")
    return findings, None


def _run_composer_audit(tool_path: str, root: Path, lock_path: Path) -> "tuple[list[Finding], Optional[str]]":
    # --no-plugins --no-scripts: a vendor/ composer plugin or script is dependency code, never run
    # just to audit the dependency it comes from (2026-09-27 review, item 6); --no-interaction:
    # never pause for a prompt in an unattended hook.
    args = [tool_path, "audit", "--format=json", "--no-plugins", "--no-scripts", "--no-interaction"]
    stdout, returncode, stderr, start_error = _run(args, lock_path.parent, timeout=_TOOL_TIMEOUT)
    if start_error:
        return [], start_error
    if not stdout or not stdout.strip():
        if _unexpected_empty_output(returncode):
            return [], _empty_output_error(returncode, stderr, _COMPOSER_FINDINGS_EXIT)
        return [], None
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return [], _unparsable_output_error(returncode, exc, _COMPOSER_FINDINGS_EXIT)

    findings: list[Finding] = []
    advisories = data.get("advisories") if isinstance(data, dict) else None
    if isinstance(advisories, dict):
        for package_name, entries in advisories.items():
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                findings.append(Finding(
                    ecosystem="composer", package=str(package_name),
                    version=str(entry.get("affectedVersions", "?")),
                    advisory_id=str(entry.get("advisoryId") or entry.get("cve") or "?"),
                    severity=normalize_severity(entry.get("severity")),
                    fixed_version=None,  # composer audit's own JSON never names one, see the docstring
                    lock_file=_relative(lock_path, root),
                    summary=str(entry.get("title") or "")[:200],
                ))
    if not findings:
        return [], _silent_findings_error(returncode, _COMPOSER_FINDINGS_EXIT, "composer audit JSON holds no advisory")
    return findings, None


def _run_pip_audit(tool_path: str, root: Path, lock_path: Path) -> "tuple[list[Finding], Optional[str]]":
    # --disable-pip --no-deps: read the pins straight from the file, never install or resolve
    # anything (see the module docstring's "pip-audit mode").
    args = [
        tool_path, "--format", "json", "--disable-pip", "--no-deps",
        "--progress-spinner", "off", "-r", str(lock_path),
    ]
    stdout, returncode, stderr, start_error = _run(args, root, timeout=_TOOL_TIMEOUT)
    if start_error:
        return [], start_error
    if not stdout or not stdout.strip():
        if _unexpected_empty_output(returncode):
            return [], _empty_output_error(returncode, stderr, _NO_FINDINGS_EXIT)
        return [], None
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return [], _unparsable_output_error(returncode, exc, _FINDINGS_EXIT_1)

    dependencies = data.get("dependencies") if isinstance(data, dict) else (data if isinstance(data, list) else None)
    findings: list[Finding] = []
    if isinstance(dependencies, list):
        for dependency in dependencies:
            if not isinstance(dependency, dict):
                continue
            name = str(dependency.get("name", "?"))
            version = str(dependency.get("version", "?"))
            for vuln in dependency.get("vulns", []) if isinstance(dependency.get("vulns"), list) else ():
                if not isinstance(vuln, dict):
                    continue
                fix_versions = vuln.get("fix_versions")
                fixed = str(fix_versions[0]) if isinstance(fix_versions, list) and fix_versions else None
                findings.append(Finding(
                    ecosystem="python", package=name, version=version,
                    advisory_id=str(vuln.get("id", "?")),
                    severity="unknown",  # pip-audit's own JSON carries no severity field at all
                    fixed_version=fixed,
                    lock_file=_relative(lock_path, root),
                    summary=str(vuln.get("description") or "")[:200],
                ))
    return findings, None


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def _record_error(result: ScanResult, text: str, error: str) -> None:
    """`text` (the error with its tool and lock file) into `result.errors`, and into
    `result.unreadable_reports` too when `error` is an `UnreadableReport`."""
    result.errors.append(text)
    if isinstance(error, UnreadableReport):
        result.unreadable_reports.append(text)


def _cross_check_lock(
    key: str, lock_path: Path, root: Path, tools: "dict[str, str]",
) -> "tuple[Optional[set[str]], str, str]":
    """(package names the ecosystem's own tool reports, tool name, reason). The names are None
    when no cross-check was possible, with the reason."""
    runners = {"npm": ("npm", _run_npm_audit), "pnpm": ("pnpm", _run_pnpm_audit),
               "composer": ("composer", _run_composer_audit)}
    if key == "python":
        if lock_path.name not in PIP_AUDIT_LOCK_NAMES:
            return None, "", f"pip-audit does not read {lock_path.name}"
        tool, function = "pip-audit", _run_pip_audit
    elif key in runners:
        tool, function = runners[key]
    else:
        return None, "", f"no audit tool for {lock_path.name} here"
    if tool not in tools:
        return None, tool, f"{tool} is not installed"
    if tool == "pnpm":
        too_old = _pnpm_too_old(tools[tool], root)
        if too_old:
            return None, tool, str(too_old).splitlines()[0]
    found, error = function(tools[tool], root, lock_path)
    if error:
        lines = str(error).splitlines()
        return None, tool, f"{tool} failed: {lines[0] if lines else 'no message'}"
    if key == "python":
        return {_normalize_package(item.package) for item in found}, tool, ""
    return {item.package for item in found}, tool, ""


def _cross_check_artifacts(
    findings: "list[Finding]", root: Path, lock_files: "dict[str, list[Path]]", tools: "dict[str, str]",
) -> "list[Finding]":
    """`findings` with every range-artifact one given the outcome of the ecosystem's own audit tool,
    one run per lock file. An error of that run is no scan error: it only becomes the reason."""
    by_lock = {_relative(path, root): (key, path) for key, paths in lock_files.items() for path in paths}
    outcomes: dict[str, "tuple[Optional[set[str]], str, str]"] = {}
    checked: list[Finding] = []
    for finding in findings:
        if not finding.range_artifact:
            checked.append(finding)
            continue
        entry = by_lock.get(finding.lock_file)
        if finding.lock_file not in outcomes:
            if entry is None:
                outcomes[finding.lock_file] = (None, "", f"lock file {finding.lock_file} not found for the cross-check")
            else:
                outcomes[finding.lock_file] = _cross_check_lock(entry[0], entry[1], root, tools)
        names, tool, reason = outcomes[finding.lock_file]
        if names is None:
            outcome = f"none:{reason}"
        else:
            wanted = _normalize_package(finding.package) if entry and entry[0] == "python" else finding.package
            outcome = f"{'reports' if wanted in names else 'absent'}:{tool}"
        checked.append(dataclasses.replace(finding, cross_check=outcome))
    return checked


def run_scan(root: Path, lock_files: "Optional[dict[str, list[Path]]]" = None) -> ScanResult:
    """One scan of `root`'s lock files: `osv-scanner` if installed (every detected lock file, one
    call), else one ecosystem-specific fallback tool per ecosystem that has one and is installed
    (npm/pnpm/composer/pip-audit); an ecosystem with a lock file but no available tool at all
    (`yarn`/`go`/`cargo` without `osv-scanner`, or `python`'s own fallback missing pip-audit)
    is named in `.missing_tools` and simply not scanned -- never a reason to fail the whole run."""
    result = ScanResult()
    if lock_files is None:
        lock_files = detect_lock_files(root)
    if not lock_files:
        return result

    all_lock_paths = [path for paths in lock_files.values() for path in paths]
    result.scanned_files = [_relative(path, root) for path in all_lock_paths]
    tools = available_tools()

    if "osv-scanner" in tools:
        findings, error = _run_osv_scanner(tools["osv-scanner"], root, all_lock_paths)
        result.tools_used.append("osv-scanner")
        if error:
            _record_error(result, f"osv-scanner: {error}", error)
        result.findings.extend(_cross_check_artifacts(findings, root, lock_files, tools))
        return result

    if "npm" in lock_files:
        if "npm" in tools:
            for lock_path in lock_files["npm"]:
                findings, error = _run_npm_audit(tools["npm"], root, lock_path)
                if "npm" not in result.tools_used:
                    result.tools_used.append("npm")
                if error:
                    _record_error(result, f"npm audit ({_relative(lock_path, root)}): {error}", error)
                result.findings.extend(findings)
        else:
            result.missing_tools.append(
                f"osv-scanner ({INSTALL_HINTS['osv-scanner']}) or npm ({INSTALL_HINTS['npm']}) -- "
                "package-lock.json not scanned"
            )

    if "pnpm" in lock_files:
        too_old = _pnpm_too_old(tools["pnpm"], root) if "pnpm" in tools else None
        if "pnpm" in tools and not too_old:
            for lock_path in lock_files["pnpm"]:
                findings, error = _run_pnpm_audit(tools["pnpm"], root, lock_path)
                if "pnpm" not in result.tools_used:
                    result.tools_used.append("pnpm")
                if error:
                    _record_error(result, f"pnpm audit ({_relative(lock_path, root)}): {error}", error)
                result.findings.extend(findings)
        else:
            reason = f" ({too_old})" if too_old else ""
            result.missing_tools.append(
                f"osv-scanner ({INSTALL_HINTS['osv-scanner']}) or pnpm ({INSTALL_HINTS['pnpm']}){reason} -- "
                "pnpm-lock.yaml not scanned"
            )

    if "composer" in lock_files:
        if "composer" in tools:
            for lock_path in lock_files["composer"]:
                findings, error = _run_composer_audit(tools["composer"], root, lock_path)
                if "composer" not in result.tools_used:
                    result.tools_used.append("composer")
                if error:
                    _record_error(result, f"composer audit ({_relative(lock_path, root)}): {error}", error)
                result.findings.extend(findings)
        else:
            result.missing_tools.append(
                f"osv-scanner ({INSTALL_HINTS['osv-scanner']}) or composer ({INSTALL_HINTS['composer']}) "
                "-- composer.lock not scanned"
            )

    python_locks = lock_files.get("python", [])
    pip_audit_locks = [path for path in python_locks if path.name in PIP_AUDIT_LOCK_NAMES]
    other_python_locks = [path for path in python_locks if path.name not in PIP_AUDIT_LOCK_NAMES]
    if pip_audit_locks:
        if "pip-audit" in tools:
            for lock_path in pip_audit_locks:
                findings, error = _run_pip_audit(tools["pip-audit"], root, lock_path)
                if "pip-audit" not in result.tools_used:
                    result.tools_used.append("pip-audit")
                if error:
                    _record_error(result, f"pip-audit ({_relative(lock_path, root)}): {error}", error)
                result.findings.extend(findings)
        else:
            result.missing_tools.append(
                f"osv-scanner ({INSTALL_HINTS['osv-scanner']}) or pip-audit ({INSTALL_HINTS['pip-audit']}) "
                "-- requirements not scanned"
            )
    if other_python_locks:
        # a missing tool, not a tool failure (2026-09-27 review, item 14) -- osv-scanner is simply
        # not installed here, nothing actually ran and failed
        result.missing_tools.append(
            "poetry.lock/Pipfile.lock only scanned via osv-scanner (not installed) -- pip-audit's "
            "own --disable-pip --no-deps mode needs a plain requirements.txt"
        )

    for ecosystem in ("yarn", "go", "cargo"):
        if ecosystem in lock_files:
            result.missing_tools.append(
                f"osv-scanner ({INSTALL_HINTS['osv-scanner']}) -- {ecosystem}'s lock file has no "
                "other supported tool here"
            )
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _format_finding_line(finding: Finding, accepted: "dict[str, str]") -> str:
    fixed = f" -> fix: {finding.fixed_version}" if finding.fixed_version else ""
    note = f" [accepted: {accepted[finding.advisory_id]}]" if finding.advisory_id in accepted else ""
    return (
        f"{finding.severity:<8} {finding.package} {finding.version} ({finding.advisory_id}) "
        f"in {finding.lock_file}{fixed}{range_artifact_note(finding)}{note}"
    )


def main(argv: "Optional[list[str]]" = None) -> int:
    # Messages can carry non-ASCII characters (em dash); a Windows console or a redirect otherwise
    # uses a legacy code page instead of UTF-8, which would corrupt or crash on them. Same fix as
    # .act/scripts/rules.py.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description=(
            "Security check Art B -- dependency-vulnerability scan via osv-scanner or an "
            "ecosystem's own audit tool (npm audit / pnpm audit / composer audit / pip-audit). Read-only "
            "except for the chosen tool's own network lookup; never installs or builds anything."
        ),
    )
    parser.add_argument("--deps", action="store_true", help="run the scan and print a summary")
    parser.add_argument("--json", action="store_true", help="with --deps: print the result as JSON instead of text")
    args = parser.parse_args(argv)

    if not args.deps:
        parser.print_help()
        return 0

    try:
        root = actlib.repo_root()
    except RuntimeError as exc:
        print(f"[security_scan] {exc}", file=sys.stderr)
        return 2

    result = run_scan(root)
    accepted = load_accepted(root)

    if args.json:
        print(json.dumps(dataclasses.asdict(result), ensure_ascii=False, indent=2))
    else:
        if not result.scanned_files:
            print("[security_scan] no lock file found -- nothing to scan")
        else:
            print(f"[security_scan] scanned: {', '.join(result.scanned_files)}")
            if result.tools_used:
                print(f"[security_scan] tool(s): {', '.join(result.tools_used)}")
            for missing in result.missing_tools:
                print(f"[security_scan] note: missing tool -- {missing}")
            for error in result.errors:
                print(f"[security_scan] note: {error}")
            if result.findings:
                for finding in result.findings:
                    print("  " + _format_finding_line(finding, accepted))
            for report in result.unreadable_reports:
                print(f"[security_scan] UNREAD FINDINGS: {report}")
            if not result.findings:
                if result.is_clean():
                    print("[security_scan] no known vulnerability found")
                else:
                    print("[security_scan] scan incomplete -- no clean result, see the notes above")

    unaccepted_high = [
        finding for finding in result.findings
        if finding.severity in ("critical", "high") and not is_accepted(finding.advisory_id, accepted)
    ]
    return 1 if unaccepted_high or result.unreadable_reports else 0


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main())
