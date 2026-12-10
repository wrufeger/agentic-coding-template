#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Check — write protection for the files that make the NEXT git command run code or switch
#          the safeguards off (PreToolUse), checked right after the template write-guard. Rule text:
#          `R-safe-git-metadata`. Two parts:
#
#          1. For everyone: a write under `.git/hooks/**` or to `.git/config` / `.git/config.worktree`
#             (file tools and the write targets of a Bash/PowerShell command, found by the shared
#             readers shell_targets / powershell_targets, asked through the dispatcher's shared parse,
#             command_parse.py), and `git config` / `git -c` /
#             `GIT_CONFIG_KEY_<n>` with a key that runs code (`_dangerous_reason`). A hook or such a
#             key runs at the next git command, past every other check and beyond the session.
#          2. For workers only (the payload carries `agent_id`): a write to `.claude/settings*.json`,
#             `.claude/agents/**`, `.claude/skills/**`, `.claude/rules/**` in the project or in the user's
#             home, and the Copilot role files `.github/agents/**` and instruction files
#             `.github/instructions/**` of the project (those folders only, no home counterpart). They
#             switch hooks, permissions, roles, tool rights and the rules a session loads; the
#             orchestrator changes them on the human's request and stays free to do so. The whole
#             folders are locked, not only the generated `act-*` files.
#          3. Files that start code when the folder is opened in an editor (`_launch_reason`,
#             `_folder_open_reason`). Workers: any write to `.vscode/tasks.json`, `.devcontainer/**`,
#             `.devcontainer.json`, `.envrc`, `.mcp.json` (file tools and shell). Orchestrator: a Write/Edit/
#             MultiEdit (file tools only) of `.vscode/tasks.json` or a `*.code-workspace` whose resulting
#             text -- the file on disk with the edits applied one after the other -- holds `runOn` and
#             more `folderOpen` than the file held before, and any shell write to `.vscode/tasks.json`.
#             Everything else there stays free for the orchestrator. Words are searched case-insensitively
#             anywhere in the text, so comments, whitespace and key order do not hide them; `\uXXXX`
#             escapes are decoded first. Conservative cases are described at `_folder_open_reason`.
#             A shell copy/move into a directory is judged on the file it creates there
#             (`_copy_effective_targets`: `cp payload/.envrc .` writes `./.envrc`), for these files and
#             for `.claude/`. A directory source that exists is expanded to the files below it, each mapped
#             to `<dest>/<dir name>/<rel>` and `<dest>/<rel>`, and a glob source to its matches, whatever
#             the size of the tree: links and junctions are not entered; below a destination that is no
#             protected place only the files that can land on one are mapped (`_LandingFilter`); a source
#             that cannot be read within the time budget is refused (`_CopySourceTooLarge`). The body of a
#             quoted heredoc is left out of this reading only when the whole command is one text reader
#             (`_without_text_reader_heredoc`: `cat > notes.md <<'EOF'`, `tee`, `git commit -F -`), or
#             when `cat >` stores it in a plain note file (`.md .txt .json .log .csv`, no protected
#             place) behind a `mkdir -p` and/or before commands that do not name or glob that file, or
#             an inline Python program read in full (below); any other body is read as commands, since
#             what runs it cannot be told. The git-call reading (`_invocation_reason`: a config key that
#             cannot be determined, `git -c`, a leading `cd`, `start git ...`, environment words) leaves
#             out the same body of a Bash call, but only when nothing but blanks follows the end word and
#             only that body: the opener line is read as before, and a call with more text after the end
#             word (a second command, a second heredoc) is read whole, as before. When a target cannot
#             be placed (dynamic, unknown base, scanner failure) the raw-text search `_RAW_LAUNCH_RE`
#             (workers) / `_RAW_TASKS_RE` (everyone) decides instead.
#             Limit: a shell write of a `*.code-workspace` with a folderOpen task is not seen.
#          4. Inline Python read as Python (`_python_program_reason`, reader: inline_code.py). A Bash
#             command that hands a program to `python` - a heredoc body (`python - <<'EOF'`), the text
#             behind `-c`, a here-string, a literal piped in - has that program parsed, and every call
#             that runs a command or writes a file is judged: a literal command line (`os.system`,
#             `subprocess.run`, `os.exec*`, ...) with this module's own shell reading, a literal path
#             (`open(..., 'w')`, `shutil.copy`, `Path(...).write_text`, ...) like a shell write target, a
#             literal `exec`/`eval` text as Python again. A call whose value is not written out (a
#             variable, a path built with `os.path.join`, `/` or an f-string, a glob, a non-literal
#             receiver) is not judged: nothing follows a name, and nothing refuses what it cannot read -
#             the same limit as a script file. A program is then
#             taken out of the shell reading of the command (`_without_freed_programs`) only when it is
#             harmless by inline_code.py's allow-list - every call a plain builtin such as `print`, a
#             method on a literal, `sys.exit`; nothing that binds such a name, decorates, or stores on
#             an attribute - and only at the place the scanner found it, by the span it hands over with
#             the program: the one word behind `-c` (quoted so that bash leaves it as written) or the
#             body of a quoted heredoc, both on the top level of the command. So a string such as
#             "cd .git && cp x hooks" in a list the program only prints is no copy, while the same text
#             behind `git -c` or `bash -c` next to it stays a git key or a shell command. Everything
#             else stays in the shell reading and is read as before: a program that calls anything off
#             the allow-list (`open`, `subprocess`, a function of its own, `exec`: judged, not freed), a
#             program that does not parse, a here-string or a pipe (judged, not freed: no span), an
#             unquoted heredoc (bash expands it first), a program inside `sh -c`, `eval`, a wsl line or
#             a heredoc a shell runs, PowerShell. A program inside a command line of inline Python is
#             read the same way, `_MAX_PROGRAM_DEPTH` deep; a script file is not read (limit, as before).
#
# Decisions:
#   - Read stays free: `git config --get`, `--list`, a Read of `.git/config`, `git config --global`
#     and `--system` (outside the repository), `--file <path outside .git>`.
#   - A PowerShell read of a protected file by `Select-String`/`sls`, `Get-Content`/`gc`/`type`/`cat`, `head`,
#     `tail`, `grep`, `rg` or `findstr` stays free where the broad reading of the shared scanner would count
#     its words as write targets: behind `$var =` and inside a `{ }` block or after `&` (`reads_free`,
#     powershell_targets._read_call_words). Only a call whose name stands as written and whose arguments are all
#     plain words counts; a redirection target, any other statement, a command that defines an alias, a function
#     or another command, and every other program keep the reading as it was.
#   - A local `git config` write is refused only for a key from the list below (or a key that cannot
#     be determined); `git config user.name x` stays free. Unsetting a key stays free.
#   - A `.git` that is a FILE (linked worktree, submodule, `--separate-git-dir`): its `gitdir:` target
#     and that directory's `commondir` are protected like a `.git` directory (`_extra_gitdirs`), on top
#     of the textual rule that any path with a `.git` segment followed by `hooks`/`config`/... counts
#     (also in a sibling checkout: nobody writes hooks by hand there either). A write to a `.git` that
#     is an existing FILE is refused too (re-pointing it moves the hooks elsewhere).
#   - Windows spellings: a path segment is compared lower-case, without trailing dots/spaces, without
#     an `:stream` suffix, `git~1` counts as `.git` and `instru~1` (`instru~<n>`) as `.github/instructions`.
#   - `git init`/`git clone` with `--template <dir>` is refused: the template's hooks are copied
#     into the repository's `.git/hooks`.
#
# Keys that run code (the full list, with the reason), compared case-insensitively on section and
# variable name, subsection kept out of the comparison (see `_dangerous_reason`):
#   core.hooksPath, core.fsmonitor        hook directory / program run by almost every git command
#   core.sshCommand, core.gitProxy        program run for ssh / git:// connections
#   core.editor, core.pager, core.askPass, sequence.editor, pager.<cmd>
#                                         programs git starts for commits, output, credentials
#   core.alternateRefsCommand             program run to list alternate refs
#   alias.<name> with a value starting `!`  (or one that cannot be read)  shell command
#   include.path, includeIf.<cond>.path  pulls in a file whose content is not checked here
#   hook.<name>.*                         config-defined hooks
#   filter.<n>.clean|smudge|process, diff.<n>.textconv|command, diff.external, merge.<n>.driver,
#   difftool|mergetool.<n>.cmd|path, interactive.diffFilter, trailer.<n>.cmd|command,
#   browser.<n>.cmd, web.browser, man.<n>.cmd, submodule.<n>.update
#                                         external programs for the matching operation
#   credential.helper, credential.<url>.helper, gpg.program, gpg.<fmt>.program
#                                         programs that see secrets / sign
#   uploadpack.packObjectsHook, remote.<n>.uploadpack|receivepack
#                                         command run by a fetch/push, also from a local path
#   init.templateDir                      hooks copied into every repository created afterwards
#   protocol.ext.allow                    enables `ext::<command>` URLs
# The list is not exhaustive (git adds keys); it names the ones whose purpose is to start a program.
#
# Known limits:
#   - What a program or script writes itself (`pre-commit install`, a script file `python x.py`, code
#     built at run time) is invisible to every write check — same limit as the scanners this module
#     uses; inline Python is read for literal targets and literal command lines only (part 4 above):
#     a write through a variable is not seen there either.
#   - The one-shot environment variables GIT_SSH_COMMAND, GIT_EXTERNAL_DIFF, GIT_PAGER, GIT_EDITOR,
#     GIT_ASKPASS are not refused (common, visible on the command line); `GIT_CONFIG_KEY_<n>` and
#     `GIT_CONFIG_PARAMETERS` are, as they are `-c` in another spelling. A separate `export` is not
#     followed.
#   - `git config --global core.hooksPath` is free by decision and applies to every repository.
#   - Two boundaries hold for every shell check that reads write targets from the command text (write-guard,
#     worker-write-scope, git-metadata-guard, outside-root), since the checks read the text and run nothing:
#     RUNTIME CODE - code that becomes a script only when the command runs (`bash <<< '...'`,
#     `source /dev/stdin`, `$CMD <<'EOF'`, `eval "$(cat <<'EOF' ...)"`, `[scriptblock]::Create`, `Start-Process`) -
#     is not followed into; and STATE - a target that depends on an earlier command or on an alternative
#     (`ln -s <project>/src l && echo x > l/f`, `cd a || cd b` many times over) - is judged on what the text
#     says, not on what the file system will hold. The checks are a guard rail against mistakes, not a wall
#     against intent: whoever routes a write around them already acts against their own assignment.
#   - A `git config` inside an alias, a script or an `eval` text the scanners cannot open is judged
#     only as far as command_words reads it. Not followed: `xargs ... git config`, `git submodule
#     foreach '...'`, an archive unpacked into the git directory (`tar -C .git`, `Expand-Archive`).
#   - A `git` started through `Start-Process` is read from its text only (`_start_process_git_args`).
#   - A git call behind a PowerShell assignment (`$null = git config core.hooksPath x`) is read through
#     powershell_targets._strip_program_assignment, so only the forms that helper takes: an assignment in any
#     form PowerShell writes it (`$r=git`, `$a, $b =`, `$x[0] ??=`), plain arguments (no sub-expression, script
#     block, comma or backtick among them).
#   - Failure mode: a scanner error is NOT swallowed into an allow — it falls back to a raw-text
#     search for the protected names (`_RAW_GIT_RE`/`_RAW_CLAUDE_RE`), like checks/write_guard.py.

from __future__ import annotations

import fnmatch
import glob as globlib
import itertools
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional

import actlib

from . import inline_code as _inline_code
from .command_parse import Parse, parse_for
from .common import MAX_NESTING, _SHELL_TOOL_NAMES, _TOOL_PATH_FIELDS, _check_mode, _is_worker, with_nothing_ran
from .git_discard import _resolve_cwd_after_leading_cd, _resolve_target_dir
from .shell_targets import _GIT_WRITES_TEMPLATE_GUARD, _is_dynamic_target, _resolve_path
from .worker_git_write import _parse_git_invocation
from .write_guard import _guard_root

__all__ = [
    "_RAW_GIT_RE", "_RAW_CLAUDE_RE", "_dangerous_reason", "_path_reason", "_config_issue",
    "_invocation_reason", "check_git_metadata_guard", "_RAW_LAUNCH_RE", "_RAW_TASKS_RE", "_launch_reason",
    "_folder_open_reason", "_copy_effective_targets", "_python_program_reason", "_without_freed_programs",
]

_RULE = "R-safe-git-metadata"

_GIT_NAMES = frozenset({".git", "git~1"})
# The project folders below `.github` that are locked whole for workers (Copilot roles and instruction files).
_GITHUB_LOCKED = frozenset({(".github", "agents"), (".github", "instructions")})
# The Windows 8.3 short name of `instructions` (12 characters, so it has one), like `git~1` for `.git`.
_INSTRUCTIONS_SHORT_RE = re.compile(r"instru~\d+")
# The 8.3 short names of the protected folders that have one (`.claude`, `.github`, `instructions`; `agents`, `skills`,
# `commands` and `rules` are short enough to have none) and the name each stands for.
_SHORT_PROTECTED_RE = re.compile(r"(claude|github|instru)~\d+")
_SHORT_TO_LONG = {"claude": ".claude", "github": ".github", "instru": "instructions"}
_CONFIG_NAMES = frozenset({"config", "config.worktree"})

# The text of a separator between two names that the file system reads as one: doubled separators and `./`
# (`.claude//rules`, `.claude/./rules`).
_SEP = r"[\\/]+(?:\.[\\/]+)*"
# A name followed by a dot and no name character (`rules.$x`, `rules./`, `rules.`) is that name: Windows drops the
# trailing dot, and a variable behind the dot can be empty.
_NAME_END = r"(?![\w-]|\.+[\w-])"
# Raw-text fallback for a target that cannot be placed (dynamic, unknown base, scanner failure).
_RAW_GIT_RE = re.compile(rf"\.git(?::[^\\/]*)?{_SEP}(?:hooks|config|modules|worktrees)", re.IGNORECASE)
_RAW_CLAUDE_RE = re.compile(
    rf"(?:\.claude|claude~\d+){_SEP}(?:settings[^\\/]*\.json|agents|skills|commands|rules{_NAME_END})"
    rf"|(?:\.github|github~\d+){_SEP}(?:(?:agents|instructions){_NAME_END}|instru~\d)",
    re.IGNORECASE,
)
_RAW_LAUNCH_RE = re.compile(r"\.vscode[\\/]tasks\.json|\.devcontainer|\.envrc|\.mcp\.json", re.IGNORECASE)
_RAW_TASKS_RE = re.compile(r"\.vscode[\\/]tasks\.json", re.IGNORECASE)
# A glob character in a target: the shell expands it to names the text does not show (`.claude/agents*/`).
_GLOB_CHAR_RE = re.compile(r"[*?\[]")

_LAUNCH_REASON = "a file that starts code when the folder is opened (workers may not change it)"
_TASKS_REASON = "the VS Code tasks file with a shell write (it can start code when the folder is opened)"
_FOLDER_OPEN_REASON = "a VS Code task that runs on folderOpen (starts code when the folder is opened)"
_LAUNCH_HINT = (
    " Files that start code when the folder is opened bypass every other check; the human writes the "
    "file themselves, or sets `git-metadata-guard` to `warn` in docs/ai/config.md for one run."
)
_READ_HINT = (
    " If the call only reads the repository config, `git config --get <key>` (or `--list`) reads a value "
    "and is not refused."
)
_MAX_READ = 2_000_000
_UNICODE_ESC_RE = re.compile(r"\\u([0-9a-fA-F]{4})")

# Sections that appear in the key list: a section renamed INTO one of these may carry such keys.
_RISKY_SECTIONS = frozenset({
    "core", "alias", "include", "includeif", "hook", "pager", "filter", "diff", "merge", "difftool",
    "mergetool", "interactive", "trailer", "browser", "web", "man", "submodule", "credential", "gpg",
    "sequence", "uploadpack", "remote", "init", "protocol",
})

_CORE_KEYS = frozenset({
    "hookspath", "fsmonitor", "sshcommand", "gitproxy", "editor", "pager", "askpass",
    "alternaterefscommand",
})
# section -> variable names (last key part) that name a program; subsection is ignored
_PROGRAM_KEYS = {
    "filter": {"clean", "smudge", "process"},
    "diff": {"textconv", "command", "external"},
    "merge": {"driver"},
    "difftool": {"cmd", "path"},
    "mergetool": {"cmd", "path"},
    "trailer": {"cmd", "command"},
    "browser": {"cmd", "path"},
    "man": {"cmd"},
    "web": {"browser"},
    "interactive": {"difffilter"},
    "submodule": {"update"},
    "credential": {"helper"},
    "gpg": {"program", "defaultkeycommand"},
    "sequence": {"editor"},
    "uploadpack": {"packobjectshook"},
    "remote": {"uploadpack", "receivepack"},
    "init": {"templatedir"},
}

# git config options: value-taking long names, flag-only long names, short flags
_CONFIG_VALUE_LONG = frozenset({"file", "blob", "default", "type", "comment", "value", "url"})
_CONFIG_FLAG_LONG = frozenset({
    "global", "system", "local", "worktree", "get", "get-all", "get-regexp", "get-urlmatch", "list",
    "add", "replace-all", "unset", "unset-all", "rename-section", "remove-section", "edit",
    "fixed-value", "includes", "no-includes", "show-origin", "show-scope", "null", "name-only",
    "bool", "int", "bool-or-int", "path", "expiry-date", "get-color", "get-colorbool", "no-type",
    "literally", "help",
})
_CONFIG_READ_MODES = frozenset({"get", "get-all", "get-regexp", "get-urlmatch", "list", "get-color",
                                "get-colorbool"})
_CONFIG_FREE_MODES = frozenset({"unset", "unset-all", "remove-section"})
_CONFIG_SUBCOMMANDS = frozenset({"get", "set", "unset", "list", "edit", "rename-section", "remove-section"})

_PARAMETERS_ENTRY_RE = re.compile(r"'([^'=]+)'(?:='([^']*)')?|'([^'=]+)=([^']*)'")
# `export A=1 NAME=value`, `NAME=value;` and PowerShell `$env:NAME = value`: environment set ahead of a git call
_ENV_ASSIGN_RE = re.compile(
    r"(?:^|[\s;(])(?:\$env:)?(GIT_CONFIG\w*)\s*=\s*(?:'([^']*)'|\"([^\"]*)\"|([^\s;]+))", re.IGNORECASE,
)
# the key operand of a `git ... config` that is an expression the word scanners do not evaluate
# (PowerShell `('core.hooks'+'Path')`, `$key`, a backtick escape)
_CONFIG_EXPR_KEY_RE = re.compile(r"\bgit(?:\.exe)?\b[^;|\n]*?\bconfig\b\s+(?:-\S+\s+)*[(\$`]", re.IGNORECASE)
_START_PROCESS_RE = re.compile(
    r"\b(?:start-process|saps|start)\s+(?:-FilePath\s+)?['\"]?git(?:\.exe)?['\"]?\s+(.*)", re.IGNORECASE,
)
_ARG_WORD_RE = re.compile(r"'([^']*)'|\"([^\"]*)\"|([^\s,'\"]+)")


def _norm_part(part: str) -> str:
    """One path segment as the file system sees it: no `:stream` suffix, no trailing dots/spaces,
    lower-case."""
    return part.split(":")[0].rstrip(" .").lower()


def _rest_protected(rest: tuple[str, ...]) -> bool:
    """True for the part of a path below a git directory that is protected: `hooks` (the directory and
    anything in it), `config`, `config.worktree`; below `modules/` and `worktrees/` (the git
    directories of submodules and linked worktrees) a `hooks` segment anywhere or a final
    `config`/`config.worktree`."""
    if not rest:
        return False
    if rest[0] == "hooks" or (len(rest) == 1 and rest[0] in _CONFIG_NAMES):
        return True
    if rest[0] in ("modules", "worktrees"):
        return "hooks" in rest[1:] or rest[-1] in _CONFIG_NAMES
    return False


def _is_inner_gitdir(rest: tuple[str, ...], resolved: Path) -> bool:
    """True when `rest` (below a git directory) names the git directory of a submodule or linked
    worktree itself -- `modules/<name>`, `worktrees/<name>`, or a deeper one holding a HEAD file --
    so a copy INTO it (`cp payload/config .git/modules/lib/`) reaches its hooks and config."""
    if not rest or rest[0] not in ("modules", "worktrees"):
        return False
    if len(rest) <= 2:
        return True
    try:
        return (resolved / "HEAD").exists()
    except OSError:
        return False


def _under(path: Path, base: Path) -> Optional[tuple[str, ...]]:
    """The normalized segments of `path` below `base`, or None if it lies elsewhere."""
    try:
        rel = Path(os.path.normcase(str(path))).relative_to(Path(os.path.normcase(str(base))))
    except ValueError:
        return None
    return tuple(_norm_part(part) for part in rel.parts)


def _extra_gitdirs(start: Optional[Path]) -> list[Path]:
    """The real git directories behind a `.git` FILE found at `start` or above it (at most 12
    levels): its `gitdir:` target and that directory's `commondir`. A plain `.git` directory needs
    no entry — the textual `.git` segment rule covers it. Empty when nothing is found or readable."""
    found: list[Path] = []
    if start is None:
        return found
    try:
        current = start.resolve()
        for _ in range(12):
            dot_git = current / ".git"
            if dot_git.is_file():
                text = dot_git.read_text(encoding="utf-8", errors="replace").strip()
                if text.lower().startswith("gitdir:"):
                    target = Path(text[len("gitdir:"):].strip())
                    gitdir = (target if target.is_absolute() else current / target).resolve()
                    found.append(gitdir)
                    common_file = gitdir / "commondir"
                    if common_file.is_file():
                        common = Path(common_file.read_text(encoding="utf-8", errors="replace").strip())
                        found.append((common if common.is_absolute() else gitdir / common).resolve())
                break
            if dot_git.is_dir() or current.parent == current:
                break
            current = current.parent
    except (OSError, ValueError):
        pass
    return found


def _launch_reason(parts: tuple[str, ...], worker: bool, shell: bool) -> Optional[str]:
    """Why a write to the path with these normalized segments is refused as a file that starts code
    when the folder is opened, or None. A worker may not write any of them; a SHELL write (not a
    file tool) to `.vscode/tasks.json` is refused for the orchestrator too."""
    if not parts or not (worker or shell):
        return None
    for index, part in enumerate(parts):
        if part == ".vscode" and index + 1 < len(parts) and parts[index + 1] == "tasks.json":
            return _LAUNCH_REASON if worker else _TASKS_REASON
    if not worker:
        return None
    if parts[-1] == ".vscode" or ".devcontainer" in parts or parts[-1] in (".envrc", ".mcp.json", ".devcontainer.json"):
        return _LAUNCH_REASON
    return None


def _path_reason(
    resolved: Path, gitdirs: list[Path], claude_dirs: list[Path], worker: bool = False, shell: bool = False,
) -> Optional[str]:
    """Why a write to the absolute, resolved `resolved` is refused, or None. `claude_dirs` is empty
    for the orchestrator (the worker-only part); `worker`/`shell` select the launch-file rules."""
    parts = tuple(_norm_part(part) for part in resolved.parts)
    for index, part in enumerate(parts):
        if part in _GIT_NAMES:
            below = parts[index + 1:]
            if _rest_protected(below) or _is_inner_gitdir(below, resolved):
                return "a git hook or the repository config"
            if index == len(parts) - 1:
                return "the `.git` directory or file itself (a copy into it reaches hooks and config)"
    for gitdir in gitdirs:
        rest = _under(resolved, gitdir)
        if rest is not None and (_rest_protected(rest) or rest == () or _is_inner_gitdir(rest, resolved)):
            return "a git hook or the repository config"
    for claude_dir in claude_dirs:
        rest = _under(resolved, claude_dir)
        if rest is not None and (
            rest == ()
            or (len(rest) == 1 and rest[0].startswith("settings") and rest[0].endswith(".json"))
            or rest[0] in ("agents", "skills", "commands", "rules")
            or tuple(p.lower() for p in claude_dir.parts[-2:]) in _GITHUB_LOCKED  # all of it
        ):
            return "the Claude settings, roles, skills or rule files (workers may not change them)"
        if tuple(p.lower() for p in claude_dir.parts[-2:]) == (".github", "instructions"):
            below = _under(resolved, claude_dir.parent)  # the short name of `instructions` (`INSTRU~1`)
            if below and _INSTRUCTIONS_SHORT_RE.fullmatch(below[0]):
                return "the Claude settings, roles, skills or rule files (workers may not change them)"
    if claude_dirs:
        long_parts = [
            _SHORT_TO_LONG[match.group(1)] if (match := _SHORT_PROTECTED_RE.fullmatch(norm)) else part
            for part, norm in zip(resolved.parts, parts)
        ]
        if any(long != part for long, part in zip(long_parts, resolved.parts)):
            return _path_reason(Path(*long_parts), gitdirs, claude_dirs, worker, shell)
    return _launch_reason(parts, worker, shell)


def _dangerous_reason(key: str, value: Optional[str]) -> Optional[str]:
    """Why setting git config `key` (to `value`; None = unknown) is refused, or None. See the
    module header for the list and the reasons."""
    if not key or re.search(r"[$`*?\[()]", key):
        return f"config key {key!r} cannot be determined"
    parts = key.split(".")
    section, variable = parts[0].lower(), parts[-1].lower()
    if len(parts) < 2:
        return None
    if section == "core" and variable in _CORE_KEYS:
        return f"config key {key} runs a program or hook directory"
    if section == "alias" and len(parts) == 2:
        if value is None or value.startswith("!") or re.match(r"[$`]", value):
            return f"config key {key} defines a shell alias"
        return None
    if section in ("include", "includeif") and variable == "path":
        return f"config key {key} includes a file that is not checked here"
    if section in ("hook", "pager"):
        return f"config key {key} runs a program"
    if "ext::" in key.lower():
        return f"config key {key} rewrites URLs to ext::, which runs a command"
    if section == "protocol" and variable == "allow":
        if len(parts) == 3 and parts[1].lower() == "ext":
            return f"config key {key} enables ext:: URLs, which run a command"
        if value is None or value.strip().lower() == "always":
            return f"config key {key} allows a transport unconditionally (ext:: runs a command)"
        return None
    if section == "remote" and variable in ("url", "pushurl"):
        if value is None or value.strip().lower().startswith("ext::"):
            return f"config key {key} points at an ext:: URL, which runs a command"
        return None
    if variable in _PROGRAM_KEYS.get(section, ()):
        return f"config key {key} names a program git runs"
    return None


def _expand_long(name: str) -> str:
    """A long `git config` option name with git's unique-prefix abbreviation resolved; an exact
    name wins, an ambiguous or unknown one stays as typed."""
    known = _CONFIG_VALUE_LONG | _CONFIG_FLAG_LONG
    if name in known:
        return name
    matches = [option for option in known if option.startswith(name)]
    return matches[0] if len(matches) == 1 else name


def _config_issue(
    sub_args: list[str], base: Optional[Path], env: Optional[dict[str, str]] = None,
) -> Optional[str]:
    """Why a `git config ...` call (`sub_args`: the words after `config`) is refused, or None.
    `base` is the directory the call runs in (None = unknown), used only for `--file`."""
    modes: set[str] = set()
    scope = "local"
    file_value: Optional[str] = None
    operands: list[str] = []
    index = 0
    only_operands = False
    while index < len(sub_args):
        arg = sub_args[index]
        index += 1
        if only_operands or not arg.startswith("-") or arg == "-":
            operands.append(arg)
            continue
        if arg == "--":
            only_operands = True
            continue
        if arg.startswith("--"):
            name, has_eq, value = arg[2:].partition("=")
            name = _expand_long(name)
            if name in _CONFIG_VALUE_LONG:
                if not has_eq and index < len(sub_args):
                    value = sub_args[index]
                    index += 1
                if name == "file":
                    scope, file_value = "file", value
                continue
            if name in ("global", "system"):
                scope = name
            elif name in ("local", "worktree"):
                scope = "local"
            elif name == "edit" or name in _CONFIG_READ_MODES or name in _CONFIG_FREE_MODES or name in (
                "add", "replace-all", "rename-section",
            ):
                modes.add(name)
            continue
        position = 1
        while position < len(arg):
            letter = arg[position]
            position += 1
            if letter in "ft":
                value = arg[position:]
                if not value and index < len(sub_args):
                    value = sub_args[index]
                    index += 1
                if letter == "f":
                    scope, file_value = "file", value
                break
            if letter == "l":
                modes.add("list")
            elif letter == "e":
                modes.add("edit")

    if operands and operands[0] in _CONFIG_SUBCOMMANDS:
        sub = operands.pop(0)
        if sub == "set":
            modes.add("set")
        elif sub in ("get", "list"):
            modes.add(sub)
        elif sub == "unset":
            modes.add("unset")
        else:
            modes.add(sub)

    env = env or {}
    if scope in ("global", "system") and env.get("GIT_CONFIG_" + scope.upper()):
        scope, file_value = "file", env["GIT_CONFIG_" + scope.upper()]  # the scope points at that file
    elif scope == "local" and env.get("GIT_CONFIG"):
        scope, file_value = "file", env["GIT_CONFIG"]
    if scope in ("global", "system"):
        return None
    if scope == "file" and file_value and not _is_dynamic_target(file_value):
        resolved = _resolve_path(file_value, str(base) if base is not None else None)
        if resolved is not None and _path_reason(resolved, _extra_gitdirs(base), []) is None:
            return None  # a config file elsewhere; anything else falls through to the local rules
    if modes & (_CONFIG_READ_MODES | _CONFIG_FREE_MODES):
        return None
    if "edit" in modes:
        return "`git config --edit` opens the repository config for free editing"
    if "rename-section" in modes:
        new_name = operands[1] if len(operands) > 1 else ""
        if re.search(r"[$`]", new_name) or new_name.split(".")[0].lower() in _RISKY_SECTIONS:
            return f"renaming a config section to {new_name!r} can bring in a key that runs code"
        return None
    if not operands:
        return None
    if len(operands) == 1 and not (modes & {"add", "replace-all", "set"}):
        return None  # `git config <key>` reads
    value = operands[1] if len(operands) > 1 else None
    return _dangerous_reason(operands[0], value)


def _override_keys(global_args: list[str]) -> list[tuple[str, Optional[str]]]:
    """(key, value) for every `-c key=value` / `-ckey=value` / `--config-env=key=VAR` among git's
    global options; the value of a `--config-env` pair is unknown (None), a `-c key` without `=`
    is the empty string."""
    found: list[tuple[str, Optional[str]]] = []
    index = 0
    while index < len(global_args):
        arg = global_args[index]
        index += 1
        candidate: Optional[str] = None
        from_env = False
        if arg == "-c" and index < len(global_args):
            candidate = global_args[index]
            index += 1
        elif arg == "--config-env" and index < len(global_args):
            candidate, from_env = global_args[index], True
            index += 1
        elif arg.startswith("--config-env="):
            candidate, from_env = arg[len("--config-env="):], True
        elif arg.startswith("-c") and not arg.startswith("--") and len(arg) > 2:
            candidate = arg[2:]
        if candidate is None:
            continue
        key, _, value = candidate.partition("=")
        found.append((key, None if from_env else value))
    return found


def _env_words(prefix: list[str], command: str) -> dict[str, str]:
    """NAME -> value of every environment assignment ahead of a git call: the words in front of it
    (also behind `env`) and `export NAME=...` / `$env:NAME = ...` anywhere in the command."""
    found: dict[str, str] = {}
    for word in prefix:
        name, sep, value = word.partition("=")
        if sep:
            found[name.upper()] = value
    for match in _ENV_ASSIGN_RE.finditer(command):
        found[match.group(1).upper()] = next(group for group in match.groups()[1:] if group is not None)
    return found


def _prefix_reason(env: dict[str, str]) -> Optional[str]:
    """Environment assignments in front of a git call that set config the way `-c` does."""
    for name, value in env.items():
        if re.fullmatch(r"GIT_CONFIG_KEY_\d+", name):
            reason = _dangerous_reason(value, None)
            if reason:
                return reason
        elif name == "GIT_CONFIG_PARAMETERS":
            for entry in _PARAMETERS_ENTRY_RE.finditer(value):
                reason = _dangerous_reason(entry.group(1) or entry.group(3), entry.group(2) or entry.group(4))
                if reason:
                    return reason
    return None


def _start_process_git_args(command: str) -> list[list[str]]:
    """The argument lists of `Start-Process git -ArgumentList 'a','b'` calls, read from the text
    (the word scanners do not open Start-Process). Best effort: quotes and commas separate words."""
    found = []
    for match in _START_PROCESS_RE.finditer(command):
        tail = re.sub(r"-ArgumentList\b", " ", match.group(1), flags=re.IGNORECASE)
        tail = re.split(r"[;|\n]", tail, maxsplit=1)[0]
        words = [next(g for g in m.groups() if g is not None) for m in _ARG_WORD_RE.finditer(tail)]
        found.append([w for w in words if w])
    return found


def _assigned_git_invocations(
    command: str, parse: Optional[Parse] = None,
) -> list[tuple[list[str], list[str]]]:
    """The git calls of a PowerShell `command` that sit behind a variable assignment (`$null = git
    config core.hooksPath x`, `$x = git -c core.fsmonitor=y status`), as (prefix, argv) like
    `Parse.git_invocations_with_prefix`. For a PowerShell call that method now reads the calls with
    PowerShell's own reader and finds these too (the assignment is a command position there); this path stays,
    and a call found twice does no harm. The assignment is cut off by the helper the write scanner
    uses (powershell_targets._strip_program_assignment), so both read the same forms. `parse` is the
    dispatcher's reading of `command`; without it the command is read here. The PowerShell word lists
    are read only when this is asked, i.e. for a PowerShell call, and a reader error propagates to the
    caller's fallback."""
    if parse is None:
        parse = Parse("PowerShell", command)
    return parse.assigned_git_invocations()


def _without_stored_heredoc_body(
    command: str, parse: Optional[Parse],
) -> tuple[str, Optional[Parse]]:
    """`command` and its reading for the git-call readers of a Bash call: when the body of a quoted
    heredoc is text that only a reader stores (`_cut_text_reader_heredoc`: `cat > notes.md <<'EOF'`,
    `[mkdir -p ... &&] cat > note.md`, `tee`, `git commit -F -`) AND nothing but blanks follows the end
    word, the text without that body and the reading of that text (`parse.for_text`, or None when no
    reading was given); otherwise both as they are. Only the body between the opener line and the end
    word goes. A call with more text after the end word (a second command, a second heredoc) keeps its
    whole text here, even where the copy reading leaves the body out."""
    shortened, ends_there = _cut_text_reader_heredoc(command)
    if not ends_there or shortened == command:
        return command, parse
    return shortened, (parse.for_text(shortened) if parse is not None else None)


def _invocation_reason(
    command: str, base_cwd: Optional[str], powershell: bool = False, parse: Optional[Parse] = None,
) -> Optional[str]:
    """Why a git call in the shell `command` is refused (key that runs code, template directory),
    or None. With `powershell`, a git call behind a variable assignment is read as well. `parse` is the
    dispatcher's reading of `command`; without it the command is read here. For a Bash call the body of
    a quoted heredoc that only a text reader stores is left out of every reading below
    (`_without_stored_heredoc_body`), but only when nothing but blanks follows its end word: it is text in
    a file, never run, so a `git config --get $KEY` line in it is no key that cannot be determined. The
    opener line is read as before; a call with anything after the end word is read whole, as before."""
    if not powershell:
        command, parse = _without_stored_heredoc_body(command, parse)
    if _CONFIG_EXPR_KEY_RE.search(command):
        return "contains a git config key that cannot be determined (an expression)"
    if parse is None:
        parse = Parse("PowerShell" if powershell else "Bash", command)
    effective_cwd, determinable = _resolve_cwd_after_leading_cd(command, base_cwd, parse)
    invocations = parse.git_invocations_with_prefix() + [
        ([], args) for args in _start_process_git_args(command)
    ]
    if powershell:
        invocations += _assigned_git_invocations(command, parse)
    for prefix, args in invocations:
        env = _env_words(prefix, command)
        reason = _prefix_reason(env)
        if reason:
            return reason
        subcommand, sub_args, dash_c_dirs, has_dir_override, _ = _parse_git_invocation(args)
        if subcommand is None:
            continue
        global_args = args[: len(args) - len(sub_args) - 1]
        for key, value in _override_keys(global_args):
            reason = _dangerous_reason(key, value)
            if reason:
                return reason
        if subcommand in ("init", "clone"):
            for arg in sub_args:
                name, _, value = arg.partition("=")
                if name.startswith("--te") and "--template".startswith(name) and (value or "=" not in arg):
                    return "a git template directory copies its hooks into .git/hooks"
        elif subcommand == "config":
            base: Optional[Path] = None
            if determinable:
                base = _resolve_target_dir(prefix, dash_c_dirs, has_dir_override, effective_cwd)
            reason = _config_issue(sub_args, base, env)
            if reason:
                return reason
    return None


def _claude_dirs(root: Optional[Path]) -> list[Path]:
    dirs = []
    if root is not None:
        dirs.append(root / ".claude")
        dirs.append(root / ".github" / "agents")  # Copilot role files: same lock, project only
        dirs.append(root / ".github" / "instructions")  # Copilot instruction files: the same
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    if config_dir:
        dirs.append(Path(config_dir))
    try:
        dirs.append(Path.home() / ".claude")
    except (RuntimeError, OSError, KeyError):
        expanded = os.path.expanduser("~")
        if expanded != "~":
            dirs.append(Path(expanded) / ".claude")
    return dirs


_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
# The tail of a Windows 8.3 short name (`VSCODE~1`, `CLAUDE~1`): such a name may resolve to a protected one.
_SHORT_NAME_RE = re.compile(r"~\d")


def _entry_kind(path: Path) -> str:
    """What sits at `path`: "missing", "link" (a symbolic link or, on Windows, any reparse point -- a
    junction, a mount point) or "plain"; a path that cannot be examined counts as a link, since a
    write through it may land elsewhere."""
    try:
        if not os.path.lexists(path):
            return "missing"
        if os.path.islink(path) or (
            sys.platform == "win32" and os.lstat(path).st_file_attributes & _FILE_ATTRIBUTE_REPARSE_POINT
        ):
            return "link"
    except (OSError, ValueError):
        return "link"
    return "plain"


def _resolve_below_parent(raw: str, base: str, parents: dict) -> Optional[Path]:
    """`_resolve_path(raw, base)` for one of many files of a copy: the directory part is resolved once
    (kept in `parents`) and the name is put below it, which costs a few file system calls less per
    file. A name that exists as a link (`_entry_kind`) is resolved in full, since a write through it
    lands elsewhere."""
    cut = max(raw.rfind("/"), raw.rfind("\\"))
    name = raw[cut + 1:]
    if cut <= 0 or not name or name in (".", ".."):
        return _resolve_path(raw, base)
    parent_text = raw[:cut]
    if parent_text not in parents:
        parents[parent_text] = _resolve_path(parent_text, base)
    parent = parents[parent_text]
    if parent is None:
        return _resolve_path(raw, base)
    landing = parent / name
    if _entry_kind(landing) == "link":
        return _resolve_path(raw, base)
    return landing


def _raw_reason(text: str, worker: bool, shell: bool) -> Optional[str]:
    """Why `text`, a target that cannot be placed or the part of a command that builds one, is refused by
    what it spells (the raw-text fallback), or None."""
    if _RAW_GIT_RE.search(text):
        return "a git hook or the repository config"
    if worker and _RAW_CLAUDE_RE.search(text):
        return "the Claude settings, roles, skills or rule files (workers may not change them)"
    if worker and _RAW_LAUNCH_RE.search(text):
        return _LAUNCH_REASON
    if shell and _RAW_TASKS_RE.search(text):
        return _TASKS_REASON
    return None


_WORD_END_RE = re.compile(r"[^\s;|&<>)]*")


def _substitution_words(command: str, deadline: float) -> list[tuple[str, bool]]:
    """The words of `command` that hold a `$(...)`, each with whether a redirection operator stands right before
    it: from the start of the word to the end of the word that follows the closing parenthesis
    (`$(echo .github/agents)/a.md`). The shell scanner cuts a write target at its `$(` and leaves only `$`, so
    what the substitution spells is read from the command text. A parenthesis inside a quote is counted like
    any other: the span may end early or late, and the word read stays a text search, never a path. Past
    `deadline` (a monotonic instant) it gives up with `_CopySourceTooLarge`."""
    words: list[tuple[str, bool]] = []
    index = command.find("$(")
    while index != -1:
        if time.monotonic() > deadline:
            raise _CopySourceTooLarge(command[:80])
        start = index
        while start > 0 and not command[start - 1].isspace() and command[start - 1] not in ";|&<>":
            start -= 1
        depth = 0
        end = len(command)
        for position in range(index + 1, len(command)):
            char = command[position]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    end = position + 1
                    break
        end = _WORD_END_RE.match(command, end).end() if end < len(command) else end
        words.append((command[start:end], command[:start].rstrip().endswith(">")))
        index = command.find("$(", index + 2)
    return words


def _substitution_reason(raw: str, words: list[tuple[str, bool]], worker: bool) -> Optional[str]:
    """Why the write target `raw` that the scanner cut at a `$(` (it ends in `$`) is refused by what its
    substitution spells, or None. Only the words that start like the target are read (`raw` without its `$`, then
    `$(`), and of those only the ones behind a redirection operator when there are such; with no word that
    starts like it every word is read."""
    head = raw[:-1] + "$("
    matching = [(word, redirected) for word, redirected in words if word.lstrip("\"'").startswith(head)]
    pool = matching or words
    redirected_only = [word for word, redirected in pool if redirected]
    for word in redirected_only or [word for word, _redirected in pool]:
        reason = _raw_reason(word, worker, shell=True)
        if reason:
            return reason
    return None


# The names a glob segment of a write target can stand for that mean something below a protected folder; the
# shell expands the glob to what exists, the text does not say.
_GLOB_NAMES = (
    ".git", "git~1", "hooks", "config", "config.worktree", "modules", "worktrees", ".claude", "agents", "skills",
    "commands", "rules", "instructions", "instru~1", "settings.json", "settings.local.json", ".github", ".vscode",
    "tasks.json", ".devcontainer", ".envrc", ".mcp.json", "claude~1", "github~1",
)
# Of those, the names only a worker's protected places hold; for everyone else they cannot make a path refused
# (the git names, `hooks`/`config`..., `.vscode` and `tasks.json` are the rest), so they are not tried.
_GLOB_WORKER_ONLY = frozenset({
    ".claude", "claude~1", "agents", "skills", "commands", "rules", "instructions", "instru~1", "settings.json",
    "settings.local.json", ".github", "github~1", ".devcontainer", ".envrc", ".mcp.json",
})
# The paths kept after each glob segment: every name for each of two segments, so a protected folder and the name
# below it (`.claude/*/*`) are never cut, however many names the list holds. Three or more glob segments in a row
# can exceed it; then the target is refused (`_GLOB_CUT_REASON`), never judged on what is left. Cost: at most this
# many path judgments for one target (a few milliseconds), and the time budget is read between them.
_GLOB_COMBINATIONS = len(_GLOB_NAMES) ** 2
# The names in the list that open a protected place: a path with none of them in it, below a folder that is no
# protected place itself, can only be made protected by a glob segment that can stand for one of them.
_GLOB_CONTAINERS = frozenset({
    ".git", "git~1", ".claude", "claude~1", ".github", "github~1", ".vscode", ".devcontainer", ".envrc", ".mcp.json",
})
_GLOB_CUT_REASON = (
    "a glob target with more possible expansions than can be checked ({raw}), so it cannot be told whether it "
    "reaches a protected path (spell the folders out)"
)
_GLOB_LATE_REASON = (
    "a glob target that could not be checked within the time budget ({raw}), so it cannot be told whether it "
    "reaches a protected path (spell the folders out)"
)


def _glob_name_matches(name: str, pattern: str) -> bool:
    """True when the glob segment `pattern` can expand to `name`. A name that starts with a dot is matched only by
    a pattern that starts with one, as in the shell; a short name (`git~1`, `instru~1`) only by a pattern that spells
    its `~`; the case is ignored (a folder is the same on Windows)."""
    if (name.startswith(".") and not pattern.startswith(".")) or ("~" in name and "~" not in pattern):
        return False
    return fnmatch.fnmatchcase(name.lower(), pattern.lower())


def _glob_reason(
    raw: str, base: str, gitdirs: list[Path], claude_dirs: list[Path], worker: bool, shell: bool,
    deadline: Optional[float] = None,
) -> Optional[str]:
    """Why a write to the glob target `raw` is refused: the folder before its first glob segment is resolved
    against `base` like any target; each glob segment is replaced by the protected names it matches (_GLOB_NAMES)
    and every path made that way is judged as a resolved path (_path_reason), so only the protected folders of
    this project count, never a folder of the same name elsewhere. At most `_GLOB_COMBINATIONS` paths are kept
    after a segment (`itertools.islice` stops the product there); when some were cut and none of the rest is
    refused, the target is refused for that. Past `deadline` (a monotonic instant) it is refused as well: a cut-off
    or a time-out is never a pass."""
    parts = re.split(r"[\\/]+", raw)
    first = next((number for number, part in enumerate(parts) if _GLOB_CHAR_RE.search(part)), None)
    if first is None:
        return None
    lead = raw[: len(raw) - len(raw.lstrip("\\/"))]
    prefix_parts = [part for part in parts[:first] if part]
    prefix = lead + "/".join(prefix_parts) if prefix_parts or lead else "."
    folder = _resolve_path(prefix, base)
    if folder is None:
        return None
    shown = " ".join(raw.split())[:80]
    known = [name for name in _GLOB_NAMES if worker or name not in _GLOB_WORKER_ONLY]
    rest = [part for part in parts[first:] if part]
    if not (
        any(_norm_part(part) in _GLOB_CONTAINERS for part in folder.parts)
        or any(_under(folder, place) is not None for place in (*gitdirs, *(claude_dirs if worker else [])))
        or any(  # a protected place below the folder whose own path names no container: a glob can lead to it
            below is not None and not any(part in _GLOB_CONTAINERS for part in below)
            for below in (_under(place, folder) for place in (*gitdirs, *(claude_dirs if worker else [])))
        )
        or any(
            any(_glob_name_matches(name, part) for name in known if name in _GLOB_CONTAINERS)
            if _GLOB_CHAR_RE.search(part) else _norm_part(part) in _GLOB_CONTAINERS
            for part in rest
        )
    ):
        return None  # no segment can stand for a protected folder: nothing to expand, nothing to cut
    candidates = [folder]
    cut = False
    for part in rest:
        if deadline is not None and time.monotonic() > deadline:
            return _GLOB_LATE_REASON.format(raw=shown)
        if _GLOB_CHAR_RE.search(part):
            # a segment that matches no name stays as written: a pattern is judged as a path, never dropped
            names = [name for name in known if _glob_name_matches(name, part)] or [part]
        else:
            names = [part]
        made = list(itertools.islice(
            (candidate / name for candidate in candidates for name in names), _GLOB_COMBINATIONS + 1,
        ))
        if len(made) > _GLOB_COMBINATIONS:
            cut = True
            del made[_GLOB_COMBINATIONS:]
        candidates = made
        if not candidates:
            return None
    for candidate in candidates:
        if deadline is not None and time.monotonic() > deadline:
            return _GLOB_LATE_REASON.format(raw=shown)
        reason = _path_reason(candidate, gitdirs, claude_dirs if worker else [], worker, shell)
        if reason:
            return reason
    return _GLOB_CUT_REASON.format(raw=shown) if cut else None


def _target_reason(
    raw: str, base: Optional[str], gitdirs: list[Path], claude_dirs: list[Path], worker: bool,
    literal: bool = False, shell: bool = False, parents: Optional[dict] = None, deadline: Optional[float] = None,
) -> Optional[str]:
    """Why a write to the (possibly relative or dynamic) target `raw` is refused, or None. A file
    tool's path is `literal`: `$` and `~` in it are ordinary characters, not shell syntax. With
    `parents` (a dict kept for one call) the directory part of `raw` is resolved once for all the
    files of a copy (`_resolve_below_parent`). A target with a glob character is read as well by the
    protected names its glob segments can stand for (`_glob_reason`, which stops at `deadline`); when none is
    protected the path is resolved as before."""
    if base is None or (not literal and _is_dynamic_target(raw)):
        return _raw_reason(raw, worker, shell)
    if not literal and _GLOB_CHAR_RE.search(raw):
        glob_reason = _glob_reason(raw, base, gitdirs, claude_dirs, worker, shell, deadline)
        if glob_reason:
            return glob_reason
    resolved = _resolve_below_parent(raw, base, parents) if parents is not None else _resolve_path(raw, base)
    if resolved is None:
        return "a target that cannot be placed" if (
            _RAW_GIT_RE.search(raw) or (worker and (_RAW_CLAUDE_RE.search(raw) or _RAW_LAUNCH_RE.search(raw)))
            or (shell and _RAW_TASKS_RE.search(raw))
        ) else None
    return _path_reason(resolved, gitdirs, claude_dirs if worker else [], worker, shell)


def _is_folder_open_file(path_text: str) -> bool:
    """True for a file whose content can define a task that runs when the folder is opened."""
    parts = [_norm_part(part) for part in re.split(r"[\\/]+", path_text) if part]
    if not parts:
        return False
    return parts[-1].endswith(".code-workspace") or (
        len(parts) >= 2 and parts[-2] == ".vscode" and parts[-1] == "tasks.json"
    )


def _decoded_lower(text: str) -> str:
    return _UNICODE_ESC_RE.sub(lambda match: chr(int(match.group(1), 16)), text).lower()


def _read_before(resolved: Optional[Path]) -> Optional[str]:
    """The text of the file on disk: "" if it does not exist, None if it exists but cannot be read
    (or is too large) and so cannot be rebuilt."""
    if resolved is None:
        return None
    try:
        if not resolved.exists():
            return ""
        if resolved.is_file() and resolved.stat().st_size <= _MAX_READ:
            return resolved.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    return None


def _folder_open_reason(tool_name: str, tool_input: dict, base_cwd: str) -> Optional[str]:
    """Why a Write/Edit/MultiEdit of a VS Code tasks file or workspace file is refused for the
    orchestrator: the text the call produces (the file on disk with the edits applied one after the
    other, `replace_all` honoured; for a Write the new content) holds `runOn` and more `folderOpen`
    than the file held before -- so a call that spreads the word over several edits is seen, and an
    unrelated edit of a file that already has such a task stays free. Conservative where the result
    cannot be rebuilt: an `old_string` that is not found has its `new_string` appended (the tool would
    refuse the edit anyway); a file that exists but cannot be read counts as holding `runOn`, so any
    new text with `folderOpen` is refused."""
    if tool_name not in ("Write", "Edit", "MultiEdit"):
        return None
    raw = tool_input.get("file_path")
    if not isinstance(raw, str) or not _is_folder_open_file(raw):
        return None
    before = _read_before(_resolve_path(raw, base_cwd))
    if tool_name == "Write":
        content = tool_input.get("content")
        if not isinstance(content, str):
            return None
        text, edits = content, []
    else:
        if tool_name == "Edit":
            items = [tool_input]
        else:
            raw_edits = tool_input.get("edits")
            items = [item for item in raw_edits if isinstance(item, dict)] if isinstance(raw_edits, list) else []
        edits = [
            (item.get("old_string"), item.get("new_string"), item.get("replace_all") is True)
            for item in items if isinstance(item.get("new_string"), str)
        ]
        text = before or ""
        for old, new, replace_all in edits:
            if isinstance(old, str) and old and old in text:
                text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
            else:
                text = text + "\n" + new
    if before is None:  # unreadable: assume `runOn` is there, judge the new text alone
        pieces = [new for _, new, _ in edits] or [text]
        return _FOLDER_OPEN_REASON if any("folderopen" in _decoded_lower(piece) for piece in pieces) else None
    after, was = _decoded_lower(text), _decoded_lower(before)
    if "runon" in after and after.count("folderopen") > was.count("folderopen"):
        return _FOLDER_OPEN_REASON
    return None


_COPY_WORDS = frozenset({"cp", "mv", "copy-item", "move-item", "cpi", "mi", "copy", "move"})
_POWERSHELL_VALUE_PARAMS = frozenset({
    "-path", "-literalpath", "-destination", "-filter", "-include", "-exclude", "-credential",
})
_SEGMENT_SPLIT_RE = re.compile(r"&&|\|\||[;|\n]")   # coarse split of a line the reader cannot tokenize


_REDIRECT_WORD_RE = re.compile(r"^(?:\d*|&|\*)(?:>>?|>&|<)(.*)$")


def _drop_redirections(words: list[str]) -> list[str]:
    """The words without shell redirections (`2>/dev/null`, `2> /dev/null`, `>&2`, `&> f`, `< f`): a
    redirection is not an operand of the command, so it must not become the copy destination. The reader
    leaves them out of a line it tokenizes; this covers a piece it cannot (the coarse split). The
    redirection's own file is a write target the other scanners already judge."""
    kept: list[str] = []
    skip_next = False
    for word in words:
        if skip_next:
            skip_next = False
            continue
        match = _REDIRECT_WORD_RE.match(word)
        if match is None:
            kept.append(word)
        elif not match.group(1):
            skip_next = True
    return kept


def _copy_operands(words: list[str], powershell: bool) -> Optional[tuple[list[str], list[str]]]:
    """(sources, destinations) of a `cp`/`mv`/`Copy-Item`/`Move-Item` command given as its words (one
    simple command), or None if it is none of these. Best effort on the words: options are skipped,
    `-t DIR` / `--target-directory DIR` and PowerShell `-Path` / `-Destination` are read."""
    words = _drop_redirections([word.strip("'\"") if powershell else word for word in words])
    index = 0
    while index < len(words) and (
        "=" in words[index].split("/")[0] or words[index].lower() in ("sudo", "command", "env", "builtin")
    ):
        index += 1
    if index >= len(words):
        return None
    name = re.split(r"[\\/]", words[index])[-1].lower()
    if name.endswith(".exe"):
        name = name[:-4]
    if name not in _COPY_WORDS:
        return None
    positional: list[str] = []
    sources: list[str] = []
    destinations: list[str] = []
    args = words[index + 1:]
    position = 0
    while position < len(args):
        arg = args[position]
        position += 1
        lowered = arg.lower()
        if powershell and lowered in _POWERSHELL_VALUE_PARAMS and position < len(args):
            value = args[position]
            position += 1
            (destinations if lowered == "-destination" else sources if lowered in ("-path", "-literalpath")
             else []).append(value)
        elif arg in ("-t", "--target-directory") and position < len(args):
            destinations.append(args[position])
            position += 1
        elif arg.startswith("--target-directory="):
            destinations.append(arg.split("=", 1)[1])
        elif arg.startswith("-") and len(arg) > 1:
            continue
        else:
            positional.append(arg)
    if destinations:
        sources += positional
    elif len(positional) >= 2 and not sources:
        sources, destinations = positional[:-1], positional[-1:]
    elif len(positional) >= 1 and sources:
        destinations = positional[:1]
    if not sources or not destinations:
        return None
    flat = [part for source in sources for part in (source.split(",") if powershell else [source])]
    return flat, destinations


_GLOB_CHARS_RE = re.compile(r"[*?\[]")


class _CopySourceTooLarge(Exception):
    """The time for reading a copy source ran out: it is not known what the copy would write."""


# Seconds this check may spend reading copy sources, and the hook-wide cap: dispatch.py's own start
# (payload["_act_hook_started"]) plus this many seconds at the latest, because the harness ends a
# PreToolUse hook after about 10 s and lets the command through then -- the refusal must come first.
_COPY_TIME_BUDGET = 4.0
_HOOK_BUDGET = 8.0


def _copy_deadline(payload: dict) -> float:
    """The monotonic instant by which the copy sources of a command must have been read: now plus
    `_COPY_TIME_BUDGET`, at the latest dispatch.py's own start plus `_HOOK_BUDGET` (a call without
    `_act_hook_started`, from a probe, has the full budget). Unlike the deadline the secret scan hands
    out, which only ends an incomplete scan, running past this one REFUSES the call
    (`_CopySourceTooLarge`): a copy whose landing places are not known is not let through."""
    deadline = time.monotonic() + _COPY_TIME_BUDGET
    started = payload.get("_act_hook_started")
    if isinstance(started, (int, float)) and not isinstance(started, bool):
        deadline = min(deadline, float(started) + _HOOK_BUDGET)
    return deadline


class _LandingFilter:
    """Which files of a copy into `dest` (resolved; itself no protected place, see `_landing_filter`)
    are mapped to their landing place at all: those that can land on a path `_path_reason` refuses.
    Derived from what that function and the raw-text fallback of `_target_reason` look at, so that it
    keeps a superset: a `.git` segment (`_GIT_NAMES`), a file that starts code when the folder is
    opened (`_launch_reason`), the raw spellings `_RAW_GIT_RE`/`_RAW_CLAUDE_RE`/`_RAW_LAUNCH_RE`,
    anything landing inside a git or Claude directory that lies below the destination (`prefixes`,
    from `_under`), and anything whose landing path passes through a link that already exists below
    the destination (a junction `x` -> `.git/hooks` makes `x/pre-commit` a hook): every directory on
    the way and the file itself are examined once (`kinds`). A name with a Windows short-name tail
    (`~1`, `_SHORT_NAME_RE`) is always kept: the names here are judged as written, while the full
    mapping resolves the landing path, and a short name can resolve to `.vscode` or `.claude`. Every
    other file is dropped unread, which
    keeps the mapping of a large tree fast. Each file is judged in both places it can land,
    `<dest>/<rel>` and `<dest>/<top>/<rel>`."""

    def __init__(self, dest: Path, special_dirs: list[Path]) -> None:
        self.dest = dest
        self.prefixes: list[tuple[str, ...]] = [
            below for below in (_under(place, dest) for place in special_dirs) if below
        ]
        self.kinds: dict[tuple[str, ...], str] = {}
        self.dest_exists = _entry_kind(dest) != "missing"

    def keep(self, top: str, inside: tuple[str, ...], name: str) -> bool:
        rel = (*inside, name)
        if any(_SHORT_NAME_RE.search(part) for part in (top, *rel)):
            return True
        for parts in ((top, *rel), rel) if top else (rel,):
            normalized = tuple(_norm_part(part) for part in parts)
            if any(part in _GIT_NAMES for part in normalized) or _launch_reason(normalized, True, True):
                return True
            text = "/".join(parts)
            if _RAW_GIT_RE.search(text) or _RAW_CLAUDE_RE.search(text) or _RAW_LAUNCH_RE.search(text):
                return True
            if any(normalized[:len(prefix)] == prefix for prefix in self.prefixes):
                return True
            if self.dest_exists and self._through_link(parts):
                return True
        return False

    def _through_link(self, parts: tuple[str, ...]) -> bool:
        """True when a prefix of `parts` exists below the destination as a link; the first prefix that
        is missing ends the search (nothing below it exists yet)."""
        for depth in range(1, len(parts) + 1):
            prefix = parts[:depth]
            kind = self.kinds.get(prefix)
            if kind is None:
                kind = _entry_kind(self.dest.joinpath(*prefix))
                self.kinds[prefix] = kind
            if kind != "plain":
                return kind == "link"
        return False


def _landing_filter(destination: str, base: Optional[str], special_dirs: list[Path]) -> Optional[_LandingFilter]:
    """The filter for the files copied into `destination`, or None when every file must be mapped:
    the destination cannot be placed (no known working directory, a variable, a resolution failure)
    or is itself a protected place or inside one -- a `.git` segment, a folder that starts code
    (`_launch_reason`), a git or Claude directory (`_under`) -- so that anything landing there may be
    refused whatever its name. Judged on the resolved path: a destination that is a link into
    `.git/hooks` is such a place."""
    if base is None or re.search(r"[$`]", destination):
        return None
    resolved = _resolve_path(destination, base)
    if resolved is None:
        return None
    parts = tuple(_norm_part(part) for part in resolved.parts)
    if any(part in _GIT_NAMES for part in parts) or _launch_reason(parts, True, True):
        return None
    if any(_under(resolved, place) is not None for place in special_dirs):
        return None
    return _LandingFilter(resolved, special_dirs)


def _is_link_entry(entry: "os.DirEntry[str]") -> bool:
    """True for a directory entry that is a link: a symbolic link or, on Windows, any reparse point
    (a junction, a mount point). A case that cannot be told counts as a link."""
    try:
        if entry.is_symlink():
            return True
        if sys.platform == "win32":
            return bool(entry.stat(follow_symlinks=False).st_file_attributes & _FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True
    return False


def _dir_key(path: str) -> Optional[object]:
    """What identifies a directory however it is reached (through a link or not): device and file
    number, or the fully resolved path where the file system reports no file number. None when it
    cannot be read."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    if info.st_ino:
        return (info.st_dev, info.st_ino)
    return os.path.realpath(path)


def _walk_files(top: Path, deadline: Optional[float]) -> list[tuple[tuple[str, ...], str]]:
    """Every entry below `top` that is not a plain directory, as (directory parts relative to `top`,
    name), sorted by directory. A link to a directory (see `_is_link_entry`) is listed under its own
    name -- a copy that keeps links lands the link itself -- and is entered as well, since a recursive
    copy that follows links (`cp -r` in Git Bash, `Copy-Item -Recurse`) lands its content as a real
    folder. A directory already walked (the same one reached again through a link, or a link back up)
    is not entered twice. Past `deadline` (a monotonic instant) the walk gives up with
    `_CopySourceTooLarge`, which the caller turns into a refusal."""
    found: list[tuple[tuple[str, ...], str]] = []
    pending: list[tuple[Path, tuple[str, ...]]] = [(top, ())]
    walked = {_dir_key(str(top))}
    seen = 0
    while pending:
        current, inside = pending.pop()
        try:
            with os.scandir(current) as entries:
                listing = sorted(entries, key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in reversed(listing):
            seen += 1
            if deadline is not None and seen % 256 == 0 and time.monotonic() > deadline:
                raise _CopySourceTooLarge(str(top))
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            is_link = _is_link_entry(entry)
            if is_link or not is_dir:
                found.append((inside, entry.name))
            if is_dir or (is_link and os.path.isdir(entry.path)):
                key = _dir_key(entry.path)
                if key is not None and key not in walked:
                    walked.add(key)
                    pending.append((Path(entry.path), (*inside, entry.name)))
    return found


def _copy_source_files(
    source: str, base: Optional[str], keep: Optional[_LandingFilter] = None, deadline: Optional[float] = None,
) -> Optional[list[tuple[str, str]]]:
    """The files a copy source stands for on disk, as (directory name, path relative to that
    directory) pairs: a directory gives its files, a glob its matches; a link to a directory is
    listed under its own name and walked as well (see `_walk_files`). With `keep` (a `_LandingFilter`) only the files it keeps are
    listed: the tree is walked whole, however large, but only those files are mapped to their landing
    place. The walk stops at `deadline` (a monotonic instant) with `_CopySourceTooLarge`. None if
    nothing can be read (no known working directory, a variable in the source): the caller then has
    only the source's own name."""
    if base is None or re.search(r"[$`]", source):
        return None
    expanded = os.path.expanduser(source) if source.startswith("~") else source
    pattern = expanded if os.path.isabs(expanded) else str(Path(base) / expanded)
    candidates: list[Path]
    if _GLOB_CHARS_RE.search(expanded):
        try:
            candidates = [Path(hit) for hit in globlib.glob(pattern)]
        except (OSError, ValueError, re.error):
            return None
    else:
        candidates = [Path(pattern)]
    found: list[tuple[str, str]] = []
    for candidate in candidates:
        try:
            if candidate.is_dir():
                top = "" if candidate.name in ("", ".", "..") else candidate.name
                try:
                    walked = _walk_files(candidate, deadline)
                except _CopySourceTooLarge:
                    raise _CopySourceTooLarge(source) from None  # name the source as the command wrote it
                for count, (inside, name) in enumerate(walked, 1):
                    if deadline is not None and count % 256 == 0 and time.monotonic() > deadline:
                        raise _CopySourceTooLarge(source)
                    if keep is not None and not keep.keep(top, inside, name):
                        continue
                    found.append((top, "/".join((*inside, name))))
            elif candidate.name and _GLOB_CHARS_RE.search(expanded):
                found.append(("", candidate.name))
        except (OSError, ValueError):
            continue
    return found


# The first line of a command that is one quoted heredoc: `before` and `after` hold the command text
# around the operator, `w1`/`w2`/`w3` the delimiter in its three quoted spellings (`'EOF'`, `"EOF"`,
# `\EOF`), `dash` marks `<<-` (leading tabs of the body and of the end word are stripped).
_QUOTED_HEREDOC_LINE_RE = re.compile(
    r"\A\s*(?P<before>[^<\n]*?)[ \t]*<<(?P<dash>-?)[ \t]*"
    r"(?:'(?P<w1>[^'\s]+)'|\"(?P<w2>[^\"\s]+)\"|\\(?P<w3>[^\s'\"\\]+))"
    r"(?=[ \t<>;&|()]|\r?\n)"  # the word ends here: `'EOF'-` is the word `EOF-` in bash
    r"(?P<after>[^\n]*)\n"
)
# A file operand of a text reader: a plain or quoted word without anything the shell expands or that
# would join a second command.
_PLAIN_FILE_WORD = r"(?:'[^'$`\n]+'|\"[^\"$`\\\n]+\"|[^\s<>|&;$`'\"\\(){}]+)"
# The text readers whose heredoc body is only stored: `cat` (alone, `cat -`, or into a file), `tee [-a]
# <file>` (its echo may go to /dev/null), `git commit`/`git tag` with plain options -- for these two the
# message must come from standard input (`_MESSAGE_FROM_STDIN_RE`), else the body is not theirs.
_TEXT_READER_RE = re.compile(
    r"\A(?:cat(?:[ \t]+-)?(?:[ \t]*>>?[ \t]*" + _PLAIN_FILE_WORD + r")?"
    r"|tee(?:[ \t]+(?:-a|--append))?[ \t]+" + _PLAIN_FILE_WORD + r"(?:[ \t]*>[ \t]*/dev/null)?"
    r"|git[ \t]+(?:commit|tag)(?P<gitargs>(?:[ \t]+[^\s<>|&;$`'\"\\(){}]+)*)"
    r")\Z"
)
_MESSAGE_FROM_STDIN_RE = re.compile(r"[ \t](?:-F[ \t]*-|--file(?:=|[ \t]+)-)(?=[ \t]|\Z)")


# The stored-text form that may be followed by other commands, and may follow a `mkdir -p`: `cat >
# <file>` (or `>>`) with the file one plain word, behind an optional `mkdir -p <plain paths> &&`.
_STORED_NOTE_RE = re.compile(
    r"\A(?:mkdir[ \t]+-p(?:[ \t]+" + _PLAIN_FILE_WORD + r")+[ \t]*&&[ \t]*)?"
    r"cat[ \t]*>>?[ \t]*(?P<target>" + _PLAIN_FILE_WORD + r")\Z"
)
# The files whose text is only ever read as text: a note, a log, data. A script or a config is not.
_STORED_NOTE_SUFFIXES = frozenset({".md", ".txt", ".json", ".log", ".csv"})
# A folder or file name that starts something this guard protects (git metadata, Claude settings and
# agents, Copilot roles, editor tasks, dev container, `.envrc`, MCP config); a name with a `:` (an
# alternate data stream) or a `~` (a short name such as `git~1`) is not told apart from them either.
_PROTECTED_NAME_RE = re.compile(
    r"\A(?:\.git|\.claude|\.github|\.vscode|\.devcontainer|\.envrc|\.mcp)|[:~]", re.IGNORECASE,
)


def _stored_note_target(reader: str) -> Optional[str]:
    """The one file `reader` (the command around a heredoc, blanks collapsed) stores its text in when it
    is `[mkdir -p <paths> &&] cat > <file>` and the file is a note nobody runs: one plain relative word
    (no `$`, glob character, backtick, `~`, `:`, no `..`), none of its folders or its name a protected
    place (`_PROTECTED_NAME_RE`), and its extension one of `_STORED_NOTE_SUFFIXES`. The file as a
    slash-separated relative path, or None for anything else."""
    match = _STORED_NOTE_RE.match(reader)
    if match is None:
        return None
    target = match.group("target")
    if target[0] in "'\"":
        target = target[1:-1]
    if re.search(r"[$`~:*?\[\]{}]", target) or target.startswith(("/", "\\")):
        return None
    parts = [part for part in re.split(r"[\\/]+", target) if part]
    if not parts or any(part in (".", "..") or _PROTECTED_NAME_RE.search(part) for part in parts):
        return None
    suffix = os.path.splitext(parts[-1])[1].lower()
    if suffix not in _STORED_NOTE_SUFFIXES or parts[-1].startswith(suffix):
        return None  # no note extension, or a bare dot name (`.md`) with no stem
    return "/".join(parts)


# The opener of a quoted heredoc (not a here-string `<<<`) in a later command, and the words that hand a
# name over to a command the text does not show.
_LATER_HEREDOC_RE = re.compile(
    r"(?<!<)<<(-?)[ \t]*(?:'([^'\s]+)'|\"([^\"\s]+)\"|\\([^\s'\"\\]+))"
    r"(?=[ \t<>;&|()]|\r?\n|\r?\Z)"  # the word ends here (the text is one line, without its newline)
)
_NAME_HANDOVER_WORDS = frozenset({"xargs", "eval", "-exec", "-execdir", "-ok", "-okdir"})


def _without_later_heredoc_bodies(text: str) -> str:
    """`text` without the bodies of its quoted heredocs (the opener line stays, the body and its end word
    go; a body without an end word runs to the end): such a body is another program's text, judged on its
    own (an inline Python program), not shell words of these commands."""
    lines = text.split("\n")
    kept: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        kept.append(line)
        index += 1
        opener = _LATER_HEREDOC_RE.search(line)
        if opener is None:
            continue
        word = opener.group(2) or opener.group(3) or opener.group(4)
        while index < len(lines):
            body_line = lines[index].rstrip("\r")
            index += 1
            if (body_line.lstrip("\t") if opener.group(1) else body_line) == word:
                break
    return "\n".join(kept)


def _note_may_run(target: str, rest: str) -> bool:
    """Whether the commands `rest` (everything after the end word of a heredoc that stored a note in
    `target`, relative) may run that note, so that the body might be commands after all: its file name
    occurs in them, or a word of theirs with a glob character stands for it (`sh *.md`, `bash notes/*`),
    or they hold something the text cannot be read through -- a `$`, a backtick, a `{`, a backslash, a
    quote inside a word (`n''.md`), or `xargs`, `eval`, `-exec`, `-execdir`, `-ok`, `-okdir`. The last
    group is read in the shell words only: the body of a later quoted heredoc is left out."""
    lowered = rest.lower()
    name = target.rsplit("/", 1)[-1].lower()
    if name in lowered:
        return True
    for word in re.findall(r"[^\s;&|<>()'\"]*[*?\[][^\s;&|<>()'\"]*", lowered):
        word = word[2:] if word.startswith("./") else word
        if fnmatch.fnmatchcase(name, word) or fnmatch.fnmatchcase(target.lower(), word):
            return True
    shell_text = _without_later_heredoc_bodies(lowered)
    if re.search(r"[$`{\\]", shell_text):
        return True
    for word in re.findall(r"[^\s;&|<>()]+", shell_text):
        if word in _NAME_HANDOVER_WORDS:
            return True
        inner = word[1:] if word[0] in "'\"" else word
        if re.search(r"['\"]", inner[:-1]):
            return True
    return False


def _without_text_reader_heredoc(command: str) -> str:
    """The text of `_cut_text_reader_heredoc` (see there)."""
    return _cut_text_reader_heredoc(command)[0]


def _cut_text_reader_heredoc(command: str) -> tuple[str, bool]:
    """`command` without the body of its quoted heredoc when that body is text nobody runs; otherwise
    `command` as it is. The body is text when the whole command is ONE simple command that merely
    stores what it reads -- `cat` (alone or into a file with `>`/`>>`), `tee [-a] <file>`,
    `git commit -F -`/`--file=-`, `git tag ... -F -` -- and nothing else: no second command (`;`,
    `&&`, `||`, `|`, `&`, a line after the end word), no substitution (`$(`, a backtick), no wrapper
    in front (`sudo`, `env`, `exec`, ...), one heredoc, its delimiter quoted (`'EOF'`, `"EOF"`,
    `\\EOF` -- an unquoted body is expanded and may run a substitution). Such a body is text: a note
    holding `cp x .git/hooks/p` as a line is not a copy. A second form is a stored note
    (`_stored_note_target`): `cat > <file>` into a plain relative file of a text extension, behind a
    `mkdir -p <paths> &&` and/or followed by more commands as long as those do not name or glob that file
    (`_note_may_run`); the other commands stay in the text and are read as they always were, only the
    body goes. Every other body stays and is read as commands, as before, since what reads it cannot be
    told -- a shell, an interpreter, `make`, a file run afterwards (`cat > x.sh <<'EOF' ... EOF` and then
    `./x.sh`). Hence an allow-list of the few readers that only store text, not a list of the runners,
    which has no end. The second value tells whether nothing but blanks follows the end word (then the
    text ends at the end word); the git-call reading frees a body only in that case."""
    match = _QUOTED_HEREDOC_LINE_RE.match(command)
    if match is None:
        return command, False
    reader = re.sub(r"\s+", " ", f"{match.group('before')} {match.group('after')}").strip()
    reader_match = _TEXT_READER_RE.match(reader)
    note_target = _stored_note_target(reader)
    if reader_match is None and note_target is None:
        return command, False
    if reader_match is not None:
        git_args = reader_match.group("gitargs")
        if git_args is not None and not _MESSAGE_FROM_STDIN_RE.search(git_args):
            return command, False
    word = match.group("w1") or match.group("w2") or match.group("w3")
    position = match.end()
    for line in command[position:].split("\n"):
        line_end = position + len(line)
        line = line.rstrip("\r")
        if (line.lstrip("\t") if match.group("dash") else line) == word:
            rest = command[line_end + 1:]
            if not rest.strip():
                return command[:match.end()] + line, True
            if note_target is not None and not _note_may_run(note_target, rest):
                return command[:match.end()] + line + "\n" + rest, False
            return command, False  # a second command after the end word
        position = line_end + 1
    return command, False  # no end word: the body runs to the end of the input and stays as it is


def _copy_word_lists(command: str, powershell: bool, parse: Optional[Parse] = None) -> list[list[str]]:
    """The words of every simple command of `command` that a copy reading looks at, from two readings
    of the text, each word list once. The first reads each line by the shared parse, which knows quotes:
    a `;`, `&&` or `|` inside a quoted name does not end a command, a redirection and its operand are
    left out. The second cuts the text at every separator whether quoted or not and reads each piece: a
    program text that only looks like a shell line (`python -c '":";cp a .git/hooks/x;":"'`) stays read as
    one, which a fail-closed copy reading has always done. A heredoc body that a shell may run is read as
    commands in both, which only a line-wise reading does. `parse` is the reading of `command` (a text
    equal to it is read from it, any other text from a parse of its own), else one is made. A piece the
    reader cannot tokenize is split at its blanks."""
    base = (parse if parse is not None else Parse("PowerShell" if powershell else "Bash", command)).for_text(command)
    pieces = [(line, False) for line in command.split("\n")]
    pieces += [(segment, True) for segment in _SEGMENT_SPLIT_RE.split(command)]
    found: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()
    for text, coarse in pieces:
        reading = base.for_text(text.rstrip("\r"))
        lists = reading.ps_words() if powershell else reading.plain_words()
        for words in lists or ([reading.command.split()] if coarse else []):
            if tuple(words) not in seen:
                seen.add(tuple(words))
                found.append(words)
    return found


def _copy_effective_targets(
    command: str, powershell: bool, base: Optional[str] = None, deadline: Optional[float] = None,
    special_dirs: Optional[list[Path]] = None, parse: Optional[Parse] = None,
) -> list[str]:
    """The files a shell copy/move writes when its destination is a directory: for each source the
    destination followed by the source's own name (`cp payload/.envrc .` writes `./.envrc`,
    `cp -r payload/.claude .` writes `./.claude`). Whether the destination really is a directory is
    not asked -- the extra path only matters when it names a protected file. When the source is a
    directory on disk (or a glob that matches some) and `base` is the known working directory, the
    files below it are mapped to both places they can land, `<dest>/<dir name>/<rel>` and
    `<dest>/<rel>` (`cp -r payload/. .`, `cp hooks/* .git/hooks/`), however many there are; below a
    destination that is no protected place of its own (`_landing_filter`, with `special_dirs` the
    git and Claude directories) only the files that can land on a protected path are mapped, which
    keeps a large tree fast. A source with a variable (`$D/x`) gives no usable name and is not
    followed. A source that cannot be read before `deadline` (a monotonic instant) raises
    `_CopySourceTooLarge`. The body of a quoted heredoc that only a text reader stores is left out
    (`_without_text_reader_heredoc`); any other body is read like the rest of the command, line by line."""
    found: list[str] = []
    if not powershell:
        command = _without_text_reader_heredoc(command)
    lists = _copy_word_lists(command, powershell, parse)
    for words in lists:
        operands = _copy_operands(words, powershell)
        if operands is None:
            continue
        sources, destinations = operands
        for destination in destinations:
            head = destination.rstrip("\\/") + "/" if destination.rstrip("\\/") else "/"
            keep = _landing_filter(destination, base, special_dirs or [])
            for source in sources:
                name = re.split(r"[\\/]+", source.rstrip("\\/"))[-1]
                if name and name not in (".", "..") and not re.search(r"[*?\[$`]", name):
                    found.append(head + name)
                for top, rel in _copy_source_files(source, base, keep, deadline) or []:
                    found.append(head + rel)
                    if top:
                        found.append(f"{head}{top}/{rel}")
    return found


# --- Inline Python read as Python (part 4 of the module header) --------------------------------------

# How deep a program inside a command line of inline Python is read as a program again: the program a
# Bash command hands to `python` is depth 0, a `python -c` inside its `os.system(...)` depth 1; at
# _MAX_PROGRAM_DEPTH a command line is read as shell text only, and an `exec` of a literal is not read again.
_MAX_PROGRAM_DEPTH = MAX_NESTING
_FREED_TEXT = "__act_inline_python__"


def _without_freed_programs(text: str, freed: list[tuple[tuple[int, int], str]]) -> str:
    """`text` (the command as the scanner read it, line continuations joined) with each freed program
    taken out at the span the scanner gave for it and nowhere else - `freed` holds ((start, end), the
    program's source): the one word that is the code behind `-c` becomes the quoted neutral word
    `_FREED_TEXT` (one word for one word, so the shell structure stays), the body of a quoted heredoc
    becomes nothing (its opener line and its end word stay). Spans are applied from the end of the
    text, each once; a span outside the text or overlapping another is left as it is (not freed).
    Bound to the place, never to the wording: the same text behind `git -c` or `bash -c` elsewhere in
    the command is untouched."""
    last = len(text)
    for (start, end), source in sorted(set(freed), reverse=True):
        if start < 0 or start > end or end > last:
            continue
        replacement = f"'{_FREED_TEXT}'" if source == _inline_code.SOURCE_CODE else ""
        text = text[:start] + replacement + text[end:]
        last = start
    return text


def _python_program_reason(
    code: str, base: Optional[str], gitdirs: list[Path], claude_dirs: list[Path], worker: bool,
    deadline: float, depth: int = 0,
) -> tuple[Optional[str], bool, bool]:
    """(why the inline Python program `code`, running in the directory `base` (None = unknown), is
    refused, or None; whether the text was read as Python at all; whether the program is harmless by
    inline_code.py's allow-list, so that the caller may take it out of the shell reading). Read by
    inline_code.read_python_program: a literal command line is judged with this module's shell reading
    in the directory the call names (`cwd=`) or runs in; a literal path like a shell write target; a
    literal `exec`/`eval` text as a program again, `_MAX_PROGRAM_DEPTH` deep. A value that is no literal
    is not judged (the reader does not report it). A program that does not parse as Python is not read
    (None, False, False): the caller keeps the shell reading."""
    program = _inline_code.read_python_program(code)
    if program is None:
        return None, False, False
    for call in program.calls:
        where = f"inline Python, line {call.line}, `{call.name}`"
        if not call.directory_known:
            directory: Optional[str] = None
        elif call.directory is None:
            directory = base
        else:
            resolved = _resolve_path(call.directory, base)
            directory = str(resolved) if resolved is not None else None
        if call.kind == _inline_code.CALL_WRITE:
            for path in call.values:
                reason = _target_reason(path, directory, gitdirs, claude_dirs, worker, literal=True, shell=True)
                if reason:
                    return f"writes {reason} (from {where})", True, False
        elif call.kind == _inline_code.CALL_RUN:
            for text in call.values:
                reason = _command_line_reason(text, directory, gitdirs, claude_dirs, worker, deadline, depth + 1)
                if reason:
                    return f"{reason} (from {where})", True, False
        elif depth + 1 < _MAX_PROGRAM_DEPTH:
            for text in call.values:
                reason, _parsed, _harmless = _python_program_reason(
                    text, base, gitdirs, claude_dirs, worker, deadline, depth + 1,
                )
                if reason:
                    return reason, True, False
        elif call.values:
            return f"runs Python text nested deeper than {MAX_NESTING} levels (from {where})", True, False
    return None, True, program.harmless


def _python_programs_reason(
    command: str, base_cwd: Optional[str], gitdirs: list[Path], claude_dirs: list[Path], worker: bool,
    deadline: float, depth: int, parse: Parse,
) -> tuple[Optional[str], str]:
    """(why an inline Python program of the Bash `command` is refused, or None; the command for the
    shell reading: with every harmless program taken out at its own span - _without_freed_programs - or
    `command` as it is when nothing is freed). Programs are found by the shared scanner
    (Parse.inline_code, of the parse of `command`), once per directory the call may run in, and judged in each; the
    scanner hands over a span only for a program on the top level of the command - the quoted word
    behind `-c`, the body of a quoted heredoc - so a program without one is judged but never freed."""
    if depth >= _MAX_PROGRAM_DEPTH or not _inline_code.mentions_interpreter(command):
        return None, command
    programs, text = parse.for_text(command).inline_code(base_cwd)
    freed: list[tuple[tuple[int, int], str]] = []
    for language, code, base, source, span in programs:
        if language != _inline_code.PYTHON:
            continue
        reason, _parsed, harmless = _python_program_reason(code, base, gitdirs, claude_dirs, worker, deadline, depth)
        if reason:
            return reason, command
        if harmless and span is not None:
            freed.append((span, source))
    if not freed:
        return None, command
    return None, _without_freed_programs(text, freed)


def _shell_command_reason(
    command: str, base_cwd: Optional[str], powershell: bool, gitdirs: list[Path], claude_dirs: list[Path],
    worker: bool, deadline: float, depth: int, parse: Optional[Parse] = None,
) -> tuple[Optional[str], str]:
    """(why the shell `command` is refused for what it writes, or None; the command as the shell
    reading saw it - without the inline Python programs read in full): the inline Python programs
    (Bash only, _python_programs_reason), the write targets the shared scanners find, the files a copy
    lands on. `base_cwd` None: the directory the command runs in is unknown. Raises _CopySourceTooLarge
    for a copy source that cannot be read in time, and lets any other error through to the caller's
    raw-text fallback. `parse` is the dispatcher's reading of `command`; the text left after the harmless
    inline Python is freed is another text and is read from a parse of its own."""
    if parse is None:
        parse = Parse("PowerShell" if powershell else "Bash", command)
    shell_command = command
    if not powershell:
        reason, shell_command = _python_programs_reason(
            command, base_cwd, gitdirs, claude_dirs, worker, deadline, depth, parse,
        )
        if reason:
            return reason, shell_command
    shell_parse = parse.for_text(shell_command)
    if powershell:
        found = parse.write_targets(base_cwd or os.getcwd(), _GIT_WRITES_TEMPLATE_GUARD, broad=True, reads_free=True)
        if found is None:
            raise ValueError("PowerShell command not evaluable")
        targets = [(raw, base_cwd) for raw in found]
    else:
        targets = list(shell_parse.bash_write_targets(base_cwd, _GIT_WRITES_TEMPLATE_GUARD))
    copy_base, copy_known = _resolve_cwd_after_leading_cd(shell_command, base_cwd, shell_parse)
    copy_targets = [
        (raw, copy_base if copy_known else None)
        for raw in _copy_effective_targets(
            shell_command, powershell, copy_base if copy_known else None, deadline, gitdirs + claude_dirs, parse,
        )
    ]
    substitutions: Optional[list[tuple[str, bool]]] = None  # read once, for the first target cut at a `$(`
    for raw, base in targets:
        reason = _target_reason(raw, base, gitdirs, claude_dirs, worker, shell=True, deadline=deadline)
        if reason:
            return f"writes {reason}", shell_command
        if not powershell and raw.endswith("$"):
            # The scanner cut this target at a `$(`: what the substitution spells is in the command text.
            if substitutions is None:
                substitutions = _substitution_words(shell_command, deadline)
            reason = _substitution_reason(raw, substitutions, worker)
            if reason:
                return f"writes {reason}", shell_command
    parents: dict = {}
    for count, (raw, base) in enumerate(copy_targets, 1):
        reason = _target_reason(raw, base, gitdirs, claude_dirs, worker, shell=True, parents=parents, deadline=deadline)
        if reason:
            return f"writes {reason}", shell_command
        if count % 256 == 0 and time.monotonic() > deadline:
            raise _CopySourceTooLarge(raw)
    return None, shell_command


def _command_line_reason(
    command: str, base_cwd: Optional[str], gitdirs: list[Path], claude_dirs: list[Path], worker: bool,
    deadline: float, depth: int,
) -> Optional[str]:
    """Why a command line that inline Python hands to a shell or a program is refused, or None: the
    whole reading of a Bash command (_shell_command_reason, then _invocation_reason), in the directory
    `base_cwd` (None = unknown). The text is the program's own, so it is read from a parse of its own,
    never from the dispatcher's object."""
    parse = Parse("Bash", command)
    reason, shell_command = _shell_command_reason(
        command, base_cwd, False, gitdirs, claude_dirs, worker, deadline, depth, parse,
    )
    if reason:
        return reason
    return _invocation_reason(shell_command, base_cwd, parse=parse.for_text(shell_command))


def _violation(payload: dict) -> Optional[str]:
    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
        return None
    cwd_raw = payload.get("cwd")
    base_cwd = cwd_raw if isinstance(cwd_raw, str) and cwd_raw else os.getcwd()
    root = _guard_root()
    worker = _is_worker(payload)
    gitdirs = _extra_gitdirs(root) + _extra_gitdirs(Path(base_cwd))
    claude_dirs = _claude_dirs(root)

    if tool_name in _TOOL_PATH_FIELDS:
        for field in _TOOL_PATH_FIELDS[tool_name]:
            value = tool_input.get(field)
            if isinstance(value, str):
                reason = _target_reason(value, base_cwd, gitdirs, claude_dirs, worker, literal=True)
                if reason:
                    return f"writes {reason}"
        if not worker:
            reason = _folder_open_reason(tool_name, tool_input, base_cwd)
            if reason:
                return f"writes {reason}"
        return None

    if tool_name not in ("Bash", "PowerShell"):
        return None
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return None

    parse = parse_for(payload, command)
    shell_command = command
    try:
        reason, shell_command = _shell_command_reason(
            command, base_cwd, tool_name == "PowerShell", gitdirs, claude_dirs, worker, _copy_deadline(payload), 0,
            parse,
        )
        if reason:
            return reason
    except _CopySourceTooLarge as too_large:
        source = " ".join(str(too_large.args[0]).split())[:80] if too_large.args else ""
        return (
            f"copies a source that is too large to check in time ({source or 'source not named'}), so it "
            "cannot be told whether it writes a git hook, the repository config or another protected file "
            "(copy it in smaller parts, or ask the human to run it; text for a note or another file is "
            "better written with the Write tool than with a heredoc)"
        )
    except _inline_code.ReaderFailure as failure:
        return (
            f"holds inline interpreter code that could not be read ({failure}), so it cannot be told whether "
            "it writes a git hook, the repository config or another protected file (an error of the check; "
            "run .act/scripts/doctor.py or ask the human to run it)"
        )
    except Exception:  # noqa: BLE001 — never a silent allow: fall back to the raw text
        if _RAW_GIT_RE.search(command):
            return "mentions a git hook or the repository config in a command that cannot be analysed"
        if worker and _RAW_CLAUDE_RE.search(command):
            return "mentions the Claude settings in a command that cannot be analysed"
        if worker and _RAW_LAUNCH_RE.search(command):
            return "mentions a file that starts code when the folder is opened in a command that cannot be analysed"
        if _RAW_TASKS_RE.search(command):
            return "mentions the VS Code tasks file (it can start code when the folder is opened) in a command that cannot be analysed"

    try:
        return _invocation_reason(shell_command, base_cwd, tool_name == "PowerShell", parse.for_text(shell_command))
    except Exception:  # noqa: BLE001 — see above
        if re.search(r"\bgit\b", command) and re.search(r"\bconfig\b|\s-c\s", command) and re.search(
            r"hookspath|fsmonitor|sshcommand|alias\.|include|core\.(?:editor|pager)", command, re.IGNORECASE,
        ):
            return "contains a git config key that runs code in a command that cannot be analysed"
    return None


def check_git_metadata_guard(payload: dict) -> int:
    """Check: deny a write to .git/hooks or .git/config, a `git config`/`git -c` key that runs
    code (everyone), and for workers a write to .claude settings, agents, skills and rules, and to
    .github agents and instructions. See the module
    header for the decisions and limits."""
    config = actlib.read_config()
    mode = _check_mode(config, "git-metadata-guard", default="block")
    if mode == "off":
        return 0
    reason = _violation(payload)
    if reason is None:
        return 0
    message = (
        f"[act] refused ({_RULE}) -- this call {reason}. Hooks, the repository config and, for "
        "workers, the Claude settings run code or switch the safeguards off; ask the human to make "
        "the change."
        + (_LAUNCH_HINT if "folder is opened" in reason or "folderOpen" in reason else "")
        + (_READ_HINT if "repository config" in reason else "")
    )
    if mode == "warn":
        print(message)
        return 0
    message += " A worker names the change it needs in its result."
    if payload.get("tool_name") in _SHELL_TOOL_NAMES:
        message = with_nothing_ran(message)
    print(message, file=sys.stderr)
    return 2
