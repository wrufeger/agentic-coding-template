#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Shared library for every script under .act/scripts/ and .act/hooks/ — the single place that
#          knows how to resolve template vs. project files, and how to read/write the small state files
#          the template keeps outside of .act/ (lock file with the hashes of the generated files, per-checkout
#          identity and notes cache, project config). Stdlib only, no third-party dependencies.
#
# Usage: not run directly — imported, e.g. `import actlib` from a script in the same directory
#        (.act/scripts/ or .act/hooks/, both add their own directory to sys.path automatically).
#
# Output format: this module has no CLI output of its own; each function's return value is documented
#        at the function.
#
# Conventions used throughout:
#   - All paths are pathlib.Path, resolved relative to repo_root() unless documented otherwise.
#   - All file I/O is UTF-8, explicit.
#   - JSON files are written with indent=2, sorted only where noted, and a trailing newline.
#   - "Unknown fields" in a JSON state file (keys not part of the documented schema) are preserved on
#     write: a write merges onto the file's current content instead of replacing it outright.

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import traceback
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, NamedTuple, Optional, Sequence


# Pauses between the replace attempts below, in seconds: about 0.35 s in all, so a hook stays fast.
_REPLACE_RETRY_PAUSES = (0.05, 0.05, 0.1, 0.15)


def replace_file(src: "str | os.PathLike[str]", dst: "str | os.PathLike[str]") -> None:
    """os.replace(src, dst), with a few short retries on Windows only. There a virus scanner, an
    indexer or an IDE can hold the just-written file open for a moment, and the rename then fails
    with PermissionError although nothing is wrong. If the fifth attempt fails too, its PermissionError
    is raised unchanged (not wrapped). On every other platform this is a plain os.replace."""
    if sys.platform != "win32":
        os.replace(src, dst)
        return
    for pause in _REPLACE_RETRY_PAUSES:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(pause)
    os.replace(src, dst)


def read_text_retrying(path: "str | os.PathLike[str]", encoding: str = "utf-8") -> str:
    """Path(path).read_text(encoding), with the same short retries as replace_file, on Windows only.
    There a scanner or indexer can hold a just-renamed file open without read sharing, and the read
    then fails with PermissionError for a moment. If the fifth attempt fails too, its PermissionError
    is raised unchanged; every other error is raised at once. Elsewhere this is a plain read."""
    if sys.platform != "win32":
        return Path(path).read_text(encoding=encoding)
    for pause in _REPLACE_RETRY_PAUSES:
        try:
            return Path(path).read_text(encoding=encoding)
        except PermissionError:
            time.sleep(pause)
    return Path(path).read_text(encoding=encoding)


# ---------------------------------------------------------------------------
# Short-lived folders: <project>/.act-local/tmp/, else the system temp directory
# ---------------------------------------------------------------------------

def scratch_base(root: "Optional[Path]") -> Optional[str]:
    """`<root>/.act-local/tmp` (created if needed) when `root` is a project (it has `.act/` or
    `.act-local/`) and neither `.act-local` nor its `tmp` folder is a link or junction (or leaves the project),
    else None. None means: the caller falls back to the system temp directory for its hook-internal
    short-lived folders (the copies a check makes while it runs); nothing is ever written through a link.
    Never raises."""
    if root is None:
        return None
    try:
        root = Path(root)
        if not ((root / ".act").is_dir() or (root / ".act-local").is_dir()):
            return None
        base = root / ".act-local" / "tmp"
        if not local_write_ok(root, base):
            return None  # .act-local or its tmp folder is a link: the caller falls back, nothing goes through it
        base.mkdir(parents=True, exist_ok=True)
        return str(base)
    except OSError:
        return None


def remove_tree(path: "str | os.PathLike[str]") -> None:
    """Removes a folder the caller made, never raising: read-only files are made writable first
    (Windows refuses to delete them), and a few short retries cover a git child or a scanner that still
    holds a file open for a moment."""
    for attempt in range(8):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.isdir(path):
            return
        _make_writable(path)
        if attempt < 7:
            time.sleep(0.25)


def _is_link_or_junction(info: os.stat_result) -> bool:
    """True for a symbolic link and, on Windows, any reparse point (a junction too: before Python 3.12
    `os.walk` and `os.path.islink` take a junction for a plain folder and enter it)."""
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _make_writable(path: "str | os.PathLike[str]") -> None:
    """Clears the read-only bit of every file below `path`, never entering or touching a link or junction
    (`chmod` would follow it to a target that may lie outside the folder)."""
    stack = [os.fspath(path)]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                children = list(entries)
        except OSError:
            continue
        for child in children:
            try:
                info = child.stat(follow_symlinks=False)
            except OSError:
                continue
            if _is_link_or_junction(info):
                continue
            if stat.S_ISDIR(info.st_mode):
                stack.append(child.path)
                continue
            try:
                os.chmod(child.path, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Links and junctions on the way to a write
# ---------------------------------------------------------------------------

_REPARSE_POINT = 0x400        # FILE_ATTRIBUTE_REPARSE_POINT (st_file_attributes)
_NAME_SURROGATE = 0x20000000  # reparse tag bit: the point stands for another file system object


def is_redirect(info: os.stat_result) -> bool:
    """True for a symbolic link, a Windows junction or another reparse point that stands for another file
    system object (a name surrogate). Works on Python 3.9: `Path.is_symlink()` and `os.path.islink` are False
    for a junction in every version (3.12 added `os.path.isjunction` and `Path.is_junction` for it), but the
    attributes of an `os.lstat` result show it (`st_reparse_tag` exists on Windows since 3.8). A reparse point
    of unknown tag counts as a redirect; a cloud placeholder file
    (OneDrive and the like) carries another tag and does not. Unlike `_is_link_or_junction`, which
    deletion uses and which takes every reparse point for one."""
    if stat.S_ISLNK(info.st_mode):
        return True
    if not getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        return False
    tag = getattr(info, "st_reparse_tag", 0)
    return not tag or bool(tag & _NAME_SURROGATE)


def link_on_path(root: "str | os.PathLike[str]", path: "str | os.PathLike[str]") -> Optional[Path]:
    """The first component below `root` on the way to `path` (`path` itself included) that is a link or
    junction, else None. `root` itself is not looked at: the owner may reach the project through a link.
    A component that does not exist ends the walk with None (what is created there is a real folder).
    A `path` that does not lie below `root` is returned itself: nothing there may be written. Names are
    compared as spelled (`..` is folded first), a link is never followed. A component that cannot be
    examined (an `lstat` error other than "not there") is returned too: not safe."""
    return _blocking_component(root, path)[0]


def _blocking_component(root: "str | os.PathLike[str]", path: "str | os.PathLike[str]") -> "tuple[Optional[Path], bool]":
    """(the component `link_on_path` names or None, True when it is named because it cannot be examined)."""
    base = os.path.abspath(root)
    target = os.path.abspath(path)
    try:
        parts = Path(target).relative_to(base).parts
    except ValueError:
        return Path(target), False
    current = base
    for part in parts:
        current = os.path.join(current, part)
        try:
            info = os.lstat(current)
        except (FileNotFoundError, NotADirectoryError):
            return None, False
        except OSError:
            return Path(current), True  # cannot tell: not safe
        if is_redirect(info):
            return Path(current), False
    return None, False


def plain_real_path(path: "str | os.PathLike[str]") -> str:
    """`os.path.realpath(path)` without the Windows extended prefix, which `realpath` may keep on one of two
    paths it resolves: `\\\\?\\UNC\\h\\s\\x` becomes `\\\\h\\s\\x`, `\\\\?\\X:\\x` (or `\\\\?\\X:`) becomes `X:\\x`;
    any other value stays as it is. Every comparison of two real paths that decides a check goes through this, so
    that the prefix on one side never makes a path inside the project look elsewhere; dispatch.py and statusline.py
    keep a plain `realpath` on purpose (only their bytecode cache depends on it), migrations/_links.py has its own
    copy. `realpath` is looked up at the call, through the module, never imported by name."""
    value = os.path.realpath(path)
    if value[:8].upper() == "\\\\?\\UNC\\":
        return "\\\\" + value[8:]
    if value.startswith("\\\\?\\") and value[5:6] == ":" and value[4:5].isalpha() and value[6:7] in ("", "\\"):
        return value[4:]
    return value


def outside_project(root: "str | os.PathLike[str]", path: "str | os.PathLike[str]") -> bool:
    """True when the real path of `path` (every link resolved, a missing tail kept as spelled) does not
    lie under the real path of `root`, or cannot be resolved. The check that catches a redirect
    `link_on_path` did not name. On Windows `realpath` may keep the extended `\\\\?\\` prefix on one of the
    two paths; it is stripped from both, and a `..` it kept is collapsed, before they are compared."""
    try:
        real_root = os.path.normcase(os.path.normpath(plain_real_path(root)))
        real = os.path.normcase(os.path.normpath(plain_real_path(path)))
        return os.path.commonpath([real_root, real]) != real_root
    except (OSError, ValueError):  # unresolvable is unsafe; ValueError: another drive
        return True


def link_problem(root: "str | os.PathLike[str]", path: "str | os.PathLike[str]") -> str:
    """"" when `path` may be written below the project `root`: no component from `root` down to it is a
    link or junction, and its real path stays under the real path of `root`. Else one short line saying
    which component is a link, or that the path leaves the project (project-relative names, no absolute
    path). The check is made at one moment; a link planted between it and the write is not caught."""
    base = os.path.abspath(root)

    def shown(item: "str | os.PathLike[str]") -> str:
        try:
            return Path(os.path.abspath(item)).relative_to(base).as_posix() or "."
        except ValueError:
            return Path(item).name or "?"

    linked, unexaminable = _blocking_component(root, path)
    if linked is not None:
        try:
            Path(linked).relative_to(base)
        except ValueError:
            return f"{shown(linked)} is not below the project"
        if unexaminable:
            return f"{shown(linked)} cannot be examined"
        return f"{shown(linked)} is a link or junction"
    if outside_project(root, path):
        return f"{shown(path)} resolves outside the project"
    return ""


# Why a write under .act-local/ was skipped in this process (see local_write_ok); the session start
# reports them as one line.
_LOCAL_SKIPS: "list[str]" = []


def local_write_problem(root: "str | os.PathLike[str]", path: "str | os.PathLike[str]") -> str:
    """"" when `path` (a file or folder below `root/.act-local`) may be written: `link_problem` finds nothing.
    Otherwise the reason line of `link_problem`, which is also kept for `take_local_skips()`: the caller writes
    nothing."""
    problem = link_problem(root, path)
    if problem and problem not in _LOCAL_SKIPS:
        _LOCAL_SKIPS.append(problem)
    return problem


def local_write_ok(root: "str | os.PathLike[str]", path: "str | os.PathLike[str]") -> bool:
    """True when `path` (a file or folder below `root/.act-local`) may be written: `link_problem` finds
    nothing. Otherwise False, and the reason is kept for `take_local_skips()`: the caller writes nothing."""
    return not local_write_problem(root, path)


def take_local_skips() -> "list[str]":
    """The reasons `local_write_ok` refused a write so far in this process, each once; the list is emptied."""
    taken = list(_LOCAL_SKIPS)
    del _LOCAL_SKIPS[:]
    return taken


_JS_SUFFIXES = (".js", ".mjs", ".cjs")


def lint_exclusion_hint(root: Path) -> Optional[str]:
    """One report line naming the lint exclusion a project needs, or None. Only when the delivered
    .act/ holds a JavaScript file (*.js, *.mjs, *.cjs): a JS linter such as ESLint collects those
    and does not skip dot folders, so the project must exclude the template's folders itself."""
    for _folder, _dirs, files in os.walk(root / ".act"):
        if any(name.endswith(_JS_SUFFIXES) for name in files):
            return ("[act] note: the template ships JavaScript files under .act/; exclude `.act/**` and "
                    "`.claude/skills/act-*/**` in your JS linter (for ESLint: `ignores` in the flat config)")
    return None


@contextlib.contextmanager
def scratch_dir(purpose: str, root: "Optional[Path]" = None) -> Iterator[Path]:
    """A short-lived folder `act-<purpose>-<random>`: under `<root>/.act-local/tmp/` when `root` is a
    project, else in the system temp directory. Removed on leaving the block, whatever happens.
    Git calls with this folder as cwd would find the project's repository above it -- run them
    with GIT_CEILING_DIRECTORIES set, or do not run git there."""
    base = scratch_base(root)
    try:
        path = tempfile.mkdtemp(prefix=f"act-{purpose}-", dir=base)
    except OSError:
        if base is None:
            raise
        path = tempfile.mkdtemp(prefix=f"act-{purpose}-")  # the project folder is not writable
    try:
        yield Path(path)
    finally:
        remove_tree(path)


# ---------------------------------------------------------------------------
# Child processes with a time limit
# ---------------------------------------------------------------------------

def end_process_tree(proc: "subprocess.Popen[str]") -> None:
    """Stop `proc` and everything it started, then let go of its pipes -- for a caller whose
    `communicate(timeout=...)` ran out. Killing only the direct child is not enough: on Windows a
    tool behind a batch wrapper (`npm.cmd`, `pnpm.cmd`, `composer.bat`, `claude.cmd`) runs in a
    grandchild that keeps the output pipes open, so waiting for the output hangs until that
    grandchild ends on its own, far past the limit (`subprocess.run(timeout=...)` does exactly that
    wait). By PID only, never by name: `taskkill /T /F` on Windows, the process group elsewhere, so
    the caller starts `proc` with `start_new_session=(os.name != "nt")`. Best effort, never raises."""
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=10, check=False)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        # A survivor the tree kill could not reach (its wrapper had already exited) still holds the
        # pipes. On Windows the reader threads are blocked in read(), and close() would wait for the
        # same lock until the survivor ends: leave them, they are daemon threads. Elsewhere no thread
        # reads, so closing frees the pipes at once.
        if sys.platform != "win32":
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass


# ---------------------------------------------------------------------------
# Root and path resolution
# ---------------------------------------------------------------------------

class ProjectGoneError(RuntimeError):
    """The project a run works on lost its .act/ (or its own .git) while the run was going."""


# Set by pin_root() for this process and every script it starts: the search for a project stops at this folder.
_ROOT_CEILING_ENV = "ACT_ROOT_CEILING"
_GIT_CEILING_ENV = "GIT_CEILING_DIRECTORIES"

# The project a writing run (update.py, init.py) fixed at its start: (root, whether it has a .git of its own),
# and the environment values pin_root() replaced.
_pinned_root: Optional[tuple[Path, bool]] = None
_env_before_pin: dict[str, Optional[str]] = {}


def pin_root(root: Optional[Path], own_git: Optional[bool] = None) -> None:
    """Fix the project for the rest of this run, so that one that vanishes meanwhile cannot redirect a write into
    a project further up: repo_root() stops at `root`, and so does git once `root` has a .git of its own (without
    one, the repository around it is the right one). Both limits are environment variables, so the scripts this
    run starts, and a second copy of this module, keep to them too. `own_git` says whether the project must have
    a .git of its own (default: whether it has one now); a run that has just created it calls this again with
    True. `root` None takes the pin back."""
    global _pinned_root
    for name, value in _env_before_pin.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    _env_before_pin.clear()
    _pinned_root = None
    if root is None:
        return
    root = root.resolve()
    has_git = (root / ".git").exists() if own_git is None else own_git
    _env_before_pin.update({name: os.environ.get(name) for name in (_ROOT_CEILING_ENV, _GIT_CEILING_ENV)})
    os.environ[_ROOT_CEILING_ENV] = str(root)
    if has_git:
        kept = os.environ.get(_GIT_CEILING_ENV)
        os.environ[_GIT_CEILING_ENV] = os.pathsep.join([str(root.parent), *([kept] if kept else [])])
    _pinned_root = (root, has_git)


def _gone_message(root: Path, missing: str) -> str:
    return (f"the project folder {root} has no {missing} any more (removed while this run was going?); "
            "stopped here, a project further up is not touched")


def pinned_root_problem() -> str:
    """What the pinned project lost since pin_root(): a sentence, or "" when it is whole or nothing is pinned."""
    if _pinned_root is None:
        return ""
    root, had_git = _pinned_root
    if not (root / ".act").is_dir():
        return _gone_message(root, ".act")
    git = root / ".git"  # a file in a worktree; a folder without HEAD is no repository for git
    if had_git and not (git.is_file() or os.path.lexists(git / "HEAD")):
        return _gone_message(root, ".git")
    return ""


def check_pinned_root() -> None:
    """Raise ProjectGoneError when the pinned project is no longer whole; does nothing when nothing is pinned."""
    problem = pinned_root_problem()
    if problem:
        raise ProjectGoneError(problem)


def run_pinned(script: str, run: "Callable[[], int]") -> int:
    """Exit code of `run()`, the body of `script`, which pins its root itself. When the pinned project is gone at
    the end, or after an error, one message on stderr and exit code 1 (an error of another type with its
    traceback before it); any other error passes unchanged."""
    try:
        code = run()
        check_pinned_root()
        return code
    except Exception as exc:
        problem = pinned_root_problem()
        if not problem:
            raise
        if not isinstance(exc, ProjectGoneError):
            traceback.print_exc()
        print(f"{script}: {problem}", file=sys.stderr)
        return 1
    finally:
        pin_root(None)


def repo_root(start: Optional[Path] = None) -> Path:
    """
    Find the project root by walking upward from `start` (default: the current working
    directory) until a directory containing a `.act` subdirectory is found.

    Works regardless of the working directory the caller was invoked from, as long as it is
    somewhere inside the project tree. Never goes above a root fixed with pin_root(), here or in the
    script that started this one.

    Raises RuntimeError if no `.act` directory is found up to the filesystem root, ProjectGoneError (a
    RuntimeError) if the search reaches a pinned root that has none any more.
    """
    current = (start or Path.cwd()).resolve()
    ceiling = os.environ.get(_ROOT_CEILING_ENV)
    for candidate in (current, *current.parents):
        if (candidate / ".act").is_dir():
            return candidate
        if ceiling and candidate == Path(ceiling):
            raise ProjectGoneError(_gone_message(candidate, ".act"))
    raise RuntimeError(
        "repo_root: no '.act' directory found in any parent of "
        f"'{current}' — is this run inside a template-managed project?"
    )


# The project's own rule file (generated from .act/bridges/rules.md, then the owner's) and the place it had
# in older projects; every script and hook takes the path from here or from rules.AREAS["core"].
RULES_FILE = "docs/ai/local/rules.md"
LEGACY_RULES_FILE = "docs/ai/rules.md"


def project_rules_file(root: Path) -> str:
    """Root-relative path of the project's current rule file: the new place if it exists, else the old
    place if that exists (a project update.py has not moved yet), else the new place. A script that writes
    into an existing rule file goes through this, so it never makes a second file beside the first."""
    if not (root / RULES_FILE).is_file() and (root / LEGACY_RULES_FILE).is_file():
        return LEGACY_RULES_FILE
    return RULES_FILE

# A file directly under docs/ai/local/ (a path of one part) belongs to the project: its rule file rules.md,
# reminders.md, resources.md and so on. It is never the override of a file of the same name directly under
# .act/, even when .act/ has one. The one template file with a documented override of that shape is tips.md.
ONE_PART_OVERRIDES = frozenset({"tips.md"})


def is_direct_local_file(rel: str) -> bool:
    """True when `rel` (relative to docs/ai/local/) names a file directly in that folder."""
    return "/" not in rel.replace("\\", "/").strip("/")


def override_possible(path: str) -> bool:
    """Whether the template-relative `path` can have an override under docs/ai/local/: not a file directly in
    docs/ai/local/, which is the project's own, unless the template documents it (ONE_PART_OVERRIDES)."""
    return not is_direct_local_file(path) or path in ONE_PART_OVERRIDES


def resolve(path: str) -> Optional[tuple[Path, str]]:
    """
    Resolve a template-relative path (e.g. "rules/shared/00-core.md") against the single
    override rule used everywhere in this template — checklists, topic rules, scripts alike:

      1. docs/ai/local/<path>  — project override, wins if present
      2. .act/<path>           — template default

    A path of one part is no override candidate (override_possible): docs/ai/local/rules.md is the
    project's rule file, whatever .act/ holds under the same name.

    Returns a (resolved_path, origin) tuple, where origin is "local" or "template", or None if
    neither location has the file.
    """
    root = repo_root()
    local_path = root / "docs" / "ai" / "local" / path
    if override_possible(path) and local_path.is_file():
        return local_path, "local"
    template_path = root / ".act" / path
    if template_path.is_file():
        return template_path, "template"
    return None


# ---------------------------------------------------------------------------
# JSON state files — shared read/write helpers
# ---------------------------------------------------------------------------

def _read_json(path: Path, retry: bool = False) -> Optional[dict]:
    """Read a JSON object from `path`. Returns None if the file is missing, unreadable, not valid
    UTF-8, or not a JSON object (never raises for those cases — callers fall back to a default).
    `ValueError` covers both `json.JSONDecodeError` and `UnicodeDecodeError` (both are subclasses
    of it) — a state file with a few corrupted bytes is treated the same as one that was never
    written yet, not as a reason to abort the caller (read_last_applied() previously left
    `UnicodeDecodeError` uncaught, which made update.py abort mid-run and left `.act/` already
    replaced). A leading BOM (a file saved by Windows PowerShell 5) is read as UTF-8 too, not
    treated as unreadable — otherwise write_lock() would rewrite the lock from an empty object and
    drop every key it held. With `retry` the read is repeated briefly on Windows
    (read_text_retrying), for a file another process has just renamed into place."""
    if not path.is_file():
        return None
    # utf-8-sig on purpose: a BOM is accepted, a file saved by Windows PowerShell 5.1 states the intent as plainly
    try:
        data = json.loads(read_text_retrying(path, "utf-8-sig") if retry else path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json_merged(path: Path, data: dict, atomic: bool = False,
                       local_root: "Optional[Path]" = None) -> dict:
    """Write `data` to `path` as JSON, merging onto whatever is already there so unknown top-level
    keys already present on disk survive the write. Creates the parent directory if needed. With
    `atomic` the file is replaced in one step (write_text_atomic()), so a reader or a second writer
    never sees it half written. With `local_root` (the project root, for a file below its .act-local/)
    nothing is created or written when a component on the way is a link or junction or the real path
    leaves the project (local_write_ok); the merged dict is returned all the same. Returns the merged
    dict actually written."""
    existing = _read_json(path)
    merged = dict(existing or {})
    merged.update(data)
    if local_root is not None and not local_write_ok(local_root, path):
        return merged
    path.parent.mkdir(parents=True, exist_ok=True)
    if existing is not None and merged == existing:
        return merged  # nothing changed: leave the file (and a versioned one's git status) alone
    # LF on every platform: .act-lock.json is versioned in that form.
    text = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
    if atomic:
        write_text_atomic(path, text)
    else:
        write_text_lf(path, text)
    return merged


def rel_posix(path: Path, root: Path) -> str:
    """`path` relative to `root` with forward slashes; `path` itself (forward slashes) when it is not below `root`."""
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def git_run(root: Path, args: "Sequence[str]", *, timeout: Optional[float] = None,
            config: "Sequence[str]" = (), text: bool = True) -> "subprocess.CompletedProcess":
    """`git [-c <config>...] -C <root> <args>` with output captured (UTF-8 with replacement characters
    when `text`, bytes otherwise). Returns the finished process whatever its exit code; OSError (no git)
    and subprocess.TimeoutExpired are the caller's to handle, each caller decides what a failed call means."""
    command = ["git"]
    for entry in config:
        command += ["-c", entry]
    command += ["-C", str(root), *args]
    if text:
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
    return subprocess.run(command, capture_output=True, timeout=timeout)


SECURITY_CHECK_LEVELS = ("off", "local", "deps", "full")


def security_check_level(config: dict[str, str]) -> str:
    """`security-check` from docs/ai/config.md, normalized to one of SECURITY_CHECK_LEVELS - falls back to
    "local" (the concept's own default) for a missing or unrecognized value."""
    value = config.get("security-check", "").strip().lower()
    return value if value in SECURITY_CHECK_LEVELS else "local"


# ---------------------------------------------------------------------------
# .act-lock.json — versioned, tracks the applied template state
# ---------------------------------------------------------------------------

def _default_lock() -> dict:
    return {
        # "source": the template's own address (its git remote URL at the time this project last
        # fetched from it, or a local path if it had none) -- never a git remote in the project
        # itself; see init.py's _checkout_template_ref()/step_git_in_place().
        # "manifest_sha256": sha256 of the .act/MANIFEST.json this project last applied -- lets
        # dispatch.py tell a project .act/ that was pulled in by some other means (e.g. a plain
        # `git pull` of the shared history) from one update.py actually applied, even though both
        # leave .act/ matching its own MANIFEST.json.
        "template": {"version": "", "commit": "", "source": "", "manifest_sha256": ""},
        "migrations_applied": [],
        "removed_by_user": [],
        # "bridges_applied": per text-block bridge (currently ".gitignore"/".gitattributes"), the
        # exact line list this project had last applied -- merge_text_block()'s baseline for "only
        # add what's new since then". Absent for a project from before this
        # tracking existed; see _append_block()'s fallback for that case.
        "bridges_applied": {},
    }


def read_lock() -> dict:
    """Read .act-lock.json at the repo root. Returns a fresh, valid skeleton (see _default_lock)
    if the file does not exist yet; missing required keys in an existing file are filled in with
    defaults without touching any other key present."""
    path = repo_root() / ".act-lock.json"
    data = _read_json(path)
    if data is None:
        return _default_lock()
    result = _default_lock()
    result.update(data)
    return result


def read_rules_offered(root: Path) -> Optional[dict]:
    """The lock's `rules_offered` record at `root`: per rule file of the template (root-relative,
    e.g. ".act/rules/shared/00-core.md"), the rule IDs docs/ai/local/rules.md has been offered so far. A file
    named here that docs/ai/local/rules.md does not import, or an ID it does not list, was taken out on
    purpose and is not offered again. None when the lock or the field does not exist (a project from
    before this record). Takes `root` explicitly, so it never depends on the working directory."""
    data = _read_json(root / ".act-lock.json")
    offered = data.get("rules_offered") if data else None
    if not isinstance(offered, dict):
        return None
    return {str(key): [str(item) for item in value] for key, value in offered.items()
            if isinstance(value, list)}


def write_rules_offered(root: Path, offered: dict) -> bool:
    """Record `offered` as the lock's `rules_offered` (see read_rules_offered). Only an existing lock is
    written: a project without one is not set up by this. Returns whether the lock holds the record."""
    path = root / ".act-lock.json"
    if not path.is_file() or _read_json(path) is None:
        return False  # none, or one that cannot be read (conflict marks...): writing would drop its other keys
    _write_json_merged(path, {"rules_offered": offered})
    return True


def read_lock_at(root: Path) -> Optional[dict]:
    """The lock at `root` as a dict, or None when the file is missing, not valid UTF-8 or not a
    JSON object (a merge conflict left in it, a few corrupted bytes). Unlike read_lock() this never
    falls back to an empty skeleton, so a caller can tell "no lock" from "a lock I must not write"."""
    return _read_json(root / ".act-lock.json")


def read_rules_cut(root: Path) -> list[str]:
    """The lock's `rules_cut` record at `root`: the rule files (root-relative, e.g.
    ".act/rules/orchestrator/30-cost.md") whose import line in docs/ai/local/rules.md the scope
    (docs/ai/config.md § Scope) switched off itself, so it can switch them on again when the cut
    ends — and leave alone a line the project took out on its own. Empty when there is none."""
    data = _read_json(root / ".act-lock.json")
    cut = data.get("rules_cut") if data else None
    if not isinstance(cut, list):
        return []
    return sorted({item for item in cut if isinstance(item, str)})


def write_rules_cut(root: Path, rels: list[str]) -> bool:
    """Record `rels` as the lock's `rules_cut` (see read_rules_cut); an empty list removes the key's
    content, not the key. Only an existing, readable lock is written. Returns whether the lock holds
    the record."""
    path = root / ".act-lock.json"
    if not path.is_file() or _read_json(path) is None:
        return False
    _write_json_merged(path, {"rules_cut": sorted(set(rels))})
    return True


def write_lock(data: dict) -> dict:
    """Merge `data` onto .act-lock.json at the repo root and write it back. Any field already in
    the file that is not part of `data` (including fields unknown to this template version) is
    kept. Returns the merged dict actually written."""
    path = repo_root() / ".act-lock.json"
    return _write_json_merged(path, data)


# The lock's `packages` record: per installed package id, {"version", "source", "sha256", "check", "installed"
# (YYYY-MM-DD, the day of the add), "from" (`release` or `local`), "files": {"<relpath in the package>": "<sha256>"},
# "units": ["<kind>:<name>", ...], "config": ["<config line>", ...]}.
# Not part of _default_lock(): a lock without the key is a project without packages, and every reader below
# answers {} for it, so no existing lock changes. Like read_rules_cut()/write_rules_cut(), the writers only
# touch an existing, readable lock.
PACKAGES_LOCK_KEY = "packages"


def package_hash(files: "dict[str, str]") -> str:
    """The package's own hash for the lock: SHA-256 over the sorted lines (`<relpath>`, a NUL byte, `<file sha256>`, a newline), one
    per file of the package (relpath with `/`, file hash as lock_hash() gives it). The same files give the
    same value on every machine."""
    lines = sorted(f"{rel}\0{digest}\n" for rel, digest in files.items())
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def _raw_packages(root: Path) -> Optional[dict]:
    """The lock's `packages` value as it stands (entries that are not dicts kept, so a rewrite drops none),
    {} when the lock has none, None when the lock cannot be read or the value is not a JSON object."""
    data = _read_json(root / ".act-lock.json")
    if data is None:
        return None
    packages = data.get(PACKAGES_LOCK_KEY)
    if packages is None:
        return {}
    return packages if isinstance(packages, dict) else None


def read_packages(root: Path) -> "dict[str, dict]":
    """The lock's `packages` record at `root`, per package id; {} when the lock or the key is missing or
    unreadable. Only entries that are JSON objects are returned. Takes `root` explicitly."""
    packages = _raw_packages(root) or {}
    return {str(key): value for key, value in packages.items() if isinstance(value, dict)}


def merge_package(root: Path, package_id: str, entry: dict) -> bool:
    """Put `entry` under `package_id` in the lock's `packages` record (replacing that package's earlier
    entry, keeping every other package and every other lock key). Only an existing, readable lock is
    written; returns whether the lock now holds the entry."""
    packages = _raw_packages(root)
    if packages is None:
        return False
    packages[package_id] = entry
    _write_json_merged(root / ".act-lock.json", {PACKAGES_LOCK_KEY: packages})
    return True


def drop_package(root: Path, package_id: str) -> bool:
    """Remove `package_id` from the lock's `packages` record (the key stays, possibly empty). Only an
    existing, readable lock is written; returns whether the lock no longer holds the package."""
    packages = _raw_packages(root)
    if packages is None:
        return False
    packages.pop(package_id, None)
    _write_json_merged(root / ".act-lock.json", {PACKAGES_LOCK_KEY: packages})
    return True


# ---------------------------------------------------------------------------
# Pending template update — the result of the session-start background check
# (.act-local/update-check-result.json), read by the session start, the board and the status line (as `/act-update`)
# ---------------------------------------------------------------------------

_STABLE_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
# What a label may hold: a version, a date or a short hash -- nothing that could break a line.
_UPDATE_LABEL_RE = re.compile(r"[0-9A-Za-z.\-]{1,20}")


def update_result_path(root: Path) -> Path:
    """Where the background update check leaves its result for `root`."""
    return root / ".act-local" / "update-check-result.json"


def _stable_version(text: str) -> Optional[tuple[int, int, int]]:
    match = _STABLE_VERSION_RE.match(text.strip())
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None


def pending_update(root: Path) -> Optional[dict]:
    """Whether the template has a newer state than this project, from files only (no git call, nothing
    written, `root` given explicitly): the result file the background check left, judged against the
    lock and `docs/ai/config.md` as they are now, never against what the check saw. None when there is
    no usable result, `update-check` is off, or the result does not belong to the project's channel (a
    release result once the key says `latest`; a tip result for a release project, unless it is the
    default or the check's fallback for a source without release tags). Otherwise a dict:
      pending    True while the project is behind; False once it has caught up (the caller may then
                 delete the result file)
      label      what to show: the release without a leading `v` (`2.4.0`), or the date / short hash of
                 the remote commit as the check recorded it
      release    the release tag, "" for a tip result
      installed  the installed version ("" when unknown)"""
    data = _read_json(update_result_path(root))
    if not data:
        return None
    config = read_config(root)
    if config.get("update-check", "").strip().lower() == "off":
        return None
    raw_key = config.get("update-channel", "").strip().strip("`")
    key = raw_key.lower()
    channel = key if key in ("release", "latest") else "release"
    lock = _read_json(root / ".act-lock.json") or {}
    template = lock.get("template") if isinstance(lock.get("template"), dict) else {}
    installed_commit = str(template.get("commit") or "")
    release = str(data.get("release") or "")
    label = str(data.get("label") or "").strip()
    if not _UPDATE_LABEL_RE.fullmatch(label):
        label = ""  # a hand-edited value must not break a one-line display; fall back below
    if release:
        if data.get("channel") != "release" or channel != "release":
            return None
        tag_commit = str(data.get("release_commit") or "")
        installed_version = str(template.get("version") or "")
        if not installed_version:
            try:
                for line in (root / ".act" / "VERSION").read_text(encoding="utf-8").splitlines():
                    name, _, value = line.partition("=")
                    if name.strip() == "version":
                        installed_version = value.strip()
            except OSError:
                pass
        wanted, have = _stable_version(release), _stable_version(installed_version)
        behind = not ((installed_commit and installed_commit == tag_commit)
                      or (wanted is not None and have is not None and have >= wanted))
        return {"pending": behind, "label": label or release.lstrip("vV"), "release": release,
                "installed": installed_version}
    remote_commit = str(data.get("remote_commit") or "")
    if not remote_commit:
        return None
    if data.get("channel", "latest") == "latest" and channel != "latest" and not (
            not raw_key or (data.get("tip_fallback") and key in ("", "release"))):
        return None
    # The lock moved since the check (another checkout updated and the lock came in by a pull, or a
    # newer tip was installed): the recorded tip says nothing any more. `stale` asks the caller to
    # drop the result and check again; a result from before this field existed has no such marker.
    checked_from = str(data.get("installed_commit") or "")
    stale = bool(checked_from) and installed_commit != checked_from and installed_commit != remote_commit
    return {"pending": remote_commit != installed_commit and not stale,
            "label": label or remote_commit[:7], "release": "",
            "installed": str(template.get("version") or ""), "stale": stale}


def commit_day(repo: Path, commit: str) -> Optional[str]:
    """The committer date (YYYY-MM-DD) of `commit` in the git repository at `repo`, read locally:
    no fetch, nothing written. None when `repo` is not a repository, lacks the commit, or git fails."""
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit) or not repo.is_dir():
        return None
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_NO_LAZY_FETCH"] = "1"  # a partial clone must not go to the network for it
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "show", "-s", "--format=%cs", commit, "--"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, env=env,
            stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    day = result.stdout.strip()
    return day if result.returncode == 0 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else None


def locked_commit(root: Path) -> str:
    """The template commit the lock of `root` records now."""
    lock = _read_json(root / ".act-lock.json") or {}
    template = lock.get("template") if isinstance(lock.get("template"), dict) else {}
    return str(template.get("commit") or "")


def remote_commit_label(root: Path, commit: str) -> str:
    """What the board shows for a template tip: its date -- `DD.MM.YYYY` when
    `language-docs` is German, else `YYYY-MM-DD` -- when it can be read without the network (a local
    source, or a commit the project repository already holds); otherwise the short hash."""
    lock = _read_json(root / ".act-lock.json") or {}
    template = lock.get("template") if isinstance(lock.get("template"), dict) else {}
    source = str(template.get("source") or "")
    repos = ([Path(root, source)] if source else []) + [root]
    for repo in repos:
        day = commit_day(repo, commit)
        if day:
            year, month, date_ = day.split("-")
            return localized(docs_language(root), day, f"{date_}.{month}.{year}")
    return commit[:7]


def record_update_result(root: Path, result: Optional[dict]) -> None:
    """Leave what a look at the template source found where the status line, the board and the session
    start read it (`pending_update`): write `result` to `.act-local/update-check-result.json`, or remove
    the file when `result` is None (nothing is pending), and mark today as checked so the daily
    background check does not repeat it. Does nothing when `update-check` is off. Best-effort: an I/O
    problem is silent. The caller decides what `result` is and only calls this for a conclusive answer."""
    if read_config(root).get("update-check", "").strip().lower() == "off":
        return
    path = update_result_path(root)
    state = root / ".act-local" / "update-check.json"
    if not (local_write_ok(root, path) and local_write_ok(root, state)):
        return  # .act-local is a link or leaves the project: nothing is written or removed through it
    try:
        if result is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result) + "\n", encoding="utf-8")
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"last_checked": datetime.now().date().isoformat()}) + "\n",
                         encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# .act-local/identity.json — per-checkout identity, gitignored
# ---------------------------------------------------------------------------

def _identity_path(root: Optional[Path] = None) -> Path:
    return (root or repo_root()) / ".act-local" / "identity.json"


def read_identity(root: Optional[Path] = None) -> Optional[dict]:
    """Read .act-local/identity.json of `root` (default: repo_root(), cwd-based). Returns None if
    it does not exist (or is unreadable) — callers treat that as "not initialized yet", never as
    an error."""
    return _read_json(_identity_path(root))


def identity_slug(text: str) -> str:
    """The short form of a person's name that serves as a workspace identity and as the value of a
    `for:` header ("Wolfgang Rufeger" -> "wolfgang-rufeger"): lowercase, every run of characters
    outside [a-z0-9] collapsed to one "-", trimmed; "user" if nothing survives. init.py forms the
    identity in `.act-local/identity.json` with it, and board.py forms it from a `for:` value before
    comparing, so a hand-written full name still finds its owner."""
    return re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-") or "user"


def recipient_slug(text: str) -> str:
    """The short form of a `for:` value: identity_slug(), but a value with nothing in
    [a-z0-9] (`张伟`, `???`) stays as its trimmed lowercase raw text instead of collapsing to
    "user" — else every such name would count as the person whose identity is `user`."""
    raw = text.strip().lower()
    return re.sub(r"[^a-z0-9]+", "-", raw).strip("-") or raw


def write_identity(data: dict) -> dict:
    """Merge `data` (expected keys: identity, workspace, created) onto .act-local/identity.json,
    creating the .act-local/ directory if needed; the file is replaced in one step. Returns the merged
    dict actually written. Raises ValueError if the file exists but is no JSON object: a merge onto it
    would drop the identity, chat language and workspace id it held (set_identity() is the explicit
    way to replace it)."""
    path = _identity_path()
    if path.is_file() and _read_json(path) is None:
        raise ValueError(f"{path} exists but is not a JSON object; fix or delete it by hand "
                         f"(`board.py --identity <name>` replaces it)")
    return _write_json_merged(path, data, atomic=True, local_root=repo_root())


# Git user names that stand for "nobody set this" (init.py shows the same ones as placeholders).
PLACEHOLDER_GIT_NAMES = {"test", "your name", "user"}


def git_user_name(root: Path) -> str:
    """`git config user.name` as seen from `root`, or "" when unset, a placeholder, or git fails."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "config", "user.name"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
            stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    name = result.stdout.strip() if result.returncode == 0 else ""
    return "" if name.lower() in PLACEHOLDER_GIT_NAMES else name


def _identity_fill(root: Path, slug: str, existing: Optional[dict]) -> dict:
    """Merge `slug` onto the identity file of `root`, adding a workspace id and creation date only
    where the file has none; every other key stays. Returns the merged dict."""
    import uuid
    data: dict = {"identity": slug}
    if not str((existing or {}).get("workspace") or "").strip():
        data["workspace"] = uuid.uuid4().hex[:12]
    if not str((existing or {}).get("created") or "").strip():
        data["created"] = datetime.now().date().isoformat()
    return _write_json_merged(_identity_path(root), data, atomic=True, local_root=root)


def ensure_identity(root: Path, owner: Optional[str] = None, plan: bool = False) -> tuple[str, Optional[dict]]:
    """Make sure `.act-local/identity.json` of `root` has an `identity`. Returns (status, data):
    "present" (nothing written), "created" (the file was missing or had no/empty `identity`;
    `data` is the file as written), "unreadable" (the file exists but is no JSON object -- nothing
    written, so a person's identity, chat language and workspace id are not lost; `data` is None)
    or "none" (nothing to derive it from: no `owner`, no usable `git config user.name`, or a name
    with no letter or digit that would only become the guessed slug `user` -- nothing is guessed
    and nothing written). The identity is the slug of `owner` if given, else of the git user name.
    A present identity is never overwritten; other keys (e.g. `chat_language`) are kept. With
    `plan` nothing is written; `data` then shows what would be."""
    existing = read_identity(root)
    if existing is None and _identity_path(root).is_file():
        return "unreadable", None
    if str((existing or {}).get("identity") or "").strip():
        return "present", existing
    name = (owner or "").strip() or git_user_name(root)
    slug = identity_slug(name) if name else ""
    if not slug or (slug == "user" and name.strip().lower() != "user"):
        return "none", None
    if plan:
        return "created", {**(existing or {}), "identity": slug}
    return "created", _identity_fill(root, slug, existing)


def set_identity(root: Path, name: str) -> tuple[str, dict]:
    """Set the identity of `root` to the slug of `name` (an explicit choice, so it replaces an
    existing one, and an unreadable file too). Returns (previous identity or "", data as written).
    Other keys stay; a missing workspace id is added. Raises ValueError for a name with no letter
    or digit (`???`), which would silently become the slug `user`."""
    slug = identity_slug(name)
    if slug == "user" and name.strip().lower() != "user":
        raise ValueError(f"{name.strip()!r} has no letter or digit to form an identity from")
    existing = read_identity(root)
    previous = str((existing or {}).get("identity") or "").strip()
    return previous, _identity_fill(root, slug, existing)


# ---------------------------------------------------------------------------
# .act-local/cache.json — per-checkout notes cache (once-only notes, known bridges), gitignored
# ---------------------------------------------------------------------------

def _cache_path() -> Path:
    return repo_root() / ".act-local" / "cache.json"


def read_cache() -> dict:
    """Read .act-local/cache.json. Returns {} if the file is missing or unreadable. The hashes of the
    generated files are not kept here any more: read_generated() reads them from .act-lock.json."""
    return _read_json(_cache_path()) or {}


def write_cache(data: dict) -> dict:
    """Merge `data` onto .act-local/cache.json, creating the .act-local/ directory if needed. Returns
    the merged dict actually written."""
    return _write_json_merged(_cache_path(), data, local_root=repo_root())


# ---------------------------------------------------------------------------
# .act-lock.json § generated — the hash of each generated file (the bridges CLAUDE.md, AGENTS.md,
# docs/ai/local/rules.md, the Copilot hooks file ...) as it was written, so a copy still equal to it is
# known as untouched and may be renewed, and one that differs is the owner's. A flat map
# {project-relative posix path: hash}, keys sorted. Versioned inside the lock, so a fresh clone or a second
# machine knows what was generated: in a per-checkout file the hash was missing there and a stale, untouched
# bridge counted as edited and was never renewed. Not part of _default_lock(): a lock without the key is
# a project that has recorded none, and no lock gains an empty key on its next write. A map that an older
# template left in .act-local/cache.json is read only while the lock has no `generated` key, and moves into the
# lock on the first write; once the lock has the key, cache.json's map is ignored (its keys may be stale). With no
# lock, or one that cannot be read (conflict marks), the map lives in cache.json: that is where write_generated()
# records it then and where read_generated() reads it, so a bridge renewed at a session start stays known as untouched
# without a lock being made or a conflicted one being touched.
# ---------------------------------------------------------------------------

GENERATED_KEY = "generated"


def _generated_map(data: Optional[dict]) -> dict[str, str]:
    """The `generated` map of a lock or cache dict; {} for a missing or malformed one."""
    raw = (data or {}).get(GENERATED_KEY)
    if not isinstance(raw, dict):
        return {}
    return {str(path): value for path, value in raw.items() if isinstance(value, str)}


def read_generated(root: Optional[Path] = None) -> dict[str, str]:
    """The recorded hash of every generated file under `root` (default: the project root). A readable lock that
    has the key `generated` is the only source: its map, and .act-local/cache.json is ignored (an older
    template kept a map there; keys it still holds may be stale). A readable lock without the key, or a lock
    that is missing or cannot be read (conflict marks, corrupted bytes): cache.json's map."""
    base = root or repo_root()
    lock = _read_json(base / ".act-lock.json")
    if lock is not None and GENERATED_KEY in lock:
        return _generated_map(lock)
    return _generated_map(_read_json(base / ".act-local" / "cache.json"))


def write_generated(mapping: dict[str, str], root: Optional[Path] = None) -> bool:
    """Record `mapping` as the `generated` map (keys sorted), replacing the one there. A readable lock gets it
    (a map equal to the lock's leaves the file alone), and the first such write also takes the `generated`
    key off cache.json (the move from the old place). For a lock that is missing or cannot be read (conflict
    marks: writing would drop its other keys) the lock is left alone, and the map goes to
    .act-local/cache.json, key `generated` -- where read_generated() reads it then -- unless local_write_ok
    refuses that place. Returns whether the map was recorded in either place."""
    base = root or repo_root()
    path = base / ".act-lock.json"
    cache_path = base / ".act-local" / "cache.json"
    wanted = dict(sorted((str(key), str(value)) for key, value in mapping.items()))
    lock = _read_json(path)
    if lock is None:
        if not local_write_ok(base, cache_path):
            return False
        _write_json_merged(cache_path, {GENERATED_KEY: wanted}, local_root=base)
        return True
    if lock.get(GENERATED_KEY, {}) != wanted:
        _write_json_merged(path, {GENERATED_KEY: wanted})
    cache = _read_json(cache_path)
    if cache is not None and GENERATED_KEY in cache and local_write_ok(base, cache_path):
        del cache[GENERATED_KEY]
        write_text_lf(cache_path, json.dumps(cache, indent=2, ensure_ascii=False) + "\n")
    return True


# ---------------------------------------------------------------------------
# .act-lock.json § applied — the docs/ai/config.md values the dependent files were last synced
# for (`tools`, every role's Roles-table entry, the role bridges present then), so update.py's
# sync_dependent_files() can tell a session start with nothing to do from one where a
# value moved. Versioned inside the lock: config.md and the copies are per branch, so
# the record of what they were synced for travels with them — a per-checkout file read a branch
# switch as a value change. A .act-local/last-applied.json from before is read as a fallback
# until the first write, which removes it.
# ---------------------------------------------------------------------------

def _last_applied_path() -> Path:
    return repo_root() / ".act-local" / "last-applied.json"


def read_last_applied() -> Optional[dict]:
    """The lock's `applied` record, else a legacy .act-local/last-applied.json, else None —
    callers treat None as "never snapshotted yet", not as an error, and validate the shape
    themselves (a hand-edited lock can hold anything)."""
    applied = (_read_json(repo_root() / ".act-lock.json") or {}).get("applied")
    if isinstance(applied, dict):
        return applied
    return _read_json(_last_applied_path())


def write_last_applied(data: dict) -> dict:
    """Replace the lock's `applied` record with `data` (written only if it differs, see
    _write_json_merged) and drop a legacy .act-local/last-applied.json. Returns `data`."""
    write_lock({"applied": data})
    try:
        if local_write_ok(repo_root(), _last_applied_path()):
            _last_applied_path().unlink()
    except OSError:
        pass
    return data


# ---------------------------------------------------------------------------
# docs/ai/config.md — project configuration as a Markdown key/value table
# ---------------------------------------------------------------------------

def decode_mixed(raw: bytes) -> tuple[str, int, int]:
    """Decode `raw` as UTF-8, but a byte that is not valid UTF-8 as Windows-1252 on its own (a
    byte cp1252 leaves undefined becomes U+FFFD) -- so a mostly-UTF-8 file with a few foreign bytes
    keeps its correct characters instead of turning all of them into mojibake. Returns the text,
    the number of non-ASCII characters that decoded as valid UTF-8, and the number of bytes that
    needed the Windows-1252 fallback."""
    out: list[str] = []
    utf8_chars = 0
    fallback_bytes = 0
    position = 0
    while position < len(raw):
        try:
            tail = raw[position:].decode("utf-8")
            out.append(tail)
            utf8_chars += sum(1 for char in tail if ord(char) > 127)
            break
        except UnicodeDecodeError as exc:
            head = raw[position:position + exc.start].decode("utf-8")
            out.append(head)
            utf8_chars += sum(1 for char in head if ord(char) > 127)
            bad = raw[position + exc.start:position + exc.start + 1]
            out.append(bad.decode("cp1252", errors="replace"))
            fallback_bytes += 1
            position += exc.start + 1
    return "".join(out), utf8_chars, fallback_bytes


def _decode_config(raw: bytes) -> tuple[str, str]:
    """(text, kind) of a config.md's bytes. kind is "" for valid UTF-8, "utf-16" for a file with a
    UTF-16 byte order mark, "mixed" for UTF-8 with a few stray bytes (read as Windows-1252 one by
    one), else "cp1252" (what an editor on Windows saves as "ANSI"). Keys and nearly all values are
    plain ASCII, so the table still reads correctly in every case."""
    try:
        return raw.decode("utf-8-sig"), ""
    except UnicodeDecodeError:
        pass
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass
    text, utf8_chars, fallback_bytes = decode_mixed(raw)
    if utf8_chars and fallback_bytes:
        return text, "mixed"
    return raw.decode("cp1252", errors="replace"), "cp1252"


def _read_config_text(path: Path) -> str:
    """The text of a config.md: UTF-8, else UTF-16 (byte order mark), UTF-8 with stray bytes, or
    Windows-1252 (_decode_config). The caller that wants to tell the person says so via
    config_encoding_problem()."""
    return _decode_config(path.read_bytes())[0]


def config_encoding_problem(root: Optional[Path] = None) -> str:
    """A one-line note naming docs/ai/config.md and its encoding when the file is not valid UTF-8,
    else "". Reading it still works (read_config() decodes it anyway); the note asks for the file
    to be saved as UTF-8, as its own commit (`R-code-encoding`)."""
    path = (root or repo_root()) / "docs" / "ai" / "config.md"
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    kind = _decode_config(raw)[1]
    if not kind:
        return ""
    if kind == "utf-16":
        return ("docs/ai/config.md is UTF-16 (byte order mark) -- read as UTF-16 for now; "
                "re-save it as UTF-8, as its own commit")
    try:
        raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        where = f"byte 0x{exc.object[exc.start]:02x} at offset {exc.start}"
    if kind == "mixed":
        return (f"docs/ai/config.md is UTF-8 with stray bytes that are not ({where}) -- those read as "
                "Windows-1252 for now; re-save it as UTF-8, as its own commit")
    return (f"docs/ai/config.md is not valid UTF-8 ({where}; probably Windows-1252) -- read as "
            "Windows-1252 for now; re-save it as UTF-8, as its own commit")


def read_config(root: Optional[Path] = None) -> dict[str, str]:
    """
    Read docs/ai/config.md as a simple key/value table: the first two cells of any Markdown table
    row are taken as (key, value), so a third column such as "Guards" in the Checks table is
    ignored; backticks around the key are dropped. The header row and the "---" separator row are
    skipped.
    A `|` inside a cell is written `\\|` and read back as `|`.
    Robust against a missing file and against lines that are not a two-cell table row — those are
    silently ignored rather than raising.

    `root` defaults to repo_root() (cwd-based); pass it explicitly when the caller already has a
    project root apart from cwd (adopt.py/adopt_config.py/feedback.py running --target against a
    project elsewhere, a probe doing the same).
    """
    path = (root or repo_root()) / "docs" / "ai" / "config.md"
    if not path.is_file():
        return {}
    try:
        text = _read_config_text(path)
    except OSError:
        return {}
    return config_from_text(text)


def config_from_text(text: str) -> dict[str, str]:
    """The key/value rows of a config.md text, read as read_config() reads the file: only a
    table row of two or more cells counts; a header row (followed by a separator row) and the
    separator row itself never do."""
    config: dict[str, str] = {}
    lines = text.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue
        inner = stripped[1:-1]
        cells = split_table_row(inner)
        if len(cells) < 2:
            continue
        key, value = cells[0].strip("`").strip(), cells[1]
        if not key:
            continue
        if _is_separator_cell(key) and _is_separator_cell(value):
            continue
        if _is_header_row(lines, index):
            continue
        config[key] = value
    return config


class ConfigGap(NamedTuple):
    """One part of the scaffold config.md that a project's docs/ai/config.md lacks: a whole section
    (`whole`, with every key it has) or only some rows of it (`keys`: key and the scaffold's default).
    `mark_only` is a section without keys whose mark (`<!-- act:<mark> -->`) is missing from the
    project: under a translated heading only the mark is missing, not the section. `maybe_present`
    is a `whole` section with keys where neither a key nor the mark was found: it may still stand
    under a translated heading, so "missing" is not certain; `mark` is then the section's mark,
    "" for a scaffold section without one."""
    heading: str
    keys: list[tuple[str, str]]
    whole: bool = False
    mark_only: bool = False
    mark: str = ""
    maybe_present: bool = False


_CONFIG_MARK_RE = re.compile(r"<!--\s*act:([a-z0-9-]+)\s*-->")
_CONFIG_CODE_SPAN_RE = re.compile(r"`[^`\n]*`")


def _config_marks(lines: list[str]) -> list[str]:
    """The names of the `<!-- act:<name> -->` marks in `lines`, in order. A mark that is only quoted,
    inside a fenced code block or an inline code span, is no mark."""
    marks: list[str] = []
    fence = ""
    for line in lines:
        start = line.lstrip("\ufeff \t")
        if fence:
            if start.startswith(fence) and not start.strip(fence[0] + " \t"):
                fence = ""
            continue
        opened = re.match(r"(`{3,}(?=[^`]*$)|~{3,})", start)
        if opened:
            fence = opened.group(1)
            continue
        marks += _CONFIG_MARK_RE.findall(_CONFIG_CODE_SPAN_RE.sub("", line))
    return marks


def _scaffold_sections(text: str) -> list[tuple[str, list[tuple[str, str]], list[str]]]:
    """(heading, [(key, default)], [marks]) per `## ` section of a config.md text, in file order.
    Keys come from config_from_text() on the section's own lines, marks from _config_marks(), the
    section's own mark first. Text before the first `## ` heading belongs to no section."""
    sections: list[tuple[str, list[str]]] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        if not in_fence and line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif sections:
            sections[-1][1].append(line)
    result = []
    for heading, body in sections:
        keys = list(config_from_text("\n".join(body)).items())
        result.append((heading, keys, _config_marks(body)))
    return result


def config_scaffold_gaps(scaffold_text: str, project_text: str) -> list[ConfigGap]:
    """What the scaffold config.md has and the project's config.md lacks, by key and mark, never by
    heading words (the project's headings may be translated): the scaffold's keys minus the
    project's, grouped by the scaffold section with their default values. A key only the project has
    never counts. A section with keys is a whole missing section only when every key and its mark are
    missing (`maybe_present`: it may stand under a translated heading); with the mark there, only its
    rows are missing, and a missing mark alone is no gap. A section without keys counts as present when
    its mark is in the project text; one without a mark, or with a `section-` mark, is not compared
    (projects set up before these marks existed have the section without it). The chat shortcuts section is compared by its mark alone, never
    by `chat:` keys (a project may keep none, or only its own); with the mark missing, any `chat:`
    key counts as present."""
    project_keys = config_from_text(project_text)
    project_marks = set(_config_marks(project_text.splitlines()))
    gaps: list[ConfigGap] = []
    for heading, keys, marks in _scaffold_sections(scaffold_text):
        if "chat-shortcuts" in marks:
            # The chat shortcuts are the project's own: only the mark is compared, never a `chat:` key.
            if "chat-shortcuts" in project_marks:
                continue
            if any(key.startswith("chat:") for key in project_keys):
                continue
            gaps.append(ConfigGap(heading, [], whole=True, mark_only=True, mark="chat-shortcuts"))
        elif keys:
            missing = [(key, value) for key, value in keys if key not in project_keys]
            if missing:
                mark = marks[0] if marks else ""
                whole = len(missing) == len(keys) and mark not in project_marks
                gaps.append(ConfigGap(heading, missing, whole=whole, mark=mark, maybe_present=whole))
        elif marks:
            mark = marks[0]
            if mark in project_marks or mark.startswith("section-"):
                continue
            gaps.append(ConfigGap(heading, [], whole=True, mark_only=True, mark=mark))
    return gaps


def config_scaffold_gaps_for(scaffold: Path, root: Optional[Path] = None) -> list[ConfigGap]:
    """config_scaffold_gaps() of the scaffold file `scaffold` against `<root>/docs/ai/config.md`.
    No scaffold file, no project config.md or an unreadable one: no gaps, no error."""
    project = (root or repo_root()) / "docs" / "ai" / "config.md"
    if not scaffold.is_file() or not project.is_file():
        return []
    try:
        return config_scaffold_gaps(_read_config_text(scaffold), _read_config_text(project))
    except OSError:
        return []


_UNESCAPED_PIPE_RE = re.compile(r"(?<!\\)\|")


def split_table_row(inner: str) -> list[str]:
    """The cells of a Markdown table row without its outer pipes: split only at a `|` that is not
    preceded by a backslash, then read `\\|` inside a cell as a literal `|`. Cells are stripped."""
    return [cell.replace("\\|", "|").strip() for cell in _UNESCAPED_PIPE_RE.split(inner)]


def _is_header_row(lines: list[str], index: int) -> bool:
    """True if the table row at `index` is a header row: the next non-empty line is a
    separator row. Word-free on purpose — the header may be written in any language."""
    for following in lines[index + 1:]:
        stripped = following.strip()
        if not stripped:
            continue
        if not (stripped.startswith("|") and stripped.endswith("|")):
            return False
        cells = split_table_row(stripped[1:-1])
        return bool(cells) and all(_is_separator_cell(cell) for cell in cells)
    return False


def _is_separator_cell(cell: str) -> bool:
    """True for a Markdown table separator cell such as ":---", "---", "---:", ":---:"."""
    body = cell.strip(":")
    return bool(body) and set(body) == {"-"}


# ---------------------------------------------------------------------------
# Schema of the config.md keys — what each key accepts, its default and when a change takes
# effect. One source for `config.py` (show and set) and for the doctor's value check.
# ---------------------------------------------------------------------------

class ConfigKey(NamedTuple):
    """A NamedTuple, not a dataclass: a dataclass looks its string annotations up in sys.modules, so
    actlib loaded by path under another name (a probe, a tool) would fail at import.
    One row of docs/ai/config.md. `values` lists the allowed values in their canonical spelling
    (None: no enumeration); `pattern` is a regular expression a value may match instead
    (`re.fullmatch`, case-insensitive); both None means free text. `default` is the default as the
    scaffold's prose states it ("" where it names none). `effect` is "now" (read at every hook or
    script call) or "next-session" (read only at session start or from the loaded rules)."""
    key: str
    section: str
    values: Optional[tuple[str, ...]]
    pattern: Optional[str]
    default: str
    effect: str


_MODE3 = ("block", "warn", "off")
_ON_OFF = ("on", "off")


def _language_pattern(allow_auto: bool) -> str:
    """What normalize_language() accepts: a code ("de", "pt-BR"), a name from LANGUAGE_NAMES and, where
    `allow_auto` permits it, "auto" and its spellings. Called when the schema is built, after both are
    defined."""
    words = [re.escape(name) for name in LANGUAGE_NAMES]
    if allow_auto:
        words = ["auto", "automatic", "automatisch"] + words
    return "|".join(words + [_LANGUAGE_CODE_RE.pattern.strip("^$")])


def _build_config_schema() -> dict[str, ConfigKey]:
    """The schema, in the order of the scaffold's tables (Roles is not a key table). A `pattern` accepts
    at least every form the code that reads the key accepts (take that code's own regex, its splitting
    and stripping): a stricter one makes the doctor report a value that works."""
    entries: list[ConfigKey] = []

    def add(key: str, section: str, values: Optional[tuple[str, ...]] = None,
            pattern: Optional[str] = None, default: str = "", effect: str = "now") -> None:
        entries.append(ConfigKey(key, section, values, pattern, default, effect))

    nxt = "next-session"
    add("name", "Project", effect=nxt)
    add("owner", "Project", effect=nxt)
    add("language-chat", "Project", pattern=_language_pattern(True), default="auto", effect=nxt)
    add("language-docs", "Project", pattern=_language_pattern(False), default="en", effect=nxt)
    add("stack", "Project", effect=nxt)
    add("commands", "Project", effect=nxt)
    add("tools", "Project")
    add("mode", "Project", values=("solo", "team"), default="solo")
    add("run", "Project", default="(not set)", effect=nxt)
    add("profile", "Scope", values=("minimal", "standard", "full"), default="full", effect=nxt)
    add("exclude", "Scope", pattern=r"none|\(not set\)|[\w./-]+(?:\s*,\s*[\w./-]+)*",
        default="none", effect=nxt)
    add("methods", "Scope", pattern=r"none|\(not set\)|`?[\w-]+`?(?:\s*,\s*`?[\w-]+`?)*", default="none",
        effect=nxt)
    add("board", "Board", values=("docs", "shared", "local"), default="docs")
    add("board-others", "Board", values=_ON_OFF, default="")  # empty: on with mode team, else off
    add("inbox-decisions", "Inbox", values=("immediate", "at-start"), default="immediate", effect=nxt)
    add("quick-capture", "Inbox", values=_ON_OFF, default="on")
    add("output-depth", "Output depth", values=("verbose", "normal", "sparse"), default="normal", effect=nxt)
    add("context-hint", "Session length", values=("off",), pattern=r"\d+", default="250000")
    add("task-wait-hours", "Session length", pattern=r"`?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?`?", default="12")
    add("board-at-start", "Session length", values=_ON_OFF, default="on", effect=nxt)
    add("status-activity", "Status line", values=_ON_OFF, default="on")
    add("session-name", "Session length", default="project", effect=nxt)
    add("artifacts", "Session length", values=_ON_OFF, default="off", effect=nxt)
    add("dependency-check", "Dependencies", values=("never", "once", "regularly"), default="regularly",
        effect=nxt)
    add("docs-audit-due", "Docs audit", values=("off",), pattern=r"\d+\s*d\s*/\s*\d+\s*c", default="30d/100c",
        effect=nxt)
    add("docs-audit-exclude", "Docs audit", default="none")
    add("target-branch", "Git hosting", default="auto")
    add("forge", "Git hosting", values=("auto", "github", "gitlab"), pattern=r"\(not set\)", default="auto")
    add("forge-host", "Git hosting", default="auto")
    add("commit-format", "Formats", values=("auto", "conventional", "plain"), default="auto")
    add("changelog", "Formats", values=("file", "release-notes-only", "off"), default="file")
    add("changelog-format", "Formats", values=("keep-a-changelog", "at-release"), default="keep-a-changelog")
    add("release-notes-format", "Formats", values=("standard", "changelog-copy"), default="standard")
    add("readme-format", "Formats", values=("standard", "with-toc", "minimal"), default="standard")
    for check in ("template-write-guard", "session-start-refresh", "orchestrator-rules",
                  "worker-nesting-guard", "worker-write-scope", "worker-scope-overlap",
                  "commit-pathspec", "git-reset-hard", "git-discard", "git-metadata-guard",
                  "recursive-delete", "secret-scan", "secret-read", "outside-root"):
        add(check, "Checks", values=_MODE3,
            default="warn" if check == "outside-root" else "block",
            effect=nxt if check in ("session-start-refresh", "orchestrator-rules") else "now")
    add("outside-root-allow", "Checks", default="none")
    add("secret-read-allow", "Checks", default="none")
    add("act-local-tidy", "Checks", values=_MODE3, default="block", effect=nxt)
    add("act-local-keep", "Checks", default="none", effect=nxt)
    add("security-check", "Checks", values=("off", "local", "deps", "full"), default="local")
    for check in ("worker-docs-ai", "worker-git-write", "ide-mcp", "worker-cap", "status-poll",
                  "encoding-hint"):
        add(check, "Checks", values=_MODE3, default="block")
    add("protected-watch", "Checks", values=_MODE3, default="block")
    add("model-switch", "Checks", values=_MODE3, default="warn")  # never refuses: block counts as warn
    add("worker-run-watch", "Checks", values=_MODE3, default="warn")  # never refuses: block counts as warn
    add("throwaway-place", "Checks", values=_MODE3, default="warn")  # never refuses: block counts as warn
    add("commit-hashes", "Checks", values=_MODE3, default="warn")  # never refuses: block counts as warn
    add("commit-hashes-repos", "Checks", default="none")
    add("cd-git", "Checks", values=_MODE3, default="block")
    add("inline-substitution", "Checks", values=_MODE3, default="block")
    add("update-branch-hint", "Checks", values=_MODE3, default="warn")
    add("update-check", "Checks", values=_MODE3, default="block", effect=nxt)
    add("docs-order", "Checks", values=_MODE3, default="warn")
    add("changelog-length", "Checks", values=_MODE3, default="warn")  # never refuses: block counts as warn
    add("own-rules-budget", "Checks", values=("off",), pattern=r"\d+", default="6000")
    add("inbox-stale", "Inbox", values=("off",), pattern=r"\d+", default="14")
    add("entries-stale", "Inbox", values=("off",), pattern=r"\d+", default="60")
    add("own-rules-review", "Checks", values=_MODE3, default="warn")  # never refuses: block counts as warn
    add("logging", "Logging", values=_ON_OFF, default="off")
    add("log-level", "Logging", values=("DEBUG", "INFO", "WARN", "ERROR"), default="INFO")
    add("feedback", "Feedback", values=("off", "confirm", "automatic", "manual", "local"), default="off")
    add("feedback-cadence", "Feedback",
        values=("manual", "immediate", "hourly", "daily", "weekly", "adaptive"), default="weekly")
    add("feedback-scope", "Feedback", pattern=r"\s*[abc]\s*(?:,\s*[abc]\s*)*", default="a,b,c")
    add("update-channel", "Update", values=("release", "latest"), default="release")
    add("advisory-check", "Update", values=_ON_OFF, default="on")
    add("packages-unverified", "Packages", values=("block", "scan", "allow"), default="block")
    add("packages-sources", "Packages",
        default="https://github.com/wrufeger/act-packages/releases/latest/download/")
    add("packages-update", "Packages", values=("ask", "off"), default="ask")
    add("archive-compact", "Archive", values=("off",), pattern=r"\d+\s*d\s+\d+", default="30d 300", effect=nxt)
    add("tips", "Tips", values=("never", "occasionally", "regularly"), default="occasionally")
    return {entry.key: entry for entry in entries}


def config_value_ok(entry: ConfigKey, value: str) -> bool:
    """True if `value` is one of the entry's allowed values or matches its pattern (case-insensitive);
    always True for a free-text entry."""
    if entry.values is None and entry.pattern is None:
        return True
    if entry.values is not None and value.lower() in (item.lower() for item in entry.values):
        return True
    return entry.pattern is not None and re.fullmatch(entry.pattern, value, re.IGNORECASE) is not None


# ---------------------------------------------------------------------------
# Languages — chat and docs language from docs/ai/config.md, and the `act:default` mark on
# docs scaffold files still in the template's English. The mechanism reads marks, never words:
# a scaffold file translated by hand keeps working as long as its marks and header fields stay.
# ---------------------------------------------------------------------------

DEFAULT_MARK = "<!-- act:default -->"
_DEFAULT_MARK_RE = re.compile(r"^\ufeff?\s*<!--\s*act:default\b[^>]*-->\s*$")
TRANSLATE_NOTE_SUFFIX = "-translate-scaffold.md"
# Status values the mechanism knows in an entry's `status:` header field — never translated.
STATUS_VALUES = ("open", "answered", "done")
# Language names an older file or a person may spell out -> the code the config keys take; a value
# that already looks like a code ("de", "pt-BR") passes through lower-cased.
LANGUAGE_NAMES = {"deutsch": "de", "german": "de", "englisch": "en", "english": "en",
                  "französisch": "fr", "french": "fr", "spanisch": "es", "spanish": "es"}
_LANGUAGE_CODE_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})?$")


def normalize_language(value: str, allow_auto: bool = False) -> Optional[str]:
    """A language code for `value` ("Deutsch" -> "de", "EN" -> "en", "pt-BR" -> "pt-br"), "auto"
    where `allow_auto` permits it, or None if it is neither a known name nor shaped like a code."""
    word = value.strip().strip("`").strip().lower()
    if word in ("auto", "automatisch", "automatic"):
        return "auto" if allow_auto else None
    code = LANGUAGE_NAMES.get(word, word)
    return code if _LANGUAGE_CODE_RE.match(code) else None


# Built here, below LANGUAGE_NAMES and _LANGUAGE_CODE_RE, which the language patterns are made from.
CONFIG_SCHEMA: dict[str, ConfigKey] = _build_config_schema()


def config_default(key: str) -> Optional[str]:
    """The value that applies while the row of `key` is missing from docs/ai/config.md: the schema's
    default, which the readers agree with (a probe holds the check modes to it). None for a key the
    schema does not know."""
    entry = CONFIG_SCHEMA.get(key)
    return entry.default if entry is not None else None


def language_settings(config: dict[str, str]) -> tuple[str, str]:
    """(chat language, docs language) from a read_config() result. `language-chat` defaults to
    "auto" (follow the owner's own messages), `language-docs` to "en". A config.md from before
    the language split carries one `language` key; it still counts, as the value for both."""
    legacy = config.get("language", "").strip()
    chat = config.get("language-chat", "").strip() or legacy or "auto"
    docs = config.get("language-docs", "").strip() or (legacy if legacy.lower() != "auto" else "") or "en"
    return normalize_language(chat, allow_auto=True) or chat, normalize_language(docs) or docs


def docs_language(root: Optional[Path] = None) -> str:
    """`language-docs` for `root` (default: repo_root()) — the language every file this
    template's own scripts write under docs/ (inbox entries, reports, journal titles) follows
    (`R-work-language`). A thin wrapper over read_config()/language_settings() so a writer needs
    neither name itself."""
    return language_settings(read_config(root))[1]


# ---------------------------------------------------------------------------
# Session title — the name a Claude Code session gets from the SessionStart hook or, while it has none, with
# its next prompt (`session-name`): the title `/rename` sets. Claude Code 2.1.354 does not pass a title from a
# hook on to Remote Control or ListAgents; per its docs only `claude -n` reaches them.
# ---------------------------------------------------------------------------

SESSION_TITLE_MAX = 80
# Unicode categories never part of a title shown on another device: control, format (bidi,
# zero width, tags), private use, surrogates and the line/paragraph separators.
_TITLE_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Zl", "Zp"})


def session_title(config: dict[str, str], root: Path) -> Optional[str]:
    """The session title `session-name` in a read_config() result asks for, or None for `auto`.
    `project` (also a missing or empty key) takes `name`, falling back to the name of the
    project folder `root` while `name` is empty or still an unfilled `<...>` placeholder; any
    other value is the title itself. Unsafe characters become spaces, whitespace is collapsed and
    the result capped at SESSION_TITLE_MAX characters; None when nothing is left."""
    mode = config.get("session-name", "").strip().strip("`").strip()
    if mode.lower() == "auto":
        return None
    if not mode or mode.lower() == "project":
        title = config.get("name", "").strip().strip("`").strip()
        if not title or (title.startswith("<") and title.endswith(">")):
            title = root.name
    else:
        title = mode
    title = "".join(" " if unicodedata.category(char) in _TITLE_UNSAFE_CATEGORIES else char
                    for char in title)
    title = " ".join(title.split())
    return title[:SESSION_TITLE_MAX].rstrip() or None


def localized(language: str, en: str, de: str) -> str:
    """`en` or `de`, picked by `language` (typically docs_language()'s return value) — the one
    shared lookup every fixed heading/label a script writes under docs/ goes through instead of
    each writer spelling out its own "if language == 'de'" branch. `de` for
    German and its regional variants (`de-AT`), `en` for English and anything else this table does
    not (yet) cover — the scaffold itself only ships those two languages today, so an unlisted
    code falls back to English rather than guessing. Only ever used for prose a person reads
    (a heading, a table header, a status label) — never for a mark, a header field, a config key/
    value, code or a path (those stay exactly as written, R-work-language)."""
    return de if language.strip().lower().split("-")[0] == "de" else en


def answer_label(language: str) -> str:
    """The empty label a new question ends with (`entries.py new question`): the human writes the
    answer on the lines below it, so an answer booked later has exactly one place to go and never
    gets a second label. In `language` (`language-docs`) through localized()."""
    return localized(language, "**Answer:**", "**Antwort:**")


def remembered_chat_language() -> Optional[str]:
    """The chat language remembered for this person on this machine (`board.py --chat-language`,
    .act-local/identity.json, never versioned) — used only while `language-chat` is `auto`."""
    value = (read_identity() or {}).get("chat_language")
    return value if isinstance(value, str) and value.strip() else None


def is_bytecode_cache(rel: Path) -> bool:
    """True for a Python bytecode cache inside a unit folder: anything under a `__pycache__`
    folder, or a `*.pyc`/`*.pyo` file. Such a file is gitignored, so a copy of it would make
    `git add` refuse the path; the skill and role copies leave it out."""
    return "__pycache__" in rel.parts or rel.suffix in (".pyc", ".pyo")


def is_english(language: str) -> bool:
    """True for "en" and its regional variants ("en-GB") — the language the scaffold ships in."""
    return language.strip().lower().split("-")[0] in ("en", "english")


TEMPLATE_REPO_NAME = "agentic-coding-template"


def _normalize_repo_url(url: str) -> str:
    """A remote address without surrounding blanks, trailing slashes and a `.git` suffix."""
    return url.strip().rstrip("/").removesuffix(".git").rstrip("/")


def is_template_repo_url(url: str, lock_source: str = "") -> bool:
    """True when a remote address names the template repository: its repository name (the last
    path part after `/` or `:`, without `.git`) equals `agentic-coding-template` exactly, or the
    normalized address equals the template source recorded in .act-lock.json. A sibling such as
    `agentic-coding-template-docs` or a fork `my-agentic-coding-template-x` is not the template."""
    cleaned = _normalize_repo_url(url)
    if not cleaned:
        return False
    if lock_source.strip() and cleaned == _normalize_repo_url(lock_source):
        return True
    return re.split(r"[/:\\]", cleaned)[-1] == TEMPLATE_REPO_NAME


def has_default_mark(path: Path) -> bool:
    """True when line 1 of the file at `path` is the `act:default` mark (scaffold text not yet translated or taken
    over by the project). A file that is missing or cannot be read has no mark."""
    try:
        with path.open(encoding="utf-8") as handle:
            return bool(_DEFAULT_MARK_RE.match(handle.readline()))
    except (OSError, UnicodeDecodeError):
        return False


def scaffold_default_files(root: Path) -> list[str]:
    """Every file under docs/ whose first line is the `act:default` mark — scaffold text as the
    template ships it, not yet translated or taken over by the project. Sorted, root-relative.
    Only line 1 counts: the mark quoted in prose or an example elsewhere is not the mark."""
    base = root / "docs"
    if not base.is_dir():
        return []
    found = []
    for path in sorted(base.rglob("*.md")):
        try:
            with path.open(encoding="utf-8") as handle:
                first = handle.readline()
        except (OSError, UnicodeDecodeError):
            continue
        if _DEFAULT_MARK_RE.match(first):
            found.append(path.relative_to(root).as_posix())
    return found


_SECTION_REF_RE = re.compile(
    r"§\s*(?:\"([^\"\n]+)\"|„([^“”\n]+)[“”]|`([^`\n]+)`|([A-Za-z][\w-]*))"
)
_DOC_PATH_RE = re.compile(r"`?(docs/[\w./-]+\.md)`?")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
SECTION_REF_LIST_CAP = 30


def scaffold_section_refs(root: Path, files: list[str]) -> list[str]:
    """Lines `file:line -> target § heading` for every `§` reference in a scaffold file that
    points at a heading of ANOTHER scaffold file: the path named within 120 characters before the
    `§` (the line may wrap in between) is the target file, and the quoted/backticked/bare word
    after it must equal one of that file's headings (case-insensitive). A reference whose target
    file or heading cannot be determined this way is left out. Deterministic: files in the given
    order, references in text order."""
    headings: dict[str, dict[str, str]] = {}
    texts: dict[str, str] = {}
    for rel in files:
        try:
            texts[rel] = (root / rel).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        found: dict[str, str] = {}
        for line in texts[rel].splitlines():
            match = _HEADING_RE.match(line)
            if match:
                found.setdefault(match.group(1).strip("` ").lower(), match.group(1).strip())
        headings[rel] = found
    out: list[str] = []
    for rel in files:
        text = texts.get(rel)
        if text is None:
            continue
        for ref in _SECTION_REF_RE.finditer(text):
            word = next(g for g in ref.groups() if g).strip().strip("`").lower()
            before = text[max(0, ref.start() - 120):ref.start()]
            paths = _DOC_PATH_RE.findall(before)
            target = paths[-1] if paths else ""
            if not target or target == rel or target not in headings:
                continue
            heading = headings[target].get(word)
            if heading is None:
                continue
            line_no = text.count("\n", 0, ref.start()) + 1
            out.append(f"{rel}:{line_no} -> {target} § {heading}")
    return out


def translate_note_parts(
    language: str, files: list[str], root: Optional[Path] = None,
) -> tuple[str, str]:
    """(title, body) of the task asking for the one-time scaffold translation
    (`R-work-language`) — its own prose follows `language` too: the project reading it has already
    set `language-docs` away from English, so an English-only note would be as stale as the
    scaffold it points at."""
    title = localized(
        language,
        f"docs scaffold is still English (`act:default`) — translate it into {language}",
        f"Doku-Gerüst ist noch Englisch (`act:default`) — ins {language} übersetzen",
    )
    lines = [
        localized(
            language,
            f"`language-docs` in `docs/ai/config.md` is `{language}`, but these scaffold files are still "
            "the template's English text:",
            f"`language-docs` in `docs/ai/config.md` ist `{language}`, aber diese Gerüstdateien sind noch "
            "der englische Text der Vorlage:",
        ),
        "",
    ]
    lines.extend(f"- `{rel}`" for rel in files)
    lines += [
        "",
        localized(
            language,
            "Translate once, file by file (`R-work-language`): headings, table headers, status words "
            "in prose and hint texts only. Leave unchanged: marks (`<!-- act:... -->`), header fields "
            "and their values (`status: open|answered|done` stays English, in examples too), config "
            "keys and values, code, paths, and anything a person wrote. Common English technical terms "
            "(Skill, Worker, Override, Inbox, Backlog, Board, Hook, Commit, Branch …) stay as they are, "
            "above all in headings; a short explanation at most once in the text below. Then remove the "
            "`act:default` line (line 1) from the file. `docs/ai/local/rules.md` is not part of this: it stays "
            "English, the template keeps it current.",
            "Einmal übersetzen, Datei für Datei (`R-work-language`): nur Überschriften, Tabellenköpfe "
            "und Statuswörter im Fließtext sowie Hinweistexte. Unverändert lassen: Marken "
            "(`<!-- act:... -->`), Kopf-Felder und ihre Werte (`status: open|answered|done` bleibt "
            "Englisch, auch in Beispielen), Konfigurationsschlüssel und -werte, Code, Pfade, und alles, "
            "was ein Mensch geschrieben hat. Gängige englische Fachbegriffe (Skill, Worker, Override, "
            "Inbox, Backlog, Board, Hook, Commit, Branch …) bleiben stehen, vor allem in Überschriften; "
            "eine kurze Erklärung höchstens einmal im Text darunter. Danach die `act:default`-Zeile "
            "(Zeile 1) aus der Datei entfernen. `docs/ai/local/rules.md` gehört nicht dazu: sie bleibt "
            "Englisch, die Vorlage hält sie aktuell.",
        ),
    ]
    lines += [
        "",
        localized(
            language,
            "In `docs/ai/README.md` the starting text of a new whiteboard (the block under the whiteboard start mark, `act:whiteboard-start`) "
            "is the one code block that is translated too, as it is the text every new whiteboard starts with. Leave its "
            "mark line, the `{identity}` placeholder and the `---` line unchanged.",
            "In `docs/ai/README.md` ist der Starttext eines neuen Whiteboards (der Block unter "
            "der Startmarke `act:whiteboard-start`) der einzige Codeblock, der ebenfalls übersetzt wird, denn mit ihm beginnt "
            "jedes neue Whiteboard. Die Markenzeile, der Platzhalter `{identity}` und die `---`-Zeile bleiben unverändert.",
        ),
    ]
    lines += [
        "",
        localized(
            language,
            "Headings that other scaffold files refer to: translate the reference together with the "
            "heading, so a `§ \"Heading\"` in one file keeps pointing at the heading in the other.",
            "Überschriften, auf die andere Gerüstdateien verweisen: den Verweis zusammen mit der "
            "Überschrift übersetzen, damit ein `§ \"Überschrift\"` in der einen Datei weiter auf die "
            "Überschrift in der anderen zeigt.",
        ),
    ]
    refs = scaffold_section_refs(root, files) if root is not None else []
    if refs:
        lines.append("")
        lines.extend(f"- `{ref}`" for ref in refs[:SECTION_REF_LIST_CAP])
        if len(refs) > SECTION_REF_LIST_CAP:
            more = len(refs) - SECTION_REF_LIST_CAP
            lines.append(localized(language, f"- +{more} more", f"- +{more} weitere"))
    return title, "\n".join(lines) + "\n"


def translate_task_parts(
    language: str, files: list[str], root: Optional[Path] = None,
) -> tuple[str, str]:
    """(title, body) of the task that does the one-time scaffold translation: the text of
    translate_note_parts() plus the part a task ends with (`## Open`, after a `---` line), which says
    what is still missing -- the translation itself. It is the assistant's own work, so it is a task
    and no inbox todo; in team mode the task has no id yet, so this part is where its waiting stands."""
    title, body = translate_note_parts(language, files, root)
    open_heading = localized(language, "## Open", "## Offen")
    step = localized(
        language,
        "Next step: translate the files listed above, one by one; when none is left, complete this task "
        "(`python .act/scripts/entries.py archive <id or file>`).",
        "Nächster Schritt: die oben genannten Dateien Datei für Datei übersetzen; ist keine mehr übrig, "
        "diese Aufgabe abschließen (`python .act/scripts/entries.py archive <Kennung oder Datei>`).",
    )
    return title, f"{body}\n---\n\n{open_heading}\n\n- {step}\n"


def _extend_translate_entry(entry: Path, files: list[str]) -> list[str]:
    """Add the files not yet named to the file list of an existing scaffold-translation entry
    (the first run of "- `path`" lines); returns the files added. The entry is read and written as
    UTF-8 with its line endings kept; an entry without such a list gets the lines appended."""
    raw = entry.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.split(newline)
    # named means listed: a path the prose mentions (docs/ai/config.md, in the first sentence) is not on the list
    listed = {line[3:].split("`", 1)[0] for line in lines if line.startswith("- `")}
    missing = [rel for rel in files if rel not in listed]
    if not missing:
        return []
    first = next((i for i, line in enumerate(lines) if line.startswith("- `")), None)
    if first is None:
        at = len(lines) - 1 if lines and lines[-1] == "" else len(lines)
        lines[at:at] = ["", *(f"- `{rel}`" for rel in missing)]
    else:
        end = first
        while end < len(lines) and lines[end].startswith("- `"):
            end += 1
        lines[end:end] = [f"- `{rel}`" for rel in missing]
    entry.write_bytes(newline.join(lines).encode("utf-8"))
    return missing


def note_scaffold_for_translation(root: Path, rel_paths: list[str]) -> Optional[Path]:
    """For a migration that creates scaffold: with `language-docs` other than English, enter the
    new files (project-relative, posix) into the task `*-translate-scaffold.md` -- extend the open
    one, else file it in the form init.py uses (entries.create_assistant_task: work the assistant
    does itself is a task, never an inbox todo). An open inbox todo of that name from an older
    template is extended as before, so no second entry is filed beside it. Only a file whose first
    line is still the `act:default` mark counts. Returns the entry written or extended, or None
    when nothing was needed (English docs, no marked file, already named, a link in the way).
    The migration reports the returned path as touched so the update commit includes it."""
    language = language_settings(read_config(root))[1]
    if is_english(language):
        return None
    marked = set(scaffold_default_files(root))
    files = [rel for rel in rel_paths if rel in marked]
    if not files:
        return None
    import entries  # deferred: entries imports this module
    inbox = root / INBOX_DIR
    tasks = root / entries.KIND_DIR["task"]
    if link_problem(root, tasks) or link_problem(root, inbox):
        return None  # a linked folder is not written through; the migration names it in its description
    existing = entries.find_open_task_ending(root, TRANSLATE_NOTE_SUFFIX)
    if existing is None:  # an older template filed it as an inbox todo; only an open one is extended
        for entry in sorted(inbox.glob(f"*{TRANSLATE_NOTE_SUFFIX}")) if inbox.is_dir() else []:
            try:
                text = entry.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if not link_problem(root, entry) and re.search(r"^status:\s*open\b", text, re.MULTILINE):
                existing = entry
                break
    if existing is not None:
        if link_problem(root, existing):
            return None  # a linked entry is neither read nor extended
        try:
            with entries._EntriesLock(root):  # the same lock entries.py takes for a write
                return existing if _extend_translate_entry(existing, files) else None
        except (OSError, UnicodeDecodeError):
            return None
    title, body = translate_task_parts(language, files, root)
    return entries.create_assistant_task(root, title, body, "translate-scaffold")[0]


# `dependency-check: once` (docs/ai/config.md § Dependencies; the default is `regularly`) means "runs during
# setup, then only on demand" — this is the setup side of that; the `regularly` side is
# checks.session's own staleness note, see _last_ledger_entry_with_prefix()/_dependency_check_note()
# there.
DEPENDENCY_CHECK_NOTE_SUFFIX = "-dependency-check.md"


def dependency_check_note_parts(language: str = "en") -> tuple[str, str]:
    """(title, body) of the one-time inbox todo `dependency-check: once` asks for right after
    setup, in `language` (`language-docs`, R-work-language)."""
    return (
        localized(language, "Check dependencies once", "Abhängigkeiten einmal prüfen"),
        localized(
            language,
            "`dependency-check` in `docs/ai/config.md` is `once`: run `act-deps` now to inventory "
            "dependency age and known gaps (see `.act/skills/act-deps/SKILL.md`) — after this, it runs "
            "only on demand, not again at every setup.\n",
            "`dependency-check` in `docs/ai/config.md` ist `once`: jetzt `act-deps` ausführen, um Alter "
            "und bekannte Lücken der Abhängigkeiten zu erfassen (siehe `.act/skills/act-deps/SKILL.md`) — "
            "danach läuft es nur noch auf Anfrage, nicht mehr bei jedem Setup.\n",
        ),
    )


# ---------------------------------------------------------------------------
# docs/ai/inbox/ — the one place everything waiting on a person lives. Every entry
# carries a `kind:` header field (question | todo | report | note, see INBOX_KINDS); a file without
# one — an older entry, or a hand-written one — counts as DEFAULT_INBOX_KIND ("todo"), never as an
# error. `question` (`Q<n>`) and `todo` (`U<n>`) also carry an id, handed out by entries.py the same
# way a task or backlog item is (a team project: by `entries.py assign`); report and note are named
# entirely from `kind`, a timestamp and a slug — see inbox_entry_filename(). entries.py owns the id side (KIND_DIR, KIND_PREFIX, _slugify); this
# module only owns the pieces the other writers need too (the filename form below, the note texts above).
# ---------------------------------------------------------------------------

INBOX_DIR = Path("docs/ai/inbox")
INBOX_KINDS = ("question", "todo", "report", "note")
DEFAULT_INBOX_KIND = "todo"


def created_stamp(when: Optional[datetime] = None) -> str:
    """The value for an entry's `created:` header field: local time as an ISO timestamp with
    seconds ("2026-10-04T09:30:12"). Every writer of `created:` uses this one helper so the field
    never holds a bare date in one entry and a timestamp in the next; readers still accept both."""
    return (when or datetime.now()).isoformat(timespec="seconds")


def entry_stamp(when: Optional[datetime] = None) -> str:
    """Local-time "YYYYMMDD-HHMM" for an inbox filename or a team-mode entry filename awaiting its
    id — the same clock and precision as an entry's own `created:` header field, just without the
    punctuation a filename can't carry. `when` defaults to now(); a caller passes it explicitly only
    to keep a filename and its `created:` value from a shared instant apart by a whisker."""
    return (when or datetime.now()).strftime("%Y%m%d-%H%M")


def inbox_entry_filename(kind: str, slug: str, when: Optional[datetime] = None) -> str:
    """"<kind>-<stamp>-<slug>.md" — the filename for an inbox entry that carries no id of its own
    (todo | report | note; a question keeps its id-based name, entries.py's own concern). `kind` is
    used as given, not validated against INBOX_KINDS here — the caller (entries.py's validate_entry,
    or a fixed literal) already knows it is one of the four."""
    return f"{kind}-{entry_stamp(when)}-{slug}.md"


def inbox_kind(text: str) -> str:
    """The `kind:` value from `text`'s header block (header_block(), never the body), or
    DEFAULT_INBOX_KIND if the field is missing, empty, or not one of INBOX_KINDS — an older entry
    or a hand-written one without the field is a "todo", not an error."""
    match = re.search(r"(?im)^kind:\s*(\S+)\s*$", header_block(text))
    if not match:
        return DEFAULT_INBOX_KIND
    value = match.group(1).strip().lower()
    return value if value in INBOX_KINDS else DEFAULT_INBOX_KIND


# ---------------------------------------------------------------------------
# Bridge merges — hook entries (.claude/settings.json) and appended text blocks
# (.gitattributes/.gitignore). Shared by init.py (first write, a project's own .act/ already on
# disk) and update.py (reconciling an *existing* project against a newer template state — a
# project initialized before a bridge existed, or before a later template revision changed it,
# otherwise never gets it).
# ---------------------------------------------------------------------------

# The interpreter probe really runs each candidate (never `command -v`): python3, python, then the
# Windows launcher `py -3`. "py -3" is two words, so the loop variable is expanded unquoted (`$c`,
# `$P`) -- it only ever holds one of these three fixed literals, so no path is word-split; every
# path (`"$D"`) stays quoted. The launcher is tried on every platform: where `py` does not exist the
# probe simply fails and the loop moves on.
_HOOK_COMMAND_PREFIX = 'P=""; for c in python3 python \'py -3\''
# The form before the launcher was added; a project that has not run update.py since still carries
# it, so is_ours_hook (and the status line check) keep recognizing it and replace it.
_HOOK_COMMAND_PREFIX_OLD = 'P=""; for c in python3 python'
# The form since 2.9.1: the interpreter probe and dispatch.py run under /usr/bin/timeout (never a timeout found through
# PATH: on Windows that is a different program), so a hanging start of Python or a hanging run of dispatch.py ends in
# an emergency exit that lets the call through instead of locking the session until the harness' own limit; without
# that program, or in a bash older than 5 (no EPOCHREALTIME), the command behaves as before. The time is the real one:
# the command takes its start time once from EPOCHREALTIME as its very first step (the fixed start below) and counts
# every budget in milliseconds from it. The command starts with this text and ends with one of the two tails
# (PreToolUse keeps dispatch.py's exit code, every other event ends in `true`).
_HOOK_COMMAND_PREFIX_TIMEOUT = 'S=${EPOCHREALTIME//[!0-9]/}; P=""; X=/usr/bin/timeout; L='
_HOOK_COMMAND_END_TIMEOUT = "fi; true"
_HOOK_COMMAND_END_TIMEOUT_PRE = "fi; exit $q"
# The form since the start file (.act/hooks/start.py): the command starts the first interpreter it finds with that file
# directly, so Python is started once per hook, not twice (probe, then dispatch.py). It has the same start as the 2.9.1
# form and is told from it by its call, which names the interpreter in `$c` and sets PYTHON_MANAGER_AUTOMATIC_INSTALL=0
# (the install manager of python.org would otherwise install a Python itself for `py -3`). Exit 98 of start.py (an
# uncaught error of dispatch.py) becomes exit 1 at PreToolUse, so the tail of that event differs; every other event ends
# in `true` as before. A direct start that ends with anything but 0, 2, 97, 98 or 120 (not started, a message of the
# launcher, killed, crashed) sets a flag of its own (`Y`); at the end the command writes the marker for ten minutes
# (candidate first, silent search probes) for the candidate that ran, as after a hang. None of that changes the text the
# recognizers below look for: the call, the start and the tail.
_HOOK_COMMAND_START_CALL = 'PYTHON_MANAGER_AUTOMATIC_INSTALL=0 $W $c "$D" '
_HOOK_COMMAND_END_START_PRE = "fi; [ $q = 98 ] && q=1; exit $q"
# The forms above need bash: they begin with `${EPOCHREALTIME//[!0-9]/}`, which a POSIX shell such as dash (the `sh`
# of Debian and Ubuntu, where Claude Code runs a hook command with `sh -c` whatever its `shell` field says) refuses
# with exit 2, and exit 2 blocks the call. They stay recognized so that an update replaces them, but the template no
# longer writes them. The current form is plain POSIX text. What only bash reads (the clock, the date of a record, the
# path of a candidate) stands inside one `eval '...'`, which runs only when the command has found out that its shell is
# bash: it decides once, at its start, from `$BASH_VERSION:$-` (a bash version in the environment of a dash does not
# count, only the option B that bash sets itself) and keeps the result in `$G`. Every other shell takes the clock from
# `date +%s`. The body is a function: bash calls it directly, any other shell runs it in a subshell and maps the result
# (a refused call 42 back to 2 at PreToolUse; a 2 that the shell ended with on its own, an error while the command runs,
# ends with exit 1 and a line on stderr; every other code passes on; at every other event the exit code is 0). So an
# error while the command runs never blocks. A syntax error in the text is found before anything runs and ends with 2
# in every shell; that is why a probe reads every command with `dash -n`. The command starts with this text, holds this
# event's start.py call (_HOOK_COMMAND_START_CALL) and ends with the tail of its event class.
_HOOK_COMMAND_PREFIX_SH = (
    "k() { N=$(date +%s 2>/dev/null)000; }; d() { u=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null); }; ")
_HOOK_COMMAND_END_SH = "else (b); exit 0; fi"
_HOOK_COMMAND_END_SH_PRE = (
    "echo \"[act] the template's checks did not run: the shell could not run the hook command\" >&2; "
    "exit 1; }; exit $q; fi")


def _hook_command_suffix(event: str) -> str:
    """The form before 2.9.1 (still recognized, see is_ours_hook): the invocation ends by handing dispatch.py the path this
    command built into `$D` earlier — `"${CLAUDE_PROJECT_DIR:-.}"` anchored, never a bare relative
    ".act/hooks/dispatch.py" (see .act/bridges/settings.hooks.json). A relative path is read
    against the *hook's own* current directory, which a Bash tool's own lasting `cd` moves for the
    rest of the session — Python then can't find the file and exits 2, which
    Claude Code reads as "block", for every tool call, not just Bash's."""
    return f'$P "$D" {event}'


def _hook_command_suffix_quoted_form(event: str) -> str:
    """The form with a quoted interpreter variable (`"$P" "$D"`), written before `py -3` joined the
    candidates; still recognized by is_ours_hook so update.py's reconcile upgrades it."""
    return f'"$P" "$D" {event}'


# Per event, every extra fixed argument this template's own hooks may pass dispatch.py beyond the
# plain "dispatch.py <event>" call — currently only UserPromptSubmit's dedicated "/act" fast-path
# entry (.act/bridges/settings.hooks.json), a second, synchronous hook for that one event
# next to the plain async one, reaching dispatch.py's own early-exit branch (see its header). Not
# a general "any extra args count" rule on purpose (see is_ours_hook's docstring) — each variant
# is listed here explicitly, same precision as the plain suffix itself.
# SubagentStart carries one more per worker-rules part (.act/hooks/checks/worker_rules.py): the
# commands differ so Claude Code does not merge them as duplicates, and a count change here must
# follow .act/bridges/settings.hooks.json.
WORKER_RULES_PARTS = 12

_HOOK_COMMAND_EXTRA_ARGS: dict[str, tuple[str, ...]] = {
    "UserPromptSubmit": ("--act-check",),
    "SubagentStart": tuple(f"--worker-rules {number}" for number in range(1, WORKER_RULES_PARTS + 1)),
}


def _hook_command_suffixes(event: str) -> list[str]:
    """Every exact tail the older forms of this template's hook commands for `event` end with (the
    forms before 2.9.1, see is_ours_hook), the $D-anchored form with an unquoted interpreter variable
    first, and the same with a quoted one (still produced by a project that has not run update.py since it changed),
    and, for the events with extra fixed arguments, each of those with that argument appended too."""
    bases = [_hook_command_suffix(event), _hook_command_suffix_quoted_form(event)]
    extra_args = _HOOK_COMMAND_EXTRA_ARGS.get(event, ())
    return bases + [f"{base} {extra}" for base in bases for extra in extra_args]


def _hook_command_calls_timeout(event: str) -> list[str]:
    """The text of the dispatch.py call of the 2.9.1 form for `event`, each variant with its fixed extra argument, up
    to the end of the `if` that runs it (`$W` is empty or the timeout program with its limit)."""
    calls = [f'$W $P "$D" {event}']
    calls += [f'$W $P "$D" {event} {extra}' for extra in _HOOK_COMMAND_EXTRA_ARGS.get(event, ())]
    return [f"{call}; q=$?; fi; " for call in calls]


def _is_ours_timeout_form(command: str, event: str) -> bool:
    """The 2.9.1 form (see _HOOK_COMMAND_PREFIX_TIMEOUT) for `event`: it starts with that prefix, holds this event's
    dispatch.py call (with one of its fixed arguments) and ends with the tail of its event class."""
    end = _HOOK_COMMAND_END_TIMEOUT_PRE if event == "PreToolUse" else _HOOK_COMMAND_END_TIMEOUT
    return (command.startswith(_HOOK_COMMAND_PREFIX_TIMEOUT) and command.endswith(end)
            and any(call in command for call in _hook_command_calls_timeout(event)))


def _hook_command_calls_start(event: str) -> list[str]:
    """The text of the start.py call of the current form for `event`, each variant with its fixed extra argument, up to
    the `;` that ends the call."""
    calls = [f'{_HOOK_COMMAND_START_CALL}{event}; q=$?;']
    calls += [f'{_HOOK_COMMAND_START_CALL}{event} {extra}; q=$?;' for extra in _HOOK_COMMAND_EXTRA_ARGS.get(event, ())]
    return calls


def _is_ours_start_form(command: str, event: str) -> bool:
    """The bash-only form with the start file (see _HOOK_COMMAND_START_CALL) for `event`: it starts with the prefix of
    the 2.9.1 form, holds this event's start.py call (with one of its fixed arguments) and ends with the tail of its
    event class. Recognized only so that an update replaces it; the template no longer writes it."""
    end = _HOOK_COMMAND_END_START_PRE if event == "PreToolUse" else _HOOK_COMMAND_END_TIMEOUT
    return (command.startswith(_HOOK_COMMAND_PREFIX_TIMEOUT) and command.endswith(end)
            and any(call in command for call in _hook_command_calls_start(event)))


def _is_ours_sh_form(command: str, event: str) -> bool:
    """The current form (see _HOOK_COMMAND_PREFIX_SH) for `event`: its fixed start, this event's start.py call (with one
    of its fixed arguments) and the fixed end of its event class (PreToolUse reports a shell error, the others exit
    0)."""
    end = _HOOK_COMMAND_END_SH_PRE if event == "PreToolUse" else _HOOK_COMMAND_END_SH
    return (command.startswith(_HOOK_COMMAND_PREFIX_SH) and command.endswith(end)
            and any(call in command for call in _hook_command_calls_start(event)))


def is_ours_hook(hook, event: str) -> bool:
    """True if `hook` (one item of a settings.json hook-entry's own "hooks" list) is exactly this
    template's generated wrapper for `event` — matched by its command text, not by a substring
    of a project's own command: either the current form (_is_ours_sh_form: its fixed start, this event's
    start.py call and its fixed end), the bash-only form with the start file (_is_ours_start_form), the 2.9.1 form
    (_is_ours_timeout_form: the same start, this event's dispatch.py call and its fixed end), or one of the older
    forms: the fixed interpreter-detection prologue this template used, ending in the literal dispatch.py
    invocation for this event (one of _hook_command_suffixes(event) — normally one fixed-argument
    variant each, see that function), optionally followed by "; true" for the events that must
    never block the harness. A project's own hook that merely happens to also invoke dispatch.py
    (e.g. "python3 .act/hooks/dispatch.py PreToolUse --project-flag") does not match any of these
    forms and is correctly left alone — classification is per *hook*, not per entry, so a project
    hook sharing an entry with a template hook (same matcher) keeps its own hook and entry
    untouched."""
    if not isinstance(hook, dict):
        return False
    command = hook.get("command", "")
    if not isinstance(command, str):
        return False
    if (_is_ours_sh_form(command, event) or _is_ours_start_form(command, event)
            or _is_ours_timeout_form(command, event)):
        return True
    if not command.startswith(_HOOK_COMMAND_PREFIX_OLD):
        return False  # the 2.9.0 prologue starts with the old one, so one check covers both
    return any(command.endswith(suffix) or command.endswith(suffix + "; true")
               for suffix in _hook_command_suffixes(event))


def _filter_ours_hooks(entry, event: str) -> tuple[Optional[dict], bool]:
    """Strips every `is_ours_hook` hook out of one settings.json hook-entry's "hooks" list.
    Returns (filtered_entry, removed_any): filtered_entry is `entry` itself, unchanged, when
    nothing was ours to remove; a new dict with the surviving (project-owned) hooks when some
    were; or None when nothing is left, telling the caller to drop the entry entirely. Malformed
    input (not a dict, or "hooks" not a list) is returned as-is, untouched — never raises."""
    if not isinstance(entry, dict):
        return entry, False
    hooks_list = entry.get("hooks")
    if not isinstance(hooks_list, list):
        return entry, False
    kept_hooks = [hook for hook in hooks_list if not is_ours_hook(hook, event)]
    if len(kept_hooks) == len(hooks_list):
        return entry, False
    if not kept_hooks:
        return None, True
    new_entry = dict(entry)
    new_entry["hooks"] = kept_hooks
    return new_entry, True


def merge_hook_event_entries(
    existing_entries: list, bridge_entries: list, event: str,
) -> tuple[list, bool]:
    """Replaces every hook `is_ours_hook` recognizes for `event`, wherever it sits among
    `existing_entries`, with the bridge's current set of entries for that event, inserted at the
    position the first affected entry used to occupy — so a changed matcher/timeout/command is
    updated in place and a hook the bridge no longer defines (e.g. a retired matcher) is dropped
    instead of left behind as a stale duplicate. An entry that loses its only (template) hook is
    dropped; an entry that keeps a surviving project hook stays, at its own position, with just
    that hook. Non-dict entries are left exactly where they are. Returns
    (new_entries, changed) — changed is False when the result is byte-for-byte the input, the
    caller's signal that nothing needs writing (keeps a second run a true no-op)."""
    kept: list = []
    touched_positions: list[int] = []
    for entry in existing_entries:
        filtered, removed_any = _filter_ours_hooks(entry, event)
        if removed_any:
            touched_positions.append(len(kept))
        if filtered is not None:
            kept.append(filtered)
    insert_at = touched_positions[0] if touched_positions else len(kept)
    new_entries = kept[:insert_at] + list(bridge_entries) + kept[insert_at:]
    return new_entries, new_entries != existing_entries


def is_valid_hooks_container(data) -> bool:
    """True if `data` is shaped enough to merge into as a settings.json: a dict whose optional
    "hooks" key, if present, is itself a dict mapping event name -> list of entry dicts. Anything
    else (hooks: null, a list instead of a dict, an entry that is not itself a dict, ...) is a
    shape this template's merge was never meant to repair — the caller
    reports it and leaves the file exactly as it is, rather than half-merging into something that
    was never a valid settings file to begin with."""
    if not isinstance(data, dict):
        return False
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict):
        return False
    for entries in hooks.values():
        if not isinstance(entries, list):
            return False
        for entry in entries:
            if not isinstance(entry, dict):
                return False
    return True


def merge_settings_hooks(current: dict, bridge_data: dict) -> tuple[dict, list[str]]:
    """Merges bridge_data["hooks"] (a parsed .act/bridges/*.json hook bridge, e.g.
    settings.hooks.json) onto `current` (a parsed .claude/settings.json, or {} for a fresh one),
    event by event, via merge_hook_event_entries(). Also merges bridge_data["statusLine"] onto
    `current["statusLine"]` via merge_settings_status_line() — a second,
    unrelated top-level key of the same settings.json, folded into this one function rather than
    given its own call site so init.py's/update.py's existing single call to this function (see
    _merge_settings_hooks) picks it up without either needing to change. A change there is reported
    back the same way a changed hook event is: by the literal string "statusLine" appearing in the
    returned `changed_events` list, even though it is not itself an event name — every caller of
    this function only ever joins that list into a message or checks whether it is empty, never
    matches an entry against a specific event name. Returns
    (new_settings, changed_events) — changed_events is empty when every event's entries and the
    status line already match the bridge, the caller's signal to leave the file on disk untouched.
    Never raises: a malformed `current`/`bridge_data` (not a dict, "hooks" not a dict, an event's
    value not a list, ...) is treated as empty rather than crashing --catch-up; a caller that wants
    to report the shape as invalid instead of silently
    normalizing it checks
    is_valid_hooks_container() first."""
    current = current if isinstance(current, dict) else {}
    bridge_hooks = bridge_data.get("hooks") if isinstance(bridge_data, dict) else None
    bridge_hooks = bridge_hooks if isinstance(bridge_hooks, dict) else {}
    raw_hooks = current.get("hooks")
    hooks = dict(raw_hooks) if isinstance(raw_hooks, dict) else {}
    changed_events: list[str] = []
    for event in sorted(set(bridge_hooks) | set(hooks)):
        bridge_entries = bridge_hooks.get(event)
        bridge_entries = bridge_entries if isinstance(bridge_entries, list) else []
        existing_entries = hooks.get(event)
        existing_entries = existing_entries if isinstance(existing_entries, list) else []
        new_entries, changed = merge_hook_event_entries(existing_entries, bridge_entries, event)
        if changed:
            changed_events.append(event)
        if new_entries:
            hooks[event] = new_entries
        elif event in hooks:
            del hooks[event]
    new_current = dict(current)
    if hooks:
        new_current["hooks"] = hooks
    else:
        new_current.pop("hooks", None)
    new_current, status_line_changed = merge_settings_status_line(new_current, bridge_data)
    if status_line_changed:
        changed_events.append("statusLine")
    return new_current, changed_events


# ---------------------------------------------------------------------------
# .github/hooks/act.json — the template's hooks for a project that uses Copilot and not Claude Code
#
# One generated file, made from the same source as .claude/settings.json's hook entries
# (.act/bridges/settings.hooks.json), by one function that init.py, update.py and doctor.py share.
# Copilot reads every file under .github/hooks/; a project's own hooks go into another file there.
# Written only with `copilot` and without `claude-code` in `tools`: Copilot also reads
# .claude/settings.json, so with both tools the hooks would run twice. A file the owner changed is
# told from an untouched one by the hash the lock's `generated` map records for it.
# ---------------------------------------------------------------------------

COPILOT_HOOKS_FILE = ".github/hooks/act.json"
HOOKS_BRIDGE_NAME = "settings.hooks.json"
CLAUDE_SETTINGS_FILE = ".claude/settings.json"
# The report line for a hooks file that is not written because .claude/settings.json still carries the template's hooks
COPILOT_HOOKS_HELD_BACK = (
    "not written: .claude/settings.json still carries the template's hooks, which Copilot runs as well "
    "\u2014 remove them there, then run update.py --catch-up"
)


def copilot_hooks_wanted(tools: Sequence[str]) -> bool:
    """Whether a project with these `tools` gets COPILOT_HOOKS_FILE: `copilot` in, `claude-code` out."""
    wanted = {normalize_tool(tool) for tool in tools}
    return "copilot" in wanted and "claude-code" not in wanted


# Events of the hook source that Copilot does not have: they stay in .claude/settings.json only.
COPILOT_UNSUPPORTED_EVENTS = frozenset({"PermissionDenied", "StopFailure", "Interrupt"})


def render_copilot_hooks(bridge_data: Any) -> str:
    """The text of COPILOT_HOOKS_FILE from the parsed .act/bridges/settings.hooks.json: `version: 1`, the
    events as the source names them (not COPILOT_UNSUPPORTED_EVENTS), one flat entry per hook with `type`, `bash`
    (the source's `command`, unchanged), `powershell`, `timeoutSec` (the source's `timeout`) and the `matcher` of
    its group. The source's `shell`, `async` (the hook then runs synchronously), `env` and `statusLine` are left
    out. Raises ValueError for a source that does not have the shape the template ships."""
    hooks = bridge_data.get("hooks") if isinstance(bridge_data, dict) else None
    if not isinstance(hooks, dict):
        raise ValueError("no `hooks` object in the hook source")
    events: dict[str, list[dict[str, Any]]] = {}
    for event, groups in hooks.items():
        if event in COPILOT_UNSUPPORTED_EVENTS:
            continue
        if not isinstance(groups, list):
            raise ValueError(f"event '{event}' in the hook source is not a list")
        for group in groups:
            members = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(members, list):
                raise ValueError(f"an entry of event '{event}' in the hook source has no `hooks` list")
            for hook in members:
                if not isinstance(hook, dict) or not isinstance(hook.get("command"), str):
                    raise ValueError(f"a hook of event '{event}' in the hook source has no `command` text")
                entry: dict[str, Any] = {"type": hook.get("type", "command"), "bash": hook["command"]}
                if isinstance(hook.get("powershell"), str):
                    entry["powershell"] = hook["powershell"]
                if "timeout" in hook:
                    entry["timeoutSec"] = hook["timeout"]
                if "matcher" in group:
                    entry["matcher"] = group["matcher"]
                events.setdefault(event, []).append(entry)
    return json.dumps({"version": 1, "hooks": events}, indent=2, ensure_ascii=False) + "\n"


def copilot_hooks_text(root: Path) -> str:
    """The generated text of COPILOT_HOOKS_FILE for the project at `root`, from its own
    .act/bridges/settings.hooks.json. Raises OSError (source unreadable) or ValueError (not valid JSON, or
    not the expected shape)."""
    source = root / ".act" / "bridges" / HOOKS_BRIDGE_NAME
    return render_copilot_hooks(json.loads(source.read_text(encoding="utf-8")))


def claude_settings_carry_hooks(root: Path) -> bool:
    """Whether .claude/settings.json under `root` holds a hook of the template: one whose `command` is a
    command of .act/bridges/settings.hooks.json, or one is_ours_hook() recognizes (an earlier form of it).
    Copilot reads that file as well as COPILOT_HOOKS_FILE, so with both every hook would run twice. A file
    that is missing, is not a JSON object or has no hooks carries none."""
    settings = _read_json(root / CLAUDE_SETTINGS_FILE)
    hooks = settings.get("hooks") if settings else None
    if not isinstance(hooks, dict):
        return False
    source = _read_json(root / ".act" / "bridges" / HOOKS_BRIDGE_NAME) or {}
    source_hooks = source.get("hooks")
    template_commands = {
        hook["command"]
        for groups in (source_hooks.values() if isinstance(source_hooks, dict) else ())
        for group in (groups if isinstance(groups, list) else ()) if isinstance(group, dict)
        for hook in (group.get("hooks") if isinstance(group.get("hooks"), list) else ())
        if isinstance(hook, dict) and isinstance(hook.get("command"), str)
    }
    for event, groups in hooks.items():
        for group in (groups if isinstance(groups, list) else ()):
            for hook in (group.get("hooks") if isinstance(group, dict) and isinstance(group.get("hooks"), list) else ()):
                if is_ours_hook(hook, event) or (isinstance(hook, dict) and hook.get("command") in template_commands):
                    return True
    return False


def generated_file_state(root: Path, rel: str, reference: Optional[str]) -> str:
    """Where the generated file `rel` under `root` stands against `reference` (the text it should have now, or
    None when that cannot be made): "missing" (no file), "current" (it equals `reference`, line endings aside),
    "stale" (it differs, but is still what the lock's `generated` map recorded when it was written, so nobody
    edited it: the template moved on) or "changed" (it differs and has no matching record: the owner's)."""
    path = root / rel
    if not path.is_file():
        return "missing"
    try:
        data = fold_crlf(path.read_bytes())
    except OSError:
        return "changed"
    if reference is not None and data == reference.encode("utf-8"):
        return "current"
    if generated_unchanged(path, read_generated(root).get(rel, "")):
        return "stale"
    return "changed"


def copilot_hooks_state(root: Path, reference: Optional[str]) -> str:
    """Where COPILOT_HOOKS_FILE under `root` stands against `reference` (copilot_hooks_text(), or None
    when it cannot be made): "missing", "current", "stale" or "changed" (generated_file_state)."""
    return generated_file_state(root, COPILOT_HOOKS_FILE, reference)


# ---------------------------------------------------------------------------
# statusLine — Claude Code's persistent status line, one small script
# (.act/hooks/statusline.py) the same bridge (settings.hooks.json) now also carries as a top-level
# "statusLine" key. Unlike a hook, a statusLine entry is a single dict, not a per-event list, so it
# gets its own small "is this still ours" check (_is_ours_status_line()) instead of reusing
# is_ours_hook(): "ours" only ever replaces "ours", a project's own statusLine (any command that
# does not match this exact template-generated one) is never touched, matching every other bridge's
# "the project's own choice always wins" rule.
# ---------------------------------------------------------------------------

def status_line_command(*, old_form: bool = False) -> str:
    """The exact shell command for the template's statusLine bridge entry: the same
    interpreter-detection prologue the hook commands use (_HOOK_COMMAND_PREFIX), invoking
    .act/hooks/statusline.py with no event argument (it takes none, unlike dispatch.py) and no
    trailing "; true" — a statusLine command's stdout is read as the line to show regardless of its
    exit code, but a missing interpreter or file must still resolve to an empty line rather than an
    error banner, hence the same "exit 0 either way" guard as every other generated hook command.
    `old_form=True` gives the text written before `py -3` joined the candidates (quoted `"$c"`,
    `"$P"`), which _is_ours_status_line still recognizes."""
    prefix = _HOOK_COMMAND_PREFIX_OLD if old_form else _HOOK_COMMAND_PREFIX
    probe_word = '"$c"' if old_form else "$c"
    call_word = '"$P"' if old_form else "$P"
    return (
        f'{prefix}; do {probe_word} -c \'import sys; sys.exit(0 if sys.version_info>=(3,9) '
        'else 1)\' >/dev/null 2>&1 && { P="$c"; break; }; done; '
        'D="${CLAUDE_PROJECT_DIR:-.}/.act/hooks/statusline.py"; '
        f'if [ -z "$P" ]; then exit 0; fi; if [ ! -f "$D" ]; then exit 0; fi; {call_word} "$D"'
    )


def _is_ours_status_line(entry) -> bool:
    """True if `entry` (current["statusLine"]) is exactly this template's own generated entry —
    matched the same way is_ours_hook() matches a hook: by exact command text, not merely by also
    invoking statusline.py somehow. A project's own statusLine that happens to differ in any way
    (a wrapped call, extra flags, a completely different script) is correctly left alone."""
    if not isinstance(entry, dict):
        return False
    return entry.get("type") == "command" and entry.get("command") in (
        status_line_command(), status_line_command(old_form=True))


def _user_wide_status_line_path() -> Path:
    """Claude Code's own user-wide settings file, via Path.home() so a redirected HOME/USERPROFILE
    (a test, a probe) is honored the same way the rest of this module resolves a user-level path —
    never hard-coded to one platform's profile layout."""
    return Path.home() / ".claude" / "settings.json"


def _user_wide_status_line() -> Optional[dict]:
    """The "statusLine" entry from the user-wide settings file, or None. Read-only, best-effort: a
    missing file, one that isn't valid JSON, or a "statusLine" that isn't a dict all just mean
    "nothing to report" here — this check exists only to notice a person's own choice, never to
    validate or touch that file."""
    try:
        data = json.loads(_user_wide_status_line_path().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    status = data.get("statusLine") if isinstance(data, dict) else None
    return status if isinstance(status, dict) else None


def merge_settings_status_line(current: dict, bridge_data: dict) -> tuple[dict, bool]:
    """Merges bridge_data["statusLine"] onto current["statusLine"]: added when the project has none
    yet, replaced when the project's current one is still exactly this template's own previously
    generated entry (_is_ours_status_line()) — so a project that has since set its own statusLine
    keeps it untouched forever, the same "a project's own choice, once set, always wins" rule every
    other bridge here follows (merge_settings_env, is_ours_hook). Before adding or replacing, also
    checks the user-wide settings file (_user_wide_status_line(), read-only): a person who already
    set a status line for themselves, once, for every project, is not silently shadowed by one this
    project's own settings.json would otherwise gain — the project is left with none, and the
    reason goes to stderr in one line (`.act/skeleton/config.md` says how to turn either off).
    Returns (new_current, changed); changed is False and new_current is `current` itself, unchanged,
    when there is nothing to add/replace — the caller's signal that the file needs no write for this
    part either. Never raises: a malformed `current`/`bridge_data` (not a dict, "statusLine" not a
    dict) is treated as empty/absent, same convention as merge_settings_hooks/merge_settings_env."""
    current = current if isinstance(current, dict) else {}
    bridge_status = bridge_data.get("statusLine") if isinstance(bridge_data, dict) else None
    if not isinstance(bridge_status, dict):
        return current, False
    existing = current.get("statusLine")
    if existing is not None and not _is_ours_status_line(existing):
        return current, False  # the project's own statusLine always wins, never overwritten
    if isinstance(existing, dict) and "refreshInterval" in existing:
        # the template's own entry, with a refresh interval the project chose: that value stays
        bridge_status = {**bridge_status, "refreshInterval": existing["refreshInterval"]}
    if existing == bridge_status:
        return current, False
    if _user_wide_status_line() is not None:
        print(
            f"actlib: a user-wide statusLine is already set ({_user_wide_status_line_path()}) — "
            "this project keeps none of its own (docs/ai/config.md tells you how to turn either off)",
            file=sys.stderr,
        )
        return current, False
    new_current = dict(current)
    new_current["statusLine"] = bridge_status
    return new_current, True


def merge_settings_env(current: dict, bridge_data: dict) -> tuple[dict, bool]:
    """Merges bridge_data["env"] (e.g. settings.hooks.json's top-level "env" key —
    CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1: without it a Bash tool's own `cd` survives
    across tool calls, breaking the hooks' file lookup by relative path; PYTHON_BASIC_REPL=1: on
    Windows, Python 3.13+ reads an empty heredoc (`python - <<'EOF'` with nothing in it) as a
    console, starts its new REPL, finds no console handle and writes the same traceback endlessly
    until the Bash tool's timeout) onto `current["env"]`.
    Additive only — adds a key `current` does not already have, never overwrites or removes a key
    the project set itself, even to a different value. Returns (new_current, changed); `changed`
    is False and `new_current` is `current` itself, unchanged, when there is nothing to add — the
    caller's signal that the file needs no write for this part either. Never raises: a malformed
    `current`/`bridge_data` is treated as empty, same convention as merge_settings_hooks."""
    current = current if isinstance(current, dict) else {}
    bridge_env = bridge_data.get("env") if isinstance(bridge_data, dict) else None
    bridge_env = bridge_env if isinstance(bridge_env, dict) else {}
    raw_env = current.get("env")
    env = raw_env if isinstance(raw_env, dict) else {}
    missing = {key: value for key, value in bridge_env.items() if key not in env}
    if not missing:
        return current, False
    new_env = dict(env)
    new_env.update(missing)
    new_current = dict(current)
    new_current["env"] = new_env
    return new_current, True


def merge_settings_permissions(current: dict, bridge_data: dict) -> tuple[dict, list[str]]:
    """Merges bridge_data["permissions"]["allow"] (the narrow permissions the template's own scripts
    need, e.g. the test-server script's stop/list/tidy) onto `current["permissions"]["allow"]`.
    Add-only: an entry `current` already holds is not added again, the project's own entries and their
    order stay, new ones are appended in bridge order, nothing is removed, and `deny`, `ask` and every
    other key under "permissions" are untouched. Returns (new_current, added_entries); added_entries
    is empty and new_current is `current` itself when there is nothing to add — the caller's signal
    that the file needs no write for this part. Never raises: a malformed `current`/`bridge_data`
    (not a dict, "permissions" or "allow" not the expected type) is treated as empty, except that a
    project's malformed "permissions"/"allow" is left as it is and nothing is added to it."""
    current = current if isinstance(current, dict) else {}
    bridge_perms = bridge_data.get("permissions") if isinstance(bridge_data, dict) else None
    bridge_allow = bridge_perms.get("allow") if isinstance(bridge_perms, dict) else None
    bridge_allow = [e for e in bridge_allow if isinstance(e, str)] if isinstance(bridge_allow, list) else []
    if not bridge_allow:
        return current, []
    raw_perms = current.get("permissions")
    if raw_perms is not None and not isinstance(raw_perms, dict):
        return current, []
    perms = raw_perms if isinstance(raw_perms, dict) else {}
    raw_allow = perms.get("allow")
    if raw_allow is not None and not isinstance(raw_allow, list):
        return current, []
    allow = list(raw_allow) if isinstance(raw_allow, list) else []
    added: list[str] = []
    for entry in bridge_allow:
        if entry not in allow and entry not in added:
            added.append(entry)
    if not added:
        return current, []
    new_perms = dict(perms)
    new_perms["allow"] = allow + added
    new_current = dict(current)
    new_current["permissions"] = new_perms
    return new_current, added


# The Claude Code setting that drops the Artifact tool from the session's tool list, and the
# .act-lock.json key under which the entries this mechanism set itself are booked.
ARTIFACT_SETTING = "enableArtifact"
SETTINGS_BOOKED_KEY = "settings_applied"


def artifacts_mode(config: dict[str, str]) -> str:
    """The `artifacts` row of docs/ai/config.md: "on" (leave the setting alone) or "off". A missing
    row or any other value counts as "off", the default."""
    return "on" if config.get("artifacts", "").strip().lower() == "on" else "off"


def merge_settings_artifact(
    root: Path, current: dict, mode: str, *, once: bool = False, plan: bool = False,
) -> tuple[dict, bool, list[str], Optional[dict]]:
    """Applies the `artifacts` config value to a project's .claude/settings.json content `current`.
    "off": sets `enableArtifact: false` when the key is missing and returns that entry as booked, so
    the mechanism can tell its own entry from the project's. "on" means "leave alone", not "switch
    on": it removes only a booked entry, and with nothing booked changes nothing. A value the
    project set itself is never overwritten; one that contradicts "off" (anything but false) is
    reported instead, with `once` only the first time that state is seen (remembered in
    .act-local/cache.json -- the only thing this function writes, and only with `once`). `plan`
    words the notes as "would ...".
    Returns (new_current, changed, notes, booking). `booking` is None when the lock needs no change,
    else the new content of .act-lock.json § settings_applied (possibly empty). It is never written
    here: the caller writes settings.json first and only then calls write_settings_booking, so a
    failed write leaves no booking behind. `new_current` is `current` itself when the settings file
    needs no write. Nothing is done when the lock exists but is unreadable (booking would overwrite
    it) or `current` is not a dict. Never raises for those."""
    if not isinstance(current, dict):
        return current, False, [], None
    lock_path = root / ".act-lock.json"
    lock = _read_json(lock_path)
    if lock is None and lock_path.is_file():
        return current, False, [], None
    booked = lock.get(SETTINGS_BOOKED_KEY) if isinstance(lock, dict) else None
    booked = dict(booked) if isinstance(booked, dict) else {}
    is_booked = ARTIFACT_SETTING in booked
    present = ARTIFACT_SETTING in current
    notes: list[str] = []
    new_current, changed = current, False
    booking: Optional[dict] = None
    conflict = ""
    if mode == "off":
        if not present:
            new_current = dict(current)
            new_current[ARTIFACT_SETTING] = False
            changed = True
            booked[ARTIFACT_SETTING] = False
            booking = booked
            notes.append(f"Artifact tool {'would be ' if plan else ''}switched off (template default) — set "
                         "`artifacts: on` in docs/ai/config.md to keep it; takes effect from the next session")
        elif current[ARTIFACT_SETTING] is not False:
            conflict = repr(current[ARTIFACT_SETTING])
    elif is_booked:
        booked.pop(ARTIFACT_SETTING, None)
        booking = booked
        if present and current[ARTIFACT_SETTING] is False:
            new_current = {k: v for k, v in current.items() if k != ARTIFACT_SETTING}
            changed = True
            notes.append("Artifact tool no longer switched off by the template (`artifacts: on`) — "
                         "takes effect from the next session")
    cache_path = root / ".act-local" / "cache.json"
    if conflict:
        text = (f"[act] note: .claude/settings.json has {ARTIFACT_SETTING}: {conflict}, which contradicts "
                "`artifacts: off` in docs/ai/config.md — the project's value is kept; set "
                "`artifacts: on` there to match, or remove the line")
        if once:
            cache = _read_json(cache_path) or {}
            if cache.get("artifact_conflict_hint") != conflict:
                _write_json_merged(cache_path, {"artifact_conflict_hint": conflict}, local_root=root)
                notes.append(text)
        else:
            notes.append(text)
    elif once and (_read_json(cache_path) or {}).get("artifact_conflict_hint"):
        _write_json_merged(cache_path, {"artifact_conflict_hint": ""}, local_root=root)
    return new_current, changed, notes, booking


def write_settings_booking(root: Path, booking: Optional[dict]) -> None:
    """Writes the `booking` merge_settings_artifact returned into .act-lock.json § settings_applied;
    an empty one removes the key. None, an unreadable lock, or an empty booking with no lock file
    do nothing."""
    if booking is None:
        return
    lock_path = root / ".act-lock.json"
    lock = _read_json(lock_path)
    if lock is None:
        if lock_path.is_file() or not booking:
            return
        lock = {}
    new_lock = dict(lock)
    if booking:
        new_lock[SETTINGS_BOOKED_KEY] = booking
    else:
        new_lock.pop(SETTINGS_BOOKED_KEY, None)
    if new_lock != lock or not lock_path.is_file():
        write_text_lf(lock_path, json.dumps(new_lock, indent=2, ensure_ascii=False) + "\n")


# Earlier wordings of a template block line that a project from before line-state tracking
# (.act-lock.json § bridges_applied) may still carry unchanged. Such a project has no record of what the
# template wrote, so only a line matching one of these verbatim counts as the template's own and
# is replaced by the current wording; any other line for the same pattern is the project's.
PREVIOUS_BLOCK_LINES: tuple[str, ...] = (
    "/CLAUDE.md merge=ours",
    "/AGENTS.md merge=ours",
    "/docs/ai/rules.md merge=ours",
    "/docs/ai/rules.md merge=ours text eol=lf",
    "/docs/ai/local/rules.md merge=ours",
)


def _classify_block_lines(
    existing_text: str, block_text: str, applied_lines: Optional[list[str]],
) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """Shared by merge_text_block() and text_block_conflicts(). Candidates are the block's lines
    not yet accounted for: if `applied_lines` is given (this file's .act-lock.json §
    bridges_applied[<name>] from the last time this bridge was applied), only lines new *since*
    that recorded state — so a line the project has since deliberately deleted is never silently
    reinstated, only what the template genuinely added since then. Without a recorded state (an
    old project, from before this tracking existed) this falls back to "add whatever is missing
    from the file", same as before. Of the candidates, one already present
    verbatim needs nothing; one conflicting with the project's own line — a gitignore `!pattern`
    negation, or, for a multi-token line such as a .gitattributes entry, a different existing line
    for the same leading pattern — is never applied, only reported back as a conflict, unless that
    existing line is one the template itself set earlier (it is in `applied_lines`, or, with no
    recorded state, it is one of PREVIOUS_BLOCK_LINES): then it is returned as a replacement
    (old line, new line) and the new wording takes its place. Comment and
    blank lines travel with the pattern line that follows them: they are added only together with
    it, so a reworded comment alone never leaves an orphan line at the end of a project's file."""
    existing_lines = existing_text.splitlines()
    existing_set = set(existing_lines)
    block_lines = block_text.splitlines()
    if applied_lines is None:
        candidates = [line for line in block_lines if line not in existing_set]
    else:
        applied_set = set(applied_lines)
        candidates = [line for line in block_lines if line not in applied_set]

    to_add: list[str] = []
    conflicts: list[str] = []
    replacements: list[tuple[str, str]] = []
    pending_notes: list[str] = []  # comment/blank candidates waiting for the pattern line they describe
    candidate_set = set(candidates)
    for line in block_lines:  # in block order, so a note belongs to the next pattern line below it
        is_note = not line.strip() or line.lstrip().startswith("#")
        if line not in candidate_set or line in existing_set:
            if not is_note:
                pending_notes = []  # the notes above described a line that needs nothing
            continue
        if is_note:
            pending_notes.append(line)
            continue
        if ("!" + line) in existing_set:
            conflicts.append(line)
            pending_notes = []
            continue
        tokens = line.split()
        if len(tokens) > 1:
            pattern = tokens[0]
            conflicting = next(
                (existing for existing in existing_lines
                 if existing != line and not existing.lstrip().startswith("#")
                 and existing.split()[:1] == [pattern]),
                None,
            )
            if conflicting is not None:
                template_set = set(applied_lines) if applied_lines is not None else set(PREVIOUS_BLOCK_LINES)
                if conflicting in template_set:
                    replacements.append((conflicting, line))
                else:
                    conflicts.append(line)
                pending_notes = []
                continue
        to_add.extend(pending_notes)
        pending_notes = []
        to_add.append(line)
    return to_add, conflicts, replacements


def merge_text_block(
    existing_text: str, block_text: str, applied_lines: Optional[list[str]] = None,
) -> tuple[str, list[str]]:
    """Appends whatever lines of `block_text` still need adding (see _classify_block_lines) to
    `existing_text`, as a single appended chunk in the block's own order — not the whole block
    wholesale, so a project that only has an older subset of it gets just the missing lines.
    Lines of the template's own earlier wording are replaced in place and listed in added_lines too.
    Returns (new_text, added_lines); added_lines is empty when nothing needed to change, the
    caller's signal to leave the file untouched. A single blank line separates the appended chunk
    from existing content; an empty `existing_text` gets the chunk verbatim. A candidate that
    conflicts with the project's own line (see _classify_block_lines) is silently left out of both
    — never applied, and not "added" — callers that want to report it use
    text_block_conflicts()."""
    to_add, _conflicts, replacements = _classify_block_lines(existing_text, block_text, applied_lines)
    if replacements:
        swap = dict(replacements)
        done: set[str] = set()
        kept: list[str] = []
        for line in existing_text.splitlines():
            if line in swap:
                if line not in done:  # in place of the first occurrence; a repeated old line is dropped
                    kept.append(swap[line])
                    done.add(line)
                continue
            kept.append(line)
        existing_text = "\n".join(kept) + ("\n" if existing_text.endswith("\n") else "")
    replaced = [new for _old, new in replacements]
    if not to_add:
        return existing_text, replaced
    added_text = "\n".join(to_add) + ("\n" if block_text.endswith("\n") else "")
    if not existing_text:
        new_text = added_text
    elif existing_text.endswith("\n"):
        new_text = existing_text + "\n" + added_text
    else:
        new_text = existing_text + "\n\n" + added_text
    return new_text, replaced + to_add


def text_block_conflicts(
    existing_text: str, block_text: str, applied_lines: Optional[list[str]] = None,
) -> list[str]:
    """The subset of merge_text_block()'s candidate lines that were *not* applied because the
    project already carries a conflicting line for the same pattern — for
    a caller that wants to name them in its summary instead of silently leaving them out."""
    _to_add, conflicts, _replacements = _classify_block_lines(existing_text, block_text, applied_lines)
    return conflicts


# ---------------------------------------------------------------------------
# Tool identifiers — canonical id vs. accepted variant spellings for one `docs/ai/config.md` §
# Project `tools` entry. Canonical is the short form init.py itself writes there and gates
# SKILL_TARGET_DIRS with ("codex"/"copilot"/"gemini"/"cursor"/"claude-code"/"aider"/"cline"/
# "ollama") — the same set adopt_config.TOOL_MAP maps onto. .act/tiers.json historically used the
# CLI-flavoured "codex-cli"/"copilot-cli"/"gemini-cli" for the same three tools; a project's
# `tools` value written in that spelling silently matched no SKILL_TARGET_DIRS gate at all, so no
# .agents/skills/ was ever created for it. Callers normalize through this table instead
# of comparing raw strings; an id not listed here (including every already-canonical one) is
# returned unchanged by normalize_tool() — the caller's own job to flag as unknown against
# KNOWN_TOOLS, see doctor.py's check_unknown_tools().
# ---------------------------------------------------------------------------

KNOWN_TOOLS = frozenset({
    "claude-code", "codex", "copilot", "gemini", "cursor", "aider", "cline", "ollama",
})

TOOL_ALIASES: dict[str, str] = {
    "codex-cli": "codex",
    "copilot-cli": "copilot",
    "gemini-cli": "gemini",
    # Grok Build (formerly Cursor): the tool key stays `cursor`, the new name is accepted as an alias.
    "grok": "cursor",
    "grok-build": "cursor",
}


def normalize_tool(name: str) -> str:
    """Canonical tool id for one `tools` entry: strips/lowercases `name`, then maps it through
    TOOL_ALIASES if it is a known variant spelling. Returns the stripped/lowercased id unchanged
    when it is not in TOOL_ALIASES — already-canonical ids and genuinely unknown ones alike."""
    key = name.strip().lower()
    return TOOL_ALIASES.get(key, key)


# ---------------------------------------------------------------------------
# Misc helpers
# ---------------------------------------------------------------------------

_HEADER_FIELD_RE = re.compile(r"^[A-Za-z][A-Za-z-]*:\s")


FRONTMATTER_DELIMITER = "---"


def split_header(text: str) -> tuple[str, str]:
    """Split `text` into (head, body) with head + body == text exactly. The head is the file's
    header with its line endings (and a leading UTF-8 BOM), the body everything after it, blank
    separator line included. Two forms are read alike: the plain form (a leading run of "key:
    value" lines, ended by a blank line or the first line that is not a field, typically the
    Markdown heading) and frontmatter (a `---` line as the very first line, field lines, the first
    following `---` line closing it, which is part of the head too). Frontmatter counts only when
    every line between the two delimiters is a field line or blank; otherwise the file has no
    header at all. A `---` further down, such as a reply block in an inbox entry's body followed
    by `status: done`, is never a header, so a value can't be spoofed from there."""
    start = 1 if text.startswith("\ufeff") else 0  # a hand-saved UTF-8 BOM is not content
    lines = text[start:].split("\n")
    count = 0
    if lines[0].rstrip() == FRONTMATTER_DELIMITER:
        for index in range(1, len(lines)):
            line = lines[index]
            if line.rstrip() == FRONTMATTER_DELIMITER:
                count = index + 1
                break
            if line.strip() and not _HEADER_FIELD_RE.match(line.rstrip("\r")):
                break
    else:
        while count < len(lines) and lines[count].strip() and _HEADER_FIELD_RE.match(lines[count].rstrip("\r")):
            count += 1
    head_length = start + sum(len(line) + 1 for line in lines[:count])
    return text[:head_length], text[head_length:]


def frontmatter_lines(text: str) -> Optional[list[str]]:
    """The lines between the opening `---` (the first line; a leading BOM is ignored) and the next
    `---` line, without either; None when the text has no frontmatter or the block never closes."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != FRONTMATTER_DELIMITER:
        return None
    for index in range(1, len(lines)):
        if lines[index].strip() == FRONTMATTER_DELIMITER:
            return lines[1:index]
    return None


def is_frontmatter(head: str) -> bool:
    """True if `head`, as split_header() returned it, is a frontmatter block (opens with `---`)."""
    return head.removeprefix("\ufeff").startswith(FRONTMATTER_DELIMITER)


def header_block(text: str) -> str:
    """The file's header fields as "key: value" lines (e.g. "id:", "status:", "for:", "created:"),
    joined by "\\n", without any frontmatter delimiters; split_header() says which two forms are
    read and what ends a header. Every place that reads such a field searches this substring,
    never the whole file, so a value can never be spoofed by an example, a fenced code block, or
    another file's header merely quoted in a journal entry (`entries.py`, `board.py`)."""
    head = split_header(text)[0]
    lines = [line.rstrip("\r") for line in head.removeprefix("\ufeff").split("\n")]
    return "\n".join(line for line in lines if _HEADER_FIELD_RE.match(line))


def writes_frontmatter(kind: str) -> bool:
    """True if an entry of this kind is written with its header as frontmatter: every kind
    entries.py writes (INBOX_KINDS and the `inbox` alias, task, backlog, ledger). The one place
    that decides it. Every writer asks here, every reader accepts both forms regardless."""
    return kind in INBOX_KINDS or kind in ("inbox", "task", "backlog", "ledger")


def format_header(fields: list[str], frontmatter: bool) -> str:
    """Render header `fields` (each a "key: value" line) as text ending in a newline: between
    `---` lines when `frontmatter`, else as the plain run of lines. The caller adds the blank
    separator line and the heading."""
    lines = [FRONTMATTER_DELIMITER, *fields, FRONTMATTER_DELIMITER] if frontmatter else list(fields)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Entry ids in single files and in archive collections
# ---------------------------------------------------------------------------
# An archived entry is one file with an `id:` header field; after `entries.py compact` many archived
# entries share one collection file per kind and month. Every reader that needs "which ids exist
# here" (entries.py, doctor.py, a language server) calls entry_ids() instead of reading the header
# itself, so a collection can never hide an id from the scan.

COLLECTION_MARK = "<!-- act:archive-collection -->"  # first line of a collection file
_ID_PARTS_RE = re.compile(r"^([A-Za-z]+)0*(\d+)([A-Za-z]?)$")
_HEADER_ID_RE = re.compile(r"(?im)^id:\s*([A-Za-z]+\d+[a-z]?)\s*$")
_SECTION_ANCHOR_RE = re.compile(r'^<a id="([^"\n]+)"></a>\s*$')
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*$")
FenceState = Optional[tuple[str, int]]  # (fence character, fence length) while inside a fenced code block


def fence_step(state: FenceState, line: str) -> FenceState:
    """The fence state after `line`, as CommonMark has it: a run of 3+ backticks or tildes opens a block
    (a backtick fence may not carry a backtick in its info string), and only a run of the same character
    at least as long, with nothing after it, closes it. A shorter or other run inside is plain text."""
    line = line.rstrip("\r")
    if state is None:
        opened = _FENCE_OPEN_RE.match(line)
        if opened and not (opened.group(1)[0] == "`" and "`" in opened.group(2)):
            return (opened.group(1)[0], len(opened.group(1)))
        return None
    closed = _FENCE_CLOSE_RE.match(line)
    if closed and closed.group(1)[0] == state[0] and len(closed.group(1)) >= state[1]:
        return None
    return state


def fence_closer(state: FenceState) -> str:
    """The line that closes the open fence `state` (an empty string if none is open)."""
    return state[0] * state[1] if state else ""


def canonical_id(raw: str) -> str:
    """An id with its number normalised, so "X012" and "X12" compare equal and a sub-letter is
    lower case ("X55A" -> "X55a"). Anything that is not letters + digits comes back upper-cased."""
    match = _ID_PARTS_RE.match(raw.strip())
    if not match:
        return raw.strip().upper()
    letters, digits, sub = match.groups()
    return f"{letters.upper()}{int(digits)}{sub.lower()}"


def is_collection(text: str) -> bool:
    """True if `text` is an archive collection file (it opens with COLLECTION_MARK)."""
    return text.removeprefix("﻿").startswith(COLLECTION_MARK)


def collection_sections(text: str) -> list[tuple[str, int]]:
    """(canonical id, 1-based line of the anchor) for every entry section of a collection: a line
    `<a id="<id>"></a>` directly followed by a heading `## <id> — <title>` naming the same id. A pair
    inside a fenced code block is an example and does not count (`entries.py` closes a fence an entry
    left open before it writes the next section, so an unclosed fence never hides a later section); a
    section without an id (its anchor is not an id) is not listed."""
    lines = text.removeprefix("﻿").split("\n")
    found: list[tuple[str, int]] = []
    fence: FenceState = None
    for index, line in enumerate(lines):
        line = line.rstrip("\r")
        anchor = _SECTION_ANCHOR_RE.match(line)
        if fence is None and anchor and _ID_PARTS_RE.match(anchor.group(1)) and index + 1 < len(lines):
            heading = lines[index + 1].rstrip("\r")
            if heading == f"## {anchor.group(1)}" or heading.startswith(f"## {anchor.group(1)} — "):
                found.append((canonical_id(anchor.group(1)), index + 1))
                continue
        fence = fence_step(fence, line)
    return found


def entry_ids(text: str) -> list[str]:
    """The canonical ids an entry file carries: its `id:` header field for a single entry (zero or
    one), every section id for an archive collection. Only the header block is read for a single
    entry, never the body, so a quoted header cannot spoof an id."""
    if is_collection(text):
        return [entry_id for entry_id, _line in collection_sections(text)]
    match = _HEADER_ID_RE.search(header_block(text))
    return [canonical_id(match.group(1))] if match else []


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 digest of the file at `path`, read in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def overwrite_text(path: Path, text: str, newline: Optional[str] = None) -> None:
    """Write `text` to `path` as UTF-8, creating the parent folder and replacing any existing content.
    On Windows `open(path, "w")` truncates through CREATE_ALWAYS, which the system refuses for a file
    carrying the Hidden attribute (PermissionError 13) — editors and older tools often set it on
    dotfiles such as `.gitignore`. An existing file is therefore opened with "r+" and cut with
    `truncate()`, which also keeps its attributes. `newline` is passed to `open()` as is."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "r+" if sys.platform == "win32" and path.is_file() else "w"
    try:
        with open(path, mode, encoding="utf-8", newline=newline) as handle:
            handle.write(text)
            if mode == "r+":
                handle.truncate()
    except PermissionError as exc:
        if sys.platform == "win32":
            raise PermissionError(
                exc.errno, f"{exc.strerror}: {path} — if the file is read-only or hidden, clear the "
                f"attribute first with: attrib -R -H \"{path}\"") from exc
        raise


def write_text_atomic(path: Path, text: str) -> None:
    """Write `text` to `path` as UTF-8 with `\\n` line endings in one step: into a temporary file in the
    same folder, then replace_file() over the target, so a crash or a second writer leaves the old or
    the new content, never a cut-off one. The temporary file is removed again if the write fails."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        replace_file(temp, path)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def write_text_lf(path: Path, text: str) -> None:
    """Write `text` to `path` as UTF-8 with `\\n` line endings regardless of platform default.
    Every generated bridge and scaffold/docs file must come out the same way the template's
    `.gitattributes` block (`text eol=lf` on the bridges and the per-person board) checks the
    very same file out as — otherwise the "unchanged since
    generated" hash comparison in the lock's `generated` map flips on nothing but the checkout's own
    line endings. `open()`'s own `newline` parameter has always accepted this value, unlike
    `Path.write_text(..., newline=...)` (Python 3.10+), which this project's floor (3.9) lacks."""
    overwrite_text(path, text, newline="\n")


def fold_crlf(data: bytes) -> bytes:
    """`data` with CRLF folded to LF, unless it holds a NUL byte (binary)."""
    return data if b"\x00" in data else data.replace(b"\r\n", b"\n")


def lock_hash(data: bytes) -> str:
    """The hash recorded in the lock for a copy written from `data`: over the LF form, so the value
    reads the same whether a checkout later holds the copy with CRLF or LF."""
    return hashlib.sha256(fold_crlf(data)).hexdigest()


def matches_lock_hash(current: bytes, recorded: Optional[str]) -> bool:
    """True if the copy `current` is the one the lock recorded: raw or folded bytes against a recorded
    hash over raw or folded bytes. A lock written before the hash was folded holds the CRLF form when
    the copy was written with core.autocrlf=true, so the copy's CRLF expansion counts too."""
    if not recorded:
        return False
    folded = fold_crlf(current)
    candidates = {hashlib.sha256(current).hexdigest(), hashlib.sha256(folded).hexdigest()}
    if b"\x00" not in current:
        candidates.add(hashlib.sha256(folded.replace(b"\n", b"\r\n")).hexdigest())
    return recorded in candidates


MIN_GIT_VERSION = (2, 25)  # git add/commit --pathspec-from-file


def git_version() -> Optional[tuple[int, ...]]:
    """The installed git's version as a tuple of ints (e.g. (2, 56, 0)), or None if it cannot be read."""
    try:
        out = subprocess.run(["git", "--version"], capture_output=True, text=True, encoding="utf-8",
                             errors="replace").stdout
    except OSError:
        return None
    found = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", out)
    return tuple(int(part) for part in found.groups() if part is not None) if found else None


def git_version_problem() -> Optional[str]:
    """A message when git is missing or older than MIN_GIT_VERSION (it names the version found), else None."""
    version = git_version()
    need = ".".join(str(n) for n in MIN_GIT_VERSION)
    if version is None:
        return f"git not found or its version unreadable; Git {need} or newer is required"
    if version[:2] < MIN_GIT_VERSION:
        return f"Git {need} or newer is required (--pathspec-from-file), found {'.'.join(str(n) for n in version)}"
    return None


def git_pathspec_stdin(args: list[str], rels: list[str], cwd: Path, check: bool = True) -> "subprocess.CompletedProcess[str]":
    """Run `git <args> --pathspec-from-file=- --pathspec-file-nul` with `rels` on stdin, so the path
    list never meets the command-line length limit (Windows: about 32,000 characters). Needs Git 2.25
    or newer (`add`, `commit`). An empty list is refused: git would read it as "no pathspec" and act
    on the whole index."""
    if not rels:
        raise ValueError(f"git {' '.join(args)}: empty path list, refusing to act on the whole index")
    full = [*args, "--pathspec-from-file=-", "--pathspec-file-nul"]
    result = subprocess.run(
        ["git", *full], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
        errors="surrogateescape",  # a path in a legacy encoding travels back to git byte for byte; "replace" would turn it into a "?" wildcard
        input="".join(f"{rel}\0" for rel in rels),
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(full)} failed: {result.stderr.strip()}")
    return result


def normalized_sha256(path: Path) -> str:
    """SHA-256 of `path` with CRLF folded to LF first — unless it holds a NUL byte (binary) — the
    same folding manifest.py's content_hash() applies to every file under .act/. A generated
    bridge or scaffold file checked out or written with CRLF must hash the same as its LF
    counterpart, so a comparison against this hash never flips on line endings alone."""
    data = path.read_bytes()
    if b"\x00" not in data:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def generated_hash_of(data: bytes) -> str:
    """What generated_hash() gives for a file that holds exactly `data` (a preview of the hash of a file not yet
    written)."""
    if b"\x00" not in data:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def generated_hash(path: Path) -> str:
    """The hash to record in the lock's "generated" map (write_generated()) right after (re)writing a
    generated file: normalized_sha256(), so the recorded value reads the same back regardless of
    which platform generated it."""
    return normalized_sha256(path)


def generated_unchanged(path: Path, recorded_hash: str) -> bool:
    """True if `path` still matches what the lock's "generated" map recorded for it
    at generation time. Compared with line endings normalized first (normalized_sha256()), so a
    checkout's line endings alone never make an untouched generated file look "changed locally". A
    cache entry from before this fix recorded the raw-byte hash
    (sha256_file()) — that
    still counts as unchanged too, so an existing project's cache does not spuriously flag every
    bridge as edited the first time it runs against this fix. Also covers the CRLF variant of that
    same old raw-byte form: a session start once wrote the file with CRLF and recorded its raw
    hash, git later checked the file out as LF — the file's normalized bytes re-expanded to CRLF
    still hash to the same recorded value. A caller that gets True back from one of these old-form
    matches should re-record generated_hash(path) so the cache moves to the normalized form."""
    if not recorded_hash or not path.is_file():
        return False
    normalized = normalized_sha256(path)
    if normalized == recorded_hash:
        return True
    if sha256_file(path) == recorded_hash:
        return True
    data = path.read_bytes()
    if b"\x00" not in data:
        crlf_data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        if hashlib.sha256(crlf_data).hexdigest() == recorded_hash:
            return True
    return False


def is_interactive() -> bool:
    """True if this run should be treated as interactive: stdin is a real terminal and the caller
    did not pass --non-interactive."""
    if "--non-interactive" in sys.argv:
        return False
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# IDE exclusions: keep .act-local/ out of the editors' indexes
# ---------------------------------------------------------------------------

_IML_CONTENT_RE = re.compile(r'<content\b[^>]*?\burl=(["\'])file://\$MODULE_DIR\$\1[^>]*?(/?)>')
_IML_EXCLUDE_LINE = '<excludeFolder url="file://$MODULE_DIR$/.act-local" />'
_IML_EXCLUDE_RE = re.compile(
    r'<excludeFolder\b[^>]*\burl=(["\'])file://\$(?:MODULE|PROJECT)_DIR\$/\.act-local/?\1')
_VSCODE_EXCLUDE_GLOB = "**/.act-local/**"
_VSCODE_LINE = '"files.watcherExclude": {"**/.act-local/**": true}'


def _exclude_in_iml(path: Path, plan: bool) -> tuple[str, bool]:
    """Adds the .act-local exclude to the root content entry of one JetBrains module file, as a text
    edit that leaves every other byte alone. Returns (message, changed)."""
    name = f".idea/{path.name}"
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return f"{name}: not readable as UTF-8, skipped", False
    match = _IML_CONTENT_RE.search(text)
    if match is None:
        return f"{name}: no content entry for the project root, skipped", False
    eol = "\r\n" if "\r\n" in text else "\n"
    line_start = text.rfind("\n", 0, match.start()) + 1
    tag_indent = text[line_start:match.start()]
    if tag_indent.strip():
        return f"{name}: unusual layout of the content entry, skipped", False
    if match.group(2):  # self-closing: <content url="..." />
        if plan:
            return f"{name}: would add the .act-local exclude", False
        head = re.sub(r"\s*/>$", ">", match.group(0))
        child_indent = tag_indent + "  "
        new_block = f"{head}{eol}{child_indent}{_IML_EXCLUDE_LINE}{eol}{tag_indent}</content>"
        new_text = text[:match.start()] + new_block + text[match.end():]
    else:
        close = text.find("</content>", match.end())
        if close < 0:
            return f"{name}: content entry is not closed, skipped", False
        body = text[match.end():close]
        if _IML_EXCLUDE_RE.search(body):
            return f"{name}: .act-local already excluded", False
        close_start = text.rfind("\n", 0, close) + 1
        if text[close_start:close].strip():
            return f"{name}: unusual layout of the content entry, skipped", False
        if plan:
            return f"{name}: would add the .act-local exclude", False
        children = re.findall(r"^([ \t]+)<", body, flags=re.M)
        child_indent = children[0] if children else tag_indent + "  "
        new_text = text[:close_start] + f"{child_indent}{_IML_EXCLUDE_LINE}{eol}" + text[close_start:]
    overwrite_text(path, new_text, newline="")
    return f"{name}: .act-local exclude added", True


def _exclude_in_vscode(root: Path, plan: bool) -> tuple[str, bool]:
    settings = root / ".vscode" / "settings.json"
    if not settings.is_file():
        if plan:
            return ".vscode/settings.json: would be created with the .act-local watcher exclude", False
        new_obj = {"files.watcherExclude": {_VSCODE_EXCLUDE_GLOB: True}}
        overwrite_text(settings, json.dumps(new_obj, indent=4) + "\n", newline="\n")
        return ".vscode/settings.json: created with the .act-local watcher exclude", True
    try:
        text = settings.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return f".vscode/settings.json: not readable as UTF-8, skipped; add {_VSCODE_LINE}", False
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    body = text[len(bom):]
    if not body.strip():
        data: Any = {}
    else:
        try:
            data = json.loads(body)
        except ValueError:
            return (f".vscode/settings.json: not plain JSON (comments or trailing commas), left alone; "
                    f"add this line yourself: {_VSCODE_LINE}"), False
    if not isinstance(data, dict):
        return f".vscode/settings.json: not a JSON object, left alone; add {_VSCODE_LINE}", False
    current = data.get("files.watcherExclude")
    if "files.watcherExclude" in data and not isinstance(current, dict):
        return f".vscode/settings.json: files.watcherExclude is not an object, left alone; add {_VSCODE_LINE}", False
    if isinstance(current, dict) and _VSCODE_EXCLUDE_GLOB in current:
        return ".vscode/settings.json: .act-local watcher exclude already there", False
    if plan:
        return ".vscode/settings.json: would add the .act-local watcher exclude", False
    data.setdefault("files.watcherExclude", {})[_VSCODE_EXCLUDE_GLOB] = True
    eol = "\r\n" if "\r\n" in body else "\n"
    indent_match = re.search(r"^([ \t]+)\S", body, flags=re.M)
    indent = indent_match.group(1) if indent_match else "    "
    out = json.dumps(data, indent=indent, ensure_ascii=False).replace("\n", eol)
    if body.endswith("\n") or not body.strip():
        out += eol
    overwrite_text(settings, bom + out, newline="")
    return ".vscode/settings.json: .act-local watcher exclude added", True


def register_ide_excludes(root: Path, plan: bool = False) -> tuple[list[str], list[Path]]:
    """Keeps .act-local/ out of the IDEs' indexes: a JetBrains exclude in every .idea/*.iml whose content
    root is the project root, a watcher exclude in .vscode/settings.json. Nothing is created for an IDE
    the project does not use (settings.json only inside an existing .vscode/), and a file that cannot
    be edited safely is left alone with a message. Idempotent.
    Returns (one message per file looked at, paths to put into the template commit): a changed file
    goes into the commit only if git tracks it and it had no uncommitted changes before the edit.
    A write error never raises -- the message names the line to add by hand."""
    messages: list[str] = []
    changed: list[Path] = []

    def step(path: Path, name: str, line: str, action: Any) -> None:
        was_clean = False if plan else _tracked_and_clean(root, path)
        try:
            message, did = action()
        except (OSError, ValueError, TypeError) as exc:
            messages.append(f"{name}: could not be written ({exc}), skipped; add {line} yourself")
            return
        if did and was_clean:
            changed.append(path)
        elif did:
            message += " (not committed: untracked, or it had uncommitted changes before the edit)"
        messages.append(message)

    idea = root / ".idea"
    if idea.is_dir():
        for iml in sorted(idea.glob("*.iml")):
            if iml.is_file():
                step(iml, f".idea/{iml.name}", _IML_EXCLUDE_LINE, lambda iml=iml: _exclude_in_iml(iml, plan))
    if (root / ".vscode").is_dir():
        step(root / ".vscode" / "settings.json", ".vscode/settings.json", _VSCODE_LINE,
             lambda: _exclude_in_vscode(root, plan))
    return messages, changed


def _tracked_and_clean(root: Path, path: Path) -> bool:
    """True if git tracks `path` and it equals HEAD (nothing staged or unstaged) right now."""
    if not tracked_paths(root, [path]):
        return False
    try:
        rel = path.relative_to(root).as_posix()
        return subprocess.run(["git", "diff", "--quiet", "HEAD", "--", rel], cwd=root, capture_output=True,
                              timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def tracked_paths(root: Path, paths: list[Path]) -> list[Path]:
    """The subset of `paths` git already tracks -- an IDE file the project keeps out of git is changed
    but never added to the template commit."""
    if not paths:
        return []
    rels = [p.relative_to(root).as_posix() for p in paths]
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--", *rels], cwd=root, capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    tracked = set(out.split("\0"))
    return [p for p, rel in zip(paths, rels) if rel in tracked]
