#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Turn a checkout of this template into a project ("here, in this clone"), or dock onto
#          an existing/empty directory ("--target"). Ten steps, always in the same order: collect
#          config values, resolve git (origin/branch -- in-place, the old history moves to a
#          'template' branch and 'main' is rebuilt as an orphan; once the first commit below has
#          landed on it, 'template' is deleted outright so nobody can merge it back into 'main',
#          once the first commit has landed), check git identity, write the per-checkout workspace identity, thin the
#          bridges down to the chosen tools, materialize skeleton + bridges (plus skill copies and
#          role bridges -- .claude/agents/ for Claude Code, .github/agents/ for Copilot, see
#          copy_targets()/agent_bridge_targets(); in-place, a root CLAUDE.md/
#          AGENTS.md/GEMINI.md still carrying the template's own bootstrap marker is replaced by its project
#          bridge here too, see _bootstrap_entry_files/TEMPLATE_BOOTSTRAP_MARKER -- --target never
#          has one to replace), append .gitattributes/.gitignore, retire the template's own
#          README(s), CHANGELOG.md and LICENSE (skipped in --target mode -- nothing of the
#          template's own there to decide, only .act/ was copied in; there step 8 writes the scaffold README.md when
#          the root has no README of any name, and the changelog starter), write the lock/cache state,
#          and make the first commit. Never overwrites a file the project already has; anything
#          that needs a decision but can't be asked (non-interactive run) is written to
#          docs/ai/inbox/ instead of guessed.
#          A `language-docs` other than English leaves the scaffold English (marked `act:default`)
#          plus one task (docs/ai/work/tasks/T<n>-translate-scaffold.md, the assistant's own work, so
#          no inbox todo) asking to translate it (R-work-language) — init has no model to do
#          that itself. Stdlib only.
#
# Usage:
#   python .act/scripts/init.py                      # set up the current checkout in place
#   python .act/scripts/init.py --target <path>       # create/dock in another directory instead
#                                                      # (never the project itself or a folder inside it)
#   python .act/scripts/init.py --target <path> --carry skills,rules,exceptions,overrides,topics,agents,packages
#                                                      # what to take over from the source project (default all; none)
#   python .act/scripts/init.py --plan                # show the ten steps, change nothing
#   python .act/scripts/init.py --non-interactive      # never prompt; take defaults, log to inbox
#   python .act/scripts/init.py --language-docs de     # docs language without asking (default en);
#                                                      # --language-chat <code|auto> likewise
#   python .act/scripts/init.py --no-commit            # do everything except the final commit
#
# Output format: one numbered line per step ("[n/10] ..."), 1..10, plus a closing "[act] done"
#   line. Exit 0 on success (a --plan run included), 1 if a fatal precondition is not met (e.g.
#   --target points at an unwritable path).

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional, TypedDict, Union

import act_profile
import actlib
import entries
import whiteboard
import recurring
import manifest
import rules
import security_scan
import tiers


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------

class ProjectConfig(TypedDict):
    """Return value of step_config(): the resolved project settings, before templating."""
    name: str
    owner: str
    language_chat: str
    language_docs: str
    stack: str
    lint_cmd: str
    typecheck_cmd: str
    test_cmd: str
    tools: list[str]
    mode: str
    feedback_mode: str
    update_channel: str
    methods: str
    profile: str


class BridgeSpec(TypedDict):
    """One entry of BRIDGES: where a generated file goes and how step 6/7 writes it."""
    dest: str
    tool: str | None
    kind: str


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Recognizable placeholder git identities (step 3). Compared case-insensitively.
PLACEHOLDER_NAMES = actlib.PLACEHOLDER_GIT_NAMES
PLACEHOLDER_EMAIL_SUFFIXES = ("@example.com",)

# Known origins of the template itself (step 2). A repo whose "origin" normalizes to one of these
# is the template clone itself, not a project's own remote, so "origin" gets removed outright
# (its address survives only in .act-lock.json's `template.source`, see step_git_in_place).
# Extend this list if the template is ever published under another URL; anything not listed here
# is always treated as the project's own remote and left untouched.
# Fallback only. The authoritative source is the "source=" line in .act/VERSION, which the
# template itself maintains; a fork or mirror updates it there instead of patching this script.
KNOWN_TEMPLATE_REMOTES = (
    "github.com/wrufeger/agentic-coding-template",
)


def template_remotes(root):
    """Known origins of the template: the "source=" line of .act/VERSION plus the fallbacks."""
    found = []
    version_file = root / ".act" / "VERSION"
    try:
        for line in version_file.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "source" and value.strip():
                found.append(value.strip())
    except OSError:
        pass
    return tuple(found) + KNOWN_TEMPLATE_REMOTES

# Every generated bridge, keyed by its name under .act/bridges/. "tool" gates step 5 (None = always
# written); "kind" picks how step 6/7 writes it. The four "verbatim" bridges (CLAUDE.md and GEMINI.md gated on
# their tool) are exactly the ones .gitattributes marks `merge=ours` and dispatch.py re-derives — their hashes
# go into the lock's `generated` map.
# "docs-index" is a plain, never-overwritten, token-substituted file too (same write path as
# "verbatim"), but deliberately its own kind: it is not merge=ours and not re-derived by
# dispatch.py's fixed 4-entry map (.act/hooks/checks/session_bridges.py), so it stays out of the lock's
# "generated" hashes — nothing there expects a 5th entry.
BRIDGES: dict[str, BridgeSpec] = {
    "AGENTS.md": {"dest": "AGENTS.md", "tool": None, "kind": "verbatim"},
    "rules.md": {"dest": actlib.RULES_FILE, "tool": None, "kind": "verbatim"},
    "coding_rules.md": {"dest": "docs/project/coding_rules.md", "tool": None, "kind": "coding-rules"},
    "CLAUDE.md": {"dest": "CLAUDE.md", "tool": "claude-code", "kind": "verbatim"},
    "GEMINI.md": {"dest": "GEMINI.md", "tool": "gemini", "kind": "verbatim"},
    "settings.hooks.json": {"dest": ".claude/settings.json", "tool": "claude-code", "kind": "json-merge"},
    "docs-readme.md": {"dest": "docs/README.md", "tool": None, "kind": "docs-index"},
    "glossary.md": {"dest": "docs/project/glossary.md", "tool": None, "kind": "docs-index"},
    "docs-project-readme.md": {"dest": "docs/project/README.md", "tool": None, "kind": "docs-index"},
}

# Plain skeleton -> docs/ai/ copies (step 6). Placeholders (see CONFIG_TOKENS) are replaced in all
# of them; files without any placeholder just pass through unchanged. The list is read from the
# tree, not kept here: a file added under .act/skeleton/ ships without touching this script.
SKELETON_ROOT = "docs/ai"


def skeleton_files(skeleton_dir: Path) -> list[tuple[str, str]]:
    """Every file under .act/skeleton/, as (path relative to skeleton, destination in the project),
    sorted so a run is reproducible."""
    if not skeleton_dir.is_dir():
        return []
    found = []
    for path in sorted(skeleton_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(skeleton_dir).as_posix()
        found.append((rel, f"{SKELETON_ROOT}/{rel}"))
    return found


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _git(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    # In --plan mode the target directory may not exist yet; run git from the nearest existing
    # parent instead of crashing with NotADirectoryError. A real run never climbs: there the folder has vanished.
    if not cwd.is_dir():
        actlib.check_pinned_root()
    while not cwd.is_dir() and cwd != cwd.parent:
        cwd = cwd.parent
    result = actlib.git_run(cwd, args)  # replacement characters: a name that is not UTF-8 never equals a known path
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result


def _print_step(n: int, text: str) -> None:
    print(f"[{n}/10] {text}")


def _ask(prompt_text: str, default: str, interactive: bool) -> str:
    if not interactive:
        return default
    try:
        raw = input(f"{prompt_text} [{default}]: ").strip()
    except (EOFError, OSError):
        # isatty() can say yes with nothing to read (on Windows the NUL device): take the default.
        print(f"(no input, taking '{default}')")
        return default
    return raw or default


def _is_placeholder_name(name: str) -> bool:
    return not name.strip() or name.strip().lower() in PLACEHOLDER_NAMES


def _is_placeholder_identity(name: str, email: str) -> bool:
    if _is_placeholder_name(name) or not email.strip():
        return True
    email_l = email.strip().lower()
    return any(email_l.endswith(suffix) for suffix in PLACEHOLDER_EMAIL_SUFFIXES)


def _normalize_remote(url: str) -> str:
    """Reduce a remote URL to "<host>/<path>", no scheme/user/credentials/.git suffix, lowercase,
    so an SSH form (git@host:path) and an HTTPS form (https://host/path) compare equal."""
    normalized = url.strip()
    normalized = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", normalized)
    normalized = re.sub(r"^[^@/]+@", "", normalized)
    if "/" not in normalized.split(":", 1)[0]:
        normalized = normalized.replace(":", "/", 1)
    normalized = normalized.rstrip("/")
    if normalized.endswith(".git"):
        normalized = normalized[:-4]
    return normalized.lower()


def _is_template_remote(url: str, root: Path | None = None) -> bool:
    normalized = _normalize_remote(url)
    known_remotes = template_remotes(root) if root is not None else KNOWN_TEMPLATE_REMOTES
    return any(_normalize_remote(known) in normalized for known in known_remotes)


def _get_remote_url(root: Path, name: str) -> str | None:
    result = _git(["remote", "get-url", name], cwd=root, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def _remote_tracking_commit(root: Path, remote: str, branch: str) -> Optional[str]:
    """SHA of `<remote>/<branch>` if that remote-tracking ref exists, else None -- must be read
    before `remote` is ever touched (`git remote remove` deletes its tracking refs along with it,
    a review finding): once gone, there is no way left to tell a plain clone's HEAD apart
    from a HEAD that already carries commits of the project's own."""
    result = _git(["rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{branch}"], cwd=root, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def _commits_ahead_of(root: Path, ref: str) -> Optional[int]:
    """How many commits HEAD has that `ref` lacks -- None (never confused with an actual 0) if the
    count itself could not be read."""
    result = _git(["rev-list", "--count", "HEAD", "--not", ref], cwd=root, check=False)
    if result.returncode != 0:
        return None
    try:
        return int(result.stdout.strip())
    except ValueError:
        return None


_REMOTE_ADDRESS = re.compile(r"^(?!file://)[A-Za-z][A-Za-z0-9+.-]*://|^[^@/\s]+@[^:/\s]+:", re.IGNORECASE)


def _is_remote_address(value: str) -> bool:
    """Whether `value` is a remote git address (a URL with a scheme other than file://, or `user@host:path`); anything
    else -- a file:// URL, a drive path, an absolute or relative folder -- is a local folder."""
    return bool(_REMOTE_ADDRESS.match(value))


def _published_template_source(root: Path) -> str:
    """The template's published address from the `source=` line of root's .act/VERSION, normalized to
    a fetchable address: one without a scheme and without `user@host:` becomes `https://<value>.git`.
    Empty when there is no such line."""
    try:
        lines = (root / ".act" / "VERSION").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        key, _, value = line.partition("=")
        if key.strip() == "source" and value.strip():
            address = value.strip()
            if _is_remote_address(address):
                return address
            return f"https://{address}" if address.endswith(".git") else f"https://{address}.git"
    return ""


def _template_ref_of_project(checkout_root: Path, lock_path: Path) -> tuple[str, str, str]:
    """(source, commit, note) for a checkout that is itself a set-up project (it has an .act-lock.json).
    The project's own "origin" and HEAD never belong to the template. The source is the lock's
    `template.source` if that is a remote address; if it is empty or a local folder, the published
    address from the .act/VERSION that was used for the setup. The commit is the lock's, else "".
    `note` says so when the VERSION fallback was taken, else it is empty."""
    recorded = commit = ""
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8-sig"))
        template = lock.get("template") if isinstance(lock, dict) else None
        if isinstance(template, dict):
            if isinstance(template.get("source"), str):
                recorded = template["source"].strip()
            if isinstance(template.get("commit"), str):
                commit = template["commit"].strip()
    except (OSError, ValueError):
        pass  # unreadable lock: treated like one with no source
    if recorded and _is_remote_address(recorded):
        return recorded, commit, ""
    published = _published_template_source(checkout_root)
    why = "names a local folder" if recorded else "names no source"
    note = f"template source: {published or '(none)'} (from .act/VERSION; the source project's lock {why})"
    return published, commit, note


def _checkout_template_ref_with_note(checkout_root: Path) -> tuple[str, str, str]:
    """(source address, commit, note) of the template that the checkout `init.py` is running from stands
    for; `note` is a result line or "" (see `_checkout_template_ref`).
    Normally the checkout *is* the template: its own "origin" remote URL if it has one, else its absolute
    local path, and its HEAD (an incident with a renamed remote showed why the address is taken here).
    The exception is a checkout that is itself a set-up project (it has an .act-lock.json): its "origin"
    is the project's own repository and its HEAD a commit of that repository, neither of which belongs
    to the template (`_template_ref_of_project`)."""
    lock_path = checkout_root / ".act-lock.json"
    if lock_path.is_file():
        return _template_ref_of_project(checkout_root, lock_path)
    if not (checkout_root / ".git").exists():
        # a plain folder without git of its own: a repository further up is not its origin or HEAD
        return str(checkout_root.resolve()), "", ""
    origin = _get_remote_url(checkout_root, "origin")
    head = _git(["rev-parse", "HEAD"], cwd=checkout_root, check=False).stdout.strip()
    return (origin if origin else str(checkout_root.resolve())), head, ""


def _checkout_template_ref(checkout_root: Path) -> tuple[str, str]:
    """(source address, commit) of the template that the checkout stands for."""
    source, commit, _note = _checkout_template_ref_with_note(checkout_root)
    return source, commit


def _read_version_file(root: Path) -> tuple[str, str]:
    data = {"version": "", "commit": ""}
    path = root / ".act" / "VERSION"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in data:
                data[key.strip()] = value.strip()
    return data["version"], data["commit"]


# ---------------------------------------------------------------------------
# Step 1 — config values
# ---------------------------------------------------------------------------

# Offered at init time; config.md itself also accepts "manual" (collect, never auto-send) —
# left out here because it is not a useful *first* answer, only something to switch to later.
_FEEDBACK_ON_MODES = ("confirm", "automatic")
# Anything that plainly means "no" also means "off" -- never required to type the exact word.
_FEEDBACK_OFF_ALIASES = ("off", "n", "no", "nein", "aus", "0")
_FEEDBACK_MAX_ATTEMPTS = 3
# What config.md gets wherever nobody chooses: `confirm` still shows every payload and asks before
# each send, so nothing leaves the project without a yes.
_FEEDBACK_DEFAULT = "confirm"
# Stable start of the init-notes line; adopt_config.py finds and drops the line by this prefix.
FEEDBACK_NOTE_PREFIX = "Feedback to the template author is `confirm` (default)"


def _ask_feedback_mode(root: Path, interactive: bool, notes: list[str]) -> str:
    """Offers, once, to report back what worked or was missing about the *working method* to the
    template author — never anything about this project itself (see
    `.act/rules/topics/feedback.md`). Asked only on a genuinely fresh setup: skipped once
    `docs/ai/config.md` already exists, since an established project already made its own choice
    there and the writer in step_materialize never overwrites it anyway (covers both a repeat
    `init` and `--target` docking onto an already set-up project). `interactive` is already
    False for both `--non-interactive` and `--plan` (see main()), so both take the same "default,
    note left behind" branch already used by this function's other questions — nothing here
    ever sends anything, it only decides what the config.md row will say.

    The default is `confirm`: it shows the full payload and asks before every send. It is what
    gets written wherever nobody chooses -- a run without a terminal (`act-setup`, `act-adopt`),
    an empty answer, or `_FEEDBACK_MAX_ATTEMPTS` invalid answers. `off` (or an alias) and
    `automatic` stay explicit choices (case-insensitive)."""
    if (root / "docs" / "ai" / "config.md").is_file():
        # The project's own choice, as feedback.py reads it (no row counts as off).
        return actlib.read_config(root).get("feedback") or "off"
    if not interactive:
        notes.append(
            f"{FEEDBACK_NOTE_PREFIX}: nothing is sent without showing it and asking first. "
            "Switch it to `off` any time in docs/ai/config.md § Feedback."
        )
        return _FEEDBACK_DEFAULT
    print()
    print("Report back to the template author about the working method?")
    print("- Entries: a short written summary plus a few closed-list settings — never file names/paths, code, or this project's own text.")
    print("- With the default scope (feedback-scope: a,b,c), a send also adds usage numbers: commit/date counts, days active, file count and size, `ai.log` line counts if logging is on, a random project id (persists across sends, not tied to you), this project's template base commit, and with scope c which template skills/scripts were used since the last send (your own ones only as a count) and the reasons recorded for reworked worker results. Narrow this with `feedback-scope`.")
    print("- confirm (default): shows the full payload and asks before every send. automatic: sends without asking.")
    print("- Every actual send is also kept locally under '.act-local/feedback/sent/' (gitignored).")
    print("- Off again any time: docs/ai/config.md § Feedback.")
    for _attempt in range(_FEEDBACK_MAX_ATTEMPTS):
        raw = _ask("Feedback mode - confirm / automatic / off", _FEEDBACK_DEFAULT, True).strip().lower()
        if raw in _FEEDBACK_OFF_ALIASES:
            return "off"
        if raw in _FEEDBACK_ON_MODES:
            return raw
        print("Please answer 'confirm', 'automatic', or 'off' (or n/no) — nothing else is accepted.")
    notes.append(
        "Feedback question left unanswered after 3 tries — "
        "feedback stays `confirm` (default): nothing is sent without showing it and asking first. "
        "Switch it to `off` any time in docs/ai/config.md § Feedback."
    )
    return _FEEDBACK_DEFAULT


UPDATE_CHANNELS = ("release", "latest")
_UPDATE_CHANNEL_DEFAULT = "release"


def _ask_update_channel(root: Path, interactive: bool, notes: list[str], given: Optional[str]) -> str:
    """Which stand `act-update` follows: `release` (newest stable tag, the default) or `latest`
    (tip of the source's default branch). An option value wins; a project that already has
    `docs/ai/config.md` keeps its own row (the writer never overwrites it); otherwise the owner is
    asked once at a terminal, and `--non-interactive`/`--plan` take the default. After three
    answers that are neither value the default is used and noted."""
    if given is not None:
        return given
    if (root / "docs" / "ai" / "config.md").is_file():
        current = actlib.read_config(root).get("update-channel", "").strip().strip("`").lower()
        return current if current in UPDATE_CHANNELS else _UPDATE_CHANNEL_DEFAULT
    if not interactive:
        return _UPDATE_CHANNEL_DEFAULT
    print()
    print("Which template version should `act-update` follow?")
    print("- release (default): only the newest stable release of the template, announced and installed when a newer one exists.")
    print("- latest: always the newest commit of the template's default branch, released or not.")
    print("- Change it any time: docs/ai/config.md § Update.")
    for _attempt in range(_FEEDBACK_MAX_ATTEMPTS):
        raw = _ask("Update channel - release / latest", _UPDATE_CHANNEL_DEFAULT, True).strip().lower()
        if raw in UPDATE_CHANNELS:
            return raw
        print("Please answer 'release' or 'latest' - nothing else is accepted.")
    notes.append(
        f"Update channel question left unanswered after {_FEEDBACK_MAX_ATTEMPTS} tries - the channel stays "
        f"`{_UPDATE_CHANNEL_DEFAULT}`. Change it any time in docs/ai/config.md § Update."
    )
    return _UPDATE_CHANNEL_DEFAULT


METHODS_DEFAULT = "none"
_TEMPLATE_METHODS_DIR = Path(__file__).resolve().parent.parent / rules.METHODS_DIR


def _template_methods() -> dict[str, str]:
    """name -> summary line of every working method this template ships (.act/methods/<name>.md)."""
    found: dict[str, str] = {}
    if _TEMPLATE_METHODS_DIR.is_dir():
        for path in sorted(_TEMPLATE_METHODS_DIR.glob("*.md")):
            if path.stem.lower() == "readme":
                continue
            try:
                found[path.stem] = rules.parse_template_set(path, "template").summary or ""
            except (OSError, UnicodeDecodeError):
                continue
    return found


def parse_methods_answer(raw: str, available: Optional[dict[str, str]] = None) -> Optional[str]:
    """The `methods` row value for an answer or option value: `none` for an empty answer, `none`, `no`
    or `n`; otherwise the names, lower-cased, each once, as "a, b". None if a name is no method of this
    template (`available`, default: the shipped ones)."""
    known = _template_methods() if available is None else available
    word = raw.strip().strip("`").strip().lower()
    if word in ("", "none", "no", "n", "(not set)"):
        return METHODS_DEFAULT
    names: list[str] = []
    for part in re.split(r"[,\s]+", word):
        if not part or part == "none":
            continue
        if part not in known:
            return None
        if part not in names:
            names.append(part)
    return ", ".join(names) or METHODS_DEFAULT


def _ask_methods(root: Path, interactive: bool, notes: list[str], given: Optional[str]) -> str:
    """Which working methods (.act/methods/) are switched on: an option value wins; a project that
    already has `docs/ai/config.md` keeps its own row (docking onto it asks nothing); otherwise the owner
    is asked once at a terminal, and `--non-interactive`/`--plan`/`act-setup` take `none`. After three
    answers that are no method names the default is used and noted."""
    if given is not None:
        return given
    if (root / "docs" / "ai" / "config.md").is_file():
        return actlib.read_config(root).get("methods", "").strip().strip("`").strip() or METHODS_DEFAULT
    if not interactive:
        return METHODS_DEFAULT
    available = _template_methods()
    if not available:
        return METHODS_DEFAULT
    print()
    print("Switch on working methods? They add rules for how the assistant works; none is on by default.")
    for name, summary in available.items():
        print(f"- {name}: {summary}")
    print("- Names separated by commas, or none. Change it any time: `methods` in docs/ai/config.md § Scope.")
    for _attempt in range(_FEEDBACK_MAX_ATTEMPTS):
        answer = parse_methods_answer(_ask("Methods", METHODS_DEFAULT, True), available)
        if answer is not None:
            return answer
        print(f"Please answer with names from: {', '.join(available)} - or none.")
    notes.append(
        f"Methods question left unanswered after {_FEEDBACK_MAX_ATTEMPTS} tries - no method is on. "
        "Switch one on with `methods` in docs/ai/config.md § Scope."
    )
    return METHODS_DEFAULT


_METHODS_ROW_RE = re.compile(r"^\|\s*`methods`\s*\|")
_SCOPE_ROW_RE = re.compile(r"^\|\s*`(?:exclude|profile)`\s*\|")


def set_methods_row(config_path: Path, value: str) -> bool:
    """Make the `methods` row of docs/ai/config.md say `value`: replace the value of a row that is
    there, else (only for a value other than `none`, which is what a missing row means) add the row
    below the `exclude` (else `profile`) row of § Scope. True if the file changed. Line endings stay."""
    raw = config_path.read_bytes().decode("utf-8")
    eol = "\r\n" if raw.count("\r\n") > raw.count("\n") / 2 else "\n"
    lines = raw.replace("\r\n", "\n").split("\n")
    row = f"| `methods` | {value} |"
    for index, line in enumerate(lines):
        if _METHODS_ROW_RE.match(line):
            if line.strip() == row:
                return False
            lines[index] = row
            break
    else:
        if value == METHODS_DEFAULT:
            return False
        anchors = [i for i, line in enumerate(lines) if _SCOPE_ROW_RE.match(line)]
        if not anchors:
            return False
        lines.insert(max(anchors) + 1, row)
    config_path.write_bytes(eol.join(lines).encode("utf-8"))
    return True


def step_coding_copies(root: Path, plan: bool, tools: list[str]) -> tuple[str, list[Path], dict[str, str]]:
    """The path-bound copies of the coding sets in copy mode (rules.sync_coding_copies): `.claude/rules/act-<set>.md`
    and, with `copilot` in `tools`, `.github/instructions/act-<set>.instructions.md`. Written after everything that
    edits docs/project/coding_rules.md (carry-over, methods), so the copies show the groups the file ends with. A
    set line of a docked-onto project that still imports a set which is a copy now is set to its mode first.
    Returns (summary or "", written paths for the commit, hashes for the lock's `generated` map)."""
    path = root / rules.AREAS["coding"].project_file
    if not path.is_file():
        return "", [], {}
    try:
        fixed = rules.sync_coding_imports(root, write=not plan, tools=tools)
        synced = rules.sync_coding_copies(root, write=not plan, record=False, tools=tools)
    except (OSError, UnicodeDecodeError) as exc:
        return f"coding-set copies not written ({exc.__class__.__name__}: {exc})", [], {}
    verb = "would write" if plan else "wrote"
    parts = [f"{verb} {rel}" for rel in synced.written]
    parts += [f"kept {item}" for item in synced.kept]
    if fixed:
        parts.append(f"{fixed} set line(s) of {rules.AREAS['coding'].project_file} set to their mode")
    written = [root / rel for rel in synced.written] if not plan else []
    if fixed and not plan:
        written.append(path)
    return ("coding-set copies: " + "; ".join(parts)) if parts else "", written, dict(synced.hashes)


def step_methods(root: Path, plan: bool, methods: str, explicit: bool) -> str:
    """Enter the chosen working methods: the `methods` row of docs/ai/config.md (written when the
    answer is not `none`, or when an option named it), then the methods section of
    docs/project/coding_rules.md (rules.sync_method_imports), so the orchestrator and the workers load
    them. A project that docked on with its own row is only synced. Returns one line for the report,
    "" when there is nothing to say."""
    config_path = root / "docs" / "ai" / "config.md"
    if plan:
        return f"would switch on methods: {methods}" if methods != METHODS_DEFAULT else ""
    if not config_path.is_file():
        return ""
    if explicit or methods != METHODS_DEFAULT:
        set_methods_row(config_path, methods)
    result = rules.sync_method_imports(root)
    if result.problem:
        return f"methods not entered: {result.problem}"
    unknown = f"; no file for {', '.join(result.unknown)}" if result.unknown else ""
    unknown += f"; cannot read {', '.join(result.unreadable)}" if result.unreadable else ""
    if result.added or result.removed or result.updated:
        return f"methods in docs/project/coding_rules.md: {', '.join(result.added + result.updated) or 'none'}" + unknown
    return (f"methods {methods}: already entered" if methods != METHODS_DEFAULT else "") + unknown


def _clone_release_note(clone: Path) -> Optional[str]:
    """Inbox note when the template clone this run starts from is ahead of its newest release tag
    (`vX.Y.Z`, no prerelease): with the `release` channel act-update offers nothing until a newer release.
    None when the clone is no git checkout, has no such tag, or sits exactly on it."""
    tag_run = _git(["describe", "--tags", "--abbrev=0", "--match", "v[0-9]*.[0-9]*.[0-9]*",
                    "--exclude", "*-*"], cwd=clone, check=False)
    tag = tag_run.stdout.strip()
    if tag_run.returncode != 0 or not tag:
        return None
    count_run = _git(["rev-list", "--count", f"{tag}..HEAD"], cwd=clone, check=False)
    try:
        ahead = int(count_run.stdout.strip())
    except ValueError:
        return None
    if count_run.returncode != 0 or ahead <= 0:
        return None
    return (f"The template clone this project was set up from is {ahead} commit{'s' if ahead != 1 else ''} past "
            f"{tag}; with the `release` update channel act-update offers nothing until a release newer than "
            f"{tag} (`latest` in docs/ai/config.md § Update follows the tip).")


def _language(key: str, given: Optional[str], prompt_text: str, default: str, interactive: bool,
              notes: list[str]) -> tuple[str, bool]:
    """(value, from_option). An option value wins over the prompt; either way a language name is
    normalized to its code ("Deutsch" -> "de"). A value that is no code is kept as given, with a
    note for the inbox, rather than silently replaced."""
    raw = given if given is not None else _ask(prompt_text, default, interactive)
    code = actlib.normalize_language(raw, allow_auto=(key == "language-chat"))
    if code is None:
        notes.append(f"`{key}` {raw!r} is not a language code — review docs/ai/config.md.")
        return raw.strip(), given is not None
    return code, given is not None


# The coding sets that make a project a web project; with a `.html` file they decide the scope profile.
_WEB_SETS = frozenset({"nuxt", "nuxt5", "vue", "react", "tailwind", "css"})


def default_profile(root: Path, stack: str) -> str:
    """`full` for a web project (a frontend framework, CSS or HTML found in the directory or named in the
    stack text), else `standard` -- the scope profile a new project starts with (docs/ai/config.md § Scope).
    A Vue or Nuxt below 3, whose coding set is left out, is a web project all the same."""
    left_out: list[str] = []
    web = (bool(_detect_coding_sets(root, stack, set(_WEB_SETS), left_out)) or bool(left_out)
           or _has_flat(root, ("src", "public"), (".html", ".htm")))
    return "full" if web else "standard"


def step_config(root: Path, interactive: bool, notes: list[str],
                languages: Optional[dict[str, Optional[str]]] = None,
                update_channel: Optional[str] = None, methods: Optional[str] = None,
                scope: Optional[str] = None) -> ProjectConfig:
    default_owner = "unknown"
    git_name = _git(["config", "user.name"], cwd=root, check=False).stdout.strip()
    if git_name and not _is_placeholder_name(git_name):
        default_owner = git_name

    name = _ask("Project name", root.name, interactive)
    owner = _ask("Owner", default_owner, interactive)
    languages = languages or {}
    language_chat, chat_given = _language("language-chat", languages.get("language-chat"),
                                          "Chat language (auto = follow the owner's messages)", "auto",
                                          interactive, notes)
    language_docs, docs_given = _language("language-docs", languages.get("language-docs"),
                                          "Docs language (e.g. en, de)", "en", interactive, notes)
    stack = _ask("Stack", "unspecified", interactive)
    lint_cmd = _ask("Lint command", "", interactive)
    typecheck_cmd = _ask("Typecheck command", "", interactive)
    test_cmd = _ask("Test command", "", interactive)
    tools_raw = _ask("Tools (comma-separated, e.g. claude-code)", "claude-code", interactive)
    tools = sorted({t.strip().lower() for t in tools_raw.split(",") if t.strip()})

    unknown_tools = sorted({t for t in tools if actlib.normalize_tool(t) not in actlib.KNOWN_TOOLS})
    if unknown_tools:
        notes.append(
            "Unknown tool id(s) in `tools`: " + ", ".join(unknown_tools)
            + " — known ids: " + ", ".join(sorted(actlib.KNOWN_TOOLS))
            + " (see actlib.TOOL_ALIASES for accepted variant spellings)."
        )

    if not interactive:
        missing = [
            label
            for label, value in (("stack", stack), ("lint", lint_cmd), ("typecheck", typecheck_cmd), ("test", test_cmd))
            if not value or value == "unspecified"
        ] + ([] if chat_given and docs_given
             else ["language-chat/language-docs (auto/en)"] if not chat_given and not docs_given
             else ["language-docs (en)"] if not docs_given else ["language-chat (auto)"])
        if missing:
            notes.append(
                "Project config uses defaults for: " + ", ".join(missing) + " — review docs/ai/config.md."
            )

    mode = _suggest_mode(root, notes)
    feedback_mode = _ask_feedback_mode(root, interactive, notes)
    channel = _ask_update_channel(root, interactive, notes, update_channel)
    chosen_methods = _ask_methods(root, interactive, notes, methods)

    return {
        "name": name,
        "owner": owner,
        "language_chat": language_chat,
        "language_docs": language_docs,
        "stack": stack,
        "lint_cmd": lint_cmd,
        "typecheck_cmd": typecheck_cmd,
        "test_cmd": test_cmd,
        "tools": tools,
        "mode": mode,
        "feedback_mode": feedback_mode,
        "update_channel": channel,
        "methods": chosen_methods,
        "profile": scope or default_profile(root, stack),
    }


def _suggest_mode(root: Path, notes: list[str]) -> str:
    """Suggest 'solo' or 'team' from the existing history: more than one distinct *real* author
    email means team. Placeholder/test identities are dropped first, with the same check
    `step_identity` uses (`_is_placeholder_identity`) — several name spellings of one person
    (e.g. "Wolfgang" and "Wolfgang Rufeger", same email) must not inflate the count, and a
    throwaway/test identity (e.g. `test <test@example.com>`) must not count as a second author
    just because it used a different email than the real one (seen in practice: three names, one real
    person, used to suggest 'team'). If nothing real is left to compare — every commit looks like
    a placeholder, or there is no history at all — the guess stays 'solo' and a note is left for
    the inbox instead of risking a wrong 'team'.

    Only the *timing* of ID assignment depends on this (see docs/ai/config.md); the layout is the
    same either way, so a wrong guess costs nothing but a line in config.md.
    """
    result = _git(["log", "--format=%an%x09%ae", "-n", "200"], cwd=root, check=False)
    if result.returncode != 0:
        return "solo"
    real_emails: set[str] = set()
    saw_any = False
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        saw_any = True
        name, _, email = line.partition("\t")
        if _is_placeholder_identity(name, email):
            continue
        real_emails.add(email.strip().lower())
    if not real_emails:
        if saw_any:
            notes.append(
                "Could not tell `mode` (solo/team) apart from the git history — every author "
                "looks like a placeholder or test identity. Left at `solo`; review docs/ai/config.md."
            )
        return "solo"
    return "team" if len(real_emails) > 1 else "solo"


# ---------------------------------------------------------------------------
# Step 2 — resolve git (origin, branch)
# ---------------------------------------------------------------------------

def _template_dev_checkout_reason(root: Path) -> str:
    """Non-empty reason string if `root` looks like the template's own development checkout,
    never a project to build in place: either the maintainer marker
    '.act-local/template-dev' is present, or 'git worktree list' shows more than one worktree for
    this repository — the template's own dev checkout is routinely one of several worktrees of the
    same repo (e.g. alongside the checkout that became this "next" build). Empty string ("") for a
    plain clone, which proceeds exactly as before."""
    if (root / ".act-local" / "template-dev").exists():
        return "the '.act-local/template-dev' marker is present"
    result = _git(["worktree", "list"], cwd=root, check=False)
    if result.returncode == 0:
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        if len(lines) > 1:
            return f"this repository has {len(lines)} worktrees (git worktree list)"
    return ""


# Files init itself leaves behind in every project it sets up -- .act-lock.json (step 9,
# step_lock_and_cache) and docs/ai/config.md (step 6, materialized from the skeleton) -- and that a
# template clone never has: neither is tracked in the template's own repository (its docs live under
# .act/skeleton/). Either one alone counts: a run with --no-commit, or one that broke off after step
# 6, has the config file on disk but no lock yet.
_SET_UP_PROJECT_MARKERS = (".act-lock.json", "docs/ai/config.md")


def _set_up_project_reason(root: Path) -> str:
    """Non-empty reason string if `root` is a project that already went through init -- an in-place
    run (no --target) must refuse there, see main() (a review found that step 2 would rename
    the project's branch to 'template' and rebuild 'main' as an orphan, the check above never
    covers a project). "" for a plain clone or a directory init has never touched."""
    found = [name for name in _SET_UP_PROJECT_MARKERS if (root / name).is_file()]
    if not found:
        return ""
    return f"this is already a set-up project ({' and '.join(found)} present)"


class GitInPlaceResult(NamedTuple):
    """Return shape of step_git_in_place -- a plain tuple used to read like keyword arguments at
    both ends (the last three fields were added after a review finding, see below)."""
    summary: str
    template_source: str
    template_commit: str
    orphan_rebuilt: bool
    # Commit to compare a template-owned root file's *current* content against (the bootstrap
    # CLAUDE.md/AGENTS.md, the READMEs -- see _retire_template_readme/_bootstrap_entry_files):
    # origin's remote-tracking commit when that was readable, i.e. the template's own version
    # regardless of any commit the owner may have added on top locally after cloning; falls back to
    # `template_commit` (plain HEAD) when there was no origin/tracking ref to read at all. Using
    # `template_commit` unconditionally used to compare a file against *its own already-committed,
    # edited copy* whenever the owner had committed an edit before running init -- always a
    # "verified match" that way, so the edit was silently discarded (review HIGH, data loss).
    verify_commit: str
    # Whether the caller (main(), step 10) may delete the old 'template' branch once the first
    # commit on the rebuilt 'main' lands. False whenever any of the three conditions in
    # _old_branch_disposition below does not hold -- see there for what each means and why all
    # three have to be checked *before* 'origin' is removed a few lines down (its tracking refs go
    # with it).
    can_delete_old_branch: bool
    # Human-readable reason `can_delete_old_branch` is False, for the inbox note -- empty when it
    # is True or when there is no 'template' branch to begin with (orphan_rebuilt is False).
    keep_old_branch_reason: str
    # Tip of the old branch right after the rename below (== template_commit whenever a rename/
    # orphan-rebuild actually happens) -- read once here rather than re-derived at deletion time,
    # since by then 'template' itself is gone. Used only for the "(was <sha>)" report.
    old_branch_tip: str


def _old_branch_disposition(
    root: Path, plan: bool, has_commit: bool, current: str,
) -> tuple[Optional[str], Optional[int]]:
    """Read-only, called before 'origin' or the current branch are touched: (origin_tip,
    own_commits). origin_tip is the SHA `refs/remotes/origin/<current>` pointed at, or None if that
    ref does not exist (no 'origin', a shallow/unusual clone, or -- moot once own_commits is used --
    'origin' never was the template to begin with). own_commits is how many commits HEAD has that
    origin_tip lacks (None if origin_tip itself is None) -- 0 for an untouched clone, more than 0
    once the owner has committed anything locally before running init. Both must be read
    here, before 'git remote remove origin' a few lines below deletes the very ref they read from."""
    if not (has_commit and current):
        return None, None
    origin_tip = _remote_tracking_commit(root, "origin", current)
    if origin_tip is None:
        return None, None
    own_commits = _commits_ahead_of(root, f"refs/remotes/origin/{current}")
    return origin_tip, own_commits


def step_git_in_place(root: Path, plan: bool) -> GitInPlaceResult:
    """Returns a GitInPlaceResult (see there for each field). template_source is the template's own
    address (its "origin" remote URL, before it gets removed below) if that's what "origin"
    pointed at, else empty -- always recorded into .act-lock.json's `template.source`, never left
    implicit in a remote: a `git remote rename origin template` used to leave the project
    with a live remote a plain `git pull template main` could update `.act/` through without going
    anywhere near update.py's copies/bridges/migrations/lock -- that incident is why
    this fixes. `origin` is now removed outright instead, and nothing takes its place.
    template_commit is HEAD of the template checkout *before* the orphan branch below moves it --
    the commit this project was initialized from -- so .act-lock.json's `template.commit` is set
    even when .act/VERSION's own "commit=" line is empty (a template built without that line filled
    in leaves the daily-update check silent until the first update, see the fix this replaces).
    Empty if there is no commit to read (fresh/empty repository).
    orphan_rebuilt is True once this call reaches the point of (re)building 'main' as an orphan
    branch off the old history now on 'template' (True under `plan` too, meaning "would") -- the
    caller (main()) uses it, after the first real commit on the new 'main' actually lands (step
    10), to remove the now-superseded 'template' branch, but only when can_delete_old_branch also
    holds (Wolfgang 2026-09-25: nobody should be able to merge the old history back into
    'main'; the template's own history stays reachable on GitHub, updates from here on only via
    update.py -- but that decision assumed an untouched clone, a review found it never
    covered a clone the owner already committed into, or an existing project's repo repurposed in
    place, either of which would lose history found nowhere else). Never True for the "no
    repository"/"no commits yet"/"detached HEAD"/"refused, dirty tree" returns below -- there is no
    'template' branch to remove in any of those cases.

    The dirty-tree check below runs first, before 'origin' is touched or the branch renamed --
    read-only, so a refusal leaves the clone exactly as it was found (a review found it used to run
    after both of those, so a refusal still removed 'origin' -- the only place `template.source`
    could still be read from -- and renamed the branch, with no way back except 'git stash' plus a
    second run that then found 'origin' already gone)."""
    git_dir = root / ".git"
    if not git_dir.exists():
        if not plan:
            _git(["init"], cwd=root)
            # The initial branch name is whatever this machine's git is configured for (often
            # "main", but "master" or a custom default are common too) — point it at "main"
            # explicitly so the outcome does not depend on that setting. Safe before the first
            # commit: it only moves the unborn HEAD, nothing is renamed or rewritten.
            _git(["--git-dir=.git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=root)  # never a repository further up
            return GitInPlaceResult("no repository found -> ran 'git init' (branch 'main')", "", "", False, "", False, "", "")
        return GitInPlaceResult("no repository found -> would run 'git init' (branch 'main')", "", "", False, "", False, "", "")

    # The template-dev-checkout refusal used to live here. It now runs in main(), before
    # step_config's questions (step 1) rather than only here at step 2 -- see main()'s own comment
    # at the call site. By the time this function runs, that check has already passed.

    # Read-only look-ahead: is an orphan rebuild of 'main' coming up at all below? That's the only
    # thing a dirty tracked file threatens (via the follow-up 'git rm -r --cached .'), and it only
    # happens when there is a commit to rebuild from and HEAD is on a branch (not detached) -- same
    # conditions the rest of this function checks further down, just answered here first so nothing
    # has to be undone if the answer is "refuse".
    has_commit = _git(["rev-parse", "--verify", "-q", "HEAD"], cwd=root, check=False).returncode == 0
    current = _git(["branch", "--show-current"], cwd=root).stdout.strip()
    if has_commit and current:
        dirty = _git(["status", "--porcelain"], cwd=root, check=False).stdout
        tracked_changes = [line for line in dirty.splitlines() if not line.startswith("??")]
        if tracked_changes:
            reason = (
                f"{len(tracked_changes)} uncommitted change(s) to tracked file(s) -- the follow-up "
                "'git rm -r --cached .' would fail on them"
            )
            advice = (
                "git stash the changes (not commit: a commit made on this branch would become "
                "'template.commit', a state the template itself never had), then run init.py again"
            )
            if plan:
                return GitInPlaceResult(
                    "repository already present; would refuse to rebuild 'main' as an orphan "
                    f"branch ({reason}); 'origin' and the current branch would be left unchanged; {advice}",
                    "", "", False, "", False, "", "",
                )
            print(
                f"init.py: clone has {reason} -- refusing to rebuild 'main' as an orphan branch; "
                f"'origin' and the current branch are left unchanged; {advice}",
                file=sys.stderr,
            )
            sys.exit(1)

    # Review finding: read before 'origin' is touched below -- 'git remote remove
    # origin' takes its tracking refs with it, and those refs are the only way left afterwards to
    # tell an untouched clone's HEAD apart from one the owner already committed into.
    origin_tip, own_commits = _old_branch_disposition(root, plan, has_commit, current)

    parts = ["repository already present"]
    template_source = ""
    origin_url = _get_remote_url(root, "origin")
    if origin_url is None:
        parts.append("no 'origin' remote")
    elif _is_template_remote(origin_url, root):
        if not plan:
            _git(["remote", "remove", "origin"], cwd=root)
            parts.append(f"'origin' ({origin_url}) is the template -> removed (address kept in .act-lock.json only)")
        else:
            parts.append(f"'origin' ({origin_url}) is the template -> would remove (address kept in .act-lock.json only)")
        template_source = origin_url
    else:
        parts.append(f"'origin' ({origin_url}) points elsewhere -> left unchanged")

    if not has_commit:
        parts.append("no commits yet -> branch left as-is")
        return GitInPlaceResult("; ".join(parts), template_source, "", False, "", False, "", "")

    template_commit = _git(["rev-parse", "HEAD"], cwd=root).stdout.strip()
    verify_commit = origin_tip or template_commit

    if not current:
        parts.append("HEAD is detached -> branch left as-is")
        return GitInPlaceResult("; ".join(parts), template_source, template_commit, False, verify_commit, False, "", "")
    if current == "template":
        parts.append("current branch already named 'template'")
    else:
        if not plan:
            _git(["branch", "-m", current, "template"], cwd=root)
            parts.append(f"branch '{current}' -> renamed to 'template'")
        else:
            parts.append(f"branch '{current}' -> would rename to 'template'")
    if not plan:
        # The dirty-tree check that used to sit here now runs at the top of the function, before
        # 'origin' or the branch were touched at all -- see the docstring.
        _git(["checkout", "--orphan", "main"], cwd=root)
        rm_result = _git(["rm", "-r", "--cached", "."], cwd=root, check=False)
        if rm_result.returncode != 0:
            print(
                "init.py: 'git rm -r --cached .' failed after creating the orphan branch -- "
                f"{rm_result.stderr.strip()} -- the orphan branch was created but nothing has been "
                "committed yet; 'git checkout -f template' clears the index again and abandons the "
                "failed rebuild (the branch rename above already happened), then run init.py once more"
                + (f"; 'origin' was already removed -- re-add it first (git remote add origin {origin_url}) "
                   "so the template address lands in .act-lock.json" if template_source else ""),
                file=sys.stderr,
            )
            sys.exit(1)
        parts.append("new orphan branch 'main' created")
    else:
        parts.append("would create new orphan branch 'main'")

    # Review finding: delete only once *all three* hold -- (a) 'origin' really was the
    # template (template_source set), (b) no commits sit on this branch that 'origin' doesn't also
    # have (own_commits == 0, read above before 'origin' was touched), (c) the branch's tip is still
    # exactly the commit 'origin' had (origin_tip == template_commit -- (b) already guarantees this
    # whenever origin_tip is known, since HEAD cannot both equal and be ahead of the same ref; kept
    # as an explicit condition here so a future change to either half doesn't quietly rely on that).
    can_delete_old_branch = bool(template_source) and origin_tip is not None and own_commits == 0 and origin_tip == template_commit
    if can_delete_old_branch:
        keep_old_branch_reason = ""
    elif not template_source:
        keep_old_branch_reason = "'origin' was not the template's address -- the previous history is this project's own"
    elif origin_tip is None or own_commits is None:
        keep_old_branch_reason = "could not verify it against 'origin' (no matching remote-tracking ref to compare with)"
    else:
        keep_old_branch_reason = f"{own_commits} commit(s) were added to it after cloning, before this run"
    return GitInPlaceResult(
        "; ".join(parts), template_source, template_commit, True,
        verify_commit, can_delete_old_branch, keep_old_branch_reason, template_commit,
    )


def step_git_target(root: Path, plan: bool, source_act: Path) -> tuple[str, str, str]:
    """Returns (summary, template_source, template_commit) -- unlike step_git_in_place, `root` has
    no "origin" of its own to inspect (it is brand new or foreign), so `template_source` instead
    comes from the checkout init.py is *running from* (source_act.parent): that checkout is the
    template, by definition of being the one docking .act/ onto `root`.
    `template_commit` is that same checkout's HEAD (empty if it has none/is not a git repo) --
    same reasoning as step_git_in_place's template_commit, just read from a different repo since
    `root` itself has no history yet to read it from.

    The initial branch is pinned to 'main' exactly like step_git_in_place's own 'git init' branch
    -- otherwise it follows this machine's `init.defaultBranch` (often 'main', but
    'master' or a custom default are common too, same reasoning as the in-place comment above).
    Only a repository this call creates itself gets that treatment: an existing repository at
    `root` (the first branch below) is left untouched, branch included -- the adopt path
    (adopt.py calling this with an existing project's repo already in place) must never move a
    project's own branch out from under it. 'git init' followed by 'git symbolic-ref HEAD
    refs/heads/main' works on Git versions before 2.28 too (no '-b main' needed), unlike 'git init
    -b main'/'git branch -m main', and is safe before the first commit: it only moves the unborn
    HEAD, nothing is renamed or rewritten."""
    template_source, template_commit, ref_note = _checkout_template_ref_with_note(source_act.parent)
    suffix = f"; {ref_note}" if ref_note else ""
    if (root / ".git").exists():
        return "target already has a repository, left unchanged" + suffix, template_source, template_commit
    if plan:
        return "would run 'git init' in target (branch 'main')" + suffix, template_source, template_commit
    _git(["init"], cwd=root)
    _git(["--git-dir=.git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=root)  # never a repository further up
    return "ran 'git init' in target (branch 'main')" + suffix, template_source, template_commit


# ---------------------------------------------------------------------------
# Step 3 — git identity
# ---------------------------------------------------------------------------

def step_identity(root: Path, plan: bool, interactive: bool, notes: list[str]) -> str:
    name = _git(["config", "user.name"], cwd=root, check=False).stdout.strip()
    email = _git(["config", "user.email"], cwd=root, check=False).stdout.strip()
    if not _is_placeholder_identity(name, email):
        return f"identity ok ({name} <{email}>)"

    shown = f"{name or '(none)'} <{email or '(none)'}>"
    if not interactive:
        notes.append(f"Git identity looks unset or like a placeholder ({shown}) — set `git config user.name`/`user.email`.")
        return f"identity unset/placeholder ({shown}) -> non-interactive, left for the inbox"

    answer = _ask(f"Git identity looks like a placeholder ({shown}). Set it now? [g]lobal/[r]epo-only/[n]o", "n", True).strip().lower()
    if answer in ("g", "global", "r", "repo", "repo-only"):
        new_name = _ask("  name", name, True)
        new_email = _ask("  email", email, True)
        scope = "--global" if answer.startswith("g") else None
        if new_name and new_email and not plan:
            if scope:
                _git(["config", scope, "user.name", new_name], cwd=root)
                _git(["config", scope, "user.email", new_email], cwd=root)
            else:
                _git(["config", "user.name", new_name], cwd=root)
                _git(["config", "user.email", new_email], cwd=root)
        where = "globally" if scope else "for this repo"
        return f"identity set {where} to {new_name} <{new_email}>"

    notes.append(f"Git identity left as a placeholder ({shown}).")
    return "identity left unchanged"


# ---------------------------------------------------------------------------
# Step 4 — .act-local/identity.json, .act-local/import/
# ---------------------------------------------------------------------------

def step_workspace_identity(root: Path, plan: bool, owner: str) -> str:
    status, data = actlib.ensure_identity(root, owner=owner, plan=plan)
    if status == "unreadable":
        return ".act-local/identity.json is unreadable, left unchanged: fix it or run board.py --identity <name>"
    if status == "none":
        return "no usable name, nothing created: run board.py --identity <name>"
    if status != "created" or data is None:
        return "already present, left unchanged"
    blocked = "" if plan else actlib.link_problem(root, root / ".act-local" / "identity.json")
    if blocked:
        return f"identity '{data['identity']}' not stored: {blocked}; run board.py --identity <name> once it is a real folder"
    return (f"identity '{data['identity']}', workspace '{data.get('workspace', '(to be created)')}'"
            + (" (plan)" if plan else ""))


_IMPORT_README_TEXT = """\
# .act-local/import/

Drop a settings file here (`act-export-settings`' output: `act-settings-<date>.md` or `.zip`) and
run `python .act/scripts/settings_load.py apply` with no arguments — it picks up every `.md`/
`.zip` directly in this folder (not this README, not `done/`), sorted by name, and imports them
the same way as `settings_load.py apply <file>` would. `plan` (no arguments) works the same way
for a dry run — it writes nothing and moves nothing.

A file `apply` managed to process is moved to `done/` afterwards (a name collision there gets a
timestamp appended). A file it could not even load (bad zip, unparsable settings.md) is reported
and left here.

This whole folder is machine-local — gitignored via `.act-local/`, never committed. Give a file an
explicit path (`settings_load.py apply <path>`) instead if it should not move.

`act-export-settings` writes its own output to `.act-local/export/` by default (also gitignored) —
the natural place to hand it on to `.act-local/import/` of another checkout.
"""


def step_import_folder(root: Path, plan: bool) -> str:
    """Ensures `.act-local/import/` exists with a short README — created once, never
    overwritten if the README is already there (same "never overwrite" contract as every other
    generated file in this script). settings_load.py also creates this folder on demand itself
    (so a project that predates this step still works without a migration), but init'ing a fresh
    project should not leave the human to discover that only once they first try an import."""
    import_dir = root / ".act-local" / "import"
    readme = import_dir / "README.md"
    if readme.is_file():
        return "import/: .act-local/import/README.md already present, left unchanged"
    if plan:
        return "import/: would create .act-local/import/ + README.md"
    import_dir.mkdir(parents=True, exist_ok=True)
    _write_new_file(readme, _IMPORT_README_TEXT)
    return "import/: .act-local/import/ + README.md created"


# ---------------------------------------------------------------------------
# Step 5 — thin bridges down to the chosen tools
# ---------------------------------------------------------------------------

def step_thin_bridges(tools: list[str]) -> tuple[dict[str, BridgeSpec], str]:
    normalized = {actlib.normalize_tool(t) for t in tools}  # "gemini-cli" is the tool `gemini` too
    selected = {key: spec for key, spec in BRIDGES.items() if spec["tool"] is None or spec["tool"] in normalized}
    dropped = sorted(set(BRIDGES) - set(selected))
    summary = f"tools={tools or ['(none)']} -> kept: {', '.join(sorted(selected)) or '(none)'}"
    if dropped:
        summary += f"; dropped: {', '.join(dropped)}"
    return selected, summary


# ---------------------------------------------------------------------------
# Step 6 helper — detect coding rule sets (docs/project/coding_rules.md)
# ---------------------------------------------------------------------------

# Priority order for the directly-detected sets — detection itself: `_detect_coding_sets()` below.
# Only used to order *enabled* sets in the generated file; every set the template actually
# ships under .act/coding/ is included either way, checked or not, even one missing here.
CODING_SET_DETECTION_ORDER = [
    "nuxt", "nuxt5", "vue", "react", "typescript", "javascript", "tailwind", "css", "php", "python", "go",
    "java", "kotlin", "csharp", "rust", "c", "cpp", "bash", "powershell", "docker", "ci", "sql",
]

# A `nuxt` version spec at major 5 also checks the `nuxt5` set: a range ("^5.0.0", "~5.1", ">=5", "=5.0.0",
# "5.0.0-rc.1", "workspace:^5.0.0") or the nightly alias ("npm:nuxt-nightly@5x"). "latest", a tag, a git spec or
# a "||" list says nothing certain about the major and leaves `nuxt` alone; so does the free-text stack hint
# unless it says "Nuxt 5" ("nuxt5", "Nuxt v5", "nuxt@5x").
_NUXT5_SPEC = re.compile(r"^(?:npm:nuxt(?:-nightly)?@|workspace:)?(?:[\^~=]|>=?)?\s*v?5(?:[.x-]|$)", re.IGNORECASE)
_NUXT5_STACK_HINT = re.compile(r"\bnuxt[\s@-]*v?5(?:x|\b)")

# The `vue` and `nuxt` sets describe version 3 and later. A dependency spec that is certainly below 3 leaves its set
# unticked: every `||` alternative is a version or range with major 0-2 ("2", "2.x", "2.7.16", "^2.6", "~2.7",
# "=2", "v2") or has an upper bound below 3 ("<3", "<3.0", "<3.0.0", "<2.8", "<=2.7"). Anything else -- ">=2.6" without
# an upper bound, "*", "latest", a tag, a git URL, "workspace:*", an empty or non-string value -- says nothing certain
# and ticks the set as before. A prefix "npm:<package>@" or "workspace:" is stripped first.
_LOW_MAJOR_SPEC = re.compile(r"^(?:[\^~=]\s*)*v?[0-2](?:\.(?:\d+|[xX*]))*(?:[-+][0-9A-Za-z.+-]+)?$")
_UPPER_BOUND = re.compile(r"(?<![<>=\w])<(=?)\s*v?(\d+)(?:\.(\d+|[xX*]))?(?:\.(\d+|[xX*]))?")
# The free-text stack hint: a set name directly followed by a major 0-2 ("vue 2", "Vue2", "vue@2", "Vue 2.7", "nuxt 2").
_LOW_MAJOR_HINT = re.compile(r"[\s@-]*v?[0-2](?:x|(?!\w))")


def _spec_below_3(spec: object, package: str) -> bool:
    """Whether the dependency spec `spec` of `package` ("vue", "nuxt") is certainly below major 3."""
    if not isinstance(spec, str):
        return False
    text = re.sub(rf"^(?:npm:{re.escape(package)}(?:-nightly)?@|workspace:)", "", spec.strip(), flags=re.IGNORECASE)
    alternatives = [alt.strip() for alt in text.split("||")]
    return all(_alternative_below_3(alt) for alt in alternatives)


def _alternative_below_3(alt: str) -> bool:
    if _LOW_MAJOR_SPEC.match(alt):
        return True
    for equals, major, minor, patch in _UPPER_BOUND.findall(alt):
        if int(major) <= 2:
            return True
        # "<3", "<3.0", "<3.0.0", "<3.x": nothing of major 3 is below the bound
        if not equals and int(major) == 3 and minor in ("", "0", "x", "X", "*") and patch in ("", "0", "x", "X", "*"):
            return True
    return False


# Database access libraries per ecosystem: a project depending on one of these writes SQL (directly or
# through a query builder), so the `sql` coding set applies even without a `*.sql` file or `migrations/`.
_SQL_NPM_PACKAGES = {"kysely", "mysql2", "pg", "better-sqlite3", "knex", "prisma", "@prisma/client",
                     "drizzle-orm", "typeorm", "sequelize"}
_SQL_COMPOSER_PACKAGES = {"doctrine/dbal", "illuminate/database"}
_SQL_PYTHON_PACKAGES = {"sqlalchemy", "psycopg", "psycopg2", "psycopg2-binary", "asyncpg", "pymysql"}


def _python_dependency_names(root: Path) -> set[str]:
    """Lower-cased distribution names found in requirements*.txt and in pyproject.toml (a plain text
    scan, no TOML parser needed: any quoted or line-leading name followed by a version specifier,
    extra or end of the string counts). Over-matching a name in a comment is harmless here."""
    names: set[str] = set()
    sources = list(root.glob("requirements*.txt"))
    if (root / "pyproject.toml").is_file():
        sources.append(root / "pyproject.toml")
    for source in sources:
        try:
            text = source.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        names.update(match.lower().replace("_", "-")
                     for match in re.findall(r"(?im)(?:^|[\"'\s,\[])([a-z][a-z0-9._-]*)(?=\s*(?:[=<>~!\[;\"',]|$))", text))
    return names


def _uses_sql_library(root: Path, npm_deps: dict[str, object]) -> bool:
    """True if package.json (`npm_deps`), composer.json or the Python dependency files name a
    database library from the lists above."""
    if _SQL_NPM_PACKAGES & set(npm_deps):
        return True
    composer = root / "composer.json"
    if composer.is_file():
        try:
            data = json.loads(composer.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            for key in ("require", "require-dev"):
                section = data.get(key)
                if isinstance(section, dict) and _SQL_COMPOSER_PACKAGES & {str(k).lower() for k in section}:
                    return True
    return bool(_SQL_PYTHON_PACKAGES & _python_dependency_names(root))


# Directories never searched for source files by the marker scans below.
_SCAN_SKIP_DIRS = {"node_modules", "build", "dist", "target", "vendor", "venv", "out", "__pycache__"}


def _suffixes_below(base: Path, suffixes: tuple[str, ...], max_depth: int,
                    deep_dirs: tuple[str, ...] = (), deep_depth: int = 0) -> set[str]:
    """The subset of `suffixes` that some file under `base` (itself depth 0) ends in (lower-cased
    name), down to `max_depth` folder levels, or `deep_depth` below a top-level folder named in
    `deep_dirs`; hidden folders and `_SCAN_SKIP_DIRS` are not entered. One pass, which stops as
    soon as every suffix has been seen."""
    found: set[str] = set()
    if not base.is_dir():
        return found
    base_depth = len(base.parts)
    for current, dirs, files in os.walk(base):
        rel = Path(current).parts[base_depth:]
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _SCAN_SKIP_DIRS]
        limit = deep_depth if rel and rel[0] in deep_dirs else max_depth
        if len(rel) >= limit:
            dirs[:] = []
        for name in files:
            lowered = name.lower()
            found.update(suffix for suffix in suffixes if lowered.endswith(suffix))
        if len(found) == len(suffixes):
            break
    return found


# Tool configuration files in the project root (`commitlint.config.js`, `.eslintrc.cjs` ...): they say
# nothing about the language the project itself is written in.
_TOOL_CONFIG_NAME = re.compile(r"\.config\.|^\..*rc\.[a-z]+$")


def _has_flat(root: Path, folders: tuple[str, ...], suffixes: tuple[str, ...], skip_config: bool = False) -> bool:
    """True if the project root or one of `folders` (directly inside it, not deeper) holds a file with a
    suffix; with `skip_config`, tool configuration files in the project root itself do not count."""
    for folder in ("",) + folders:
        base = root / folder if folder else root
        if not base.is_dir():
            continue
        ignore_config = skip_config and not folder
        if any(f.is_file() and f.name.lower().endswith(suffixes)
               and not (ignore_config and _TOOL_CONFIG_NAME.search(f.name.lower()))
               for f in base.iterdir()):
            return True
    return False


_KOTLIN_GRADLE_PLUGIN = re.compile(
    r"org\.jetbrains\.kotlin|kotlin-gradle-plugin|libs\.plugins\.kotlin|\bkotlin\s*\(|id\s*\(?\s*[\"']kotlin")
_GRADLE_BUILD_NAMES = ("build.gradle", "build.gradle.kts")


def _gradle_modules(root: Path) -> list[Path]:
    """Sub-project folders of a Gradle build: the modules `settings.gradle(.kts)` includes plus every
    folder directly in the project root that has its own Gradle build file or a `src` folder."""
    modules: dict[str, Path] = {}
    for name in ("settings.gradle", "settings.gradle.kts"):
        path = root / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        in_include = False
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("include"):
                in_include = True
            elif not stripped.startswith(("\"", "'", ",")):
                in_include = False
            if in_include:
                for spec in re.findall(r"[\"']([^\"']+)[\"']", stripped):
                    parts = [part for part in spec.replace(":", "/").split("/") if part]
                    if parts and ".." not in parts and root.joinpath(*parts).is_dir():
                        modules[spec] = root.joinpath(*parts)
    try:
        children = sorted(root.iterdir())
    except OSError:
        children = []
    for child in children:
        if not child.is_dir() or child.name.startswith(".") or child.name in _SCAN_SKIP_DIRS:
            continue
        if (child / "src").is_dir() or any((child / n).is_file() for n in _GRADLE_BUILD_NAMES):
            modules[child.name] = child
    return list(modules.values())


def _gradle_uses_kotlin(root: Path) -> bool:
    """True if the Gradle build applies a Kotlin plugin: in the root build or settings file, in the
    version catalog `gradle/libs.versions.toml`, or in the build file of a sub-project."""
    candidates = [root / n for n in (*_GRADLE_BUILD_NAMES, "settings.gradle", "settings.gradle.kts")]
    candidates.append(root / "gradle" / "libs.versions.toml")
    for module in _gradle_modules(root):
        candidates.extend(module / n for n in _GRADLE_BUILD_NAMES)
    for path in candidates:
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if _KOTLIN_GRADLE_PLUGIN.search(text):
                return True
    return False


def _jvm_source_languages(root: Path) -> set[str]:
    """`.kt` and `.java` suffixes found under `src/` of the project root, of every Gradle sub-project
    and of every other folder directly in the root that has a `src/` folder."""
    found: set[str] = set()
    for base in [root, *_gradle_modules(root)]:
        found |= _suffixes_below(base / "src", (".kt", ".java"), 8)
        if len(found) == 2:
            break
    return found


_C_FAMILY_SUFFIXES = (".c", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx")


def _detect_native_languages(root: Path) -> set[str]:
    """`c` for *.c and `cpp` for C++ sources (*.cpp, *.cc, *.cxx, *.hpp, *.hh, *.hxx) in src/, lib/,
    include/ and the project root down to two folder levels; a lone *.h says nothing."""
    found = _suffixes_below(root, _C_FAMILY_SUFFIXES, 2, ("src", "lib", "include"), 5)
    return {"c" if suffix == ".c" else "cpp" for suffix in found}


def _languages_without_set(root: Path) -> list[str]:
    """Languages recognized by a marker file for which the template ships no coding rule set."""
    names: list[str] = []
    if (root / "pubspec.yaml").is_file():
        names.append("Dart/Flutter (pubspec.yaml)")
    gemfile = root / "Gemfile"
    if gemfile.is_file():
        try:
            gem_text = gemfile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            gem_text = ""
        is_rails = re.search(r"(?m)^\s*gem\s+['\"]rails['\"]", gem_text)
        names.append("Ruby on Rails (Gemfile)" if is_rails else "Ruby (Gemfile)")
    if (root / "DESCRIPTION").is_file() or any(root.glob("*.Rproj")):
        names.append("R (DESCRIPTION / *.Rproj)")
    if (root / "artisan").is_file():
        names.append("Laravel (artisan)")
    return names


def _detect_coding_sets(root: Path, stack_hint: str, known: set[str],
                        left_out: Optional[list[str]] = None) -> set[str]:
    """Direct hits from the target directory, plus the free-text `stack` config value where its
    text contains a known set's name — before the requires: closure. `known` is every set name
    the template actually ships, so the stack hint can never turn on a set that does not exist.
    A `vue` or `nuxt` that package.json or the stack hint puts below version 3 does not tick its set; each such
    set that stays out gets one English line appended to `left_out` (when given): the set, what was read, why."""
    detected: set[str] = set()
    below_3: dict[str, str] = {}  # set name -> what was read, for the sets left out for a version below 3

    deps: dict[str, object] = {}
    package_json = root / "package.json"
    if package_json.is_file():
        try:
            data = json.loads(package_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if isinstance(data, dict):
            for key in ("dependencies", "devDependencies"):
                section = data.get(key)
                if isinstance(section, dict):
                    deps.update(section)
    if "nuxt" in deps:
        if _spec_below_3(deps["nuxt"], "nuxt"):
            below_3["nuxt"] = f'package.json has nuxt "{deps["nuxt"]}"'
        else:
            detected.add("nuxt")
            if isinstance(deps["nuxt"], str) and _NUXT5_SPEC.match(deps["nuxt"].strip()):
                detected.add("nuxt5")
    if "vue" in deps:
        if _spec_below_3(deps["vue"], "vue"):
            below_3["vue"] = f'package.json has vue "{deps["vue"]}"'
        else:
            detected.add("vue")
    if "typescript" in deps or (root / "tsconfig.json").is_file():
        detected.add("typescript")
    if "tailwindcss" in deps or any(root.glob("tailwind.config.*")):
        detected.add("tailwind")
    if "react" in deps or "react-dom" in deps or "next" in deps:
        detected.add("react")
    if "tailwind" not in detected and _has_flat(root, ("src", "styles", "assets"), (".css", ".scss")):
        detected.add("css")
    if (package_json.is_file() and "typescript" not in detected
            and (_has_flat(root, ("src", "lib", "scripts"), (".js", ".jsx", ".mjs", ".cjs"), skip_config=True)
                 or any(root.glob("eslint.config.*")))):
        detected.add("javascript")

    if (root / "composer.json").is_file():
        detected.add("php")
    if any((root / name).is_file() for name in ("pyproject.toml", "requirements.txt", "setup.py")):
        detected.add("python")
    if (root / "go.mod").is_file():
        detected.add("go")
    jvm_sources = _jvm_source_languages(root)
    kotlin = _gradle_uses_kotlin(root) or ".kt" in jvm_sources
    if kotlin:
        detected.add("kotlin")
    if (root / "pom.xml").is_file() or any(root.glob("build.gradle*")) or any(root.glob("settings.gradle*")):
        # a Kotlin project is not a Java project unless it also has Java sources
        if not kotlin or ".java" in jvm_sources:
            detected.add("java")
    if (root / "Cargo.toml").is_file():
        detected.add("rust")
    detected |= _detect_native_languages(root)
    if any(root.glob("*.csproj")) or any(root.glob("*.sln")):
        detected.add("csharp")
    scripts_dir = root / "scripts"
    if any(root.glob("*.sh")) or (scripts_dir.is_dir() and any(scripts_dir.glob("*.sh"))):
        detected.add("bash")
    if _has_flat(root, ("scripts",), (".ps1", ".psm1", ".psd1")):
        detected.add("powershell")
    if (any((root / name).is_file() for name in ("Dockerfile", "compose.yml", "compose.yaml",
                                                 "docker-compose.yml", "docker-compose.yaml"))
            or any(root.glob("Dockerfile.*")) or any(root.glob("*.Dockerfile"))):
        detected.add("docker")
    workflows = root / ".github" / "workflows"
    if (root / ".gitlab-ci.yml").is_file() or (
            workflows.is_dir() and (any(workflows.glob("*.yml")) or any(workflows.glob("*.yaml")))):
        detected.add("ci")
    if any(root.glob("*.sql")) or (root / "migrations").is_dir() or _uses_sql_library(root, deps):
        detected.add("sql")

    stack_lower = stack_hint.lower()
    for name in known:
        # whole words only: a short set name like `c` must not match inside any other word, nor `cpp` in "cppcheck"
        # `python3`, `Vue3` and `PHP8` count; `c++`, `c#` and `objective-c` do not switch `c` on
        mentions = list(re.finditer(rf"(?<![\w+#])(?<!objective-){re.escape(name)}(?![a-z_+#])", stack_lower))
        if name in ("vue", "nuxt") and mentions:
            # "vue 2", "Vue2", "nuxt@2": below version 3, the set describes 3 and later; one mention of another
            # version ("Vue 2 to Vue 3", a bare "vue") still ticks it
            low = [m for m in mentions if _LOW_MAJOR_HINT.match(stack_lower, m.end())]
            if len(low) == len(mentions):
                end = _LOW_MAJOR_HINT.match(stack_lower, low[0].end()).end()
                end = re.compile(r"[\w.]*").match(stack_lower, end).end()  # the whole version: "2.7", not "2"
                shown = stack_hint[low[0].start():end].strip().rstrip(".")
                below_3.setdefault(name, f'the stack hint says "{shown}"')
                continue
        if mentions:
            detected.add(name)
    if re.search(r"(?<![\w+#])(?:postgres(?:ql)?|mysql|sqlite3?|mariadb)(?![a-z_+#])", stack_lower):
        detected.add("sql")
    if _NUXT5_STACK_HINT.search(stack_lower):
        detected.add("nuxt5")

    result = {name for name in detected if name in known}
    if left_out is not None:
        for name in ("vue", "nuxt"):
            if name in below_3 and name in known and name not in result:
                left_out.append(f"set `{name}` not enabled: {below_3[name]}, and the set describes version 3 and later")
    return result


def _coding_rules_body(root: Path, cfg: ProjectConfig, left_out: Optional[list[str]] = None) -> tuple[str, list[str]]:
    """Build the checkbox list for docs/project/coding_rules.md: every set the template ships,
    detected/enabled ones first (CODING_SET_DETECTION_ORDER), each with all of its groups checked;
    the rest unchecked and without group lines. requires: pulls in further sets (e.g. nuxt pulls
    in vue and typescript) before the list is built. Returns (markdown, enabled_set_names)."""
    coding_dir = root / ".act" / "coding"
    all_names = sorted(p.stem for p in coding_dir.glob("*.md")) if coding_dir.is_dir() else []
    templates = {
        name: rules.parse_template_set(coding_dir / f"{name}.md", "template") for name in all_names
    }

    enabled = _detect_coding_sets(root, cfg["stack"], set(all_names), left_out)
    changed = True
    while changed:
        changed = False
        for name in list(enabled):
            for required in templates[name].requires:
                if required in templates and required not in enabled:
                    enabled.add(required)
                    changed = True

    if left_out is not None:
        # a set the requires: closure enabled after all is not reported as left out
        left_out[:] = [line for line in left_out if not any(line.startswith(f"set `{name}` not enabled") for name in enabled)]

    ordered_enabled = [name for name in CODING_SET_DETECTION_ORDER if name in enabled]
    ordered_enabled += sorted(name for name in enabled if name not in CODING_SET_DETECTION_ORDER)
    ordered_rest = sorted(name for name in all_names if name not in enabled)

    lines: list[str] = []
    for name in ordered_enabled:
        # A checked set is written as an import, so Claude Code loads it right after init; a set in copy mode
        # (rules.coding_set_mode) stays a bare path, its path-bound copy is written by step_coding_copies
        # (a config without a `tools` key has init's own default tool, claude-code)
        lines.append(rules.coding_set_line(f"- [x] use: .act/coding/{name}.md", root,
                                           cfg.get("tools", ["claude-code"])))
        for group_id in templates[name].groups:
            lines.append(f"  - [x] `{group_id}`")
    for name in ordered_rest:
        lines.append(rules.coding_set_line(f"- [ ] use: .act/coding/{name}.md"))

    return "\n".join(lines) + ("\n" if lines else ""), ordered_enabled


_CODING_RULES_MARKER = "<!-- act:coding-rules-sets -->"


def _write_coding_rules(
    src: Path, dest: Path, cfg: ProjectConfig, plan: bool, root: Path, notes: Optional[list[str]] = None
) -> tuple[str, bool]:
    """Like _write_text_file, but fills the .act/bridges/coding_rules.md template's rule-set
    marker with the detected list instead of a fixed token substitution. Never overwrites an
    existing project file (the dock-onto-an-existing-project case) — same contract as every other
    generated file in step 6."""
    label = _relative_label(dest, root)
    if dest.is_file():
        return f"{label}: already present, left unchanged", False
    if plan:
        return f"{label}: would create", False
    text = src.read_text(encoding="utf-8")
    if _CODING_RULES_MARKER not in text:
        raise RuntimeError(f"{src}: missing marker '{_CODING_RULES_MARKER}'")
    left_out: list[str] = []
    body, enabled = _coding_rules_body(root, cfg, left_out)
    text = text.replace(_CODING_RULES_MARKER, body.rstrip("\n"))
    actlib.write_text_lf(dest, text)  # LF regardless of platform, matches .gitattributes
    summary = ", ".join(enabled) if enabled else "(none detected)"
    unsupported = _languages_without_set(root)
    if unsupported and notes is not None:
        notes.append(
            f"Detected {', '.join(unsupported)}, but the template ships no coding rule set for it — "
            "ask for one with the `act-feedback` skill (a missing set is a gap worth reporting)."
        )
    return "; ".join([f"{label}: created — sets enabled: {summary}", *left_out]), True


def enable_coding_sets(root: Path, requested: set[str], plan: bool) -> tuple[list[str], list[str], list[str]]:
    """Check the given coding rule sets — plus whatever their `requires:` pulls in — in an
    *already-existing* docs/project/coding_rules.md, adding each newly-checked set's group
    checkbox lines the same way `_coding_rules_body()` does for init's own detection. Used by
    `adopt_config.py` to apply an old project's `Coding-Guidelines` value onto a file
    init.py already materialized (init's own writer never overwrites an existing file, so a set
    the old config named but init's own detection missed — e.g. no `pyproject.toml` yet, or a
    stack hint that didn't mention it — would otherwise stay unchecked forever).

    Returns (sets newly checked by this call, sets from `requested` that were already checked,
    names in `requested` with no matching `.act/coding/<name>.md`). Never overwrites a set that is
    already checked, never touches the file at all under `plan=True` or when there is nothing to
    change, and does nothing (empty, empty, everything unknown) if the project has no
    docs/project/coding_rules.md or no `.act/coding/` to detect sets from at all."""
    dest = root / "docs" / "project" / "coding_rules.md"
    coding_dir = root / ".act" / "coding"
    if not coding_dir.is_dir():
        return [], [], sorted(requested)
    all_names = {p.stem for p in coding_dir.glob("*.md")}
    known = {name for name in requested if name in all_names}
    unknown = sorted(requested - known)
    if not dest.is_file() or not known:
        return [], [], unknown

    templates = {name: rules.parse_template_set(coding_dir / f"{name}.md", "template") for name in all_names}
    closure = set(known)
    changed = True
    while changed:
        changed = False
        for name in list(closure):
            for required in templates[name].requires:
                if required in templates and required not in closure:
                    closure.add(required)
                    changed = True

    project = rules.parse_project_file(dest, rules.AREAS["coding"])
    by_name = {Path(rules.strip_template_prefix(pset.path)).stem: pset for pset in project.sets}
    already = sorted(name for name in known if name in by_name and by_name[name].enabled)
    to_enable = {name: by_name[name] for name in closure if name in by_name and not by_name[name].enabled}
    if not to_enable:
        return [], already, unknown
    if plan:
        return sorted(to_enable), already, unknown

    lines = dest.read_text(encoding="utf-8").splitlines()
    # Process bottom-up so an earlier insertion never shifts the recorded line number of a set
    # still waiting to be enabled.
    for name in sorted(to_enable, key=lambda n: to_enable[n].line, reverse=True):
        idx = to_enable[name].line - 1
        lines[idx] = rules.coding_set_line(re.sub(r"\[\s\]", "[x]", lines[idx], count=1), root)  # + import or copy mode
        group_lines = [f"  - [x] `{gid}`" for gid in templates[name].groups]
        lines[idx + 1:idx + 1] = group_lines
    _write_new_file(dest, "\n".join(lines) + "\n")
    try:  # a set that is a copy now gets its path-bound copy (the session start would write it too)
        rules.sync_coding_copies(root)
    except (OSError, UnicodeDecodeError):
        pass
    return sorted(to_enable), already, unknown


# ---------------------------------------------------------------------------
# Step 6 helper — skill copies (.act/skills/<name>/** -> project copies)
# ---------------------------------------------------------------------------

# Destination root -> tool gate, one entry per skills folder a copy can land in. A gate is either
# a single tool id, a tuple of tool ids (active once any one of them is configured), or None
# (always written, no project has that today). ".agents/skills" is the tool-neutral mirror read
# by every listed tool's own skill loader except claude-code (which has ".claude/skills" instead)
# — confirmed in .github/README.md: "read the same way by Codex, Copilot, Gemini CLI, and Cursor". A
# further tool that reads it needs its id added to that tuple; a further tool with its own skills
# folder needs one more line here, nothing else — copy_targets() below stays unchanged.
SKILL_TARGET_DIRS: list[tuple[str, Optional[Union[str, tuple[str, ...]]]]] = [
    (".claude/skills", "claude-code"),
    (".agents/skills", ("codex", "copilot", "gemini", "cursor")),
]


def _skill_target_active(tool_gate: Optional[Union[str, tuple[str, ...]]], tools: list[str]) -> bool:
    """Whether a SKILL_TARGET_DIRS entry's tool gate is satisfied by the project's configured
    `tools` (docs/ai/config.md § Project): None is always active, a single tool id must be
    present, a tuple of ids needs at least one of them present. Both sides go through
    actlib.normalize_tool() first, so a `tools` value written in a variant spelling
    ("codex-cli"/"copilot-cli"/"gemini-cli", the names .act/tiers.json used to carry, say) still
    matches this module's own canonical gate ids instead of silently producing no .agents/skills/ at
    all."""
    normalized_tools = {actlib.normalize_tool(t) for t in tools}
    if tool_gate is None:
        return True
    if isinstance(tool_gate, str):
        return actlib.normalize_tool(tool_gate) in normalized_tools
    return any(actlib.normalize_tool(t) in normalized_tools for t in tool_gate)


_SKILLS_NOT_COPIED: frozenset[str] = frozenset()  # skills the template ships but no project gets (none now: act-adopt runs from any project)


def copy_targets(root: Path, tools: list[str], apply_cut: bool = True) -> dict[str, Path]:
    """Every skill-copy destination -> its source file, for the given tools. Enumerates
    .act/skills/<name>/** dynamically — a subdirectory is a skill, a plain file right under
    .act/skills/ (such as README.md) is not — so adding a skill needs no change here. Each file
    gets one destination per SKILL_TARGET_DIRS entry whose tool gate passes, so a skill lands in
    every configured tool's own skills folder plus the tool-neutral .agents/ mirror.

    `_SKILLS_NOT_COPIED` names skills that stay template-only, never materialized as a project
    skill (none at present: act-adopt is copied like every other, it also runs from a project).

    A skill the project's scope cuts (docs/ai/config.md § Scope: `profile`, `exclude`; act_profile.py)
    is left out the same way, so init, update and the session start never write its copy; with
    `apply_cut=False` the result is the full list (what update.py compares a cut against).

    A project override at docs/ai/local/skills/<name>/<file> wins over the template's own copy of
    that file (actlib.resolve(), same rule as everywhere else in this template) — the returned
    source path is the resolved one, not necessarily the .act/ file.

    Deliberately does *not* enumerate a project's own skill (a docs/ai/local/skills/<name>/
    directory with no .act/skills/<name> counterpart) — unlike a role bridge (see
    agent_bridge_targets()), a skill copy's legitimacy in doctor.py's check_duplicate_units() comes
    from being recorded in .act-lock.json's "copies", not from this function alone; two hand-placed
    files of the same name with no such record is exactly the mistake that check exists to catch
    `act-load-settings` writes both the docs/ai/local/ file and its .claude/.agents/ copies
    itself (settings_load.py's write_unit_bridges()), and a unit created by hand gets the same copies
    at the next session start or update.py run (unit_copies.py's ensure_own_unit_copies()), both
    recording each copy in the lock as they go — this function is in neither path."""
    skills_dir = root / ".act" / "skills"
    targets: dict[str, Path] = {}
    if not skills_dir.is_dir():
        return targets
    cut_skills = act_profile.read_cut(root).skills if apply_cut else frozenset()
    for skill_dir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
        if skill_dir.name in _SKILLS_NOT_COPIED or skill_dir.name in cut_skills:
            continue
        for src in sorted(skill_dir.rglob("*")):
            if not src.is_file() or actlib.is_bytecode_cache(src.relative_to(skill_dir)):
                continue  # a Python cache is gitignored, a copy of it would break `git add`
            rel = src.relative_to(skills_dir).as_posix()  # "<name>/<file>"
            resolved = actlib.resolve(f"skills/{rel}")
            source_path = resolved[0] if resolved is not None else src
            for dest_root, tool_gate in SKILL_TARGET_DIRS:
                if not _skill_target_active(tool_gate, tools):
                    continue
                targets[f"{dest_root}/{rel}"] = source_path
    return targets


# ---------------------------------------------------------------------------
# Step 6 helper — role bridges (.act/agents/<name>.md + .act/bridges/agents/<name>.md -> project)
# ---------------------------------------------------------------------------

def skill_copy_bytes(
    root: Path, dest_rel: str, src: Path, tiers_data: Optional[dict] = None,
    overrides: Optional[dict[str, dict[str, Any]]] = None,
) -> bytes:
    """The bytes written for one skill-copy destination: `src` verbatim, except a skill's SKILL.md
    under a skills folder whose tool gate is a single tool id (".claude/skills"), which gets that
    tool's reasoning field from the skill's own `reasoning` key or its row in docs/ai/config.md §
    Roles (tiers.skill_copy_text()). The tool-neutral mirror (a tuple gate) and every other file are
    copied unchanged. `tiers_data`/`overrides` are read from the project when not given."""
    data = src.read_bytes()
    parts = dest_rel.split("/")
    if len(parts) != 4 or parts[-1] != "SKILL.md":  # <folder>/skills/<name>/SKILL.md
        return data
    gate = dict(SKILL_TARGET_DIRS).get("/".join(parts[:2]))
    if not isinstance(gate, str):
        return data
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    tiers_data = tiers.load_tiers(root) if tiers_data is None else tiers_data
    overrides = tiers.read_role_overrides(root) if overrides is None else overrides
    new_text = tiers.skill_copy_text(text, parts[2], actlib.normalize_tool(gate), tiers_data, overrides)
    return data if new_text == text else new_text.encode("utf-8")


CLAUDE_AGENTS_DIR = ".claude/agents"
COPILOT_AGENTS_DIR = ".github/agents"


def bridge_target_parts(dest_rel: str) -> tuple[str, str]:
    """(tool, name) of a role-bridge destination as agent_bridge_targets() keys it: `tool` is
    "copilot" for a file under .github/agents/ and "claude-code" for any other; `name` is the file
    name without its `.agent.md` (Copilot) or `.md` ending -- `Path.stem` alone would leave
    `.agent` on a Copilot file. For a "-high" variant's destination the name still ends in
    "-high"."""
    path = Path(dest_rel)
    if path.parent.as_posix() == COPILOT_AGENTS_DIR:
        name = path.name
        if name.endswith(tiers.COPILOT_AGENT_SUFFIX):
            name = name[: -len(tiers.COPILOT_AGENT_SUFFIX)]
        elif name.endswith(".md"):
            name = name[: -len(".md")]
        return "copilot", name
    return "claude-code", path.stem


def agent_bridge_targets(root: Path, tools: list[str], apply_cut: bool = True) -> dict[str, Path]:
    """Every role-bridge destination -> its .act/bridges/agents/ source, for the given tools.
    Enumerates .act/agents/<name>.md role files dynamically (README.md is documentation, not a
    role) and only includes a role once its bridge under .act/bridges/agents/ exists too — a role
    with no bridge yet has nothing written. "claude-code" gets `.claude/agents/<name>.md`,
    "copilot" `.github/agents/<name>.agent.md` (same roles, same source; a tool spelled
    "copilot-cli" counts); a tool without a bridge format is simply never a target. With both
    tools the one dict holds both folders.

    Unlike copy_targets(), the destination file is never replaced once written (see
    step_materialize below and update.py's step 6): init creates it once, update only adds bridges
    for roles new since the last run, and an existing bridge is the project's own from that point
    on — R-role-worker forbids `Agent`/`Task` in a role's own `tools` frontmatter, so the body
    below the frontmatter never needs to change after the fact. The one exception, handled by
    write_agent_bridge_file() below rather than here, is the `model`/`effort` frontmatter pair
    itself: re-derived from `.act/tiers.json`/`docs/ai/config.md` § Roles on every `update` and at
    every session start (see tiers.py's refresh_project_bridge_frontmatter()).

    A project's *own* role — a docs/ai/local/agents/<name>.md file with no .act/agents/<name>.md
    counterpart, e.g. one `act-load-settings` just wrote from an imported settings file — is a
    target here too, straight from that file: unlike a template role it has no separate rules file
    to reference, so the docs/ai/local/ file itself doubles as its own bridge source (already
    frontmatter + body, see write_agent_bridge_file()). A name that matches a template role instead
    is skipped and never read (additions to a template role go into the body of its bridge
    .claude/agents/<role>.md, and <role>-high.md) and is not a bridge source in its own right —
    and neither is a name matching a template role's generated "-high" variant (agent_bridge_variant_targets() below), reserved the
    same way and compared case-insensitively, so an own role can never alias what should be a
    template variant's bridge target.

    A template role the project's scope cuts (docs/ai/config.md § Scope; act_profile.py) gets no
    target — nor its "-high" variant — but its name stays reserved; `apply_cut=False` returns the
    full list."""
    agents_dir = root / ".act" / "agents"
    bridges_dir = root / ".act" / "bridges" / "agents"
    targets: dict[str, Path] = {}
    wanted = {actlib.normalize_tool(t) for t in tools}
    folders = [(folder, ending) for tool, folder, ending in (
        ("claude-code", CLAUDE_AGENTS_DIR, ".md"), ("copilot", COPILOT_AGENTS_DIR, tiers.COPILOT_AGENT_SUFFIX),
    ) if tool in wanted]
    if not folders:
        return targets
    cut_roles = act_profile.read_cut(root).roles if apply_cut else frozenset()
    template_role_names: set[str] = set()
    if agents_dir.is_dir():
        for role_path in sorted(agents_dir.glob("*.md")):
            if role_path.name.lower() == "readme.md":
                continue
            template_role_names.add(role_path.stem)
            if role_path.stem in cut_roles:
                continue
            bridge_src = bridges_dir / role_path.name
            if bridge_src.is_file():
                for folder, ending in folders:
                    targets[f"{folder}/{role_path.stem}{ending}"] = bridge_src

    # Case-insensitive, and reserved for a template role's generated "-high" variant name too
    # (agent_bridge_variant_targets() below writes ".claude/agents/<role>-high.md" for those, and
    # ".github/agents/<role>-high.agent.md" for Copilot) —
    # otherwise a docs/ai/local/agents/<role>-high.md would slip through as an "own role" here
    # and end up aliased onto what should be the template variant's bridge target instead
    # (confirmed 2026-09-22 in review).
    reserved_role_names = {name.lower() for name in template_role_names}
    reserved_role_names |= {f"{name}-high" for name in reserved_role_names}

    local_agents_dir = root / "docs" / "ai" / "local" / "agents"
    if local_agents_dir.is_dir():
        for role_path in sorted(local_agents_dir.glob("*.md")):
            if role_path.name.lower() == "readme.md":
                continue
            if role_path.stem.lower() in reserved_role_names:
                continue  # the role's docs/ai/local/ override, or a reserved "-high" name, not an own role's bridge source
            for folder, ending in folders:
                targets[f"{folder}/{role_path.stem}{ending}"] = role_path
    return targets


# Frontmatter key of a role bridge that only the scripts read: it says the role gets a "-high"
# variant and is never copied into a generated agent file (the tool would see an unknown field
# there).
HIGH_VARIANT_KEY = "high-variant"
# Frontmatter key of a role bridge that only the Copilot agent file reads: its value becomes that
# file's `description` (tiers.render_generated_copilot_bridge()); it is never copied into
# .claude/agents/, whose file keeps the bridge's plain `description`.
COPILOT_DESCRIPTION_KEY = tiers.COPILOT_DESCRIPTION_KEY
BRIDGE_ONLY_KEYS = (HIGH_VARIANT_KEY, COPILOT_DESCRIPTION_KEY)


def bridge_declares_high_variant(fields: dict[str, str]) -> bool:
    """Whether a role bridge's parsed frontmatter `fields` declare a "-high" variant
    (`high-variant: true`); absent or any other value means none."""
    return str(fields.get(HIGH_VARIANT_KEY, "")).strip().lower() == "true"


def bridge_wants_variant(root: Path, bridge_src: Path, fields: dict[str, str]) -> bool:
    """Whether the role whose bridge is `bridge_src` (parsed frontmatter `fields`) may get a "-high"
    variant on the declaration alone: a template role's bridge (under .act/bridges/agents/) must
    declare one; a project's own role (bridge source under docs/ai/local/agents/) is not subject
    to the declaration and keeps a variant whenever it has a `tier`."""
    if bridge_src.parent != root / ".act" / "bridges" / "agents":
        return True
    return bridge_declares_high_variant(fields)


def _without_bridge_only_keys(text: str, keep: tuple[str, ...] = ()) -> str:
    """`text` (a role bridge) with its script-only frontmatter lines (BRIDGE_ONLY_KEYS, except those
    in `keep`) removed, together with the indented continuation lines of such a key's value;
    everything else byte for byte."""
    match = re.match(r"---\r?\n(.*?\r?\n)---(?=\r?\n)", text, re.S)
    if not match:
        return text
    dropped = tuple(f"{key}:" for key in BRIDGE_ONLY_KEYS if key not in keep)
    kept: list[str] = []
    skipping = False
    for line in match.group(1).splitlines(keepends=True):
        if skipping and (line[:1] in (" ", "\t") or not line.strip()):
            continue
        skipping = line.startswith(dropped)
        if not skipping:
            kept.append(line)
    return text[:match.start(1)] + "".join(kept) + text[match.end(1):]


def agent_bridge_variant_targets(root: Path, tools: list[str], apply_cut: bool = True) -> dict[str, Path]:
    """Every applicable role's "-high" variant destination -> the same .act/bridges/agents/
    source agent_bridge_targets() uses for its base file — the runtime choice of "give this one
    assignment more reasoning" without ever writing a real model ID into an assignment
   . Only a role whose template bridge declares a
    `tier`/`reasoning` pair gets one (an older or hand-authored bridge with a fixed
    `model:` and no `tier:` already has nothing to bump); a template role's bridge must also declare
    `high-variant: true` in its frontmatter (bridge_wants_variant() below; a project's own role needs
    no declaration); skipped outright for `tier: expert` or a
    `reasoning` already at the top of the tool's reasoning scale — one step further does not exist there.
    Every base target has its variant under its own tool's folder and scale: `.claude/agents/<role>-high.md`
    and `.github/agents/<role>-high.agent.md`."""
    base_targets = agent_bridge_targets(root, tools, apply_cut)
    if not base_targets:
        return {}
    tiers_data = tiers.load_tiers(root)
    overrides = tiers.read_role_overrides(root)
    scales = {tool: (tiers.tool_table(tiers_data, tool) or {}).get("reasoning_scale") or []
              for tool in ("claude-code", "copilot")}
    targets: dict[str, Path] = {}
    cut_names = act_profile.read_cut(root).roles if apply_cut else frozenset()
    for dest_rel, bridge_src in base_targets.items():
        tool, role = bridge_target_parts(dest_rel)
        if f"{role}-high" in cut_names:
            continue  # the variant is excluded on its own (docs/ai/config.md § Scope)
        scale = scales[tool]
        tmpl_fields, _, _ = tiers.split_frontmatter(bridge_src.read_text(encoding="utf-8"))
        if "tier" not in tmpl_fields or not bridge_wants_variant(root, bridge_src, tmpl_fields):
            continue
        template_tier = tmpl_fields.get("tier", "")
        template_reasoning = tmpl_fields.get("reasoning", "")
        # the *effective* tier/reasoning (a project's own override wins, same as
        # effective_model_effort() would apply) decides whether a further bump makes sense — a
        # role overridden to reasoning "max" needs no "-high" file even if the template's own
        # default is lower, and a fixed-model override has no "tier" to be "expert" about.
        override = overrides.get(role, {})
        effective_tier = override.get("tier", template_tier)
        effective_reasoning = override.get("reasoning", template_reasoning)
        own_model = "copilot" if tool == "copilot" else "model"
        if own_model not in override and effective_tier == "expert":
            continue
        if scale and effective_reasoning == scale[-1]:
            continue
        if tool == "copilot":
            targets[f"{COPILOT_AGENTS_DIR}/{role}-high{tiers.COPILOT_AGENT_SUFFIX}"] = bridge_src
        else:
            targets[f"{CLAUDE_AGENTS_DIR}/{role}-high.md"] = bridge_src
    return targets


def _write_new_file(dest: Path, text: str) -> None:
    """Write a brand-new file with `\\n` line endings, regardless of platform default --
    see actlib.write_text_lf()."""
    actlib.write_text_lf(dest, text)


def write_agent_bridge_file(
    role: str, bridge_src: Path, dest: Path, plan: bool, root: Path,
    tiers_data: dict, overrides: dict[str, dict[str, Any]], variant: bool,
    notes: Optional[list[str]] = None,
) -> tuple[str, bool]:
    """Like _write_copy_file, but for a role bridge (base or "-high" variant): resolves the
    .act/bridges/agents/<role>.md template's `tier`/`reasoning` frontmatter into a concrete
    `model`/`effort` pair via tiers.py instead of copying bytes verbatim. A bridge that already
    carries a fixed `model:` (no `tier:` field — an older or hand-authored bridge) has
    nothing to resolve and is copied verbatim, same as before. A variant additionally gets its
    `name`/`description` reworded for the "-high" file and a `variant-of: <role>` frontmatter field
    -- the one thing that later tells tiers.py's refresh (and this module's own
    agent_bridge_variant_targets(), indirectly, via the destination already existing) that this
    particular "...-high.md" really is a template-generated bump, not a project's own role that
    merely happens to share the suffix. Never overwrites an existing project file, same contract as
    every other generated file here. A freshly created file always gets `\\n` line endings,
    regardless of platform -- see tiers.py's refresh, which instead preserves whatever a file
    already has once one exists. `notes`, if given, collects one message (deduplicated) whenever
    tiers.json/config.md leave `model`/`effort` unresolvable for a *reportable* reason (see
    resolve_tier()); the older-bridge/unresearched-tool cases stay silent, same as before.

    The format follows the destination: a file under .github/agents/ is a Copilot agent file
    (_write_copilot_agent_file(): `model`/`models`/`model-policy`/`reasoning-effort` from the tier
    list or the role's `Copilot` cell, mapped `tools`, `include-custom-instructions: true`); it is
    not written when `<name>.md` (no `.agent`) already stands next to it, since Copilot would see two
    agents with one ID. Returns (message, created)."""
    label = _relative_label(dest, root)
    if dest.is_file():
        return f"{label}: already present, left unchanged", False
    if bridge_target_parts(_relative_label(dest, root))[0] == "copilot":
        return _write_copilot_agent_file(role, bridge_src, dest, plan, root, tiers_data, overrides, variant, notes)
    if plan:
        return f"{label}: would create", False
    bridge_text = _without_bridge_only_keys(bridge_src.read_text(encoding="utf-8"))
    tmpl_fields, _, _ = tiers.split_frontmatter(bridge_text)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if "tier" not in tmpl_fields:
        _write_new_file(dest, bridge_text)
        return f"{label}: created", True
    template_tier = tmpl_fields.get("tier", "")
    template_reasoning = tmpl_fields.get("reasoning", "")
    model, effort, problem, eff_tier, eff_reasoning = tiers.effective_model_effort(
        root, role, template_tier, template_reasoning, tiers_data, overrides,
        tool="claude-code", bump_variant=variant,
    )
    if model is None:
        _write_new_file(dest, bridge_text)
        if problem and notes is not None:
            message = tiers.describe_unresolved_tier(role, "claude-code", eff_tier, eff_reasoning, problem)
            if message not in notes:
                notes.append(message)
        return f"{label}: created (tier/reasoning left unresolved)", True
    text = tiers.render_generated_bridge(bridge_text, model, effort)
    if variant:
        fields, body, order = tiers.split_frontmatter(text)
        if "name" in fields:
            fields["name"] = f"{role}-high"
        if "description" in fields:
            fields["description"] = f"Same as {role}, one reasoning step higher - use only when named explicitly."
        fields["variant-of"] = role
        if "variant-of" not in order:
            insert_at = order.index("name") + 1 if "name" in order else len(order)
            order = order[:insert_at] + ["variant-of"] + order[insert_at:]
        text = tiers.render_frontmatter(fields, order, body)
    _write_new_file(dest, text)
    return f"{label}: created", True


def _write_copilot_agent_file(
    role: str, bridge_src: Path, dest: Path, plan: bool, root: Path,
    tiers_data: dict, overrides: dict[str, dict[str, Any]], variant: bool,
    notes: Optional[list[str]] = None,
) -> tuple[str, bool]:
    """The Copilot branch of write_agent_bridge_file() (`dest` does not exist yet): the agent file
    under .github/agents/ from the role bridge via tiers.render_generated_copilot_bridge(). A bridge
    without `tier` (an older or own one) gets no model keys unless the role's `Copilot` cell names
    models. Nothing is written when `<name>.md` already stands there. `notes` collects what
    tiers.describe_unresolved_tier() says about a tier that does not resolve."""
    label = _relative_label(dest, root)
    other = dest.with_name(dest.name[: -len(tiers.COPILOT_AGENT_SUFFIX)] + ".md")
    if other.is_file():
        return f"{label}: already present as {other.name}, left unchanged", False
    if plan:
        return f"{label}: would create", False
    bridge_text = _without_bridge_only_keys(
        bridge_src.read_text(encoding="utf-8"), keep=(COPILOT_DESCRIPTION_KEY,)
    )
    tmpl_fields, _, _ = tiers.split_frontmatter(bridge_text)
    models, effort = [], None
    if "tier" in tmpl_fields or (overrides.get(role) or {}).get("copilot"):
        models, effort, problem, eff_tier, eff_reasoning = tiers.effective_copilot_models(
            root, role, tmpl_fields.get("tier", ""), tmpl_fields.get("reasoning", ""),
            tiers_data, overrides, variant,
        )
        if not models and problem and notes is not None:
            message = tiers.describe_unresolved_tier(role, "copilot", eff_tier, eff_reasoning, problem)
            if message not in notes:
                notes.append(message)
    text = tiers.render_generated_copilot_bridge(bridge_text, models, effort, role if variant else None)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _write_new_file(dest, text)
    return (f"{label}: created" if models or "tier" not in tmpl_fields
            else f"{label}: created (tier/reasoning left unresolved)"), True


def _copy_source_label(root: Path, src: Path) -> str:
    """Project-relative path for a copy's "source" field in .act-lock.json — usually under
    .act/ (e.g. ".act/skills/probe-skill/SKILL.md"), or under docs/ai/local/ when the project
    overrides that file (actlib.resolve(), see copy_targets() above)."""
    return src.relative_to(root).as_posix()


def _write_copy_file(
    src: Path, dest: Path, plan: bool, root: Optional[Path] = None, data: Optional[bytes] = None,
) -> tuple[str, bool]:
    """Like _write_text_file, but copies bytes verbatim (no token substitution — a skill or role
    bridge is authored complete under .act/ already) and never overwrites an existing project
    file. Used for skill copies and role bridges alike; `data`, if given, is written instead of
    `src`'s bytes (skill_copy_bytes()). Returns (message, created)."""
    label = _relative_label(dest, root)
    if dest.is_file():
        return f"{label}: already present, left unchanged", False
    if plan:
        return f"{label}: would create", False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(src.read_bytes() if data is None else data)
    return f"{label}: created", True


# ---------------------------------------------------------------------------
# Step 6 — materialize skeleton + selected bridges
# ---------------------------------------------------------------------------

def _config_tokens(cfg: ProjectConfig) -> dict[str, str]:
    return {
        "<name>": cfg["name"],
        "<owner>": cfg["owner"],
        "<language-chat>": cfg["language_chat"],
        "<language-docs>": cfg["language_docs"],
        "<stack>": cfg["stack"],
        "<lint-command>": cfg["lint_cmd"] or "(not set)",
        "<typecheck-command>": cfg["typecheck_cmd"] or "(not set)",
        "<test-command>": cfg["test_cmd"] or "(not set)",
        "<tool-list>": ", ".join(cfg["tools"]) or "(none)",
        "<mode>": cfg["mode"],
        # Used by .act/bridges/docs-readme.md's "Data as of" column — the day the index itself
        # (and the files it lists) was first written, not a live-updating value.
        "<today>": date.today().isoformat(),
        # .act/skeleton/config.md § Feedback's `feedback` row — defaults to "confirm" via
        # ProjectConfig["feedback_mode"] itself (_ask_feedback_mode's every return path).
        "<feedback-mode>": cfg["feedback_mode"],
        # .act/skeleton/config.md § Update's `update-channel` row. .get: a caller that builds the
        # dict itself (adopt) may predate the key.
        "<update-channel>": cfg.get("update_channel", _UPDATE_CHANNEL_DEFAULT),
        # .act/skeleton/config.md § Scope's `methods` row (rules.sync_method_imports reads it back).
        "<methods>": cfg.get("methods", METHODS_DEFAULT),
        # .act/skeleton/config.md § Scope's `profile` row; a caller that builds the dict itself (adopt) gets `full`.
        "<profile>": cfg.get("profile", act_profile.DEFAULT_PROFILE),
    }


def _relative_label(path: Path, root: Path | None = None) -> str:
    """Short, readable path for the step messages - absolute paths make them unreadable."""
    try:
        base = root if root is not None else Path.cwd()
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.as_posix()


def _write_text_file(
    src: Path, dest: Path, tokens: dict[str, str], plan: bool, root: Path | None = None,
    force: bool = False,
) -> tuple[str, bool]:
    """Never overwrites an existing project file. Returns (message, created). `force` is the one
    exception: a root CLAUDE.md/AGENTS.md whose template bootstrap marker `_bootstrap_entry_files`
    already verified and cleared (or, under `plan`, would clear) -- `dest.is_file()` is skipped so
    the message says "would create"/"created" instead of "already present" for it."""
    label = _relative_label(dest, root)
    if dest.is_file() and not force:
        return f"{label}: already present, left unchanged", False
    if plan:
        return f"{label}: would create", False
    text = src.read_text(encoding="utf-8")
    for token, value in tokens.items():
        text = text.replace(token, value)
    actlib.write_text_lf(dest, text)  # LF regardless of platform, matches .gitattributes
    return f"{label}: created", True


def _write_copilot_hooks_file(root: Path, plan: bool, tools: list[str]) -> tuple[str | None, bool]:
    """`.github/hooks/act.json` (actlib.COPILOT_HOOKS_FILE): the template's hooks for Copilot, made from
    .act/bridges/settings.hooks.json by actlib.copilot_hooks_text() -- the same text update.py renews and
    doctor.py compares against. Written only when `tools` has `copilot` and not `claude-code` (with both,
    Copilot would also read .claude/settings.json and run every hook twice), and not while that file still
    carries the template's hooks. Never overwrites an existing file. Returns (message, created); the message
    is None when `tools` does not call for the file."""
    if not actlib.copilot_hooks_wanted(tools):
        return None, False
    dest = root / actlib.COPILOT_HOOKS_FILE
    label = _relative_label(dest, root)
    if dest.is_file():
        return f"{label}: already present, left unchanged", False
    if actlib.claude_settings_carry_hooks(root):
        return f"{label}: {actlib.COPILOT_HOOKS_HELD_BACK}", False
    if plan:
        return f"{label}: would create", False
    try:
        text = actlib.copilot_hooks_text(root)
    except (OSError, ValueError) as exc:
        return f"{label}: not created, the hook source .act/bridges/{actlib.HOOKS_BRIDGE_NAME} is unusable ({exc})", False
    actlib.write_text_lf(dest, text)  # LF regardless of platform, like every generated file
    return f"{label}: created", True


def _merge_settings_hooks(
    src: Path, dest: Path, plan: bool, root: Path | None = None, pending_booking: dict | None = None,
) -> tuple[str, bool]:
    """Merges src's hook entries and top-level "env" keys into dest (see
    actlib.merge_settings_hooks / actlib.merge_settings_env): a hook entry the bridge already
    defines is replaced in place (a changed timeout/matcher/command never ends up as a second,
    duplicate entry), one the bridge no longer defines is removed, and anything the project added
    itself — hooks or env keys alike — is left untouched; an env key (e.g.
    CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR) is only ever added when missing, never
    overwritten; the bridge's permissions.allow entries are appended when missing, never removed or
    reordered (actlib.merge_settings_permissions). Idempotent — a second run against its own output reports no change and leaves the
    file byte-for-byte identical. The `artifacts` entry's lock booking is written right after
    settings.json, or -- with a `pending_booking` dict -- left in it under "booking" for the caller."""
    if plan and not src.is_file():
        # --target --plan against a not-yet-created directory: .act/ was never copied, so there
        # is nothing to read from yet — report the intent without touching the filesystem.
        return f"{_relative_label(dest, root)}: would create/merge hook entries", False
    bridge_data = json.loads(src.read_text(encoding="utf-8"))
    if dest.is_file():
        try:
            current = json.loads(dest.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return f"{_relative_label(dest, root)}: not valid JSON, left unchanged", False
    else:
        current = {}
    if not actlib.is_valid_hooks_container(current):
        # hooks: null, settings.json itself not an object, an entry that isn't one, ... -- never
        # attempted, never a traceback; --catch-up must not fail permanently on this (found in review
        # finding 6).
        return f"{_relative_label(dest, root)}: not a valid hooks structure, left unchanged", False
    new_current, changed_events = actlib.merge_settings_hooks(current, bridge_data)
    env_before = new_current.get("env") if isinstance(new_current.get("env"), dict) else {}
    new_current, env_changed = actlib.merge_settings_env(new_current, bridge_data)
    env_added = sorted(set(new_current["env"]) - set(env_before)) if env_changed else []
    new_current, perms_added = actlib.merge_settings_permissions(new_current, bridge_data)
    # `artifacts` (config.md): only against a real project root -- update.py's reference rendering
    # passes none, and a plan books nothing.
    artifact_changed, artifact_notes, booking = False, [], None
    if root is not None:
        new_current, artifact_changed, artifact_notes, booking = actlib.merge_settings_artifact(
            root, new_current, actlib.artifacts_mode(actlib.read_config(root)), plan=plan)
    note_text = "".join(f"; {note.removeprefix('[act] note: ')}" for note in artifact_notes)

    def book() -> None:
        # after settings.json is written (or needs no write); `pending_booking` (init's step 6) holds
        # it back for the lock write step 9 makes anyway, so an aborted run leaves no partial lock
        if plan or booking is None:
            return
        if pending_booking is not None:
            pending_booking["booking"] = booking
        elif root is not None:
            actlib.write_settings_booking(root, booking)

    if not changed_events and not env_changed and not perms_added and not artifact_changed:
        book()
        return f"{_relative_label(dest, root)}: hook entries already up to date, left unchanged{note_text}", False
    parts = []
    if changed_events:
        parts.append(f"hook entries for {', '.join(changed_events)}")
    if env_changed:
        parts.append(f"env ({', '.join(env_added)})")
    if perms_added:
        parts.append(f"permissions.allow ({', '.join(perms_added)})")
    if artifact_changed:
        parts.append(actlib.ARTIFACT_SETTING)
    if plan:
        return f"{_relative_label(dest, root)}: would add/update {', '.join(parts)}{note_text}", False
    dest.parent.mkdir(parents=True, exist_ok=True)
    actlib.write_text_lf(dest, json.dumps(new_current, indent=2, ensure_ascii=False) + "\n")
    book()
    return f"{_relative_label(dest, root)}: added/updated {', '.join(parts)}{note_text}", True


# ---------------------------------------------------------------------------
# Step 6 helper -- Weg C: carry over a source project's own deviations (concept
# decided 2026-09-20.
# `--target <dir>` run from a checkout that is itself an already set-up project (its own
# docs/ai/config.md exists) carries that project's own rule/coding-rule deviations plus its whole
# docs/ai/local/ tree into the freshly materialized target -- of the `use:` set selection (coding_rules.md) only the
# sets switched off with a reason, never work state (docs/ai/inbox/, docs/ai/work/, docs/project/ beyond the two
# named sections). What does not fit (a group id the target has no match for) is named in the
# inbox, never silently dropped. `--no-local` opts out.
# ---------------------------------------------------------------------------

CARRY_CATEGORIES = ("skills", "rules", "exceptions", "overrides", "topics", "agents", "packages")
# What each category takes along from the source project:
#   skills      own skills: docs/ai/local/skills/<name>/ where .act/skills/<name> does not exist
#   rules       the "## Own rules" section of docs/ai/local/rules.md and docs/project/coding_rules.md
#   exceptions  rule groups switched off (checkbox unchecked) in those two files, with their reason
#   overrides   the "## Overrides" `replaces` lines of those two files, and every other file under
#               docs/ai/local/ (rule, script and checklist overrides or own ones, and an override of
#               a template skill) except own skills, rules/topics/ and agents/
#   topics      docs/ai/local/rules/topics/ (own topic rules and overrides of template topics)
#   agents      everything under docs/ai/local/agents/ (own roles; a file named like a template role is
#               skipped, never read) and the source's own lines in its role bridges (.claude/agents/<role>.md and <role>-high.md: the
#               body after the bridge line), appended to the same bridge of the new project
#   packages    the source's active packages, carried RESTING (step_packages, after the lock is written): the folder
#               under .act-local/packages/<id>/ (when intact there) and the zip `<id>-<version>.zip` with its `.sig`
#               (when the source has them), never a lock entry, check rows, rules.md blocks or copies; the target's
#               session start names each with `/act-packages add <id>`. Neither folder nor zip: a note names the fetch
# The names follow `settings_export.py` where they fit (skills, topics, agents); its scripts/checklists
# fall under "overrides" here, its rules/coding areas split into "rules" and "exceptions".


def parse_carry(value: Optional[str], no_local: bool = False) -> frozenset[str]:
    """The categories a `--target` run takes over from the source project: `--carry` as a comma list
    (`all` = every category, `none` = nothing; default all), `--no-local` is the same as `none`.
    ValueError names the unknown category."""
    if no_local:
        return frozenset()
    if value is None:
        return frozenset(CARRY_CATEGORIES)
    names = [part.strip().lower() for part in value.split(",") if part.strip()]
    if not names:
        raise ValueError("--carry needs at least one category (or all, or none)")
    chosen: set[str] = set()
    for name in names:
        if name == "all":
            chosen.update(CARRY_CATEGORIES)
        elif name == "none":
            pass
        elif name in CARRY_CATEGORIES:
            chosen.add(name)
        else:
            raise ValueError(f"--carry: unknown category {name!r}; known: {', '.join(CARRY_CATEGORIES)}, all, none")
    return frozenset(chosen)


def _as_carry(carry: "frozenset[str] | bool") -> frozenset[str]:
    """A plain True/False (the former `take_local` flag) means every category / none."""
    if isinstance(carry, bool):
        return frozenset(CARRY_CATEGORIES) if carry else frozenset()
    return carry


def _local_file_category(source_root: Path, rel_to_local: Path) -> str:
    """The carry category of one file under the source's docs/ai/local/ (see CARRY_CATEGORIES). The source's
    rule file directly there is no override: its content goes through _carry_over_area, so the file itself
    gets a category no `carry` ever holds."""
    parts = rel_to_local.parts
    if parts == (Path(actlib.RULES_FILE).name,):
        return "rule-file"
    if parts and parts[0] == "skills":
        if len(parts) > 2 and (source_root / ".act" / "skills" / parts[1]).is_dir():
            return "overrides"  # an override of a template skill, not an own skill
        return "skills"
    if len(parts) > 2 and parts[0] == "rules" and parts[1] == "topics":
        return "topics"
    if parts and parts[0] == "agents":
        return "agents"
    return "overrides"


def own_root_refusal(target: Path, own_root: Path) -> Optional[str]:
    """Why `target` may not be set up or adopted: it is `own_root` (the project or checkout this
    script runs from) or a folder inside it. Real paths are compared, so a symlink or junction that
    leads there counts, and on Windows (and any case-insensitive file system) case does not matter.
    None when the target lies elsewhere."""
    real_target = os.path.normcase(os.path.realpath(target))
    real_root = os.path.normcase(os.path.realpath(own_root))
    inside = False
    try:
        inside = os.path.commonpath([real_target, real_root]) == real_root
    except ValueError:
        pass  # different drives
    if not inside:
        # a case-insensitive file system that normcase does not know (macOS): the nearest existing folder decides
        probe = Path(real_target)
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        while True:
            try:
                if os.path.samefile(probe, real_root):
                    inside = True
                    break
            except OSError:
                break
            if probe == probe.parent:
                break
            probe = probe.parent
    if not inside:
        return None
    where = "the project root" if real_target == real_root else "inside the project"
    return (f"target {target} (real path {os.path.realpath(target)}) is {where} {own_root} -- a project cannot "
            f"be set up or adopted into itself; choose a folder outside {own_root}")


def _configured_project_root(path: Path) -> bool:
    """Whether `path` is itself an already set-up project (not a plain template clone) -- same
    signal `_ask_feedback_mode` already uses for "has this project made its own choice yet"."""
    return (path / "docs" / "ai" / "config.md").is_file()


def _insert_after_mark(text: str, mark_name: str, new_lines: list[str]) -> tuple[str, bool]:
    """Insert `new_lines` right after the `<!-- act:<mark_name> -->` line in `text`. (text, False)
    unchanged if the mark is not present at all (a template version with a different section
    layout -- nothing to insert into)."""
    marker = f"<!-- act:{mark_name} -->"
    idx = text.find(marker)
    if idx == -1:
        return text, False
    insert_at = idx + len(marker)
    return text[:insert_at] + "\n\n" + "\n".join(new_lines) + text[insert_at:], True


def _carry_over_area(root: Path, source_root: Path, area: "rules.Area", plan: bool,
                      dest_was_preexisting: bool, notes: list[str],
                      carry: frozenset[str] = frozenset(CARRY_CATEGORIES)) -> Optional[str]:
    """One area (docs/ai/local/rules.md or docs/project/coding_rules.md): copy the source project's
    switched-off groups (with their reason) and its '## Overrides'/'## Own rules' sections into
    the target's freshly materialized file of the same area -- only for a group id the target file
    already carries a checkbox line for; of the `use:` selection only a set switched off with a
    reason is carried (switched off in the target, with that reason). Never overwrites a target file that already has
    overrides/own rules of its own, and never touches one at all if it pre-dates this run
    (`dest_was_preexisting`): docking `--target` onto an already set-up project whose file
    just has no '## Overrides'/'## Own rules' section yet still means a person made those checkbox
    choices on purpose -- only a file this run itself materialized from the skeleton is fair game.
    `carry` limits it to the categories asked for: exceptions (switched-off groups), overrides
    (`replaces` lines), rules (`## Own rules`)."""
    if not carry & {"exceptions", "overrides", "rules"}:
        return None
    # A source project on the old layout still has its rule file at docs/ai/rules.md; the new place wins.
    source_rel = area.project_file
    if (area.name == "core" and not (source_root / source_rel).is_file()
            and (source_root / actlib.LEGACY_RULES_FILE).is_file()):
        source_rel = actlib.LEGACY_RULES_FILE
    source_path = source_root / source_rel
    dest_path = root / area.project_file
    if not source_path.is_file() or not dest_path.is_file():
        return None
    if dest_was_preexisting:
        return None
    # Like docs/ai/local/: the source's file as last committed (HEAD), never its working tree --
    # an edit not committed there is named, not taken along.
    head_bytes = _git_head_blob_bytes(source_root, source_rel)
    if head_bytes is None:
        notes.append(
            f"{source_rel} of the source project is not committed there (no HEAD version) -- "
            "its rule choices were not carried over; commit it in the source project and copy them by hand."
        )
        return None
    if _git_differs_from_head(source_root, source_rel):
        notes.append(
            f"{source_rel} of the source project has uncommitted edit(s) -- carried over as last "
            "committed there (HEAD), the working-tree edits were not taken along; commit them in the "
            "source project and copy them by hand."
        )
    # the target project's own scratch folder: this run is about to write into it anyway
    with actlib.scratch_dir("carry-over", root) as tmp_dir:
        head_copy = tmp_dir / source_path.name
        head_copy.write_bytes(head_bytes)
        source_project = rules.parse_project_file(head_copy, area)
    # Every unchecked set line with a reason is carried; one without a reason is a stack default (the sets the
    # stack does not need start unchecked) and is not -- the same rule as for a group.
    source_sets_off = {
        pset.path: pset.reason for pset in source_project.sets if not pset.enabled and pset.reason
    } if "exceptions" in carry and area.name == "coding" else {}
    has_deviation = (
        bool(source_sets_off) or
        ("overrides" in carry and source_project.overrides) or ("rules" in carry and source_project.own_rules)
        or ("exceptions" in carry and any(
            not group.enabled for pset in source_project.sets for group in pset.groups.values()))
    )
    if not has_deviation:
        return None

    target_project = rules.parse_project_file(dest_path, area)
    if target_project.overrides or target_project.own_rules:
        return (f"{area.name}: {_relative_label(dest_path, root)} already has its own overrides/"
                "own rules, left unchanged")

    source_group_state = {
        gid: group for pset in source_project.sets for gid, group in pset.groups.items()
    }
    target_group_ids = {gid for pset in target_project.sets for gid in pset.groups}

    lines = dest_path.read_text(encoding="utf-8").splitlines()
    toggled: list[str] = []
    for pset in target_project.sets:
        for gid, group in pset.groups.items():
            source_group = source_group_state.get(gid)
            if "exceptions" not in carry or source_group is None or source_group.enabled:
                continue
            idx = group.line - 1
            lines[idx] = re.sub(r"\[[xX]\]", "[ ]", lines[idx], count=1)
            if source_group.reason and "—" not in lines[idx]:
                lines[idx] = lines[idx].rstrip() + f" — {source_group.reason}"
            toggled.append(gid)

    sets_toggled: list[str] = []
    sets_missing: list[str] = []
    target_sets = {pset.path: pset for pset in target_project.sets}
    for set_path, reason in sorted(source_sets_off.items()):
        tset = target_sets.get(set_path)
        if tset is None:
            sets_missing.append(set_path)
            continue
        idx = tset.line - 1
        if not tset.enabled:  # off in the target already: only the reason is carried
            if rules.RE_USE.match(lines[idx].split("]", 1)[1].strip()).group("reason") is None:
                lines[idx] = lines[idx].rstrip() + f" — {reason}"
            continue
        lines[idx] = rules.coding_set_line(re.sub(r"\[[xX]\]", "[ ]", lines[idx], count=1))  # bare path, no import
        if rules.RE_USE.match(lines[idx].split("]", 1)[1].strip()).group("reason") is None:
            lines[idx] = lines[idx].rstrip() + f" — {reason}"
        sets_toggled.append(set_path)

    missing = sorted(gid for gid in source_group_state if gid not in target_group_ids) if "exceptions" in carry else []

    override_lines = [f"- replaces `{o.id}`: {o.text}" for o in source_project.overrides] if "overrides" in carry else []
    own_rule_lines = [
        (f"- `{r.id}`: {r.text}" if r.id else f"- {r.text}") for r in source_project.own_rules
    ] if "rules" in carry else []

    text = "\n".join(lines) + "\n"
    inserted: list[str] = []
    if override_lines:
        text, ok = _insert_after_mark(text, "overrides", override_lines)
        if ok:
            inserted.append(f"{len(override_lines)} override(s)")
    if own_rule_lines:
        text, ok = _insert_after_mark(text, "own-rules", own_rule_lines)
        if ok:
            inserted.append(f"{len(own_rule_lines)} own rule(s)")

    parts: list[str] = []
    if toggled:
        parts.append(f"{len(toggled)} group(s) switched off ({', '.join(sorted(toggled))})")
    if sets_toggled:
        parts.append(f"{len(sets_toggled)} rule set(s) switched off ({', '.join(sets_toggled)})")
    if sets_missing:
        notes.append(
            f"Source project switched off rule set(s) {', '.join(sets_missing)} (with a reason); they could not be "
            f"carried over into {_relative_label(dest_path, root)} -- the target does not list them."
        )
        parts.append(f"{len(sets_missing)} set(s) skipped, see inbox")
    if inserted:
        parts.append(", ".join(inserted))
    if missing:
        notes.append(
            f"Source project deviation(s) for {', '.join(missing)} could not be carried over "
            f"into {_relative_label(dest_path, root)} -- the target has no matching group there."
        )
        parts.append(f"{len(missing)} id(s) skipped, see inbox")
    if not parts:
        return None
    if plan:
        return f"{area.name}: would carry over {', '.join(parts)}"
    actlib.write_text_lf(dest_path, text)
    return f"{area.name}: carried over {', '.join(parts)}"


_SECRET_LIKE_NAMES = re.compile(r"(?i)^\.env(\..*)?$")


def _git_tracked_files(repo_root: Path, subpath: str) -> Optional[list[str]]:
    """Repo-root-relative (posix) paths of files `repo_root`'s own git tracks under `subpath` --
    None if `repo_root` is not a git checkout (or the command fails), never an empty list mistaken
    for "not a repo". Untracked and gitignored files never show up here at all -- the
    caller does not need to special-case them separately."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-z", "--", subpath],
            capture_output=True, check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    raw = result.stdout.decode("utf-8", errors="replace")
    return [p for p in raw.split("\0") if p]


def _git_head_blobs(repo_root: Path, subpath: str) -> Optional[dict[str, str]]:
    """`repo_root`-relative (posix) path -> mode ("100644"/"100755" a file, "120000" a symlink) of
    every blob under `subpath` in `repo_root`'s HEAD commit -- None if there is no HEAD to read
    (a repository without commits) or the command fails. Submodule entries (type "commit") are
    left out: nothing to copy there. `-z`: paths raw, never quoted."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "ls-tree", "-r", "-z", "HEAD", "--", subpath],
            capture_output=True, check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    blobs: dict[str, str] = {}
    for record in result.stdout.decode("utf-8", errors="replace").split("\0"):
        meta, _tab, path = record.partition("\t")
        fields = meta.split()
        if len(fields) >= 3 and fields[1] == "blob" and path:
            blobs[path] = fields[0]
    return blobs


def _git_differs_from_head(repo_root: Path, subpath: str) -> set[str]:
    """Tracked files under `subpath` whose index or working tree differs from HEAD -- a staged or
    unstaged edit, a file added but not committed, a local delete -- relative to `repo_root` (posix;
    `--relative`, so also right when `repo_root` is a subfolder of its git repository).
    Empty when there is no HEAD or the command fails (nothing could be copied from HEAD then
    either, and the caller reports that on its own)."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--relative", "HEAD", "--name-only", "-z", "--", subpath],
            capture_output=True, check=False,
        )
    except OSError:
        return set()
    if result.returncode != 0:
        return set()
    return {p for p in result.stdout.decode("utf-8", errors="replace").split("\0") if p}


def _git_head_blob_bytes(repo_root: Path, rel: str) -> Optional[bytes]:
    """Content of `rel` exactly as HEAD has it, raw bytes -- `git cat-file blob` applies neither
    eol conversion nor a textconv filter, so binary content survives -- None if unreadable."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "cat-file", "blob", f"HEAD:./{rel}"],  # `./`: relative to repo_root, also a subfolder of its repo
            capture_output=True, check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def _carry_over_local_dir(
    root: Path, source_root: Path, plan: bool, notes: list[str],
    carry: frozenset[str] = frozenset(CARRY_CATEGORIES),
) -> tuple[Optional[str], list[Path]]:
    """Copy of the source project's docs/ai/local/ (its own rule/skill/agent/script/checklist
    overrides) into the target. Git-tracked files only: an
    untracked or gitignored file under the source's docs/ai/local/ (a machine-local note, a
    stray `.env`) is data the source project itself chose to keep out of its own history and
    never leaves it through this copy either. Content comes from the source's HEAD commit, never
    from its working tree (a review finding): a tracked file the source is still
    editing -- an unstaged or staged edit, a file added but never committed -- has not been
    decided for its own history yet, so it does not leave the project through this copy either
    (the line already drawn for which files count, applied to content); the copy then equals what a fresh clone
    of the source at HEAD would hold, the one state the source can name later. Whatever differs
    is named in the inbox instead of silently taken along or silently dropped. A committed file
    is still skipped, and named in the inbox, if it is a symlink (the link target could point
    anywhere) or its name looks like a secret (`.env`, `.env.*`). Never overwrites a file the
    target already has. Returns (summary, list of dest paths actually copied -- for the caller's
    commit pathspec, never a whole-directory add that would sweep in the target's own untracked
    files too)."""
    source_dir = source_root / "docs" / "ai" / "local"
    if not source_dir.is_dir():
        return None, []
    tracked = _git_tracked_files(source_root, "docs/ai/local")
    if tracked is None:
        notes.append(
            f"docs/ai/local of the source project ({source_root}) is not tracked by git there -- "
            "nothing was copied from it; review it by hand."
        )
        return "docs/ai/local: source not tracked by git, skipped", []
    def wanted(path_in_repo: str) -> bool:
        return _local_file_category(source_root, Path(path_in_repo).relative_to("docs/ai/local")) in carry

    tracked = [p for p in tracked if wanted(p)]  # only the categories asked for (CARRY_CATEGORIES)
    tracked_set = set(tracked)
    # Named separately from `skipped_unsafe` below -- these were never even a candidate (git
    # itself never offered them), so "not copied" is expected, but still worth naming: the source
    # project might not realize a file it meant to share sits outside its own git tracking.
    untracked = sorted(
        p.relative_to(source_root).as_posix()
        for p in source_dir.rglob("*")
        if (p.is_file() or p.is_symlink()) and "__pycache__" not in p.parts
        and p.relative_to(source_root).as_posix() not in tracked_set
        and wanted(p.relative_to(source_root).as_posix())
    )
    committed = _git_head_blobs(source_root, "docs/ai/local")
    differing = _git_differs_from_head(source_root, "docs/ai/local") if committed is not None else set()

    dest_dir = root / "docs" / "ai" / "local"
    created = 0
    skipped_existing = 0
    skipped_unsafe: list[str] = []
    not_committed: list[str] = []
    uncommitted_edits: list[str] = []
    unreadable: list[str] = []
    copied: list[Path] = []
    for rel in sorted(tracked):
        src = source_root / rel
        rel_to_local = Path(rel).relative_to("docs/ai/local")
        mode = committed.get(rel) if committed is not None else None
        if mode is None:
            not_committed.append(rel)  # in the index only (staged, never committed), or no HEAD at all
            continue
        # Symlink by HEAD's own mode *or* by the working tree (a checkout without symlink support
        # materializes a 120000 entry as a plain file, an owner may have swapped a file for a link
        # locally) -- either way it is not copied.
        if mode == "120000" or src.is_symlink() or _SECRET_LIKE_NAMES.match(Path(rel).name):
            skipped_unsafe.append(rel)
            continue
        dest = dest_dir / rel_to_local
        if dest.is_file():
            skipped_existing += 1
            continue
        if not plan:
            content = _git_head_blob_bytes(source_root, rel)
            if content is None:
                unreadable.append(rel)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        created += 1
        copied.append(dest)
        if rel in differing:
            uncommitted_edits.append(rel)
    if not (created or skipped_existing or skipped_unsafe or untracked or not_committed or unreadable):
        return None, []
    summary = f"docs/ai/local: {'would copy' if plan else 'copied'} {created} file(s) as committed in the source (HEAD)"
    if skipped_existing:
        summary += f", {skipped_existing} already present"
    if skipped_unsafe:
        summary += f", {len(skipped_unsafe)} skipped (symlink or secret-like name)"
        notes.append(
            "docs/ai/local of the source project had file(s) not copied (symlink or secret-like "
            f"name): {', '.join(skipped_unsafe)} -- review and copy them by hand if they are "
            "actually needed."
        )
    if uncommitted_edits:
        summary += f", {len(uncommitted_edits)} with uncommitted edit(s) in the source (HEAD version taken)"
        notes.append(
            "docs/ai/local of the source project has uncommitted edit(s) to tracked file(s) -- copied "
            f"as last committed there (HEAD), the working-tree edits were not taken along: "
            f"{', '.join(uncommitted_edits)} -- commit them in the source project and copy them by "
            "hand if they are meant to be shared."
        )
    if not_committed:
        summary += f", {len(not_committed)} tracked but never committed, skipped"
        notes.append(
            "docs/ai/local of the source project has tracked file(s) without a committed version "
            f"(staged only, or a repository without commits) -- not copied: {', '.join(not_committed)} "
            "-- commit them in the source project first, then copy them by hand if they are meant "
            "to be shared."
        )
    if unreadable:
        summary += f", {len(unreadable)} could not be read from HEAD"
        notes.append(
            "docs/ai/local of the source project: file(s) could not be read from its HEAD commit "
            f"(`git cat-file blob` failed), not copied: {', '.join(unreadable)} -- review by hand."
        )
    if untracked:
        summary += f", {len(untracked)} untracked/gitignored file(s) skipped"
        notes.append(
            "docs/ai/local of the source project had untracked/gitignored file(s), not copied "
            f"(never file content, only the path -- R-safe-no-secret-log): {', '.join(untracked)} "
            "-- review and copy them by hand (add to git first) if they are actually meant to be shared."
        )
    return summary, (copied if not plan else [])


def _bridge_split(text: str, role: str) -> Optional[list[str]]:
    """The lines of a role bridge after its bridge line (`Apply the rules from `.act/agents/<role>.md`
    before the ones below.`), without leading and trailing blank lines; None if there is no bridge line."""
    marker = f"Apply the rules from `.act/agents/{role}.md` before the ones below."
    lines = text.replace("\r\n", "\n").split("\n")
    for index, line in enumerate(lines):
        if line.strip() == marker:
            rest = lines[index + 1:]
            while rest and not rest[0].strip():
                rest.pop(0)
            while rest and not rest[-1].strip():
                rest.pop()
            return rest
    return None


def _carry_role_bridges(root: Path, source_root: Path, plan: bool) -> tuple[Optional[str], list[Path]]:
    """The source project's own lines in its role bridges, carried to the end of the same bridge of the
    new project. For each template role, `.claude/agents/<role>.md` and `<role>-high.md` of the source,
    and the Copilot files `.github/agents/<role>.agent.md` and `<role>-high.agent.md`
    (as committed, like docs/ai/local/): its body after the bridge line, minus the template's own body
    text after that line if the source still starts with it. Frontmatter is never copied. A target
    bridge that does not exist is skipped; a source bridge without the bridge line is named and
    nothing is copied for it. Returns (summary part, target files written)."""
    bridges_dir = root / ".act" / "bridges" / "agents"
    agents_dir = root / ".act" / "agents"
    if not agents_dir.is_dir():
        return None, []
    carried: list[str] = []
    no_line: list[str] = []
    paths: list[Path] = []
    for role_path in sorted(agents_dir.glob("*.md")):
        role = role_path.stem
        if role.lower() == "readme":
            continue
        template_file = bridges_dir / role_path.name
        template_rest: list[str] = []
        if template_file.is_file():
            template_rest = _bridge_split(template_file.read_text(encoding="utf-8"), role) or []
        candidates = [(f"{CLAUDE_AGENTS_DIR}/{name}", name) for name in (f"{role}.md", f"{role}-high.md")]
        candidates += [(f"{COPILOT_AGENTS_DIR}/{name}", name) for name in (
            f"{role}{tiers.COPILOT_AGENT_SUFFIX}", f"{role}-high{tiers.COPILOT_AGENT_SUFFIX}")]
        for rel, name in candidates:
            dest = root / rel
            if not plan and not dest.is_file():
                continue
            blob = _git_head_blob_bytes(source_root, rel)
            if blob is None:
                continue
            rest = _bridge_split(blob.decode("utf-8", errors="replace"), role)
            if rest is None:
                no_line.append(name)
                continue
            if template_rest and rest[:len(template_rest)] == template_rest:
                rest = rest[len(template_rest):]
                while rest and not rest[0].strip():
                    rest.pop(0)
            if not rest:
                continue
            if not plan:
                current = dest.read_bytes().decode("utf-8")
                if current.replace("\r\n", "\n").rstrip("\n").endswith("\n".join(rest)):
                    continue
                eol = "\r\n" if "\r\n" in current else "\n"
                dest.write_bytes((current.rstrip("\r\n") + eol * 2 + eol.join(rest) + eol).encode("utf-8"))
                paths.append(dest)
            carried.append(name)
    parts: list[str] = []
    if carried:
        parts.append(f"agent bridges: {'would carry' if plan else 'carried'} own lines into {len(carried)} "
                     f"bridge(s) ({', '.join(carried)})")
    if no_line:
        parts.append(f"agent bridges without the bridge line, nothing copied: {', '.join(no_line)}")
    return ("; ".join(parts) if parts else None), paths


def step_source_project(
    root: Path, plan: bool, source_checkout: Path, carry: frozenset[str],
    dest_was_preexisting: dict[str, bool], notes: list[str],
) -> tuple[Optional[str], list[Path]]:
    """Weg C entry point, called only in `--target` mode (see main()). `source_checkout` is the
    checkout init.py is running from (source_act.parent) -- the project whose own deviations get
    carried over, if it has any of its own to begin with. `dest_was_preexisting` says, per
    `area.project_file`, whether the target already had that file before this run materialized it
    -- passed straight through to `_carry_over_area`. Returns the summary plus the list
    of `docs/ai/local/` dest paths this run actually copied (for the caller's commit
    pathspec, never the whole directory)."""
    carry = _as_carry(carry)
    if not carry:
        return "source project: --no-local / --carry none -- skipped", []
    if not _configured_project_root(source_checkout):
        return None, []
    summaries: list[str] = []
    for area in (rules.AREAS["core"], rules.AREAS["coding"]):
        summary = _carry_over_area(
            root, source_checkout, area, plan, dest_was_preexisting.get(area.project_file, False), notes, carry,
        )
        if summary:
            summaries.append(summary)
    local_summary, copied = _carry_over_local_dir(root, source_checkout, plan, notes, carry)
    if local_summary:
        summaries.append(local_summary)
    if "agents" in carry:
        bridge_summary, bridge_paths = _carry_role_bridges(root, source_checkout, plan)
        if bridge_summary:
            summaries.append(bridge_summary)
        copied = [*copied, *bridge_paths]
    if not summaries:
        return "source project: nothing to take over", []
    return "source project: " + "; ".join(summaries), copied


# ---------------------------------------------------------------------------
# Step 6 helper -- Owner profile (presets from the owner's profile). Read only as an
# init source, never as a runtime load path (settings_export.py's own docstring). Genuinely one
# profile file: settings_export.profile_dir()/"settings.md" -- imported via settings_load.py's own
# analyze()/apply machinery rather than a second read of the settings-file format. Runs after
# step_source_project so precedence falls out of the file state it compares against: a group/id
# the source project already carried over is no longer "new" by the time this runs, so the profile
# only ever fills a genuine gap, never overrides a Weg C decision.
# ---------------------------------------------------------------------------

def _profile_display_path() -> str:
    """Platform-generic form of the owner profile's location for text that ends up committed
    -- the real, absolute path (with the OS user name in it under Windows) is fine to
    print to the terminal, never to write into a file that lands in the project's own history."""
    if sys.platform == "win32":
        return r"%APPDATA%\act\settings.md"
    return "~/.config/act/settings.md"


def _profile_entry_lines(result) -> list[str]:
    """Compact 'id + kind' summary of what an owner profile would apply -- no rule/file text, just
    enough to identify each entry (the todo names the entries, not just that some exist)."""
    lines = [f"[{r.entry.area}] {r.entry.symbol} `{r.entry.id}`"
             for r in result.resolutions if r.action == "apply"]
    lines.extend(f"[{item['area']}] {item['dest']} (new file)"
                 for item in result.file_plan if item["status"] == "new")
    return lines


def step_owner_profile(
    root: Path, plan: bool, interactive: bool, take_profile: bool, auto_apply: bool,
    notes: list[str],
) -> tuple[str, list[Path]]:
    """`auto_apply` (`--profile`, the "catch up" path) shows the same entry list an
    interactive run would, but applies it right away without asking -- for a deliberate, explicit
    re-run of `init.py` on an already set-up project, not for a run that merely happens to be
    interactive."""
    import settings_export
    import settings_load

    if not take_profile:
        return "owner profile: --no-profile -- skipped", []

    profile_path = settings_export.profile_dir() / "settings.md"
    if not profile_path.is_file():
        return "owner profile: none found", []
    try:
        source = settings_load.load_source(profile_path)
    except (OSError, ValueError, KeyError) as exc:
        notes.append(f"Owner profile at {_profile_display_path()} could not be read ({exc}) -- review it by hand.")
        return f"owner profile: {profile_path} -- could not be read, see inbox", []

    result = settings_load.analyze(root, [source])
    settings_load.plan_files(root, [source], result)
    settings_load.plan_units(root, [source], result)
    settings_load.mark_unreviewed_without_judgments(result)
    entry_lines = _profile_entry_lines(result)
    display_path = _profile_display_path()

    # An entry that needs a verdict (settings_load marks it "skip" plus a finding) is not in
    # entry_lines, but must still reach the inbox rather than vanish.
    if not entry_lines and not result.findings:
        return "owner profile: found, nothing new to add", []

    if not auto_apply and not interactive:
        review_note = (f"\n  plus {len(result.findings)} entr(ies) that need review before they could apply"
                       if result.findings else "")
        notes.append(
            f"An owner profile is available at {display_path} but was not applied automatically "
            "(non-interactive run). Entries it would add:\n  " + ("\n  ".join(entry_lines) or "(none directly)")
            + review_note +
            "\nReview it and, if it fits, apply it: `python .act/scripts/init.py --profile` run "
            "inside this project (no `--target`: in a project that is already set up, init.py "
            "runs the owner-profile step alone and commits only what it wrote -- nothing else is "
            f"touched), or `python .act/scripts/settings_load.py plan {display_path}` then `apply` "
            "the same path."
        )
        return f"owner profile: found at {display_path} -> non-interactive, left for the inbox", []

    if entry_lines:
        print(f"Owner profile at {display_path} would add:")
        for line in entry_lines:
            print(f"  {line}")
        if not auto_apply:
            answer = _ask("Apply the owner profile above?", "n", True).strip().lower()
            if answer not in ("y", "yes", "j", "ja"):
                return "owner profile: found, declined", []
    if plan:
        return f"owner profile: would apply {display_path}", []

    rule_messages = settings_load.write_resolutions(root, result)
    file_messages = settings_load.write_files(root, result, True)
    bridge_messages = settings_load.write_unit_bridges(root, result)
    written_paths = [root / item["dest"] for item in result.file_plan if item.get("written")]
    written_paths.extend(_resolution_area_files(root, result))
    written_paths.extend(_owner_profile_bridge_paths(root, result))
    if result.findings:
        inbox_path, _is_new = settings_load.write_inbox(root, result.findings, result.setup_required, [source])
        if inbox_path is not None:
            written_paths.append(inbox_path)
    applied = sum(1 for _message, ok in rule_messages if ok) + len(file_messages) + len(bridge_messages)
    summary = f"owner profile: applied {applied} item(s) from {display_path}"
    if result.findings:
        summary += f", {len(result.findings)} finding(s) in the inbox"
    return summary, written_paths


def _owner_profile_bridge_paths(root: Path, result) -> list[Path]:
    """Re-derives the destination paths `settings_load.write_unit_bridges()` may just have written
    for a "new" agents/skills item, without duplicating its write logic or changing its return
    type (out of this assignment's write scope) -- checked by the file now existing, same
    "written, not just planned" test `write_unit_bridges()` itself already uses. Listing a path it
    did not actually touch after all costs nothing: the caller's commit pathspec skips anything
    that does not exist."""
    written_items = [item for item in result.file_plan
                      if item["area"] in ("agents", "skills") and item["status"] == "new"
                      and (root / item["dest"]).is_file()]
    if not written_items:
        return []
    tools = [t.strip().lower() for t in actlib.read_config().get("tools", "").split(",") if t.strip()]
    paths: list[Path] = []
    if "claude-code" in tools:
        for item in written_items:
            if item["area"] != "agents":
                continue
            dest = root / ".claude" / "agents" / f"{Path(item['path']).stem}.md"
            if dest.is_file():
                paths.append(dest)
    for item in written_items:
        if item["area"] != "skills":
            continue
        for dest_root, tool_gate in SKILL_TARGET_DIRS:
            if not _skill_target_active(tool_gate, tools):
                continue
            dest = root / dest_root / item["path"]
            if dest.is_file():
                paths.append(dest)
    return paths


def _resolution_area_files(root: Path, result) -> list[Path]:
    """The rule files (docs/ai/local/rules.md, docs/project/coding_rules.md) `settings_load.
    write_resolutions()` edits for the entries it applies -- for the caller's commit pathspec. In a
    full run those files are already among step 6's `touched_bridges`; a profile-only run
    (run_profile_only, `init.py --profile` in a set-up project) has no such list and would otherwise
    leave the very file the profile changed out of its own commit. Listing a file the write then
    did not change after all costs nothing: an unchanged path stages nothing."""
    import settings_load
    files: list[Path] = []
    for resolution in result.resolutions:
        if resolution.action != "apply":
            continue
        area_key = settings_load.SETTINGS_TO_RULES_AREA.get(resolution.entry.area)
        if area_key is None:
            continue
        path = root / settings_load.area_file(root, rules.AREAS[area_key])
        if path not in files:
            files.append(path)
    return files


def _folder_version(folder: Path) -> str:
    """The `version:` line of the package.md in a package folder (a plain file in a plain folder), `unknown` when it
    cannot be read."""
    try:
        path = folder / "package.md"
        if actlib.is_redirect(os.lstat(folder)) or actlib.is_redirect(os.lstat(path)):
            return "unknown"
        head = path.read_bytes()[:4000].decode("utf-8", errors="replace")
    except OSError:
        return "unknown"
    found = re.search(r"^version:[ \t]*(\S+)[ \t]*\r?$", head, re.MULTILINE)
    return found.group(1) if found else "unknown"


def _plain_source_file(path: Path) -> bool:
    """True for a plain file (no link, no reparse point) at `path`."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and not actlib.is_redirect(info)


def _carry_package(root: Path, source_root: Path, package_id: str, entry: dict, notes: list[str], plan: bool = False) -> bool:
    """Take one active package of the source project into the target RESTING: its folder (every file the lock lists,
    copied from the hash-checked bytes, only when the source's folder is intact) and the zip `<id>-<version>.zip` of the
    lock entry's version with its `.sig` (plain files, copied byte for byte, so `packages.py add <id>` in the target
    reads the zip and checks the signature again; a `.sig` without its zip is not carried, a zip the target already has
    is not overwritten). Never a lock entry, check rows, rules.md blocks, copies or `install.py`: the target's own
    session start names the folder, and the owner says yes there. A target that already has a folder of that id keeps
    it: nothing is carried and a note names both versions. A source with neither an intact folder nor the zip gives
    nothing and a note that names the fetch. A write that fails removes what this package had written and gives a note.
    With `plan` nothing is written. Returns whether anything of the package is (would be) carried."""
    import package_load
    version = str(entry.get("version", "?"))
    target = root / ".act-local" / "packages" / package_id
    if os.path.lexists(target):
        notes.append(f"Package {package_id}: the target already has a folder .act-local/packages/{package_id}/ (version "
                     f"{_folder_version(target)}), so the source project's {version} was not carried: the target's folder was "
                     f"left as it is. To take the source's version instead: python .act/scripts/packages.py fetch "
                     f"{package_id}, then `/act-packages add {package_id}`.")
        return False
    package = package_load.read_package(source_root, package_id, entry)
    zips: list[tuple[Path, Path]] = []  # (source file, target file): the zip, then its signature
    if re.fullmatch(r"\d+\.\d+\.\d+", version) and re.fullmatch(r"[a-z][a-z0-9-]{1,30}", package_id):
        name = f"{package_id}-{version}.zip"
        source_zip = source_root / ".act-local" / "packages" / name
        if _plain_source_file(source_zip) and not os.path.lexists(root / ".act-local" / "packages" / name):
            zips.append((source_zip, root / ".act-local" / "packages" / name))
            source_sig = Path(str(source_zip) + ".sig")
            if _plain_source_file(source_sig) and not os.path.lexists(Path(str(zips[0][1]) + ".sig")):
                zips.append((source_sig, Path(str(zips[0][1]) + ".sig")))
    if not package.intact and not zips:
        notes.append(f"Package {package_id} {version} was not carried: its folder in the source project is missing or not "
                     f"intact ({package.problems[0]}) and the source has no zip {package_id}-{version}.zip. Fetch it in the "
                     f"target: python .act/scripts/packages.py fetch {package_id}, then `/act-packages add {package_id}`.")
        return False
    if plan:
        return True
    failed = ""
    try:
        if package.intact:
            for rel, data in sorted(package.data.items()):
                dest = target / rel
                if not actlib.local_write_ok(root, dest):
                    failed = "`.act-local` is a link or leaves the project"
                    break
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
        for source_file, dest in ([] if failed else zips):
            if not actlib.local_write_ok(root, dest):
                failed = "`.act-local` is a link or leaves the project"
                break
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_file, dest)
    except OSError as exc:
        failed = f"{exc.__class__.__name__}: {exc}"
    if failed:
        if actlib.local_write_ok(root, target):
            actlib.remove_tree(target)  # the folder did not exist before: all of it is half-copied
        for _source_file, dest in zips:
            if actlib.local_write_ok(root, dest):
                try:
                    dest.unlink(missing_ok=True)
                except OSError:
                    pass
        notes.append(f"Package {package_id} {version} was not copied ({failed}) and nothing of it was left. Fetch it in the "
                     f"target: python .act/scripts/packages.py fetch {package_id}, then `/act-packages add {package_id}`.")
        return False
    return True


def step_packages(root: Path, plan: bool, source_checkout: Optional[Path], carry: "frozenset[str] | bool",
                  notes: list[str]) -> tuple[Optional[str], list[Path]]:
    """After the lock is written (step 9): carry the source project's active packages into the target RESTING
    (`--target` from a project, category `packages` of `--carry`: folder and zip, never a lock entry; a package the
    target's lock already has is left as it is, see `_carry_package`), then load whatever packages the target's OWN lock
    records (package_load.sync_packages: import blocks in docs/ai/local/rules.md, skill and role copies), also when the target
    was docked onto a project that had packages. Silent (None) for a run with nothing to carry and no package in the
    target. Returns (summary, the project paths to commit): a carried package is under `.act-local/`, which is not
    versioned, so it adds none."""
    carry = _as_carry(carry)
    taken: dict[str, dict] = {}
    if source_checkout is not None and "packages" in carry and _configured_project_root(source_checkout):
        own = actlib.read_packages(root) if (root / ".act-lock.json").is_file() else {}
        for package_id, entry in sorted(actlib.read_packages(source_checkout).items()):
            if package_id in own:
                notes.append(f"Package {package_id}: the target's lock already has it, the source project's entry was not carried.")
            else:
                taken[package_id] = entry
    carried: list[str] = []
    if source_checkout is not None:
        carried = [package_id for package_id, entry in taken.items()
                   if _carry_package(root, source_checkout, package_id, entry, notes, plan)]
    if plan:
        return (f"would carry {len(carried)} package(s) resting from the source project: {', '.join(carried)}" if carried else None), []
    parts = []
    if carried:
        parts.append(f"carried {len(carried)} package(s) resting from the source project ({', '.join(carried)}): "
                     "/act-packages add <id> activates each")
    paths: list[Path] = []
    if actlib.read_packages(root):
        import package_load
        try:
            changed = package_load.sync_packages(root)
        except Exception as exc:  # noqa: BLE001 - a package that cannot be loaded must not end the setup
            notes.append(f"Packages were not loaded ({exc.__class__.__name__}): the first session start tries again.")
            changed = []
        paths = [root / rel for rel in changed if (root / rel).is_file()]
        parts.append(f"{len(actlib.read_packages(root))} active package(s) loaded: {len(changed)} file(s) written")
    return ("; ".join(parts) if parts else None), paths


def step_source_and_profile(
    root: Path, plan: bool, interactive: bool, source_checkout: Path,
    carry: frozenset[str], take_profile: bool, auto_apply: bool, dest_was_preexisting: dict[str, bool],
    notes: list[str],
) -> tuple[str, list[Path]]:
    """Combined Weg C (source project) + owner profile entry point.
    Interactive (or `auto_apply`, `--profile`): one list with provenance per entry, one question --
    covers whichever of the two sources has something to offer, applies both together or neither;
    `auto_apply` shows the same list but skips the question (the "catch up" path). Plain
    non-interactive, no `--profile`: unchanged split behavior -- Weg C stays applied by default
    (concept 08's own default, `--no-local` opts out of it), the profile stays for the inbox
    instead (`--no-profile` opts out of even that note)."""
    carry = _as_carry(carry)
    if not interactive and not auto_apply:
        source_summary, source_paths = step_source_project(
            root, plan, source_checkout, carry, dest_was_preexisting, notes,
        )
        profile_summary, profile_paths = step_owner_profile(
            root, plan, False, take_profile, False, notes,
        )
        summary = "; ".join(s for s in (source_summary, profile_summary) if s)
        return summary, [*source_paths, *profile_paths]

    # Interactive: preview both sources without writing anything (plan=True / analyze-only), build
    # one combined list, ask once.
    import settings_export
    import settings_load

    combined_lines: list[str] = []
    has_source = bool(carry) and _configured_project_root(source_checkout)
    if has_source:
        preview_notes: list[str] = []  # discarded -- a real note only makes sense once actually applied
        for area in (rules.AREAS["core"], rules.AREAS["coding"]):
            summary = _carry_over_area(
                root, source_checkout, area, True,
                dest_was_preexisting.get(area.project_file, False), preview_notes, carry,
            )
            if summary:
                combined_lines.append(f"[source project] {summary}")
        local_summary, _copied = _carry_over_local_dir(root, source_checkout, True, preview_notes, carry)
        if local_summary:
            combined_lines.append(f"[source project] {local_summary}")
        if "agents" in carry:
            bridge_summary, _paths = _carry_role_bridges(root, source_checkout, True)
            if bridge_summary:
                combined_lines.append(f"[source project] {bridge_summary}")

    profile_display = _profile_display_path()
    profile_source = None
    profile_result = None
    if take_profile:
        profile_path = settings_export.profile_dir() / "settings.md"
        if profile_path.is_file():
            try:
                profile_source = settings_load.load_source(profile_path)
            except (OSError, ValueError, KeyError) as exc:
                notes.append(f"Owner profile at {_profile_display_path()} could not be read ({exc}) -- review it by hand.")
            if profile_source is not None:
                profile_result = settings_load.analyze(root, [profile_source])
                settings_load.plan_files(root, [profile_source], profile_result)
                settings_load.plan_units(root, [profile_source], profile_result)
                settings_load.mark_unreviewed_without_judgments(profile_result)
                combined_lines.extend(
                    f"[owner profile] {line}" for line in _profile_entry_lines(profile_result)
                )
                if profile_result.findings:
                    combined_lines.append(
                        f"[owner profile] {len(profile_result.findings)} entr(ies) need review -- listed in the inbox"
                    )

    if not combined_lines:
        source_summary = None
        if not carry:
            source_summary = "source project: --no-local / --carry none -- skipped"
        elif has_source:
            source_summary = "source project: nothing to take over"
        profile_summary = None
        if not take_profile:
            profile_summary = "owner profile: --no-profile -- skipped"
        elif profile_source is None:
            profile_summary = "owner profile: none found"
        return "; ".join(s for s in (source_summary, profile_summary) if s), []

    print("The following would be carried over into this project:")
    for line in combined_lines:
        print(f"  {line}")
    if not auto_apply:
        answer = _ask("Apply the above?", "n", True).strip().lower()
        if answer not in ("y", "yes", "j", "ja"):
            return "source project/owner profile: shown, declined", []
    if plan:
        return "source project/owner profile: would apply " + "; ".join(combined_lines), []

    committed: list[Path] = []
    summaries: list[str] = []
    if has_source:
        source_summary, source_paths = step_source_project(
            root, False, source_checkout, carry, dest_was_preexisting, notes,
        )
        if source_summary:
            summaries.append(source_summary)
        committed.extend(source_paths)
    if profile_result is not None and profile_source is not None:
        rule_messages = settings_load.write_resolutions(root, profile_result)
        file_messages = settings_load.write_files(root, profile_result, True)
        bridge_messages = settings_load.write_unit_bridges(root, profile_result)
        written_paths = [root / item["dest"] for item in profile_result.file_plan if item.get("written")]
        written_paths.extend(_resolution_area_files(root, profile_result))
        written_paths.extend(_owner_profile_bridge_paths(root, profile_result))
        if profile_result.findings:
            inbox_path, _is_new = settings_load.write_inbox(
                root, profile_result.findings, profile_result.setup_required, [profile_source],
            )
            if inbox_path is not None:
                written_paths.append(inbox_path)
        applied = sum(1 for _m, ok in rule_messages if ok) + len(file_messages) + len(bridge_messages)
        profile_summary = f"owner profile: applied {applied} item(s) from {profile_display}"
        if profile_result.findings:
            profile_summary += f", {len(profile_result.findings)} finding(s) in the inbox"
        summaries.append(profile_summary)
        committed.extend(written_paths)
    return "; ".join(summaries), committed


def step_materialize(
    root: Path, plan: bool, cfg: ProjectConfig, selected_bridges: dict[str, BridgeSpec],
    notes: Optional[list[str]] = None, is_target: bool = False, template_commit: str = "",
    pending_booking: Optional[dict] = None,
) -> tuple[list[str], dict[str, Path], list[Path], dict[str, dict]]:
    tokens = _config_tokens(cfg)
    bridges_dir = root / ".act" / "bridges"
    skeleton_dir = root / ".act" / "skeleton"
    messages: list[str] = []
    generated: dict[str, Path] = {}  # bridge name -> written path, for the generated hashes
    touched: list[Path] = []
    copies: dict[str, dict] = {}  # dest -> {"source", "sha256"}, for .act-lock.json § copies

    # The root CLAUDE.md/AGENTS.md a plain clone opens with (marker
    # TEMPLATE_BOOTSTRAP_MARKER) belong to the template, not a project -- never touched in
    # `--target` mode (a target directory never had them to begin with), cleared here in-place so
    # the bridge writer below creates the real project bridge in their place instead of reporting
    # "already present, left unchanged".
    force_recreate: set[str] = set()
    if not is_target:
        bootstrap_messages, force_recreate = _bootstrap_entry_files(
            root, plan, template_commit, notes if notes is not None else [], selected_bridges,
        )
        messages.extend(bootstrap_messages)

    for src_name, dest_rel in skeleton_files(skeleton_dir):
        message, created = _write_text_file(skeleton_dir / src_name, root / dest_rel, tokens, plan, root)
        messages.append(message)
        if created or (root / dest_rel).is_file():
            touched.append(root / dest_rel)

    # The recurring-tasks file (docs/ai/recurring.md): its first due days are computed from today, so it is
    # written from the text recurring.py holds, not copied from the skeleton. A file that exists stays as it is.
    recurring_path = root / recurring.FILE
    if recurring_path.is_file():
        messages.append(f"{recurring.FILE}: already present, left unchanged")
        touched.append(recurring_path)
    elif plan:
        messages.append(f"{recurring.FILE}: would create")
    else:
        actlib.write_text_lf(recurring_path, recurring.default_text(date.today()))  # LF, matches .gitattributes
        messages.append(f"{recurring.FILE}: created")
        touched.append(recurring_path)

    # The owner's own whiteboard (docs/ai/whiteboard-<identity>.md) and docs/ai/README.md, if the
    # skeleton did not bring them. The workspace identity file exists by now (step 4) except under
    # --plan, where the identity it will get is formed the same way from the owner.
    owner_identity = whiteboard.identity(root) or actlib.identity_slug(cfg["owner"])
    # With --plan on a project without a config.md yet, the config gate is skipped so the plan
    # still names the files; a real run never skips it (the skeleton brought config.md by now).
    for board_path, _kind in whiteboard.ensure(root, owner_identity, plan=plan, skip_config_gate=plan):
        verb = "would create" if plan else "created"
        messages.append(f"{_relative_label(board_path, root)}: {verb}")
        if not plan:
            touched.append(board_path)

    for key, spec in selected_bridges.items():
        dest = root / spec["dest"]
        if spec["dest"] == actlib.RULES_FILE and not dest.is_file() and (root / actlib.LEGACY_RULES_FILE).is_file():
            # the project's rule file is still at its old place: never a second one beside it
            messages.append(f"{actlib.LEGACY_RULES_FILE}: still at its old place, {actlib.RULES_FILE} not created "
                            "(`python .act/scripts/update.py` moves it)")
            continue
        if spec["kind"] == "verbatim":
            message, created = _write_text_file(
                bridges_dir / key, dest, tokens, plan, root, force=spec["dest"] in force_recreate,
            )
            messages.append(message)
            if created:
                generated[spec["dest"]] = dest
            if created or dest.is_file():
                touched.append(dest)
        elif spec["kind"] == "json-merge":
            message, changed = _merge_settings_hooks(bridges_dir / key, dest, plan, root, pending_booking)
            messages.append(message)
            if changed or dest.is_file():
                touched.append(dest)
        elif spec["kind"] == "coding-rules":
            message, created = _write_coding_rules(bridges_dir / key, dest, cfg, plan, root, notes)
            messages.append(message)
            if created:
                generated[spec["dest"]] = dest
            if created or dest.is_file():
                touched.append(dest)
        elif spec["kind"] == "docs-index":
            # Same write path as "verbatim" (never overwrites, token substitution), but not added
            # to `generated` — see the BRIDGES comment above for why. Two things a "verbatim"
            # bridge does not need to guard against: (1) `--target` docking onto a project whose
            # own, older `.act/` predates this bridge (it keeps its own `.act/`, never re-copied —
            # see main()'s "already present in target, left unchanged") has no
            # `.act/bridges/docs-readme.md` to read from at all; skip with a message instead of
            # crashing. (2) unlike the others, only mark it `touched` when
            # this run actually created it — `dest.is_file()` alone would sweep a project's own,
            # already-existing (and possibly uncommitted) docs/README.md into this run's commit
            # even though nothing here changed it (the same
            # already-exists-so-touched pattern on the other bridges is intentional there and left
            # alone, see the review's own note).
            src = bridges_dir / key
            if not plan and not src.is_file():
                # Under --plan, .act/ itself is never actually copied into a not-yet-existing
                # target (see main()'s "would copy .act/ into target"), so `src` legitimately
                # doesn't exist yet even for a project that *will* have it -- only check for real.
                messages.append(f"{_relative_label(dest, root)}: no {key} under this project's .act/bridges/ yet (older template) — skipped")
            else:
                message, created = _write_text_file(src, dest, tokens, plan, root)
                messages.append(message)
                if created:
                    touched.append(dest)

    tiers_data = tiers.load_tiers(root)
    overrides = tiers.read_role_overrides(root, notes)

    for dest_rel, src in copy_targets(root, cfg["tools"]).items():
        dest = root / dest_rel
        copy_data = None if plan else skill_copy_bytes(root, dest_rel, src, tiers_data, overrides)
        message, created = _write_copy_file(src, dest, plan, root, data=copy_data)
        messages.append(message)
        if created or dest.is_file():
            touched.append(dest)
        # Record only a destination this run wrote or whose bytes are what init would write: a
        # foreign file left in place must not be recorded as the template's copy, or the next
        # update would count it as unedited and replace it without a backup.
        if not plan and dest.is_file():
            current = dest.read_bytes()
            if created or actlib.fold_crlf(current) == actlib.fold_crlf(copy_data):
                copies[dest_rel] = {"source": _copy_source_label(root, src), "sha256": actlib.lock_hash(current)}
            else:
                messages.append(
                    f"{_relative_label(dest, root)}: differs from the template's copy, not recorded as a copy "
                    "(update leaves it alone unless it matches the template's copy)"
                )

    for dest_rel, src in agent_bridge_targets(root, cfg["tools"]).items():
        role = bridge_target_parts(dest_rel)[1]
        message, created = write_agent_bridge_file(
            role, src, root / dest_rel, plan, root, tiers_data, overrides, False, notes,
        )
        messages.append(message)
        if created or (root / dest_rel).is_file():
            touched.append(root / dest_rel)

    for dest_rel, src in agent_bridge_variant_targets(root, cfg["tools"]).items():
        role = bridge_target_parts(dest_rel)[1][: -len("-high")]
        message, created = write_agent_bridge_file(
            role, src, root / dest_rel, plan, root, tiers_data, overrides, True, notes,
        )
        messages.append(message)
        if created or (root / dest_rel).is_file():
            touched.append(root / dest_rel)

    # Copilot without Claude Code: the template's hooks as .github/hooks/act.json, next to the role files.
    # Recorded as generated (the lock's `generated` map) and committed only when this run wrote it, never a foreign file.
    hooks_message, hooks_created = _write_copilot_hooks_file(root, plan, cfg["tools"])
    if hooks_message:
        messages.append(hooks_message)
        if hooks_created:
            generated[actlib.COPILOT_HOOKS_FILE] = root / actlib.COPILOT_HOOKS_FILE
            touched.append(root / actlib.COPILOT_HOOKS_FILE)

    return messages, generated, touched, copies


# ---------------------------------------------------------------------------
# Step 7 — .gitattributes / .gitignore
# ---------------------------------------------------------------------------

def _append_block(dest: Path, src: Path, plan: bool) -> tuple[str, bool]:
    """Appends whatever lines of src's template block are missing from dest (see
    actlib.merge_text_block) — not just the whole block once, so a project that already has an
    older subset of it (created before a later template revision added a line) gets just the new
    lines instead of staying stuck on what init.py wrote at creation time. Only lines new
    *since* the state this project last applied are ever considered (.act-lock.json §
    bridges_applied[dest.name], refreshed here on every non-plan run) — a project with no such
    record yet (from before tracking) falls back to "add whatever is missing" once, same as before
    (found in review). A candidate conflicting with the project's own line (a gitignore `!x`
    negation, or a .gitattributes line already attributing the same pattern differently) is never
    applied, only named in the summary."""
    if plan and not src.is_file():
        # --target --plan against a not-yet-created directory may not even have .act/ copied
        # yet, so the source block is read lazily, only once we know a write would happen.
        return f"{dest.name}: would append template block", False
    block_text = src.read_text(encoding="utf-8")
    existing = dest.read_text(encoding="utf-8") if dest.is_file() else ""
    lock = actlib.read_lock()
    bridges_applied = dict(lock.get("bridges_applied", {}))
    applied_lines = bridges_applied.get(dest.name)
    new_text, added = actlib.merge_text_block(existing, block_text, applied_lines)
    replaced_count = len(actlib._classify_block_lines(existing, block_text, applied_lines)[2])
    appended_count = len(added) - replaced_count
    conflicts = actlib.text_block_conflicts(existing, block_text, applied_lines)
    suffix = f"; {len(conflicts)} conflicting line(s) kept as-is: {', '.join(conflicts)}" if conflicts else ""
    if plan:
        if not added:
            return f"{dest.name}: already present, left unchanged{suffix}", False
        parts = ([f"add {appended_count} missing line(s)"] if appended_count else []) + (
            [f"replace {replaced_count} line(s) of an earlier template wording"] if replaced_count else [])
        return f"{dest.name}: would {' and '.join(parts)}{suffix}", False
    bridges_applied[dest.name] = block_text.splitlines()
    actlib.write_lock({"bridges_applied": bridges_applied})
    if not added:
        return f"{dest.name}: already present, left unchanged{suffix}", False
    actlib.write_text_lf(dest, new_text)  # LF regardless of platform, matches .gitattributes
    if not existing:
        label = "template block appended"
    else:
        label = ", ".join(([f"{appended_count} missing line(s) added"] if appended_count else [])
                          + ([f"{replaced_count} line(s) replaced"] if replaced_count else []))
    return f"{dest.name}: {label}{suffix}", True


def step_git_files(root: Path, plan: bool) -> tuple[list[str], list[Path]]:
    act_dir = root / ".act"
    attrs_msg, attrs_changed = _append_block(
        root / ".gitattributes", act_dir / "bridges" / "gitattributes", plan,
    )
    ignore_msg, ignore_changed = _append_block(
        root / ".gitignore", act_dir / "bridges" / "gitignore-lines", plan,
    )
    touched = []
    if attrs_changed or (root / ".gitattributes").is_file():
        touched.append(root / ".gitattributes")
    if ignore_changed or (root / ".gitignore").is_file():
        touched.append(root / ".gitignore")
    ide_messages, ide_changed = actlib.register_ide_excludes(root, plan)
    touched.extend(ide_changed)
    return [attrs_msg, ignore_msg, *(f"IDE: {m}" for m in ide_messages)], touched


# ---------------------------------------------------------------------------
# Step 8 — template's own files (README / CHANGELOG / LICENSE)
# ---------------------------------------------------------------------------

# First line of a README the template wrote for itself -- .github/README.md (GitHub's landing
# page, has precedence over the root one) and the root README.md before a project replaces it.
# Absent, this file is the project's own and step 8 never touches it, interactive or not. The
# marker alone is *not* enough to act on the file, though (see _retire_template_readme below): it
# only says the file started as the template's; whether it still matches the template is checked
# separately, so an edit made after the marker was written is never silently discarded.
TEMPLATE_README_MARKER = "<!-- act:template-readme -->"
# First line of the template's own CHANGELOG.md (changes to the template itself, shown on its GitHub
# page). A project keeps its own changelog, so step 8 removes the template's under the same
# verified-match condition as its READMEs; a CHANGELOG.md without this marker is the project's own.
TEMPLATE_CHANGELOG_MARKER = "<!-- act:template-changelog -->"
# First line of the community files the template ships for its own GitHub repository under .github/
# (code of conduct, contributing guide, security policy, pull request template: Markdown; issue forms
# and their config: YAML). A project has its own policies, so step 8 removes them under the same
# verified-match condition as the READMEs; a file in .github/ without a marker is the project's own.
TEMPLATE_COMMUNITY_MARKERS = ("<!-- act:template-community -->", "# act:template-community")
_COMMUNITY_PATTERNS = (".github/*.md", ".github/ISSUE_TEMPLATE/*.yml", ".github/ISSUE_TEMPLATE/*.yaml")


def _has_marker(path: Path, marker: str) -> bool:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.readline().strip() == marker
    except OSError:
        return False


# First line of the template's own root entry files (CLAUDE.md, AGENTS.md, GEMINI.md) before a clone is
# turned into a project: tells an AI tool opening the bare clone that it is sitting
# in the template, not a project, and to follow .act/skills/act-setup/SKILL.md. `step_materialize`
# (step 6) clears a file still carrying this marker so its own bridge-writer creates the real
# project bridge in its place (see _bootstrap_entry_files below); `--target` and `act-adopt` never
# touch these two files at all -- they only ever copy/materialize .act/ and the bridges under it,
# and a target directory never had the template's own root files to begin with.
TEMPLATE_BOOTSTRAP_MARKER = "<!-- act:bootstrap -->"


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _git_show_at_commit(root: Path, commit: str, rel_path: str) -> Optional[str]:
    """Text of `rel_path` as it was at `commit` in this checkout's own history (still readable at
    step 8 even after step 2's orphan-branch move -- the commit itself is untouched, only what a
    branch points at changes), or None if that cannot be determined: no commit yet (a fresh `git
    init`), the file did not exist there, or git failed for some other reason. Callers treat None
    as "unverifiable", never as "different"."""
    if not commit:
        return None
    result = _git(["show", f"{commit}:{rel_path}"], cwd=root, check=False)
    if result.returncode != 0:
        return None
    return result.stdout


def _retire_template_readme(
    root: Path, plan: bool, rel_path: str, template_commit: str, backup_name: str,
    notes: list[str], on_verified_match, marker: str = TEMPLATE_README_MARKER,
) -> str:
    """Shared decision for one template-owned README (.github/README.md or the root README.md):
    the marker alone only says the file *started* as the template's; only removing/replacing it
    outright once its current content still matches the template's own version at `template_commit`
    byte-for-byte (line endings normalised) is safe -- a project that kept editing the file after
    cloning (marker survives, text changed) would otherwise lose that edit silently the moment
    `init` runs. A mismatch is left alone, with a note for the inbox instead.

    Without a commit to compare against (no repository yet, so nothing to diff), falls back to the
    marker alone like before the content check existed -- but only after backing the current content up to
    `.act-local/<backup_name>` first, so a false positive (an edit the marker happened to survive)
    stays recoverable instead of gone.

    `on_verified_match(plan) -> str` performs the actual remove/replace once content-equality (or
    the no-history fallback) has cleared it, and returns its own step-8 message. `marker` is the
    first-line mark that says the file started as the template's -- TEMPLATE_README_MARKER by
    default, or TEMPLATE_BOOTSTRAP_MARKER for the root CLAUDE.md/AGENTS.md bootstrap files
    (_bootstrap_entry_files below)."""
    path = root / rel_path
    if not path.is_file():
        return f"no {rel_path} present"
    if not _has_marker(path, marker):
        return f"{rel_path} left untouched (project's own)"

    current_text = path.read_text(encoding="utf-8")
    template_text = _git_show_at_commit(root, template_commit, rel_path)

    if template_text is not None:
        if _normalize_newlines(template_text) == _normalize_newlines(current_text):
            return on_verified_match(plan)
        short_commit = template_commit[:12]
        note = f"{rel_path} was edited after cloning (differs from the template's version at {short_commit}) -- kept, review manually."
        if note not in notes:
            notes.append(note)
        return f"{rel_path} kept (content differs from the template's version, left for review)"

    if not plan:
        backup = root / ".act-local" / backup_name
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.is_file():
            backup.write_text(current_text, encoding="utf-8")
    note = f"{rel_path}: no template commit to verify against -- acted on the marker alone; previous content saved to .act-local/{backup_name}."
    if note not in notes:
        notes.append(note)
    return on_verified_match(plan)


def _bootstrap_entry_files(
    root: Path, plan: bool, template_commit: str, notes: list[str],
    selected_bridges: dict[str, BridgeSpec],
) -> tuple[list[str], set[str]]:
    """Called from step_materialize (step 6), before the bridge writer runs: root AGENTS.md/
    CLAUDE.md/GEMINI.md (and any future bridge of the same shape, see `root_entry_files`
    below) still carrying TEMPLATE_BOOTSTRAP_MARKER on their first line are the template's own
    (a bare clone opened before `init` -- see the root files themselves and
    .act/skills/act-setup/SKILL.md), so they are removed here to make way for the real
    project bridge; the same verified-match safety net as `_retire_template_readme` applies (a
    file whose marker is gone -- edited after cloning -- is left alone; one somehow edited with the
    marker still on it is left alone too, with a note, rather than discarding the edit). Never
    called for `--target` (a target directory never had these files at all, see `step_materialize`).
    `selected_bridges` (this run's step 5 result) says which of them actually get a replacement
    written below -- CLAUDE.md's bridge is gated on the `claude-code` tool, so a project that
    doesn't use it never gets one back; the message says so instead of always claiming "replaced"
    (review finding, wording only -- the removal itself was already correct).

    Returns (messages, dest names -- "AGENTS.md"/"CLAUDE.md"/... -- removed here, or that would be
    removed under `plan`): the bridge writer treats a name in that set as absent even though
    `dest.is_file()` may still be true (a `plan` run touches nothing), instead of reporting
    "already present, left unchanged" for a file about to be replaced."""
    messages: list[str] = []
    force: set[str] = set()
    selected_dests = {spec["dest"] for spec in selected_bridges.values()}

    def remove_entry(rel_path: str, will_be_replaced: bool):
        replaced_by = (
            "replaced by its project bridge below" if will_be_replaced
            else "this project's tools don't include one that uses it, so nothing replaces it"
        )
        def _do(inner_plan: bool) -> str:
            verb = "would be removed" if inner_plan else "removed"
            if not inner_plan:
                (root / rel_path).unlink()
            return f"{rel_path} {verb} (template bootstrap file, {replaced_by})"
        return _do

    # Every root-level bootstrap entry file the template ships: derived from BRIDGES itself (kind
    # "verbatim", dest with no "/") rather than a hardcoded ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
    # list, so a bridge added there later is covered automatically, without touching this
    # function again.
    root_entry_names = [
        spec["dest"] for spec in BRIDGES.values()
        if spec["kind"] == "verbatim" and spec["dest"].endswith(".md") and "/" not in spec["dest"]
    ]
    root_entry_files = [(name, f"{Path(name).stem}.template.md") for name in root_entry_names]
    for rel_path, backup_name in root_entry_files:
        if not (root / rel_path).is_file():
            continue
        message = _retire_template_readme(
            root, plan, rel_path, template_commit, backup_name, notes,
            remove_entry(rel_path, rel_path in selected_dests), marker=TEMPLATE_BOOTSTRAP_MARKER,
        )
        messages.append(message)
        if "removed" in message:
            force.add(rel_path)
    return messages, force


def _community_files(root: Path) -> list[str]:
    """Paths (relative, `/`-separated) of the files under .github/ whose first line carries one of
    TEMPLATE_COMMUNITY_MARKERS -- the template's own community files; unmarked files are not listed."""
    found: list[str] = []
    for pattern in _COMMUNITY_PATTERNS:
        for path in sorted(root.glob(pattern)):
            if path.is_file() and any(_has_marker(path, marker) for marker in TEMPLATE_COMMUNITY_MARKERS):
                found.append(path.relative_to(root).as_posix())
    return found


# ---------------------------------------------------------------------------
# Formats (.act/formats/, docs/ai/config.md § Formats): README shape and CHANGELOG.md starter
# ---------------------------------------------------------------------------

README_FORMATS = ("standard", "with-toc", "minimal")
CHANGELOG_MODES = ("file", "release-notes-only", "off")
PROJECT_FORMATS_DIR = Path("docs") / "project" / "formats"
# What `init` writes when the changelog format (project file or template file) has no usable starter block.
FALLBACK_CHANGELOG_STARTER = (
    "# Changelog\n\n"
    "All notable changes to this project are documented in this file.\n"
    "The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).\n\n"
    "## [Unreleased]\n"
)
_README_SECTIONS = (
    "Describe what this project does.\n\n"
    "## Getting started\n\nRequirements, install and how to run it.\n\n"
    "## Development\n\nHow to run the tests and the linter, and how to contribute.\n\n"
    "## Documentation\n\nThe project documentation lives under `docs/`.\n\n"
    "## License\n\nState the license here.\n"
)
_README_PLACEHOLDER = "Describe what this project does, how to run it, and how to develop it here.\n"


def _format_switch(root: Path, key: str, allowed: tuple[str, ...], default: str) -> str:
    """The value of a docs/ai/config.md § Formats row; a missing row, an empty value, `auto`, `(not set)`
    and an unknown name all mean `default`."""
    value = actlib.read_config(root).get(key, "").strip().strip("`").lower()
    return value if value in allowed else default


def _readme_with_format(text: str, readme_format: str) -> str:
    """The skeleton README shaped by the preset: `minimal` keeps it as the bridge has it, `standard` replaces
    the closing placeholder sentence by the standard sections, `with-toc` adds a Contents list before them."""
    if readme_format == "minimal" or _README_PLACEHOLDER not in text:
        return text
    shaped = text.replace(_README_PLACEHOLDER, _README_SECTIONS)
    if readme_format == "with-toc":
        headings = re.findall(r"^## (.+)$", _README_SECTIONS, flags=re.MULTILINE)
        contents = "## Contents\n\n" + "\n".join(
            f"- [{h}](#{re.sub(r'[^a-z0-9 -]', '', h.lower()).replace(' ', '-')})" for h in headings) + "\n\n"
        shaped = shaped.replace("Describe what this project does.\n", contents + "Describe what this project does.\n", 1)
    return shaped


def _root_has_readme(root: Path) -> bool:
    """Whether the project root holds a README: any entry whose name, in any letter case, is `readme` or starts
    with `readme.` (README.md, readme.rst, README.txt, README). The directory is listed, not asked for one fixed
    name, so a README of another letter case counts on a case-sensitive file system too. A README only under
    docs/ is not one."""
    try:
        return any(entry.name.lower() == "readme" or entry.name.lower().startswith("readme.")
                   for entry in root.iterdir())
    except OSError:
        return False


def _write_project_readme(root: Path, cfg: ProjectConfig) -> str:
    """Writes the root README.md from the bridge .act/bridges/project-readme.md, shaped by the `readme-format`
    switch (or left as the bridge has it when the project has its own format file). Returns the format used, for
    the step message. The caller has made sure that no README is there."""
    src = root / ".act" / "bridges" / "project-readme.md"
    text = src.read_text(encoding="utf-8")
    for token, value in _config_tokens(cfg).items():
        text = text.replace(token, value)
    if cfg["owner"] == "unknown":
        text = text.replace("Maintained by unknown.\n\n", "")
    if (root / PROJECT_FORMATS_DIR / "project-readme.md").is_file():
        readme_format = "minimal"  # the project's own format file decides; act-audit-docs checks against it
        used = "project format file"
    else:
        readme_format = _format_switch(root, "readme-format", README_FORMATS, "standard")
        used = f"format {readme_format}"
    _write_new_file(root / "README.md", _readme_with_format(text, readme_format))
    return used


def step_project_readme(root: Path, plan: bool, cfg: ProjectConfig) -> tuple[Optional[Path], str]:
    """Step 8 with `--target`: the scaffold README.md when the root has no README of any name (`_root_has_readme`);
    one that is there is never touched. Returns (path written or None, message). A bridge source that is missing
    (a docked project with an older `.act/`) is named, not an error."""
    if _root_has_readme(root):
        return None, "README already present, left unchanged"
    # under --plan a target without its own .act/ yet gets the template's, which has the source
    if not (root / ".act" / "bridges" / "project-readme.md").is_file() and not (plan and not (root / ".act").is_dir()):
        return None, "README.md not created: .act/bridges/project-readme.md is missing"
    if plan:
        return None, "README.md would be created (project skeleton)"
    used = _write_project_readme(root, cfg)
    return root / "README.md", f"README.md created (project skeleton, {used})"


def _starter_block(path: Path) -> str:
    """The first fenced block below the heading `## Starter file` of a changelog format file, or ""."""
    try:
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError):
        return ""
    match = re.search(r"^## Starter file[^\n]*\n.*?^```[^\n]*\n(.*?)^```[ \t]*$", text, flags=re.MULTILINE | re.DOTALL)
    return match.group(1) if match else ""


def changelog_starter(root: Path) -> str:
    """Text of a new CHANGELOG.md: the starter block of the project's format file, else of the template's,
    else the built-in one."""
    for candidate in (root / PROJECT_FORMATS_DIR / "changelog.md", root / ".act" / "formats" / "changelog.md"):
        block = _starter_block(candidate)
        if block.strip():
            return block
    return FALLBACK_CHANGELOG_STARTER


_CHANGELOG_LIKE_RE = re.compile(r"(?:changelog|changes|history|news)(?![A-Za-z])", re.IGNORECASE)


def changelog_like_files(root: Path, ignore: str = "") -> list[str]:
    """Names in the project root that already serve as a changelog, in any letter case: `changelog`,
    `changes`, `history` or `news`, alone or followed by an extension, a dash, a digit and so on (a
    name such as `newsletter.md` or `history.py` is none). Files and links only; `ignore` is a name
    to leave out (the template's own CHANGELOG.md that a plan knows step 8 removes)."""
    try:
        listing = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    return [p.name for p in listing
            if p.name != ignore and _CHANGELOG_LIKE_RE.match(p.name) and (p.is_symlink() or p.is_file())]


def step_project_changelog(root: Path, plan: bool, template_one_goes: bool = False) -> tuple[Optional[Path], str]:
    """Creates CHANGELOG.md in the project root when the switch `changelog` is `file` (the default) and
    the project has no changelog -- in place and with --target alike. A file that is there stays as it
    is, the template's own one included when step 8 left it standing (edited after the marker was
    written); so does a project with a changelog under another name or letter case (`changelog.md`,
    `CHANGES.md`, `HISTORY.md`, `NEWS` ...): a second file would only split the history.
    `template_one_goes`: under --plan, step 8 announced the removal of the template's own CHANGELOG.md.
    Returns (path written or None, message)."""
    mode = _format_switch(root, "changelog", CHANGELOG_MODES, "file")
    target = root / "CHANGELOG.md"
    if mode != "file":
        return None, f"CHANGELOG.md not created (changelog: {mode})"
    goes = plan and template_one_goes
    if target.exists() and not goes:
        return None, "CHANGELOG.md already present, left unchanged"
    found = changelog_like_files(root, ignore="CHANGELOG.md" if goes else "")
    if found:
        return None, f"CHANGELOG.md not created: the project already has {found[0]} as its changelog"
    if (root / ".git").exists() and _git_ignores_changelog(root):
        return None, "CHANGELOG.md not created: git ignores it (allow it in .gitignore, then create it by hand)"
    if plan:
        return None, "CHANGELOG.md would be created (## [Unreleased])"
    _write_new_file(target, changelog_starter(root))
    return target, "CHANGELOG.md created (## [Unreleased])"


def _step_own_docs(
    root: Path, plan: bool, cfg: ProjectConfig, template_commit: str, notes: list[str]
) -> list[str]:
    community_removed: set[Path] = set()  # removed here, or (under plan) about to be

    def remove_github_readme(plan: bool) -> str:
        github_readme = root / ".github" / "README.md"
        github_dir = github_readme.parent
        if plan:
            others = [p for p in github_dir.rglob("*") if p.is_file() and p != github_readme
                      and p not in community_removed]
            if not others:
                return ".github/README.md would be removed (template's own), .github/ would be removed (now empty)"
            return ".github/README.md would be removed (template's own)"
        github_readme.unlink()
        try:
            now_empty = not any(github_dir.iterdir())
        except OSError:
            now_empty = False
        if now_empty:
            github_dir.rmdir()
            return ".github/README.md removed (template's own), .github/ removed (now empty)"
        return ".github/README.md removed (template's own)"

    def replace_root_readme(plan: bool) -> str:
        if plan:
            return "README.md would be replaced with a project skeleton"
        return f"README.md replaced with a project skeleton ({_write_project_readme(root, cfg)})"

    def remove_changelog(plan: bool) -> str:
        if plan:
            return "CHANGELOG.md would be removed (template's own)"
        (root / "CHANGELOG.md").unlink()
        return "CHANGELOG.md removed (template's own)"

    def remove_community_file(rel_path: str) -> Callable[[bool], str]:
        def _do(inner_plan: bool) -> str:
            community_removed.add(root / rel_path)
            if inner_plan:
                return f"{rel_path} would be removed (template's own)"
            (root / rel_path).unlink()
            return f"{rel_path} removed (template's own)"
        return _do

    # The community files go before the README, so that .github/ is empty -- and removed with the
    # README -- when they were the last other content; if the README is kept, the now empty
    # .github/ISSUE_TEMPLATE/ and .github/ are cleaned up below.
    community_messages: list[str] = []
    for rel_path in _community_files(root):
        marker = next(m for m in TEMPLATE_COMMUNITY_MARKERS if _has_marker(root / rel_path, m))
        community_messages.append(_retire_template_readme(
            root, plan, rel_path, template_commit,
            "github-community-" + rel_path.removeprefix(".github/").replace("/", "-") + ".template",
            notes, remove_community_file(rel_path), marker=marker,
        ))
    for leftover in (root / ".github" / "ISSUE_TEMPLATE", root / ".github"):
        if not leftover.is_dir() or not community_removed:
            continue
        if plan:
            now_empty = all(p in community_removed for p in leftover.rglob("*") if p.is_file())
        else:
            now_empty = not any(leftover.iterdir())
        if now_empty:
            if not plan:
                leftover.rmdir()
            verb = "would be removed" if plan else "removed"
            community_messages.append(f"{leftover.relative_to(root).as_posix()}/ {verb} (now empty)")

    return community_messages + [
        _retire_template_readme(
            root, plan, ".github/README.md", template_commit,
            "github-README.template.md", notes, remove_github_readme,
        ),
        _retire_template_readme(
            root, plan, "README.md", template_commit,
            "README.template.md", notes, replace_root_readme,
        ),
        _retire_template_readme(
            root, plan, "CHANGELOG.md", template_commit,
            "CHANGELOG.template.md", notes, remove_changelog, marker=TEMPLATE_CHANGELOG_MARKER,
        ),
    ]


def step_own_files(
    root: Path, plan: bool, interactive: bool, cfg: ProjectConfig, template_commit: str, notes: list[str]
) -> str:
    parts = _step_own_docs(root, plan, cfg, template_commit, notes)

    license_path = root / "LICENSE"
    if not license_path.is_file():
        parts.append("no LICENSE file present")
        return "; ".join(parts)

    if not interactive:
        notes.append("LICENSE is still the template's license file — review and replace if it doesn't apply.")
        parts.append("LICENSE left as-is -> non-interactive, left for the inbox")
        return "; ".join(parts)

    answer = _ask("Keep the template's LICENSE file for this project? [y/n]", "y", True).strip().lower()
    if answer.startswith("n"):
        if not plan:
            license_path.unlink()
        parts.append("LICENSE removed (template's license did not apply)")
    else:
        parts.append("LICENSE kept as-is (review before publishing)")
    return "; ".join(parts)


# ---------------------------------------------------------------------------
# Step 9 — .act-lock.json (template state, skill copies, generated hashes)
# ---------------------------------------------------------------------------

def _folder_source_fingerprint(source: str) -> str:
    """Fingerprint of the MANIFEST.json of a template source that is a plain folder without git,
    as it is now -- the value update.py records too and the session start compares the folder
    against. "" for a git source, a URL or a folder without a manifest."""
    if not source:
        return ""
    folder = Path(source)
    if not folder.is_dir() or (folder / ".git").exists():
        return ""
    return manifest.manifest_fingerprint(folder / ".act")


def step_lock_and_cache(
    root: Path, plan: bool, template_origin: str, template_commit: str,
    generated: dict[str, Path], copies: dict[str, dict],
    generated_hashes: Optional[dict[str, str]] = None,
    lock_existed_before: bool = True,
    settings_booking: Optional[dict] = None,
    rules_md_existed_before: bool = True,
) -> str:
    """`lock_existed_before`: whether .act-lock.json was already there when this run started
    (captured by main() before any step could write it); only a project without one is fresh and
    gets the shipped migrations recorded as applied.
    `generated_hashes`: the fingerprint of each generated bridge
    exactly as step 6 wrote it -- read by main() right after step_materialize, *before* the same
    run's carry-over (Weg C, owner profile) edits docs/ai/local/rules.md or coding_rules.md (a group
    switched off with its reason, an own rule). Hashing here, after those edits, used to record
    the edited state as "generated": the first session start (checks/session.py _refresh_bridges,
    likewise update.py's refresh) then saw an "unchanged" bridge and wrote it back raw from
    .act/bridges/, silently dropping everything carried over (orchestrator's own run, 2026-09-26).
    With the pre-carry-over hash recorded, the edited file counts as "edited locally" from the
    start -- the same state as a checkbox the owner unticks by hand, which the refresh leaves
    alone. Falls back to hashing here when not given (nothing edited in between)."""
    version, disk_commit = _read_version_file(root)
    # Prefer the commit read straight from the template checkout's own git history
    # (step_git_in_place/step_git_target); .act/VERSION's "commit=" line is only the fallback for
    # when there is no git to read it from at all.
    commit = template_commit or disk_commit
    if not commit:
        # Neither source had one this time (e.g. a re-run, possibly after --no-commit, where the
        # running checkout's own HEAD/.act/VERSION momentarily can't be read) -- never blank out a
        # commit an earlier, successful run already recorded. Read the lock
        # file directly by path instead of via actlib.read_lock()/repo_root(): this function is
        # handed `root` explicitly and must not depend on the process's current working directory.
        try:
            existing_lock = json.loads((root / ".act-lock.json").read_text(encoding="utf-8-sig"))
            existing_template = existing_lock.get("template") if isinstance(existing_lock, dict) else None
            if isinstance(existing_template, dict):
                commit = (existing_template.get("commit") or "") or commit
        except (OSError, ValueError):
            pass
    manifest_hash = ""
    if not plan:
        # The baseline update.py checks .act/ against: without it, a hand edit under .act/ would
        # go unnoticed and be overwritten by the first update. Written before the lock below so
        # its hash (manifest_sha256) can go in the same lock write, not a second one (this
        # is the fingerprint dispatch.py compares against to notice a project .act/ that came from
        # somewhere other than update.py, e.g. a plain `git pull` of the shared history).
        manifest.write_manifest(root / ".act")
        manifest_hash = manifest.manifest_fingerprint(root / ".act")
        # "copies" holds every skill-copy destination materialized in step 6 (copy_targets()),
        # each with its .act/ (or docs/ai/local/ override) source and sha256 — update.py's step 6
        # compares against this hash to tell an unchanged copy from one the project edited. Role
        # bridges (agent_bridge_targets()) are not tracked here: they are never replaced once
        # written, so there is nothing to compare against later.
        lock_update = {
            "template": {"version": version, "commit": commit, "source": template_origin, "manifest_sha256": manifest_hash,
                         "source_fingerprint": _folder_source_fingerprint(template_origin)},
            "copies": copies,
            # present from the start, so a later "nothing changed" never has to add it
            "removed_by_user": list(actlib.read_lock().get("removed_by_user", [])),
        }
        # Every migration shipped with this .act/ describes a change from an older layout; a project
        # created now already has the new one, so the first update must not run them. Decided by
        # whether a lock existed before this run, never by its content: a re-run on an existing
        # project (possibly an older one that never ran its migrations, possibly with a lock that
        # is unreadable to us) keeps its own list untouched.
        if not lock_existed_before:
            shipped = {p.stem for p in (root / ".act" / "migrations").glob("[0-9][0-9][0-9]-*.py")}
            lock_update["migrations_applied"] = sorted(shipped)
        actlib.write_lock(lock_update)
        # A docs/ai/local/rules.md this run made (a copy of the template's, or one carried over from a source
        # project) has been offered every rule and rule file of this .act/: the first update must not
        # enter again what the file leaves out on purpose. One that was there before and stays (docking
        # onto a project) has not been offered what it does not list. Union with an earlier record.
        try:
            rules.record_offered(root, everything=not rules_md_existed_before, start=True)
        except (OSError, UnicodeDecodeError):
            pass
        # A config.md that already carries a scope (docs/ai/config.md § Scope: a docked-onto project, a
        # carried-over file) cuts the import lines of the rule files it excludes; a fresh project has none.
        try:
            rules.sync_core_cut(root)
        except (OSError, UnicodeDecodeError):
            pass
        # .claude/settings.json is written by now (step 6); the `artifacts` booking follows it here.
        actlib.write_settings_booking(root, settings_booking)
        # .act-lock.json § applied: the values the files just materialized hang on, so the
        # first session start has a snapshot to compare against instead of writing the lock itself.
        # Best-effort — without it, the next update.py run records one.
        try:
            import update as _update
            _update.record_applied(root)
        except Exception:
            pass
    if generated_hashes is None:
        generated_hashes = {rel: actlib.generated_hash(path) for rel, path in generated.items() if path.is_file()}
    hashes = dict(generated_hashes)
    if not plan:
        actlib.write_generated(hashes, root)  # after the lock above: the map lives in it
    return (
        f"lock written (version '{version}'), {len(copies)} skill-copy hash(es), "
        f"{len(hashes)} generated bridge hash(es) in the lock, MANIFEST.json written"
    )


# ---------------------------------------------------------------------------
# Step 10 — first commit, by pathspec
# ---------------------------------------------------------------------------

def _remove_old_template_branch(root: Path, plan: bool, old_branch_tip: str) -> str:
    """Removes the local 'template' branch step_git_in_place left behind (the clone's old history,
    now superseded by the orphan 'main' step 10 just committed) -- so nobody can later merge it
    back into 'main' by accident (decided 2026-09-25); the template's own history stays
    reachable on GitHub regardless, and updates from here on only ever come in via update.py, never
    a merge. Called only when GitInPlaceResult.can_delete_old_branch was True (see main()) -- an
    untouched clone, verified against 'origin' before it was removed (a review finding;
    see step_git_in_place/_old_branch_disposition for the conditions checked and why deleting on
    weaker evidence used to lose a project's own commits). Called only once the first real commit on
    the new 'main' has actually landed (see main()) -- deleting it any earlier would risk losing the
    old history with nothing committed yet to replace it. A failed delete (e.g. the branch is
    checked out elsewhere, or already gone) is reported, never fatal -- the commit on 'main' already
    stands either way. `old_branch_tip` (read in step_git_in_place, before the branch's own history
    became unreachable) is only for the report -- "(was <sha>)" -- so the deleted commit stays
    findable in `git reflog`/`git fsck --unreachable` without anyone having to remember it."""
    short_tip = f" (was {old_branch_tip[:12]})" if old_branch_tip else ""
    if plan:
        return f"would remove old 'template' branch{short_tip}"
    result = _git(["branch", "-D", "template"], cwd=root, check=False)
    if result.returncode != 0:
        return f"old 'template' branch left in place -- delete failed: {result.stderr.strip()}"
    return f"old 'template' branch removed{short_tip}"


INIT_COMMIT_MESSAGE = "chore: initialize project from template"
PROFILE_COMMIT_MESSAGE = "chore: apply owner profile (init.py --profile)"


def _tracked_but_missing(root: Path) -> set[str]:
    """Tracked paths (relative, `/`-separated) that are gone from the working tree right now."""
    result = _git(["ls-files", "--deleted", "-z"], cwd=root, check=False)
    if result.returncode != 0:
        return set()
    return {entry for entry in result.stdout.split("\0") if entry}


_PATH_CHUNK_CHARS = 8000  # one git call's path arguments stay well below the Windows command-line limit


def _path_chunks(rels: list[str]) -> list[list[str]]:
    """Split `rels` into groups whose joined length stays within _PATH_CHUNK_CHARS (a single longer
    path gets a group of its own): a long path list as arguments fails on Windows (about 32,000
    characters), so read-only queries run once per group."""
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


def _git_ignored(root: Path, rels: list[str]) -> set[str]:
    """The subset of `rels` that git ignores (`git check-ignore -z --stdin`, paths on stdin; no
    `--no-index`, so a tracked path is never reported). Exit 1 = none ignored; any exit other than 0
    or 1 raises."""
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


def _git_ignores_changelog(root: Path) -> bool:
    """True when `git check-ignore -q` says git ignores CHANGELOG.md; any other exit, git missing or a
    timeout: False."""
    try:
        result = subprocess.run(["git", "check-ignore", "-q", "--", "CHANGELOG.md"], cwd=root,
                                capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def step_commit(root: Path, plan: bool, no_commit: bool, paths: list[Path],
                message: str = INIT_COMMIT_MESSAGE, removed: Optional[set[str]] = None) -> str:
    """Commit what the run wrote, by path only, every git call with `--literal-pathspecs`. Candidates:
    the named paths that exist, plus `removed` (tracked files this run deleted itself -- a clone that
    keeps its history, e.g. a detached HEAD, still tracks the template's own files that steps 6 and 8
    remove -- so the deletion lands in the commit instead of staying behind as an unstaged change).
    Per candidate, in a folder with a `.git` of its own:
    - a file or directory git tracks is staged with `git add -u` (its changes and deletions, even where
      a pattern ignores it; a directory with tracked files under it counts as one path);
    - under a directory, new files git does not ignore are added by exact name; new files git ignores
      are left out and named in the result, never forced in (`git add` refuses an ignored path, exit 1),
      except bytecode caches;
    - a named untracked file that git ignores is left out and named the same way, else added.
    The commit pathspec holds only the paths staged this way; `plan` only reads and counts the same.
    Without a `.git` of its own nothing is classified (no left-out note). Whatever else the index
    holds stays staged and is only named."""
    if no_commit:
        # Returns before any `git add`, so nothing is staged either -- say so plainly instead of
        # the previous, inaccurate "staged/unstaged".
        return "would leave uncommitted (--no-commit, nothing staged)" if plan else "left uncommitted (--no-commit, nothing staged)"
    actlib.check_pinned_root()
    named = {str(p.relative_to(root)).replace(os.sep, "/"): p for p in paths if p.exists()}
    candidates = sorted(set(named) | (removed or set()))
    if not candidates:
        return "nothing to commit"
    own_repo = (root / ".git").exists()
    left_note = ""
    add_tracked: list[str] = []
    add_new: list[str] = []
    rels = candidates
    if own_repo:
        tracked_names: set[str] = set()
        for group in _path_chunks(candidates):
            tracked_names |= set(_ls_names(root, group))
        tracked_dirs = {"/".join(parts[:i]) for parts in (n.split("/") for n in tracked_names)
                        for i in range(1, len(parts))}
        add_tracked = [rel for rel in candidates if rel in tracked_names or rel in tracked_dirs]
        # else: a removed path git does not track has nothing to commit
        untracked = [rel for rel in candidates if rel in named and rel not in add_tracked]
        dirs = [rel for rel in untracked if named[rel].is_dir()]
        loose = [rel for rel in untracked if rel not in dirs]
        scan = sorted(set(dirs) | {rel for rel in add_tracked if rel in named and named[rel].is_dir()})
        prefixes = tuple(f"{d}/" for d in scan)  # `ls-files -o` can also match a sibling such as `.act-local` for `.act`
        new_files: set[str] = set()
        ignored_new: set[str] = set()
        for group in _path_chunks(scan):
            new_files |= {n for n in _ls_names(root, group, "-o", "--exclude-standard") if n.startswith(prefixes)}
            ignored_new |= {n for n in _ls_names(root, group, "-o", "-i", "--exclude-standard")
                            if n.startswith(prefixes) and not _never_worth_naming(n)}
        ignored_loose = _git_ignored(root, loose) if loose else set()
        add_loose = [rel for rel in loose if rel not in ignored_loose]
        add_new = sorted(new_files | set(add_loose))
        # An untracked directory counts as one path once a new file under it is added.
        rels = sorted(set(add_tracked) | set(add_loose) | {d for d in dirs if any(n.startswith(f"{d}/") for n in new_files)})
        left_note = _left_out_note(sorted(ignored_new | ignored_loose))
    if not rels:
        return f"nothing to commit{left_note}"
    if plan:
        return f"would commit {len(rels)} path(s): {', '.join(rels)}{left_note}"
    if own_repo:
        if add_tracked:
            actlib.git_pathspec_stdin(["--literal-pathspecs", "add", "-u"], add_tracked, cwd=root)
        if add_new:
            actlib.git_pathspec_stdin(["--literal-pathspecs", "add"], add_new, cwd=root)
    else:
        actlib.git_pathspec_stdin(["--literal-pathspecs", "add"], rels, cwd=root)
    diff = _git(["diff", "--cached", "--no-renames", "--name-only", "-z"], cwd=root)
    staged = [name for name in diff.stdout.split("\0") if name]
    # The index may hold more than this run staged (the target repo's own work in progress). The
    # commit is limited to the run's own paths; foreign entries stay staged and are only named.
    own = [name for name in staged if any(name == rel or name.startswith(rel.rstrip("/") + "/") for rel in rels)]
    foreign = [name for name in staged if name not in own]
    note = left_note
    if foreign:
        shown = ", ".join(foreign[:5]) + (f" (+{len(foreign) - 5} more)" if len(foreign) > 5 else "")
        note += f"; left {len(foreign)} foreign staged path(s) staged: {shown}"
    if not own:
        return "nothing staged, no commit made" + note
    actlib.git_pathspec_stdin(["--literal-pathspecs", "commit", "-m", message], rels, cwd=root)
    sha = _git(["rev-parse", "--short", "HEAD"], cwd=root).stdout.strip()
    return f"committed {len(rels)} path(s) as {sha}{note}"


# ---------------------------------------------------------------------------
# Task for a docs scaffold that stays English (`R-work-language`)
# ---------------------------------------------------------------------------

def step_translate_note(root: Path, plan: bool, cfg: ProjectConfig) -> tuple[Optional[Path], str]:
    """With a docs language other than English, the scaffold just written still carries the
    template's English text and its `act:default` mark — init has no model to translate it, so it
    files one task asking for that instead (work the assistant does itself is a task, never an inbox
    todo; entries.write_translate_note). Reads the language from the config.md actually
    on disk (docking onto a project keeps its own), falling back to the answer from step 1."""
    config_path = root / "docs" / "ai" / "config.md"
    docs_language = cfg["language_docs"]
    if not plan and config_path.is_file():
        docs_language = actlib.language_settings(actlib.read_config(root))[1]
    if actlib.is_english(docs_language):
        return None, ""
    if plan and not (root / "docs").is_dir():
        return None, f"would file a task: translate the docs scaffold into {docs_language}"
    dest = entries.write_translate_note(root, docs_language, plan)
    if dest is None:
        return None, f"docs scaffold: no `act:default` file left, or a translation task exists ({docs_language})"
    verb = "would create" if plan else "created"
    return dest, f"{_relative_label(dest, root)}: {verb} (docs scaffold still English, translate into {docs_language})"


def step_dependency_check_note(root: Path, plan: bool) -> tuple[Optional[Path], str]:
    """`dependency-check: once` (docs/ai/config.md § Dependencies) means the check "runs during
    setup and then only on demand" — this leaves the one-time inbox entry that turns that into an
    actual prompt to run `act-deps`, so `once` is not merely a stated intent. The skeleton default
    is `regularly`, which files nothing here (the session-start note covers it). Reads the value
    from the config.md this run just wrote (docking onto a project keeps its own value); a plan
    run without a config.md yet assumes the skeleton default, same fallback shape as
    step_translate_note."""
    config_path = root / "docs" / "ai" / "config.md"
    dependency_check = "regularly"
    if not plan and config_path.is_file():
        dependency_check = actlib.read_config().get("dependency-check", "regularly")
    if dependency_check.strip().lower() != "once":
        return None, ""
    if plan:
        return None, "would note in the inbox: check dependencies once (`act-deps`)"
    dest = entries.write_dependency_check_note(root, dependency_check, plan)
    if dest is None:
        return None, "dependency check: entry already exists"
    return dest, f"{_relative_label(dest, root)}: created (dependency-check: once — run `act-deps`)"


# ---------------------------------------------------------------------------
# Offer `security-check: deps` once a tool Art B could use is actually installed on
# this machine (never switch the value silently, see step_security_check_offer's own docstring).
# ---------------------------------------------------------------------------

SECURITY_CHECK_OFFER_NOTE_SUFFIX = "-security-check-deps.md"


def security_check_offer_note_parts(root: Path, tools: dict[str, str]) -> tuple[str, str]:
    """(title, body) of the todo offering `security-check: deps`."""
    language = actlib.docs_language(root)
    tool_list = ", ".join(sorted(tools))
    heading = actlib.localized(
        language,
        "Turn on the dependency-vulnerability check?",
        "Die Abhängigkeits-Sicherheitsprüfung einschalten?",
    )
    body = actlib.localized(
        language,
        f"`security-check` in `docs/ai/config.md` is `local` (the default): only Art A (dangerous "
        f"patterns) runs on commit. This machine already has {tool_list} installed, which Art B "
        "(a live dependency-vulnerability lookup, `.act/scripts/security_scan.py`) can use — set "
        "`security-check` to `deps` in `docs/ai/config.md` to turn it on (see that file's own "
        "`security-check` row for what it does and does not cover). Left as `local` until you "
        "decide — this note does not change the value itself.\n",
        f"`security-check` in `docs/ai/config.md` steht auf `local` (Vorgabe): nur Art A "
        f"(gefährliche Muster) läuft beim Commit. Auf dieser Maschine ist bereits {tool_list} "
        "installiert, was Art B (eine Live-Abfrage bekannter Abhängigkeits-Schwachstellen, "
        "`.act/scripts/security_scan.py`) nutzen kann — `security-check` in `docs/ai/config.md` "
        "auf `deps` setzen, um sie einzuschalten (siehe die `security-check`-Zeile dort für Umfang "
        "und Grenzen). Bleibt auf `local`, bis entschieden ist — dieser Hinweis ändert den Wert "
        "nicht selbst.\n",
    )
    return heading, body


def step_security_check_offer(root: Path, plan: bool) -> tuple[Optional[Path], str]:
    """`init` offers `security-check: deps` (never switches to it silently) once an
    installed tool actually matches a lock file this project has (2026-09-27 review, item 16: not
    merely "some tool from `TOOL_NAMES` is on PATH" -- a machine with npm installed but no
    `package-lock.json` here has nothing Art B could use yet) — an inbox note, the same
    non-interactive shape `step_dependency_check_note` already uses for its own one-time ask, since
    `init.py` never prompts on its own (`actlib.is_interactive()` reads false from the assistant's
    own Bash tool). Only while the project's own `security-check` value is still the skeleton
    default `local` — a project that already chose `off`/`deps`/`full` for itself is never
    second-guessed here. A plan run without a config.md yet, one with no lock file at all, or one
    whose scan turns up nothing installed for the lock files it does have, offers/notes nothing.
    Files the todo through `entries.create_todo`, the one way a tool writes a todo (it gets an id
    in solo mode like any other)."""
    config_path = root / "docs" / "ai" / "config.md"
    security_check = "local"
    if not plan and config_path.is_file():
        security_check = actlib.read_config().get("security-check", "local")
    if security_check.strip().lower() != "local":
        return None, ""
    try:
        lock_files = security_scan.detect_lock_files(root)
    except OSError as exc:
        print(f"[act] security-check offer: could not scan for lock files ({exc})", file=sys.stderr)
        lock_files = {}
    if not lock_files:
        return None, ""
    try:
        tools = security_scan.available_tools()
    except OSError as exc:
        print(f"[act] security-check offer: could not detect installed tools ({exc})", file=sys.stderr)
        tools = {}
    relevant: dict[str, str] = {}
    if "osv-scanner" in tools:
        relevant["osv-scanner"] = tools["osv-scanner"]
    if "npm" in lock_files and "npm" in tools:
        relevant["npm"] = tools["npm"]
    if "pnpm" in lock_files and "pnpm" in tools:
        relevant["pnpm"] = tools["pnpm"]
    if "composer" in lock_files and "composer" in tools:
        relevant["composer"] = tools["composer"]
    if "pip-audit" in tools and any(
        path.name in security_scan.PIP_AUDIT_LOCK_NAMES for path in lock_files.get("python", [])
    ):
        relevant["pip-audit"] = tools["pip-audit"]
    if not relevant:
        return None, ""
    if plan:
        return None, "would note in the inbox: offer security-check: deps (a tool is installed)"
    inbox = root / actlib.INBOX_DIR
    if inbox.is_dir() and any(inbox.glob(f"*{SECURITY_CHECK_OFFER_NOTE_SUFFIX}")):
        return None, "security-check offer: entry already exists"
    title, body = security_check_offer_note_parts(root, relevant)
    dest = entries.create_todo(root, title, body, slug="security-check-deps")[0]
    return dest, (f"{_relative_label(dest, root)}: created (security-check: deps offer — "
                  f"{', '.join(sorted(relevant))} installed)")


# ---------------------------------------------------------------------------
# Inbox note for open points
# ---------------------------------------------------------------------------

# Markers of an existing project (its own docs, or another AI tool's files) that init.py itself
# never merges -- act-adopt does that. Checked in --target mode only: in-place
# runs happen inside the template checkout itself, which has none of these yet.
_ADOPT_HINT_MARKERS = ("docs", "AGENTS.md", "CLAUDE.md", ".claude", "AI-CONFIG.md")


def _existing_project_hint(root: Path, source_act: Path) -> str | None:
    """`source_act` is the .act/ this run is executing from (the template checkout or a project):
    the hint points at the act-adopt skill file there, not at a path that may not exist under `root`."""
    # adopt.py --apply writes its own state file at this fixed path *before* it shells out to
    # init.py --target (its ADOPT_DIR + "state.json") -- if it is already there, this run came from
    # act-adopt itself, and telling act-adopt to see act-adopt would be circular noise (review
    # a review finding). Not a flag or an env var: adopt.py has neither, and this marker it already writes
    # says the same thing without touching adopt.py at all. The one edge case this misses -- a
    # stale state.json left over from an earlier, unrelated adopt attempt -- just suppresses a hint
    # that would have been wrong for a different reason anyway (the project *is* mid-adoption).
    if (root / ".act-local" / "adopt" / "state.json").exists():
        return None
    found = [name for name in _ADOPT_HINT_MARKERS if (root / name).exists()]
    if not found:
        return None
    skill_path = source_act / "skills" / "act-adopt" / "SKILL.md"
    return (
        f"  target already has {', '.join(found)} -- see {skill_path} to fold an existing project's "
        "docs/AI-tool files in instead of starting from a bare skeleton"
    )


def _write_inbox_note(root: Path, owner: str, notes: list[str], plan: bool) -> Path | None:
    # Each note asks the owner to look at (and often fix) something init.py could not decide on
    # its own -- an action, not just a read -- so `kind: todo`, never `report`. A second run before this one is answered reuses the
    # same file (matched by the fixed "init-notes" slug) instead of adding another -- but only
    # while that file is still open or answered; a `done` one (already acted on) never blocks a
    # fresh note silently.
    if not notes:
        return None
    inbox_dir = root / actlib.INBOX_DIR
    # any name form: "U<n>-init-notes.md", an older "todo-<stamp>-init-notes.md", a team-mode name
    # awaiting its id, or a collision-numbered one ("...-init-notes-2.md")
    existing = sorted(inbox_dir.glob("*-init-notes*.md")) if inbox_dir.is_dir() else []
    blocking = None
    for candidate in existing:
        try:
            text = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        match = re.search(r"(?im)^status:\s*(.*?)\s*$", actlib.header_block(text))
        status = match.group(1).strip() if match else "open"  # no status field: treat as open
        if status in ("open", "answered"):
            blocking = candidate
    if blocking is not None:
        return None if plan else blocking
    if plan:
        return None
    title = actlib.localized(
        actlib.docs_language(root),
        "Open points from `init.py` (non-interactive run)",
        "Offene Punkte von `init.py` (nicht-interaktiver Lauf)",
    )
    body = "\n".join(f"- {note}" for note in notes) + "\n"
    # a name collision (a `done` one with the same id/stamp) is numbered by create_entry, never overwritten
    return entries.create_todo(
        root, title, body, slug="init-notes", recipient=actlib.identity_slug(owner)
    )[0]


# ---------------------------------------------------------------------------
# `init.py --profile` inside a project that is already set up (the "catch up" path)
# ---------------------------------------------------------------------------

def run_profile_only(root: Path, plan: bool, interactive: bool, no_commit: bool, reason: str) -> int:
    """What `init.py --profile` does inside a project that already went through init (no
    `--target`; main() lands here instead of refusing): the owner
    profile a non-interactive first run only left a todo for is applied now, and nothing else
    happens. Exactly one step -- step_owner_profile with `auto_apply` (entries shown, applied
    without a question, whatever needs a verdict goes to the settings inbox) -- then a commit of
    the paths that step wrote plus its own inbox note, if any. Nothing of a full run: no step 2
    (the branch rename and orphan rebuild the guard in main() exists to prevent), no bridges, no
    skeleton, no lock, and no rewrite of the lock's generated hashes either -- a docs/ai/local/rules.md the
    profile changed then no longer matches its recorded hash, which is exactly the "edited locally,
    left alone" state the session-start bridge refresh preserves (checks/session.py
    _refresh_bridges); re-recording the hash would hand the file back to that refresh."""
    print(f"[act] --profile: {reason} -> owner-profile step only, nothing else is touched")
    notes: list[str] = []
    summary, written_paths = step_owner_profile(root, plan, interactive, True, True, notes)
    print(f"  {summary}")
    owner = actlib.read_config().get("owner", "").strip() or "unknown"
    inbox_path = _write_inbox_note(root, owner, notes, plan)
    commit_paths = list(written_paths)
    if inbox_path is not None:
        commit_paths.append(inbox_path)
    print(f"  {step_commit(root, plan, no_commit, commit_paths, message=PROFILE_COMMIT_MESSAGE)}")
    if notes:
        print(f"[act] done - {len(notes)} open point(s) " + ("would go to" if plan else "left in") + " docs/ai/inbox/")
    else:
        print("[act] done - no open points")
    return 0


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, Optional[str], frozenset[str]]:
    """The command line: (arguments, the `--methods` answer or None, the `--carry` categories)."""
    parser = argparse.ArgumentParser(
        description="Turn a template checkout into a project, or dock onto an existing directory "
                    "(--target). Inside a project that is already set up, only --profile runs (see "
                    "there); bringing .act/ up to date is update.py's job.",
    )
    parser.add_argument("--target", help="create/dock in this directory instead of the current checkout")
    parser.add_argument("--plan", action="store_true", help="show what would happen, change nothing")
    parser.add_argument("--non-interactive", action="store_true", help="never prompt; take defaults, log open points to the inbox")
    parser.add_argument("--no-commit", action="store_true", help="do everything except the final commit")
    parser.add_argument("--no-local", action="store_true",
                        help="--target only: don't carry over the source checkout's own rule/coding-rule "
                             "deviations and docs/ai/local/ (same as --carry none)")
    parser.add_argument("--carry", metavar="LIST",
                        help="--target only: what to carry over from the source project, comma-separated "
                             "(default all): skills (own skills), rules (## Own rules), exceptions (rule "
                             "groups switched off, with reason), overrides (`replaces` lines and the other "
                             "docs/ai/local/ files: rule, script, checklist overrides), topics "
                             "(docs/ai/local/rules/topics/), agents (own roles in docs/ai/local/agents/ "
                             "and own lines in the role bridges), packages (the source's active packages, "
                             "carried resting: folder and zip, no lock entry; `/act-packages add <id>` "
                             "activates each); none = nothing")
    parser.add_argument("--no-profile", action="store_true",
                        help="don't offer the owner profile at %%APPDATA%%\\act\\settings.md / "
                             "~/.config/act/settings.md (on by default)")
    parser.add_argument("--profile", action="store_true",
                        help="apply the owner profile without asking (its entries are shown first). "
                             "Inside a project that is already set up (no --target) this is the only "
                             "step that runs -- nothing else is touched, only what it wrote is "
                             "committed ('catch up' path after a non-interactive first "
                             "run); in a fresh clone or with --target it is part of the full run")
    parser.add_argument("--language-docs", metavar="CODE",
                        help="language of docs/ (e.g. de) instead of asking; default en (R-work-language)")
    parser.add_argument("--language-chat", metavar="CODE",
                        help="chat language (a code, or auto = follow the owner's messages) instead of asking")
    parser.add_argument("--update-channel", choices=UPDATE_CHANNELS, metavar="{release,latest}",
                        help="what act-update follows: release = newest stable release tag (default), "
                             "latest = tip of the template's default branch; instead of asking")
    parser.add_argument("--methods", metavar="LIST",
                        help="working methods to switch on (names from .act/methods/, comma-separated, or none) "
                             "instead of asking; default none")
    parser.add_argument("--scope", choices=act_profile.PROFILES, metavar="{minimal,standard,full}",
                        help="the scope profile of a new project (docs/ai/config.md § Scope) instead of the "
                             "detected one: full for a web project, standard for any other")
    args = parser.parse_args(argv)
    methods_given: Optional[str] = None
    if args.methods is not None:
        methods_given = parse_methods_answer(args.methods)
        if methods_given is None:
            parser.error(f"--methods {args.methods!r}: not a method of this template; "
                         f"known: {', '.join(_template_methods()) or 'none'}, or none")
    if args.profile and args.no_profile:
        parser.error("--profile and --no-profile contradict each other")
    if args.no_local and args.carry is not None:
        parser.error("--no-local and --carry contradict each other (--no-local is --carry none)")
    if args.carry is not None and args.target is None:
        parser.error("--carry only goes with --target (it takes over from the project this runs from)")
    try:
        carry = parse_carry(args.carry, args.no_local)
    except ValueError as exc:
        parser.error(str(exc))
    return args, methods_given, carry


def _warn_dirty_source(source_root: Path) -> None:
    """Warns (stdout, one line) when the template checkout `.act/` is copied from has changed, new or
    deleted files under `.act/`: the copy is made from the working tree, but the lock names `HEAD`.
    Checked only where the lock does name `HEAD` (a checkout with its own `.git` and no `.act-lock.json`;
    see `_checkout_template_ref_with_note`). Ignored files and anything outside `.act/` do not count.
    A git that is missing, slower than 30 s or fails gives one `[act] note:` line, never an abort."""
    if (source_root / ".act-lock.json").is_file() or not (source_root / ".git").exists():
        return
    try:
        done = subprocess.run(
            ["git", "-C", str(source_root), "status", "--porcelain", "-z", "--untracked-files=all", "--", ".act"],
            capture_output=True, check=False, timeout=30)
        short = subprocess.run(["git", "-C", str(source_root), "rev-parse", "--short", "HEAD"],
                               capture_output=True, check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"[act] note: could not check the template checkout for changes under .act/ ({type(exc).__name__}: {exc})")
        return
    if done.returncode != 0:
        reason = " ".join(done.stderr.decode("utf-8", errors="replace").split())[-200:]
        print(f"[act] note: could not check the template checkout for changes under .act/ "
              f"(git status exited {done.returncode}: {reason})")
        return
    paths: list[str] = []
    entries = done.stdout.decode("utf-8", errors="replace").split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in "RC" or entry[1] in "RC":  # a rename or copy is followed by its old path as an entry of its own
            index += 1
    if not paths:
        return
    head = short.stdout.decode("utf-8", errors="replace").strip() if short.returncode == 0 else ""
    shown = ", ".join(paths[:5]) + (f" ... and {len(paths) - 5} more" if len(paths) > 5 else "")
    # the paths come last: adopt.py cuts each line of this output at 200 characters
    print("[act] warning: the lock names HEAD" + (f" ({head})" if head else "") + f", which does not contain {len(paths)} "
          f"changed, new or deleted file(s) under .act/ of the template checkout, copied as they are: {shown}")


def _enter_target(args: argparse.Namespace, plan: bool, source_act: Path) -> Path:
    """`--target` mode: refuses the project's own root, creates the directory and copies `.act/`
    into it; returns the target root (the process changes into it unless `plan`). Before the copy it
    warns when the template checkout has uncommitted changes under `.act/` (`_warn_dirty_source`)."""
    root = Path(args.target).resolve()
    refusal = own_root_refusal(Path(args.target), source_act.parent)
    if refusal:
        print(f"init.py: {refusal}", file=sys.stderr)
        sys.exit(1)
    print(f"[act] target mode: {root}")
    if not root.exists():
        print("  creating target directory" + (" (plan)" if plan else ""))
        if not plan:
            root.mkdir(parents=True)
    else:
        hint = _existing_project_hint(root, source_act)
        if hint:
            print(hint)
    act_dest = root / ".act"
    if act_dest.resolve() != source_act.resolve():
        if act_dest.exists():
            print("  .act/ already present in target, left unchanged")
        else:
            _warn_dirty_source(source_act.parent)
            print("  copying .act/ into target" + (" (plan)" if plan else ""))
            if not plan:
                shutil.copytree(source_act, act_dest,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
    if not plan:
        os.chdir(root)
        actlib.pin_root(root)
    # A plan run against a target that doesn't exist yet: nothing on disk to resolve against, so
    # later steps only report what they would do with the given config.
    return root


def _enter_in_place(args: argparse.Namespace, plan: bool) -> tuple[Path, Optional[int]]:
    """In-place mode (the current checkout becomes the project): (root, None) to carry on, or
    (root, exit code) when the run ends here -- a plan that would be refused, or the owner-profile
    catch-up of a project that is already set up. A refusal exits with 1."""
    root = actlib.repo_root()
    if not plan:
        os.chdir(root)
        actlib.pin_root(root)

    # Refuse before asking anything -- when this checkout is the template's own
    # development checkout, never a project to build in place, this has to be caught before
    # step_config's own questions (step 1), not only once step_git_in_place (step 2) runs --
    # otherwise a refusal still means the owner was asked project name/owner/stack first for
    # nothing. Read-only, so a refusal leaves the clone exactly as it was found.
    dev_reason = _template_dev_checkout_reason(root)
    if dev_reason:
        marker_present = (root / ".act-local" / "template-dev").exists()
        advice = "run with '--target <dir>' to build a project (or a throwaway probe) elsewhere"
        if marker_present:
            advice += (
                ", or delete '.act-local/template-dev' if this really is a fresh clone meant "
                "to become a project"
            )
        if plan:
            print(
                f"[act] repository already present; would refuse to run in place ({dev_reason}); "
                f"'origin' and the current branch would be left unchanged; {advice}"
            )
            return root, 0
        print(
            f"init.py: {dev_reason} -- refusing to run in place; 'origin' and the current "
            f"branch are left unchanged; {advice}",
            file=sys.stderr,
        )
        sys.exit(1)

    # A project that already went through init -- its own
    # .act-lock.json (step 9) or docs/ai/config.md (step 6) is there -- is never "a clone to
    # turn into a project" again. Step 2 would rename its current branch to 'template' and
    # rebuild 'main' as an orphan with none of the project's own history on it; the check
    # above cannot catch this (a project is neither the dev checkout nor a multi-worktree
    # repository). Refused here, read-only, before step_config's questions -- with one
    # deliberate exception: `--profile`, the "catch up" path, runs the owner-profile
    # step alone (run_profile_only) and nothing else.
    set_up_reason = _set_up_project_reason(root)
    if set_up_reason:
        if args.profile:
            return root, run_profile_only(root, plan, actlib.is_interactive() and not plan, args.no_commit, set_up_reason)
        consequence = (
            "step 2 would rename the current branch to 'template' and rebuild 'main' as an "
            "orphan branch without this project's own history"
        )
        advice = (
            "to apply the owner profile here, run 'init.py --profile' (in a set-up project only "
            "that step runs); to bring .act/ up to date, run 'python .act/scripts/update.py'; "
            "to build a new project from this one, run 'init.py --target <dir>'"
        )
        if plan:
            print(f"[act] {set_up_reason}; would refuse to run in place ({consequence}); nothing changed; {advice}")
            return root, 0
        print(
            f"init.py: {set_up_reason} -- refusing to run in place: {consequence}; nothing was "
            f"changed; {advice}",
            file=sys.stderr,
        )
        sys.exit(1)
    return root, None


def _step_config_report(root: Path, plan: bool, interactive: bool, notes: list[str], args: argparse.Namespace,
                        methods_given: Optional[str], source_act: Path) -> ProjectConfig:
    """Step 1: collect the config and print it."""
    cfg = step_config(root, interactive, notes,
                      {"language-docs": args.language_docs, "language-chat": args.language_chat},
                      args.update_channel, methods_given, args.scope)
    if not (root / "docs" / "ai" / "config.md").is_file() and cfg["update_channel"] == "release":
        release_note = _clone_release_note(source_act.parent)
        if release_note:
            notes.append(release_note)
    # `--plan` never prompts (`interactive` above is already False for it), so `feedback_mode` is
    # always the default "confirm" here even when a real (non-plan) run at a real terminal would
    # ask -- say that honestly instead of implying "confirm" is the actual answer. Docking
    # `--target` onto a project that already has docs/ai/config.md is unaffected: it would not ask
    # either way (see _ask_feedback_mode), so no relabeling there.
    feedback_display = repr(cfg["feedback_mode"])
    if plan and actlib.is_interactive() and not (root / "docs" / "ai" / "config.md").is_file():
        feedback_display = "'would ask (interactive)'"
    _print_step(
        1,
        f"config: name={cfg['name']!r}, owner={cfg['owner']!r}, language-chat={cfg['language_chat']!r}, "
        f"language-docs={cfg['language_docs']!r}, "
        f"stack={cfg['stack']!r}, tools={cfg['tools']}, mode={cfg['mode']!r}, "
        f"feedback={feedback_display}, update-channel={cfg.get('update_channel', 'release')!r}, "
        f"profile={cfg['profile']!r} (suggested, change it in docs/ai/config.md)",
    )
    return cfg


class _GitOutcome(NamedTuple):
    """What step 2 hands the later steps. The last three fields only mean something in place."""
    template_origin: str
    template_commit: str
    verify_commit: str
    orphan_rebuilt: bool
    can_delete_old_branch: bool
    old_branch_tip: str


def _step_git(root: Path, plan: bool, is_target: bool, source_act: Path, notes: list[str]) -> _GitOutcome:
    """Step 2, one function per mode (step_git_target / step_git_in_place); prints the step."""
    if is_target:
        summary, template_origin, template_commit = step_git_target(root, plan, source_act)
        _print_step(2, summary)
        return _GitOutcome(template_origin, template_commit, template_commit, False, False, "")
    git_result = step_git_in_place(root, plan)
    _print_step(2, git_result.summary)
    if git_result.orphan_rebuilt and not git_result.can_delete_old_branch:
        notes.append(
            f"The old branch 'template' was kept -- {git_result.keep_old_branch_reason}. "
            "Review it, fold anything worth keeping into 'main', or delete it yourself "
            "once you're sure (`git branch -D template`)."
        )
    return _GitOutcome(git_result.template_source, git_result.template_commit, git_result.verify_commit,
                       git_result.orphan_rebuilt, git_result.can_delete_old_branch, git_result.old_branch_tip)


class _Materialized(NamedTuple):
    """What step 6 hands the later steps."""
    messages: list[str]
    generated: dict
    generated_hashes: dict
    touched_bridges: list
    copies: dict
    pending_booking: dict
    note_paths: list[Path]  # translate / dependency-check / security-offer entries, each only when written
    imported_paths: list[Path]


def _step_materialize_all(root: Path, plan: bool, interactive: bool, cfg: ProjectConfig, notes: list[str],
                          args: argparse.Namespace, carry: frozenset[str], source_act: Path, is_target: bool,
                          selected_bridges, verify_commit: str) -> _Materialized:
    """Step 6: skeleton, bridges and copies, the three offer notes, then the carry-over from the
    source project and owner profile (--target) or the owner profile alone (in place)."""
    # Whether the target already had its own docs/ai/local/rules.md / coding_rules.md *before*
    # this run -- captured here, before step_materialize can create either from the skeleton, so
    # `_carry_over_area` only ever touches a file this run itself materialized, never a docked
    # project's own already-established checkbox choices.
    dest_was_preexisting = {
        area.project_file: (root / area.project_file).is_file()
        for area in (rules.AREAS["core"], rules.AREAS["coding"])
    } if is_target else {}

    pending_booking: dict = {}  # the settings.json booking, written with step 9's lock (not earlier)
    materialize_messages, generated, touched_bridges, copies = step_materialize(
        root, plan, cfg, selected_bridges, notes, is_target=is_target, template_commit=verify_commit,
        pending_booking=pending_booking,
    )
    # Fingerprint of every generated bridge exactly as written -- taken now, before this step's
    # carry-over below (Weg C / owner profile) may edit docs/ai/local/rules.md or coding_rules.md; step 9
    # records these instead of re-hashing the edited files (see step_lock_and_cache). Besides that
    # carry-over only the working-methods step (`step_methods`, after step 8) edits a generated file --
    # the methods section of docs/project/coding_rules.md; step 7 writes .gitignore/.gitattributes,
    # step 8 README.md/CHANGELOG.md/LICENSE only.
    generated_hashes = {rel: actlib.generated_hash(path) for rel, path in generated.items() if path.is_file()}
    note_paths: list[Path] = []
    offers = (step_translate_note(root, plan, cfg), step_dependency_check_note(root, plan),
              step_security_check_offer(root, plan))
    for offer_path, offer_message in offers:
        if offer_message:
            materialize_messages.append(offer_message)
        if offer_path is not None and not plan:
            note_paths.append(offer_path)
    imported_paths: list[Path] = []
    if is_target:
        combined_summary, combined_paths = step_source_and_profile(
            root, plan, interactive, source_act.parent, carry, not args.no_profile,
            args.profile, dest_was_preexisting, notes,
        )
        if combined_summary:
            materialize_messages.append(combined_summary)
        imported_paths.extend(combined_paths)
    else:
        profile_summary, profile_paths = step_owner_profile(
            root, plan, interactive, not args.no_profile, args.profile, notes,
        )
        materialize_messages.append(profile_summary)
        imported_paths.extend(profile_paths)
    return _Materialized(materialize_messages, generated, generated_hashes, touched_bridges, copies,
                         pending_booking, note_paths, imported_paths)


def _step_own_files_target(root: Path, plan: bool, cfg: ProjectConfig) -> list[Path]:
    """Step 8 with `--target`: nothing of the template's own to decide, only the project README (when the root has
    none) and the project changelog. Returns the root files for the commit."""
    readme_path, readme_message = step_project_readme(root, plan, cfg)
    changelog_path, changelog_message = step_project_changelog(root, plan)
    _print_step(8, "template's own files skipped in --target mode (docking onto an existing project, nothing of the "
                f"template's own to decide); {readme_message}; {changelog_message}")
    return [path for path in (readme_path, changelog_path) if path is not None]


def _step_own_files_in_place(root: Path, plan: bool, interactive: bool, cfg: ProjectConfig, verify_commit: str,
                             notes: list[str]) -> list[Path]:
    """Step 8 in place: retire the template's own README(s), CHANGELOG.md, LICENSE and community
    files. Returns the root files for the commit.

    README.md/CHANGELOG.md/LICENSE at the repo root, whatever this step did with them (replaced,
    removed, kept as-is, or left as the project's own) -- always re-added to the new commit if still
    there: step 2's orphan rebuild of 'main' drops every path from the index, including these, so
    leaving them out of the commit paths would leave them as untracked residue after step 10's
    pathspec commit even though nothing about them needs a human decision (found in a probe,
    tests/probes/t76-bootstrap; --target never touches them)."""
    own_files_message = step_own_files(root, plan, interactive, cfg, verify_commit, notes)
    changelog_path, changelog_message = step_project_changelog(
        root, plan, template_one_goes="CHANGELOG.md would be removed" in own_files_message)
    own_files_message += "; " + changelog_message
    _print_step(8, own_files_message)
    # Under --plan nothing is removed yet: a file step 8 only *would* remove is no commit path,
    # or step 10's preview would list a file step 8 just announced as gone.
    planned_removals = {
        part.split(" ", 1)[0] for part in own_files_message.split("; ") if " would be removed" in part
    }
    own_root_files = [
        p for p in (root / "README.md", root / "CHANGELOG.md", root / "LICENSE", root / ".github" / "README.md",
                    *(root / rel for rel in _community_files(root)))
        if p.is_file() and p.relative_to(root).as_posix() not in planned_removals
    ]
    if plan and changelog_message.startswith("CHANGELOG.md would be created"):
        own_root_files.append(root / "CHANGELOG.md")  # the template's one goes, the project's new one replaces it
    # An untracked file under .github/ with no template marker is the project's own: init never owned
    # it, so it is not committed here -- but it would otherwise sit there untracked without a word.
    # A file the clone already tracks (detached-HEAD route) is in history anyway, so it is not named.
    own_set = {p.relative_to(root).as_posix() for p in own_root_files}
    # the Copilot agent files step 6 wrote under .github/agents/ are the project's bridges, committed with them
    own_set |= set(agent_bridge_targets(root, cfg["tools"])) | set(agent_bridge_variant_targets(root, cfg["tools"]))
    if actlib.copilot_hooks_wanted(cfg["tools"]):
        own_set.add(actlib.COPILOT_HOOKS_FILE)  # step 6 wrote the template's hooks for Copilot (.github/hooks/act.json)
    tracked_now = set(_git(["ls-files", "-z", "--", ".github"], cwd=root, check=False).stdout.split("\0"))
    unmarked = sorted(
        p.relative_to(root).as_posix() for p in (root / ".github").rglob("*")
        if p.is_file() and p.relative_to(root).as_posix() not in own_set
        and not rules.is_copy_path(p.relative_to(root).as_posix())  # the coding-set copies are written after this step
        and p.relative_to(root).as_posix() not in planned_removals
        and p.relative_to(root).as_posix() not in tracked_now
    ) if (root / ".github").is_dir() else []
    if unmarked:
        verb = "would be left out of" if plan else "were left out of"
        notes.append(
            f"Files under .github/ that are not the template's own {verb} the first commit: "
            + ", ".join(unmarked) + ". Add them yourself (`git add`) if they belong to the project."
        )
    return own_root_files


def main(argv: list[str]) -> int:
    return actlib.run_pinned("init.py", lambda: _run(argv))


def _run(argv: list[str]) -> int:
    # Step output can carry an em dash (e.g. the coding-rules summary in step 6); on Windows,
    # stdout/stderr otherwise default to the console's legacy code page instead of UTF-8, which
    # would corrupt it. Same fix as .act/scripts/rules.py.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    args, methods_given, carry = _parse_args(argv)
    plan = args.plan
    source_act = Path(__file__).resolve().parent.parent  # .act/
    is_target = args.target is not None
    if is_target:
        root = _enter_target(args, plan, source_act)
    else:
        root, exit_code = _enter_in_place(args, plan)
        if exit_code is not None:
            return exit_code

    interactive = actlib.is_interactive() and not plan
    notes: list[str] = []
    # Before any step can write the lock: only a project without one is fresh (step 9).
    lock_existed_before = (root / ".act-lock.json").exists()
    # Whether docs/ai/local/rules.md is this run's own work (step 9 records what it was offered).
    rules_md_existed_before = (root / rules.AREAS["core"].project_file).is_file()

    cfg = _step_config_report(root, plan, interactive, notes, args, methods_given, source_act)
    git = _step_git(root, plan, is_target, source_act, notes)
    if not plan:
        actlib.pin_root(root, own_git=True)  # step 2 leaves every project with a .git of its own
        actlib.check_pinned_root()
    _print_step(3, step_identity(root, plan, interactive, notes))
    _print_step(4, f"{step_workspace_identity(root, plan, cfg['owner'])}; {step_import_folder(root, plan)}")
    selected_bridges, thin_summary = step_thin_bridges(cfg["tools"])
    _print_step(5, thin_summary)

    # Tracked files already missing before steps 6 and 8 run: whatever is missing afterwards and was not
    # before is a deletion of this run's own, and goes into step 10's commit.
    missing_before = _tracked_but_missing(root) if not is_target and not plan else set()

    mat = _step_materialize_all(root, plan, interactive, cfg, notes, args, carry, source_act, is_target,
                                selected_bridges, git.verify_commit)
    _print_step(6, "; ".join(mat.messages))

    gitfiles_messages, touched_gitfiles = step_git_files(root, plan)
    _print_step(7, "; ".join(gitfiles_messages))

    if is_target:
        own_root_files = _step_own_files_target(root, plan, cfg)
    else:
        own_root_files = _step_own_files_in_place(root, plan, interactive, cfg, git.verify_commit, notes)

    try:
        methods_line = step_methods(root, plan, cfg.get("methods", METHODS_DEFAULT), methods_given is not None)
        if methods_line:
            print(f"[act]   {methods_line}")
    except (OSError, UnicodeDecodeError) as exc:
        notes.append(f"Working methods were not entered ({exc.__class__.__name__}: {exc}); "
                     f"run {rules.SYNC_METHODS_COMMAND} after fixing docs/ai/config.md.")
    copies_line, copies_paths, copies_hashes = step_coding_copies(root, plan, cfg["tools"])
    if copies_line:
        print(f"[act]   {copies_line}")
    mat.generated_hashes.update(copies_hashes)  # the lock's `generated` map is written whole by step 9
    _print_step(9, step_lock_and_cache(root, plan, git.template_origin, git.template_commit, mat.generated, mat.copies,
                                        mat.generated_hashes,
                                        lock_existed_before=lock_existed_before,
                                        rules_md_existed_before=rules_md_existed_before,
                                        settings_booking=mat.pending_booking.get("booking")))

    packages_summary, package_paths = step_packages(root, plan, source_act.parent if is_target else None, carry, notes)
    if packages_summary:
        print(f"[act]   packages: {packages_summary}")
    inbox_path = _write_inbox_note(root, cfg["owner"], notes, plan)
    commit_paths = [
        root / ".act", root / ".act-lock.json", *mat.touched_bridges, *touched_gitfiles, *own_root_files, *copies_paths,
        # Weg C (docs/ai/local/ copy) and the owner-profile import (scripts/checklists/agents/
        # skills + their tool bridges) each report exactly the paths they wrote -- never a
        # whole-directory add (`docs/ai/local`, `.claude`, `.agents`), which would sweep in
        # anything else already sitting there, including a target's own untracked files.
        *mat.imported_paths, *package_paths,
    ]
    if inbox_path is not None:
        commit_paths.append(inbox_path)
    commit_paths.extend(mat.note_paths)
    removed_by_run = (_tracked_but_missing(root) - missing_before) if not is_target and not plan else set()
    commit_message = step_commit(root, plan, args.no_commit, commit_paths, removed=removed_by_run)
    # The old 'template' branch is only ever removed once a real commit landed on the new 'main'
    # (never under --plan, --no-commit, or a run that had nothing to commit) *and*
    # can_delete_old_branch held (a review finding) -- see _remove_old_template_branch
    # and step_git_in_place/_old_branch_disposition.
    commit_landed = commit_message.startswith("committed") or (plan and commit_message.startswith("would commit"))
    if git.orphan_rebuilt and git.can_delete_old_branch and not is_target and not args.no_commit and commit_landed:
        commit_message += f"; {_remove_old_template_branch(root, plan, git.old_branch_tip)}"
    _print_step(10, commit_message)

    lint_hint = actlib.lint_exclusion_hint(root)
    if lint_hint:
        print(lint_hint)
    if notes:
        print(f"[act] done - {len(notes)} open point(s) " + ("would go to" if plan else "left in") + " docs/ai/inbox/")
    else:
        print("[act] done - no open points")
    return 0


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main(sys.argv[1:]))
