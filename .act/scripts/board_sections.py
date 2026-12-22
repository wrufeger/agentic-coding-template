# -*- coding: utf-8 -*-
#
# Purpose: The parts of the board that describe the project's setup rather than its work, read by board.py:
#          the template line under "Status", the "Feedback" section and the "Configuration" section (settings,
#          deviations from the template default, rules, packages). A library, no command line.
# Reads:   files only, never the network and never a program: docs/ai/config.md, .act-lock.json, the project's rule
#          files, the package folders under .act-local/packages/ and what the daily background check left in
#          .act-local/update-check-cache.json (newer template tags, the index of every package source; each with
#          the day it was checked) and .act-local/feedback/ (waiting entries, the protocol of the sends).
# Never shown: the value of a key that holds free text (a path, an address, a command, a name) -- the board lists
#          such a key only as "set". Whatever the cache or a package text delivers is data: cut to one short line.
# Shared:  the versioned board (`board: shared`) drops what differs from machine to machine: feedback counters, the
#          day a cache was checked, the packages' update column and About text, and the not-installed list.

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import actlib

CACHE_REL = ".act-local/update-check-cache.json"
FEEDBACK_REL = ".act-local/feedback"
SETTINGS_SHORT = ("language-docs", "language-chat", "output-depth", "update-channel", "feedback", "board",
                  "board-at-start", "inbox-decisions", "context-hint", "quick-capture")
KEYS_AS_SET = ("exclude",)  # a list of paths with a pattern of its own in the schema: shown only as "set" as well
OWN_RULES_SHOWN = 15
NOT_INSTALLED_SHOWN = 10
NEWER_TAGS_SHOWN = 5
ABOUT_LIMIT = 80
VALUE_LIMIT = 40
SENT_DAYS = 7

_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_VERSION_RE = re.compile(r"\d+\.\d+\.\d+\Z")
_PLAIN_ID_RE = re.compile(r"[a-z][a-z0-9-]{1,30}\Z")


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _cache_part(root: Path, key: str) -> Optional[dict]:
    data = _read_json(root / CACHE_REL)
    part = data.get(key) if isinstance(data, dict) else None
    return part if isinstance(part, dict) else None


def _day(value: object) -> str:
    return value if isinstance(value, str) and _DAY_RE.match(value) else "?"


def _one_line(text: object, limit: int) -> str:
    """`text` as one printable line of at most `limit` characters; a pipe becomes a slash so a table row holds."""
    flat = "".join(ch if ch.isprintable() else " " for ch in str(text))
    flat = " ".join(flat.replace("|", "/").split())
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


def _first_sentence(text: str, limit: int = ABOUT_LIMIT) -> str:
    flat = " ".join(str(text).split())
    found = re.search(r"[.!?](?:\s|\Z)", flat)
    return _one_line(flat[:found.end()].strip() if found else flat, limit)


def _plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _config_value(config: dict[str, str], key: str) -> str:
    return config.get(key, "").strip().strip("`").strip()


# ---------------------------------------------------------------------------
# Template line
# ---------------------------------------------------------------------------

def template_line(root: Path, config: dict[str, str]) -> Optional[str]:
    """"Template: 2.4.0 (`d99088d`) · channel `release` · newer: 2.5.0, 2.5.1 (checked 2026-12-07)"; the newer tags
    come from the cache the background check keeps, "not checked yet" without one. None without a lock."""
    lock = actlib.read_lock_at(root)
    template = lock.get("template") if isinstance(lock, dict) and isinstance(lock.get("template"), dict) else None
    if not template:
        return None
    version = str(template.get("version") or "")
    commit = str(template.get("commit") or "")
    channel = _config_value(config, "update-channel").lower()
    channel = channel if channel in ("release", "latest") else "release"
    head = f"Template: {_one_line(version, 20) or 'unknown'}"
    if re.fullmatch(r"[0-9a-f]{7,64}", commit):
        head += f" (`{commit[:7]}`)"
    tags = _cache_part(root, "tags")
    if tags is None or not isinstance(tags.get("list"), list):
        newer_text = "newer: not checked on channel latest" if channel == "latest" else "newer: not checked yet"
    else:
        have = actlib._stable_version(version)
        found = sorted({tuple(int(part) for part in tag.split(".")) for tag in tags["list"]
                        if isinstance(tag, str) and _VERSION_RE.match(tag)})
        newer = [".".join(str(part) for part in tag) for tag in found if have is not None and tag > have]
        shown = ", ".join(newer[-NEWER_TAGS_SHOWN:])
        if len(newer) > NEWER_TAGS_SHOWN:
            shown = "… " + shown
        newer_text = f"newer: {shown or 'none'} (checked {_day(tags.get('checked'))})"
    return f"{head} · channel `{channel}` · {newer_text}"


# ---------------------------------------------------------------------------
# Feedback
# ---------------------------------------------------------------------------

def _waiting_entries(root: Path) -> int:
    folder = root / FEEDBACK_REL / "entries"
    if not folder.is_dir():
        return 0
    count = 0
    for path in folder.glob("*.json"):
        data = _read_json(path)
        if isinstance(data, dict) and data.get("kind") and data.get("title"):
            count += 1
    return count


def _sent_recently(root: Path) -> tuple[int, int, str]:
    """(entries, sends, day of the last send) of the protocol files of the last SENT_DAYS days."""
    folder = root / FEEDBACK_REL / "sent"
    if not folder.is_dir():
        return 0, 0, ""
    cutoff = datetime.now() - timedelta(days=SENT_DAYS)
    entries = sends = 0
    last = ""
    for path in folder.glob("*.json"):
        if path.name[:10] < cutoff.strftime("%Y-%m-%d"):
            continue  # the file name starts with the day of the send: older ones are not even read
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        try:
            when = datetime.strptime(str(data.get("time")), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if when < cutoff:
            continue
        payload = data.get("payload")
        listed = payload.get("entries") if isinstance(payload, dict) else None
        entries += len(listed) if isinstance(listed, list) else 0
        sends += 1
        last = max(last, when.strftime("%Y-%m-%d"))
    return entries, sends, last


def feedback_lines(root: Path, config: dict[str, str], shared: bool = False) -> list[str]:
    """The lines under "Feedback": the mode, for a mode that sends also cadence and scope and, unless `shared`
    (the versioned board), what waits and what went out in the last SENT_DAYS days."""
    mode = _config_value(config, "feedback").lower()
    if mode not in ("confirm", "automatic", "manual", "local"):
        return ["- Mode `off`"]
    if mode == "local":
        return ["- Mode `local` (receives, never sends)"]
    cadence = _config_value(config, "feedback-cadence").lower()
    if cadence not in actlib.CONFIG_SCHEMA["feedback-cadence"].values:
        cadence = "weekly"
    scope = "".join(_config_value(config, "feedback-scope").lower().split())
    if not re.fullmatch(r"[abc](?:,[abc])*", scope):
        scope = "a,b,c"
    lines = [f"- Mode `{mode}` · cadence `{cadence}` · scope `{scope}`"]
    if shared:
        return lines
    waiting = _waiting_entries(root)
    entries, sends, last = _sent_recently(root)
    parts: list[str] = []
    if cadence != "immediate" or waiting:
        parts.append(f"Waiting to be sent: {_plural(waiting, 'entry', 'entries')}")
    if sends:
        parts.append(f"Sent in the last {SENT_DAYS} days: {_plural(entries, 'entry', 'entries')} in "
                     f"{_plural(sends, 'send', 'sends')} (last {last})")
    else:
        parts.append(f"Sent in the last {SENT_DAYS} days: none")
    lines.append("- " + " · ".join(parts))
    return lines


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def is_set_key(key: str) -> bool:
    """True for a key the board never shows a value of: free text in `actlib.CONFIG_SCHEMA` (a name, a path, an
    address, a command, a list of those) and the keys named in KEYS_AS_SET."""
    entry = actlib.CONFIG_SCHEMA.get(key)
    return key in KEYS_AS_SET or (entry is not None and entry.values is None and entry.pattern is None)


def _settings_lines(config: dict[str, str]) -> list[str]:
    items: list[str] = []
    for key in SETTINGS_SHORT:
        entry = actlib.CONFIG_SCHEMA[key]
        value = _config_value(config, key) or entry.default
        if not actlib.config_value_ok(entry, value):
            value = "set"
        items.append(f"{key} `{_one_line(value, VALUE_LIMIT)}`")
    return ["- " + " · ".join(items)]


def _differs_lines(config: dict[str, str]) -> list[str]:
    items: list[str] = []
    for key, entry in actlib.CONFIG_SCHEMA.items():
        if key not in config:
            continue
        value = _config_value(config, key)
        if not value or value.lower() == entry.default.lower():
            continue
        if is_set_key(key):
            if value.lower() not in ("none", "(not set)"):
                items.append(f"{key}: set")
        elif not actlib.config_value_ok(entry, value):
            items.append(f"{key}: set")
        else:
            shown = f"{key} `{_one_line(value, VALUE_LIMIT)}`"
            items.append(shown + (f" (default `{entry.default}`)" if entry.default else ""))
    return ["- " + (" · ".join(items) if items else "none")]


def _own_title(text: str) -> str:
    bold = re.match(r"\*\*(.+?)\*\*", text.strip())
    if bold:
        return _one_line(bold.group(1).strip().rstrip(":").strip(), ABOUT_LIMIT)
    return _one_line(text.strip(), 60)


def _capped(items: list[str], limit: int) -> str:
    shown = ", ".join(items[:limit]) if items else "none"
    return shown + (f", … +{len(items) - limit} more" if len(items) > limit else "")


def _rules_lines(root: Path) -> list[str]:
    try:
        import rules
        core = rules.AREAS["core"]
        coding = rules.AREAS["coding"]
        core_file = root / core.project_file
        project = rules.parse_project_file(core_file, core) if core_file.is_file() else None
        coding_file = root / coding.project_file
        coding_project = rules.parse_project_file(coding_file, coding) if coding_file.is_file() else None
    except Exception:
        return ["- Rules: not readable"]
    own = [_own_title(rule.text) for rule in project.own_rules] if project else []
    off: list[str] = []
    replaced: list[str] = []
    if project:
        by_id = {override.id: override for override in project.overrides}
        replaced = sorted(by_id)
        for pset in project.sets:
            for gid, group in pset.groups.items():
                if rules.classify(gid, group, by_id) == "-" and f"`{gid}`" not in off:
                    off.append(f"`{gid}`")
    sets = [Path(pset.path).stem for pset in (coding_project.sets if coding_project else []) if pset.enabled]
    unread = project.unread_lines if project else 0
    not_read = f" - {unread} line(s) not read as rules, write each as a '- ' bullet" if unread else ""
    return [
        f"- Own rules ({len(own)}): " + (_capped([f"**{title}**" for title in own], OWN_RULES_SHOWN) if own else "none")
        + not_read
        + f" · Switched off: {_capped(off, OWN_RULES_SHOWN)}"
        + f" · Replaced: {_capped([f'`{rid}`' for rid in replaced], OWN_RULES_SHOWN)}",
        f"- Coding rule sets: {', '.join(sets) if sets else 'none'}",
    ]


def _package_about(root: Path, package_id: str) -> str:
    try:
        text = (root / ".act-local" / "packages" / package_id / "package.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "-"
    found = re.search(r"(?ms)^##\s+Contents\s*\n(.*?)(?=^##\s|\Z)", text)
    return _first_sentence(found.group(1)) if found and found.group(1).strip() else "-"


def _red_mark(item: object) -> str:
    """" RED <first line>" for an index row that carries the `red` mark (as `packages.py index` shows it), else ""."""
    red = item.get("red") if isinstance(item, dict) else None
    if not isinstance(red, str) or not red.strip():
        return ""
    first = next(line for line in red.splitlines() if line.strip())
    return f" RED {_one_line(first, ABOUT_LIMIT)}"


def _packages_lines(root: Path, shared: bool) -> list[str]:
    installed = actlib.read_packages(root)
    indexes = _cache_part(root, "indexes")
    listed = indexes.get("packages") if indexes and isinstance(indexes.get("packages"), dict) else {}
    lines: list[str] = []
    if installed:
        # the versioned board drops what comes from this machine: the package texts and the update column
        header = ["Package"] + ([] if shared else ["About"]) + ["Installed", "Since"] + ([] if shared else ["Update"])
        lines.append("| " + " | ".join(header) + " |")
        lines.append("| " + " | ".join([":---"] * len(header)) + " |")
        for package_id in sorted(installed):
            entry = installed[package_id]
            version = str(entry.get("version") or "-")
            since = entry.get("installed")
            row = [_one_line(package_id, 31)] + ([] if shared else [_package_about(root, package_id)]) + [
                _one_line(version, 20), since if isinstance(since, str) and _DAY_RE.match(since) else "?"]
            if not shared:
                offered = listed.get(package_id) if isinstance(listed.get(package_id), dict) else None
                newer = str(offered.get("version")) if offered else ""
                have, want = actlib._stable_version(version), actlib._stable_version(newer)
                if indexes is None:
                    row.append("not checked yet")
                else:
                    row.append((newer if have is not None and want is not None and want > have else "-")
                               + _red_mark(offered))
            lines.append("| " + " | ".join(row) + " |")
    else:
        lines.append("- Installed: none")
    if shared:
        return lines
    if indexes is None:
        lines.append("- Not installed: not checked yet")
        return lines
    rest = sorted(pid for pid in listed if pid not in installed and _PLAIN_ID_RE.match(pid)
                  and isinstance(listed[pid], dict) and _VERSION_RE.match(str(listed[pid].get("version"))))
    shown = [f"{pid} {listed[pid]['version']} — {_first_sentence(listed[pid].get('contents') or '') or '-'}"
             + _red_mark(listed[pid]) for pid in rest[:NOT_INSTALLED_SHOWN]]
    text = "; ".join(shown) if shown else "none"
    if len(rest) > NOT_INSTALLED_SHOWN:
        text += f"; +{len(rest) - NOT_INSTALLED_SHOWN} more"
    lines.append(f"- Not installed: {text} (index checked {_day(indexes.get('checked'))})")
    return lines


def configuration_lines(root: Path, config: dict[str, str], shared: bool = False) -> list[str]:
    """The body of the "Configuration" section: Settings, Differs from the template default, Rules, Packages."""
    lines = ["### Settings"]
    lines += _settings_lines(config)
    lines += ["", "### Differs from the template default"]
    lines += _differs_lines(config)
    lines += ["", "### Rules"]
    lines += _rules_lines(root)
    lines += ["", "### Packages"]
    lines += _packages_lines(root, shared)
    return lines
