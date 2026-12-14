#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Check — refuses a Bash call that holds `cd` (or `pushd`) and a `git` command in the same chain
#          (`cd x && git status`, `cd x; git log`, `(cd x && git add .)`) and names `git -C <folder> ...`, in
#          a call of its own, as the way (PreToolUse, switch `cd-git`). Claude Code asks the human for
#          approval each time for `cd` together with `git` in one call, in auto mode too; `git -C` with the
#          folder written out does not. A `cd` into the folder the call runs in (the project root, `cd .`)
#          does not count. Applies to the main session and to workers.
#
# Switch `cd-git` in docs/ai/config.md § Checks: `block` (default), `warn` (names the way, lets the call
# pass), `off`. The check runs only when the `tools` row holds `claude-code`: it answers a prompt of that
# tool; for any other tool, or a project without the row, it does nothing.
#
# Reading: the dispatcher's shared parse (`Parse.stripped`: the argv of every simple command, nested
# subshells and `bash -c` text included). Bash only: the prompt is Claude Code's Bash permission check.
#
# Rewrite instead of refusal, for one form only (mode `block`, Claude Code as the host): the whole command is exactly
# `cd <folder> && git <arguments>` (two simple commands, one `&&`, nothing else, no substitution, no redirection; the
# folder one literal word, `cd` with no option; no `-C`, `--git-dir` or `--work-tree` among the arguments). The check
# then leaves `payload["_act_rewrite"]` = {command, note} and returns 0; the dispatcher runs the rewritten call
# `git -C <folder> <arguments>` through every PreToolUse check again and only then hands it back (`updatedInput`),
# once per call (`payload["_act_rewritten"]` is set on that second run: no further rewrite, the refusal stays). Any
# other form, `warn`, and any other host keep the refusal of today.
#
# Limits: a `cd` or a `git` made by a program (`python -c`, a script file) is not seen; a `cd` whose folder
# is a variable or a substitution counts as a `cd` elsewhere. An exception is a crash of the check: the dispatcher
# refuses the call it was to look at (the check is in its table of refusing checks).

from __future__ import annotations

import os
import re
import sys
from typing import Optional

import actlib

from .command_parse import parse_for
from .common import _check_mode, _shell_command, hook_host

__all__ = ["check_cd_git"]

_CD_WORDS = ("cd", "pushd")
_MSYS_DRIVE_RE = re.compile(r"^/([A-Za-z])(/.*)?$")

# The warn text: the call runs. The block text says that nothing of it ran, the steps around git included.
_MESSAGE = (
    "[act] cd and git in one call: Claude Code asks the owner for approval each time for it (cd-git-compound), "
    "auto mode included. Run git in a call of its own with the folder written out: `git -C {folder} <command>`; "
    "a `cd` is not needed. Switch `cd-git` in docs/ai/config.md § Checks"
)
_BLOCK_MESSAGE = (
    "[act] cd and git in one call: nothing of this call ran, not the steps before or after git either. "
    "Claude Code asks the owner for approval each time for such a call (cd-git-compound), auto mode included. "
    "Run the other steps in a call of their own, then git in a call of its own with the folder written out: "
    "`git -C {folder} <command>`; a `cd` is not needed. Switch `cd-git` in docs/ai/config.md § Checks"
)
# What the model is told when its call was rewritten (one line; the dispatcher hands it on).
_REWRITE_NOTE = (
    "[act] cd-git: your call `cd <folder> && git <command>` ran as `git -C <folder> <command>`; no `cd` was made, so "
    "the working directory is unchanged. Next time write git with the folder written out in a call of its own"
)
_GIT_DIR_OPTIONS = ("--git-dir", "--work-tree")
# Unquoted characters outside the rewrite form: a list separator, a pipe, a redirection, a subshell or group, a
# comment, a negation, a continuation. `&` is read on its own (only `&&`), `$` and the pattern characters per word.
_FORBIDDEN_UNQUOTED = ";|<>(){}!#"


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path.replace("\\", "/")))


def _msys_to_drive(path: str) -> str:
    """`/d/dev/x` -> `d:/dev/x` on Windows (Git Bash paths); unchanged elsewhere."""
    match = _MSYS_DRIVE_RE.match(path)
    if sys.platform == "win32" and match:
        return f"{match.group(1)}:{match.group(2) or '/'}"
    return path


def _stays_here(target: str, cwd: str) -> bool:
    """True when `cd <target>` goes to the folder the call runs in: a literal path (no variable, no
    substitution, no `~`) that resolves to `cwd`."""
    if not target or any(char in target for char in "$`~*?"):
        return False
    text = _msys_to_drive(target)
    resolved = text if os.path.isabs(text) or re.match(r"^[A-Za-z]:", text) else os.path.join(cwd, text)
    return _norm(resolved) == _norm(cwd)


def _cd_target(words: list[str]) -> Optional[str]:
    """The folder a `cd`/`pushd` argv names ("" when it names none), None for a word list that is no cd."""
    if not words or words[0] not in _CD_WORDS:
        return None
    operands = [word for word in words[1:] if not word.startswith("-") or word == "-"]
    return operands[0] if operands else ""


def _is_git(words: list[str]) -> bool:
    return bool(words) and re.split(r"[\\/]", words[0])[-1].lower() in ("git", "git.exe")


class _Word:
    """One word of the rewrite form: where it stands in the command text (`start`, `end`: the text as written), what the
    shell makes of it (`value`) and what the shell would expand in it (`dollar`: a `$` outside single quotes,
    `pattern`: an unquoted `*?[`, `tilde`: an unquoted `~` at the start)."""

    def __init__(self, start: int) -> None:
        self.start = start
        self.end = start
        self.value = ""
        self.dollar = False
        self.pattern = False
        self.tilde = False


def _two_commands(command: str) -> Optional[tuple[list[list[_Word]], str]]:
    """The two word lists of `cd <word> && git <word>...` read from the text of `command` (the words as written and
    their values), and the stripped text; None for anything else. A positive pattern: a backslash, a backtick, `$(`,
    a line break, an unquoted `; | < > ( ) { } ! #`, a lone `&`, an unterminated quote or a third command is not the
    form, and neither is anything this reader does not know."""
    text = command.strip()
    if not text or any(char in text for char in "\\\n\r`\x00") or "$(" in text:
        return None
    segments: list[list[_Word]] = [[]]
    word: Optional[_Word] = None
    index, size = 0, len(text)

    def finish(at: int) -> None:
        nonlocal word
        if word is not None:
            word.end = at
            segments[-1].append(word)
            word = None

    while index < size:
        char = text[index]
        if char in " \t":
            finish(index)
            index += 1
            continue
        if char == "&":
            if text[index:index + 2] != "&&" or text[index:index + 3] == "&&&":
                return None
            finish(index)
            segments.append([])
            index += 2
            continue
        if char in _FORBIDDEN_UNQUOTED:
            return None
        if word is None:
            word = _Word(index)
            if char == "~":
                word.tilde = True
        if char in "'\"":
            close = text.find(char, index + 1)
            if close < 0:
                return None
            body = text[index + 1:close]
            word.value += body
            if char == '"' and "$" in body:
                word.dollar = True
            index = close + 1
            continue
        if char == "$":
            word.dollar = True
        elif char in "*?[":
            word.pattern = True
        word.value += char
        index += 1
    finish(size)
    if len(segments) != 2:
        return None
    return segments, text


def _rewritten_command(command: str, word_lists: list[list[str]]) -> Optional[str]:
    """`git -C <folder> <arguments>` for a command that is exactly `cd <folder> && git <arguments>` (see the header),
    the folder and the arguments as written; None for every other form. The words this reader finds must be the ones
    the dispatcher's shared parse finds, else the form is not the one meant."""
    found = _two_commands(command)
    if found is None:
        return None
    (first, second), text = found
    if len(first) != 2 or len(second) < 2:
        return None
    program, folder, git = first[0], first[1], second[0]
    arguments = second[1:]
    if text[program.start:program.end] != "cd" or text[git.start:git.end] != "git":
        return None
    shown = folder.value
    if (not shown or shown.startswith("-") or folder.dollar or folder.tilde or folder.pattern
            or any(char in shown for char in "$`~*?[")):
        return None
    for word in arguments:
        value = word.value
        if word.dollar or word.pattern or word.tilde:  # the shell would expand it here, in another folder than before
            return None
        if value == "-C" or value in _GIT_DIR_OPTIONS or value.startswith(tuple(f"{name}=" for name in _GIT_DIR_OPTIONS)):
            return None
    if word_lists != [["cd", shown], ["git", *(word.value for word in arguments)]]:
        return None
    return f"git -C {text[folder.start:folder.end]} {text[arguments[0].start:]}"


def check_cd_git(payload: dict) -> int:
    """Refuse `cd`/`pushd` and `git` in one Bash call (exit 2, the reason on stderr); 0 otherwise. An exception is
    not caught: dispatch.py refuses the call this check was to look at and names the check."""
    shell = _shell_command(payload)
    if shell is None or shell[0] != "Bash":
        return 0
    command = shell[1]
    if ("cd" not in command and "pushd" not in command) or "git" not in command:
        return 0  # the cheap text test first: most calls end here without reading docs/ai/config.md
    config = actlib.read_config()
    mode = _check_mode(config, "cd-git", default="block")
    tools = [actlib.normalize_tool(tool) for tool in config.get("tools", "").split(",")]
    if mode == "off" or "claude-code" not in tools:
        return 0
    if isinstance(payload.get("cwd"), str) and payload.get("cwd"):
        cwd = payload["cwd"]
    else:
        try:
            cwd = str(actlib.repo_root())
        except RuntimeError:
            return 0  # not inside a template-managed project: nothing to enforce against
    word_lists = parse_for(payload, command).stripped()
    if not any(_is_git(words) for words in word_lists):
        return 0
    folder: Optional[str] = None
    for words in word_lists:
        target = _cd_target(words)
        if target is not None and not _stays_here(target, cwd):
            folder = target
            break
    if folder is None:
        return 0
    if mode == "block" and hook_host() == "" and not payload.get("_act_rewritten"):
        rewritten = _rewritten_command(command, word_lists)
        if rewritten is not None:
            payload["_act_rewrite"] = {"command": rewritten, "note": _REWRITE_NOTE}
            return 0  # the dispatcher checks the rewritten call before it is handed back
    shown = folder if folder and not any(char in folder for char in "$`~") else "<folder>"
    if " " in shown:
        shown = f'"{shown}"'
    if mode == "warn":
        print(_MESSAGE.format(folder=shown))
        return 0
    print(_BLOCK_MESSAGE.format(folder=shown), file=sys.stderr)
    return 2
