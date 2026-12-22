#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Mechanical half of the reconcile skill `act-doctor` — the cheap
#          checks that run after every update and on demand, without a model in the loop. Finds:
#            1. everything rules.py --validate already reports, for both areas (core, coding);
#            2. dead identifiers: an override/off of an R-/CR- ID that no longer exists in the
#               template, or that exists only in a `retired:` header field;
#            3. a switched-off coding set whose `use:` target is gone (rules.py --validate skips
#               disabled sets, so this is the one case it cannot see);
#            4. an override/off whose template text has changed since the project last looked at
#               it (tracked as a hash per ID in .act-lock.json § "overrides");
#            5. (info, not a finding) the list of currently effective overrides/off-switches;
#            6. broken references: `act:ref` comments under docs/, and — where they exist —
#               bridge files under .claude/agents|skills/ pointing at a missing .act/ file;
#            7. a script/agent/skill name under docs/ai/local/ or .claude/ that is not explained
#               by a generated skill copy, a role bridge, or the docs/ai/local/ overlay of the
#               matching .act/ file;
#            8. hook entries .act/bridges/settings.hooks.json defines that .claude/settings.json
#               is missing, or a template-generated entry .claude/settings.json still carries that
#               the bridge no longer defines (outdated or a duplicate left over from before the
#               merge fix) — only checked when "claude-code" is one of the project's configured
#               tools, per docs/ai/config.md.
#            9. .act/MANIFEST.json drift against the .act/ tree on disk, wherever a MANIFEST.json
#               exists to compare against — a project that hand-edited .act/ since its last
#               update, or the template's own checkout if its maintainer forgot `manifest.py
#               --write` before committing an .act/ change.
#           10. a short id (T<n>/B<n>/Q<n>) assigned to more than one entry file under
#               docs/ai/work/ or docs/ai/inbox/ — the merge-safety net for team work,
#               reusing entries.py's own scan (entries.find_duplicate_ids()) rather than repeating
#               it here; plus, from the same scan, an entry file that isn't valid UTF-8 at all
#               (entries.find_unreadable_entries()) — this template never lets a decode failure
#               abort a run, here or in entries.py itself.
#           11. an outdated config.md key: the single `language` still in place of
#               `language-chat`/`language-docs` — still read, one note to replace it.
#           12. an entry whose `status:` header value is none the mechanism knows (open, answered,
#               done) — e.g. translated along with the scaffold; board.py and the session start
#               count only those values (R-work-language).
#           13. a hook command or a `Bash(...)` permission entry in .claude/settings.json (and,
#               read-only, .claude/settings.local.json) that names a project script path which no
#               longer exists — left over after an adoption replaced the old template's scripts
#               (the old scripts are gone). Never touches either file, only reports.
#           14. an @-import Claude Code cannot follow from CLAUDE.md (relative to the
#               importing file, at most four hops, rules.resolve_imports), every rule file
#               under .act/rules/shared|orchestrator/ docs/ai/local/rules.md names but does not import,
#               and every checked coding set that does not load.
#           15. leftover files under docs/ai/questions/ (besides its own README.md) — questions
#               live in docs/ai/inbox/ (kind: question) since the one-inbox format; a project
#               someone still writes to at the old location with an older checkout falls here.
#           16. a role/tier whose recorded usage.py outcomes cross a threshold
#               raise proposed once 30 outcomes are recorded and 60%+ of the last 30 are reworked/escalated — a finding (with
#               --inbox an inbox question of its own with options, filed once and not again until
#               30 more outcomes are recorded), never a live change to docs/ai/config.md. A lower tier is never proposed: a run of
#               accepted outcomes says nothing about whether a cheaper tier would have done as well.
#           17. a git remote whose address points at the template repository (its repository name is
#               exactly `agentic-coding-template`, or equals the source in .act-lock.json) while the current
#               branch has no upstream: a plain `git push`/`git pull` then goes to the template, not
#               to the project's own repository. Reported only — removing the remote stays with the
#               owner (`git remote remove <name>`).
#          18. a skill description or body that breaks the pattern in .act/skills/README.md § "Writing
#               a skill description" (skills.py --check, lint_skill()): too long or short, no
#               trigger sentence, a summary of steps, a "When to use" heading, a long SKILL.md with
#               no references/ folder. In a project only its own skills (docs/ai/local/skills/) are
#               checked — it cannot fix a template skill; the template's own checkout checks all.
#          19. the frontmatter of skills (.act/skills/, docs/ai/local/skills/) and roles
#               (.act/bridges/agents/, docs/ai/local/agents/, generated .claude/agents/): a value a strict
#               YAML parser rejects or reads differently (unquoted ': ' or ' #', a reserved first
#               character), a missing `name`/`description`, a `name` that differs from its folder or
#               file, an invalid `tier`/`reasoning`/`tools`/`model`/`effort`, and a field or tool name
#               no known tool reads (reported like every finding: it counts and sets exit 1, and
#               may be a newer tool's field). In a project only its own skills/roles are checked; the
#               template's checkout checks all.
#          19b. a file under docs/ai/local/ whose counterpart under .act/ is gone (the template
#               renamed or removed it, so the override has no effect), with the most similar name
#               there; and an archive collection file (docs/ai/work/archive/<kind>-<YYYY-MM>.md) with
#               a code block that is never closed.
#          20. a `revisit: YYYY-MM-DD` line under a decision in docs/project/decisions.md or
#               docs/project/decisions/*.md whose date has passed (today is not yet due), or that is not
#               a valid date. Nothing for a decision without the line or with a future date.
#          21. worker rules that need more parts than there are SubagentStart hook entries
#               (rules.py worker_overflow_warning): the parts beyond the last entry never reach a
#               worker, so the named rule files need shortening. Nothing without the overflow.
#          22. the order of the project docs (R-docs-order, switch `docs-order` in docs/ai/config.md
#               § Checks: warn (default) | block (= warn) | off): a folder under docs/project/ with
#               five or more entries and no README.md, a file or subfolder its README.md does not
#               name (docs-index-missing); an index line of such a README.md whose path names
#               nothing (docs-index-stale); a dead relative link or `docs/project/...md` path in
#               docs/README.md and docs/project/ (docs-link-dead); a concept under
#               docs/project/concepts/ whose questions are all answered or gone, with no open one
#               (docs-concept-decided); a file under docs/project/ of about 300 lines or more
#               (docs-file-long; for architecture.md, coding_rules.md, decisions.md, glossary.md,
#               integrations.md and testing.md, which the template reads by their path, the message names
#               the way "keep the file as the entry file, parts in the folder of the same name"); one of
#               those files missing while the folder of the same name is there (docs-fixed-path-missing;
#               not for decisions.md, a decisions/ folder alone is read too); a line of more than 2,000
#               characters in one of them (docs-line-long; the message calls testing.md a file every worker reads
#               first and every other one a file the template reads by its path); a docs/README.md index line
#               pointing below a subfolder of docs/ (docs-index-deep). Nothing with the switch off.
#          23. the size of the always-loaded own rules (the sections marked `act:own-rules` in
#               docs/ai/local/rules.md and docs/project/coding_rules.md together, plus every file they
#               import with `@` from there, nested too, each once, inside the project and outside
#               `.act/`, only as deep as Claude Code loads from CLAUDE.md): one warning above the
#               budget `own-rules-budget` in docs/ai/config.md (default 6000 characters, `off` or `0`
#               skips it), with the characters, the budget, about 0.386 tokens per character and up to
#               five lines that read like history (a date, an entry identifier, "formerly ... since
#               ..."). Counted like any finding, never a block.
#          24. the working methods (`methods` in docs/ai/config.md, files in .act/methods/): an entry that
#               is no method name, a name no file backs (misspelled or removed), and a methods section in
#               docs/project/coding_rules.md that does not match the row — with the command that enters it
#               (rules.py --sync-methods).
#          25. the length of the entries under `## [Unreleased]` in CHANGELOG.md (switch
#               `changelog-length` in docs/ai/config.md § Checks: warn (default) | block (= warn) |
#               off): one warning when an entry (a `- ` item, its continuation lines joined with one
#               space, counted without the `- `) is over 250 characters, with the count and up to five
#               entries (first words, line, length). Nothing without a CHANGELOG.md, with `changelog`
#               set to `off` or `release-notes-only`, without an `[Unreleased]` section, or with the
#               switch off. The template's own checkout has no docs/ai/config.md, so the defaults
#               apply and its own CHANGELOG.md is checked too. Counted like any finding, never a block.
#          26. a local skill override (skill-shadow): a folder docs/ai/local/skills/<name>/ that holds at
#               least one file of .act/skills/<name>/ (same relative path) and has no key `skill:<name>`
#               in .act-lock.json § overrides — one finding per name; `--accept skill:<name>` records the
#               hash of the overridden template files, and a later change of those files is reported as
#               override-stale. A folder that only adds files, and an own skill, are no finding. The
#               switch `own-rules-review` in docs/ai/config.md § Checks (warn (default) | block (= warn) |
#               off) skips the shadow finding with `off`; stale reports are not affected. Never a block.
#          27. a reasoning value `none` left in a project file (reasoning-none): the Reasoning cell of
#               docs/ai/config.md § Roles and the `reasoning:` line of docs/ai/local/agents/*.md and
#               docs/ai/local/skills/*/SKILL.md. `none` is read as `default` (no effort line, the tool's
#               own level); one finding names every place, until the value is `default` or the finding
#               is accepted.
#          28. an answered question edited since the last commit (answered-edited): a `kind: question`
#               entry directly in docs/ai/inbox/ with `status: answered` or `done` whose text between
#               the header and the answer label (a line starting `**Answer:**`/`**Antwort:**`), or whose
#               answer, differs from HEAD; text appended to the answer does not count, nor do line endings
#               or trailing spaces. No finding without git, without the file or the label in HEAD. A hint
#               only, never a block.
#          29. a tool copy of a project's own skill (docs/ai/local/skills/) that differs from both its
#               source and its recorded hash — edited by hand, so neither the session start nor an
#               update refreshes it (own-copy-drift; a template skill's override copy reads "skill copy").
#          30. an open inbox entry that is stale (inbox-stale): its heading or header names a task, backlog
#               or question id that is archived (any file under docs/ai/work/archive/, monthly files
#               included) or has `status: done`; or it is a `kind: report` older than `inbox-stale` days
#               (docs/ai/config.md § Inbox, default 14, `off` or `0` skips both parts), counted from
#               its `updated:` field when it has one, else `created:`. A hint only, never a block.
#          31. settings the installed scaffold `.act/skeleton/config.md` has and docs/ai/config.md lacks
#               (config-scaffold): a whole section or single rows, found by key and by the section's
#               `<!-- act:<name> -->` mark, never by heading words (a translated config.md has no gap).
#               Reported once per scaffold state: `.act-local/config-scaffold.json` holds the sha256 of
#               the scaffold text; while it matches, no finding. With --inbox one task for the assistant lists the gaps
#               with their default values, then the marker is written; a plain run writes nothing. The gaps
#               are not part of the journal entry. Nothing without docs/ai/config.md or the scaffold.
#          32. what the "Open" section (`## Open` / `## Offen`, in the part after the last `---`) of an open task or
#               backlog item says, two notes and never a block: it names an entry id (T/B/Q/U + number) that is
#               archived (any file under docs/ai/work/archive/, monthly files included) or has `status: done`
#               (entry-waits-done; ids in the history above it are not looked at); or the header says
#               `decision: open` (a task always, a backlog item only with `inbox-decisions: immediate`, the
#               default) and the section names no inbox question that exists with `status: open`
#               (decision-no-question).
#          33. the project's own Claude Code memory (R-work-memory), two notes and never a block, read only:
#               `~/.claude/projects/<the project folder with every character outside [A-Za-z0-9] written
#               as `-`>/memory/*.md` (`Path.home()`). An entry whose backticked project-relative file path,
#               `.py` script name or rule id (`R-...`) no longer exists in the project (memory-dead-ref:
#               paths and scripts by lookup in the project, rule ids among the template's, a package's and
#               those in the project's own rule files; absolute, home and parent-relative paths, globs and
#               placeholders are not looked at), and a count line when the folder has more than 50 entries
#               (memory-size: the files besides MEMORY.md, plus the list items of MEMORY.md that link to no
#               file). The folder is read only when `outside-root-allow` in docs/ai/config.md has an entry
#               that covers it (`~/.claude/projects`, ` (read)` behind it or not); otherwise the check skips
#               it without a word. Nothing is ever written there. With --inbox the notes go into the journal entry.
#          34. an open task, backlog item, question or todo whose newest date is older than `entries-stale` days
#               (entries-stale; docs/ai/config.md § Inbox, default 60, `off` or `0` skips it): the latest of its
#               `created:`, `updated:`, the dated lines of its history section and, for a task, the last state line
#               in .act-local/state/. Skipped: an entry whose Open section names a date from today on, or the id of
#               another open entry in backticks. The ten oldest are listed, plus a total line. A hint only, never a block.
#          35. on Windows, the project's one Git Bash mirror path exists (`D:\dev\x\proj` -> `D:\d\dev\x\proj`;
#               git-bash-mirror): a program creates it when it gets the Git Bash form `/d/...` inside file
#               content, a heredoc or inline code. Only that one path is looked up. A hint only, never a
#               block; nothing is deleted.
#          Finding 6's `act:ref` scan skips fenced code blocks and inline code spans (D2) — those
#          markers are illustration, not a live reference, and used to be reported as broken.
#          The content-based half of the reconcile skill (contradictions, near-duplicate rules,
#          the template-vs-project cross-check after an update) is a separate, model-driven step
#          and out of scope here. Stdlib only.
#
# Usage:
#   python .act/scripts/doctor.py                  # run every check, human-readable output
#   python .act/scripts/doctor.py --target <dir>    # same, against <dir> instead of this project
#   python .act/scripts/doctor.py --json            # same, as one JSON object on stdout
#   python .act/scripts/doctor.py --inbox            # also write the findings without a decision as one
#                                                     # journal entry docs/ai/work/ledger/<YYYY-MM-DD>-
#                                                     # doctor-findings.md, only when the set of findings
#                                                     # changed since the last run (the hash is in
#                                                     # .act-local/doctor-report-state.json; an unchanged
#                                                     # set says so and writes nothing; no inbox report),
#                                                     # one question per group of findings with a choice
#                                                     # (own-rules-size, docs-file-long, the other
#                                                     # docs-order kinds) instead of those findings (a group
#                                                     # with no question now is one line in the journal
#                                                     # entry),
#                                                     # and one question per new tier proposal (16) that
#                                                     # holds the role's numbers; no question about a check
#                                                     # that refused workers (usage.py counts every refusal
#                                                     # silently): an open, unanswered one of an earlier
#                                                     # version (slug worker-refusals-<check>) is closed
#                                                     # with a note and archived, and where the counts do
#                                                     # not go out with the feedback the console output
#                                                     # names them in one line
#                                                     # and one question each for a role given the same
#                                                     # rework reason (edge-case, assignment, decision) at
#                                                     # least 3 times in 7 days (slug rework-reasons,
#                                                     # memory .act-local/rework-proposals.json) and for
#                                                     # auto-mode blocks, at least 3 in 7 days (slug
#                                                     # auto-mode-denials, .act-local/denial-proposals.json)
#   python .act/scripts/doctor.py --accept ID [...]  # record ID's current template text as the
#                                                     # accepted baseline (clears finding 4 for it);
#                                                     # ID may be skill:<name> for a local skill override
#   python .act/scripts/doctor.py --accept-all       # same, for every stale override/off found
#
# Output format:
#   Default: findings grouped by kind, one "<path>:<line>: <message>" (or "<path>: <message>" if
#     there is no single line) per finding, followed by the effective-overrides list (info, not
#     counted as a finding) and a closing count line.
#   --json: {"findings": [...], "effective_overrides": [...], "counts": {...}}, each finding as
#     {"path", "line", "kind", "message"}.
#   Exit 0 with no findings, 1 with at least one finding, 2 on a fatal error (no .act/ found, a
#   required project file missing entirely) — never a traceback.

from __future__ import annotations

import argparse
import contextlib
import difflib
import fnmatch
import hashlib
import io
import json
import os
import posixpath
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import actlib
import entries
import frontmatter
import init
import manifest as manifest_mod
import rules
import script_docs
import settings_load
import skills
import tiers
import package_load
import unit_copies


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------

@dataclass
class Finding:
    path: str
    line: Optional[int]
    kind: str
    message: str
    # What stays the same from one day to the next: the message without the day counts a check renders into it. Empty:
    # the message itself is the identity. Only the journal entry's change detection reads it.
    stable: str = ""

    def identity(self) -> tuple[str, str, int, str]:
        return (self.kind, self.path, -1 if self.line is None else self.line, self.stable or self.message)

    def render(self) -> str:
        if self.line is not None:
            return f"{self.path}:{self.line}: {self.message}"
        return f"{self.path}: {self.message}"

    def as_dict(self) -> dict:
        return {"path": self.path, "line": self.line, "kind": self.kind, "message": self.message}


@dataclass
class EffectiveOverride:
    id: str
    area: str
    kind: str  # "off" or "replaces"
    path: str
    line: int


KIND_LABELS: dict[str, str] = {
    "validate": "Schema and set/group references (rules.py --validate)",
    "import": "Rule files Claude Code does not load (rules.py --imports)",
    "dead-id": "Dead identifiers (overridden/off, but gone from the template)",
    "use-missing": "Switched-off rule set with a missing target",
    "override-stale": "Overridden rule or skill whose template text has changed",
    "ref-missing": "Broken references",
    "duplicate-unit": "Duplicate scripts/agents/skills",
    "own-copy-drift": "Tool copies of an own skill that differ from both their source and their recorded hash",
    "duplicate-id": "Duplicate entry ids (task/backlog/question/todo)",
    "entry-unreadable": "Entry files that cannot be read as UTF-8",
    "orphan-file": "Files in the inbox or concept folder that no Markdown file under docs/ links",
    "override-orphan": "Override files under docs/ai/local/ whose template counterpart under .act/ is gone",
    "skill-shadow": "Local skills that override a template skill of the same name, not yet kept (own-rules-review)",
    "archive-fence": "Archive collection files with a code block that is never closed",
    "hook": "Missing hook entries",
    "settings-script": "Hook/permission entries pointing at a missing script",
    "manifest": ".act/MANIFEST.json drift",
    "script-docs": ".act/scripts/README.md out of date (script_docs.py)",
    "unknown-tool": "Unknown tool id(s) in docs/ai/config.md (`tools`)",
    "config-key": "Outdated keys in docs/ai/config.md",
    "config-value": "Invalid values in docs/ai/config.md",
    "methods": "Working methods (`methods` in docs/ai/config.md) that are unknown or not entered in the coding rules",
    "coding-copies": "Path-bound copies of coding sets (.claude/rules/act-*.md, .github/instructions/act-*) that are missing, outdated, changed by hand or no longer called for",
    "status-value": "Unknown `status:` values in entry headers",
    "legacy-questions-dir": "docs/ai/questions/ still in use (obsolete since the one-inbox format)",
    "local-risky-frontmatter": "Hand-written own role/skill with elevated-permission frontmatter keys",
    "tier-proposal": "Tier proposals from worker outcomes (R-role-outcome)",
    "template-remote": "Git remote pointing at the template while the branch has no upstream",
    "git-bash-mirror": "Git Bash mirror path of the project folder exists (a program wrote a `/<drive>/...` path)",
    "skill-lint": "Skill descriptions or bodies that break the writing pattern (skills.py --check)",
    "frontmatter-yaml": "Skill/role frontmatter that is not valid YAML",
    "frontmatter-field": "Skill/role frontmatter with missing, mismatched or invalid fields",
    "frontmatter-unknown": "Skill/role frontmatter fields or tool names no known tool reads (maybe newer than this check)",
    "revisit-due": "Decisions whose `revisit:` date has passed",
    "revisit-invalid": "Decisions with a `revisit:` line that is not a YYYY-MM-DD date",
    "worker-rules": "Worker rules that do not fit into the SubagentStart hook entries",
    "docs-index-missing": "Project docs without an index line (or a folder without README.md)",
    "docs-index-stale": "Index lines of a project docs README.md that name nothing",
    "docs-link-dead": "Dead relative links and paths in the project docs",
    "docs-file-long": "Project docs files of about 300 lines or more (split into a folder)",
    "docs-index-deep": "docs/README.md index lines that point below a subfolder of docs/",
    "docs-fixed-path-missing": "Project docs files the template reads by path that are missing beside their folder",
    "docs-line-long": "Lines of over 2,000 characters in a project docs file the template reads by path",
    "docs-concept-decided": "Concepts whose questions are all answered (archive once built)",
    "own-rules-size": "Always-loaded own rules over the size budget (own-rules-budget)",
    "changelog-length": "Changelog entries under [Unreleased] over the length limit (changelog-length)",
    "reasoning-none": "Project files that still carry the reasoning value `none` (read as `default`)",
    "answered-edited": "Answered questions whose text or answer changed since the last commit",
    "inbox-stale": "Open inbox entries that name a done or archived entry, and open reports past their age limit (inbox-stale)",
    "entries-stale": "Open tasks, backlog items, questions and todos with no dated sign of life for a long time (entries-stale)",
    "entry-waits-done": "Open tasks and backlog items whose Open section names a done or archived entry",
    "decision-no-question": "Open decisions (decision: open) whose Open section names no open inbox question",
    "package-settings": "Package settings blocks in docs/ai/config.md whose package has no entry in the lock",
    "package-broken": "Packages in the lock that do not load (folder missing or different from the lock)",
    "package-version": "Packages that need a newer template than the installed one",
    "package-unit-twice": "Units (skill, role, rule ...) that more than one package brings",
    "package-copy": "Package copies that differ from what loading the packages gives",
    "config-scaffold": "Settings of the scaffold config.md that docs/ai/config.md lacks",
    "memory-dead-ref": "Entries of the project's own Claude Code memory that name a file, script or rule the project no longer has",
    "memory-size": "The project's own Claude Code memory holds more than 50 entries",
}
KIND_ORDER = list(KIND_LABELS)

# German counterpart of KIND_LABELS, same keys — used only for the journal entry *written under docs/*
# (journal_text(), R-work-language via actlib.localized()); the console printer (_print_report)
# stays in KIND_LABELS' own English regardless of `language-docs`, since terminal output is not a
# file under docs/ and so outside that rule's scope.
KIND_LABELS_DE: dict[str, str] = {
    "validate": "Schema- und Satz-/Gruppenverweise (rules.py --validate)",
    "import": "Regeldateien, die Claude Code nicht lädt (rules.py --imports)",
    "dead-id": "Tote Kennungen (überschrieben/aus, aber aus der Vorlage verschwunden)",
    "use-missing": "Abgewählter Regelsatz mit fehlendem Ziel",
    "override-stale": "Überschriebene Regeln oder Skills, deren Vorlagentext sich geändert hat",
    "ref-missing": "Kaputte Verweise",
    "duplicate-unit": "Doppelte Scripte/Agenten/Skills",
    "own-copy-drift": "Werkzeugkopien eines eigenen Skills, die weder ihrer Quelle noch ihrem festgehaltenen Hash entsprechen",
    "duplicate-id": "Doppelte Eintragskennungen (Aufgabe/Backlog/Frage)",
    "entry-unreadable": "Eintragsdateien, die sich nicht als UTF-8 lesen lassen",
    "orphan-file": "Dateien in Inbox oder Konzeptordner, auf die keine Markdown-Datei unter docs/ verweist",
    "override-orphan": "Override-Dateien unter docs/ai/local/, deren Gegenstück der Vorlage unter .act/ fehlt",
    "skill-shadow": "Lokale Skills, die einen Vorlagen-Skill gleichen Namens überschreiben und noch nicht behalten sind (own-rules-review)",
    "archive-fence": "Sammeldateien des Archivs mit einem Codeblock, der nie geschlossen wird",
    "hook": "Fehlende Hook-Einträge",
    "settings-script": "Hook-/Berechtigungseinträge, die auf ein fehlendes Script zeigen",
    "manifest": ".act/MANIFEST.json weicht ab",
    "script-docs": ".act/scripts/README.md veraltet (script_docs.py)",
    "unknown-tool": "Unbekannte Werkzeugkennung(en) in docs/ai/config.md (`tools`)",
    "config-key": "Veraltete Schlüssel in docs/ai/config.md",
    "config-value": "Ungültige Werte in docs/ai/config.md",
    "methods": "Arbeitsmuster (`methods` in docs/ai/config.md), die unbekannt oder nicht in den Coding-Regeln eingetragen sind",
    "coding-copies": "Pfadgebundene Kopien von Coding-Sätzen (.claude/rules/act-*.md, .github/instructions/act-*), die fehlen, veraltet, von Hand geändert oder nicht mehr gewollt sind",
    "status-value": "Unbekannte `status:`-Werte in Eintragsköpfen",
    "legacy-questions-dir": "docs/ai/questions/ noch in Gebrauch (überholt seit dem Ein-Postfach-Format)",
    "local-risky-frontmatter": "Handgeschriebene eigene Rolle/Skill mit Frontmatter-Schlüsseln erhöhter Berechtigung",
    "tier-proposal": "Stufenvorschläge aus Worker-Ergebnissen (R-role-outcome)",
    "template-remote": "Git-Remote zeigt auf die Vorlage, obwohl der Branch keinen Upstream hat",
    "git-bash-mirror": "Git-Bash-Spiegelpfad des Projektordners existiert (ein Programm hat einen `/<Laufwerk>/...`-Pfad angelegt)",
    "skill-lint": "Skill-Beschreibungen oder -Rümpfe, die das Schreibmuster verletzen (skills.py --check)",
    "frontmatter-yaml": "Skill-/Rollen-Frontmatter, das kein gültiges YAML ist",
    "frontmatter-field": "Skill-/Rollen-Frontmatter mit fehlenden, abweichenden oder ungültigen Feldern",
    "frontmatter-unknown": "Skill-/Rollen-Frontmatter-Felder oder Werkzeugnamen, die kein bekanntes Werkzeug liest (evtl. neuer als diese Prüfung)",
    "revisit-due": "Entscheidungen, deren `revisit:`-Datum verstrichen ist",
    "revisit-invalid": "Entscheidungen mit einer `revisit:`-Zeile, die kein Datum JJJJ-MM-TT ist",
    "worker-rules": "Worker-Regeln, die nicht in die SubagentStart-Hook-Einträge passen",
    "docs-index-missing": "Projektdoku ohne Indexzeile (oder Ordner ohne README.md)",
    "docs-index-stale": "Indexzeilen eines README.md der Projektdoku, die nichts benennen",
    "docs-link-dead": "Tote relative Verweise und Pfade in der Projektdoku",
    "docs-file-long": "Dateien der Projektdoku ab etwa 300 Zeilen (in einen Ordner aufteilen)",
    "docs-index-deep": "Indexzeilen in docs/README.md, die unter einen Unterordner von docs/ zeigen",
    "docs-fixed-path-missing": "Dateien der Projektdoku, die die Vorlage über ihren Pfad liest und die neben ihrem Ordner fehlen",
    "docs-line-long": "Zeilen über 2.000 Zeichen in einer Datei der Projektdoku, die die Vorlage über ihren Pfad liest",
    "docs-concept-decided": "Konzepte, deren Fragen alle beantwortet sind (archivieren, sobald gebaut)",
    "own-rules-size": "Immer geladene eigene Regeln über dem Größenbudget (own-rules-budget)",
    "changelog-length": "Changelog-Einträge unter [Unreleased] über der Längengrenze (changelog-length)",
    "reasoning-none": "Projektdateien, die noch den Reasoning-Wert `none` tragen (gelesen als `default`)",
    "answered-edited": "Beantwortete Fragen, deren Text oder Antwort sich seit dem letzten Commit geändert hat",
    "inbox-stale": "Offene Inbox-Einträge, die einen erledigten oder archivierten Eintrag nennen, und offene Berichte über der Altersgrenze (inbox-stale)",
    "entries-stale": "Offene Aufgaben, Backlog-Einträge, Fragen und Todos ohne datiertes Lebenszeichen seit langer Zeit (entries-stale)",
    "entry-waits-done": "Offene Aufgaben und Backlog-Einträge, deren Abschnitt Offen einen erledigten oder archivierten Eintrag nennt",
    "decision-no-question": "Offene Entscheidungen (decision: open), deren Abschnitt Offen keine offene Inbox-Frage nennt",
    "package-settings": "Einstellungsblöcke eines Pakets in docs/ai/config.md, das keinen Lock-Eintrag hat",
    "package-broken": "Pakete im Lock, die nicht laden (Ordner fehlt oder weicht vom Lock ab)",
    "package-version": "Pakete, die eine neuere Vorlage brauchen als die installierte",
    "package-unit-twice": "Einheiten (Skill, Rolle, Regel ...), die mehr als ein Paket mitbringt",
    "package-copy": "Paketkopien, die von dem abweichen, was das Laden der Pakete ergibt",
    "config-scaffold": "Einstellungen aus dem Gerüst von config.md, die docs/ai/config.md fehlen",
    "memory-dead-ref": "Einträge im eigenen Claude-Code-Gedächtnis des Projekts, die eine Datei, ein Script oder eine Regel nennen, die es im Projekt nicht mehr gibt",
    "memory-size": "Das eigene Claude-Code-Gedächtnis des Projekts hat mehr als 50 Einträge",
}


def _kind_label(kind: str, language: str) -> str:
    """The heading text for `kind` in the docs/ journal entry (journal_text()), picked by `language`
    (`language-docs`) via actlib.localized() — KIND_LABELS' own English for any language that
    resolves to it, KIND_LABELS_DE for German."""
    return actlib.localized(language, KIND_LABELS[kind], KIND_LABELS_DE[kind])


_rel = actlib.rel_posix


# ---------------------------------------------------------------------------
# 1. rules.py --validate, both areas — also hands back the parsed project files, reused below
# ---------------------------------------------------------------------------

def _parse_area(root: Path, area: rules.Area) -> Optional[rules.ProjectFile]:
    path = root / area.project_file
    if not path.is_file():
        return None
    try:
        return rules.parse_project_file(path, area)
    except (OSError, UnicodeDecodeError):
        return None


def check_validate(root: Path, project: rules.ProjectFile, area: rules.Area) -> list[Finding]:
    findings = rules.cmd_validate(project, area, root)
    out = []
    for line in findings:
        # rules.py already renders "<path>:<line>: <message>" — split it back apart so it fits
        # the same Finding shape as every other check instead of carrying a second string format.
        head, _, message = line.partition(": ")
        file_part, _, line_no = head.rpartition(":")
        try:
            line_int: Optional[int] = int(line_no)
        except ValueError:
            file_part, line_int = head, None
        out.append(Finding(path=file_part, line=line_int, kind="validate", message=message))
    return out


# ---------------------------------------------------------------------------
# 2 + 4 + 5. Dead identifiers, stale overrides, effective-overrides list
# ---------------------------------------------------------------------------

@dataclass
class TemplateCorpus:
    ids: dict[str, tuple[Path, str]]        # id -> (source file, origin)
    retired: dict[str, list[Path]]          # id -> files whose header lists it as retired
    groups: dict[str, rules.TemplateGroup]  # id -> the group itself, for hashing its body
    unreadable: list[tuple[Path, str]] = field(default_factory=list)  # (file, reason): present, but not readable UTF-8


def _read_retired_ids(path: Path) -> list[str]:
    """The comma-separated `retired:` header field of a template set file — IDs the file used to
    define but no longer does. Mirrors the header section rules.parse_template_set() scans:
    everything before the first '## `ID`' heading."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    for raw in lines:
        if rules.RE_HEADING.match(raw):
            break
        match = rules.RE_HEADER_FIELD.match(raw.strip())
        if match and match.group("key").lower() == "retired":
            return [part.strip() for part in match.group("value").split(",") if part.strip()]
    return []


def _template_files(root: Path, area_name: str) -> list[tuple[Path, str]]:
    """Every rule-set file the template currently ships for `area_name` ("core" ->
    .act/rules/**/*.md, "coding" -> .act/coding/*.md), local override preferred over the template
    default — the same precedence actlib.resolve() uses everywhere else."""
    act_dir = root / ".act"
    template_glob = sorted((act_dir / "rules").rglob("*.md")) if area_name == "core" \
        else sorted([*(act_dir / "coding").glob("*.md"),
                     *(p for p in (act_dir / rules.METHODS_DIR).glob("*.md") if p.stem.lower() != "readme")])
    out: list[tuple[Path, str]] = []
    seen_rel: set[str] = set()
    for path in template_glob:
        rel = path.relative_to(act_dir).as_posix()
        if rel in seen_rel:
            continue
        seen_rel.add(rel)
        resolved = actlib.resolve(rel)
        if resolved:
            out.append(resolved)
    return out


def _build_corpus(root: Path, area_name: str) -> TemplateCorpus:
    ids: dict[str, tuple[Path, str]] = {}
    retired: dict[str, list[Path]] = {}
    groups: dict[str, rules.TemplateGroup] = {}
    unreadable: list[tuple[Path, str]] = []
    for path, origin in _template_files(root, area_name):
        try:
            tset = rules.parse_template_set(path, origin)
        except (OSError, UnicodeDecodeError) as exc:
            unreadable.append((path, f"{exc.__class__.__name__}: {exc}"))
            continue
        for gid, group in tset.groups.items():
            ids.setdefault(gid, (path, origin))
            groups.setdefault(gid, group)
        for rid in _read_retired_ids(path):
            retired.setdefault(rid, []).append(path)
    return TemplateCorpus(ids=ids, retired=retired, groups=groups, unreadable=unreadable)


def _off_and_override_entries(project: rules.ProjectFile) -> list[tuple[str, int, str]]:
    """(id, line, kind) for every group the project has switched off — its own checkbox
    unchecked, or the whole set containing it switched off — and every `replaces` override. This
    is the set of IDs findings 2/4 and info 5 care about; `replaces` wins the label if a project
    both unchecks and replaces the same ID (replacing implies switching off)."""
    seen: dict[str, tuple[int, str]] = {}
    for pset in project.sets:
        for gid, group in pset.groups.items():
            if not pset.enabled or not group.enabled:
                seen.setdefault(gid, (group.line, "off"))
    for override in project.overrides:
        seen[override.id] = (override.line, "replaces")
    return [(gid, line, kind) for gid, (line, kind) in sorted(seen.items())]


def check_dead_and_stale(
    root: Path, project: rules.ProjectFile, area: rules.Area, area_name: str,
    accept_ids: set[str], accept_all: bool,
) -> tuple[list[Finding], list[EffectiveOverride], dict[str, str], set[str]]:
    """Returns (findings, effective overrides still valid, candidate hashes for the lock file, ids whose recorded
    baseline stays untouched) —
    the hashes are collected here but written once for both areas together by the caller, so a
    single .act-lock.json write covers the whole run."""
    corpus = _build_corpus(root, area_name)
    # Kept apart from the corpus: other readers of the corpus (the settings import) mean the template by it.
    package_rules = rules.package_rule_ids(root, area_name)
    project_rel = _rel(project.path, root)
    findings: list[Finding] = []
    effective: list[EffectiveOverride] = []
    candidates: dict[str, str] = {}
    keep: set[str] = set()

    for bad_path, reason in corpus.unreadable:
        findings.append(Finding(
            path=_rel(bad_path, root), line=None, kind="validate",
            message=f"rule set file cannot be read as UTF-8 ({reason}); its rules are not checked",
        ))

    for gid, line, kind in _off_and_override_entries(project):
        if gid in corpus.ids:
            effective.append(EffectiveOverride(id=gid, area=area_name, kind=kind, path=project_rel, line=line))
            body = corpus.groups[gid].body
            candidates[gid] = hashlib.sha256(body.encode("utf-8")).hexdigest()
        elif gid in package_rules:
            # a rule an active package brings: replaced or switched off like a template rule, with the same baseline
            effective.append(EffectiveOverride(id=gid, area=area_name, kind=kind, path=project_rel, line=line))
            candidates[gid] = hashlib.sha256(package_rules[gid][1].body.encode("utf-8")).hexdigest()
        elif rules.package_rule_unloaded(root, area_name, gid):
            # its package is recorded but its rule file is missing or differs (package-broken reports that): not
            # dead, and the recorded baseline stays as it is
            keep.add(gid)
        elif gid in corpus.retired:
            sources = ", ".join(_rel(p, root) for p in corpus.retired[gid])
            findings.append(Finding(
                path=project_rel, line=line, kind="dead-id",
                message=f"`{gid}` is retired in the template (see {sources}) — this {kind} has no effect",
            ))
        else:
            findings.append(Finding(
                path=project_rel, line=line, kind="dead-id",
                message=f"`{gid}` no longer exists in the template or an active package — this {kind} has no effect",
            ))

    return findings, effective, candidates, keep


SKILL_KEY_PREFIX = "skill:"
UNKNOWN_SKILLS = "*"  # stands in `unreadable` for "the local skills folder could not be listed"
_REPORTED_READ_ERRORS: set[str] = set()


def _report_read_error(message: str) -> None:
    """Prints a read error once per run, however often the skill folders are scanned."""
    if message not in _REPORTED_READ_ERRORS:
        _REPORTED_READ_ERRORS.add(message)
        print(message, file=sys.stderr)


def skill_overrides(root: Path) -> tuple[dict[str, tuple[list[str], str]], set[str]]:
    """Local skill overrides: name -> (sorted posix paths below the skill folder that exist in both
    docs/ai/local/skills/<name>/ and .act/skills/<name>/, sha256 of the template-side files). The hash
    feeds `path + NUL + file bytes + NUL` per path. A local folder that only adds files no template
    file matches is no override and is left out, as is an own skill (no template folder of that name).
    The second value names the skills whose files could not be read (UNKNOWN_SKILLS when the local skills
    folder itself could not be listed): they are not checked, but a baseline recorded for them is kept."""
    unreadable: set[str] = set()
    local = root / "docs" / "ai" / "local" / "skills"
    template = root / ".act" / "skills"
    found: dict[str, tuple[list[str], str]] = {}
    if not local.is_dir() or not template.is_dir():
        return found, unreadable
    try:
        folders = sorted(p for p in local.iterdir() if p.is_dir())
    except OSError as exc:
        _report_read_error(f"doctor.py: cannot list docs/ai/local/skills ({type(exc).__name__}: {exc}); "
                           f"local skill overrides not checked")
        unreadable.add(UNKNOWN_SKILLS)
        return found, unreadable
    for folder in folders:
        base = template / folder.name
        if not base.is_dir():
            continue
        try:
            shared = sorted(
                f.relative_to(folder).as_posix() for f in folder.rglob("*")
                if f.is_file() and "__pycache__" not in f.parts and (base / f.relative_to(folder)).is_file()
            )
        except OSError as exc:
            _report_read_error(f"doctor.py: cannot list docs/ai/local/skills/{folder.name} "
                               f"({type(exc).__name__}: {exc}); skill override not checked")
            unreadable.add(folder.name)
            continue
        if not shared:
            continue
        digest = hashlib.sha256()
        try:
            for rel in shared:
                digest.update(rel.encode("utf-8") + b"\0" + (base / rel).read_bytes() + b"\0")
        except OSError as exc:
            _report_read_error(f"doctor.py: cannot read template skill file .act/skills/{folder.name}/{rel} "
                               f"({type(exc).__name__}: {exc}); skill override not checked")
            unreadable.add(folder.name)
            continue
        found[folder.name] = (shared, digest.hexdigest())
    return found, unreadable


def own_rules_review_mode(root: Path) -> str:
    """The `own-rules-review` switch: off | warn | block; a missing or invalid value means warn."""
    value = _config_word(root, "own-rules-review", "warn")
    return value if value in ("off", "warn", "block") else "warn"


class UnknownAcceptId(Exception):
    """`--accept` named rule ids with no override, no off entry and no recorded baseline."""

    def __init__(self, ids: list[str]) -> None:
        super().__init__(", ".join(ids))
        self.ids = ids


def apply_override_hashes(
    root: Path, candidates: dict[str, tuple[str, str, int]], accept_ids: set[str], accept_all: bool,
    keep_ids: Optional[set[str]] = None,
) -> list[Finding]:
    """`candidates` maps id -> (new_hash, project_path, project_line). Compares against the
    baseline recorded in .act-lock.json § "overrides"; a first sighting is recorded silently, a
    changed hash becomes a finding unless the ID is accepted this run, in which case the new hash
    replaces the baseline instead. One lock write for the whole run."""
    lock = actlib.read_lock()
    recorded: dict[str, str] = dict(lock.get("overrides") or {})
    # Only IDs still overridden keep their baseline: a dropped and later re-added override
    # starts from a fresh sighting instead of being reported as stale.
    skills, unreadable = skill_overrides(root)
    review = own_rules_review_mode(root)
    to_write = {gid: h for gid, h in recorded.items()
                if gid in candidates or gid in (keep_ids or ()) or (gid.startswith(SKILL_KEY_PREFIX)
                    and (gid[len(SKILL_KEY_PREFIX):] in skills or gid[len(SKILL_KEY_PREFIX):] in unreadable
                         or UNKNOWN_SKILLS in unreadable))}
    findings: list[Finding] = []
    unknown = sorted(g for g in accept_ids if not g.startswith(SKILL_KEY_PREFIX)
                     and g not in candidates and g not in recorded)
    if unknown:
        raise UnknownAcceptId(unknown)

    def stale(gid: str, project_path: str, project_line: Optional[int]) -> Finding:
        return Finding(
            path=project_path, line=project_line, kind="override-stale",
            message=f"`{gid}` — template text changed since this override/off was recorded: check whether the "
                    f"new template text makes it unnecessary (then delete the override or the off), else run "
                    f"`doctor.py --accept {gid}` once reviewed",
        )

    for gid, (new_hash, project_path, project_line) in sorted(candidates.items()):
        old_hash = recorded.get(gid)
        if old_hash is None:
            to_write[gid] = new_hash
            continue
        if old_hash == new_hash:
            continue
        if accept_all or gid in accept_ids:
            to_write[gid] = new_hash
            continue
        findings.append(stale(gid, project_path, project_line))

    for name, (_, new_hash) in sorted(skills.items()):
        gid = f"{SKILL_KEY_PREFIX}{name}"
        folder = f"docs/ai/local/skills/{name}"
        old_hash = recorded.get(gid)
        if old_hash is None:
            # Keeping a shadow is a per-name decision: only an explicit --accept <id> records it.
            if gid in accept_ids:
                to_write[gid] = new_hash
            elif review != "off":
                findings.append(Finding(
                    path=folder, line=None, kind="skill-shadow",
                    message=f"local skill `{name}` overrides the template skill of the same name "
                            f"(`{folder}/` wins over `.act/skills/{name}/`): keep it with "
                            f"`doctor.py --accept {gid}`, or delete the local folder to use the template's",
                ))
        elif old_hash != new_hash:
            if accept_all or gid in accept_ids:
                to_write[gid] = new_hash
            else:
                findings.append(stale(gid, folder, None))

    if to_write != recorded:
        actlib.write_lock({"overrides": to_write})
    return findings


# ---------------------------------------------------------------------------
# 3. Switched-off coding set with a missing target (rules.py --validate skips disabled sets)
# ---------------------------------------------------------------------------

def check_disabled_use_missing(root: Path, project: rules.ProjectFile) -> list[Finding]:
    project_rel = _rel(project.path, root)
    findings = []
    for pset in project.sets:
        if pset.enabled:
            continue  # the enabled case is already covered by rules.py --validate
        try:
            found = rules.resolve_template_set(pset)
        except (OSError, UnicodeDecodeError) as exc:
            findings.append(Finding(
                path=project_rel, line=pset.line, kind="use-missing",
                message=f"switched-off use: target cannot be read: {pset.path} ({exc.__class__.__name__}: {exc})",
            ))
            continue
        if found is None:
            findings.append(Finding(
                path=project_rel, line=pset.line, kind="use-missing",
                message=f"switched-off use: target not found: {pset.path}",
            ))
    return findings


# ---------------------------------------------------------------------------
# 6. Broken references — act:ref comments under docs/, bridge files under .claude/
# ---------------------------------------------------------------------------

RE_ACT_REF = re.compile(r"<!--\s*act:ref\s+(?P<target>\S+)\s*-->")
RE_ACT_PATH = re.compile(r"\.act/[\w.\-/]+\.md")
RE_FENCE = re.compile(r"^(`{3,}|~{3,})")
RE_INLINE_CODE = re.compile(r"(`+).*?\1")


RE_RULE_ID_HEADING = re.compile(r"^#{1,6}\s+`([\w-]+)`")


def _rule_ids_in_file(path: Path) -> set[str]:
    """IDs defined by `## \\`R-name\\` — ...`-style headings in a rules/coding-rules file (the
    convention used across `.act/rules/` and `.act/coding/`)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return set()
    ids: set[str] = set()
    for line in text.splitlines():
        match = RE_RULE_ID_HEADING.match(line)
        if match:
            ids.add(match.group(1))
    return ids


def _target_exists(root: Path, target: str) -> bool:
    base, _, anchor = target.partition("#")
    if base.startswith(".act/"):
        found = actlib.resolve(rules.strip_template_prefix(base))
        if found is None:
            return False
        resolved = found[0]
    else:
        resolved = root / base
        if not resolved.is_file():
            return False
    if anchor and resolved.suffix == ".md":
        return anchor in _rule_ids_in_file(resolved)
    return True


def _inline_code_ranges(line: str) -> list[tuple[int, int]]:
    """Start/end offsets of every backtick-delimited inline code span on `line` — approximate
    CommonMark (a run of N backticks, non-greedy content, the same run length to close), good
    enough to tell an example marker inside `` `...` `` apart from a live one (D2)."""
    return [match.span() for match in RE_INLINE_CODE.finditer(line)]


def check_act_refs(root: Path) -> list[Finding]:
    docs_dir = root / "docs"
    if not docs_dir.is_dir():
        return []
    findings = []
    for path in sorted(docs_dir.rglob("*.md")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        in_fence = False
        fence_char = ""
        fence_len = 0
        for i, line in enumerate(lines, start=1):
            fence_match = RE_FENCE.match(line.strip())
            if fence_match:
                marker = fence_match.group(1)
                char, length = marker[0], len(marker)
                if not in_fence:
                    in_fence, fence_char, fence_len = True, char, length
                elif char == fence_char and length >= fence_len:
                    in_fence, fence_char, fence_len = False, "", 0
                continue  # a fence delimiter line never carries a marker itself
            if in_fence:
                continue
            code_ranges = _inline_code_ranges(line)
            for match in RE_ACT_REF.finditer(line):
                if any(start <= match.start() < end for start, end in code_ranges):
                    continue  # inside an inline code span — example, not a live reference
                target = match.group("target")
                if not _target_exists(root, target):
                    findings.append(Finding(
                        path=_rel(path, root), line=i, kind="ref-missing",
                        message=f"act:ref target not found: {target}",
                    ))
    return findings


def _copilot_configured() -> bool:
    """True when `copilot` is among the configured tools: only then are .github/agents files the template's."""
    return any(actlib.normalize_tool(t) == "copilot" for t in _configured_tools(actlib.read_config()))


def check_bridge_files(root: Path) -> list[Finding]:
    """Role/skill bridges under .claude/agents/, .claude/skills/ and .github/agents/ (Copilot), once they exist, mention the
    .act/ file they wrap in prose. Neither directory exists yet at this build stage — the check is a
    no-op until they do, rather than assuming a fixed layout."""
    findings = []
    bridge_dirs = [(root / ".claude" / "agents", "*.md"), (root / ".claude" / "skills", "*.md")]
    if _copilot_configured():
        bridge_dirs.append((root / ".github" / "agents", "*.agent.md"))
    for bridge_dir, pattern in bridge_dirs:
        if not bridge_dir.is_dir():
            continue
        for path in sorted(bridge_dir.glob(pattern)):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                continue
            for i, line in enumerate(lines, start=1):
                for match in RE_ACT_PATH.finditer(line):
                    target = match.group(0)
                    if actlib.resolve(rules.strip_template_prefix(target)) is None:
                        findings.append(Finding(
                            path=_rel(path, root), line=i, kind="ref-missing",
                            message=f"bridge target not found: {target}",
                        ))
    return findings


# ---------------------------------------------------------------------------
# 7. Duplicate units — a project-side script/agent/skill file not explained by generation, a role
#    bridge, or the docs/ai/local/ overlay of the matching .act/ file
# ---------------------------------------------------------------------------

# (label, sub-directory) pairs this template treats as holding "units": .act/'s own copies, the
# project's docs/ai/local/ overrides/additions (mirrored under the same sub-directory names), and
# the Claude Code bridges once they exist. Any base directory that does not exist is skipped.
_UNIT_BASES = (("act", ".act"), ("local", "docs/ai/local"), ("claude", ".claude"), ("github", ".github"))
_UNIT_SUBDIRS = ("scripts", "agents", "skills")


def _scan_units(root: Path) -> list[tuple[str, str, Path]]:
    """(label, sub-directory, path) for every file under <base>/<subdir>/ for each (label, base)
    in _UNIT_BASES and each subdir in _UNIT_SUBDIRS that exists. label+subdir is the "namespace";
    the path relative to that namespace is what the docs/ai/local/ overlay exception compares."""
    out: list[tuple[str, str, Path]] = []
    copilot = _copilot_configured()
    for label, base_rel in _UNIT_BASES:
        base = root / base_rel
        for sub in _UNIT_SUBDIRS:
            if label == "github" and (sub != "agents" or not copilot):
                continue  # only Copilot's role files, and only with `copilot` in tools; .github/ holds CI scripts
            sub_dir = base / sub
            if not sub_dir.is_dir():
                continue
            for path in sorted(sub_dir.rglob("*")):
                if not path.is_file():
                    continue
                if "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
                    continue
                out.append((label, sub, path))
    return out


def check_duplicate_units(root: Path) -> list[Finding]:
    """A file under docs/ai/local/ or .claude/ is legitimate — no finding — when it is: a skill
    copy init.copy_targets() would (re)write for the project's configured tools, or one already
    recorded under .act-lock.json's "copies" (covers a copy the template stopped shipping that the
    project has since edited — update.py's step 6 keeps exactly that case in the lock and deletes
    the rest, see step_refresh_copies()'s docstring); a role bridge init.agent_bridge_targets()
    names (bridges are never recorded in the lock, see agent_bridge_targets()'s docstring); or,
    for docs/ai/local/, the intended override of a .act/ file at the same relative path (the
    existing overlay rule). README.md files are documentation, never a unit, and skipped outright.
    .act/ itself is always the source and never the finding.

    What remains — grouped **by unit**, since that is what a human would recognize as "the same
    skill/role/script": a skill's unit is its directory name (every file inside one skill
    directory, e.g. SKILL.md plus a reference file, is the same unit — matching how a skill is
    identified everywhere else in this template), an agent's or a script's unit is its bare
    filename (each is a single flat file, no directory of its own) — is only a finding once **two
    or more** locations remain unexplained for that unit: an own role (.claude/agents/db-expert.md)
    or an own script (docs/ai/local/scripts/my_tool.py) with no .act/ counterpart is a single such
    file by itself and not reported; docs/ai/local/skills/x/SKILL.md next to
    .claude/skills/x/SKILL.md, both hand-made with no .act/ template and no copy/bridge/override
    behind either, is two — that one is reported. Grouping by bare filename alone would have
    falsely flagged two unrelated, legitimately hand-made skills as duplicates of each other, since
    every skill's file is named SKILL.md."""
    tools = _configured_tools(actlib.read_config())
    lock = actlib.read_lock()
    copy_dests = set(init.copy_targets(root, tools).keys()) | set(lock.get("copies", {}).keys())
    bridge_dests = set(init.agent_bridge_targets(root, tools).keys())
    # an own skill's file under docs/ai/local/ is explained once a copy recorded in the lock names it as source
    copy_sources = {
        entry["source"] for entry in lock.get("copies", {}).values()
        if isinstance(entry, dict) and isinstance(entry.get("source"), str)
    }

    units = [u for u in _scan_units(root) if u[2].name.lower() != "readme.md"]
    unit_base_dirs = dict(_UNIT_BASES)
    act_base = root / unit_base_dirs["act"]
    local_base = root / unit_base_dirs["local"]
    act_rels = {
        (sub, path.relative_to(act_base / sub).as_posix())
        for label, sub, path in units if label == "act"
    }

    def unit_key(label: str, sub: str, path: Path) -> tuple[str, str]:
        if sub == "skills":
            sub_dir = root / unit_base_dirs[label] / sub
            return (sub, path.relative_to(sub_dir).parts[0])  # the skill's directory name
        if label == "github" and path.name.endswith(".agent.md"):
            return (sub, path.name[: -len(".agent.md")] + ".md")  # the Copilot file of the role `<name>.md`
        return (sub, path.name)  # a script/agent is a single flat file — its own unit

    by_unit: dict[tuple[str, str], list[tuple[str, str, Path]]] = defaultdict(list)
    for label, sub, path in units:
        by_unit[unit_key(label, sub, path)].append((label, sub, path))

    findings = []
    for (sub, name), entries in sorted(by_unit.items()):
        unexplained: list[Path] = []
        for label, sub_, path in entries:
            if label == "act":
                continue  # the template's own file — always the source, never the finding
            rel = _rel(path, root)
            if label in ("claude", "github") and (rel in copy_dests or rel in bridge_dests):
                continue  # generated skill copy or role bridge — expected
            if label == "local" and rel in copy_sources:
                continue  # source of a recorded tool copy (own skill) — expected
            if label == "local":
                own_rel = path.relative_to(local_base / sub_).as_posix()
                if (sub_, own_rel) in act_rels:
                    continue  # the intended docs/ai/local/ override of a template file
            unexplained.append(path)
        if len(unexplained) < 2:
            # a single project-owned unit (an own role, an own script, an own skill) is not a
            # duplicate of anything — only two or more remaining locations are one
            continue
        locations = ", ".join(_rel(path, root) for path in unexplained)
        findings.append(Finding(
            path=locations, line=None, kind="duplicate-unit",
            message=f"'{name}' present without a matching .act/ source, generated copy, or role bridge",
        ))
    return findings


# ---------------------------------------------------------------------------
# 29. Tool copy of an own skill edited by hand — differs from its source and from its recorded hash
# ---------------------------------------------------------------------------

def check_own_copy_drift(root: Path) -> list[Finding]:
    """A tool copy of an own skill (lock `copies` entry whose source is under docs/ai/local/skills/)
    that differs from what its source would write and from its recorded hash: it was edited by
    hand, so neither the session start nor an update touches it. Cheap: reads only the recorded
    copies and their sources; a missing, unreadable or linked file or folder is not this check's
    finding. A copy of a template skill's override (source folder named like a template skill) is
    reported as "skill copy": only update.py refreshes those, the session start does not."""
    findings: list[Finding] = []
    copies = (actlib.read_lock_at(root) or {}).get("copies", {})
    if not isinstance(copies, dict):
        return findings
    prefix = "docs/ai/local/skills/"
    tiers_data = overrides = None
    for dest_rel, entry in sorted(copies.items()):
        source_rel = entry.get("source") if isinstance(entry, dict) else None
        if not isinstance(source_rel, str) or not source_rel.startswith(prefix):
            continue
        dest, src = root / dest_rel, root / source_rel
        is_override = (root / ".act" / "skills" / source_rel[len(prefix):].split("/")[0]).is_dir()
        label = "skill copy" if is_override else "own skill copy"
        try:
            if (unit_copies.dest_is_linked(root, dest_rel) or src.is_symlink()
                    or not dest.is_file() or not src.is_file()):
                continue
            if tiers_data is None:
                tiers_data, overrides = tiers.load_tiers(root), tiers.read_role_overrides(root)
            current = dest.read_bytes()
            expected = init.skill_copy_bytes(root, dest_rel, src, tiers_data, overrides)
        except (OSError, ValueError):
            continue
        if actlib.fold_crlf(current) == actlib.fold_crlf(expected):
            continue
        if actlib.matches_lock_hash(current, entry.get("sha256")):
            continue  # unedited, its source moved on: the next session start refreshes it
        findings.append(Finding(
            path=dest_rel, line=None, kind="own-copy-drift",
            message=f"{label} {dest_rel} differs from its source {source_rel} and from its recorded "
                    "hash — edit the source, then refresh the copy",
        ))
    return findings


# ---------------------------------------------------------------------------
# 10. Duplicate entry ids — thin wrapper around entries.find_duplicate_ids(), the merge-safety net
#     on top of the filename-as-identity scheme itself.
# ---------------------------------------------------------------------------

def check_duplicate_entry_ids(root: Path) -> list[Finding]:
    findings = []
    for entry_id, paths in entries.find_duplicate_ids(root):
        locations = ", ".join(_rel(path, root) for path in paths)
        findings.append(Finding(
            path=locations, line=None, kind="duplicate-id",
            message=f"id '{entry_id}' assigned to more than one entry file",
        ))
    return findings


def check_legacy_questions_dir(root: Path) -> list[Finding]:
    """15. A project still has docs/ai/questions/ files besides its own README.md — e.g. a
    colleague on a checkout from before the one-inbox format still filing a question there. Questions
    live in docs/ai/inbox/ (kind: question) since that format; no update step moves them any more, so
    this per-project drift check is the only place that notices a file left at the old location."""
    questions_dir = root / "docs" / "ai" / "questions"
    if not questions_dir.is_dir():
        return []
    leftover = [p for p in sorted(questions_dir.iterdir()) if p.is_file() and p.name != "README.md"]
    if not leftover:
        return []
    return [Finding(
        path=_rel(questions_dir, root), line=None, kind="legacy-questions-dir",
        message=(f"{len(leftover)} file(s) still here; obsolete since the one-inbox format — "
                 "questions live in docs/ai/inbox/ (kind: question)"),
    )]


def check_local_role_frontmatter(root: Path) -> list[Finding]:
    """A hand-written own role or skill under docs/ai/local/agents/*.md or
    docs/ai/local/skills/*/SKILL.md may carry the same risky frontmatter keys settings_load.py's
    import validator already refuses on the bundled-import path (_AGENT_RISKY_KEYS/
    _SKILL_RISKY_KEYS) — reused here rather than a second copy of the list, so the two stay in
    sync. A hand-written unit never goes through that validator at all, so this is the only place
    that ever looks; a finding is informational (this is init.py's own worker/high-permission
    role territory, allowed by hand), not an error."""
    findings: list[Finding] = []
    local_dir = root / "docs" / "ai" / "local"
    candidates: list[tuple[Path, tuple[str, ...]]] = []
    agents_dir = local_dir / "agents"
    if agents_dir.is_dir():
        for path in sorted(agents_dir.glob("*.md")):
            if path.name.lower() != "readme.md":
                candidates.append((path, settings_load._AGENT_RISKY_KEYS))
    skills_dir = local_dir / "skills"
    if skills_dir.is_dir():
        for skill_path in sorted(skills_dir.iterdir()):
            skill_md = skill_path / "SKILL.md"
            if skill_path.is_dir() and skill_md.is_file():
                candidates.append((skill_md, settings_load._SKILL_RISKY_KEYS))
    for path, risky_keys in candidates:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        fields, ok, _error = settings_load._strict_frontmatter(text)
        if not ok:
            continue  # unparseable frontmatter is its own concern, not this check's to report
        found = [k for k in risky_keys if k.lower() in fields]
        if found:
            findings.append(Finding(
                path=_rel(path, root), line=None, kind="local-risky-frontmatter",
                message=f"hand-written unit carries elevated-permission key(s): {', '.join(found)}",
            ))
    return findings


def check_unreadable_entries(root: Path) -> list[Finding]:
    """A file under an id-bearing entry directory that isn't valid UTF-8 — entries.py itself
    already skips it everywhere rather than crashing (find_unreadable_entries()), but a file that
    can never be scanned for its id is worth a finding of its own, not silence."""
    return [
        Finding(path=_rel(path, root), line=None, kind="entry-unreadable",
                message="not valid UTF-8 — cannot be scanned for its id")
        for path in entries.find_unreadable_entries(root)
    ]


ORPHAN_SCAN_DIRS = ("docs/ai/inbox",)  # everything below
ORPHAN_SCAN_FLAT = ("docs/ai",)  # only the files directly in it: the whiteboards' images, not the folders below


def check_orphan_files(root: Path) -> list[Finding]:
    """A pasted image or attachment left beside the entries: a non-Markdown file under the inbox folder,
    or directly in docs/ai/ beside the whiteboards, that no Markdown file under docs/ links. Dot-files (.gitkeep) are left out. Any
    Markdown file under docs/ counts as a link, the archive too: a picture an archived entry still
    shows is not left over. `entries.py archive` moves such files along with their entry; this finds
    what a hand-made move or an unfinished whiteboard take-over left behind."""
    docs = root / "docs"
    if not docs.is_dir():
        return []
    linked: set[Path] = set()
    for markdown in docs.rglob("*.md"):
        try:
            text = markdown.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue  # reported by check_unreadable_entries()
        linked |= entries.linked_local_files(text, markdown.parent)
    findings: list[Finding] = []
    scans = [(rel, True) for rel in ORPHAN_SCAN_DIRS] + [(rel, False) for rel in ORPHAN_SCAN_FLAT]
    for rel, below in scans:
        base = root / rel
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*") if below else base.glob("*")):
            if (path.is_file() and path.suffix.lower() != ".md" and not path.name.startswith(".")
                    and Path(os.path.normpath(path)) not in linked):
                findings.append(Finding(
                    path=_rel(path, root), line=None, kind="orphan-file",
                    message="no Markdown file under docs/ links it — archive it with its entry "
                            "(entries.py archive) or delete it",
                ))
    return findings


# Sub-folders of docs/ai/local/ that are not file-for-file overrides: rule overrides work on
# sections of a rule file (found by their ids, checked by the dead-id check), and own roles live
# under agents/.
_OVERRIDE_SKIP_DIRS = ("rules", "agents")
_OVERRIDE_SIMILAR_CUTOFF = 0.6


def _strictly_similar(own: str, other: str) -> bool:
    """True when one file name is a prefix of the other (`workflow.js` / `workflow.js.txt`) or both
    have the same stem with another extension."""
    if own == other:
        return False
    if own.startswith(other) or other.startswith(own):
        return True
    own_stem, other_stem = Path(own).stem, Path(other).stem
    return bool(own_stem) and own_stem == other_stem


def check_override_orphans(root: Path) -> list[Finding]:
    """A file under docs/ai/local/ is the override of the file at the same path under .act/. When
    the template renames or removes that file, the override silently stops working. Reported:
    every such file whose counterpart is missing, with the most similar name under .act/. Left out:
    the rules/ and agents/ sub-folders (see _OVERRIDE_SKIP_DIRS), README.md files, files directly
    in docs/ai/local/, and a file of an own skill (its skill folder is not in the template at
    all). Any other file with no counterpart (an own script or coding set, say) is reported only when
    .act/ has a file of a strictly similar name - one name a prefix of the other, or the same stem
    with another extension - since otherwise it is most likely the project's own. Inside a skill
    folder a fuzzy name match is enough."""
    local = root / "docs" / "ai" / "local"
    act = root / ".act"
    if not local.is_dir() or not act.is_dir():
        return []
    findings: list[Finding] = []
    for path in sorted(local.rglob("*")):
        if not path.is_file() or path.name.lower() == "readme.md" or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(local)
        # A file directly in docs/ai/local/ is the project's own, never an override: that includes its rule
        # file docs/ai/local/rules.md, which has no counterpart under .act/ and must never be reported as an
        # orphan. The same rule decides actlib.resolve, so the two cannot drift apart.
        if actlib.is_direct_local_file(rel.as_posix()) or rel.parts[0] in _OVERRIDE_SKIP_DIRS:
            continue
        if (act / rel).exists():
            continue
        in_skill = rel.parts[0] == "skills" and len(rel.parts) >= 3
        if in_skill and not (act / "skills" / rel.parts[1]).is_dir():
            continue  # an own skill
        # candidates: the files next to where the counterpart would be (a skill: the whole skill)
        scope = act / "skills" / rel.parts[1] if in_skill else act / rel.parent
        names = {c.name: c.relative_to(act).as_posix() for c in sorted(scope.rglob("*"))
                 if c.is_file() and "__pycache__" not in c.parts} if scope.is_dir() else {}
        wanted = rel.as_posix()
        # compare the file names only: the shared folder prefix would make every name look alike
        if in_skill:
            close = [names[name] for name in
                     difflib.get_close_matches(path.name, list(names), n=1, cutoff=_OVERRIDE_SIMILAR_CUTOFF)]
        else:
            close = [names[name] for name in sorted(names) if _strictly_similar(path.name, name)][:1]
        if not close and not in_skill:
            continue
        hint = (f"; the most similar name there is `.act/{close[0]}`" if close
                else f"; `.act/skills/{rel.parts[1]}/` has no file of a similar name")
        findings.append(Finding(
            path=_rel(path, root), line=None, kind="override-orphan",
            message=(f"note: this override has no counterpart `.act/{wanted}` any more, so it has no effect"
                     f"{hint} - move the change there or delete the override"),
        ))
    return findings


_ARCHIVE_COLLECTION_NAME = re.compile(r"^[A-Za-z]+-\d{4}-\d{2}\.md$")


def check_archive_fences(root: Path) -> list[Finding]:
    """A code block in an archive collection file (docs/ai/work/archive/<kind>-<YYYY-MM>.md) that
    is opened and never closed swallows the rest of the file, so the anchors after it no longer
    count. Reported with the line of the opening fence."""
    archive = root / "docs" / "ai" / "work" / "archive"
    if not archive.is_dir():
        return []
    findings: list[Finding] = []
    for path in sorted(archive.iterdir()):
        if not path.is_file() or not _ARCHIVE_COLLECTION_NAME.match(path.name):
            continue
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeDecodeError):
            continue  # reported by check_unreadable_entries()
        state: actlib.FenceState = None
        opened_at = 0
        for number, line in enumerate(lines, start=1):
            before = state
            state = actlib.fence_step(state, line)
            if before is None and state is not None:
                opened_at = number
        if state is not None:
            findings.append(Finding(
                path=_rel(path, root), line=opened_at, kind="archive-fence",
                message=(f"code block opened here is never closed (expected `{actlib.fence_closer(state)}`): "
                         "the anchors after it no longer count as found"),
            ))
    return findings


# ---------------------------------------------------------------------------
# 8. Missing hook entries (only when "claude-code" is a configured tool), and the hooks file for
#    Copilot (.github/hooks/act.json: with `copilot` and without `claude-code` it is compared
#    against the form generated from the same source; with both tools its presence is reported)
# ---------------------------------------------------------------------------

def _configured_tools(config: dict[str, str]) -> list[str]:
    raw = config.get("`tools`") or config.get("tools") or ""
    return [part.strip().strip("`").lower() for part in raw.split(",") if part.strip()]


def _check_copilot_hooks(root: Path, tools: set[str]) -> list[Finding]:
    """.github/hooks/act.json against `tools`: with `claude-code` in them a file there means every hook runs
    twice under Copilot (it also reads .claude/settings.json); so does a file there in a project with `copilot`
    and without `claude-code` whose .claude/settings.json still carries the template's hooks. Otherwise, with
    `copilot` and without `claude-code`, the file must equal the form generated from
    .act/bridges/settings.hooks.json (actlib.copilot_hooks_text()): missing, outdated (an untouched earlier
    generation) or changed (not the generated form, no matching record: the owner's); not reported missing while
    .claude/settings.json carries the hooks (Copilot runs them from there). Reports only; update.py writes,
    renews and removes the file."""
    path = root / actlib.COPILOT_HOOKS_FILE
    advice = "delete this file: Copilot already runs the template's hooks from .claude/settings.json"
    if "claude-code" in tools:
        if not path.is_file():
            return []
        return [Finding(
            path=_rel(path, root), line=None, kind="hook",
            message=(
                "hooks run twice under Copilot: it reads this file and also .claude/settings.json "
                f"(`claude-code` is in `tools`) -- {advice}"
            ),
        )]
    if "copilot" not in tools:
        return []
    if actlib.claude_settings_carry_hooks(root):
        if not path.is_file():
            return []
        return [Finding(
            path=_rel(path, root), line=None, kind="hook",
            message=(
                "hooks run twice under Copilot: it reads this file and also .claude/settings.json, which still "
                f"carries the template's hooks -- {advice}"
            ),
        )]
    source = root / ".act" / "bridges" / actlib.HOOKS_BRIDGE_NAME
    if not source.is_file():
        return []
    try:
        reference = actlib.copilot_hooks_text(root)
    except (OSError, ValueError) as exc:
        return [Finding(path=_rel(source, root), line=None, kind="hook",
                        message=f"cannot generate {actlib.COPILOT_HOOKS_FILE} from it: {exc}")]
    state = actlib.copilot_hooks_state(root, reference)
    path_rel = _rel(path, root)
    if state == "missing":
        return [Finding(
            path=path_rel, line=None, kind="hook",
            message=(
                "hooks file for Copilot missing: none of the template's hooks run there "
                "(source: .act/bridges/settings.hooks.json) -- run update.py --catch-up to write it"
            ),
        )]
    if state == "stale":
        return [Finding(
            path=path_rel, line=None, kind="hook",
            message=(
                "hooks file for Copilot outdated against the template "
                "(source: .act/bridges/settings.hooks.json) -- run update.py --catch-up to renew it"
            ),
        )]
    if state == "changed":
        return [Finding(
            path=path_rel, line=None, kind="hook",
            message=(
                "hooks file for Copilot changed: it differs from the form generated from "
                ".act/bridges/settings.hooks.json, so update.py leaves it alone -- keep your own hooks in "
                "another file under .github/hooks/, then delete this one and run update.py --catch-up"
            ),
        )]
    return []


def check_hooks(root: Path) -> list[Finding]:
    tools = {actlib.normalize_tool(tool) for tool in _configured_tools(actlib.read_config())}
    return _check_copilot_hooks(root, tools) + _check_claude_hooks(root)


def _check_claude_hooks(root: Path) -> list[Finding]:
    if "claude-code" not in _configured_tools(actlib.read_config()):
        return []
    bridge_path = root / ".act" / "bridges" / "settings.hooks.json"
    if not bridge_path.is_file():
        return []
    try:
        bridge = json.loads(bridge_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [Finding(path=_rel(bridge_path, root), line=None, kind="hook",
                         message="not valid JSON, cannot compare against .claude/settings.json")]

    settings_path = root / ".claude" / "settings.json"
    settings: dict = {}
    if settings_path.is_file():
        try:
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            settings = {}
    if not actlib.is_valid_hooks_container(settings):
        # hooks: null, settings.json not an object, an entry that isn't one, ... — same shape
        # init.py's/update.py's merge already refuses to touch; doctor
        # reports it the same way rather than crashing or half-comparing against it.
        return [Finding(path=_rel(settings_path, root), line=None, kind="hook",
                         message="not a valid hooks structure, left unchanged")]

    existing_hooks = settings.get("hooks", {}) if isinstance(settings, dict) else {}
    bridge_hooks = bridge.get("hooks", {}) if isinstance(bridge, dict) else {}

    findings = []
    # The union, not just the bridge's own events: a "ours" hook can sit
    # under an event the bridge no longer defines at all (the template retired the whole event),
    # not only under one where it still defines *other* entries — that case must be reported too.
    for event in sorted(set(bridge_hooks) | set(existing_hooks)):
        bridge_entries = bridge_hooks.get(event, [])
        existing_entries = existing_hooks.get(event, [])
        # Classified and counted per *hook*, not per entry: a project hook
        # sharing an entry with a template hook (same matcher) must never make that whole entry
        # count as "ours", and an extra copy of a hook the bridge still wants exactly once
        # (a duplicate) needs counting, not just membership, to be caught at all.
        bridge_hook_counts = Counter(
            json.dumps(hook, sort_keys=True)
            for entry in bridge_entries if isinstance(entry, dict)
            for hook in entry.get("hooks", []) if isinstance(hook, dict)
        )
        existing_ours_counts = Counter(
            json.dumps(hook, sort_keys=True)
            for entry in existing_entries if isinstance(entry, dict)
            for hook in entry.get("hooks", []) if actlib.is_ours_hook(hook, event)
        )
        # Both messages name `update.py --catch-up` specifically, not just "update.py": a project
        # whose .act/ already matches the current template (the common case here — nothing left
        # to fetch, only the hook entries are behind) makes a plain `update.py` report "nothing to
        # update" and exit without touching anything; --catch-up is the one that always reconciles
        # regardless (a run with an actual pending template diff self-relaunches under its own
        # fresh code after replacing .act/ and reconciles too, see _relaunch_after_replace).
        if bridge_hook_counts - existing_ours_counts:
            findings.append(Finding(
                path=_rel(settings_path, root), line=None, kind="hook",
                message=(
                    f"hook entry for event '{event}' missing (source: .act/bridges/settings.hooks.json) "
                    "-- run update.py --catch-up to reconcile"
                ),
            ))
        # What's left over in existing_ours_counts once every bridge hook is accounted for: a
        # template-generated hook (recognized by its exact command form, see actlib.is_ours_hook)
        # the bridge no longer wants — either an older matcher/event the template retired, or a
        # stale duplicate left over from before the merge logic was fixed. update.py reconciles
        # this; doctor only reports it.
        if existing_ours_counts - bridge_hook_counts:
            findings.append(Finding(
                path=_rel(settings_path, root), line=None, kind="hook",
                message=(
                    f"hook entry for event '{event}' outdated or duplicated against the template "
                    "(source: .act/bridges/settings.hooks.json) -- run update.py --catch-up to reconcile"
                ),
            ))
    return findings


# ---------------------------------------------------------------------------
# 13. Hook commands / Bash(...) permissions in .claude/settings.json (and, read-only,
#     .claude/settings.local.json) naming a project script that no longer exists — left over once
#     an adoption swapped an old template's scripts for this one's, but Claude Code itself never
#     complains about a dead permission or hook command.
# ---------------------------------------------------------------------------

# A relative script path such as ".claude/scripts/foo.py" or ".act/hooks/dispatch.py" embedded in a
# hook command string or a "Bash(...)" entry. The lookbehind/lookahead keep it from matching inside
# a longer glob ("scripts/*") or an absolute/parent path ("/usr/...", "../other-repo/...": the
# latter is filtered explicitly below, since ".." itself is a valid character in the class).
RE_SETTINGS_SCRIPT_PATH = re.compile(
    r"(?<![\w./-])((?:[\w.-]+/)+[\w.-]+\.(?:py|sh|bash|ps1|js|mjs|cjs|ts))(?![\w.-])"
)

# Claude Code expands `$CLAUDE_PROJECT_DIR` (also written `${CLAUDE_PROJECT_DIR}`, quoted
# `"$CLAUDE_PROJECT_DIR"`, or with a bash default-value fallback `${CLAUDE_PROJECT_DIR:-.}`, this
# template's own form) to the project root in a hook command — all these forms name a
# script relative to `root`, same as a plain relative path, but none of them match
# RE_SETTINGS_SCRIPT_PATH above: the plain form matches it *without* the "$" and is then checked
# as the literal (nonexistent) path "CLAUDE_PROJECT_DIR/...", and the quoted/braced/default-value
# forms don't match at all (a quoted form once slipped through).
RE_PROJECT_DIR_SCRIPT = re.compile(
    r'"?\$\{?CLAUDE_PROJECT_DIR(?::-[^}]*)?\}?"?/((?:[\w.-]+/)*[\w.-]+\.(?:py|sh|bash|ps1|js|mjs|cjs|ts))'
)


def _script_paths_in(text: str) -> list[str]:
    out = []
    project_dir_spans = []
    for match in RE_PROJECT_DIR_SCRIPT.finditer(text):
        out.append(match.group(1))
        project_dir_spans.append(match.span())
    for match in RE_SETTINGS_SCRIPT_PATH.finditer(text):
        # Same text a $CLAUDE_PROJECT_DIR match above already turned into a proper relative path —
        # without the guard, the plain (unquoted, unbraced) form also matches this regex, missing
        # the leading "$" it cannot see, and would add a second, bogus "CLAUDE_PROJECT_DIR/..."
        # candidate for the very same script.
        if any(start <= match.start() < end for start, end in project_dir_spans):
            continue
        candidate = match.group(1)
        if candidate.split("/", 1)[0] == "..":
            continue  # outside the project — not this check's business
        out.append(candidate)
    return out


def _missing_settings_scripts(root: Path, settings_path: Path) -> tuple[int, list[str]]:
    """(total occurrences, distinct paths) of a script named in `settings_path`'s hook commands or
    Bash(...) permission entries that does not exist under `root` — total counts every hook/
    permission occurrence (a script named twice across entries counts twice), distinct is the same
    set of paths first-seen order, deduplicated (an earlier single list conflated the two —
    "5 shown, +1 more" claimed to be a count of entries while it was really the count of distinct
    paths, understating a settings file that names the same handful of missing scripts across many
    entries). (0, []) if the file is missing, not valid JSON, or not an object — same "never crash
    on a malformed settings file" stance as check_hooks() above."""
    if not settings_path.is_file():
        return 0, []
    try:
        raw = settings_path.read_bytes()
    except OSError:
        return 0, []
    try:
        # utf-8-sig strips a BOM when present (plain "utf-8" left it in front of "{" and
        # json.loads failed on it, so a BOM'd settings.local.json was silently skipped instead of
        # actually checked) and decodes plain UTF-8 exactly as before. A file in some other
        # encoding still can't be read here — same "skip, never crash" stance as before, just
        # catching the decode error too instead of letting it propagate.
        settings = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return 0, []
    if not isinstance(settings, dict):
        return 0, []

    candidates: list[str] = []
    hooks = settings.get("hooks", {})
    if isinstance(hooks, dict):
        for event_entries in hooks.values():
            if not isinstance(event_entries, list):
                continue
            for entry in event_entries:
                if not isinstance(entry, dict):
                    continue
                for hook in entry.get("hooks", []) or []:
                    if isinstance(hook, dict) and hook.get("type") == "command":
                        candidates += _script_paths_in(str(hook.get("command", "")))

    permissions = settings.get("permissions", {})
    if isinstance(permissions, dict):
        for key in ("allow", "deny", "ask"):
            for item in permissions.get(key, []) or []:
                if isinstance(item, str) and item.startswith("Bash("):
                    candidates += _script_paths_in(item)

    total = 0
    seen: set[str] = set()
    distinct: list[str] = []
    for candidate in candidates:
        if (root / candidate).is_file():
            continue
        total += 1
        if candidate not in seen:
            seen.add(candidate)
            distinct.append(candidate)
    return total, distinct


def check_settings_scripts(root: Path) -> list[Finding]:
    findings = []
    for rel in (".claude/settings.json", ".claude/settings.local.json"):
        total, distinct = _missing_settings_scripts(root, root / rel)
        if not distinct:
            continue
        shown = distinct[:5]
        tail = f", +{len(distinct) - len(shown)} more" if len(distinct) > len(shown) else ""
        findings.append(Finding(
            path=rel, line=None, kind="settings-script",
            message=(
                f"{total} hook/permission entr{'y' if total == 1 else 'ies'} "
                f"{'names' if total == 1 else 'name'} a script that no longer exists in the project "
                f"({len(distinct)} distinct path{'' if len(distinct) == 1 else 's'}): "
                f"{', '.join(shown)}{tail}"
            ),
        ))
    return findings


# Unknown tool identifiers configured in docs/ai/config.md's `tools` value — a typo, or
# a spelling actlib.normalize_tool() does not recognize either (e.g. one carried over unchanged
# from .act/tiers.json's now-retired "-cli" convention, "gemini-cli" say). Reported here rather
# than only failing silently at init.py's SKILL_TARGET_DIRS gate, since a project can also
# hand-edit `tools` after init. Not in the header docstring's numbered list above (like
# check_script_docs() below, added after that list was last written) — see there for the same gap.
# ---------------------------------------------------------------------------

def check_unknown_tools(root: Path) -> list[Finding]:
    configured = _configured_tools(actlib.read_config())
    unknown = sorted({t for t in configured if actlib.normalize_tool(t) not in actlib.KNOWN_TOOLS})
    if not unknown:
        return []
    return [Finding(
        path="docs/ai/config.md", line=None, kind="unknown-tool",
        message=(
            f"`tools` entry not recognized: {', '.join(unknown)} — known ids: "
            f"{', '.join(sorted(actlib.KNOWN_TOOLS))} (see actlib.TOOL_ALIASES for accepted "
            "variant spellings)"
        ),
    )]


def check_legacy_config_keys(root: Path) -> list[Finding]:
    """One note for a config.md from before the split: the single `language` key still counts (for
    chat and docs alike, actlib.language_settings), but the two keys that replace it are missing."""
    config = actlib.read_config()
    if "language" not in config or "language-chat" in config or "language-docs" in config:
        return []
    chat, docs = actlib.language_settings(config)
    return [Finding(
        path="docs/ai/config.md", line=None, kind="config-key",
        message=(
            f"`language` is still read (as `language-chat` {chat!r} and `language-docs` {docs!r}); "
            "replace it with those two rows (`.act/skeleton/config.md` § Project, `R-work-language`)"
        ),
    )]


def check_config_values(root: Path) -> list[Finding]:
    """One finding per config.md key of actlib.CONFIG_SCHEMA with a list of values or a pattern whose
    value fits neither. An empty value means the default; free-text keys accept everything."""
    config = actlib.read_config(root)
    findings: list[Finding] = []
    for key, entry in actlib.CONFIG_SCHEMA.items():
        if entry.values is None and entry.pattern is None:
            continue
        value = config.get(key, "").strip().strip("`").strip()
        if value and not actlib.config_value_ok(entry, value):
            allowed = " | ".join(entry.values) if entry.values else ""
            if entry.pattern:
                allowed = f"{allowed} | format {entry.pattern}" if allowed else f"format {entry.pattern}"
            findings.append(Finding(
                path="docs/ai/config.md", line=None, kind="config-value",
                message=f"`{key}` is {value!r} — use {allowed}",
            ))
    return findings


def check_methods(root: Path) -> list[Finding]:
    """The working methods (`methods` row of docs/ai/config.md, .act/methods/): an entry that is no
    method name, a name without a file (dead or misspelled), and a methods section in
    docs/project/coding_rules.md that does not match the row — each with the command that fixes it
    (rules.method_findings). Nothing for a project that uses no method."""
    return [Finding(path=path, line=None, kind="methods", message=message)
            for path, message in rules.method_findings(root)]


_UNRESOLVED_RE = re.compile(r"^(?P<path>.*?):(?P<line>\d+): (?P<message>.*)$")


def check_imports(root: Path) -> list[Finding]:
    """14. What Claude Code actually loads, followed from CLAUDE.md exactly the way it does
    (rules.resolve_imports): every import it cannot follow, and every rule file that should load
    but does not — a rule file under .act/rules/shared|orchestrator/ (named in docs/ai/local/rules.md
    but not imported, or not named there at all) and every checked coding set. Formerly the
    imports resolved against the wrong folder and not one rule file loaded; this is the check
    that would have shown it. Skipped without a CLAUDE.md (Claude Code is not a configured tool)."""
    if not (root / "CLAUDE.md").is_file():
        return []
    reached, unresolved = rules.resolve_imports(root, "CLAUDE.md")
    findings: list[Finding] = []
    reported: set[tuple[str, Optional[int]]] = set()
    for entry in unresolved:
        if "/.act-local/packages/" in entry or " .act-local/packages/" in entry:
            continue  # a package that does not load is named by check_packages, with its fix
        match = _UNRESOLVED_RE.match(entry)
        path, line, message = (match.group("path"), int(match.group("line")) or None, match.group("message")) \
            if match else ("CLAUDE.md", None, entry)
        reported.add((path, line))
        findings.append(Finding(path=path, line=line, kind="import",
                                message=f"Claude Code does not load this: {message}"))

    loaded = set(reached)
    core = _parse_area(root, rules.AREAS["core"])
    named = {pset.path: pset.line for pset in core.sets} if core is not None else {}
    core_rel = rules.AREAS["core"].project_file
    for layer in ("shared", "orchestrator"):
        for path in sorted((root / ".act" / "rules" / layer).glob("*.md")):
            rel = path.relative_to(root).as_posix()
            if rel in loaded:
                continue
            wanted = rules.import_path(rel, core_rel)
            # Only a file docs/ai/local/rules.md names without importing it (backticks, the older
            # "@.act/..." form) — one whose line was dropped is switched off on purpose, as the
            # bridge offers ("drop an import line to switch off its whole area"); a file new in
            # the template reaches an unchanged copy through the bridge refresh.
            if rel not in named or (core_rel, named[rel]) in reported:
                continue  # not named, or already reported above as an import it cannot follow
            findings.append(Finding(
                path=core_rel, line=named[rel], kind="import",
                message=f"{rel} is named but not imported, so Claude Code never loads it — write it as {wanted}",
            ))

    coding_rel = rules.AREAS["coding"].project_file
    coding = _parse_area(root, rules.AREAS["coding"])
    checked = [pset for pset in (coding.sets if coding is not None else []) if pset.enabled]
    if checked and coding_rel not in loaded:
        wanted = "@" + os.path.relpath(coding_rel, os.path.dirname(core_rel)).replace(os.sep, "/")
        return findings + [Finding(
            path=core_rel, line=None, kind="import",
            message=(f"{coding_rel} is not imported, so its {len(checked)} checked set(s) never "
                     f"load — add {wanted} here, or uncheck the sets"),
        )]
    for pset in (coding.sets if coding is not None else []):
        wanted_path = rules.loaded_set_path(pset.path, root)
        if pset.enabled and wanted_path not in loaded:
            if rules.coding_set_mode(root, pset.path, pset.mode)[0] == "copy":
                # a set in copy mode is not imported: it loads from its path-bound copy, which must be there
                copy_rel = f"{rules.CLAUDE_RULES_DIR}/{rules.COPY_PREFIX}{Path(rules.strip_template_prefix(pset.path)).stem}.md"
                if not (root / copy_rel).is_file():
                    findings.append(Finding(
                        path=coding_rel, line=pset.line, kind="import",
                        message=(f"checked set {pset.path} is in copy mode but its copy {copy_rel} is missing, so "
                                 f"none of its rules load — run {rules.SYNC_COPIES_COMMAND} (the session start does this)"),
                    ))
                continue
            findings.append(Finding(
                path=rules.AREAS["coding"].project_file, line=pset.line, kind="import",
                message=(f"checked set {pset.path} is not loaded by Claude Code — write it as "
                         f"{rules.import_path(pset.path, coding_rel, root)} (the session start does this)"),
            ))
    return findings


def check_coding_copies(root: Path) -> list[Finding]:
    """The path-bound copies of the coding sets in copy mode (rules.coding_copy_files): a copy changed by hand
    (kept as it is: move the change into docs/ai/local/coding/<set>.md, delete the copy), one that is outdated or,
    for Copilot, missing, one the project no longer calls for, a set in copy mode whose line still imports it
    whole (it would load twice), and a "(copy)" switch on a set without `paths:`. Reports only; the session
    start, init and update write, renew and remove the copies (`rules.py --sync-copies` by hand)."""
    coding_rel = rules.AREAS["coding"].project_file
    try:
        wanted = rules.coding_copy_files(root)
    except (OSError, UnicodeDecodeError):
        return []
    if wanted is None:
        return []
    findings: list[Finding] = []
    fix = f"run {rules.SYNC_COPIES_COMMAND} (the session start does this)"
    by_rel = {copy.rel: copy for copy in wanted}
    for copy in wanted:
        state = rules.coding_copy_state(root, copy)
        if state == "changed":
            findings.append(Finding(
                path=copy.rel, line=None, kind="coding-copies",
                message=("this generated copy of the coding set `" + copy.set_name + "` was changed by hand, so it is "
                         "kept as it is and never renewed: move the change into docs/ai/local/coding/"
                         f"{copy.set_name}.md (own text) or the group switches of {coding_rel}, then delete this "
                         "file; the next session start writes it again"),
            ))
        elif state == "foreign":
            findings.append(Finding(
                path=copy.rel, line=None, kind="coding-copies",
                message=(f"this file is the project's own (the lock has no entry for it), so no copy of the coding "
                         f"set `{copy.set_name}` is written under that name and the file is never touched: rename it "
                         "if the copy should be generated there"),
            ))
        elif state == "unsafe":
            findings.append(Finding(
                path=copy.rel, line=None, kind="coding-copies",
                message=(f"the copy of the coding set `{copy.set_name}` cannot be written here: the place is a "
                         "symbolic link, a junction or a folder, so nothing is written or removed there"),
            ))
        elif state == "stale" or (state == "missing" and copy.tool == "copilot"):
            findings.append(Finding(
                path=copy.rel, line=None, kind="coding-copies",
                message=f"{'outdated' if state == 'stale' else 'missing'} copy of the coding set `{copy.set_name}` "
                        f"({'Copilot instructions' if copy.tool == 'copilot' else 'Claude Code rule'}) — {fix}",
            ))
    recorded = actlib.read_generated(root)
    for rel in sorted(r for r in recorded if rules.is_copy_path(r) and r not in by_rel):
        if (root / rel).is_file():
            same = actlib.generated_unchanged(root / rel, recorded.get(rel, ""))
            findings.append(Finding(
                path=rel, line=None, kind="coding-copies",
                message=("generated copy the coding rules no longer call for (set off, switched to import, "
                         "Copilot not in `tools`, or a tool in `tools` that loads only `@` imports) — "
                         + (fix if same else
                         "it was changed by hand, so it is kept: delete it yourself")),
            ))
    if wanted and (root / "CLAUDE.md").is_file():
        loaded = set(rules.resolve_imports(root, "CLAUDE.md")[0])
        coding = _parse_area(root, rules.AREAS["coding"])
        for pset in (coding.sets if coding is not None else []):
            if pset.enabled and rules.loaded_set_path(pset.path, root) in loaded \
                    and rules.coding_set_mode(root, pset.path, pset.mode)[0] == "copy":
                findings.append(Finding(
                    path=coding_rel, line=pset.line, kind="coding-copies",
                    message=(f"set {pset.path} is in copy mode but still imported whole with an `@`, so it loads at "
                             f"every start as well as from its copy — {fix}"),
                ))
    for note in rules.coding_mode_notes(root):
        path_part, _sep, message = note.partition(": ")
        file_part, _colon, line_part = path_part.rpartition(":")
        findings.append(Finding(path=file_part, line=int(line_part) if line_part.isdigit() else None,
                                kind="coding-copies", message=message))
    return findings


def _version_tuple(text: str) -> Optional[tuple[int, int, int]]:
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)$", text.strip())
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None


def check_packages(root: Path) -> list[Finding]:
    """Packages of the lock (`packages`) that do not load or load wrongly: an entry whose folder is missing
    (fix: `python .act/scripts/packages.py fetch <id>`, then `add`) or one of whose files differs from the lock
    (fix: `add` again, or `remove`) — such a package loads nothing, its copies stay as they are; a package
    that needs a newer template than the installed one; a unit that two entries both bring; and a copy that
    differs from what loading gives (the next session start writes it; a copy edited by hand is named too)."""
    packages = actlib.read_packages(root)
    findings: list[Finding] = []
    if not packages and not (root / ".act-local" / "packages").is_dir():
        return findings
    plan = package_load.plan_for(root, packages)
    for package_id, why in sorted(plan.problems.items()):
        missing = why[0].endswith("is missing")
        fix = (f"python .act/scripts/packages.py fetch {package_id}, then `add {package_id}`" if missing and "folder" in why[0]
               else f"python .act/scripts/packages.py add {package_id} again, or `remove {package_id}`")
        findings.append(Finding(
            path=".act-lock.json", line=None, kind="package-broken",
            message=f"package {package_id} is not loaded ({'; '.join(why[:3])}) — its import lines and copies stay "
                    f"as they are; fix: {fix}"))
    try:
        installed = _version_tuple(next(
            (line.partition("=")[2] for line in (root / ".act" / "VERSION").read_text(encoding="utf-8").splitlines()
             if line.partition("=")[0].strip() == "version"), ""))
    except (OSError, UnicodeDecodeError):
        installed = None
    for package_id, entry in sorted(packages.items()):
        package = package_load.read_package(root, package_id, entry)
        if not package.intact or installed is None:
            continue
        match = re.search(r"(?m)^requires-template:\s*>=\s*(\d+\.\d+\.\d+)\s*$", package.text("package.md"))
        need = _version_tuple(match.group(1)) if match else None
        if need is not None and need > installed:
            findings.append(Finding(
                path=".act-lock.json", line=None, kind="package-version",
                message=f"package {package_id} requires template >={match.group(1)}, the installed template is "
                        f"{'.'.join(str(n) for n in installed)} — update the template (act-update) or `remove {package_id}`"))
    owners: dict[str, list[str]] = {}
    for package_id, entry in sorted(packages.items()):
        units = entry.get("units") if isinstance(entry.get("units"), list) else []
        extends = {u for u in entry.get("extends", []) if isinstance(u, str)} if isinstance(entry.get("extends"), list) else set()
        for unit in units:
            if isinstance(unit, str):
                owners.setdefault(unit, []).append(f"{package_id}{' (extends)' if unit in extends else ''}")
    for unit, who in sorted(owners.items()):
        if len(who) > 1 and not all(item.endswith("(extends)") for item in who):
            kind, _, name = unit.partition(":")
            findings.append(Finding(
                path=".act-lock.json", line=None, kind="package-unit-twice",
                message=f"{kind} `{name}` is brought by more than one package ({', '.join(who)}) — `remove` one of them"))
    for rel in sorted(plan.copies):
        findings.append(Finding(
            path=rel, line=None, kind="package-copy",
            message=f"{rel} differs from what loading the packages gives — the next session start writes it "
                    "(a copy edited by hand is kept, see below)"))
    for message in plan.messages:
        path = message.split(":", 1)[0]
        findings.append(Finding(path=path, line=None, kind="package-copy", message=message))
    return findings


_PACKAGE_SETTINGS_RE = re.compile(r"^\s*<!--\s*act:package-settings\s+([a-z][a-z0-9-]*)\s*-->\s*$")


def check_package_settings(root: Path) -> list[Finding]:
    """A `<!-- act:package-settings <id> -->` block in docs/ai/config.md whose package has no entry in the lock (the
    package was taken out or the lock was restored without it): the answers in it belong to nothing. Fix: remove the
    block by hand, or put the package back with `packages.py add <id>`. Skipped while the lock cannot be read (the
    answers may belong to a package it records)."""
    path = root / "docs" / "ai" / "config.md"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    if (root / ".act-lock.json").exists() and actlib.read_lock_at(root) is None:
        return []
    packages = actlib.read_packages(root)
    findings: list[Finding] = []
    for number, line in enumerate(lines, start=1):
        found = _PACKAGE_SETTINGS_RE.match(line)
        if found and found.group(1) not in packages:
            package_id = found.group(1)
            findings.append(Finding(
                path="docs/ai/config.md", line=number, kind="package-settings",
                message=f"the settings block of package {package_id} has no package behind it: .act-lock.json records "
                        f"no {package_id} — fix: remove the block (from `<!-- act:package-settings {package_id} -->` "
                        f"to `<!-- /act:package-settings {package_id} -->`) by hand, or "
                        f"`python .act/scripts/packages.py add {package_id}` to bring the package back"))
    return findings


def check_worker_rules(root: Path) -> list[Finding]:
    """Worker rules that need more parts than there are SubagentStart hook entries: the parts
    beyond the last entry never reach a worker. Skipped without a CLAUDE.md."""
    if not (root / "CLAUDE.md").is_file():
        return []
    try:
        warning = rules.worker_overflow_warning(rules.worker_rule_parts(root))
    except Exception:  # noqa: BLE001 - a check that cannot assemble the parts says nothing here
        return []
    if not warning:
        return []
    return [Finding(path="CLAUDE.md", line=None, kind="worker-rules",
                    message=warning.removeprefix("warning: "))]


STATUS_SCAN_DIRS = ("docs/ai/inbox", "docs/ai/work")
_STATUS_FIELD_RE = re.compile(r"(?im)^status:\s*(.*?)\s*$")


def check_status_values(root: Path) -> list[Finding]:
    """An entry header's `status:` value outside actlib.STATUS_VALUES — the mechanism reads only
    those words (board.py, the session-start count), so a translated value silently drops the
    entry from every count. README files and the legacy archive are not entries."""
    legacy = root / entries.LEGACY_ROOT
    findings = []
    for rel in STATUS_SCAN_DIRS:
        base = root / rel
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.md")):
            if path.name.lower() == "readme.md" or legacy in path.parents:
                continue
            try:
                header = actlib.header_block(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue  # reported by check_unreadable_entries()
            match = _STATUS_FIELD_RE.search(header)
            if match and match.group(1).lower() not in actlib.STATUS_VALUES:
                findings.append(Finding(
                    path=_rel(path, root), line=None, kind="status-value",
                    message=(f"`status: {match.group(1)}` is not one of "
                             f"{', '.join(actlib.STATUS_VALUES)} — header values stay English"),
                ))
    return findings


# ---------------------------------------------------------------------------
# 20. `revisit:` dates on decisions — a decision may carry a line `revisit: YYYY-MM-DD` under its
#     heading: the day to look at it again.
#     Read: docs/project/decisions.md and docs/project/decisions/*.md (that folder only, not
#     subfolders such as an archive); never docs/ai/, so archived inbox entries cannot match.
#     Accepted line forms: `revisit: ...`, optionally after a list marker (`- `, `* `, `+ `, `1. `)
#     and with the word bold (`**revisit:** ...`); not in a quote (`> revisit:`). Only a date counts:
#     prose such as `Revisit: when the API is stable` is revisit-invalid. A line belongs to the
#     nearest heading above it; one in a fenced code block is an example and ignored. A line before
#     the first heading (header fields above `# Title`) is ignored in decisions.md and belongs to the
#     first heading of a decisions/ file (its file name if it has none). A file that is not UTF-8 is
#     skipped without a finding.
# ---------------------------------------------------------------------------

DECISION_FILES = ("docs/project/decisions.md",)
DECISION_DIRS = ("docs/project/decisions",)
_REVISIT_RE = re.compile(
    r"^\s*(?:(?:[-*+]|\d+[.)])\s+)?(?:\*\*|__)?revisit:(?:\*\*|__)?[ \t]*(.*?)\s*$", re.IGNORECASE)
_REVISIT_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?=\s|$)")
_HEADING_RE = re.compile(r"^ {0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def _decision_files(root: Path) -> list[tuple[Path, bool]]:
    """(path, is_single_decision_file): decisions.md holds many decisions, a decisions/ file one."""
    found = [(root / rel, False) for rel in DECISION_FILES if (root / rel).is_file()]
    for rel in DECISION_DIRS:
        base = root / rel
        if base.is_dir():
            found += [(p, True) for p in sorted(base.glob("*.md")) if p.is_file()]
    return found


def _revisit_lines(lines: list[str]) -> tuple[list[tuple[int, str, Optional[str]]], Optional[str]]:
    """((line number, value, heading or None) for each `revisit:` line outside fenced code, the
    first heading of the file outside fenced code)."""
    hits: list[tuple[int, str, Optional[str]]] = []
    heading: Optional[str] = None
    first: Optional[str] = None
    fence = ""  # the opening run, e.g. "```" or "~~~~"; empty outside a fence
    for number, line in enumerate(lines, start=1):
        fence_match = _FENCE_RE.match(line)
        if fence:
            # CommonMark: a closing fence uses the same character, is at least as long, has no text.
            if (fence_match and fence_match.group(1)[0] == fence[0]
                    and len(fence_match.group(1)) >= len(fence) and not fence_match.group(2).strip()):
                fence = ""
            continue
        if fence_match:
            fence = fence_match.group(1)
            continue
        head = _HEADING_RE.match(line)
        if head:
            heading = head.group(1)
            first = first or heading
            continue
        match = _REVISIT_RE.match(line)
        if match:
            hits.append((number, match.group(1), heading))
    return hits, first


def check_revisit_dates(root: Path, today: Optional[date] = None) -> list[Finding]:
    """A `revisit:` date in a decision record that has passed (kind revisit-due) or is not a real
    YYYY-MM-DD date (kind revisit-invalid — it would otherwise never fire). Today counts as not yet
    due; a decision without the line is fine. See the section comment above for the accepted forms."""
    today = today or date.today()
    findings = []
    for path, single in _decision_files(root):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue  # not UTF-8: skipped, no finding (check_unreadable_entries() covers docs/ai/ only)
        hits, first_heading = _revisit_lines(lines)
        for number, value, heading in hits:
            if heading is None and single:
                heading = first_heading or path.stem
            if heading is None:
                continue
            date_match = _REVISIT_DATE_RE.match(value)
            parsed: Optional[date] = None
            if date_match:
                try:
                    parsed = date(*(int(g) for g in date_match.groups()))
                except ValueError:
                    parsed = None
            if parsed is None:
                findings.append(Finding(
                    path=_rel(path, root), line=number, kind="revisit-invalid",
                    message=(f"decision \"{heading}\": `revisit: {value}` is not a date — "
                             f"only YYYY-MM-DD counts, put any reason on its own line"),
                ))
            elif parsed < today:
                findings.append(Finding(
                    path=_rel(path, root), line=number, kind="revisit-due",
                    message=f"decision \"{heading}\" was due for a second look on {parsed.isoformat()}",
                ))
    return findings


# ---------------------------------------------------------------------------
# 8b. Order of the project docs (R-docs-order) — the layout under docs/project/ stays findable:
#     a README.md with one line per entry in every folder of five or more entries, no index line
#     without its file, no dead relative link, no concept that is decided but still lying around.
# ---------------------------------------------------------------------------

DOCS_ORDER_MIN_ENTRIES = 5
_DOCS_PATH_TOKEN_RE = re.compile(r"^[\w.\-/]+$")
_DOCS_TICK_RE = re.compile(r"`([^`\n]+)`")
_DOCS_LINK_TARGET_RE = re.compile(r"\]\(<?([^)<>\s]+)")
_DOCS_PROJECT_PATH_RE = re.compile(r"^docs/project/[\w.\-/]+\.md$")
_DOCS_PLACEHOLDER_RE = re.compile(r"YYYY|MM-DD|NNN|[<>*{}]")  # a pattern such as YYYY-MM-DD_title.md, not a path
# an example hint (only at a word start); a path in backticks after one in the same sentence is no finding
_DOCS_EXAMPLE_HINT_RE = re.compile(r"(?<!\w)(?:e\.\s?g\.|z\.\s?B\.|for example|zum Beispiel)", re.IGNORECASE)
_DOCS_SENTENCE_END_RE = re.compile(r"[.!?](?:\s|$)")
_DOCS_PARAGRAPH_START_RE = re.compile(r"^\s*(?:#|[-*+]\s|\d+\.\s|\|)")
_QUESTION_ID_RE = re.compile(r"`Q(\d+)`")  # only an identifier in backticks is a question, not a quarter in prose
_STATUS_LINE_RE = re.compile(r"(?im)^status:\s*(.*?)\s*$")
# the header line of a collection section: `status: done · archived: 2026-10-01 · file: ...` in inline code
_SECTION_STATUS_RE = re.compile(r"(?i)(?:^|[`\s·])status:\s*([^·`]*?)\s*(?:·|`|$)")


def docs_order_enabled(root: Path) -> bool:
    """False only for `docs-order` set to `off`; a missing row, `warn` and `block` all report."""
    return actlib.read_config(root).get("docs-order", "").strip().strip("`").strip().lower() != "off"


def _read_text(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None  # reported by check_unreadable_entries() where it is an entry


def _unfenced(text: str) -> list[tuple[int, str]]:
    """(line number, line) of every line outside a fenced code block, fence lines left out."""
    out: list[tuple[int, str]] = []
    fence = None
    for number, line in enumerate(text.split("\n"), start=1):
        was_fenced, fence = fence is not None, actlib.fence_step(fence, line)
        if not was_fenced and fence is None:
            out.append((number, line))
    return out


def _after_example_hint(before: str) -> bool:
    """True when `before` (the paragraph text up to a backtick path) holds an example hint with no sentence end
    after it; backtick spans are removed first, so one hint covers a second path in the same sentence."""
    plain = _DOCS_TICK_RE.sub("", before)
    hints = list(_DOCS_EXAMPLE_HINT_RE.finditer(plain))
    return bool(hints) and not _DOCS_SENTENCE_END_RE.search(plain[hints[-1].end():])


def _git_ignored(root: Path) -> list[Path]:
    """What Git ignores below docs/ (a folder that is wholly ignored once, as the folder); empty
    without Git or outside a repository, so then nothing is skipped."""
    try:
        result = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "-o", "-i", "--exclude-standard",
                                 "--directory", "--", "docs"], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    return [root / item.rstrip("/") for item in result.stdout.split("\0") if item]


def _is_ignored(path: Path, ignored: list[Path]) -> bool:
    return any(path == item or item in path.parents for item in ignored)


def _docs_folders(project: Path, ignored: list[Path]) -> list[Path]:
    """docs/project and every visible folder below it that Git does not ignore, in path order."""
    folders = [project]
    for path in sorted(project.rglob("*")):
        if (path.is_dir() and not any(part.startswith(".") for part in path.relative_to(project).parts)
                and not _is_ignored(path, ignored)):
            folders.append(path)
    return folders


def _folder_entries(folder: Path, ignored: list[Path]) -> list[Path]:
    """The Markdown files and the folders with content directly in `folder`, README.md left out;
    what Git ignores is not an entry."""
    out: list[Path] = []
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or _is_ignored(path, ignored):
            continue
        if path.is_file() and path.suffix.lower() == ".md" and path.name.lower() != "readme.md":
            out.append(path)
        elif path.is_dir() and any(not child.name.startswith(".") and not _is_ignored(child, ignored)
                                   for child in path.rglob("*") if child.is_file()):
            out.append(path)
    return out


def _names_in(text: str, name: str, folder: bool = False) -> bool:
    """`name` appears in `text` outside a fenced block. A folder counts only as `name/` or in
    backticks: the plain word ("data as of ...") is not the folder."""
    quoted = re.escape(name)
    if folder:
        pattern = r"(?<![\w.\-])" + quoted + r"/|`" + quoted + r"`"
    else:
        pattern = r"(?<![\w.\-])" + quoted + r"(?![\w\-])"
    return any(re.search(pattern, line) for _number, line in _unfenced(text))


def _index_path(line: str) -> Optional[str]:
    """The first path token (link target or backticks) of a list item, or of the FIRST CELL of a table
    row, that looks like a Markdown file or a folder, else None. Later cells of a table row are
    content (a decision's link, an old -> new mapping), not index entries."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:].split("|", 1)[0].strip()
    elif not re.match(r"[-*+]\s", stripped):
        return None
    first: Optional[tuple[int, str]] = None
    for regex in (_DOCS_TICK_RE, _DOCS_LINK_TARGET_RE):
        match = regex.search(stripped)
        if match and (first is None or match.start() < first[0]):
            first = (match.start(), match.group(1).strip())
    if first is None:
        return None
    token = first[1]
    if (not _DOCS_PATH_TOKEN_RE.match(token) or _DOCS_PLACEHOLDER_RE.search(token)
            or not (token.endswith(".md") or token.endswith("/"))):
        return None
    return token


def _check_docs_indexes(root: Path, project: Path, ignored: list[Path]) -> list[Finding]:
    findings: list[Finding] = []
    for folder in _docs_folders(project, ignored):
        entries_here = _folder_entries(folder, ignored)
        readme = folder / "README.md"
        if not readme.is_file():
            if len(entries_here) >= DOCS_ORDER_MIN_ENTRIES:
                findings.append(Finding(
                    path=_rel(folder, root), line=None, kind="docs-index-missing",
                    message=(f"{len(entries_here)} entries but no README.md — add one with a line per "
                             "file and subfolder (R-docs-order)"),
                ))
            continue
        text = _read_text(readme)
        if text is None:
            continue
        for entry in entries_here:
            name = entry.name
            if not _names_in(text, name, entry.is_dir()):
                findings.append(Finding(
                    path=_rel(entry, root), line=None, kind="docs-index-missing",
                    message=f"{_rel(readme, root)} has no line for {name}{'/' if entry.is_dir() else ''}",
                ))
        for number, line in _unfenced(text):
            token = _index_path(line)
            if token is None:
                continue
            base = root if token.startswith("docs/") else folder
            if not (base / token).exists():
                findings.append(Finding(
                    path=_rel(readme, root), line=number, kind="docs-index-stale",
                    message=f"index line names {token}, which does not exist",
                ))
    return findings


def _check_docs_links(root: Path, docs: Path, ignored: list[Path]) -> list[Finding]:
    """Dead relative Markdown links and `docs/project/...md` paths in docs/README.md and docs/project/
    (decisions.md and the decisions/ folder: links only, their records name files that were deleted later;
    ignored files skipped)."""
    files = [docs / "README.md"] if (docs / "README.md").is_file() else []
    project = docs / "project"
    if project.is_dir():
        files += [item for item in sorted(project.rglob("*.md")) if not _is_ignored(item, ignored)]
    findings: list[Finding] = []
    for path in files:
        text = _read_text(path)
        if text is None:
            continue
        dead: list[str] = []

        def note(target: str, resolved: Path) -> None:
            if not resolved.exists() and target not in dead:
                dead.append(target)

        entries._rewrite_links(text, path.parent, lambda target, resolved: note(target, resolved))
        lines = text.split("\n")
        for target in dead:
            at = next((i for i, line in enumerate(lines, start=1) if target in line), None)
            findings.append(Finding(
                path=_rel(path, root), line=at, kind="docs-link-dead",
                message=f"link target {target} does not exist",
            ))
        seen: set[str] = set()
        records = path == project / "decisions.md" or (project / "decisions") in path.parents
        paragraph = ""  # the lines of the current paragraph before this one
        previous = 0
        for number, line in ([] if records else _unfenced(text)):
            if number != previous + 1 or not line.strip() or _DOCS_PARAGRAPH_START_RE.match(line):
                paragraph = ""  # a fence, a blank line, a heading, a list item or a table row starts afresh
            previous = number
            for match in _DOCS_TICK_RE.finditer(line):
                token = match.group(1).strip()
                if (_DOCS_PROJECT_PATH_RE.match(token) and not _DOCS_PLACEHOLDER_RE.search(token)
                        and token not in seen and not (root / token).exists()
                        and not _after_example_hint(f"{paragraph} {line[:match.start()]}")):
                    seen.add(token)
                    findings.append(Finding(
                        path=_rel(path, root), line=number, kind="docs-link-dead",
                        message=f"path {token} does not exist",
                    ))
            paragraph = "" if line.lstrip().startswith("|") else f"{paragraph} {line}"
    return findings


def _question_states(root: Path) -> dict[str, str]:
    """canonical question id -> status ("open", "answered", "done" or "") for every entry file."""
    states: dict[str, str] = {}
    for path in entries._entry_files(root):
        text = entries._safe_read(path)
        if text is None:
            continue
        if actlib.is_collection(text):  # one header per section: the inline-code line under its heading
            lines = text.removeprefix("\ufeff").split("\n")
            for entry_id, anchor_line in actlib.collection_sections(text):
                header = lines[anchor_line + 1] if anchor_line + 1 < len(lines) else ""
                found = _SECTION_STATUS_RE.search(header)
                states.setdefault(entry_id, found.group(1).lower() if found else "")
            continue
        match = _STATUS_LINE_RE.search(actlib.header_block(text))
        for entry_id in actlib.entry_ids(text):
            states.setdefault(entry_id, match.group(1).lower() if match else "")
    return states


def _check_decided_concepts(root: Path, project: Path) -> list[Finding]:
    concepts = project / "concepts"
    if not concepts.is_dir():
        return []
    states: Optional[dict[str, str]] = None
    reserved: set[str] = set()
    findings: list[Finding] = []
    for path in sorted(concepts.rglob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        text = _read_text(path)
        if text is None:
            continue
        numbers = sorted({int(m.group(1)) for _n, line in _unfenced(text) for m in _QUESTION_ID_RE.finditer(line)})
        if not numbers:
            continue
        if states is None:
            states = _question_states(root)
            reserved = {i for i in entries.reserved_ids(root).get("Q", set())}
        open_ids: list[str] = []
        resolved = 0
        for number in numbers:
            status = states.get(f"Q{number}")
            if status is None:
                resolved += 1 if f"Q{number}" in reserved else 0  # gone but once assigned; else not ours
            elif status == "open" or status not in actlib.STATUS_VALUES:
                open_ids.append(f"Q{number}")
            else:
                resolved += 1
        if open_ids or not resolved:
            continue
        findings.append(Finding(
            path=_rel(path, root), line=None, kind="docs-concept-decided",
            message=("every question it names is answered or gone — once decided, move what the build "
                     "needs into its backlog item or task and the reason into a decision record, then "
                     "archive the concept with `entries.py archive <file>` (R-docs-order)"),
        ))
    return findings


DOCS_FILE_LONG_LINES = 300
# Files directly under docs/project/ that the template's rules, roles, skills and scripts read by their path. When
# one is split, it stays as the entry file under its name and its parts go into the folder of the same name beside it.
# decisions.md is in this list for the long-file and long-line checks, but not for the missing-file check: the
# template reads a decisions/ folder of single records without it too (DECISION_FILES below).
DOCS_FIXED_PATH_FILES = ("architecture.md", "coding_rules.md", "decisions.md", "glossary.md", "integrations.md",
                         "testing.md")
DOCS_FIXED_PATH_FOLDER_ALONE = ("decisions.md",)
DOCS_LINE_LONG_CHARS = 2000


def _check_docs_file_length(root: Path, project: Path, ignored: list[Path]) -> list[Finding]:
    """A Markdown file under docs/project/ of DOCS_FILE_LONG_LINES lines or more; for a file with a fixed path the
    message names the way that keeps it findable: entry file kept, parts in the folder beside it."""
    findings: list[Finding] = []
    for path in sorted(project.rglob("*.md")):
        if _is_ignored(path, ignored) or any(part.startswith(".") for part in path.relative_to(project).parts):
            continue
        text = _read_text(path)
        count = len(text.splitlines()) if text is not None else 0
        if count >= DOCS_FILE_LONG_LINES:
            head = f"{count} lines (about {DOCS_FILE_LONG_LINES} is the limit) — "
            if path.parent == project and path.name in DOCS_FIXED_PATH_FILES:
                folder = path.stem
                message = (head + f"the template reads {path.name} by this path, so split it but keep it as the "
                           f"entry file under its name: move the parts into {folder}/ beside it and name them in "
                           "the entry file (R-docs-order)")
            else:
                message = head + "split it into a folder with a README.md and parts (R-docs-order)"
            findings.append(Finding(path=_rel(path, root), line=None, kind="docs-file-long", message=message))
    return findings


def _check_docs_fixed_paths(root: Path, project: Path, ignored: list[Path]) -> list[Finding]:
    """A file with a fixed path (DOCS_FIXED_PATH_FILES) that is missing while the folder of the same name is there
    (docs-fixed-path-missing), and a line of more than DOCS_LINE_LONG_CHARS characters in one that exists
    (docs-line-long)."""
    findings: list[Finding] = []
    for name in DOCS_FIXED_PATH_FILES:
        path = project / name
        folder = project / path.stem
        if path.is_file() and not _is_ignored(path, ignored):
            text = _read_text(path)
            for number, line in enumerate(text.splitlines(), 1) if text is not None else ():
                if len(line) > DOCS_LINE_LONG_CHARS:
                    reader = "a file every worker reads first" if name == "testing.md" else "a file the template reads by its path"
                    findings.append(Finding(
                        path=_rel(path, root), line=number, kind="docs-line-long",
                        message=(f"a line of {len(line)} characters (more than {DOCS_LINE_LONG_CHARS}) in {reader} "
                                 "— break it up or move what it holds into the journal or a part file (R-docs-order)"),
                    ))
        elif folder.is_dir() and name not in DOCS_FIXED_PATH_FOLDER_ALONE and not _is_ignored(folder, ignored):
            findings.append(Finding(
                path=_rel(path, root), line=None, kind="docs-fixed-path-missing",
                message=(f"{_rel(folder, root)}/ exists but {name} does not — the template reads {name} by this "
                         f"path; keep it as the entry file under its name and name the parts of {path.stem}/ in it "
                         "(R-docs-order)"),
            ))
    return findings


def _check_docs_index_depth(root: Path, docs: Path) -> list[Finding]:
    """An index line of docs/README.md whose first path points below a subfolder of docs/: that file
    names folders and top-level files only."""
    readme = docs / "README.md"
    text = _read_text(readme) if readme.is_file() else None
    if text is None:
        return []
    findings: list[Finding] = []
    for number, line in _unfenced(text):
        token = _index_path(line)
        if token is None:
            continue
        if f"]({token}" in line:  # a link is read relative to docs/, the folder of this README
            relative = token
        elif token.startswith("docs/"):  # a path in backticks counts only when it starts with docs/
            relative = token[len("docs/"):]
        else:
            continue
        parts = [part for part in posixpath.normpath(relative).split("/") if part and part != "."]
        if not parts or parts[0] == ".." or parts[0] == "ai":  # outside docs/; docs/ai/ is the scaffold's own area
            continue
        if len(parts) >= 2:
            findings.append(Finding(
                path=_rel(readme, root), line=number, kind="docs-index-deep",
                message=(f"index line names {token}, below a subfolder of docs/ — docs/README.md names "
                         "folders and top-level files only; move the line to that folder's README.md (R-docs-order)"),
            ))
    return findings


def check_docs_order(root: Path) -> list[Finding]:
    """The kinds of R-docs-order; nothing while `docs-order` is off or docs/ is missing."""
    docs = root / "docs"
    if not docs.is_dir() or not docs_order_enabled(root):
        return []
    findings: list[Finding] = []
    project = docs / "project"
    ignored = _git_ignored(root)
    if project.is_dir():
        findings += _check_docs_indexes(root, project, ignored)
        findings += _check_docs_file_length(root, project, ignored)
        findings += _check_docs_fixed_paths(root, project, ignored)
    findings += _check_docs_index_depth(root, docs)
    findings += _check_docs_links(root, docs, ignored)
    if project.is_dir():
        findings += _check_decided_concepts(root, project)
    return findings


# ---------------------------------------------------------------------------
# 8c. Size of the always-loaded own rules — the "Own rules" sections of docs/ai/local/rules.md and
#     docs/project/coding_rules.md load at every start, so a long one costs in every session. One
#     warning above a budget (`own-rules-budget` in docs/ai/config.md, default 6000 characters,
#     `off` or `0` skips the check), never a block; with it up to five lines that read like history.
# ---------------------------------------------------------------------------

OWN_RULES_BUDGET_DEFAULT = 6000
OWN_RULES_TOKENS_PER_CHAR = 0.386
OWN_RULES_FILES = (rules.AREAS["core"].project_file, rules.AREAS["coding"].project_file)
OWN_RULES_HISTORY_MAX = 5
_OWN_HISTORY_PATTERNS = (
    re.compile(r"\b20\d\d-\d\d-\d\d\b"),  # a date
    re.compile(r"\b(?:[BQTU]\d{1,5}|ADR-\d+)\b"),  # an entry or decision identifier
    re.compile(r"(?i)\b(?:früher|formerly|previously)\b.*\b(?:seit|since)\b"),  # "formerly ... since ..."
)


def own_rules_budget(root: Path) -> Optional[int]:
    """The budget in characters; None while the check is off. A missing, empty or unreadable value
    means the default."""
    value = actlib.read_config(root).get("own-rules-budget", "").strip().strip("`").strip().lower()
    if value == "off" or (re.fullmatch(r"\d+", value) and int(value) == 0):
        return None
    return int(value) if re.fullmatch(r"\d+", value) else OWN_RULES_BUDGET_DEFAULT


def _own_rules_section(path: Path) -> tuple[int, list[tuple[int, str]]]:
    """(line of the section's mark, [(line number, text)] of what the section holds after it): from
    the `<!-- act:own-rules -->` mark to the next `## ` heading or other mark, outside code fences.
    Found by the mark; only a file without it falls back to a heading named like the English one."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return 0, []
    start = None
    for number, raw in enumerate(lines):
        mark = rules.RE_SECTION_MARK.match(raw.strip())
        if mark and rules.MARK_TO_SECTION.get(mark.group("name").lower()) == "own-rules":
            start = number
            break
    if start is None:
        for number, raw in enumerate(lines):
            heading = rules.RE_TOP_HEADING.match(raw.rstrip())
            if heading and rules.HEADING_TO_SECTION_FALLBACK.get(heading.group("title").strip().lower()) == "own-rules":
                start = number
                break
    if start is None:
        return 0, []
    body: list[tuple[int, str]] = []
    fence: Optional[str] = None
    for number in range(start + 1, len(lines)):
        raw = lines[number]
        fence_match = RE_FENCE.match(raw.strip())
        if fence is None and fence_match:
            fence = fence_match.group(1)[0]
        elif fence is not None and fence_match and fence_match.group(1)[0] == fence:
            fence = None
        elif fence is None and (rules.RE_TOP_HEADING.match(raw.rstrip()) or rules.RE_SECTION_MARK.match(raw.strip())):
            break
        body.append((number + 1, raw))
    return start + 1, body


def _resolve_import(importer: Path, target: str) -> Optional[Path]:
    """The file an `@target` import in `importer` names, resolved like rules.py (relative to the importer's
    folder, `~` expanded, absolute allowed); None when it is not an existing file or cannot be resolved."""
    try:
        expanded = Path(target).expanduser()
        candidate = (expanded if expanded.is_absolute() else importer.parent / expanded).resolve()
    except (RuntimeError, ValueError):
        return None
    return candidate if candidate.is_file() else None


def check_own_rules_size(root: Path) -> list[Finding]:
    budget = own_rules_budget(root)
    if budget is None:
        return []
    sizes: dict[str, int] = {}
    imported: set[str] = set()
    seen: set[Path] = set()
    # What Claude Code loads, counted in hops from CLAUDE.md; without one, hops from the section's file.
    reached = set(rules.resolve_imports(root)[0]) if (root / "CLAUDE.md").is_file() else None
    history: list[tuple[int, int, str, int, str]] = []  # (-hits, order, file, line, text)

    def _add_loaded(rel: str, body: list[tuple[int, str]], imported_file: bool = False) -> None:
        # Claude Code drops block-level comments (on lines of their own) before the text reaches the
        # model, so they count neither towards the size nor as history lines.
        loaded: list[tuple[int, str, bool]] = []  # (line, text, inside a code fence)
        in_fence: Optional[str] = None
        in_comment = False
        for number, text in body:
            stripped = text.strip()
            fence_match = RE_FENCE.match(stripped)
            if not in_comment and fence_match:
                in_fence = None if in_fence else fence_match.group(1)
                loaded.append((number, text, True))
                continue
            if in_fence:
                loaded.append((number, text, True))
                continue
            if in_comment:
                in_comment = "-->" not in stripped
                continue
            if stripped.startswith("<!--"):
                in_comment = "-->" not in stripped[4:]
                continue
            loaded.append((number, text, False))
        sizes[rel] = len("\n".join(text for _, text, _ in loaded).strip())
        if imported_file:
            imported.add(rel)
        for number, text, fenced in loaded:
            if fenced:
                continue
            hits = sum(1 for pattern in _OWN_HISTORY_PATTERNS if pattern.search(text))
            if hits:
                history.append((-hits, len(history), rel, number, text.strip()))

    for rel in OWN_RULES_FILES:
        path = root / rel
        if not path.is_file():
            continue
        _, body = _own_rules_section(path)
        if not body:
            continue
        seen.add(path.resolve())
        _add_loaded(rel, body)
        # Files the section imports with `@` load at every start too: followed exactly as rules.py
        # follows them, each once, inside the project and outside `.act/`.
        section_text = "\n".join(text for _, text in body)
        queue = [(_resolve_import(path, target), 1) for _, target in rules._import_targets(section_text)]
        while queue:
            target_path, hops = queue.pop(0)
            if target_path is None or target_path in seen:
                continue
            shown = rules._real_relative(target_path, root)
            if shown is None or shown == ".act" or shown.startswith(".act/") or shown in OWN_RULES_FILES:
                continue
            if reached is not None:
                if shown not in reached:  # Claude Code stops here: it counts hops from CLAUDE.md
                    continue
            elif hops > rules.MAX_IMPORT_HOPS:
                continue
            seen.add(target_path)
            try:
                text_of_file = target_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            lines = text_of_file.splitlines()
            _add_loaded(shown, list(enumerate(lines, start=1)), imported_file=True)
            queue += [(_resolve_import(target_path, t), hops + 1) for _, t in rules._import_targets(text_of_file)]
    total = sum(sizes.values())
    if total <= budget:
        return []
    parts = ", ".join(f"{rel} {size:,}" + (" (imported)" if rel in imported else "") for rel, size in sizes.items())
    findings = [Finding(
        path=max(sizes, key=lambda rel: sizes[rel]), line=None, kind="own-rules-size",
        message=(f"the always-loaded own rules are {total:,} characters (about {round(total * OWN_RULES_TOKENS_PER_CHAR):,} "
                 f"tokens) in every session, over the budget of {budget:,} ({parts}) — keep a one-line rule each, "
                 "move incident, evidence and identifiers into the project docs (table in the Own rules "
                 "section of .act/bridges/coding_rules.md); `own-rules-budget` in docs/ai/config.md raises the "
                 "limit, `off` skips the check; also check whether parts of these rules, of the overrides under "
                 "docs/ai/local/ or of other project data under docs/ai/ would help every project on the template, "
                 + ("and file those as a backlog entry here (`feedback: local`)"
                    if actlib.read_config(root).get("feedback", "").strip().strip("`").strip().lower() == "local"
                    else "and send those as feedback (`act-feedback`)")),
    )]
    chosen = sorted(history)[:OWN_RULES_HISTORY_MAX]
    for _, _, rel, number, text in sorted(chosen, key=lambda item: (item[2], item[3])):
        shown = text if len(text) <= 100 else text[:100] + "…"
        findings.append(Finding(path=rel, line=number, kind="own-rules-size",
                                message=f"reads like history (date, identifier or \"formerly … since\"): {shown}"))
    if len(history) > len(chosen):
        findings.append(Finding(path=findings[0].path, line=None, kind="own-rules-size",
                                message=f"{len(history) - len(chosen)} more line(s) like these"))
    return findings


# ---------------------------------------------------------------------------
# 8d. Length of the changelog entries — an entry under `## [Unreleased]` in CHANGELOG.md is read by
#     everyone who updates, so a long one costs. One warning when an entry is over 250 characters
#     (switch `changelog-length` in docs/ai/config.md: warn (default) | block (= warn) | off), never a
#     block. The template's own checkout has no docs/ai/config.md, so the defaults apply there.
# ---------------------------------------------------------------------------

CHANGELOG_ENTRY_MAX = 250
CHANGELOG_SHOWN_MAX = 5
CHANGELOG_WORDS_WIDTH = 40
RE_UNRELEASED = re.compile(r"^##\s+\[unreleased\]", re.IGNORECASE)


def _config_word(root: Path, key: str, default: str) -> str:
    value = actlib.read_config(root).get(key, "").strip().strip("`").strip().lower()
    return value or default


def changelog_entries(lines: list[str]) -> list[tuple[int, str]]:
    """[(line number, text)] of the list items under `## [Unreleased]`: an item runs from its `- `
    (or `* `, `+ `) line to the next item, a heading or a blank line; its continuation lines are
    stripped and joined with one space; the text is what follows the marker. Fenced code blocks are
    skipped."""
    start = None
    for number, line in enumerate(lines):
        if RE_UNRELEASED.match(line.strip()):
            start = number + 1
            break
    if start is None:
        return []
    found: list[tuple[int, str]] = []
    current: list[str] = []
    first = 0
    fence: Optional[str] = None
    for number in range(start, len(lines)):
        line = lines[number]
        stripped = line.strip()
        fence_match = RE_FENCE.match(stripped)
        if fence is None and fence_match:  # a code block is skipped and ends the entry before it
            fence = fence_match.group(1)[0]
            if current:
                found.append((first, " ".join(current)))
            current = []
            continue
        if fence is not None:
            if fence_match and fence_match.group(1)[0] == fence:
                fence = None
            continue
        if line.startswith("## "):
            break
        if line[:2] in ("- ", "* ", "+ "):
            if current:
                found.append((first, " ".join(current)))
            current, first = [line[2:].strip()], number + 1
        elif current and stripped and not stripped.startswith("#"):
            current.append(stripped)
        else:
            if current:
                found.append((first, " ".join(current)))
            current = []
    if current:
        found.append((first, " ".join(current)))
    return found


def _first_words(text: str) -> str:
    """The start of `text`, cut at a word boundary within about CHANGELOG_WORDS_WIDTH characters."""
    if len(text) <= CHANGELOG_WORDS_WIDTH:
        return text
    cut = text[:CHANGELOG_WORDS_WIDTH]
    if text[CHANGELOG_WORDS_WIDTH] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip() + "…"


def check_changelog_length(root: Path) -> list[Finding]:
    if _config_word(root, "changelog-length", "warn") == "off":
        return []
    if _config_word(root, "changelog", "file") in ("off", "release-notes-only"):
        return []
    path = root / "CHANGELOG.md"
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    long_ones = [(number, text) for number, text in changelog_entries(lines) if len(text) > CHANGELOG_ENTRY_MAX]
    if not long_ones:
        return []
    shown = "; ".join(f"line {number}, {len(text)} characters: {_first_words(text)}"
                      for number, text in long_ones[:CHANGELOG_SHOWN_MAX])
    more = len(long_ones) - CHANGELOG_SHOWN_MAX
    count = len(long_ones)
    return [Finding(
        path="CHANGELOG.md", line=long_ones[0][0], kind="changelog-length",
        message=(f"{count} entr{'y' if count == 1 else 'ies'} under [Unreleased] "
                 f"{'is' if count == 1 else 'are'} longer than {CHANGELOG_ENTRY_MAX} characters "
                 f"(a list item with its lines joined) — {shown}"
                 + (f"; {more} more" if more > 0 else "")
                 + ". Shorten them; `changelog-length` in docs/ai/config.md set to `off` skips the check"),
    )]


# ---------------------------------------------------------------------------
# 33. The project's own Claude Code memory (R-work-memory): two notes, read-only, only when allowed.
#     ~/.claude/projects/<project folder, every character outside [A-Za-z0-9] written as `-`>/memory/*.md.
#     Read only when `outside-root-allow` in docs/ai/config.md has an entry that covers that folder
#     (`~/.claude/projects`, with or without ` (read)`); otherwise skipped without a word. Never written.
# ---------------------------------------------------------------------------

MEMORY_ENTRY_LIMIT = 50
MEMORY_SHOWN_MAX = 5
MEMORY_INDEX_NAME = "memory.md"
MEMORY_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", "dist", "build",
                              ".act-local", ".mypy_cache", ".pytest_cache", ".ruff_cache"})
MEMORY_WALK_MAX = 50000
RE_MEMORY_TICKS = re.compile(r"`([^`\n]+)`")
RE_MEMORY_RULE_ID = re.compile(r"^C?R-[a-z][a-z0-9]*(?:-[a-z0-9]+)+$")
RE_MEMORY_PATH = re.compile(r"^[\w.\-@+]+(?:/[\w.\-@+]+)+$")
RE_MEMORY_EXTENSION = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,7}$")
RE_MEMORY_HOST = re.compile(r"^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:com|org|net|io|dev|app|ai|co|me|info|eu|de|uk|us|edu|gov)$",
                            re.IGNORECASE)
RE_MEMORY_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
RE_MEMORY_LINK_TO_MD = re.compile(r"\]\([^)]*\.md(?:#[^)]*)?\)", re.IGNORECASE)
MEMORY_RULE_FILES = ("docs/ai/local/rules.md", "docs/ai/rules.md", "docs/project/coding_rules.md", "CLAUDE.md")


def _memory_allow_covers(root: Path, folder: Path, value: str) -> bool:
    """True when an entry of `outside-root-allow` (a comma list, ` (read)` behind an entry allowed) is `folder` or
    a place above it; an entry with glob characters counts when it matches `folder` or a place above it."""
    text = value.strip().strip("`").strip()
    if not text or text.lower() == "none":
        return False
    target = os.path.normcase(os.path.abspath(str(folder))).replace("\\", "/")
    places = [target]
    for parent in folder.parents:
        places.append(os.path.normcase(os.path.abspath(str(parent))).replace("\\", "/"))
    for part in text.split(","):
        part = re.sub(r"\s*\(read\)\s*$", "", part.strip().strip("`").strip(), flags=re.IGNORECASE)
        part = part.strip("`'\" ")
        if not part or part.lower().startswith("file:"):
            continue
        if part == "~" or part.startswith(("~/", "~\\")):
            full = Path.home() / part[1:].lstrip("/\\")
        elif os.path.isabs(part) or RE_MEMORY_DRIVE.match(part) or part.startswith(("/", "\\")):
            full = Path(part)
        else:
            full = root / part
        key = os.path.normcase(os.path.abspath(str(full))).replace("\\", "/").rstrip("/")
        if any(char in part for char in "*?["):
            if any(fnmatch.fnmatchcase(place, key) for place in places):
                return True
        elif key in places:
            return True
    return False


def _memory_folders(root: Path) -> list[Path]:
    """The candidate memory folders below the home directory, computed without touching the file system there; the
    name is the project path with every character outside [A-Za-z0-9] written as `-`, as Claude Code writes it
    (tried for the resolved and the plain absolute path)."""
    try:
        home = Path.home()
    except (RuntimeError, OSError):
        return []
    names: list[str] = []
    for candidate in (root.resolve(), Path(os.path.abspath(str(root)))):
        name = re.sub(r"[^A-Za-z0-9]", "-", str(candidate))
        if name not in names:
            names.append(name)
    return [home / ".claude" / "projects" / name / "memory" for name in names]


def _memory_rule_ids_exist(root: Path) -> set[str]:
    """Every rule id the project knows: the template's (both areas, retired ones left out), those of an active
    package, and any id that stands in the project's own rule files."""
    known: set[str] = set()
    for area_name in rules.AREAS:
        known |= set(_build_corpus(root, area_name).ids)
        known |= set(rules.package_rule_ids(root, area_name))
    for rel in MEMORY_RULE_FILES:
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        known |= set(re.findall(r"R-[a-z][a-z0-9]*(?:-[a-z0-9]+)+", text))
    return known


def _memory_script_names(root: Path) -> tuple[set[str], bool]:
    """The names of the `.py` files in the project (a bounded walk that skips build, dependency and throwaway
    folders) and whether the walk was complete."""
    names: set[str] = set()
    seen = 0
    for _folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in MEMORY_SKIP_DIRS]
        for name in files:
            seen += 1
            if name.endswith(".py"):
                names.add(name)
        if seen > MEMORY_WALK_MAX:
            return names, False
    return names, True


def _memory_references(text: str) -> list[tuple[int, str, str]]:
    """(line, kind, token) for every backticked rule id, `.py` script and project-relative file path in `text`;
    kind is `rule`, `script` or `path`. Absolute, home, parent-relative and URL words, globs and placeholders
    are none of these."""
    found: list[tuple[int, str, str]] = []
    for number, line in enumerate(text.splitlines(), 1):
        for span in RE_MEMORY_TICKS.findall(line):
            span = span.strip()
            if RE_MEMORY_RULE_ID.match(span):
                found.append((number, "rule", span))
                continue
            in_drive_path = False  # the previous word belongs to a drive path (a path with spaces is split here)
            for word in span.split():
                bare = word.strip("\"'(),;")
                # the raw word decides: a word with a backslash and no slash right after a drive path word is
                # one more part of that path
                follows = in_drive_path and "\\" in bare and "/" not in bare
                in_drive_path = follows or bool(RE_MEMORY_DRIVE.match(bare))
                if follows:
                    continue
                token = bare
                token = re.sub(r"(?::\d+(?:-\d+)?)?(?:#\S*)?$", "", token)
                token = token.replace("\\", "/")
                while token.startswith("./"):
                    token = token[2:]
                if (not token or token.startswith(("-", "~", "/", "@", "$", "..")) or RE_MEMORY_DRIVE.match(token)
                        or "://" in token or any(char in token for char in "*?<>{}[]$|=%")
                        or RE_MEMORY_HOST.match(token.split("/", 1)[0])):
                    continue
                if token.endswith(".py"):
                    found.append((number, "script", token))
                elif RE_MEMORY_PATH.match(token) and RE_MEMORY_EXTENSION.search(token):
                    found.append((number, "path", token))
    return found


def check_memory(root: Path) -> list[Finding]:
    """Two notes on the project's own Claude Code memory folder (`memory-dead-ref`, `memory-size`). Reads it only
    when `outside-root-allow` covers it; never writes there."""
    allow = actlib.read_config(root).get("outside-root-allow", "")
    if allow.strip().strip("`").strip().lower() in ("", "none"):
        return []  # nothing allowed: not even a look at the home directory
    folder: Optional[Path] = None
    for candidate in _memory_folders(root):
        if not _memory_allow_covers(root, candidate, allow):
            continue  # not allowed: no file system call under the home directory
        if candidate.is_dir():
            folder = candidate
            break
    if folder is None:
        return []
    try:
        files = sorted(p for p in folder.glob("*.md") if p.is_file())
    except OSError:
        return []
    shown = "~/.claude/projects/<project>/memory"  # never the encoded project path: it carries account names
    ids: Optional[set[str]] = None
    scripts: Optional[set[str]] = None
    walk_complete = True
    entries_count = 0
    findings: list[Finding] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if path.name.lower() == MEMORY_INDEX_NAME:
            entries_count += sum(1 for line in text.splitlines()
                                 if line.lstrip()[:2] in ("- ", "* ") and not RE_MEMORY_LINK_TO_MD.search(line))
        else:
            entries_count += 1
        dead: list[tuple[int, str]] = []
        for number, kind, token in _memory_references(text):
            if kind == "rule":
                if ids is None:
                    ids = _memory_rule_ids_exist(root)
                missing = token not in ids
            elif kind == "script" and "/" not in token:
                if scripts is None:
                    scripts, walk_complete = _memory_script_names(root)
                if not walk_complete:
                    continue  # a bare name cannot be told dead from a file the walk never reached
                missing = token not in scripts and not os.path.lexists(root / token)
            else:
                missing = not os.path.lexists(root / token)
            if missing and all(token != seen for _, seen in dead):
                dead.append((number, token))
        if dead:
            names = ", ".join(f"`{token}`" for _, token in dead[:MEMORY_SHOWN_MAX])
            more = len(dead) - MEMORY_SHOWN_MAX
            findings.append(Finding(
                path=f"{shown}/{path.name}", line=dead[0][0], kind="memory-dead-ref",
                message=(f"names {names}{f' and {more} more' if more > 0 else ''}, not in the project any more — "
                         "change or delete the entry, never write a contradicting one beside it (`R-work-memory`)"),
            ))
    if not walk_complete:
        findings.append(Finding(
            path=shown, line=None, kind="memory-dead-ref",
            message=("bare script names not checked: the project holds more files than the lookup reads "
                     f"({MEMORY_WALK_MAX}); entries with a path were checked"),
        ))
    if entries_count > MEMORY_ENTRY_LIMIT:
        findings.append(Finding(
            path=shown, line=None, kind="memory-size",
            message=(f"{entries_count} memory entries (more than {MEMORY_ENTRY_LIMIT}) — what holds for every clone of "
                     "the project belongs in an own rule or a learning, an outdated entry is changed or deleted "
                     "(`R-work-memory`)"),
        ))
    return findings


# ---------------------------------------------------------------------------
# 9. .act/MANIFEST.json drift — a project's .act/ hand-edited since the last update, or, in the
#    template's own checkout, .act/ changed without re-running `manifest.py --write` before
#    committing (the template ships its own MANIFEST.json now, so this same comparison
#    that update.py's step 2 already runs against a project's copy also catches the template
#    maintainer's own checkout going stale — one comparison, reused, no separate git-hook wiring
#    to install and keep working across clones/worktrees).
# ---------------------------------------------------------------------------

def check_manifest_drift(root: Path) -> list[Finding]:
    manifest_path = root / ".act" / "MANIFEST.json"
    if not manifest_path.is_file():
        return []
    try:
        recorded = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [Finding(path=_rel(manifest_path, root), line=None, kind="manifest",
                         message="not valid JSON, cannot compare against .act/")]
    if not isinstance(recorded, dict):
        return [Finding(path=_rel(manifest_path, root), line=None, kind="manifest",
                         message="not a JSON object, cannot compare against .act/")]
    # A project (has .act-lock.json) reaches this state through update.py, which rescues a hand
    # edit under .act/ to docs/ai/local/ before overwriting it. Pointing it at `manifest.py
    # --write` instead -- as before -- would make the very next update.py run accept the edit
    # silently, no rescue, no re-review; that advice belongs only to the template's own checkout,
    # which is never a project and so has no lock file.
    is_project = (root / ".act-lock.json").is_file()
    resolve_hint = (
        "run `update.py` to reconcile it (rescues a hand edit to docs/ai/local/); to keep a "
        "change, put it in docs/ai/local/ as an override - never rewrite the manifest here"
    ) if is_project else "run `manifest.py --write`"
    current = manifest_mod.collect_files(root / ".act")
    findings = []
    for path, recorded_hash in sorted(recorded.items()):
        if path not in current:
            findings.append(Finding(path=f".act/{path}", line=None, kind="manifest",
                                     message="missing on disk, still listed in MANIFEST.json"))
        elif current[path] != recorded_hash:
            findings.append(Finding(path=f".act/{path}", line=None, kind="manifest",
                                     message=f"modified since MANIFEST.json was written ({resolve_hint})"))
    for path in sorted(current):
        if path not in recorded:
            findings.append(Finding(path=f".act/{path}", line=None, kind="manifest",
                                     message=f"added since MANIFEST.json was written ({resolve_hint})"))
    return findings


# ---------------------------------------------------------------------------
# 16. Tier proposals from recorded worker outcomes
# ---------------------------------------------------------------------------

# Thresholds are this check's own proposal, not a fixed standard: over the last 30 outcomes of a
# role/tier (the window; fewer outcomes, no proposal), 60% (18 of 30) or more reworked or
# escalated suggests raising the tier; older outcomes drop out of the window. It
# only ever writes a finding, or with --inbox an inbox question -- never docs/ai/config.md itself
# (a tier is never silently switched). There is no proposal in the other direction: accepted
# outcomes cannot show that a cheaper tier would have found the same, least of all for a
# reviewing role, so lowering a tier stays the owner's own idea.
_TIER_PROPOSAL_WINDOW = 30
_TIER_PROPOSAL_RAISE_RATIO = 0.6
# A proposal that was already filed is not filed again until at least this many further outcomes
# have been recorded for the same role/tier -- new material, not the same count after the owner
# decided to leave the tier as it is: a whole new window.
_TIER_PROPOSAL_RENEW_AFTER = _TIER_PROPOSAL_WINDOW
_TIER_MEMORY_FILE = Path(".act-local") / "tier-proposals.json"


def _tier_memory(root: Path) -> dict[str, tuple[int, str]]:
    """role|tier -> (number of outcomes, date YYYY-MM-DD) when that proposal was last filed (empty
    if there is no memory yet or it cannot be read -- then every proposal counts as new). The
    older form, a bare count, reads as filed on an unknown day ("")."""
    try:
        data = json.loads((root / _TIER_MEMORY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    memory: dict[str, tuple[int, str]] = {}
    for key, value in data.items():
        if isinstance(value, int) and not isinstance(value, bool):
            memory[str(key)] = (value, "")
        elif (isinstance(value, dict) and isinstance(value.get("count"), int)
              and not isinstance(value["count"], bool)):
            filed = value.get("filed")
            memory[str(key)] = (value["count"], filed if isinstance(filed, str) else "")
    return memory


def _recent_window(store: dict, role: str, tier: str) -> list[str]:
    """The last outcomes recorded for role/tier, oldest first, at most _TIER_PROPOSAL_WINDOW of
    them. Empty when usage.json has no order for this role/tier (a file written before the order
    was kept): there is then no window and no proposal until new outcomes fill it."""
    recent = (store.get("roles", {}).get(role) or {}).get("recent")
    items = recent.get(tier) if isinstance(recent, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if item in ("accepted", "reworked", "escalated")][-_TIER_PROPOSAL_WINDOW:]


def _window_counts(store: dict, role: str, tier: str) -> tuple[int, int, int]:
    """(accepted, reworked, escalated) within the window of role/tier."""
    window = _recent_window(store, role, tier)
    return window.count("accepted"), window.count("reworked"), window.count("escalated")


def _tier_proposals(root: Path) -> list[tuple[str, int, Finding]]:
    """(role|tier key, outcomes counted in total, finding) for every role/tier whose window of
    the last _TIER_PROPOSAL_WINDOW outcomes is full and over the ratio, filed before or not."""
    try:
        import usage
    except ImportError:
        return []
    store = usage.consolidate(root)
    found: list[tuple[str, int, Finding]] = []
    for role in sorted(store.get("roles", {})):
        outcomes = store["roles"][role].get("outcomes") or {}
        for tier in sorted(outcomes):
            counts = outcomes[tier] if isinstance(outcomes[tier], dict) else {}
            overall = sum(counts.get(kind) if isinstance(counts.get(kind), int)
                          and not isinstance(counts.get(kind), bool) else 0
                          for kind in ("accepted", "reworked", "escalated"))
            window = _recent_window(store, role, tier)
            trouble = window.count("reworked") + window.count("escalated")
            tier_label = tier or "(no tier)"
            if (len(window) >= _TIER_PROPOSAL_WINDOW
                    and trouble / len(window) >= _TIER_PROPOSAL_RAISE_RATIO):
                found.append((f"{role}|{tier}", max(overall, len(window)), Finding(
                    path=".act-local/usage.json", line=None, kind="tier-proposal",
                    message=(f"role `{role}` at tier `{tier_label}`: {trouble} of the last {len(window)} "
                             "outcomes reworked or escalated -- consider a higher tier "
                             "(R-role-outcome)"),
                )))
    return found


def _new_tier_proposals(root: Path) -> list[tuple[str, int, Finding]]:
    """The proposals not filed yet, or filed when far fewer outcomes were recorded. Counts only
    grow, so fewer outcomes than remembered means usage.json was reset: the memory no longer
    applies and the proposal counts as new."""
    memory = _tier_memory(root)
    return [(key, total, finding) for key, total, finding in _tier_proposals(root)
            if key not in memory or total < memory[key][0]
            or total >= memory[key][0] + _TIER_PROPOSAL_RENEW_AFTER]


# The tiers a role moves up through, one step at a time. .act/tiers.json maps each name to a model
# per tool but does not order them (its "high" entry is a reasoning bump, not a step), so the
# order lives here.
_TIER_LADDER = ("light", "standard", "elevated", "expert")
# Columns of the table under <!-- act:roles --> in docs/ai/config.md (Role, Tier, Reasoning, Model).
_ROLES_TABLE_COLUMNS = 4


def _next_tier(tier: str) -> Optional[str]:
    """The tier one step above `tier`, or None for the top tier, an empty or an unknown one."""
    if tier not in _TIER_LADDER:
        return None
    index = _TIER_LADDER.index(tier) + 1
    return _TIER_LADDER[index] if index < len(_TIER_LADDER) else None


def _outcome_counts(store: dict, role: str, tier: str) -> tuple[int, int, int]:
    """(accepted, reworked, escalated) recorded for role/tier in usage.json's `store`."""
    outcomes = (store.get("roles", {}).get(role) or {}).get("outcomes") or {}
    counts = outcomes.get(tier) if isinstance(outcomes.get(tier), dict) else {}
    accepted, reworked, escalated = (
        counts.get(kind) if isinstance(counts.get(kind), int) and not isinstance(counts.get(kind), bool)
        else 0 for kind in ("accepted", "reworked", "escalated"))
    return accepted, reworked, escalated


def _related_roles(role: str, store: dict) -> list[str]:
    """`role` itself, then its counterpart that has recorded outcomes: the base role of an
    `<x>-high` variant, or the `<x>-high` variant of a base role."""
    other = role[:-len("-high")] if role.endswith("-high") else f"{role}-high"
    roles = [role]
    if other and other in store.get("roles", {}) and (store["roles"][other].get("outcomes") or {}):
        roles.append(other)
    return roles


def _tier_facts(store: dict, role: str, tier: str) -> dict:
    """The numbers of one tier proposal, from `store` (usage.json) and this check's threshold
    constants, never from fixed text."""
    accepted, reworked, escalated = _window_counts(store, role, tier)
    trouble = reworked + escalated
    return {"trouble": trouble, "window_size": accepted + trouble,
            "total": sum(_outcome_counts(store, role, tier)),
            "percent": round(_TIER_PROPOSAL_RAISE_RATIO * 100), "nxt": _next_tier(tier)}


def _config_role(role: str) -> str:
    # A generated `<x>-high` variant has no row of its own in § Roles: it runs at its base role's
    # tier, one reasoning step further (init.py), so only the base role's row raises it.
    return role[:-len("-high")] if role.endswith("-high") else role


def tier_numbers_text(store: dict, role: str, tier: str, language: str) -> str:
    """The numbers of the tier proposal for `role` at `tier` that go into its question: the finding, the
    table, what applying it means."""
    def loc(en: str, de: str) -> str:
        return actlib.localized(language, en, de)

    facts = _tier_facts(store, role, tier)
    trouble, window_size, total = facts["trouble"], facts["window_size"], facts["total"]
    percent, nxt = facts["percent"], facts["nxt"]
    no_tier = loc("(no tier)", "(ohne Stufe)")
    at_tier = loc(f"at tier `{tier}`", f"auf der Stufe `{tier}`") if tier else loc("with no tier", "ohne Stufe")
    rows = [loc("| Role | Tier | accepted | reworked | escalated | reworked or escalated, since the start "
                f"| reworked or escalated, last {_TIER_PROPOSAL_WINDOW} |",
                "| Rolle | Stufe | angenommen | nachgearbeitet | eskaliert | nachgearbeitet oder eskaliert, "
                f"seit Beginn | nachgearbeitet oder eskaliert, letzte {_TIER_PROPOSAL_WINDOW} |"),
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |"]
    def ladder_order(tier_name: str) -> tuple[int, str]:
        rank = _TIER_LADDER.index(tier_name) if tier_name in _TIER_LADDER else len(_TIER_LADDER)
        return rank, tier_name

    for name in _related_roles(role, store):
        for tier_name in sorted(store["roles"][name].get("outcomes") or {}, key=ladder_order):
            a, r, e = _outcome_counts(store, name, tier_name)
            tier_cell = f"`{tier_name}`" if tier_name else no_tier
            wa, wr, we = _window_counts(store, name, tier_name)
            rows.append(f"| `{name}` | {tier_cell} | {a} | {r} | {e} | {r + e}/{a + r + e} | "
                        f"{wr + we}/{wa + wr + we} |")
    empty_cells = " |" * (_ROLES_TABLE_COLUMNS - 2)
    config_role = _config_role(role)
    next_numbers = ""
    if nxt:
        na, nr, ne = _outcome_counts(store, role, nxt)
        if na + nr + ne:
            next_numbers = " " + loc(
                f"On `{nxt}`, `{role}` has {na + nr + ne} outcomes, {nr + ne} of them reworked or escalated.",
                f"Auf `{nxt}` hat `{role}` {na + nr + ne} Ergebnisse, davon {nr + ne} nachgearbeitet oder eskaliert.")
        applied = loc(f"Applied, that is a row in `docs/ai/config.md` § Roles: `| {config_role} | {nxt} |{empty_cells}`.",
                      f"Umgesetzt wäre das diese Zeile in `docs/ai/config.md` § Rollen: "
                      f"`| {config_role} | {nxt} |{empty_cells}`.")
    else:
        applied = loc(f"Applied, that means setting a higher tier for `{config_role}` in `docs/ai/config.md` § Roles.",
                      f"Umgesetzt hieße das, eine höhere Stufe für `{config_role}` in `docs/ai/config.md` § Rollen "
                      "zu setzen.")
    if config_role != role:
        applied += " " + loc(
            f"`{role}` has no row of its own: it runs at the tier of `{config_role}`, so the row raises both.",
            f"`{role}` hat keine eigene Zeile: Die Rolle läuft auf der Stufe von `{config_role}`, die Zeile hebt "
            "also beide an.")
        if nxt == _TIER_LADDER[-1]:
            applied += " " + loc(
                f"On `{nxt}` there is no `{role}` any more; `{config_role}` takes its work.",
                f"Auf `{nxt}` entfällt `{role}`, `{config_role}` übernimmt seine Arbeit.")
    applied += " " + loc(f"Every run of `{config_role}` gets more expensive.",
                         f"Jeder Lauf von `{config_role}` wird damit teurer.")
    lines = [
        loc(f"**Finding (`R-role-outcome`):** Role `{role}` has {total} outcomes {at_tier}; of the last "
            f"{window_size}, {trouble} were reworked or escalated. Once {_TIER_PROPOSAL_WINDOW} outcomes are "
            f"recorded, the doctor proposes a higher tier when at least {percent}% of the last "
            f"{_TIER_PROPOSAL_WINDOW} were reworked or escalated; older outcomes drop out. The numbers from "
            "`.act-local/usage.json`:",
            f"**Befund (`R-role-outcome`):** Die Rolle `{role}` hat {at_tier} {total} Ergebnisse; von den "
            f"letzten {window_size} wurden {trouble} nachgearbeitet oder eskaliert. Sind {_TIER_PROPOSAL_WINDOW} "
            f"Ergebnisse erfasst, schlägt der Doctor eine höhere Stufe vor, wenn mindestens {percent} % der "
            f"letzten {_TIER_PROPOSAL_WINDOW} nachgearbeitet oder eskaliert wurden; ältere fallen heraus. "
            "Die Zahlen aus `.act-local/usage.json`:"),
        "", *rows, "",
        loc("The numbers do not show what caused the rework: an unclear assignment or a model that is too weak.",
            "Die Zahlen zeigen nicht, woran die Nacharbeit lag: an einem unklaren Auftrag oder an einem zu schwachen Modell.")
        + next_numbers,
        "", applied,
    ]
    return "\n".join(lines)


def tier_question_text(store: dict, role: str, tier: str, language: str) -> tuple[str, str]:
    """(title, body) of the inbox question for the proposal to raise `role` at `tier`. The hint is
    two sentences; the numbers (tier_numbers_text) follow it in the question itself, then the options.
    The recommended option comes first, as a), marked `(Recommended)` right after the letter."""
    def loc(en: str, de: str) -> str:
        return actlib.localized(language, en, de)

    facts = _tier_facts(store, role, tier)
    trouble, window_size, percent, nxt = facts["trouble"], facts["window_size"], facts["percent"], facts["nxt"]
    total = facts["total"]
    empty_cells = " |" * (_ROLES_TABLE_COLUMNS - 2)
    config_role = _config_role(role)
    title = loc(f"{role}: {trouble} of the last {window_size} outcomes reworked or escalated - raise the tier?",
                f"{role}: {trouble} der letzten {window_size} Ergebnisse nachgearbeitet oder eskaliert - "
                "Stufe anheben?")
    if nxt:
        raise_tier = loc(f"Raise the tier: put the row `| {config_role} | {nxt} |{empty_cells}` into "
                         "`docs/ai/config.md` § Roles.",
                         f"Stufe anheben: die Zeile `| {config_role} | {nxt} |{empty_cells}` in "
                         "`docs/ai/config.md` § Rollen eintragen.")
    else:
        raise_tier = loc(f"Raise the tier: set a higher tier for `{config_role}` in `docs/ai/config.md` § Roles.",
                         f"Stufe anheben: eine höhere Stufe für `{config_role}` in `docs/ai/config.md` § Rollen "
                         "setzen.")
    renew_at = total + _TIER_PROPOSAL_RENEW_AFTER
    hint = loc(f"`{role}` had {trouble} of its last {window_size} outcomes reworked or escalated "
               f"(`R-role-outcome`; a proposal starts at {percent}% of the last {_TIER_PROPOSAL_WINDOW}). "
               "The numbers, the table and what a higher tier costs follow.",
               f"`{role}` hatte {trouble} der letzten {window_size} Ergebnisse nachgearbeitet oder eskaliert "
               f"(`R-role-outcome`; ein Vorschlag beginnt bei {percent} % der letzten {_TIER_PROPOSAL_WINDOW}). "
               "Es folgen die Zahlen, die Tabelle und was eine höhere Stufe kostet.")
    lines = [
        hint, "", tier_numbers_text(store, role, tier, language), "",
        "- **a)** " + loc("(Recommended) Look at the cases first: check the journal and transcripts of the reworked "
                          "and escalated runs for the cause, then decide. Effort: about 15 minutes of reading. The "
                          "numbers alone do not show whether a higher tier helps.",
                          "(Empfehlung) Erst die Fälle ansehen: Journal und Transkripte der nachgearbeiteten und "
                          "eskalierten Läufe auf die Ursache prüfen, dann entscheiden. Aufwand: etwa 15 Minuten "
                          "Lesen. Die Zahlen allein zeigen nicht, ob eine höhere Stufe hilft."),
        "",
        f"- **b)** {raise_tier} " + loc("Effort: one table row, a minute.", "Aufwand: eine Tabellenzeile, eine Minute."),
        "",
        "- **c)** " + loc(f"Leave it. The proposal comes back after {_TIER_PROPOSAL_RENEW_AFTER} more outcomes, at "
                          f"{renew_at}, if at least {percent}% of the then last {_TIER_PROPOSAL_WINDOW} are reworked "
                          "or escalated. Effort: none.",
                          f"So lassen. Der Vorschlag kommt nach {_TIER_PROPOSAL_RENEW_AFTER} weiteren Ergebnissen wieder, "
                          f"also bei {renew_at}, wenn dann noch mindestens {percent} % der letzten "
                          f"{_TIER_PROPOSAL_WINDOW} nachgearbeitet oder eskaliert sind. Aufwand: keiner."),
        "",
    ]
    return title, "\n".join(lines) + "\n"


def file_tier_questions(root: Path) -> list[Path]:
    """Write one inbox question (kind: question, answer line last, the role's numbers inside it) for every
    proposal not filed yet, note the outcome count of each one actually written, and return the files. A proposal
    whose question is written never comes back until _TIER_PROPOSAL_RENEW_AFTER more outcomes are
    recorded, however many questions are archived meanwhile. Each question is noted right
    after it is written. Best effort: a question that cannot be written is skipped with a warning
    and returns with the next run; a memory that cannot be written is warned about, since the same
    question would then be filed again with every run."""
    new = _new_tier_proposals(root)
    if not new:
        return []
    try:
        import usage
    except ImportError:
        return []
    store = usage.consolidate(root)
    language = actlib.docs_language(root)
    written: list[Path] = []
    for key, total, _ in new:
        role, _, tier = key.partition("|")
        try:
            title, body = tier_question_text(store, role, tier, language)
            path, _ = entries.create_entry(root, "question", title, body=body, answer_block=True)
        except (OSError, ValueError) as exc:
            print(f"doctor.py: tier proposal {key!r} not filed as a question: {exc}", file=sys.stderr)
            continue
        written.append(path)
        if not remember_tier_proposals(root, {key: total}):
            print(f"doctor.py: could not write {_TIER_MEMORY_FILE.as_posix()} -- the question for {key!r} "
                  "will be filed again with the next run", file=sys.stderr)
    return written


def remember_tier_proposals(root: Path, filed: dict[str, int]) -> bool:
    """Note the outcome count of each proposal whose question was written (key -> count), so the
    same proposal does not come back with each run until new outcomes have piled up. An unreadable
    memory is replaced by one holding `filed`. Returns False if the memory cannot be written."""
    if not filed:
        return True
    memory = _tier_memory(root)
    today = date.today().isoformat()
    memory.update({key: (total, today) for key, total in filed.items()})
    path = root / _TIER_MEMORY_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {key: {"count": count, "filed": filed_on} for key, (count, filed_on) in memory.items()}
        path.write_bytes((json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    except OSError:
        return False
    return True


# --- Worker refusals ------------------------------------------------------------------------------
# The dispatcher counts every refusal of a check silently (usage.py record_refusal). --inbox files no question about
# them any more: it closes a still-open, unanswered question of the earlier kind (slug worker-refusals-<check>) with
# a note, and the console output names the counts in one line when they do not go out with the feedback. A count is only
# identifiers (check, role), no command, no path. _REFUSAL_WINDOW_DAYS and _REFUSAL_THRESHOLD also serve the two
# kinds of question below.
_REFUSAL_WINDOW_DAYS = 7
_REFUSAL_THRESHOLD = 3
_REFUSAL_REPORT_DAYS = 30  # what usage.json keeps of the counts


_REFUSAL_NOTE_EN = ("The template no longer asks about refusing checks. The refusal counts now go out with the "
                    "feedback or, where the feedback setting does not send them, stand in one line of the act-doctor "
                    "report. This question is closed without an answer.")
_REFUSAL_NOTE_DE = ("Die Vorlage fragt nicht mehr nach sperrenden Prüfungen. Die Zahlen der Sperren gehen jetzt mit "
                    "der Rückmeldung mit oder stehen, wo die Einstellung der Rückmeldung sie nicht sendet, in einer "
                    "Zeile im Bericht von act-doctor. Diese Frage wird ohne Antwort geschlossen.")


def _refusal_question_closable(text: str) -> bool:
    """True for an open question with an answer label and nothing under it (neither on the label's line nor below)."""
    header = actlib.header_block(text)
    status = _STATUS_FIELD_RE.search(header)
    if not re.search(r"(?im)^kind:\s*question\s*$", header) or not status or status.group(1).lower() != "open":
        return False
    parts = _split_at_label(_body_lines(text))
    return parts is not None and not parts[1]


def close_refusal_questions(root: Path) -> list[tuple[str, str]]:
    """Close every open, unanswered inbox question `*-worker-refusals-*` of the earlier kind: a note under its answer
    label (in the docs language), `status: done`, archived (entries.cmd_archive). One with text under the label or
    another status is left byte for byte. Returns (inbox path, archive path), relative to the project. Best effort:
    one that cannot be archived is put back as it was."""
    inbox = root / actlib.INBOX_DIR
    note = actlib.localized(actlib.docs_language(root), _REFUSAL_NOTE_EN, _REFUSAL_NOTE_DE)
    closed: list[tuple[str, str]] = []
    for path in sorted(inbox.glob("*-worker-refusals-*.md")) if inbox.is_dir() else []:
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not _refusal_question_closable(text):
            continue
        newline = "\r\n" if b"\r\n" in raw else "\n"
        try:
            path.write_bytes((text.rstrip() + newline * 2 + note + newline).encode("utf-8"))
        except OSError as exc:
            print(f"doctor.py: refusal question {path.name} not closed: {exc}", file=sys.stderr)
            continue
        with contextlib.redirect_stdout(io.StringIO()):
            status = entries.cmd_archive(root, str(path))
        archived = root / entries.ARCHIVE_DIR / path.name
        if status != 0 or path.exists():
            if archived.exists():
                # The archive copy is written: restoring the original would leave the question twice.
                print(f"doctor.py: refusal question {path.name}: archiving failed after the copy was written, "
                      f"left in the archive state ({_rel(archived, root)})", file=sys.stderr)
            else:
                try:
                    path.write_bytes(raw)
                except OSError:
                    pass
                print(f"doctor.py: refusal question {path.name} not closed (archiving failed)", file=sys.stderr)
            continue
        closed.append((_rel(path, root), _rel(root / entries.ARCHIVE_DIR / path.name, root)))
    return closed


def _refusal_counts_sent(root: Path) -> bool:
    """True when feedback.py sends `usage` (with the refusal counts): the same gate as its _build_payload -- a mode
    that sends at all (not `off`, not `local`) and `c` in `feedback-scope`. Not told: False, so the line is shown."""
    try:
        import feedback
        config = actlib.read_config(root)
        return feedback._mode(config) not in ("off", "local") and "c" in feedback._scope(config)
    except Exception:  # noqa: BLE001 -- not told, the counts count as not sent
        return False


def refusal_report_line(root: Path) -> str:
    """`Check refusals (30 days): write_scope 4 (builder 3, main 1), cd_git 1 (explorer 1)` -- every counted role,
    checks and roles by count descending, then name. Empty when the counts go out with the feedback or there is no
    refusal."""
    if _refusal_counts_sent(root):
        return ""
    try:
        import usage
        counts = usage.refusal_counts(root, _REFUSAL_REPORT_DAYS)
    except Exception:  # noqa: BLE001 -- no counts, no line
        return ""
    totals = {check: sum(number for number in roles.values() if number > 0) for check, roles in counts.items()}
    parts = []
    for check in sorted((name for name in counts if totals[name] > 0), key=lambda name: (-totals[name], name)):
        roles = sorted(((role, number) for role, number in counts[check].items() if number > 0),
                       key=lambda item: (-item[1], item[0]))
        parts.append(f"{check} {totals[check]} (" + ", ".join(f"{role} {number}" for role, number in roles) + ")")
    return f"Check refusals ({_REFUSAL_REPORT_DAYS} days): " + ", ".join(parts) if parts else ""


# --- Repeated rework reasons and auto-mode blocks ---------------------------------------------------
# Two questions from numbers usage.py keeps (only role names,
# reason words and tool names, never a command, path or content). Rework: a role given the same reason edge-case,
# assignment or decision (never the reason `worker`, which feeds the tier proposal) at least _REFUSAL_THRESHOLD
# times in _REFUSAL_WINDOW_DAYS days. Auto mode: at least _REFUSAL_THRESHOLD blocks (the PermissionDenied event) in the
# window. Each kind: one question bundling every pair over the threshold, none while one is open, none within
# _REFUSAL_WINDOW_DAYS days of the last one (memory file under .act-local/).
_REWORK_REASONS = ("edge-case", "assignment", "decision")
_REWORK_SLUG = "rework-reasons"
_REWORK_MEMORY_FILE = Path(".act-local") / "rework-proposals.json"
_DENIAL_SLUG = "auto-mode-denials"
_DENIAL_MEMORY_FILE = Path(".act-local") / "denial-proposals.json"


def _count_question_due(root: Path, slug: str, memory_file: Path) -> bool:
    """False while a question with `slug` is open or one was filed within _REFUSAL_WINDOW_DAYS days."""
    inbox = root / actlib.INBOX_DIR
    for path in inbox.glob(f"*-{slug}.md") if inbox.is_dir() else []:
        try:
            if re.search(r"^status:\s*open\b", path.read_text(encoding="utf-8"), re.MULTILINE):
                return False
        except (OSError, UnicodeDecodeError):
            continue
    try:
        data = json.loads((root / memory_file).read_text(encoding="utf-8"))
        filed = date.fromisoformat(str(data.get("filed", ""))) if isinstance(data, dict) else None
    except (OSError, ValueError):
        filed = None
    return filed is None or filed.toordinal() <= date.today().toordinal() - _REFUSAL_WINDOW_DAYS


def _note_count_question(root: Path, memory_file: Path) -> None:
    try:
        (root / memory_file).parent.mkdir(parents=True, exist_ok=True)
        actlib.write_text_atomic(root / memory_file,
                                 json.dumps({"filed": date.today().isoformat()}, indent=2) + "\n")
    except OSError:
        print(f"doctor.py: could not write {memory_file.as_posix()}", file=sys.stderr)


def _rework_pairs(root: Path) -> dict[str, dict[str, int]]:
    """role -> {reason: times} for every pair of reason (edge-case, assignment, decision) that reached the threshold."""
    try:
        import usage
        counts = usage.rework_reason_counts(root, _REFUSAL_WINDOW_DAYS)
    except Exception:  # noqa: BLE001 -- no counts, no question
        return {}
    found: dict[str, dict[str, int]] = {}
    for role, words in sorted(counts.items()):
        over = {word: number for word, number in words.items()
                if word in _REWORK_REASONS and number >= _REFUSAL_THRESHOLD}
        if over:
            found[role] = over
    return found


def _denial_counts(root: Path) -> dict[str, dict[str, int]]:
    """role -> {tool name: blocks} when the blocks of the window reach the threshold, else empty."""
    try:
        import usage
        counts = usage.denial_counts(root, _REFUSAL_WINDOW_DAYS)
    except Exception:  # noqa: BLE001 -- no counts, no question
        return {}
    total = sum(number for tools in counts.values() for number in tools.values())
    return counts if total >= _REFUSAL_THRESHOLD else {}


def _split_text(counts: dict[str, dict[str, int]]) -> str:
    return "; ".join(
        f"`{role}`: " + ", ".join(f"`{word}` {number}" for word, number in
                                  sorted(words.items(), key=lambda item: (-item[1], item[0])))
        for role, words in sorted(counts.items()))


def rework_question_text(pairs: dict[str, dict[str, int]], language: str) -> tuple[str, str]:
    """(title, body) of the question for roles whose work was reworked or escalated for the same reason again and
    again. Only numbers, role names and reason words; options: a check first (a boundary-case catalogue in the
    assignment when every pair is `edge-case`), a rule, nothing."""
    def loc(en: str, de: str) -> str:
        return actlib.localized(language, en, de)

    total = sum(number for words in pairs.values() for number in words.values())
    split = _split_text(pairs)
    title = loc(f"The same reason for rework {total} times in {_REFUSAL_WINDOW_DAYS} days: make it a check or a rule?",
                f"Nacharbeit aus demselben Grund {total}-mal in {_REFUSAL_WINDOW_DAYS} Tagen: Prüfung oder Regel daraus machen?")
    hint = loc(f"Within the last {_REFUSAL_WINDOW_DAYS} days work was reworked or escalated for the same reason at "
               f"least {_REFUSAL_THRESHOLD} times by role and reason: {split}. Only the counts are kept, no content. "
               "A fault that comes back is better stopped by the mechanism than by remembering it.",
               f"In den letzten {_REFUSAL_WINDOW_DAYS} Tagen wurde Arbeit mindestens {_REFUSAL_THRESHOLD}-mal aus "
               f"demselben Grund nachgearbeitet oder eskaliert, je Rolle und Grund: {split}. Gezählt wird nur, "
               "nie ein Inhalt. Ein Fehler, der wiederkehrt, wird besser von der Mechanik gestoppt als durch Erinnern.")
    reasons = {word for words in pairs.values() for word in words}
    edge_only = reasons == {"edge-case"}
    option_a = loc("(Recommended) Turn the recurring fault into a check first: it stops the fault mechanically "
                   "before the work is handed back. Effort: one check, an assignment.",
                   "(Empfehlung) Den wiederkehrenden Fehler zuerst zu einer Prüfung machen: sie hält den Fehler "
                   "mechanisch auf, bevor die Arbeit zurückgegeben wird. Aufwand: eine Prüfung, ein Auftrag.")
    if edge_only:
        title = loc(f"The same reason for rework {total} times in {_REFUSAL_WINDOW_DAYS} days: boundary-case catalogue or rule?",
                    f"Nacharbeit aus demselben Grund {total}-mal in {_REFUSAL_WINDOW_DAYS} Tagen: Grenzfall-Katalog oder Regel?")
        hint = loc(f"Within the last {_REFUSAL_WINDOW_DAYS} days work was reworked or escalated for the same reason at "
                   f"least {_REFUSAL_THRESHOLD} times by role and reason: {split}. Only the counts are kept, no content. "
                   "The boundary cases behind `edge-case` differ from case to case, so no single check stops them.",
                   f"In den letzten {_REFUSAL_WINDOW_DAYS} Tagen wurde Arbeit mindestens {_REFUSAL_THRESHOLD}-mal aus "
                   f"demselben Grund nachgearbeitet oder eskaliert, je Rolle und Grund: {split}. Gezählt wird nur, "
                   "nie ein Inhalt. Die Grenzfälle hinter `edge-case` sind von Fall zu Fall verschieden, deshalb hält "
                   "keine einzelne Prüfung sie auf.")
        option_a = loc("(Recommended) A boundary-case catalogue in the assignment: before an assignment is handed "
                       "out, name its boundary cases (empty values, variables per shell, foreign processes, order of "
                       "marks); the list to go through: `.act/rules/topics/delegation.md` § Boundary cases. Effort: a few "
                       "lines per assignment.",
                       "(Empfehlung) Ein Grenzfall-Katalog im Auftrag: vor dem Vergeben eines Auftrags dessen Grenzfälle "
                       "nennen (leere Werte, Variablen je Shell, fremde Prozesse, Reihenfolge von Marken); die Liste dazu: "
                       "`.act/rules/topics/delegation.md` § Boundary cases. Aufwand: ein paar Zeilen je Auftrag.")
    elif "edge-case" in reasons:
        hint += loc(" For `edge-case` a boundary-case catalogue in the assignment fits better than a check "
                    "(`.act/rules/topics/delegation.md` § Boundary cases).",
                    " Für `edge-case` passt ein Grenzfall-Katalog im Auftrag besser als eine Prüfung "
                    "(`.act/rules/topics/delegation.md` § Boundary cases).")
    lines = [
        hint, "",
        "- **a)** " + option_a,
        "",
        "- **b)** " + loc("Turn it into a rule: a sentence in the rules or the assignment header that names the fault "
                          "beforehand. Effort: one sentence, a few minutes.",
                          "Zu einer Regel machen: ein Satz in den Regeln oder im Auftragskopf, der den Fehler vorher "
                          "nennt. Aufwand: ein Satz, ein paar Minuten."),
        "",
        "- **c)** " + loc(f"Do nothing. A new question of this kind comes at the earliest {_REFUSAL_WINDOW_DAYS} days after "
                          "this one, if the reasons keep coming. Effort: none.",
                          f"Nichts tun. Eine neue Frage dieser Art kommt frühestens {_REFUSAL_WINDOW_DAYS} Tage nach "
                          "dieser, wenn die Gründe wiederkehren. Aufwand: keiner."),
        "",
    ]
    return title, "\n".join(lines) + "\n"


def denial_question_text(counts: dict[str, dict[str, int]], language: str) -> tuple[str, str]:
    """(title, body) of the question for auto-mode blocks that keep coming. Only numbers, role names and tool names;
    the human decides which kind to allow, nothing is changed by the question itself."""
    def loc(en: str, de: str) -> str:
        return actlib.localized(language, en, de)

    total = sum(number for tools in counts.values() for number in tools.values())
    split = _split_text(counts)
    title = loc(f"Auto mode blocked calls {total} times in {_REFUSAL_WINDOW_DAYS} days: allow one of the counted kinds?",
                f"Der Auto-Modus hat Aufrufe in {_REFUSAL_WINDOW_DAYS} Tagen {total}-mal gesperrt: eine der gezählten Arten erlauben?")
    hint = loc(f"Auto mode blocked calls {total} times in the last {_REFUSAL_WINDOW_DAYS} days, by role and tool: "
               f"{split}. Only the counts are kept, no input and no reason text.",
               f"Der Auto-Modus hat in den letzten {_REFUSAL_WINDOW_DAYS} Tagen {total}-mal Aufrufe gesperrt, je Rolle "
               f"und Werkzeug: {split}. Gezählt wird nur, nie eine Eingabe oder ein Begründungstext.")
    lines = [
        hint, "",
        "- **a)** " + loc("(Recommended) Allow one of the counted kinds in the permission settings; the human decides "
                          "which, nothing is allowed by this question. Effort: one setting, a few minutes.",
                          "(Empfehlung) Eine der gezählten Arten in den Berechtigungs-Einstellungen erlauben; der "
                          "Mensch entscheidet, welche, diese Frage erlaubt nichts. Aufwand: eine Einstellung, ein paar Minuten."),
        "",
        "- **b)** " + loc("Change the procedure that triggers the block, so the call is no longer needed or goes "
                          "another allowed way. Effort: depends on the procedure, an assignment.",
                          "Den Ablauf ändern, der die Sperre auslöst, damit der Aufruf nicht mehr nötig ist oder "
                          "einen erlaubten Weg geht. Aufwand: je nach Ablauf, ein Auftrag."),
        "",
        "- **c)** " + loc(f"Do nothing. A new question of this kind comes at the earliest {_REFUSAL_WINDOW_DAYS} days after "
                          "this one, if the blocks keep coming. Effort: none.",
                          f"Nichts tun. Eine neue Frage dieser Art kommt frühestens {_REFUSAL_WINDOW_DAYS} Tage nach "
                          "dieser, wenn die Sperren weiter kommen. Aufwand: keiner."),
        "",
    ]
    return title, "\n".join(lines) + "\n"


def file_count_questions(root: Path) -> list[Path]:
    """Write the rework-reason question and the auto-mode question when due (see above). Best effort: a question
    that cannot be written is skipped with a warning and returns with the next run."""
    language = actlib.docs_language(root)
    written: list[Path] = []
    kinds = ((_REWORK_SLUG, _REWORK_MEMORY_FILE, _rework_pairs, rework_question_text),
             (_DENIAL_SLUG, _DENIAL_MEMORY_FILE, _denial_counts, denial_question_text))
    for slug, memory_file, counts_of, text_of in kinds:
        if not _count_question_due(root, slug, memory_file):
            continue
        counts = counts_of(root)
        if not counts:
            continue
        title, body = text_of(counts, language)
        try:
            path, _ = entries.create_entry(root, "question", title, body=body, answer_block=True, slug=slug)
        except (OSError, ValueError) as exc:
            print(f"doctor.py: question {slug!r} not filed: {exc}", file=sys.stderr)
            continue
        written.append(path)
        _note_count_question(root, memory_file)
    return written


def _reasoning_none_places(root: Path) -> list[tuple[str, Optional[int], str]]:
    """(file, line, what) for each place of the project that still carries the reasoning value `none`: the
    Reasoning cell of a row of docs/ai/config.md § Roles, the `reasoning:` frontmatter line of an own role
    (docs/ai/local/agents/*.md) and of an own skill (docs/ai/local/skills/*/SKILL.md) -- the files tiers.py,
    init.py and update.py read a reasoning value from that the project owns (a template role or skill file is
    replaced by an update)."""
    places: list[tuple[str, Optional[int], str]] = []
    config = root / "docs" / "ai" / "config.md"
    if config.is_file():
        try:
            rows = tiers.read_role_overrides(root, [])
        except Exception:  # noqa: BLE001 -- unreadable table: nothing to name
            rows = {}
        for role, row in rows.items():
            if str(row.get("reasoning", "")) == "none":
                places.append((_rel(config, root), None, f"Reasoning cell of the row `{role}` in § Roles"))
    local = root / "docs" / "ai" / "local"
    files: list[Path] = []
    if (local / "agents").is_dir():
        files += [p for p in sorted((local / "agents").glob("*.md")) if p.name.lower() != "readme.md"]
    if (local / "skills").is_dir():
        files += [d / "SKILL.md" for d in sorted((local / "skills").iterdir()) if (d / "SKILL.md").is_file()]
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").lstrip("﻿").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        span = _frontmatter_span(lines)
        if span is None:
            continue
        for number in range(span[0], span[1]):
            if re.match(r"^reasoning:\s*['\"]?none['\"]?\s*(?:#.*)?$", lines[number]):
                places.append((_rel(path, root), number + 1, "`reasoning:` frontmatter line"))
    return places


def check_reasoning_none(root: Path) -> list[Finding]:
    """One finding naming every place of the project that still carries the reasoning value `none`. The
    value is read as `default` (no effort line, the tool's own level); the finding asks to write `default`."""
    places = _reasoning_none_places(root)
    if not places:
        return []
    where = "; ".join(f"{path}{':' + str(line) if line else ''} ({what})" for path, line, what in places)
    first_path, first_line, _ = places[0]
    return [Finding(
        path=first_path, line=first_line, kind="reasoning-none",
        message=(f"the reasoning value `none` is read as `default` (no effort line, the tool's own level); write "
                 f"`default` in {len(places)} place(s): {where}"),
    )]


# ---------------------------------------------------------------------------
# An answered question edited after its last commit: a hint only, never a block. The human's words stay
# untouched (R-human-text); text appended below the answer label does not count.
# ---------------------------------------------------------------------------

_ANSWER_LABELS = ("**Answer:**", "**Antwort:**")


def _body_lines(text: str) -> list[str]:
    """The lines of `text` after the header, line ends normalized (no CR, no trailing whitespace)."""
    body = actlib.split_header(text.replace("\r\n", "\n"))[1]
    return [line.rstrip() for line in body.split("\n")]


def _split_at_label(lines: list[str]) -> Optional[tuple[list[str], list[str]]]:
    """(lines above the first line that starts with an answer label, the rest of that line after the label
    followed by the lines below it), trailing blank lines dropped, or None without such a line."""
    for index, line in enumerate(lines):
        stripped = line.strip()
        label = next((lab for lab in _ANSWER_LABELS if stripped.startswith(lab)), None)
        if label:
            rest = stripped[len(label):].strip()
            above, below = lines[:index], ([rest] if rest else []) + lines[index + 1:]
            while above and not above[-1]:
                above = above[:-1]
            while below and not below[-1]:
                below = below[:-1]
            return above, below
    return None


def check_answered_edits(root: Path) -> list[Finding]:
    """A `kind: question` file directly in docs/ai/inbox/ with `status: answered` or `done` whose text above the
    answer label, or whose answer, differs from the last commit (`HEAD`); text appended below the answer does
    not count. Silent without git, without the file in `HEAD`, or without an answer label line there."""
    inbox = root / actlib.INBOX_DIR
    if not inbox.is_dir():
        return []
    findings: list[Finding] = []
    for path in sorted(inbox.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        header = actlib.header_block(text)
        status = _STATUS_FIELD_RE.search(header)
        if not re.search(r"(?im)^kind:\s*question\s*$", header) or not status \
                or status.group(1).lower() not in ("answered", "done"):
            continue
        rel = _rel(path, root)
        old_text = _git_out(root, "show", f"HEAD:./{rel}")
        if old_text is None:
            continue
        old = _split_at_label(_body_lines(old_text))
        if old is None:
            continue
        new = _split_at_label(_body_lines(text))
        parts: list[str] = []
        if new is None:
            parts.append("the answer label is gone")
        else:
            if new[0] != old[0]:
                parts.append("the question text above the answer label changed")
            if not "\n".join(new[1]).startswith("\n".join(old[1])):
                parts.append("the answer below the label changed (text appended below it does not count)")
        if parts:
            findings.append(Finding(
                path=rel, line=None, kind="answered-edited",
                message=("answered question edited since the last commit: " + "; ".join(parts)
                         + ". The human's words stay as they are (R-human-text): check the change, or restore "
                           "the file from the last commit"),
            ))
    return findings


# ---------------------------------------------------------------------------
# Stale open inbox entries -- an open entry whose facts a later answer, commit or finished task has overtaken.
# Two parts, one switch (`inbox-stale` in docs/ai/config.md § Inbox: a number of days, `off` or `0` skips both,
# default INBOX_STALE_DEFAULT_DAYS): (a) an open entry whose heading or header names a task, backlog or question
# id that is archived or has `status: done`; (b) an open `kind: report` older than that many days, counted from its
# `updated:` field when it has one, else from `created:`. A hint only, never a block.
# ---------------------------------------------------------------------------

INBOX_STALE_DEFAULT_DAYS = 14
_STALE_ID_RE = re.compile(r"(?<![A-Za-z0-9])([TBQ])0*(\d+)(?![A-Za-z0-9])")
_HEADER_DATE_RE = re.compile(r"^\s*(\d{4})-(\d\d)-(\d\d)")


def inbox_stale_days(root: Path) -> Optional[int]:
    """The age limit in days; None while the check is off. A missing, empty or unreadable value means the default."""
    value = actlib.read_config(root).get("inbox-stale", "").strip().strip("`").strip().lower()
    if value == "off" or (re.fullmatch(r"\d+", value) and int(value) == 0):
        return None
    return int(value) if re.fullmatch(r"\d+", value) else INBOX_STALE_DEFAULT_DAYS


def _header_field(header: str, name: str) -> str:
    match = re.search(rf"(?im)^{name}:[ \t]*(.*?)[ \t]*$", header)
    return match.group(1) if match else ""


def _archived_ids(root: Path) -> set[str]:
    """Every entry id under the archive folder: single archived files and the sections of monthly collections."""
    found: set[str] = set()
    archive = root / entries.ARCHIVE_DIR
    if not archive.is_dir():
        return found
    for path in archive.rglob("*.md"):
        text = _read_text(path)
        if text is not None:
            found.update(actlib.entry_ids(text))
    return found


def _done_ids(root: Path) -> set[str]:
    """The ids of the entries (task, backlog, inbox) whose header says `status: done`, and of the tasks whose header
    carries a `finished:` field."""
    found: set[str] = set()
    for folder in (entries.KIND_DIR["task"], entries.KIND_DIR["backlog"], actlib.INBOX_DIR):
        base = root / folder
        for path in base.glob("*.md") if base.is_dir() else []:
            text = _read_text(path)
            if text is None or actlib.is_collection(text):
                continue
            header = actlib.header_block(text)
            finished = folder == entries.KIND_DIR["task"] and bool(_header_field(header, "finished"))
            if finished or _header_field(header, "status").lower() == "done":
                found.update(actlib.entry_ids(text))
    return found


def _first_heading_of(text: str) -> str:
    body = actlib.split_header(text)[1]
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def check_inbox_stale(root: Path) -> list[Finding]:
    days = inbox_stale_days(root)
    inbox = root / actlib.INBOX_DIR
    if days is None or not inbox.is_dir():
        return []
    open_entries: list[tuple[Path, str, str]] = []  # (path, header, title) of each open entry
    for path in sorted(inbox.glob("*.md")):
        text = _read_text(path)
        if text is None or path.name.lower() == "readme.md":
            continue
        header = actlib.header_block(text)
        if _header_field(header, "status").lower() == "open":
            open_entries.append((path, header, _first_heading_of(text)))
    findings: list[Finding] = []
    gone: Optional[set[str]] = None
    today = date.today()
    for path, header, title in open_entries:
        own = {actlib.canonical_id(_header_field(header, name)) for name in ("id", "formerly") if _header_field(header, name)}
        searched = title + "\n" + "\n".join(line for line in header.split("\n")
                                            if not line.lower().startswith(("id:", "formerly:")))
        named = []
        for match in _STALE_ID_RE.finditer(searched):
            entry_id = actlib.canonical_id(match.group(1) + match.group(2))
            if entry_id not in own and entry_id not in named:
                named.append(entry_id)
        if named:
            if gone is None:
                gone = _archived_ids(root) | _done_ids(root)
            done = [entry_id for entry_id in named if entry_id in gone]
            if done:
                findings.append(Finding(
                    path=_rel(path, root), line=None, kind="inbox-stale",
                    message=(f"names {', '.join(done)}, which {'is' if len(done) == 1 else 'are'} done/archived "
                             "— check whether the entry is still current"),
                ))
        if _header_field(header, "kind").lower() == "report":
            stamp = _HEADER_DATE_RE.match(_header_field(header, "updated") or _header_field(header, "created"))
            if stamp:
                try:
                    age = (today - date(int(stamp.group(1)), int(stamp.group(2)), int(stamp.group(3)))).days
                except ValueError:
                    continue
                if age > days:
                    findings.append(Finding(
                        path=_rel(path, root), line=None, kind="inbox-stale",
                        message=(f"open report older than {days} days ({age} days since "
                                 f"{'it was last updated' if _header_field(header, 'updated') else 'it was created'}) "
                                 "— archive it once covered (documented, built, recorded) or act on it"),
                        stable=f"open report older than {days} days",
                    ))
    return findings


# ---------------------------------------------------------------------------
# Stale open entries -- an open task, backlog item, question or todo nobody has dated a sign of life on for a long time.
# `entries-stale` in docs/ai/config.md § Inbox: a number of days, `off` or `0` skips the check, default
# ENTRIES_STALE_DEFAULT_DAYS. A hint only, never a block; the act-doctor skill asks once about all of them.
# ---------------------------------------------------------------------------

ENTRIES_STALE_DEFAULT_DAYS = 60
ENTRIES_STALE_LIMIT = 10
_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d\d)-(\d\d)(?!\d)")
_HISTORY_DATE_RE = re.compile(r"^[ \t]*-[ \t]+(\d{4})-(\d\d)-(\d\d)")
_STATE_STAMP_RE = re.compile(r"^State (\d{4})-(\d\d)-(\d\d) \d\d:\d\d")


def entries_stale_days(root: Path) -> Optional[int]:
    """The age limit in days; None while the check is off. A missing, empty or unreadable value means the default."""
    value = actlib.read_config(root).get("entries-stale", "").strip().strip("`").strip().lower()
    if value == "off" or (re.fullmatch(r"\d+", value) and int(value) == 0):
        return None
    return int(value) if re.fullmatch(r"\d+", value) else ENTRIES_STALE_DEFAULT_DAYS


def _to_date(year: str, month: str, day: str) -> Optional[date]:
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def _newest_entry_date(root: Path, path: Path, kind: str, header: str, text: str) -> Optional[date]:
    """The latest of the header's `created:`/`updated:`, the dated lines of the history section and, for a task, the
    last state line; None when the entry carries no readable date."""
    found: list[date] = []
    for name in ("created", "updated"):
        stamp = _HEADER_DATE_RE.match(_header_field(header, name))
        if stamp and (day := _to_date(*stamp.groups())):
            found.append(day)
    in_history = False
    for plain, line in _unfenced_lines(actlib.split_header(text)[1]):
        if not plain:
            continue
        if in_history and (line.startswith("## ") or line.rstrip() == "---"):
            in_history = False
        if entries.HISTORY_HEADING_RE.match(line):
            in_history = True
        elif in_history:
            stamp = _HISTORY_DATE_RE.match(line)
            if stamp and (day := _to_date(*stamp.groups())):
                found.append(day)
    if kind == "task":
        try:
            state = (root / ".act-local" / "state" / path.name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            state = ""
        last = next((line.strip() for line in reversed(state.splitlines()) if line.strip()), "")
        stamp = _STATE_STAMP_RE.match(last)
        if stamp and (day := _to_date(*stamp.groups())):
            found.append(day)
    return max(found) if found else None


def check_entries_stale(root: Path) -> list[Finding]:
    days = entries_stale_days(root)
    if days is None:
        return []
    today = date.today()
    candidates: list[tuple[Path, str, str, str]] = list(_open_work_entries(root))
    open_ids: set[str] = set()
    for _path, _kind, _header, text in candidates:
        open_ids.update(actlib.entry_ids(text))
    inbox = root / actlib.INBOX_DIR
    for path in sorted(inbox.glob("*.md")) if inbox.is_dir() else []:
        text = _read_text(path)
        if text is None or path.name.lower() == "readme.md" or actlib.is_collection(text):
            continue
        header = actlib.header_block(text)
        if _header_field(header, "status").lower() != "open":
            continue
        open_ids.update(actlib.entry_ids(text))
        if actlib.inbox_kind(text) in ("question", "todo"):
            candidates.append((path, "inbox", header, text))
    stale: list[tuple[int, Path, str, str]] = []
    for path, kind, header, text in candidates:
        newest = _newest_entry_date(root, path, kind, header, text)
        if newest is None or (today - newest).days <= days:
            continue
        own = set(actlib.entry_ids(text))
        if _header_field(header, "formerly"):
            own.add(actlib.canonical_id(_header_field(header, "formerly")))
        section = _open_section(text)
        if section is not None:
            planned = any((day := _to_date(*m.groups())) is not None and day >= today
                          for m in _ISO_DATE_RE.finditer(section))
            waits = any(entry_id in open_ids and entry_id not in own for entry_id in _named_ids(section))
            if planned or waits:
                continue
        age = (today - newest).days
        entry_id = _header_field(header, "id") or path.stem
        first = next((ln.strip() for ln in section.splitlines() if ln.strip()), "") if section is not None else ""
        summary = (first or _first_heading_of(text))[:100]
        stale.append((age, path, f"{entry_id} {age} d \u2014 {summary}", f"{entry_id} \u2014 {summary}"))
    stale.sort(key=lambda item: (-item[0], str(item[1])))
    findings = [Finding(path=_rel(path, root), line=None, kind="entries-stale", message=message, stable=stable)
                for _age, path, message, stable in stale[:ENTRIES_STALE_LIMIT]]
    if len(stale) > ENTRIES_STALE_LIMIT:
        findings.append(Finding(path=_rel(root / "docs" / "ai" / "config.md", root), line=None, kind="entries-stale",
                                message=f"{len(stale)} stale entries, the {ENTRIES_STALE_LIMIT} oldest listed above"))
    return findings


# ---------------------------------------------------------------------------
# Open tasks and backlog items -- what their "Open" section waits for. Two notes, never a block:
# (a) it names an entry id (T/B/Q/U + number) that is archived or has `status: done`; (b) its header says
# `decision: open` (a task always; a backlog item only with `inbox-decisions: immediate`, the default) and it names no
# open inbox question. "Open" is the section `## Open` / `## Offen` in the part after the last `---` of the file; an
# id in the history above it is not looked at.
# ---------------------------------------------------------------------------

_WAIT_ID_RE = re.compile(r"`([TBQU])0*(\d+)([a-z]?)`")  # only an id in backticks, like a question id elsewhere
_OPEN_HEADING_RE = re.compile(r"^##[ \t]+(?:Open|Offen)[ \t]*$", re.IGNORECASE)
_RULE_LINE_RE = re.compile(r"^---[ \t]*$")
_FENCE_START_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")


def _unfenced_lines(text: str) -> list[tuple[bool, str]]:
    """(outside a fenced code block, line without its line break) per line; a fence line counts as inside."""
    found: list[tuple[bool, str]] = []
    fence: Optional[str] = None
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        marker = _FENCE_START_RE.match(line)
        if fence is not None:
            found.append((False, line))
            if marker and marker.group(1)[:1] == fence[:1] and len(marker.group(1)) >= len(fence) \
                    and not line[marker.end():].strip():
                fence = None
        elif marker:
            fence = marker.group(1)
            found.append((False, line))
        else:
            found.append((True, line))
    return found


def _open_section(text: str) -> Optional[str]:
    """The text of the `## Open` / `## Offen` section in the part after the last `---` line of an entry's body (up to
    the next `## ` heading), or None when there is no such section. Fenced code blocks are not read as headings or
    rules."""
    lines = _unfenced_lines(actlib.split_header(text)[1])
    start = 0
    for index, (plain, line) in enumerate(lines):
        if plain and _RULE_LINE_RE.match(line):
            start = index + 1
    tail = lines[start:]
    heading = next((i for i, (plain, line) in enumerate(tail) if plain and _OPEN_HEADING_RE.match(line)), None)
    if heading is None:
        return None
    section: list[str] = []
    for plain, line in tail[heading + 1:]:
        if plain and line.startswith("## "):
            break
        section.append(line)
    return "\n".join(section)


def _open_work_entries(root: Path) -> list[tuple[Path, str, str, str]]:
    """(path, kind, header, text) of every open task and backlog item: not `status: done`, a task without a
    `finished:` field; the folders' README.md and archive collections are no entries."""
    found: list[tuple[Path, str, str, str]] = []
    for kind in ("task", "backlog"):
        base = root / entries.KIND_DIR[kind]
        for path in sorted(base.glob("*.md")) if base.is_dir() else []:
            text = _read_text(path)
            if text is None or path.name.lower() == "readme.md" or actlib.is_collection(text):
                continue
            header = actlib.header_block(text)
            if _header_field(header, "status").lower() == "done" or (kind == "task" and _header_field(header, "finished")):
                continue
            found.append((path, kind, header, text))
    return found


def _named_ids(section: str, letters: str = "TBQU") -> list[str]:
    """The canonical entry ids a section names, in order of appearance, each once."""
    named: list[str] = []
    for match in _WAIT_ID_RE.finditer(section):
        if match.group(1) in letters:
            entry_id = actlib.canonical_id(match.group(1) + match.group(2) + match.group(3))
            if entry_id not in named:
                named.append(entry_id)
    return named


def check_entry_waits_done(root: Path) -> list[Finding]:
    """An open task or backlog item whose Open section names an entry that is archived (a single file or a section of
    a monthly file) or has `status: done`."""
    findings: list[Finding] = []
    gone: Optional[set[str]] = None
    for path, _kind, header, text in _open_work_entries(root):
        section = _open_section(text)
        if section is None:
            continue
        own = set(actlib.entry_ids(text))
        if _header_field(header, "formerly"):
            own.add(actlib.canonical_id(_header_field(header, "formerly")))
        named = [entry_id for entry_id in _named_ids(section) if entry_id not in own]
        if not named:
            continue
        if gone is None:
            gone = _archived_ids(root) | _done_ids(root)
        done = [entry_id for entry_id in named if entry_id in gone]
        if done:
            findings.append(Finding(
                path=_rel(path, root), line=None, kind="entry-waits-done",
                message=(f"its Open section names {', '.join(done)}, which {'is' if len(done) == 1 else 'are'} "
                         "done or archived — check whether the entry can go on, or reword what it waits for"),
            ))
    return findings


def _open_question_ids(root: Path) -> set[str]:
    """The ids of the inbox entries with an id of a question (Q<n>) whose header says `status: open`."""
    found: set[str] = set()
    inbox = root / actlib.INBOX_DIR
    for path in sorted(inbox.glob("*.md")) if inbox.is_dir() else []:
        text = _read_text(path)
        if text is None or path.name.lower() == "readme.md":
            continue
        if _header_field(actlib.header_block(text), "status").lower() == "open":
            found.update(entry_id for entry_id in actlib.entry_ids(text) if entry_id.startswith("Q"))
    return found


def check_decision_without_question(root: Path) -> list[Finding]:
    """A task, or with `inbox-decisions: immediate` a backlog item, whose header says `decision: open` and whose Open
    section names no open inbox question."""
    immediate = actlib.read_config(root).get("inbox-decisions", "immediate").strip().strip("`").strip().lower() != "at-start"
    findings: list[Finding] = []
    open_questions: Optional[set[str]] = None
    for path, kind, header, text in _open_work_entries(root):
        if _header_field(header, "decision").lower() != "open" or (kind == "backlog" and not immediate):
            continue
        section = _open_section(text)
        if open_questions is None:
            open_questions = _open_question_ids(root)
        if section is not None and any(entry_id in open_questions for entry_id in _named_ids(section, "Q")):
            continue
        findings.append(Finding(
            path=_rel(path, root), line=None, kind="decision-no-question",
            message=("the header says `decision: open`, but its Open section names no open inbox question (`Q<n>` in "
                     "docs/ai/inbox/ with `status: open`) — file the question and name its id there, or clear the "
                     "header once it is decided (R-human-ask)"),
        ))
    return findings


def check_tier_proposal(root: Path) -> list[Finding]:
    """Reads .act-local/usage.json's per-role/tier outcome counts (usage.py --outcome, recorded by
    the orchestrator per R-role-outcome after every worker acceptance/rework/escalation) and
    proposes raising a role's tier once its outcomes cross the threshold above.
    A proposal only, surfaced as a finding -- deciding and editing docs/ai/config.md stays with the
    human/orchestrator. With --inbox the proposal becomes an inbox question (file_tier_questions)
    instead of a line in the journal entry; one already filed stays quiet until new outcomes have piled
    up. Silent if usage.py cannot be imported or the store is empty."""
    return [finding for _, _, finding in _new_tier_proposals(root)]


def _git_out(root: Path, *args: str) -> Optional[str]:
    """Stdout of a read-only git call in `root`, or None if it fails (no repo, no git, timeout)."""
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


_CONFIG_SCAFFOLD_MARKER = Path(".act-local") / "config-scaffold.json"
_CONFIG_SCAFFOLD_KIND = "config-scaffold"
_CONFIG_SCAFFOLD_TASK_SUFFIX = "config-scaffold"  # the task file name ends in this slug


def _scaffold_sha256(root: Path) -> str:
    """sha256 hex of the installed scaffold file's bytes, "" when it cannot be read."""
    try:
        return hashlib.sha256((root / ".act" / "skeleton" / "config.md").read_bytes()).hexdigest()
    except OSError:
        return ""


def _config_scaffold_gaps(root: Path) -> list[actlib.ConfigGap]:
    return actlib.config_scaffold_gaps_for(root / ".act" / "skeleton" / "config.md", root)


def _config_scaffold_marker_matches(root: Path, digest: str) -> bool:
    try:
        data = json.loads((root / _CONFIG_SCAFFOLD_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and bool(digest) and data.get("scaffold_sha256") == digest


def check_config_scaffold(root: Path) -> list[Finding]:
    """One finding per whole section or single row of the installed scaffold config.md that
    docs/ai/config.md lacks (actlib.config_scaffold_gaps). While `.act-local/config-scaffold.json`
    holds the sha256 of the installed scaffold the gaps were already filed: no finding. Nothing
    without docs/ai/config.md or the scaffold (the template's own checkout has neither)."""
    gaps = _config_scaffold_gaps(root)
    if not gaps or _config_scaffold_marker_matches(root, _scaffold_sha256(root)):
        return []
    findings: list[Finding] = []
    for gap in gaps:
        if gap.mark_only:
            texts = [f"the mark `<!-- act:{gap.mark} -->` is missing in docs/ai/config.md (scaffold section "
                     f"## {gap.heading}); if the section exists under any heading, English or translated, "
                     "only the mark is missing"]
        elif gap.whole:
            keys = ", ".join(f"`{key}`" for key, _ in gap.keys)
            texts = [f"## {gap.heading} is missing ({keys})"]
            if gap.maybe_present:
                mark = f" and the mark line `<!-- act:{gap.mark} -->` under its heading" if gap.mark else ""
                texts[0] += ("; the section may already be there under the same or a translated heading: then add "
                             f"only the rows{mark}, never a second section")
        else:
            texts = [f"`{key}` is missing (scaffold section ## {gap.heading})" for key, _ in gap.keys]
        findings += [Finding("docs/ai/config.md", None, _CONFIG_SCAFFOLD_KIND, text) for text in texts]
    return findings


_PLACEHOLDER_RE = re.compile(r"<[A-Za-z][A-Za-z0-9-]*>")


# Keys whose value while the row is missing is not one fixed value: `language-docs` and `language-chat` fall
# back to the old `language` key (then auto), `board-others` follows `mode` (on with team, else off).
_NO_FIXED_DEFAULT = frozenset({"language-docs", "language-chat", "board-others"})


def _effective_value(key: str, scaffold_value: str) -> Optional[str]:
    """The one place that says what applies while the row of `key` is missing: the code's default
    (actlib.config_default), else the scaffold's value for a key the code does not know. None where no
    fixed value exists: the keys in _NO_FIXED_DEFAULT, and a placeholder row whose key has no default."""
    if key in _NO_FIXED_DEFAULT:
        return None
    applies = actlib.config_default(key)
    if _PLACEHOLDER_RE.search(scaffold_value):
        return applies or None
    return scaffold_value if applies is None else applies


def _todo_row(key: str, value: str, language: str) -> str:
    """`key` [applies now: <value>], and `key` [applies now: <value> · scaffold: <value>] where the
    scaffold's value differs from what the code uses while the row is missing (_effective_value). A
    scaffold value that holds a `<name>` placeholder is no value to copy and is never shown; the row
    shows the value that applies, or says there is no fixed default where _effective_value has none."""
    applies = _effective_value(key, value)
    if applies is None:
        text = actlib.localized(
            language,
            "no fixed default: the value that applies while the key is missing (see the scaffold's explanation)",
            "kein fester Standard: der Wert, der gilt, solange der Schlüssel fehlt (siehe Erklärung im Gerüst)")
        return f"`{key}` [{text}]"
    label = actlib.localized(language, "applies now", "gilt jetzt")
    if applies == value or _PLACEHOLDER_RE.search(value):
        return f"`{key}` [{label}: {applies or '-'}]"
    scaffold = actlib.localized(language, "scaffold", "Gerüst")
    return f"`{key}` [{label}: {applies or '-'} · {scaffold}: {value or '-'}]"


def file_config_scaffold_task(root: Path) -> list[Path]:
    """With --inbox: one task for the assistant (entries.create_assistant_task) listing the gaps of
    check_config_scaffold with the value that applies now and, where it differs, the scaffold's (_todo_row),
    then the marker with the scaffold's sha256, so the same scaffold state is not filed again. An open task
    of this kind gets the new gaps added instead of a second one. Returns the task written or extended,
    none without a gap or while the marker matches. Best effort: a task that cannot be written is skipped
    with a warning and no marker, so the next run tries again."""
    digest = _scaffold_sha256(root)
    gaps = _config_scaffold_gaps(root)
    if not gaps or _config_scaffold_marker_matches(root, digest):
        return []
    language = actlib.docs_language(root)
    lines = [actlib.localized(
        language,
        "The scaffold `.act/skeleton/config.md` has settings that `docs/ai/config.md` lacks (the value that applies now in brackets):",
        "Das Gerüst `.act/skeleton/config.md` hat Einstellungen, die `docs/ai/config.md` fehlen (der Wert, der jetzt gilt, in Klammern):")]
    lines.append("")
    for gap in gaps:
        if gap.mark_only:
            lines.append(f"- `## {gap.heading}`: " + actlib.localized(
                language,
                f"the mark `<!-- act:{gap.mark} -->` is missing; if the section exists under any heading, English or "
                "translated, only the mark is missing",
                f"die Marke `<!-- act:{gap.mark} -->` fehlt; gibt es den Abschnitt unter irgendeiner Überschrift, "
                "englisch oder übersetzt, fehlt nur die Marke"))
        elif gap.whole:
            rows = "; ".join(_todo_row(key, value, language) for key, value in gap.keys)
            line = (f"- `## {gap.heading}` " + actlib.localized(language, "(whole section)", "(ganzer Abschnitt)")
                    + ": " + rows)
            if gap.maybe_present:
                mark_en = f" and the mark line `<!-- act:{gap.mark} -->` under its heading" if gap.mark else ""
                mark_de = f" und die Markenzeile `<!-- act:{gap.mark} -->` unter seiner Überschrift" if gap.mark else ""
                line += " — " + actlib.localized(
                    language,
                    "the section may already be there under the same or a translated heading: then add only the rows"
                    f"{mark_en}, never a second section",
                    "den Abschnitt gibt es vielleicht schon unter derselben oder einer übersetzten Überschrift: "
                    f"dann nur die Zeilen{mark_de} ergänzen, nie einen zweiten Abschnitt")
            lines.append(line)
        else:
            rows = "; ".join(_todo_row(key, value, language) for key, value in gap.keys)
            lines.append(f"- `## {gap.heading}`: {rows}")
    open_text = actlib.localized(
        language,
        "The assistant adds them in `language-docs`: rows into the matching section, a missing section with its "
        "heading and explanation translated, marks (`<!-- act:... -->`) unchanged. It shows the diff and completes "
        "this task.",
        "Der Assistent trägt sie in `language-docs` ein: Zeilen in den passenden Abschnitt, ein fehlender Abschnitt "
        "mit übersetzter Überschrift und Erklärung, Marken (`<!-- act:... -->`) unverändert. Er zeigt den Diff und "
        "schließt diese Aufgabe ab.") + " " + actlib.localized(
            language,
            "Where only a mark is missing, the mark goes on the line after the existing heading and nothing else is added.",
            "Fehlt nur eine Marke, kommt sie in die Zeile nach der vorhandenen Überschrift, sonst wird nichts ergänzt.") + " " + actlib.localized(
            language,
            "A row with no difference is entered at once. A row marked with `scaffold:` is entered with the value that "
            "applies now, so nothing changes silently, and all of them go into one bundled inbox question that lists "
            "each key with the choices: keep the value that applies now (recommended) · take the scaffold's value.",
            "Eine Zeile ohne Abweichung wird sofort eingetragen. Eine Zeile mit `Gerüst:` wird mit dem Wert eingetragen, "
            "der jetzt gilt, damit sich nichts still ändert, und alle zusammen kommen in eine gebündelte Inbox-Frage, die "
            "je Schlüssel nennt: den Wert behalten, der jetzt gilt (empfohlen) · den Wert des Gerüsts übernehmen.")
    heading = actlib.localized(language, "Open", "Offen")
    body = "\n".join(lines) + f"\n\n---\n\n## {heading}\n\n{open_text}\n"
    title = actlib.localized(language, "Add missing settings to docs/ai/config.md",
                             "Fehlende Einstellungen in docs/ai/config.md ergänzen")
    try:
        path, _, created = entries.create_assistant_task(root, title, body, _CONFIG_SCAFFOLD_TASK_SUFFIX)
        if not created:
            _extend_scaffold_task(path, lines[2:], language)
        actlib.write_text_atomic(root / _CONFIG_SCAFFOLD_MARKER,
                                 json.dumps({"scaffold_sha256": digest}, indent=2) + "\n")
    except (OSError, ValueError) as exc:
        print(f"doctor.py: config.md settings task not filed: {exc}", file=sys.stderr)
        return []
    return [path]


def _extend_scaffold_task(path: Path, gap_lines: list[str], language: str) -> None:
    """Add `gap_lines` (the list of a newer scaffold state) to the open settings task at `path`, under a dated
    line, above the `---` that opens its Open part (else at the end); the file's own line ending is kept."""
    raw = path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    block = ["", actlib.localized(language, f"Further settings, found {date.today().isoformat()}:",
                                  f"Weitere Einstellungen, gefunden am {date.today().isoformat()}:"), "", *gap_lines]
    split = re.search(r"(?m)^---[ \t]*\n+## (?:Open|Offen)[ \t]*$", text)
    at = split.start() if split else len(text)
    head, tail = text[:at].rstrip("\n"), text[at:]
    text = head + "\n" + "\n".join(block) + ("\n\n" + tail if tail else "\n")
    path.write_bytes(text.replace("\n", newline).encode("utf-8"))


def check_template_remote(root: Path) -> list[Finding]:
    """A remote that points at the template repository while the current branch has no upstream:
    a bare `git push`/`git pull` (also from an IDE) then falls back to that remote. Only a derived
    project is checked (it has .act-lock.json); the template checkout itself legitimately has the
    template as its origin. A finding only, never a change to the repository."""
    if not (root / ".act-lock.json").is_file():
        return []
    branch = (_git_out(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    if not branch or branch == "HEAD":
        return []
    # The configured upstream (`branch.<name>.remote`), not a resolvable remote-tracking ref: one
    # set with `git push -u` counts even before the first fetch.
    if (_git_out(root, "config", "--get", f"branch.{branch}.remote") or "").strip():
        return []
    try:
        lock = json.loads((root / ".act-lock.json").read_text(encoding="utf-8"))
        locked = str((lock.get("template") or {}).get("source") or "").strip()
    except (OSError, ValueError, AttributeError):
        locked = ""
    findings: list[Finding] = []
    for name in (_git_out(root, "remote") or "").split():
        url = (_git_out(root, "remote", "get-url", name) or "").strip()
        if url and actlib.is_template_repo_url(url, locked):
            findings.append(Finding(
                path=".git/config", line=None, kind="template-remote",
                message=(f"remote `{name}` points at the template repository ({url}) and branch "
                         f"`{branch}` has no upstream: `git push`/`git pull` without a target goes there. "
                         f"Remove it with `git remote remove {name}` (updates use the source in "
                         ".act-lock.json), or set the project's own remote as upstream."),
            ))
    return findings


def git_bash_mirror_path(root: Path) -> Path | None:
    """The one path Git Bash's `/d/...` form turns into when a program (not Git Bash) opens it:
    `D:\\dev\\x\\proj` -> `D:\\d\\dev\\x\\proj`. None off Windows, for a UNC root and for a root that is
    the drive itself. Pure: touches no file."""
    if sys.platform != "win32":
        return None
    text = str(root)
    if text.startswith("\\\\") or text.startswith("//"):
        return None
    m = re.match(r"^([A-Za-z]):[\\/]+(.+?)[\\/]*$", text)
    if not m:
        return None
    return Path(f"{m.group(1)}:\\{m.group(1).lower()}\\{m.group(2)}")


def check_git_bash_mirror(root: Path) -> list[Finding]:
    """A finding when the project's Git Bash mirror path exists (looked up directly, no search or
    listing). Only reports; the doctor deletes nothing."""
    mirror = git_bash_mirror_path(root)
    if mirror is None:
        return []
    try:
        if not mirror.exists():
            return []
    except OSError:
        return []  # parent not readable (older Python raises): nothing can be said
    drive = re.match(r"^([A-Za-z]):", str(root))
    form = f"/{drive.group(1).lower() if drive else 'd'}/..."
    return [Finding(
        path=str(mirror), line=None, kind="git-bash-mirror",
        message=(f"the Git Bash mirror path `{mirror}` of this project exists. A program creates it when it "
                 f"receives the Git Bash form `{form}` inside file content, a heredoc or inline code (Git "
                 "Bash converts that form only in arguments and the environment). Check what is in it and "
                 "delete it by hand if nothing there is needed; the doctor deletes nothing."),
    )]


def check_script_docs(root: Path) -> list[Finding]:
    # The generated README.md embeds each script's own `--help` text, whose exact wording depends
    # on the interpreter's argparse (Python 3.9: "optional arguments:", 3.10+: "options:") — a
    # project running a different Python than whatever generated its .act/ could never make this
    # check pass, and the only "fix" available to it would be rewriting a file under .act/, which
    # is exactly what a project is not supposed to hand-edit (.act/MANIFEST.json already guards
    # that via check_manifest_drift() above). So this check only runs in the template's own
    # checkout — recognized the same way check_manifest_drift() tells a project apart from the
    # template above: a project always has .act-lock.json, the template checkout never does.
    if (root / ".act-lock.json").is_file():
        return []
    problems = script_docs.check(root)
    return [
        Finding(path=".act/scripts/README.md", line=None, kind="script-docs", message=problem)
        for problem in problems
    ]


def check_skill_lint(root: Path) -> list[Finding]:
    # A project can only fix its own skills (marker "own"/"overridden"); the template's skills
    # arrive with an update, so they are linted only in the template's own checkout (no
    # .act-lock.json there, same test as check_script_docs()). Reported only, never fixed. A
    # project's own skills get the language-neutral checks only: they may be written in the
    # project's language and may be tiny, so the English trigger-first and step checks would be noise.
    in_project = (root / ".act-lock.json").is_file()
    findings: list[Finding] = []
    for skill, found in skills.lint(root, language_neutral=in_project):
        if in_project and not skill.marker:
            continue
        findings.append(Finding(path=_rel(skill.path, root), line=None, kind="skill-lint",
                                message=f"{found.level.lower()}: {found.message}"))
    return findings


# ---------------------------------------------------------------------------
# Frontmatter of skills and roles
# ---------------------------------------------------------------------------

# Fields a skill's frontmatter may carry: what Claude Code reads plus what the other tools the
# bridges feed (Agent Skills standard: license, compatibility, metadata) read. Anything else is
# reported as `frontmatter-unknown` — a newer tool may know a field this list does not.
_SKILL_FIELDS = frozenset({
    "name", "description", "disable-model-invocation", "user-invocable", "allowed-tools", "model",
    "effort", "context", "agent", "hooks", "argument-hint", "when_to_use", "paths", "shell",
    "metadata", "license", "compatibility", "version",
})
# The template's role fields (name, description, copilot-description, tier, reasoning, high-variant, tools),
# the ones tiers.py generates (model, effort, variant-of) and the ones Claude Code adds on top.
_ROLE_FIELDS = frozenset({
    "name", "description", "copilot-description", "tier", "reasoning", "high-variant", "tools", "model",
    "effort", "variant-of",
    "permissionMode", "hooks", "mcpServers", "color", "disallowedTools", "skills", "memory",
    "maxTurns", "background", "isolation", "initialPrompt", "omitClaudeMd",
})
# Copilot's own agent-file fields (.github/agents/*.agent.md): lists are flow lists, tools are Copilot aliases
_COPILOT_ROLE_FIELDS = frozenset({
    "name", "description", "model", "models", "model-policy", "reasoning-effort", "tools",
    "strict-tools-list", "include-custom-instructions", "variant-of", "target", "mcp-servers", "infer",
    "user-invocable", "disable-model-invocation", "metadata", "handoffs", "agents",
})
_KNOWN_TOOL_NAMES = frozenset({
    "Read", "Write", "Edit", "MultiEdit", "Bash", "Grep", "Glob", "WebFetch", "WebSearch",
    "NotebookEdit", "NotebookRead", "TodoWrite", "Task", "Agent", "BashOutput", "KillShell",
    "SlashCommand", "Skill", "ExitPlanMode", "EnterPlanMode", "LS", "AskUserQuestion", "Monitor",
    "TaskOutput", "TaskStop", "TaskCreate", "TaskGet", "TaskList", "TaskUpdate", "SendMessage",
    "LSP", "ToolSearch", "PowerShell", "ListMcpResourcesTool", "ReadMcpResourceTool",
    "CronCreate", "CronDelete", "CronList", "EnterWorktree", "ExitWorktree", "SendUserFile",
})
_KNOWN_TOOL_BY_LOWER = {name.lower(): name for name in _KNOWN_TOOL_NAMES}
# The tool aliases a Copilot agent file takes; a lower-case `read`/`edit`/`agent` is one of them, not a Claude name
_COPILOT_TOOL_ALIAS_NAMES = frozenset({"read", "edit", "search", "execute", "agent", "web", "todo"})
# A block scalar header: `|` or `>` with an optional indentation digit and chomping sign, either order.
_BLOCK_HEADER_RE = re.compile(r"^[|>](?:[1-9][+-]?|[+-][1-9]?)?(?:\s+#.*)?$")
_PLAIN_START_BAD = "&*!%@`"  # a plain scalar cannot start with these (quotes are handled apart)
_MODEL_VALUE_RE = re.compile(r"^[A-Za-z0-9._:\[\]=-]+$")
_FIELD_LINE_RE = re.compile(r"^(?P<key>[^\s#][^:]*?)\s*:(?:\s+(?P<value>.*?))?\s*$")


def _frontmatter_span(lines: list[str]) -> Optional[tuple[int, int]]:
    """(index of the opening '---', index of the closing '---') or None without a block."""
    start = 0
    while start < len(lines) and lines[start].strip() == "":
        start += 1
    if start >= len(lines) or lines[start].strip() != "---":
        return None
    for i in range(start + 1, len(lines)):
        if lines[i].strip() == "---":
            return start, i
    return None


def _plain_value_problem(value: str) -> Optional[str]:
    """Why `value` — the right-hand side of a top-level frontmatter line — is not valid YAML or
    does not mean what it reads like; None when it is fine. Mirrors frontmatter.quote_value()."""
    if value == "":
        return None
    if value[0] in "|>":
        if _BLOCK_HEADER_RE.match(value):
            return None
        return f"block scalar indicator {value[0]!r} followed by text on the same line — start the text on the next line"
    if value[0] == '"':
        body = re.sub(r"\\.", "", value[1:])
        if not body.endswith('"') or '"' in body[:-1]:
            return 'double-quoted value with an unescaped " inside or no closing quote'
        return None
    if value[0] == "'":
        body = value[1:].replace("''", "")
        if not body.endswith("'") or "'" in body[:-1]:
            return "single-quoted value with an unescaped ' inside or no closing quote"
        return None
    if value[0] in "[{":
        return None  # a flow list/map (`tools: [Read, Grep]`), valid YAML
    if ": " in value or value.endswith(":"):
        return "unquoted value contains ': ' (YAML reads a nested mapping) — put the value in quotes"
    if " #" in value:
        return "unquoted value contains ' #' (YAML treats the rest as a comment) — put the value in quotes"
    if value[0] in _PLAIN_START_BAD:
        return f"unquoted value starts with {value[0]!r}, which YAML reserves — put the value in quotes"
    if value.startswith(("- ", "? ")):
        return f"unquoted value starts with {value[:2]!r}, a YAML list/key marker — put the value in quotes"
    return None


def _frontmatter_yaml_problems(lines: list[str], start: int, close: int) -> list[tuple[int, str]]:
    """(line number, problem) for each top-level line between the fences that a strict YAML parser
    would reject or read differently. Hand-rolled on purpose (stdlib only): the lenient reader in
    frontmatter.py takes 'key: a: b' as the value 'a: b', which is how such a head went unnoticed."""
    problems: list[tuple[int, str]] = []
    plain_open = False  # the last top-level key holds a plain (unquoted) scalar that may continue
    skip_until = -1  # lines up to here belong to a multi-line quoted value already checked
    for i in range(start + 1, close):
        raw = lines[i]
        if i <= skip_until or raw.strip() == "":
            continue
        if raw[:1] in (" ", "\t"):
            text = raw.strip()
            if plain_open and not text.startswith("#") and (": " in text or text.endswith(":")):
                problems.append((i + 1, "continuation line of a plain value contains ': '"))
            continue
        if raw.lstrip().startswith("#"):
            continue
        plain_open = False
        match = _FIELD_LINE_RE.match(raw)
        if not match:
            problems.append((i + 1, f"line is not 'key: value' ({raw.strip()[:40]!r})"))
            continue
        value = (match.group("value") or "").strip()
        plain_open = bool(value) and value[0] not in "\"'[{|>"
        problem = _plain_value_problem(value)
        if problem and value[0] in "\"'":
            # a quoted scalar may span several lines: try again with the following lines joined on
            joined, last = value, i
            while problem and last + 1 < close:
                last += 1
                joined += " " + lines[last].strip()
                problem = _plain_value_problem(joined)
            if not problem:
                skip_until = last
                continue
            problem = _plain_value_problem(value)
        if problem:
            problems.append((i + 1, f"{match.group('key')}: {problem}"))
    return problems


def _valid_role_values(root: Path) -> tuple[set[str], set[str], set[str]]:
    """(tiers, reasoning levels, claude-code model aliases) read from .act/tiers.json — never a
    list of its own. Empty sets when the file is missing or unreadable (then nothing is checked)."""
    data = tiers.load_tiers(root)
    tier_set: set[str] = set()
    reasoning_set: set[str] = set()
    models: set[str] = set()
    for tool, entry in data.items():
        if not isinstance(entry, dict):
            continue
        table = entry.get("tiers") or {}
        tier_set.update(table)
        reasoning_set.update(entry.get("reasoning_scale") or [])
        if tool == "claude-code":
            models.update(v.get("model", "") for v in table.values() if isinstance(v, dict))
    models.discard("")
    return tier_set, reasoning_set, models


def _tool_name_list(value: str) -> list[str]:
    """The bare tool names of a `tools` value: a comma list, a flow list, or a "- Name" list the
    lenient reader joins with " - ". Split only outside parentheses, so `Bash(git log:*, git diff:*)`
    and `Bash(npm run test - x)` stay one entry; the argument part is dropped."""
    text = value.strip().strip("[]")
    parts: list[str] = []
    depth, current = 0, ""
    for i, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        if depth == 0 and (char == "," or (
                char == "-" and (i == 0 or text[i - 1].isspace()) and text[i + 1:i + 2].isspace())):
            parts.append(current)
            current = ""
            continue
        current += char
    parts.append(current)
    return [p.split("(", 1)[0].strip("\"' \t") for p in parts if p.strip()]


def check_frontmatter(root: Path) -> list[Finding]:
    """19. The frontmatter of every skill (.act/skills/*, docs/ai/local/skills/*) and role
    (.act/bridges/agents/*, docs/ai/local/agents/*, generated .claude/agents/*): strict-YAML
    validity of each line, required `name`/`description`, `name` equal to its folder or file name,
    the values of `tier`/`reasoning`/`tools` and `model`/`effort`, and a hint for each field no
    known tool reads. In a project only its own skills and roles (docs/ai/local/) and the generated
    .claude/agents/ are checked, as in check_skill_lint(). Only stdlib: strict YAML is approximated line by line, see
    _plain_value_problem()."""
    tier_set, reasoning_set, models = _valid_role_values(root)
    findings: list[Finding] = []

    in_project = (root / ".act-lock.json").is_file()  # the template's own files are checked only in its checkout
    units: list[tuple[Path, str, str]] = []  # (file, "skill" or "role", expected name)
    skill_bases = [root / "docs" / "ai" / "local" / "skills"]
    role_bases = [root / "docs" / "ai" / "local" / "agents", root / ".claude" / "agents"]
    copilot_dir = root / ".github" / "agents"
    if not in_project:
        skill_bases.insert(0, root / ".act" / "skills")
        role_bases.insert(0, root / ".act" / "bridges" / "agents")
    for base in skill_bases:
        if base.is_dir():
            for folder in sorted(p for p in base.iterdir() if p.is_dir()):
                if (folder / "SKILL.md").is_file():
                    units.append((folder / "SKILL.md", "skill", folder.name))
    for base in role_bases:
        if base.is_dir():
            for path in sorted(base.glob("*.md")):
                if path.name.lower() != "readme.md":
                    units.append((path, "role", path.stem))
    if copilot_dir.is_dir() and _copilot_configured():
        for path in sorted(copilot_dir.glob("*.agent.md")):
            units.append((path, "copilot-role", path.name[: -len(".agent.md")]))

    for path, unit_kind, expected_name in units:
        rel = _rel(path, root)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        lines = text.lstrip("﻿").splitlines()
        span = _frontmatter_span(lines)

        def add(kind: str, message: str, line: Optional[int] = None) -> None:
            findings.append(Finding(path=rel, line=line, kind=kind, message=message))

        if span is None:
            add("frontmatter-field", f"no frontmatter block; a {unit_kind} needs `name` and `description`")
            continue
        for number, problem in _frontmatter_yaml_problems(lines, *span):
            add("frontmatter-yaml", problem, number)
        parsed = frontmatter.parse_frontmatter(text)
        if not parsed.ok:
            add("frontmatter-yaml", f"frontmatter cannot be read: {parsed.error}")
            continue
        fields = parsed.fields
        for required in ("name", "description"):
            if not fields.get(required, "").strip():
                add("frontmatter-field", f"required field `{required}` is missing or empty")
        name = fields.get("name", "").strip()
        if name and name != expected_name:
            where = "folder" if unit_kind == "skill" else "file"
            add("frontmatter-field", f"`name: {name}` differs from its {where} name `{expected_name}`")

        unknown_tools: list[str] = []
        if unit_kind == "role":
            tier = fields.get("tier", "").strip()
            if tier and tier_set and tier not in tier_set:
                add("frontmatter-field", f"`tier: {tier}` is none of {', '.join(sorted(tier_set))} (.act/tiers.json)")
            level = fields.get("reasoning", "").strip()
            if level == "none" and in_project:
                pass  # still read as `default`; the one finding of check_reasoning_none() names it
            elif level and reasoning_set and level != "default" and level not in reasoning_set:
                add("frontmatter-field", f"`reasoning: {level}` is none of default, {', '.join(sorted(reasoning_set))} (.act/tiers.json)")
            for bare in _tool_name_list(fields.get("tools", "")):
                if bare == "*" or bare in _KNOWN_TOOL_NAMES or bare.startswith("mcp__"):
                    continue
                if bare.lower() in _KNOWN_TOOL_BY_LOWER:
                    add("frontmatter-field", f"`tools` spells `{bare}`; the tool is called `{_KNOWN_TOOL_BY_LOWER[bare.lower()]}`")
                else:
                    unknown_tools.append(bare)
            model = fields.get("model", "").strip()
            if model and model not in models and not _MODEL_VALUE_RE.match(model):
                add("frontmatter-field", f"`model: {model}` is not a model alias or id")
            effort = fields.get("effort", "").strip()
            if effort and reasoning_set and effort not in reasoning_set:
                add("frontmatter-field", f"`effort: {effort}` is none of {', '.join(sorted(reasoning_set))} (.act/tiers.json)")

        elif unit_kind == "copilot-role":
            claude_named = [
                bare for bare in _tool_name_list(fields.get("tools", ""))
                if bare.lower() in _KNOWN_TOOL_BY_LOWER and bare not in _COPILOT_TOOL_ALIAS_NAMES
            ]
            if claude_named:
                strict = fields.get("strict-tools-list", "").strip().lower() == "true"
                add("frontmatter-field",
                    f"`tools` names Claude Code tools ({', '.join(dict.fromkeys(claude_named))}); Copilot maps such "
                    "names only in part (under Windows the role was reported to get no shell"
                    + (", with `strict-tools-list: true` only the listed tools are offered" if strict else "") + ")"
                    + " — `act-update` replaces them only in an unchanged base or own role file whose names all map "
                    "to the role's current list; otherwise replace them by hand with Copilot's aliases "
                    "(read, edit, search, execute, agent, web, todo)")

        allowed = {"skill": _SKILL_FIELDS, "copilot-role": _COPILOT_ROLE_FIELDS}.get(unit_kind, _ROLE_FIELDS)
        unknown = [k for k in dict.fromkeys(parsed.order) if k not in allowed]
        if unknown:
            add("frontmatter-unknown",
                f"field(s) no known tool reads: {', '.join(unknown)} — a typo, or newer than this check")
        if unknown_tools:
            add("frontmatter-unknown",
                f"`tools` names no tool this check knows: {', '.join(unknown_tools)} — a typo, or newer than this check")
    return findings


# ---------------------------------------------------------------------------
# Inbox
# ---------------------------------------------------------------------------

# --- Findings with a choice ---------------------------------------------------------------------------
# A finding the owner can answer in more than one way (shorten, raise a limit, switch the check off, split, keep) is
# a decision, so --inbox files one question per group instead of leaving it in the journal entry (the human is asked, R-human-ask). The
# groups: the own-rules size, the over-long project docs files, and the other docs-order kinds. A question is not
# filed again while one with the group's slug is open, nor within _CHOICE_WINDOW_DAYS days of the last one; the
# journal entry then has one line per group without a question instead of its findings. A plain run is not changed.
_CHOICE_GROUPS: dict[str, tuple[str, ...]] = {
    "own-rules-size": ("own-rules-size",),
    "docs-file-long": ("docs-file-long",),
    "docs-order": ("docs-index-missing", "docs-index-stale", "docs-link-dead", "docs-index-deep",
                   "docs-concept-decided", "docs-fixed-path-missing"),
}
_CHOICE_WINDOW_DAYS = 7
_CHOICE_MEMORY_FILE = Path(".act-local") / "doctor-questions.json"


@dataclass
class ChoiceQuestion:
    group: str
    count: int      # findings the question lists
    ident: str      # the question's id (or its file name where it has none yet)
    path: Path
    new: bool       # filed by this run


@dataclass
class HeldGroup:
    """A group of findings with a choice that has neither an open nor a new question now."""
    group: str
    count: int      # findings of the group
    filed: str      # date its last question was filed (YYYY-MM-DD), "" when none was or it could not be written



def _choice_memory(root: Path) -> dict[str, str]:
    """group -> date (YYYY-MM-DD) its question was last filed; empty when there is none or it cannot be read."""
    try:
        data = json.loads((root / _CHOICE_MEMORY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(key): value for key, value in data.items() if isinstance(value, str)} if isinstance(data, dict) else {}


def _choice_question_open(root: Path, group: str) -> Optional[Path]:
    """The open question of `group` in the inbox, if there is one."""
    inbox = root / actlib.INBOX_DIR
    slug = entries._slugify(f"doctor-{group}")
    for path in sorted(inbox.glob(f"*-{slug}.md")) if inbox.is_dir() else []:
        try:
            header = actlib.header_block(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        if re.search(r"(?im)^status:\s*open\b", header):
            return path
    return None


def _entry_ident(path: Path) -> str:
    try:
        match = re.search(r"(?im)^id:\s*(\S+)\s*$", actlib.header_block(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError):
        match = None
    return match.group(1) if match else path.name


def choice_question_text(group: str, findings: list[Finding], language: str, budget: Optional[int] = None,
                         ) -> tuple[str, str]:
    """(title, body) of the question for the findings of `group`. The recommended option is a), marked
    `(Recommended)` right after the letter; no option changes a check without the owner's answer."""
    def loc(en: str, de: str) -> str:
        return actlib.localized(language, en, de)

    count = len(findings)
    listing = "\n".join(f"- {f.render()}" for f in findings)
    if group == "own-rules-size":
        title = loc("The always-loaded own rules are over their budget: shorten them, raise it or switch it off?",
                    "Die immer geladenen eigenen Regeln sind über dem Budget: kürzen, Budget anheben oder abschalten?")
        now = f"{budget:,}" if budget else "6,000"
        options = [
            loc("(Recommended) Shorten the own rules: keep a one-line rule each and move incident, evidence and "
                "identifiers into the project docs. Effort: about 15 minutes of editing; every session loads "
                "less afterwards.",
                "(Empfehlung) Die eigenen Regeln kürzen: je Regel eine Zeile, Vorfall, Beleg und Kennungen in die "
                "Projektdoku verschieben. Aufwand: etwa 15 Minuten Bearbeiten; jede Sitzung lädt danach weniger."),
            loc(f"Raise the budget: set `own-rules-budget` in `docs/ai/config.md` § Checks above the current "
                f"{now} characters. Effort: one table row, a minute; the size stays.",
                f"Budget anheben: `own-rules-budget` in `docs/ai/config.md` § Checks über die jetzigen {now} Zeichen "
                "setzen. Aufwand: eine Tabellenzeile, eine Minute; die Größe bleibt."),
            loc("Switch the check off: `own-rules-budget: off` in `docs/ai/config.md` § Checks. Effort: one table "
                "row; the size is no longer watched.",
                "Die Prüfung abschalten: `own-rules-budget: off` in `docs/ai/config.md` § Checks. Aufwand: eine "
                "Tabellenzeile; die Größe wird nicht mehr überwacht."),
        ]
        hint = loc("`doctor.py` found the always-loaded own rules over their budget (`own-rules-budget`). "
                   "The findings:",
                   "`doctor.py` hat die immer geladenen eigenen Regeln über dem Budget gefunden (`own-rules-budget`). "
                   "Die Befunde:")
    elif group == "docs-file-long":
        title = loc(f"{count} project docs file(s) of about {DOCS_FILE_LONG_LINES} lines or more: split them?",
                    f"{count} Datei(en) der Projektdoku ab etwa {DOCS_FILE_LONG_LINES} Zeilen: aufteilen?")
        options = [
            loc("(Recommended) Split each file into a folder with a `README.md` and parts (`R-docs-order`); a file "
                "the template reads by its path (such as `testing.md`) stays as the entry file and its parts go "
                "into the folder of the same name. Effort: about 10 minutes per file.",
                "(Empfehlung) Jede Datei in einen Ordner mit `README.md` und Teilen aufteilen (`R-docs-order`); eine "
                "Datei, die die Vorlage über ihren Pfad liest (etwa `testing.md`), bleibt als Einstieg stehen, ihre "
                "Teile kommen in den Ordner gleichen Namens. Aufwand: etwa 10 Minuten je Datei."),
            loc(f"Keep them as they are. The findings stay as one line in the journal entry; a new question comes at the earliest "
                f"{_CHOICE_WINDOW_DAYS} days after this one. Effort: none.",
                f"So lassen. Die Befunde bleiben als eine Zeile im Journal; eine neue Frage kommt frühestens {_CHOICE_WINDOW_DAYS} "
                "Tage nach dieser. Aufwand: keiner."),
        ]
        hint = loc("`doctor.py` found project docs files at or over the length limit (`R-docs-order`). The findings:",
                   "`doctor.py` hat Dateien der Projektdoku an oder über der Längengrenze gefunden (`R-docs-order`). "
                   "Die Befunde:")
    else:
        title = loc(f"{count} finding(s) on the order of the project docs: fix them or switch the check off?",
                    f"{count} Befund(e) zur Ordnung der Projektdoku: beheben oder die Prüfung abschalten?")
        options = [
            loc("(Recommended) Fix them as the findings say (an index line, a link, archiving a decided concept; "
                "`R-docs-order`). Effort: a few minutes per finding.",
                "(Empfehlung) Sie so beheben, wie die Befunde es sagen (eine Indexzeile, ein Verweis, ein "
                "entschiedenes Konzept archivieren; `R-docs-order`). Aufwand: wenige Minuten je Befund."),
            loc("Switch the check off: `docs-order: off` in `docs/ai/config.md` § Checks. Effort: one table row; the "
                "order of the project docs is no longer watched.",
                "Die Prüfung abschalten: `docs-order: off` in `docs/ai/config.md` § Checks. Aufwand: eine "
                "Tabellenzeile; die Ordnung der Projektdoku wird nicht mehr überwacht."),
        ]
        hint = loc("`doctor.py` found the project docs out of order (`R-docs-order`). The findings:",
                   "`doctor.py` hat die Projektdoku nicht in Ordnung gefunden (`R-docs-order`). Die Befunde:")
    lines = [hint, "", listing, ""]
    for letter, option in zip("abc", options):
        lines += [f"- **{letter})** {option}", ""]
    return title, "\n".join(lines) + "\n"


def file_choice_questions(root: Path, findings: list[Finding]) -> tuple[list[ChoiceQuestion], list[HeldGroup]]:
    """One inbox question for each group of findings with a choice (_CHOICE_GROUPS) that has findings now, no open
    question and none filed within _CHOICE_WINDOW_DAYS days. Returns the questions written by this run and the
    open ones, and the groups with findings that have neither (HeldGroup: the journal entry names them in one
    line each). Best effort: a question that cannot be written is skipped with a warning and returns with the
    next run."""
    language = actlib.docs_language(root)
    memory = _choice_memory(root)
    first_again = date.today().toordinal() - _CHOICE_WINDOW_DAYS
    named: list[ChoiceQuestion] = []
    held: list[HeldGroup] = []
    for group, kinds in _CHOICE_GROUPS.items():
        group_findings = [f for f in findings if f.kind in kinds]
        if not group_findings:
            continue
        open_path = _choice_question_open(root, group)
        if open_path is not None:
            named.append(ChoiceQuestion(group, len(group_findings), _entry_ident(open_path), open_path, False))
            continue
        try:
            if date.fromisoformat(memory.get(group, "")).toordinal() > first_again:
                held.append(HeldGroup(group, len(group_findings), memory[group]))
                continue
        except ValueError:
            pass
        title, body = choice_question_text(group, group_findings, language, own_rules_budget(root))
        try:
            path, ident = entries.create_entry(root, "question", title, body=body, answer_block=True,
                                               slug=f"doctor-{group}")
        except (OSError, ValueError) as exc:
            print(f"doctor.py: question for the {group!r} findings not filed: {exc}", file=sys.stderr)
            held.append(HeldGroup(group, len(group_findings), ""))
            continue
        named.append(ChoiceQuestion(group, len(group_findings), ident or path.name, path, True))
        memory[group] = date.today().isoformat()
        try:
            actlib.write_text_atomic(root / _CHOICE_MEMORY_FILE, json.dumps(memory, indent=2, sort_keys=True) + "\n")
        except OSError:
            print(f"doctor.py: could not write {_CHOICE_MEMORY_FILE.as_posix()} -- the question for {group!r} "
                  "will be filed again with the next run", file=sys.stderr)
    return named, held


# --- Findings without a decision: one journal entry --------------------------------------------------
# What a run finds that needs no decision from anyone is written as one journal entry (docs/ai/work/ledger/
# <YYYY-MM-DD>-doctor-findings.md, kind ledger), not as an inbox report. Only when the set of findings changed since the
# last run: the sha256 of the set's identity (not of the text, which holds growing day counts) is kept in
# _FINDINGS_STATE_FILE, and an unchanged set writes nothing.
_FINDINGS_STATE_FILE = Path(".act-local") / "doctor-report-state.json"
_FINDINGS_STATE_KEY = "journal-findings"
_JOURNAL_SLUG = "doctor-findings"


def _findings_state(root: Path) -> dict[str, str]:
    """key -> digest of the set the last journal entry held; empty when there is none or it cannot be read (the
    findings then count as changed)."""
    try:
        data = json.loads((root / _FINDINGS_STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(key): value for key, value in data.items() if isinstance(value, str)} if isinstance(data, dict) else {}


def _remember_findings(root: Path, digest: str) -> None:
    """Note the hash of the text just written (`""`: no findings now, so the same ones count as changed when they
    return). Best effort: without the note the next run writes another entry."""
    state = _findings_state(root)
    if digest:
        state = {_FINDINGS_STATE_KEY: digest}
    elif _FINDINGS_STATE_KEY in state:
        state = {}
    else:
        return
    try:
        actlib.write_text_atomic(root / _FINDINGS_STATE_FILE, json.dumps(state, indent=2, sort_keys=True) + "\n")
    except OSError:
        print(f"doctor.py: could not write {_FINDINGS_STATE_FILE.as_posix()} -- the next run writes the journal "
              "entry again", file=sys.stderr)


def journal_text(findings: list[Finding], held: list[HeldGroup], language: str) -> tuple[str, str]:
    """(title, body) of the journal entry for the findings without a decision and the groups with a choice that
    have no question now (one line each)."""
    def loc(en: str, de: str) -> str:
        return actlib.localized(language, en, de)

    title = loc("Doctor findings without a decision", "Doctor-Befunde ohne Entscheidung")
    lines = [loc(f"`doctor.py --inbox` found {len(findings)} finding(s) that need no decision and "
                 f"{len(held)} group(s) with a choice that have no question now. They are written once and again only "
                 "when the set changes; the live list is `python .act/scripts/doctor.py`.",
                 f"`doctor.py --inbox` hat {len(findings)} Befund(e) ohne Entscheidung und {len(held)} Gruppe(n) mit "
                 "einer Wahl ohne aktuelle Frage gefunden. Sie stehen hier einmal und wieder nur, wenn sich die Menge "
                 "ändert; die aktuelle Liste liefert `python .act/scripts/doctor.py`."), ""]
    if held:
        lines += [f"## {loc('Findings with a choice, no question now', 'Befunde mit einer Wahl, ohne aktuelle Frage')}", ""]
        for item in held:
            if item.filed:
                why = loc(f"the last question was filed on {item.filed}; a new one comes {_CHOICE_WINDOW_DAYS} days "
                          "after that at the earliest",
                          f"die letzte Frage wurde am {item.filed} gestellt; eine neue kommt frühestens "
                          f"{_CHOICE_WINDOW_DAYS} Tage danach")
            else:
                why = loc("the question could not be written, the next run tries again",
                          "die Frage konnte nicht geschrieben werden, der nächste Lauf versucht es erneut")
            lines.append(f"- `{item.group}`: " + loc(f"{item.count} finding(s), ", f"{item.count} Befund(e), ") + why)
        lines.append("")
    for kind in KIND_ORDER:
        group = [f for f in findings if f.kind == kind]
        if not group:
            continue
        lines += [f"## {_kind_label(kind, language)}", "", *(f"- {f.render()}" for f in group), ""]
    return title, "\n".join(lines).rstrip("\n") + "\n"


def findings_digest(findings: list[Finding], held: list[HeldGroup]) -> str:
    """sha256 over what identifies the set, not over the entry text: that text holds day counts that grow every day,
    so an unchanged set would look changed tomorrow. Per finding its identity (kind, path, line, message without day
    counts), per held group (group, count, filed)."""
    identity = {
        "findings": sorted(f.identity() for f in findings),
        "held": sorted((h.group, h.count, h.filed) for h in held),
    }
    return hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def write_journal(root: Path, findings: list[Finding], held: list[HeldGroup]) -> tuple[Optional[Path], bool]:
    """Write the journal entry (create_entry kind "ledger") for `findings` and `held` unless it would say what the
    last one said. Returns (path written, whether the set was unchanged): (None, True) for an unchanged set, (None,
    False) with nothing to write or a failed write, whose warning goes to stderr."""
    if not findings and not held:
        _remember_findings(root, "")
        return None, False
    title, body = journal_text(findings, held, actlib.docs_language(root))
    digest = findings_digest(findings, held)
    if _findings_state(root).get(_FINDINGS_STATE_KEY) == digest:
        return None, True
    try:
        path, _ = entries.create_entry(root, "ledger", title, body=body, slug=_JOURNAL_SLUG)
    except (OSError, ValueError) as exc:
        print(f"doctor.py: journal entry for the findings not written: {exc}", file=sys.stderr)
        return None, False
    _remember_findings(root, digest)
    return path, False


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

def run(root: Path, accept_ids: set[str], accept_all: bool) -> tuple[list[Finding], list[EffectiveOverride]]:
    findings: list[Finding] = []
    effective: list[EffectiveOverride] = []
    hash_candidates: dict[str, tuple[str, str, int]] = {}
    keep_ids: set[str] = set()

    for area_name, area in rules.AREAS.items():
        project = _parse_area(root, area)
        if project is None:
            continue  # nothing materialized yet for this area — not a finding, just nothing to check
        findings += check_validate(root, project, area)
        dead, area_effective, candidates, area_keep = check_dead_and_stale(
            root, project, area, area_name, accept_ids, accept_all,
        )
        findings += dead
        effective += area_effective
        keep_ids |= area_keep
        project_rel = _rel(project.path, root)
        line_by_id = {o.id: o.line for o in area_effective}
        for gid, new_hash in candidates.items():
            hash_candidates[gid] = (new_hash, project_rel, line_by_id[gid])
        if area_name == "coding":
            findings += check_disabled_use_missing(root, project)

    findings += apply_override_hashes(root, hash_candidates, accept_ids, accept_all, keep_ids)
    findings += check_act_refs(root)
    findings += check_bridge_files(root)
    findings += check_duplicate_units(root)
    findings += check_own_copy_drift(root)
    findings += check_duplicate_entry_ids(root)
    findings += check_legacy_questions_dir(root)
    findings += check_local_role_frontmatter(root)
    findings += check_unreadable_entries(root)
    findings += check_orphan_files(root)
    findings += check_override_orphans(root)
    findings += check_archive_fences(root)
    findings += check_hooks(root)
    findings += check_settings_scripts(root)
    findings += check_unknown_tools(root)
    findings += check_legacy_config_keys(root)
    findings += check_config_values(root)
    findings += check_methods(root)
    findings += check_imports(root)
    findings += check_coding_copies(root)
    findings += check_packages(root)
    findings += check_package_settings(root)
    findings += check_worker_rules(root)
    findings += check_status_values(root)
    findings += check_revisit_dates(root)
    findings += check_docs_order(root)
    findings += check_own_rules_size(root)
    findings += check_changelog_length(root)
    findings += check_manifest_drift(root)
    findings += check_script_docs(root)
    findings += check_skill_lint(root)
    findings += check_frontmatter(root)
    findings += check_reasoning_none(root)
    findings += check_answered_edits(root)
    findings += check_inbox_stale(root)
    findings += check_entries_stale(root)
    findings += check_entry_waits_done(root)
    findings += check_decision_without_question(root)
    findings += check_tier_proposal(root)
    findings += check_template_remote(root)
    findings += check_git_bash_mirror(root)
    findings += check_config_scaffold(root)
    findings += check_memory(root)

    return findings, effective


def render_human(findings: list[Finding], effective: list[EffectiveOverride], refusal_line: str = "") -> str:
    lines: list[str] = []
    for kind in KIND_ORDER:
        group = [f for f in findings if f.kind == kind]
        if not group:
            continue
        lines.append(f"== {KIND_LABELS[kind]} ==")
        lines.extend(f.render() for f in group)
        lines.append("")

    if effective:
        lines.append("-- effective overrides (info, not a finding) --")
        for item in sorted(effective, key=lambda e: (e.area, e.id)):
            lines.append(f"[{item.area}] {item.id} — {item.kind} ({item.path}:{item.line})")
        lines.append("")

    if refusal_line:  # counts that do not go out with the feedback (refusal_report_line); never an inbox entry
        lines.append(refusal_line)
    lines.append(f"{len(findings)} finding(s), {len(effective)} effective override(s).")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="doctor.py",
        description="Mechanical project/template reconciliation — see the header comment for the full list of checks.",
    )
    parser.add_argument("--target", metavar="DIR", help="check this project instead of the current checkout")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--inbox", action="store_true", help="also write the findings without a decision as one journal entry docs/ai/work/ledger/<YYYY-MM-DD>-doctor-findings.md (only when the set changed since the last run), one inbox question per new tier proposal (with the role's numbers) and per group of findings with a choice, and one task for settings the scaffold has and docs/ai/config.md lacks; closes an unanswered question about refusing checks of an earlier version")
    parser.add_argument("--accept", action="append", default=[], metavar="ID", help="accept the current template text for ID, a rule id or skill:<name> (repeatable)")
    parser.add_argument("--accept-all", action="store_true", help="accept the current template text for every stale override/off")
    return parser


def main(argv: list[str]) -> int:
    # Finding text can carry an em dash; on Windows, stdout/stderr otherwise default to the
    # console's legacy code page instead of UTF-8, which would corrupt it. Same fix as
    # .act/scripts/rules.py.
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

    if args.target:
        root = Path(args.target).expanduser().resolve()
        if not (root / ".act").is_dir():
            print(f"doctor.py: {root} has no .act/ — not a template-managed project", file=sys.stderr)
            return 2
        os.chdir(root)  # actlib's read_config()/resolve()/read_lock() find the project from the cwd
    else:
        try:
            root = actlib.repo_root()
        except RuntimeError as exc:
            print(f"doctor.py: {exc}", file=sys.stderr)
            return 2

    accept_ids = set(args.accept)
    known_skills, skills_unreadable = skill_overrides(root)
    for gid in sorted(accept_ids):
        if gid.startswith(SKILL_KEY_PREFIX) and gid[len(SKILL_KEY_PREFIX):] not in known_skills \
                and gid[len(SKILL_KEY_PREFIX):] not in skills_unreadable and UNKNOWN_SKILLS not in skills_unreadable:
            print(f"doctor.py: --accept {gid}: no local override docs/ai/local/skills/"
                  f"{gid[len(SKILL_KEY_PREFIX):]}/ of a file of the template skill .act/skills/"
                  f"{gid[len(SKILL_KEY_PREFIX):]}/", file=sys.stderr)
            return 2
    try:
        findings, effective = run(root, accept_ids, args.accept_all)
    except UnknownAcceptId as exc:
        print(f"doctor.py: --accept {', '.join(exc.ids)}: no override, off entry or recorded baseline for this "
              f"id (nothing was written)", file=sys.stderr)
        return 2

    if args.inbox:
        # A tier proposal is a decision, so it goes into a question of its own, with its numbers in it. The
        # findings without a decision go into one journal entry (write_journal) when their set changed.
        for question in file_tier_questions(root) + file_count_questions(root):
            print(f"doctor.py: wrote {_rel(question, root)}")
        # No question about refusing checks any more: an old one nobody answered is closed with a note and archived.
        for old, new in close_refusal_questions(root):
            print(f"doctor.py: closed {old} (the template no longer asks about refusing checks), archived as {new}")
        # The settings task holds the config-scaffold gaps: once it is filed they are neither in the journal entry nor
        # in the count and exit code below; if it was not filed they stay findings like any other.
        filed = file_config_scaffold_task(root)
        for task in filed:
            print(f"doctor.py: wrote {_rel(task, root)}")
        if filed:
            findings = [f for f in findings if f.kind != _CONFIG_SCAFFOLD_KIND]
        # A finding with a choice is a decision too: one question per group. A group with no question now (one was
        # filed within the window, or could not be written) is one line in the journal entry instead of its findings.
        reportable = [f for f in findings if f.kind != "tier-proposal"]
        asked, held = file_choice_questions(root, reportable)
        for item in asked:
            if item.new:
                print(f"doctor.py: wrote {_rel(item.path, root)}")
        covered = {kind for item in asked for kind in _CHOICE_GROUPS[item.group]}
        covered |= {kind for item in held for kind in _CHOICE_GROUPS[item.group]}
        written, unchanged = write_journal(root, [f for f in reportable if f.kind not in covered], held)
        if written is not None:
            print(f"doctor.py: wrote {_rel(written, root)}")
        elif unchanged:
            print("doctor.py: findings without a decision unchanged since the last journal entry, none written")

    if args.json:
        payload = {
            "findings": [f.as_dict() for f in findings],
            "effective_overrides": [
                {"id": e.id, "area": e.area, "kind": e.kind, "path": e.path, "line": e.line}
                for e in effective
            ],
            "counts": {"findings": len(findings), "effective_overrides": len(effective)},
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(render_human(findings, effective, refusal_report_line(root)))

    return 1 if findings else 0


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main(sys.argv[1:]))
