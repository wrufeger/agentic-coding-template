#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Read the *effective* rules — the template's rule sets after the project's own
#          checkboxes, replacements and additions are applied. One script, one parser, for both
#          rule areas: coding rules (template source .act/coding/<set>.md, project file
#          docs/project/coding_rules.md, IDs "CR-...") and core rules (template source
#          .act/rules/**/*.md, project file docs/ai/local/rules.md, IDs "R-..."). Both areas use the
#          same schema, described below.
#
#          The parser reads only the language-neutral marks a project file can contain — a
#          checkbox, "use:", a backticked ID, "replaces", an "@path"/"`path`" set reference — and
#          never the surrounding headings or prose, which stay in the project's own language.
#
# Usage:
#   python .act/scripts/rules.py                        # effective rule text for an AI, area=coding
#   python .act/scripts/rules.py --area core             # same, for docs/ai/local/rules.md
#   python .act/scripts/rules.py --list                  # human overview, one line per set/group
#   python .act/scripts/rules.py CR-nuxt-basics           # one group in full, with its origin
#   python .act/scripts/rules.py --validate               # schema + cross-checks, exit 1 on any finding
#   python .act/scripts/rules.py --add-missing           # enter rules/rule files of the template that docs/ai/local/rules.md lacks
#   python .act/scripts/rules.py --add-new-coding        # enter coding sets/groups of .act/coding/ that coding_rules.md lacks
#   python .act/scripts/rules.py --sync-methods         # write the `methods` row of config.md into coding_rules.md
#   python .act/scripts/rules.py --sync-copies          # write/renew/remove the path-bound copies of the coding sets in copy mode
#   python .act/scripts/rules.py --imports [--from FILE]  # which files Claude Code loads from CLAUDE.md
#   python .act/scripts/rules.py --worker                 # the parts a worker is handed instead of CLAUDE.md
#
# Output format:
#   Default and <id>: Markdown, meant to be pasted into a model's context.
#   --list: "[symbol] id — summary" per set, one indented "[symbol] id[ — reason]" per group below
#     it (symbols: "=" unchanged, "~" overridden, "-" switched off, "+" own addition).
#   --validate: one finding per line as "<path>:<line>: <message>", nothing printed and exit 0 if
#     there are no findings. Text under "Own rules" that is not read as a rule (a heading, prose, a
#     table, a code fence) follows as "<path>:<line>: note: <message>", one per run of such lines —
#     a note never changes the exit code, nor does the note for an own-rule bullet that starts like an id (R-... or
#     CR-...) and was not read as one. Own rules are "- ", "* " or "+ " bullets; one may start with its id as
#     "`id`: text" (any id), or, for R-.../CR-... ids, as "`ID` — text", "**`ID`:** text", "**`ID`**: text",
#     "**`ID` — Title:** text" or "**`ID`** — text"; --list shows it as "[+] id — first sentence" (cut at 100).
#   Claude Code's own rules files (.claude/rules/**/*.md): --list adds "[c] <path> — ..." per file with its
#     `paths:` patterns; --validate warns about a pattern that matches no project file and notes a file
#     without `paths:` (loads at every start). Warnings and notes never change the exit code.
#   Copy mode of a coding set: a set whose header has `paths:` (globs) and that has 2,000 characters or more
#     (as loaded, local override included) is not imported whole but written, without the groups switched off, as
#     .claude/rules/act-<set>.md with `paths:` (and, with `copilot` in `tools`, as
#     .github/instructions/act-<set>.instructions.md with `applyTo:`), which load when a matching file is read. Its
#     line in coding_rules.md then has no "@". The checked line can force a mode right after the path:
#     "- [x] use: .act/coding/bash.md (copy)" or "(import)"; "(copy)" without `paths:` stays an import. The copies are
#     versioned and recorded in the lock's `generated` map; one changed by hand is never overwritten or removed.
#     --list names such a set "(copy: ...)", --sync-copies writes them (the session start, init and update do it too).
#   --imports: "reached <n>:" and one indented root-relative path per file Claude Code loads, in
#     load order, then "unresolved <n>:" and one "<file>:<line>: @<target> — <reason>" per import
#     it cannot follow (exit 1 if there is any). Same rule as Claude Code: relative to the
#     importing file, at most four hops below the start file, never inside a code span or block.
#     Each reached file, and each file under "also loaded by Claude Code", ends in " — <n> chars"
#     (characters of the UTF-8 decoded text, not bytes). A last line "total <n> chars in <k> files:
#     template <n> (under .act/), project <n>" sums them, the project share being everything else.
#   --worker: what the SubagentStart hook hands a worker whose role has `omitClaudeMd: true`: the
#     files CLAUDE.md loads (user level, project, CLAUDE.local.md) without any import below
#     .act/rules/orchestrator/, cut into parts of at most WORKER_PART_LIMIT characters. Prints
#     one line per part with its size and sources, then the total against the full CLAUDE.md load.
#     Worker rules in short. The orchestrator rules (.act/rules/orchestrator/, overridden from
#     docs/ai/local/rules/orchestrator/) concern the main session only, yet
#     CLAUDE.md loads them into every worker start; the template's roles therefore carry `omitClaudeMd: true` (also
#     the generated -high variants of builder and reviewer), and the SubagentStart hook hands the worker this text
#     instead. The hook is `dispatch.py SubagentStart --worker-rules <i>`: WORKER_RULES_PARTS (12, actlib.py) fixed
#     entries in .claude/settings.json from .act/bridges/settings.hooks.json, next to the plain SubagentStart entry
#     for the usage and event log. It acts only if the role file of the started agent type
#     (.claude/agents/<type>.md, else ~/.claude/agents/<type>.md) says `omitClaudeMd: true`; any other agent loads
#     CLAUDE.md itself. Claude Code moves a hook string over 10,000 characters into a file, hence the parts (at file
#     boundaries, a long file at `## ` headings); parts beyond the twelfth are not delivered, entry 12 names their
#     source files in one line instead (this script and doctor.py warn). The rest of docs/ai/local/rules.md stays as it is,
#     and a rule the project switched off (unchecked, or its import removed) stays off for the worker too.
#     Limits: Claude Code before 2.1.271 ignores `omitClaudeMd`, so the worker gets the rules twice (costs
#     tokens only); without Python 3.9+ the hook prints
#     nothing and the mechanical checks are inactive too; on any exception the first entry prints one fixed sentence
#     telling the worker to read CLAUDE.md, docs/ai/local/rules.md and the shared rule files itself, and the hook never
#     exits non-zero; CLAUDE.md files in parent folders and .claude/rules/ are not assembled. Off: remove
#     `omitClaudeMd: true` from a role file or set it to false (update.py adds the line only where none exists).
#   Errors (unknown area, missing project file, unknown id, bad arguments): one line on stderr,
#     exit 1 (2 for a bad command line), never a traceback.

from __future__ import annotations

import argparse
import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import act_profile
import actlib


# ---------------------------------------------------------------------------
# Area configuration — the one place that knows the two file layouts apart
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Area:
    name: str
    project_file: str  # relative to repo root


AREAS = {
    "coding": Area("coding", "docs/project/coding_rules.md"),
    "core": Area("core", actlib.RULES_FILE),
}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class ProjectGroup:
    enabled: bool
    reason: Optional[str]
    line: int


@dataclass
class ProjectSet:
    path: str  # as written in the project file, e.g. ".act/coding/nuxt.md"
    enabled: bool
    line: int
    reason: Optional[str] = None  # the optional " — reason" after the path (a set switched off on purpose)
    mode: Optional[str] = None  # the optional "(import)" / "(copy)" switch right after the path, lower case
    groups: dict[str, ProjectGroup] = field(default_factory=dict)
    # id -> line numbers of every listing, only for an id listed more than once in this block
    duplicates: dict[str, list[int]] = field(default_factory=dict)


@dataclass
class Override:
    id: str
    text: str
    line: int


@dataclass
class OwnRule:
    id: Optional[str]
    text: str
    line: int


@dataclass
class ProjectFile:
    path: Path
    sets: list[ProjectSet]
    overrides: list[Override]
    own_rules: list[OwnRule]
    findings: list[tuple[int, str]]  # (line, message) — schema-level problems found while parsing
    # (line, message) — text under "Own rules" that is not read as a rule; a note, never a finding
    hints: list[tuple[int, str]] = field(default_factory=list)
    # how many lines under "Own rules" those notes cover
    unread_lines: int = 0


@dataclass
class TemplateGroup:
    id: str
    title: str
    summary: Optional[str]
    body: str  # full text of the section, heading line included
    line: int


@dataclass
class TemplateSet:
    path: Path
    origin: str  # "local" or "template"
    summary: Optional[str]
    requires: list[str]
    groups: dict[str, TemplateGroup]  # insertion order == order in the file
    paths: list[str] = field(default_factory=list)  # the `paths:` header field: globs a copy of the set is bound to
    chars: int = 0  # characters of the file as read (line breaks folded to LF)


# ---------------------------------------------------------------------------
# Line grammar (see header comment — marks only, headings/prose are never read)
# ---------------------------------------------------------------------------

RE_CHECKBOX = re.compile(r"^(?P<indent>\s*)-\s*\[(?P<mark>[ xX])\](?![(\[])\s*(?P<rest>.*)$")
# A near-miss checkbox ("[X ]", "[-]", "[]") is reported; a Markdown link "- [Text](target)"
# or "- [Text][ref]" never is — only a mark of at most two characters counts as a try.
RE_CHECKBOX_LOOSE = re.compile(r"^(?P<indent>\s*)-\s*\[(?P<mark>[^\]]{0,2})\](?![(\[])\s*(?P<rest>.*)$")
# The reason separator is an em dash; an en dash or "--" (what people type instead) counts the same.
# A set line takes an optional reason after the path, like a group line: "use: <path> — <reason>".
# A checked set can carry a switch right after the path: "(import)" or "(copy)" (see coding_set_mode).
RE_USE = re.compile(r"^use:\s*(?P<path>\S+)(?:\s+\((?P<mode>(?i:import|copy))\))?"
                    r"(?:\s+(?:—|–|--)\s*(?P<reason>\S.*?))?\s*$")
RE_GROUP_ID = re.compile(r"^`(?P<id>[^`]+)`\s*(?:(?:—|–|--)\s*(?P<reason>.+))?$")
# "- replaces ..." — and, like an own rule, "* replaces ..." / "+ replaces ...".
RE_REPLACES = re.compile(r"^(?:-\s*|[*+]\s+)replaces\s+`(?P<id>[^`]+)`:\s*(?P<text>.*)$")
RE_REPLACES_LOOSE = re.compile(r"^(?:-\s*|[*+]\s+)replaces\b.*$")
# A core set is "@<path>" (imported), "`<path>`" (listed only) or a bare path; the "@" form is
# written relative to docs/ai/local/ ("@../../../.act/..."), the older "@.act/..." still parses.
RE_CORE_SET = re.compile(r"^(?:@(?:\.\./)*|`)?(?P<path>\.act/\S+?\.md)`?$")
# The two blocks of docs/ai/local/rules.md that hold what active packages bring (package_load.py writes them): the "@"
# lines of each package's rule files, coding sets and topics, before the template's rule imports (pre) and
# before the overrides (post). Nothing inside a block is a set line, an override or an own rule.
RE_PACKAGES_START = re.compile(r"^<!--\s*act:packages-(?P<side>pre|post)\s*-->\s*$", re.IGNORECASE)
RE_PACKAGES_END = re.compile(r"^<!--\s*/act:packages-(?P<side>pre|post)\s*-->\s*$", re.IGNORECASE)
# An own rule is a "- ", "* " or "+ " bullet (a hand-written or adopted "*" list must not count as
# prose and silently drop every rule in it).
RE_BULLET = re.compile(r"^[-*+]\s+")
# "* * *" / "- - -" is a thematic break, not a bullet.
RE_THEMATIC_BREAK = re.compile(r"^(?:\*\s*){3,}$|^(?:-\s*){3,}$|^(?:\+\s*){3,}$")
RE_OWN = re.compile(r"^[-*+]\s+(?:`(?P<id>[^`]+)`:\s*)?(?P<text>.*)$")
# Further ways to start an own rule with its id, for ids of the form R-... / CR-... only (lower-case words joined by
# hyphens): "`ID` — text" (em dash, en dash or a spaced hyphen), "**`ID`:** text", "**`ID`**: text",
# "**`ID` — Title:** text" and "**`ID`** — text". The old "`id`: text" keeps reading any id (RE_OWN).
_OWN_ID = r"(?:R|CR)(?:-[a-z0-9]+)+"
_OWN_SEP = r"(?:\s+[—–]\s+|\s+-\s+)"
_OWN_START = r"^[-*+]\s+"
RE_OWN_DASH = re.compile(_OWN_START + r"`(?P<id>" + _OWN_ID + r")`" + _OWN_SEP + r"(?P<text>\S.*)$")
RE_OWN_BOLD = re.compile(_OWN_START + r"\*\*`(?P<id>" + _OWN_ID + r")`(?::\*\*|\*\*:)\s*(?P<text>.*)$")
RE_OWN_BOLD_TITLE = re.compile(_OWN_START + r"\*\*`(?P<id>" + _OWN_ID + r")`" + _OWN_SEP
                               + r"(?P<title>\S.*?):\*\*\s*(?P<text>.*)$")
RE_OWN_BOLD_DASH = re.compile(_OWN_START + r"\*\*`(?P<id>" + _OWN_ID + r")`\*\*" + _OWN_SEP + r"(?P<text>\S.*)$")
# A bullet that starts like an id (in backticks or bare, also bold) — what --validate notes when it was not read as one.
RE_OWN_ID_SHAPED = re.compile(_OWN_START + r"(?:\*\*)?`?(?P<id>" + _OWN_ID + r")(?![\w-])")
LIST_LINE_WIDTH = 100


RE_HEADING = re.compile(r"^##\s+`(?P<id>[^`]+)`\s*(?:—\s*(?P<title>.+))?\s*$")
RE_HEADER_FIELD = re.compile(r"^(?P<key>summary|requires|retired|paths):\s*(?P<value>.*)$", re.IGNORECASE)

# Section tracking inside a project file: "replaces" and bare "- ..." bullets
# at the top level are only read as overrides/own rules while the surrounding top-level ("## ")
# section is actually "## Overrides"/"## Own rules" — never inside "## Known deviations" (own text
# in its own right, one line per accepted deviation, not a rule) or a heading recognized as some
# other section of the template (e.g. "## Rule sets", "## Shared"). The mark comment
# (`<!-- act:... -->`), if present, decides over the heading word. But a heading neither marked nor
# recognized (in particular a translated heading with no mark yet, `R-work-language`) is *not*
# assumed to be some other section — that would silently drop a project's overrides and own rules
# the moment their heading is translated. Such an unrecognized heading falls back to the rule from
# before this section tracking existed: read "replaces"/"- ..." by shape alone, wherever they sit.
# A recognized-other section still gets a --validate finding for a "replaces" line or an own-rule-
# shaped bullet (`- \`ID\`: ...`) found there, instead of silently discarding it.
RE_SECTION_MARK = re.compile(r"^<!--\s*act:(?P<name>[a-z0-9-]+)\s*-->\s*$", re.IGNORECASE)
RE_TOP_HEADING = re.compile(r"^##\s+(?P<title>.+?)\s*$")
MARK_TO_SECTION = {"overrides": "overrides", "own-rules": "own-rules"}
HEADING_TO_SECTION_FALLBACK = {"overrides": "overrides", "own rules": "own-rules"}
# English headings the template actually uses for something other than overrides/own rules — a
# trailing " — ..." (as in "## Shared — every role, including sub-agents") is stripped before the
# lookup. Anything not in here or the fallback above (in particular any translated heading without
# a mark) counts as unrecognized, not as "some other section" (see comment above).
KNOWN_OTHER_HEADINGS = {
    "known deviations", "rule sets", "rule sets from the template",
    "shared", "coding", "orchestrator only",
}


LOCAL_PREFIX = "docs/ai/local/"


def normalize_set_path(raw: str) -> str:
    """A set path as written in a project file, in any of its forms — "@../../../.act/coding/x.md"
    (an import, relative to the project file), the older "@.act/coding/x.md", "`...`" or a
    bare ".act/coding/x.md" — as the root-relative ".act/coding/x.md" every other function here
    expects."""
    path = raw.strip().strip("`")
    if path.startswith("@"):
        path = path[1:]
    while path.startswith(("../", "./")):
        path = path[3:] if path.startswith("../") else path[2:]
    return path


def import_path(set_path: str, project_file: str, root: Optional[Path] = None) -> str:
    """Root-relative `set_path` as an "@" import written from `project_file` (root-relative):
    Claude Code resolves imports relative to the importing file, so docs/ai/local/rules.md imports
    ".act/rules/shared/00-core.md" as "@../../../.act/rules/shared/00-core.md". With `root`, the
    import names the file that backs the set (loaded_set_path), so a local override or a set of
    the project's own is the one Claude Code loads."""
    path = loaded_set_path(set_path, root) if root is not None else normalize_set_path(set_path)
    return "@" + "../" * project_file.count("/") + path


def strip_template_prefix(path: str) -> str:
    """Turn a set path as written in the project file (e.g. ".act/coding/nuxt.md" or
    "docs/ai/local/coding/nuxt.md") into the template-relative path actlib.resolve() expects
    (e.g. "coding/nuxt.md"), which then finds the local file before the template's."""
    for prefix in (".act/", LOCAL_PREFIX):
        if path.startswith(prefix):
            return path[len(prefix):]
    return path


def loaded_set_path(set_path: str, root: Path) -> str:
    """Root-relative path of the file that actually backs a set path: the project's own file
    under docs/ai/local/ when it exists (a new set, or an override of a template set), else the
    template's under .act/. A path outside both trees, or one with no file behind it, stays as
    written, so a missing target still shows up as unresolved."""
    path = normalize_set_path(set_path)
    rel = strip_template_prefix(path)
    if rel == path:
        return path
    if (root / LOCAL_PREFIX / rel).is_file():
        return LOCAL_PREFIX + rel
    if (root / ".act" / rel).is_file():
        return ".act/" + rel
    return path


# ---------------------------------------------------------------------------
# Parsing the project file (docs/project/coding_rules.md or docs/ai/local/rules.md)
# ---------------------------------------------------------------------------

@dataclass
class _UnreadRun:
    """A run of text under "Own rules" that is not read as a rule (hint bookkeeping)."""
    line: int
    count: int
    snippet: str


def _fence_open(line: str) -> Optional[str]:
    """The fence string ("```", "~~~~", ...) if `line` opens a fenced code block, else None. As in
    CommonMark, a backtick fence whose info string contains a backtick is inline code ("```x``` is
    ..."), not a fence."""
    match = RE_FENCE.match(line)
    if not match:
        return None
    fence = match.group("fence")
    if fence[0] == "`" and "`" in line[match.end():]:
        return None
    return fence


def _is_bullet(stripped: str) -> bool:
    return bool(RE_BULLET.match(stripped)) and not RE_THEMATIC_BREAK.match(stripped)


def _is_new_item(raw: str, stripped: str) -> bool:
    """True if `raw` starts a new list item/checkbox rather than continuing the previous one — a
    bullet ("- ...", "* ...", "+ ..." or "- [ ] ...", indented or not) or a near-miss checkbox mark.
    Used by parse_project_file to know where an own rule's continuation lines end."""
    return _is_bullet(stripped) or bool(RE_CHECKBOX_LOOSE.match(raw))


def _one_line(text: str) -> str:
    """`text` with its line breaks (a nested list) folded into single spaces."""
    return " ".join(text.split())


def _read_continuation(lines: list[str], index: int, first: str) -> tuple[str, int]:
    """The full text of a rule or override whose first line (text only) is `first` and whose
    following lines start at `lines[index]`: indented continuation lines are joined with single
    spaces, an indented bullet below it (a nested list, also after a blank line) belongs to the
    rule too and keeps its own line. Ends at the next blank line not followed by such a bullet, an
    indented checkbox, an unindented line or a code fence. Returns the text and the next index."""
    text = first
    total = len(lines)
    while index < total:
        raw = lines[index]
        stripped = raw.strip()
        if not stripped:
            ahead = index
            while ahead < total and not lines[ahead].strip():
                ahead += 1
            nxt = lines[ahead] if ahead < total else ""
            if nxt[:1] in (" ", "\t") and _is_bullet(nxt.strip()) and not RE_CHECKBOX_LOOSE.match(nxt) \
                    and not _fence_open(nxt):
                index = ahead
                continue
            break
        if raw[:1] not in (" ", "\t") or _fence_open(raw):
            break
        if _is_bullet(stripped):
            if RE_CHECKBOX_LOOSE.match(raw) or RE_REPLACES.match(stripped):
                break  # a `replaces` line is an override of its own, never part of the rule above
            text += "\n" + raw.rstrip()
        elif _is_new_item(raw, stripped):
            break
        else:
            text += " " + stripped
        index += 1
    return text, index


def split_own_rule(stripped: str) -> tuple[Optional[str], str]:
    """(id or None, text) of an own-rule bullet's first line. The text keeps its meaning without the id: for the bold
    form with a title it is "**Title:** text", else just the text; so "- `id`: text", which other code writes back,
    reads back as the same id and text."""
    own = RE_OWN.match(stripped)
    if own and own.group("id"):
        return own.group("id"), own.group("text")
    for pattern in (RE_OWN_DASH, RE_OWN_BOLD, RE_OWN_BOLD_DASH):
        match = pattern.match(stripped)
        if match:
            return match.group("id"), match.group("text").strip()
    match = RE_OWN_BOLD_TITLE.match(stripped)
    if match:
        return match.group("id"), f"**{match.group('title')}:** {match.group('text')}".strip()
    return None, (own.group("text") if own else stripped[2:])


def parse_project_file(path: Path, area: Area) -> ProjectFile:
    lines = path.read_text(encoding="utf-8").splitlines()
    sets: list[ProjectSet] = []
    overrides: list[Override] = []
    own_rules: list[OwnRule] = []
    findings: list[tuple[int, str]] = []
    current_set: Optional[ProjectSet] = None
    current_section: Optional[str] = None  # None until the first "## " section is seen
    hints: list[tuple[int, str]] = []
    # Text under "Own rules" that is not read as a rule, merged per run (blank lines do not break
    # a run); at most one entry.
    pending: list[_UnreadRun] = []
    fence: Optional[str] = None
    fence_line = 0
    in_comment = False
    block_end: Optional[int] = None  # index of the end mark of the package block being skipped
    block_spans = package_block_spans(lines)[0]

    unread_lines = 0

    def flush_pending() -> None:
        nonlocal unread_lines
        if pending:
            run = pending[0]
            unread_lines += run.count
            shown = run.snippet if len(run.snippet) <= 40 else run.snippet[:40] + "…"
            hints.append((run.line, f"{run.count} line(s) under 'Own rules' not read as rules (heading, "
                                 f"prose, table or code, starting \"{shown}\") — write each rule as "
                                 "a '- ' bullet, optionally '- `ID`: text'"))
            pending.clear()

    def note_unread(number: int, text: str) -> None:
        if current_section != "own-rules":
            return
        if pending:
            pending[0].count += 1
        else:
            pending.append(_UnreadRun(line=number, count=1, snippet=text))

    total = len(lines)
    i = 0
    while i < total:
        line_no = i + 1
        raw = lines[i]
        i += 1
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue

        # An HTML comment (the template's own "one item per rule" hint) is neither rule nor text.
        if in_comment:
            in_comment = "-->" not in stripped
            continue
        if block_end is not None:
            if i - 1 == block_end:
                block_end = None
            continue
        if fence is None and (i - 1) in block_spans:
            block_end = block_spans[i - 1]  # what active packages bring: neither a set line nor an own rule
            continue
        if fence is None and stripped.startswith("<!--") and not RE_SECTION_MARK.match(stripped):
            in_comment = "-->" not in stripped
            continue

        # A fenced code block is example text: nothing inside is read as a rule, a set line or an
        # override; under "Own rules" it counts as unread text.
        fence_match = RE_FENCE.match(line)
        if fence is not None:
            if fence_match and fence_match.group("fence")[0] == fence[0] \
                    and len(fence_match.group("fence")) >= len(fence):
                fence = None
            note_unread(line_no, stripped)
            continue
        opened = _fence_open(line)
        if opened is not None:
            fence, fence_line = opened, line_no
            note_unread(line_no, stripped)
            continue

        checkbox = RE_CHECKBOX.match(line)
        if checkbox:
            indent, mark, rest = checkbox.group("indent"), checkbox.group("mark"), checkbox.group("rest")
            enabled = mark in ("x", "X")
            if indent == "":
                if area.name != "coding":
                    findings.append((line_no, "a checkbox set line ('use:') is only valid for --area coding"))
                    current_set = None
                    continue
                use = RE_USE.match(rest)
                if not use:
                    findings.append((line_no, "expected '- [ ] use: <path>' with an optional ' — reason'"))
                    current_set = None
                    continue
                current_set = ProjectSet(path=normalize_set_path(use.group("path")), enabled=enabled, line=line_no,
                                         reason=use.group("reason"),
                                         mode=(use.group("mode") or "").lower() or None)
                sets.append(current_set)
            else:
                # a rule an active package disables carries its mark after the id (apply_package_marks)
                group = RE_GROUP_ID.match(act_profile.PACKAGE_MARK_RE.sub("", rest))
                if not group:
                    findings.append((line_no, "expected '  - [ ] `ID`' with an optional ' — reason'"))
                    continue
                if current_set is None:
                    findings.append((line_no, "group checkbox with no preceding set line"))
                    continue
                gid = group.group("id")
                if gid in current_set.groups:
                    earlier = current_set.duplicates.setdefault(gid, [current_set.groups[gid].line])
                    earlier.append(line_no)
                    findings.append((line_no, f"`{gid}` is listed again under {current_set.path} "
                                              f"(first at line {earlier[0]}) — only the last line counts"))
                current_set.groups[gid] = ProjectGroup(
                    enabled=enabled, reason=group.group("reason"), line=line_no,
                )
            continue

        loose = RE_CHECKBOX_LOOSE.match(line)
        if loose:
            findings.append((line_no, "invalid checkbox mark, expected '[ ]' or '[x]'"))
            continue

        if line[:1] not in (" ", "\t"):
            mark = RE_SECTION_MARK.match(stripped)
            if mark:
                # An explicit mark is always a recognized section, even one this script has no
                # special handling for ("excluded" — see the gating below).
                flush_pending()
                current_section = MARK_TO_SECTION.get(mark.group("name").lower(), "excluded")
                continue
            heading = RE_TOP_HEADING.match(stripped)
            if heading:
                flush_pending()
                title_key = heading.group("title").split("—", 1)[0].strip().lower()
                if title_key in HEADING_TO_SECTION_FALLBACK:
                    current_section = HEADING_TO_SECTION_FALLBACK[title_key]
                elif title_key in KNOWN_OTHER_HEADINGS:
                    current_section = "excluded"
                else:
                    current_section = "unknown"
                continue

            if area.name == "core":
                core_set = RE_CORE_SET.match(stripped)
                if core_set:
                    current_set = ProjectSet(path=core_set.group("path"), enabled=True, line=line_no)
                    sets.append(current_set)
                    continue
                if re.match(r"^@?(?:\.\./)*\.act/", stripped):
                    findings.append((line_no, "expected '@<path>.md' or '`<path>.md`'"))
                    continue

            # "unknown" (no mark, heading not recognized — in particular a translated heading with
            # no mark yet) and "None" (before the first "## " section) fall back to the old,
            # section-agnostic reading, so a project file is never silently stripped of its
            # overrides and own rules just because its headings were translated.
            if current_section in (None, "unknown", "overrides"):
                replaces = RE_REPLACES.match(stripped)
                if replaces:
                    override_text, i = _read_continuation(lines, i, replaces.group("text"))
                    overrides.append(Override(id=replaces.group("id"), text=override_text, line=line_no))
                    continue
                if RE_REPLACES_LOOSE.match(stripped):
                    findings.append((line_no, "expected '- replaces `ID`: <text>'"))
                    continue
            elif current_section == "excluded" and RE_REPLACES_LOOSE.match(stripped):
                findings.append((line_no,
                    "'replaces' found outside '## Overrides' (section recognized as something "
                    "else) — ignored"))
                continue

            if current_section in (None, "unknown", "own-rules") and _is_bullet(stripped):
                flush_pending()
                own_id, own_text = split_own_rule(stripped)
                if own_id is None:
                    shaped = RE_OWN_ID_SHAPED.match(stripped)
                    if shaped:
                        hints.append((line_no, f"own rule starts with `{shaped.group('id')}` but is not read as an "
                                               "id — write it as '- `ID`: text' or '- `ID` — text'"))
                # Indented continuation lines and an indented list directly below belong to this
                # same rule's text (see _read_continuation).
                rule_text, i = _read_continuation(lines, i, own_text.strip())
                own_rules.append(OwnRule(id=own_id, text=rule_text, line=line_no))
                continue
            if current_section == "excluded" and _is_bullet(stripped):
                # only the old form counts here: a dash or bold form is ordinary prose in such a section
                excluded_own = RE_OWN.match(stripped)
                if excluded_own and excluded_own.group("id"):
                    findings.append((line_no,
                        "rule-shaped bullet found outside '## Own rules' (section recognized as "
                        "something else) — ignored"))
                    continue
            # heading or prose in the project's own language — not read by the mechanism (under
            # "Own rules" it is reported as a hint, see ProjectFile.hints).
            note_unread(line_no, stripped)
        else:
            replaces = RE_REPLACES.match(stripped) if current_section != "excluded" else None
            if replaces:
                # an indented `replaces` line (e.g. directly below an own rule) is still an override
                flush_pending()
                override_text, i = _read_continuation(lines, i, replaces.group("text"))
                overrides.append(Override(id=replaces.group("id"), text=override_text, line=line_no))
                continue
            # Indented text nothing above consumed (a nested bullet, an indented paragraph or
            # table): under "Own rules" it is not read either — a hint like any other unread text.
            note_unread(line_no, stripped)

    flush_pending()
    if fence is not None:
        findings.append((fence_line, f"unclosed code fence opened at line {fence_line} — rest of "
                                     "the file ignored"))
    return ProjectFile(path=path, sets=sets, overrides=overrides, own_rules=own_rules,
                       findings=findings, hints=hints, unread_lines=unread_lines)


# ---------------------------------------------------------------------------
# Parsing a template set file (.act/coding/<set>.md or .act/rules/**/*.md)
# ---------------------------------------------------------------------------

def parse_template_set(path: Path, origin: str) -> TemplateSet:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    summary: Optional[str] = None
    requires: list[str] = []
    paths: list[str] = []
    groups: dict[str, TemplateGroup] = {}

    header_done = False
    current_id: Optional[str] = None
    current_title = ""
    current_summary: Optional[str] = None
    body_lines: list[str] = []
    start_line = 0

    def flush():
        if current_id is not None:
            groups[current_id] = TemplateGroup(
                id=current_id, title=current_title, summary=current_summary,
                body="\n".join(body_lines).strip("\n"), line=start_line,
            )

    for i, raw in enumerate(lines, start=1):
        heading = RE_HEADING.match(raw)
        if heading:
            flush()
            current_id = heading.group("id")
            current_title = (heading.group("title") or "").strip()
            current_summary = None
            body_lines = [raw]
            start_line = i
            header_done = True
            continue

        if not header_done:
            field_match = RE_HEADER_FIELD.match(raw.strip())
            if field_match:
                key, value = field_match.group("key").lower(), field_match.group("value").strip()
                if key == "summary":
                    summary = value
                elif key == "requires":
                    requires = [part.strip() for part in value.split(",") if part.strip()]
                elif key == "paths":
                    paths = [part.strip().strip("`") for part in value.split(",") if part.strip().strip("`")]
            continue

        if current_id is not None:
            if current_summary is None:
                field_match = RE_HEADER_FIELD.match(raw.strip())
                if field_match and field_match.group("key").lower() == "summary":
                    current_summary = field_match.group("value").strip()
                    body_lines.append(raw)
                    continue
            body_lines.append(raw)

    flush()
    return TemplateSet(path=path, origin=origin, summary=summary, requires=requires, groups=groups,
                       paths=paths, chars=len(text))


_PACKAGE_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
_PACKAGE_RULE_FILE_RE = {
    "core": re.compile(r"^(?:pre|post)-template/rules/[^/\\:]+\.md$"),
    "coding": re.compile(r"^(?:pre|post)-template/coding/[^/\\:]+\.md$"),
}


def _recorded_packages(root: Path) -> "dict[str, dict]":
    """The lock's package record, only entries with a valid id; {} for an unreadable lock. Never raises."""
    try:
        packages = actlib.read_packages(root)
    except Exception:  # noqa: BLE001 - an unreadable lock means no package rules, never a crash
        return {}
    return {pid: entry for pid, entry in sorted(packages.items()) if _PACKAGE_ID_RE.match(pid)}


def _rule_file_intact(folder: Path, rel: str, recorded: object) -> bool:
    """One rule file against its own hash in the lock (a lock without a hash for it: readable is enough)."""
    try:
        data = (folder / rel).read_bytes()
        return not isinstance(recorded, str) or actlib.lock_hash(data) == recorded
    except (OSError, ValueError):
        return False


def package_rule_ids(root: Path, area_name: str) -> dict[str, tuple[Path, TemplateGroup]]:
    """The rules the project's active packages bring for the area ("core": their rules/ files, "coding": their
    coding/ sets), by id: (file, group). Active is what the lock's `packages` record lists; each rule file counts on
    its own: one that is missing, differs from its own hash in the lock or cannot be read as UTF-8 contributes
    nothing, and nothing else of the package (its README, its skills) matters. Never raises; {} for a project
    without packages."""
    found: dict[str, tuple[Path, TemplateGroup]] = {}
    wanted = _PACKAGE_RULE_FILE_RE.get(area_name)
    if wanted is None:
        return found
    for package_id, entry in _recorded_packages(root).items():
        files = entry.get("files")
        if not isinstance(files, dict):
            continue
        folder = root / ".act-local" / "packages" / package_id
        for rel in sorted(files):
            if not isinstance(rel, str) or not wanted.match(rel) or not _rule_file_intact(folder, rel, files[rel]):
                continue
            path = folder / rel
            try:
                tset = parse_template_set(path, "package")
            except (OSError, UnicodeDecodeError):
                continue
            for gid, group in tset.groups.items():
                found.setdefault(gid, (path, group))
    return found


def package_rule_unloaded(root: Path, area_name: str, gid: str) -> bool:
    """Whether `gid` belongs to a package the lock records but whose rule file cannot be read or differs from the
    lock now (so package_rule_ids() lacks it): the package is reported as broken elsewhere, and a rule id of it is
    neither dead nor to be forgotten. "core": the id is among the package's recorded `units` ("rule:<id>"), which is
    certain. "coding": a recorded unit names the set, not its groups, so the naming rule is taken: the id starts
    with `CR-<package id>-` and the package has a coding file that is not intact."""
    wanted = _PACKAGE_RULE_FILE_RE.get(area_name)
    if wanted is None or gid in package_rule_ids(root, area_name):
        return False
    for package_id, entry in _recorded_packages(root).items():
        files = entry.get("files")
        if not isinstance(files, dict):
            continue
        if area_name == "core":
            units = entry.get("units")
            if not (isinstance(units, list) and f"rule:{gid}" in units):
                continue
        elif not gid.startswith(f"CR-{package_id}-"):
            continue
        folder = root / ".act-local" / "packages" / package_id
        if any(isinstance(rel, str) and wanted.match(rel) and not _rule_file_intact(folder, rel, recorded)
               for rel, recorded in files.items()):
            return True
    return False


def resolve_template_set(project_set: ProjectSet, root: Optional[Path] = None,
                         act_dir: Optional[Path] = None) -> Optional[TemplateSet]:
    """The template set a project file's import points at. With `act_dir` (a fetched .act/, to preview an
    update) the template default is read from there; a project override under docs/ai/local/ still wins."""
    rel = strip_template_prefix(project_set.path)
    if act_dir is not None and root is not None:
        local = root / "docs" / "ai" / "local" / rel
        if actlib.override_possible(rel) and local.is_file():
            return parse_template_set(local, "local")
        fetched = act_dir / rel
        return parse_template_set(fetched, "template") if fetched.is_file() else None
    resolved = actlib.resolve(rel)
    if resolved is None:
        return None
    path, origin = resolved
    return parse_template_set(path, origin)


# ---------------------------------------------------------------------------
# Effective status of a group — the four symbols
# ---------------------------------------------------------------------------

def classify(group_id: str, project_group: Optional[ProjectGroup],
             override_by_id: dict[str, Override]) -> str:
    """Return one of "=", "~", "-" for a template group given the project's checkbox/replaces
    state. A group the project file never mentions counts as switched on ("=")."""
    if group_id in override_by_id:
        return "~"
    if project_group is None or project_group.enabled:
        return "="
    return "-"


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_effective(project: ProjectFile, area: Area) -> str:
    override_by_id = {o.id: o for o in project.overrides}
    out: list[str] = []
    for pset in project.sets:
        if area.name == "coding" and not pset.enabled:
            continue
        template = resolve_template_set(pset)
        if template is None:
            continue
        for gid, tgroup in template.groups.items():
            symbol = classify(gid, pset.groups.get(gid), override_by_id)
            if symbol == "-":
                continue
            if symbol == "~":
                out.append(f"## `{gid}` (overridden)\n\n{override_by_id[gid].text}")
            else:
                out.append(tgroup.body)
    for own in project.own_rules:
        heading = f"## `{own.id}`" if own.id else "## Own rule"
        out.append(f"{heading}\n\n{own.text}")
    return "\n\n".join(out) + ("\n" if out else "")


def _first_sentence(text: str) -> str:
    """Up to the first '.', '!' or '?' followed by white space or the end that is not inside a code span (backticks);
    the whole text when there is none."""
    in_code = False
    for index, char in enumerate(text):
        if char == "`":
            in_code = not in_code
        elif not in_code and char in ".!?" and (index + 1 == len(text) or text[index + 1].isspace()):
            return text[:index + 1]
    return text


def _own_list_line(own: OwnRule) -> str:
    """The --list line of an own rule: `[+] <id> — <first sentence>`, or `[+] <first sentence>` without an id; the
    whole line is cut at about LIST_LINE_WIDTH characters with an ellipsis."""
    text = _one_line(own.text.split("\n", 1)[0])  # a nested list below the rule is no part of its first sentence
    sentence = _first_sentence(text)
    line = f"[+] {own.id} — {sentence}" if own.id else f"[+] {sentence}"
    return line if len(line) <= LIST_LINE_WIDTH else line[:LIST_LINE_WIDTH - 1].rstrip() + "…"


def cmd_list(project: ProjectFile, area: Area, root: Optional[Path] = None) -> str:
    override_by_id = {o.id: o for o in project.overrides}
    lines: list[str] = []
    for pset in project.sets:
        template = resolve_template_set(pset)
        set_label = strip_template_prefix(pset.path).rsplit("/", 1)[-1].removesuffix(".md")
        if area.name == "coding" and not pset.enabled:
            summary = f" — {template.summary}" if template and template.summary else ""
            lines.append(f"[-] {set_label}{summary}")
            continue
        summary = f" — {template.summary}" if template and template.summary else ""
        if area.name == "coding" and root is not None and template is not None \
                and coding_set_mode(root, pset.path, pset.mode)[0] == "copy":
            summary += f" (copy: {CLAUDE_RULES_DIR}/{COPY_PREFIX}{set_label}.md, loads on a matching file)"
        lines.append(f"[=] {set_label}{summary}")
        if template is None:
            lines.append(f"    (use: target not found — {pset.path})")
            continue
        for gid, tgroup in template.groups.items():
            symbol = classify(gid, pset.groups.get(gid), override_by_id)
            gsummary = f" — {tgroup.summary}" if symbol == "=" and tgroup.summary else ""
            if symbol == "-":
                reason = pset.groups.get(gid)
                gsummary = f" — {reason.reason}" if reason and reason.reason else ""
            if symbol == "~":
                gsummary = f" — {_one_line(override_by_id[gid].text)}"
            lines.append(f"    [{symbol}] {gid}{gsummary}")
    for own in project.own_rules:
        lines.append(_own_list_line(own))
    return "\n".join(lines) + ("\n" if lines else "")


def cmd_id(project: ProjectFile, area: Area, target: str, root: Path) -> Optional[str]:
    override_by_id = {o.id: o for o in project.overrides}
    project_rel = project.path.relative_to(root).as_posix()

    if target in override_by_id:
        override = override_by_id[target]
        out = f"[~] `{target}` — overridden ({project_rel}:{override.line})\n\n{override.text}"
        for pset in project.sets:
            template = resolve_template_set(pset)
            if template is None or target not in template.groups:
                continue
            tgroup = template.groups[target]
            rel = template.path.relative_to(root).as_posix()
            out += f"\n\nReplaced template text ({rel}:{tgroup.line}):\n\n{tgroup.body}"
            break
        return out

    for pset in project.sets:
        template = resolve_template_set(pset)
        if template is None or target not in template.groups:
            continue
        tgroup = template.groups[target]
        symbol = classify(target, pset.groups.get(target), override_by_id)
        rel = template.path.relative_to(root).as_posix()
        return f"[{symbol}] `{target}` — source: {rel}:{tgroup.line}\n\n{tgroup.body}"

    for own in project.own_rules:
        if own.id == target:
            return f"[+] `{target}` — source: {project_rel}:{own.line}\n\n{own.text}"

    return None


def cmd_validate(project: ProjectFile, area: Area, root: Path) -> list[str]:
    findings: list[str] = []
    rel = project.path.relative_to(root).as_posix()
    for line, message in project.findings:
        findings.append(f"{rel}:{line}: {message}")

    override_by_id = {o.id: o for o in project.overrides}
    known_ids: set[str] = set()
    offered = actlib.read_rules_offered(root) if area.name == "core" else None

    for pset in project.sets:
        if area.name == "coding" and not pset.enabled:
            continue
        try:
            template = resolve_template_set(pset)
        except (OSError, UnicodeDecodeError) as exc:
            # the file is there but is no readable UTF-8: name it, and do not call its groups unknown
            findings.append(f"{rel}:{pset.line}: use: target cannot be read: {pset.path} "
                            f"({exc.__class__.__name__}: {exc})")
            known_ids.update(pset.groups.keys())
            continue
        if template is None:
            findings.append(f"{rel}:{pset.line}: use: target not found: {pset.path}")
            continue
        known_ids.update(template.groups.keys())

        for gid, tgroup in template.groups.items():
            if gid not in pset.groups:
                if area.name == "core":
                    if gid in (offered or {}).get(normalize_set_path(pset.path), []):
                        continue  # offered before and taken out on purpose; it loads all the same
                    findings.append(
                        f"{rel}:{pset.line}: group `{gid}` of {pset.path} is missing here "
                        f"(counts as switched on) — run {ADD_MISSING_COMMAND} to enter it"
                    )
                    continue
                findings.append(
                    f"{rel}:{pset.line}: group `{gid}` of {pset.path} is missing here "
                    "(counts as switched on)"
                )
        for gid in pset.groups:
            if gid not in template.groups:
                findings.append(
                    f"{rel}:{pset.groups[gid].line}: `{gid}` is not a group of {pset.path}"
                    + (" (orphan: the rule was removed or renamed in the template; the line stays until "
                       "you delete it)" if area.name == "core" else "")
                )

    if area.name == "core" and offered is not None:
        named = {_core_key(pset.path) for pset in project.sets}
        for rule_file in core_rule_files(root):
            if (strip_template_prefix(rule_file) not in named and rule_file not in offered
                    and _layer_imported(project, rule_file.split("/")[2])):
                findings.append(
                    f"{rel}:1: rule file {rule_file} is new in the template and not imported here, so its "
                    f"rules never load — run {ADD_MISSING_COMMAND} to enter it")

    from_packages = package_rule_ids(root, area.name)
    for override in project.overrides:
        if (override.id not in known_ids and override.id not in from_packages
                and not package_rule_unloaded(root, area.name, override.id)):
            findings.append(
                f"{rel}:{override.line}: `{override.id}` is not part of any included rule set"
            )

    return findings


# ---------------------------------------------------------------------------
# Coding sets as imports — a checked set is an "@" import, so Claude Code loads it; an
# unchecked one stays a bare path, which Claude Code never follows
# ---------------------------------------------------------------------------

def coding_set_line(line: str, root: Optional[Path] = None, tools: Optional[list[str]] = None,
                    blocked: frozenset[str] = frozenset()) -> str:
    """One "- [x] use: <path>" line of docs/project/coding_rules.md in its canonical form: the
    path as an import when the box is checked, bare when not. Anything after the path, the
    indentation and the checkbox itself are kept; a line that is no set line comes back as is.
    With `root`, a checked set is imported from the file that backs it (import_path), unless it is
    in copy mode (coding_set_mode): then its path stays bare, because Claude Code imports whatever
    follows an "@" whole, and the set is loaded from its path-bound copy instead. `tools` and `blocked` go to
    coding_set_mode."""
    checkbox = RE_CHECKBOX.match(line)
    if not checkbox or checkbox.group("indent"):
        return line
    use = RE_USE.match(checkbox.group("rest"))
    if not use:
        return line
    set_path = normalize_set_path(use.group("path"))
    checked = checkbox.group("mark") in ("x", "X")
    if checked and root is not None and coding_set_mode(root, set_path, (use.group("mode") or "").lower(),
                                                        tools=tools, blocked=blocked)[0] == "copy":
        checked = False
    wanted = import_path(set_path, AREAS["coding"].project_file, root) if checked else set_path
    start, end = checkbox.start("rest") + use.start("path"), checkbox.start("rest") + use.end("path")
    return line[:start] + wanted + line[end:]


def _read_text_eol(path: Path) -> tuple[str, str]:
    """(text with LF line ends, the file's own line ending): "\r\n" when most of its line ends are
    CRLF, else "\n". Read from the bytes, so the ending survives an edit written back with it."""
    raw = path.read_bytes().decode("utf-8")
    crlf = raw.count("\r\n")
    eol = "\r\n" if crlf and crlf >= raw.count("\n") - crlf else "\n"
    return raw.replace("\r\n", "\n"), eol


def _write_text_eol(path: Path, text: str, eol: str) -> None:
    """Write `text` (LF line ends) to `path` with the line ending `eol`."""
    with open(path, "w", encoding="utf-8", newline=eol) as handle:
        handle.write(text)


def sync_coding_imports(root: Path, write: bool = True, tools: Optional[list[str]] = None,
                        blocked: frozenset[str] = frozenset()) -> int:
    """Bring every set line of docs/project/coding_rules.md into its canonical form
    (coding_set_line), so the checkboxes decide what Claude Code loads. Returns how many lines
    differ (and were rewritten, with write=True); 0 if the file is missing. `tools` and `blocked` go to
    coding_set_mode."""
    path = root / AREAS["coding"].project_file
    if not path.is_file():
        return 0
    text, eol = _read_text_eol(path)
    lines = text.splitlines()
    fixed = [coding_set_line(line, root, tools, blocked) for line in lines]
    changed = sum(1 for old, new in zip(lines, fixed) if old != new)
    if changed and write:
        _write_text_eol(path, "\n".join(fixed) + ("\n" if text.endswith("\n") else ""), eol)
    return changed


# ---------------------------------------------------------------------------
# Coding sets as path-bound copies. A large set whose header has a `paths:` field is not imported whole at every
# start: it is written as .claude/rules/act-<set>.md (Claude Code) and, with `copilot` in `tools`,
# .github/instructions/act-<set>.instructions.md (Copilot), which load only when a file matching the patterns is
# read. The copy is generated (the set text without the groups the project switched off), recorded in the lock's
# `generated` map like .github/hooks/act.json, versioned, and never overwritten or removed once changed by hand.
# ---------------------------------------------------------------------------

COPY_MIN_CHARS = 2000   # a set with `paths:` is a copy by default from this size on (as loaded, characters)
CLAUDE_RULES_DIR = ".claude/rules"
COPILOT_INSTRUCTIONS_DIR = ".github/instructions"
COPY_PREFIX = "act-"
COPILOT_INSTRUCTIONS_SUFFIX = ".instructions.md"
SYNC_COPIES_COMMAND = "python .act/scripts/rules.py --sync-copies"


def _backing_set(root: Path, set_path: str, act_dir: Optional[Path] = None) -> Optional[TemplateSet]:
    """The set file a set path stands for, read as it is loaded: the project's own file under docs/ai/local/ wins
    over the template's (`act_dir`: that fetched .act/ instead of root/.act, to preview an update). None when no
    file is there or it cannot be read."""
    rel = strip_template_prefix(normalize_set_path(set_path))
    for base, origin in ((root / "docs" / "ai" / "local", "local"), (act_dir or root / ".act", "template")):
        if (base / rel).is_file():
            try:
                return parse_template_set(base / rel, origin)
            except (OSError, UnicodeDecodeError):
                return None
    return None


COPY_TOOLS = frozenset({"claude-code", "copilot"})   # the tools that load path-bound rules files


def copy_tools_note(root: Path, tools: Optional[list[str]] = None) -> str:
    """"" when every tool in `tools` (default: the `tools` row of docs/ai/config.md) loads path-bound rules files
    (COPY_TOOLS), so a coding set may be a copy; else why not: another tool only follows an `@` import, and a
    `tools` row that cannot be read or is empty says nothing about the tools at all."""
    if tools is None:
        tools = actlib.read_config(root).get("tools", "").split(",")
    names = sorted({actlib.normalize_tool(tool) for tool in tools if tool.strip()})
    if not names:
        return "`tools` in docs/ai/config.md cannot be read or names no tool"
    other = [name for name in names if name not in COPY_TOOLS]
    if other:
        return f"`tools` in docs/ai/config.md names {', '.join(other)}, which loads only `@` imports"
    return ""


def _is_link(path: Path) -> bool:
    """Whether `path` is a symbolic link or a Windows junction (itself, not what it points to)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _copy_target(root: Path, rel: str) -> tuple[Optional[Path], str]:
    """(path, "") of the copy file `rel` when it is safe to write or remove it: a path this generator writes
    (is_copy_path), no link or junction in its folders or at the file itself, its resolved parent the copy folder
    of `root`, and no folder in its place. Else (None, why)."""
    if not is_copy_path(rel):
        return None, "not a path the generator writes"
    folder = rel.rsplit("/", 1)[0]
    walk = root
    for part in folder.split("/"):
        walk = walk / part
        if _is_link(walk):
            return None, f"{walk.relative_to(root).as_posix()} is a symbolic link or junction"
    path = root / rel
    if _is_link(path):
        return None, f"{rel} is a symbolic link"
    if path.resolve().parent != (root / folder).resolve():
        return None, "it does not resolve into the copy folder"
    if path.exists() and not path.is_file():
        return None, f"{rel} is a folder, not a file"
    return path, ""


def claude_copy_rel(set_path: str) -> str:
    """The root-relative path of the Claude Code copy of a set."""
    return f"{CLAUDE_RULES_DIR}/{COPY_PREFIX}{Path(strip_template_prefix(normalize_set_path(set_path))).stem}.md"


def _copy_obstacle(root: Path, set_path: str, blocked: frozenset[str] = frozenset()) -> str:
    """Why the Claude Code copy of a set cannot be written ("" when it can): the place is unsafe or a folder, a
    file of that name has no lock entry (it is the project's own, never a generated copy), or a write of it failed
    just now (`blocked`)."""
    rel = claude_copy_rel(set_path)
    if rel in blocked:
        return f"writing {rel} failed"
    path, why = _copy_target(root, rel)
    if path is None:
        return f"{rel} is not safe to write: {why}"
    if path.exists() and not actlib.read_generated(root).get(rel):
        return f"the name {rel} is taken by a file of the project's own (it has no lock entry)"
    return ""


def coding_set_mode(root: Path, set_path: str, switch: Optional[str] = None,
                    act_dir: Optional[Path] = None, tools: Optional[list[str]] = None,
                    blocked: frozenset[str] = frozenset()) -> tuple[str, str]:
    """("import" | "copy", note) for a checked set. `switch` is the "(import)" / "(copy)" after the path in
    coding_rules.md. Without one: a copy when the set (as loaded) has a `paths:` header field and
    COPY_MIN_CHARS characters or more, else an import. "(copy)" on a set without `paths:` stays an import and
    the note says why; a set whose file is not there stays an import (the missing file is reported elsewhere).
    A set is a copy only when every tool in `tools` loads path-bound files (copy_tools_note): with any other tool,
    or `tools` unreadable, it stays an import ("(copy)" gets a note). It also stays an import, with a note, while its
    Claude Code copy cannot be written (_copy_obstacle): the project's own file of that name, an unsafe place."""
    template = _backing_set(root, set_path, act_dir)
    has_paths = template is not None and bool(template.paths)
    if switch == "import" or template is None:
        return "import", ""
    name = normalize_set_path(set_path)
    if switch == "copy" and not has_paths:
        return "import", (f"(copy) on {name} is ignored: the set has no `paths:` header "
                          "field, so it stays an import")
    if not has_paths or (switch != "copy" and template.chars < COPY_MIN_CHARS):
        return "import", ""
    why = copy_tools_note(root, tools)
    if why:
        return "import", (f"(copy) on {name} is ignored: {why}, so it stays an import" if switch == "copy" else "")
    why = _copy_obstacle(root, set_path, blocked)
    if why:
        return "import", f"{name} stays an import, no copy is written: {why}"
    return "copy", ""


def coding_mode_notes(root: Path) -> list[str]:
    """One "<file>:<line>: <why>" per checked set that stays an import although it would be a copy, or whose
    "(copy)" switch is ignored (coding_set_mode)."""
    path = root / AREAS["coding"].project_file
    if not path.is_file():
        return []
    try:
        project = parse_project_file(path, AREAS["coding"])
    except (OSError, UnicodeDecodeError):
        return []
    notes = []
    for pset in project.sets:
        if pset.enabled:
            note = coding_set_mode(root, pset.path, pset.mode)[1]
            if note:
                notes.append(f"{AREAS['coding'].project_file}:{pset.line}: {note}")
    return notes


@dataclass
class CopyFile:
    rel: str          # root-relative path of the generated file
    text: str         # its text (LF line ends)
    set_name: str     # "python" for .act/coding/python.md
    tool: str         # "claude-code" or "copilot"


@dataclass
class CopySync:
    written: list[str] = field(default_factory=list)   # created or renewed (with write=False: would be)
    removed: list[str] = field(default_factory=list)   # taken away: no longer wanted and still as generated
    kept: list[str] = field(default_factory=list)      # "<path>: <why>" a file left as it is (kept_kinds: why)
    kept_kinds: dict[str, str] = field(default_factory=dict)
    # path -> "changed" (a wanted copy edited by hand), "obsolete" (edited by hand, no longer called for), "taken"
    # (the project's own file, no lock entry) or "unsafe" (link, junction, folder or a path that leaves the folder)
    failed: list[str] = field(default_factory=list)    # copies whose write failed
    hashes: dict[str, str] = field(default_factory=dict)  # recorded hash of every copy file there is after the sync
    problem: str = ""

    @property
    def changed(self) -> bool:
        return bool(self.written or self.removed)


def is_copy_path(rel: str) -> bool:
    """Whether a root-relative path is one this generator writes (the `act-` prefix keeps the project's own
    rule files in the same folders apart). A backslash, a colon, `..` or an absolute form is never one: a lock
    entry written like that must not lead out of the copy folders."""
    if "\\" in rel or ":" in rel or ".." in rel or rel.startswith("/"):
        return False
    return (rel.startswith(f"{CLAUDE_RULES_DIR}/{COPY_PREFIX}") and rel.endswith(".md")
            and "/" not in rel[len(CLAUDE_RULES_DIR) + 1:]) or \
           (rel.startswith(f"{COPILOT_INSTRUCTIONS_DIR}/{COPY_PREFIX}") and rel.endswith(COPILOT_INSTRUCTIONS_SUFFIX)
            and "/" not in rel[len(COPILOT_INSTRUCTIONS_DIR) + 1:])


def is_generated_copy(rel: str, text: str) -> bool:
    """Whether a rules file is one of the copies this generator wrote: its path is one it writes (is_copy_path) and
    it carries the "generated from" line after the front matter (a file of the project's own that happens to start
    with `act-` has none)."""
    return is_copy_path(rel) and "<!-- generated from " in text[:2000]


def _copy_body(template: TemplateSet, project_set: ProjectSet, override_by_id: dict[str, Override]) -> str:
    """The set file's text without the section of every group the project switched off; LF line ends, one
    final line break."""
    dropped = {gid for gid in template.groups
               if classify(gid, project_set.groups.get(gid), override_by_id) == "-"}
    kept: list[str] = []
    skipping = False
    for line in template.path.read_text(encoding="utf-8").split("\n"):
        heading = RE_HEADING.match(line)
        if heading:
            skipping = heading.group("id") in dropped
        if not skipping:
            kept.append(line)
    return "\n".join(kept).strip("\n") + "\n"


def _copy_text(tool: str, project_set: ProjectSet, name: str, patterns: list[str], body: str) -> str:
    set_path = normalize_set_path(project_set.path)
    rel = strip_template_prefix(set_path)
    own_file = f"{LOCAL_PREFIX}{rel}"
    own = "that file" if set_path.startswith(LOCAL_PREFIX) else own_file
    comment = (f"<!-- generated from {set_path} by .act/scripts/rules.py; changes go into "
               f"{AREAS['coding'].project_file} (switch groups) or {own} (own text); a copy edited by hand is "
               "kept as it is and act-doctor reports it -->")
    if tool == "copilot":
        head = '---\napplyTo: "' + ",".join(patterns) + '"\n---\n'
    else:
        head = "---\npaths:\n" + "".join(f'  - "{pattern}"\n' for pattern in patterns) + "---\n"
    return head + comment + "\n" + body


def coding_copy_files(root: Path, act_dir: Optional[Path] = None,
                      tools: Optional[list[str]] = None) -> Optional[list[CopyFile]]:
    """Every copy file the project's coding rules call for: per checked set in copy mode its Claude Code file, and
    with `copilot` in `tools` (default: the `tools` row of docs/ai/config.md) its Copilot file. No set is a copy
    unless every tool in `tools` loads path-bound files (copy_tools_note). None when
    coding_rules.md is missing or cannot be read (nothing is then known, so nothing may be removed)."""
    path = root / AREAS["coding"].project_file
    if not path.is_file():
        return None
    try:
        project = parse_project_file(path, AREAS["coding"])
    except (OSError, UnicodeDecodeError):
        return None
    if tools is None:
        tools = [t for t in actlib.read_config(root).get("tools", "").split(",") if t.strip()]
    copilot = "copilot" in {actlib.normalize_tool(tool) for tool in tools}
    override_by_id = {o.id: o for o in project.overrides}
    files: list[CopyFile] = []
    for pset in project.sets:
        if not pset.enabled:
            continue
        template = _backing_set(root, pset.path, act_dir)
        if template is None or coding_set_mode(root, pset.path, pset.mode, act_dir, tools)[0] != "copy":
            continue
        name = Path(strip_template_prefix(pset.path)).stem
        body = _copy_body(template, pset, override_by_id)
        files.append(CopyFile(f"{CLAUDE_RULES_DIR}/{COPY_PREFIX}{name}.md",
                              _copy_text("claude-code", pset, name, template.paths, body), name, "claude-code"))
        if copilot:
            files.append(CopyFile(f"{COPILOT_INSTRUCTIONS_DIR}/{COPY_PREFIX}{name}{COPILOT_INSTRUCTIONS_SUFFIX}",
                                  _copy_text("copilot", pset, name, template.paths, body), name, "copilot"))
    return files


def coding_copy_state(root: Path, copy: CopyFile) -> str:
    """"missing", "current", "stale" or "changed" (actlib.generated_file_state) for one wanted copy; "foreign" when
    a file of that name is there but the lock has no entry for it (the project's own, never a generated copy), and
    "unsafe" when the place is a link, junction or folder (_copy_target)."""
    if _copy_target(root, copy.rel)[0] is None:
        return "unsafe"
    state = actlib.generated_file_state(root, copy.rel, copy.text)
    if state == "changed" and not actlib.read_generated(root).get(copy.rel):
        return "foreign"
    return state


def sync_coding_copies(root: Path, write: bool = True, act_dir: Optional[Path] = None, record: bool = True,
                       tools: Optional[list[str]] = None) -> CopySync:
    """Bring the copy files in line with coding_rules.md (coding_copy_files): a missing one is written, an
    untouched earlier generation (it equals what the lock recorded) is renewed, a current one is left alone (so a
    second run changes nothing), one changed by hand is never overwritten or removed (named in `kept`), and neither
    is a file of that name the lock has no entry for (the project's own). A copy the project no longer calls for
    (set off, switched to import, group lines changed the other way, copilot left `tools`, a tool that loads no
    path-bound files came into `tools`) is removed when it is still as generated, with its record. Nothing is
    written or removed where the place is a link, junction or folder, or the path leaves the copy folder. A Claude
    Code copy that cannot be written puts its set line back to an import. With record=False the lock is not written
    (init writes the map itself later; `hashes` has what to record); with write=False nothing is written and the
    result says what would change. Nothing is touched when coding_rules.md cannot be read."""
    result = CopySync()
    wanted = coding_copy_files(root, act_dir, tools)
    if wanted is None:
        result.problem = f"{AREAS['coding'].project_file} cannot be read, so no coding-set copy was touched"
        return result
    recorded = actlib.read_generated(root)
    new_map = dict(recorded)
    by_rel = {copy.rel: copy for copy in wanted}
    for rel in sorted(set(by_rel) | {r for r in recorded if is_copy_path(r)}):
        path, why = _copy_target(root, rel)
        copy = by_rel.get(rel)
        if path is None:
            result.kept.append(f"{rel}: not written or removed ({why})")
            result.kept_kinds[rel] = "unsafe"
            continue
        if copy is not None:
            state = coding_copy_state(root, copy)
            if state == "foreign":
                result.kept.append(f"{rel}: the name is taken by a file of the project's own (no lock entry), "
                                   "no copy written there")
                result.kept_kinds[rel] = "taken"
            elif state == "changed":
                result.kept.append(f"{rel}: changed by hand, left as it is")
                result.kept_kinds[rel] = "changed"
            elif state == "current":
                new_map[rel] = actlib.generated_hash(path)
            else:
                if write:
                    try:
                        actlib.write_text_lf(path, copy.text)
                    except OSError as exc:
                        result.failed.append(rel)
                        result.kept.append(f"{rel}: not written ({exc.__class__.__name__})")
                        result.kept_kinds[rel] = "unsafe"
                        continue
                    new_map[rel] = actlib.generated_hash(path)
                else:
                    new_map[rel] = actlib.generated_hash_of(copy.text.encode("utf-8"))
                result.written.append(rel)
            continue
        if not path.is_file():
            new_map.pop(rel, None)
        elif actlib.generated_unchanged(path, recorded.get(rel, "")):
            result.removed.append(rel)
            if write:
                path.unlink()
            new_map.pop(rel, None)
        else:
            result.kept.append(f"{rel}: not called for any more, but changed by hand, left as it is")
            result.kept_kinds[rel] = "obsolete"
    result.hashes = {rel: value for rel, value in new_map.items() if is_copy_path(rel)}
    if write:
        for folder in ((CLAUDE_RULES_DIR, COPILOT_INSTRUCTIONS_DIR) if result.removed else ()):
            if _is_link(root / folder):
                continue
            try:
                (root / folder).rmdir()   # only an empty folder: ours once the last copy went
            except OSError:
                pass
        if record and new_map != recorded:
            actlib.write_generated(new_map, root)
        failed_claude = frozenset(rel for rel in result.failed if rel.startswith(f"{CLAUDE_RULES_DIR}/"))
        if failed_claude:   # the set line must not stay bare while its copy is not there
            sync_coding_imports(root, True, tools, failed_claude)
    return result


def _set_in(root: Path, act_dir: Path, project_set: ProjectSet) -> Optional[TemplateSet]:
    """The template set behind a project set, read from `act_dir` (a fetched .act/ that is not yet
    installed) instead of root/.act; a project's own file under docs/ai/local/ still wins, as in
    actlib.resolve."""
    rel = strip_template_prefix(project_set.path)
    for base, origin in ((root / "docs" / "ai" / "local", "local"), (act_dir, "template")):
        if (base / rel).is_file():
            return parse_template_set(base / rel, origin)
    return None


def add_new_coding_entries(root: Path, write: bool = True, act_dir: Optional[Path] = None) -> list[str]:
    """List in docs/project/coding_rules.md what the template's .act/coding/ has and the file does
    not: a rule set the file never mentions as "- [ ] use: .act/coding/<set>.md" (off, after the
    last set), and a group of a checked set that the file does not list as "  - [x] `ID`" (at the
    end of that set's groups). A group left unlisted counts as switched on anyway (classify), so
    this only makes the file show what applies; boxes, reasons and every other line stay as they
    are, and a second run finds nothing. Returns one message per addition (also with write=False,
    which only reports); empty if the file or .act/coding/ is missing or lists no set at all.
    With `act_dir`, what is new is read from that .act/ (the one an update has fetched, to preview
    it) instead of the installed one."""
    path = root / AREAS["coding"].project_file
    coding_dir = (act_dir or root / ".act") / "coding"
    if not path.is_file() or not coding_dir.is_dir():
        return []
    area = AREAS["coding"]
    project = parse_project_file(path, area)
    if not project.sets:
        return []
    listed = {strip_template_prefix(pset.path) for pset in project.sets}
    messages: list[str] = []
    inserts: list[tuple[int, list[str]]] = []  # (index to insert before, lines), file order
    # The set lines inside the methods block belong to the methods sync (`sync_method_imports`), which
    # removes any line there that the `methods` row does not name: a coding set must never be put into the
    # block, and the groups of a method are the sync's business.
    file_lines = _read_text_eol(path)[0].split("\n")
    block = _methods_block_span(file_lines)
    outside = [pset for pset in project.sets if block is None or not block[0] <= pset.line - 1 <= block[2]]

    for pset in outside:
        if not pset.enabled:
            continue
        template = _set_in(root, act_dir, pset) if act_dir else resolve_template_set(pset)
        if template is None:
            continue
        missing = [gid for gid in template.groups if gid not in pset.groups]
        if missing:
            last = max([pset.line, *(group.line for group in pset.groups.values())])
            inserts.append((last, [f"  - [x] `{gid}`" for gid in missing]))
            messages.append(f"{pset.path}: added group(s) {', '.join(missing)}")

    new_sets = [p.name for p in sorted(coding_dir.glob("*.md")) if f"coding/{p.name}" not in listed]
    if new_sets:
        if outside:
            last_block_end = max(
                max([pset.line, *(group.line for group in pset.groups.values())]) for pset in outside
            )
            tail: list[str] = []
        else:  # every set line is in the methods block: above its heading
            last_block_end = block[0] if block is not None else len(file_lines)
            tail = [""]
        inserts.append((last_block_end, [f"- [ ] use: .act/coding/{name}" for name in new_sets] + tail))
        messages.extend(f".act/coding/{name}: added as a rule set (off)" for name in new_sets)

    if inserts and write:
        text, eol = _read_text_eol(path)
        lines = text.splitlines()
        # bottom-up, so an insertion never shifts the index of one still to do; at the same index
        # the groups of the last set go in before the new sets' lines
        for index, new_lines in sorted(inserts, key=lambda item: (item[0], item[1][0].startswith("- ")), reverse=True):
            lines[index:index] = new_lines
        _write_text_eol(path, "\n".join(lines) + ("\n" if text.endswith("\n") else ""), eol)
    return messages


# ---------------------------------------------------------------------------
# Working methods (.act/methods/<name>.md, docs/ai/config.md § Scope `methods`) — optional rule sets in
# the grammar of the coding sets, switched on by one config row. The row is turned into a section of
# docs/project/coding_rules.md between the marks below, one checked "use:" set line with its groups per
# name, so the orchestrator and every worker load them the way they load a coding set (the file is
# imported from docs/ai/local/rules.md). The row decides: a set line in the block that the row does not name is
# removed, a named method gets its block; a group the project unchecked or gave a reason stays that way.
# ---------------------------------------------------------------------------

METHODS_DIR = "methods"
METHODS_MARK = "<!-- act:methods -->"
METHODS_END_MARK = "<!-- /act:methods -->"
SYNC_METHODS_COMMAND = "python .act/scripts/rules.py --sync-methods"
RE_METHOD_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_METHODS_NONE = ("", "none", "(not set)")


@dataclass
class MethodSync:
    added: list[str] = field(default_factory=list)      # names whose block was written
    removed: list[str] = field(default_factory=list)    # names whose block was taken out
    updated: list[str] = field(default_factory=list)    # names whose groups were brought up to date
    unknown: list[str] = field(default_factory=list)    # named in the row, no file behind them
    unreadable: list[str] = field(default_factory=list)  # "name (reason)": the file is there but cannot be read; its block stays
    invalid: list[str] = field(default_factory=list)    # entries of the row that are no method name
    problem: str = ""                                   # why nothing could be written although something is due

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed or self.updated)


def read_method_names(root: Path) -> tuple[list[str], list[str]]:
    """(names, invalid entries) of the `methods` row of docs/ai/config.md at `root`: a comma-separated
    list of method names, in the order written, each once; `none`, an empty value and no row mean no
    method. An entry that is no name (`[a-z0-9-]`) is returned in the second list, never as a name."""
    value = actlib.read_config(root).get("methods", "").strip().strip("`").strip()
    if value.lower() in _METHODS_NONE:
        return [], []
    names: list[str] = []
    invalid: list[str] = []
    for part in value.split(","):
        entry = part.strip().strip("`").strip()
        if not entry or entry.lower() == "none":
            continue
        if not RE_METHOD_NAME.match(entry.lower()):
            invalid.append(entry)
        elif entry.lower() not in names:
            names.append(entry.lower())
    return names, invalid


def method_file(root: Path, name: str, act_dir: Optional[Path] = None) -> Optional[tuple[Path, str]]:
    """(file, origin) of the method `name`: the project's own docs/ai/local/methods/<name>.md, else the
    template's .act/methods/<name>.md (`act_dir`: that .act/ instead of the installed one, to preview
    an update); None if neither exists."""
    for base, origin in ((root / LOCAL_PREFIX, "local"), (act_dir or root / ".act", "template")):
        path = base / METHODS_DIR / f"{name}.md"
        if path.is_file():
            return path, origin
    return None


def available_methods(root: Path) -> list[str]:
    """Names of every method a project can name: the template's and the project's own (not README.md)."""
    names: set[str] = set()
    for base in (root / ".act", root / LOCAL_PREFIX):
        folder = base / METHODS_DIR
        if folder.is_dir():
            names.update(p.stem for p in folder.glob("*.md") if p.stem.lower() != "readme")
    return sorted(names)


def _methods_block_span(lines: list[str]) -> Optional[tuple[int, int, int]]:
    """(heading index, first line after the start mark, index of the end mark or of the line that ends the
    block) of the methods section in `lines`, or None. The heading is the "## " line directly above the
    start mark (the mark's own index when there is none); without an end mark the block runs to the next
    "## " heading (or the end of the file)."""
    for index, line in enumerate(lines):
        if line.strip() != METHODS_MARK:
            continue
        heading = index - 1 if index > 0 and lines[index - 1].startswith("## ") else index
        end = index + 1
        while end < len(lines) and lines[end].strip() != METHODS_END_MARK:
            if lines[end].startswith("## "):
                break
            end += 1
        return heading, index + 1, end
    return None


def _methods_insert_index(lines: list[str]) -> int:
    """Where a new methods section goes into docs/project/coding_rules.md: above the overrides section,
    else above the own rules, else at the end."""
    for mark in ("<!-- act:overrides -->", "<!-- act:own-rules -->"):
        for index, line in enumerate(lines):
            if line.strip() == mark:
                return index - 1 if index > 0 and lines[index - 1].startswith("## ") else index
    for index, line in enumerate(lines):
        if re.match(r"^##\s+(?:overrides|überschreibungen|own rules|eigene regeln)\b", line, re.IGNORECASE):
            return index
    return len(lines)


def _is_method_path(raw: str) -> bool:
    return Path(normalize_set_path(raw)).parent.name == METHODS_DIR


def _foreign_block_lines(lines: list[str]) -> list[str]:
    """The set lines (with their group lines) inside the methods block that are no method: a `use:` line
    whose file is not under methods/. The sync never deletes them; it moves them out above the section."""
    span = _methods_block_span(lines)
    kept: list[str] = []
    if span is None:
        return kept
    foreign = False
    for line in lines[span[1]:span[2]]:
        checkbox = RE_CHECKBOX.match(line)
        if not checkbox:
            continue
        if checkbox.group("indent") == "":
            use = RE_USE.match(checkbox.group("rest"))
            foreign = bool(use) and not _is_method_path(use.group("path"))
        if foreign:
            kept.append(line)
    return kept


def _read_method_block(lines: list[str]) -> dict[str, dict[str, str]]:
    """name -> {group id -> its line} for the method set lines inside the methods block of `lines`
    (`use:` lines under methods/ only), in file order."""
    span = _methods_block_span(lines)
    found: dict[str, dict[str, str]] = {}
    if span is None:
        return found
    current: Optional[dict[str, str]] = None
    for line in lines[span[1]:span[2]]:
        checkbox = RE_CHECKBOX.match(line)
        if not checkbox:
            continue
        if checkbox.group("indent") == "":
            use = RE_USE.match(checkbox.group("rest"))
            if use and _is_method_path(use.group("path")):
                current = found.setdefault(Path(normalize_set_path(use.group("path"))).stem, {})
            else:
                current = None
        elif current is not None:
            group = RE_GROUP_ID.match(checkbox.group("rest"))
            if group:
                current[group.group("id")] = line
    return found


def sync_method_imports(root: Path, write: bool = True, act_dir: Optional[Path] = None) -> MethodSync:
    """Bring the methods section of docs/project/coding_rules.md in line with the `methods` row of
    docs/ai/config.md (read_method_names): a named method with a file gets a checked set line with a
    checked line per group, a set line the row no longer names is taken out, and the section goes when
    no method is left. What the project did to a group line (unchecked, a reason) is kept; a group the file
    gained is added checked, one it lost is dropped. A name without a file is returned in `unknown` and
    not written; one whose file cannot be read is returned in `unreadable` and its section is kept as
    it is. A coding set line found inside the section is moved out above it. With write=False nothing is written, the result says what would change; a second run
    finds nothing. An absent coding_rules.md changes nothing (`problem` says so when a method is due).
    With `act_dir` the method files are read from that .act/ (the one an update has fetched)."""
    names, invalid = read_method_names(root)
    result = MethodSync(invalid=invalid)
    wanted: list[tuple[str, TemplateSet]] = []
    unreadable_names: set[str] = set()
    for name in names:
        found = method_file(root, name, act_dir)
        if found is None:
            result.unknown.append(name)
            continue
        try:
            wanted.append((name, parse_template_set(found[0], found[1])))
        except (OSError, UnicodeDecodeError) as exc:
            result.unreadable.append(f"{name} ({exc.__class__.__name__}: {exc})")
            unreadable_names.add(name)
    path = root / AREAS["coding"].project_file
    if not path.is_file():
        if wanted:
            result.problem = f"{AREAS['coding'].project_file} not found, so the methods cannot be entered"
        return result
    text, eol = _read_text_eol(path)
    lines = text.split("\n")
    before = _read_method_block(lines)
    new_block: list[str] = []
    templates = dict(wanted)
    for name in names:
        old_groups = before.get(name, {})
        if name in unreadable_names:
            # the file cannot be parsed now: the block (with the project's unchecked groups and reasons)
            # stays exactly as it is, and the problem is reported
            if name in before:
                new_block.append(coding_set_line(f"- [x] use: .act/{METHODS_DIR}/{name}.md", root))
                new_block.extend(old_groups.values())
            continue
        if name not in templates:
            continue
        template = templates[name]
        new_block.append(coding_set_line(f"- [x] use: .act/{METHODS_DIR}/{name}.md", root))
        new_block.extend(old_groups.get(gid, f"  - [x] `{gid}`") for gid in template.groups)
        if name not in before:
            result.added.append(name)
        elif list(old_groups) != list(template.groups):
            result.updated.append(name)
    result.removed = [name for name in before if name not in templates and name not in unreadable_names]
    span = _methods_block_span(lines)
    if span is None:
        if not wanted:
            return result
        title = actlib.localized(actlib.docs_language(root), "Working methods", "Arbeitsmuster")
        section = ["## " + title, METHODS_MARK,
                   "<!-- Switched on by `methods` in docs/ai/config.md § Scope; written by "
                   f"`{SYNC_METHODS_COMMAND}`, the session start and `init`/`update`. -->",
                   *new_block, METHODS_END_MARK, ""]
        index = _methods_insert_index(lines)
        fixed = lines[:index] + section + lines[index:]
    else:
        heading, start, end = span
        # a coding set line that ended up inside the block is moved out above it, never deleted
        foreign = _foreign_block_lines(lines)
        above = heading
        while foreign and above > 0 and not lines[above - 1].strip():
            above -= 1
        head = lines[:above] + foreign + lines[above:heading]
        old_body = lines[start:end]
        # keep the explanatory comment line (the first comment inside the block), if any
        kept = [line for line in old_body[:1] if line.strip().startswith("<!--")]
        has_end = end < len(lines) and lines[end].strip() == METHODS_END_MARK
        if not new_block:
            stop = end + 1 if has_end else end
            while stop < len(lines) and not lines[stop].strip() and stop > end:
                stop += 1
            fixed = head + lines[stop:]
        else:
            tail = [] if has_end else [METHODS_END_MARK, ""]
            fixed = head + lines[heading:start] + kept + new_block + tail + lines[end:]
    if fixed == lines:
        return MethodSync(unknown=result.unknown, unreadable=result.unreadable, invalid=result.invalid)
    if write:
        _write_text_eol(path, "\n".join(fixed), eol)
    return result


def method_findings(root: Path) -> list[tuple[str, str]]:
    """(path, message) per problem with the working methods: an entry of the `methods` row that is no
    name, a name without a file (with the names that exist), and a methods section in
    docs/project/coding_rules.md that does not match the row (with the command that fixes it). Empty
    for a project that uses no method and has no section."""
    config_rel = "docs/ai/config.md"
    coding_rel = AREAS["coding"].project_file
    out: list[tuple[str, str]] = []
    try:
        result = sync_method_imports(root, write=False)
    except (OSError, UnicodeDecodeError) as exc:
        return [(coding_rel, f"methods not checked ({exc.__class__.__name__}: {exc})")]
    for entry in result.invalid:
        out.append((config_rel, f"`methods` entry {entry!r} is no method name (lower-case letters, digits, "
                                "'-'); use a comma-separated list or `none`"))
    known = ", ".join(available_methods(root)) or "none"
    for name in result.unknown:
        out.append((config_rel, f"`methods` names {name!r}, but there is no {METHODS_DIR}/{name}.md under "
                                f".act/ or docs/ai/local/ — known methods: {known}"))
    for entry in result.unreadable:
        out.append((config_rel, f"the method file of `methods` entry {entry} cannot be read; its section in "
                                f"{coding_rel} is left as it is"))
    if result.problem:
        out.append((coding_rel, result.problem))
    elif result.changed:
        parts = ([f"missing: {', '.join(result.added)}"] if result.added else []) \
            + ([f"not named in `methods`: {', '.join(result.removed)}"] if result.removed else []) \
            + ([f"groups out of date: {', '.join(result.updated)}"] if result.updated else [])
        out.append((coding_rel, f"the methods section does not match `methods` in {config_rel} "
                                f"({'; '.join(parts)}) — run {SYNC_METHODS_COMMAND}"))
    return out


def _rule_files_holding(root: Path, gid: str, act_dir: Optional[Path] = None) -> list[str]:
    """Root-relative paths of the rule files that hold a rule with this ID: the shared and
    orchestrator files under .act/rules/ and docs/ai/local/rules/ (never topics/, whose detail
    pages repeat rule headings). With `act_dir` the template files are read from that fetched .act/,
    named as if installed."""
    found: list[str] = []
    for top, anchor, prefix in ((act_dir / "rules" if act_dir is not None else root / ".act" / "rules",
                                 act_dir if act_dir is not None else root, ".act/" if act_dir is not None else ""),
                                (root / LOCAL_PREFIX / "rules", root, "")):
        for base in (top / "shared", top / "orchestrator"):
            if base.is_dir():
                found.extend(_holding_in(anchor, base, gid, prefix))
    return found


def _holding_in(root: Path, base: Path, gid: str, prefix: str = "") -> list[str]:
    found: list[str] = []
    for path in sorted(base.glob("*.md")):
        try:
            template = parse_template_set(path, "template")
        except (OSError, UnicodeDecodeError):
            continue
        if gid in template.groups:
            found.append(prefix + path.relative_to(root).as_posix())
    return found


def _line_block(lines: list[str], index: int) -> list[int]:
    """Indexes of the rule line `index` plus the indented continuation lines under it (a reason the
    owner wrapped), so a move or a drop takes the whole entry."""
    indent = len(lines[index]) - len(lines[index].lstrip())
    block = [index]
    for follow in range(index + 1, len(lines)):
        line = lines[follow]
        stripped = line.strip()
        if (not stripped or len(line) - len(line.lstrip()) <= indent
                or stripped.startswith(("- ", "* ", "+ ", "@", "#", "<!--", "```", "~~~"))):
            break
        block.append(follow)
    return block


# A message that only reports (nothing in the file changes): the callers tell it from a move by these.
REPORT_ONLY_MARKERS = ("the rule does not load", "has no effect")


def move_core_entries(root: Path, write: bool = True, act_dir: Optional[Path] = None) -> list[str]:
    """Follow a rule that the template moved from one rule file to another in docs/ai/local/rules.md. The
    file lists each rule as a checkbox line under the import of the file that holds it; after a
    move the line still sits under the old file, which the per-file checks (--list, --effective,
    --validate) read as "not a group of ..." and as the rule switched on again. For every line
    listed under a file that no longer holds its ID: if exactly one other imported file holds it,
    the line moves there verbatim (box and reason kept), after the last listed rule that precedes
    it in that file, else first. A rule that now lives in a file this file does not import stays
    where it is and is reported (it does not load); so is a rule that moved into a file the project
    shadows with its own copy under docs/ai/local/ that lacks the rule, and an ID listed twice in
    one block (only the last line counts). An ID that no rule file holds, one that is
    listed under the right file already, and an ambiguous one are left alone. Returns one message
    per moved or reported ID (also with write=False, which only reports); a second run finds
    nothing to move. With `act_dir` the moves are judged against the rule files of that fetched .act/
    (to preview an update) instead of the installed ones."""
    area = AREAS["core"]
    path = root / area.project_file
    if not path.is_file():
        return []
    project = parse_project_file(path, area)
    templates = [resolve_template_set(pset, root, act_dir) for pset in project.sets]
    messages: list[str] = []
    text, eol = _read_text_eol(path)
    lines = text.splitlines()
    removed: set[int] = set()
    # anchor line index -> [(position in the target file, line)], written right after that line
    inserts: dict[int, list[tuple[int, str]]] = {}
    # per target block: (position in its file, anchor line index) of every line listed or moved there
    placed: dict[int, list[tuple[int, int]]] = {}
    moves: list[tuple[int, int, int, str, int]] = []  # (target, position, source, id, line index)
    stale = 0

    for pset in project.sets:
        for gid, numbers in pset.duplicates.items():
            shown = ", ".join(str(n) for n in numbers)
            messages.append(f"{gid}: listed {len(numbers)} times under {pset.path} (lines {shown}) — only the "
                            "last line counts, every line before it has no effect")

    for si, (pset, template) in enumerate(zip(project.sets, templates)):
        if template is None:
            continue
        for gid, group in pset.groups.items():
            if gid in template.groups:
                continue
            holders = [ti for ti, other in enumerate(templates)
                       if ti != si and other is not None and gid in other.groups]
            holders = [ti for ti in holders if gid not in project.sets[ti].groups]
            if len(holders) == 1:
                ti = holders[0]
                moves.append((ti, list(templates[ti].groups).index(gid), si, gid, group.line - 1))
            elif not holders and any(gid in project.sets[ti].groups for ti, other in enumerate(templates)
                                     if other is not None and gid in other.groups):
                # listed under the file that holds it now and still under this one. The stale line goes
                # only when it says nothing the line under the new file does not: same box, no reason,
                # nothing wrapped below it. Otherwise the owner's words stay and the case is reported.
                current = next(project.sets[ti] for ti, other in enumerate(templates)
                               if other is not None and gid in other.groups and gid in project.sets[ti].groups)
                block = _line_block(lines, group.line - 1)
                if group.enabled == current.groups[gid].enabled and not group.reason and len(block) == 1:
                    removed.update(block)
                    stale += 1
                    messages.append(f"{gid}: listed under {pset.path} and under the file that holds it now, "
                                    "the line under the old file was dropped")
                else:
                    old_mark = "checked" if group.enabled else "unchecked"
                    new_mark = "checked" if current.groups[gid].enabled else "unchecked"
                    messages.append(f"{gid}: listed under {pset.path} ({old_mark}) and under {current.path} "
                                    f"({new_mark}), which holds it now — the line under the old file has no "
                                    f"effect")
            elif not holders:
                imported = {strip_template_prefix(p.path) for p in project.sets}
                elsewhere = [f for f in _rule_files_holding(root, gid, act_dir)
                             if strip_template_prefix(f) not in imported and f not in imported]
                if len(elsewhere) == 1:
                    messages.append(
                        f"{gid}: listed under {pset.path}, now in {elsewhere[0]}, which {area.project_file} "
                        "does not import — the rule does not load")
                else:
                    # the template file that holds it now is imported, but a copy of it under
                    # docs/ai/local/ is what loads, and that copy lacks the rule
                    for ti, other in enumerate(templates):
                        if ti == si or other is None or other.origin != "local":
                            continue
                        twin = (act_dir or root / ".act") / strip_template_prefix(project.sets[ti].path)
                        if twin.is_file() and gid in parse_template_set(twin, "template").groups:
                            messages.append(
                                f"{gid}: listed under {pset.path}, now in .act/{strip_template_prefix(project.sets[ti].path)}, but "
                                f"{other.path.relative_to(root).as_posix()} replaces that file and lacks the "
                                "rule — the rule does not load")
                            break

    for ti, position, si, gid, index in sorted(moves):
        target, template = project.sets[ti], templates[ti]
        order = list(template.groups)
        candidates = [(order.index(g), group.line - 1) for g, group in target.groups.items() if g in order]
        candidates += placed.get(ti, [])
        before = [item for item in candidates if item[0] < position]
        anchor = max(before)[1] if before else target.line - 1
        placed.setdefault(ti, []).append((position, anchor))
        block = _line_block(lines, index)
        # written after the whole anchor entry, so a reason the owner wrapped stays with its rule
        end = anchor if anchor == target.line - 1 else _line_block(lines, anchor)[-1]
        inserts.setdefault(end, []).append((position, "\n".join(lines[i] for i in block)))
        removed.update(block)
        mark = "checked" if project.sets[si].groups[gid].enabled else "unchecked"
        messages.append(f"{gid}: moved from {project.sets[si].path} to {target.path} ({mark})")

    if (moves or stale) and write:
        out: list[str] = []
        for number, line in enumerate(lines):
            if number not in removed:
                out.append(line)
            out.extend(new for _pos, new in sorted(inserts.get(number, [])))
        _write_text_eol(path, "\n".join(out) + ("\n" if text.endswith("\n") else ""), eol)
    return messages


# ---------------------------------------------------------------------------
# Entering what the template has and an edited docs/ai/local/rules.md does not know — a rule as a checkbox
# line under its file's import, a rule file as an import block at the end of its section. The lock's
# `rules_offered` remembers what was offered, so a line or an import the owner took out stays out.
# ---------------------------------------------------------------------------

CORE_RULE_LAYERS = ("shared", "orchestrator")
ADD_MISSING_COMMAND = "python .act/scripts/rules.py --add-missing"
ADD_NEW_CODING_COMMAND = "python .act/scripts/rules.py --add-new-coding"


def core_rule_files(root: Path, act_dir: Optional[Path] = None) -> dict[str, TemplateSet]:
    """The template's rule files docs/ai/local/rules.md can import, by root-relative path: every *.md directly
    under .act/rules/shared/ and .act/rules/orchestrator/ (topics/ holds detail pages, not rules).
    With `act_dir` they are read from that .act/ (a fetched one, to preview an update), keyed as if
    it were installed."""
    found: dict[str, TemplateSet] = {}
    for layer in CORE_RULE_LAYERS:
        base = (act_dir or root / ".act") / "rules" / layer
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*.md")):
            try:
                found[f".act/rules/{layer}/{path.name}"] = parse_template_set(path, "template")
            except (OSError, UnicodeDecodeError):
                continue
    return found


def _core_key(path: str) -> str:
    """A set path of docs/ai/local/rules.md as the key shared with the template file: ".act/rules/x.md" and
    its local override "docs/ai/local/rules/x.md" both give "rules/x.md"."""
    return strip_template_prefix(normalize_set_path(path))


def _git_offered(root: Path) -> Optional[dict[str, list[str]]]:
    """The offered record of a project that has none yet, read from git: the rule files committed in
    HEAD under .act/rules/shared and .act/rules/orchestrator are what the project has been offered so
    far (an update commits only at its end, so while it runs HEAD is the state before it). None when
    there is no git, no HEAD or no rule file in it."""
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "--name-only", "HEAD", "--",
             ".act/rules/shared", ".act/rules/orchestrator"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    names = [line.strip() for line in res.stdout.splitlines() if line.strip().endswith(".md")]
    return {name: [] for name in names} if names else None


def _layer_imported(project: ProjectFile, layer: str) -> bool:
    return any(_core_key(pset.path).startswith(f"rules/{layer}/") for pset in project.sets)


@dataclass
class CoreAdd:
    messages: list[str] = field(default_factory=list)  # one per entry added (or to be added)
    problems: list[str] = field(default_factory=list)  # what could not be entered safely, with the way out
    offered: dict[str, list[str]] = field(default_factory=dict)  # the record after this run
    # rule files not imported here that could not be told apart from ones left out on purpose (no record
    # in the lock and no git state to compare with): named, never entered
    unlisted: list[str] = field(default_factory=list)


def _block_end(lines: list[str], index: int) -> int:
    return _line_block(lines, index)[-1]


def add_missing_core_entries(
    root: Path, write: bool = True, no_record: str = "name", act_dir: Optional[Path] = None,
) -> CoreAdd:
    """Enter into an edited docs/ai/local/rules.md every rule and every rule file of the template that the
    file does not know. A rule of an imported file gets `  - [x] `ID`` after the nearest listed rule
    that precedes it in the template file (else right below the import); a rule file gets its import
    line and a checkbox line per rule, after the last import of the same layer (shared or
    orchestrator), i.e. at the end of its section. Nothing else in the file is touched, byte for byte.
    Left alone: a rule listed under any file, a rule the record says was offered (the owner took the
    line out: it counts as switched on all the same), a file the record says was offered and the file
    does not import (switched off on purpose), a file of a layer (shared or orchestrator) of which the
    file imports nothing (the layer is switched off; the file is recorded as offered, silently). What
    cannot be entered safely (an unclosed code fence) comes back in `problems` with the way out.
    Line ends and every other byte of the file stay as they are; an entered line takes the line end of
    the line it follows. With write=False nothing is written, also not the record. A second run adds
    nothing. The result's `offered` is the record to keep: the old one plus everything now listed.

    `no_record` says what happens in a project whose lock has no record yet: "git" takes the rule files
    committed in HEAD as offered (so only a file new since then is entered) and falls back to "name"
    without git; "name" enters no file and lists the not imported ones in `unlisted` (no record is
    written); "git-or-all" is "git", and without git every file counts as new.

    `act_dir`: read the template's rule files from that .act/ (a fetched one, to preview an update)."""
    area = AREAS["core"]
    result = CoreAdd()
    path = root / area.project_file
    if not path.is_file():
        return result
    files = core_rule_files(root, act_dir)
    project = parse_project_file(path, area)
    recorded = actlib.read_rules_offered(root)
    tracking = True  # whether a record is kept (False: none in the lock and nothing to start one from)
    if recorded is not None:
        offered = recorded
    else:
        baseline = _git_offered(root) if no_record in ("git", "git-or-all") else None
        if baseline is not None:
            offered = baseline
        elif no_record == "git-or-all":
            offered = {}
        else:
            offered, tracking = {}, False
    result.offered = {rel: list(ids) for rel, ids in offered.items()}
    if any("unclosed code fence" in message for _line, message in project.findings):
        result.problems.append(
            f"{area.project_file} has an unclosed code fence, nothing could be entered safely — close it, "
            f"then run {ADD_MISSING_COMMAND}")
        return result

    # raw.splitlines() cuts at the same places as the parser's lines (it reads the file the same way),
    # so a line number of `project` is an index here; keepends=True keeps every byte for writing back
    raw = path.read_bytes().decode("utf-8")
    lines = raw.splitlines()
    raw_lines = raw.splitlines(keepends=True)
    crlf = raw.count("\r\n")
    default_eol = "\r\n" if crlf > raw.count("\n") - crlf else "\n"
    by_key = {_core_key(pset.path): pset for pset in project.sets}
    listed = {gid for pset in project.sets for gid in pset.groups}
    cut_files = act_profile.read_cut(root).rules  # excluded in docs/ai/config.md § Scope: never switched on here
    inserts: dict[int, list[tuple[int, list[str]]]] = {}  # anchor line index -> [(order, lines)], written after it
    inserted: set[str] = set()
    entered_files: set[str] = set()

    for number, (rel, template) in enumerate(files.items()):
        key = strip_template_prefix(rel)
        pset = by_key.get(key)
        known = set(offered.get(rel, []))
        if pset is None:
            if rel in offered:
                continue  # offered before and not imported now: taken out on purpose
            if rel in cut_files:
                continue  # excluded by the scope: not entered, and not recorded, so it is entered when the cut ends
            layer = rel.split("/")[2]
            siblings = [p for p in project.sets if _core_key(p.path).startswith(f"rules/{layer}/")]
            if not siblings:
                # the whole layer is switched off (the orchestrator rules then reach the session through
                # the orchestrator-rules hook): the file is recorded as offered, nothing is entered or said
                if tracking:
                    result.offered[rel] = []
                continue
            if not tracking:
                result.unlisted.append(rel)
                continue
            block = [f"{import_path(rel, area.project_file)}"] + [f"  - [x] `{gid}`" for gid in template.groups]
            last = max(siblings, key=lambda p: p.line)
            anchor = _block_end(lines, max([last.line, *(g.line for g in last.groups.values())]) - 1)
            inserts.setdefault(anchor, []).append((1000 + number, ["", *block]))
            inserted.update(template.groups)
            entered_files.add(rel)
            result.messages.append(f"{rel}: added as an import with {len(template.groups)} rule(s)")
            continue
        order = list(template.groups)
        placed = [(order.index(gid), _block_end(lines, group.line - 1))
                  for gid, group in pset.groups.items() if gid in order]
        for gid in order:
            if gid in listed or gid in known:
                continue
            position = order.index(gid)
            before = [item for item in placed if item[0] < position]
            anchor = max(before)[1] if before else pset.line - 1
            placed.append((position, anchor))
            inserts.setdefault(anchor, []).append((position, [f"  - [x] `{gid}`"]))
            inserted.add(gid)
            result.messages.append(f"{gid}: added to {pset.path}")

    if tracking:
        for rel, template in files.items():
            if strip_template_prefix(rel) not in by_key and rel not in entered_files:
                continue  # not imported and not entered: nothing to remember, the old record stays
            ids = set(result.offered.get(rel, [])) | {gid for gid in template.groups if gid in listed or gid in inserted}
            result.offered[rel] = [gid for gid in template.groups if gid in ids] + sorted(ids - set(template.groups))

    if inserts and write:
        out: list[str] = []
        for number, raw_line in enumerate(raw_lines):
            new_lines = [text for _order, block in sorted(inserts.get(number, [])) for text in block]
            if not new_lines:
                out.append(raw_line)
                continue
            end = raw_line[len(lines[number]):]
            use = end if end in ("\n", "\r\n", "\r") else default_eol
            out.append(raw_line if end else raw_line + use)
            for position, text in enumerate(new_lines):
                out.append(text + (use if end or position < len(new_lines) - 1 else ""))
        path.write_bytes("".join(out).encode("utf-8"))
    if write and tracking and result.offered != recorded:
        actlib.write_rules_offered(root, result.offered)
    return result


# ---------------------------------------------------------------------------
# The scope (docs/ai/config.md § Scope, act_profile.py) in docs/ai/local/rules.md — the import line of a rule
# file the project excluded goes from "@../../../.act/rules/<layer>/<file>.md" to the bare path (the form
# Claude Code never loads, like an unchecked coding set); the lock's `rules_cut` remembers which lines
# the scope switched off, so only those come back when the exclusion ends. Boxes, overrides and
# every other line stay as they are.
# ---------------------------------------------------------------------------

@dataclass
class CoreCut:
    switched_off: list[str] = field(default_factory=list)  # "orchestrator/30-cost.md", import line made bare
    restored: list[str] = field(default_factory=list)      # import line made an import again
    problem: str = ""                                      # why nothing was changed although something is due


def _core_import_lines(lines: list[str]) -> list[tuple[int, str, bool]]:
    """(line index, root-relative rule file, imported) for every top-level line of docs/ai/local/rules.md that
    names a file under .act/rules/ — as an import ("@../../../.act/rules/...") or as the bare path. Fenced
    code, HTML comments and indented lines (a rule's checkbox list) are skipped."""
    found: list[tuple[int, str, bool]] = []
    fence: Optional[str] = None
    in_comment = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if in_comment:
            in_comment = "-->" not in stripped
            continue
        if fence is None and stripped.startswith("<!--"):
            in_comment = "-->" not in stripped
            continue
        fence_match = RE_FENCE.match(line)
        if fence is not None:
            if fence_match and fence_match.group("fence")[0] == fence[0] and len(fence_match.group("fence")) >= len(fence):
                fence = None
            continue
        if fence_match:
            fence = fence_match.group("fence")
            continue
        if line[:1] in (" ", "\t"):
            continue
        core_set = RE_CORE_SET.match(stripped)
        if not core_set:
            continue
        rel = normalize_set_path(core_set.group("path"))
        if rel.startswith(".act/rules/"):
            found.append((index, rel, stripped.startswith("@")))
    return found


def apply_core_cut(text: str, cut_files) -> tuple[str, list[str]]:
    """Pure: `text` of a docs/ai/local/rules.md with the import line of every rule file in `cut_files`
    (root-relative paths, act_profile.Cut.rules) made the bare path. Returns (new text, the rule files
    switched off by it); everything else, line endings included, stays byte for byte. Used where the
    file is derived from the template's bridge (the session start's refresh, update.py through it), so
    a generated copy is written already cut and never flips back and forth."""
    lines = text.split("\n")
    switched: list[str] = []
    for index, rel, imported in _core_import_lines(lines):
        if imported and rel in cut_files:
            lines[index] = rel + ("\r" if lines[index].endswith("\r") else "")
            switched.append(rel)
    return "\n".join(lines), switched


# ---------------------------------------------------------------------------
# What active packages bring into docs/ai/local/rules.md (package_load.py decides what, this is the text side):
# two marked blocks of "@" lines and a mark on each rule line a package disables. Pure functions on text.
# ---------------------------------------------------------------------------

PACKAGES_PRE = "packages-pre"
PACKAGES_POST = "packages-post"
_IMPORT_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SAFE_VERSION_RE = re.compile(r"^[0-9A-Za-z.+-]{1,40}$")


@dataclass
class PackageImports:
    """One package's part of a block: its id, version and the root-relative paths of the files to import."""
    id: str
    version: str
    files: list[str]


def package_import_line(rel: str, project_file: str = AREAS["core"].project_file) -> str:
    """The "@" line for the root-relative file `rel`, written like the lines for the template's own files."""
    return "@" + "../" * project_file.count("/") + rel


def _package_block_lines(side: str, packages: "list[PackageImports]") -> list[str]:
    lines: list[str] = []
    for package in packages:
        files = [rel for rel in package.files if all(_IMPORT_FILE_RE.match(part) for part in rel.split("/"))]
        if not files:
            continue
        version = package.version if _SAFE_VERSION_RE.match(package.version) else "-"
        lines += [f"<!-- package {package.id} {version} -->"] + [package_import_line(rel) for rel in files]
    if not lines:
        return []
    return [f"<!-- act:{side} -->"] + lines + [f"<!-- /act:{side} -->"]


def _top_level_lines(lines: list[str]) -> list[tuple[int, str]]:
    """(index, stripped text) of every line outside fenced code and not indented."""
    found: list[tuple[int, str]] = []
    fence: Optional[str] = None
    for index, line in enumerate(lines):
        fence_match = RE_FENCE.match(line)
        if fence is not None:
            if fence_match and fence_match.group("fence")[0] == fence[0] and len(fence_match.group("fence")) >= len(fence):
                fence = None
            continue
        if fence_match:
            fence = fence_match.group("fence")
            continue
        if line[:1] not in (" ", "\t"):
            found.append((index, line.strip()))
    return found


def package_block_spans(lines: list[str]) -> "tuple[dict[int, int], list[tuple[int, str]]]":
    """The packages-pre and packages-post blocks of the `lines` of docs/ai/local/rules.md: ({index of the start mark:
    index of the end mark}, [(index, text) of every stray mark]). A block ends only at the end mark of its own
    side; a start mark that finds no end mark of its side before the next start mark (or the end of the file) is
    no block, and an end mark with no open start mark of its side is none either: those marks are stray, and
    nothing is taken for a block between them. Only top-level lines count (not fenced, not indented)."""
    spans: dict[int, int] = {}
    stray: list[tuple[int, str]] = []
    open_at: Optional[tuple[int, str, str]] = None  # (index, side, text) of the start mark still looking for its end
    for index, text in _top_level_lines(lines):
        start = RE_PACKAGES_START.match(text)
        end = RE_PACKAGES_END.match(text)
        if start:
            if open_at is not None:
                stray.append((open_at[0], open_at[2]))
            open_at = (index, start.group("side").lower(), text)
        elif end:
            if open_at is not None and open_at[1] == end.group("side").lower():
                spans[open_at[0]] = index
                open_at = None
            else:
                stray.append((index, text))
    if open_at is not None:
        stray.append((open_at[0], open_at[2]))
    return spans, sorted(stray)


def stray_package_marks(text: str) -> list[tuple[int, str]]:
    """(line number from 1, text) of every packages-pre/-post mark of docs/ai/local/rules.md `text` that is part of no
    block (see package_block_spans): the owner deleted the other mark of its pair, or it stands on its own."""
    return [(index + 1, mark) for index, mark in package_block_spans(text.split("\n"))[1]]


def _without_package_blocks(lines: list[str]) -> list[str]:
    """`lines` without the packages-pre and packages-post blocks (start mark to the end mark of the same side, and
    the one blank line that follows or, at the end of the file, precedes); a stray mark (package_block_spans) and
    everything around it is left as it is."""
    spans = package_block_spans(lines)[0]
    out: list[str] = []
    index = 0
    while index < len(lines):
        end = spans.get(index)
        if end is not None:
            index = end + 1
            if index < len(lines) - 1 and not lines[index].strip():
                index += 1
            elif index == len(lines) - 1 and out and not out[-1].strip():
                out.pop()  # the block closed the file: the blank line before it was added with it
            continue
        out.append(lines[index])
        index += 1
    return out


def _post_block_index(lines: list[str]) -> int:
    """Where the post block goes: before the overrides mark (and before the heading directly above it), else
    before the `## Overrides` heading, else at the end of the file."""
    top = _top_level_lines(lines)
    for position, (index, text) in enumerate(top):
        mark = RE_SECTION_MARK.match(text)
        if mark and mark.group("name").lower() == "overrides":
            if position > 0:
                before_index, before = top[position - 1]
                heading = RE_TOP_HEADING.match(before)
                if heading and all(not line.strip() for line in lines[before_index + 1:index]):
                    return before_index
            return index
    for index, text in top:
        heading = RE_TOP_HEADING.match(text)
        if heading and heading.group("title").split("—", 1)[0].strip().lower() == "overrides":
            return index
    return len(lines) - 1 if lines and lines[-1] == "" else len(lines)


def apply_package_blocks(text: str, pre: "list[PackageImports]", post: "list[PackageImports]") -> str:
    """`text` of docs/ai/local/rules.md with the packages-pre block directly before the first `.act/` rule import
    line and the packages-post block directly before the overrides (see _post_block_index), each one `@` line
    per file, a line `<!-- package <id> <version> -->` before each package; no package on a side, no block
    there. Any block already in the text is replaced; with nothing on either side the text comes back as it was
    before the blocks were added (byte for byte). Line endings stay."""
    tail = "\r" if "\r\n" in text else ""
    lines = _without_package_blocks(text.split("\n"))
    pre_lines = [line + tail for line in _package_block_lines(PACKAGES_PRE, pre)]
    post_lines = [line + tail for line in _package_block_lines(PACKAGES_POST, post)]
    post_at = len(lines)
    if post_lines:
        post_at = _post_block_index(lines)
        if post_at >= len(lines) - 1:  # at the end of the file: a blank line before the block, none after
            add = ([tail] if post_at > 0 and lines[post_at - 1].strip() else []) + post_lines
        else:
            add = post_lines + [tail]
        lines[post_at:post_at] = add
    if pre_lines:
        imports = _core_import_lines(lines)
        if imports:
            at = imports[0][0]
        else:  # no template rule import to stand before: directly before the post block, or where it would go
            at = post_at if post_lines else _post_block_index(lines)
        lines[at:at] = pre_lines + [tail]
    return "\n".join(lines)


def apply_package_marks(text: str, disabled: "dict[str, str]", active: "set[str]") -> str:
    """`text` of docs/ai/local/rules.md with the rules `disabled` (rule id -> the package that disables it) switched
    off and marked `<!-- act:package <id> -->`: only a checked rule is switched off; a rule already off, or one the
    owner switched back on by hand (checked, mark kept), is left. A rule marked for a package that is no longer in
    `active` is switched back on and loses its mark (the line is what it was before, byte for byte) -- unless
    another package in `disabled` now wants it, then it is off and carries that package's mark at once, so one
    call leaves the final state. A rule marked for an active package that `disabled` no longer lists (the new
    version of the package dropped it) is switched back on and loses its mark; the caller therefore puts the
    rules of a package it cannot read (its folder is missing or differs from the lock) into `disabled` under that
    package, from the marks. One marked for one package and now disabled by another gets that package's mark.
    Fenced code and indented prose are skipped. Line endings stay."""
    lines = text.split("\n")
    fence: Optional[str] = None
    for index, raw in enumerate(lines):
        fence_match = RE_FENCE.match(raw)
        if fence is not None:
            if fence_match and fence_match.group("fence")[0] == fence[0] and len(fence_match.group("fence")) >= len(fence):
                fence = None
            continue
        if fence_match:
            fence = fence_match.group("fence")
            continue
        tail = "\r" if raw.endswith("\r") else ""
        line = raw[:-1] if tail else raw
        mark = act_profile.PACKAGE_MARK_RE.search(line)
        body = line[:mark.start()] if mark else line
        checkbox = RE_CHECKBOX.match(body)
        if not checkbox or checkbox.group("indent") == "":
            continue
        group = RE_GROUP_ID.match(checkbox.group("rest"))
        if not group:
            continue
        position = checkbox.start("mark")
        checked = checkbox.group("mark") in ("x", "X")
        owner = mark.group("id") if mark else None
        wanted = disabled.get(group.group("id"))
        new = line
        if owner is not None and owner not in active:
            new = body[:position] + "x" + body[position + 1:]  # the package is gone: back on, mark off
            if wanted is not None:  # ... but another package wants the rule off: its mark at once
                new = f"{body[:position]} {body[position + 1:]} <!-- act:package {wanted} -->"
        elif owner is not None and wanted is None:
            new = body[:position] + "x" + body[position + 1:]  # the package no longer lists it: back on, mark off
        elif wanted is not None and owner is None and checked:
            new = f"{body[:position]} {body[position + 1:]} <!-- act:package {wanted} -->"
        elif wanted is not None and owner is not None and owner != wanted and not checked:
            new = f"{body} <!-- act:package {wanted} -->"
        if new != line:
            lines[index] = new + tail
    return "\n".join(lines)


def sync_core_cut(root: Path, write: bool = True) -> CoreCut:
    """Bring the import lines of docs/ai/local/rules.md in line with the scope: a rule file the config
    excludes (act_profile.read_cut) loses its "@" (shared/10-safety.md never does), and a line this
    function switched off earlier (the lock's `rules_cut`) whose file is no longer excluded gets its
    import back. A bare line the project wrote itself is never touched, and a file that is not
    listed is not added (add_missing_core_entries enters it once the cut ends). Fenced code and HTML
    comments are skipped. With write=False nothing is written, the result says what would change; a
    second run finds nothing. A project without an .act-lock.json is left alone, and so is one whose
    lock cannot be read (`problem` says so): a line switched off without its record would never come
    back, so the record is written first and a failed record write changes nothing in the file. A file
    docs/ai/local/rules.md that still equals what the session start generated stays "generated" (the
    recorded hash follows), so a later template update still re-derives it, and the cut is applied
    again."""
    result = CoreCut()
    area = AREAS["core"]
    path = root / area.project_file
    if not path.is_file() or not (root / ".act-lock.json").is_file():
        return result
    cut_files = act_profile.read_cut(root).rules
    recorded = set(actlib.read_rules_cut(root))
    if not cut_files and not recorded:
        return result
    text, eol = _read_text_eol(path)
    lines = text.split("\n")
    fixed = list(lines)
    seen: set[str] = set()
    add_record: set[str] = set()
    drop_record: set[str] = set()
    for index, rel, imported in _core_import_lines(lines):
        seen.add(rel)
        if rel in cut_files:
            if imported:
                fixed[index] = rel
                result.switched_off.append(act_profile.rule_dest(rel))
                add_record.add(rel)
        elif rel in recorded:
            if not imported:
                fixed[index] = import_path(rel, area.project_file)
                result.restored.append(act_profile.rule_dest(rel))
            drop_record.add(rel)  # imported again (here, or by the bridge refresh, or by hand): record is obsolete
    drop_record |= {rel for rel in recorded if rel not in cut_files and rel not in seen}
    lock_readable = actlib.read_lock_at(root) is not None
    if add_record and not lock_readable:
        return CoreCut(problem=".act-lock.json is not readable, so the scope cannot be recorded; "
                               "docs/ai/local/rules.md left as it is")
    if not write:
        return result
    # Order matters: a line switched off needs its record first (a crash in between leaves an import
    # whose record is harmless); a record is dropped only after its line is an import again.
    if add_record - recorded and not actlib.write_rules_cut(root, sorted(recorded | add_record)):
        return CoreCut(problem="the scope could not be recorded in .act-lock.json; docs/ai/local/rules.md left as it is")
    if fixed != lines:
        rules_md = area.project_file
        was_generated = False
        try:
            if Path(actlib.repo_root()).resolve() == root.resolve():
                was_generated = actlib.generated_unchanged(path, actlib.read_generated().get(rules_md, ""))
        except (OSError, RuntimeError):
            was_generated = False
        _write_text_eol(path, "\n".join(fixed), eol)
        if was_generated:
            try:
                generated = actlib.read_generated()
                generated[rules_md] = actlib.generated_hash(path)
                actlib.write_generated(generated)
            except OSError:
                pass
    remaining = (recorded | add_record) - drop_record
    if remaining != recorded:
        actlib.write_rules_cut(root, sorted(remaining))
    return result


def record_offered(root: Path, everything: bool = False, start: bool = False) -> bool:
    """Record in the lock which rule files and rules docs/ai/local/rules.md has now, as offered. With
    `everything`, the whole template tree counts (init: it just materialized all of it). Never removes
    an entry. Without a record in the lock, none is started unless `everything` or `start` says so
    (init: the file is new to the lock, what it lists is what it has been offered). Returns whether
    the lock holds the record."""
    path = root / AREAS["core"].project_file
    if not path.is_file():
        return False
    try:
        files = core_rule_files(root)
        project = parse_project_file(path, AREAS["core"])
    except (OSError, UnicodeDecodeError):
        return False
    offered = actlib.read_rules_offered(root)
    if offered is None:
        if not (everything or start):
            return False  # no record to add to, and none to start from: the first update starts it
        offered = {}
    named = {_core_key(pset.path) for pset in project.sets}
    listed = {gid for pset in project.sets for gid in pset.groups}
    for rel, template in files.items():
        if not everything and strip_template_prefix(rel) not in named:
            continue
        ids = set(offered.get(rel, [])) | {gid for gid in template.groups if everything or gid in listed}
        offered[rel] = [gid for gid in template.groups if gid in ids] + sorted(ids - set(template.groups))
    return actlib.write_rules_offered(root, offered)


# ---------------------------------------------------------------------------
# Import check — follows "@" imports from CLAUDE.md the way Claude Code does
# (code.claude.com/docs/en/memory.md, "Import additional files"): relative to the file that holds
# the import, absolute and "~/" paths as they are, at most four hops below the start file, never
# inside a code span, a fenced or indented code block, or an HTML comment (Claude Code strips
# those), a "#section" suffix ignored. A target that does not exist is skipped by Claude Code
# without a word — this is where it shows up, as long as it is shaped like a file path (so
# "@someone" or a package name in prose is not counted).
# ---------------------------------------------------------------------------

MAX_IMPORT_HOPS = 4
RE_IMPORT = re.compile(r"(?:^|(?<=[\s*_(\[]))@(?P<target>[^\s*_)\]]+(?:_[^\s*_)\]]+)*)")
RE_FENCE = re.compile(r"^\s{0,3}(?P<fence>`{3,}|~{3,})")
RE_CODE_SPAN = re.compile(r"(?P<ticks>`+).*?(?<!`)(?P=ticks)(?!`)")
RE_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
RE_INDENTED_CODE = re.compile(r"^(?: {4}|\t)")


def _strip_html_comments(text: str) -> str:
    """Blank out every HTML comment, keeping its line breaks so line numbers stay right."""
    return RE_HTML_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def _import_targets(text: str) -> list[tuple[int, str]]:
    """(line number, target) for every "@target" outside code spans, fenced and indented code
    blocks and HTML comments; a trailing "#section" and sentence punctuation are dropped."""
    found: list[tuple[int, str]] = []
    fence: Optional[str] = None
    previous_blank, in_indented = True, False
    for number, line in enumerate(_strip_html_comments(text).splitlines(), start=1):
        fence_match = RE_FENCE.match(line)
        if fence is not None:
            if fence_match and fence_match.group("fence")[0] == fence[0] \
                    and len(fence_match.group("fence")) >= len(fence):
                fence = None
            continue
        if fence_match:
            fence = fence_match.group("fence")
            continue
        if line.strip() and RE_INDENTED_CODE.match(line) and (previous_blank or in_indented):
            in_indented = True  # an indented code block cannot interrupt a paragraph or a list
            continue
        in_indented = in_indented and not line.strip()
        previous_blank = not line.strip()
        for match in RE_IMPORT.finditer(RE_CODE_SPAN.sub(" ", line)):
            target = match.group("target").split("#", 1)[0].rstrip(".,;:!?")
            if target:
                found.append((number, target))
    return found


def rewrite_import_targets(
    text: str, rewrite: Callable[[str], Optional[str]],
) -> tuple[str, list[tuple[int, str]]]:
    """`text` with the target of every import that `_import_targets` finds replaced by what `rewrite(target)`
    returns; everything else stays byte for byte, line endings included. `rewrite` returns the new target, the
    same one to leave it as it is, or None to leave it and have it reported. Returns (new text, [(line number,
    target)] of the imports `rewrite` declined). An "@target" inside a code span or an HTML comment of its
    line is never touched."""
    found = _import_targets(text)
    if not found:
        return text, []
    lines = text.splitlines(keepends=True)
    declined: list[tuple[int, str]] = []
    for number, target in found:
        new = rewrite(target)
        if new is None:
            declined.append((number, target))
        elif new != target:
            lines[number - 1] = _replace_import(lines[number - 1], target, new)
    return "".join(lines), declined


def _replace_import(line: str, target: str, new: str) -> str:
    """`line` with "@<target>" written as "@<new>" where Claude Code reads it as an import (not inside a code span
    or an HTML comment of that line)."""
    masked = [match.span() for pattern in (RE_CODE_SPAN, RE_HTML_COMMENT) for match in pattern.finditer(line)]
    pattern = re.compile(r"(?:^|(?<=[\s*_(\[]))@" + re.escape(target) + r"(?![^\s*_)\]#.,;:!?])")
    pieces: list[str] = []
    last = 0
    for match in pattern.finditer(line):
        if any(start <= match.start() < end for start, end in masked):
            continue
        pieces.append(line[last:match.start()])
        pieces.append("@" + new)
        last = match.end()
    pieces.append(line[last:])
    return "".join(pieces)


def _looks_like_path(target: str) -> bool:
    """Only a target shaped like a file path is reported when missing — "@someone" or a package
    name such as "@nuxt/eslint" in prose is not."""
    return target.startswith(("./", "../", "/", "~/")) or target.endswith(".md")


def _real_relative(path: Path, base: Path) -> Optional[str]:
    """`path` below `base` as a posix path, both compared as real paths through `actlib.plain_real_path` (the
    Windows extended prefix on one side never makes a path inside look elsewhere); None when it is not below."""
    try:
        return Path(actlib.plain_real_path(path)).relative_to(Path(actlib.plain_real_path(base))).as_posix()
    except (OSError, ValueError):
        return None


def _show(path: Path, root: Path) -> str:
    relative = _real_relative(path, root)
    return relative if relative is not None else path.as_posix()


def resolve_imports(
    root: Path, start: str = "CLAUDE.md", skip: Optional[Callable[[Path], bool]] = None,
) -> tuple[list[str], list[str]]:
    """(reached, unresolved) from `start` (root-relative): every file Claude Code loads, in load
    order, root-relative; one "<file>:<line>: @<target> — <reason>" per import it cannot follow.
    A missing start file is itself unresolved. An import whose resolved target `skip` accepts is
    neither followed nor reported."""
    start_path = (root / start).resolve()
    reached: list[str] = []
    unresolved: list[str] = []
    seen: set[Path] = set()

    def visit(path: Path, hops: int) -> None:
        seen.add(path)
        reached.append(_show(path, root))
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            unresolved.append(f"{_show(path, root)}:0: unreadable — {exc.__class__.__name__}")
            return
        for number, target in _import_targets(text):
            where = f"{_show(path, root)}:{number}: @{target}"
            try:
                expanded = Path(target).expanduser()
                candidate = (expanded if expanded.is_absolute() else path.parent / expanded).resolve()
            except (RuntimeError, ValueError):
                if _looks_like_path(target):
                    unresolved.append(f"{where} — cannot resolve")
                continue
            if not candidate.is_file():
                if _looks_like_path(target):
                    unresolved.append(f"{where} — not found (looked for {_show(candidate, root)})")
                continue
            if candidate in seen or (skip is not None and skip(candidate)):
                continue
            if hops >= MAX_IMPORT_HOPS:
                unresolved.append(f"{where} — deeper than {MAX_IMPORT_HOPS} hops, not loaded")
                continue
            visit(candidate, hops + 1)

    if not start_path.is_file():
        return [], [f"{start}:0: start file not found"]
    visit(start_path, 0)
    return reached, unresolved


def _split_top_level(text: str) -> list[str]:
    """Split at commas outside quotes, braces, brackets and parentheses."""
    parts: list[str] = []
    depth = 0
    quote = ""
    current = ""
    for char in text:
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "{[(":
            depth += 1
        elif char in "}])":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += char
    parts.append(current)
    return parts


def _strip_yaml_comment(text: str) -> str:
    """Cut a trailing ` # comment` that sits outside quotes."""
    quote = ""
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == "#" and (index == 0 or text[index - 1].isspace()):
            return text[:index]
    return text


def read_rule_paths(text: str) -> Optional[list[str]]:
    """The `paths:` patterns from a rules file's frontmatter: None when there is no frontmatter or no
    `paths:` key (the file loads at every start), else the listed patterns (block list, inline list or a
    single value; possibly empty)."""
    front = actlib.frontmatter_lines(text)
    if front is None:
        return None
    for index, line in enumerate(front):
        match = re.match(r"paths\s*:\s*(.*)$", line)
        if not match:
            continue
        rest = _strip_yaml_comment(match.group(1)).strip()
        if rest.startswith("["):
            items = _split_top_level(rest.strip("[]"))
        elif rest:
            # A comma-separated scalar is read as several patterns (assumption: Claude Code does the same).
            items = _split_top_level(rest)
        else:
            items = []
            for follow in front[index + 1:]:
                bullet = re.match(r"\s*-\s+(.*)$", follow)
                if not bullet:
                    if follow.strip() and not follow.lstrip().startswith("#"):
                        break
                    continue
                items.append(_strip_yaml_comment(bullet.group(1)))
        return [item.strip().strip("\"'") for item in items if item.strip().strip("\"'")]
    return None


def _expand_braces(pattern: str) -> list[str]:
    match = re.search(r"\{([^{}]*)\}", pattern)
    if not match:
        return [pattern]
    return [expanded for option in match.group(1).split(",")
            for expanded in _expand_braces(pattern[:match.start()] + option + pattern[match.end():])]


def _glob_regex(pattern: str) -> "re.Pattern[str]":
    out = ""
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out += "(?:.*/)?"
            index += 3
        elif pattern.startswith("**", index):
            out += ".*"
            index += 2
        else:
            char = pattern[index]
            out += "[^/]*" if char == "*" else "[^/]" if char == "?" else re.escape(char)
            index += 1
    return re.compile(out + r"\Z")


_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".act-local",
              "dist", "build", "target", "vendor"}


def _project_files(root: Path) -> list[str]:
    found: list[str] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        base = Path(folder).relative_to(root).as_posix()
        found += [f if base == "." else f"{base}/{f}" for f in files]
    return found


def path_rule_report(root: Path) -> list[tuple[str, str, Optional[list[str]], list[str]]]:
    """One tuple per `.claude/rules/**/*.md`: (path, state, patterns, patterns without a match).
    State is `always` (no `paths:`) or `bound`; a bound file this script generated (a copy of a coding set, see
    sync_coding_copies) is `copy`, and a pattern of it without a match is not reported: the set is switched on for
    the stack, not for the files there are right now."""
    rules_dir = root / ".claude" / "rules"
    if not rules_dir.is_dir():
        return []
    files: Optional[list[str]] = None
    report: list[tuple[str, str, Optional[list[str]], list[str]]] = []
    for path in sorted(rules_dir.rglob("*.md")):
        rel = path.relative_to(root).as_posix()
        try:
            patterns = read_rule_paths(path.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            report.append((rel, "always", None, []))
            print(f"rules.py: could not read {rel}: {exc}", file=sys.stderr)
            continue
        if patterns is None:
            report.append((rel, "always", None, []))
            continue
        if files is None:
            files = _project_files(root)
        unmatched = []
        for pat in patterns:
            regexes = [_glob_regex(alt) for alt in _expand_braces(pat)]
            if not any(rx.match(name) for rx in regexes for name in files):
                unmatched.append(pat)
        copy = is_generated_copy(rel, path.read_text(encoding="utf-8", errors="replace"))
        report.append((rel, "copy" if copy else "bound", patterns, [] if copy else unmatched))
    return report


def cmd_path_rules(root: Path) -> str:
    """The `--list` block for Claude Code's rules files; empty when there are none."""
    lines = []
    for rel, state, patterns, _ in path_rule_report(root):
        lines.append(f"[c] {rel} — " + ("loads at every start (no paths:)" if state == "always"
                                         else ("generated copy of a coding set, " if state == "copy" else "")
                                         + "loads on a matching file: " + ", ".join(patterns or ["(empty paths:)"])))
    return "\n".join(lines) + ("\n" if lines else "")


def validate_path_rules(root: Path) -> list[str]:
    """`--validate` lines for those files: a pattern without a match is a warning, a file without
    `paths:` a note. Neither changes the exit code."""
    out = []
    for rel, state, patterns, unmatched in path_rule_report(root):
        if state == "always":
            out.append(f"{rel}:1: note: no paths: — loads at every start, in Claude Code only")
        elif not patterns:
            out.append(f"{rel}:1: warning: paths: lists no pattern, the file never loads on a match")
        out += [f"{rel}:1: warning: paths: pattern `{pat}` matches no file in the project, the rule never loads"
                for pat in unmatched]
    return out


def other_instruction_files(root: Path) -> list[str]:
    """Files Claude Code loads besides CLAUDE.md and its imports, where they exist:
    CLAUDE.local.md and .claude/rules/**/*.md. Named by --imports, not followed."""
    found = ["CLAUDE.local.md"] if (root / "CLAUDE.local.md").is_file() else []
    rules_dir = root / ".claude" / "rules"
    if rules_dir.is_dir():
        found += sorted(p.relative_to(root).as_posix() for p in rules_dir.rglob("*.md"))
    return found


def _char_count(root: Path, shown: str) -> Optional[int]:
    """Characters of the file as read (UTF-8 decoded, bytes that do not decode count one each,
    CRLF counted as one line break so a Windows checkout gives the same number), or None if it
    cannot be read. `shown` is a root-relative path or an absolute one."""
    try:
        return len((root / shown).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n"))
    except OSError:
        return None


def cmd_imports(root: Path, start: str) -> tuple[str, bool]:
    reached, unresolved = resolve_imports(root, start)
    others = other_instruction_files(root)
    bound = {rel for rel, state, _patterns, _unmatched in path_rule_report(root) if state in ("bound", "copy")}
    sizes: dict[str, Optional[int]] = {path: _char_count(root, path) for path in reached + others}

    def entry(path: str) -> str:
        size = sizes[path]
        return f"  {path}" + ("" if size is None else f" — {size} chars")

    lines = [f"reached {len(reached)}:"] + [entry(path) for path in reached]
    lines.append(f"unresolved {len(unresolved)}:")
    lines += [f"  {item}" for item in unresolved]
    at_start = [path for path in others if path not in bound]
    if at_start:
        lines.append(f"also loaded by Claude Code, not followed here ({len(at_start)}):")
        lines += [entry(path) for path in at_start]
    if bound:
        lines.append(f"path-bound, loaded only when a matching file is read, not at the start ({len(bound)}):")
        copies = {rel for rel, state, _patterns, _unmatched in path_rule_report(root) if state == "copy"}
        lines += [entry(path) + (" — generated copy of a coding set" if path in copies else "")
                  for path in others if path in bound]
    counted = {path: size for path, size in sizes.items() if size is not None and path not in bound}
    template = sum(size for path, size in counted.items() if path.startswith(".act/"))
    total = sum(counted.values())
    lines.append(f"total {total} chars in {len(counted)} files: "
                 f"template {template} (under .act/), project {total - template}")
    return "\n".join(lines) + "\n", not unresolved


# ---------------------------------------------------------------------------
# Worker view — what a worker whose role file says `omitClaudeMd: true` gets instead of CLAUDE.md.
# The SubagentStart hook (checks/worker_rules.py) delivers it in a fixed number of parts, because
# Claude Code moves a hook's additionalContext string longer than 10,000 characters into a file and
# shows only a short preview. Everything CLAUDE.md loads is delivered except the imports whose
# target lies below .act/rules/orchestrator/ (found by the path, never by words in the text).
# ---------------------------------------------------------------------------

WORKER_PART_LIMIT = 9500   # characters per part, header included, safely below the 10,000 limit
WORKER_PARTS = actlib.WORKER_RULES_PARTS   # fixed number of SubagentStart entries in settings.hooks.json
ORCHESTRATOR_DIRS = (".act/rules/orchestrator/", "docs/ai/local/rules/orchestrator/")
_PART_RESERVE = 700        # room kept free for a part's header line
WORKER_RULES_FALLBACK = (
    "Worker rules could not be assembled: read CLAUDE.md, docs/ai/local/rules.md and the files it imports "
    "from .act/rules/shared/ before your first step; skip .act/rules/orchestrator/."
)


@dataclass
class WorkerFile:
    label: str      # root-relative path, or "~/..." for the user level
    text: str       # cleaned text, orchestrator imports removed


@dataclass
class WorkerPart:
    text: str
    sources: list[str] = field(default_factory=list)


def _is_orchestrator_file(path: Path, root: Path) -> bool:
    rel = _real_relative(path, root)
    return rel is not None and rel.startswith(ORCHESTRATOR_DIRS)


def _drop_orchestrator_imports(text: str, path: Path, root: Path) -> str:
    """Remove each line that consists only of an import of an orchestrator file, together with the
    indented lines right below it (the rule checkboxes belonging to that import)."""
    drop: set[int] = set()
    lines = text.splitlines(keepends=True)
    for number, target in _import_targets(text):
        expanded = Path(target).expanduser()
        candidate = expanded if expanded.is_absolute() else path.parent / expanded
        if _is_orchestrator_file(candidate, root) and lines[number - 1].strip() == f"@{target}":
            drop.add(number)
            following = number
            while following < len(lines) and lines[following].strip() and lines[following][0] in " \t":
                following += 1
                drop.add(following)
    return "".join(line for index, line in enumerate(lines, start=1) if index not in drop)


def _clean_worker_text(text: str) -> str:
    # Claude Code drops block-level comments (a comment on lines of its own) before the text reaches the
    # model; a comment inside a line or a code span stays, as it would there.
    text = re.sub(r"^[ \t]*<!--(?:(?!-->).)*-->[ \t]*\r?\n", "", text, flags=re.MULTILINE | re.DOTALL)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _worker_start_files(root: Path, home: Path) -> list[Path]:
    """The start files Claude Code reads at the user and project level, in its load order."""
    project = root / "CLAUDE.md"
    return [home / ".claude" / "CLAUDE.md",
            project if project.is_file() else root / ".claude" / "CLAUDE.md",
            root / "CLAUDE.local.md"]


def _label_for(path: Path, root: Path, home: Path) -> str:
    for base, prefix in ((root.resolve(), ""), (home.resolve(), "~/")):
        rel = _real_relative(path, base)
        if rel is not None:
            return prefix + rel
    return path.as_posix()


def claude_md_files(root: Path, home: Path, skip_orchestrator: bool) -> list[tuple[str, Path]]:
    """(label, path) of every file CLAUDE.md loads at the user and project level, in load order,
    each file once; with `skip_orchestrator`, without the files below .act/rules/orchestrator/."""
    skip = (lambda candidate: _is_orchestrator_file(candidate, root)) if skip_orchestrator else None
    found: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for start in _worker_start_files(root, home):
        if not start.is_file():
            continue
        reached, _unresolved = resolve_imports(root, str(start), skip=skip)
        for shown in reached:
            path = Path(shown) if Path(shown).is_absolute() else root / shown
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                found.append((_label_for(resolved, root, home), resolved))
    return found


def worker_files(root: Path, home: Path) -> list[WorkerFile]:
    out: list[WorkerFile] = []
    for label, path in claude_md_files(root, home, skip_orchestrator=True):
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # an unreadable file is not loaded by Claude Code either
        text = _clean_worker_text(_drop_orchestrator_imports(raw, path, root))
        if text:
            out.append(WorkerFile(label, text))
    return out


_SPLIT_LEVELS = (re.compile(r"^## "), re.compile(r"^### "))


def _split_text(text: str, limit: int, level: int = 0) -> list[str]:
    """Cut `text` into pieces of at most `limit` characters: at `## ` headings first, then at
    `### ` headings, then at blank lines, last by hard cut."""
    if len(text) <= limit:
        return [text]
    if level > len(_SPLIT_LEVELS):
        return [text[i:i + limit] for i in range(0, len(text), limit)]
    pieces: list[str] = []
    current: list[str] = []
    previous_blank = False
    in_fence = False
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if in_fence:
            starts_piece = False   # never cut inside a code block, closing fence included
        elif level < len(_SPLIT_LEVELS):
            starts_piece = bool(_SPLIT_LEVELS[level].match(stripped))
        else:
            starts_piece = previous_blank and bool(stripped)
        if stripped.lstrip().startswith("```"):
            in_fence = not in_fence
        if starts_piece and current:
            pieces.append("".join(current))
            current = []
        current.append(line)
        previous_blank = not stripped
    pieces.append("".join(current))
    if len(pieces) == 1:
        return _split_text(text, limit, level + 1)
    out: list[str] = []
    for piece in pieces:
        out.extend(_split_text(piece, limit, level + 1) if len(piece) > limit else [piece])
    return out


def _top_sections(text: str) -> list[str]:
    """`text` cut before every `## ` heading outside a code block; the pieces join back to `text`."""
    sections: list[str] = []
    current: list[str] = []
    in_fence = False
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if not in_fence and _SPLIT_LEVELS[0].match(stripped) and current:
            sections.append("".join(current))
            current = []
        if stripped.lstrip().startswith("```"):
            in_fence = not in_fence
        current.append(line)
    if current:
        sections.append("".join(current))
    return sections


def worker_rule_parts(root: Path, home: Optional[Path] = None) -> list[WorkerPart]:
    """The worker view cut into parts of at most WORKER_PART_LIMIT characters, at file boundaries
    where possible and at `## ` headings inside a file too large for one part."""
    home = home if home is not None else Path.home()
    budget = WORKER_PART_LIMIT - _PART_RESERVE
    blocks: list[tuple[str, str]] = []   # (label, text) ready to pack
    for item in worker_files(root, home):
        # Every `## ` section is its own block, so packing fills a part across file boundaries
        # instead of starting a new part whenever the next whole file does not fit.
        # Room for the label line too ("=== <label> (continued) ===", newlines included), so a long
        # label cannot push a part past the limit.
        pieces = [piece for section in _top_sections(item.text)
                  for piece in _split_text(section, budget - 100 - len(item.label))]
        for index, piece in enumerate(pieces):
            blocks.append((item.label, piece if piece.endswith("\n") else piece + "\n", index > 0))
    # A file's label line opens its first piece in a part; following pieces of the same file in
    # that part carry none, a piece that opens a part again says "(continued)".
    groups: list[list[tuple[str, str]]] = []
    size = 0
    previous_label: Optional[str] = None
    for label, piece, continued in blocks:
        heading = f"\n=== {label} ===\n"
        if groups and label == previous_label and size + len(piece) <= budget:
            block = piece
        elif groups and size + len(heading) + len(piece) <= budget:
            block = heading + piece
        else:
            groups.append([])
            size = 0
            block = f"=== {label}{' (continued)' if continued else ''} ===\n" + piece
        groups[-1].append((label, block))
        size += len(block)
        previous_label = label
    total = len(groups)
    parts: list[WorkerPart] = []
    for number, group in enumerate(groups, start=1):
        sources: list[str] = []
        for label, _block in group:
            if label not in sources:
                sources.append(label)
        shown = ", ".join(sources)
        if len(shown) > 400:
            shown = shown[:400].rsplit(",", 1)[0] + ", ..."
        header = (f"Worker rules, part {number} of {total} (sources: {shown}). Your role does not load "
                  "CLAUDE.md; this is what applies to you from it.\n\n")
        parts.append(WorkerPart(header + "".join(block for _label, block in group).rstrip() + "\n", sources))
    return parts


_OVERFLOW_SOURCES_MAX = 300   # characters of file names in the pointer line, so it stays short


def _overflow_sources(parts: list[WorkerPart]) -> list[str]:
    """Source files of the parts no hook entry delivers (those after the last entry), each once."""
    sources: list[str] = []
    for part in parts[WORKER_PARTS:]:
        for label in part.sources:
            if label not in sources:
                sources.append(label)
    return sources


def worker_overflow_warning(parts: list[WorkerPart]) -> str:
    """One warning line when the rules need more parts than there are hook entries, else ''.
    Used by `rules.py --worker` and by doctor.py."""
    if len(parts) <= WORKER_PARTS:
        return ""
    files = ", ".join(_overflow_sources(parts))
    return (f"warning: the worker rules need {len(parts)} parts but there are only {WORKER_PARTS} hook "
            f"entries, so parts {WORKER_PARTS + 1}-{len(parts)} never reach a worker (files: {files}) "
            f"- shorten the rule files until they fit into {WORKER_PARTS} parts")


def worker_overflow_pointer(parts: list[WorkerPart]) -> str:
    """The short line the last hook entry appends when parts are left over, else ''. At most
    about 450 characters, whatever the number of files, so part + line stays under 10,000."""
    if len(parts) <= WORKER_PARTS:
        return ""
    shown = ""
    names = _overflow_sources(parts)
    for index, name in enumerate(names):
        if not shown and len(name) > _OVERFLOW_SOURCES_MAX:
            # The first file is always named, even one too long for the limit: its end, which
            # carries the file name.
            name = "..." + name[-(_OVERFLOW_SOURCES_MAX - 3):]
        candidate = (shown + ", " if shown else "") + name
        if len(candidate) > _OVERFLOW_SOURCES_MAX:
            shown += f", and {len(names) - index} more"
            break
        shown = candidate
    return ("Further worker rules did not fit into the hook output. Before your first step, read these "
            f"files yourself, skipping .act/rules/orchestrator/: {shown}.")


def cmd_worker(root: Path, home: Optional[Path] = None) -> str:
    home = home if home is not None else Path.home()
    parts = worker_rule_parts(root, home)
    full = claude_md_files(root, home, skip_orchestrator=False)
    full_size = 0
    for _label, path in full:
        try:
            full_size += len(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
    lines = [f"worker parts {len(parts)} (limit {WORKER_PART_LIMIT} characters, {WORKER_PARTS} hook entries):"]
    for number, part in enumerate(parts, start=1):
        lines.append(f"  part {number}: {len(part.text)} characters — {', '.join(part.sources)}")
    lines.append(f"worker total: {sum(len(part.text) for part in parts)} characters")
    lines.append(f"CLAUDE.md load today (all {len(full)} files, raw): {full_size} characters")
    warning = worker_overflow_warning(parts)
    if warning:
        lines.append(warning)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rules.py",
        description="Read the effective coding/core rules after the project's checkboxes and "
                     "replacements are applied.",
    )
    parser.add_argument("--area", choices=sorted(AREAS), default="coding",
                         help="which rule area to read (default: coding)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="human overview, one line per set/group")
    mode.add_argument("--validate", action="store_true", help="schema + cross-checks, exit 1 on findings")
    mode.add_argument("--add-missing", action="store_true",
                      help="enter the rules and rule files of the template that docs/ai/local/rules.md does not "
                           "know (--area core is implied); exit 1 if something could not be entered")
    mode.add_argument("--add-new-coding", action="store_true",
                      help="list in docs/project/coding_rules.md the rule sets and groups of .act/coding/ it does "
                           "not know yet (--area coding is implied)")
    mode.add_argument("--sync-methods", action="store_true",
                      help="bring the methods section of docs/project/coding_rules.md in line with the `methods` "
                           "row of docs/ai/config.md (--area coding is implied); exit 1 if something could not "
                           "be entered")
    mode.add_argument("--sync-copies", action="store_true",
                      help="write, renew or remove the path-bound copies of the coding sets in copy mode "
                           "(.claude/rules/act-<set>.md, with Copilot .github/instructions/act-<set>.instructions.md) "
                           "from docs/project/coding_rules.md (--area coding is implied); exit 1 if one was left "
                           "because it was changed by hand")
    mode.add_argument("--imports", action="store_true",
                      help="files Claude Code loads through @-imports with their size in characters and totals, "
                           "exit 1 on any it cannot follow")
    mode.add_argument("--worker", action="store_true",
                      help="the parts a worker is handed instead of CLAUDE.md: size and sources per part, total")
    parser.add_argument("--from", dest="start", metavar="FILE", default="CLAUDE.md",
                        help="start file for --imports, root-relative (default: CLAUDE.md)")
    parser.add_argument("id", nargs="?", default=None, help="print exactly this group/rule in full")
    return parser


def main(argv: list[str]) -> int:
    # Rule text carries non-ASCII marks (em dash "—") throughout; on Windows, stdout/stderr
    # default to the console's legacy codepage instead of UTF-8, which would otherwise corrupt
    # them. Reconfigure where possible (Python >= 3.7); harmless no-op elsewhere.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if args.id is not None and (args.list or args.validate or args.imports or args.worker or args.add_missing
                                or args.add_new_coding or args.sync_methods or args.sync_copies):
        print("rules.py: an id argument cannot be combined with --list, --validate, --imports, --worker, "
              "--add-missing, --add-new-coding, --sync-methods or --sync-copies", file=sys.stderr)
        return 2

    area = AREAS["core"] if args.add_missing else AREAS[args.area]

    try:
        root = actlib.repo_root()
    except RuntimeError as exc:
        print(f"rules.py: {exc}", file=sys.stderr)
        return 1

    if args.add_new_coding:
        coding_file = AREAS["coding"].project_file
        if not (root / coding_file).is_file():
            print(f"rules.py: {coding_file} not found — nothing to enter into", file=sys.stderr)
            return 1
        try:
            added = add_new_coding_entries(root)
        except (OSError, UnicodeDecodeError) as exc:
            print(f"rules.py: could not enter into {coding_file}: {exc}", file=sys.stderr)
            return 1
        for message in added:
            print(f"{coding_file}: {message}")
        if not added:
            print(f"{coding_file} lists every rule set and group of .act/coding/")
        return 0

    if args.sync_methods:
        coding_file = AREAS["coding"].project_file
        try:
            synced = sync_method_imports(root)
        except (OSError, UnicodeDecodeError) as exc:
            print(f"rules.py: could not enter into {coding_file}: {exc}", file=sys.stderr)
            return 1
        for label, names in (("entered", synced.added), ("taken out", synced.removed),
                             ("groups brought up to date", synced.updated)):
            if names:
                print(f"{coding_file}: methods {label}: {', '.join(names)}")
        for path_rel, message in method_findings(root):
            print(f"{path_rel}: {message}")
        if synced.problem:
            print(f"rules.py: {synced.problem}", file=sys.stderr)
        if not (synced.changed or synced.unknown or synced.unreadable or synced.invalid or synced.problem):
            print(f"{coding_file} matches the `methods` row of docs/ai/config.md")
        return 1 if (synced.problem or synced.unknown or synced.unreadable or synced.invalid) else 0

    if args.sync_copies:
        coding_file = AREAS["coding"].project_file
        try:
            line_fixes = sync_coding_imports(root)
            synced = sync_coding_copies(root)
        except (OSError, UnicodeDecodeError) as exc:
            print(f"rules.py: could not sync the coding-set copies: {exc}", file=sys.stderr)
            return 1
        if line_fixes:
            print(f"{coding_file}: {line_fixes} set line(s) set to their mode (copy: bare path, import: @-import)")
        for label, names in (("written", synced.written), ("removed", synced.removed)):
            for name in names:
                print(f"{name}: {label}")
        for message in synced.kept:
            print(message)
        for note in coding_mode_notes(root):
            print(note)
        if synced.problem:
            print(f"rules.py: {synced.problem}", file=sys.stderr)
        if not (synced.changed or synced.kept or synced.problem or line_fixes):
            print("the coding-set copies match docs/project/coding_rules.md")
        return 1 if (synced.kept or synced.problem) else 0

    if args.add_missing:
        if not (root / area.project_file).is_file():
            print(f"rules.py: {area.project_file} not found — nothing to enter into", file=sys.stderr)
            return 1
        try:
            added = add_missing_core_entries(root, no_record="git-or-all")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"rules.py: could not enter into {area.project_file}: {exc}", file=sys.stderr)
            return 1
        for message in added.messages:
            print(f"{area.project_file}: {message}")
        for problem in added.problems:
            print(f"{area.project_file}: not entered: {problem}")
        if not added.messages and not added.problems:
            print(f"{area.project_file} knows every rule and rule file of the template")
        return 1 if added.problems else 0

    if args.worker:
        sys.stdout.write(cmd_worker(root))
        return 0

    if args.imports:
        report, clean = cmd_imports(root, args.start)
        sys.stdout.write(report)
        return 0 if clean else 1

    project_path = root / area.project_file
    if not project_path.is_file():
        print(f"rules.py: {area.project_file} not found — nothing to read", file=sys.stderr)
        return 1

    try:
        project = parse_project_file(project_path, area)
    except OSError as exc:
        print(f"rules.py: could not read {area.project_file}: {exc}", file=sys.stderr)
        return 1

    if args.validate:
        findings = cmd_validate(project, area, root)
        # Hints (text under "Own rules" that is not read as a rule) follow the findings, marked
        # "note:" — they never change the exit code.
        rel = project.path.relative_to(root).as_posix()
        notes = [f"{rel}:{line}: note: {message}" for line, message in project.hints]
        if area.name == "coding":  # the block is not specific to an area; print it once
            notes += validate_path_rules(root)
            notes += [f"{item.split(': ', 1)[0]}: note: {item.split(': ', 1)[1]}" for item in coding_mode_notes(root)]
            findings += [f"{path_rel}: {message}" for path_rel, message in method_findings(root)]
        if findings or notes:
            print("\n".join(findings + notes))
        return 1 if findings else 0

    if args.list:
        sys.stdout.write(cmd_list(project, area, root) + (cmd_path_rules(root) if area.name == "coding" else ""))
        return 0

    if args.id is not None:
        result = cmd_id(project, area, args.id, root)
        if result is None:
            print(f"rules.py: unknown id '{args.id}' for --area {area.name}", file=sys.stderr)
            return 1
        print(result)
        return 0

    sys.stdout.write(cmd_effective(project, area))
    return 0


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main(sys.argv[1:]))
