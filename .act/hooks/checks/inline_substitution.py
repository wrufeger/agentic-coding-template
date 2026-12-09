#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Check — refuses a Bash call whose inline interpreter code (`python -c "..."`, `node -e "..."`) holds an
#          active backtick or an active `$(`: the shell runs that part as a command before Python or Node sees the
#          code (Markdown backticks in a journal text inside `python -c "..."` once ran a file list as commands).
#          Names the way out: the code in a file whose path is passed (PreToolUse, switch `inline-substitution`).
#          Applies to the main session and to workers.
#
# Switch `inline-substitution` in docs/ai/config.md § Checks: `block` (default), `warn` (names the way, lets the
# call pass), `off`.
#
# Reading: the command is tokenized by the shell reader of the write checks (shell_targets), which also knows the
# interpreter call itself (inline_code: `python`/`python3`/`py` with `-c`, `node` with `-e`/`-p`/`--eval`/`--print`,
# path forms, options and wrappers in front). That reader hands over the dequoted word, which cannot tell a live
# backtick from a literal one; so the raw text of the code word, quotes and escapes included, is cut out of the
# command by the word's offsets and read here: active = outside single quotes and not escaped with a backslash.
# `$((...))` (arithmetic), `$name`, `${name}` and a substitution in a later argument do not count; `bash -c` and
# `sh -c` are not read in depth. A call that stands inside an active `$(...)` or backtick span of any word (`v="$(python
# -c ...)"`, `echo `python -c ...``) is read the same way, the inner text as a command of its own, down to a fixed depth.
# When the line-by-line tokenizing fails (a string over several lines), the whole command is tokenized in one go with
# the bodies of its heredocs blanked first, so text a heredoc carries is never taken for a call.
#
# Limits: Bash only (in PowerShell the backtick is an escape); the code in the same word as its option
# (`-c"..."`) is read, the text of a nested `bash -c` or `eval` is not; a command that does not tokenize passes
# (the shell would refuse it as well); a substitution nested deeper than the fixed depth is not read; when the quote
# scan cannot place the heredocs of a command that also needs the whole-command reading (arithmetic, a `$'` in an
# unquoted body, a heredoc inside a multi-line string), a heredoc body that shows the form as text is read as a command
# and may refuse the call. An exception of the reading other than the ones named is a crash of the check: the
# dispatcher refuses the call it was to look at (the check is in its table of refusing checks).

from __future__ import annotations

import re
import sys
from typing import Iterator, Optional

import actlib

from . import inline_code as _inline_code
from . import shell_targets as _shell_targets
from .common import _check_mode, _shell_command

__all__ = ["check_inline_substitution"]

# The warn text: the call runs. The block text says that nothing of it ran.
_MESSAGE = (
    "[act] Backtick or $(...) in the inline code of `{program}`: the shell runs that part as a command before "
    "{language} sees the code. Write the code to a file and pass its path. "
    "Switch `inline-substitution` in docs/ai/config.md § Checks"
)
_BLOCK_MESSAGE = (
    "[act] Backtick or $(...) in the inline code of `{program}`: nothing of this call ran, because the shell would run "
    "that part as a command before {language} sees the code. Write the code to a file and pass its path. "
    "Switch `inline-substitution` in docs/ai/config.md § Checks"
)

_LANGUAGE_NAMES = {_inline_code.PYTHON: "Python", _inline_code.NODE: "Node"}
_PROGRAM_NAMES = {_inline_code.PYTHON: "python -c", _inline_code.NODE: "node -e"}

# Operators that end a simple command; the redirections stay inside it (their operand word is dropped).
_REDIRECT_OPS = frozenset({">", ">>", ">|", "&>", "&>>", "<>", "<", "<<", "<<<", ">&", "<&"})

# How many substitutions deep a call is looked for (`v="$(echo "$(python -c ...)")"` is two deep).
_MAX_DEPTH = 4

_BACKTICK_ESCAPE_RE = re.compile(r"\\([\\$`])")
_BACKTICK_ESCAPE_DQ_RE = re.compile(r"\\([\\$`\"])")


def _skip_double_quoted(raw: str, index: int) -> int:
    """The index after the double-quoted run whose opening quote is just before `raw[index]`."""
    size = len(raw)
    while index < size:
        char = raw[index]
        if char == "\\":
            index += 2
        elif char == '"':
            return index + 1
        elif char == "$" and raw.startswith("$(", index):
            index = _substitution_end(raw, index + 2) + 1
        else:
            index += 1
    return size


def _substitution_end(raw: str, index: int) -> int:
    """The index of the `)` that closes the `$(` whose inside starts at `raw[index]` (the end of `raw` when it never
    closes): quotes, escapes and nested parentheses are followed."""
    size = len(raw)
    depth = 0
    while index < size:
        char = raw[index]
        if char == "\\":
            index += 2
        elif char == "'":
            end = raw.find("'", index + 1)
            index = size if end < 0 else end + 1
        elif char == '"':
            index = _skip_double_quoted(raw, index + 1)
        elif char == "(":
            depth += 1
            index += 1
        elif char == ")":
            if depth == 0:
                return index
            depth -= 1
            index += 1
        else:
            index += 1
    return size


def _active_substitutions(raw: str) -> Iterator[str]:
    """The text inside every backtick span and `$(...)` that the shell acts on in the raw text of a word (quotes and
    backslashes as written): outside single quotes and not escaped. A backtick span's text comes back unescaped the way
    the shell hands it on. `$((` is arithmetic (what stands inside it is still read) and `$$` the process id. A
    construct is yielded whole: what is nested inside it is part of its text."""
    index = 0
    size = len(raw)
    in_double = False
    while index < size:
        char = raw[index]
        if char == "\\":
            index += 2
        elif char == "$" and raw.startswith("$$", index):
            index += 2
        elif not in_double and char == "'":
            end = raw.find("'", index + 1)
            index = size if end < 0 else end + 1
        elif not in_double and char == "$" and raw.startswith("$'", index):
            end = index + 2  # ANSI-C quoting: a backslash takes the next character along
            while end < size and raw[end] != "'":
                end += 2 if raw[end] == "\\" else 1
            index = end + 1
        elif char == '"':
            in_double = not in_double
            index += 1
        elif char == "`":
            end = index + 1
            while end < size and raw[end] != "`":
                end += 2 if raw[end] == "\\" else 1
            pattern = _BACKTICK_ESCAPE_DQ_RE if in_double else _BACKTICK_ESCAPE_RE
            yield pattern.sub(r"\1", raw[index + 1:end])
            index = end + 1
        elif char == "$" and raw.startswith("$((", index):
            index += 3
        elif char == "$" and raw.startswith("$(", index):
            end = _substitution_end(raw, index + 2)
            yield raw[index + 2:end]
            index = end + 1
        else:
            index += 1


def _has_active_substitution(raw: str) -> bool:
    """True when the raw text of a word holds a backtick or a `$(` the shell acts on (see _active_substitutions)."""
    return next(_active_substitutions(raw), None) is not None


def _word_has_active_substitution(word: str) -> bool:
    """The same question for a word whose offsets are unknown (a line the reader rewrote before tokenizing): from
    what the lexer knows of its quoting. Backtick spans it found are `subs`; a `$(` counts unless it is escaped
    (`E`), single-quoted (`'`) or the start of an arithmetic expansion."""
    if getattr(word, "subs", ()):
        return True
    live = getattr(word, "live", None)
    start = word.find("$(")
    while start >= 0:
        if not word.startswith("$((", start) and (live is None or live[start] not in "E'"):
            return True
        start = word.find("$(", start + 1)
    return False


class _BodyScan(_shell_targets._QuoteScan):
    """The reader's quote scan, which only notes the bodies of heredocs with a quoted delimiter, noting every body:
    `regions` holds the (start, end) offsets of the body lines of each heredoc, the terminator line left out (the
    tokenizer needs it to find the end of a heredoc inside a `$(...)`). Reading and limits are the scan's own."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.regions: list[tuple[int, int]] = []

    def _heredoc_bodies(self, i: int, pending: list) -> int:
        entries = list(pending)
        after = super()._heredoc_bodies(i, pending)
        text = self.text
        position = i + 1
        for delimiter, _quoted, dash in entries:
            body_start = position
            while position < after:
                line_end = text.find("\n", position)
                line = text[position:] if line_end < 0 else text[position:line_end]
                if (line.lstrip("\t") if dash else line) == delimiter:
                    break
                position = len(text) if line_end < 0 else line_end + 1
            if position > body_start:
                self.regions.append((body_start, position))
            line_end = text.find("\n", position)  # step over the terminator line
            position = len(text) if line_end < 0 else line_end + 1
        return after


def _blank_heredoc_bodies(text: str) -> str:
    """`text` with the body lines of every heredoc replaced by blanks (newlines and every offset stay): bash never
    runs a body as commands. Unchanged when the quote scan of the reader cannot place the heredocs."""
    scan = _BodyScan(text)
    try:
        scan.run()
    except (_shell_targets._AnsiCFound, ValueError, RecursionError, IndexError, KeyError):
        return text  # the scan cannot tell (arithmetic, a `$'` in an unquoted body, an unterminated quote, ...)
    if not scan.regions:
        return text
    pieces: list[str] = []
    position = 0
    for start, end in sorted(scan.regions):
        if start < position:
            return text
        pieces.append(text[position:start])
        pieces.append(re.sub(r"[^\n]", " ", text[start:end]))
        position = end
    pieces.append(text[position:])
    return "".join(pieces)


def _tokens(text: str) -> list:
    """The tokens of `text`, each word with its offsets: line by line with heredoc bodies skipped, else the whole
    command in one go (a quoted string or a `$(...)` that runs over several lines) with the heredoc bodies blanked.
    Raises ValueError for a text that does not tokenize either way."""
    try:
        return _shell_targets._line_mode_tokens(text, True)
    except ValueError:
        pass
    return _shell_targets._shell_tokens(_blank_heredoc_bodies(text), True, True)


def _simple_commands(tokens: list) -> list[list]:
    """The words of every simple command of a token stream, in order: separators split, a redirection and its operand
    word are dropped (with a file descriptor number in front of it, `2>`)."""
    commands: list[list] = []
    current: list = []
    skip_operand = False
    for text, is_operator in tokens:
        if is_operator:
            skip_operand = False
            if text in _REDIRECT_OPS:
                if current and str(current[-1]).isdigit():
                    current.pop()
                skip_operand = True
            else:
                if current:
                    commands.append(current)
                current = []
        elif skip_operand:
            skip_operand = False
        else:
            current.append(text)
    if current:
        commands.append(current)
    return commands


def _code_word_index(language: str, args: list[str]) -> Optional[int]:
    """The index in `args` of the word that holds the inline code: the word behind `-c`/`-e`/`--eval`/`-p`, or the
    word that carries the code itself (`-cprint(1)`, `--eval=...`). None when the call runs no inline code."""
    kind, _code, index = _inline_code.code_source_at(language, args)
    if kind != _inline_code.SOURCE_CODE:
        return None
    if index is not None:
        return index
    for position in range(len(args)):
        if _inline_code.code_source_at(language, args[: position + 1])[0] == _inline_code.SOURCE_CODE:
            return position
    return None


def _raw_word(text: str, word: str) -> Optional[str]:
    """The word as written in `text` (quotes and backslashes included), plus the parentheses that follow it: an
    unquoted `$(` ends the word at the `$`, the `(` being an operator of its own. None without offsets."""
    span = getattr(word, "span", None)
    if span is None:
        return None
    raw = text[span[0]:span[1]]
    following = text[span[1]:span[1] + 2]
    return raw + following[: len(following) - len(following.lstrip("("))]


def _substituting_language(command: str, depth: int = 0) -> Optional[str]:
    """The language (python or node) of the first interpreter call in `command` whose inline code word holds an
    active substitution, else None. The inner text of every active `$(...)` and backtick span of a word is read as a
    command of its own, down to _MAX_DEPTH. A command that does not tokenize gives None."""
    if "`" not in command and "$(" not in command:
        return None
    text = _shell_targets._join_line_continuations(command)
    try:
        tokens = _tokens(text)
    except (ValueError, RecursionError):
        return None
    for words in _simple_commands(tokens):
        start = _shell_targets._command_prefix_end(words)
        language = None
        if start < len(words):
            language = _inline_code.interpreter_language(_shell_targets._command_name(words[start]))
        if language is not None:
            args = [str(word) for word in words[start + 1:]]
            index = _code_word_index(language, args)
            if index is not None:
                word = words[start + 1 + index]
                raw = _raw_word(text, word)
                found = _word_has_active_substitution(word) if raw is None else _has_active_substitution(raw)
                if found:
                    return language
        if depth >= _MAX_DEPTH:
            continue
        for word in words:
            raw = _raw_word(text, word)
            inner = list(getattr(word, "subs", ())) if raw is None else list(_active_substitutions(raw))
            for inner_text in inner:
                found_language = _substituting_language(inner_text, depth + 1)
                if found_language is not None:
                    return found_language
    return None


def check_inline_substitution(payload: dict) -> int:
    """Refuse a Bash call whose `python -c` / `node -e` code holds an active backtick or `$(` (exit 2, the reason on
    stderr); 0 otherwise. An exception beyond the reading errors named above is not caught: dispatch.py refuses the
    call this check was to look at and names the check."""
    shell = _shell_command(payload)
    if shell is None or shell[0] != "Bash":
        return 0
    command = shell[1]
    if ("`" not in command and "$(" not in command) or not _inline_code.mentions_interpreter(command):
        return 0  # the cheap text test first: most calls end here without reading docs/ai/config.md
    mode = _check_mode(actlib.read_config(), "inline-substitution", default="block")
    if mode == "off":
        return 0
    language = _substituting_language(command)
    if language is None:
        return 0
    text = _MESSAGE if mode == "warn" else _BLOCK_MESSAGE
    shown = text.format(program=_PROGRAM_NAMES[language], language=_LANGUAGE_NAMES[language])
    if mode == "warn":
        print(shown)
        return 0
    print(shown, file=sys.stderr)
    return 2
