#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Pull a newer state of the template into an already-initialized project. Ten steps,
#          always in the same order: fetch the template into a temp checkout (nothing from it is
#          run), check whether the project edited .act/ itself since the last update, show the
#          old -> new diff (rule/coding IDs individually), get the user's consent, replace .act/,
#          refresh the template-owned "copies" living outside .act/, reconcile the
#          .claude/settings.json hook entries and the .gitattributes/.gitignore template blocks
#          against whatever init.py last wrote for this project (a project initialized
#          before a bridge existed, or before a later template revision changed one, otherwise
#          never gets it), run any due migrations, hand off to doctor.py, and write
#          .act-lock.json plus a commit. Stdlib only.
#
#          Packages (`.act/formats/package.md`) stay apart from the template's own files: their copies are
#          recorded under the lock's `package_copies`, never under `copies`, and no step that rewrites a role or
#          skill file touches a copy an active package owns (a replaced or extended unit). After the template's
#          own steps one section per active package says whether its `requires-template` is still met and, with
#          `packages-update: ask`, whether `.act-local/packages/` holds a newer zip. This script never fetches a
#          package over the network and never runs package code.
#
#          Scaffold docs (docs/ai/ files made from `.act/skeleton/`, docs/README.md, docs/project/README.md and
#          docs/project/glossary.md): when the template changed one of them, a project copy that still carries the
#          `<!-- act:default -->` mark on line 1 and equals the installed template file (line endings aside) is
#          replaced by the new template file in the same update; any other copy (translated, or marked but changed
#          by the project) is left as it is and gets one task with the scaffold diff (see "Scaffold docs of a
#          project" below). docs/ai/config.md has its own scaffold check. The first update from a version
#          without this replacement (whose script relaunches this one) replaces nothing and files the tasks only.
#
#          There is no "template" git remote to update from — the template's address lives
#          only in .act-lock.json's `template.source`, set by init.py. A project .act/ that got
#          replaced by something *other* than this script (e.g. a plain `git pull` of the shared
#          history some projects still keep from before init.py stopped adding a remote) looks,
#          once it lands, exactly like
#          an update.py run that crashed between step 5 and step 10: .act/ already matches a clean
#          template state, but .act-lock.json/copies/role bridges/migrations are still behind. A
#          normal run notices this itself (step 3 finds no diff, then resumes instead of reporting
#          "nothing to update"); --catch-up does the same without a fetch, for when there is
#          nothing new to fetch in the first place.
#
# Usage:
#   python .act/scripts/update.py                       # update from .act-lock.json's recorded source
#   python .act/scripts/update.py --source <path-or-url> --ref <tag-or-commit>
#   python .act/scripts/update.py --channel release|latest   # for this run; else `update-channel` in docs/ai/config.md, else release
#   python .act/scripts/update.py --versions [--all]     # installed version, channel, source's releases and tip; git ls-remote only
#   python .act/scripts/update.py --versions --short     # the same in three lines (what /act-version shows), with dates
#   python .act/scripts/update.py --plan                 # show steps 1-3, describe 5-10; writes only the local update-check files
#   python .act/scripts/update.py --allow-downgrade       # accept a fetched state older than (or unrelated to) the installed commit
#   python .act/scripts/update.py --yes               # skip the interactive consent prompt (step 4)
#   python .act/scripts/update.py --on-local-changes rescue|discard|abort   # skip the step-2 prompt
#   python .act/scripts/update.py --non-interactive       # never prompt (implies a default answer)
#   python .act/scripts/update.py --no-commit             # do everything except the final commit
#   python .act/scripts/update.py --catch-up              # no fetch; finish steps 6-10 from .act/ as-is
#
# Output format: one numbered line per step ("[n/10] ..."), 1..10 (--plan stops after 3, then one
#   descriptive line each for 5-10), plus a closing "[act] done" line. Exit 0 on success or a clean
#   --plan/abort, 1 if a fatal precondition is not met (no source resolvable, fetch failed, the
#   fetched state is older than/unrelated to the installed commit without --allow-downgrade, the
#   user chose abort at step 2 or declined at step 4, --catch-up found .act/ hand-edited, or the
#   installed version is older than v2.2.0 -- that project goes through act-adopt; nothing is changed).
#
# The plan binds the consent: a git source's --plan removes any old plan file first, then writes
#   .act-local/update-plan.json (source, channel, --ref argument, resolved ref, the fetched commit, the
#   installed commit, time). The plan has no time limit. A real run whose source, channel, --ref argument and
#   installed commit equal the plan's applies exactly that commit (and says so when the source moved on);
#   a plan that does not fit (or cannot be read) stops the real run with exit 1 before any fetch, changes
#   nothing and keeps the file: run --plan again. A run with --ref ignores the plan. A real run that ends
#   with exit 0 removes the file. Limit: a plain-folder source has no commit, so it
#   gets no plan file and a real run ignores any plan. A fetched tree that is itself a set-up project
#   (.act-lock.json and docs/ai/config.md at its root) is refused, with the address to use instead.

from __future__ import annotations

import argparse
import dataclasses
import difflib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import types
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

import act_profile
import actlib
import entries
import manifest
import rules
import tiers
import worker_block


# ---------------------------------------------------------------------------
# Categories — for grouping the step-3 diff the way the spec asks for it
# ---------------------------------------------------------------------------

CATEGORY_DIRS = (
    "rules", "coding", "skills", "agents", "scripts", "bridges", "hooks", "skeleton", "migrations", "ide",
    "formats", "methods",
)


def _categorize(rel_path: str) -> str:
    top = rel_path.split("/", 1)[0]
    return top if top in CATEGORY_DIRS else "other"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _git(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    result = actlib.git_run(cwd, args)  # replacement characters: a name that is not UTF-8 never equals a known path
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result


_PATH_CHUNK_CHARS = 8000  # one git call's path arguments stay well below the Windows command-line limit


def _path_chunks(rels: list[str]) -> list[list[str]]:
    """Split `rels` into groups whose joined length stays within _PATH_CHUNK_CHARS (a single path
    longer than that gets a group of its own). A very long path list passed as arguments fails on
    Windows (WinError 206, about 32,000 characters), so read-only queries run once per group."""
    groups: list[list[str]] = []
    current: list[str] = []
    size = 0
    for rel in rels:
        if current and size + len(rel) + 1 > _PATH_CHUNK_CHARS:
            groups.append(current)
            current, size = [], 0
        current.append(rel)
        size += len(rel) + 1
    if current:
        groups.append(current)
    return groups


def _print_step(n: int, text: str) -> None:
    print(f"[{n}/10] {text}")


def _ask_choice(prompt_text: str, choices: tuple[str, ...], default: str) -> str:
    try:
        raw = input(f"{prompt_text} [{'/'.join(choices)}] ({default}): ").strip().lower()
    except (EOFError, OSError):
        # isatty() can say yes with nothing to read: on Windows the NUL device (`< /dev/null`) counts as
        # a terminal. Same safe answer as an empty one; the caller's next line names what happens.
        print(f"(no input, taking '{default}')")
        return default
    return raw if raw in choices else default


def _make_writable_and_retry(func, path_str, _exc) -> None:
    """onerror/onexc handler for shutil.rmtree: `git clone` leaves files read-only under
    `.git/objects/` on Windows, which rmtree cannot remove without this. Used for both onerror
    (Python < 3.12, gets an exc_info tuple as `_exc`) and onexc (3.12+, gets the exception
    instance) — neither is inspected, both just retry after chmod."""
    try:
        os.chmod(path_str, stat.S_IWRITE)
    except OSError:
        pass
    func(path_str)


def _rmtree_robust(path: Path) -> None:
    """shutil.rmtree that survives the read-only files `git clone` leaves on Windows, so two
    updates in a row from a git source both succeed instead of the second failing to clean up
    after the first."""
    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_make_writable_and_retry)
    else:
        shutil.rmtree(path, onerror=_make_writable_and_retry)


def _read_version_file(act_dir: Path) -> tuple[str, str]:
    data = {"version": "", "commit": ""}
    path = act_dir / "VERSION"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in data:
                data[key.strip()] = value.strip()
    return data["version"], data["commit"]


# ---------------------------------------------------------------------------
# Step 1 — fetch the template into a temp checkout, nothing from it is run
# ---------------------------------------------------------------------------

def _default_source(root: Path) -> str:
    """The source recorded in .act-lock.json from the last update/init comes first. A remote named
    "template" (left behind by the predecessor template's update script, or added by hand) is
    taken only when the lock names no source; when both exist and differ, one line says which one
    was used, so a leftover remote never silently decides where updates come from."""
    lock = actlib.read_lock()
    locked = str(lock.get("template", {}).get("source", "") or "")
    result = _git(["remote", "get-url", "template"], cwd=root, check=False)
    remote = result.stdout.strip() if result.returncode == 0 else ""
    if locked:
        if remote and remote.rstrip("/").removesuffix(".git") != locked.rstrip("/").removesuffix(".git"):
            print(f"update.py: using the source from .act-lock.json ({_mask_url_user(locked)}); the git remote "
                  f"'template' points elsewhere ({_mask_url_user(remote)}) and is ignored.")
        return locked
    if remote:
        print(f"update.py: .act-lock.json names no source; using the git remote 'template' ({_mask_url_user(remote)}).")
    return remote


def _source_origin(root: Path, source: str, explicit: Optional[str]) -> str:
    """Where `source` came from, in words: the --source option, the source recorded in
    .act-lock.json, or the git remote 'template'."""
    if explicit:
        return "the --source option"
    locked = str(actlib.read_lock().get("template", {}).get("source", "") or "")
    if locked and locked == source:
        return "the source recorded in .act-lock.json"
    return "the git remote 'template'"


def _checkout_branch(checkout: Path) -> str:
    """The branch a fresh clone is on (the source's default branch), "" for a detached HEAD or a
    plain-directory fetch."""
    result = _git(["symbolic-ref", "--short", "-q", "HEAD"], cwd=checkout, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def _fetch_failure_message(
    root: Path, source: str, args: argparse.Namespace, error: Exception, ref: Optional[str] = None,
) -> str:
    """The message printed when step 1 fails: what failed, which source, where that source came
    from, and the way out (name another one with --source/--ref)."""
    origin = _source_origin(root, source, args.source)
    ref = ref or args.ref
    ref_part = f" at ref '{ref}'" if ref else ""
    return (
        f"update.py: could not fetch the template from '{_mask_url_user(source)}'{ref_part} (taken from {origin}): "
        f"{_mask_url_user(str(error))}\n"
        "update.py: name another source with --source <path-or-url> (and --ref <tag-or-commit> for a "
        "specific state), or correct the source recorded in .act-lock.json / the git remote 'template'."
    )


# ---------------------------------------------------------------------------
# Update channel — `release` (newest stable tag) or `latest` (tip of the default branch)
# ---------------------------------------------------------------------------

CHANNELS = ("release", "latest")
DEFAULT_CHANNEL = "release"
_STABLE_TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_URL_USER = re.compile(r"(?P<scheme>\b[a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s]*@")
_CHANNEL_HINT_MARKER = Path(".act-local") / "update-channel-hint"
_LS_REMOTE_TIMEOUT_DEFAULT = 10


def _ls_remote_timeout() -> int:
    """Seconds `git ls-remote` may take: `ACT_LS_REMOTE_TIMEOUT` (a whole number of 1..60, set by the prompt
    shortcut so it stays below the hook's own limit), else the default."""
    raw = os.environ.get("ACT_LS_REMOTE_TIMEOUT", "")
    return int(raw) if raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 60 else _LS_REMOTE_TIMEOUT_DEFAULT


_LS_REMOTE_TIMEOUT = _ls_remote_timeout()


def _mask_url_user(text: str) -> str:
    """Replaces the user part of every `scheme://user[:token]@host` in `text` with `***@`, so a
    source URL with credentials never reaches the output (R-safe-no-secret-log)."""
    return _URL_USER.sub(lambda match: f"{match.group('scheme')}***@", text)


def _parse_version(text: str) -> Optional[tuple[int, int, int]]:
    """(major, minor, patch) of a stable `X.Y.Z` / `vX.Y.Z`; None for anything else, a
    pre-release such as `1.1.0-beta` included."""
    match = _STABLE_TAG.match(text.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


class RemoteRefs:
    """What `git ls-remote` shows of a source: stable release tags with their commit, the other
    tags (not offered on the release channel), and the default branch tip."""

    def __init__(self) -> None:
        self.releases: list[tuple[tuple[int, int, int], str, str]] = []  # (version, tag, commit), newest first
        self.other_tags: list[str] = []
        self.head_branch: str = ""
        self.head_commit: str = ""

    def newest_release(self) -> Optional[tuple[tuple[int, int, int], str, str]]:
        return self.releases[0] if self.releases else None


def _read_remote_refs(source: str, cwd: Path) -> tuple[Optional[RemoteRefs], str]:
    """Reads tags and the default branch tip of `source` with one `git ls-remote --symref` call,
    no clone. Returns (refs, "") or (None, reason); the reason is masked of URL credentials.
    A plain directory without .git has no refs: reason "no git source". Output goes to a file,
    not a pipe, so the timeout holds even when git leaves a grandchild process holding the pipe."""
    src_path = Path(source)
    if src_path.is_dir() and not (src_path / ".git").exists():
        return None, "no git source"
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=5")
    # The output folder lives under the project's .act-local/tmp/ (`cwd` is the project) and is removed
    # again with retries: on Windows a git child can still hold err.txt open after the timeout, and a
    # failing cleanup must neither replace the timeout message nor raise. git runs in `cwd`, not in it.
    with actlib.scratch_dir("ls-remote", cwd) as tmp_dir:
        out_path = tmp_dir / "out.txt"
        err_path = tmp_dir / "err.txt"
        try:
            with open(out_path, "wb") as out_file, open(err_path, "wb") as err_file:
                result = subprocess.run(
                    ["git", "ls-remote", "--symref", "--", source, "HEAD", "refs/tags/*"],
                    cwd=cwd, stdout=out_file, stderr=err_file, timeout=_LS_REMOTE_TIMEOUT, env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            output = out_path.read_text(encoding="utf-8", errors="replace")
            error = err_path.read_text(encoding="utf-8", errors="replace").strip()
        except subprocess.TimeoutExpired:
            return None, f"git ls-remote timed out after {_LS_REMOTE_TIMEOUT} s"
        except OSError as exc:
            return None, _mask_url_user(f"git ls-remote could not run: {exc}")
    if result.returncode != 0:
        return None, _mask_url_user(error.splitlines()[-1] if error else f"git ls-remote exited {result.returncode}")
    refs = RemoteRefs()
    tag_commits: dict[str, str] = {}
    peeled: dict[str, str] = {}
    for line in output.splitlines():
        if line.startswith("ref: "):
            target, _, name = line[5:].partition("\t")
            if name.strip() == "HEAD":
                refs.head_branch = target.removeprefix("refs/heads/")
            continue
        commit, _, name = line.partition("\t")
        name = name.strip()
        if name == "HEAD":
            refs.head_commit = commit
        elif name.startswith("refs/tags/"):
            tag = name[len("refs/tags/"):]
            if tag.endswith("^{}"):
                peeled[tag[:-3]] = commit  # annotated tag: the commit it points at
            else:
                tag_commits[tag] = commit
    found: list[tuple[tuple[int, int, int], str, str]] = []
    for tag, commit in tag_commits.items():
        version = _parse_version(tag)
        if version is None:
            refs.other_tags.append(tag)
        else:
            found.append((version, tag, peeled.get(tag, commit)))
    found.sort(key=lambda item: item[0], reverse=True)
    refs.releases = found
    refs.other_tags.sort()
    return refs, ""


def _config_channel(root: Path) -> tuple[Optional[str], Optional[str]]:
    """(value, problem) of `update-channel` in docs/ai/config.md: (None, None) when the key is
    missing or empty, (None, text) when it holds something that is not a channel."""
    value = actlib.read_config(root).get("update-channel", "").strip().strip("`").lower()
    if not value:
        return None, None
    if value not in CHANNELS:
        return None, f"update-channel '{value}' in docs/ai/config.md is not one of {', '.join(CHANNELS)}"
    return value, None


def _resolve_channel(root: Path, explicit: Optional[str]) -> tuple[str, str, Optional[str]]:
    """The channel of this run: --channel, then docs/ai/config.md, then the default. Returns
    (channel, where it came from, a problem text for an unusable config value). The origin is
    "--channel", "docs/ai/config.md" or "default"."""
    if explicit:
        return explicit, "--channel", None
    value, problem = _config_channel(root)
    if value:
        return value, "docs/ai/config.md", None
    if problem:
        # an unusable value counts like --channel release: no silent fall back to the tip, and
        # no "key is missing" hint on top of the problem text
        return DEFAULT_CHANNEL, "docs/ai/config.md", problem
    return DEFAULT_CHANNEL, "default", None


def _channel_hint_once(root: Path, origin: str, plan: bool) -> None:
    """One line, once per checkout, when `update-channel` is missing from docs/ai/config.md: which
    channel applies now and how to change it. The marker lives in the gitignored .act-local/."""
    if origin != "default":
        return
    marker = root / _CHANNEL_HINT_MARKER
    if marker.exists():
        return
    print(
        f"[act] note: docs/ai/config.md has no `update-channel` key; using the default '{DEFAULT_CHANNEL}' "
        "(only the newest release tag is offered). Add `update-channel: latest` to follow the tip of the "
        "default branch instead."
    )
    if plan:
        return  # a plan leaves the marker unwritten, so the hint stays due for the real run
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("shown\n", encoding="utf-8")
    except OSError:
        pass  # the hint then simply shows again next time


def _installed_state(root: Path) -> tuple[str, str]:
    """(version, commit) recorded in the lock; the version falls back to .act/VERSION."""
    template = actlib.read_lock().get("template", {}) or {}
    version = str(template.get("version", "") or "")
    commit = str(template.get("commit", "") or "")
    if not version:
        version, _ = _read_version_file(root / ".act")
    return version, commit


# The oldest installed template version update.py still brings up to date; a project below it goes
# through act-adopt (the format migrations that bridged those versions are gone).
OLDEST_UPDATABLE = (2, 2, 0)


def _too_old_message(root: Path) -> Optional[str]:
    """The refusal text when the project's installed version (the lock's, else .act/VERSION) is older
    than OLDEST_UPDATABLE, else None. A version that is empty or has no X.Y.Z at its start says
    nothing about its age and passes. Run as the continuation of an older update script (which had
    replaced .act/ before it handed over), the text says so."""
    version, _commit = _installed_state(root)
    match = re.match(r"v?(\d+)\.(\d+)\.(\d+)", version.strip())
    if not match or tuple(int(part) for part in match.groups()) >= OLDEST_UPDATABLE:
        return None
    floor = "v" + ".".join(str(part) for part in OLDEST_UPDATABLE)
    message = (
        f"this project is on template version {version}, older than {floor}, which update.py no longer "
        "brings up to date. Set the project up again with act-adopt: run it from a current template "
        "checkout or project with this folder as <dir> (.act/skills/act-adopt/SKILL.md); it carries "
        "the project's docs and own rules over. "
    )
    if os.environ.get(_SELF_RELAUNCH_GUARD_ENV) == "1":
        return message + (".act/ was already replaced by the older update script that started this run "
                          "(`git status` lists it); the lock, copies and settings were not touched.")
    return message + "Nothing was changed."


def _release_decision(root: Path, source: str, implicit: bool = False) -> tuple[str, Optional[str], str, str]:
    """What the release channel does for `source`: ("take", tag, text, tag_commit), ("nothing", tag, text,
    tag_commit) when the project is at or ahead of the newest release, ("error", None, text, "") when the
    releases could not be read or there are none, or ("latest", None, text, "") when `implicit` (the built-in
    default or `release` in docs/ai/config.md) and the source has no releases to follow at all --
    a plain directory or a repository without a stable tag. The text then says so; `--channel release`
    and an unusable config value never fall back."""
    refs, reason = _read_remote_refs(source, root)
    if implicit and (reason == "no git source" or (refs is not None and refs.newest_release() is None)):
        return "latest", None, (
            f"the source '{_mask_url_user(source)}' has no release tag to follow; the channel 'release' "
            "falls back to the tip of the source (`update-channel` latest in docs/ai/config.md makes that "
            "the choice, `--channel release` stops instead)"
        ), ""
    if refs is None:
        return "error", None, (
            f"channel 'release' needs the tags of '{_mask_url_user(source)}', but they could not be read "
            f"({reason}). Use --ref <tag-or-commit> for a specific state, or --channel latest for the tip of "
            "the default branch."
        ), ""
    newest = refs.newest_release()
    if newest is None:
        return "error", None, (
            f"channel 'release' found no stable release tag (vX.Y.Z or X.Y.Z) in '{_mask_url_user(source)}'. "
            "Use --ref <tag-or-commit> for a specific state, or --channel latest for the tip of the default branch."
        ), ""
    version, tag, tag_commit = newest
    installed_version, installed_commit = _installed_state(root)
    if installed_commit and installed_commit == tag_commit:
        return "nothing", tag, f"already at the newest release {tag}, nothing to update", tag_commit
    installed = _parse_version(installed_version)
    if installed is not None and installed > version:
        return "nothing", tag, (
            f"ahead of the newest release {tag} (installed version {installed_version}), nothing to update"
        ), tag_commit
    if installed is not None and installed == version:
        return "nothing", tag, f"installed version {installed_version} is the newest release {tag}, nothing to update", tag_commit
    return "take", tag, f"newest release {tag} ({tag_commit[:7]})", tag_commit


def _release_falls_back(origin: str, problem: Optional[str]) -> bool:
    """Whether the release channel follows the tip of a source without any release tag: for the
    default and for `release` in docs/ai/config.md (init writes it into every new project), never
    for --channel release or an unusable value."""
    return origin == "default" or (origin == "docs/ai/config.md" and not problem)


def _release_result(tag: str, tag_commit: str) -> dict:
    """The pending-update note for a newer release (what actlib.pending_update reads)."""
    return {"channel": "release", "release": tag, "release_commit": tag_commit,
            "label": tag.lstrip("vV")}


def _tip_result(root: Path, tip_commit: str, installed_commit: str, tip_fallback: bool) -> dict:
    """The pending-update note for a tip that differs from the installed commit."""
    result: dict = {"channel": "latest", "remote_commit": tip_commit,
                    "label": actlib.remote_commit_label(root, tip_commit),
                    "installed_commit": installed_commit}
    if tip_fallback:
        result["tip_fallback"] = True
    return result


def _day_text(root: Path, day: str) -> str:
    """`day` (YYYY-MM-DD) as the project's docs language writes dates: DD.MM.YYYY for German."""
    year, month, date_ = day.split("-")
    return actlib.localized(actlib.docs_language(root), day, f"{date_}.{month}.{year}")


def _lock_update_day(root: Path) -> str:
    """Committer date (YYYY-MM-DD) of the last commit that touched .act-lock.json: when the template
    was last brought in. "" when git cannot say (no repository, lock never committed)."""
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%cs", "--", ".act-lock.json"], cwd=root, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=5, stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return ""
    day = result.stdout.strip()
    return day if result.returncode == 0 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""


_DAY_FETCH_TIMEOUT = 4


def _source_commit_day(root: Path, source: str, commit: str) -> str:
    """Committer date (YYYY-MM-DD) of `commit` in the template source: read locally when the source
    is a directory or the project already holds the commit, otherwise from the commit object alone
    (a depth-1 fetch without trees or blobs into a scratch repository; nothing is checked out or
    run). "" when it cannot be had within the time limit."""
    for repo in (Path(root, source), root):
        day = actlib.commit_day(repo, commit)
        if day:
            return day
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit) or Path(root, source).is_dir():
        return ""
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    env["GIT_NO_LAZY_FETCH"] = "1"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=3")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with actlib.scratch_dir("day", root) as tmp_dir:
        env["GIT_CEILING_DIRECTORIES"] = str(tmp_dir.parent)
        repo = tmp_dir / "r"
        repo.mkdir()
        # Output goes to files, not pipes: a git-remote child can hold a pipe open past the timeout.
        out_path = tmp_dir / "out.txt"
        err_path = tmp_dir / "err.txt"
        steps = (["init", "-q"],
                 ["fetch", "-q", "--depth=1", "--filter=tree:0", "--", source, commit],
                 ["log", "-1", "--no-walk", "--format=%cs", commit, "--"])
        try:
            for args in steps:
                with open(out_path, "wb") as out_file, open(err_path, "wb") as err_file:
                    step = subprocess.run(["git", *args], cwd=repo, stdout=out_file, stderr=err_file, env=env,
                                          timeout=_DAY_FETCH_TIMEOUT, stdin=subprocess.DEVNULL, creationflags=flags)
                if step.returncode != 0:
                    return ""
            day = out_path.read_text(encoding="utf-8", errors="replace").strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""


def _lock_unreadable(root: Path) -> str:
    """A text when `.act-lock.json` is there (a file, a folder, a link, also one that leads nowhere) but
    actlib.read_lock_at cannot read it (conflict marks, broken JSON, not UTF-8, a folder or a dangling link
    in its place), else "". A missing lock is no problem here, and a link that leads to a readable lock
    is read as it is. Every run that reaches the update refuses on it, before anything is written: the
    lock is the record the update rewrites."""
    path = root / ".act-lock.json"
    if not os.path.lexists(path) or actlib.read_lock_at(root) is not None:
        return ""
    if not path.is_file():
        return ".act-lock.json is a folder or a link that leads nowhere, not a readable file"
    return ".act-lock.json cannot be read (conflict marks or broken JSON)"


def _versions_short(root: Path, source: str, channel: str, version: str, commit: str, tag_of_installed: str,
                    refs: Optional[RemoteRefs], reason: str, take: str, tip_fallback: bool) -> list[str]:
    """The three lines `/act-version` shows: what is installed and when it came in, the newest state
    of the source in the channel with its date, and whether an update is available. `take` is the
    decision text of _versions_report; `refs` None when the source could not be read (`reason`)."""
    commit_text = f"commit {commit[:7]}" + (f" = {tag_of_installed}" if tag_of_installed else "") if commit else "commit unknown"
    day = _lock_update_day(root)
    line1 = f"Installed: ACT {version or 'unknown'} ({commit_text})" + (f", updated {_day_text(root, day)}" if day else "")
    if refs is None:
        line2 = "Source: no git source, nothing to compare" if reason == "no git source" else f"Source: could not read it ({reason})"
        return [line1, line2] + ([f"Update: {take}"] if take else [])
    newest = refs.newest_release()
    if channel == "release" and not tip_fallback:
        if newest is None:
            line2 = "Source, channel release: no release tag (use --ref or --channel latest)"
            shown_commit = ""
        else:
            line2, shown_commit = f"Source, channel release: {newest[1]}", newest[2]
    else:
        branch = refs.head_branch or "HEAD"
        shown_commit = refs.head_commit
        line2 = (f"Source, channel {channel}: {branch} {shown_commit[:7]}" if shown_commit
                 else f"Source, channel {channel}: no default branch tip")
        if channel == "release":
            line2 = line2.replace("channel release:", "channel release (no release tag, follows the tip):", 1)
    source_day = _source_commit_day(root, source, shown_commit) if shown_commit else ""
    if source_day:
        line2 += f" ({_day_text(root, source_day)})"
    if take.startswith(("nothing", "unknown")):
        line3 = "Update: none" + take.removeprefix("nothing") if take.startswith("nothing") else f"Update: {take}"
    else:
        line3 = f"Update: {take} available"
    return [line1, line2, line3]


_AHEAD_TIMEOUT = 2  # seconds per git call of _installed_is_ahead (/act-version has 8 s in all)


def _local_repo_path(source: str) -> Optional[Path]:
    """The folder of `source` when it is a local git repository (a work tree with `.git` as folder or
    file, or a bare repository), else None. A `file://` URL and a path with `~` are read as a folder."""
    text = source.strip()
    if text.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(text)
        if parsed.netloc and parsed.netloc != "localhost":
            return None
        text = urllib.request.url2pathname(parsed.path)
    path = Path(os.path.expanduser(text))
    try:
        if not path.is_dir():
            return None
        if (path / ".git").exists() or ((path / "HEAD").is_file() and (path / "objects").is_dir()):
            return path
    except OSError:
        return None
    return None


def _installed_is_ahead(root: Path, source: str, tip: str, installed: str) -> bool:
    """True when the source's tip is provably an ancestor of the installed commit. Read-only git on the
    source when that is a local repository, else (or when it cannot tell) on the project itself; never a
    fetch (no lazy fetch of a partial clone either). Each git call has _AHEAD_TIMEOUT seconds; a call that
    fails or runs out of time means "not decidable", so False."""
    folders = [folder for folder in (_local_repo_path(source), root) if folder is not None]
    for folder in folders:
        try:
            if _tip_is_ancestor(folder, tip, installed):
                return True
        except (subprocess.TimeoutExpired, OSError):
            continue
    return False


def _tip_is_ancestor(folder: Path, tip: str, installed: str) -> bool:
    """Whether `tip` is a proper ancestor of `installed` in the history of `folder`: read-only git, no lazy
    fetch of a partial clone, _AHEAD_TIMEOUT seconds per call (TimeoutExpired reaches the caller)."""
    if tip == installed:
        return False
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")

    def git_ok(*args: str) -> bool:
        return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, timeout=_AHEAD_TIMEOUT,
                              env=env).returncode == 0

    return (git_ok("cat-file", "-e", f"{installed}^{{commit}}")
            and git_ok("merge-base", "--is-ancestor", tip, installed))


def _versions_report(root: Path, source: str, channel: str, origin: str, show_all: bool,
                     falls_back: bool = False, record: bool = False, short: bool = False) -> tuple[int, list[str]]:
    """Lines for `--versions`: the installed version, the channel, the releases and the default
    branch tip of the source, and what act-update would take. Reads refs only (git ls-remote),
    never clones. On the latest channel a tip that is provably an ancestor of the installed commit
    (_installed_is_ahead: read-only, in a local source first, else in the project) offers nothing:
    "the installed commit is ahead of <branch> <tip>", in the long and the short form and in the
    recorded note alike; when git cannot tell, the answer stays as it was. The only thing it writes is
    the local update note (actlib.record_update_result), and only with `record` (the project's own
    channel and source, not a one-off override). Returns (exit code, lines); a source that cannot be
    read still shows the installed state, with the reason. `falls_back`: the release channel follows
    the tip of a source without release tags, as act-update does then (_release_falls_back). `short`:
    three lines (_versions_short) instead of the full list; the long lines stay as they are, a
    project's tooling may read them."""
    version, commit = _installed_state(root)
    refs, reason = _read_remote_refs(source, root) if source else (None, "no source recorded in .act-lock.json")
    tag_of_installed = ""
    if refs is not None and commit:
        tag_of_installed = next((tag for _, tag, tag_commit in refs.releases if tag_commit == commit), "")
    if commit:
        if tag_of_installed:
            commit_text = f"commit {commit[:7]} = {tag_of_installed}"
        else:
            commit_text = f"commit {commit[:7]}" + (", not a release tag" if refs is not None else "")
    else:
        commit_text = "commit unknown"
    ahead = False
    lines = [f"ACT {version or 'unknown'} installed ({commit_text}) · channel: {channel} ({origin})"]
    if source:
        lines.append(f"source:   {_mask_url_user(source)}")
    if refs is None:
        message = "no git source, nothing to list" if reason == "no git source" else f"could not read the source: {reason}"
        lines.append(message)
        fallback_take = ""
        if reason == "no git source" and channel == "release" and falls_back:
            fallback_take = "the source as it is (no release tag to follow, channel release falls back to it)"
            lines.append(f"act-update would take: {fallback_take}")
        if short:
            return 0, _versions_short(root, source, channel, version, commit, tag_of_installed, None, reason,
                                      fallback_take, False)
        return 0, lines

    installed_tuple = _parse_version(version)
    parts: list[str] = []
    shown = refs.releases if show_all else refs.releases[:5]
    for tag_version, tag, tag_commit in shown:
        text = tag if not tag_commit else f"{tag} ({tag_commit[:7]})"
        if commit and tag_commit == commit:
            text += " ← installed"
        elif installed_tuple is not None and tag_version > installed_tuple:
            text += " ← newer"
        parts.append(text)
    if len(refs.releases) > len(shown):
        parts.append(f"… {len(refs.releases) - len(shown)} older (--all)")
    lines.append("releases: " + (" · ".join(parts) if parts else "none (no tag vX.Y.Z)"))
    if refs.other_tags:
        lines.append("          not offered: " + ", ".join(
            f"{tag} (pre-release or not a version)" for tag in refs.other_tags[:5]))
    branch = refs.head_branch or "HEAD"
    newest = refs.newest_release()
    on_tip = channel == "latest" or (falls_back and newest is None)
    if refs.head_commit:
        if commit and refs.head_commit == commit:
            tip_note = " ← installed"
        elif commit:
            tip_note = " (installed commit differs from it)"
        else:
            tip_note = ""
        if channel == "release":
            tip_note += " (no release tag: channel release falls back to it)" if on_tip else " (not offered on channel release)"
        lines.append(f"latest:   {branch} {refs.head_commit[:7]}{tip_note}")

    if not on_tip:
        if newest is None:
            take = "nothing: no release tag in the source (use --ref or --channel latest)"
        elif commit and commit == newest[2]:
            take = "nothing, up to date"
        elif installed_tuple is not None and installed_tuple > newest[0]:
            take = f"nothing, ahead of the newest release {newest[1]}"
        elif installed_tuple is not None and installed_tuple == newest[0]:
            take = f"nothing, installed version {version} is the newest release {newest[1]}"
        else:
            take = newest[1]
    else:
        if not refs.head_commit:
            take = "nothing: the source shows no default branch tip"
        elif not commit:
            take = "unknown, the lock records no installed commit"
        elif commit == refs.head_commit:
            take = "nothing, up to date"
        elif _installed_is_ahead(root, source, refs.head_commit, commit):
            ahead = True
            take = f"nothing, the installed commit is ahead of {branch} {refs.head_commit[:7]}"
        else:
            take = f"{branch} {refs.head_commit[:7]}"
    lines.append(f"act-update would take: {take}")
    if short:
        lines = _versions_short(root, source, channel, version, commit, tag_of_installed, refs, reason, take,
                                on_tip and channel == "release")
    if record:
        # the same decision as `take`, kept for the status line and the board
        if not on_tip:
            if newest is not None:
                if take == newest[1]:
                    actlib.record_update_result(root, _release_result(newest[1], newest[2]))
                else:
                    actlib.record_update_result(root, None)
        elif refs.head_commit and commit:
            if commit == refs.head_commit or ahead:
                actlib.record_update_result(root, None)
            else:
                actlib.record_update_result(
                    root, _tip_result(root, refs.head_commit, commit, channel == "release"))
    return 0, lines


def _reject_symlinks(act_dir: Path) -> None:
    """Refuses a fetched .act/ tree that contains a symlink. The "nothing from a fetched ref is
    executed" guarantee this script relies on does not cover a symlink pointing outside the
    checkout, which step 5's copytree would otherwise happily follow into the project."""
    for path in act_dir.rglob("*"):
        if path.is_symlink():
            raise RuntimeError(f"fetched .act/ contains a symlink, refusing: {path}")


def step_fetch(
    source: str, ref: Optional[str], dest: Path, notes: list[str]
) -> tuple[Path, Optional[str]]:
    """Fetch `source` (a local directory or a git URL/local repo) into `dest`, at `ref` if given.
    Returns (the fetched checkout's .act/ directory, its git commit if one is known). Nothing
    under `dest` is ever executed here — only copied or cloned. A plain local directory (no .git)
    has only its .act/ copied and no commit to report (matching the test fixtures used for this
    script, and so that `--source .` — the project itself — does not try to copy itself into
    itself); a git source (local repo or remote URL) is cloned in full and its HEAD's commit is
    read back, so `step_lock`/`_resume_needed` have the actual fetched commit to record and
    compare against, instead of whatever `.act/VERSION`'s own (often unmaintained) "commit=" line
    says."""
    src_path = Path(source)
    commit: Optional[str] = None
    if src_path.is_dir() and not (src_path / ".git").exists():
        if ref:
            notes.append(f"--ref '{ref}' ignored: source '{source}' is a plain directory, not a git checkout")
        src_act = src_path / ".act"
        if not src_act.is_dir():
            raise RuntimeError(f"source has no .act/ directory: {src_path}")
        shutil.copytree(
            src_act, dest / ".act", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        _git(["clone", "--quiet", "--", str(source), str(dest)], cwd=dest.parent)
        if ref:
            _git(["checkout", "--quiet", ref], cwd=dest)
        rev = _git(["rev-parse", "HEAD"], cwd=dest, check=False)
        if rev.returncode == 0 and rev.stdout.strip():
            commit = rev.stdout.strip()
    act_dir = dest / ".act"
    if not act_dir.is_dir():
        raise RuntimeError(f"fetched checkout has no .act/ directory: {dest}")
    _reject_symlinks(act_dir)
    return act_dir, commit


def _history_relation(checkout: Path, fetched: str, installed: str) -> str:
    """How the fetched commit relates to the installed one (the lock's template.commit), judged by
    read-only git plumbing inside the fetched checkout: "same", "newer" (installed is an ancestor of
    fetched, the normal update), "older" (fetched is an ancestor of installed: a downgrade),
    "unknown" (the installed commit is not in the fetched history at all, or the histories
    diverged). Nothing from the checkout is executed."""
    if fetched == installed:
        return "same"
    if _git(["cat-file", "-e", f"{installed}^{{commit}}"], cwd=checkout, check=False).returncode != 0:
        return "unknown"
    if _git(["merge-base", "--is-ancestor", installed, fetched], cwd=checkout, check=False).returncode == 0:
        return "newer"
    if _git(["merge-base", "--is-ancestor", fetched, installed], cwd=checkout, check=False).returncode == 0:
        return "older"
    return "unknown"


def _downgrade_warning(checkout: Path, fetched: Optional[str], source: str) -> Optional[str]:
    """A warning text when the fetched state is not a successor of the installed one, else None
    (also None for a plain-directory source without a commit, or a lock without a commit)."""
    installed = str(actlib.read_lock().get("template", {}).get("commit", "") or "")
    if not fetched or not installed:
        return None
    relation = _history_relation(checkout, fetched, installed)
    if relation == "older":
        return (
            f"WARNING: downgrade. Installed template commit {installed[:12]}, but '{_mask_url_user(source)}' only has the "
            f"older {fetched[:12]}. Name the right source with --source <path-or-url> (e.g. your local template "
            "checkout), or pass --allow-downgrade to go back on purpose."
        )
    if relation == "unknown":
        return (
            f"WARNING: the installed template commit {installed[:12]} is not part of the history of "
            f"'{_mask_url_user(source)}' (fetched {fetched[:12]}). Likely cause: the source recorded in .act-lock.json points at "
            "a repo that does not contain the installed commit, e.g. a local template checkout with unpushed "
            "commits; applying this could silently downgrade .act/. Use --source <local template checkout>, "
            "or pass --allow-downgrade if this state is meant."
        )
    return None


# ---------------------------------------------------------------------------
# The plan file -- binds the consent of a real run to the commit --plan showed
# ---------------------------------------------------------------------------

_PLAN_FILE = "update-plan.json"
_REMOTE_URL = re.compile(r"^(?!file://)[A-Za-z][A-Za-z0-9+.-]*://", re.IGNORECASE)  # file:// is a local folder
_REMOTE_SCP = re.compile(r"^[^@/\s]+@[^:/\s]+:")


def _plan_path(root: Path) -> Path:
    return Path(root) / ".act-local" / _PLAN_FILE


def _is_plain_dir(source: str) -> bool:
    """True for a local folder that is not a git checkout (step_fetch copies only its .act/)."""
    src_path = Path(source)
    return src_path.is_dir() and not (src_path / ".git").exists()


def _write_plan(root: Path, source: str, channel: str, ref_arg: str, resolved_ref: str, commit: str) -> None:
    """Record what --plan showed. Best-effort: an I/O problem leaves no plan (a real run then fetches as before)."""
    path = _plan_path(root)
    if not actlib.local_write_ok(root, path):
        return
    data = {
        "source": source, "channel": channel, "ref_arg": ref_arg, "resolved_ref": resolved_ref,
        "commit": commit, "installed_commit": _installed_state(root)[1], "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    except OSError:
        pass


def _drop_plan(root: Path) -> None:
    """A real run that ends with exit 0 has used up (or passed by) the plan."""
    try:
        _plan_path(root).unlink()
    except OSError:
        pass


def _load_plan(root: Path, source: str, channel: str, args: argparse.Namespace) -> tuple[Optional[dict], str, bool]:
    """(plan to apply, line to print, stop). A plain-folder source ignores any plan silently. stop is True when
    a plan file exists that does not fit this run (or cannot be read) and the run names no --ref."""
    path = _plan_path(root)
    if args.plan or not path.is_file() or _is_plain_dir(source):
        return None, "", False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        created_text = str(data["created"])
        created = datetime.fromisoformat(created_text)
        commit = str(data["commit"])
        if created.tzinfo is None or not re.fullmatch(r"[0-9a-f]{7,64}", commit):
            raise ValueError("bad created or commit")
        fields = {k: str(data[k]) for k in ("source", "channel", "ref_arg", "resolved_ref")}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return None, f"plan from ? not used: {path} is not readable ({exc.__class__.__name__})", not args.ref
    installed = data.get("installed_commit") if isinstance(data, dict) else None
    reason = ""
    if args.ref:
        return None, f"plan from {created_text} not used: this run names --ref", False
    if (datetime.now(timezone.utc) - created).total_seconds() < -60:
        reason = "created in the future"
    elif not isinstance(installed, str):
        reason = "made by an older update.py"
    elif fields["source"] != source:
        reason = "it was made for another source"
    elif fields["channel"] != channel:
        reason = "it was made for another channel"
    elif fields["ref_arg"] != (args.ref or ""):
        reason = "it was made with another --ref"
    elif installed != _installed_state(root)[1]:
        reason = "another template state was installed since it was made"
    if reason:
        return None, f"plan from {created_text} not used: {reason}", True
    return {**fields, "commit": commit, "created": created_text}, "", False


def _rev_of(checkout: Path, name: str) -> str:
    result = _git(["rev-parse", "--verify", "-q", f"{name}^{{commit}}"], cwd=checkout, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def _origin_branch(checkout: Path) -> str:
    """The source's default branch as a fresh clone saw it (the clone may be detached by now), "" if unknown."""
    result = _git(["symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD"], cwd=checkout, check=False)
    name = result.stdout.strip() if result.returncode == 0 else ""
    return name[len("origin/"):] if name.startswith("origin/") else name


def _project_source_problem(tree_root: Path, source: str) -> Optional[str]:
    """A message when the fetched tree is itself a set-up project (its root has .act-lock.json and
    docs/ai/config.md) instead of the template; None otherwise. Names the address to use instead."""
    if not ((tree_root / ".act-lock.json").is_file() and (tree_root / "docs" / "ai" / "config.md").is_file()):
        return None

    def is_remote(text: str) -> bool:
        return bool(_REMOTE_URL.match(text) or _REMOTE_SCP.match(text))

    address = ""
    try:
        lock = json.loads((tree_root / ".act-lock.json").read_text(encoding="utf-8"))
        locked = str(lock.get("template", {}).get("source", "") or "").strip()
        if is_remote(locked):
            address = locked
    except (OSError, ValueError, AttributeError):
        pass
    if not address:
        try:
            for line in (tree_root / ".act" / "VERSION").read_text(encoding="utf-8").splitlines():
                if line.startswith("source="):
                    address = line[len("source="):].strip()
                    break
        except OSError:
            pass
        if address and not is_remote(address):
            address = f"https://{address}" + ("" if address.endswith(".git") else ".git")
    shown = _mask_url_user(address) if address else "<template address>"
    return (
        f"update.py: '{_mask_url_user(source)}' is itself a set-up project (it has .act-lock.json and "
        "docs/ai/config.md), not the template; nothing was changed.\n"
        f"update.py: name the template as the source: python .act/scripts/update.py --source {shown}"
    )


# ---------------------------------------------------------------------------
# Step 2 — local changes in the project's own .act/, against its MANIFEST.json
# ---------------------------------------------------------------------------

def _local_act_differences(act_dir: Path) -> Optional[list[str]]:
    """Same comparison as `manifest.py --check`, without its stdout — returns the list of
    "<path>:<state>" differences, or None if there is no MANIFEST.json to compare against (the
    spec's "no manifest -> treat as no detectable change")."""
    manifest_path = act_dir / "MANIFEST.json"
    if not manifest_path.is_file():
        return None
    try:
        recorded = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    current = manifest.collect_files(act_dir)
    differences: list[str] = []
    for path, recorded_hash in sorted(recorded.items()):
        if path not in current:
            differences.append(f"{path}:missing")
        elif current[path] != recorded_hash:
            differences.append(f"{path}:modified")
    for path in sorted(current):
        if path not in recorded:
            differences.append(f"{path}:added")
    return differences


def _local_act_differences_from_git(root: Path) -> Optional[list[str]]:
    """Fallback for `_local_act_differences` when there is no MANIFEST.json to compare against:
    `git status --porcelain -- .act` tells us which files under .act/ the project has changed or
    added in its working tree. Returns None if git itself can't answer here (not a repo, git
    binary missing) so the caller falls back to its old "nothing detectable" message instead of
    guessing."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--", ".act"],
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    differences: set[str] = set()
    for line in result.stdout.splitlines():
        if len(line) < 4:
            continue
        status, path = line[:2], line[3:]
        if " -> " in path:  # rename: "old -> new"
            path = path.split(" -> ", 1)[1]
        if not path.startswith(".act/"):
            continue
        rel = path[len(".act/"):]
        if "D" in status:
            state = "missing"
        elif status.strip() == "??" or "A" in status:
            state = "added"
        else:
            state = "modified"
        differences.add(f"{rel}:{state}")
    return sorted(differences)


def step_check_local_changes(
    root: Path, on_local_changes: Optional[str], interactive: bool, plan: bool,
) -> tuple[str, Optional[str], list[str]]:
    """Returns (summary, decision, differences). decision is None if there was nothing to decide
    (no manifest and no git, or no differences); otherwise one of "rescue"/"discard"/"abort"."""
    act_dir = root / ".act"
    differences = _local_act_differences(act_dir)
    via_git = False
    if differences is None:
        differences = _local_act_differences_from_git(root)
        via_git = differences is not None
        if differences is None:
            return (
                "cannot tell hand edits under .act/ without git history or MANIFEST.json — "
                "they will be replaced",
                None, [],
            )

    prefix = "local changes in .act/ (via git status, no MANIFEST.json)" if via_git else "local changes in .act/"
    if not differences:
        return (f"no local changes in .act/{' (checked via git status, no MANIFEST.json)' if via_git else ''}", None, [])

    shown = "; ".join(differences)
    if plan:
        return f"{prefix}: {shown} (--plan: not acted on)", None, differences

    if on_local_changes in ("rescue", "discard", "abort"):
        decision = on_local_changes
    elif interactive:
        print(f"[act] {prefix}: {shown}")
        decision = _ask_choice(
            "  rescue to docs/ai/local/, discard, or abort the update?", ("rescue", "discard", "abort"), "abort",
        )
    else:
        decision = "abort"

    return f"{prefix}: {shown} -> {decision}", decision, differences


def _unique_rescue_dest(local_dir: Path, rel: str) -> Path:
    """docs/ai/local/<rel> if that path is free; otherwise <rel>.from-act-<today>, numbered
    further (-2, -3, ...) on collision. Never points at an existing file — a rescue must never
    overwrite something a project already keeps under docs/ai/local/."""
    dest = local_dir / rel
    if not dest.exists():
        return dest
    base = f"{rel}.from-act-{date.today().isoformat()}"
    candidate = local_dir / base
    n = 2
    while candidate.exists():
        candidate = local_dir / f"{base}-{n}"
        n += 1
    return candidate


def _rescue_local_changes(root: Path, differences: list[str]) -> list[tuple[Path, bool]]:
    """Copy every changed/added file's current content to docs/ai/local/<same path>, so it keeps
    winning over the template (actlib.resolve()) after .act/ is replaced. A "missing" entry (the
    project deleted a template file) has nothing to rescue and is skipped. Returns (dest, used_
    fallback_name) pairs — used_fallback_name is True when docs/ai/local/<rel> already existed and
    the rescue was written under a ".from-act-<date>" name instead, to report in the log."""
    act_dir = root / ".act"
    local_dir = root / "docs" / "ai" / "local"
    rescued: list[tuple[Path, bool]] = []
    for entry in differences:
        rel, _, state = entry.rpartition(":")
        if state == "missing":
            continue
        src = act_dir / rel
        if not src.is_file():
            continue
        dest = _unique_rescue_dest(local_dir, rel)
        used_fallback = dest != local_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        rescued.append((dest, used_fallback))
    return rescued


# ---------------------------------------------------------------------------
# Step 3 — show the old -> new diff, categorized; rule/coding files by ID
# ---------------------------------------------------------------------------

def _collect_tree(act_dir: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for path in sorted(act_dir.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
            continue
        if path.name == "MANIFEST.json":
            continue
        files[path.relative_to(act_dir).as_posix()] = actlib.sha256_file(path)
    return files


def _rule_id_diff(old_path: Optional[Path], new_path: Optional[Path]) -> tuple[list[str], list[str], list[str]]:
    """(added_ids, changed_ids, removed_ids) between an old and a new version of the same
    rule/coding set file. Either side may be missing (file added/removed outright). Never raises
    — a file this template's rule grammar can't parse (see rules.py) just yields no IDs, and the
    caller falls back to reporting it as a plain file change."""
    try:
        old_groups = rules.parse_template_set(old_path, "template").groups if old_path else {}
        new_groups = rules.parse_template_set(new_path, "template").groups if new_path else {}
    except (OSError, UnicodeDecodeError):
        return [], [], []
    added = sorted(set(new_groups) - set(old_groups))
    removed = sorted(set(old_groups) - set(new_groups))
    changed = sorted(
        gid for gid in (set(old_groups) & set(new_groups)) if old_groups[gid].body != new_groups[gid].body
    )
    return added, changed, removed


def _is_rule_set_file(rel: str) -> bool:
    """Is `rel` (relative to .act/) a file rules.py can import as a set? The same places it reads: *.md directly
    under rules/shared/ and rules/orchestrator/ (core_rule_files), *.md directly under coding/ (add_new_coding_entries)
    and *.md directly under methods/ (available_methods), none of them a README. Everything else (rules/topics/,
    coding/reference/ ...) is plain prose whose code-span headings are no rule groups."""
    parts = rel.split("/")
    if not rel.endswith(".md") or parts[-1].lower() == "readme.md":
        return False
    if parts[0] == "rules":
        return len(parts) == 3 and parts[1] in rules.CORE_RULE_LAYERS
    return parts[0] in ("coding", rules.METHODS_DIR) and len(parts) == 2


def _has_unsaved_changes(root: Path, rel: str) -> bool:
    """True if git reports `rel` as modified, staged or untracked, i.e. the owner's work that no commit
    holds yet. False without git or outside a repository: nothing can be told, so nothing is held back."""
    try:
        result = subprocess.run(["git", "status", "--porcelain", "--", rel], cwd=root, capture_output=True,
                                text=True, encoding="utf-8", errors="replace")
    except OSError:
        return False
    return result.returncode == 0 and bool(result.stdout.strip())


# Files other than the coding rules that a step may write into although the owner has not committed
# their own changes: the update writes into them but leaves them out of its commit.
_OWNER_HELD_FILES = (rules.AREAS["core"].project_file, ".gitignore", ".gitattributes")


def _unsaved_owner_files(root: Path) -> frozenset[str]:
    """Which of _OWNER_HELD_FILES have changes no commit holds yet; taken before a run writes anything."""
    return frozenset(rel for rel in _OWNER_HELD_FILES if _has_unsaved_changes(root, rel))


def _held_back_note(rel: str, plan: bool) -> str:
    wrote = "would write into it but leave it" if plan else "wrote into it but left it"
    return f"{rel} had changes that are not committed, so the update {wrote} out of its commit; review and commit it yourself"


def _plan_writes_owner_file(root: Path, rel: str, act_dir: Path) -> bool:
    """Would this run's steps write `rel` (one of _OWNER_HELD_FILES)? Judged without writing, from the
    fetched .act/ in `act_dir`: a .gitignore/.gitattributes block that still has lines to add or replace
    (the same merge init.py's _append_block applies), or a docs/ai/local/rules.md the rule steps would change."""
    if rel == rules.AREAS["core"].project_file:
        return (step_move_core_entries(root, True, act_dir)[0].startswith("would")
                or step_add_missing_core_entries(root, True, act_dir)[0].startswith("would"))
    bridge = {".gitignore": "gitignore-lines", ".gitattributes": "gitattributes"}.get(rel)
    if bridge is None:
        return False
    try:
        block = (act_dir / "bridges" / bridge).read_text(encoding="utf-8")
        path = root / rel
        existing = path.read_text(encoding="utf-8") if path.is_file() else ""
        applied = dict(actlib.read_lock().get("bridges_applied", {})).get(rel)
        return bool(actlib.merge_text_block(existing, block, applied)[1])
    except (OSError, UnicodeDecodeError):
        return False


def _print_plan_held_notes(root: Path, act_dir: Path) -> None:
    """Under --plan: one note per file with uncommitted changes that the update would write into and
    leave out of its commit; a file the plan would not write gets none (as in the real run)."""
    for rel in sorted(_unsaved_owner_files(root)):
        if _plan_writes_owner_file(root, rel, act_dir):
            print(f"[act]   note: {_held_back_note(rel, True)}")
    if (_has_unsaved_changes(root, actlib.LEGACY_RULES_FILE) and not (root / actlib.RULES_FILE).is_file()
            and "010-rules-to-local" in _due_migration_ids(act_dir / "migrations")):
        print(f"[act]   note: {actlib.LEGACY_RULES_FILE} has changes that are not committed, so the update would "
              f"move it to {actlib.RULES_FILE} and leave it and its new place out of its commit; review and commit "
              "them yourself")


def step_list_new_coding_entries(
    root: Path, plan: bool, act_dir: Optional[Path] = None, unsaved: Optional[bool] = None,
    notes: Optional[list[str]] = None,
) -> tuple[str, list[Path]]:
    """Enter what the replaced .act/coding/ added into docs/project/coding_rules.md: a new rule set
    as an unchecked line, a new group of a checked set as a checked line (rules.add_new_coding_entries).
    Under plan, `act_dir` is the fetched .act/ whose coding sets are previewed. A file with unsaved
    changes is left as it is (the update commit would take them along): the step says what it holds
    back, with the command to run once the file is committed (also added to `notes`, if given).
    `unsaved` is that state taken before this run wrote anything; None asks git now.
    Returns (summary, touched); nothing is written under plan."""
    rel = rules.AREAS["coding"].project_file
    try:
        messages = rules.add_new_coding_entries(root, write=False, act_dir=act_dir)
        if not messages:
            return "docs/project/coding_rules.md lists everything", []
        if unsaved is None:
            unsaved = _has_unsaved_changes(root, rel)
        if unsaved:
            held = (f"{rel} has changes that are not committed, so nothing was entered ({'; '.join(messages)}); "
                    f"commit them, then run {rules.ADD_NEW_CODING_COMMAND}")
            if notes is not None and not plan:
                notes.append(held)
            return ("would hold back: " if plan else "held back: ") + held, []
        if not plan:
            rules.add_new_coding_entries(root, write=True)
    except (OSError, UnicodeDecodeError) as exc:
        return f"not checked ({exc.__class__.__name__}: {exc})", []
    verb = "would list" if plan else "listed"
    summary = f"{verb} in {rel}: {'; '.join(messages)}"
    return summary, ([] if plan else [root / rel])


def step_sync_methods(root: Path, plan: bool, unsaved: Optional[bool] = None,
                      notes: Optional[list[str]] = None, act_dir: Optional[Path] = None) -> tuple[str, list[Path]]:
    """Bring the methods section of docs/project/coding_rules.md in line with the `methods` row of
    docs/ai/config.md (rules.sync_method_imports): the replaced .act/methods/ may have added a group to a
    method the project uses, or removed a file it names. A project that uses no method and has no such
    section is not touched. A file with unsaved changes is left as it is (the update commit would take
    them along); the step says so, with the command, and adds it to `notes` if given. Returns (summary,
    touched); nothing is written under plan, and "" when there is nothing to say. Under plan, `act_dir`
    is the fetched .act/ whose method files are previewed."""
    rel = rules.AREAS["coding"].project_file
    try:
        preview = rules.sync_method_imports(root, write=False, act_dir=act_dir)
        problems = rules.method_findings(root)
        parts = (
            ([f"methods entered: {', '.join(preview.added)}"] if preview.added else [])
            + ([f"methods taken out: {', '.join(preview.removed)}"] if preview.removed else [])
            + ([f"method groups updated: {', '.join(preview.updated)}"] if preview.updated else [])
        )
        if notes is not None and not plan:
            notes.extend(f"{path}: {message}" for path, message in problems
                         if not preview.changed or path != rel)
        if not preview.changed:
            return "", []
        if unsaved is None:
            unsaved = _has_unsaved_changes(root, rel)
        if unsaved:
            held = (f"{rel} has changes that are not committed, so the methods were not entered "
                    f"({'; '.join(parts)}); commit them, then run {rules.SYNC_METHODS_COMMAND}")
            if notes is not None and not plan:
                notes.append(held)
            return ("would hold back: " if plan else "held back: ") + held, []
        if not plan:
            rules.sync_method_imports(root, write=True)
    except (OSError, UnicodeDecodeError) as exc:
        return f"methods not checked ({exc.__class__.__name__}: {exc})", []
    return f"{'would enter' if plan else 'entered'} in {rel}: {'; '.join(parts)}", ([] if plan else [root / rel])


def step_sync_coding_copies(root: Path, plan: bool, unsaved: Optional[bool] = None,
                            notes: Optional[list[str]] = None, act_dir: Optional[Path] = None) -> tuple[str, list[Path]]:
    """Bring the path-bound copies of the coding sets in copy mode (`.claude/rules/act-<set>.md`, with Copilot
    `.github/instructions/act-<set>.instructions.md`) in line with docs/project/coding_rules.md and the sets of the
    replaced .act/coding/ (rules.sync_coding_copies): a missing or untouched outdated copy is written, one the
    project no longer calls for is removed when still as generated, one changed by hand is kept and named in
    `notes`. A set line that still imports a set which is a copy now is set to its mode first (rules.sync_coding_imports);
    with unsaved changes in coding_rules.md that is left to the owner, so no copy is written either (the set
    would load twice), and the step says so with the command. Returns (summary, touched), "" when there is nothing to
    say; nothing is written under plan, where `act_dir` is the fetched .act/ whose sets are previewed."""
    rel = rules.AREAS["coding"].project_file
    if not (root / rel).is_file():
        return "", []
    try:
        line_fixes = rules.sync_coding_imports(root, write=False)
        preview = rules.sync_coding_copies(root, write=False, act_dir=act_dir)
        if notes is not None and not plan:
            for item in preview.kept:
                kind = preview.kept_kinds.get(item.split(": ", 1)[0], "changed")
                if kind == "changed":
                    notes.append(f"{item} — move the change into docs/ai/local/coding/<set>.md and delete the copy, "
                                 f"{rules.SYNC_COPIES_COMMAND} writes it again")
                elif kind == "obsolete":
                    notes.append(f"{item} — delete it yourself if you do not need it")
                else:
                    notes.append(item)
            notes.extend(rules.coding_mode_notes(root))
        names = [*(f"{item} written" for item in preview.written), *(f"{item} removed" for item in preview.removed)]
        if not (line_fixes or names):
            return "", []
        if unsaved is None:
            unsaved = _has_unsaved_changes(root, rel)
        if unsaved and line_fixes:
            held = (f"{rel} has changes that are not committed, so its set lines and the coding-set copies were "
                    f"left as they are; commit them, then run {rules.SYNC_COPIES_COMMAND}")
            if notes is not None and not plan:
                notes.append(held)
            return ("would hold back: " if plan else "held back: ") + held, []
        if plan:
            return "would " + "; ".join([*([f"set {line_fixes} line(s) of {rel} to their mode"] if line_fixes else []),
                                          *names]), []
        fixed = rules.sync_coding_imports(root)
        synced = rules.sync_coding_copies(root)
    except (OSError, UnicodeDecodeError) as exc:
        return f"not checked ({exc.__class__.__name__}: {exc})", []
    done = [*(f"{item} written" for item in synced.written), *(f"{item} removed" for item in synced.removed)]
    touched = [root / item for item in [*synced.written, *synced.removed]] + ([root / rel] if fixed else [])
    return "; ".join([*([f"{fixed} set line(s) of {rel} set to their mode"] if fixed else []), *done]), touched


def _plan_coding_copies_part(root: Path, act_dir: Optional[Path] = None) -> str:
    """The "; coding copies: ..." part of a plan line for step 6, "" when nothing changes."""
    summary = step_sync_coding_copies(root, True, act_dir=act_dir)[0]
    return f"; coding copies: {summary}" if summary else ""


def _plan_methods_part(root: Path, act_dir: Optional[Path] = None) -> str:
    """The "; methods: ..." part of a plan line for step 6, "" when the working methods change nothing."""
    summary = step_sync_methods(root, True, act_dir=act_dir)[0]
    return f"; methods: {summary}" if summary else ""


def step_move_core_entries(root: Path, plan: bool, act_dir: Optional[Path] = None) -> tuple[str, list[Path]]:
    """Follow a rule the replaced .act/rules/ moved to another file in docs/ai/local/rules.md
    (rules.move_core_entries). A docs/ai/local/rules.md that is still exactly its generated copy is
    skipped: the bridge refresh re-derives it, and moving lines first would make it look edited.
    Under plan, `act_dir` is the fetched .act/ whose rule files the moves are judged against.
    Returns (summary, touched); nothing is written under plan."""
    rel = rules.AREAS["core"].project_file
    path = root / rel
    if not path.is_file():
        return "", []
    try:
        if actlib.generated_unchanged(path, actlib.read_generated(root).get(rel, "")):
            return "", []
        messages = rules.move_core_entries(root, write=not plan, act_dir=act_dir if plan else None)
    except (OSError, UnicodeDecodeError) as exc:
        return f"rule moves not checked ({exc.__class__.__name__}: {exc})", []
    if not messages:
        return "", []
    # a message that only reports (the rule does not load; a line kept under its old file has no
    # effect) changes nothing: say so, name no file
    changes = [m for m in messages if not any(marker in m for marker in rules.REPORT_ONLY_MARKERS)]
    if not changes:
        return f"{rel} needs a look: {'; '.join(messages)}", []
    verb = "would follow" if plan else "followed"
    return f"{verb} in {rel}: {'; '.join(messages)}", ([] if plan else [path])


def step_add_missing_core_entries(
    root: Path, plan: bool, act_dir: Optional[Path] = None,
) -> tuple[str, list[Path], list[str]]:
    """Enter into docs/ai/local/rules.md what the replaced .act/rules/ added and the file does not know: a rule
    as a checkbox line, a rule file as an import block (rules.add_missing_core_entries). A copy that is
    still exactly its generated one is skipped here (the bridge refresh re-derives it; step_doctor then
    records what it holds as offered). Returns (summary, touched, notes): `notes` name what could not
    be entered safely, each with the command. Nothing is written under plan."""
    rel = rules.AREAS["core"].project_file
    path = root / rel
    if not path.is_file():
        return "", [], []
    try:
        if actlib.generated_unchanged(path, actlib.read_generated(root).get(rel, "")):
            return "", [], []
        result = rules.add_missing_core_entries(root, write=not plan, no_record="git", act_dir=act_dir)
    except (OSError, UnicodeDecodeError) as exc:
        return f"rules not checked ({exc.__class__.__name__}: {exc})", [], []
    notes = [f"{rel}: {problem}" for problem in result.problems]
    if result.unlisted:
        notes.append(
            f"{rel} does not import {', '.join(result.unlisted)}; this project has no record of what it was "
            f"offered and no git state to compare with, so nothing was entered. If you want them, run "
            f"{rules.ADD_MISSING_COMMAND} (it also enters any you left out on purpose)")
    if not result.messages:
        return "", [], notes
    verb = "would enter" if plan else "entered"
    return f"{verb} in {rel}: {'; '.join(result.messages)}", ([] if plan else [path]), notes


def _record_rules_offered(root: Path) -> None:
    """After the bridge refresh: a docs/ai/local/rules.md that is still its generated copy and imports every
    rule file of the template has been offered all of them; otherwise what it lists is added to a
    record that already exists (a project without one gets it from the first run that enters rules)."""
    rel = rules.AREAS["core"].project_file
    path = root / rel
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    complete = all(rules.import_path(name, rel) in text for name in rules.core_rule_files(root))
    unchanged = actlib.generated_unchanged(path, actlib.read_generated(root).get(rel, ""))
    rules.record_offered(root, everything=unchanged and complete)


def _print_content_diff(old_path: Path, new_path: Path, limit: int = 20) -> None:
    """Best-effort, capped unified diff for a changed file — rule, coding and method set
    files (`_is_rule_set_file`) keep the ID view instead, unless it shows no group change (see
    the caller). Silently skipped for anything not decodable as UTF-8 text (binary files);
    nothing useful to show line by line there."""
    try:
        old_lines = old_path.read_text(encoding="utf-8").splitlines()
        new_lines = new_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return
    diff_lines = list(difflib.unified_diff(old_lines, new_lines, lineterm=""))
    if not diff_lines:
        return
    for line in diff_lines[:limit]:
        print(f"[act]       {line}")
    remaining = len(diff_lines) - limit
    if remaining > 0:
        print(f"[act]       ... {remaining} more lines")


def step_show_diff(root: Path, new_act_dir: Path) -> tuple[str, bool]:
    """Prints the categorized diff to stdout. Returns (summary, has_changes)."""
    old_act_dir = root / ".act"
    old_files = _collect_tree(old_act_dir)
    new_files = _collect_tree(new_act_dir)

    added = sorted(set(new_files) - set(old_files))
    removed = sorted(set(old_files) - set(new_files))
    changed = sorted(p for p in (set(old_files) & set(new_files)) if old_files[p] != new_files[p])

    if not added and not removed and not changed:
        return "no differences between the current and the fetched .act/", False

    by_category: dict[str, dict[str, list[str]]] = {}
    for state, paths in (("added", added), ("removed", removed), ("changed", changed)):
        for p in paths:
            by_category.setdefault(_categorize(p), {}).setdefault(state, []).append(p)

    for category in (*CATEGORY_DIRS, "other"):
        entries = by_category.get(category)
        if not entries:
            continue
        print(f"[act]   {category}:")
        for state in ("added", "changed", "removed"):
            for rel in entries.get(state, []):
                print(f"[act]     {state}: {rel}")
                if category in ("rules", "coding", "methods") and _is_rule_set_file(rel):
                    old_p = old_act_dir / rel if (old_act_dir / rel).is_file() else None
                    new_p = new_act_dir / rel if (new_act_dir / rel).is_file() else None
                    id_added, id_changed, id_removed = _rule_id_diff(old_p, new_p)
                    for gid in id_added:
                        print(f"[act]       + `{gid}`")
                    for gid in id_changed:
                        print(f"[act]       ~ `{gid}`")
                    for gid in id_removed:
                        print(f"[act]       - `{gid}`")
                    if state == "changed" and not (id_added or id_changed or id_removed):
                        _print_content_diff(old_act_dir / rel, new_act_dir / rel)
                elif state == "changed":
                    _print_content_diff(old_act_dir / rel, new_act_dir / rel)

    return f"{len(added)} added, {len(changed)} changed, {len(removed)} removed", True


# ---------------------------------------------------------------------------
# Step 5 — replace .act/, rebuild MANIFEST.json
# ---------------------------------------------------------------------------

def step_replace(root: Path, new_act_dir: Path, plan: bool) -> str:
    if plan:
        return "would remove and replace .act/ with the fetched template, then rebuild MANIFEST.json"
    actlib.check_pinned_root()  # copytree below would make a vanished project folder anew
    act_dir = root / ".act"
    if act_dir.exists():
        shutil.rmtree(act_dir)
    shutil.copytree(
        new_act_dir, act_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    manifest.write_manifest(act_dir)
    return "replaced .act/ and rebuilt MANIFEST.json"


# ---------------------------------------------------------------------------
# Step 6 — refresh template-owned skill copies, create bridges for new roles
# ---------------------------------------------------------------------------

# Skill copies (.act/skills/<name>/**, materialized under .claude/skills/ and .agents/skills/ by
# init.py's copy_targets()) go through all four cases the spec asks for — handled below in
# step_refresh_copies(). Role bridges (.act/agents/<name>.md paired with
# .act/bridges/agents/<name>.md, init.py's agent_bridge_targets()) are simpler and handled
# separately in step_new_role_bridges(): an existing one is only touched again when its role's row
# in docs/ai/config.md § Roles changed (sync_dependent_files()), otherwise only a role new since
# the last update gets a bridge created.
# "entries" and "board" are here because init.py imports entries (which imports board): left out, the
# fresh init.py would bind the entries module this run loaded at start-up — the older one, without the
# functions the new init.py calls — and, being cached, board's older copy under it. "unit_copies"
# imports init the same way, so a cached copy of it would keep the older init bound. "advisory" is
# imported by board (and entries, through board), so the same holds for it.
_PROBE_MODULE_NAMES = ("act_profile", "actlib", "rules", "init", "tiers", "frontmatter", "whiteboard", "entries", "board",
                       "unit_copies", "advisory")


def _project_tools(root: Path) -> list[str]:
    """The project's configured tools (docs/ai/config.md § Project, key "tools"), lowercased —
    the same gate copy_targets()/agent_bridge_targets() use to decide which destinations apply."""
    raw = actlib.read_config().get("tools", "")
    return sorted({actlib.normalize_tool(t) for t in raw.split(",") if t.strip()})


def _import_fresh_init(new_scripts_dir: Path):
    """
    Import .act/scripts/init.py fresh from the just-installed (step 5 already ran) template, to
    call its copy_targets()/agent_bridge_targets(). Safe to import at this point: step 4 already
    got the user's consent to trust this template state, and by step 5 it is the project's own
    .act/ on disk, not code sitting in the temp checkout. Imported in isolation — the module cache
    entries for actlib/rules/init are swapped out before the import and restored afterwards, so
    the rest of this run keeps using the (older) actlib/rules it already loaded at start-up.
    Returns None on any import error (e.g. an init.py that predates these functions).
    """
    saved = {name: sys.modules.pop(name, None) for name in _PROBE_MODULE_NAMES}
    sys.path.insert(0, str(new_scripts_dir))
    try:
        return importlib.import_module("init")
    except Exception:
        return None
    finally:
        try:
            sys.path.remove(str(new_scripts_dir))
        except ValueError:
            pass
        for name in _PROBE_MODULE_NAMES:
            sys.modules.pop(name, None)
        for name, module in saved.items():
            if module is not None:
                sys.modules[name] = module


def _copy_source_label(root: Path, src: Path) -> str:
    """Project-relative path for a copy's "source" field in .act-lock.json — usually under
    .act/ (e.g. ".act/skills/probe-skill/SKILL.md"), or under docs/ai/local/ when the project
    overrides that file (actlib.resolve(), see init.py's copy_targets())."""
    return src.relative_to(root).as_posix()


def _prune_empty_copy_dirs(start: Path, bases: set[Path], root: Path) -> None:
    """Removes `start`'s parent directory chain while it is empty, stopping at (and never
    removing) one of `bases` — the skill-copy target roots (.claude/skills, .agents/skills, ...).
    Used after deleting a no-longer-shipped copy, so an emptied skill folder does not linger.
    Never climbs above `root` or outside `bases` — if `bases` is empty (no SKILL_TARGET_DIRS found
    on the imported module) or `start` sits outside every base, nothing is removed."""
    if not any(base in start.parents for base in bases):
        return
    current = start.parent
    while current not in bases and current != root and current.is_dir():
        try:
            next(current.iterdir())
            return  # not empty
        except StopIteration:
            pass
        parent = current.parent
        current.rmdir()
        current = parent


def _new_backup_dir(root: Path) -> Path:
    """A fresh, not yet existing .act-local/backup/<YYYYmmdd-HHMMSS>[-n]/ folder for one
    sync_dependent_files() run — one folder per run, so a second run never
    overwrites the first one's backups. Not created here; _backup_file() creates it on first use."""
    base = root / ".act-local" / "backup"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate, n = base / stamp, 1
    while candidate.exists():
        n += 1
        candidate = base / f"{stamp}-{n}"
    return candidate


def _backup_file(backup_dir: Optional[Path], dest_rel: str, dest_path: Path) -> bool:
    """Copies a locally-edited skill copy or role bridge to <backup_dir>/<dest_rel> before
    sync_dependent_files() resets or removes it. Returns whether the backup really landed (same
    size as the original) — a caller leaves the file untouched whenever it did not (a path
    past Windows' 260-character limit, or .act-local/backup blocked by a plain file, must never be
    followed by the overwrite)."""
    if backup_dir is None:
        return False
    target = backup_dir / dest_rel
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(dest_path, target)
        return target.stat().st_size == dest_path.stat().st_size
    except OSError:
        return False


def _report_reset_edits(root: Path, backup_dir: Path, reset: list[str]) -> Optional[Path]:
    """Files one inbox entry (docs/ai/inbox/, via entries.py) listing every locally-edited skill
    copy or role bridge sync_dependent_files() just reset or removed because the docs/ai/config.md
    value it depends on changed, so the edit is noticed rather than silently lost — the previous
    content is under `backup_dir`, and the entry points at docs/ai/local/ for an override that
    survives the next config change too. Returns the entry's path (for the caller's own commit
    tracking) or None on failure — best-effort: a broken inbox write must never fail the sync."""
    try:
        backup_label = backup_dir.relative_to(root).as_posix()
    except ValueError:
        backup_label = backup_dir.as_posix()
    body = (
        "A docs/ai/config.md value these files depend on (`tools`, or a role's row in the "
        "\"## Roles\" table) changed, and the following files had been edited locally. They were "
        "reset to the template's version (or removed, where the new value no longer calls for "
        f"them); the edited content is under `{backup_label}/<path>` (gitignored). For an edit "
        "that should survive future config changes, put it under `docs/ai/local/` instead — "
        "`docs/ai/local/skills/<name>/<file>` for a skill. An addition to a template role goes into the body of "
        "its bridge (`.claude/agents/<role>.md`), which no update replaces; a `<role>-high.md` the role's row "
        "or the template no longer calls for is removed with a backup like the files below, so put its "
        "addition back into the base bridge or into the variant once it exists again. An own role's addition "
        "goes into `docs/ai/local/agents/<role>.md` (a file there with a template role's name is skipped "
        "and never read).\n\n"
        + "\n".join(f"- `{rel}`" for rel in reset) + "\n"
    )
    try:
        path, _entry_id = entries.create_entry(
            root, "todo",
            "Locally edited files were reset by a config change",
            status="open", body=body,
        )
        return path
    except Exception:
        return None


def _list_part(label: str, items: list[str], brief: bool) -> str:
    """One "label: a, b, c" summary part — under `brief` (the session-start note) a long list
    shrinks to its count, so the note stays one readable line."""
    if brief and len(items) > 5:
        return f"{label}: {len(items)} files"
    return f"{label}: {', '.join(items)}"


def _own_copy_source(root: Path, entry: dict) -> Optional[Path]:
    """The live docs/ai/local/ source a tracked copy's lock entry points at, or None. A
    relative-looking "docs/ai/local/..." string can still escape that folder via "..", or (on
    Windows) via a second drive-absolute segment such as "C:/evil/path" silently replacing `root`
    in the "/" join below (confirmed: pathlib's Path.__truediv__ drops the left side when the right
    side is absolute) -- resolved first and checked to really land under docs/ai/local/."""
    source_rel = entry.get("source", "")
    if not source_rel or not source_rel.startswith("docs/ai/local/") or Path(source_rel).is_absolute():
        return None
    local_root = (root / "docs" / "ai" / "local").resolve()
    candidate = (root / source_rel).resolve()
    if candidate != local_root and local_root not in candidate.parents:
        return None
    return candidate if candidate.is_file() else None


def _skill_dir_active(new_init, dest_root: str, tools: list[str]) -> bool:
    gate = dict(getattr(new_init, "SKILL_TARGET_DIRS", ())).get(dest_root)
    check = getattr(new_init, "_skill_target_active", None)
    return True if check is None else bool(check(gate, tools))


def _dest_skill_dir(new_init, dest_rel: str) -> Optional[str]:
    for dest_root, _gate in getattr(new_init, "SKILL_TARGET_DIRS", ()):
        if dest_rel.startswith(dest_root + "/"):
            return dest_root
    return None


def _unedited(current: bytes, recorded_sha: Optional[str]) -> bool:
    return actlib.matches_lock_hash(current, recorded_sha)


def _write_bytes(dest_path: Path, data: bytes) -> bool:
    """Writes one copy; False instead of an exception on failure (one unwritable file must not
    stop the rest of the run, nor leave the files already written untracked)."""
    try:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)
        return True
    except OSError:
        return False


def _copy_data(new_init, root: Path, dest_rel: str, source_path: Path, tiers_data: dict, overrides: dict) -> bytes:
    """The bytes a copy should hold: the source, with a SKILL.md's reasoning field derived by the
    updated init.py (skill_copy_bytes()); plain bytes when that init.py predates it."""
    render = getattr(new_init, "skill_copy_bytes", None)
    if render is None:
        return source_path.read_bytes()
    return render(root, dest_rel, source_path, tiers_data, overrides)


def step_refresh_copies(
    root: Path, plan: bool, *, restore_paths: frozenset[str] = frozenset(),
    restore_dirs: frozenset[str] = frozenset(), backup_dir: Optional[Path] = None,
    brief: bool = False,
) -> tuple[str, dict[str, dict], list[str], list[Path]]:
    """Five cases per template-owned skill copy, exactly as the spec lists them: unchanged ->
    replaced; user-edited -> kept, reported; user-deleted -> left deleted (tracked in
    removed_by_user, same field init.py's lock skeleton already reserves for this); no longer
    shipped by the template (removed or renamed there) or no longer targeted (its tool left
    `tools`) -> the project's copy is deleted if it still matches what the template last shipped
    (the project never edited it), or kept and reported "no longer shipped, kept (edited)" if the
    project changed it since; new in the template -> created (or taken over, if a byte-identical
    file is already there — e.g. from an earlier run that stopped midway). Returns (summary,
    new_copies, reset_edited, removed): new_copies is what .act-lock.json's "copies" key should
    become, reset_edited lists the edited copies this run backed up and reset (see
    `restore_paths` below), removed the files it deleted (for the caller's commit).

    A skill the project's scope leaves out (docs/ai/config.md § Scope: `profile`, `exclude`;
    init.copy_targets() names none of its files) falls under the "no longer shipped" case, reported as
    "left out by profile/exclude": unedited copies are removed, edited ones kept; when the scope ends, the
    copies are new again and are created.

    A sixth case sits outside that list: a project's *own* skill (settings_load.py's
    write_unit_bridges() recorded its copies in the lock the same way, but init.py's
    copy_targets() deliberately never enumerates them — see that function's docstring). Such a
    copy's lock "source" points at a live docs/ai/local/skills/<name>/<file> — that is what tells
    it apart from a copy the template truly stopped shipping (confirmed 2026-09-22: without this
    check the first `update` after importing an own skill deleted it outright). Its copies follow
    the same tool gate as a template skill's: refreshed in every active SKILL_TARGET_DIRS
    folder, created in one that became active, removed (unedited only) from one that no longer is.

    `restore_paths`/`restore_dirs`: set by sync_dependent_files() to exactly
    the destinations and skill folders a moved `tools` value newly targets — empty for a plain call
    and for any other change, so every case above stays as it was. For those only, a user-deleted
    copy is recreated (its removed_by_user record cleared), and a user-edited one is backed up into
    `backup_dir` (_backup_file) and then reset to the template's version — or, if the backup did
    not land, left as it is and reported "kept (backup failed)". `brief` shortens long lists
    in the summary to a count (session start).

    If the updated template's init.py cannot be imported (see _import_fresh_init()), this step is
    aborted entirely rather than silently treating every copy as "no longer shipped" — that would
    drop every copy out of the lock and stop them from ever being refreshed again."""
    if plan:
        return (
            "would replace unchanged copies, keep edited ones (reported), leave deleted ones "
            "deleted unless a `tools` change newly targets them, create new ones",
            {}, [], [],
        )

    lock = actlib.read_lock()
    old_copies: dict[str, dict] = dict(lock.get("copies", {}))
    removed_by_user: list[str] = list(lock.get("removed_by_user", []))

    new_init = _import_fresh_init(root / ".act" / "scripts")
    if new_init is None:
        return "could not load copy_targets() from the updated template; copies left untouched", old_copies, [], []
    tools = _project_tools(root)
    new_specs: dict[str, Path] = dict(new_init.copy_targets(root, tools))
    copy_bases = {root / dest_root for dest_root, _ in getattr(new_init, "SKILL_TARGET_DIRS", ())}
    try:
        tiers_data = new_init.tiers.load_tiers(root)
        role_rows = new_init.tiers.read_role_overrides(root)
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
        print(f"note: tiers/role rows unreadable ({type(exc).__name__}: {exc}); skill copies written without reasoning")
        tiers_data, role_rows = {}, {}

    # A template skill the scope leaves out gets no copy, whatever the project's own override under
    # docs/ai/local/skills/<name>/ says: that folder only changes the skill's text, it does not bring
    # the skill back (init.copy_targets() leaves it out the same way).
    cut_skills = act_profile.read_cut(root).skills

    # A project's own skill gets a copy in every active skill folder, like a template skill.
    local_skills = (root / "docs" / "ai" / "local" / "skills").resolve()
    active_dirs = [d for d, _ in getattr(new_init, "SKILL_TARGET_DIRS", ()) if _skill_dir_active(new_init, d, tools)]
    restore = set(restore_paths)
    for entry in old_copies.values():
        own = _own_copy_source(root, entry)
        if own is None or local_skills not in own.parents:
            continue
        rel = own.relative_to(local_skills).as_posix()
        if rel.split("/")[0] in cut_skills or actlib.is_bytecode_cache(Path(rel)):
            continue  # a Python cache is gitignored, a copy of it would break `git add`
        for dest_root in active_dirs:
            dest = f"{dest_root}/{rel}"
            if dest not in new_specs:
                new_specs[dest] = own
                if dest_root in restore_dirs:
                    restore.add(dest)

    # Active packages replace or extend template skills: the copy's source is the package's (or the template's plus
    # the package's text), and a file a replacing package leaves out has no source. The template version is
    # never written over such a unit (package_load.py, the one place that knows).
    package_bytes: dict[str, Optional[bytes]] = {}
    try:
        import package_load  # deferred: only a project with packages gets here with anything to do
        package_bytes = package_load.skill_overrides(
            root, new_specs, lambda dest, src: _copy_data(new_init, root, dest, src, tiers_data, role_rows))
    except ImportError:
        package_bytes = {}
    for dest_rel, data in package_bytes.items():
        if data is None:
            new_specs.pop(dest_rel, None)

    def _data_of(dest_rel: str, source_path: Path) -> bytes:
        override = package_bytes.get(dest_rel)
        return override if override is not None else _copy_data(new_init, root, dest_rel, source_path, tiers_data, role_rows)

    new_copies: dict[str, dict] = {}
    replaced, kept, left_deleted, created, adopted, failed = [], [], [], [], [], []
    no_longer_shipped_removed, no_longer_shipped_kept = [], []
    cut_removed, cut_kept = [], []  # copies of a skill the scope leaves out (§ Scope), apart from the rest
    present_not_taken_over = []
    restored, restored_edited, backup_failed = [], [], []
    removed_paths: list[Path] = []

    def _record(dest_rel: str, source_path: Path, data: bytes) -> None:
        new_copies[dest_rel] = {"source": _copy_source_label(root, source_path), "sha256": actlib.lock_hash(data)}

    for dest_rel, old_entry in old_copies.items():
        source_path = new_specs.pop(dest_rel, None)
        dest_path = root / dest_rel
        if source_path is None:
            by_scope = len(dest_rel.split("/")) > 2 and dest_rel.split("/")[2] in cut_skills
            own = None if by_scope else _own_copy_source(root, old_entry)
            dest_root = _dest_skill_dir(new_init, dest_rel)
            if own is not None and (dest_root is None or _skill_dir_active(new_init, dest_root, tools)):
                source_path = own  # an own copy outside the usual layout: refreshed as before
            else:
                # the template stopped shipping this copy (removed, or renamed to a different
                # path), or its folder's tool left `tools` (for an own skill)
                if not dest_path.is_file():
                    continue  # already gone — nothing to remove, nothing left to track
                try:
                    unedited = _unedited(dest_path.read_bytes(), old_entry.get("sha256"))
                    if unedited:
                        dest_path.unlink()
                except OSError:
                    new_copies[dest_rel] = old_entry
                    failed.append(dest_rel)
                    continue
                if unedited:
                    _prune_empty_copy_dirs(dest_path, copy_bases, root)
                    (cut_removed if by_scope else no_longer_shipped_removed).append(dest_rel)
                    removed_paths.append(dest_path)
                else:
                    new_copies[dest_rel] = old_entry
                    (cut_kept if by_scope else no_longer_shipped_kept).append(dest_rel)
                continue
        try:
            data = _data_of(dest_rel, source_path)
        except OSError:
            new_copies[dest_rel] = old_entry
            failed.append(dest_rel)
            continue
        if not dest_path.is_file():
            if dest_rel in restore:
                # `tools` moved and newly targets this destination — recreate it and
                # drop any removed_by_user record instead of leaving it deleted forever.
                if not _write_bytes(dest_path, data):
                    failed.append(dest_rel)
                    continue
                _record(dest_rel, source_path, data)
                if dest_rel in removed_by_user:
                    removed_by_user.remove(dest_rel)
                restored.append(dest_rel)
                continue
            if dest_rel not in removed_by_user:
                removed_by_user.append(dest_rel)
            left_deleted.append(dest_rel)
            continue
        try:
            current = dest_path.read_bytes()
        except OSError:
            new_copies[dest_rel] = old_entry
            failed.append(dest_rel)
            continue
        if _unedited(current, old_entry.get("sha256")):
            if actlib.fold_crlf(current) != actlib.fold_crlf(data):
                if not _write_bytes(dest_path, data):
                    new_copies[dest_rel] = old_entry
                    failed.append(dest_rel)
                    continue
                replaced.append(dest_rel)
            _record(dest_rel, source_path, data)
        elif actlib.fold_crlf(current) == actlib.fold_crlf(data):
            # already what this update would write, only the recorded hash is stale: take the
            # hash over, the copy is neither kept nor replaced
            _record(dest_rel, source_path, data)
        elif dest_rel in restore:
            # Same trigger, for a locally-edited copy — reset only after the edit is
            # safely backed up; sync_dependent_files() files one inbox entry for the run.
            if not _backup_file(backup_dir, dest_rel, dest_path):
                new_copies[dest_rel] = old_entry
                backup_failed.append(dest_rel)
                continue
            if not _write_bytes(dest_path, data):
                new_copies[dest_rel] = old_entry
                failed.append(dest_rel)
                continue
            _record(dest_rel, source_path, data)
            restored_edited.append(dest_rel)
        else:
            new_copies[dest_rel] = old_entry
            kept.append(dest_rel)

    for dest_rel, source_path in new_specs.items():
        if dest_rel in removed_by_user and dest_rel not in restore:
            continue  # the project deliberately removed this one before; do not resurrect it
        dest_path = root / dest_rel
        try:
            data = _data_of(dest_rel, source_path)
            existing = dest_path.read_bytes() if dest_path.is_file() else None
        except OSError:
            failed.append(dest_rel)
            continue
        if existing is not None:
            if actlib.fold_crlf(existing) == actlib.fold_crlf(data):
                # byte-identical already — e.g. written by an earlier run that stopped midway
                _record(dest_rel, source_path, data)
                adopted.append(dest_rel)
                continue
            # something is already there that this run did not put there — leave it, but say so
            present_not_taken_over.append(dest_rel)
            continue
        if not _write_bytes(dest_path, data):
            failed.append(dest_rel)
            continue
        _record(dest_rel, source_path, data)
        if dest_rel in removed_by_user:
            removed_by_user.remove(dest_rel)
        created.append(dest_rel)

    if sorted(set(removed_by_user)) != sorted(set(lock.get("removed_by_user", []))):
        # written only when it changed ("nothing to change" must leave the lock untouched)
        actlib.write_lock({"removed_by_user": sorted(set(removed_by_user))})

    parts = []
    for label, items in (
        ("replaced", replaced),
        ("kept (edited locally)", kept),
        ("left deleted", left_deleted),
        ("restored (value changed)", restored),
        ("reset, edit backed up (value changed)", restored_edited),
        ("kept (backup failed)", backup_failed),
        ("no longer shipped, removed", no_longer_shipped_removed),
        ("no longer shipped, kept (edited)", no_longer_shipped_kept),
        ("left out by profile/exclude, removed", cut_removed),
        ("left out by profile/exclude, kept (edited)", cut_kept),
        ("created", created),
        ("taken over (identical)", adopted),
        ("present, not taken over", present_not_taken_over),
        ("failed, left as it was", failed),
    ):
        if items:
            parts.append(_list_part(label, items, brief))
    return ("; ".join(parts) if parts else "no changes to template-owned copies"), new_copies, restored_edited, removed_paths


_BRIDGE_DERIVED_LINE_RE = re.compile(r"(model|effort|tier|reasoning)\s*:")
# a Copilot agent file's lines tiers.py re-derives: the model list and the effort
_COPILOT_DERIVED_LINE_RE = re.compile(r"(model|models|reasoning-effort|tier|reasoning)\s*:")


def _bridge_core(text: str, drop: tuple[str, ...] = (), copilot: bool = False) -> str:
    """A role bridge's text minus what changes on its own: the `model:`/`effort:` frontmatter
    lines tiers.py re-derives at every session start and update (a Copilot file: `model:`,
    `models:`, `reasoning-effort:`), the `tier:`/`reasoning:` lines an
    unresolved bridge still carries, and line endings. What is left differs from the template's
    rendering only where a person edited the file."""
    derived = _COPILOT_DERIVED_LINE_RE if copilot else _BRIDGE_DERIVED_LINE_RE
    text = text.replace("\r\n", "\n")
    match = re.match(r"---\n(.*?\n)---\n", text, re.S)
    if not match:
        return text
    kept = [line for line in match.group(1).splitlines(keepends=True)
            if not derived.match(line)
            and not any(line.startswith(f"{key}:") for key in drop)]
    return "---\n" + "".join(kept) + "---\n" + text[match.end():]


def _bridge_edited(
    new_init, root: Path, dest_path: Path, role: str, source_path: Optional[Path], variant: bool,
    tiers_data: dict, overrides: dict, ignore_package_blocks: bool = False,
) -> bool:
    """Whether an existing role bridge differs from what init.py's write_agent_bridge_file() renders
    for it under `overrides` (the Roles table it was generated from), compared via _bridge_core().
    With `ignore_package_blocks` the blocks a package appended (marked) do not count as an edit.
    Unreadable, or no source to render from, counts as edited — the safe side: it gets backed up
    before anything happens to it."""
    if source_path is None:
        return True
    try:
        dest_rel = dest_path.relative_to(root).as_posix()
    except ValueError:
        dest_rel = dest_path.name
    copilot = new_init.bridge_target_parts(dest_rel)[0] == "copilot"
    try:
        current = dest_path.read_text(encoding="utf-8")
        if ignore_package_blocks:
            current = re.sub(r"\n<!-- act:package ([a-z][a-z0-9-]*) -->\n.*?\n<!-- /act:package \1 -->\n", "", current,
                             flags=re.S)
        with actlib.scratch_dir("bridge-check", root) as tmp:
            if copilot:
                # init.py picks the Copilot format from the destination's place under the project
                # root, so the reference is written to the same relative place under the scratch folder
                reference_path = tmp / dest_rel
                new_init.write_agent_bridge_file(
                    role, source_path, reference_path, False, tmp, tiers_data, overrides, variant, None,
                )
            else:
                reference_path = tmp / dest_path.name
                new_init.write_agent_bridge_file(
                    role, source_path, reference_path, False, root, tiers_data, overrides, variant, None,
                )
            reference = reference_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return True
    # A variant whose model is unresolvable under `overrides` renders verbatim, without its
    # "-high" name/description/variant-of — those three lines then say nothing about an edit.
    drop = ("name", "description", "variant-of") if variant and "variant-of:" not in reference else ()
    core = _bridge_core(current, drop, copilot)
    if core == _bridge_core(reference, drop, copilot):
        return False
    if copilot and not variant:
        # a Copilot file written before its bridge had `copilot-description` carries the bridge's
        # plain description: that alone is no edit
        try:
            fields, _, _ = new_init.tiers.split_frontmatter(source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            return True
        wanted = fields.get(new_init.COPILOT_DESCRIPTION_KEY, "").strip()
        plain = fields.get("description")
        quote = new_init.tiers.frontmatter.quote_value
        if wanted and plain is not None:
            old_line, new_line = f"description: {quote(wanted)}\n", f"description: {quote(plain)}\n"
            return core != _bridge_core(reference.replace(old_line, new_line, 1), drop, copilot)
    return True


def _in_git_history(root: Path, rel: str) -> bool:
    """Whether `rel` was ever committed — a missing role bridge that was, and that no snapshot or
    lock entry explains otherwise, was deleted by the project, not never created (fallback for
    a checkout without .act-local/last-applied.json yet). Single-path convenience wrapper around
    _paths_in_git_history() below — prefer that one for more than a handful of paths (one
    `git log`
    call for the whole set instead of one per path)."""
    return bool(_paths_in_git_history(root, [rel]))


def _paths_in_git_history(root: Path, rels: list[str]) -> set[str]:
    """Which of `rels` were ever committed, found with a single `git log` call across all of them
    instead of one call per path — step_new_role_bridges() below can otherwise ask this
    once per missing role bridge. A commit touching any of `rels` lists every path it touched
    under `--name-only`; intersecting that combined output with `rels` is enough to answer "ever
    committed" for each one, without needing to know *which* commit did it."""
    if not rels:
        return set()
    rel_set = set(rels)
    found: set[str] = set()
    for group in _path_chunks(rels):
        try:
            result = _git(["-c", "core.quotepath=false", "log", "--format=", "--name-only", "--", *group], cwd=root, check=False)
        except (OSError, ValueError):
            return set()
        if result.returncode != 0:
            return set()
        found |= {line for line in result.stdout.splitlines() if line in rel_set}
    return found


def _role_bridge_targets(new_init, root: Path, tools: list[str]) -> tuple[dict[str, Path], dict[str, Path]]:
    """(base targets, "-high" variant targets) from the given init module — see init.py's
    agent_bridge_targets()/agent_bridge_variant_targets()."""
    return (
        dict(new_init.agent_bridge_targets(root, tools)),
        dict(new_init.agent_bridge_variant_targets(root, tools)),
    )


# The tools whose role files this module keeps: init.py's agent_bridge_targets() keys, one folder each
# (.claude/agents/<role>.md, .github/agents/<role>.agent.md).
ROLE_TOOLS = ("claude-code", "copilot")


def _bridge_dest(new_init, tool: str, role: str, variant: bool) -> str:
    """The destination (project-relative, `/`-separated) of `tool`'s role file for `role`, or for its
    "-high" variant: the inverse of init.py's bridge_target_parts()."""
    name = f"{role}-high" if variant else role
    if tool == "copilot":
        return f"{new_init.COPILOT_AGENTS_DIR}/{name}{new_init.tiers.COPILOT_AGENT_SUFFIX}"
    return f"{new_init.CLAUDE_AGENTS_DIR}/{name}.md"


def _role_of_dest(new_init, dest_rel: str, variant: bool) -> str:
    """The role a role-file destination belongs to, whatever its tool; a variant's name loses `-high`."""
    name = new_init.bridge_target_parts(dest_rel)[1]
    return name[: -len("-high")] if variant else name


def step_new_role_bridges(
    root: Path, plan: bool, notes: Optional[list[str]] = None, *,
    changed_roles: frozenset[str] = frozenset(), force_tools: frozenset[str] = frozenset(),
    old_overrides: Optional[dict[str, dict[str, str]]] = None,
    known: frozenset[str] = frozenset(), backup_dir: Optional[Path] = None, brief: bool = False,
    returning_roles: frozenset[str] = frozenset(),
    changed_by_tool: Optional[dict[str, frozenset[str]]] = None,
) -> tuple[str, list[Path], list[str], bool]:
    """Creates a bridge for any role new since the last update, and a "-high" variant for any
    applicable role — new or already existing — that does not have one yet.
    An existing .claude/agents/<name>.md or .github/agents/<name>.agent.md (base or variant) is
    otherwise never touched here; its `model`/`effort` frontmatter (Copilot: the model list) is
    refreshed separately, by step_refresh_role_frontmatter() below. Everything below holds for each
    tool's folder on its own.

    A missing bridge the project deleted stays deleted (same rule as a skill copy): it is
    recorded in .act-lock.json's removed_by_user as soon as it is recognised as deleted — already
    listed there, in the last snapshot's "bridges" (`known`, see sync_dependent_files()), or ever
    committed (_in_git_history) — and only a missing bridge none of those explain is created as new.

    For a role in `changed_roles` (its row in docs/ai/config.md § Roles changed since the last
    snapshot — or every role of a tool in `force_tools`, the tools that just joined `tools`), its
    bridges follow the new value: a missing one is recreated and its removed_by_user record
    dropped; an edited one (compared against the rendering under `old_overrides`, the table it was
    generated from — see _bridge_edited()) is backed up into `backup_dir` and regenerated, or left
    as it is and reported "kept (backup failed)" if the backup did not land; a template-generated
    "-high" variant (frontmatter `variant-of: <role>`) the new value no longer calls for is removed
    the same way — as is one whose role's bridge no longer declares a variant at all (`high-variant:`
    in .act/bridges/agents/<role>.md), changed or not; a project's own "...-high" role without that
    field is never touched. `changed_by_tool`, if given, narrows `changed_roles` per tool to the roles
    whose row moved in a cell that applies to that tool (_changed_roles_by_tool()); without it every
    tool follows `changed_roles`.

    A Copilot target next to which `<name>.md` stands counts as present, like an existing target:
    init.py leaves it alone and that is no failure.

    A role in `returning_roles` (the scope that cut it ended, docs/ai/config.md § Scope) gets its missing
    bridges back: the scope removed them, so being absent says nothing about the project — the `known`
    snapshot and the git history, which read a missing bridge as "deleted by the project", are not asked.
    A bridge the project deleted *before* the cut is in removed_by_user (_remove_cut_role_bridges
    records it when the cut starts) and stays deleted; an existing bridge is not touched.

    `notes`, if given, collects messages the same way step_fetch() above does. Returns (summary,
    touched_paths, reset_or_removed_edited, had_failure) — the last one true when a bridge that
    should have been created or refreshed could not be written (an OSError/UnicodeDecodeError from
    write_agent_bridge_file, independent of whether `notes` was given): sync_dependent_files() uses
    it to skip writing its snapshot on such a run, so the failed bridge is retried on
    the next comparison instead of silently counting as already applied."""
    if plan:
        return (
            "would create bridges for roles new since the last update, and any missing "
            "'-high' variant, remove generated variants their template role no longer declares, "
            "leaving existing and deleted files untouched unless their role's "
            "row in docs/ai/config.md changed",
            [], [], False,
        )

    new_init = _import_fresh_init(root / ".act" / "scripts")
    if new_init is None:
        return "could not load agent_bridge_targets() from the updated template", [], [], True
    tools = _project_tools(root)
    base_targets, variant_targets = _role_bridge_targets(new_init, root, tools)
    targets = {**base_targets, **variant_targets}
    tiers_data = new_init.tiers.load_tiers(root)
    overrides = new_init.tiers.read_role_overrides(root, notes=notes)
    reference_overrides = overrides if old_overrides is None else old_overrides
    lock = actlib.read_lock()
    removed_by_user: list[str] = list(lock.get("removed_by_user", []))
    owned = _package_owned(root)  # copies of active packages: neither created, reset, removed nor booked as deleted here

    created, restored, reset, left_deleted, kept_failed, dropped = [], [], [], [], [], []
    touched: list[Path] = []
    had_failure = False

    def _role_of(dest_rel: str) -> str:
        return _role_of_dest(new_init, dest_rel, dest_rel in variant_targets)

    def _tool_of(dest_rel: str) -> str:
        return new_init.bridge_target_parts(dest_rel)[0]

    def _changed(tool: str, role: str) -> bool:
        return role in (changed_roles if changed_by_tool is None else changed_by_tool.get(tool, frozenset()))

    def _present(dest_rel: str) -> bool:
        """The target exists, or (Copilot) the project's own `<name>.md` stands next to it."""
        dest = root / dest_rel
        if dest.is_file():
            return True
        suffix = new_init.tiers.COPILOT_AGENT_SUFFIX
        if _tool_of(dest_rel) != "copilot" or not dest.name.endswith(suffix):
            return False
        return dest.with_name(dest.name[: -len(suffix)] + ".md").is_file()

    # Precompute which missing bridges need the git-history fallback, then ask once
    # for the whole batch rather than once per file inside the loop below — the loop's own
    # branching (is_file/follows_value/removed_by_user/known) is deterministic ahead of time,
    # since none of it depends on state the loop itself mutates.
    _needs_git_check = [
        dest_rel for dest_rel in sorted(targets)
        if not _present(dest_rel) and dest_rel not in owned
        and not (_tool_of(dest_rel) in force_tools or _changed(_tool_of(dest_rel), _role_of(dest_rel))
                 or _role_of(dest_rel) in returning_roles
                 or (dest_rel in variant_targets and f"{_role_of(dest_rel)}-high" in returning_roles))
        and dest_rel not in removed_by_user and dest_rel not in known
    ]
    _history_hits = _paths_in_git_history(root, _needs_git_check)

    for dest_rel, source_path in sorted(targets.items()):
        if dest_rel in owned:
            continue
        dest_path = root / dest_rel
        role = _role_of(dest_rel)
        variant = dest_rel in variant_targets
        follows_value = _tool_of(dest_rel) in force_tools or _changed(_tool_of(dest_rel), role)
        if _present(dest_rel):
            # An existing bridge is never re-created, edited or not: the only part of it that hangs
            # on the role's value is the `model`/`effort` pair, which step_refresh_role_frontmatter()
            # and every session start re-derive in place — a project's own text in it survives
            # (see tiers.py's refresh_project_bridge_frontmatter(), t27/tier_test.sh).
            continue
        elif follows_value:
            bucket = restored
        elif dest_rel in removed_by_user or (
                role not in returning_roles and not (variant and f"{role}-high" in returning_roles)
                and (dest_rel in known or dest_rel in _history_hits)):
            if dest_rel not in removed_by_user:
                removed_by_user.append(dest_rel)
            left_deleted.append(dest_rel)
            continue
        else:
            bucket = created
        try:
            _message, ok = new_init.write_agent_bridge_file(
                role, source_path, dest_path, False, root, tiers_data, overrides, variant, notes,
            )
        except (OSError, UnicodeDecodeError) as exc:
            if notes is not None:
                notes.append(f"{dest_rel}: skipped, could not create ({exc.__class__.__name__})")
            had_failure = True
            continue
        if ok:
            bucket.append(dest_rel)
            touched.append(dest_path)
            if dest_rel in removed_by_user:
                removed_by_user.remove(dest_rel)
        else:
            had_failure = True

    # A template-generated "-high" variant the role no longer calls for: its bridge declares none
    # (`high-variant:` absent — checked for every role, changed or not), or the role's new value
    # rules it out (e.g. the role moved to tier "expert", or to the top reasoning step — changed
    # roles only).
    undeclared_removed: list[str] = []
    for tool in (t for t in ROLE_TOOLS if t in tools):
        tool_bases = {rel: src for rel, src in base_targets.items() if _tool_of(rel) == tool}
        changed = {_role_of(rel) for rel in targets if _tool_of(rel) == tool} if tool in force_tools \
            else {r for r in changed_roles if _changed(tool, r)}
        undeclared: set[str] = set()
        for base_rel, base_src in tool_bases.items():
            try:
                base_fields, _body, _order = new_init.tiers.split_frontmatter(base_src.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
            if not new_init.bridge_wants_variant(root, base_src, base_fields):
                changed.add(_role_of(base_rel))
                undeclared.add(_role_of(base_rel))
        for role in sorted(changed):
            dest_rel = _bridge_dest(new_init, tool, role, True)
            dest_path = root / dest_rel
            if dest_rel in targets or dest_rel in owned or not dest_path.is_file():
                continue
            try:
                fields, _body, _order = new_init.tiers.split_frontmatter(dest_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
            if fields.get("variant-of") != role:
                continue  # a project's own "...-high" role, not a generated variant
            source_path = tool_bases.get(_bridge_dest(new_init, tool, role, False))
            edited = _bridge_edited(new_init, root, dest_path, role, source_path, True, tiers_data, reference_overrides)
            if edited and not _backup_file(backup_dir, dest_rel, dest_path):
                kept_failed.append(dest_rel)
                had_failure = True
                continue
            try:
                dest_path.unlink()
            except OSError:
                continue
            dropped.append(dest_rel)
            touched.append(dest_path)
            if edited:
                reset.append(dest_rel)
                if role in undeclared:
                    undeclared_removed.append(dest_rel)

    if sorted(set(removed_by_user)) != sorted(set(lock.get("removed_by_user", []))):
        # written only when it changed ("nothing to change" must leave the lock untouched)
        actlib.write_lock({"removed_by_user": sorted(set(removed_by_user))})

    parts = [
        _list_part(label, items, brief) for label, items in (
            ("created", created),
            ("restored (value changed)", restored),
            ("reset, edit backed up (value changed)", [r for r in reset if r not in undeclared_removed]),
            ("removed, edit backed up (its role no longer has a variant)", undeclared_removed),
            ("removed (no longer applies)", dropped),
            ("left deleted", left_deleted),
            ("kept (backup failed)", kept_failed),
        ) if items
    ]
    return ("; ".join(parts) if parts else "no new roles or variants"), touched, reset, had_failure


# ---------------------------------------------------------------------------
# sync_dependent_files() — a docs/ai/config.md value that files depend on
# (`tools` for skill copies and, via `claude-code`, role bridges; a role's row in the "## Roles"
# table for that role's bridges) gets its dependent files installed after the fact by whichever
# mechanism notices the change first — update.py or the next session start — compared against the
# snapshot in .act-local/last-applied.json. Without a change, a deleted file stays deleted.
# ---------------------------------------------------------------------------

def _remove_role_bridges(
    new_init, root: Path, old_tools: list[str], old_roles: dict, brief: bool,
    left: tuple[str, ...] = ("claude-code",),
) -> tuple[Optional[str], list[Path]]:
    """A tool in `left` (`claude-code` or `copilot`) left `tools` (decided 2026-09-24): its role
    bridges go the way of its skill copies — every bridge of that tool the old `tools` value targeted
    is removed if unedited (_bridge_edited against the Roles table it was generated from), and left in
    place and reported if edited. The other tool's role files are not looked at. Returns (summary part
    or None, removed paths)."""
    base_targets, variant_targets = _role_bridge_targets(new_init, root, old_tools)
    tiers_data = new_init.tiers.load_tiers(root)
    removed: dict[str, list[str]] = {tool: [] for tool in left}
    kept: dict[str, list[str]] = {tool: [] for tool in left}
    removed_paths: list[Path] = []
    for dest_rel, source_path in sorted({**base_targets, **variant_targets}.items()):
        tool = new_init.bridge_target_parts(dest_rel)[0]
        if tool not in left:
            continue
        dest_path = root / dest_rel
        if not dest_path.is_file():
            continue
        variant = dest_rel in variant_targets
        role = _role_of_dest(new_init, dest_rel, variant)
        if _bridge_edited(new_init, root, dest_path, role, source_path, variant, tiers_data, old_roles):
            kept[tool].append(dest_rel)
            continue
        try:
            dest_path.unlink()
        except OSError:
            kept[tool].append(dest_rel)
            continue
        removed[tool].append(dest_rel)
        removed_paths.append(dest_path)
    parts = []
    for tool in left:
        if removed[tool]:
            parts.append(_list_part(f"{tool} left tools, removed", removed[tool], brief))
        if kept[tool]:
            parts.append(_list_part(f"{tool} left tools, kept (edited)", kept[tool], brief))
    return ("; ".join(parts) or None), removed_paths


def _remove_cut_role_bridges(
    new_init, root: Path, tools: list[str], roles: frozenset[str], old_roles: dict, brief: bool,
    known: frozenset[str] = frozenset(),
) -> tuple[Optional[str], list[Path]]:
    """The scope (§ Scope: `profile`, `exclude`) now cuts these template roles: their bridges and
    "-high" variants under .claude/agents/ and .github/agents/ are removed if unedited (_bridge_edited
    against the Roles table they were generated from), left in place and reported if edited. A project's own role is
    never in `roles`. A bridge of these roles that is already missing was deleted by the project (it is in
    `known`, the snapshot's list of bridges that existed, or was committed once): it is entered in
    removed_by_user, so it stays deleted when the scope ends and the role returns. Returns (summary
    part or None, removed paths)."""
    base_targets = dict(new_init.agent_bridge_targets(root, tools, False))
    variant_targets = dict(new_init.agent_bridge_variant_targets(root, tools, False))
    tiers_data = new_init.tiers.load_tiers(root)
    removed, kept, absent = [], [], []
    removed_paths: list[Path] = []
    for dest_rel, source_path in sorted({**base_targets, **variant_targets}.items()):
        variant = dest_rel in variant_targets
        role = _role_of_dest(new_init, dest_rel, variant)
        dest_path = root / dest_rel
        if role not in roles and not (variant and f"{role}-high" in roles):  # the role, or its variant alone
            continue
        if not dest_path.is_file():
            absent.append(dest_rel)
            continue
        if _bridge_edited(new_init, root, dest_path, role, source_path, variant, tiers_data, old_roles, True):
            kept.append(dest_rel)
            continue
        try:
            dest_path.unlink()
        except OSError:
            kept.append(dest_rel)
            continue
        removed.append(dest_rel)
        removed_paths.append(dest_path)
    if absent:
        deleted = [rel for rel in absent if rel in known]
        deleted += _paths_in_git_history(root, [rel for rel in absent if rel not in known])
        recorded = list(actlib.read_lock().get("removed_by_user", []))
        if deleted and not set(deleted) <= set(recorded):
            actlib.write_lock({"removed_by_user": sorted(set(recorded) | set(deleted))})
    parts = []
    if removed:
        parts.append(_list_part("left out by profile/exclude, removed", removed, brief))
    if kept:
        parts.append(_list_part("left out by profile/exclude, kept (edited)", kept, brief))
    return ("; ".join(parts) or None), removed_paths


def _render_tool_bridge(new_init, root: Path, key: str, spec: dict) -> Optional[str]:
    """The text init.py would write for a tool-gated BRIDGES entry into an empty project — the
    reference a removal compares against. None if it cannot be rendered."""
    src = root / ".act" / "bridges" / key
    try:
        with actlib.scratch_dir("bridge-render", root) as tmp:
            dest = tmp / Path(spec["dest"]).name
            if spec["kind"] == "json-merge":
                new_init._merge_settings_hooks(src, dest, False, None)
            else:
                new_init._write_text_file(src, dest, {}, False, None)
            return dest.read_text(encoding="utf-8") if dest.is_file() else None
    except (OSError, ValueError):
        return None


def _apply_copilot_hooks(
    root: Path, wanted: bool, generated: dict, why_gone: str = "", copilot_stays: bool = False,
) -> tuple[Optional[str], list[Path]]:
    """Brings .github/hooks/act.json (actlib.COPILOT_HOOKS_FILE) to what `tools` calls for, `wanted` being
    actlib.copilot_hooks_wanted(): the file is a whole generated file (no merge), and the hash recorded for it in
    `generated` (the lock's map of generated hashes, updated here, written by the caller) tells the owner's changes
    from an untouched copy.
    Wanted: written when missing, rewritten when an untouched earlier generation (template moved on), left and
    reported when the owner changed it; neither written nor renewed (and reported) while .claude/settings.json
    still carries the template's hooks, which Copilot runs as well; an existing current file is not deleted for
    that. Not wanted: removed when it is the generated form or an untouched earlier one, left and reported when
    the owner changed it (`why_gone` names the tools change in the message; `copilot_stays` adds that its hooks
    now run twice). Returns (message or None when nothing happened, touched paths)."""
    rel = actlib.COPILOT_HOOKS_FILE
    dest = root / rel
    try:
        reference = actlib.copilot_hooks_text(root)
    except (OSError, ValueError):
        reference = None  # source unreadable: nothing can be written; an untouched copy can still be removed by its hash
    state = actlib.copilot_hooks_state(root, reference)
    try:
        if wanted:
            if reference is None:
                return (f"{rel}: not written, .act/bridges/{actlib.HOOKS_BRIDGE_NAME} is unusable"
                        if state == "missing" else None), []
            if state == "current":
                if generated.get(rel) != actlib.generated_hash(dest):
                    generated[rel] = actlib.generated_hash(dest)  # records an untracked copy, so a later renewal is safe
                return None, []
            if state == "changed":
                return f"{rel}: kept, changed by the owner (differs from the form generated for Copilot)", []
            if actlib.claude_settings_carry_hooks(root):
                return f"{rel}: {actlib.COPILOT_HOOKS_HELD_BACK}", []
            actlib.write_text_lf(dest, reference)
            generated[rel] = actlib.generated_hash(dest)
            return f"{rel}: {'created' if state == 'missing' else 'renewed'}", [dest]
        if state == "missing":
            generated.pop(rel, None)
            return None, []
        if state == "changed":
            twice = "; its hooks now run twice under Copilot" if copilot_stays else ""
            return f"{rel}: kept, changed by the owner ({why_gone}){twice}", []
        dest.unlink()
        generated.pop(rel, None)
        return f"{rel}: removed ({why_gone})", [dest]
    except (OSError, ValueError) as exc:
        return f"{rel}: failed ({exc.__class__.__name__}), left as it was", []


def _sync_tool_bridges(
    new_init, root: Path, old_tools: list[str], new_tools: list[str],
) -> tuple[list[str], list[Path]]:
    """The BRIDGES entries init.py gates on a tool (CLAUDE.md — "verbatim" — and
    .claude/settings.json's hook entries — "json-merge" — both on `claude-code`) follow that tool
    in `tools`: created (hook entries merged) when it joins; removed when it leaves, but only if
    the file is still exactly what init.py generates (or what the lock's `generated` map last recorded) —
    otherwise left in place and reported. Returns (summary parts, touched paths)."""
    bridges = getattr(new_init, "BRIDGES", {})
    recorded = actlib.read_generated(root)
    generated: dict = dict(recorded)
    parts: list[str] = []
    touched: list[Path] = []
    for key, spec in bridges.items():
        tool = spec.get("tool")
        if tool is None or spec.get("kind") not in ("verbatim", "json-merge"):
            continue
        dest_rel = spec["dest"]
        dest = root / dest_rel
        src = root / ".act" / "bridges" / key
        try:
            if tool in new_tools and tool not in old_tools:
                if spec["kind"] == "json-merge":
                    message, changed = new_init._merge_settings_hooks(src, dest, False, root)
                else:
                    message, changed = new_init._write_text_file(src, dest, {}, False, root)
                    if changed:
                        generated[dest_rel] = actlib.generated_hash(dest)
                if changed:
                    parts.append(f"{dest_rel}: created ({tool} joined tools)")
                    touched.append(dest)
            elif tool in old_tools and tool not in new_tools and dest.is_file():
                current = dest.read_text(encoding="utf-8")
                reference = _render_tool_bridge(new_init, root, key, spec)
                booked_settings = (actlib._read_json(root / ".act-lock.json") or {}).get(actlib.SETTINGS_BOOKED_KEY)
                if spec["kind"] == "json-merge" and isinstance(booked_settings, dict) \
                        and booked_settings.get(actlib.ARTIFACT_SETTING) is False:
                    # an enableArtifact: false the mechanism booked itself, still as it set it, is not
                    # an edit by the project (a value the project changed counts as an edit)
                    try:
                        parsed = json.loads(current)
                        if isinstance(parsed, dict) and parsed.get(actlib.ARTIFACT_SETTING) is False:
                            parsed.pop(actlib.ARTIFACT_SETTING)
                            current = json.dumps(parsed, indent=2, ensure_ascii=False) + "\n"
                    except ValueError:
                        pass
                same = (reference is not None and current.replace("\r\n", "\n") == reference.replace("\r\n", "\n")) \
                    or actlib.generated_unchanged(dest, generated.get(dest_rel, ""))
                if same:
                    dest.unlink()
                    generated.pop(dest_rel, None)
                    if spec["kind"] == "json-merge" and isinstance(booked_settings, dict):
                        actlib.write_settings_booking(
                            root, {k: v for k, v in booked_settings.items() if k != actlib.ARTIFACT_SETTING})
                    parts.append(f"{dest_rel}: removed ({tool} left tools)")
                    touched.append(dest)
                else:
                    parts.append(f"{dest_rel}: kept, edited ({tool} left tools)")
        except (OSError, ValueError) as exc:
            parts.append(f"{dest_rel}: failed ({exc.__class__.__name__}), left as it was")
    # .github/hooks/act.json follows `tools` as a whole: there while `copilot` is in and `claude-code` is not
    wanted_before, wanted_now = actlib.copilot_hooks_wanted(old_tools), actlib.copilot_hooks_wanted(new_tools)
    if wanted_before != wanted_now:
        # the reason names every change of `tools` behind the removal; "run twice" only where copilot stays
        reasons = (["copilot left tools"] if "copilot" in old_tools and "copilot" not in new_tools else []) \
            + (["claude-code joined tools"] if "claude-code" in new_tools and "claude-code" not in old_tools else [])
        message, hooks_touched = _apply_copilot_hooks(
            root, wanted_now, generated, ", ".join(reasons), copilot_stays="copilot" in new_tools)
        if message:
            parts.append(message)
        touched.extend(hooks_touched)
    if generated != recorded:
        actlib.write_generated(generated, root)
    return parts, touched


def _read_tools(root: Path) -> tuple[Optional[list[str]], Optional[str]]:
    """(normalized `tools`, None) — or (None, problem) when nothing may be synced from the row:
    docs/ai/config.md unreadable or without a `tools` row (read as "no tools", it would remove
    every skill copy), or an id actlib.KNOWN_TOOLS does not know (a typo such as "claude code"
    would otherwise read as "claude-code left" and remove the whole Claude integration)."""
    path = root / "docs" / "ai" / "config.md"
    try:
        path.read_text(encoding="utf-8")
        config = actlib.read_config()
    except (OSError, ValueError):
        return None, "docs/ai/config.md is not readable"
    if "tools" not in config:
        return None, "docs/ai/config.md has no `tools` row"
    raw = [t for t in config["tools"].split(",") if t.strip()]
    unknown = sorted({t.strip() for t in raw if actlib.normalize_tool(t) not in actlib.KNOWN_TOOLS})
    if unknown:
        return None, f"docs/ai/config.md `tools` holds unknown id(s): {', '.join(unknown)}"
    return sorted({actlib.normalize_tool(t) for t in raw}), None


def _dependent_values(root: Path) -> tuple[Optional[dict], Optional[str]]:
    """The docs/ai/config.md values the dependent files hang on, for the snapshot comparison:
    `tools`, every role's complete Roles-table entry (tier/reasoning/model — each of them decides
    whether a "-high" variant exists and what the bridge's frontmatter says, init.py's
    agent_bridge_variant_targets()) and `cut`, the template skills and roles the scope
    (§ Scope: `profile`, `exclude`) leaves out. (None, problem) when `tools` cannot be used
    (_read_tools)."""
    tools, problem = _read_tools(root)
    if tools is None:
        return None, problem
    try:
        roles = tiers.read_role_overrides(root)
    except Exception:
        roles = {}
    return {"tools": tools, "roles": roles, "cut": act_profile.snapshot_value(act_profile.read_cut(root))}, None


def _valid_snapshot(last: Optional[dict]) -> bool:
    """The `applied` record comes from a versioned, hand-editable file — only a well-formed
    one counts as a snapshot; anything else is treated like none at all."""
    if not isinstance(last, dict):
        return False
    tools, roles = last.get("tools"), last.get("roles")
    return (
        isinstance(tools, list) and all(isinstance(t, str) for t in tools)
        and isinstance(roles, dict)
        and all(isinstance(entry, dict) and all(
            isinstance(v, str) or (isinstance(v, list) and all(isinstance(item, str) for item in v))
            for v in entry.values()) for entry in roles.values())
    )


def _write_snapshot(root: Path, current: dict, new_init=None) -> None:
    """Records `current` in .act-lock.json § applied, and the role bridges present under it in
    .act-local/cache.json § known_bridges — the files a later run reads as "known", so a missing one
    of them was deleted by the project (only files that exist, never mere targets). Per
    checkout on purpose: a fresh clone falls back to the git history (_in_git_history)."""
    actlib.write_last_applied(dict(current))
    new_init = new_init if new_init is not None else _import_fresh_init(root / ".act" / "scripts")
    if new_init is not None:
        try:
            base_targets, variant_targets = _role_bridge_targets(new_init, root, current["tools"])
            actlib.write_cache({"known_bridges": sorted(
                rel for rel in set(base_targets) | set(variant_targets) if (root / rel).is_file()
            )})
        except (OSError, UnicodeDecodeError, ValueError):
            pass


def record_applied(root: Path) -> bool:
    """For init.py: records the freshly created project's values as its first snapshot, so the first
    session start already has something to compare against without writing the lock itself.
    Returns whether a snapshot was written."""
    current, _problem = _dependent_values(root)
    if current is None:
        return False
    _write_snapshot(root, current)
    return True


def _sync_note_once(problem: Optional[str]) -> None:
    """One session-start note per distinct problem, remembered per checkout in
    .act-local/cache.json — never in the versioned lock."""
    cache = actlib.read_cache()
    if cache.get("sync_note") == problem:
        return
    actlib.write_cache({"sync_note": problem})
    if problem:
        print(f"[act] note: {problem} -- skill copies, CLAUDE.md and role bridges left untouched until it is fixed")


def _changed_roles_by_tool(old_roles: dict, new_roles: dict) -> dict[str, frozenset[str]]:
    """Per role tool: the roles whose row moved in a cell that applies to that tool (tiers.TOOL_ROLE_CELLS)."""
    result: dict[str, frozenset[str]] = {}
    for tool, cells in tiers.TOOL_ROLE_CELLS.items():
        result[tool] = frozenset(
            role for role in set(old_roles) | set(new_roles)
            if any((old_roles.get(role) or {}).get(c) != (new_roles.get(role) or {}).get(c) for c in cells)
        )
    return result


def _changed_roles(old_roles: dict, new_roles: dict, tools: set[str]) -> frozenset[str]:
    """The roles whose row moved in a cell that matters to the project: `tier`/`reasoning` (they also
    set a skill copy's reasoning field) or a cell of a role tool in `tools` (old or new)."""
    by_tool = _changed_roles_by_tool(old_roles, new_roles)
    moved: set[str] = set()
    for role in set(old_roles) | set(new_roles):
        if any((old_roles.get(role) or {}).get(c) != (new_roles.get(role) or {}).get(c)
               for c in ("tier", "reasoning")):
            moved.add(role)
    for tool in ROLE_TOOLS:
        if tool in tools:
            moved |= by_tool[tool]
    return frozenset(moved)


def _compare_snapshot(root: Path) -> dict:
    """Current values against .act-lock.json § applied, without writing anything. {"problem": ...}
    when `tools` cannot be used (_read_tools); otherwise the values plus what moved."""
    current, problem = _dependent_values(root)
    if current is None:
        return {"problem": problem}
    last = actlib.read_last_applied()
    has_snapshot = _valid_snapshot(last)
    old_tools: list[str] = sorted({actlib.normalize_tool(t) for t in last["tools"]}) if has_snapshot else current["tools"]
    old_roles: dict = last["roles"] if has_snapshot else current["roles"]
    bridges = actlib.read_cache().get("known_bridges")
    known = frozenset(b for b in bridges if isinstance(b, str)) if isinstance(bridges, list) else frozenset()
    # a snapshot from before the scope existed cut nothing
    old_cut = act_profile.recorded_cut(last) if has_snapshot else current["cut"]
    return {
        "problem": None, "current": current, "has_snapshot": has_snapshot,
        "old_tools": old_tools, "old_roles": old_roles, "known": known,
        "cut_moved": old_cut != current["cut"],
        "cut_roles_out": frozenset(set(current["cut"]["roles"]) - set(old_cut["roles"])),
        "cut_roles_back": frozenset(set(old_cut["roles"]) - set(current["cut"]["roles"])),
        "tools_moved": old_tools != current["tools"],
        "changed_roles": _changed_roles(old_roles, current["roles"], set(old_tools) | set(current["tools"])),
        "changed_by_tool": _changed_roles_by_tool(old_roles, current["roles"]),
    }


def pending_dependent_changes(root: Path) -> Optional[str]:
    """What a session start under `session-start-refresh: warn` reports instead of syncing:
    the moved values in one short line, nothing written, no scan. None when nothing is pending (or
    no snapshot exists yet)."""
    state = _compare_snapshot(root)
    if state["problem"]:
        return state["problem"]
    if not state["has_snapshot"]:
        return None
    moved = []
    if state["tools_moved"]:
        old, new = set(state["old_tools"]), set(state["current"]["tools"])
        change = [f"+{t}" for t in sorted(new - old)] + [f"-{t}" for t in sorted(old - new)]
        moved.append(f"tools ({', '.join(change)})")
    if state["changed_roles"]:
        moved.append(f"roles ({', '.join(sorted(state['changed_roles']))})")
    if state["cut_moved"]:
        moved.append("scope (profile/exclude)")
    return "; ".join(moved) or None


def _skill_rows_moved(root: Path, changed_roles: frozenset) -> bool:
    """Whether a changed row in docs/ai/config.md § Roles names a skill (a template skill folder or a
    project's own under docs/ai/local/skills/) -- its copy's reasoning field hangs on that row."""
    if not changed_roles:
        return False
    names: set[str] = set()
    for base in (root / ".act" / "skills", root / "docs" / "ai" / "local" / "skills"):
        if base.is_dir():
            names.update(p.name for p in base.iterdir() if p.is_dir())
    return bool(names & set(changed_roles))


def sync_dependent_files(
    root: Path, *, always_run: bool, notes: Optional[list[str]] = None,
) -> tuple[Optional[str], dict[str, dict], list[Path]]:
    """The shared entry point for step_refresh_copies()/step_new_role_bridges() and the tool-gated
    files, called from update.py (`always_run=True`, _finish_update/--catch-up) and from session
    start (.act/hooks/checks/session.py's refresh_session(), `always_run=False`).

    Each dependency is handled on its own: a moved `tools` value restores or resets only the
    skill copies and skill folders it newly targets (copy_targets(new) minus copy_targets(old),
    own skills included); what it no longer targets is removed by step_refresh_copies()'s "no
    longer shipped" case (kept if edited). A changed role row touches only that role's bridges.
    `tools` touches the files that hang on a tool themselves: CLAUDE.md and the hook entries
    in .claude/settings.json (_sync_tool_bridges) and — via `claude-code` and `copilot`, each for its
    own folder (.claude/agents, .github/agents) — every role bridge (all restored when the tool
    joins, unedited ones removed when it leaves, _remove_role_bridges).

    The comparison runs against .act-lock.json § applied (versioned, so a branch switch is no
    value change). `always_run=True`: both steps always run, as update.py's own job (template-side
    changes) needs; only the comparison decides what is restored, reset or removed.
    `always_run=False`: a plain comparison first — no scan, no write unless a value moved; no
    snapshot yet means nothing to compare against, so nothing happens (update.py or init.py writes
    the first one). The summary is then brief: only what changed, long lists as a count.

    `tools` unusable — unreadable, missing, or holding an unknown id: nothing is synced
    and nothing recorded; update.py reports it in its step line, session start prints one note
    per distinct problem.

    Returns (summary, new_copies, touched): summary is None whenever nothing ran; new_copies is
    .act-lock.json's new "copies" value (unchanged when the copy step did not run); touched is every
    file created, reset or removed plus the inbox entry for backed-up edits, for commit tracking."""
    def lock_copies() -> dict[str, dict]:
        return dict(actlib.read_lock().get("copies", {}))

    state = _compare_snapshot(root)
    if state["problem"]:
        if always_run:
            return f"{state['problem']}; skill copies and role bridges left untouched", lock_copies(), []
        _sync_note_once(state["problem"])
        return None, lock_copies(), []
    if not always_run and actlib.read_cache().get("sync_note"):
        _sync_note_once(None)

    current = state["current"]
    old_tools, old_roles = state["old_tools"], state["old_roles"]
    tools_moved, changed_roles = state["tools_moved"], state["changed_roles"]
    cut_moved = state["cut_moved"]
    joined = frozenset(t for t in ROLE_TOOLS if t in current["tools"] and t not in old_tools)
    left = tuple(t for t in ROLE_TOOLS if t in old_tools and t not in current["tools"])
    brief = not always_run

    if not always_run and (not state["has_snapshot"] or (not tools_moved and not changed_roles and not cut_moved)):
        return None, lock_copies(), []

    new_init = _import_fresh_init(root / ".act" / "scripts")
    backup_dir = _new_backup_dir(root)
    parts: list[str] = []
    touched: list[Path] = []
    reset_edited: list[str] = []

    new_copies = lock_copies()
    if always_run or tools_moved or cut_moved or _skill_rows_moved(root, changed_roles):
        restore: frozenset[str] = frozenset()
        restore_dirs: frozenset[str] = frozenset()
        if tools_moved and new_init is not None:
            restore = frozenset(
                set(new_init.copy_targets(root, current["tools"])) - set(new_init.copy_targets(root, old_tools))
            )
            restore_dirs = frozenset(
                d for d, _ in getattr(new_init, "SKILL_TARGET_DIRS", ())
                if _skill_dir_active(new_init, d, current["tools"]) and not _skill_dir_active(new_init, d, old_tools)
            )
        copies_summary, new_copies, copies_reset, copies_removed = step_refresh_copies(
            root, False, restore_paths=restore, restore_dirs=restore_dirs, backup_dir=backup_dir, brief=brief,
        )
        # update.py's own step_lock() writes "copies" too, but never runs at session start — this
        # call is what persists it there (harmless duplicate from update.py: same value, merged;
        # written only if it changed, see actlib._write_json_merged).
        actlib.write_lock({"copies": new_copies})
        if not (brief and copies_summary.startswith("no changes")):
            parts.append(copies_summary)
        reset_edited.extend(copies_reset)
        touched.extend(copies_removed)

    if tools_moved and new_init is not None:
        tool_parts, tool_touched = _sync_tool_bridges(new_init, root, old_tools, current["tools"])
        parts.extend(tool_parts)
        touched.extend(tool_touched)
        if left:
            removed_summary, removed_paths = _remove_role_bridges(new_init, root, old_tools, old_roles, brief, left)
            if removed_summary:
                parts.append(f"roles: {removed_summary}")
            touched.extend(removed_paths)

    # Roles the scope cuts lose their bridges; roles it gives back get them again — a bridge that was
    # committed once is otherwise read as "deleted by the project" (step_new_role_bridges, returning_roles),
    # while one the project really deleted stays deleted (removed_by_user).
    cut_roles = frozenset(current["cut"]["roles"])
    if new_init is not None and any(t in current["tools"] for t in ROLE_TOOLS):
        gone = state["cut_roles_out"] | (cut_roles if always_run and not state["has_snapshot"] else frozenset())
        if gone:
            cut_summary, cut_removed = _remove_cut_role_bridges(
                new_init, root, current["tools"], frozenset(gone), old_roles, brief, state["known"])
            if cut_summary:
                parts.append(f"roles: {cut_summary}")
            touched.extend(cut_removed)
    role_bridges_failed = False
    if always_run or changed_roles or state["cut_roles_back"] or joined:
        role_summary, role_touched, roles_reset, role_bridges_failed = step_new_role_bridges(
            root, False, notes, changed_roles=changed_roles, force_tools=joined,
            old_overrides=old_roles, known=state["known"], backup_dir=backup_dir, brief=brief,
            returning_roles=state["cut_roles_back"], changed_by_tool=state["changed_by_tool"],
        )
        if not (brief and role_summary == "no new roles or variants"):
            parts.append(f"roles: {role_summary}")
        touched.extend(role_touched)
        reset_edited.extend(roles_reset)

    # A role bridge that could not be written must not count as "applied" — skip the
    # snapshot write so the next comparison (this same config value vs. the still-old snapshot)
    # retries it, instead of silently treating the failed write as done.
    if not role_bridges_failed:
        _write_snapshot(root, current, new_init)
    elif notes is not None:
        notes.append("snapshot not updated: at least one role bridge failed to write — will retry next run")
    if reset_edited:
        inbox_entry = _report_reset_edits(root, backup_dir, reset_edited)
        if inbox_entry is not None:
            touched.append(inbox_entry)
    return ("; ".join(parts) or "nothing to change"), new_copies, touched


def _package_owned(root: Path) -> frozenset[str]:
    """The project paths an active package owns: the keys of the lock's `package_copies` (replaced, new and dropped
    unit copies, whatever the state of the package) and every copy path the intact active packages give or take (an
    extended role included). A step that rewrites role or skill files leaves these alone: the packages' loader is the
    one writer of them. Empty for a project without packages."""
    lock = actlib.read_lock_at(root)
    if lock is None:
        return frozenset()
    owned: set[str] = set()
    record = lock.get("package_copies")
    if isinstance(record, dict):
        owned.update(key for key in record if isinstance(key, str))
    active = actlib.read_packages(root)
    if active:
        try:
            import package_load  # deferred: only a project with packages needs it
            owned.update(package_load.copy_content(root, active))
        except (ImportError, OSError, ValueError):
            pass
    return frozenset(owned)


def _add_omit_claude_md(root: Path, new_init, notes: Optional[list[str]] = None) -> list[str]:
    """Adds `omitClaudeMd: true` to every already-materialized template role bridge (base and
    "-high" variant) whose frontmatter has no `omitClaudeMd` line yet — a project created before the
    template's roles carried it. The SubagentStart hook (checks/worker_rules.py) then hands such a
    worker the rules CLAUDE.md would have loaded, minus the orchestrator rules. A line already there
    (true or false) is left as the project set it; a project's own role is never touched. The line goes
    in right before the closing `---`; nothing else in the file changes. Returns the changed
    destinations, repo-root-relative."""
    agents_dir = root / ".claude" / "agents"
    if not agents_dir.is_dir():
        return []
    try:
        template_roles = set(new_init.tiers.role_bridge_names(root))
    except (OSError, AttributeError):
        return []
    owned = _package_owned(root)  # a role an active package replaced or extended is the package's, not rewritten here
    changed: list[str] = []
    for dest in sorted(agents_dir.glob("*.md")):
        rel = dest.relative_to(root).as_posix()
        if rel in owned:
            continue
        try:
            raw = dest.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            if notes is not None:
                notes.append(f"{rel}: omitClaudeMd not added, could not read ({exc.__class__.__name__})")
            continue
        newline = "\r\n" if "\r\n" in raw else "\n"
        lines = raw.split(newline)
        if not lines or lines[0].strip() != "---":
            continue
        try:
            end = next(index for index in range(1, len(lines)) if lines[index].strip() == "---")
        except StopIteration:
            continue
        front = lines[1:end]
        if any(re.match(r"omitClaudeMd\s*:", line, re.I) for line in front):
            continue
        variant_of = next((line.split(":", 1)[1].strip() for line in front
                           if re.match(r"variant-of\s*:", line)), "")
        if dest.stem not in template_roles and not (variant_of and variant_of in template_roles):
            continue
        lines.insert(end, "omitClaudeMd: true")
        try:
            dest.write_bytes(newline.join(lines).encode("utf-8"))
        except OSError as exc:
            if notes is not None:
                notes.append(f"{rel}: omitClaudeMd not added, could not write ({exc.__class__.__name__})")
            continue
        changed.append(rel)
    return changed


COPILOT_NO_MODEL_TITLE = "Copilot role files without a model"
# .act-lock.json key: the files a question above was already filed for. A file is asked about once;
# it leaves the list once it has a model line or is gone, so the same name coming back is asked again.
COPILOT_NO_MODEL_LOCK_KEY = "copilot_files_without_model_reported"


def _open_question_titled(root: Path, title: str) -> bool:
    """Whether docs/ai/inbox/ already holds an open question with this heading."""
    inbox = root / actlib.INBOX_DIR
    if not inbox.is_dir():
        return False
    heading = re.compile(rf"^# {re.escape(title)}\s*$", re.MULTILINE)
    for path in sorted(inbox.glob("*.md")):
        try:
            with open(path, "rb") as handle:
                head = handle.read(4096).decode("utf-8", errors="replace")
        except OSError:
            continue
        if heading.search(head) and re.search(r"^kind:\s*question\s*$", head, re.MULTILINE) \
                and re.search(r"^status:\s*open\s*$", head, re.MULTILINE):
            return True
    return False


def _report_copilot_files_without_model(root: Path, new_init) -> Optional[Path]:
    """Files one inbox question (docs/ai/inbox/, via entries.py) naming the files under .github/agents/
    that carry a template role's name but no `model:`/`models:` line: they are the project's own and
    every refresh leaves them as they are. For each file the question shows the lines the template
    would set (the model list from the role's `Copilot` cell in docs/ai/config.md § Roles, else from
    its tier) and offers to add them by hand or to leave the file. Not filed again while a question
    with this heading is open, and never again for a file it was filed for once (COPILOT_NO_MODEL_LOCK_KEY
    in .act-lock.json); the files are never changed. Returns the entry's path, None when nothing was
    filed — best effort: a broken inbox write or lookup never fails the update."""
    try:
        found = new_init.tiers.copilot_files_without_model(root)
        recorded = actlib.read_lock().get(COPILOT_NO_MODEL_LOCK_KEY)
        recorded = [p for p in recorded if isinstance(p, str)] if isinstance(recorded, list) else []
        reported = [p for p in recorded if p in found]
        if reported != recorded:
            actlib.write_lock({COPILOT_NO_MODEL_LOCK_KEY: reported})
        paths = [p for p in found if p not in reported]
        if not paths or _open_question_titled(root, COPILOT_NO_MODEL_TITLE):
            return None
        tiers_mod = new_init.tiers
        tiers_data = tiers_mod.load_tiers(root)
        overrides = tiers_mod.read_role_overrides(root)
        roles = set(tiers_mod.role_bridge_names(root))
        blocks: list[str] = []
        for rel in paths:
            name = new_init.bridge_target_parts(rel)[1]
            variant = name not in roles
            role = name[: -len("-high")] if variant else name
            fields: dict = {}
            bridge = root / ".act" / "bridges" / "agents" / f"{role}.md"
            if bridge.is_file():
                fields, _body, _order = tiers_mod.split_frontmatter(bridge.read_text(encoding="utf-8"))
            models, effort, _problem, _tier, _reasoning = tiers_mod.effective_copilot_models(
                root, role, fields.get("tier", ""), fields.get("reasoning", ""), tiers_data, overrides, variant,
            )
            if models:
                lines = [
                    f"model: {tiers_mod.frontmatter.quote_value(models[0])}",
                    f"models: {json.dumps(models)}",
                    "model-policy: preferred",
                ]
                if effort:
                    lines.append(f"reasoning-effort: {effort}")
            else:
                lines = ["(no model list resolves for this role: the tier table and the Copilot column of "
                         "docs/ai/config.md § Roles name none)"]
            blocks.append(f"- `{rel}`\n\n  ```\n" + "\n".join(f"  {line}" for line in lines) + "\n  ```\n")
        body = (
            "These role files under `.github/agents/` carry the name of a template role but have no `model:` or "
            "`models:` line. They are treated as your own files: an update never changes them, and the role runs "
            "on the model of the session. The lines the template would set for each one:\n\n"
            + "\n".join(blocks) + "\n"
            "- **a)** (Recommended) Add these lines to each file by hand, inside the frontmatter. Every later "
            "update then keeps them current from the tier table and the Copilot column of § Roles in "
            "`docs/ai/config.md`. One edit per file.\n\n"
            "- **b)** Leave the files as they are. The role runs on the model of the session; a later update "
            "asks again only about a file not named here. No effort.\n"
        )
        path, _entry_id = entries.create_entry(
            root, "question", COPILOT_NO_MODEL_TITLE, status="open", body=body, answer_block=True,
        )
        actlib.write_lock({COPILOT_NO_MODEL_LOCK_KEY: reported + paths})
        return path
    except Exception:
        return None


REFUSAL_SENTENCES_TITLE = "Refusal sentences copied into your own files"
REFUSAL_SENTENCES_TITLE_DE = "Gesperrte Sätze in eigenen Dateien kopiert"
# .act-lock.json key: "<file>\t<normalised sentence>" of every hit a question was filed for. A hit is asked about
# once, also when the answer was "keep"; a new file or a new sentence goes into a new question.
REFUSAL_SENTENCES_LOCK_KEY = "refusal_sentences_reported"
_REFUSAL_SENTENCES_START = "<!-- act:refusal-sentences-start -->"
_REFUSAL_SENTENCES_END = "<!-- act:refusal-sentences-end -->"
_REFUSAL_SENTENCES_FILES = (".claude/agents/*.md", ".github/agents/*.md", "docs/ai/local/agents/*.md",
                            "docs/ai/local/rules.md", "docs/ai/rules.md", "docs/project/coding_rules.md")
_REFUSAL_ITEM = re.compile(r"^- `(?P<check>[a-z_]+)`(?: \(`(?P<cls>[^`]+)`\))?: (?P<text>\S.*)$")
_LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?")
_PAREN_SUFFIXES = re.compile(r"^(?:\s*\([^()]*\))*$")
# What may stand after a copied sentence for the update to strike the line itself: nothing, or brackets that each
# hold only a list of ids (a letter code and a number, or adr-<number>; `,` or `;` between), compared on the
# normalised (lower case) text. Any other bracket text, or a mix of both, keeps the line a question.
_ID = r"(?:[a-z]{1,3}\d+[a-z]?|adr-\d+)"
_ID_SUFFIXES = re.compile(rf"^(?:\s*\(\s*{_ID}(?:\s*[,;]\s*{_ID})*\s*\))*\s*$")
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")


def _normalise_sentence(text: str) -> str:
    """`text` without backticks and `*`, whitespace collapsed, lower case: the form two texts are compared in, so a
    sentence carried with other emphasis or on wrapped lines still counts as the same."""
    return " ".join(text.replace("`", "").replace("*", "").split()).lower()


def _refusal_sentence_list(root: Path) -> list[tuple[str, str]]:
    """(check label, normalised sentence) of every item of the list between the marks in
    .act/rules/topics/checks.md; empty without the file, without the marks or without an item between them."""
    try:
        text = (root / ".act" / "rules" / "topics" / "checks.md").read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    lines = [line.rstrip("\r") for line in text.split("\n")]
    if lines.count(_REFUSAL_SENTENCES_START) != 1 or lines.count(_REFUSAL_SENTENCES_END) != 1:
        return []
    start, end = lines.index(_REFUSAL_SENTENCES_START), lines.index(_REFUSAL_SENTENCES_END)
    found: list[tuple[str, str]] = []
    for line in lines[start + 1:end]:
        item = _REFUSAL_ITEM.match(line)
        if item:
            label = item.group("check") + (f" ({item.group('cls')})" if item.group("cls") else "")
            found.append((label, _normalise_sentence(item.group("text"))))
    return found


@dataclass(frozen=True)
class RefusalHit:
    """One line of a project file that is a refusal sentence: file (project-relative), line number, the line as it
    stands, the check's label and the normalised sentence."""
    file: str
    number: int
    line: str
    label: str
    sentence: str
    raw: str = ""  # the line with its `\r`, as the file holds it (what a strike compares byte for byte)
    strikable: bool = False  # a plain copy: nothing after the sentence but id brackets, outside a code block, nothing indented under it

    @property
    def key(self) -> str:
        return f"{self.file}\t{self.sentence}"


def _role_text(root: Path) -> str:
    """The normalised text of every template role file .act/agents/*.md of the project, one string: a sentence that
    stands there is role text the template keeps itself."""
    parts: list[str] = []
    for path in sorted((root / ".act" / "agents").glob("*.md")):
        try:
            parts.append(_normalise_sentence(path.read_bytes().decode("utf-8-sig")))
        except (OSError, UnicodeDecodeError):
            continue
    return "\n".join(parts)


def _refusal_sentence_hits(root: Path, sentences: list[tuple[str, str]],
                           notes: Optional[list[str]] = None) -> list[RefusalHit]:
    """Every line of the project's own files that is one of the sentences: after a leading list marker (also a
    checkbox) its normalised text starts with the normalised sentence and carries nothing after it but parenthesised
    suffixes. A BOM at the start of a file is ignored; a sentence that also stands in a template role file
    (.act/agents/*.md) is no hit; a file that is not UTF-8 is skipped with a note."""
    hits: list[RefusalHit] = []
    role_text = _role_text(root)
    sentences = [(label, sentence) for label, sentence in sentences if sentence not in role_text]
    paths: list[Path] = []
    for pattern in _REFUSAL_SENTENCES_FILES:
        paths.extend(sorted(root.glob(pattern)))
    for path in paths:
        if not path.is_file():
            continue
        try:
            lines = path.read_bytes().decode("utf-8-sig").split("\n")
        except UnicodeDecodeError:
            if notes is not None:
                notes.append(f"refusal sentences: {path.relative_to(root).as_posix()} is not UTF-8, skipped")
            continue
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        fence: Optional[tuple[str, int]] = None  # (character, length) of the code fence the line is inside
        for index, raw in enumerate(lines):
            line = raw.rstrip("\r")
            opener = _FENCE.match(line)
            if opener:
                mark = opener.group(1)
                if fence is None:
                    fence = (mark[0], len(mark))
                elif mark[0] == fence[0] and len(mark) >= fence[1] and line.strip() == mark:
                    fence = None
                continue
            if not line.strip():
                continue
            norm = _normalise_sentence(_LIST_MARKER.sub("", line, count=1))
            for label, sentence in sentences:
                if norm.startswith(sentence) and _PAREN_SUFFIXES.match(norm[len(sentence):]):
                    plain = (fence is None and _ID_SUFFIXES.match(norm[len(sentence):]) is not None
                             and not _deeper_line_follows(lines, index))
                    hits.append(RefusalHit(rel, index + 1, line, label, sentence, raw, plain))
                    break
    return hits


def _indent_width(text: str) -> int:
    """The width of the whitespace a line starts with (a tab counts as four columns)."""
    expanded = text.rstrip("\r").expandtabs(4)
    return len(expanded) - len(expanded.lstrip())


def _deeper_line_follows(lines: list[str], index: int) -> bool:
    """Whether the next line with text under `lines[index]` is indented deeper: it continues or belongs to that
    line, so striking the line would leave it standing alone."""
    here = _indent_width(lines[index])
    for following in lines[index + 1:]:
        if following.strip():
            return _indent_width(following) > here
    return False


def _unsaved_refusal_files(root: Path) -> frozenset[str]:
    """The files holding a refusal-sentence hit that carry changes no commit holds (or that git does not track at
    all): the owner's work, never struck. Taken before the run writes anything, so a file a step of this run
    rewrites later does not count as the owner's. Empty without a list of sentences or without a hit."""
    try:
        sentences = _refusal_sentence_list(root)
        files = sorted({h.file for h in _refusal_sentence_hits(root, sentences)}) if sentences else []
        return frozenset(rel for rel in files if _has_unsaved_changes(root, rel) or not _is_tracked(root, rel))
    except Exception:
        return frozenset()


def _is_tracked(root: Path, rel: str) -> bool:
    """Whether git tracks `rel`: without that (a file git ignores, no git) a strike has no way back."""
    try:
        result = subprocess.run(["git", "--literal-pathspecs", "ls-files", "--error-unmatch", "--", rel], cwd=root,
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError:
        return False
    return result.returncode == 0


def _strike_refusal_sentences(root: Path, hits: list[RefusalHit], unsaved: frozenset[str],
                              notes: Optional[list[str]] = None) -> tuple[list[RefusalHit], list[RefusalHit]]:
    """Strikes the lines of `hits` that are plain copies (RefusalHit.strikable), in a file without unsaved changes
    and tracked by git: one line each, never a file. The file is read and written as bytes: line endings and a BOM
    stay (a BOM stays at the start of the file, so on the new first line); the line is compared byte for byte
    right before it goes, and one that no longer matches stays; a blank line the strike would leave doubled is
    folded into one. Returns (struck, left): `left` is every hit that stays and goes into the question; a left hit in
    a file that lost lines above it carries its number as the file now stands."""
    struck: list[RefusalHit] = []
    left: list[RefusalHit] = []
    by_file: dict[str, list[RefusalHit]] = {}
    for hit in hits:
        if hit.strikable and hit.file not in unsaved:
            by_file.setdefault(hit.file, []).append(hit)
        else:
            left.append(hit)
    removed: dict[str, list[int]] = {}  # per rewritten file: the numbers (as read) of the lines that are gone
    for rel, group in by_file.items():
        path = root / rel
        try:
            if not _is_tracked(root, rel):
                raise OSError("not tracked by git")
            data = path.read_bytes()
            bom = _BOM if data.startswith(_BOM) else b""
            pieces = data[len(bom):].split(b"\n")
            alive = list(range(1, len(pieces) + 1))  # the number each piece had when the file was read
            done: list[RefusalHit] = []
            for hit in sorted(group, key=lambda h: h.number, reverse=True):
                at = hit.number - 1
                if at >= len(pieces) or pieces[at] != hit.raw.encode("utf-8"):
                    left.append(hit)  # the file changed since it was read: ask instead
                    continue
                if at == len(pieces) - 1:
                    pieces[at] = b""  # the last line has no line end of its own: the one before keeps its own
                else:
                    del pieces[at], alive[at]
                    if 0 < at < len(pieces) - 1 and not pieces[at - 1].strip() and not pieces[at].strip():
                        del pieces[at], alive[at]  # the strike doubled a blank line
                done.append(hit)
            if done:
                path.write_bytes(bom + b"\n".join(pieces))
                removed[rel] = [number for number in range(1, len(data[len(bom):].split(b"\n")) + 1)
                                if number not in alive]
        except OSError as exc:
            if notes is not None:
                notes.append(f"refusal sentences: {rel} not changed ({exc.__class__.__name__}: {exc})")
            left.extend(h for h in group if h not in left)
            continue
        struck.extend(done)
    left = [dataclasses.replace(h, number=h.number - sum(1 for gone in removed[h.file] if gone < h.number))
            if h.file in removed else h for h in left]
    return sorted(struck, key=lambda h: (h.file, h.number)), sorted(left, key=lambda h: (h.file, h.number))


def _lock_list(key: str) -> list[str]:
    """The strings the lock holds under `key` (a question asked once records what it asked about there)."""
    recorded = actlib.read_lock().get(key)
    return [r for r in recorded if isinstance(r, str)] if isinstance(recorded, list) else []


def _file_question_once(root: Path, title: str, body: str, other_titles: tuple[str, ...] = (),
                        lock_key: Optional[str] = None, lock_value: Optional[list[str]] = None) -> Optional[Path]:
    """Files ONE inbox question (docs/ai/inbox/, via entries.py) with this title and body, unless an open question
    with the title (or one of `other_titles`, the same question in another language) already stands there. With a
    `lock_key`, `lock_value` is then recorded in .act-lock.json under it: what the question asked about is not asked
    about again. Returns the entry's path, None when nothing was filed. The caller decides what goes into the body
    and the lock; a failure to write raises."""
    if any(_open_question_titled(root, name) for name in (title, *other_titles)):
        return None
    path, _entry_id = entries.create_entry(root, "question", title, status="open", body=body, answer_block=True)
    if lock_key is not None:
        actlib.write_lock({lock_key: lock_value or []})
    return path


def _report_refusal_sentences(root: Path, notes: Optional[list[str]] = None,
                              unsaved: Optional[frozenset[str]] = None,
                              struck: Optional[list[RefusalHit]] = None) -> Optional[Path]:
    """Strikes every plain copy of a refusal sentence (see _strike_refusal_sentences; `unsaved`: the files with
    changes no commit holds, taken before the run, else taken now) and files ONE inbox question naming every other
    line of the project's own role files, rules and coding rules that is a sentence of the refusal list in
    .act/rules/topics/checks.md (the template now carries it in the refusal message of its check and in
    `R-role-worker`): file, line number, the line, the check. The struck hits are appended to `struck`; they are
    never recorded in the lock. A hit already asked about (REFUSAL_SENTENCES_LOCK_KEY in .act-lock.json) is
    neither asked about again nor struck; not filed while a question with this heading is open. Without the marks
    or with an empty list: nothing struck, no question, one note. Returns the question's path, None when nothing
    was filed — best effort."""
    try:
        sentences = _refusal_sentence_list(root)
        if not sentences:
            if notes is not None:
                notes.append("refusal sentences: no list between the marks in .act/rules/topics/checks.md; "
                             "own files not compared")
            return None
        recorded = _lock_list(REFUSAL_SENTENCES_LOCK_KEY)
        hits = [h for h in _refusal_sentence_hits(root, sentences, notes) if h.key not in recorded]
        if unsaved is None:
            unsaved = _unsaved_refusal_files(root)
        done, hits = _strike_refusal_sentences(root, hits, unsaved, notes)
        if struck is not None:
            struck.extend(done)
        language = actlib.docs_language(root)
        title = actlib.localized(language, REFUSAL_SENTENCES_TITLE, REFUSAL_SENTENCES_TITLE_DE)
        if not hits:
            return None
        blocks = [f"- `{h.file}:{h.number}` (`{h.label}`)\n\n  > {h.line}\n" for h in hits]
        body = actlib.localized(
            language,
            "These lines of your own files repeat a sentence that the template now carries itself: in the refusal "
            "message of its check and in `R-role-worker`. Where the line stands, the sentence is there twice. The "
            "lines, as they stand:\n\n" + "\n".join(blocks) + "\n"
            "- **a)** (Recommended) Strike all the lines listed. One line each, never a file.\n\n"
            "- **b)** Keep all of them. They are not asked about again.\n\n"
            "- **c)** Strike only the ones named in the answer.\n",
            "Diese Zeilen deiner eigenen Dateien wiederholen einen Satz, den die Vorlage jetzt selbst trägt: in der "
            "Sperrmeldung ihrer Prüfung und in `R-role-worker`. Wo die Zeile steht, steht der Satz doppelt. Die "
            "Zeilen, wie sie dort stehen:\n\n" + "\n".join(blocks) + "\n"
            "- **a)** (Empfohlen) Alle genannten Zeilen streichen. Je Zeile eine, nie eine Datei.\n\n"
            "- **b)** Alle behalten. Sie werden nicht wieder gefragt.\n\n"
            "- **c)** Nur die in der Antwort genannten streichen.\n",
        )
        return _file_question_once(root, title, body, (REFUSAL_SENTENCES_TITLE, REFUSAL_SENTENCES_TITLE_DE),
                                   REFUSAL_SENTENCES_LOCK_KEY, recorded + [h.key for h in hits])
    except Exception as exc:
        if notes is not None:
            notes.append(f"refusal sentences not compared ({exc.__class__.__name__}: {exc})")
        return None


OPEN_REPORTS_TITLE = "Old reports in the inbox"
OPEN_REPORTS_TITLE_DE = "Alte Berichte in der Inbox"
# .act-lock.json key: the inbox paths of every open report a question was filed for. A report is asked about once,
# also when the answer was "keep"; it leaves the list once it is gone, and a new report goes into a new question.
OPEN_REPORTS_LOCK_KEY = "reports_reported"
# The report of act-adopt (docs/ai/inbox/report-<stamp>-adoption-report[-n].md) is the record of an adoption, kept
# on purpose: the question leaves it out.
_ADOPTION_REPORT = re.compile(r"^report-.*-adoption-report(?:-\d+)?\.md$")
_STATUS_LINE = re.compile(r"(?im)^status:\s*(\S+)\s*$")


def _open_reports(root: Path) -> list[Path]:
    """The files of docs/ai/inbox/ with `kind: report` and an open status (a missing status counts as open), without
    the adoption report, by name."""
    inbox = root / actlib.INBOX_DIR
    found: list[Path] = []
    for path in sorted(inbox.glob("*.md")) if inbox.is_dir() else []:
        if _ADOPTION_REPORT.match(path.name):
            continue
        try:
            text = path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        status = _STATUS_LINE.search(actlib.header_block(text))
        if actlib.inbox_kind(text) == "report" and (status is None or status.group(1).lower() == "open"):
            found.append(path)
    return found


def _report_open_reports(root: Path, notes: Optional[list[str]] = None) -> Optional[Path]:
    """Files ONE inbox question naming every open `kind: report` file of docs/ai/inbox/ (the adoption report left
    out) that was not asked about before (OPEN_REPORTS_LOCK_KEY): reports are written only on request now, an open
    one only fills the inbox. What a report still asks of someone becomes a question or todo first, then
    `entries.py archive <path>` moves it away; nothing is archived or changed by the update itself. Not filed while
    a question with this heading is open. Returns the entry's path, None when nothing was filed — best effort."""
    try:
        found = {path.relative_to(root).as_posix(): path for path in _open_reports(root)}
        recorded = _lock_list(OPEN_REPORTS_LOCK_KEY)
        asked = {rel: path for rel, path in found.items() if rel not in recorded}
        if not asked:
            return None
        language = actlib.docs_language(root)
        title = actlib.localized(language, OPEN_REPORTS_TITLE, OPEN_REPORTS_TITLE_DE)
        blocks = [f"- `{rel}`: {entries._first_heading(path) or path.stem}\n" for rel, path in asked.items()]
        body = actlib.localized(
            language,
            "These reports in the inbox are still open. A report is now written only on request; an open one only "
            "fills the inbox. What a report still asks of someone becomes a question or a todo first (a report is "
            "never archived with something unsaid in it); then `python .act/scripts/entries.py archive <path>` "
            "moves it to the archive, never deletes it. The reports:\n\n" + "\n".join(blocks) + "\n"
            "- **a)** (Recommended) For each report: turn what it still asks into a question or todo, then archive "
            "it.\n\n"
            "- **b)** Keep all of them. They are not asked about again.\n\n"
            "- **c)** Archive only the ones named in the answer, the same way.\n",
            "Diese Berichte in der Inbox sind noch offen. Ein Bericht entsteht jetzt nur noch auf Wunsch; ein "
            "offener füllt nur die Inbox. Was ein Bericht noch von jemandem verlangt, wird zuerst eine Frage oder "
            "ein Todo (nie wird ein Bericht mit Ungesagtem darin archiviert); dann verschiebt `python "
            ".act/scripts/entries.py archive <Pfad>` ihn ins Archiv, löscht ihn nie. Die Berichte:\n\n"
            + "\n".join(blocks) + "\n"
            "- **a)** (Empfohlen) Je Bericht: was er noch verlangt, zur Frage oder zum Todo machen, dann "
            "archivieren.\n\n"
            "- **b)** Alle behalten. Sie werden nicht wieder gefragt.\n\n"
            "- **c)** Nur die in der Antwort genannten auf dieselbe Weise archivieren.\n",
        )
        kept = [rel for rel in recorded if rel in found]
        return _file_question_once(root, title, body, (OPEN_REPORTS_TITLE, OPEN_REPORTS_TITLE_DE),
                                   OPEN_REPORTS_LOCK_KEY, kept + list(asked))
    except Exception as exc:
        if notes is not None:
            notes.append(f"open reports not listed ({exc.__class__.__name__}: {exc})")
        return None


ASSISTANT_TODOS_TITLE = "Inbox todos that look like work for the assistant"
ASSISTANT_TODOS_TITLE_DE = "Inbox-Todos, die nach Arbeit für den Assistenten aussehen"
# .act-lock.json key: the inbox paths of every todo a question above was filed for (asked once; a path leaves the
# list once the todo is gone).
ASSISTANT_TODOS_LOCK_KEY = "assistant_todos_reported"
_FOR_LINE = re.compile(r"(?im)^for:\s*(\S+)\s*$")
_BY_LINE = re.compile(r"(?im)^by:\s*(\S+)\s*$")
_TRIAGE_LINE = re.compile(r"(?im)^triage:")


def _assistant_todos(root: Path) -> list[tuple[Path, str]]:
    """(path, reason) of every open todo of docs/ai/inbox/ the assistant may be meant to do: one with `by:
    assistant`, or one whose `for:` is neither `all` nor this checkout's own identity and that carries no `triage:`
    line (the human strikes what is for a person); the `for:` value is compared in its short form, as the board does,
    and without an own identity every todo counts as the owner's, so none is listed for its `for:`. A todo for `all`
    or for the own identity is the human's: never listed unless it says `by: assistant`."""
    inbox = root / actlib.INBOX_DIR
    own = entries._own_identity(root)
    found: list[tuple[Path, str]] = []
    for path in sorted(inbox.glob("*.md")) if inbox.is_dir() else []:
        try:
            text = path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        if actlib.inbox_kind(text) != "todo":
            continue
        header = actlib.header_block(text)
        status = _STATUS_LINE.search(header)
        if status is not None and status.group(1).lower() != "open":
            continue
        by, target = _BY_LINE.search(header), _FOR_LINE.search(header)
        if by is not None and by.group(1).lower() == entries.ASSISTANT_BY:
            found.append((path, "by: assistant"))
        elif (own is not None and target is not None and target.group(1).strip().lower() != "all"
              and actlib.recipient_slug(target.group(1)) != own and _TRIAGE_LINE.search(header) is None):
            found.append((path, f"for: {target.group(1)}"))
    return found


def _report_assistant_todos(root: Path, notes: Optional[list[str]] = None) -> Optional[Path]:
    """Files ONE inbox question naming the open inbox todos `_assistant_todos` finds that were not asked about
    before (ASSISTANT_TODOS_LOCK_KEY): work of the assistant belongs in a task, not in the inbox. On yes the
    assistant moves each into a task or into the state line of the open task it belongs to; the update changes no
    todo itself. Not filed while a question with this heading is open. Returns the entry's path, None when nothing
    was filed — best effort."""
    try:
        found = {path.relative_to(root).as_posix(): (path, why) for path, why in _assistant_todos(root)}
        recorded = _lock_list(ASSISTANT_TODOS_LOCK_KEY)
        asked = {rel: value for rel, value in found.items() if rel not in recorded}
        if not asked:
            return None
        language = actlib.docs_language(root)
        title = actlib.localized(language, ASSISTANT_TODOS_TITLE, ASSISTANT_TODOS_TITLE_DE)
        blocks = [f"- `{rel}` ({why}): {entries._first_heading(path) or path.stem}\n" for rel, (path, why) in asked.items()]
        body = actlib.localized(
            language,
            "These open todos in the inbox are work of the assistant, or are addressed to someone other than this "
            "checkout and carry no triage line. Work of the assistant belongs in a task, not in the inbox. Strike "
            "from the list, in your answer, what is meant for a person. The todos:\n\n" + "\n".join(blocks) + "\n"
            "- **a)** (Recommended) The assistant moves each todo into a task, or into the state line of the open "
            "task it belongs to, and archives the todo.\n\n"
            "- **b)** Leave all of them in the inbox. They are not asked about again.\n\n"
            "- **c)** Move only the ones named in the answer.\n",
            "Diese offenen Todos in der Inbox sind Arbeit des Assistenten oder an jemand anderen als diesen "
            "Checkout gerichtet und tragen keine Triage-Zeile. Arbeit des Assistenten gehört in eine Aufgabe, nicht in "
            "die Inbox. Streiche in deiner Antwort, was für eine Person gemeint ist. Die Todos:\n\n"
            + "\n".join(blocks) + "\n"
            "- **a)** (Empfohlen) Der Assistent zieht jedes Todo in eine Aufgabe um oder in die Zustandszeile der "
            "offenen Aufgabe, zu der es gehört, und archiviert das Todo.\n\n"
            "- **b)** Alle in der Inbox lassen. Sie werden nicht wieder gefragt.\n\n"
            "- **c)** Nur die in der Antwort genannten umziehen.\n",
        )
        kept = [rel for rel in recorded if rel in found]
        return _file_question_once(root, title, body, (ASSISTANT_TODOS_TITLE, ASSISTANT_TODOS_TITLE_DE),
                                   ASSISTANT_TODOS_LOCK_KEY, kept + list(asked))
    except Exception as exc:
        if notes is not None:
            notes.append(f"assistant todos not listed ({exc.__class__.__name__}: {exc})")
        return None


def _refresh_copilot_descriptions(root: Path, new_init, tools: list[str], notes: Optional[list[str]] = None) -> list[str]:
    """Gives an existing base Copilot role file its bridge's `copilot-description`: only when the
    file's frontmatter has the line `description: <the bridge's plain description>` exactly (the one
    the template wrote before the bridge had the key) is that one line replaced, keeping its own
    line ending; an edited line, a block value, a line already carrying the new text or no such line
    leaves the file byte-equal. Never a "-high" variant, a package-owned file or a project's own
    `<role>.md`. One unreadable or unwritable file is skipped with a note. Returns the changed
    destinations, project-relative."""
    base_targets = _role_bridge_targets(new_init, root, tools)[0]
    owned = _package_owned(root)
    quote = new_init.tiers.frontmatter.quote_value
    changed: list[str] = []
    for dest_rel, source_path in sorted(base_targets.items()):
        if new_init.bridge_target_parts(dest_rel)[0] != "copilot" or dest_rel in owned:
            continue
        dest = root / dest_rel
        try:
            fields, _, _ = new_init.tiers.split_frontmatter(source_path.read_text(encoding="utf-8"))
            wanted = fields.get(new_init.COPILOT_DESCRIPTION_KEY, "").strip()
            plain = fields.get("description")
            if not wanted or plain is None or not dest.is_file():
                continue
            old_line, new_line = f"description: {quote(plain)}", f"description: {quote(wanted)}"
            if old_line == new_line:
                continue
            lines = dest.read_bytes().decode("utf-8").splitlines(keepends=True)
            if not lines or lines[0].rstrip("\r\n") != "---":
                continue
            for index in range(1, len(lines)):
                bare = lines[index].rstrip("\r\n")
                if bare == "---":
                    break
                if bare == old_line:
                    lines[index] = new_line + lines[index][len(bare):]
                    dest.write_bytes("".join(lines).encode("utf-8"))
                    changed.append(dest_rel)
                    break
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            if notes is not None:
                notes.append(f"{dest_rel}: description refresh skipped ({exc.__class__.__name__})")
    return changed


def _refresh_copilot_tools(root: Path, new_init: types.ModuleType, tools: list[str], notes: Optional[list[str]] = None) -> list[str]:
    """Replaces the `tools:` line of an existing base Copilot role file that an older template wrote
    with Claude Code tool names (`["Read", "Bash", ...]`, which Copilot maps only in part: under
    Windows such a role was reported to get no shell) by the bridge's Copilot aliases. Only when every
    name of the current list is a Claude name the alias table maps (never an alias, an unknown name
    or an `mcp__*` name) and the mapped list equals the one the bridge renders; any other list leaves
    the file byte-equal. Never a "-high" variant or a package-owned file; the project's local addition
    to a template role and hand-written files without a bridge are not touched, while the generated
    file of an own role (docs/ai/local/agents/<name>.md) is refreshed like a base role's. Keeps the line ending; one unreadable or unwritable file is skipped with a note. Returns the
    changed destinations, project-relative."""
    base_targets = _role_bridge_targets(new_init, root, tools)[0]
    owned = _package_owned(root)
    aliases = new_init.tiers._COPILOT_TOOL_ALIASES
    alias_values = set(aliases.values())
    changed: list[str] = []
    for dest_rel, source_path in sorted(base_targets.items()):
        if new_init.bridge_target_parts(dest_rel)[0] != "copilot" or dest_rel in owned:
            continue
        dest = root / dest_rel
        try:
            fields, _, _ = new_init.tiers.split_frontmatter(source_path.read_text(encoding="utf-8"))
            if "tools" not in fields or not dest.is_file():
                continue
            wanted = new_init.tiers.copilot_tool_names(fields["tools"])
            lines = dest.read_bytes().decode("utf-8").splitlines(keepends=True)
            if not lines or lines[0].rstrip("\r\n") != "---":
                continue
            for index in range(1, len(lines)):
                bare = lines[index].rstrip("\r\n")
                if bare == "---":
                    break
                if not bare.startswith("tools: "):
                    continue
                try:
                    current = json.loads(bare[len("tools: "):])
                except ValueError:
                    break
                if (not isinstance(current, list) or not current
                        or not all(isinstance(n, str) and n not in alias_values and n.lower() in aliases
                                   for n in current)
                        or new_init.tiers.copilot_tool_names(", ".join(current)) != wanted):
                    break
                lines[index] = f"tools: {json.dumps(wanted)}" + lines[index][len(bare):]
                dest.write_bytes("".join(lines).encode("utf-8"))
                changed.append(dest_rel)
                break
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            if notes is not None:
                notes.append(f"{dest_rel}: tools refresh skipped ({exc.__class__.__name__})")
    return changed


def _struck_names(hits: list[RefusalHit]) -> str:
    """`file:line` of every struck hit, comma separated (the line numbers are those before the strike)."""
    return ", ".join(f"{hit.file}:{hit.number}" for hit in hits)


def step_refresh_role_frontmatter(root: Path, plan: bool, notes: Optional[list[str]] = None,
                                  refusal_unsaved: Optional[frozenset[str]] = None,
                                  struck: Optional[list[RefusalHit]] = None) -> tuple[str, list[Path]]:
    """Re-derives the `model`/`effort` frontmatter of every already-materialized role bridge (base
    and "-high" variant alike, template role or a project's own named in docs/ai/config.md §
    Roles) from the updated .act/tiers.json and that Roles table — the one part of a role bridge
    that *does* change on every update, via tiers.py's refresh_project_bridge_frontmatter(). With
    the `copilot` tool configured the same is done for .github/agents/<role>.agent.md (`model`,
    `models`, `reasoning-effort`), and a file there without any model line — the project's own
    choice, never changed — becomes one inbox question (_report_copilot_files_without_model).
    Everything else in the file, including a project's own text below the frontmatter, is left
    exactly as it is (tiers.py's refresh_project_bridge_frontmatter() carries that guarantee, and
    also never lets a single unreadable/unwritable file abort this step — it is skipped with a note
    instead, so the update still completes even though `.act/` was already replaced by step 5).
    `notes`, if given, collects those messages. The same step strikes the plain copies of refusal sentences in the
    project's own files (`refusal_unsaved`: the files with changes no commit holds, taken before the run; `struck`
    collects what was struck) and files the questions about the other copies, the open reports in the inbox and the
    inbox todos that are work of the assistant. Returns (summary, touched_paths)."""
    if plan:
        copilot_plan = ""
        try:
            if "copilot" in _project_tools(root):
                copilot_plan = (
                    ", and the model lists of the Copilot agent files under .github/agents/"
                    " and the description of Copilot role files still carrying their bridge's plain text"
                    ", and the `tools` line of Copilot role files still carrying Claude Code names"
                )
        except (OSError, ValueError):
            pass
        return (
            "would refresh model/effort frontmatter on every existing role bridge from the "
            "updated tiers table" + copilot_plan
            + ", and compare the own role files and rules with the refusal sentences of the template"
              " (a line that is only the sentence, with or without brackets of ids, is struck, one inbox question"
              " for every other line that is one of them), and list the open reports and the todos of the"
              " assistant in the inbox (one inbox question each)",
            [],
        )

    new_init = _import_fresh_init(root / ".act" / "scripts")
    if new_init is None or not hasattr(new_init, "tiers"):
        return "could not load tiers.py from the updated template; role bridge frontmatter left untouched", []
    try:
        changed = new_init.tiers.refresh_project_bridge_frontmatter(root, notes=notes)
        copilot = "copilot" in _project_tools(root)
        copilot_changed = (
            new_init.tiers.refresh_project_bridge_frontmatter(root, tool="copilot", notes=notes) if copilot else []
        )
    except (OSError, UnicodeDecodeError) as exc:
        # Belt and suspenders: refresh_project_bridge_frontmatter() already catches these per file
        # and never lets one bad file raise, but this step must not be able to abort the update
        # (already past step 5 -- .act/ is already replaced) even if that guarantee ever slips.
        if notes is not None:
            notes.append(f"role bridge frontmatter refresh failed ({exc.__class__.__name__}); left as it was")
        return "role bridge frontmatter refresh failed, left untouched", []
    omit_added = _add_omit_claude_md(root, new_init, notes)
    question = _report_copilot_files_without_model(root, new_init) if copilot else None
    described = _refresh_copilot_descriptions(root, new_init, _project_tools(root), notes) if copilot else []
    retooled = _refresh_copilot_tools(root, new_init, _project_tools(root), notes) if copilot else []
    done: list[RefusalHit] = []
    refusal_question = _report_refusal_sentences(root, notes, refusal_unsaved, done)
    reports_question = _report_open_reports(root, notes)
    todos_question = _report_assistant_todos(root, notes)
    if struck is not None:
        struck.extend(done)
    touched = [root / rel for rel in dict.fromkeys([*changed, *copilot_changed, *omit_added, *described, *retooled,
                                                    *(hit.file for hit in done)])]
    touched.extend(path for path in (question, refusal_question, reports_question, todos_question)
                   if path is not None)
    total = len(changed) + len(copilot_changed)
    summary = f"refreshed {total} role bridge(s)" if total else "no role bridge frontmatter changes"
    if copilot_changed:
        summary += f" ({len(copilot_changed)} in {new_init.COPILOT_AGENTS_DIR})"
    if omit_added:
        summary += f"; omitClaudeMd added to {len(omit_added)} role bridge(s)"
    if described:
        summary += f"; description refreshed in {len(described)} Copilot role file(s)"
    if retooled:
        summary += (f"; tools set to Copilot aliases in {len(retooled)} Copilot role file(s)"
                    " (Copilot loads changed agent files only in a new session)")
    if question is not None:
        summary += f"; inbox question filed: {COPILOT_NO_MODEL_TITLE}"
    if done:
        summary += f"; struck {len(done)} refusal sentence line(s): {_struck_names(done)}"
    if refusal_question is not None:
        summary += f"; inbox question filed: {REFUSAL_SENTENCES_TITLE}"
    if reports_question is not None:
        summary += f"; inbox question filed: {OPEN_REPORTS_TITLE}"
    if todos_question is not None:
        summary += f"; inbox question filed: {ASSISTANT_TODOS_TITLE}"
    return summary, touched


# ---------------------------------------------------------------------------
# Step 7 — reconcile hook entries (.claude/settings.json) and the .gitattributes/.gitignore
# template blocks against the just-replaced .act/ (init.py only ever writes these once, at
# creation time — a project initialized before a bridge existed, or before a later template
# revision changed one, is otherwise stuck on whatever it got back then, forever)
# ---------------------------------------------------------------------------

def _plan_settings_merge_lines(root: Path, new_act_dir: Optional[Path]) -> list[str]:
    """What the hook-entry merge would change in the project's settings files, worded by the installed init.py (plan
    mode: nothing is written), so the plan names every hook event, env key and `permissions.allow` entry it would add.
    The bridges are read as data from the fetched template (`new_act_dir`) when there is one; code is run only from the
    project's own installed `.act/`. A project whose installed init.py cannot be loaded gets no lines."""
    installed_init = _import_fresh_init(root / ".act" / "scripts")
    if installed_init is None or not hasattr(installed_init, "BRIDGES"):
        return []
    tools = _project_tools(root)
    bridges_dir = (new_act_dir or root / ".act") / "bridges"
    lines: list[str] = []
    for key, spec in installed_init.BRIDGES.items():
        if spec["kind"] != "json-merge" or (spec["tool"] is not None and spec["tool"] not in tools):
            continue
        src = bridges_dir / key
        if not src.is_file():
            continue
        try:
            message, _ = installed_init._merge_settings_hooks(src, root / spec["dest"], True, root)
        except (OSError, ValueError):
            continue
        if "already up to date" not in message:
            lines.append(message)
    return lines


def step_hooks_and_gitfiles(root: Path, plan: bool, new_act_dir: Optional[Path] = None) -> tuple[str, list[Path]]:
    """Re-applies init.py's hook-entry merge (every BRIDGES entry of kind "json-merge", gated by
    the project's configured tools the same way init.py gates it) and its
    .gitattributes/.gitignore template-block append, using the just-installed template's own
    init.py (loaded via _import_fresh_init, same as step_refresh_copies above) — so this reuses
    exactly the merge logic a fresh `init.py` run would apply instead of a second copy of it that
    could drift out of sync. Idempotent (a second run reports nothing to do), and safe to call
    from --catch-up too (its .act/ already matches a clean template state). Returns (summary,
    touched_paths)."""
    if plan:
        summary = (
            "would reconcile .claude/settings.json hook entries, .github/hooks/act.json (Copilot without Claude Code) "
            "and the .gitattributes/.gitignore template blocks and the IDE exclusions for .act-local/"
        )
        named = _plan_settings_merge_lines(root, new_act_dir)
        return (summary + "; " + "; ".join(named) if named else summary), []

    new_init = _import_fresh_init(root / ".act" / "scripts")
    if new_init is None:
        return (
            "could not load the updated template's init.py; hook entries and "
            ".gitattributes/.gitignore left untouched",
            [],
        )

    touched: list[Path] = []
    parts: list[str] = []

    tools = _project_tools(root)
    for key, spec in new_init.BRIDGES.items():
        if spec["kind"] != "json-merge":
            continue
        if spec["tool"] is not None and spec["tool"] not in tools:
            continue
        src = root / ".act" / "bridges" / key
        dest = root / spec["dest"]
        if not src.is_file():
            continue
        message, changed = new_init._merge_settings_hooks(src, dest, False, root)
        parts.append(message)
        if changed:
            touched.append(dest)

    # The hooks for Copilot without Claude Code (.github/hooks/act.json) are renewed from the same source; a
    # project with `claude-code` or without `copilot` gets none here (removal on a change of `tools` is
    # _sync_tool_bridges', doctor reports a file that is there anyway)
    if actlib.copilot_hooks_wanted(tools):
        recorded = actlib.read_generated(root)
        lock_generated = dict(recorded)
        hooks_message, hooks_touched = _apply_copilot_hooks(root, True, lock_generated)
        if hooks_message:
            parts.append(hooks_message)
        touched.extend(hooks_touched)
        if lock_generated != recorded:
            actlib.write_generated(lock_generated, root)

    # Not new_init.step_git_files(): its own touched-list also includes an *unchanged* existing
    # file (right for init.py's own first-ever commit, where the whole file is new either way),
    # which here would sweep a project's own, unrelated, already-uncommitted .gitignore/
    # .gitattributes edits into "chore: update template". Call
    # _append_block() directly instead and only mark a file touched when it actually changed.
    act_dir = root / ".act"
    attrs_msg, attrs_changed = new_init._append_block(
        root / ".gitattributes", act_dir / "bridges" / "gitattributes", False,
    )
    ignore_msg, ignore_changed = new_init._append_block(
        root / ".gitignore", act_dir / "bridges" / "gitignore-lines", False,
    )
    parts.append(attrs_msg)
    parts.append(ignore_msg)
    if attrs_changed:
        touched.append(root / ".gitattributes")
    if ignore_changed:
        touched.append(root / ".gitignore")

    # IDE exclusions for .act-local/ (JetBrains .iml, VS Code settings): one message per file, and only
    # a tracked file goes into the template commit.
    ide_messages, ide_changed = actlib.register_ide_excludes(root, False)
    parts.extend(f"IDE: {m}" for m in ide_messages)
    touched.extend(ide_changed)

    return ("; ".join(parts) if parts else "nothing to reconcile"), touched


# ---------------------------------------------------------------------------
# Step 8 — migrations
# ---------------------------------------------------------------------------

# Contract for a migration module (.act/migrations/NNN-slug.py, id = file stem): a plan(root)
# function returning a description without writing anything, and an apply(root) function that
# performs the change and returns (description, touched_paths) — the minimal shape for "--plan
# first, then run, repeatable", exercised by this script's test fixtures.
#
# A migration that moves a file the steps before step 8 read or write (the project's rule file) sets the
# module attribute `EARLY = True` on a line of its own: _finish_update runs the due ones as its very first
# action, ahead of every step that touches the project's files, and step 8 names them with the others (the
# --plan preview marks them "(runs first)"). Both kinds are recorded in `migrations_applied` the same way.
#
# Every migration must open with a comment header `# Purpose: <what it changes for the
# project> What this does: ...`. `--plan` shows the Purpose sentence per due migration, read as plain
# text from the fetched ref (never imported), so the human sees the effect before consenting; a
# migration without the header is listed as "(no Purpose header)".

def _load_migration(path: Path):
    saved = sys.modules.pop(path.stem, None)
    spec = importlib.util.spec_from_file_location(f"_act_migration_{path.stem}", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        return None
    finally:
        if saved is not None:
            sys.modules[path.stem] = saved
    return module


def _due_migration_ids(migrations_dir: Path) -> list[str]:
    """Migration ids (file stems) under `migrations_dir` not yet recorded as applied in the lock,
    sorted. Shared by the --plan preview and the consent-prompt note below, so a run that skips
    showing a diff (resume mode, --catch-up) still names which migrations it is about to apply
    instead of hiding them behind a plain "apply?"."""
    if not migrations_dir.is_dir():
        return []
    lock = actlib.read_lock()
    applied = set(lock.get("migrations_applied", []))
    return sorted(p.stem for p in migrations_dir.glob("[0-9][0-9][0-9]-*.py") if p.stem not in applied)


_PURPOSE_MAX = 200
_PURPOSE_READ_BYTES = 8192
_CONTROL_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*\x07?|\x1b.|[\x00-\x1f\x7f-\x9f]")
# Unicode categories dropped from the shown text: controls, format characters (bidi overrides,
# zero-width marks), private use, surrogates and line/paragraph separators.
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Zl", "Zp"})


def _migration_purpose(path: Path) -> str:
    """The `# Purpose:` sentence(s) of a migration's comment header, read as plain text — the file is
    never imported or executed (it comes from a freshly fetched ref; see the module docstring). Reads
    at most the first 8 KB as bytes, stops at the first non-comment line, joins the continuation lines
    of the paragraph up to `What this does` or the first empty comment line, strips control characters
    and ANSI escapes, bidi and other format characters (foreign text) and cuts to a fixed length at a
    word boundary. A symbolic link or anything but a regular file is not read. "(no Purpose header)"
    if none is found."""
    if path.is_symlink() or not path.is_file():
        return "(no Purpose header)"
    try:
        with path.open("rb") as handle:
            raw = handle.read(_PURPOSE_READ_BYTES)
    except OSError:
        return "(no Purpose header)"
    words: list[str] = []
    found = False
    for line in raw.decode("utf-8-sig", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped.startswith("#"):
            if found or stripped:
                break
            continue
        text = stripped[1:].strip()
        if not found:
            if text.startswith("Purpose:"):
                found = True
                text = text[len("Purpose:"):].strip()
            else:
                continue
        elif not text:
            break
        cut = text.find("What this does")
        if cut >= 0:
            words.append(text[:cut])
            break
        words.append(text)
    # Whitespace first (a TAB parts words), then the remaining controls and escapes go without a trace.
    visible = _CONTROL_RE.sub("", " ".join(" ".join(words).split()))
    visible = "".join(c for c in visible if unicodedata.category(c) not in _HIDDEN_CATEGORIES)
    purpose = " ".join(visible.split())
    if not purpose:
        return "(no Purpose header)"
    if len(purpose) > _PURPOSE_MAX:
        cut = purpose[: _PURPOSE_MAX - 1]
        if " " in cut:
            cut = cut[: cut.rfind(" ")]
        purpose = cut.rstrip(" ,;:") + "…"
    return purpose


def _plan_config_scaffold_line(root: Path, act_dir: Path) -> Optional[str]:
    """The extra plan line after the migrations line: what the scaffold `<act_dir>/skeleton/config.md`
    has and the project's docs/ai/config.md lacks (sections and keys, by key, never by heading
    words), or None when nothing is missing. Reads text only: nothing from `act_dir` is imported
    or run, and nothing is written."""
    try:
        gaps = actlib.config_scaffold_gaps_for(act_dir / "skeleton" / "config.md", root)
    except (OSError, UnicodeDecodeError):
        return None
    if not gaps:
        return None
    items = []
    for gap in gaps:
        if gap.mark_only:
            items.append(f"`<!-- act:{gap.mark} -->` (## {gap.heading}; only the mark if the section exists)")
        elif gap.whole:
            keys = ", ".join(f"`{key}`" for key, _ in gap.keys)
            items.append(f"## {gap.heading}" + (f" ({keys})" if keys else ""))
        else:
            items.extend(f"`{key}` (## {gap.heading})" for key, _ in gap.keys)
    if any(gap.maybe_present for gap in gaps):
        items.append("a section listed with its keys may already be there under the same or a translated heading: "
                     "then only its rows and mark line are added, never a second section")
    return ("[act]   [8/10] config.md lacks scaffold settings: " + "; ".join(items)
            + " -- the assistant adds them in language-docs after the update")


def _plan_migrations_summary(new_act_dir: Path) -> str:
    """`--plan` preview of step 8: which migrations the fetched checkout would apply, each with the
    `# Purpose:` sentence from its comment header, so the human sees the effect before consenting, not
    just a name. Only text is read, never imported — this script never runs code from a freshly
    fetched ref (see the module docstring); a real run only imports a migration once step 5 has made
    it the project's own .act/, which is what makes importing it safe."""
    migrations_dir = new_act_dir / "migrations"
    if not migrations_dir.is_dir():
        return "no .act/migrations/ directory"
    due = _due_migration_ids(migrations_dir)
    if not due:
        return "no due migrations"
    return f"would run {len(due)} migration(s):" + "".join(
        "\n" + line for line in _due_migration_lines(migrations_dir, due))


_EARLY_READ_BYTES = 65536
_EARLY_MARK_RE = re.compile(r"^EARLY[ \t]*=[ \t]*True[ \t]*(?:#.*)?$", re.MULTILINE)


def _migration_runs_first(path: Path) -> bool:
    """True when the migration's file marks it `EARLY = True`: it runs as the first thing of the update's
    closing steps, before anything reads or writes the project's rule files. Read as plain text, like the
    Purpose line (never imported from a fetched ref)."""
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            raw = handle.read(_EARLY_READ_BYTES)
    except OSError:
        return False
    return bool(_EARLY_MARK_RE.search(raw.decode("utf-8-sig", errors="replace")))


def _due_migration_lines(migrations_dir: Path, due: list[str]) -> list[str]:
    """One indented `<name>: <Purpose>` line per due migration; one that runs before everything else says so right
    after the colon (the name is always followed directly by `: `)."""
    return [f"[act]       {mid}: {'(runs first) ' if _migration_runs_first(migrations_dir / (mid + '.py')) else ''}"
            f"{_migration_purpose(migrations_dir / (mid + '.py'))}" for mid in due]


def _due_migrations_note(migrations_dir: Path) -> str:
    """Printed before a consent prompt: one line per migration this run would apply, then the
    parenthetical for the prompt. Resume mode (no .act/ diff left to show — it already matches the
    fetched template) and --catch-up both skip straight to a bare "apply?"/"catch up?" question;
    without this, approving either one would be a blind yes on migrations that a normal update's
    diff (step 3) would otherwise have surfaced. Prints nothing and returns an empty string if none
    are due, so the prompt text is unchanged in the common case."""
    due = _due_migration_ids(migrations_dir)
    if not due:
        return ""
    print(f"[act]   {len(due)} migration(s) due:")
    print("\n".join(_due_migration_lines(migrations_dir, due)))
    return f" ({len(due)} migration(s) due, listed above)"


def _migration_leftover_file(root: Path, stem: str) -> Path:
    return root / ".act-local" / f"migration-{stem}-paths.json"


def _status_snapshot(root: Path, held: frozenset[str]) -> Optional[dict[str, str]]:
    """The project's `git status` as {path: XY code}, minus the owner's held-back files; None when git cannot
    say (no repository, no git): a migration then runs without the record."""
    try:
        result = actlib.git_run(
            root, ["status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"], text=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    snapshot: dict[str, str] = {}
    for entry in result.stdout.split(b"\0"):
        if len(entry) < 4:
            continue
        rel = entry[3:].decode("utf-8", errors="surrogateescape")
        if rel not in held:
            snapshot[rel] = entry[:2].decode("ascii", errors="replace")
    return snapshot


def _paths_changed_since(before: Optional[dict[str, str]], after: Optional[dict[str, str]]) -> list[str]:
    """Paths that are new in `after` or carry another status code than in `before`."""
    if before is None or after is None:
        return []
    return sorted(rel for rel, code in after.items() if before.get(rel) != code)


def _read_migration_leftover(root: Path, stem: str) -> list[str]:
    try:
        data = json.loads(_migration_leftover_file(root, stem).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [rel for rel in data if isinstance(rel, str)] if isinstance(data, list) else []


def _printable_path(rel: str) -> str:
    """A path for a message: bytes that are not valid UTF-8 shown as escapes, never raising on output."""
    return rel.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="backslashreplace")


def _settle_migration_leftovers(root: Path, applied: list[str], no_commit: bool, notes: list[str]) -> None:
    """Delete the paths files of migrations whose paths a commit has taken in. With `no_commit`, or when the
    migration is not in this template any more, nothing will commit them: the paths go into `notes` (to commit by
    hand) and the file is deleted all the same, since nothing reads it again. Best effort."""
    folder = root / ".act-local"
    try:
        files = sorted(folder.glob("migration-*-paths.json"))
    except OSError:
        return
    for file in files:
        stem = file.name[len("migration-"):-len("-paths.json")]
        gone = not (root / ".act" / "migrations" / f"{stem}.py").is_file()
        if stem not in applied and not gone:
            continue  # its migration is still to run: the next update commits the paths
        if no_commit or gone:
            paths = _read_migration_leftover(root, stem)
            why = "this template has no such migration any more" if gone else "--no-commit"
            if paths:
                notes.append(f"migration {stem} had changed {len(paths)} path(s) in an aborted run ({why}); commit "
                             f"them by hand: {', '.join(_printable_path(rel) for rel in paths[:10])}"
                             + (f", … and {len(paths) - 10} more" if len(paths) > 10 else ""))
        try:
            file.unlink()
        except OSError:
            pass


def step_migrate(root: Path, plan: bool, first: bool = False,
                 held: frozenset[str] = frozenset()) -> tuple[str, list[str], list[Path]]:
    """Returns (summary, newly_applied_ids, touched_paths). With `first` only the due migrations that mark
    themselves `EARLY = True` run (the update does that before anything reads or writes the project's rule
    files), and a run with none due says nothing (an empty summary); without it, the due ones that do not.

    Before each `apply` the project's `git status` is recorded (minus `held`, the owner's files with
    uncommitted changes); the paths that differ afterwards are added to the paths the migration returns. When
    `apply` raises, those paths are written to `.act-local/migration-<id>-paths.json`, named in the error
    and the exception goes on; the next update's run of that migration adds them to its commit paths, and
    the caller deletes the file after the commit (`_settle_migration_leftovers`).
    Covered: a raise inside `apply`. Not covered: a process killed without an exception (no handler runs, no
    file is written); a path the owner's own work changed meanwhile counts as the migration's; a file that
    was already changed before the record, in the same state, is not seen. EARLY migrations run before the
    caller's held set is final (it may grow after them), so a file held back only later can be named here."""
    migrations_dir = root / ".act" / "migrations"
    if not migrations_dir.is_dir():
        return ("" if first else "no .act/migrations/ directory"), [], []

    lock = actlib.read_lock()
    applied = set(lock.get("migrations_applied", []))
    due = sorted(p for p in migrations_dir.glob("[0-9][0-9][0-9]-*.py") if p.stem not in applied)
    # the ones that run first are told apart by their own mark, as the --plan preview does
    due = [p for p in due if _migration_runs_first(p) == first]
    if not due:
        return ("" if first else "no due migrations"), [], []

    if plan:
        planned = []
        for path in due:
            module = _load_migration(path)
            description = module.plan(root) if module and hasattr(module, "plan") else "(could not load plan())"
            planned.append(f"{path.stem}: {description}")
        return "would run: " + "; ".join(planned), [], []

    newly_applied: list[str] = []
    touched: list[Path] = []
    ran = []
    for path in due:
        module = _load_migration(path)
        if module is None or not hasattr(module, "apply"):
            ran.append(f"{path.stem}: skipped, could not load")
            continue
        plan_description = module.plan(root) if hasattr(module, "plan") else ""
        print(f"[act]   {path.stem} --plan: {plan_description}")
        carried = _read_migration_leftover(root, path.stem)  # paths an earlier, aborted run of it changed
        before = _status_snapshot(root, held)
        try:
            result = module.apply(root)
        except BaseException as exc:  # also a Ctrl-C or a migration's sys.exit: the paths are written first
            changed = sorted(set(carried) | set(_paths_changed_since(before, _status_snapshot(root, held))))
            if not changed:
                raise
            leftover = _migration_leftover_file(root, path.stem)
            try:
                leftover.parent.mkdir(parents=True, exist_ok=True)
                # ASCII escapes: a path that is not valid UTF-8 (read back as lone surrogates) round-trips
                leftover.write_bytes(json.dumps(changed).encode("utf-8"))
                where = f"listed in {leftover.relative_to(root).as_posix()}, the next update commits them"
            except (OSError, ValueError) as write_exc:
                where = f"could not be listed in {leftover.name} ({write_exc.__class__.__name__}: {write_exc})"
            shown = [_printable_path(rel) for rel in changed]
            message = (
                f"migration {path.stem} failed ({exc.__class__.__name__}: {exc}) after it changed "
                f"{len(changed)} path(s), {where}: {', '.join(shown[:10])}"
                + (f", … and {len(shown) - 10} more" if len(shown) > 10 else ""))
            if not isinstance(exc, Exception):
                print(f"[act] {message}", file=sys.stderr)
                raise
            raise RuntimeError(message) from exc
        description, touched_rel = result if isinstance(result, tuple) else (result, [])
        touched_rel = [*touched_rel, *carried,
                       *_paths_changed_since(before, _status_snapshot(root, held))]
        touched.extend(root / rel for rel in dict.fromkeys(touched_rel))
        newly_applied.append(path.stem)
        ran.append(f"{path.stem}: {description}")
        # Recorded right after each success, not once at the end — a later migration's failure
        # must not make this one rerun on the next attempt.
        actlib.write_lock({"migrations_applied": sorted(applied | set(newly_applied))})

    return "; ".join(ran), newly_applied, touched


# ---------------------------------------------------------------------------
# Step 9 — refresh the generated bridges, then hand off to doctor.py
# ---------------------------------------------------------------------------

def _refresh_generated_bridges(root: Path, plan: bool) -> tuple[str, list[Path]]:
    """Re-derives CLAUDE.md/AGENTS.md/docs/ai/local/rules.md from .act/bridges/ (whichever of them is
    still exactly as it was last generated) before doctor.py runs — the same re-derivation
    dispatch.py's SessionStart hook does for an unedited copy (checks.session._refresh_bridges).
    Without this, doctor's import check (check_imports) still sees the *old* docs/ai/
    rules.md — the one from before this update replaced .act/rules/ — and reports every rule
    file new in this template revision as "named but not imported", a false positive that would
    otherwise clear itself only the next time a session starts. Reuses the hook's own
    function rather than rebuilding the re-derivation logic a second time, so a later change to
    which bridges dispatch.py re-derives never has to be kept in sync in two places.

    Under `session-start-refresh: warn` or `off` the project has asked for no automatic rewrite of
    generated files, so this reports "would refresh" with the file list and writes nothing, exactly
    like --plan; the recorded hashes stay as they are, so the files do not look edited locally
    afterwards (they are refreshed by the next run under the default mode).

    Returns (summary, touched) — `touched` are the absolute paths actually rewritten (empty under
    plan, which must write nothing, same contract as every other step here)."""
    hooks_dir = root / ".act" / "hooks"
    if not hooks_dir.is_dir():
        return "bridge refresh skipped (.act/hooks not found)", []
    hooks_path = str(hooks_dir)
    added = hooks_path not in sys.path
    if added:
        sys.path.insert(0, hooks_path)
    try:
        from checks.session import _refresh_bridges
    except Exception as exc:  # best effort — a hook-side import error must not abort the update
        return f"bridge refresh skipped ({exc})", []
    finally:
        if added:
            sys.path.remove(hooks_path)

    refresh_mode = actlib.read_config(root).get("session-start-refresh", "").strip().lower()
    report_only = plan or refresh_mode in ("warn", "off")
    try:
        changed, refreshed, bootstrapped = _refresh_bridges(root, write=not report_only, only_changed=not plan)
    except Exception as exc:  # same as the session hook: a failed refresh is reported, never aborts the update
        return f"bridge refresh failed ({exc})", []
    if not report_only:
        try:
            if actlib.read_cache().get("warn_notes_digest"):
                actlib.write_cache({"warn_notes_digest": ""})  # a syncing run: an earlier warn record is obsolete
        except OSError:
            pass
    if not refreshed and not changed and not bootstrapped:
        return ("bridges current" if report_only and not plan else "no generated bridges due for refresh"), []
    verb = "would refresh" if report_only else "refreshed"
    parts = [f"{verb} {', '.join(refreshed)}"] if refreshed else []
    if report_only and not plan and (refreshed or bootstrapped):
        parts.append(f"not written: session-start-refresh is {refresh_mode}")
    if bootstrapped:
        # A raw `git pull` landed the template's own bootstrap CLAUDE.md/AGENTS.md on top
        # of the project's real bridge -- not a local edit, rewritten the same as `refreshed`
        # above, just called out separately so `--catch-up` explains why the "edited locally"
        # rule did not apply here.
        bootstrap_verb = "would replace" if report_only else "replaced"
        parts.append(f"{bootstrap_verb} {', '.join(bootstrapped)} (template bootstrap file, not a local edit)")
    if changed:
        parts.append(f"left {', '.join(changed)} (edited locally)")
    touched = [] if report_only else [root / rel for rel in refreshed + bootstrapped]
    return "; ".join(parts), touched


_REQUIRES_RE = re.compile(r"^requires-template:[ \t]*>=(\d+)\.(\d+)\.(\d+)[ \t]*\r?$", re.MULTILINE)


def step_packages(root: Path, act_dir: Path, notes: Optional[list[str]] = None) -> list[str]:
    """The package section of an update: nothing for a project without active packages, else one line naming how
    many there are and one line per package: whether the `requires-template` of its `package.md` is met by the template
    now on disk (`act_dir`'s VERSION; under --plan the fetched one), and with `packages-update: ask` whether
    `.act-local/packages/` holds a zip of a higher version. A package that is not intact (its folder is missing or a file
    differs from the lock) is named with the way to fix it. Reads only: nothing is fetched, written or run. A requirement
    that is not met also goes into `notes` (an open point of the update)."""
    active = actlib.read_packages(root)
    if not active:
        return []
    try:
        import package_load  # deferred: only a project with packages needs these
        import packages
    except ImportError:
        return []
    template = packages.stable(_read_version_file(act_dir)[0])
    ask = actlib.read_config(root).get("packages-update", "ask").strip("`").strip().lower() != "off"
    lines = [f"packages: {len(active)} active; this update fetches nothing for them and runs no package code"]
    for package_id, entry in sorted(active.items()):
        version = str(entry.get("version", "?"))
        package = package_load.read_package(root, package_id, entry)
        parts: list[str] = []
        if not package.intact:
            parts.append(f"not intact ({package.problems[0]}): `python .act/scripts/doctor.py` names the fix")
        else:
            found = _REQUIRES_RE.search(package.text("package.md")) if "package.md" in package.data else None
            if found is None:
                parts.append("no `requires-template` line")
            else:
                need = (int(found.group(1)), int(found.group(2)), int(found.group(3)))
                need_text = ".".join(str(n) for n in need)
                if template is None:
                    parts.append(f"requires template >={need_text}, the template's version cannot be read")
                elif template >= need:
                    parts.append(f"requires template >={need_text}, met by {'.'.join(str(n) for n in template)}")
                else:
                    text = (f"requires template >={need_text}, NOT met by {'.'.join(str(n) for n in template)}: look for a "
                            f"newer version (`/act-packages add {package_id}`) or `python .act/scripts/packages.py remove {package_id}`")
                    parts.append(text)
                    if notes is not None:
                        notes.append(f"package {package_id} {version}: {text}")
        newest = packages.newest_zip(root, package_id) if ask else None
        if newest is not None:
            zip_version = packages.stable(newest.name[len(package_id) + 1:-len(".zip")])
            have = packages.stable(version)
            if zip_version is not None and have is not None and zip_version > have:
                parts.append(f"newer zip {'.'.join(str(n) for n in zip_version)} in .act-local/packages/: "
                             "`/act-packages update` shows one plan and diff for every package with a newer version")
        lines.append(f"  {package_id} {version}: " + "; ".join(parts))
    return lines


def _is_todo_file(path: Path) -> bool:
    """True when the file's front matter has `kind: todo` (the file name says nothing)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if not text.startswith("---"):
        return False
    head = text.split("\n---", 1)[0]
    return re.search(r"(?m)^kind:\s*todo\s*$", head) is not None


def _is_journal_path(rel: str) -> bool:
    """Whether the project-relative `rel` lies directly in the journal folder (entries.KIND_DIR["ledger"]): the
    doctor's findings without a decision stand there as one entry."""
    return Path(rel).parent.as_posix() == entries.KIND_DIR["ledger"].as_posix()


def _is_task_path(rel: str) -> bool:
    """Whether the project-relative `rel` lies directly in the task folder (entries.KIND_DIR["task"]): the doctor
    files the settings gaps of docs/ai/config.md as a task for the assistant."""
    return Path(rel).parent.as_posix() == entries.KIND_DIR["task"].as_posix()


def step_doctor(root: Path, plan: bool) -> tuple[str, list[Path], list[Path]]:
    """Returns (summary, inbox_paths, touched). doctor.py's own exit codes: 0 = no findings, 1 =
    findings (not an error — when the set of findings changed it already wrote the ones without a decision as one
    journal entry in docs/ai/work/ledger/, per new tier proposal and per group of findings with a choice one inbox
    question, and the settings gaps of docs/ai/config.md as one task in docs/ai/work/tasks/, each announced by a
    `doctor.py: wrote <path>` line), 2 = a real failure. `inbox_paths` holds every file doctor.py wrote, whatever
    folder it lies in (they all go into the commit): the journal entry (named by its folder), tasks (named by theirs),
    questions and todos in the inbox (a todo is a written file whose front matter has `kind: todo`; the summary names
    it as todo(s), never as question(s); the finding count part appears only with a journal entry, or when nothing
    else was written). `touched` carries
    the bridge files _refresh_generated_bridges rewrote, so the caller can add them to the commit
    alongside the inbox files."""
    bridge_summary, bridge_touched = _refresh_generated_bridges(root, plan)
    if not plan:
        try:
            _record_rules_offered(root)
        except (OSError, UnicodeDecodeError):
            pass
    doctor_path = root / ".act" / "scripts" / "doctor.py"
    if not doctor_path.is_file():
        return f"{bridge_summary}; doctor not available", [], bridge_touched
    if plan:
        return f"{bridge_summary}; would run: python .act/scripts/doctor.py --inbox", [], []
    result = subprocess.run(
        [sys.executable, str(doctor_path), "--inbox"], cwd=root, capture_output=True, text=True, encoding="utf-8",
        errors="replace",
    )
    if result.returncode not in (0, 1):
        detail = (result.stderr or result.stdout).strip().splitlines()
        last = detail[-1] if detail else f"exit code {result.returncode}"
        return f"{bridge_summary}; doctor.py --inbox failed (update not aborted over this): {last}", [], bridge_touched

    lines = result.stdout.splitlines()
    wrote = [line[len("doctor.py: wrote "):].strip() for line in lines if line.startswith("doctor.py: wrote ")]
    # `doctor.py: closed <inbox path> (<why>), archived as <archive path>`: the removed inbox file goes to the
    # commit as a deletion, the archive copy as a new file.
    closed_pairs = [m.groups() for m in (re.match(r"doctor\.py: closed (\S+) \(.*\), archived as (\S+)\s*$", line)
                                         for line in lines) if m]
    inbox_paths = [root / rel for rel in wrote]
    for old, new in closed_pairs:
        inbox_paths += [root / old, root / new]
    if result.returncode == 0 and not [rel for rel in wrote if not _is_journal_path(rel)] and not closed_pairs:
        # a journal entry the doctor still wrote is committed, the run reports no findings all the same
        return f"{bridge_summary}; doctor.py --inbox ran, no findings", inbox_paths, bridge_touched

    # the newest journal entry of this run is the findings entry; a task is the settings gaps; the rest of what the
    # doctor wrote is in the inbox
    reports = [rel for rel in wrote if _is_journal_path(rel)][-1:]
    tasks = [rel for rel in wrote if _is_task_path(rel)]
    others = [rel for rel in wrote if rel not in reports and rel not in tasks]
    todos = [rel for rel in others if _is_todo_file(root / rel)]
    questions = [rel for rel in others if rel not in todos]
    # doctor.py's closing count holds every finding; a question (a tier proposal, a group with a choice) stands for
    # findings the count holds anyway.
    count_match = re.match(r"(\d+) finding", lines[-1].strip()) if lines else None
    count = count_match.group(1) if count_match else "some"
    parts = []
    if reports or not (questions or todos or tasks or closed_pairs):
        parts.append(f"{count} finding(s) -> {', '.join(reports) if reports else 'docs/ai/work/ledger/ (unchanged)'}")
    if questions:
        parts.append(f"{len(questions)} question(s) -> {', '.join(questions)}")
    if todos:
        parts.append(f"{len(todos)} todo(s) -> {', '.join(todos)}")
    if tasks:
        parts.append(f"{len(tasks)} task(s) -> {', '.join(tasks)}")
    if closed_pairs:
        parts.append(f"closed {len(closed_pairs)} refusal question{'s' if len(closed_pairs) != 1 else ''} "
                     f"of an earlier version -> {', '.join(new for _, new in closed_pairs)}")
    return f"{bridge_summary}; " + "; ".join(parts), inbox_paths, bridge_touched


# ---------------------------------------------------------------------------
# Step 10 — .act-lock.json + commit
# ---------------------------------------------------------------------------

def _folder_source_fingerprint(root: Path, source: str, keep_commit: bool) -> str:
    """Fingerprint of the MANIFEST.json of a source that is a plain folder without git, as it is
    now -- what the session start compares the folder against later. The project's own manifest is
    rebuilt after the copy and can differ from the source's, so it cannot serve for that. "" for a
    git source, a folder without a manifest, or a catch-up run (nothing was fetched, so the lock
    keeps what it has)."""
    if keep_commit:
        template = actlib.read_lock().get("template") or {}
        return str(template.get("source_fingerprint") or "")
    if not source:
        return ""
    folder = Path(root, source)
    if not folder.is_dir() or (folder / ".git").exists():
        return ""
    return manifest.manifest_fingerprint(folder / ".act")


def step_lock(
    root: Path, plan: bool, source: str, new_copies: dict[str, dict], fetched_commit: Optional[str],
    keep_commit: bool = False, ref: Optional[str] = None,
) -> str:
    """`ref` is the tag or branch the state came from (recorded as template.ref; None keeps the
    ref the lock already has, e.g. for a plain --catch-up). `fetched_commit` is what step_fetch actually cloned (None for a plain-directory source, or
    when this is a catch-up run with no fetch at all) — recorded as-is when known, so a later
    session's `git ls-remote` comparison (dispatch.py) has something real to compare against;
    falls back to .act/VERSION's own "commit=" line otherwise. `keep_commit` (a plain --catch-up:
    nothing was fetched, so nothing new is known) keeps the lock's recorded commit and source
    when neither the fetch nor VERSION names one -- an empty commit would switch off the
    downgrade guard and every reader of the installed commit."""
    if plan:
        return "would update .act-lock.json (template.version/commit/source, copies, migrations)"
    version, disk_commit = _read_version_file(root / ".act")
    commit = fetched_commit if fetched_commit is not None else disk_commit
    if keep_commit and not commit:
        old = actlib.read_lock().get("template", {})
        commit = str(old.get("commit", "") or "")
        source = source or str(old.get("source", "") or "")
    if ref is None:
        ref = str(actlib.read_lock().get("template", {}).get("ref", "") or "")
    manifest_hash = manifest.manifest_fingerprint(root / ".act")
    actlib.write_lock({
        "template": {
            "version": version, "commit": commit, "source": source, "ref": ref,
            "manifest_sha256": manifest_hash,
            "source_fingerprint": _folder_source_fingerprint(root, source, keep_commit),
        },
        "copies": new_copies,
    })
    return f"lock updated (version '{version}')"


def _git_ignored(root: Path, rels: list[str]) -> set[str]:
    """The subset of `rels` that git ignores (`git check-ignore -z --stdin`, paths on stdin because a big
    update can exceed the Windows command line; no `--no-index`, so a tracked path is never reported).
    Exit 1 = none ignored; any exit other than 0 or 1 raises."""
    result = subprocess.run(
        ["git", "check-ignore", "-z", "--stdin"], cwd=root, capture_output=True, text=True, encoding="utf-8",
        errors="surrogateescape",  # exact round trip of a legacy-encoded name
        input="".join(f"{rel}\0" for rel in rels),
    )
    if result.returncode == 1:
        return set()
    if result.returncode != 0:
        raise RuntimeError(f"git check-ignore failed with exit {result.returncode}: {result.stderr.strip()}")
    return {entry for entry in result.stdout.split("\0") if entry}


def _left_out_note(left_out: list[str]) -> str:
    """The result-line suffix naming the paths left out because git ignores them (at most ten)."""
    if not left_out:
        return ""
    shown = ", ".join(left_out[:10])
    more = f", … and {len(left_out) - 10} more" if len(left_out) > 10 else ""
    return f"; left out {len(left_out)} path(s) git ignores: {shown}{more}"


def _ls_names(root: Path, group: list[str], *flags: str) -> list[str]:
    """Names `git ls-files -z <flags> -- <group>` lists (literal pathspecs: `[`, `*`, `?` are plain
    characters; a directory in `group` matches everything under it)."""
    out = _git(["--literal-pathspecs", "-c", "core.quotepath=false", "ls-files", "-z", *flags, "--", *group], cwd=root)
    return [name for name in out.stdout.split("\0") if name]


def _never_worth_naming(rel: str) -> bool:
    """Bytecode caches are always ignored and never worth a mention."""
    return "__pycache__" in rel.split("/") or rel.endswith(".pyc")


def step_commit(root: Path, plan: bool, no_commit: bool, paths: list[Path],
                struck: Optional[list[str]] = None) -> str:
    """Commit what the update wrote, by path only (never a tree-wide add), every git call with
    `--literal-pathspecs`. `struck`: `file:line` of each refusal-sentence line the run struck; the commit
    message names them in a paragraph of their own. Per named path:
    - a file or directory git tracks is staged with `git add -u` (its changes and deletions, even where
      a pattern ignores it; a tracked file a run deleted counts, a directory with tracked files under it
      counts as one path);
    - under a directory, new files git does not ignore are added by exact name; new files git ignores
      are left out and named in the result, never forced in (`git add` refuses an ignored path, exit 1),
      except bytecode caches;
    - a named untracked file that git ignores is left out and named the same way, else added.
    `plan` only reads (`ls-files`, `check-ignore`) and counts and names the same."""
    if no_commit:
        return "--no-commit: left staged/unstaged for the caller"
    actlib.check_pinned_root()
    all_rels = {str(p.relative_to(root)).replace("\\", "/"): p for p in paths}
    # What git tracks at or under the named paths (an index query, chunked for the command line).
    tracked_names: set[str] = set()
    for group in _path_chunks(sorted(all_rels)):
        tracked_names |= set(_ls_names(root, group))
    tracked_dirs = {"/".join(parts[:i]) for parts in (n.split("/") for n in tracked_names) for i in range(1, len(parts))}
    tracked_files: list[str] = []
    dirs: list[str] = []
    loose_files: list[str] = []
    for rel in sorted(all_rels):
        if rel in tracked_names:
            tracked_files.append(rel)
        elif rel in tracked_dirs or all_rels[rel].is_dir():
            dirs.append(rel)
        elif all_rels[rel].exists():
            loose_files.append(rel)
        # else: a missing path git does not track has nothing to commit
    dirs_tracked = [d for d in dirs if d in tracked_dirs]
    new_files: set[str] = set()
    ignored_new: set[str] = set()
    prefixes = tuple(f"{d}/" for d in dirs)  # `ls-files -o` also matches a sibling such as `.act-local` for `.act`
    for group in _path_chunks(dirs):
        new_files |= {n for n in _ls_names(root, group, "-o", "--exclude-standard") if n.startswith(prefixes)}
        ignored_new |= {n for n in _ls_names(root, group, "-o", "-i", "--exclude-standard")
                        if n.startswith(prefixes) and not _never_worth_naming(n)}
    ignored_loose: set[str] = _git_ignored(root, loose_files) if loose_files else set()
    add_new = sorted(new_files | {rel for rel in loose_files if rel not in ignored_loose})
    add_tracked = sorted(set(tracked_files) | set(dirs_tracked))
    rels = sorted(set(add_tracked) | set(add_new))
    note = _left_out_note(sorted(ignored_new | ignored_loose))
    if not rels:
        return f"nothing to commit{note}"
    if plan:
        return f"would commit {len(rels)} path(s): {', '.join(rels)}{note}"
    # The paths go to git on stdin (`--pathspec-from-file`), not as arguments: a big update can name
    # more paths than a Windows command line holds.
    if add_tracked:
        actlib.git_pathspec_stdin(["--literal-pathspecs", "add", "-u"], add_tracked, cwd=root)
    if add_new:
        actlib.git_pathspec_stdin(["--literal-pathspecs", "add"], add_new, cwd=root)
    staged = False
    for group in _path_chunks(rels):
        diff = _git(["--literal-pathspecs", "diff", "--cached", "--quiet", "--", *group], cwd=root, check=False)
        if diff.returncode == 1:
            staged = True
            break
        if diff.returncode != 0:
            raise RuntimeError(f"git diff --cached --quiet failed: {diff.stderr.strip()}")
    if not staged:
        return f"nothing staged, no commit made{note}"
    # The pathspec restricts the commit to these paths, same as the add above — never the whole
    # index, so changes staged elsewhere by something else running concurrently stay untouched.
    message = ["-m", "chore: update template"]
    if struck:
        message += ["-m", "Struck lines that only repeated a refusal sentence the template now carries itself "
                          "(file:line, one line each):\n" + "\n".join(f"- {name}" for name in struck)]
    actlib.git_pathspec_stdin(["--literal-pathspecs", "commit", *message], rels, cwd=root)
    sha = _git(["rev-parse", "--short", "HEAD"], cwd=root).stdout.strip()
    return f"committed {len(rels)} path(s) as {sha}{note}"


# ---------------------------------------------------------------------------
# Branch hint
# ---------------------------------------------------------------------------



def _default_branch(root: Path) -> Optional[str]:
    result = _git(["symbolic-ref", "refs/remotes/origin/HEAD"], cwd=root, check=False)
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip().rsplit("/", 1)[-1]
    result = _git(["branch", "--show-current"], cwd=root, check=False)
    return result.stdout.strip() or None


def _maybe_print_branch_hint(root: Path, notes: list[str]) -> None:
    config = actlib.read_config()
    if config.get("update-branch-hint", "").strip().lower() == "off":
        return
    current = _git(["branch", "--show-current"], cwd=root, check=False).stdout.strip()
    default = _default_branch(root)
    if not current or not default or current == default:
        return
    print(
        "[act] This changes rules and bridges project-wide; on a feature branch the others get "
        "it only with the merge."
    )


# ---------------------------------------------------------------------------
# Resume detection — step 3 found no .act/ diff, but a previous run may have been interrupted
# between step 5 (replace) and step 10 (lock write)
# ---------------------------------------------------------------------------

def _migrations_due(root: Path, lock: dict) -> bool:
    migrations_dir = root / ".act" / "migrations"
    if not migrations_dir.is_dir():
        return False
    applied = set(lock.get("migrations_applied", []))
    return any(p.stem not in applied for p in migrations_dir.glob("[0-9][0-9][0-9]-*.py"))


def _resume_needed(root: Path, fetched_commit: Optional[str]) -> bool:
    """True when .act/ already matches the fetched template (step_show_diff found nothing) but the
    run that put it there never finished going through update.py — either an update.py run that
    crashed between step 5 and step 10, or a project's .act/ having been brought to that state by
    something other than update.py entirely (e.g. a plain `git pull` of the shared history:
    both look identical from here, and both need the same catch-up). Steps 6-10 then still need to
    run instead of reporting "nothing to update".

    When `fetched_commit` is known (a git source), it is compared directly against the lock's
    recorded commit — the correct, unambiguous signal. For a plain-directory source (no git commit
    to compare, e.g. this script's own test fixtures) this falls back to the previous check: the
    disk .act/VERSION text against what the lock recorded."""
    lock = actlib.read_lock()
    template = lock.get("template", {})
    if fetched_commit is not None:
        if fetched_commit != template.get("commit", ""):
            return True
        return _migrations_due(root, lock)
    disk_version, disk_commit = _read_version_file(root / ".act")
    if disk_version != template.get("version", "") or disk_commit != template.get("commit", ""):
        return True
    return _migrations_due(root, lock)


# ---------------------------------------------------------------------------
# Self-relaunch — step 5 just replaced .act/scripts/{update,init,actlib,entries,board}.py on disk, but this
# process already has the *old* versions loaded in memory (Python does not hot-reload a running
# module); steps 6-10 calling into their own top-level functions (not the ones already reached via
# _import_fresh_init, e.g. step_hooks_and_gitfiles itself) would otherwise run with whatever
# update.py looked like before this update, and only actually apply their own new behaviour on
# some *later*, unrelated invocation (the original gap). entries.py and board.py are in the list
# because update.py imports them at start-up (entries is used by _report_reset_edits). If any of
# them changed, re-exec a fresh process against the now-current update.py --catch-up (.act/ already
# matches; no fetch/diff/replace needed) so steps 6-10 run under their own current code, in the
# same overall `update.py` call the user made. Never reached in --plan (that branch returns
# before step 5's real call).
#
# Contract with the child: no new CLI arguments — a future child from an
# update further down the line would reject one it doesn't know yet — so what the parent already
# knows and the child cannot recompute for itself (the commit --catch-up's own no-fetch path never
# learns, and the consent/rescue decisions already made at steps 2/4) crosses via three env vars,
# read back only under the guard var below. This env-var contract is the stable half of the two:
# once named here, a var keeps its name and meaning, because the process that *sets* it is
# whatever update.py was on disk *before* this update (potentially much older than the one
# defining these names) and the process that *reads* it is always the fresh, current one -- a
# rename here breaks every project updating from a pre-rename version. Add a new var instead of
# repurposing one.
# ---------------------------------------------------------------------------

_SELF_RELAUNCH_GUARD_ENV = "ACT_UPDATE_RESTARTED"
_SELF_RELAUNCH_FETCHED_COMMIT_ENV = "ACT_UPDATE_FETCHED_COMMIT"
_SELF_RELAUNCH_RESCUE_ENV = "ACT_UPDATE_RESCUE"
_SELF_RELAUNCH_NOTES_ENV = "ACT_UPDATE_NOTES"
_SELF_RELAUNCH_REF_ENV = "ACT_UPDATE_REF"
_SELF_RELAUNCH_FILES = ("update.py", "init.py", "actlib.py", "entries.py", "board.py", "rules.py", "act_profile.py")


def _scripts_fingerprint(root: Path) -> dict[str, str]:
    fingerprint = {}
    for name in _SELF_RELAUNCH_FILES:
        path = root / ".act" / "scripts" / name
        fingerprint[name] = actlib.sha256_file(path) if path.is_file() else ""
    return fingerprint


def _relaunch_after_replace(
    root: Path, args, source: str,
    fetched_commit: Optional[str], rescue_active: bool, notes: list[str], ref: Optional[str] = None,
    scaffold_changes: Optional[list[dict[str, str]]] = None,
    scaffold_replace: Optional[list[dict[str, str]]] = None, rules_before: Optional[str] = None,
) -> int:
    """--catch-up, not a plain re-run: the fetch/diff this process already did (steps 1-3) must
    not happen twice, and step 4's consent already covers this continuation, not a second
    decision -- hence --yes regardless of whether the original run passed it. `fetched_commit`
    (else --catch-up's step 10 would write an empty lock commit, making every later session think
    an update is still pending and update.py commit again next time), `rescue_active` (else a
    rescue's own files under docs/ai/local/ would be left out of this commit) and `notes`
    (anything step 1-3 already found, e.g. "--ref ignored") cross to the child via env, per the
    contract above -- guarded so a plain, user-run --catch-up never picks up stale values from the
    calling shell's own environment. The guard env var on the child is belt-and-suspenders against
    a recursive third generation of this (in practice unreachable: --catch-up's own code path
    never calls step_replace, so this check never fires for it) -- not needed for the single hop
    this actually performs, but cheap insurance against a future change coupling the two paths."""
    print("[act]   .act/scripts/update.py (or init.py/actlib.py) changed with this update -- continuing under the new version")
    child_argv = [
        sys.executable, str(root / ".act" / "scripts" / "update.py"),
        "--catch-up", "--source", source, "--yes",
    ]
    if args.no_commit:
        child_argv.append("--no-commit")
    if args.non_interactive:
        child_argv.append("--non-interactive")
    env = dict(os.environ)
    env[_SELF_RELAUNCH_GUARD_ENV] = "1"
    # A value of these variables in this process's own environment is never the child's: each is removed first and set
    # only from what this run holds.
    for stale in (_SELF_RELAUNCH_RESCUE_ENV, _SELF_RELAUNCH_REF_ENV, _SELF_RELAUNCH_NOTES_ENV,
                  _SELF_RELAUNCH_SCAFFOLD_ENV, _SELF_RELAUNCH_FETCHED_COMMIT_ENV, _SELF_RELAUNCH_RULES_ENV):
        env.pop(stale, None)
    if rules_before:
        env[_SELF_RELAUNCH_RULES_ENV] = rules_before
    if fetched_commit:
        env[_SELF_RELAUNCH_FETCHED_COMMIT_ENV] = fetched_commit
    if rescue_active:
        env[_SELF_RELAUNCH_RESCUE_ENV] = "1"
    if ref:
        env[_SELF_RELAUNCH_REF_ENV] = ref
    if notes:
        env[_SELF_RELAUNCH_NOTES_ENV] = json.dumps(notes)
    if scaffold_changes or scaffold_replace:
        # todos: what to file; replace: only relative paths and the SHA-256 of each copy, never content
        env[_SELF_RELAUNCH_SCAFFOLD_ENV] = json.dumps({"todos": scaffold_changes or [],
                                                       "replace": scaffold_replace or []})
    # The child's own output must appear after everything this process has already printed, not
    # interleaved ahead of it -- both share the same inherited stdout/stderr.
    sys.stdout.flush()
    sys.stderr.flush()
    result = subprocess.run(child_argv, cwd=root, env=env)
    return result.returncode


# ---------------------------------------------------------------------------
# Steps 6-10 + commit — shared by the normal flow (after step 5 replaces .act/) and --catch-up
# (which skips fetch/diff/replace because .act/ is already a clean, fetched-equivalent state)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Scaffold docs of a project -- a changed scaffold file reaches the project's copy
#
# The files under docs/ai/ (made from `.act/skeleton/`) and docs/README.md, docs/project/README.md and
# docs/project/glossary.md (made from three files under `.act/bridges/`) are written by init.py. When the template
# changes one of them, an update handles the project's copy by what it finds: a copy that still carries the
# `<!-- act:default -->` mark on line 1 and equals the installed template file (compared with LF line endings; a
# filled placeholder counts as a difference) was never touched by the project and is replaced by the new template
# file, written with the copy's own line endings; a copy that is translated (mark gone) or marked but changed gets one
# task (work of the assistant, in docs/ai/work/tasks/) with the scaffold diff and stays as it is. The decision is taken before `.act/` is replaced and handed to
# the relaunched process as relative paths with the SHA-256 of the copy at that time; that process replaces a file
# only if it is still a candidate of the new `.act/`, still marked and unchanged, and takes the content from the new
# `.act/` only. Only docs/ai/config.md has its own path (the scaffold gap check).
# ---------------------------------------------------------------------------

# The files under `.act/bridges/` that init.py writes as docs index files (init.BRIDGES, kind "docs-index") and where.
_DOCS_INDEX_BRIDGES = {
    "docs-readme.md": "docs/README.md",
    "glossary.md": "docs/project/glossary.md",
    "docs-project-readme.md": "docs/project/README.md",
}
_SCAFFOLD_DIFF_MAX_LINES = 150
_SELF_RELAUNCH_SCAFFOLD_ENV = "ACT_UPDATE_SCAFFOLD"
_SELF_RELAUNCH_RULES_ENV = "ACT_UPDATE_RULES_BEFORE"


def _scaffold_candidates(old_act: Path, new_act: Path) -> list[tuple[str, str, Path, Path]]:
    """(project file, scaffold file relative to `.act/`, installed copy, fetched copy) for each scaffold file the
    project got once from the template. docs/ai/config.md is not among them: the scaffold gap check covers it."""
    found: list[tuple[str, str, Path, Path]] = []
    skeleton = new_act / "skeleton"
    for path in sorted(skeleton.rglob("*")) if skeleton.is_dir() else []:
        rel = path.relative_to(skeleton).as_posix()
        if rel != "config.md" and path.is_file() and not path.is_symlink():
            found.append((f"docs/ai/{rel}", f"skeleton/{rel}", old_act / "skeleton" / rel, path))
    for name, dest in _DOCS_INDEX_BRIDGES.items():
        found.append((dest, f"bridges/{name}", old_act / "bridges" / name, new_act / "bridges" / name))
    return found


_BOM = b"\xef\xbb\xbf"


def _lf(data: bytes) -> bytes:
    """The bytes with LF line endings and without a UTF-8 BOM: what two scaffold texts are compared by."""
    if data.startswith(_BOM):
        data = data[len(_BOM):]
    return data.replace(b"\r\n", b"\n")


def _classify_scaffold_docs(root: Path, new_act: Path) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """(todos, replacements) for the scaffold files that differ between the installed `.act/` and the fetched one.
    A todo: {"project", "scaffold", "diff"} (unified diff, cut at _SCAFFOLD_DIFF_MAX_LINES) for a copy that lost the
    `<!-- act:default -->` mark or carries it but differs from the installed template file. A replacement:
    {"project", "scaffold", "diff", "sha256"} for a marked copy equal to the installed file after normalising line
    endings to LF (`sha256` is the hash of the copy's bytes now). Reads only. A file missing on either side (added or
    removed by the template) and a project file that is not there are no case."""
    todos: list[dict[str, str]] = []
    replacements: list[dict[str, str]] = []
    for dest, scaffold, old_path, new_path in _scaffold_candidates(root / ".act", new_act):
        project = root / dest
        if not (old_path.is_file() and new_path.is_file() and not new_path.is_symlink() and project.is_file()):
            continue
        try:
            old_bytes = _lf(old_path.read_bytes())
            new_bytes = _lf(new_path.read_bytes())
            project_raw = project.read_bytes()
            old_lines = old_bytes.decode("utf-8").split("\n")
            new_lines = new_bytes.decode("utf-8").split("\n")
        except (OSError, UnicodeDecodeError):
            continue
        if old_lines == new_lines:
            continue
        diff = list(difflib.unified_diff(old_lines, new_lines, f".act/{scaffold} (installed)",
                                         f".act/{scaffold} (new)", lineterm="", n=2))
        if len(diff) > _SCAFFOLD_DIFF_MAX_LINES:
            diff = diff[:_SCAFFOLD_DIFF_MAX_LINES] + [f"... ({len(diff) - _SCAFFOLD_DIFF_MAX_LINES} more lines)"]
        entry = {"project": dest, "scaffold": f".act/{scaffold}", "diff": "\n".join(diff)}
        if (actlib.has_default_mark(project) and not project.is_symlink() and _lf(project_raw) == old_bytes):
            replacements.append({**entry, "sha256": hashlib.sha256(project_raw).hexdigest()})
        else:
            todos.append({**entry, "marked": "1" if actlib.has_default_mark(project) else ""})
    return todos, replacements


def _changed_scaffold_docs(root: Path, new_act: Path) -> list[dict[str, str]]:
    """The scaffold files that get a task (see _classify_scaffold_docs)."""
    return _classify_scaffold_docs(root, new_act)[0]


def _plan_scaffold_docs_line(changes: list[dict[str, str]]) -> Optional[str]:
    if not changes:
        return None
    return ("[act]   [8/10] docs scaffold changed for translated or changed files: "
            + ", ".join(c["project"] for c in changes)
            + " -- the update leaves them as they are and files one task each (bring the copy up to date)")


def _plan_scaffold_replace_line(replacements: list[dict[str, str]]) -> Optional[str]:
    if not replacements:
        return None
    return ("[act]   [8/10] docs scaffold to be replaced (untranslated, unchanged): "
            + ", ".join(c["project"] for c in replacements))


def _print_scaffold_replacements(replacements: list[dict[str, str]]) -> None:
    """The content diff of each scaffold file the update is about to replace, shown with the diff before the yes."""
    if not replacements:
        return
    print("[act]   docs scaffold files to be replaced (untranslated, unchanged):")
    for item in replacements:
        print(f"[act]     replace: {item['project']}")
        for line in item["diff"].splitlines()[:20]:
            print(f"[act]       {line}")
        extra = len(item["diff"].splitlines()) - 20
        if extra > 0:
            print(f"[act]       ... {extra} more lines")


def _scaffold_handover(replacements: list[dict[str, str]]) -> list[dict[str, str]]:
    """What crosses to the relaunched process per file to replace: the path and the hash, never content."""
    return [{"project": item["project"], "sha256": item["sha256"]} for item in replacements]


def _apply_scaffold_replacements(root: Path, requested: list[dict[str, str]], notes: list[str]) -> list[Path]:
    """Replace the scaffold files named in `requested` ({"project", "sha256"}) by the file of the new `.act/` (already
    in place). A file is written only if its path is a scaffold candidate of `.act/`, it still carries the
    `<!-- act:default -->` mark and its SHA-256 is the one named; the content comes from `.act/` alone, with the line
    endings of the project's copy. Anything else is skipped (a changed copy with a note). Returns the paths written."""
    act = root / ".act"
    candidates = {dest: new_path for dest, _scaffold, _old, new_path in _scaffold_candidates(act, act)}
    written: list[Path] = []
    for item in requested:
        dest, digest = item.get("project"), item.get("sha256")
        if not isinstance(dest, str) or not isinstance(digest, str) or dest not in candidates:
            continue
        new_path, project = candidates[dest], root / dest
        if new_path.is_symlink() or not new_path.is_file() or project.is_symlink() or not project.is_file():
            continue
        try:
            current = project.read_bytes()
            content = _lf(new_path.read_bytes())
            content.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        try:
            inside = project.resolve().is_relative_to(root.resolve())
        except (OSError, RuntimeError):
            inside = False
        if not inside:
            notes.append(f"docs scaffold: {dest} resolves outside the project (a link in a parent folder) -- "
                         "not replaced")
            continue
        if not actlib.has_default_mark(project) or hashlib.sha256(current).hexdigest() != digest:
            notes.append(f"docs scaffold: {dest} changed since the update was planned -- not replaced")
            continue
        if b"\r\n" in current:
            content = content.replace(b"\n", b"\r\n")
        if current.startswith(_BOM):
            content = _BOM + content
        try:
            project.write_bytes(content)
        except OSError as error:
            notes.append(f"docs scaffold: {dest} not replaced ({error.__class__.__name__}: {error})")
            continue
        written.append(project)
    return written


def _scaffold_todo_text(language: str, change: dict[str, str]) -> tuple[str, str]:
    """(title, body) of the task for one changed scaffold file."""
    dest, scaffold, diff = change["project"], change["scaffold"], change["diff"]
    longest = max((len(run) for run in re.findall(r"`+", diff)), default=0)
    fence = "`" * max(3, longest + 1)
    title = actlib.localized(language, f"Bring the translation of {dest} up to date",
                             f"Übersetzung von {dest} nachziehen")
    if change.get("marked"):
        body = actlib.localized(
            language,
            f"The template changed its scaffold file `{scaffold}`. `{dest}` of this project still carries "
            "`<!-- act:default -->` but differs from the template file it came from, so the update left it as it is. "
            "The change of the scaffold:",
            f"Die Vorlage hat ihre Gerüstdatei `{scaffold}` geändert. `{dest}` dieses Projekts trägt noch "
            "`<!-- act:default -->`, weicht aber von der Vorlagendatei ab, aus der sie entstand, darum hat das Update "
            "die Datei nicht angefasst. Die Änderung des Gerüsts:")
    else:
        body = actlib.localized(
            language,
            f"The template changed its scaffold file `{scaffold}`. `{dest}` of this project has been translated or "
            "taken over (its first line is no longer `<!-- act:default -->`), so the update left it as it is. The "
            "change of the scaffold:",
            f"Die Vorlage hat ihre Gerüstdatei `{scaffold}` geändert. `{dest}` dieses Projekts ist übersetzt oder "
            "übernommen (die erste Zeile ist nicht mehr `<!-- act:default -->`), darum hat das Update die Datei nicht "
            "angefasst. Die Änderung des Gerüsts:")
    body += f"\n\n{fence}diff\n{diff}\n{fence}\n\n## " + actlib.localized(language, "Open", "Offen") + "\n\n"
    body += actlib.localized(
        language,
        f"- The assistant is to bring the translation up to date: it carries the change over into `{dest}` in the language "
        "of the file, leaves the marks (`<!-- act:... -->`) as they are, shows the diff and completes this task.",
        f"- Der Assistent zieht die Übersetzung nach: er überträgt die Änderung in `{dest}` in der Sprache der Datei, "
        "lässt die Marken (`<!-- act:... -->`) unverändert, zeigt den Diff und schließt diese Aufgabe ab.")
    return title, body + "\n"


def _file_scaffold_todos(root: Path, changes: list[dict[str, str]], notes: list[str]) -> list[Path]:
    """One task in docs/ai/work/tasks/ (entries.create_assistant_task: work of the assistant is a task, never an
    inbox todo) per changed scaffold file; the paths written. A file whose task is still open (a task whose name ends
    in the file's slug) gets no second one: a newer change is added to that task (_extend_scaffold_doc_task) and the
    task is in the list. A task that cannot be written goes into `notes`; the update goes on."""
    written: list[Path] = []
    language = actlib.docs_language(root)
    for change in changes:
        title, body = _scaffold_todo_text(language, change)
        slug = "scaffold-" + re.sub(r"[^a-z0-9]+", "-", change["project"].removesuffix(".md").lower()).strip("-")
        try:
            path, _entry_id, created = entries.create_assistant_task(root, title, body, slug)
            if not created and _extend_scaffold_doc_task(root, path, change, language):
                created = True  # the open task got the newer change: it is written, so printed and committed
        except (OSError, ValueError) as error:
            notes.append(f"docs scaffold: no task for {change['project']} ({error.__class__.__name__}: {error})")
            continue
        if created:
            written.append(path)
    return written


def _extend_scaffold_doc_task(root: Path, path: Path, change: dict[str, str], language: str) -> bool:
    """Add the diff of a newer scaffold change to the still open task at `path` as its own dated section, above the
    `## Open` part (else at the end), under the entries lock; the file's own line ending is kept. False, and nothing
    written, when the task already holds this diff."""
    diff = change["diff"]
    longest = max((len(run) for run in re.findall(r"`+", diff)), default=0)
    fence = "`" * max(3, longest + 1)
    today = date.today().isoformat()
    with entries._EntriesLock(root):
        raw = path.read_bytes().decode("utf-8")
        newline = "\r\n" if "\r\n" in raw else "\n"
        text = raw.replace("\r\n", "\n")
        if diff.replace("\r\n", "\n") in text:
            return False
        block = ["", actlib.localized(language, f"A further change of the scaffold, found {today}:",
                                      f"Eine weitere Änderung des Gerüsts, gefunden am {today}:"),
                 "", f"{fence}diff", diff.rstrip("\n"), fence]
        split = re.search(r"(?m)^(?:---[ \t]*\n+)?## (?:Open|Offen)[ \t]*$", text)
        at = split.start() if split else len(text)
        head, tail = text[:at].rstrip("\n"), text[at:]
        text = head + "\n" + "\n".join(block) + ("\n\n" + tail if tail else "\n")
        path.write_bytes(text.replace("\n", newline).encode("utf-8"))
    return True


def _print_tidy_preview(root: Path, notes: list[str]) -> None:
    """One line on what the next session start's .act-local/ tidy would do (the updated
    act_local_tidy.py, so this runs only after the self-relaunch). Never fails the update."""
    try:
        import act_local_tidy
        if act_local_tidy.tidy_mode(root) == "off":
            return
        items = act_local_tidy.plan(root)
        if items:
            summary = act_local_tidy.format_summary(items, act_local_tidy.is_first_run(root))
            if summary:
                print(f"[act] act-local-tidy: next session start: {summary}")
    except Exception as exc:
        notes.append(f".act-local tidy preview skipped ({exc.__class__.__name__}: {exc})")


_UPDATE_SKILL_TAIL = "skills/act-update/SKILL.md"


def _update_skill_copies(copies: object) -> dict[str, str]:
    """The lock's `copies` entries of the act-update skill (one per tool folder it is copied to): destination -> hash.
    An entry of another shape (a damaged lock) counts with an empty hash."""
    found: dict[str, str] = {}
    if not isinstance(copies, dict):
        return found
    for dest, entry in copies.items():
        if isinstance(dest, str) and dest.endswith(_UPDATE_SKILL_TAIL):
            found[dest] = str(entry.get("sha256", "")) if isinstance(entry, dict) else ""
    return found


def _skill_changed_notes(old: dict[str, str], new: dict[str, str]) -> list[str]:
    """One note when a copy of the act-update skill is new or differs from the one the lock recorded before this
    update: the session read the old text when it started and would carry on with it."""
    changed = sorted(dest for dest, digest in new.items() if old.get(dest) != digest)
    if not changed:
        return []
    names = ", ".join(f"`{dest}`" for dest in changed)
    return [f"the act-update skill changed with this update: read {names} again and carry out its steps after "
            "the run from there; the session still follows the version it loaded before the update"]


_RULE_FILE_PATTERNS = (".act/rules/**/*.md", ".act/coding/**/*.md")
_RULE_BRIDGE_FILES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", ".claude/CLAUDE.md", "docs/ai/local/rules.md",
                      "docs/ai/rules.md")


def _rules_fingerprint(root: Path) -> str:
    """A record (JSON: file -> digest) of the files the session loads as its rules: what the `@` imports from
    CLAUDE.md reach, plus the bridge files and the project's rule files. Where the imports cannot be resolved it
    falls back to every rule text and coding set (the safe direction: a reload is announced)."""
    found: set[str] = {rel for rel in _RULE_BRIDGE_FILES if (root / rel).is_file()}
    try:
        reached, _unresolved = rules.resolve_imports(root)
        found.update(reached)
        if not reached:
            raise ValueError("no import reached")
    except Exception:  # noqa: BLE001 -- any failure here only widens the set
        for pattern in _RULE_FILE_PATTERNS:
            found.update(path.relative_to(root).as_posix() for path in root.glob(pattern) if path.is_file())
    found.update(path.relative_to(root).as_posix() for path in root.glob(".claude/rules/act-*.md") if path.is_file())
    record: dict[str, str] = {}
    for rel in sorted(found):
        path = Path(rel) if Path(rel).is_absolute() else root / rel
        try:
            record[rel] = actlib.sha256_file(path) if path.is_file() else ""
        except OSError:
            record[rel] = "?"
    return json.dumps(record, sort_keys=True, separators=(",", ":"))


def _rules_changed(before: str, after: str) -> bool:
    """Whether a file of the union of both sets differs; a record that cannot be read counts as changed."""
    try:
        old, new = json.loads(before), json.loads(after)
        return any(old.get(rel) != new.get(rel) for rel in set(old) | set(new))
    except (ValueError, AttributeError):
        return before != after


def _reload_line(rules_before: Optional[str], rules_after: str, catch_up_start: Optional[str] = None) -> str:
    """The closing line on whether the running session must start over. Claude Code reloads hook entries, roles and
    skills itself; the rule texts (CLAUDE.md and its imports) only at session start. `rules_before` None: unknown
    (a plain --catch-up has no record of what an earlier step changed); `catch_up_start` is then what this run
    itself found at its start."""
    changed = ("reload: this update changed rule files; the session reads the new rules only after the follow-up work, "
               "via `/clear` at the task boundary or in a new session")
    if rules_before is None:
        if catch_up_start is not None and _rules_changed(catch_up_start, rules_after):
            return changed
        return ("reload: if rule texts changed before this step, the session reads them only after `/clear` at the "
                "task boundary or in a new session; hooks, roles and skills Claude Code reloads itself")
    if _rules_changed(rules_before, rules_after):
        return changed
    return "reload: no restart needed (Claude Code reloads hooks, roles and skills itself)"


def _finish_update(
    root: Path, no_commit: bool, source: str, notes: list[str],
    fetched_commit: Optional[str], rescue_active: bool, keep_commit: bool = False,
    ref: Optional[str] = None, scaffold_changes: Optional[list[dict[str, str]]] = None,
    scaffold_replace: Optional[list[dict[str, str]]] = None, rules_before: Optional[str] = None,
) -> int:
    catch_up_start = _rules_fingerprint(root) if rules_before is None else None
    # before any step below writes: what the owner has not committed in the coding rules is theirs
    coding_unsaved = _has_unsaved_changes(root, rules.AREAS["coding"].project_file)
    held_unsaved = _unsaved_owner_files(root)  # rules.md, .gitignore, .gitattributes: same, see the commit below
    refusal_unsaved = _unsaved_refusal_files(root)  # files with a copied refusal sentence the owner has not committed
    old_rules_unsaved = _has_unsaved_changes(root, actlib.LEGACY_RULES_FILE)  # taken before the move below
    # the lock's record of the act-update skill copies, read before sync_dependent_files rewrites "copies"
    old_skill_copies = _update_skill_copies(actlib.read_lock().get("copies", {}))
    # A migration that marks itself `EARLY = True` (one that moves a file the steps below read or write) runs
    # before any of them: no step then sees the old place of the file, and none makes a second one beside it.
    first_summary, _first_applied, first_touched = step_migrate(root, False, first=True, held=held_unsaved)
    if old_rules_unsaved and (root / actlib.RULES_FILE).is_file() and not (root / actlib.LEGACY_RULES_FILE).is_file():
        # the owner's uncommitted rule file was moved: neither its deletion nor the new file goes into the commit
        held_unsaved = held_unsaved | {actlib.RULES_FILE, actlib.LEGACY_RULES_FILE}
    sync_summary, new_copies, sync_touched = sync_dependent_files(root, always_run=True, notes=notes)
    # Own skills/roles written by hand under docs/ai/local/ get their tool copies/bridge too; the
    # entries are merged into new_copies because step_lock() below writes that value as a whole.
    try:
        import unit_copies
        own_messages, own_recorded, own_touched = unit_copies.ensure_own_unit_copies(
            root, history_check=lambda rels: _paths_in_git_history(root, rels))
        new_copies = {**new_copies, **own_recorded}
        sync_touched = [*sync_touched, *own_touched]
        # a template-named local unit is that unit's override — a normal mechanism, no note per run
        own_messages = [m for m in own_messages if "has the name of a template" not in m]
        notes.extend(f"own skills/roles: {message}" for message in own_messages if not message.endswith(": created"))
        if own_messages:
            sync_summary = "; ".join(filter(None, [sync_summary, f"own skills/roles: {'; '.join(own_messages)}"]))
    except Exception as exc:
        notes.append(f"own skill/role copies not checked ({exc.__class__.__name__}: {exc})")
    struck: list[RefusalHit] = []
    frontmatter_summary, frontmatter_touched = step_refresh_role_frontmatter(
        root, False, notes, refusal_unsaved | held_unsaved, struck)  # held_unsaved: also the file an early migration moved
    coding_summary, coding_touched = step_list_new_coding_entries(root, False, unsaved=coding_unsaved, notes=notes)
    methods_summary, methods_touched = step_sync_methods(root, False, unsaved=coding_unsaved, notes=notes)
    copies_summary, copies_touched = step_sync_coding_copies(root, False, unsaved=coding_unsaved, notes=notes)
    moved_summary, moved_touched = step_move_core_entries(root, False)
    entered_summary, entered_touched, entered_notes = step_add_missing_core_entries(root, False)
    notes.extend(entered_notes)
    sync_touched = [*sync_touched, *coding_touched, *methods_touched, *copies_touched, *moved_touched, *entered_touched]
    _print_step(6, f"{sync_summary}; role frontmatter: {frontmatter_summary}; coding rules: {coding_summary}"
                   + (f"; methods: {methods_summary}" if methods_summary else "")
                   + (f"; coding copies: {copies_summary}" if copies_summary else "")
                   + (f"; rule moves: {moved_summary}" if moved_summary else "")
                   + (f"; rules entered: {entered_summary}" if entered_summary else ""))

    hooks_gitfiles_summary, hooks_gitfiles_touched = step_hooks_and_gitfiles(root, False)
    _print_step(7, hooks_gitfiles_summary)

    migrate_summary, newly_applied, migration_touched = step_migrate(root, False, held=held_unsaved)
    if first_summary:  # the ones that ran first are named here too, so step 8 tells every migration of this run
        migrate_summary = "; ".join(
            part for part in (first_summary, "" if migrate_summary == "no due migrations" else migrate_summary) if part)
        migration_touched = [*first_touched, *migration_touched]
    _print_step(8, migrate_summary)

    doctor_summary, doctor_inbox_paths, doctor_touched = step_doctor(root, False)
    _print_step(9, doctor_summary)
    for package_line in step_packages(root, root / ".act", notes):
        print(f"[act]   {package_line}")
    scaffold_replaced = _apply_scaffold_replacements(root, scaffold_replace or [], notes)
    if scaffold_replaced:
        print(f"[act]   docs scaffold: {len(scaffold_replaced)} untranslated, unchanged file(s) replaced -> "
              + ", ".join(path.relative_to(root).as_posix() for path in scaffold_replaced))
    scaffold_todos = _file_scaffold_todos(root, scaffold_changes or [], notes)
    if scaffold_todos:
        print(f"[act]   docs scaffold: {len(scaffold_todos)} task(s) for changed scaffold files of translated or changed docs -> "
              + ", ".join(path.relative_to(root).as_posix() for path in scaffold_todos))

    _print_step(10, step_lock(root, False, source, new_copies, fetched_commit, keep_commit, ref))

    _maybe_print_branch_hint(root, notes)
    lint_hint = actlib.lint_exclusion_hint(root)
    if lint_hint:
        print(lint_hint)

    commit_paths = [root / ".act", root / ".act-lock.json", *migration_touched]
    commit_paths.extend(root / rel for rel in new_copies)
    commit_paths.extend(sync_touched)
    commit_paths.extend(frontmatter_touched)
    commit_paths.extend(hooks_gitfiles_touched)
    commit_paths.extend(doctor_touched)
    commit_paths.extend(doctor_inbox_paths)
    commit_paths.extend(scaffold_todos)
    commit_paths.extend(scaffold_replaced)
    if held_unsaved:
        # a file with the owner's uncommitted changes is written into but not committed here
        held_paths = {root / rel for rel in held_unsaved}
        left_out = sorted(rel for rel in held_unsaved if root / rel in commit_paths)
        commit_paths = [path for path in commit_paths if path not in held_paths]
        if not no_commit:
            # the moved rule file's old place is left out too, but one note, naming the new place, tells it
            notes.extend(_held_back_note(rel, False) for rel in left_out if rel != actlib.LEGACY_RULES_FILE)
    rescue_dir = root / "docs" / "ai" / "local"
    if rescue_active and rescue_dir.is_dir():
        commit_paths.append(rescue_dir)
    commit_summary = step_commit(root, False, no_commit, commit_paths, [f"{hit.file}:{hit.number}" for hit in struck])
    print(f"[act]   commit: {commit_summary}")
    _settle_migration_leftovers(root, [*_first_applied, *newly_applied], no_commit, notes)

    # A successful update makes any pending background-check result stale -- drop it
    # rather than let session.py's SessionStart hook report an "update available" the lock no
    # longer agrees with. Best-effort: a missing file is the common case, not an error.
    try:
        (root / ".act-local" / "update-check-result.json").unlink()
    except OSError:
        pass

    _drop_plan(root)
    _print_tidy_preview(root, notes)
    notes.extend(_skill_changed_notes(old_skill_copies, _update_skill_copies(new_copies)))

    print(f"[act] {_reload_line(rules_before, _rules_fingerprint(root), catch_up_start)}")
    if notes:
        print(f"[act] done - {len(notes)} open point(s)")
        for note in notes:
            print(f"[act]   note: {note}")
    else:
        print("[act] done")
    return 0


# ---------------------------------------------------------------------------
# --catch-up — .act/ was already brought to a clean template state by something other than
# update.py (e.g. a plain `git pull` of the shared history); no fetch, no diff, no replace
# needed, only .act-lock.json/copies/role bridges/migrations are behind.
# ---------------------------------------------------------------------------

def _run_catch_up(root: Path, plan: bool, interactive: bool, args, source: str, notes: list[str]) -> int:
    act_dir = root / ".act"
    manifest_path = act_dir / "MANIFEST.json"
    if not manifest_path.is_file():
        print(
            "update.py: --catch-up needs .act/MANIFEST.json on disk (none found) -- run a normal update instead",
            file=sys.stderr,
        )
        return 1
    try:
        recorded = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        recorded = None
    if recorded is None or manifest.collect_files(act_dir) != recorded:
        print(
            "update.py: --catch-up refused -- .act/ does not match its own MANIFEST.json "
            "(looks hand-edited; run a normal update to resolve that first)",
            file=sys.stderr,
        )
        return 1

    # Only under the self-relaunch guard (never for a plain, user-run --catch-up, which must not
    # pick up stale values left over in the calling shell's own environment): the parent's
    # fetched_commit/rescue_active/notes, which this no-fetch path has no way to learn on its own
    # See _relaunch_after_replace()'s docstring for the contract.
    restarted = os.environ.get(_SELF_RELAUNCH_GUARD_ENV) == "1"
    inherited_fetched_commit = os.environ.get(_SELF_RELAUNCH_FETCHED_COMMIT_ENV) if restarted else None
    inherited_rescue = restarted and os.environ.get(_SELF_RELAUNCH_RESCUE_ENV) == "1"
    inherited_ref = os.environ.get(_SELF_RELAUNCH_REF_ENV) if restarted else None
    inherited_scaffold: list[dict[str, str]] = []
    inherited_replace: list[dict[str, str]] = []
    inherited_rules = (os.environ.get(_SELF_RELAUNCH_RULES_ENV) or None) if restarted else None
    if restarted:
        raw_notes = os.environ.get(_SELF_RELAUNCH_NOTES_ENV)
        if raw_notes:
            try:
                notes.extend(json.loads(raw_notes))
            except (json.JSONDecodeError, TypeError):
                pass
        try:
            loaded = json.loads(os.environ.get(_SELF_RELAUNCH_SCAFFOLD_ENV) or "{}")
        except (json.JSONDecodeError, TypeError):
            loaded = {}
        if isinstance(loaded, list):  # an installed older script hands over the todos alone, as a plain list
            loaded = {"todos": loaded}
        if isinstance(loaded, dict):  # any other shape is malformed: nothing is filed, nothing is replaced
            todo_items, replace_items = loaded.get("todos"), loaded.get("replace")
            if isinstance(todo_items, list):
                inherited_scaffold = [item for item in todo_items if isinstance(item, dict)
                                      and all(isinstance(item.get(key), str) for key in ("project", "scaffold", "diff"))]
            if isinstance(replace_items, list):
                inherited_replace = [item for item in replace_items if isinstance(item, dict)
                                     and all(isinstance(item.get(key), str) for key in ("project", "sha256"))]

    print("[act] catch-up: .act/ already matches a clean template state -- only .act-lock.json/copies/roles/migrations are behind")

    if plan:
        print(
            "[act]   [6/10] " + step_refresh_copies(root, True)[0]
            + "; roles: " + step_new_role_bridges(root, True)[0]
            + "; role frontmatter: " + step_refresh_role_frontmatter(root, True)[0]
            + "; coding rules: " + step_list_new_coding_entries(root, True)[0]
            + _plan_methods_part(root)
            + _plan_coding_copies_part(root)
        )
        print("[act]   [7/10] " + step_hooks_and_gitfiles(root, True)[0])
        _print_plan_held_notes(root, act_dir)
        print("[act]   [8/10] " + _plan_migrations_summary(act_dir))
        scaffold_line = _plan_config_scaffold_line(root, act_dir)
        if scaffold_line:
            print(scaffold_line)
        print("[act]   [9/10] " + step_doctor(root, True)[0])
        for package_line in step_packages(root, act_dir):
            print(f"[act]   {package_line}")
        print("[act]   [10/10] " + step_lock(root, True, source, {}, None))
        print("[act] done - --plan: nothing was written")
        return 0

    if args.yes:
        consented = True
    elif interactive:
        consented = _ask_choice(
            f"[act] Catch .act-lock.json up to the .act/ already on disk?{_due_migrations_note(act_dir / 'migrations')}",
            ("y", "n"), "n",
        ) == "y"
    else:
        consented = False
    if not consented:
        print("[act] catch-up aborted: no consent")
        return 1

    return _finish_update(root, args.no_commit, source, notes, inherited_fetched_commit, inherited_rescue,
                          keep_commit=not restarted, ref=inherited_ref, scaffold_changes=inherited_scaffold,
                          scaffold_replace=inherited_replace, rules_before=inherited_rules)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    return actlib.run_pinned("update.py", lambda: _run(argv))


def _run(argv: list[str]) -> int:
    # Same Windows console-encoding fix as every other script here (em dash in messages below).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="Pull a newer state of the template into this project.")
    parser.add_argument("--source", help="local directory or git URL/repo to update from (default: the source recorded in .act-lock.json; a 'template' remote only when the lock names none)")
    parser.add_argument("--ref", help="tag or commit to update to (goes before the channel; default: what the channel picks)")
    parser.add_argument("--channel", choices=CHANNELS, help=(
        "update channel for this run, overriding `update-channel` in docs/ai/config.md (default: release): "
        "'release' = the newest stable tag vX.Y.Z, 'latest' = the tip of the source's default branch"
    ))
    parser.add_argument("--versions", action="store_true", help=(
        "list the installed version, the channel, the source's releases and default branch tip, and what an "
        "update would take (git ls-remote only, no clone; writes only the local update note under .act-local/)"
    ))
    parser.add_argument("--all", action="store_true", help="with --versions: list every release, not the five newest")
    parser.add_argument("--short", action="store_true", help=(
        "with --versions: three lines only -- installed version and update date, newest state of the source "
        "in the channel with its date, whether an update is available (what /act-version shows); with --all "
        "the full list wins"))
    parser.add_argument("--allow-downgrade", action="store_true", help=(
        "apply the fetched state even when it is older than the installed template commit, or when "
        "the installed commit is not in the source's history (default: refuse, --plan only warns)"
    ))
    parser.add_argument("--on-local-changes", choices=("rescue", "discard", "abort"), help="skip the step-2 prompt")
    parser.add_argument("--yes", action="store_true", help="skip the interactive consent prompt (step 4)")
    parser.add_argument("--plan", action="store_true",
                        help="show steps 1-3, describe 5-10; changes nothing in the project, only the local "
                             "update-check files under .act-local/ may be refreshed")
    parser.add_argument("--no-commit", action="store_true", help="do everything except the final commit")
    parser.add_argument("--non-interactive", action="store_true", help="never prompt")
    parser.add_argument("--catch-up", action="store_true", help=(
        "skip the fetch/diff/replace; finish steps 6-10 from the .act/ already on disk (e.g. after "
        "a plain 'git pull' of the template outside update.py) -- refuses unless that tree "
        "still matches its own MANIFEST.json"
    ))
    args = parser.parse_args(argv)

    # Fixed once for the whole run: a project that vanishes meanwhile must not send a write further up.
    root = actlib.repo_root()
    actlib.pin_root(root)

    if args.versions:
        channel, origin, problem = _resolve_channel(root, args.channel)
        source = args.source or _default_source(root)
        # only the project's own channel and source say whether it is behind
        code, lines = _versions_report(root, source, channel, origin, args.all, _release_falls_back(origin, problem),
                                       record=not (args.channel or args.source),
                                       short=args.short and not args.all)
        if problem:
            note = f"note: {problem}; the default '{DEFAULT_CHANNEL}' applies"
            if args.short and not args.all:
                lines[-1] += f" ({note})"  # still three lines
            else:
                lines.append(note)
        print("\n".join(lines))
        return code

    # Every mode from here on writes (--plan only its plan file under .act-local/, refreshed below): stop before
    # the first write while a worker runs, because protected-watch would restore the settings and bridges this run
    # writes and leave the project half updated. --versions (above) and --plan write nothing into the project.
    # Only the --catch-up child that a run relaunches after replacing its own scripts (guard set by the parent) is
    # not asked again: its parent passed this check at the start, and stopping the child would leave a half state.
    # The guard counts for --catch-up alone; in any other mode it opens nothing. Note: the first update to a version
    # that has this check runs under the old update.py, which has none, so that one update is unprotected.
    if not args.plan and not (args.catch_up and os.environ.get(_SELF_RELAUNCH_GUARD_ENV) == "1"):
        blocked = worker_block.refusal(root, "update.py")
        if blocked:
            print(blocked, file=sys.stderr)
            return 1

    if args.plan:  # a --plan that fails must leave no plan behind
        _drop_plan(root)

    too_old = _too_old_message(root)
    if too_old:
        print(f"update.py: {too_old}", file=sys.stderr)
        return 1

    if not (args.no_commit or args.plan):
        git_problem = actlib.git_version_problem()
        if git_problem:
            print(f"update.py: {git_problem} (the update commit passes its paths with --pathspec-from-file); "
                  "upgrade git, or run with --no-commit", file=sys.stderr)
            return 1

    plan = args.plan
    lock_problem = _lock_unreadable(root)
    if lock_problem:
        changed = ("nothing was changed" if os.environ.get(_SELF_RELAUNCH_GUARD_ENV) != "1" else
                   ".act/ was already replaced by the older update script that started this run (`git status` "
                   "lists it); the lock, copies and settings were not touched")
        print(f"update.py: {lock_problem}; {changed}. Resolve it, or restore the file with "
              "`git checkout HEAD -- .act-lock.json`, then start again", file=sys.stderr)
        return 1
    interactive = actlib.is_interactive() and not plan
    notes: list[str] = []

    source = args.source or _default_source(root)
    if not source:
        print("update.py: no --source given, no source in .act-lock.json, and no 'template' remote", file=sys.stderr)
        return 1

    if args.catch_up:
        return _run_catch_up(root, plan, interactive, args, source, notes)

    # Which state to fetch: --ref first, then the channel (--channel, config key, default).
    target_ref: Optional[str] = args.ref
    channel, channel_origin, channel_problem = _resolve_channel(root, args.channel)
    if channel_problem:
        print(f"[act] note: {channel_problem}; using the default '{DEFAULT_CHANNEL}'")
    # Only the project's own channel and source say whether it is behind; --channel, --source and --ref
    # aim this one run elsewhere, so they leave the local update note alone.
    own_state = not (args.channel or args.source or args.ref)
    follows_tip_without_tags = False
    used_plan, plan_line, plan_stop = _load_plan(root, source, channel, args)
    if plan_stop:
        print(f"update.py: {plan_line}\nupdate.py: nothing was fetched or changed, the plan file is kept. Run "
              "`python .act/scripts/update.py --plan` again and apply what it shows.", file=sys.stderr)
        return 1
    if plan_line:
        print(f"[act] {plan_line}")
    pending_release_note = None  # written only once the fetched source passed the project-source check
    if not args.ref:
        _channel_hint_once(root, channel_origin, plan)
        if channel == "release":
            decision_kind, release_tag, release_text, release_tag_commit = _release_decision(
                root, source, _release_falls_back(channel_origin, channel_problem))
            if decision_kind == "latest":
                follows_tip_without_tags = True
                print(f"[act] note: {release_text}")
            elif decision_kind == "error":
                print(f"update.py: {release_text}", file=sys.stderr)
                return 1
            elif decision_kind == "nothing":
                if own_state:
                    actlib.record_update_result(root, None)
                if not plan:
                    _drop_plan(root)
                print(f"[act] done - {release_text}")
                return 0
            else:
                target_ref = release_tag
                if own_state:
                    pending_release_note = _release_result(release_tag or "", release_tag_commit)
                print(f"[act] channel release: {release_text}")

    if used_plan:
        print(f"[act] using the plan from {used_plan['created']} (commit {used_plan['commit'][:7]})")
    tmp_root = Path(root) / ".act-local" / "update-tmp"
    _rmtree_robust(tmp_root)
    tmp_root.mkdir(parents=True, exist_ok=True)
    try:
        try:
            new_act_dir, fetched_commit = step_fetch(
                source, used_plan["commit"] if used_plan else target_ref, tmp_root / "checkout", notes)
        except RuntimeError as error:
            if pending_release_note is not None:  # the source answered the tag query, only the fetch failed
                actlib.record_update_result(root, pending_release_note)
            if used_plan:
                print(
                    f"update.py: the planned commit {used_plan['commit']} could not be fetched from "
                    f"'{_mask_url_user(source)}': {_mask_url_user(str(error))}\n"
                    "update.py: nothing was applied; the plan file is kept. If the source was rewritten, "
                    "run `python .act/scripts/update.py --plan` again and apply what it shows.",
                    file=sys.stderr)
            else:
                print(_fetch_failure_message(root, source, args, error, target_ref), file=sys.stderr)
            return 1
        tree_root = Path(source) if (fetched_commit is None and _is_plain_dir(source)) else new_act_dir.parent
        project_problem = _project_source_problem(tree_root, source)
        if project_problem:
            print(project_problem, file=sys.stderr)
            return 1
        if pending_release_note is not None:
            actlib.record_update_result(root, pending_release_note)
        commit_part = f" (commit {fetched_commit[:7]})" if fetched_commit else ""
        _print_step(1, f"fetched '{_mask_url_user(source)}'" + (f" @ {target_ref}" if target_ref and not used_plan else "")
                    + commit_part + f" -> {new_act_dir}")
        tip_commit = fetched_commit
        if used_plan and fetched_commit:
            # what a plan-less run would take now: the release tag, else the source's default branch tip
            tip_commit = _rev_of(new_act_dir.parent, target_ref or "refs/remotes/origin/HEAD")
            reachable = bool(tip_commit) and _git(
                ["merge-base", "--is-ancestor", fetched_commit, tip_commit],
                cwd=new_act_dir.parent, check=False).returncode == 0
            if not reachable:
                print(
                    f"update.py: the planned commit {used_plan['commit']} is no longer reachable from "
                    f"'{_mask_url_user(source)}' (the source was rewritten).\n"
                    "update.py: nothing was applied; the plan file is kept. Run "
                    "`python .act/scripts/update.py --plan` again and apply what it shows.",
                    file=sys.stderr)
                return 1
            if tip_commit and tip_commit != fetched_commit:
                print(f"[act] source moved on since the plan ({fetched_commit[:7]} -> {tip_commit[:7]}); "
                      f"applying the planned {fetched_commit[:7]}")
            lock_ref = used_plan["resolved_ref"] or _origin_branch(new_act_dir.parent)
        else:
            lock_ref = target_ref or (_checkout_branch(new_act_dir.parent) if fetched_commit else "")

        if own_state and fetched_commit and tip_commit and (channel == "latest" or follows_tip_without_tags):
            # the tip just fetched against the installed commit: same answer as `--versions` gives
            installed_tip = _installed_state(root)[1]
            relation = _history_relation(new_act_dir.parent, tip_commit, installed_tip) if installed_tip else ""
            if relation == "same":
                actlib.record_update_result(root, None)
            elif relation == "older":  # the installed commit is ahead of the tip: nothing to offer
                actlib.record_update_result(root, None)
            elif relation == "newer":
                actlib.record_update_result(
                    root, _tip_result(root, tip_commit, installed_tip, channel == "release"))

        downgrade = _downgrade_warning(new_act_dir.parent, fetched_commit, source)
        if downgrade:
            if plan:
                print(f"[act] {downgrade}  (--plan: a real run would refuse)", file=sys.stderr)
            elif args.allow_downgrade:
                print(f"[act] {downgrade}  (continuing: --allow-downgrade)", file=sys.stderr)
            else:
                print(f"update.py: refusing to continue.\n[act] {downgrade}", file=sys.stderr)
                return 1

        check_summary, decision, differences = step_check_local_changes(root, args.on_local_changes, interactive, plan)
        _print_step(2, check_summary)
        if decision == "abort":
            print("[act] update aborted: local changes in .act/ were not resolved")
            return 1

        diff_summary, has_changes = step_show_diff(root, new_act_dir)
        _print_step(3, diff_summary)
        _print_scaffold_replacements(_classify_scaffold_docs(root, new_act_dir)[1])

        if plan:
            if fetched_commit:
                _write_plan(root, source, channel, args.ref or "", target_ref or "", fetched_commit)
            # Same condition as the real run below: no diff and no resume needed means nothing would happen.
            if not has_changes and not _resume_needed(root, fetched_commit):
                print("[act] done - nothing to update")
                return 0
            print("[act]   [5/10] " + step_replace(root, new_act_dir, True))
            print(
                "[act]   [6/10] " + step_refresh_copies(root, True)[0]
                + "; roles: " + step_new_role_bridges(root, True)[0]
                + "; role frontmatter: " + step_refresh_role_frontmatter(root, True)[0]
                + "; coding rules: " + step_list_new_coding_entries(root, True, new_act_dir)[0]
                + _plan_methods_part(root, new_act_dir)
                + _plan_coding_copies_part(root, new_act_dir)
            )
            print("[act]   [7/10] " + step_hooks_and_gitfiles(root, True, new_act_dir)[0])
            _print_plan_held_notes(root, new_act_dir)
            print("[act]   [8/10] " + _plan_migrations_summary(new_act_dir))
            scaffold_line = _plan_config_scaffold_line(root, new_act_dir)
            if scaffold_line:
                print(scaffold_line)
            plan_todos, plan_replacements = _classify_scaffold_docs(root, new_act_dir)
            for scaffold_docs_line in (_plan_scaffold_replace_line(plan_replacements),
                                       _plan_scaffold_docs_line(plan_todos)):
                if scaffold_docs_line:
                    print(scaffold_docs_line)
            print("[act]   [9/10] " + step_doctor(root, True)[0])
            for package_line in step_packages(root, new_act_dir):
                print(f"[act]   {package_line}")
            print("[act]   [10/10] " + step_lock(root, True, source, {}, fetched_commit, ref=lock_ref))
            print("[act] done - --plan: nothing changed in the project (at most the local update note was refreshed)")
            return 0

        resume_migrations_note = ""
        if not has_changes:
            if _resume_needed(root, fetched_commit):
                # No .act/ diff to show (step 3 already said so) — name the due migrations here
                # instead, so this prompt is not a blind yes on them (they would otherwise only
                # have been visible in a normal update's diff).
                print(
                    "[act]   .act/ already matches the fetched template; resuming an interrupted "
                    "update (stale lock, e.g. a crashed update or a plain 'git pull' outside "
                    "update.py, or migrations still due)"
                )
                resume_migrations_note = _due_migrations_note(new_act_dir / "migrations")
            else:
                _drop_plan(root)
                print("[act] done - nothing to update")
                return 0

        if args.yes:
            consented = True
        elif interactive:
            consented = _ask_choice(f"[act] Apply this update?{resume_migrations_note}", ("y", "n"), "n") == "y"
        else:
            consented = False
        _print_step(4, "consent given" if consented else "consent not given (pass --yes to apply non-interactively)")
        if not consented:
            print("[act] update aborted: no consent")
            return 1

        # The rescue itself only runs once the update is actually approved — a decision made at
        # step 2 must not touch the filesystem if step 4 then declines the whole update.
        if decision == "rescue":
            rescued = _rescue_local_changes(root, differences)
            print(f"[act]   rescued {len(rescued)} file(s) to docs/ai/local/")
            for dest, used_fallback in rescued:
                if used_fallback:
                    print(
                        f"[act]     docs/ai/local/ already had this file, rescued as: "
                        f"{dest.relative_to(root).as_posix()}"
                    )

        # before .act/ is replaced: needs the old files
        scaffold_changes, scaffold_replacements = _classify_scaffold_docs(root, new_act_dir)
        scaffold_replace = _scaffold_handover(scaffold_replacements)
        old_fingerprint = _scripts_fingerprint(root)
        rules_before = _rules_fingerprint(root)
        _print_step(5, step_replace(root, new_act_dir, False))

        if (
            os.environ.get(_SELF_RELAUNCH_GUARD_ENV) != "1"
            and _scripts_fingerprint(root) != old_fingerprint
        ):
            return _relaunch_after_replace(root, args, source, fetched_commit, decision == "rescue", notes, lock_ref,
                                           scaffold_changes, scaffold_replace, rules_before)

        return _finish_update(root, args.no_commit, source, notes, fetched_commit, decision == "rescue", ref=lock_ref,
                              scaffold_changes=scaffold_changes, scaffold_replace=scaffold_replace,
                              rules_before=rules_before)
    finally:
        try:
            _rmtree_robust(tmp_root)
        except OSError:
            pass


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main(sys.argv[1:]))
