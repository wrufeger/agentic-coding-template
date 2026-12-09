#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Gets a package, reads it and makes it active or inactive: validates a package folder or zip against the
#          template and prints what installing it would do, fetches a package zip with its signature into
#          `.act-local/packages/`, installs a package (`add`; `install` fetches and adds in one flow, `update` does it for
#          every installed package with a newer version, with one plan and one code) and takes it out again (`remove`). A package brings
#          rules, coding sets, skills, roles, topics, scripts and check modules into a project on the template
#          (format: `.act/formats/package.md`). The safe half of getting one lives here: a zip or folder is copied
#          into a fresh staging folder (`.act-local/packages/.staging/`) after every safety check, its origin is
#          read from a signature (`ssh-keygen -Y verify`, keys in `.act/package-signers`) and `packages-unverified`
#          decides whether an unverified one is admitted. `add` and `remove` always show the plan and a diff of every
#          project file first and write only with an explicit `--yes` and a code; what a package changes is derived
#          by `package_load.py` from the lock's record, so `remove` restores the project byte for byte. Only `add
#          --yes`, `install --yes` and `update --yes` run a package's `install.py`; plan, fetch, list, remove and every session-start path never do. It
#          also lists the packages the lock records (`.act-lock.json`, key `packages`, helpers in actlib.py) and the
#          folders resting under `.act-local/packages/`, naming a package that is broken (its folder is missing or a
#          file differs from the lock) with the fix. `settings` shows or sets the answers to the questions of a package's
#          `## settings` section: one row per key in a block of its own below the table of § Packages in
#          docs/ai/config.md (`remove --yes` drops the block, an update drops rows the new version no longer asks).
# Usage:
#   python .act/scripts/packages.py plan <zip|folder>       # stage, check origin and admission, print the plan
#   python .act/scripts/packages.py fetch <id> [--source <place>]   # download zip and signature of a package
#   python .act/scripts/packages.py index [--source <place>] [--json]   # what the first source's index.json lists
#   python .act/scripts/packages.py add <zip|folder|id> [--yes <code>]   # show plan and diff; with --yes install
#   python .act/scripts/packages.py install <id> [--source <place>] [--yes <code>]   # fetch (or take a local source) and add
#   python .act/scripts/packages.py update [--yes <code>]   # one plan and one code for every package with a newer version
#   python .act/scripts/packages.py remove <id> [--keep] [--despite-uses] [--yes <id>]   # show the diff; --yes takes it out
#   python .act/scripts/packages.py list [--source <place>]   # table: installed, available, update, origin; resting folders
#   python .act/scripts/packages.py settings <id> [<key>=<value> ...]   # show or set a package's settings
# Output format:
#   plan, valid:   a head (package, license, tools, contains-code, sha256, contents), `origin: <state> (<why>)`
#                  and `admitted: yes|no (<why>)`, one line per file (`pre|post|root <path> -> <effect>`), one
#                  line per config line (disables, asks, config line), a closing line saying nothing was
#                  written; exit 0 (the plan is information: `admitted: no` does not change the exit code).
#   plan, refused: `refused: <source>` and one `- <reason>` line per reason (all of them, not only the
#                  first) on stderr; exit 1. The staging folder is removed either way, nothing else is written.
#   fetch:         `fetch: <id> <version> from <source>`, one line per file (wrote, replaced, unchanged) and
#                  `origin: <state> (<why>)`; exit 0. It records the zip's source, sha256 and day in
#                  `.act-local/packages/fetched.json` (per zip name): a zip or folder that is not listed there with the
#                  same sha256 is local, and so is a zip fetched from a source folder the owner named (only an `https://`
#                  source is the release). A source that cannot deliver, a refused index or a bad
#                  signature: reasons on stderr, exit 1. A time-out aborts with a message and writes nothing.
#   index:         reads `index.json` of the first source of `packages-sources` (or `--source`) that answers, with the
#                  rules of `fetch` (https or a local folder, no UNC, time and size limits; a bad file is refused and
#                  the next source is tried, a time-out aborts), and prints `index: <source>` and one line per package:
#                  id, version, the mark `active <version>` / `resting` as `list` knows them, and where the index has
#                  them `contents` (first line), `tools`, `stack` and `RED <reason>`; `--json` prints the same as JSON.
#                  Writes nothing. Exit 0, 1 when no source delivers a good index or the lock cannot be read.
#   add:           a bare id is the newest `.act-local/packages/<id>-<version>.zip`, else the resting folder
#                  `.act-local/packages/<id>/` (unverified), else refused naming `fetch`. Without `--yes`: the plan
#                  with origin and admission, with `packages-unverified: scan` the findings of the static scan
#                  (`RED ` lines), `install <id> <version> (new)` or `update <old> -> <new>` with the units an update
#                  drops, the list of project files that change and a unified diff of each (rules.md, skill and role
#                  copies, docs/ai/config.md, .act-lock.json), the line `install exactly this: ... add <source> --yes
#                  <code>` (the code is the first 12 hex digits of the package's sha256) and a closing line saying
#                  nothing was written; exit 0. A refusal (every reason) exits 1. With `--yes <code>`: a wrong code
#                  refuses and writes nothing; the right one moves the staged folder to `.act-local/packages/<id>/`
#                  (an old one moved aside first), sets the check rows, records the lock entry and loads the package
#                  (package_load.sync_packages); a failure on the way puts everything back (exit 1). Then, for
#                  `contains-code: yes` and an `install.py`, it runs it once (time limit 300 s; on a time-out or exit
#                  other than 0 the package stays installed, exit 1, the message names `remove`), and for an
#                  `install.md` it prints one line telling the AI agent to follow it now.
#   install:       `install <id>` is one flow of fetch and add. A local source wins over the release: the resting folder
#                  `.act-local/packages/<id>/` or the newest zip `<id>-X.Y.Z.zip` there that `fetch` did not write, or
#                  `--source <place>`, a package zip or folder the owner names (a folder with an index.json or an https://
#                  address is a source to fetch from instead); otherwise the zip is fetched from `packages-sources`. Then
#                  the plan and diff of `add`, ending in `install exactly this: ... install <id> --yes <code>` (the code of
#                  the package, as `add` gives it); nothing is written beyond the fetched zip and its signature. With
#                  `--yes <code>` exactly that package is installed. An installed package is the same as `update` for this
#                  one package (code over the set of one; nothing newer: `<id> <version> is up to date`, exit 0).
#   update:        one plan and diff over all installed packages with a newer version (a local zip first, else fetched from
#                  the sources), `update exactly this: ... update --yes <code>`, the code being the first 12 hex digits of
#                  the sha256 over the sorted lines `<id>:<package hash over the raw bytes>` plus a line feed each. With
#                  `--yes <code>` exactly that set is installed, one package after another in id order with the writes of
#                  `add --yes`; a package that fails is put back, the run stops, `installed:` and `not installed:` name the
#                  packages and the exit code is 1. Nothing newer: `all packages up to date`, exit 0, no code (with
#                  sources that could not be read, the line says it holds for the sources read and names the others; exit 1
#                  when nothing is newer and no source could be read). A package that is refused refuses the whole set.
#   remove:        without `--yes`: the file list and diff, the line naming the folder that goes (none with `--keep`)
#                  and `remove exactly this: ... remove <id> --yes <id>`; exit 0. With `--yes <id>`: the check rows
#                  given back, the lock entry dropped, the package unloaded, then the folder deleted (never followed
#                  into a link). Works when the folder is already missing; a folder resting in `.act-local/packages/`
#                  with no lock entry is deleted the same way, and so are the files `fetch` kept for the id
#                  (`<id>-X.Y.Z.zip`, `.zip.sig`; not with `--keep`). An id with neither: those files are listed, and
#                  deleted with `--yes <id>`; none: exit 1.
#                  For an active package the plan also lists, before the `remove exactly this` line, what in the project
#                  builds on it, each as `path:line  <what>`: its names (rule ids, skills, roles, coding sets, topics,
#                  scripts, check modules, setting keys; from the lock entry and its package.md) in the files `git
#                  ls-files` lists outside `.act/` and `.act-local/` and outside what the removal changes anyway, of
#                  `docs/ai/` only in `docs/ai/local/` and `config.md` (inbox, board, whiteboards and work notes are
#                  conversation), and in the folders `.act-local/packages/<other>/` of the other packages in the lock
#                  (listed with `package <other>`); the rows of its settings block in docs/ai/config.md are named in
#                  the same list but only as information. The package format has no field by which a package requires
#                  another, so none is looked up. With a place that names the package, `--yes` is refused (exit 1,
#                  nothing written) unless `--despite-uses` is given, which lifts that for this run only; set settings
#                  alone never refuse. When git cannot list the files, one `uses: not searched (<reason>)` line says so
#                  and refuses `--yes` the same way. Files kept by `fetch` are deleted before the folder: a zip that
#                  cannot be deleted stops the run with the folder still in place.
#   list:          a table, one row per package: package, installed (version and day; `?` for an older entry without a day
#                  that git history does not date), available (from the sources' index.json, short time-out, and from local
#                  sources: a local source wins), update (`yes` when available is newer) and origin (installed: `local` for
#                  `from: local` or an older entry whose source starts with `folder `, else the lock's check; not installed:
#                  `local` or `release`); a broken package adds `broken:` lines and the fix; then the folders resting in
#                  `.act-local/packages/`. A source that cannot be read leaves available empty and adds one hint line (exit
#                  0); `no packages` when there is nothing to show. A lock that cannot be read: reason, exit 1.
#   settings:      without pairs: the keys the package declares with their question and current value (`(not set)` when
#                  there is no row), and the rows of its block that it no longer declares. With `<key>=<value>` pairs:
#                  every key must be one the package's `## settings` declares (read from the hash-checked package.md of
#                  an intact active package) and every value one line without `|`; then each row is written to
#                  docs/ai/config.md (`<key>: <old> -> <new>`), nothing is committed. A refusal names the reason and
#                  writes nothing, exit 1.
# Exit:    0 ok, 1 refused (plan, fetch, index, add, install, update, remove, settings) or failed, or lock unreadable (list), 2 usage error
#          or not inside a project.
# Stdlib only.

from __future__ import annotations

import argparse
import contextlib
import datetime
import difflib
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Optional, TypeVar

import actlib
import config
import package_load
import package_scan
import worker_block

# Subcommands that write into .act/, .claude/, .github/, docs/ai/local/ or the bridges (also their run without
# --yes: the plan view stays one command with the install). They stop while a worker runs (worker_block).
# `plan`, `fetch`, `index`, `list` write nothing there; `settings` writes only docs/ai/config.md, which
# protected-watch does not guard, so it stays free.
_WRITING_COMMANDS = frozenset({"add", "remove", "install", "update"})

# Template units that moved into a package keep their name: a new unit with one of these names needs no prefix.
OUTSOURCED_UNITS = {"act-teach", "act-slides"}

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}\Z")
VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)\Z")
REQUIRES_RE = re.compile(r"^>=(\d+)\.(\d+)\.(\d+)\Z")
RULE_ID_RE = re.compile(r"^R-[a-z0-9]+(?:-[a-z0-9]+)+\Z")
SETTING_KEY_RE = re.compile(r"^[a-z][a-z0-9-]*\Z")
CHECK_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*\Z")
UNIT_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*\Z")
MODULE_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]*\Z")
RULE_HEADING_RE = re.compile(r"^##\s+`([^`]+)`")
SECTION_RE = re.compile(r"^##\s+(.+?)\s*$")
LIST_RE = re.compile(r"^-\s+(.*\S)\s*$")
CHECK_ROW_RE = re.compile(r"^\|\s*`([a-z0-9-]+)`\s*\|\s*([^|]*?)\s*\|")
FENCE_RE = re.compile(r"^\s*(```|~~~)")

HEADER_FIELDS = ("id", "version", "requires-template", "tools", "license", "contains-code")
SECTIONS = ("Contents", "disables", "settings", "checks")
SIDES = ("pre-template", "post-template")
SIDE_FOLDERS = ("rules", "coding", "skills", "agents", "topics", "scripts", "hooks")
ROOT_FILES = ("package.md", "install.py", "install.md")
CHECK_VALUES = ("block", "warn", "off")  # the template's own modes
MODE_DEFAULTS = ("block", "warn", "off")  # a check row with another default (a level, a list) takes no on/off/warn
CONTENTS_LINES = 12
LABELS = {"coding": "coding set", "check": "check module"}


def label(kind: str) -> str:
    return LABELS.get(kind, kind)


@dataclass
class Template:
    """What the installed template has: unit names, rule ids, the checks of the skeleton's config and its version."""
    skills: set[str] = field(default_factory=set)
    roles: set[str] = field(default_factory=set)
    coding: set[str] = field(default_factory=set)
    topics: set[str] = field(default_factory=set)
    scripts: set[str] = field(default_factory=set)
    checks: set[str] = field(default_factory=set)
    rules: set[str] = field(default_factory=set)
    check_defaults: dict[str, str] = field(default_factory=dict)
    version: Optional[tuple[int, int, int]] = None
    version_error: str = ""

    def names(self, kind: str) -> set[str]:
        return {"skill": self.skills, "role": self.roles, "coding": self.coding, "topic": self.topics,
                "script": self.scripts, "check": self.checks, "rule": self.rules}[kind]


@dataclass
class Analysis:
    """The result of reading a package folder. `reasons` empty means the package is valid."""
    folder: Path
    reasons: list[str] = field(default_factory=list)
    header: dict[str, str] = field(default_factory=dict)
    contents: str = ""
    disables: list[str] = field(default_factory=list)
    settings: list[tuple[str, str]] = field(default_factory=list)
    checks: list[tuple[str, str]] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)       # package-relative path -> lock_hash of the file
    lines: list[tuple[str, str, str]] = field(default_factory=list)  # (tag, path, effect), in plan order
    units: list[str] = field(default_factory=list)            # "<kind>:<name>", sorted
    extends: list[str] = field(default_factory=list)          # the units that only extend a template unit or rule, sorted

    @property
    def package_id(self) -> str:
        return self.header.get("id", "")


def stable(text: str) -> Optional[tuple[int, int, int]]:
    match = VERSION_RE.match(text.strip())
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None



def _stems(folder: Path, suffix: str, skip: tuple[str, ...] = ("README.md",)) -> set[str]:
    if not folder.is_dir():
        return set()
    return {p.stem for p in folder.iterdir() if p.is_file() and p.suffix == suffix and p.name not in skip}


def rule_ids(text: str) -> list[str]:
    """The `## \\`R-...\\`` headings of a rule file, outside code fences, in order (not validated)."""
    found: list[str] = []
    fenced = False
    for raw in text.split("\n"):
        if FENCE_RE.match(raw):
            fenced = not fenced
            continue
        match = None if fenced else RULE_HEADING_RE.match(raw.rstrip())
        if match:
            found.append(match.group(1))
    return found


def read_template(root: Path) -> Template:
    """The template's units and rule ids under `root/.act`, the checks of its skeleton config and the installed
    version (`.act/VERSION`, `version=`). Nothing here raises: a part that cannot be read stays empty."""
    act = root / ".act"
    tpl = Template()
    skills = act / "skills"
    if skills.is_dir():
        tpl.skills = {p.name for p in skills.iterdir() if p.is_dir()}
    tpl.roles = _stems(act / "agents", ".md")
    tpl.coding = _stems(act / "coding", ".md")
    tpl.topics = _stems(act / "rules" / "topics", ".md")
    tpl.scripts = _stems(act / "scripts", ".py")
    tpl.checks = _stems(act / "hooks" / "checks", ".py")
    rules = act / "rules"
    if rules.is_dir():
        for path in sorted(rules.rglob("*.md")):
            try:
                text = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            tpl.rules.update(item for item in rule_ids(text) if RULE_ID_RE.match(item))
    try:
        in_checks = False
        for raw in (act / "skeleton" / "config.md").read_bytes().decode("utf-8").split("\n"):
            if raw.startswith("## "):
                in_checks = raw.strip() == "## Checks"
                continue
            match = CHECK_ROW_RE.match(raw) if in_checks else None
            if match:
                tpl.check_defaults[match.group(1)] = match.group(2)
    except (OSError, UnicodeDecodeError):
        pass
    try:
        for raw in (act / "VERSION").read_bytes().decode("utf-8").splitlines():
            name, _, value = raw.partition("=")
            if name.strip() == "version":
                tpl.version = stable(value)
                if tpl.version is None:
                    tpl.version_error = f"`version={value.strip()}` in .act/VERSION is not X.Y.Z"
        if tpl.version is None and not tpl.version_error:
            tpl.version_error = "no `version=` line in .act/VERSION"
    except (OSError, UnicodeDecodeError) as error:
        tpl.version_error = f"cannot read .act/VERSION: {error}"
    return tpl


def _scan(folder: Path, reasons: list[str]) -> tuple[list[str], list[str]]:
    """Every file and folder below `folder` as `/`-separated relative paths, never entering a link or junction;
    a link, a junction or anything that is no plain file or folder is a reason."""
    files: list[str] = []
    dirs: list[str] = []
    stack: list[tuple[str, Path]] = [("", folder)]
    while stack:
        rel, path = stack.pop()
        try:
            with os.scandir(path) as listing:
                entries = sorted(listing, key=lambda entry: entry.name)
        except OSError as error:
            reasons.append(f"cannot read the folder `{rel or '.'}`: {error}")
            continue
        for entry in entries:
            child = f"{rel}/{entry.name}" if rel else entry.name
            try:
                info = os.lstat(entry.path)
            except OSError as error:
                reasons.append(f"cannot examine `{child}`: {error}")
                continue
            if actlib.is_redirect(info):
                reasons.append(f"`{child}` is a symbolic link or junction; a package holds plain files and folders only")
            elif stat.S_ISDIR(info.st_mode):
                dirs.append(child)
                stack.append((child, Path(entry.path)))
            elif stat.S_ISREG(info.st_mode):
                files.append(child)
            else:
                reasons.append(f"`{child}` is neither a plain file nor a folder")
    return sorted(files), sorted(dirs)


def _read_manifest(folder: Path, tpl: Template, result: Analysis) -> None:
    """Header and sections of package.md into `result`; every fault is a reason."""
    reasons = result.reasons
    try:
        text = actlib.fold_crlf((folder / "package.md").read_bytes()).decode("utf-8")
    except OSError as error:
        reasons.append(f"package.md cannot be read: {error}")
        return
    except UnicodeDecodeError:
        reasons.append("package.md is not UTF-8")
        return
    head, body = actlib.split_header(text)
    fields: dict[str, str] = {}
    if not head.lstrip("﻿").startswith("---"):
        reasons.append("package.md must start with a header between two `---` lines, each line `key: value`")
    else:
        for raw in actlib.frontmatter_lines(text) or []:
            if not raw.strip():
                continue
            key, _, value = raw.partition(":")
            key = key.strip()
            if key in fields:
                reasons.append(f"header field `{key}` appears twice")
            fields[key] = value.strip()
    for name in HEADER_FIELDS:
        if not fields.get(name):
            reasons.append(f"header field `{name}` is missing or empty")
    result.header = {name: fields[name] for name in HEADER_FIELDS if fields.get(name)}
    header = result.header
    if "id" in header and not ID_RE.match(header["id"]):
        reasons.append(f"header field `id` must match ^[a-z][a-z0-9-]{{1,30}}$, got `{header['id']}`")
        del header["id"]
    elif "id" in header and (header["id"] == "act" or header["id"].startswith("act-")):
        reasons.append(f"header field `id` must not be `act` or start with `act-`: that is the template's namespace, got `{header['id']}`")
        del header["id"]
    if "version" in header and not VERSION_RE.match(header["version"]):
        reasons.append(f"header field `version` must read X.Y.Z, got `{header['version']}`")
    if "requires-template" in header:
        match = REQUIRES_RE.match(header["requires-template"])
        if not match:
            reasons.append(f"header field `requires-template` must read `>=X.Y.Z`, got `{header['requires-template']}`")
        elif tpl.version is None:
            reasons.append(f"cannot check `requires-template` ({header['requires-template']}): "
                           f"the installed template version is unreadable ({tpl.version_error})")
        else:
            need = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
            if need > tpl.version:
                have = ".".join(str(n) for n in tpl.version)
                reasons.append(f"the package requires template >={'.'.join(str(n) for n in need)}, "
                               f"the installed template is {have}")
    if "tools" in header:
        names = [actlib.normalize_tool(item) for item in header["tools"].split(",")]
        unknown = [name or "(empty)" for name in names if name not in actlib.KNOWN_TOOLS]
        if unknown:
            reasons.append(f"header field `tools` names unknown tool(s): {', '.join(unknown)} "
                           f"(known: {', '.join(sorted(actlib.KNOWN_TOOLS))})")
        else:
            header["tools"] = ", ".join(names)
    if "contains-code" in header and header["contains-code"] not in ("yes", "no"):
        reasons.append(f"header field `contains-code` must be `yes` or `no`, got `{header['contains-code']}`")

    sections: dict[str, list[str]] = {}
    current: Optional[str] = None
    fenced = False
    for raw in body.split("\n"):
        if FENCE_RE.match(raw):
            fenced = not fenced
        match = None if fenced else SECTION_RE.match(raw.rstrip())
        if match:
            name = match.group(1)
            if name not in SECTIONS:
                reasons.append(f"unknown section `## {name}` (sections: {', '.join('## ' + s for s in SECTIONS)})")
                current = None
            elif name in sections:
                reasons.append(f"section `## {name}` appears twice")
                current = None
            else:
                sections[name] = []
                current = name
            continue
        if current is not None:
            sections[current].append(raw.rstrip())
    result.contents = "\n".join(sections.get("Contents", [])).strip()

    def items(name: str) -> list[str]:
        found: list[str] = []
        for raw in sections.get(name, []):
            line = raw.strip()
            if not line:
                continue
            match = LIST_RE.match(line)
            if match:
                found.append(match.group(1))
            else:
                reasons.append(f"section `## {name}`: `{line[:60]}` is not a list line `- ...`")
        return found

    for rule in items("disables"):
        if not RULE_ID_RE.match(rule):
            reasons.append(f"`## disables`: `{rule}` is not a rule id (R-<area>-<name>)")
        elif rule not in tpl.rules:
            reasons.append(f"`## disables`: `{rule}` is no rule of the installed template")
        elif rule in result.disables:
            reasons.append(f"`## disables`: `{rule}` appears twice")
        else:
            result.disables.append(rule)
    seen: set[str] = set()
    for item in items("settings"):
        key, _, question = item.partition(":")
        key, question = key.strip(), question.strip()
        if not SETTING_KEY_RE.match(key) or not question:
            reasons.append(f"`## settings`: `{item[:60]}` must read `- <key>: <question>` with a key like ^[a-z][a-z0-9-]*$")
        elif header.get("id") and not (key.startswith(header["id"] + "-") and len(key) > len(header["id"]) + 1):
            reasons.append(f"`## settings`: key `{key}` must be named `{header['id']}-<key>`")
        elif key in actlib.CONFIG_SCHEMA or key in tpl.check_defaults:
            reasons.append(f"`## settings`: key `{key}` is a key of the template's docs/ai/config.md; a package setting "
                           "must not share its name with one")
        elif key in seen:
            reasons.append(f"`## settings`: key `{key}` appears twice")
        else:
            seen.add(key)
            result.settings.append((key, question))
    seen = set()
    for item in items("checks"):
        name, _, value = item.partition(":")
        name, value = name.strip(), value.strip()
        if not CHECK_NAME_RE.match(name) or value not in CHECK_VALUES:
            reasons.append(f"`## checks`: `{item[:60]}` must read `- <check>: block|warn|off`")
        elif name not in tpl.check_defaults:
            reasons.append(f"`## checks`: `{name}` is no check of the template's config (.act/skeleton/config.md, section Checks)")
        elif tpl.check_defaults[name] not in MODE_DEFAULTS:
            reasons.append(f"`## checks`: `{name}` takes no block/warn/off value (its template value is `{tpl.check_defaults[name]}`)")
        elif name in seen:
            reasons.append(f"`## checks`: check `{name}` appears twice")
        else:
            seen.add(name)
            result.checks.append((name, value))


def _effect(kind: str, name: str, side: str, tpl: Template, result: Analysis) -> Optional[str]:
    """What a unit does, or None with a reason when it is refused."""
    reasons = result.reasons
    pkg_id = result.package_id
    where = "pre-template" if side == "pre" else "post-template"
    exists = name in tpl.names(kind)
    if kind in ("script", "check"):
        if exists:
            reasons.append(f"{label(kind)} `{name}` has the name of a template {label(kind)}; "
                           "a package does not replace template code")
            return None
    elif exists:
        if kind == "rule":
            if side == "pre":
                own = f"R-{pkg_id}-<name>" if pkg_id else "R-<id>-<name>"
                reasons.append(f"rule `{name}` is a template rule and cannot be defined in {where}/ (its own row would be "
                               f"off, the row of that id is the one `## disables` unchecks): to replace it, list `- {name}` "
                               f"under `## disables` and bring a rule of the package's own id `{own}`; to extend it, "
                               "put the text in post-template/")
                return None
            return f"extends rule {name}"
        if kind == "coding" and side == "pre":
            reasons.append(f"coding set `{name}` is a template coding set: a package cannot cut the template's set yet "
                           f"({where}/ would replace it); put the text in post-template/ to extend it")
            return None
        return f"replaces {label(kind)} {name}" if side == "pre" else f"extends {label(kind)} {name}"
    if not pkg_id:
        return None  # no valid package id: the expected name cannot be told
    if kind not in ("rule", "script", "check") and name in OUTSOURCED_UNITS:
        return f"adds {label(kind)} {name} (template unit moved into a package)"
    if kind == "rule":
        want, ok = f"R-{pkg_id}-<name>", name.startswith(f"R-{pkg_id}-") and len(name) > len(pkg_id) + 3
    elif kind in ("script", "check"):
        underscored = pkg_id.replace("-", "_")
        want, ok = f"{underscored}_<name>", name.startswith(f"{underscored}_") and len(name) > len(underscored) + 1
    else:
        want, ok = f"{pkg_id}-<name>", name.startswith(f"{pkg_id}-") and len(name) > len(pkg_id) + 1
    if not ok:
        reasons.append(f"new {label(kind)} `{name}` must be named `{want}`")
        return None
    return f"adds {label(kind)} {name}"


def analyze(folder: Path, root: Path) -> Analysis:
    """Read and validate the package in `folder` against the template and the lock at `root`. Writes nothing."""
    result = Analysis(folder=folder)
    reasons = result.reasons
    tpl = read_template(root)
    try:
        top = os.lstat(folder)
    except OSError as error:
        reasons.append(f"cannot read the package folder `{folder}`: {error}")
        return result
    if actlib.is_redirect(top):
        reasons.append(f"the package folder `{folder}` is a symbolic link or junction")
        return result
    if not stat.S_ISDIR(top.st_mode):
        reasons.append(f"`{folder}` is not a folder")
        return result
    files, dirs = _scan(folder, reasons)

    # --- layout
    for rel in sorted(set(files) | set(dirs)):
        parts = rel.split("/")
        is_dir = rel in dirs
        if len(parts) == 1:
            if is_dir and parts[0] not in SIDES or not is_dir and parts[0] not in ROOT_FILES:
                reasons.append(f"unknown entry at the package root: `{rel}` "
                               f"(allowed: {', '.join(ROOT_FILES)}, {', '.join(SIDES)})")
        elif parts[0] in SIDES and len(parts) == 2:
            if not is_dir:
                reasons.append(f"`{rel}`: a file directly in {parts[0]}/ (allowed folders: {', '.join(SIDE_FOLDERS)})")
            elif parts[1] not in SIDE_FOLDERS:
                reasons.append(f"unknown folder `{rel}` (allowed: {', '.join(SIDE_FOLDERS)})")
        elif parts[0] in SIDES and parts[1] == "hooks" and len(parts) == 3:
            if not is_dir or parts[2] != "checks":
                reasons.append(f"`{rel}`: hooks/ holds only the folder `checks`")
    if "package.md" not in files:
        reasons.append("package.md is missing")
    else:
        _read_manifest(folder, tpl, result)

    # --- units
    owners: dict[str, tuple[str, list[str], Optional[str]]] = {}   # "<kind>:<name>" -> (side tag, files, effect)
    placed: dict[str, list[str]] = {}                # file -> effects
    for rel in files:
        parts = rel.split("/")
        if len(parts) < 3 or parts[0] not in SIDES or parts[1] not in SIDE_FOLDERS:
            continue
        side, tag, folder_name = parts[0], parts[0].split("-")[0], parts[1]
        units: list[tuple[str, str]] = []  # (kind, name) this file belongs to
        if folder_name == "skills":
            if len(parts) < 4:
                reasons.append(f"`{rel}`: skills/ holds one folder per skill")
            elif not UNIT_NAME_RE.match(parts[2]):
                reasons.append(f"`{rel}`: skill name `{parts[2]}` must match ^[a-z][a-z0-9-]*$")
            else:
                units.append(("skill", parts[2]))
        elif folder_name in ("coding", "agents", "topics", "rules"):
            if len(parts) != 3 or not parts[2].endswith(".md"):
                reasons.append(f"`{rel}`: {folder_name}/ holds .md files directly in it only")
            elif folder_name == "rules":
                try:
                    ids = rule_ids(actlib.fold_crlf((folder / rel).read_bytes()).decode("utf-8"))
                except (OSError, UnicodeDecodeError) as error:
                    reasons.append(f"`{rel}` cannot be read as UTF-8 text: {error}")
                    continue
                if not ids:
                    reasons.append(f"`{rel}` has no rule heading (## `R-<area>-<name>` — Title)")
                for item in ids:
                    if not RULE_ID_RE.match(item):
                        reasons.append(f"`{rel}`: heading `{item}` is not a rule id (R-<area>-<name>)")
                    else:
                        units.append(("rule", item))
            elif not UNIT_NAME_RE.match(parts[2][:-3]):
                reasons.append(f"`{rel}`: name `{parts[2][:-3]}` must match ^[a-z][a-z0-9-]*$")
            else:
                units.append(({"coding": "coding", "agents": "role", "topics": "topic"}[folder_name], parts[2][:-3]))
        elif folder_name == "scripts" or (folder_name == "hooks" and len(parts) > 2 and parts[2] == "checks"):
            depth = 3 if folder_name == "scripts" else 4
            if len(parts) != depth or not parts[-1].endswith(".py"):
                reasons.append(f"`{rel}`: {'scripts' if depth == 3 else 'hooks/checks'}/ holds .py files directly in it only")
            elif not MODULE_NAME_RE.match(parts[-1][:-3]):
                reasons.append(f"`{rel}`: module name `{parts[-1][:-3]}` must match ^[a-z_][a-z0-9_]*$")
            else:
                units.append(("script" if depth == 3 else "check", parts[-1][:-3]))
        else:
            reasons.append(f"`{rel}`: hooks/ holds only the folder `checks`")
        for kind, name in units:
            key = f"{kind}:{name}"
            if key not in owners:
                owners[key] = (tag, [rel], _effect(kind, name, tag, tpl, result))
                continue
            other_tag, members, _ = owners[key]
            if other_tag != tag:
                message = f"{label(kind)} `{name}` is brought by both pre-template/ and post-template/"
            elif kind == "rule":
                message = f"rule `{name}` is defined more than once (`{members[0]}` and `{rel}`)"
            else:
                message = ""
                if rel not in members:
                    members.append(rel)
            if message and message not in reasons:
                reasons.append(message)
    for key, (tag, members, effect) in sorted(owners.items()):
        for rel in members:
            placed.setdefault(rel, []).append(effect or "refused (see reasons)")
        if key.startswith("skill:") and f"{tag}-template/skills/{key[6:]}/SKILL.md" not in files:
            reasons.append(f"skill `{key[6:]}` has no SKILL.md")

    # --- code
    header = result.header
    code_paths = [rel for rel in files if rel == "install.py"
                  or (len(rel.split("/")) > 2 and (rel.split("/")[1] == "scripts"
                                                    or rel.split("/")[1:3] == ["hooks", "checks"]))]
    if header.get("contains-code") == "no" and code_paths:
        reasons.append("`contains-code: no` but the package holds code: " + ", ".join(code_paths[:5])
                       + (f" (+{len(code_paths) - 5} more)" if len(code_paths) > 5 else ""))

    # --- other packages in the lock
    mine = {key for key in owners}
    my_extends = {key for key, (_, _, effect) in owners.items() if effect and effect.startswith("extends")}
    if result.package_id:
        for other, entry in sorted(actlib.read_packages(root).items()):
            if other == result.package_id:
                continue
            brought = {u for u in entry.get("units", []) if isinstance(u, str)} if isinstance(entry.get("units"), list) else set()
            extended = {u for u in entry.get("extends", []) if isinstance(u, str)} if isinstance(entry.get("extends"), list) else set()
            for key in sorted(mine & brought):
                if key in my_extends and key in extended:
                    continue  # two extensions of the same template unit or rule: both are appended
                kind, _, name = key.partition(":")
                reasons.append(f"{label(kind)} `{name}` is already brought by package `{other}`")

    # --- files, plan lines and the package's own units
    for rel in files:
        try:
            result.files[rel] = actlib.lock_hash((folder / rel).read_bytes())
        except OSError as error:
            reasons.append(f"`{rel}` cannot be read: {error}")
    result.units = sorted(owners)
    result.extends = sorted(my_extends)
    for rel in files:
        parts = rel.split("/")
        if len(parts) == 1 and rel in ROOT_FILES:
            result.lines.append(("root", rel, {"package.md": "the package description (header and sections)",
                                               "install.py": "runs once at install, after the files are in place",
                                               "install.md": "the AI-guided setup, read after the install"}[rel]))
    for side in SIDES:
        for rel in files:
            parts = rel.split("/")
            if parts[0] == side and rel in placed:
                result.lines.append((side.split("-")[0], "/".join(parts[1:]), "; ".join(placed[rel])))
    return result


def lock_entry(result: Analysis, source: str, check: str, origin_from: str = "local", installed: Optional[str] = None) -> dict:
    """The record for the lock's `packages` key (see actlib.merge_package) from a valid analysis; the fields are listed in
    `.act/formats/package.md`. `installed` is the day of the add (YYYY-MM-DD, today when not given), `from` is `release` for a
    zip that `fetch` wrote and `local` for anything else. `units` is what a later install collides on, `extends` the part of it
    that only extends a template unit or rule (rule ids are not in a file path); `config` holds the check lines the package sets."""
    return {"version": result.header.get("version", ""), "source": source, "sha256": actlib.package_hash(result.files),
            "check": check, "installed": installed or datetime.date.today().isoformat(), "from": origin_from,
            "files": dict(sorted(result.files.items())), "units": list(result.units), "extends": list(result.extends),
            "config": [f"{name}: {value}" for name, value in result.checks]}


PLAN_CLOSING = "plan only: nothing was written into the project"


def render_plan(result: Analysis, origin_lines: Optional[list[str]] = None, closing: Optional[str] = PLAN_CLOSING) -> list[str]:
    header = result.header
    out = [f"package: {header.get('id', '?')} {header.get('version', '?')}",
           f"license: {header.get('license', '?')}",
           f"tools: {header.get('tools', '?')}",
           f"contains-code: {header.get('contains-code', '?')}",
           f"requires-template: {header.get('requires-template', '?')}",
           f"sha256: {actlib.package_hash(result.files)}"]
    if result.contents:
        text = result.contents.split("\n")
        out.append("contents:")
        out += [f"  {line}" if line else "" for line in text[:CONTENTS_LINES]]
        if len(text) > CONTENTS_LINES:
            out.append(f"  ... (+{len(text) - CONTENTS_LINES} more lines)")
    out += origin_lines or []
    out.append("files:")
    out += [f"  {tag:<4} {path} -> {effect}" for tag, path, effect in result.lines]
    out.append("config:")
    config: list[str] = [f"  disables rule {rule}" for rule in result.disables]
    config += [f"  asks {key}: {question}" for key, question in result.settings]
    config += [f"  config line `{name}: {value}` (from package {header.get('id', '?')})" for name, value in result.checks]
    out += config or ["  (none)"]
    if closing:
        out.append(closing)
    return out


# --- fetch, staging and origin: the safe half of getting a package ------------------------------------------------
# Nothing here activates a package: a zip or a folder is copied into a fresh staging folder after every safety
# check, its origin is read from a signature, and `packages-unverified` decides whether an unverified one is admitted.

STAGING_PARTS = (".act-local", "packages", ".staging")
STAGING_MAX_AGE = 24 * 60 * 60  # seconds a staging folder may stay before `prune_staging` removes it
WINDOWS_DEVICES = frozenset(["con", "prn", "aux", "nul"] + [f"com{n}" for n in range(1, 10)] + [f"lpt{n}" for n in range(1, 10)])
MAX_ENTRIES = 2000
MAX_BYTES = 50 * 1024 * 1024
MAX_INDEX_BYTES = 1024 * 1024
NET_TIMEOUT = 30        # seconds one network operation may take
NET_DEADLINE = 120      # seconds a whole download may take
VERIFY_TIMEOUT = 20     # seconds ssh-keygen may take
LIST_TIMEOUT = 8        # seconds `list` waits for the index.json of one source (the whole read, not one operation)
GIT_TIMEOUT = 15        # seconds one git call of `list` may take
ORIGIN_CHECKS = ("verified", "unverified")  # the only `check` values a lock entry has been given
FETCHED_FILE = "fetched.json"  # in .act-local/packages/: per zip name where `fetch` got it, its sha256 and the day
SIGNERS_FILE = ".act/package-signers"
LOCAL_SIGNERS_FILE = "docs/ai/local/package-signers"  # the project's own keys, same form; never part of the template
SIGNERS_IDENTITY = "act-packages"
SIGNATURE_NAMESPACE = "act-package"
DEFAULT_SOURCES = "https://github.com/wrufeger/act-packages/releases/latest/download/"
DRIVE_RE = re.compile(r"^[A-Za-z]:")
SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*)://")
FILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*\Z")
REPARSE_ATTRIBUTE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT in the low bits of a zip entry's external attributes
REASON_LIMIT = 20


class PackageRefused(Exception):
    """A zip, folder, index or download that is refused; `reasons` names each entry and why, none is written."""

    def __init__(self, reasons: "list[str] | str") -> None:
        self.reasons = [reasons] if isinstance(reasons, str) else list(reasons)
        super().__init__("; ".join(self.reasons))


class FetchTimeout(Exception):
    """A network operation ran past its time limit: the fetch is aborted, nothing is retried or written."""


class StageTimeout(Exception):
    """The time a caller gave `stage` ran out while it unpacked: the staging folder is removed, nothing is kept."""


@dataclass
class Staged:
    """A package copied into a fresh staging folder: `staging` is that folder, `folder` the package folder inside
    it, `source` what was given (as text), `zip_path` the zip it came from (None for a folder). `copy` is the one
    copy of that zip made in the staging folder (with its `.sig` next to it, when there is one): the signature is
    verified on it (origin(staged.copy, ...)) and the package is unpacked from it, so what is verified is what is read.
    `base` is the `.staging` folder `staging` was made in and `created` the folders made on the way, removed again
    by `discard`."""
    staging: Path
    folder: Path
    source: str
    zip_path: Optional[Path]
    base: Optional[Path] = None
    created: list[Path] = field(default_factory=list)
    copy: Optional[Path] = None


def _shown(name: str) -> str:
    """A name from a zip or an index as text a message can carry: printable ASCII, escapes for the rest."""
    return "`" + name.encode("ascii", "backslashreplace").decode("ascii") + "`"


def _make_staging(root: Path) -> tuple[Path, Path, list[Path]]:
    """A fresh folder `<root>/.act-local/packages/.staging/<random>/`: (it, the `.staging` folder, the folders made on
    the way). A folder on the way that is a link or no folder is refused."""
    created: list[Path] = []
    current = root
    for part in STAGING_PARTS:
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            try:
                os.mkdir(current)
            except OSError as error:
                _remove_empty(created)
                raise PackageRefused(f"cannot make the staging folder `{current}`: {error}")
            created.append(current)
            continue
        except OSError as error:
            raise PackageRefused(f"cannot examine `{current}`: {error}")
        if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
            _remove_empty(created)
            raise PackageRefused(f"`{current}` is a link or no folder; the staging folder is made in a plain one")
    for _ in range(20):
        path = current / secrets.token_hex(8)
        try:
            os.mkdir(path)
        except FileExistsError:
            continue
        except OSError as error:
            _remove_empty(created)
            raise PackageRefused(f"cannot make the staging folder `{path}`: {error}")
        return path, current, created
    _remove_empty(created)
    raise PackageRefused(f"cannot find a free name for a staging folder in `{current}`")


def _remove_empty(folders: list[Path]) -> None:
    """Remove the folders (last made first) that are empty; one that is not stays."""
    for folder in reversed(folders):
        try:
            if actlib.is_redirect(os.lstat(folder)):
                continue
            os.rmdir(folder)
        except OSError:
            pass


def _drop_link(path: str) -> None:
    """Remove a link or junction itself, never what it points to."""
    try:
        os.unlink(path)
    except OSError:
        os.rmdir(path)


def _remove_tree(path: Path) -> None:
    """Delete the folder `path` and everything below it with the language's own calls: a link or junction below it
    is removed itself and never entered; a read-only file is made writable first."""
    info = os.lstat(path)
    if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"`{path}` is a link or no folder; not removed")
    stack: list[tuple[str, bool]] = [(str(path), False)]
    while stack:
        current, visited = stack.pop()
        if visited:
            os.rmdir(current)
            continue
        stack.append((current, True))
        with os.scandir(current) as listing:
            entries = list(listing)
        for entry in entries:
            child = os.lstat(entry.path)
            if actlib.is_redirect(child):
                _drop_link(entry.path)
            elif stat.S_ISDIR(child.st_mode):
                stack.append((entry.path, False))
            else:
                try:
                    os.unlink(entry.path)
                except PermissionError:
                    os.chmod(entry.path, stat.S_IWRITE)
                    os.unlink(entry.path)


def discard(staged: Staged) -> None:
    """Remove exactly the staging folder recorded at creation, after checking that every part from `.act-local` down
    to it is still a folder and no link or junction, then the folders `stage` made on the way when they are
    empty again. Missing is fine; anything else that is not the recorded place is left alone and refused."""
    path = staged.staging
    base = staged.base
    if base is None or path.parent != base or base.name != STAGING_PARTS[2] or base.parent.name != STAGING_PARTS[1] \
            or base.parent.parent.name != STAGING_PARTS[0] or not re.fullmatch(r"[0-9a-f]{16}", path.name):
        raise ValueError(f"discard: `{path}` is not a folder made by stage() below `.act-local/packages/.staging/`")
    for step in (base.parent.parent, base.parent, base, path):  # `.act-local`, `packages`, `.staging`, the folder
        try:
            info = os.lstat(step)
        except FileNotFoundError:
            _remove_empty(staged.created)
            return  # nothing below a missing part: nothing to remove
        if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"discard: `{step}` is a link or no folder now; left alone")
    _remove_tree(path)
    _remove_empty(staged.created)


def prune_staging(root: Path, max_age: float = STAGING_MAX_AGE, now: Optional[float] = None) -> list[str]:
    """Remove the folders below `<root>/.act-local/packages/.staging/` that are older than `max_age` seconds (what a
    run that was cut off left behind); returns the names removed. Never raises: what cannot be removed stays for the
    next time. The path is followed part by part from `root` and every part from `.act-local` down to `.staging` must
    be a plain folder, no link or junction; below it only a plain folder named like the ones `stage` makes (16 hex
    digits) is looked at, a link, a file or any other name is left alone, and a link inside a folder is removed
    itself and never entered."""
    current = Path(root)
    for part in STAGING_PARTS:
        current = current / part
        try:
            info = os.lstat(current)
        except OSError:
            return []
        if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
            return []
    limit = (time.time() if now is None else now) - max_age
    try:
        names = sorted(os.listdir(current))
    except OSError:
        return []
    removed: list[str] = []
    for name in names:
        if not re.fullmatch(r"[0-9a-f]{16}", name):
            continue
        path = current / name
        try:
            info = os.lstat(path)
            if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode) or info.st_mtime >= limit:
                continue
            _remove_tree(path)
        except (OSError, ValueError):
            continue
        removed.append(name)
    return removed


def _bad_part(part: str) -> str:
    """Why a path part cannot be written on every system, "" when it can: a `:` (an NTFS alternate data stream, a
    drive) or a Windows device name (`con`, `prn`, `aux`, `nul`, `com1`-`com9`, `lpt1`-`lpt9`), with or without an
    extension, in any case, with trailing dots or blanks (which Windows drops)."""
    if ":" in part:
        return "a `:` in a name (an NTFS stream or drive)"
    if part.rstrip(" .").split(".")[0].rstrip(" ").lower() in WINDOWS_DEVICES:
        return "a Windows device name (con, prn, aux, nul, com1-9, lpt1-9) in a name"
    return ""


def _zip_entries(zf: zipfile.ZipFile) -> tuple[list[tuple[zipfile.ZipInfo, str, bool]], str]:
    """Read every entry of the zip, extract none: (entry, normalized name, is a folder) per entry and the package
    root inside the zip (`""` or `"<top>/"`). Every entry that is refused gives a reason naming it."""
    infos = zf.infolist()
    reasons: list[str] = []
    if len(infos) > MAX_ENTRIES:
        raise PackageRefused(f"the zip holds {len(infos)} entries, more than {MAX_ENTRIES}")
    total = 0
    seen: dict[str, str] = {}
    entries: list[tuple[zipfile.ZipInfo, str, bool]] = []
    for info in infos:
        name = info.orig_filename  # as stored: zipfile turns a backslash into `/` in `filename` on Windows
        shown = _shown(name)
        is_dir = name.endswith("/")
        parts = (name[:-1] if is_dir else name).split("/")
        reason = ""
        if "\\" in name:
            reason = "a backslash in the name"
        elif name.startswith("/"):
            reason = "an absolute path"
        elif DRIVE_RE.match(parts[0]):
            reason = "a drive letter"
        elif ".." in parts:
            reason = "a `..` part"
        elif "" in parts:
            reason = "an empty part"
        elif any(_bad_part(part) for part in parts):
            reason = next(_bad_part(part) for part in parts if _bad_part(part))
        else:
            mode = info.external_attr >> 16
            kind = stat.S_IFMT(mode)
            if kind not in (0, stat.S_IFREG, stat.S_IFDIR) or info.external_attr & REPARSE_ATTRIBUTE:
                reason = "a symbolic link or another entry that is no plain file or folder"
            elif (is_dir and kind == stat.S_IFREG) or (not is_dir and kind == stat.S_IFDIR):
                reason = "a type that does not match its name (file or folder)"
            elif info.flag_bits & 0x1:
                reason = "an encrypted entry"
        if reason:
            reasons.append(f"entry {shown} refused: {reason}")
            continue
        normal = [part for part in parts if part != "."]
        if not normal:
            continue  # `./`: the root itself
        key = "/".join(normal).lower()
        if key in seen:
            reasons.append(f"entry {shown} refused: two names equal ignoring case ({_shown(seen[key])})")
            continue
        seen[key] = name
        total += 0 if is_dir else info.file_size
        entries.append((info, "/".join(normal), is_dir))
    if total > MAX_BYTES:
        reasons.append(f"the zip holds {total} bytes uncompressed, more than {MAX_BYTES}")
    file_keys = {norm.lower() for _, norm, is_dir in entries if not is_dir}
    for _, norm, _ in entries:
        parts = norm.split("/")
        for count in range(1, len(parts)):
            if "/".join(parts[:count]).lower() in file_keys:
                reasons.append(f"entry {_shown(norm)} refused: it lies below the file `{'/'.join(parts[:count])}`")
                break
    if not reasons:
        files = {norm for _, norm, is_dir in entries if not is_dir}
        tops = {norm.split("/")[0] for _, norm, _ in entries}
        if "package.md" in files:
            return entries, ""
        if len(tops) == 1 and f"{next(iter(tops))}/package.md" in files:
            return entries, next(iter(tops)) + "/"
        reasons.append("no `package.md` at the zip root or in its one top folder")
    raise PackageRefused(reasons[:REASON_LIMIT] + ([f"... and {len(reasons) - REASON_LIMIT} more"]
                                                  if len(reasons) > REASON_LIMIT else []))


def _extract_zip(zf: zipfile.ZipFile, entries: list[tuple[zipfile.ZipInfo, str, bool]], target: Path,
                 time_left: Optional[Callable[[], float]] = None) -> None:
    """Write the checked entries below `target`; the total written stops at MAX_BYTES whatever the zip declared. A
    folder that cannot be made is a refusal of the entry like a file that cannot be written. `time_left` (a call that
    gives the seconds left) is looked at before each entry and each chunk: below zero the extraction stops with
    StageTimeout, and the caller removes what was written."""
    top = target.resolve()
    written = 0
    for info, norm, is_dir in entries:
        if time_left is not None and time_left() < 0:
            raise StageTimeout(f"the time ran out while unpacking before entry {_shown(norm)}")
        dest = target.joinpath(*norm.split("/"))
        if top not in dest.resolve().parents:
            raise PackageRefused(f"entry {_shown(norm)} refused: it would be written outside the staging folder")
        try:
            (dest if is_dir else dest.parent).mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise PackageRefused(f"entry {_shown(norm)} cannot be created ({error.__class__.__name__}): {error}")
        if is_dir:
            continue
        try:
            with zf.open(info) as source, open(dest, "xb") as out:
                while True:
                    if time_left is not None and time_left() < 0:
                        raise StageTimeout(f"the time ran out while unpacking entry {_shown(norm)}")
                    chunk = source.read(65536)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_BYTES:
                        raise PackageRefused(f"the zip gives more than {MAX_BYTES} bytes uncompressed; extraction stopped")
                    out.write(chunk)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError, zlib.error) as error:
            raise PackageRefused(f"entry {_shown(norm)} cannot be read: {error}")


def _folder_files(source: Path) -> tuple[list[str], list[str]]:
    """The files and folders of the package folder `source`, relative with `/`, each refused thing a reason: a link or
    junction anywhere, an entry that is no plain file or folder, more than MAX_ENTRIES entries or MAX_BYTES bytes."""
    try:
        info = os.lstat(source)
    except OSError as error:
        raise PackageRefused(f"cannot read `{source}`: {error}")
    reasons: list[str] = []
    if actlib.is_redirect(info):
        raise PackageRefused(f"`{source}` is a symbolic link or junction; a package holds plain files and folders only")
    files, dirs = _scan(source, reasons)
    if not reasons:
        for rel in sorted(set(files) | set(dirs)):
            for part in rel.split("/"):
                if _bad_part(part):
                    reasons.append(f"`{rel}` refused: {_bad_part(part)}")
                    break
        if len(files) + len(dirs) > MAX_ENTRIES:
            reasons.append(f"the folder holds {len(files) + len(dirs)} entries, more than {MAX_ENTRIES}")
        size = 0
        for rel in files:
            try:
                size += os.lstat(source / rel).st_size
            except OSError as error:
                reasons.append(f"cannot examine `{rel}`: {error}")
        if size > MAX_BYTES:
            reasons.append(f"the folder holds {size} bytes, more than {MAX_BYTES}")
    if reasons:
        raise PackageRefused(reasons[:REASON_LIMIT])
    return files, dirs


def _is_unc(text: str) -> bool:
    """Whether a place is a UNC path (`\\\\host\\share`, `//host/share`): reaching it would open a network share."""
    return text.startswith(("\\\\", "//"))


def _unc_reason(place: str) -> str:
    return (f"`{place}` is a UNC path (a network share); a package comes from a local folder or file, "
            "copy it to a local disk first")


def _copy_plain(source: Path, dest: Path, budget: int, over: str) -> int:
    """Copy the plain file `source` to the new file `dest`, counting the bytes actually copied: more than `budget`
    refuses with `over`. A link in place of the file (never followed where the system can say so) or anything but a
    regular file is refused. Returns the bytes copied."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(source, flags)
    except OSError as error:
        raise PackageRefused(f"cannot read `{source.name}`: {error}")
    written = 0
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise PackageRefused(f"`{source.name}` is no plain file")
        try:
            with open(dest, "xb") as out:
                while True:
                    chunk = handle.read(65536)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > budget:
                        raise PackageRefused(over)
                    out.write(chunk)
        except OSError as error:
            raise PackageRefused(f"cannot copy `{source.name}`: {error}")
    return written


def stage(source: Path, root: Path, time_left: Optional[Callable[[], float]] = None) -> Staged:
    """A zip or a folder copied or unpacked into a fresh `.act-local/packages/.staging/<random>/` of the project `root`,
    after every safety check (a refused zip or folder raises PackageRefused with a reason per entry and writes
    nothing, the staging folder included). A zip is copied once into the staging folder (`zip/package.zip`, its `.sig`
    next to it); every check and the unpacking read that copy, and `origin(staged.copy, root)` verifies it, so what is
    verified is what is installed. Refused are an absolute path, a drive letter, a `:` or Windows device name in a
    part, a `..` part, a backslash, an empty part, a symbolic link or any other entry that is no plain file or
    folder, two names equal ignoring case, more than MAX_ENTRIES entries or MAX_BYTES bytes, and a zip whose
    `package.md` is neither at its root nor in its one top folder. A folder is refused for a link or junction
    anywhere, the same names and the same limits, the bytes counted as they are copied. A UNC path is refused before
    anything is opened. The package is below `package/` in the staging folder. With `time_left` (a call that gives
    the seconds left) the unpacking of a zip stops when it is below zero: the staging folder is removed and
    StageTimeout raised, never a partly unpacked package left behind. The caller removes the staging with
    `discard(staged)`, in a `finally`."""
    if _is_unc(str(source)):
        raise PackageRefused(_unc_reason(str(source)))
    source = Path(source)
    try:
        info = os.lstat(source)
    except OSError as error:
        raise PackageRefused(f"cannot read the package folder `{source}` (a folder or a zip is expected): {error}")
    if actlib.is_redirect(info):
        raise PackageRefused(f"`{source}` is a symbolic link or junction; a package holds plain files and folders only")
    if stat.S_ISDIR(info.st_mode):
        files, dirs = _folder_files(source)
        staging, base, created = _make_staging(root)
        staged = Staged(staging, staging / "package", str(source), None, base, created)
        try:
            (staging / "package").mkdir()
            for rel in dirs:
                (staging / "package" / rel).mkdir(parents=True, exist_ok=True)
            copied = 0
            for rel in files:
                copied += _copy_plain(source / rel, staging / "package" / rel, MAX_BYTES - copied,
                                      f"the folder holds more than {MAX_BYTES} bytes (counted while copying)")
        except BaseException:
            discard(staged)
            raise
        return staged
    if not stat.S_ISREG(info.st_mode):
        raise PackageRefused(f"`{source}` is neither a zip file nor a folder")
    staging, base, created = _make_staging(root)
    staged = Staged(staging, staging / "package", str(source), source, base, created)
    try:
        (staging / "zip").mkdir()
        copy = staging / "zip" / "package.zip"
        _copy_plain(source, copy, MAX_BYTES, f"the zip file is larger than {MAX_BYTES} bytes")
        staged.copy = copy
        sig = Path(str(source) + ".sig")
        try:
            sig_info = os.lstat(sig)
        except OSError:
            sig_info = None
        if sig_info is not None and stat.S_ISREG(sig_info.st_mode) and not actlib.is_redirect(sig_info):
            _copy_plain(sig, Path(str(copy) + ".sig"), MAX_INDEX_BYTES, f"the signature file is larger than {MAX_INDEX_BYTES} bytes")
        try:
            archive = zipfile.ZipFile(copy)
        except (zipfile.BadZipFile, OSError) as error:
            raise PackageRefused(f"`{source}` is not a readable zip file: {error}")
        with archive:
            entries, prefix = _zip_entries(archive)
            (staging / "package").mkdir()
            _extract_zip(archive, entries, staging / "package", time_left)
        if prefix:
            staged.folder = staging.joinpath("package", *prefix.strip("/").split("/"))
    except BaseException:
        discard(staged)
        raise
    return staged


def _signers_have_key(path: Path) -> bool:
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return any(line.strip() and not line.lstrip().startswith("#") for line in text.splitlines())


def _find_program(name: str) -> Optional[str]:
    """`name` found in the absolute entries of PATH only, never the current folder or another relative entry (on
    Windows `shutil.which` looks in the current folder first, so a program a package left there would run). On
    Windows the extensions of PATHEXT are tried."""
    extensions = [""]
    if os.name == "nt":
        extensions = [ext.lower() for ext in os.environ.get("PATHEXT", ".EXE;.CMD;.BAT").split(";") if ext] or [".exe"]
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry or not os.path.isabs(entry):
            continue
        for extension in extensions:
            candidate = os.path.join(entry, name + extension)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def origin(zip_path: Optional[Path], root: Path, label: Optional[str] = None) -> tuple[str, str]:
    """Who vouches for a package zip: `("verified" | "unverified" | "bad", reason)`. `verified` only when
    `ssh-keygen -Y verify` (identity `act-packages`, namespace `act-package`, the keys of `.act/package-signers` and
    of the project's own `docs/ai/local/package-signers`, a key line of either may verify) accepts `<zip>.sig` for
    the zip (exit 0); `bad` when a `.sig` exists, a key is installed and verification fails;
    `unverified` for a folder (no zip), no `.sig`, no key line in either signers file, no `ssh-keygen`, or a time-out
    of it (never a pass). `ssh-keygen` is looked for in the absolute entries of PATH only. The program runs with an
    argument list, no shell, and a time limit. `label` is the name a message gives the signature file (default: its
    own name), for a copy that lies under another name."""
    if zip_path is None or not Path(zip_path).is_file():
        return "unverified", "a folder carries no signature (only a zip does)"
    zip_path = Path(zip_path)
    sig = Path(str(zip_path) + ".sig")
    if not sig.is_file():
        return "unverified", f"no signature file `{(label or zip_path.name) + '.sig'}` next to the zip"
    signers = [root / name for name in (SIGNERS_FILE, LOCAL_SIGNERS_FILE) if _signers_have_key(root / name)]
    if not signers:
        return "unverified", (f"no key line in `{SIGNERS_FILE}` or `{LOCAL_SIGNERS_FILE}` (they hold comments only or "
                              f"are missing)")
    program = _find_program("ssh-keygen")
    if program is None:
        return "unverified", "ssh-keygen was not found in PATH"
    failure = ""
    for signers_file in signers:  # a key line of either file may verify the signature
        command = [program, "-Y", "verify", "-f", str(signers_file), "-I", SIGNERS_IDENTITY, "-n", SIGNATURE_NAMESPACE,
                   "-s", str(sig)]
        try:
            with open(zip_path, "rb") as stream:
                done = subprocess.run(command, stdin=stream, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=VERIFY_TIMEOUT)
        except subprocess.TimeoutExpired:
            return "unverified", f"ssh-keygen timed out after {VERIFY_TIMEOUT} s"
        except OSError as error:
            return "unverified", f"ssh-keygen could not run: {error}"
        lines = [line.strip() for line in (done.stdout + "\n" + done.stderr).splitlines() if line.strip()]
        if done.returncode == 0:
            return "verified", lines[0] if lines else "the signature verifies"
        failure = failure or ("the signature does not verify" + (f": {lines[0]}" if lines else ""))
    return "bad", failure


def admission(state: str, root: Path) -> tuple[bool, str]:
    """Whether a package with this origin state is admitted, and why: `verified` yes; `bad` no in every mode;
    `unverified` by `packages-unverified` (`block` no, `scan` yes with the note "scan required", `allow` yes with a
    warning; an unknown value counts as `block`)."""
    if state == "verified":
        return True, "verified signature"
    if state == "bad":
        return False, "the signature does not verify; refused in every mode"
    if state != "unverified":
        return False, f"unknown origin state `{state}`"
    mode = actlib.read_config(root).get("packages-unverified", "block").strip("`").strip().lower()
    if mode == "scan":
        return True, "unverified; scan required (packages-unverified: scan)"
    if mode == "allow":
        return True, "warning: unverified, admitted because packages-unverified is allow"
    if mode == "block":
        return False, "unverified and packages-unverified is block"
    return False, f"unverified and packages-unverified `{mode}` is unknown, which counts as block"


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to an `https://` address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 - urllib's signature
        if not newurl.lower().startswith("https://"):
            raise PackageRefused(f"a redirect leads to `{newurl}`; only https:// addresses are followed")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _response_socket(response: object) -> Optional[socket.socket]:
    """The socket under an http.client response, to set its time limit; None when it cannot be reached."""
    try:
        sock = response.fp.raw._sock  # type: ignore[attr-defined]  # no public way to it
    except AttributeError:
        return None
    return sock if hasattr(sock, "settimeout") else None


def _http_get(url: str, limit: int) -> bytes:
    """The body of an `https://` address, at most `limit` bytes, within NET_TIMEOUT per operation and NET_DEADLINE
    in all: before each read the socket's time limit is set to the time left (at most NET_TIMEOUT; not once the
    connection is closed, which happens when a body with Content-Length is read completely), so a server
    sending one byte at a time cannot hold the call past the deadline (FetchTimeout); anything that is no success
    is a PackageRefused naming the address."""
    opener = urllib.request.build_opener(_HttpsOnly)
    request = urllib.request.Request(url, headers={"User-Agent": "act-packages-fetch"})
    started = time.monotonic()

    def late() -> FetchTimeout:
        if time.monotonic() - started >= NET_DEADLINE - 0.5:
            return FetchTimeout(f"`{url}` took longer than {NET_DEADLINE} s")
        return FetchTimeout(f"`{url}` did not answer within {NET_TIMEOUT} s")

    try:
        with opener.open(request, timeout=NET_TIMEOUT) as response:
            length = response.headers.get("Content-Length", "")
            if length.isdigit() and int(length) > limit:
                raise PackageRefused(f"`{url}` announces {length} bytes, more than {limit}")
            sock = _response_socket(response)
            data = bytearray()
            while True:
                left = NET_DEADLINE - (time.monotonic() - started)
                if left <= 0:
                    raise FetchTimeout(f"`{url}` took longer than {NET_DEADLINE} s")
                if sock is not None and not response.isclosed() and sock.fileno() != -1:  # a fully read body closes the socket
                    sock.settimeout(min(NET_TIMEOUT, left))
                chunk = response.read1(65536)
                if not chunk:
                    break
                data += chunk
                if len(data) > limit:
                    raise PackageRefused(f"`{url}` gives more than {limit} bytes")
    except urllib.error.HTTPError as error:
        raise PackageRefused(f"`{url}` answered HTTP {error.code}")
    except urllib.error.URLError as error:
        if isinstance(error.reason, (TimeoutError, socket.timeout)):
            raise late()
        raise PackageRefused(f"`{url}` cannot be reached: {error.reason}")
    except (TimeoutError, socket.timeout):
        raise late()
    except (OSError, http.client.HTTPException) as error:
        raise PackageRefused(f"`{url}` cannot be read: {type(error).__name__}: {error}")
    except ValueError as error:  # an address that cannot be opened at all (an empty label: the IDNA encoding raises UnicodeError)
        raise PackageRefused(f"`{url}` is no address that can be opened: {type(error).__name__}: {error}")
    return bytes(data)


def _local_get(path: Path, limit: int) -> bytes:
    try:
        info = os.lstat(path)
    except OSError as error:
        raise PackageRefused(f"cannot read `{path}`: {error}")
    if actlib.is_redirect(info) or not stat.S_ISREG(info.st_mode):
        raise PackageRefused(f"`{path}` is a link or no plain file")
    if info.st_size > limit:
        raise PackageRefused(f"`{path}` holds {info.st_size} bytes, more than {limit}")
    try:
        return path.read_bytes()
    except OSError as error:
        raise PackageRefused(f"cannot read `{path}`: {error}")


def _index_packages(index: bytes, place: str) -> dict:
    """The `packages` object of the bytes of an `index.json`; a document of another shape is refused."""
    try:
        data = json.loads(index.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise PackageRefused(f"the index of `{place}` is not valid JSON")
    packages = data.get("packages") if isinstance(data, dict) else None
    if not isinstance(packages, dict):
        raise PackageRefused(f"the index of `{place}` has no `packages` object")
    return packages


def _index_entry(index: bytes, package_id: str, place: str) -> Optional[tuple[str, str, str]]:
    """(version, zip name, sig name) of `package_id` in the bytes of an `index.json`, None when it lists no such
    package; a document of another shape or a version or file name that is not plain is refused."""
    entry = _index_packages(index, place).get(package_id)
    if entry is None:
        return None
    return _entry_fields(package_id, entry)


def _entry_fields(package_id: str, entry: object) -> tuple[str, str, str]:
    """(version, zip name, sig name) of one index entry; an entry of another shape or a version or file name that is
    not plain is refused."""
    if not isinstance(entry, dict):
        raise PackageRefused(f"the index entry of `{package_id}` is no object")
    version, zip_name, sig_name = (entry.get(key) for key in ("version", "zip", "sig"))
    if not isinstance(version, str) or not VERSION_RE.match(version):
        raise PackageRefused(f"the index entry of `{package_id}` has no version X.Y.Z")
    for key, value in (("zip", zip_name), ("sig", sig_name)):
        if not isinstance(value, str) or not FILE_NAME_RE.match(value) or ".." in value:
            raise PackageRefused(f"the index entry of `{package_id}`: `{key}` must be a plain file name (no `/`, `\\`, "
                                 f"`..`, `:`), got {_shown(str(value))}")
    return version, zip_name, sig_name


def _source_get(place: str) -> Callable[[str, int], bytes]:
    """The reader of one source: `get(file name, byte limit)` gives the bytes of a file of an `https://` address or of
    a local folder; a UNC path, any other scheme or something that is no folder is refused before anything is opened."""
    if _is_unc(place):
        raise PackageRefused(f"source {_unc_reason(place)}")
    scheme = SCHEME_RE.match(place)
    if scheme and scheme.group(1).lower() != "https":
        raise PackageRefused(f"source `{place}`: only https:// addresses and local folders are sources "
                             f"(`{scheme.group(1)}://` is not)")
    if scheme:
        base = place if place.endswith("/") else place + "/"

        def get(name: str, limit: int) -> bytes:
            return _http_get(base + urllib.parse.quote(name), limit)
    else:
        folder = Path(place)
        if not folder.is_dir():
            raise PackageRefused(f"source `{place}` is not a folder")

        def get(name: str, limit: int) -> bytes:
            return _local_get(folder / name, limit)
    return get


def _fetch_one(place: str, package_id: str) -> Optional[tuple[str, bytes, bytes]]:
    """(version, zip bytes, sig bytes) from one source, None when its index lists no such package. A source is an
    `https://` address or a local folder holding `index.json`."""
    get = _source_get(place)
    found = _index_entry(get("index.json", MAX_INDEX_BYTES), package_id, place)
    if found is None:
        return None
    version, zip_name, sig_name = found
    return version, get(zip_name, MAX_BYTES), get(sig_name, MAX_BYTES)


def _store(root: Path, items: list[tuple[str, bytes]]) -> list[str]:
    """Write each (file name, bytes) into `<root>/.act-local/packages/` through a temporary name and a rename, all
    temporary files first so a failure leaves the final names as they were. A file of the same name is replaced only
    when its content differs. Returns one line per file saying what happened."""
    created: list[Path] = []
    current = root
    for part in STAGING_PARTS[:2]:
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            os.mkdir(current)
            created.append(current)
            continue
        if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
            raise PackageRefused(f"`{current}` is a link or no folder")
    notes: list[str] = []
    pending: list[tuple[Path, Path]] = []
    done = False
    try:
        for name, data in items:
            final = current / name
            try:
                info = os.lstat(final)
            except FileNotFoundError:
                info = None
            replaced = False
            if info is not None:
                if actlib.is_redirect(info) or not stat.S_ISREG(info.st_mode):
                    raise PackageRefused(f"`{final}` is a link or no plain file; left alone")
                if final.read_bytes() == data:
                    notes.append(f"unchanged .act-local/packages/{name} (same content)")
                    continue
                replaced = True
            temp = current / f".{name}.{secrets.token_hex(4)}.part"
            with open(temp, "xb") as out:
                out.write(data)
            pending.append((temp, final))
            notes.append(f"{'replaced' if replaced else 'wrote'} .act-local/packages/{name} ({len(data)} bytes"
                         + (", content differs)" if replaced else ")"))
        for temp, final in pending:
            os.replace(temp, final)
        pending = []
        done = True
    finally:
        for temp, _ in pending:
            try:
                os.remove(temp)
            except OSError:
                pass
        if not done:
            _remove_empty(created)
    return notes


def _sources(place: Optional[str], root: Path) -> list[str]:
    """`--source` alone, else the comma list of `packages-sources` in order."""
    if place:
        return [place]
    return [item.strip() for item in actlib.read_config(root).get("packages-sources", DEFAULT_SOURCES).split(",")
            if item.strip()]


def _packages_base(root: Path) -> Path:
    return root / ".act-local" / "packages"


class FetchedDamaged(PackageRefused):
    """`.act-local/packages/fetched.json` exists but cannot be used. Nothing may then be taken for a local zip: a fetched
    zip would pass as a local one, and an old one would win over a newer release."""

    def __init__(self, why: str) -> None:
        super().__init__(f"`.act-local/packages/{FETCHED_FILE}` is damaged ({why}), so it is unknown which zips `fetch` wrote; "
                         f"delete that file and the zips beside it that `fetch` wrote, then run `fetch` again")


def _read_fetched(root: Path) -> dict[str, dict]:
    """What `fetch` recorded in `.act-local/packages/fetched.json`: zip name -> {source, sha256, date}. A file that is
    missing gives {}: every zip is then a local one. A file that is no plain file, cannot be read or is of another shape
    raises FetchedDamaged (a PackageRefused naming the file and the way out)."""
    path = _packages_base(root) / FETCHED_FILE
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise FetchedDamaged(f"{type(error).__name__}")
    try:
        if actlib.is_redirect(info) or not stat.S_ISREG(info.st_mode):
            raise FetchedDamaged("a link or no plain file")
        if info.st_size > MAX_INDEX_BYTES:
            raise FetchedDamaged(f"more than {MAX_INDEX_BYTES} bytes")
        data = json.loads(path.read_bytes().decode("utf-8"))
    except OSError as error:
        raise FetchedDamaged(f"{type(error).__name__}")
    except ValueError:  # a file that is not UTF-8 raises UnicodeDecodeError, a ValueError
        raise FetchedDamaged("no valid UTF-8 JSON")
    if not isinstance(data, dict):
        raise FetchedDamaged("no JSON object")
    return {name: item for name, item in data.items() if isinstance(item, dict)}


def _fetched_json(records: dict[str, dict]) -> bytes:
    return (json.dumps(dict(sorted(records.items())), indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _file_sha256(path: Path) -> Optional[str]:
    """The sha256 of a plain file of at most MAX_BYTES, None for anything else."""
    try:
        info = os.lstat(path)
        if actlib.is_redirect(info) or not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return None
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _is_release_zip(records: dict[str, dict], path: Path) -> bool:
    """True when `path` is a zip `fetch` wrote: listed in fetched.json under its name with the sha256 of the bytes it has
    now. A zip or folder that is not listed so (or was changed since) is local."""
    record = records.get(path.name)
    digest = _file_sha256(path) if record else None
    return digest is not None and record is not None and record.get("sha256") == digest


def _forget_fetched(root: Path, names: list[str]) -> None:
    """Drop the records of zips that were deleted (the file goes with the last record)."""
    try:
        records = _read_fetched(root)
    except FetchedDamaged as error:
        print(f"remove: {error}", file=sys.stderr)
        return
    left = {name: item for name, item in records.items() if name not in names}
    if left == records:
        return
    path = _packages_base(root) / FETCHED_FILE
    try:
        if left:
            actlib.write_text_atomic(path, _fetched_json(left).decode("utf-8"))
        else:
            path.unlink()
    except OSError as error:
        print(f"remove: could not update .act-local/packages/{FETCHED_FILE} ({type(error).__name__})", file=sys.stderr)


def cmd_fetch(package_id: str, place: Optional[str], root: Path) -> int:
    """Download `<id>`'s zip and signature from the first source that lists it (`--source` or the config key
    `packages-sources`), keep them as `.act-local/packages/<id>-<version>.zip` and `.zip.sig`, record where the zip came
    from in `.act-local/packages/fetched.json`, print the origin. Never unpacks and never activates. Exit 0 done, 1 not
    fetched or the signature is bad, 2 usage."""
    return _fetch_into(package_id, place, root)[0]


def _fetch_into(package_id: str, place: Optional[str], root: Path) -> tuple[int, Optional[Path]]:
    """`cmd_fetch` that also gives the zip it kept: (exit code, path of the zip; None when nothing was kept or the
    signature is bad)."""
    if not ID_RE.match(package_id):
        print(f"fetch: `{package_id}` is no package id (^[a-z][a-z0-9-]{{1,30}}$)", file=sys.stderr)
        return 2, None
    sources = _sources(place, root)
    if not sources:
        print("fetch: no source (`packages-sources` is empty and no --source was given)", file=sys.stderr)
        return 2, None
    problems: list[str] = []
    for source in sources:
        try:
            found = _fetch_one(source, package_id)
        except FetchTimeout as error:
            print(f"fetch: {error}; aborted, nothing was written", file=sys.stderr)
            return 1, None
        except PackageRefused as error:
            problems.append(f"{source}: {error}")
            continue
        if found is None:
            problems.append(f"{source}: the index lists no package `{package_id}`")
            continue
        version, zip_bytes, sig_bytes = found
        name = f"{package_id}-{version}.zip"
        try:
            records = _read_fetched(root)
        except FetchedDamaged as error:
            print(f"fetch: {error}; nothing was kept", file=sys.stderr)
            return 1, None
        records[name] = {"source": source, "sha256": hashlib.sha256(zip_bytes).hexdigest(),
                         "date": datetime.date.today().isoformat()}
        try:
            notes = _store(root, [(name, zip_bytes), (name + ".sig", sig_bytes), (FETCHED_FILE, _fetched_json(records))])
        except (PackageRefused, OSError) as error:
            print(f"fetch: {error}; nothing was kept", file=sys.stderr)
            return 1, None
        print(f"fetch: {package_id} {version} from {source}")
        for note in notes:
            if FETCHED_FILE not in note:
                print(f"  {note}")
        kept = _packages_base(root) / name
        state, why = origin(kept, root)
        print(f"origin: {state} ({why})")
        if state == "bad":
            print("fetch: the signature does not verify; do not add this package", file=sys.stderr)
            return 1, None
        return 0, kept
    print(f"fetch: no source delivered `{package_id}`", file=sys.stderr)
    for problem in problems:
        print(f"- {problem}", file=sys.stderr)
    return 1, None


def _print_refused(source: "Path | str", reasons: list[str]) -> int:
    print(f"refused: {source}", file=sys.stderr)
    for reason in reasons:
        print(f"- {reason}", file=sys.stderr)
    return 1


def cmd_plan(source: Path, root: Path) -> int:
    """Stage a zip or folder, read its origin and admission, print z1's plan of the staged copy; the staging is
    removed in every case."""
    try:
        staged = stage(source, root)
    except PackageRefused as error:
        return _print_refused(source, error.reasons)
    try:
        result = analyze(staged.folder, root)
        if result.reasons:
            return _print_refused(source, result.reasons)
        state, why = origin(staged.copy, root, staged.zip_path.name if staged.zip_path else None)
        admitted, note = admission(state, root)
        print("\n".join(render_plan(result, [f"origin: {state} ({why})",
                                              f"admitted: {'yes' if admitted else 'no'} ({note})"])))
    finally:
        discard(staged)
    return 0


# --- add and remove: the human's way to make a package active, inactive or newer ----------------------------------
# Always plan and diff first, then an explicit yes with a code; every write is derived from the lock record and the
# package folder (package_load), so the way back is the same derivation without the package.

INDEX_TEXT_LIMIT = 20000   # characters of one optional text field of an index entry
INDEX_LINE_LIMIT = 160     # characters of one value `index` prints on its line


@dataclass
class IndexRow:
    """One package of an index: the fields `fetch` needs and the optional ones a person reads."""
    id: str
    version: str
    contents: str = ""
    tools: list[str] = field(default_factory=list)
    stack: list[str] = field(default_factory=list)
    red: Optional[str] = None


def _entry_text(package_id: str, key: str, value: object) -> str:
    if not isinstance(value, str) or len(value) > INDEX_TEXT_LIMIT:
        raise PackageRefused(f"the index entry of `{package_id}`: `{key}` must be text of at most {INDEX_TEXT_LIMIT} "
                             "characters")
    return value


def _entry_list(package_id: str, key: str, value: object) -> list[str]:
    """A comma list or a list of strings as a list of non-empty items."""
    if isinstance(value, str):
        items: list[str] = value.split(",")
    elif isinstance(value, list) and all(isinstance(item, str) for item in value):
        items = value
    else:
        raise PackageRefused(f"the index entry of `{package_id}`: `{key}` must be a comma list or a list of strings")
    found = [item.strip() for item in items if item.strip()]
    if len(found) > 50 or any(len(item) > 80 for item in found):
        raise PackageRefused(f"the index entry of `{package_id}`: `{key}` has more than 50 items or an item over 80 "
                             "characters")
    return found


def _index_rows(index: bytes, place: str) -> list[IndexRow]:
    """Every package of the bytes of an `index.json`, sorted by id. One entry that is bad (an id that is no package id,
    a version, file name or optional field of the wrong kind) refuses the whole file."""
    rows: list[IndexRow] = []
    for package_id, entry in sorted(_index_packages(index, place).items()):
        if not ID_RE.match(package_id):
            raise PackageRefused(f"the index of `{place}` lists {_shown(package_id)}, which is no package id")
        version, _, _ = _entry_fields(package_id, entry)
        row = IndexRow(package_id, version)
        if "contents" in entry:
            row.contents = _entry_text(package_id, "contents", entry["contents"])
        if "tools" in entry:
            row.tools = _entry_list(package_id, "tools", entry["tools"])
        if "stack" in entry:
            row.stack = _entry_list(package_id, "stack", entry["stack"])
        if "red" in entry:
            row.red = _entry_text(package_id, "red", entry["red"])
            if not row.red.strip():
                raise PackageRefused(f"the index entry of `{package_id}`: `red` is empty; leave it out for a package "
                                     "that is not red")
        rows.append(row)
    return rows


def _line_text(text: str) -> str:
    """The first non-empty line of `text`, printable characters only, cut to INDEX_LINE_LIMIT."""
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    first = "".join(ch if ch.isprintable() else " " for ch in first)
    return first if len(first) <= INDEX_LINE_LIMIT else first[:INDEX_LINE_LIMIT - 3] + "..."


def _resting_folders(root: Path, packages: dict[str, dict]) -> list[str]:
    """The folders under `.act-local/packages/` that the lock does not record (they rest)."""
    resting: list[str] = []
    base = root / ".act-local" / "packages"
    if base.is_dir():
        for entry in sorted(base.iterdir(), key=lambda p: p.name):
            try:
                info = os.lstat(entry)
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode) and not actlib.is_redirect(info) and entry.name not in packages \
                    and not entry.name.startswith("."):
                resting.append(entry.name)
    return resting


def _lock_unreadable(root: Path) -> bool:
    return (root / ".act-lock.json").exists() and actlib.read_lock_at(root) is None


def cmd_index(place: Optional[str], as_json: bool, root: Path) -> int:
    """List the packages of the first source (`--source` or `packages-sources`, in order) whose `index.json` can be
    read and is good, marking those the lock records (`active`, `broken`) and the folders resting. Same source rules
    as `fetch`; writes nothing. Exit 0, 1 when no source delivers or the lock cannot be read, 2 usage."""
    if _lock_unreadable(root):
        print("index: .act-lock.json cannot be read (not UTF-8 or no JSON object); fix or restore it first",
              file=sys.stderr)
        return 1
    sources = _sources(place, root)
    if not sources:
        print("index: no source (`packages-sources` is empty and no --source was given)", file=sys.stderr)
        return 2
    problems: list[str] = []
    for source in sources:
        try:
            rows = _index_rows(_source_get(source)("index.json", MAX_INDEX_BYTES), source)
        except FetchTimeout as error:
            print(f"index: {error}; aborted", file=sys.stderr)
            return 1
        except PackageRefused as error:
            problems.append(f"{source}: {error}")
            continue
        for problem in problems:
            print(f"index: skipped {problem}", file=sys.stderr)
        return _print_index(source, rows, root, as_json)
    print("index: no source delivered an index", file=sys.stderr)
    for problem in problems:
        print(f"- {problem}", file=sys.stderr)
    return 1


def _print_index(source: str, rows: list[IndexRow], root: Path, as_json: bool) -> int:
    packages = actlib.read_packages(root)
    resting = set(_resting_folders(root, packages))
    found: list[dict[str, object]] = []
    for row in rows:
        entry = packages.get(row.id)
        broken = bool(entry is not None and package_load.read_package(root, row.id, entry).problems)
        active = str(entry.get("version") or "-") if entry is not None else None
        found.append({"id": row.id, "version": row.version, "contents": row.contents, "tools": row.tools,
                      "stack": row.stack, "red": row.red, "active": active, "broken": broken,
                      "resting": row.id in resting,
                      "newer": bool(entry is not None and _is_older(active, row.version))})
    if as_json:
        print(json.dumps({"source": source, "packages": found}, indent=2, ensure_ascii=True))
        return 0
    print(f"index: {source} ({len(found)} package{'' if len(found) == 1 else 's'})")
    for item in found:
        marks: list[str] = []
        if item["active"] is not None:
            marks.append(f"active {item['active']}" + (", broken" if item["broken"] else "")
                         + (", newer in the index" if item["newer"] else ""))
        if item["resting"]:
            marks.append("resting")
        parts = [f"  {item['id']} {item['version']}"]
        if marks:
            parts.append(f"[{'; '.join(marks)}]")
        if item["contents"]:
            parts.append(f"contents: {_line_text(str(item['contents']))}")
        if item["tools"]:
            parts.append(f"tools: {_line_text(', '.join(item['tools']))}")  # type: ignore[arg-type]
        if item["stack"]:
            parts.append(f"stack: {_line_text(', '.join(item['stack']))}")  # type: ignore[arg-type]
        if item["red"] is not None:
            parts.append(f"RED {_line_text(str(item['red']))}")
        print("  ".join(parts))
    return 0


CONFIG_REL = "docs/ai/config.md"
LOCK_REL = ".act-lock.json"
CACHE_REL = ".act-local/cache.json"
CODE_LENGTH = 12        # hex digits of the raw-bytes package hash a `--yes` must carry
INSTALL_TIMEOUT = 300   # seconds an install.py may take
INSTALL_OUTPUT_LIMIT = 20000  # bytes of an install.py's output that are shown


@dataclass
class Candidate:
    """A package that is staged, read, admitted and refused for no reason: ready to be shown or installed."""
    staged: Staged
    result: Analysis
    state: str
    why: str
    note: str
    entry: dict
    code: str
    source: Optional[Path] = None
    digest: str = ""   # the raw package hash in full (`code` is its start)

    @property
    def package_id(self) -> str:
        return self.result.package_id


def raw_hash(folder: Path, files: "list[str] | dict[str, str]") -> str:
    """The package hash computed over the raw bytes of every file, with no line-ending folding: any byte that changes
    after the plan was shown changes it. (The lock's `sha256` stays as it is: over the LF form, so it reads the same on
    every machine.)"""
    hashes: dict[str, str] = {}
    for rel in files:
        try:
            hashes[rel] = hashlib.sha256((folder / rel).read_bytes()).hexdigest()
        except OSError as error:
            raise PackageRefused(f"`{rel}` cannot be read: {type(error).__name__}")
    return actlib.package_hash(hashes)


def raw_code(folder: Path, files: "list[str] | dict[str, str]") -> str:
    """The `--yes` code of a package: the first CODE_LENGTH hex digits of `raw_hash`."""
    return raw_hash(folder, files)[:CODE_LENGTH]


def newest_zip(root: Path, package_id: str) -> Optional[Path]:
    """The `<id>-<version>.zip` of the highest version in `.act-local/packages/`, a plain file only; None when none."""
    base = root / ".act-local" / "packages"
    pattern = re.compile(re.escape(package_id) + r"-(\d+)\.(\d+)\.(\d+)\.zip\Z")
    newest: Optional[tuple[tuple[int, int, int], Path]] = None
    try:
        names = os.listdir(base)
    except OSError:
        return None
    for name in sorted(names):
        match = pattern.match(name)
        if not match:
            continue
        try:
            info = os.lstat(base / name)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode) or actlib.is_redirect(info):
            continue
        key = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if newest is None or key > newest[0]:
            newest = (key, base / name)
    return newest[1] if newest else None



def _resolve_source(arg: str, root: Path) -> Path:
    """What `add <arg>` reads: a path as given, or for a bare package id the newest fetched zip, else the resting
    folder `.act-local/packages/<id>/` (read as a folder, so unverified); refused naming `fetch` when there is neither.
    An id-shaped argument is always an id: a folder of that name is given as `./<name>`."""
    if not ID_RE.match(arg):
        return Path(arg)
    found = newest_zip(root, arg)
    if found is not None:
        return found
    folder = root / ".act-local" / "packages" / arg
    try:
        info = os.lstat(folder)
    except OSError:
        info = None
    if info is not None and stat.S_ISDIR(info.st_mode) and not actlib.is_redirect(info):
        return folder
    raise PackageRefused(f"no package `{arg}` in .act-local/packages/ (neither a zip `{arg}-<version>.zip` nor a folder "
                         f"`{arg}/`); get it with: python .act/scripts/packages.py fetch {arg}")


def named_by_id(arg: str, source: Path, result: Analysis) -> list[str]:
    """What `add <id>` takes by name must be what its name says: the package.md of the zip or folder carries that id,
    and a zip `<id>-<version>.zip` carries that version. Each difference is a reason."""
    reasons: list[str] = []
    if result.package_id != arg:
        reasons.append(f"you asked for `{arg}`, but package.md says id `{result.package_id}` ({source.name})")
    named = re.fullmatch(re.escape(arg) + r"-(\d+\.\d+\.\d+)\.zip", source.name)
    if named and result.header.get("version") != named.group(1):
        reasons.append(f"the file name says version {named.group(1)}, but package.md says version "
                       f"{result.header.get('version')} ({source.name})")
    return reasons


def declared_settings(manifest: Optional[bytes]) -> list[tuple[str, str]]:
    """(key, question) of each `- <key>: <question>` line of the `## settings` section of a package.md, in order.
    Reads the bytes it is given and nothing else; a line that is no list line is skipped (`analyze` refuses it)."""
    if manifest is None:
        return []
    found: list[tuple[str, str]] = []
    for line in package_scan.manifest_sections(manifest.decode("utf-8", errors="replace")).get("settings", []):
        match = LIST_RE.match(line)
        if match:
            key, _, question = match.group(1).partition(":")
            found.append((key.strip(), question.strip()))
    return found


def _is_older(new: object, old: object) -> bool:
    """True when both are `X.Y.Z` versions and `new` is the lower one."""
    low, high = stable(str(new)), stable(str(old))
    return low is not None and high is not None and low < high


def _provenance(root: Path, staged: Staged) -> tuple[str, str]:
    """(origin, mark). Origin is `release` for a zip that `fetch` wrote from an `https://` source (listed in fetched.json
    under its name with the sha256 of the zip that was staged and that source), `local` for any other zip, for a folder
    and for a zip fetched from a source folder the owner named. The mark is empty for the plain cases (a zip with no
    record, a record of an `https://` source) and names what fetched.json says otherwise (a source folder, a record
    that does not fit the zip): the `--yes` code covers it, so a fetched.json changed after the plan refuses the run.
    A damaged fetched.json raises FetchedDamaged."""
    if staged.zip_path is None or staged.copy is None:
        return "local", ""
    record = _read_fetched(root).get(staged.zip_path.name)
    if record is None:
        return "local", ""
    digest = _file_sha256(staged.copy)
    if digest is None or record.get("sha256") != digest:
        return "local", "record does not fit the zip"
    source = str(record.get("source") or "")
    if source.lower().startswith("https://"):
        return "release", ""
    return "local", f"record names the source {source}"


def _prepare(arg: str, root: Path, source: Optional[Path] = None, expect_id: Optional[str] = None) -> Candidate:
    """Stage what `arg` names (or the zip or folder `source` when it is given), read it, find its origin and admission.
    A package id as `arg`, or `expect_id`, must be the id (and a zip name's version the version) its package.md says. Any
    refusal raises PackageRefused with every reason and removes the staging; otherwise the caller owns the staging
    (`discard`)."""
    if source is None:
        source = _resolve_source(arg, root)
    staged = stage(source, root)
    try:
        result = analyze(staged.folder, root)
        zip_name = staged.zip_path.name if staged.zip_path else None
        state, why = origin(staged.copy, root, zip_name)
        admitted, note = admission(state, root)
        reasons = list(result.reasons)
        wanted = expect_id or (arg if ID_RE.match(arg) else None)
        if not result.reasons and wanted:
            reasons += named_by_id(wanted, source, result)
        if not admitted:
            reasons.append(f"not admitted: {note}")
        if reasons:
            raise PackageRefused(reasons)
        origin_from, mark = _provenance(root, staged)
        entry = lock_entry(result, zip_name or f"folder {source.name}", state, origin_from)
        digest = raw_hash(staged.folder, result.files)
        if mark:
            digest = hashlib.sha256(f"{digest}\n{mark}\n".encode("utf-8")).hexdigest()
        return Candidate(staged, result, state, why, note, entry, digest[:CODE_LENGTH], source, digest)
    except BaseException:
        discard(staged)
        raise


def _quote(text: str) -> str:
    """`text` as one word of a command line a person can paste."""
    return text if re.fullmatch(r"[A-Za-z0-9_./:\\+=@%-]+", text) else '"' + text.replace('"', '\\"') + '"'


def _current(root: Path, rel: str) -> Optional[bytes]:
    try:
        return (root / rel).read_bytes()
    except OSError:
        return None


def _read_config(root: Path) -> Optional[str]:
    """docs/ai/config.md as text, None when it is missing."""
    try:
        return (root / CONFIG_REL).read_bytes().decode("utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise PackageRefused(f"{CONFIG_REL} is not valid UTF-8; nothing was changed")
    except OSError as error:
        raise PackageRefused(f"{CONFIG_REL} cannot be read: {error}")


def _config_after(before: Optional[str], package_id: str, old: Optional[dict], checks: list[tuple[str, str]],
                  settings: Optional[list[str]] = None) -> Optional[str]:
    """The config text after the package's check rows are set (an update gives the old version's rows back first and
    drops the settings rows the new version, which declares the keys `settings`, no longer asks); None when there is
    no config file and nothing to set. A row that cannot be set raises PackageRefused."""
    if before is None:
        if checks:
            raise PackageRefused(f"{CONFIG_REL} is missing: the package sets check rows there")
        return None
    text = before
    try:
        if old is not None:
            text = config.revert_package_checks(text, package_id)
            if settings is not None:
                text = config.prune_package_settings(text, package_id, settings)
        if checks:
            text = config.apply_package_checks(text, package_id, checks)
    except config.PackageCheckConflict as error:
        raise PackageRefused(f"{CONFIG_REL}: {error}")
    return text


def _rules_md_was_generated(root: Path) -> bool:
    """True when docs/ai/local/rules.md is as the lock's `generated` map recorded it, for the project this process
    runs in -- the condition under which package_load.sync_packages records the hash of the file it regenerates."""
    try:
        if Path(actlib.repo_root()).resolve() != root.resolve():
            return False
        return actlib.generated_unchanged(root / package_load.RULES_MD, actlib.read_generated(root).get(package_load.RULES_MD, ""))
    except (OSError, RuntimeError):
        return False


def _lock_after(root: Path, package_id: str, entry: Optional[dict], plan: Optional["package_load.Plan"]) -> Optional[bytes]:
    """`_lock_after_many` for one package."""
    return _lock_after_many(root, {package_id: entry}, plan)


def _lock_after_many(root: Path, entries: dict[str, Optional[dict]], plan: Optional["package_load.Plan"]) -> Optional[bytes]:
    """The bytes `.act-lock.json` holds when each entry is recorded for its package id (None: the package is dropped) and
    the loading in `plan` has run: the lock's record of the copies (`package_copies`), the template copies put back,
    no empty `packages` or `package_copies` key, the hash of the regenerated rule file in `generated`. Mirrors
    actlib.merge_package/drop_package and package_load's writers; the probe compares it with what the real run
    leaves."""
    data = actlib.read_lock_at(root)
    if data is None:
        return None
    wanted = dict(data)
    raw = wanted.get(actlib.PACKAGES_LOCK_KEY)
    packages = dict(raw) if isinstance(raw, dict) else {}
    for package_id, entry in entries.items():
        if entry is None:
            packages.pop(package_id, None)
        else:
            packages[package_id] = entry
    wanted[actlib.PACKAGES_LOCK_KEY] = packages
    if plan is not None:
        rules_data = plan.writes.get(package_load.RULES_MD)
        if rules_data is not None and _rules_md_was_generated(root):
            # sync_packages records the hash of the rule file it regenerated, when the one there was the generated one
            generated = actlib.read_generated(root)
            generated[package_load.RULES_MD] = actlib.generated_hash_of(rules_data)
            generated = dict(sorted(generated.items()))
            if generated != wanted.get(actlib.GENERATED_KEY, {}):
                wanted[actlib.GENERATED_KEY] = generated
        if plan.record:
            wanted[package_load.COPIES_KEY] = dict(sorted(plan.record.items()))
        else:
            wanted.pop(package_load.COPIES_KEY, None)
        if plan.restored and isinstance(wanted.get("copies"), dict):
            wanted["copies"] = {**wanted["copies"], **plan.restored}
    if wanted.get(actlib.PACKAGES_LOCK_KEY) == {}:
        del wanted[actlib.PACKAGES_LOCK_KEY]
    return (json.dumps(wanted, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _diff_lines(rel: str, before: Optional[bytes], after: Optional[bytes]) -> list[str]:
    """A unified diff of one project file; `/dev/null` for a file that is new or goes."""
    try:
        old = [] if before is None else before.decode("utf-8").splitlines()
        new = [] if after is None else after.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return [f"Binary file {rel} differs"]
    lines = list(difflib.unified_diff(old, new, "/dev/null" if before is None else f"a/{rel}",
                                      "/dev/null" if after is None else f"b/{rel}", lineterm=""))
    return lines or [f"{rel}: only line endings or the final newline differ"]


def _render_changes(root: Path, target: dict[str, Optional[bytes]]) -> list[str]:
    """The list of project files whose content would change (project path -> new bytes, None = the file goes), then
    one unified diff for each."""
    changed = {rel: (_current(root, rel), data) for rel, data in sorted(target.items()) if _current(root, rel) != data}
    if not changed:
        return ["project files this changes: none"]
    out = [f"project files this changes ({len(changed)}):"]
    for rel, (before, after) in changed.items():
        out.append(f"  {'new' if before is None else 'deleted' if after is None else 'changed':<8}{rel}")
    for rel, (before, after) in changed.items():
        out.append("")
        out += _diff_lines(rel, before, after)
    return out


def _print_scan(candidate: Candidate, root: Path) -> None:
    """With `packages-unverified: scan`, the findings of the static scan of an unverified package, red on a terminal."""
    mode = actlib.read_config(root).get("packages-unverified", "block").strip("`").strip().lower()
    if candidate.state != "unverified" or mode != "scan":
        return
    findings = package_scan.scan(candidate.staged.folder)
    print("scan of the unverified package (packages-unverified: scan; a clean scan is no endorsement):")
    red, reset = (package_scan.RED, package_scan.RESET) if sys.stdout.isatty() else ("", "")
    for finding in findings or ["(no findings)"]:
        print(f"  {red}{finding}{reset}")


def _add_notes(candidate: Candidate, old: Optional[dict], root: Path) -> list[str]:
    """What `add` does besides writing the files shown: the kind of install, what an update drops and what happens to
    the folder that stands in the way."""
    result, entry = candidate.result, candidate.entry
    version = entry.get("version", "?")
    where = f".act-local/packages/{candidate.package_id}/"
    dest = root / ".act-local" / "packages" / candidate.package_id
    if old is None:
        lines = [f"install {candidate.package_id} {version} (new)"]
    else:
        kind = "downgrade" if _is_older(version, old.get("version")) else "update"
        lines = [f"{kind} {candidate.package_id} {old.get('version') or '?'} → {version}"]
        kept = {unit for unit in entry.get("units", []) if isinstance(unit, str)}
        old_units = old.get("units") if isinstance(old.get("units"), list) else []
        lines += [f"drops {unit} (its copy goes)" for unit in old_units if isinstance(unit, str) and unit not in kept]
    if old is not None:
        lines.append(f"folder {where} is replaced by this package (the old version's folder is deleted)")
    elif _folder_state(dest) == "folder":
        try:
            same = candidate.source is not None and Path(candidate.source).resolve() == dest.resolve()
        except OSError:
            same = False
        if same:
            lines.append(f"the resting folder {where} is the source: it is copied and then replaced by the copy")
        else:
            lines.append(f"the resting folder {where} (not in the lock) is replaced by this package and deleted")
    else:
        lines.append(f"folder {where} is made from this package")
    if result.header.get("contains-code") == "yes" and "install.py" in result.files:
        lines.append("install.py runs once after the files are in place (time limit "
                     f"{INSTALL_TIMEOUT} s; it stays installed when it fails)")
    if "install.md" in result.files:
        lines.append(f"install.md: after the install the AI agent is told to follow .act-local/packages/"
                     f"{candidate.package_id}/install.md")
    return lines


def _what(error: BaseException) -> str:
    """An error as text for a message: the class and, for an OS error, the path and the system's words -- never the
    content of a file."""
    if isinstance(error, OSError) and error.filename:
        return f"{type(error).__name__} on `{error.filename}`: {error.strerror or ''}".rstrip(": ")
    return f"{type(error).__name__}: {error}"


def _shown_output(path: Path) -> list[str]:
    """The lines an install.py wrote to its output file, cut at INSTALL_OUTPUT_LIMIT bytes."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(INSTALL_OUTPUT_LIMIT + 1)
    except OSError as error:
        return [f"(the output could not be read: {type(error).__name__})"]
    cut = len(data) > INSTALL_OUTPUT_LIMIT
    lines = data[:INSTALL_OUTPUT_LIMIT].decode("utf-8", errors="replace").splitlines()
    if cut:
        lines = lines[:-1] + [f"(output cut after {INSTALL_OUTPUT_LIMIT} bytes; the rest is not shown)"]
    return lines


def _run_install(root: Path, package_id: str, staging: Path) -> int:
    """Run the installed package's install.py once (argument list, cwd the project root, time limit). Its output goes
    to a file in the staging folder, so a child process it leaves behind cannot hold the run up; at the time limit
    the whole process tree is ended (actlib.end_process_tree). The output is shown afterwards, bounded. 0 ok."""
    script = root / ".act-local" / "packages" / package_id / "install.py"
    remove_hint = f"to take the package out again: python .act/scripts/packages.py remove {package_id}"
    out_path = staging / "install-output.txt"
    timed_out = False
    try:
        with open(out_path, "wb") as sink:
            proc = subprocess.Popen([sys.executable, str(script)], cwd=root, stdin=subprocess.DEVNULL, stdout=sink,
                                    stderr=subprocess.STDOUT, start_new_session=(os.name != "nt"))
            try:
                code = proc.wait(timeout=INSTALL_TIMEOUT)
            except subprocess.TimeoutExpired:
                actlib.end_process_tree(proc)
                timed_out, code = True, 1
            except BaseException:  # Ctrl+C in a manual run: never leave the install behind
                actlib.end_process_tree(proc)
                raise
    except OSError as error:
        print(f"add: install.py of `{package_id}` could not run ({_what(error)}); the package stays installed; " + remove_hint,
              file=sys.stderr)
        return 1
    for line in _shown_output(out_path):
        print(f"  install.py: {line}")
    with contextlib.suppress(OSError):  # a process it left behind may still hold the file: the staging stays then
        out_path.unlink()
    if timed_out:
        print(f"add: install.py of `{package_id}` did not finish within {INSTALL_TIMEOUT} s (it and what it started were "
              f"ended); the package stays installed; " + remove_hint, file=sys.stderr)
        return 1
    if code != 0:
        print(f"add: install.py of `{package_id}` exited with {code}; the package stays installed; " + remove_hint,
              file=sys.stderr)
        return 1
    return 0


@dataclass
class _Undo:
    """What `add` did so far, so a failure puts the project back."""
    dest: Path
    old_entry: Optional[dict]
    aside: Optional[Path] = None       # where the old folder was moved to
    folder_in: bool = False            # the new folder stands at dest
    locked: bool = False               # the lock write was started: it may hold the new entry, fully or in part
    lock_was: Optional[bytes] = None   # the lock's bytes before
    config_was: Optional[bytes] = None
    config_written: bool = False       # the config write was started
    saved: dict[str, Optional[bytes]] = field(default_factory=dict)  # files the loading may write: their bytes before


def _attempt(problems: list[str], what: str, step: "Callable[[], object]") -> None:
    """Run one undo step; a failure is named in `problems` and the next step still runs."""
    try:
        step()
    except Exception as error:  # noqa: BLE001 - every step is tried and each failure is named
        problems.append(f"{what}: {_what(error)}")


def _snapshot(root: Path, plan: Optional["package_load.Plan"]) -> dict[str, Optional[bytes]]:
    """The bytes (None = the file does not exist) of every project file the loading can write: what the plan writes,
    `docs/ai/local/rules.md` (the cut of its import lines) and `.act-local/cache.json` (an older `generated` map
    leaves it with the first write of the hashes into the lock, which the saved lock bytes put back too)."""
    rels = set(plan.writes) if plan is not None else set()
    return {rel: _current(root, rel) for rel in sorted(rels | {package_load.RULES_MD, CACHE_REL})}


def _restore_files(root: Path, saved: dict[str, Optional[bytes]], problems: list[str]) -> None:
    """Put the files of `_snapshot` back byte for byte; one that did not exist is deleted and the empty folders its
    copy left are removed."""
    for rel, data in saved.items():
        def step(rel: str = rel, data: Optional[bytes] = data) -> None:
            path = root / rel
            if data is None:
                if os.path.lexists(path):
                    path.unlink()
                package_load._prune(root, rel)
            elif _current(root, rel) != data:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        _attempt(problems, f"restore {rel}", step)


def _rollback(root: Path, package_id: str, undo: _Undo, staging: Path) -> list[str]:
    """Undo what `add` did, in the reverse order; every step on its own, each failure named in the result. The
    lock, the config and the files the loading may have written come back from their saved bytes: nothing is derived
    again, and nothing runs before the first write."""
    problems: list[str] = []
    if undo.folder_in:
        _attempt(problems, "take the new folder out again", lambda: os.replace(undo.dest, staging / "failed"))
    if undo.aside is not None:
        _attempt(problems, "put the old folder back", lambda: os.replace(undo.aside, undo.dest))
    if undo.locked and undo.lock_was is not None:
        _attempt(problems, f"restore {LOCK_REL}", lambda: (root / LOCK_REL).write_bytes(undo.lock_was))
    if undo.config_written and undo.config_was is not None:
        _attempt(problems, f"restore {CONFIG_REL}", lambda: (root / CONFIG_REL).write_bytes(undo.config_was))
    if undo.locked:
        _restore_files(root, undo.saved, problems)
    return problems


def _install(candidate: Candidate, old: Optional[dict], config_before: Optional[str], config_after: Optional[str],
             root: Path, plan: "package_load.Plan", verb: str = "add") -> int:
    """`_install_run` as an exit code."""
    return _install_run(candidate, old, config_before, config_after, root, plan, verb)[0]


def _install_run(candidate: Candidate, old: Optional[dict], config_before: Optional[str], config_after: Optional[str],
                 root: Path, plan: "package_load.Plan", verb: str = "add") -> tuple[int, bool]:
    """The writes of `add --yes`, in the order: the folder (an old one moved aside first), docs/ai/config.md, the lock
    entry, then package_load.sync_packages. A failure on the way puts everything back and exits 1. Gives (exit code,
    whether everything was put back): an install.py that fails leaves the package installed, so (1, False). `verb` is the
    command a failure is reported under (`add`, `install`, `update`)."""
    package_id = candidate.package_id
    staging = candidate.staged.staging
    dest = root / ".act-local" / "packages" / package_id
    undo = _Undo(dest, old)
    try:
        try:
            info = os.lstat(dest)
        except FileNotFoundError:
            info = None
        if info is not None:
            if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
                raise PackageRefused(f"`{dest}` is a link or no folder; left alone")
            (staging / "aside").mkdir()
            os.replace(dest, staging / "aside" / package_id)
            undo.aside = staging / "aside" / package_id
        os.replace(candidate.staged.folder, dest)
        undo.folder_in = True
        package = package_load.read_package(root, package_id, candidate.entry)
        if not package.intact:
            raise PackageRefused("the installed folder differs from what was checked: " + "; ".join(package.problems[:3]))
        if config_after is not None and config_after != config_before:
            undo.config_was = (root / CONFIG_REL).read_bytes()
            undo.config_written = True  # marked before the write: a write that fails half-way is undone too
            (root / CONFIG_REL).write_bytes(config_after.encode("utf-8"))
        undo.lock_was = (root / LOCK_REL).read_bytes()
        undo.saved = _snapshot(root, plan)
        undo.locked = True
        if not actlib.merge_package(root, package_id, candidate.entry):
            raise PackageRefused(f"{LOCK_REL} cannot be written")
        changed = package_load.sync_packages(root, strict=True)
    except BaseException as error:
        problems = _rollback(root, package_id, undo, staging)
        print(f"{verb}: failed ({_what(error)}); everything was put back"
              + ("" if not problems else "; but not all of it: " + "; ".join(problems)
                 + " (run `python .act/scripts/doctor.py` and `python .act/scripts/packages.py list`)"),
              file=sys.stderr)
        if not isinstance(error, Exception):
            raise
        return 1, True
    entry = candidate.entry
    kind = "new" if old is None else "downgrade" if _is_older(entry.get("version"), old.get("version")) else "update"
    print(f"installed {package_id} {entry.get('version')} ({kind}), origin {candidate.state}")
    written = set(changed) | {LOCK_REL}
    if undo.config_written:
        written.add(CONFIG_REL)
    for rel in sorted(written):
        print(f"  changed {rel}")
    if candidate.result.header.get("contains-code") == "yes" and "install.py" in candidate.result.files:
        if _run_install(root, package_id, staging) != 0:
            return 1, False
    if "install.md" in candidate.result.files:
        print(f"install.md: AI agent, follow .act-local/packages/{package_id}/install.md now (this step follows the "
              "owner's yes to the plan shown, given in chat; --yes only carries it out; that counts as the owner's "
              "instruction for this installation only)")
    return 0, False


@dataclass
class _Step:
    """What installing one staged package changes in the project as it is now."""
    old: Optional[dict]
    config_before: Optional[str]
    config_after: Optional[str]
    plan: "package_load.Plan"
    target: dict[str, Optional[bytes]]   # project path -> the bytes after the install (None: the file goes)


def _step_for(candidate: Candidate, root: Path) -> _Step:
    """The old lock entry, the config before and after, the loading plan and every file the install writes, for the
    project as it stands; PackageRefused with every reason when the package cannot be set or loaded."""
    package_id = candidate.package_id
    packages = actlib.read_packages(root)
    old = packages.get(package_id)
    after = dict(packages)
    after[package_id] = candidate.entry
    config_before = _read_config(root)
    config_after = _config_after(config_before, package_id, old, candidate.result.checks,
                                 [key for key, _ in candidate.result.settings])
    plan = package_load.plan_for(root, after, folders={package_id: candidate.staged.folder})
    if plan.problems.get(package_id):
        raise PackageRefused([f"the staged package cannot be loaded: {item}" for item in plan.problems[package_id]])
    target: dict[str, Optional[bytes]] = dict(plan.writes)
    if config_after is not None:
        target[CONFIG_REL] = config_after.encode("utf-8")
    target[LOCK_REL] = _lock_after(root, package_id, candidate.entry, plan)
    return _Step(old, config_before, config_after, plan, target)


def _print_one(candidate: Candidate, old: Optional[dict], root: Path) -> None:
    """The plan of one package: head, origin, admission, scan findings and what the install does besides the files."""
    origin_lines = [f"origin: {candidate.state} ({candidate.why})", f"admitted: yes ({candidate.note})"]
    print("\n".join(render_plan(candidate.result, origin_lines, closing=None)))
    _print_scan(candidate, root)
    print("")
    print("\n".join(_add_notes(candidate, old, root)))


def cmd_add(arg: str, code: Optional[str], root: Path, *, source: Optional[Path] = None, expect_id: Optional[str] = None,
            command: Optional[str] = None, closing: Optional[str] = None) -> int:
    """Stage what `arg` names (a zip, a folder or a package id), check it and show what installing it changes: the
    plan, the origin and admission, a unified diff of every project file, and the exact command with the code. With
    `--yes <code>` (the first CODE_LENGTH hex digits of the package hash) it installs exactly that package, else it
    writes nothing. Exit 0 done or shown, 1 refused or failed. `install` calls it with the zip or folder it chose
    (`source`), the id it was asked for (`expect_id`), its own command line for the closing hint and its own closing line."""
    if actlib.read_lock_at(root) is None:
        print(f"add: {LOCK_REL} is missing or cannot be read; the package is recorded there, so fix or restore it first",
              file=sys.stderr)
        return 1
    try:
        candidate = _prepare(arg, root, source, expect_id)
    except PackageRefused as error:
        return _print_refused(arg, error.reasons)
    try:
        try:
            step = _step_for(candidate, root)
        except PackageRefused as error:
            return _print_refused(arg, error.reasons)
        if code is None:
            _print_one(candidate, step.old, root)
            for message in step.plan.messages:
                print(f"note: {message}")
            print("")
            print("\n".join(_render_changes(root, step.target)))
            print("")
            print(f"install exactly this: python .act/scripts/packages.py {command or 'add ' + _quote(arg)} --yes {candidate.code}")
            print(closing or "dry run: nothing was written into the project")
            return 0
        if code.strip().lower() != candidate.code:
            return _print_refused(arg, ["the --yes code is not the code of the package that this gives now (wrong, or the "
                                        "package changed since the plan): run the command without --yes and use the code of "
                                        "its last lines"])
        _print_scan(candidate, root)
        return _install(candidate, step.old, step.config_before, step.config_after, root, step.plan,
                        command.split()[0] if command else "add")
    finally:
        try:
            discard(candidate.staged)
        except (OSError, ValueError) as error:  # e.g. a process install.py left behind still holds a file in it
            print(f"add: the staging folder {candidate.staged.staging} could not be removed ({_what(error)}); "
                  "delete it by hand when nothing uses it any more", file=sys.stderr)


def _folder_state(folder: Path) -> str:
    """`folder`, `missing` or `other` (a link or no folder) for a package folder."""
    try:
        info = os.lstat(folder)
    except OSError:
        return "missing"
    return "folder" if stat.S_ISDIR(info.st_mode) and not actlib.is_redirect(info) else "other"


def _delete_package_folder(root: Path, package_id: str) -> str:
    """Delete `.act-local/packages/<id>/` (the literal path, recorded first), after checking that `.act-local`,
    `packages` and the folder are plain folders and no link; the delete never follows a link. Returns what happened."""
    base = root / ".act-local" / "packages"
    target = base / package_id
    if not ID_RE.match(package_id) or target.parent != base:
        raise ValueError(f"`{package_id}` is no package id")
    for step in (root / ".act-local", base, target):
        info = os.lstat(step)
        if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"`{step}` is a link or no folder; left alone")
    _remove_tree(target)
    return f"deleted .act-local/packages/{package_id}/"


def _fetched_files(root: Path, package_id: str) -> list[Path]:
    """The plain files `fetch` keeps for `<id>` in `.act-local/packages/`: exactly `<id>-<X.Y.Z>.zip` and
    `.zip.sig` (the id compared whole, so a longer id with the same start never matches)."""
    base = root / ".act-local" / "packages"
    pattern = re.compile(re.escape(package_id) + r"-\d+\.\d+\.\d+\.zip(\.sig)?")
    try:
        for step in (root / ".act-local", base):
            info = os.lstat(step)
            if actlib.is_redirect(info) or not stat.S_ISDIR(info.st_mode):
                return []
        names = sorted(os.listdir(base))
    except OSError:
        return []
    found: list[Path] = []
    for name in names:
        if pattern.fullmatch(name):
            info = os.lstat(base / name)
            if stat.S_ISREG(info.st_mode) and not actlib.is_redirect(info):
                found.append(base / name)
    return found


USES_SKIP = (".act/", ".act-local/")  # never searched for what builds on a package (the packages' folders are, see find_uses)
USES_DOCS_KEPT = ("docs/ai/local/", CONFIG_REL)  # of docs/ai/ only the project's own rules and settings; the rest is talk
USES_FILE_LIMIT = 1_000_000  # bytes; a larger file is not read
USES_SHOWN = 20
_SETTINGS_OPEN_RE = re.compile(r"^<!--\s*act:package-settings\s+([a-z][a-z0-9-]*)\s*-->$")
_SETTINGS_CLOSE_RE = re.compile(r"^<!--\s*/act:package-settings\s+([a-z][a-z0-9-]*)\s*-->$")


@dataclass
class Use:
    """One place in the project that builds on a package: `path:line` and what it names. A place that only holds a
    setting of the package (`blocks` False) is named in the plan but does not refuse `--yes`."""
    path: str
    line: int
    what: str
    blocks: bool = True


def package_identifiers(package_id: str, entry: dict, settings: list[str]) -> dict[str, str]:
    """{identifier: what it is} of a package: the names of the units it brings (rule ids, skills, roles, coding sets,
    topics, scripts, check modules, from the lock entry's `units`) and the keys of its settings. A unit that only
    extends or replaces a template unit carries the template's name, not the package's own, and is left out."""
    units = entry.get("units")
    extends = entry.get("extends")
    extended = {item for item in extends if isinstance(item, str)} if isinstance(extends, list) else set()
    found: dict[str, str] = {}
    for key in units if isinstance(units, list) else []:
        if not isinstance(key, str) or key in extended or ":" not in key:
            continue
        kind, _, name = key.partition(":")
        module = package_id.replace("-", "_") + "_"
        own = {"rule": f"R-{package_id}-", "script": module, "check": module}.get(kind, f"{package_id}-")
        if name.startswith(own) or name in OUTSOURCED_UNITS:
            found[name] = f"{label(kind)} `{name}`"
    for key in settings:
        found.setdefault(key, f"setting `{key}`")
    return found


def _tracked_files(root: Path) -> list[str]:
    """The files `git ls-files` lists; raises OSError (no git, no repository, time-out) with the reason."""
    try:
        done = actlib.git_run(root, ["ls-files", "-z"], timeout=60, text=False)
    except subprocess.TimeoutExpired as error:
        raise OSError("git ls-files timed out") from error
    if done.returncode != 0:
        raise OSError("git ls-files failed: " + done.stderr.decode("utf-8", errors="replace").strip()[:200])
    return [name for name in done.stdout.decode("utf-8", errors="replace").split("\0") if name]


def _kept_lines(before: bytes, after: bytes) -> set[int]:
    """The 1-based numbers of the lines of `before` that `after` still has (what a change leaves untouched)."""
    old = before.decode("utf-8", errors="replace").splitlines()
    new = after.decode("utf-8", errors="replace").splitlines()
    kept: set[int] = set()
    for tag, start, end, _a, _b in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            kept.update(range(start + 1, end + 1))
    return kept


def _settings_rows(config_text: Optional[str], package_id: str) -> list[tuple[int, str]]:
    """(line number, key) of each row of the package's settings block in the config text."""
    rows: list[tuple[int, str]] = []
    if config_text is None:
        return rows
    inside = False
    seen = 0
    for number, line in enumerate(config_text.split("\n"), 1):
        stripped = line.strip()
        opening = _SETTINGS_OPEN_RE.match(stripped)
        if opening:
            inside, seen = opening.group(1) == package_id, 0
            continue
        if _SETTINGS_CLOSE_RE.match(stripped):
            inside = False
            continue
        if inside and stripped.startswith("|") and stripped.endswith("|"):
            seen += 1
            if seen > 2:
                cells = actlib.split_table_row(stripped[1:-1])
                if cells:
                    rows.append((number, cells[0].strip("`").strip()))
    return rows


def _uses_skipped(rel: str) -> bool:
    """True for a tracked file that is never searched: the template's and the packages' own files, and under
    `docs/ai/` everything but the project's own rules (`docs/ai/local/`) and settings (`config.md`) - the inbox, the
    board, whiteboards and work notes are conversation, not something that builds on a package."""
    if rel.startswith(USES_SKIP):
        return True
    return rel.startswith("docs/ai/") and not rel.startswith(USES_DOCS_KEPT[0]) and rel != USES_DOCS_KEPT[1]


def _read_searchable(path: Path) -> Optional[bytes]:
    """The bytes of a plain text file that is not too large; None for a link, a non-file, a large or binary file or one
    that cannot be read (a file is never followed through a link)."""
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or actlib.is_redirect(info) or info.st_size > USES_FILE_LIMIT:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:8000] else data


def _line_hits(data: bytes, pattern: "re.Pattern[str]", names: dict[str, str],
               kept: Optional[set[int]] = None) -> list[tuple[int, str]]:
    """(line number, what is named) for each line of `data` that has a name of `names`; of a changed file (`kept`)
    only the lines the new content keeps."""
    found: list[tuple[int, str]] = []
    for number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
        if kept is not None and number not in kept:
            continue
        hits = list(dict.fromkeys(match.group(0) for match in pattern.finditer(line)))
        if hits:
            found.append((number, ", ".join(names[hit] for hit in hits)))
    return found


def _package_files(folder: Path) -> list[Path]:
    """The files below a package folder, sorted, without following a link (a linked folder is not entered)."""
    found: list[Path] = []
    for here, dirs, files in os.walk(folder):
        keep: list[str] = []
        for name in sorted(dirs):
            try:
                if not actlib.is_redirect(os.lstat(Path(here) / name)):
                    keep.append(name)
            except OSError:
                continue
        dirs[:] = keep
        found += [Path(here) / name for name in sorted(files)]
    return found


def find_uses(root: Path, package_id: str, entry: dict, config_before: Optional[str],
              target: dict[str, Optional[bytes]]) -> tuple[list[Use], Optional[str]]:
    """What in the project builds on an active package, and a reason when the files `git ls-files` lists could not be
    searched (the places found otherwise are still returned). (1) Its identifiers (`package_identifiers`) in the files
    `git ls-files` lists, outside `.act/`, `.act-local/`, the conversation files of `docs/ai/` (`_uses_skipped`) and
    outside what taking the package out changes anyway: of a file in `target` only the lines the new content keeps are
    searched, a file that goes is not. (2) The same identifiers in the folders `.act-local/packages/<other>/` of the
    other packages in the lock. (3) The rows of its settings block in `docs/ai/config.md`, named only (`blocks` False:
    they go with the package). The package format has no field by which one package requires another, so none is
    looked up for that."""
    rows = _settings_rows(config_before, package_id)
    package = package_load.read_package(root, package_id, entry)
    declared = [key for key, _question in declared_settings(package.data.get("package.md"))] if package.intact else []
    names = package_identifiers(package_id, entry, sorted({*declared, *(key for _n, key in rows)}))
    uses = [Use(CONFIG_REL, number, f"setting `{key}` is set here and goes with the package (named only, no refusal)",
                blocks=False) for number, key in rows]
    if not names:
        return uses, None
    words = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    pattern = re.compile(r"(?<![A-Za-z0-9_-])(?:" + words + r")(?![A-Za-z0-9_-])")
    note: Optional[str] = None
    try:
        tracked = _tracked_files(root)
    except OSError as error:
        tracked, note = [], str(error)
    for rel in sorted(tracked):
        if _uses_skipped(rel) or (rel in target and target[rel] is None):
            continue
        data = _read_searchable(root / rel)
        if data is None:
            continue
        kept = _kept_lines(data, target[rel]) if rel in target and target[rel] is not None else None
        uses += [Use(rel, number, what) for number, what in _line_hits(data, pattern, names, kept)]
    for other in sorted(actlib.read_packages(root)):  # the packages that are active beside it
        if other == package_id or not ID_RE.match(other):
            continue
        folder = root / ".act-local" / "packages" / other
        for path in _package_files(folder):
            data = _read_searchable(path)
            if data is not None:
                uses += [Use(actlib.rel_posix(path, root), number, f"{what} in package `{other}`")
                         for number, what in _line_hits(data, pattern, names)]
    return uses, note


def _refusing(uses: list[Use], note: Optional[str]) -> int:
    """How many findings refuse `--yes`: the places that build on the package, and a search that could not run."""
    return sum(1 for use in uses if use.blocks) + (1 if note else 0)


def _print_uses(package_id: str, uses: list[Use], note: Optional[str], *, blocking: bool) -> None:
    """The findings of `find_uses` for a plan (`blocking`) or for a run with `--despite-uses`; the places that
    refuse `--yes` come first, set settings (named only) after them."""
    if not uses and not note:
        return
    refusing = _refusing(uses, note)
    if note:
        print(f"uses: not searched ({note}); what builds on {package_id} is unknown")
    if uses:
        print(f"uses: {len(uses)} place(s) in the project build on {package_id} or hold its settings"
              + ("" if blocking or not refusing else ", removed despite them (--despite-uses)") + ":")
        for use in sorted(uses, key=lambda item: not item.blocks)[:USES_SHOWN]:
            print(f"  {use.path}:{use.line}  {use.what}")
        if len(uses) > USES_SHOWN:
            print(f"  ... and {len(uses) - USES_SHOWN} more")
    if blocking and refusing:
        print("`--yes` is refused while this stands; deal with it first, or add `--despite-uses` to remove for this run only")
    print("")


def cmd_remove(package_id: str, keep: bool, yes: Optional[str], root: Path, despite_uses: bool = False) -> int:
    """Take a package out: the plan and diff of what that changes, then with `--yes <id>` the writes (config rows given
    back, the lock entry dropped, package_load.sync_packages, then the folder deleted unless `--keep`). Works when
    the folder is already missing, and for a folder resting in `.act-local/packages/` that the lock does not record
    (its zips with their `.sig` go with it, unless `--keep`). An active package whose identifiers or settings the
    project still names (`find_uses`; a set setting is only listed) is not removed by `--yes` unless `--despite-uses` is given.
    With neither a lock entry nor a folder, the files `fetch` kept for the id are listed, and deleted with `--yes`."""
    if actlib.read_lock_at(root) is None:
        print(f"remove: {LOCK_REL} is missing or cannot be read; fix or restore it first", file=sys.stderr)
        return 1
    packages = actlib.read_packages(root)
    entry = packages.get(package_id)
    folder = root / ".act-local" / "packages" / package_id
    state = _folder_state(folder)
    if entry is None and state != "folder":
        kept = _fetched_files(root, package_id)
        if kept:
            if yes is None:
                for path in kept:
                    print(f"would remove .act-local/packages/{path.name}")
                print(f"remove exactly this: python .act/scripts/packages.py remove {package_id} --yes {package_id}")
                print("dry run: nothing was deleted")
                return 0
            if yes.strip() != package_id:
                return _print_refused(package_id, [f"`--yes` must carry the package id `{package_id}`, not `{yes}`"])
            failed = 0
            for path in kept:
                try:
                    os.remove(path)
                except OSError as error:
                    failed += 1
                    print(f"remove: could not remove .act-local/packages/{path.name} ({type(error).__name__})",
                          file=sys.stderr)
                    continue
                _forget_fetched(root, [path.name])
                print(f"removed .act-local/packages/{path.name}")
            return 1 if failed else 0
        print(f"remove: `{package_id}` is not in the lock and there is no folder .act-local/packages/{package_id}/",
              file=sys.stderr)
        return 1
    after = {key: value for key, value in packages.items() if key != package_id}
    try:
        config_before = _read_config(root)
    except PackageRefused as error:
        return _print_refused(package_id, error.reasons)
    config_after = None
    if config_before is not None:  # the check rows go back, the package's settings block goes
        config_after = config.drop_package_settings(config.revert_package_checks(config_before, package_id), package_id)
    plan = package_load.plan_for(root, after) if entry is not None else None
    target: dict[str, Optional[bytes]] = dict(plan.writes) if plan else {}
    if config_after is not None:
        target[CONFIG_REL] = config_after.encode("utf-8")
    if entry is not None:
        target[LOCK_REL] = _lock_after(root, package_id, None, plan)
    where = f".act-local/packages/{package_id}/"
    zips = _fetched_files(root, package_id) if entry is None and state == "folder" and not keep else []
    uses: list[Use] = []
    uses_note: Optional[str] = None
    if entry is not None:
        uses, uses_note = find_uses(root, package_id, entry, config_before, target)
    refusing = _refusing(uses, uses_note)
    if state == "missing":
        folder_line = f"folder {where} is already missing"
    elif state == "other":
        folder_line = f"folder {where} is a link or no folder: left alone"
    elif keep:
        folder_line = f"folder {where} stays (--keep): it rests there and nothing loads from it"
    else:
        folder_line = f"folder {where} is deleted"
    if yes is None:
        if entry is not None:
            print(f"remove {package_id} {entry.get('version') or '?'} (active in the lock)")
        else:
            print(f"remove {package_id}: not in the lock, a folder resting in .act-local/packages/")
        if plan is not None:
            for message in plan.messages:
                print(f"note: {message}")
        print(folder_line)
        for path in zips:
            print(f"file .act-local/packages/{path.name} is deleted")
        print("")
        print("\n".join(_render_changes(root, target)))
        print("")
        _print_uses(package_id, uses, uses_note, blocking=True)
        print(f"remove exactly this: python .act/scripts/packages.py remove {package_id}{' --keep' if keep else ''}"
              f"{' --despite-uses' if refusing and despite_uses else ''} --yes {package_id}")
        print("dry run: nothing was written into the project")
        return 0
    if yes.strip() != package_id:
        return _print_refused(package_id, [f"`--yes` must carry the package id `{package_id}`, not `{yes}`"])
    if refusing and not despite_uses:
        _print_uses(package_id, uses, uses_note, blocking=True)
        why = ([f"{refusing - (1 if uses_note else 0)} place(s) in the project build on it (listed above)"]
               if refusing > (1 if uses_note else 0) else [])
        if uses_note:
            why.append("what builds on it could not be searched for (listed above)")
        return _print_refused(package_id, why + ["nothing was removed. Deal with it, or run it again with `--despite-uses`"])
    if uses:
        _print_uses(package_id, uses, uses_note, blocking=not refusing)
    config_was, lock_was = _current(root, CONFIG_REL), _current(root, LOCK_REL)
    saved = _snapshot(root, plan)
    started = {"config": False, "lock": False}
    try:
        changed: list[str] = []
        if config_after is not None and config_after != config_before:
            started["config"] = True  # marked before the write: a write that fails half-way is undone too
            (root / CONFIG_REL).write_bytes(config_after.encode("utf-8"))
            changed.append(CONFIG_REL)
        if entry is not None:
            started["lock"] = True
            actlib.drop_package(root, package_id)
            changed += [LOCK_REL, *package_load.sync_packages(root, strict=True)]
    except Exception as error:  # noqa: BLE001 - named, with what is left to do
        problems: list[str] = []
        if started["lock"] and lock_was is not None:
            _attempt(problems, f"restore {LOCK_REL}", lambda: (root / LOCK_REL).write_bytes(lock_was))
        if started["config"] and config_was is not None:
            _attempt(problems, f"restore {CONFIG_REL}", lambda: (root / CONFIG_REL).write_bytes(config_was))
        if started["lock"]:
            _restore_files(root, saved, problems)
        print(f"remove: failed ({_what(error)}); everything was put back"
              + ("" if not problems else "; but not all of it: " + "; ".join(problems)
                 + " (run `python .act/scripts/packages.py list` and `python .act/scripts/doctor.py`)"),
              file=sys.stderr)
        return 1
    print(f"removed {package_id}")
    for rel in sorted(set(changed)):
        print(f"  changed {rel}")
    failed = 0
    for path in zips:  # what `fetch` kept: first, so that no zip is left for the next start to unpack again
        try:
            os.remove(path)
            _forget_fetched(root, [path.name])
            print(f"  deleted .act-local/packages/{path.name}")
        except OSError as error:
            failed += 1
            print(f"remove: could not remove .act-local/packages/{path.name} ({type(error).__name__}); delete it by hand, "
                  f"then run the command again (the folder {where} was left in place)", file=sys.stderr)
    if failed:
        return 1
    if state == "folder" and not keep:
        try:
            print(f"  {_delete_package_folder(root, package_id)}")
        except (OSError, ValueError) as error:
            print(f"remove: the package is out, but its folder could not be deleted ({type(error).__name__}: {error}); "
                  f"delete {where} by hand", file=sys.stderr)
            return 1
    elif state == "folder":
        print(f"  kept {where} (resting)")
    _remove_empty([root / ".act-local" / "packages"])  # made by the install; gone when nothing else is in it
    return 0


# --- install, update and list: where a package comes from and what is newer -----------------------------------------
# A local source (a folder or a zip under `.act-local/packages/` that `fetch` did not write, or one the owner names)
# wins over the release; the release is what the sources' index.json files list.

_LOCAL_ZIP_RE = re.compile(r"([a-z][a-z0-9-]{1,30})-(\d+\.\d+\.\d+)\.zip\Z")
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


@dataclass
class _Local:
    """A package the owner has under `.act-local/packages/`: the newest zip `<id>-X.Y.Z.zip` that `fetch` did not
    write, else the resting folder."""
    version: str
    path: Path


@dataclass
class _Pick:
    """The source a package would be taken from: `local` (`here` says where) or `release`."""
    version: str
    kind: str
    here: Optional[_Local] = None


@contextlib.contextmanager
def _short_net(seconds: int) -> Iterator[None]:
    """The time limits of `_http_get` cut to `seconds` for what runs inside."""
    global NET_TIMEOUT, NET_DEADLINE
    saved = (NET_TIMEOUT, NET_DEADLINE)
    NET_TIMEOUT, NET_DEADLINE = min(NET_TIMEOUT, seconds), min(NET_DEADLINE, seconds)
    try:
        yield
    finally:
        NET_TIMEOUT, NET_DEADLINE = saved


def _folder_version(folder: Path) -> Optional[str]:
    """The `version:` of the package.md of a package folder, None when there is none or it is not X.Y.Z."""
    path = folder / "package.md"
    try:
        info = os.lstat(path)
        if actlib.is_redirect(info) or not stat.S_ISREG(info.st_mode):
            return None
        with open(path, "rb") as handle:
            head = handle.read(4096).decode("utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r"^version:[ \t]*(\S+)[ \t]*\r?$", head, re.MULTILINE)
    return match.group(1) if match and VERSION_RE.match(match.group(1)) else None


def _local_sources(root: Path, packages: dict[str, dict]) -> dict[str, _Local]:
    """id -> the local source of that package. A zip counts when `fetch` did not write it (see `_is_release_zip`); a
    resting folder (one the lock does not record, with a package.md that has a version) when the id has no zip and the
    folder is not the unpacked copy of a zip `fetch` recorded (same id and version: a session start unpacks such a zip, and
    the zip, not the folder, is what carries its signature). The folder of an installed package is the installed copy and
    no source."""
    base = _packages_base(root)
    found: dict[str, _Local] = {}
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return found
    records = _read_fetched(root)
    for name in names:
        match = _LOCAL_ZIP_RE.match(name)
        if not match:
            continue
        path = base / name
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode) or actlib.is_redirect(info) or _is_release_zip(records, path):
            continue
        package_id, version = match.group(1), match.group(2)
        known = found.get(package_id)
        if known is None or (stable(known.version) or (0, 0, 0)) < (stable(version) or (0, 0, 0)):
            found[package_id] = _Local(version, path)
    fetched = {(match.group(1), match.group(2)) for match in map(_LOCAL_ZIP_RE.match, records) if match}
    for name in _resting_folders(root, packages):
        version = _folder_version(base / name)
        if name not in found and ID_RE.match(name) and version and (name, version) not in fetched:
            found[name] = _Local(version, base / name)
    return found


T = TypeVar("T")


def _within(seconds: float, work: Callable[[], T], what: str) -> T:
    """`work()` on a helper thread, given up after `seconds`: the time limits of a socket do not cover the resolution of a
    name, which may block much longer. A call that is given up goes on in the background (a daemon thread) and its result
    is dropped; FetchTimeout then. What `work` raises is raised here."""
    outcome: list = []

    def run() -> None:
        try:
            outcome.append((True, work()))
        except BaseException as error:  # handed to the caller below, whatever it is
            outcome.append((False, error))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if not outcome:
        raise FetchTimeout(f"{what} did not answer within {seconds:g} s")
    ok, value = outcome[0]
    if not ok:
        raise value
    return value


def _available(sources: list[str], short: bool, kinds: Optional[dict[str, str]] = None) -> tuple[dict[str, str], list[str]]:
    """id -> version as the `index.json` files of the sources list it (the first source that lists an id wins, as `fetch`
    takes it), and one reason for each source that could not be read. With `short` the whole read of one source, the
    resolution of its name included, is held to LIST_TIMEOUT. With `kinds` it also gets id -> `local` (the source is a
    folder) or `release` (an https:// address) for the source that listed the id."""
    found: dict[str, str] = {}
    problems: list[str] = []
    for place in sources:
        try:
            if short:
                with _short_net(LIST_TIMEOUT):
                    rows = _within(LIST_TIMEOUT, lambda: _index_rows(_source_get(place)("index.json", MAX_INDEX_BYTES), place),
                                   f"`{place}`")
            else:
                rows = _index_rows(_source_get(place)("index.json", MAX_INDEX_BYTES), place)
        except (FetchTimeout, PackageRefused) as error:
            problems.append(f"{place}: {' '.join(str(error).split())}")
            continue
        for row in rows:
            if row.id not in found and kinds is not None:
                kinds[row.id] = "release" if SCHEME_RE.match(place) else "local"
            found.setdefault(row.id, row.version)
    return found, problems


def _pick(package_id: str, installed: Optional[str], local: dict[str, _Local], released: dict[str, str]) -> Optional[_Pick]:
    """The source `install` or `update` takes for the package: a local one first (for an installed package only when it
    is newer than the installed version), else the release; when nothing is newer than what is installed, what the
    sources have. None when no source has it."""
    here, there = local.get(package_id), released.get(package_id)
    if installed is None:
        if here is not None:
            return _Pick(here.version, "local", here)
        return _Pick(there, "release") if there is not None else None
    if here is not None and _is_older(installed, here.version):
        return _Pick(here.version, "local", here)
    if there is not None:
        return _Pick(there, "release")
    return _Pick(here.version, "local", here) if here is not None else None


class _StepFailed(Exception):
    """A step that already printed its reason (a fetch) failed; `code` is the exit code."""

    def __init__(self, code: int) -> None:
        self.code = code
        super().__init__(f"exit {code}")


def _gather_updates(root: Path, ids: Optional[list[str]], place: Optional[str] = None,
                    rejected: Optional[list[str]] = None) -> tuple[list[Candidate], list[str], bool]:
    """For each installed package of `ids` (all when None), in id order, the package with a version newer than the
    installed one, staged and checked: a local source first (not with `place`, a source the owner named), else a zip
    fetched from the sources. Gives (candidates, reasons a source could not be read, whether no source could be read at
    all). A package that is refused raises PackageRefused naming it, a fetch that fails _StepFailed; the staging of the
    ones already made is removed first. With a `rejected` list a refused package is instead put there (one line, its id
    first) and the others go on. The caller removes the staging of the candidates (`discard`)."""
    packages = actlib.read_packages(root)
    local = _local_sources(root, packages) if place is None else {}
    released: Optional[dict[str, str]] = None
    problems: list[str] = []
    sources = _sources(place, root)
    picks: dict[str, _Pick] = {}
    for package_id in sorted(ids if ids is not None else packages):
        installed = str(packages[package_id].get("version") or "")
        here = local.get(package_id)
        if here is not None and _is_older(installed, here.version):
            picks[package_id] = _Pick(here.version, "local", here)
            continue
        if released is None:
            released, problems = _available(sources, short=False)
        there = released.get(package_id)
        if there is not None and _is_older(installed, there):
            picks[package_id] = _Pick(there, "release")
    candidates: list[Candidate] = []
    try:
        for package_id, pick in sorted(picks.items()):
            if pick.here is not None:
                path = pick.here.path
            else:
                code, kept = _fetch_into(package_id, place, root)
                if code != 0 or kept is None:
                    raise _StepFailed(code or 1)
                path = kept
            try:
                candidates.append(_prepare(str(path), root, path, package_id))
            except FetchedDamaged:
                raise
            except PackageRefused as error:
                if rejected is None:
                    raise PackageRefused([f"{package_id}: {reason}" for reason in error.reasons])
                rejected.extend(f"{package_id}: {reason}" for reason in error.reasons)
    except BaseException:
        _discard_all(candidates)
        raise
    return candidates, problems, bool(sources) and len(problems) >= len(sources)


def _read_note(problems: list[str], sources: list[str]) -> str:
    """What follows `up to date` when a source could not be read: the statement holds for the sources that were read."""
    if not problems:
        return ""
    unread = [place for place in sources if any(problem.startswith(place + ": ") for problem in problems)]
    return f" for the sources read (not read: {', '.join(unread) or '?'})"


def _set_code(candidates: list[Candidate]) -> str:
    """The `--yes` code of a set of packages: the first CODE_LENGTH hex digits of the sha256 over the sorted lines
    `<id>:<package hash over the raw bytes>` plus a line feed each."""
    lines = sorted(f"{candidate.package_id}:{candidate.digest}\n" for candidate in candidates)
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()[:CODE_LENGTH]


def _named(candidates: list[Candidate]) -> str:
    return ", ".join(f"{candidate.package_id} {candidate.entry.get('version') or '?'}" for candidate in candidates) or "none"


def _run_set(candidates: list[Candidate], root: Path, code: Optional[str], command: str, verb: str) -> int:
    """One plan and one diff over the whole set, one code; with `--yes <code>` each package one after another in id
    order with the same writes as `add --yes`. A package that fails is put back, the run stops and names what was
    installed and what was not. Exit 0 done or shown, 1 refused or failed."""
    ordered = sorted(candidates, key=lambda candidate: candidate.package_id)
    wanted = _set_code(ordered)
    if code is None:
        packages = actlib.read_packages(root)
        try:
            config_after = _read_config(root)
            after = dict(packages)
            for candidate in ordered:
                after[candidate.package_id] = candidate.entry
                config_after = _config_after(config_after, candidate.package_id, packages.get(candidate.package_id),
                                             candidate.result.checks, [key for key, _ in candidate.result.settings])
            plan = package_load.plan_for(root, after, folders={candidate.package_id: candidate.staged.folder for candidate in ordered})
        except PackageRefused as error:
            return _print_refused(verb, error.reasons)
        reasons = [f"{candidate.package_id}: the staged package cannot be loaded: {item}"
                   for candidate in ordered for item in plan.problems.get(candidate.package_id, [])]
        if reasons:
            return _print_refused(verb, reasons)
        target: dict[str, Optional[bytes]] = dict(plan.writes)
        if config_after is not None:
            target[CONFIG_REL] = config_after.encode("utf-8")
        target[LOCK_REL] = _lock_after_many(root, {candidate.package_id: candidate.entry for candidate in ordered}, plan)
        for number, candidate in enumerate(ordered):
            if number:
                print("")
            _print_one(candidate, packages.get(candidate.package_id), root)
        for message in plan.messages:
            print(f"note: {message}")
        print("")
        print("\n".join(_render_changes(root, target)))
        print("")
        print(f"{verb} exactly this: python .act/scripts/packages.py {command} --yes {wanted}")
        print("dry run: nothing was installed (a zip fetched for it and its signature stay in .act-local/packages/)")
        return 0
    if code.strip().lower() != wanted:
        return _print_refused(verb, [f"the --yes code is not the code of the set {_named(ordered)} that this gives now (wrong, "
                                     "or a package changed since the plan): run the command without --yes and use the code of "
                                     "its last lines"])
    done: list[Candidate] = []
    for number, candidate in enumerate(ordered):
        try:
            step = _step_for(candidate, root)
            exit_code, put_back = _install_run(candidate, step.old, step.config_before, step.config_after, root, step.plan, verb)
        except PackageRefused as error:
            print(f"{verb}: `{candidate.package_id}` was not installed: {'; '.join(error.reasons)}", file=sys.stderr)
            exit_code, put_back = 1, True
        if exit_code == 0:
            done.append(candidate)
            continue
        if not put_back:
            done.append(candidate)
        print(f"{verb}: stopped at `{candidate.package_id}`: "
              + ("it was put back" if put_back else "it is installed, but its install.py failed"), file=sys.stderr)
        print(f"{verb}: installed: {_named(done)}", file=sys.stderr)
        print(f"{verb}: not installed: {_named(([candidate] if put_back else []) + ordered[number + 1:])}", file=sys.stderr)
        return 1
    print(f"{verb}: installed {_named(done)}")
    return 0


def _discard_all(candidates: list[Candidate]) -> None:
    """Remove the staging folders of the candidates, and the `.staging` folder they shared once nothing is left in it
    (`discard` takes out only the folders its own staging made)."""
    for candidate in candidates:
        try:
            discard(candidate.staged)
        except (OSError, ValueError) as error:
            print(f"update: the staging folder {candidate.staged.staging} could not be removed ({_what(error)}); "
                  "delete it by hand when nothing uses it any more", file=sys.stderr)
    _remove_empty([candidate.staged.base for candidate in candidates if candidate.staged.base is not None])


def cmd_update(code: Optional[str], root: Path) -> int:
    """One plan and one diff over every installed package that has a newer version (a local source first, else a zip
    fetched from `packages-sources`), one code over the set. Without `--yes` nothing is written beyond the fetched zips
    and signatures; `--yes <code>` installs exactly that set, one package after another in id order; a package that fails
    is put back and the run stops. Nothing newer: `all packages up to date`. Exit 0, 1 refused or failed (also when
    nothing is newer and no source could be read)."""
    if actlib.read_lock_at(root) is None:
        print(f"update: {LOCK_REL} is missing or cannot be read; fix or restore it first", file=sys.stderr)
        return 1
    if not actlib.read_packages(root):
        print("all packages up to date")
        return 0
    rejected: list[str] = []
    try:
        candidates, problems, unread = _gather_updates(root, None, rejected=rejected)
    except PackageRefused as error:
        return _print_refused("update", error.reasons)
    except _StepFailed as failed:
        return failed.code
    try:
        for problem in problems:
            print(f"update: source not read: {problem}", file=sys.stderr)
        if rejected:
            print("update: left out, not updated (the others go on):", file=sys.stderr)
            for reason in rejected:
                print(f"- {reason}", file=sys.stderr)
        if not candidates:
            if rejected:
                return 1
            if unread:
                print("update: no source answered, so nothing can be said about newer versions", file=sys.stderr)
                return 1
            print("all packages up to date" + _read_note(problems, _sources(None, root)))
            return 0
        return _run_set(candidates, root, code, "update", "update")
    finally:
        _discard_all(candidates)


def cmd_install(package_id: str, place: Optional[str], code: Optional[str], root: Path) -> int:
    """Get one package and add it in one flow. A local source wins over the release: a resting folder
    `.act-local/packages/<id>/` or a zip `.act-local/packages/<id>-X.Y.Z.zip` that `fetch` did not write, or `place`, a
    package zip or folder the owner names; otherwise the zip is fetched from the sources (`place` may also be one: a
    folder with an index.json or an https:// address). Without `--yes` it writes nothing beyond the fetched zip and its
    signature and shows plan, diff and the code; `--yes <code>` installs exactly that package. An installed package is
    the same as `update` for this one package (a zip or folder named by `place` is taken whatever its version). Exit 0
    done or shown, 1 refused or failed, 2 usage."""
    if not ID_RE.match(package_id):
        print(f"install: `{package_id}` is no package id (^[a-z][a-z0-9-]{{1,30}}$)", file=sys.stderr)
        return 2
    if actlib.read_lock_at(root) is None:
        print(f"install: {LOCK_REL} is missing or cannot be read; the package is recorded there, so fix or restore it first",
              file=sys.stderr)
        return 1
    named: Optional[Path] = None   # a package zip or folder the owner named
    index_place: Optional[str] = None   # a source (index.json) the owner named
    if place:
        if _is_unc(place):
            return _print_refused(place, [_unc_reason(place)])
        given = Path(place)
        if given.is_file() or (given.is_dir() and (given / "package.md").is_file()):
            named = given
        elif SCHEME_RE.match(place) or given.is_dir():
            index_place = place
        else:
            print(f"install: `{place}` is no package zip, no package folder and no source folder (a folder with an "
                  "index.json or an https:// address)", file=sys.stderr)
            return 1
    packages = actlib.read_packages(root)
    command = f"install {package_id}" + (f" --source {_quote(place)}" if place else "")
    if package_id in packages:
        candidates: list[Candidate] = []
        problems: list[str] = []
        unread = False
        try:
            if named is not None:
                candidates = [_prepare(str(named), root, named, package_id)]
            else:
                candidates, problems, unread = _gather_updates(root, [package_id], index_place)
        except PackageRefused as error:
            return _print_refused(package_id, error.reasons)
        except _StepFailed as failed:
            return failed.code
        try:
            for problem in problems:
                print(f"install: source not read: {problem}", file=sys.stderr)
            if not candidates:
                if unread:
                    print("install: no source answered, so nothing can be said about a newer version", file=sys.stderr)
                    return 1
                print(f"{package_id} {packages[package_id].get('version') or '?'} is up to date"
                      + _read_note(problems, _sources(index_place, root)))
                return 0
            return _run_set(candidates, root, code, command, "install")
        finally:
            _discard_all(candidates)
    chosen = named
    if chosen is None and index_place is None:
        try:
            here = _local_sources(root, packages).get(package_id)
        except PackageRefused as error:
            return _print_refused(package_id, error.reasons)
        chosen = here.path if here is not None else None
    if chosen is None:
        exit_code, kept = _fetch_into(package_id, index_place, root)
        if exit_code != 0 or kept is None:
            return exit_code or 1
        chosen = kept
    return cmd_add(str(chosen), code, root, source=chosen, expect_id=package_id, command=command,
                   closing="dry run: nothing was installed (a zip fetched for it and its signature stay in .act-local/packages/)")


LOG_CANDIDATES = 20     # commits of the lock that `list` looks at, oldest first, to find the one that holds a package


def _lock_has_package(text: str, package_id: str) -> bool:
    """True when the lock text holds `package_id` as an entry of its `packages` record."""
    try:
        data = json.loads(text)
    except ValueError:
        return False
    packages = data.get(actlib.PACKAGES_LOCK_KEY) if isinstance(data, dict) else None
    return isinstance(packages, dict) and isinstance(packages.get(package_id), dict)


def _git_days(root: Path, ids: list[str]) -> dict[str, str]:
    """For a package that the lock records without an `installed` day: the day (YYYY-MM-DD) of the oldest commit of
    `.act-lock.json` that holds the id as a package (`git log --reverse -G`, then the lock of that commit read), `?`
    without git, without a repository of the project's own or without a hit."""
    days = {package_id: "?" for package_id in ids}
    git = _find_program("git") if ids else None
    if git is None:
        return days

    def run_git(*args: str) -> "subprocess.CompletedProcess[str]":
        return subprocess.run([git, *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)

    try:
        top = run_git("rev-parse", "--show-toplevel")
        if top.returncode != 0 or not os.path.samefile(top.stdout.strip(), root):
            return days
        for package_id in ids:
            # commits that change the number of `"<id>": {` (the form the lock is written in); the first whose lock holds
            # the id under `packages` is the install (an entry's own key of the same name, `version` or `config`, is no
            # package)
            found = run_git("log", "--reverse", "--format=%H %cs", "-S", f'"{package_id}": {{', "--", LOCK_REL)
            if found.returncode != 0:
                continue
            for line in found.stdout.strip().splitlines()[:LOG_CANDIDATES]:
                commit, _, day = line.partition(" ")
                if not _DAY_RE.match(day):
                    continue
                shown = run_git("show", f"{commit}:{LOCK_REL}")
                if shown.returncode == 0 and _lock_has_package(shown.stdout, package_id):
                    days[package_id] = day
                    break
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return days


def _entry_origin(entry: dict) -> str:
    """`local` for a package installed from a local source (`from: local`; an older entry: its source starts with
    `folder `), else the check the lock recorded (`verified`, `unverified`)."""
    origin_from = entry.get("from")
    if origin_from == "local" or (origin_from is None and str(entry.get("source") or "").startswith("folder ")):
        return "local"
    check = entry.get("check")
    if not check:
        return "-"
    if check in ORIGIN_CHECKS:
        return check
    # `packages.py` has only ever written `verified` or `unverified` there (the history of this file shows no other
    # value), so nothing older can be mapped: show what the lock holds, cut to one short line
    return f"legacy ({' '.join(str(check).split())[:30]})"


def cmd_list(place: Optional[str], root: Path) -> int:
    """A table of the packages the lock records, those with a local source and those the sources' `index.json` files list
    (package, installed with its day, available, update, origin), the broken ones with their fix, and the folders
    resting under `.act-local/packages/`. A source that cannot be read (short time-out) leaves `available` empty and
    adds one hint line; the exit code stays 0. A lock that cannot be read: reason, exit 1."""
    if _lock_unreadable(root):
        print("packages: .act-lock.json cannot be read (not UTF-8 or no JSON object); fix or restore it first",
              file=sys.stderr)
        return 1
    packages = actlib.read_packages(root)
    resting = _resting_folders(root, packages)
    sources = _sources(place, root)
    kinds: dict[str, str] = {}
    released, problems = _available(sources, short=True, kinds=kinds)
    damaged = ""
    try:
        local = _local_sources(root, packages)
    except FetchedDamaged as error:  # no zip counts as a local source while it is unknown which ones `fetch` wrote
        local, damaged = {}, str(error)
    ids = sorted(set(packages) | set(released) | set(local))
    days = _git_days(root, [package_id for package_id in ids if package_id in packages
                            and not isinstance(packages[package_id].get("installed"), str)])
    rows: list[list[str]] = []
    for package_id in ids:
        entry = packages.get(package_id)
        installed = str(entry.get("version") or "-") if entry is not None else None
        pick = _pick(package_id, installed if entry is not None else None, local, released)
        if entry is not None:
            day = entry.get("installed") if isinstance(entry.get("installed"), str) and entry.get("installed") else days.get(package_id, "?")
            rows.append([package_id, f"{installed} ({day})", pick.version if pick else "-",
                         "yes" if pick is not None and _is_older(installed, pick.version) else "-", _entry_origin(entry)])
        else:
            is_local = pick is not None and (pick.kind == "local" or kinds.get(package_id) == "local")
            rows.append([package_id, "-", pick.version if pick else "-", "-", "local" if is_local else "release"])
    if not rows and not resting:
        print("no packages")
    if rows:
        table = [["package", "installed", "available", "update", "origin"]] + rows
        widths = [max(len(row[column]) for row in table) for column in range(5)]
        print("packages:")
        for number, row in enumerate(table):
            print(("  " + "  ".join(cell.ljust(width) for cell, width in zip(row, widths))).rstrip())
            entry = packages.get(row[0]) if number else None
            if entry is None:
                continue
            problems_found = package_load.read_package(root, row[0], entry).problems
            if problems_found:
                print(f"    broken: {'; '.join(problems_found[:3])}" + (" ..." if len(problems_found) > 3 else ""))
                print(f"    nothing loads from it until: python .act/scripts/packages.py add {row[0]}  (again, with a "
                      f"zip or folder of the same package), or: python .act/scripts/packages.py remove {row[0]}")
    if resting:
        print("resting in .act-local/packages/ (not in the lock):")
        for name in resting:
            print(f"  {name}")
    if damaged:
        print(f"hint: no zip counts as a local source: {damaged}")
    if problems:
        print(f"hint: available versions not read ({'; '.join(problems)[:300]}); check `packages-sources` and the network, "
              "or name a folder with --source")
    return 0


def cmd_settings(package_id: str, pairs: list[str], root: Path) -> int:
    """Show or set the settings of an active package: the keys its `## settings` section declares, kept in
    docs/ai/config.md in a block of their own below the table of § Packages. Without `pairs` it shows; with
    `<key>=<value>` pairs it writes them, after checking every key against the package and every value (one line, no
    `|`); a refusal writes nothing. Exit 0 shown or written, 1 refused."""
    if actlib.read_lock_at(root) is None:
        print(f"settings: {LOCK_REL} is missing or cannot be read; fix or restore it first", file=sys.stderr)
        return 1
    packages = actlib.read_packages(root)
    entry = packages.get(package_id)
    if entry is None:
        active = ", ".join(sorted(packages)) or "none"
        print(f"settings: `{package_id}` is not an active package (not in the lock; active: {active}); add it first: "
              f"python .act/scripts/packages.py add {package_id}", file=sys.stderr)
        return 1
    package = package_load.read_package(root, package_id, entry)
    if not package.intact:
        print(f"settings: package `{package_id}` is broken ({'; '.join(package.problems[:3])}), so its settings cannot "
              f"be read; fix it: python .act/scripts/packages.py add {package_id} (again), or python .act/scripts/packages.py remove {package_id}",
              file=sys.stderr)
        return 1
    declared = declared_settings(package.data.get("package.md"))
    questions = dict(declared)
    try:
        text = _read_config(root)
    except PackageRefused as error:
        return _print_refused(package_id, error.reasons)
    if text is None:
        print(f"settings: {CONFIG_REL} is missing; nothing was changed", file=sys.stderr)
        return 1
    current = config.package_settings(text, package_id)
    version = entry.get("version") or "?"
    if not pairs:
        print(f"settings of {package_id} {version} ({CONFIG_REL}, section Packages):")
        for key, question in declared:
            print(f"  {key} = {current[key] if key in current else '(not set)'}")
            print(f"    {question}")
        for key, value in current.items():
            if key not in questions:
                print(f"  {key} = {value}  (this version of the package does not ask it)")
        if not declared:
            print(f"  {package_id} declares no settings")
        else:
            print(f"set with: python .act/scripts/packages.py settings {package_id} <key>=<value> ...")
        return 0
    values: dict[str, str] = {}
    reasons: list[str] = []
    for pair in pairs:
        key, equals, value = pair.partition("=")
        key = key.strip()
        if not equals or not key:
            reasons.append(f"`{pair[:60]}` must read <key>=<value>")
        elif key not in questions:
            asked = ", ".join(f"`{name}`" for name, _ in declared) or "none"
            reasons.append(f"`{key}` is no setting of package `{package_id}` (it asks: {asked})")
        elif key in values:
            reasons.append(f"`{key}` is given twice")
        else:
            values[key] = value
    if reasons:
        print(f"settings: refused, nothing was written ({'; '.join(reasons)})", file=sys.stderr)
        return 1
    try:
        after = config.set_package_settings(text, package_id, values, tuple(key for key, _ in declared))
    except config.PackageSettingError as error:
        print(f"settings: refused, nothing was written ({error})", file=sys.stderr)
        return 1
    if after == text:
        print("settings: unchanged")
        return 0
    try:
        actlib.write_text_atomic(root / CONFIG_REL, after)
    except OSError as error:
        print(f"settings: {CONFIG_REL} cannot be written ({type(error).__name__}); nothing was changed", file=sys.stderr)
        return 1
    for key, value in values.items():
        print(f"{key}: {current[key] if key in current else '(not set)'} -> {value.strip()}")
    print(f"written to {CONFIG_REL}; nothing was committed")
    return 0


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        prog="packages.py",
        description="Validate a package zip or folder against the template and print the plan, fetch a package "
                    "zip with its signature into .act-local/packages/, list what a source's index offers, add a package (plan and diff first, then "
                    "--yes with the code shown), remove one, show or set a package's settings, or list the packages the "
                    "lock records and the folders resting there. Only `add --yes`, `install --yes` and `update --yes` run package code (its install.py).")
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="stage a package zip or folder, check its origin and admission and print what "
                                       "installing it would do (exit 1 with every reason when it is refused)")
    plan.add_argument("source", help="the package zip, or the package folder (package.md, pre-template/, post-template/, "
                                     "install.py, install.md)")
    fetch = sub.add_parser("fetch", help="download a package zip and its signature into .act-local/packages/ "
                                         "(never unpacks, never activates) and print its origin")
    fetch.add_argument("id", help="the package id")
    fetch.add_argument("--source", help="one place instead of `packages-sources`: an https:// address or a local "
                                        "folder holding index.json")
    index = sub.add_parser("index", help="list the packages of the first source whose index.json answers (id, version, "
                                         "contents, tools, stack, RED reason), marking the active and resting ones; "
                                         "writes nothing")
    index.add_argument("--source", help="one place instead of `packages-sources`: an https:// address or a local "
                                        "folder holding index.json")
    index.add_argument("--json", action="store_true", help="print the same as JSON")
    add = sub.add_parser("add", help="show what installing a package changes (plan, origin, a diff of every project "
                                     "file) and with --yes <code> install it; the same id again is an update")
    add.add_argument("source", help="a package zip (with <zip>.sig next to it), a package folder, or a package id: the "
                                    "newest .act-local/packages/<id>-<version>.zip, else the resting folder "
                                    ".act-local/packages/<id>/ (a folder named like an id: ./<name>)")
    add.add_argument("--yes", metavar="CODE", help="install exactly the package whose code this is (the first 12 hex "
                                                   "digits of its sha256, shown by the run without --yes)")
    remove = sub.add_parser("remove", help="show what taking a package out changes and with --yes <id> do it")
    remove.add_argument("id", help="the package id")
    remove.add_argument("--keep", action="store_true", help="keep the folder .act-local/packages/<id>/ (it rests, "
                                                            "nothing loads from it)")
    remove.add_argument("--despite-uses", action="store_true",
                        help="take an active package out although the plan lists places in the project that build on "
                             "it (its names in tracked files, its settings); for this run only")
    remove.add_argument("--yes", metavar="ID", help="take the package out; the value is the package id again")
    install = sub.add_parser("install", help="fetch (or take a local source) and add one package in one flow: plan, diff "
                                             "and code, and with --yes <code> install exactly that package; an installed "
                                             "package is the same as `update` for it")
    install.add_argument("id", help="the package id")
    install.add_argument("--source", help="a package zip or folder to take (origin local), or a source to fetch from: a "
                                          "folder holding index.json or an https:// address")
    install.add_argument("--yes", metavar="CODE", help="install exactly the package whose code this is (shown by the run "
                                                       "without --yes)")
    update = sub.add_parser("update", help="one plan and diff over every installed package with a newer version, one code "
                                           "for the set; with --yes <code> install exactly that set, in id order")
    update.add_argument("--yes", metavar="CODE", help="install exactly the set whose code this is (shown by the run "
                                                      "without --yes)")
    listing = sub.add_parser("list", help="a table of the packages in the lock and those available from local sources and "
                                          "the sources' index.json (package, installed, available, update, origin), and "
                                          "folders resting under .act-local/packages/ that the lock does not record")
    listing.add_argument("--source", help="one place instead of `packages-sources`: an https:// address or a local folder "
                                          "holding index.json")
    settings = sub.add_parser("settings", help="show or set the settings an active package asks for "
                                               "(its `## settings` section), kept in docs/ai/config.md")
    settings.add_argument("id", help="the package id")
    settings.add_argument("pairs", nargs="*", metavar="KEY=VALUE",
                          help="a key the package declares and its value (one line, no `|`); without any: show")
    args = parser.parse_args(argv)
    try:
        root = actlib.repo_root()
    except RuntimeError as error:
        print(f"packages: {error}", file=sys.stderr)
        return 2
    if args.command in _WRITING_COMMANDS:
        blocked = worker_block.refusal(root, f"packages.py {args.command}")
        if blocked:
            print(blocked, file=sys.stderr)
            return 1
    if args.command == "plan":
        return cmd_plan(Path(args.source), root)
    if args.command == "fetch":
        return cmd_fetch(args.id, args.source, root)
    if args.command == "index":
        return cmd_index(args.source, args.json, root)
    if args.command == "add":
        return cmd_add(args.source, args.yes, root)
    if args.command == "install":
        return cmd_install(args.id, args.source, args.yes, root)
    if args.command == "update":
        return cmd_update(args.yes, root)
    if args.command == "remove":
        if not ID_RE.match(args.id):
            print(f"remove: `{args.id}` is no package id (^[a-z][a-z0-9-]{{1,30}}$)", file=sys.stderr)
            return 2
        return cmd_remove(args.id, args.keep, args.yes, root, args.despite_uses)
    if args.command == "settings":
        if not ID_RE.match(args.id):
            print(f"settings: `{args.id}` is no package id (^[a-z][a-z0-9-]{{1,30}}$)", file=sys.stderr)
            return 2
        return cmd_settings(args.id, args.pairs, root)
    return cmd_list(args.source, root)


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main(sys.argv[1:]))
