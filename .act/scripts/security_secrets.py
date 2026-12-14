#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Whole-tree secret scan, the first step of the skill `act-security`. The commit check
#          (hooks/checks/secret_scan.py) looks only at what a commit adds; this looks at every file the
#          repository holds or could add. It reuses that module unchanged (`_scan_new_file`, `_LazyAccepted`), so
#          the mark `act:allow-secret`, the accepted list `docs/ai/local/secret-accepted.md`, the
#          `.env.example/.sample/.template` exception and the placeholder rules behave exactly as in the hook.
# Files:   `git ls-files -z --cached --others --exclude-standard` of the repository's top level (the one around
#          the current folder): tracked files and untracked files that are not ignored, so an ignored `.env` is
#          never opened. Regular files only; a path with a symbolic link or junction on the way is skipped.
# Output:  `[security_secrets] scanned: <n> files`, then one line per finding `  <path>:<line> <kind>` (never the
#          value, not even its first characters), the entry line for the accepted list (path and line hash), one
#          line per file not scanned `  not scanned: <path> (<reason>)`, and a last line: `no secret found`,
#          `<n> finding(s)` or `scan incomplete -- no clean result`.
# Exit:    0 no finding, 1 at least one finding, 2 not a git repository (or git missing),
#          4 no finding, but at least one entry was not scanned (too large, unreadable, a symlink, a submodule or
#          nested repository, a path behind a link), 5 an unexpected error (stderr: only the exception class; last
#          line `scan incomplete -- no clean result`). 4 and 5 are never a clean result.
# Usage:   python .act/scripts/security_secrets.py

from __future__ import annotations

import argparse
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Optional

_SCRIPTS = Path(__file__).resolve().parent
_HOOKS = _SCRIPTS.parent / "hooks"
for _path in (str(_SCRIPTS), str(_HOOKS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)
import actlib  # noqa: E402
from checks import secret_scan as hook  # noqa: E402  (the commit check's module, used as it is)

EXIT_CLEAN = 0
EXIT_FINDINGS = 1
EXIT_NOT_A_REPO = 2
EXIT_INCOMPLETE = 4
EXIT_ERROR = 5


def _git(args: list[str], cwd: str) -> Optional[bytes]:
    try:
        result = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=cwd, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _file_list(top: str) -> Optional[list[str]]:
    out = _git(["ls-files", "-z", "--cached", "--others", "--exclude-standard"], top)
    if out is None:
        return None
    return sorted({name for name in out.decode("utf-8", "replace").split("\0") if name})


def _scan(argv: Optional[list[str]]) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    argparse.ArgumentParser(
        prog="security_secrets.py",
        description="Whole-tree secret scan of the git repository around the current folder: tracked files and "
                    "untracked files that are not ignored. Prints path, line and kind of a finding, never the value. "
                    "Exit 0 clean, 1 finding, 2 not a git repository, 4 no finding but an entry was not scanned, "
                    "5 unexpected error (4 and 5 are not clean).",
    ).parse_args(argv)

    toplevel_raw = _git(["rev-parse", "--show-toplevel"], os.getcwd())
    if toplevel_raw is None or not toplevel_raw.strip():
        print("[security_secrets] not a git repository (or git is missing): nothing scanned", file=sys.stderr)
        return EXIT_NOT_A_REPO
    top = toplevel_raw.decode("utf-8", "replace").strip()
    names = _file_list(top)
    if names is None:
        print("[security_secrets] git could not list the files: nothing scanned", file=sys.stderr)
        return EXIT_NOT_A_REPO

    accepted = hook._LazyAccepted(top, None)
    findings: list[dict] = []
    not_scanned: list[str] = []
    scanned = 0
    for rel in names:
        path = Path(top) / rel
        try:
            info = os.lstat(path)
        except OSError:
            continue  # listed as tracked but gone from the disk
        rel = rel.rstrip("/")  # an untracked nested repository is listed as `dir/`
        if stat.S_ISLNK(info.st_mode):
            not_scanned.append(f"  not scanned: {rel} (symlink, never followed)")
            continue
        if stat.S_ISDIR(info.st_mode):
            not_scanned.append(f"  not scanned: {rel} (submodule or nested repository)")
            continue
        problem = actlib.link_problem(top, path)
        if problem:
            not_scanned.append(f"  not scanned: {rel} (link or junction on the way)")
            continue
        if not stat.S_ISREG(info.st_mode):
            not_scanned.append(f"  not scanned: {rel} (not a regular file)")
            continue
        try:
            with open(path, "rb") as handle:
                handle.read(1)
        except OSError as exc:
            not_scanned.append(f"  not scanned: {rel} (unreadable: {exc.__class__.__name__})")
            continue
        oversized: list[str] = []
        found: list[dict] = []  # a list per file: the hook's collection cap must not end the whole walk
        hook._scan_new_file(path, rel, found, oversized, accepted)
        scanned += 1
        findings.extend(found)
        for name in oversized:
            not_scanned.append(f"  not scanned: {name} (over the size limit of {hook._MAX_DIFF_BYTES} bytes)")

    print(f"[security_secrets] scanned: {scanned} files")
    for item in findings:
        where = f"{item['file']}:{item['line']}" if item.get("line") else item["file"]
        print(f"  {where} {item['kind']}")
    hint = hook._accept_hint(findings).strip(" —")
    if hint:
        print(f"  {hint}")
    for line in not_scanned:
        print(line)
    if findings:
        print(f"{len(findings)} finding(s)")
        return EXIT_FINDINGS
    if not_scanned:
        print("scan incomplete -- no clean result")
        return EXIT_INCOMPLETE
    print("no secret found")
    return EXIT_CLEAN


def main(argv: Optional[list[str]] = None) -> int:
    try:
        return _scan(argv)
    except Exception as exc:  # noqa: BLE001 - only the class is shown: a message could hold file content
        print(f"[security_secrets] error: {exc.__class__.__name__}", file=sys.stderr)
        print("scan incomplete -- no clean result")
        return EXIT_ERROR


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main())
