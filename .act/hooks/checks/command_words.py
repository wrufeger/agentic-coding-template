#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Shared, quote-/heredoc-aware decomposition of a shell command into its individual
#          simple commands (argv lists) — used by every shell-command check in this stage
#          (checks/worker_git_write.py, checks/commit_pathspec.py, checks/recursive_delete.py)
#          instead of each rolling its own. Replaces the first version of this stage's own
#          operator-*character* regex split (`re.split(r"&&|\|\||[;&|()\n]", command)`), which a
#          review (2026-09-23) found ignores quoting and heredocs entirely: `git commit -m "fix;
#          rm -r stuff"` split on the `;` *inside the quoted message* and misread it as a second
#          command, and a heredoc commit message such as
#            git commit -m "$(cat <<'EOF'
#            fix
#
#            rm -r removed
#            EOF
#            )"
#          — an ordinary way to write a multi-line commit message, and something Claude Code
#          itself does routinely — split on operator-*looking* text inside the heredoc body. Both
#          are false positives: text that only resembles a dangerous command because a naive split
#          tore it out of its quotes. The same regex approach also could not see through
#          `bash -c '...'`, `sh -c "..."`, `pwsh -c '...'`, `cmd /c ...`, `eval ...`, `` `...` ``,
#          `$(...)` or `find ... -exec ... ;`/`+` — each a way to run a write command one recursion
#          level down from the shell's own top-level parsing, and therefore invisible to a check
#          that only looks at the top level.
#
# This module reuses shell_targets.py's own tokenizer (_line_mode_tokens, its heredoc-aware line
# mode, with _shell_tokens as the whole-command fallback for anything that does not tokenize line
# by line — an unclosed quote spanning lines, `$'...'` ANSI-C quoting) rather than re-deriving
# quoting/heredoc handling a second time; only the *grouping* into simple commands and the
# *recursion* into a nested interpreter are this module's own. Backtick spans come from the same
# tokenizer: each word it returns carries the contents of the spans that were live in it (`subs`,
# quote context already applied — a backtick in single quotes or escaped is not one), and those
# contents are recursed into like any other nested command (shell_targets.py's "Known limits" say
# what is still approximated).
#
# One reading: the public `_command_word_lists` is the word lexer's reading (`_command_word_lists_new`)
# alone; an exception in it propagates and the calling check decides what that means.
#
# Contract: `_command_word_lists(command)` returns one (words, separator) pair per simple command
# found at any recursion depth — words is that command's own argv (its own name included as
# words[0]), separator is the operator token that joined it to the PREVIOUS entry in this same
# return list (`"|"`, `"&&"`, `";"`, ... — see shell_targets._SEPARATOR_OPS) or None for the first
# entry of a command / of a recursed sub-command. The separator lets
# checks/recursive_delete.py recognize a *pipeline-shaped* pattern (`Get-ChildItem ... -Recurse |
# Remove-Item ...`) that no single command's own words show by itself; checks/worker_git_write.py
# and checks/commit_pathspec.py, which only care about individual commands, use
# `_stripped_word_lists()` instead, which drops the separator and applies `_strip_command_prefix`.
#
# Known limits:
#   - a recursed sub-command's own separator sequence starts fresh (at None) and is *appended* to
#     the outer result list at the point where the recursion was found — for a top-level command
#     that itself triggers no recursion (the common case, and the only case
#     checks/recursive_delete.py's pipeline pattern is built to look for), adjacent top-level
#     entries in the returned list are exactly adjacent in the original command; a command whose
#     immediate pipeline neighbor itself contains a `$(...)`/backtick/eval substitution has its
#     recursed entries spliced in between the two, which would defeat a pipeline check spanning
#     that neighbor — accepted, since the pattern this module was asked to support
#     (list-then-delete) never itself needs that.
#   - PowerShell quoting (backtick escapes, here-strings `@"..."@`, `-and`/`-or`, splatting
#     `@args`) is approximated with the same POSIX-oriented tokenizer used for Bash — best effort
#     per this stage's own assignment; a command that relies on PowerShell-only quoting can
#     mis-tokenize. `pwsh`/`powershell -Command`/`cmd /c` recursion is still recognized by name.
#   - recursion depth is capped at shell_targets._MAX_SCAN_DEPTH, same cap and same reasoning as
#     shell_targets.py's own write-target scanner: nothing here is unbounded. At the cap the nested
#     text is not tokenized any further but read coarsely (_coarse_word_lists:
#     quote characters are blanks, every separator cuts, every word that opens a nested command starts
#     a piece of its own): it used to be dropped, which let a command pass that only nested its
#     `eval`/`sh -c` or a backtick span one level deeper than the cap. The cost is a false hit for
#     quoted text that merely looks like a command at that depth, which nobody legitimately uses.
#   - a word that is nothing but backtick spans, in front of the command (`` `echo "` env -u X rm
#     -rf d ``), is skipped like an assignment: the span prints nothing or a word this reading cannot
#     know, and the command behind it is read as the command (a span that prints a real command name
#     makes this over-read, never under-read). A redirection in front of or inside the command
#     (`> f rm -rf d`, `git 2>/dev/null commit`) is read twice: once with its operand among the words
#     (how the lexer hands it back) and once with the operand left out, which is what bash runs.
#   - an unquoted `$(...)` or `@(...)` is put back together before the words are grouped (_join_substitutions):
#     the lexer reads `git -C $(pwd) commit` as `git -C $`, `(`, `pwd`, `)`, `commit`, where `(` and `)` would
#     each cut a command, so it becomes the command `git -C $(pwd) commit` (the substitution a _JoinedWord: a
#     value that cannot be determined, with the words glued to it on either side) and `pwd` read behind it as a
#     command of its own. The words inside are the lexer's own tokens, read as before. Not joined, so read as
#     before and cut at the `$`: a substitution without its closing parenthesis (or with a `case` block inside
#     that has no `esac`), `$((`/`$[`, a `$` that is quoted or escaped and a `$` followed by a blank. A `case`
#     block inside is counted for the forms below (_paren_matches), the parentheses of all substitutions in
#     one pass: only a `case` where a command name stands opens one (`echo case` does not; where a command
#     name stands: first in the substitution, behind a separator, a reserved word such as `then`, and the body
#     of a function `f() {`, `f () {`, `function f {`, `function f() {`), up to the `esac` there, and the `)` of
#     a pattern closes nothing. A case this count does not follow (a `case` after another construct) leaves
#     the substitution unjoined or its `)` too early, as before. A
#     joined word in the place of a command name is skipped like a word of backtick spans (_strip_command_prefix),
#     so what follows it is still read as the command (`$(echo env) rm -rf d`); when it starts with literal text that
#     is no variable (`git$(echo) commit`), the words are also read once more with that start as the command name
#     (_joined_start_reading): bash runs `git` when the substitution prints nothing. `<(...)`/`>(...)` stay as the
#     lexer reads them. The commands inside stand behind the command around them, never between its words; the
#     pairs of a command line carry the depth of the substitutions they stand in, so the stage before a pipe is the
#     last command at the depth of the stage behind it (`echo 'git commit' $(true) | sh`: the echo, not the `true`
#     inside the substitution); the source of the pipe is that stage and every command inside its substitutions,
#     up to the pair right before the pipe, and a script piped out of any of them is read
#     (`echo $(echo 'git commit') | sh`; _stage_before); so are the commands inside a backtick span of the
#     stage (`` echo `echo 'git commit'` | sh ``). Only a stage that runs a script from standard input looks for
#     a source at all (_reads_piped_script), which keeps a long chain of `cat` stages linear. A `cat` whose only
#     arguments are options, `-` or substitutions that print nothing (`$(true)`, `$(:)`, `$()`: _is_empty_substitution)
#     hands its input on; any other substitution may be a file name and stays an operand. The prefix in front of
#     a joined word is measured once for all the words, not once per joined word (_joined_start_reading).
#   - the text of `eval`, a shell's `-c` and the line behind `wsl` is read after the quotes of the outer line are
#     resolved, so a `\$` the lexer kept inside double quotes is a plain `$` there (_drop_escaping_backslashes).
#   - a write made from inside a program (`python -c "...git..."`, a script file) is invisible,
#     same limit shell_targets.py's own docstring states for its write-target scan.
#   - a command behind `wsl`/`wsl.exe` is not in `_command_word_lists` (and `wsl` is no prefix word of
#     `_strip_command_prefix`): the git readers (`_git_invocations_with_prefix` and, for a PowerShell call,
#     powershell_targets._ps_git_invocations) look into it themselves (`_wsl_git_invocations`: the line is read
#     anew like an `eval`, or the words as they stand after `--exec`; the wsl words go into the git call's prefix).
#     A `cd`/`pushd`/`popd`/`chdir` anywhere in the wsl line puts a `--cd` word into the prefix of its git calls (the
#     folder is not followed, as with `wsl --cd`). The commands of the line, not only its git calls, are read by
#     _wsl_line_lists (Parse.wsl_lines: the same reading of the line, wsl's options dropped into the prefix, a
#     `/mnt/<x>/...` word the drive <X>:; a first word `~` behind the options is the start folder like `--cd ~`,
#     shell_targets._wsl_command_line) for the checks that look at a command of their own: recursive_delete,
#     secret_read, worker_run_watch and worker_git_write (`git-<name>`). `_command_word_lists` itself does not hold the
#     line, so outside_root and write_guard, which read it themselves, never read it twice.
#   - `find -exec ... {} \;` / `+`: the escaped `\;` form is recognized as shlex would hand it
#     back (a literal `;` token, since shlex's own backslash handling already strips the escape in
#     POSIX mode) as well as a raw `\;` string (seen from a whole-command fallback tokenization,
#     where the backslash can survive); both terminate the exec tail the same way.

from __future__ import annotations

import shlex
from typing import Optional

from .shell_targets import (
    _join_line_continuations,
    _MAX_SCAN_DEPTH,
    _PIPE_OPS,
    _SEPARATOR_OPS,
    _SHELL_NAMES,
    _ASSIGNMENT_RE,
    _RESERVED_PREFIXES,
    _WRAPPER_ARG_RE,
    _WRAPPER_COMMANDS,
    _WRAPPER_VALUE_FLAGS,
    _ansi_c_unquote,
    _command_name,
    _is_span_word,
    _line_mode_tokens,
    _literal_output,
    _ps_reads_stdin,
    _reads_script_from_stdin,
    _shell_tokens,
    _wsl_command_line,
    _wsl_native_word,
    _Word,
)

__all__ = [
    "_PS_NAMES", "_SEGMENT_SPLIT_RE_FALLBACK", "_command_word_lists_new", "_command_word_lists",
    "_nested_word_lists", "_strip_command_prefix",
    "_stripped_word_lists", "_git_invocations_with_prefix", "_git_invocations",
    "_wsl_git_invocations", "_wsl_git_word", "_wsl_line_lists", "_wsl_lines",
    "_JoinedWord", "_SubOpen", "_SubClose", "_join_substitutions",
]

# Interpreter names this module recognizes for a `-c`/`-Command`/`/c` recursion, beyond the POSIX
# shells shell_targets._SHELL_NAMES already lists (sh, bash, zsh, dash, ksh).
_PS_NAMES = frozenset({"pwsh", "powershell", "cmd"})
# PowerShell's eval: the argument is read as a command line, like `eval`'s (not blocked wholesale).
_IEX_NAMES = frozenset({"iex", "invoke-expression"})

# Only used when nothing tokenizes at all (should be rare — _line_mode_tokens/_shell_tokens
# together cover everything except a truly malformed command) — the same coarse operator-
# character split this module replaces as the *primary* mechanism, kept as a last-resort fallback
# so a pathological command still yields *something* rather than nothing (fail toward seeing more
# candidate commands, not fewer, same principle shell_targets.py's own scanner uses).
import re as _re  # local, only for this one fallback regex

_SEGMENT_SPLIT_RE_FALLBACK = _re.compile(r"&&|\|\||[;&|()\n]")


def _strip_command_prefix(words: list[str]) -> list[str]:
    """Drop leading VAR=value assignments and known wrapper commands (sudo, env, exec, time,
    xargs, ...) plus their own flags — including a flag's separate value word (`env -u VAR`,
    `env -C dir`, `timeout -s KILL`, `sudo -u name`; shell_targets._WRAPPER_VALUE_FLAGS,
    without which that value was read as the command's own name and the real command behind it
    went unseen) — mirroring shell_targets._simple_command_targets's own prefix-skipping loop (not
    itself exported there, since it is entangled with write-target/cd bookkeeping this module does
    not need)."""
    index = 0
    while index < len(words):
        word = words[index]
        if _ASSIGNMENT_RE.match(word):
            index += 1
        elif word in _RESERVED_PREFIXES:
            index += 1
        elif _is_span_word(word) or isinstance(word, _JoinedWord):
            # a word of backtick spans only, or one that holds an unquoted `$(...)`: it prints nothing or
            # something unknowable, and what follows may be the command (`$(echo env) rm -rf d`)
            index += 1
        elif _command_name(word) in _WRAPPER_COMMANDS:
            wrapper_value_flags = _WRAPPER_VALUE_FLAGS.get(_command_name(word), frozenset())
            index += 1
            while index < len(words):
                arg = words[index]
                if arg in wrapper_value_flags:
                    index += 2 if index + 1 < len(words) else 1
                elif (
                    _WRAPPER_ARG_RE.match(arg) or _ASSIGNMENT_RE.match(arg) or _is_span_word(arg)
                    or isinstance(arg, _JoinedWord)
                ):
                    index += 1
                else:
                    break
        else:
            break
    return words[index:]


_UNQUOTE = {ord(char): " " for char in "'\"\\"} | {ord("`"): ";"}  # a backtick span is a command of its own
_NESTED_FLAG_WORDS = frozenset({"-c", "-command", "/c", "-exec", "-execdir", "-ok", "-okdir"})


def _coarse_word_lists(text: str) -> list[tuple[list[str], Optional[str]]]:
    """The remainder of a command nested deeper than _MAX_SCAN_DEPTH, read without any further tokenizing
    or recursion and without trusting a single thing in it: quote characters are blanks, a backtick is a
    separator, the text is cut at every separator (`_SEGMENT_SPLIT_RE_FALLBACK`, keeping which one), each piece's
    words are one command, and a piece is also read again from every word that opens a nested command
    (`eval`, a shell's `-c`, `find -exec`) — so `eval eval rm -rf d` still yields `rm -rf d`. The checks
    that consume the lists look at the command names and flags only, so a quoted `rm` in this text is
    seen as a command: a false hit for a nesting depth nobody legitimately uses, never a miss."""
    result: list[tuple[list[str], Optional[str]]] = []
    pieces = _re.split(r"(&&|\|\||[;&|()\n])", text.translate(_UNQUOTE))
    separator: Optional[str] = None
    for position, piece in enumerate(pieces):
        if position % 2:
            separator = None if piece == "\n" else piece
            continue
        words = piece.split()
        if not words:
            continue
        result.append((words, separator))
        for index, word in enumerate(words[:-1]):
            lowered = word.lower()
            if (
                _command_name(word) in ("eval", "iex", "invoke-expression")
                or lowered in _NESTED_FLAG_WORDS
                or (lowered.startswith("-") and not lowered.startswith("--") and "c" in lowered[1:])
            ):
                result.append((words[index + 1:], None))
    return result


def _nested_word_lists(
    text: str, depth: int, plain_only: bool = False,
) -> list[tuple[list[str], Optional[str]]]:
    """The commands of a nested command text found at nesting `depth`: scanned one level further down
    by the word lexer, or — at _MAX_SCAN_DEPTH, where the previous code stopped looking and let the
    rest pass — read coarsely (_coarse_word_lists), which fails toward seeing
    too much."""
    if depth >= _MAX_SCAN_DEPTH:
        return _coarse_word_lists(text)
    return _command_word_lists_new(text, depth + 1, plain_only=plain_only)


# A command whose arguments are only printed. Its single-quoted `$(...)` is then text, not a command to read -
# but only on a command line that prints and does nothing else (see _print_only_line): as soon as anything on
# the line could read the printed text (a pipe, a redirection, a group, a process substitution, a nested
# command, `$_`, any other command), the text is judged as before.
_TEXT_ONLY_COMMANDS = frozenset({"echo", "printf"})
# What may join the printing commands of such a line: a list separator or a line break. Any other operator (a
# pipe, a redirection, `&`, a parenthesis, `;;`) makes the line one that is judged as before.
_PRINT_ONLY_SEPARATORS = frozenset({";", "&&", "||", "\n"})


def _is_quoted_text_substitution(word: str) -> bool:
    """True when every `$(` in `word` stood inside single quotes or an ANSI-C `$'...'` (the lexer marks such a
    character "'" in `live`): nothing there is expanded. A plain `str` word, or one without `live`, is not."""
    live = getattr(word, "live", None)
    if live is None or len(live) != len(word):
        return False
    start = word.find("$(")
    while start >= 0:
        if live[start:start + 2] != "''":
            return False
        start = word.find("$(", start + 1)
    return True


def _is_print_only_word(word: str) -> bool:
    """True when the shell acts on nothing in `word` but plain characters: every `$` and backtick in it stood
    inside single quotes (the lexer's live mark "'"; an ANSI-C `$'...'` run is one, the lexer decodes it itself),
    and no backtick span. The branch for a live `$` right before single-quoted text now fires only for `$$'`
    (the process id and a plain quote); the first `$` of that pair is a live one, so such a word still fails
    on it. A word without live marks (a plain `str`) qualifies only when it holds neither character.
    Allow-list: `'$(cmd)'` and `$'$(cmd)'` qualify; `"$(cmd)"`, `$_`, `${x}`, `\\$(cmd)` and `` `cmd` `` do not."""
    if getattr(word, "subs", ()):
        return False
    live = getattr(word, "live", None)
    if live is None or len(live) != len(word):
        return "$" not in word and "`" not in word
    for index, char in enumerate(word):
        if char not in "$`" or live[index] == "'":
            continue
        if char == "$" and live[index] == "L" and index + 1 < len(word) and live[index + 1] == "'":
            continue  # the `$` of `$'...'`
        return False
    return True


def _print_only_line(tokens: list, pairs: list) -> bool:
    """True when the whole command line prints and does nothing else, so that a single-quoted `$(` among its
    words is text nothing can read: every simple command of the line is a bare `echo` or `printf` (the word
    itself leads it - not `./echo`, no prefix, no keyword -, `printf` without `-v`), the commands are joined
    by nothing but `;`, `&&`, `||` or a line break (_PRINT_ONLY_SEPARATORS), and every word is plain
    (_is_print_only_word). Allow-list over the whole line: a pipe, a redirection, `&`, a group, a process
    substitution, a compound command (`for`, `if`, `{ ...; }`), `exec`, `trap`, an alias, function or variable
    definition, a nested shell, `$_`, `printf -v` and every other command on the line make it one that is
    judged as before."""
    if not pairs:
        return False
    for text, is_op in tokens:
        if is_op:
            if text not in _PRINT_ONLY_SEPARATORS:
                return False
        elif not _is_print_only_word(text):
            return False
    for words, _sep, _redirected, _plain in pairs:
        name = str(words[0]) if words else ""
        if name not in _TEXT_ONLY_COMMANDS:
            return False
        if name == "printf" and any(str(word).startswith("-v") for word in words[1:]):
            return False
    return True


def _piped_text(words: list[str]) -> Optional[str]:
    """The text a pipeline stage prints when that is literally known: `echo`/`printf` (shell_targets.
    _literal_output), `Write-Output`/`Write-Host` with literal arguments, or a lone string word (PowerShell
    sends a bare string down the pipe; quoting is gone from the word, so a lone word that is really a command
    name counts as text too, which only means it is read once more as a command). A PowerShell here-string
    word (`@'`, a line break, the body, a line break, `'@`) is unwrapped."""
    stripped = _strip_command_prefix(words)
    if not stripped:
        return None
    if len(stripped) == 1:
        word = str(stripped[0])
        for opener, closer in (("@\n", "\n@"), ("@\r\n", "\r\n@"), ("@'", "'@"), ('@"', '"@')):
            if word.startswith(opener) and word.endswith(closer) and len(word) >= len(opener) + len(closer):
                inner = word[len(opener):len(word) - len(closer)]
                return inner[inner.find("\n") + 1:] if opener in ("@'", '@"') and "\n" in inner else inner
        return _ansi_c_unquote(stripped[0])
    if _command_name(stripped[0]) in ("write-output", "write-host"):
        return " ".join(_ansi_c_unquote(word) for word in stripped[1:])
    return _literal_output(words, None)


_EMPTY_SUBSTITUTION_RE = _re.compile(r"(?:\$\((?:true|:)?\))+")


def _is_empty_substitution(word: str) -> bool:
    """True for a word that is nothing but unquoted substitutions the reader can show to print nothing: `$(true)`,
    `$(:)`, `$()`, also several in a row (`$(true)$(:)`). The shell drops such a word from the argument list (an
    unquoted expansion to nothing is no argument at all). The lexer normalises `$( true )`, `$("true")`, `$('true')`,
    `$( : )` and `$( )` to the same text, so they count as empty too (they print nothing). Any other substitution,
    one with text glued to it, a backtick span and a quoted `"$(true)"` (an empty argument) answer False."""
    return (
        isinstance(word, _JoinedWord)
        and not word.subs
        and all(str(part) == "$" for part in word.parts)
        and _EMPTY_SUBSTITUTION_RE.fullmatch(str(word)) is not None
    )


def _is_bare_cat(words: list[str]) -> bool:
    """True for a `cat` stage with no file operand (only options, or `-`, or a substitution that prints nothing
    and so is no argument, _is_empty_substitution): it passes its input on."""
    stripped = _strip_command_prefix(words)
    return bool(stripped) and _command_name(stripped[0]) == "cat" and all(
        str(arg) == "-" or str(arg).startswith("-") or _is_empty_substitution(arg) for arg in stripped[1:]
    )


def _reads_piped_script(words: list[str]) -> bool:
    """True when this stage runs the text of the stage before it as a script: a POSIX shell that reads its script
    from standard input, `powershell`/`pwsh` that does, or `Invoke-Expression`/`iex` without an argument."""
    stripped = _strip_command_prefix(words)
    if not stripped:
        return False
    name = _command_name(stripped[0])
    if name in _SHELL_NAMES:
        return _reads_script_from_stdin(words)
    if name in ("powershell", "pwsh"):
        return _ps_reads_stdin([str(arg) for arg in stripped[1:]])
    if name in _IEX_NAMES:
        return len(stripped) == 1
    return False


def _piped_script_texts(previous: list[str], words: list[str]) -> list[str]:
    """The text the stage before this one prints, when this stage runs it as a script: a POSIX shell that
    reads its script from standard input (`echo 'cmd' | bash`), `powershell`/`pwsh` that does (`| powershell
    -`, `-Command -`), or `Invoke-Expression`/`iex` without an argument (_reads_piped_script). Empty
    otherwise. The text is read as a command line of its own, like the text behind `eval`."""
    if not _reads_piped_script(words):
        return []
    text = _piped_text(previous)
    return [text] if text else []


class _JoinedWord(_Word):
    """A word the lexer cut into pieces at an unquoted `$(...)` or `@(...)`, put back together
    (_join_substitutions): the dollar sign or at sign with the parenthesis behind it, what the substitution
    shows (its words, blanks between them) and the closing parenthesis, with the words glued to it on either
    side. Its text shows the substitution, so it is a value no check can determine (a `$` stands in it).
    `parts` are the lexer's words it is made of, the ones the substitution is not in: a `"$(...)"` among them
    is still read as a nested command, the substitution of the joined word itself is not (its commands are
    read from the lexer's own tokens)."""

    parts: tuple

    def __new__(
        cls, text: str, subs: tuple, bare: str, live: str, parts: tuple,
    ) -> "_JoinedWord":
        word = super().__new__(cls, text, subs, bare, live)
        word.parts = parts
        return word


def _opens_substitution(tokens: list, index: int, text: Optional[str]) -> bool:
    """True when token `index` is a word that ends in a live `$` or `@` (unquoted, unescaped, in its `live`
    marks) and the next token is the operator `(` right behind it, without a blank. Where the word's offsets
    in `text` are known the character behind the word has to be that `(`; a word without offsets (a token the
    lexer builds from the body of a heredoc) or no `text` leaves it at the two tokens in a row."""
    if index + 1 >= len(tokens):
        return False
    word, is_operator = tokens[index]
    follower, follower_is_operator = tokens[index + 1]
    if is_operator or not follower_is_operator or follower != "(":
        return False
    live = getattr(word, "live", None)
    if not word or word[-1] not in "$@" or not live or live[-1] != "L":
        return False
    span = getattr(word, "span", None)
    if text is not None and span is not None:
        return span[1] < len(text) and text[span[1]] == "("
    return True


def _paren_matches(tokens: list) -> dict[int, Optional[int]]:
    """For every operator token `(` of `tokens` (by its index), the index of the `)` that closes it, or None;
    one pass over the tokens, parentheses counted over the operator tokens (also over lines). The lexer does
    not know `case ... a)`, whose `)` closes nothing, so a `case` block is counted the way bash reads it: a
    word `case` opens one only where a command name stands (the first word of a substitution, or one behind a
    separator operator, `(` and a reserved word such as `then` included; `echo case` opens nothing), and it
    ends at the `esac` that stands where a command name does, at the same depth. Inside it a `)` at the depth
    of the block closes a pattern only (a pattern that opens with `(` counts as usual), and `;;`, `;&` and
    `;;&` end a branch. Blocks and substitutions inside blocks nest. The body of a function stands where
    commands do: after `name()` (also `name ( )`) and after `function name`, with or without `()`, so a
    `case` block in it counts too. None for a `(` that has no closing `)` or whose substitution ends while a
    `case` block inside it is still open (every `(` still open at that point is None with it)."""
    matches: dict[int, Optional[int]] = {}
    opened: list[int] = []  # the index of every `(` not yet closed, the innermost last
    depth = 0
    blocks: list[list] = []  # one [depth, phase] per open case block; phase: head, patterns, paren, body
    at_command = False  # the next word stands where a command name does
    fresh = False  # in the patterns of a block: no pattern word read yet (the place of an `esac` with no branch)
    function_name = False  # the word `function` was read: the next word is the name of the function
    name_at = -1  # the index of the last word that stood where a command name does, or named a function
    for position, (item, is_operator) in enumerate(tokens):
        block = blocks[-1] if blocks else None
        here = block is not None and block[0] == depth
        if not is_operator:
            word = str(item)
            if here and block[1] == "head":
                if word == "in":
                    block[1] = "patterns"
                    fresh = True
                    at_command = False
                    continue
            elif word == "case" and at_command:
                blocks.append([depth, "head"])
            elif word == "esac" and here and block[1] in ("patterns", "body") and (
                at_command or (block[1] == "patterns" and fresh)
            ):
                blocks.pop()
            if function_name:
                function_name = False
                at_command = True  # the body follows, with or without `()`
                name_at = position
            else:
                if at_command and word == "function" and not (here and block[1] == "head"):
                    function_name = True
                if at_command and word[-1:] not in ("$", "@"):
                    name_at = position
                at_command = at_command and word in _RESERVED_PREFIXES
            fresh = False
        elif item == "(":
            if here and block[1] == "patterns" and fresh:
                block[1] = "paren"  # a pattern that opens with a parenthesis: counted as usual
                at_command = False
            else:
                at_command = True
            opened.append(position)
            depth += 1
            fresh = False
        elif item == ")":
            if here and block[1] == "patterns":
                block[1] = "body"  # the parenthesis that ends a pattern closes nothing
                at_command = True
            elif opened:
                depth -= 1
                start = opened.pop()
                if blocks and depth < blocks[-1][0]:
                    # the substitution ends inside a case block that is not closed: it and every one around it
                    # have no end, and what is read from here on starts afresh
                    matches[start] = None
                    for outer in opened:
                        matches[outer] = None
                    opened.clear()
                    blocks.clear()
                    depth = 0
                    at_command = False
                else:
                    matches[start] = position
                    if blocks and blocks[-1][0] == depth and blocks[-1][1] == "paren":
                        blocks[-1][1] = "body"
                        at_command = True
                    else:
                        # `name()`: the parentheses of a function that has just been named, its body follows
                        at_command = (
                            position >= 2 and name_at == position - 2 and tokens[position - 1] == ("(", True)
                        )
            fresh = False
        elif item in (";;", ";&", ";;&") and here and block[1] in ("body", "patterns"):
            block[1] = "patterns"
            at_command = False
            fresh = True
        elif here and block[1] in ("patterns", "head") and item in ("\n", "|"):
            at_command = False  # between patterns, or before `in`: no command stands here
            fresh = fresh and item == "\n"
        elif item in _SEPARATOR_OPS:
            at_command = True
            fresh = False
    for start in opened:
        matches[start] = None
    return matches


def _starts_behind_paren(word: object, text: Optional[str]) -> bool:
    """True when `word` stands directly behind a `)` in `text` (its offsets are known; without them, never)."""
    span = getattr(word, "span", None)
    return text is not None and span is not None and span[0] > 0 and text[span[0] - 1] == ")"


def _spanned_tokens(text: str, tokens: list) -> Optional[list]:
    """The lexer's reading of `text` with the offsets of every word (the same two readings in the same order
    as shell_targets._tokenize_chain), when it is the very token stream `tokens`; else None."""
    for attempt in (lambda: _line_mode_tokens(text, True), lambda: _shell_tokens(text, True, True)):
        try:
            spanned = attempt()
        except ValueError:
            continue
        same = len(spanned) == len(tokens) and all(
            new[1] == old[1] and str(new[0]) == str(old[0]) for new, old in zip(spanned, tokens)
        )
        return spanned if same else None
    return None


class _SubOpen(str):
    """The `(` that _join_substitutions puts in front of the commands inside a substitution it joined."""


class _SubClose(str):
    """The `)` behind them: the commands between a _SubOpen and its _SubClose run in a subshell."""


def _join_substitutions(
    tokens: list, text: Optional[str] = None, inner_first: bool = False, respan: bool = False,
) -> list:
    """`tokens` (the lexer's (text, is_operator) pairs) with every unquoted `$(...)`/`@(...)` put back into
    the word it belongs to. The lexer reads `git -C $(pwd) commit` as `git`, `-C`, `$`, `(`, `pwd`, `)`,
    `commit`, which the readers of the word lists take for three commands (`git -C $`, `pwd`, `commit`);
    here it is the word list `git -C $(pwd) commit` (_JoinedWord) and `pwd` one more command. A substitution
    opens where a word ends in a live `$` or `@` and `(` follows without a blank (_opens_substitution), and
    ends at the parenthesis that closes it (_paren_matches, which counts a `case` block the way bash reads
    it); the words glued to the word before and behind it are part of it (`x=$(a)`, `$(a)/b`, `a$(b)c$(d)`,
    offsets in `text`). Left as the lexer read it: an opener without a closing parenthesis (or with a `case`
    block inside that has no `esac`), `$((`, `$[`, a quoted or escaped `$`.

    The commands inside a substitution are the lexer's own tokens, read as before, each in a `(` ... `)` of
    its own (_SubOpen, _SubClose): behind the command that holds the substitution (`inner_first` False:
    before the operator that ends it, or the end of the tokens), or in front of that command (`inner_first`
    True, the order bash runs them in, as for backtick spans). A substitution inside a substitution is joined
    the same way. The parentheses of all of them are matched once for the whole list, so the work grows with
    the length of the tokens and not with their nesting. With `respan` and a `text`, tokens without offsets
    are read again with them (only when they are the very tokens of `text`); without a `text` a word before
    the `(` counts as glued and nothing behind the `)` does. Returns `tokens` itself when there is nothing
    to join."""
    if not any(_opens_substitution(tokens, index, text) for index in range(len(tokens) - 1)):
        return tokens
    if respan and text is not None:
        spanned = _spanned_tokens(text, tokens)
        if spanned is not None:
            tokens = spanned
    matches = _paren_matches(tokens)
    shown_tokens = [str(item) for item, _is_operator in tokens]

    def opens(index: int) -> bool:
        return _opens_substitution(tokens, index, text) and matches.get(index + 1) is not None

    def join(start: int, stop: int) -> list:
        """The tokens `start` up to `stop` (an index of `tokens`), joined."""
        result: list = []
        pending: list[list] = []  # the tokens inside each substitution of the command being read, in order
        command_start = 0

        def release() -> None:
            wrapped: list = []
            for inner in pending:
                wrapped.append((_SubOpen("("), True))
                wrapped.extend(inner)
                wrapped.append((_SubClose(")"), True))
            if inner_first:
                result[command_start:command_start] = wrapped
            else:
                result.extend(wrapped)
            pending.clear()

        index = start
        while index < stop:
            item = tokens[index]
            word, is_operator = item
            if is_operator:
                if word in _SEPARATOR_OPS:
                    release()
                    result.append(item)
                    command_start = len(result)
                else:
                    result.append(item)
                index += 1
            elif opens(index):
                parts: list = []
                shown: list[str] = []
                bares: list[str] = []
                lives: list[str] = []
                subs: list[str] = []
                opening = True  # tokens[index] is a word that opens a substitution that ends somewhere
                while True:
                    piece = tokens[index][0]
                    parts.append(piece)
                    tail = "$" if opening and piece[-1] == "@" else ""  # `@(` shows as `$(`: a value, whatever it is
                    shown.append(str(piece)[:-1] + tail if tail else str(piece))
                    bare = str(getattr(piece, "bare", piece))
                    bares.append(bare[:-1] + tail if tail else bare)
                    lives.append(getattr(piece, "live", None) or "." * len(piece))
                    subs.extend(getattr(piece, "subs", ()))
                    if not opening:
                        index += 1
                        break
                    close = matches[index + 1]
                    pending.append(join(index + 2, close))
                    inside = "(" + " ".join(shown_tokens[index + 2:close]) + ")"
                    shown.append(inside)
                    bares.append(inside)
                    lives.append("." * len(inside))
                    index = close + 1
                    if index >= stop or tokens[index][1] or not _starts_behind_paren(tokens[index][0], text):
                        break
                    opening = opens(index)
                result.append(
                    (_JoinedWord("".join(shown), tuple(subs), "".join(bares), "".join(lives), tuple(parts)), False)
                )
            else:
                result.append(item)
                index += 1
        release()
        return result

    return join(0, len(tokens))


def _joined_start_reading(words: list[str]) -> Optional[list[str]]:
    """The words read once more with a joined word in the place of the command name replaced by its literal start:
    bash glues `git$(echo)` into one word, and with a substitution that prints nothing that word is `git`
    (_strip_command_prefix skips a joined word, which reads the command behind it as the command). The word is the one
    that stands where the command name does: everything in front of it is a prefix (assignments, wrappers and their
    flags). Needs a start that is text before the first substitution and does not begin with `$` (a variable);
    None when there is no such word. Bash only: PowerShell takes `git$(echo)` as one argument, not as a call.
    The prefix is measured once over all the words (a joined word is always taken as part of a prefix, so the
    words before the command name are the same ones a cut at each joined word would have found), which keeps the
    work linear in the number of words."""
    prefix_length = None
    for index, word in enumerate(words):
        if not isinstance(word, _JoinedWord):
            continue
        if prefix_length is None:
            prefix_length = len(words) - len(_strip_command_prefix(words))
        if index >= prefix_length:
            return None  # something that is a command name stands in front of it
        start = str(word.parts[0])[:-1] if word.parts else ""
        if start and not start.startswith("$"):
            return [*words[:index], start, *words[index + 1:]]
    return None


def _drop_escaping_backslashes(word: str) -> str:
    """`word` without the backslash in front of every `$` the lexer marked "E" (`\\$` inside double quotes: the
    lexer keeps the backslash so that the command around the word expands nothing there). Where the word is handed
    on as the text of another command line (`eval`, a shell's `-c`, the line behind `wsl`) the quotes of the outer
    line are resolved: `\\$` is a plain `$` there, which starts a substitution or a variable for the shell that reads
    the text. A plain `str`, a word without `live` and a word without such a `$` come back as they are."""
    live = getattr(word, "live", None)
    if live is None or len(live) != len(word) or "E" not in live:
        return word
    drop = {at - 1 for at, mark in enumerate(live) if mark == "E" and at > 0 and word[at - 1] == "\\"}
    if not drop:
        return word
    text = "".join(char for at, char in enumerate(word) if at not in drop)
    marks = "".join(mark for at, mark in enumerate(live) if at not in drop)
    return _Word(text, getattr(word, "subs", ()), text, marks)


def _stage_before(depths: list[int], index: int) -> int:
    """The index of the first pair of the source of a pipe whose stage is pair `index`: the last pair before it
    that stands at the same depth of joined substitutions (`depths`, counted in _command_word_lists_new), the
    stage before the pipe; the pair right before it when there is none. The source runs from there up to the pair
    right before `index`: the commands inside the substitutions of that stage print into the pipe too
    (`echo $(echo 'cmd') | sh`), so every pair in that range is a source, not only the stage itself."""
    for source in range(index - 1, -1, -1):
        if depths[source] == depths[index]:
            return source
    return index - 1


def _command_word_lists_new(
    command: str, depth: int = 0, print_only_text: bool = False, plain_only: bool = False,
) -> list[tuple[list[str], Optional[str]]]:
    """Every simple command in `command`, as (argv, preceding-separator) pairs — see this module's
    docstring for the contract and known limits. Recurses into `sh|bash|zsh|dash|ksh -c ...`,
    `pwsh|powershell -Command ...`, `cmd /c ...`, `eval ...`, `$(...)`, `` `...` `` and
    `find ... -exec ... ;|+`. With `print_only_text`, the text behind a single-quoted `$(` of an `echo` or
    `printf` on a top-level command line that prints and does nothing else (_print_only_line) is not read
    as commands. With `plain_only`, a command with a redirection comes back once, without the operands of its
    redirections, not also as the lexer hands it back (for a reader that takes the operands of a command)."""
    command = _join_line_continuations(command)
    tokens = None
    for attempt in (lambda: _line_mode_tokens(command, True), lambda: _shell_tokens(command, True, True)):
        try:
            tokens = attempt()
            break
        except ValueError:
            continue
    if tokens is None:
        return [
            (seg.split(), None) for seg in _SEGMENT_SPLIT_RE_FALLBACK.split(command) if seg.strip()
        ]
    tokens = _join_substitutions(tokens, command)

    pairs: list[tuple[list[str], Optional[str], bool, list[str]]] = []
    depths: list[int] = []  # per pair: how many joined substitutions it stands in (_SubOpen +1, _SubClose -1)
    depth_now = 0
    words: list[str] = []
    plain: list[str] = []  # the same words without the operands of redirections
    redirected = False
    operand_next = False
    plain_word_last = False
    pending_sep: Optional[str] = None
    for text, is_op in tokens + [("\n", True)]:
        if not is_op:
            words.append(text)
            if operand_next:
                operand_next = False
            else:
                plain.append(text)
                plain_word_last = True
            continue
        operand_next = False
        if text not in _SEPARATOR_OPS:
            # A redirection or other non-separator operator -- not a command boundary. Its operand
            # (the file, the heredoc delimiter, the here-string) is not an argument of the command: bash
            # runs `> f rm -rf d` and `git 2>/dev/null commit` as `rm -rf d` and `git commit`. A bare
            # number right before the operator is its file descriptor.
            redirected = True
            if plain_word_last and plain and str(plain[-1]).isdigit():
                plain.pop()
            operand_next = True
            plain_word_last = False
            continue
        if words:
            pairs.append((words, pending_sep, redirected, plain))
            depths.append(depth_now)
        if isinstance(text, _SubOpen):
            depth_now += 1
        elif isinstance(text, _SubClose):
            depth_now -= 1
        words, plain, redirected, plain_word_last = [], [], False, False
        pending_sep = None if text == "\n" else text

    # Only the top-level command line, and only when the whole of it prints and does nothing else, keeps a
    # single-quoted `$(` as text (_print_only_line); judged once for the line, since every command on such a
    # line is a printing one.
    print_only = print_only_text and depth == 0 and _print_only_line(tokens, pairs)

    result: list[tuple[list[str], Optional[str]]] = []
    for pair_index, (words, sep, redirected, plain) in enumerate(pairs):
        next_pair = pairs[pair_index + 1] if pair_index + 1 < len(pairs) else None
        # With a redirection in the command the words are read both ways: as the lexer hands them back
        # (the operand among them, the way every earlier version read them) and without the operands.
        variants = [words]
        if redirected and plain and plain != words:
            if plain_only:
                variants = [plain]
            else:
                variants.append(plain)
        for variant in list(variants):
            joined_start = _joined_start_reading(variant)
            if joined_start is not None and joined_start not in variants:
                variants.append(joined_start)  # `git$(echo) commit`: the literal start is the command name too
        result.extend((variant, sep) for variant in variants)
        nested: list[str] = []  # the texts of the commands this command runs, in the order found
        for word in words:
            for piece in getattr(word, "parts", (word,)):  # a joined word: its own `$(...)` is read from the tokens
                if "$(" in piece:
                    if print_only and _is_quoted_text_substitution(piece):
                        continue
                    nested.append(piece[piece.index("$(") + 2:])
        for word in words:
            nested.extend(getattr(word, "subs", ()))
        if sep in _PIPE_OPS and pair_index > 0 and _reads_piped_script(words):
            # only a stage that runs the text before it as a script has a source to look for: the walk back over
            # the stages in front of it (a long chain of `cat` stages) is not made for any other stage
            # the source of the pipe is the stage before it (the last command at the depth of this one: the
            # commands inside a substitution stand behind the command that holds it, `echo 'cmd' $(true) | sh`:
            # the echo) and every command inside the substitutions of that stage, up to the pair right before
            # the pipe: their output flows into the pipe too (`echo $(echo 'cmd') | sh`)
            first = _stage_before(depths, pair_index)
            # a `cat` without a file hands its input on unchanged: `echo 'cmd' | cat | bash`; the source then
            # starts at the stage before the `cat`, and reaches up to the pair right before the pipe as well
            while first > 0 and pairs[first][1] in _PIPE_OPS and _is_bare_cat(pairs[first][0]):
                first = _stage_before(depths, first)
            for source in range(first, pair_index):
                if source != first and pairs[source][1] in _PIPE_OPS and _is_bare_cat(pairs[source][0]):
                    continue  # a `cat` that hands its input on prints nothing of its own
                nested.extend(_piped_script_texts(pairs[source][0], words))
                # a backtick span in a word of the source prints into the pipe like a `$(...)` does: the commands
                # inside the span are a source as well (an echo whose argument is a span that echoes the script text)
                for source_word in pairs[source][0]:
                    for span in getattr(source_word, "subs", ()):
                        for span_words, _span_sep in _nested_word_lists(span, depth, plain_only):
                            nested.extend(_piped_script_texts(span_words, words))
        found_exec: list[list[str]] = []
        for variant in variants:
            stripped = _strip_command_prefix(variant)
            if not stripped:
                continue
            name, args = _command_name(stripped[0]), stripped[1:]
            if len(stripped) < len(variant) and any(
                _command_name(w) == "parallel" for w in variant[:len(variant) - len(stripped)]
            ):
                # parallel runs its command text once per argument: the words up to `:::`/`::::` are a
                # command line (`parallel 'rm -rf {}' ::: x`), read like eval's text.
                command_words: list[str] = []
                for w in stripped:
                    if w.startswith(":::"):
                        break
                    command_words.append(w)
                if command_words:
                    nested.append(" ".join(command_words))
            if name == "eval":
                nested.append(" ".join(_ansi_c_unquote(_drop_escaping_backslashes(arg)) for arg in args))
            elif name in _IEX_NAMES:
                # PowerShell's eval: the argument text is a command line; an optional leading
                # -Command (or a prefix of it) names the parameter and is not part of it.
                if args and args[0].lower().startswith("-command:"):
                    args = [args[0][len("-command:"):]] + args[1:]  # `-Command:"..."`, value glued on
                elif args and len(args[0]) > 1 and args[0].startswith("-") and "-command".startswith(args[0].lower()):
                    args = args[1:]
                if not args and next_pair is not None and next_pair[1] == "(":
                    args = list(next_pair[0])  # `iex("...")`: the parenthesis is a separator, the text follows it
                nested.append(" ".join(args))
            elif name in _SHELL_NAMES or name in _PS_NAMES:
                for i, arg in enumerate(args[:-1]):
                    is_c_flag = arg.lower() in ("-c", "-command", "/c") or (
                        arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]
                        and name in _SHELL_NAMES
                    )
                    if is_c_flag:
                        nested.append(
                            " ".join(_ansi_c_unquote(rest) for rest in args[i + 1:]) if name in _PS_NAMES
                            else _ansi_c_unquote(_drop_escaping_backslashes(args[i + 1]))
                        )
                        break
            elif name == "find":
                i = 0
                while i < len(args):  # every -exec/-execdir/-ok/-okdir block, not only the first
                    if args[i] in ("-exec", "-execdir", "-ok", "-okdir"):
                        tail: list[str] = []
                        i += 1
                        while i < len(args) and args[i] not in (";", "+", "\\;"):
                            tail.append(args[i])
                            i += 1
                        if tail:
                            found_exec.append(tail)
                    i += 1
        seen_nested: list[str] = []
        for text in nested:
            if text not in seen_nested:
                seen_nested.append(text)
                result.extend(_nested_word_lists(text, depth, plain_only))
        result.extend((tail, None) for tail in found_exec)
        # The command behind -exec may itself run a command line (`-exec sh -c 'rm -rf {}' \;`): read
        # it again as text, so the same nesting rules (sh -c, eval, find -exec, ...) apply to it.
        for tail in found_exec:
            result.extend(_nested_word_lists(shlex.join(tail), depth, plain_only))
    return result


def _command_word_lists(
    command: str, depth: int = 0, plain_only: bool = False,
) -> list[tuple[list[str], Optional[str]]]:
    """Every simple command in `command`, as (argv, preceding-separator) pairs — the contract and
    known limits are in this module's docstring. One reading, the word lexer's, with the text of a
    single-quoted `$(` of a printing command left alone (_command_word_lists_new); `plain_only` as there."""
    return _command_word_lists_new(command, depth, print_only_text=True, plain_only=plain_only)


def _stripped_word_lists(command: str) -> list[list[str]]:
    """The argv of every simple command in `command`, prefix-stripped (see
    _strip_command_prefix), separators dropped, empty results left out — the convenience shape
    checks/worker_git_write.py and checks/commit_pathspec.py want; checks/recursive_delete.py
    uses _command_word_lists directly instead, for the separator information."""
    return [
        stripped
        for words, _ in _command_word_lists(command)
        for stripped in [_strip_command_prefix(words)]
        if stripped
    ]


def _wsl_git_word(word: str) -> str:
    """A word of a git call run behind `wsl`, with the WSL mount of a drive (`/mnt/d/x`, also the value of a
    `--option=/mnt/d/x`) rewritten to the drive form the checks compare against (shell_targets._wsl_native_word,
    on win32 only); any other word as it is."""
    mapped = _wsl_native_word(word)
    if mapped != word:
        return mapped
    key, equals, value = str(word).partition("=")
    if equals and key.startswith("--"):
        mapped_value = _wsl_native_word(value)
        if mapped_value != value:
            return f"{key}={mapped_value}"
    return word


def _wsl_texts(rest: list[str], exec_mode: bool) -> list[str]:
    """The command line texts WSL runs for the words `rest` behind its options (shell_targets._wsl_command_line):
    with `--exec`/`-e` the words as they stand (joined with quoting, so that reading the text gives them back);
    without, the words joined with blanks as wsl hands them to the distribution's shell, and the same with every word
    that holds a blank quoted as the one word it was. A `\\$` the lexer kept inside double quotes is a plain `$` in the
    text (_drop_escaping_backslashes)."""
    rest = [_drop_escaping_backslashes(word) for word in rest]
    if exec_mode:
        return [shlex.join(str(word) for word in rest)]
    texts = [" ".join(str(word) for word in rest)]
    quoted = " ".join(shlex.quote(str(word)) if any(c.isspace() for c in word) else str(word) for word in rest)
    if quoted not in texts:
        texts.append(quoted)
    return texts


def _wsl_line_lists(
    prefix: list[str], args: list[str], depth: int = 0,
) -> list[tuple[list[str], list[str], Optional[str]]]:
    """The commands of the line a `wsl`/`wsl.exe` call runs, as (prefix, argv, separator) triples, read the way
    _wsl_git_invocations reads it: `prefix` is everything up to and including the wsl word, `args` the words behind
    it; the options (`-d Ubuntu`, `--cd <dir>`, `-u <user>`, `--exec`, `--`) are dropped from the line and stand in the
    prefix of every command, with a `--cd` word more when the line changes the folder itself (`cd`, `pushd`, ...: the
    folder is not followed). Without `--exec`/`-e` the words are read anew like the text of an `eval` (one nesting
    level, _nested_word_lists, in Bash rules also for a call that came from PowerShell), with it they stand as they are
    (_wsl_texts). `argv` is one simple command of the line with its own prefix words (assignments, wrappers) still
    in it, `/mnt/<x>/...` words as the drive <X>: (_wsl_git_word); `separator` as in _command_word_lists. A wsl call
    inside the line is followed, one with its options and words in the prefix; a management command (`--list`, ...)
    or no word behind the options is no line. The git readers have their own, richer reading
    (_wsl_git_invocations); the checks that read the commands of a line (recursive_delete, secret_read,
    worker_run_watch, worker_git_write) take this one."""
    parsed = _wsl_command_line(args)
    if parsed is None:
        return []
    rest, _cd_dir, exec_mode = parsed
    lead = list(prefix) + list(args[: len(args) - len(rest)])
    found: list[tuple[list[str], list[str], Optional[str]]] = []
    seen: set[tuple[tuple[str, ...], tuple[str, ...], Optional[str]]] = set()
    for text in _wsl_texts(rest, exec_mode):
        lines = []
        changes_folder = False
        for words, separator in _nested_word_lists(text, depth):
            stripped = _strip_command_prefix(words)
            if stripped and _command_name(stripped[0]) in _WSL_LINE_CD_NAMES:
                changes_folder = True
            lines.append((words, stripped, separator))
        line_lead = lead + (["--cd"] if changes_folder else [])
        for words, stripped, separator in lines:
            if not stripped:
                continue
            if _command_name(stripped[0]) == "wsl":
                inner_prefix = line_lead + words[: len(words) - len(stripped)]
                if depth + 1 >= _MAX_SCAN_DEPTH:
                    peeled = _peel_wsl_line(inner_prefix, stripped)
                    items = [(peeled[0], peeled[1], None)] if peeled is not None else []
                else:
                    items = _wsl_line_lists(inner_prefix + [stripped[0]], stripped[1:], depth + 1)
            else:
                items = [(line_lead, [_wsl_git_word(word) for word in words], separator)]
            for item_prefix, item_words, item_separator in items:
                key = (tuple(str(w) for w in item_prefix), tuple(str(w) for w in item_words), item_separator)
                if key not in seen:
                    seen.add(key)
                    found.append((item_prefix, item_words, item_separator))
    return found


def _wsl_lines(
    calls: list[tuple[list[str], list[str]]],
) -> list[tuple[list[str], list[str], Optional[str]]]:
    """The commands of the lines run behind the wsl calls among `calls` ((prefix words, call from its command word
    on) pairs, as Parse.bash_calls_as_written and Parse.ps_calls hand them out): _wsl_line_lists of each, the same
    triple once."""
    found: list[tuple[list[str], list[str], Optional[str]]] = []
    seen: set[tuple[tuple[str, ...], tuple[str, ...], Optional[str]]] = set()
    for prefix, call in calls:
        if not call or _command_name(call[0]) != "wsl":
            continue
        for item_prefix, item_words, separator in _wsl_line_lists([*prefix, call[0]], list(call[1:])):
            key = (tuple(str(w) for w in item_prefix), tuple(str(w) for w in item_words), separator)
            if key not in seen:
                seen.add(key)
                found.append((item_prefix, item_words, separator))
    return found


def _wsl_git_invocations(
    prefix: list[str], args: list[str], depth: int = 0,
) -> list[tuple[list[str], list[str]]]:
    """The git calls behind a `wsl`/`wsl.exe` call as (prefix, git argv) pairs like _git_invocations_with_prefix.
    `prefix` is everything up to and including the wsl word, `args` the words behind it. The words of the wsl call
    with its options (`-d Ubuntu`, `--cd <dir>`, `--exec`, `--`, read by shell_targets._wsl_command_line, which is
    the only list of them) stand in the prefix of the git call in front of the prefix of its own, so a check sees
    `--cd` there. Without `--exec`/`-e` wsl joins the words with blanks and hands the text to the distribution's
    shell: it is read anew like the text of an `eval` (one nesting level, _nested_word_lists), in Bash rules, also
    for a call that came from PowerShell (a backslash is an escape there). A word that holds a blank is read once
    more as the one word it was (`wsl bash -c "git commit -m x"`: the joined text alone would give `bash -c git`);
    wsl passes its command line on with the quotes the caller wrote. With `--exec` the words are one program call
    as they stand. A management command (`--list`, `--shutdown`, ...) or no word behind the options is no call. In
    the git words `/mnt/<x>/...` is the drive <X>: (_wsl_git_word). A wsl call inside the line is followed."""
    parsed = _wsl_command_line(args)
    if parsed is None:
        return []
    rest, _cd_dir, exec_mode = parsed
    lead = list(prefix) + list(args[: len(args) - len(rest)])
    found: list[tuple[list[str], list[str]]] = []
    seen: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
    for text in _wsl_texts(rest, exec_mode):
        lists = []
        changes_folder = False
        for words, _separator in _nested_word_lists(text, depth):
            stripped = _strip_command_prefix(words)
            if stripped:
                lists.append((words, stripped))
                changes_folder = changes_folder or _command_name(stripped[0]) in _WSL_LINE_CD_NAMES
        for words, stripped in lists:
            inner_prefix = lead + words[: len(words) - len(stripped)]
            name = _command_name(stripped[0])
            if name == "git":
                # a `cd` anywhere in the line: the folder the call runs in is not followed, like `--cd` (a prefix word
                # of the same meaning), so the checks never grant a folder-based exemption
                call = (inner_prefix + (["--cd"] if changes_folder else []),
                        [_wsl_git_word(word) for word in stripped[1:]])
                pairs = [call]
            elif name == "wsl":
                if depth + 1 >= _MAX_SCAN_DEPTH:
                    pairs = _peel_nested_wsl(inner_prefix, stripped)
                else:
                    pairs = _wsl_git_invocations(inner_prefix + [stripped[0]], stripped[1:], depth + 1)
            else:
                continue
            for pair in pairs:
                key = _pair_key(pair)
                if key not in seen:
                    seen.add(key)
                    found.append(pair)
    return found


# Names that change the folder inside a command line run behind wsl (the distribution's shell).
_WSL_LINE_CD_NAMES = frozenset({"cd", "pushd", "popd", "chdir"})


def _peel_wsl_line(prefix: list[str], words: list[str]) -> Optional[tuple[list[str], list[str]]]:
    """The command behind a chain of `wsl` calls that starts with `words[0]` (a wsl word), read by index and not by
    recursion: from _MAX_SCAN_DEPTH on every nested wsl call would otherwise join and lex the whole text anew (and
    `wsl wsl wsl ...` a thousand times deep would run out of stack). The words stand as they are, with no further
    quoting rules. Returns `prefix` and the wsl words, options and prefix words up to the command, and the command's
    words from its name on; None when the chain ends in no command or in a management call."""
    index = 0
    while True:
        tail = words[index:]
        stripped = _strip_command_prefix(tail)
        if not stripped:
            return None
        index += len(tail) - len(stripped)
        if _command_name(stripped[0]) != "wsl":
            return prefix + words[:index], stripped
        parsed = _wsl_command_line(stripped[1:])
        if parsed is None:
            return None
        index += len(stripped) - len(parsed[0])


def _peel_nested_wsl(prefix: list[str], words: list[str]) -> list[tuple[list[str], list[str]]]:
    """The git call behind a chain of `wsl` calls that starts with `words[0]` (a wsl word), found by _peel_wsl_line:
    `prefix` is the prefix of the first wsl word's call, the wsl words and options go in front of the git call's own.
    At most one call."""
    peeled = _peel_wsl_line(prefix, words)
    if peeled is None or _command_name(peeled[1][0]) != "git":
        return []
    return [(peeled[0], [_wsl_git_word(word) for word in peeled[1][1:]])]


def _pair_key(pair: tuple[list[str], list[str]]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(prefix, argv) with every word as plain text, hashable: what tells two readings of one wsl line apart."""
    return tuple(str(word) for word in pair[0]), tuple(str(word) for word in pair[1])


def _git_invocations_with_prefix(command: str) -> list[tuple[list[str], list[str]]]:
    """Every `git ...` invocation, as (the raw words consumed as a prefix before "git" —
    assignments and wrapper commands/flags, deliberately left UNstripped so a `GIT_DIR=`/
    `GIT_WORK_TREE=` assignment is still visible there, and git's own argv with its own name
    dropped). checks/worker_git_write.py's outside-project exemption needs the prefix (a
    GIT_DIR=/GIT_WORK_TREE= assignment there must disable that exemption, see its own module);
    checks/commit_pathspec.py, which does not care about that, uses `_git_invocations` instead.
    A git call behind `wsl`/`wsl.exe` (any case, a path in front) is one too (_wsl_git_invocations): the words
    of the wsl call with its options stand in its prefix, a `/mnt/<x>/...` word of git is the drive <X>:. Only
    these readers see it: `_strip_command_prefix`, `_command_word_lists` and the other checks read a wsl line as
    before (outside_root and write_guard read it themselves)."""
    result = []
    for words, _ in _command_word_lists(command):
        stripped = _strip_command_prefix(words)
        if not stripped:
            continue
        prefix = words[: len(words) - len(stripped)]
        name = _command_name(stripped[0])
        if name == "git":
            result.append((prefix, stripped[1:]))
        elif name == "wsl":
            result.extend(_wsl_git_invocations(prefix + [stripped[0]], stripped[1:]))
    return result


def _git_invocations(command: str) -> list[list[str]]:
    """Every `git ...` invocation's own argv (its name dropped) — the simpler shape
    checks/commit_pathspec.py wants; see _git_invocations_with_prefix for the richer one."""
    return [args for _, args in _git_invocations_with_prefix(command)]
