#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Check - a tool call that reaches outside the project (PreToolUse): the model reads or
#          writes a path that lies neither in the project, nor in a place the project has opened,
#          nor in one of the few places Claude Code itself works in. A guardrail next to
#          `R-safe-no-secret-read` (which keeps a secret out of the context): this one keeps the
#          assistant inside the folder the owner pointed it at, so another repository, a home
#          directory or a system folder is never read or changed by accident. Applies to
#          **everyone** - orchestrator and worker alike. The matching rule text is
#          `R-safe-outside-root`; this module only enforces it.
#
#          Covered: Read, Write, Edit, MultiEdit, NotebookEdit, NotebookRead (their path field),
#          Grep and Glob (`path`, and `glob`/`pattern` when they carry a path of their own), and
#          Bash/PowerShell commands: every path-like word of the command line counts as a read
#          (absolute, `~`, a drive letter, UNC, Git-Bash `/d/...`, a relative path with a `..`
#          segment, a `cd` or `git -C` target, the value of a `NAME=path` word, the text of an
#          `echo`/`printf` that is piped into `xargs`, the string after `cmd /c`), every write
#          target the shared write-target scanners find (`>`, `tee`, `mv`, `Set-Content`, ...) as a
#          write. A command that runs in a directory outside the allowed places (the session itself
#          started there) reads that directory. The command line of `wsl`/`wsl.exe` is read as the
#          commands it runs inside WSL, where `/mnt/<x>/...` is the Windows drive <X>: (_scan_wsl,
#          the same mapping the shared write-target scanners apply there, and only there: a file
#          tool's `/mnt/d/x` is no drive on Windows). MCP tools are not looked at here, except
#          the read tools of the IDE server's known list, whose path arguments `ide-mcp` hands to
#          this check as a Read.
#
#          Forms read as no place, each a positive pattern, everything else is judged:
#            - the literal operands of a Bash command whose program word is exactly `tr` (two character sets;
#              tr opens no file). Its redirections and every other command are judged (_without_tr_operands);
#            - on Windows, `NAME=/mnt/<x>/...` (a literal value, a statement of its own at the start of the line,
#              only literal assignments in front of it) is read as drive <X>: when
#              every occurrence of NAME in the call is that assignment or a plain `$NAME` / `${NAME}` in the command
#              line of a `wsl`/`wsl.exe` call; the value is then judged like any path, at the assignment and at each
#              use (_with_wsl_variables). Otherwise the word stays a path below `/mnt`, and the refusal says to write
#              the path out as an argument of wsl.
#          `curl -F name=<path` and `--form name=<path` read the file, like `name=@path` (`<-` is stdin,
#          `--form-string` is text).
#
#          Two readings of a path word. The file tools expand nothing, so their path is taken
#          literally (`$x`, `{a,b}` and `%X%` are plain characters) and `x/..` is cut out as text, as
#          Windows and Node do; a Glob/Grep pattern is read per `{a,b}` alternative. In the shell a
#          word with a variable or substitution counts up to its literal directory prefix
#          (`D:/x/$v/y` -> `D:/x/`), a glob up to its literal directory.
#
#          Allowed without an entry: the project root; `permissions.additionalDirectories` of
#          `.claude/settings.json` and `.claude/settings.local.json`; the system temp directories
#          (the scratchpad and worker output files live there) and the payload's `scratchpad_dir`;
#          Claude Code's own folder for this project (`<claude dir>/projects/<project>`: memory,
#          transcripts, offloaded tool output); `<claude dir>/plans` (plan mode writes there);
#          read-only `<claude dir>/plugins` and `<claude dir>/skills`; the places listed in the
#          `outside-root-allow` row of docs/ai/config.md (a path relative to the project root or
#          starting with `~`, ` (read)` behind it = read-only; an entry with glob characters opens
#          only what its pattern hits, `../zone/o*` the folders of `zone` that start with `o`, never
#          `zone` itself; an absolute path - a drive path in either slash style, or a POSIX-rooted
#          one - outside the project and outside the home directory is entered as read-only whether
#          or not ` (read)` stands behind it: it is the entry for a program folder, meant for reading
#          and starting a program, not for writing. Only the writes the scanners below recognize are
#          refused there, exactly as below a ` (read)` entry; a write they do not see passes. An
#          entry with a glob character keeps the glob rule above (writable unless ` (read)`), and one that is a drive root, `/`
#          or a folder above the project or the home directory opens reading everything below it);
#          and, while a marker younger than 24 hours says so, the target folder of an
#          act-adopt run (`.act-local/outside-allow/adopt.json`, written by the adopt scripts from
#          inside Python). A marker target that would open far more than one project counts as
#          broken: a drive root, `/`, a UNC share root, the home directory or a directory above it,
#          the project root or a directory above it. The marker folder itself is write-locked for
#          the model: a write there is a finding like any other, and so is a copy, an unpacking or
#          a sync that can create it from a parent (see "writes that can create the marker folder").
#
#          Mode: `outside-root` in docs/ai/config.md § Checks (block | warn | off); a missing key
#          means `warn`, `ACT_OUTSIDE_ROOT` overrides it for one run. Under `warn` the message goes
#          to stdout and the call passes.
#
# Failure: this module is one of dispatch.py's fail-closed guards for Bash and PowerShell, like
#          `secret_read`: if it cannot be imported or raises while it looks at such a call, the
#          dispatcher refuses that call and reports the failure to the model and the human. Read,
#          Write, Edit and the other tools stay possible, so the owner (or the assistant) can still
#          look into the cause and edit the config row that switches the check off. Inside this
#          module each scanner runs on its own, so a bug in one (say the PowerShell target
#          scanner) does not hide what the others found - but a scanner that raises on a Bash or
#          PowerShell command still refuses that call, naming the exception class (whatever the
#          mode says, short of `off`): what the scanner would have found is unknown.
#
# Known limits:
#   - a program that touches the path itself stays invisible (`python script.py`, `node app.js`);
#     only string literals of an interpreter's inline code (`python -c`, ...) are looked at.
#   - a shell word that begins with a variable in the form its shell expands to the environment is judged as the path
#     it expands to when the environment of this hook has a non-empty value for the variable
#     (_expand_leading_variable): Bash `$X/a` and `${X}/a` (on Windows only a name in capitals, never `$_`),
#     PowerShell `$env:X\a` and `${env:X}\a`, `%X%\a` only in the text of `cmd /c`. Not for `$HOME` and the other home
#     tokens, which are resolved as always, not when the `$` stood in single quotes or was escaped, and not for any
#     other form (a PowerShell `$x` is a session variable, `%X%` outside `cmd /c` is plain text). A variable without a
#     value, or one the command sets itself, is not known here, and the word then counts as below. The value is the
#     hook's own, which can differ from the one the shell has.
#   - a path built from another variable or a command substitution (`cat "$X/.."`, `$(pwd)/..`, a variable in the
#     middle of a word) is judged only up to its literal prefix, so `cat /safe-place/$X/../..` passes when the prefix is
#     allowed;
#     a brace expansion in a shell word is judged as every word it stands for (`cat /x/{a,b}.txt`), besides
#     the word's literal prefix; an expansion of 64 words or more and a word with a quoted or escaped brace
#     stay as they were, a word whose quoting is unknown (not read by the lexer) counts as unquoted. A glob
#     is judged by its literal directory prefix.
#   - paths are compared after resolving them (symlinks followed; a path of more than 40 segments is
#     cut lexically instead, which keeps a `cd a; cd a; ...` chain from costing quadratic time).
#     Nothing is looked up on the network: a UNC path to another host is compared as written. NTFS
#     data streams (`f:name`, `f::$DATA`) are cut off; Windows short names (`PROGRA~1`) and trailing
#     dots or spaces in a segment are compared as written.
#   - a command line with more than 150 `cd`-like statements is refused, whatever the mode says short
#     of `off`: the shared write-target scanners are not run on it (their cost grows with the cube of
#     such a chain: 800 statements took 20 seconds), so a write behind it would go unseen. The
#     message asks for shorter commands.
#   - the `cd` tracking is lexical and best effort: a relative word counts only if it leaves the
#     allowed places from every directory the scanner thinks the shell may be in.
#   - a string literal that is the direct argument of a URL or path normalisation in the inline code of
#     a JavaScript runtime (`node`, `nodejs`, `deno`, `bun`; `new URL(`, `URL(`, `url.resolve(`,
#     `path.normalize(`, `path.posix.normalize(`, also behind `require('path')`) is no read
#     (_url_argument_literals). Only that exact position: a
#     literal in a call nested inside it, any other call, and a `file:` URL stay candidates. The whole
#     exception is off as soon as the command line names a file API (_FILE_API_RE: `fs`, `open(`,
#     `readFile`, `Path(`, `child_process`, `fetch`, `import.meta`, `Bun.`, a `file:` anywhere ...), since
#     the normalised string could be read right after (`const p = path.normalize('/etc/passwd');
#     fs.readFileSync(p)`). A file API the list does not know, or one reached through `eval` or an
#     obfuscated name, makes the literal look harmless. Comments and regular-expression literals are read
#     as code, so a call name inside one (`f(/* URL( */ '/x')`) can place a literal wrongly, and a call
#     name more than _CALL_WINDOW characters before its `(` is not recognised (stricter, never looser).
#   - a URL route is no read where a script is called: a word with a leading `/` behind the script file of
#     `python` (also `py`, `pythonw`, versioned), `node`, `deno run`, `bun [run]`, `tsx`, `ts-node`, `ruby`,
#     `php`, `perl`, `lua`, `bash`/`sh`/`zsh`/`dash`/`ksh`, behind the package of `npx`, `bunx`, `npm exec`/`x`,
#     `pnpm exec`/`dlx` or `yarn exec`/`dlx`, or behind a relative program (`./run.sh`, `./.venv/bin/python`) is
#     left out when its first segment names nothing (_script_arg_start). Not the script itself, not inline code
#     (`-c`, `-e`; behind a package any such option takes the exception away), not a word with `..`, `~`, a
#     variable, `%`, an expanding brace group (`{a,b}`, `{1..3}`; `{id}` is text), a drive, `file:` or a UNC
#     form, not the value of a file option (`-o`, `-vo`, `--output`, `--file`, `--config`, `--save-to` ... in
#     _FILE_OPTIONS and _FILE_OPTION_RE), and not a word whose first segment exists (`/etc`, `/usr`, `/home`).
#     On Windows one existing reading of the first segment is enough: the drive form (`/q/x` as `Q:`), a folder
#     of the drive of the base folder or of the process (a native program opens `/q/x` as `<drive>:/q/x`), a name
#     every POSIX root has, a folder of a Git for Windows root taken from its usual install places (no PATH
#     search). Inside `wsl` no route is left out: the check cannot see the distribution's `/`. A script that
#     reads or writes such a path itself stays invisible: `python x.py /api/users` may open `/api/users` if it
#     exists later, and a script call this list does not know, or one behind `sudo`/`env` that the shared command
#     reading does not look through, is read as before. `python -m pkg` is no script call here.
#   - heuristics against false alarms, all best effort: the program word, the text of `echo`/
#     `printf`, the value of `-m`/`--message`/`--body`/`--title`, URLs, the search pattern of
#     `grep`/`rg`, the script of `sed`/`awk`/`jq` and the value of `find -name` are not paths. A
#     path hidden behind one of those words goes unseen. The script of `sed` is the word behind `-e`/`--expression`,
#     `--expression=<script>` itself, the word behind a bundle of no-value short options that ends in `e` (`-ne`,
#     `-Ee`; not `-ie`, where `e` is the suffix of `-i`; _sed_script_positions), or else the first word that is no
#     option; every other word of the call is a file. A string literal that starts with `/` and holds a pattern
#     character (a backslash, `^ * + ? ( ) [ ] { } |`, a blank, a `$` that no letter, `_` or `{` follows; a `//` start
#     alone is none, `//nas/share` is a place) is no path in the inline code
#     of `python -c` or `node -e|-p`, and a word of that shape is none in the body of a heredoc with an unquoted
#     delimiter that `cat`, `tee`, `git` or `gh` reads (a body line with `$(` or a backtick, a heredoc a shell may read,
#     and a heredoc followed by a pipe or another command stay as they were): _is_pattern_text,
#     _without_pattern_words_in_text_heredocs. Not when the command line names a file API (_FILE_API_RE), where a
#     pattern is a glob or a path of its own; a file API the list does not know (a library reader that takes `//x`
#     or a glob) makes such a literal look harmless. A lone `/` is the root, except as the
#     operator of `expr`/`let`, inside `$((...))`/`((...))`, in a PowerShell expression, and as the
#     value of a delimiter option (`cut -d /`); on Windows a one-segment word such as `/c` or `/s`
#     is a switch; a statement that starts with a command name never holds a division (`gc $a / $X` reads the
#     root), one that starts with a variable, a number, a parenthesis, a type or a quote does. A write to a
#     drive-relative word with a variable (`C:$X`) is judged as the drive's root. A `file:` URL is not a URL here but the path it names (`file:///home/u/x` is
#     `/home/u/x`, `file://host/share/x` is `//host/share/x`, percent-decoded). The words of a
#     `for` loop are no paths when every use of the variable in the loop is the tail of a
#     `<scheme>://<host>` URL inside its literal body (`for p in /a /b; do curl "https://host$p"; done`).
#   - a tree with a hidden `.act-local/outside-allow/` staged inside the project and copied into the
#     project root as `dir/.` is not followed (only such a source from outside the project is, since a
#     copy inside the project is everyday work); nor are links (`ln -s`).
#   - the system temp directory is open as a whole: a project that itself lies in it sees its
#     neighbours as allowed (unlike the worker write scope, which carves that case out).
#   - shares command_words.py's, shell_targets.py's and powershell_targets.py's own limits for
#     tokenizing.

from __future__ import annotations

import fnmatch
import functools
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import unquote

import actlib

from .brace_expand import MAX_BRACE_RESULTS, expand_braces
from .command_parse import Parse, parse_for
from .command_words import _drop_escaping_backslashes, _join_substitutions, _strip_command_prefix
from .inline_code import mentions_interpreter
from .common import _TOOL_PATH_FIELDS, _check_mode, _note_hit, _shell_command, _target_class
from .powershell_targets import (
    _extract_ps_command_flag, _is_unplaced_target,
    _unplaced_reason,
)
from .secret_read import (
    _GREP_FAMILY,
    _GREP_VALUE_LONG,
    _GREP_VALUE_SHORT,
    _HOME_TOKEN_RE,
    _INTERPRETERS,
    _LITERAL_RE,
    _candidate_words,
    _grep_pattern_index,
)
from .shell_targets import (
    _GIT_WRITES_WORKER_SCOPE,
    _RESERVED_PREFIXES,
    _SEPARATOR_OPS,
    _SHELL_NAMES,
    _ansi_c_unquote,
    _collect_dq_expansion,
    _command_name,
    _heredoc_may_feed_shell,
    _join_line_continuations,
    _line_mode_tokens,
    _operands,
    _resolve_path,
    _shell_tokens,
    _to_native_path,
    _WRAPPER_COMMANDS,
    _WSL_MOUNT_RE,
    _wsl_command_line,
    _wsl_native_word,
)
from .write_scope import _external_directories, _read_json_object, _system_temp_roots

__all__ = ["check_outside_root"]

# Environment variable that overrides `outside-root` for one run (block | warn | off).
_ENV_OVERRIDE = "ACT_OUTSIDE_ROOT"
_ENTRY_TTL = timedelta(hours=24)
_MARKER_PARTS = (".act-local", "outside-allow")
_MARKER_FILE = "adopt.json"
_MAX_BASES = 8  # directories one command may run in; more is unknown and refused (_Judge.capped)
# More `cd`-like statements than this and the shared write-target scanners are not run (see _shell_findings).
_MAX_CD_FOR_TARGET_SCAN = 150
_CD_WORD_RE = re.compile(r"(?<![\w./-])(?:cd|chdir|pushd|set-location|sl|push-location)(?![\w./-])", re.IGNORECASE)
# A path with more segments than this is not resolved (the walk costs a file system call per segment) and the call
# is refused as unknown (_UnknownPath).
_MAX_RESOLVE_SEGMENTS = 200  # above the most a chain of _MAX_CD_FOR_TARGET_SCAN directory changes reaches


class _UnknownPath(ValueError):
    """A path the check does not follow to the end (_MAX_RESOLVE_SEGMENTS)."""
# A key that no real directory key can contain: a POSIX-rooted path on Windows has no drive, so it
# lies outside every place without being comparable to one.
_POSIX_PREFIX = "\0posix:"

_PS_ASSIGN_RE = re.compile(r"^\$\w+$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_UNC_RE = re.compile(r"^(?:\\\\|//)[^\\/\s]+[\\/]+[^\\/\s]")
_URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+://")
# Two or more forward slashes and nothing else (`//`, `///`). As a word of its own that is the file
# system root, as on a POSIX system (`ls //`), and is read like `/`; as a fragment of text (a string
# literal of inline code, a floor division, a separator in a pattern) it is never a place. Only
# `//host/share` with a segment is a UNC path (`_UNC_RE`).
_ONLY_SLASHES_RE = re.compile(r"^/{2,}$")
# One or more forward slashes and nothing else: the same word with a single `/` included. A division
# or a separator in the `-c` text of a language interpreter (`python -c "print(7 / 2)"`) is such a word.
_BARE_SLASHES_RE = re.compile(r"^/+$")
# A `file:` URL names a local path: `file:///home/u/x`, `file:///C:/x`, `file://C:/x`, `file://host/share/x`
# (see `_file_url_path`); one slash (`file:/x`) too.
_FILE_URL_RE = re.compile(r"^file:/", re.IGNORECASE)
_DRIVE_ONLY_RE = re.compile(r"^[A-Za-z]:$")
# A drive letter, a colon and then a variable, no slash (`C:$X`, `C:${X}`, `C:$env:X`): the current folder of
# that drive plus the value, a place the text does not show. Another colon later in the word (`s:$HOME:x:`)
# makes it text, not a path. More path may follow the variable (`C:$X/a.txt`): still the drive's current folder.
_DRIVE_RELATIVE_DYNAMIC_RE = re.compile(r"^[A-Za-z]:\$(?:env:)?[^\\/\s:]*(?:[\\/][^\s:]*)?$", re.IGNORECASE)
_URL_DRIVE_PATH_RE = re.compile(r"^/[A-Za-z]:(?:[\\/]|$)")
_DYNAMIC_RE = re.compile(r"[$`{]|%[A-Za-z_][A-Za-z0-9_]*%")
# (`//ve` is how Git Bash spells the Windows switch `/ve`, so that it is not turned into a path.)
_SWITCH_RE = re.compile(r"^/{1,2}[A-Za-z?][A-Za-z0-9:?=,+-]*$")
# A shell word that begins with an environment variable, in the form its own shell expands: `$NAME` and `${NAME}` in
# Bash, `$env:NAME` and `${env:NAME}` in PowerShell, `%NAME%` in the text of `cmd /c` (_expand_leading_variable).
_BASH_VARIABLE_RE = re.compile(r"^(?:\$\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)\}|\$(?P<plain>[A-Za-z_][A-Za-z0-9_]*))")
_POWERSHELL_VARIABLE_RE = re.compile(
    r"^\$(?:\{env:(?P<braced>[A-Za-z_][A-Za-z0-9_]*)\}|env:(?P<plain>[A-Za-z_][A-Za-z0-9_]*))", re.IGNORECASE,
)
_CMD_VARIABLE_RE = re.compile(r"^%(?P<plain>[A-Za-z_][A-Za-z0-9_]*)%")
_GLOB_CHARS = "*?["
_SEGMENT_SPLIT_RE = re.compile(r"[\\/]")

# Commands whose arguments are text, not files.
_TEXT_COMMANDS = frozenset({
    "echo", "printf", "write-host", "write-output", "write-error", "write-warning", "write-verbose",
    "write-information",
})
# Options whose next word (or `=` value) is free text: a commit message, a PR title.
_MESSAGE_FLAGS = frozenset({
    "-m", "--message", "--body", "--title", "--subject", "--description", "--notes", "-message",
    "-body", "-title",
})
_GREP_LIKE = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack"})
_EXPRESSION_COMMANDS = _GREP_LIKE | {"sed", "awk", "gawk", "mawk"}
_EXPRESSION_FLAGS = frozenset({"-e", "--regexp", "--expression"})
_SCRIPT_COMMANDS = frozenset({"sed", "awk", "gawk", "mawk", "jq", "yq"})
_SCRIPT_FLAGS = frozenset({"-e", "-f", "--expression", "--file"})
# The long options of a grep-like program whose attached value (`--regexp=<v>`) is the search expression, and the
# value options a program word may carry in front of the `grep` of `git grep`.
_EXPRESSION_ATTACHED = frozenset({"--regexp", "--expression"})
_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"})
# The one script of the project that sends feedback: its `--text` value is free text (a path, a message).
_FEEDBACK_SCRIPT_RE = re.compile(r"^(?:\.[/\\])?\.act[/\\]scripts[/\\]feedback\.py$")
_FIND_VALUE_FLAGS = frozenset({
    "-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex", "-lname",
    "-ilname",
})
_SELECT_STRING = frozenset({"select-string", "sls"})
_CD_NAMES = frozenset({"cd", "chdir", "pushd", "set-location", "sl", "push-location"})


@dataclass
class _Places:
    """The directories a call may reach, as comparison keys (see `_key`): `writable` ones for read
    and write, `readonly` ones for reading only."""

    writable: list[str] = field(default_factory=list)
    readonly: list[str] = field(default_factory=list)
    # Entries with glob characters (`outside-root-allow`): (compiled pattern, read-only).
    patterns: list[tuple[re.Pattern, bool]] = field(default_factory=list)
    # The places the owner or the project opened, as written for a refusal message (project root, `outside-root-allow`
    # entries, `permissions.additionalDirectories`): (text with forward slashes, read-only). No built-in place.
    named: list[tuple[str, bool]] = field(default_factory=list)

    def add_named(self, text: str, read_only: bool = False) -> None:
        if text.startswith(_POSIX_PREFIX):  # a POSIX-rooted entry on Windows: shown as written, without the mark
            text = text[len(_POSIX_PREFIX):]
        item = (_forward(text).rstrip("/") or "/", read_only)
        if item not in self.named:
            self.named.append(item)

    def add(self, key: Optional[str], read_only: bool = False) -> None:
        if not key:
            return
        target = self.readonly if read_only else self.writable
        if key not in target:
            target.append(key)

    def add_pattern(self, pattern: re.Pattern, read_only: bool = False) -> None:
        self.patterns.append((pattern, read_only))

    def allows(self, key: str, write: bool) -> bool:
        if any(_under(key, base) for base in self.writable):
            return True
        if not write and any(_under(key, base) for base in self.readonly):
            return True
        return any(
            (not write or not read_only) and _pattern_hits(pattern, key) for pattern, read_only in self.patterns
        )


@dataclass
class _Finding:
    raw: str
    key: str
    write: bool
    shown: str
    lock: bool = False
    typed: str = ""  # the brace word as typed, when `raw` is one of the words it expands to


def _key(path: object) -> str:
    """`path` as a comparison key: platform case rules applied, no trailing separator."""
    text = os.path.normcase(str(path))
    return text.rstrip("\\/") or text


def _under(key: str, base: str) -> bool:
    return key == base or key.startswith(base + os.sep) or key.startswith(base + "/")


def _forward(key: str) -> str:
    return key.replace("\\", "/")


def _pattern_hits(pattern: re.Pattern, key: str) -> bool:
    """True when the entry pattern matches `key` itself or one of its parent directories (a pattern
    names a place, and everything below the place is open)."""
    text = _forward(key)
    while True:
        if pattern.fullmatch(text):
            return True
        cut = text.rfind("/")
        if cut <= 0:
            return False
        text = text[:cut]


def _glob_regex(pattern: str) -> re.Pattern:
    """A forward-slash glob as a regular expression: `*` and `?` stay inside one path segment, `**`
    crosses segments, `[...]` is a character class."""
    out: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if pattern.startswith("**", index):
            out.append(".*")
            index += 2
            continue
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif char == "[" and "]" in pattern[index + 2:]:
            end = pattern.index("]", index + 2)
            body = pattern[index + 1:end]
            out.append("[" + ("^" + body[1:] if body.startswith("!") else body).replace("\\", "\\\\") + "]")
            index = end
        else:
            out.append(re.escape(char))
        index += 1
    return re.compile("".join(out), re.IGNORECASE if os.name == "nt" else 0)


def _home() -> Optional[str]:
    try:
        return str(Path.home())
    except (RuntimeError, OSError, KeyError):
        return None


def _cut_glob(text: str) -> str:
    """The literal directory prefix of a path with glob characters (`D:/x/*.py` -> `D:/x/`); the
    text itself without any; empty when the glob starts the path."""
    positions = [text.find(char) for char in _GLOB_CHARS if char in text]
    if not positions:
        return text
    prefix = text[: min(positions)]
    cut = max(prefix.rfind("/"), prefix.rfind("\\"))
    return prefix[: cut + 1] if cut >= 0 else ""


def _dynamic_prefix(text: str) -> str:
    """The literal directory prefix of a shell word before its first expansion (`D:/x/$v/y` ->
    `D:/x/`, `/usr/bin:$PATH` -> empty): what the shell leaves of the word is known only up to
    there. A POSIX-rooted word with a `:` in it is a search-path list (`PATH`), no single path."""
    if text[:1] == "/" and text[1:2] != "/" and ":" in text:
        return ""  # `/usr/bin:/bin`, `/usr/bin:$PATH`
    match = _DYNAMIC_RE.search(text)
    if not match:
        return text
    prefix = text[: match.start()]
    cut = max(prefix.rfind("/"), prefix.rfind("\\"))
    prefix = prefix[: cut + 1] if cut >= 0 else ""
    return "" if prefix.strip("/\\") == "" else prefix


def _expand_leading_variable(
    raw: str, live: Optional[str] = None, bash: bool = True, cmd_text: bool = False,
) -> Optional[str]:
    """`raw` with the variable it begins with replaced by that variable's value in the environment of this hook
    (`$X/a` -> `/etc/a`), or None. Only the form the shell of the word expands to an environment variable counts: in
    the text of `cmd /c` (`cmd_text`) `%NAME%` and nothing else; in Bash (`bash`, the Bash tool) `$NAME` and `${NAME}`
    with exactly that name, never `$_` (the last argument of the previous command), and on Windows, where the
    environment ignores case, only a name in capitals (`$path` is a shell variable, not `PATH`); in PowerShell
    `$env:NAME` and `${env:NAME}` (`$name` is a session variable, `$_` the pipeline object). A word with another form,
    a variable without a value or with an empty one, a home token (`$HOME`, `%USERPROFILE%`: _resolve_text resolves
    those itself), or one where `live` (the marks of the shell word, see _Word) says the `$` stood in single quotes or
    was escaped, is no match. What follows the variable stays as typed, so a second variable in it is cut off later
    (_dynamic_prefix). The value is the hook's, not the shell's: a variable the same command sets itself is not
    known here."""
    text = raw.strip().strip("'\"")
    pattern = _CMD_VARIABLE_RE if cmd_text else _BASH_VARIABLE_RE if bash else _POWERSHELL_VARIABLE_RE
    match = pattern.match(text)
    if not match or _HOME_TOKEN_RE.match(text):
        return None
    if text == raw and live is not None and len(live) == len(raw) and any(mark != "L" for mark in live[:match.end()]):
        return None
    name = match.group("plain") if cmd_text else (match.group("braced") or match.group("plain"))
    if bash and not cmd_text and (name == "_" or (sys.platform == "win32" and name != name.upper())):
        return None
    value = os.environ.get(name, "")
    return value + text[match.end():] if value.strip() else None


def _collapse_dotdot(text: str) -> str:
    """`text` with its `.` and `..` segments cut out purely as text, the way Windows and Node do for a
    path they never expand (`D:/x/{y}/../a` -> `D:/x/a`); the drive or UNC prefix stays as it is."""
    match = re.match(r"^(?:[A-Za-z]:)?(?:[\\/]{1,2})?", text)
    prefix = match.group(0) if match else ""
    parts = _SEGMENT_SPLIT_RE.split(text[len(prefix):])
    rooted = prefix[-1:] in ("/", "\\")
    if len(prefix) == 2 and prefix[1] != ":" and len(parts) >= 2:
        prefix += parts[0] + "/" + parts[1] + "/"  # UNC: host and share stay put
        parts = parts[2:]
    stack: list[str] = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if stack and stack[-1] != "..":
                stack.pop()
            elif not rooted:
                stack.append(part)
            continue
        stack.append(part)
    return prefix + "/".join(stack)


def _file_url_path(text: str) -> str:
    """A `file:` URL as the path it names, percent-decoded: `file:///home/u/x` -> `/home/u/x`,
    `file:///C:/x` and `file://C:/x` -> `C:/x`, `file://host/share/x` -> `//host/share/x` (a UNC path;
    an empty host and `localhost` are this machine). Any other text is returned as it is."""
    if not _FILE_URL_RE.match(text):
        return text
    rest = text[len("file:"):]
    for mark in ("?", "#"):  # a query and a fragment are no part of the path
        rest = rest.split(mark, 1)[0]
    if rest.startswith("//"):
        rest = rest[2:]
        cut = rest.find("/")
        host, rest = (rest, "") if cut < 0 else (rest[:cut], rest[cut:])
        if _DRIVE_ONLY_RE.match(host):
            rest = host + rest  # `file://C:/x`
        elif host and host.lower() != "localhost":
            rest = "//" + host + rest
    if _URL_DRIVE_PATH_RE.match(rest):
        rest = rest[1:]  # `/C:/x`
    return unquote(rest, errors="replace").split("\x00", 1)[0] or text  # a NUL ends the name


def _strip_stream(text: str) -> str:
    """On Windows a `:name` after the file name (`f.json:zone`, `f.json::$DATA`) is an NTFS data stream
    of the same file: cut it off, so the file is judged as itself. A drive letter's colon stays; a
    POSIX-rooted word is left alone."""
    if sys.platform != "win32" or (text[:1] in ("/", "\\") and not _UNC_RE.match(text)):
        return text
    drive = 2 if re.match(r"^[A-Za-z]:", text) else 0
    cut = text.find(":", drive)
    return text if cut < 0 else text[:cut]


def _resolve_text(raw: str, base: Optional[str], bash: bool, mode: str = "shell") -> Optional[str]:
    """`raw` as one absolute, resolved path text (a pseudo text for a POSIX-rooted path on Windows),
    or None where it cannot be known (a variable, a relative path with no base) or is no file (the
    null device, a switch). `mode` says who reads the word: "shell" expands it (a word with a variable
    or command substitution counts up to its literal prefix, a glob up to its literal directory),
    "file" is the path of a file tool, which expands nothing (taken literally, `..` collapsed as
    text), "glob" is the pattern of Glob or Grep (globs cut, nothing else expanded)."""
    text = raw.strip().strip("'\"")
    if not text or "\0" in text:
        return None
    if _ONLY_SLASHES_RE.match(text):
        text = "/"  # a word of its own, not a fragment of text: the root, as `/` is
    if mode == "file":
        if text == "~" or text.startswith(("~/", "~\\")):
            home = _home()
            if home is None:
                return None
            text = home + text[1:]
    else:
        match = _HOME_TOKEN_RE.match(text)
        if match:
            home = _home()
            if home is None:
                return None
            text = home + text[match.end():]
        elif text.startswith("~"):
            return None  # `~user`: not knowable here
    text = _file_url_path(text)
    if chr(0) in text:
        return None  # a decoded %00
    # The native drive form first (`/d/x`, the extended-length `\\?\D:\x`, the admin share
    # `\\localhost\C$\x`): the prefix holds a `?` that the glob cut below would take for a wildcard,
    # the share a `$` that the dynamic cut would.
    text = _to_native_path(text)
    if mode == "shell" and _DRIVE_RELATIVE_DYNAMIC_RE.match(text):
        text = text[:2] + "/"  # the folder of the drive is unknown: anything on the drive, as `C:/$X` is
    if mode == "shell":
        text = _dynamic_prefix(text)
    if mode != "file":
        text = _cut_glob(text)
    elif ".." in _SEGMENT_SPLIT_RE.split(text):
        text = _collapse_dotdot(text)
    text = _strip_stream(text)
    if not text:
        return None
    if text == "/dev" or text.startswith("/dev/"):
        return None
    if sys.platform == "win32" and text[0] in "/\\" and not _UNC_RE.match(text):
        # No drive form: a path of the POSIX side.
        if bash and (text == "/tmp" or text.startswith("/tmp/")):
            roots = _system_temp_roots()
            if not roots:
                return None
            text = str(roots[0]) + text[4:]
        elif _SWITCH_RE.match(text):
            return None
        else:
            return _POSIX_PREFIX + text
    candidate = text if os.path.isabs(text) else (os.path.join(base, text) if base else None)
    if candidate and len(_SEGMENT_SPLIT_RE.split(candidate)) > _MAX_RESOLVE_SEGMENTS:
        # Resolving walks every segment of the path and costs O(depth) file system calls; a chain of
        # `cd sub &&` a thousand times makes that quadratic. Far past any real directory depth the
        # path is unknown, and so is what the command touches.
        raise _UnknownPath(f"a path with more than {_MAX_RESOLVE_SEGMENTS} segments")
    resolved = _resolve_path(text, base)
    return str(resolved) if resolved is not None else None


def _resolve_key(raw: str, base: Optional[str], bash: bool, mode: str = "shell") -> Optional[str]:
    text = _resolve_text(raw, base, bash, mode)
    return _key(text) if text else None


def _looks_like_path(candidate: str, strict: bool = False, variables: Optional[tuple[bool, bool]] = None) -> bool:
    """True when a command word names a place on its own: a home token, a drive letter, a UNC or
    rooted path, or (not `strict`) a relative path with a `..` segment. A URL is no path. `variables` is
    `(bash, cmd_text)` of the shell the word belongs to: with it, a word that begins with an environment variable
    in that shell's form counts too (_expand_leading_variable)."""
    text = candidate.strip().strip("'\"")
    if text == "~":
        return True
    if text == "/" and not strict:
        return True  # a shell word of its own (`ls /`) is the root, as `//` is; in a text literal it is not
    if _FILE_URL_RE.match(text):
        return True  # a `file:` URL is a local path (curl, git and others read it)
    if len(text) < 2 or _URL_RE.match(text) or (strict and _ONLY_SLASHES_RE.match(text)):
        return False
    if _HOME_TOKEN_RE.match(text) or _DRIVE_RE.match(text) or _UNC_RE.match(text):
        return True
    if text[0] == "/":
        return True
    if strict:
        return False
    if variables is not None and _expand_leading_variable(text, None, *variables) is not None:
        return True  # `$X/a` with X set in the environment of this hook: judged as the path it expands to (judge)
    if _DRIVE_RELATIVE_DYNAMIC_RE.match(text):
        return True  # `C:$X`: the folder of a drive plus a variable, resolved as the drive's root (_resolve_text)
    return ".." in _SEGMENT_SPLIT_RE.split(text)


def _is_rooted(text: str) -> bool:
    stripped = text.strip().strip("'\"")
    return bool(
        _HOME_TOKEN_RE.match(stripped) or _DRIVE_RE.match(stripped) or _UNC_RE.match(stripped)
        or stripped[:1] in ("/", "\\")
    )


# --- allowed places ----------------------------------------------------------------------------

def _claude_dirs() -> list[Path]:
    dirs: list[Path] = []
    configured = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    if configured:
        dirs.append(Path(configured))
    home = _home()
    if home:
        dirs.append(Path(home) / ".claude")
    return dirs


def _parse_created(value: object) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _marker_dir(root: Path) -> Path:
    return root.joinpath(*_MARKER_PARTS)


def _too_broad(target_text: str, root: Path) -> bool:
    """True for a marker target that would open far more than one project: a drive root, `/`, a UNC
    share root, the home directory or any directory above it, the project root or any directory above
    it. Such a marker counts as broken."""
    if target_text.startswith(_POSIX_PREFIX):
        return target_text[len(_POSIX_PREFIX):].strip("/\\") == ""
    key = _key(target_text)
    if Path(target_text).parent == Path(target_text):
        return True
    for guarded in (str(root), _home()):
        guarded_key = _resolve_key(guarded, None, False) if guarded else None
        if guarded_key and _under(guarded_key, key):
            return True
    return False


def _marker_target(root: Path) -> Optional[str]:
    """The folder the act-adopt marker opens, or None for a missing, malformed, expired or too broad
    marker."""
    data = _read_json_object(_marker_dir(root) / _MARKER_FILE)
    if data is None:
        return None
    target, created = data.get("target"), _parse_created(data.get("created"))
    if not isinstance(target, str) or not target.strip() or created is None:
        return None
    now = datetime.now(timezone.utc)
    if created > now + timedelta(minutes=5) or now - created >= _ENTRY_TTL:
        return None
    if not _is_rooted(target) or target.strip().startswith("~"):
        return None
    text = _resolve_text(target, None, False)
    if not text or _too_broad(text, root):
        return None
    return _key(text)


def _is_absolute_form(part: str) -> bool:
    """True for an entry written as an absolute path: a drive path in either slash style (`D:\\x`,
    `D:/x`) or a POSIX-rooted one (`/opt/x`; on Windows the Git-Bash `/d/x` too). A UNC share
    (`//host/share`), `~`, a drive-relative `D:x` and a relative path are not."""
    return bool(_DRIVE_RE.match(part)) or (part[:1] == "/" and part[1:2] != "/")


# Program-folder entry, what the check does with it: the path is judged as resolved (`..` cut out), so a sibling
# folder that shares the name prefix (`Browser-old` next to `Browser`), the parent folder and a path that leaves the
# folder through `..` stay refused. An entry written as a `file:` URL or as `//localhost/C$/` is not recognised as
# absolute and is ignored. "Starting" is what the check sees of a program: the program word of a command is no path
# (`"D:/Program Files/Browser/browser.exe" --headless` needs no entry), but a `cd` into the folder, a path argument
# or a wrapper (`xvfb-run`, `Start-Process`, `bash -c`) does; what the started program writes itself is invisible.
# A relative path, `~`, a glob entry, a UNC share and an absolute path inside the project or the home directory keep
# their own behaviour (the last two are writable).
def _program_folder_entry(part: str, key: str, root: Path) -> bool:
    """True when the entry (no glob characters, already resolved to `key`) is exactly the program-folder
    form: written as an absolute path, and lying neither in the project nor in the home directory
    (those have their own forms). Such an entry is read-only, like one with ` (read)` behind it: meant
    for reading and starting a program. Judged on the resolved key, so `D:/prog/../other` counts as
    `D:/other`."""
    if not _is_absolute_form(part):
        return False
    root_key = _resolve_key(str(root), None, False)
    if root_key and _under(key, root_key):
        return False
    home = _home()
    home_key = _resolve_key(home, None, False) if home else None
    return not (home_key and _under(key, home_key))


def _allow_entries(value: str, root: Path) -> list[tuple[str, bool, bool, str]]:
    """The (key or glob regex source, read-only, is a pattern, text to show) tuples of the `outside-root-allow`
    value: `none` or empty = nothing. An entry with glob characters opens only what its pattern hits
    (`../zone/o*` the folders of `zone` that start with `o`, never `zone` itself). An entry that is an
    absolute path outside the project and the home directory is read-only whatever follows it (see
    `_program_folder_entry`)."""
    text = value.strip().strip("`").strip()
    if not text or text.lower() == "none":
        return []
    entries: list[tuple[str, bool, bool, str]] = []
    for part in text.split(","):
        part = part.strip().strip("`").strip()
        read_only = False
        match = re.search(r"\s*\(read\)\s*$", part, re.IGNORECASE)
        if match:
            read_only = True
            part = part[: match.start()].strip()
        part = part.strip("`'\" ")
        if not part or _FILE_URL_RE.match(part):
            continue  # a `file:` URL is no entry (it names no place relative to the project)
        if any(char in part for char in _GLOB_CHARS):
            directory = _cut_glob(part)
            base = _resolve_key(directory or ".", str(root), False, "file")
            if base:
                entries.append((_forward(base).rstrip("/") + "/" + _forward(os.path.normcase(part[len(directory):])),
                                read_only, True, part))
            continue
        resolved = _resolve_text(part, str(root), False, "file")
        key = _key(resolved) if resolved else None
        if key:
            entries.append((key, read_only or _program_folder_entry(part, key, root), False, resolved or part))
    return entries


def _build_places(root: Path, payload: dict, config: dict) -> _Places:
    places = _Places()
    places.add(_resolve_key(str(root), None, False))
    places.add_named(str(root))
    external: list[Path] = []
    try:
        for directory in _external_directories(root):
            places.add(_key(directory))
            external.append(directory)
    except Exception:  # noqa: BLE001 - a broken settings file opens nothing, it breaks nothing
        pass
    for temp_root in _system_temp_roots():
        places.add(_key(temp_root))
    scratchpad = payload.get("scratchpad_dir")
    if isinstance(scratchpad, str) and scratchpad.strip():
        places.add(_resolve_key(scratchpad, None, False))
    for claude in _claude_dirs():
        for name in ("plugins", "skills"):
            places.add(_resolve_key(str(claude / name), None, False), read_only=True)
        # Plan mode writes its plan file here.
        places.add(_resolve_key(str(claude / "plans"), None, False))
    transcript = payload.get("transcript_path")
    if isinstance(transcript, str) and transcript.strip():
        resolved = _resolve_key(transcript, None, False)
        for claude in _claude_dirs():
            projects = _resolve_key(str(claude / "projects"), None, False)
            if resolved and projects and _under(resolved, projects) and resolved != projects:
                rest = resolved[len(projects):].lstrip("\\/")
                first, separator, _ = rest.partition(os.sep)
                if first and separator:  # a file inside the project folder, not the folder itself
                    places.add(projects + os.sep + first)
    places.add(_marker_target(root))
    for key, read_only, is_pattern, shown in _allow_entries(str(config.get("outside-root-allow", "")), root):
        if is_pattern:
            places.add_pattern(_glob_regex(key), read_only)
        else:
            places.add(key, read_only=read_only)
        places.add_named(shown, read_only)
    for directory in external:
        places.add_named(str(directory))
    return places


# --- judging paths -----------------------------------------------------------------------------

def _reads_nothing(raw: str, text: str, base: Optional[str], bash: bool, mode: str) -> bool:
    """True for a read that the command text does not show to reach anything: a shell word with a variable or
    substitution (its place is unknown), or a path that does not exist on the disk (`/contacts.json`,
    `D:/dev/x/tests/typo.ts`, `C:/nothing/x`: a URL route or a mistyped file, there is nothing to read, even when a
    parent folder exists; on Windows a POSIX-rooted word counts as existing when one reading of its first segment
    does, _root_entry_exists, deeper than that nothing is looked up). A write is never judged this way: it can
    create the place."""
    if _UNC_RE.match(raw.strip().strip("'\"")):
        return False  # a UNC path (`//localhost/C$/x` is the admin share, no variable) is never looked up
    if mode == "shell" and _DYNAMIC_RE.search(raw):
        return True
    if text.startswith(_POSIX_PREFIX):
        return not _root_entry_exists(text[len(_POSIX_PREFIX):].lstrip("/").split("/", 1)[0], base, bash)
    if text.startswith(("\\\\", "//")):
        return False  # a UNC path is never looked up (the host may hang): judged as written
    return not os.path.lexists(text)


# A brace range `{1..3}`, `{01..10}`, `{a..e}`, `{1..10..2}` (the whole group), and the brackets that stand in for
# a group the shell leaves as text while the others are expanded.
_BRACE_RANGE_RE = re.compile(r"\{(-?\d+|[A-Za-z])\.\.(-?\d+|[A-Za-z])(?:\.\.(-?\d+))?\}")
_BRACE_TEXT_GROUP_RE = re.compile(r"\{([^{},]*)\}")
_BRACE_OPEN, _BRACE_CLOSE = "\x01", "\x02"


def _range_items(match: "re.Match[str]") -> Optional[list[str]]:
    """The words a brace range stands for, or None for a range that is no valid one (`{a..5}`, `{A..a}`) or longer
    than the brace limit."""
    start, end, step_text = match.group(1), match.group(2), match.group(3)
    if max(len(start), len(end), len(step_text or "")) > 18:
        return None  # a number of that size is no list the check builds (and `int` refuses very long digit runs)
    step = abs(int(step_text)) or 1 if step_text else 1
    if start.lstrip("-").isdigit() != end.lstrip("-").isdigit():
        return None
    if start.lstrip("-").isdigit():
        first, last = int(start), int(end)
        if abs(last - first) // step + 1 >= MAX_BRACE_RESULTS:
            return None  # counted before anything is built: `{1..100000000}` costs no list
        width = max(len(start), len(end)) if any(len(part.lstrip("-")) > 1 and part.lstrip("-")[0] == "0" for part in (start, end)) else 0
        numbers = range(first, last + 1, step) if first <= last else range(first, last - 1, -step)
        items = [str(number).zfill(width) if width else str(number) for number in numbers]
    else:
        if start.isupper() != end.isupper():
            return None
        first, last = ord(start), ord(end)
        if abs(last - first) // step + 1 >= MAX_BRACE_RESULTS:
            return None
        letters = range(first, last + 1, step) if first <= last else range(first, last - 1, -step)
        items = [chr(code) for code in letters]
    return items


def _brace_variants(raw: str, live: Optional[str] = None) -> Optional[list[str]]:
    """The words a shell word with a brace expansion (`{a,b}`, `{1..3}`, nested) stands for, expanded with
    expand_braces; None where it has none: no group with a comma or a range (`{id}` and `{}` are text), a brace or
    comma the lexer saw quoted or escaped, a range that is no valid one, or an expansion over the helper's limit
    (that stays as it was). `live` says which characters of the word the shell acts on (shell_targets._Word.live;
    taken from `raw` when it has it): a word whose quoting is not known is expanded as bash would an unquoted
    one."""
    text = str(raw)
    if "{" not in text:
        return None
    if live is None:
        live = getattr(raw, "live", None)
    if live is not None and len(live) == len(text) and any(
        char in "{},." and mark != "L" for char, mark in zip(text, live)
    ):
        return None
    failed = False

    def listed(match: "re.Match[str]") -> str:
        nonlocal failed
        items = _range_items(match)
        if items is None:
            failed = True
            return match.group(0)
        return "{" + ",".join(items) + "}" if len(items) > 1 else (items[0] if items else "")

    text = _BRACE_RANGE_RE.sub(listed, text)
    if failed:
        return None
    while True:
        marked = _BRACE_TEXT_GROUP_RE.sub(lambda match: _BRACE_OPEN + match.group(1) + _BRACE_CLOSE, text)
        if marked == text:
            break
        text = marked
    variants = expand_braces(text)
    if len(variants) >= MAX_BRACE_RESULTS or variants == [text]:
        return None
    return [variant.replace(_BRACE_OPEN, "{").replace(_BRACE_CLOSE, "}") for variant in variants]


class _Judge:
    """Collects the findings of one call."""

    def __init__(self, root: Path, places: _Places, bash: bool) -> None:
        self.places = places
        self.bash = bash
        self.lock_dir = str(_marker_dir(root))
        self.lock_key = _key(_marker_dir(root))
        self.lock_parent_key = _key(_marker_dir(root).parent)
        self.root_key = _resolve_key(str(root), None, False) or _key(root)
        self.found: list[_Finding] = []
        # Reasons why a shell command was not looked at in full (a scanner raised, the command is longer than the
        # scanners follow): the call is refused for them, see check_outside_root.
        self.unchecked: list[str] = []
        # True while the text after `cmd /c` is scanned: the one place where `%NAME%` is a variable.
        self.cmd_text = False

    def capped(self, bases: list) -> list:
        """The directories a command may run in, at most _MAX_BASES; more is unknown and refuses the call."""
        if len(bases) > _MAX_BASES:
            reason = f"it may run in more than {_MAX_BASES} different directories"
            if reason not in self.unchecked:
                self.unchecked.append(reason)
        return bases[:_MAX_BASES]

    def judge(
        self, raw: str, write: bool, bases: list[Optional[str]], mode: str = "shell", expand: bool = True,
        live: Optional[str] = None, typed: str = "",
    ) -> None:
        if expand and mode == "shell" and self.bash:
            # A brace expansion is judged as every word it stands for, besides the word itself (its literal
            # prefix, as before): `cat /x/{a,b}.txt` reads `/x/a.txt` and `/x/b.txt`. `expand` is off for the
            # value of an assignment in front of a command, which bash leaves as typed.
            for variant in _brace_variants(raw, live) or ():
                self.judge(variant, write, bases, mode, expand=False, typed=str(raw))
        keys: list[str] = []
        texts: list[str] = []
        # A word that begins with a variable the hook's environment has a value for is judged as the path it
        # expands to; without a value (or in a file tool's path, which expands nothing) it counts as before.
        expanded = _expand_leading_variable(raw, live, self.bash, self.cmd_text) if mode == "shell" else None
        subject = raw if expanded is None else expanded
        try:
            for base in self.capped(bases or [None]):
                text = _resolve_text(subject, base, self.bash, mode)
                if text and not (not write and _reads_nothing(subject, text, base, self.bash, mode)):
                    keys.append(_key(text))
                    texts.append(text)
        except _UnknownPath as unknown:
            self.unchecked.append(f"it holds {unknown}, more than the check follows")
            return
        if not keys:
            return
        locked = write and any(_under(key, self.lock_key) for key in keys)
        if not locked and any(self.places.allows(key, write) for key in keys):
            return
        self._add(raw, keys[0], texts[0], write, locked, typed)

    def scanner_failed(self, exc: Exception) -> None:
        """A scanner raised on this command: what it would have found is unknown, so the call counts as not checked."""
        reason = (
            f"it holds {exc}, more than the check follows" if isinstance(exc, _UnknownPath)
            else f"a scanner of the check failed on it ({type(exc).__name__})"
        )
        if reason not in self.unchecked:
            self.unchecked.append(reason)

    def lock(self, raw: str, text: str) -> None:
        """A write that can create the marker folder (a copy, an unpacking or a sync into one of its
        parents): a finding whatever the place says."""
        self._add(raw, _key(text), text, True, True)

    def _add(self, raw: str, key: str, text: str, write: bool, locked: bool, typed: str = "") -> None:
        for existing in self.found:
            if existing.key == key:
                existing.write = existing.write or write
                existing.lock = existing.lock or locked
                return
        shown = text.replace("\\", "/")
        if shown.startswith(_POSIX_PREFIX):
            shown = shown[len(_POSIX_PREFIX):]
        self.found.append(_Finding(str(raw).strip().strip("'\""), key, write, shown, locked, typed.strip().strip("'\"")))

    def is_parent_of_lock(self, key: str) -> bool:
        return key != self.lock_key and _under(self.lock_key, key)


def _tool_path(judge: _Judge, value: object, write: bool, bases: list[Optional[str]], mode: str = "file") -> None:
    if isinstance(value, str) and value.strip():
        judge.judge(value, write, bases, mode)


def _tool_pattern(judge: _Judge, value: object, bases: list[Optional[str]]) -> None:
    """The glob of Grep or the pattern of Glob: judged per brace alternative (`{D:/x,y}/*`), when the
    alternative names a place on its own."""
    if not isinstance(value, str):
        return
    for variant in expand_braces(value):
        if _looks_like_path(variant):
            judge.judge(variant, False, bases, "glob")


def _file_tool_findings(judge: _Judge, payload: dict, cwd: str) -> None:
    # The file tools expand nothing: `$x`, `{a,b}` and `%X%` in a path are plain characters (and
    # Windows and Node cut `x/..` out of `{y}/../a` as text), so the path is taken literally.
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return
    bases: list[Optional[str]] = [cwd]
    if tool == "Read":
        _tool_path(judge, tool_input.get("file_path"), False, bases)
    elif tool == "NotebookRead":
        _tool_path(judge, tool_input.get("notebook_path"), False, bases)
    elif tool in _TOOL_PATH_FIELDS:
        for name in _TOOL_PATH_FIELDS[tool]:
            _tool_path(judge, tool_input.get(name), True, bases)
    elif tool in ("Grep", "Glob"):
        _tool_path(judge, tool_input.get("path"), False, bases)
        _tool_pattern(judge, tool_input.get("glob" if tool == "Grep" else "pattern"), bases)


# --- shell commands ----------------------------------------------------------------------------

def _positional_after(args: list[str], start: int = 0) -> Optional[int]:
    for index in range(start, len(args)):
        if not args[index].startswith("-"):
            return index
    return None


def _expression_value_positions(args: list[str], family: str, attached_long: frozenset[str]) -> set[int]:
    """Indexes of the words of `args` (the words after a grep-like program or after `git grep`) that are the value of
    a search expression given with the option: `<attached_long>=<v>` and `-e<v>` (a word that begins with exactly `-e`),
    and for `git grep` also the word after a separate `-e`. Walks the options the way _grep_pattern_index does, so
    a word that is the value of another option (`-f -e/x`) is no expression, and stops at `--`: what follows is
    an operand. For `git grep` it stops at the first word that is no option too (git takes an option after one as an
    operand). A cluster of short options (`-rne`) is not looked into."""
    short_value = _GREP_VALUE_SHORT[family]
    found: set[int] = set()
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            break
        if family == "git-grep" and not (arg.startswith("-") and len(arg) > 1):
            break  # git refuses an option after the first word that is no option: what follows is an operand
        if arg.startswith("--"):
            option, has_value, _ = arg.partition("=")
            if has_value and option in attached_long:
                found.add(index)
            elif not has_value and option in _GREP_VALUE_LONG:
                index += 1  # the next word is the value of that option
        elif arg.startswith("-e"):
            if len(arg) > 2:
                found.add(index)
            else:
                if family == "git-grep" and index + 1 < len(args):
                    found.add(index + 1)
                index += 1  # the next word is the value of `-e`
        elif arg.startswith("-") and len(arg) > 1:
            for position in range(1, len(arg)):
                if arg[position] in short_value:
                    if position == len(arg) - 1:
                        index += 1  # the next word is the value of that option
                    break
        index += 1
    return found


def _git_grep_at(args: list[str]) -> Optional[int]:
    """Index of the `grep` word of `git grep` in the arguments of `git` when it is the subcommand: only options and the
    values of `-C`, `-c`, `--git-dir`, `--work-tree`, `--namespace` and `--exec-path` stand in front of it."""
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "grep":
            return index
        if not arg.startswith("-"):
            return None
        index += 2 if arg in _GIT_VALUE_OPTIONS else 1
    return None


def _feedback_script_start(name: str, args: list[str]) -> Optional[int]:
    """Index of the first word after the script when a Python interpreter runs `.act/scripts/feedback.py` (written
    with a slash or a backslash, with or without a leading `./`), else None."""
    if not _PYTHON_NAME_RE.match(name):
        return None
    start = _script_arg_start(name, "", args)
    if start is None or not _FEEDBACK_SCRIPT_RE.match(_bare(args[start - 1])):
        return None
    return start


def _feedback_script_at_root(judge: "_Judge", name: str, args: list[str], bases: list[Optional[str]]) -> bool:
    """True when the script word of a feedback call resolves, from every directory the command may run in, to
    `<root>/.act/scripts/feedback.py`: then it is the project's script and no other file of that name."""
    start = _feedback_script_start(name, args)
    if start is None or not bases or len(bases) > _MAX_BASES:
        return False
    wanted = _key(os.path.join(judge.root_key, ".act", "scripts", "feedback.py"))
    return all(
        base is not None and _resolve_key(_bare(args[start - 1]), base, judge.bash) == wanted for base in bases
    )


def _feedback_text_positions(name: str, args: list[str], at_root: bool) -> set[int]:
    """Indexes of the words that are the value of `--text` when a Python interpreter runs the project's
    `.act/scripts/feedback.py` (`at_root`: _scan_from sets it only for the first plain command of the whole call at the
    top level, _Words.first_plain, and when _feedback_script_at_root holds): `--text <v>` and `--text=<v>` after the
    script."""
    start = _feedback_script_start(name, args)
    if not at_root or start is None:
        return set()
    found: set[int] = set()
    index = start
    while index < len(args):
        if args[index] == "--text":
            found.add(index + 1)
            index += 1
        elif args[index].startswith("--text="):
            found.add(index)
        index += 1
    return found


# The short options of `sed` that take no value; a bundle of them that ends in `e` (`-ne`, `-Ee`) hands the next word
# over as the script. `-i` (its suffix is glued on, so `-ie` is no `-e`), `-f` and `-l` (they take a value) are left out.
_SED_SCRIPT_BUNDLE_RE = re.compile(r"^-[EnrsuzbN]+e$")
_SED_VALUE_OPTIONS = frozenset({"-f", "--file", "-l", "--line-length"})
# A script glued to its `-e` (`-ep`, `-nep`): no word after it is the script, so the first operand is a file and not a
# skipped script. A script file glued to its option (`-fs.sed`, `--file=s.sed`) is no script text: the word stays
# judged as a path (see _non_path_positions, where it only counts as a script given).
_SED_GLUED_SCRIPT_RE = re.compile(r"^-[EnrsuzbN]*e.+$")


def _sed_script_positions(args: list[str]) -> set[int]:
    """Indexes of the words of a `sed` call that are a script: the word after a bundle of short options that ends in
    `e` (`-ne`, `-Ee`), and the word `--expression=<script>` itself; a script glued to its option (`-ep`) marks
    that word, so the first operand after it stays a file. Stops at `--`, and does not read the word after
    an option that takes a value (`-f`, `-l`) as an option. The plain `-e` and `--expression` are read in
    _non_path_positions; every other word stays a file operand and is judged as a path."""
    found: set[int] = set()
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            break
        if arg in _SED_VALUE_OPTIONS:
            index += 1  # the next word is the value of that option
        elif _SED_SCRIPT_BUNDLE_RE.match(arg):
            found.add(index + 1)
            index += 1
        elif arg.startswith("--expression=") or _SED_GLUED_SCRIPT_RE.match(arg):
            found.add(index)
        index += 1
    return found


def _non_path_positions(name: str, args: list[str], feedback_at_root: bool = False) -> set[int]:
    """Indexes of `args` that are text of the command and no file: a message, a search pattern, a
    script, a `find` name."""
    skip: set[int] = set()
    for index, arg in enumerate(args):
        lowered = arg.lower()
        if lowered in _MESSAGE_FLAGS:
            skip.add(index + 1)
        elif "=" in lowered and lowered.split("=", 1)[0] in _MESSAGE_FLAGS:
            skip.add(index)
    if name in _GREP_LIKE:
        family = _GREP_FAMILY.get(name, "grep" if name != "rg" else "rg")
        pattern_at = _grep_pattern_index([str(arg) for arg in args], family)
        if pattern_at is not None:
            skip.add(pattern_at)
        skip |= _expression_value_positions([str(arg) for arg in args], family, _EXPRESSION_ATTACHED)
    elif name == "git" and "grep" in args:
        at = args.index("grep")
        pattern_at = _grep_pattern_index([str(arg) for arg in args[at + 1:]], "git-grep")
        if pattern_at is not None:
            skip.add(at + 1 + pattern_at)
        if _git_grep_at([str(arg) for arg in args]) == at:
            found_at = _expression_value_positions([str(arg) for arg in args[at + 1:]], "git-grep", frozenset())
            skip |= {at + 1 + position for position in found_at}
    elif name == "gh" and args[:1] == ["api"] and len(args) > 1:
        skip.add(1)
    elif name in _SELECT_STRING:
        lowered_args = [arg.lower() for arg in args]
        if "-pattern" in lowered_args:
            skip.add(lowered_args.index("-pattern") + 1)
        else:
            first = _positional_after(args)
            if first is not None:
                skip.add(first)
    elif name == "find":
        for index, arg in enumerate(args):
            if arg in _FIND_VALUE_FLAGS:
                skip.add(index + 1)
    skip |= _feedback_text_positions(name, [str(arg) for arg in args], feedback_at_root)
    if name in _EXPRESSION_COMMANDS:
        for index, arg in enumerate(args):
            if arg in _EXPRESSION_FLAGS:
                skip.add(index + 1)
    sed_scripts = _sed_script_positions(args) if name == "sed" else set()
    skip |= sed_scripts
    script_given = bool(sed_scripts) or any(
        arg in _SCRIPT_FLAGS or (name == "sed" and (arg.startswith("--file=") or (arg.startswith("-f") and len(arg) > 2)))
        for arg in args
    )
    if name in _SCRIPT_COMMANDS and not script_given:
        # No script option: the first word that is no option is the script (`sed -n p f`). A script given as
        # `--expression=<s>` or behind `-ne` is the script, so that word is a file operand.
        first = _positional_after(args)
        if first is not None:
            skip.add(first)
    return skip


def _program_word(words: list[str]) -> str:
    """The program word of one simple command as written (`./run.sh`), where _command_split gives its name."""
    words = [str(word) for word in words]
    while len(words) > 2 and _PS_ASSIGN_RE.match(words[0]) and words[1] == "=":
        words = words[2:]
    if words and words[0] == "&" and len(words) > 1:
        return words[1]
    return words[0] if words else ""


def _command_split(words: list[str]) -> Optional[tuple[str, list[str]]]:
    """(command name, its arguments) of one simple command's words, or None when there is none. A
    PowerShell assignment prefix (`$x = Get-Content ...`) and the call operator `&` are looked
    through; the program word itself is no path. Name and arguments are plain strings, taken from the words as
    they read: the marks of a word (`bare`, `live`, `raw`) would give the command another name (`` `x`echo `` is
    not `echo` here, so its words are read) and belong to _ps_command_mode alone (_marked_arguments)."""
    words = [str(word) for word in words]
    while len(words) > 2 and _PS_ASSIGN_RE.match(words[0]) and words[1] == "=":
        words = words[2:]
    if not words:
        return None
    if words[0] == "&" and len(words) > 1:
        return _command_name(words[1]), words[2:]
    return _command_name(words[0]), words[1:]


def _marked_arguments(words: list[str], count: int) -> list[str]:
    """The last `count` words of one simple command as their reader made them, quoting marks kept (`live`, `raw`):
    the arguments that _command_split hands out as plain strings, word for word. For _ps_command_mode only."""
    return list(words)[max(0, len(words) - count):]


def _program_quoted(words: list[str]) -> bool:
    """True when the first word of a statement (after an assignment prefix) was quoted or escaped, so that it is a
    string and no command name: `'Get-Content' / $X`. A word behind the call operator `&` is a command, quoted
    or not."""
    words = list(words)
    while len(words) > 2 and _PS_ASSIGN_RE.match(str(words[0])) and words[1] == "=":
        words = words[2:]
    return bool(words) and words[0] != "&" and _quoted_at(words[0], 0)


def _quoted_at(word: str, position: int) -> bool:
    """True when the character at `position` of `word` stood inside quotes or after an escape. Two readers make
    words: the shell lexer marks each character (`live`), the PowerShell tokenizer keeps the word as written
    (`raw`: the quote is there when the text before `position` is the same in both). A plain string says
    nothing. A leading backslash or `/` is a path, never a quote mark."""
    if position >= len(word) or word[position] in "\\/":
        return False
    raw = getattr(word, "raw", None)
    if raw is not None:
        return raw[:position] == word[:position] and raw[position:position + 1] in ("'", '"')
    live = getattr(word, "live", None)
    return live is not None and position < len(live) and live[position] != "L"


class _Words(list):
    """The words of one simple command. `feeds_xargs` marks one whose output goes into `xargs`: the
    words of an `echo` there are file names, not text."""

    feeds_xargs: bool = False
    literal_values: bool = False  # the words are assignments in front of a command: no brace expansion in them
    # The words were read from PowerShell text (the PowerShell tokenizer, or the shell lexer reading what a
    # PowerShell call holds as PowerShell text): only there is a quoted first word a string (_program_quoted).
    # Text of bash, sh or cmd is never marked, however its words were read.
    ps_text: bool = False
    # The words are the first simple command of the whole call, read at the top level (_is_first_plain): the text
    # begins with its program word, no assignment, wrapper, subshell, group or negation stands before it.
    first_plain: bool = False


_PLAIN_PROGRAM_RE = re.compile(r"^[A-Za-z0-9_./\\:-]+$")


def _is_first_plain(command: str, words: list[str], assigned: bool = False) -> bool:
    """True when `words` are the first simple command of the call text `command` and it stands there as a plain
    program word: the text (leading blanks aside) begins with the program word, followed by a blank or the end, and
    the word holds no shell syntax (`(python`, `$(python`, `&`, `{`, `!`, a quote). `assigned`: an assignment stood
    before the command, which is then no longer the first thing the text runs."""
    if assigned or not words:
        return False
    first = str(words[0])
    text = command.lstrip()
    return bool(
        _PLAIN_PROGRAM_RE.match(first) and text.startswith(first)
        and (len(text) == len(first) or text[len(first)].isspace())
    )


_OPERAND_START_RE = re.compile(r"^[(\[]*[\d$]")
# Programs whose arguments are an arithmetic expression: a lone `/` between two operands is the operator there.
_DIVISION_COMMANDS = frozenset({"expr", "let"})


# What may stand inside an arithmetic expression of the shell, `$(( ... ))` or `(( ... ))`, that is taken out of the
# command before its words are read: no command substitution, quote, backtick, `;`, backslash or line break. Bash
# evaluates names there as variables and never reads a file, so `$(( a / b ))` and `$(( /etc/passwd ))` name no place.
_ARITHMETIC_BAD_RE = re.compile("[`'\";\\\\\\n]|\\$\\(")
_ARITHMETIC_START_RE = re.compile(r"\$\(\(|(?:^|[;&|{(\n]|\b(?:then|do|else|elif|if|while|until))[ \t]*\(\(")


def _without_arithmetic(command: str) -> str:
    """`command` with every shell arithmetic expression `$(( ... ))` and `(( ... ))` (at a command start) that
    holds nothing but operands and operators replaced by `$((0))` / `((0))`: the shell word lexer reads the inside
    of `$(( ... ))` as a command, where the `/` of `6 / 2` would be taken for the root. An expression with a
    command substitution, quote or backtick inside, or one that is not closed, stays as it is."""
    out: list[str] = []
    position = 0
    for match in _ARITHMETIC_START_RE.finditer(command):
        start = match.start()
        if start < position:
            continue
        opener = match.end() - 2
        # Inside the body the parentheses must balance; the first `)` that would take the depth below 0 has to be
        # followed by the second `)` of the closer. Any other character there means the shell reads subshells or a
        # command substitution (`((cat /etc/passwd) && (ls))`), not arithmetic.
        depth = 0
        end = None
        for index in range(opener + 2, len(command)):
            char = command[index]
            if char == "(":
                depth += 1
            elif char == ")":
                if depth:
                    depth -= 1
                elif command[index + 1:index + 2] == ")":
                    end = index + 1
                    break
                else:
                    break
        if end is None or end - 1 <= opener + 2:
            continue
        body = command[opener + 2:end - 1]
        if _ARITHMETIC_BAD_RE.search(body):
            continue
        out.append(command[position:opener])
        out.append("((0))")
        position = end + 1
    out.append(command[position:])
    return "".join(out)


# The word before a lone `/` in a PowerShell statement that makes it a division: a number (`1MB`), a variable or a
# property of one (`$x`, `$x.Length`), a closed parenthesis or index, with or without properties behind it
# (`(Get-Item a).Length`, `$a[0]`, `(Get-ChildItem | Measure-Object Length -Sum).Sum`).
_PS_OPERAND_END_RE = re.compile(r"^(?:[+-]?\d[\d_.]*(?:kb|mb|gb|tb|pb)?|\$[\w:.{}]+|.*[)\]](?:\.\w+)*)$", re.IGNORECASE)


def _paren_open(words: list[str]) -> bool:
    """True when `words` leave a parenthesis unclosed (`((Get-Item`, `$(`)."""
    text = " ".join(words)
    return text.count("(") > text.count(")")


# A word that starts an expression in PowerShell, not a command: a variable, a parenthesis, a type, a property or
# a quote, a number (`-5`, `.5`), a sub-expression or a script block. Anything else that starts a statement is the
# name of a command, and what follows it is read as arguments (command mode).
_PS_EXPRESSION_START_RE = re.compile(r"^(?:[$(\[.'\"@{+-]|\d)")
# A word that ends a statement or starts a new one, and an assignment operator: what follows begins a statement.
_PS_STATEMENT_BREAK_RE = re.compile(r"^(?:[;|]|&&|\|\||[+*/%-]?=)$")
# Keywords in front of a statement or an expression: the word after them starts it, they name no command.
_PS_STATEMENT_KEYWORDS = frozenset({
    "if", "elseif", "while", "foreach", "for", "switch", "return", "throw", "exit", "param",
})


def _ps_command_mode(words: list[str], quoted_first: bool = False) -> bool:
    """True when the statement that `words` (the words of a command up to a lone `/`) belong to is in command
    mode there: the first token of the innermost statement still open names a command (`gc`, `Select-String`).
    A statement starts at the beginning, after an assignment operator or `;`/`|`/`&&`/`||` of its own level, inside
    each parenthesis that is open and inside each script block `{ ... }` that is open; a keyword (`if`, `return`,
    `foreach` ...) starts none, the word after it decides. PowerShell reads a statement by its first token: a command
    name makes the rest arguments, so a `/` there is an argument; a variable, a number, a parenthesis, a type, a
    property or a quote makes an expression, where `/` is the operator, as after a parenthesis that closes. A
    quoted token is a string (`quoted_first`: the first word of `words` was quoted, a later word says it by its
    own `live` marks). Parentheses are not followed through quotes; a brace only where it is live."""
    firsts: list[Optional[str]] = [None]  # the first token of the open statement, one per open parenthesis or block
    for number, word in enumerate(words):
        if _PS_STATEMENT_BREAK_RE.match(word):
            firsts[-1] = None
            continue
        if firsts[-1] is None and word.lower() in _PS_STATEMENT_KEYWORDS and not (number == 0 and quoted_first):
            continue
        live = getattr(word, "live", None)
        for position, char in enumerate(word):
            live_char = live is None or position >= len(live) or live[position] == "L"
            if char == ")" or (char == "}" and live_char):
                if len(firsts) > 1:
                    firsts.pop()
                elif char == ")":
                    # A parenthesis opened before these words (the scanner cuts a command line at each `|`):
                    # what follows its end is an expression, `(Get-Item a | Measure-Object Length -Sum).Sum / 1MB`.
                    firsts[0] = "("
                else:
                    firsts[0] = None  # a block that was opened before these words ends: a new statement
                continue
            if firsts[-1] is None:
                quoted = (quoted_first and number == 0 and position == 0) or _quoted_at(word, position)
                firsts[-1] = "'" if quoted else word[position:]
            if char == "(" or (char == "{" and live_char):
                firsts.append(None)
    first = firsts[-1]
    return first is not None and not _PS_EXPRESSION_START_RE.match(first)


def _is_division(
    name: str, args: list[str], index: int, powershell: bool = False, quoted_name: bool = False,
    marked: Optional[list[str]] = None,
) -> bool:
    """True when the lone `/` at `args[index]` is the operator of an expression, not the root. Allow-list,
    with a number, variable or parenthesis after the `/` in every form: `expr` and `let` (`expr 6 / 2`, an
    argument before it); in the shell an arithmetic expression `$(( ... ))` or `(( ... ))`, which is cut out of the
    command first (_without_arithmetic, so no `/` of it gets here); in PowerShell a
    statement that is an expression itself (its first word starts like a number, a variable, a parenthesis,
    a type or a property: `$x / 1MB`, `(Get-Item a).Length / 1MB`), an open parenthesis before the `/`
    (`Write-Output ((Get-Item a).Length / 1MB)`) or a number, variable or closed parenthesis right before it
    (`x = 7 / 2`). A statement in command mode (_ps_command_mode: it starts with a command name, also after
    `=`, `;` or an open parenthesis: `Get-ChildItem $dir / 2`, `(gc $a / $X)`) never has a division: the `/` is an
    argument. Anything else, `ls -la / 2`, `du -sh / $X`, `ls /`, is the root: a number or a variable behind it
    does not make it a division. `quoted_name`: the program word was quoted, a string and so an expression.
    `marked`: the same arguments with their quoting marks (_marked_arguments), read by _ps_command_mode alone;
    without them, or when they do not line up with `args`, every word counts as written bare."""
    following = args[index + 1] if index + 1 < len(args) else ""
    if not _OPERAND_START_RE.match(following):
        return False
    before = [name, *args[:index]]
    if name in _DIVISION_COMMANDS:
        return index > 0
    written = marked if marked is not None and len(marked) == len(args) else args
    if not powershell or _ps_command_mode([name, *written[:index]], quoted_name):
        return False
    left = args[index - 1] if index > 0 else name
    return (name[:1] in ("(", "$", "[", ".") or name[:1].isdigit() or quoted_name or _paren_open(before)
            or bool(_PS_OPERAND_END_RE.match(left)))


# Options whose next word is a separator or delimiter, per program (`cut -d / -f1`, `sort -t /`, `awk -F /`):
# a lone `/` right behind one is that text, not the root. Allow-list; any other program or option still
# reads a lone `/` as the root.
_SEPARATOR_VALUE_OPTIONS = {
    "cut": frozenset({"-d", "--delimiter"}),
    "paste": frozenset({"-d", "--delimiters"}),
    "sort": frozenset({"-t", "--field-separator"}),
    "join": frozenset({"-t"}),
    "awk": frozenset({"-F", "--field-separator"}),
    "gawk": frozenset({"-F", "--field-separator"}),
    "mawk": frozenset({"-F"}),
    "column": frozenset({"-s", "--separator"}),
}


def _is_separator_value(name: str, args: list[str], index: int) -> bool:
    """True when the lone `/` at `args[index]` is the value of a delimiter option of `name`
    (_SEPARATOR_VALUE_OPTIONS), e.g. the `/` of `cut -d / -f1 file`."""
    return index > 0 and args[index - 1] in _SEPARATOR_VALUE_OPTIONS.get(name, frozenset())


# A call whose argument list holds a string that is only normalised or resolved as text. The code before
# the opening parenthesis must end in one of these, within _CALL_WINDOW characters. The calls are those of
# JavaScript runtimes, so only their inline code gets the exception.
_JS_INTERPRETERS = frozenset({"node", "nodejs", "deno", "bun"})
_CALL_WINDOW = 120
_NORMALISING_CALL_RE = re.compile(
    r"""(?:
        \bnew\s+URL
      | (?<![\w$.])URL
      | (?<![\w$.])url\.resolve
      | \brequire\(\s*(?P<q1>['"])(?:node:)?url(?P=q1)\s*\)\s*\.resolve
      | (?<![\w$.])path(?:\.posix)?\.normalize
      | \brequire\(\s*(?P<q2>['"])(?:node:)?path(?P=q2)\s*\)(?:\s*\.posix)?\s*\.normalize
    )\s*$""",
    re.VERBOSE,
)

# Names of file APIs: when the inline code mentions one, no literal is exempt (see _read_candidates).
_FILE_API_RE = re.compile(
    r"""\bfs\b|\bfsp\b|\bopen\s*\(|\bopenSync\b|read[Ff]ile|write[Ff]ile|\bPath\s*\(|\bpathlib\b
      |\bchild_process\b|\bos\.|\bshutil\b|\bio\.|\bDeno\.|\bBun\.|\bsubprocess\b
      |\bfetch\b|\bimport\.meta\b|(?i:\bfile:)
      |\bcreate(?:Read|Write)Stream\b|\breaddir|\bglob\b|\bimport\s*\(|\brequire\s*\(\s*[^'"\s)]
      |\beval\s*\(|\bnew\s+Function\b|\bexec(?:Sync|File)?\s*\(|\bspawn""",
    re.VERBOSE,
)

_OPENERS = {"(": ")", "[": "]", "{": "}"}


def _url_argument_literals(code: str, starts: list[int]) -> set[int]:
    """The members of `starts` (offsets of a quote that opens a string literal of `code`) whose literal is
    a direct argument of a URL or path normalisation (_NORMALISING_CALL_RE): the innermost bracket open at
    that point is the `(` of such a call. A literal inside a nested call, a bracket or a block, and one the
    scan cannot place (it lies inside another string, or the brackets do not match) are left out. One pass
    over `code`; the call name is matched once per `(`, within the _CALL_WINDOW characters before it, so
    cost is linear. Whether the code names a file API (_FILE_API_RE) is for the caller."""
    wanted = set(starts)
    exempt: set[int] = set()
    stack: list[tuple[str, bool]] = []  # (opening bracket, it opens a normalising call)
    quote = ""
    index = 0
    while index < len(code):
        char = code[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = ""
        else:
            if index in wanted and stack and stack[-1][1] and char in "'\"":
                exempt.add(index)
            if char in "'\"`":
                quote = char
            elif char in _OPENERS:
                normalising = char == "(" and bool(
                    _NORMALISING_CALL_RE.search(code, max(0, index - _CALL_WINDOW), index))
                stack.append((char, normalising))
            elif char in ")]}":
                if not stack or _OPENERS[stack[-1][0]] != char:
                    return exempt  # unbalanced: nothing after this point is placed
                stack.pop()
        index += 1
    return exempt


# --- a URL route as an argument of a script call ------------------------------------------------
#
# `python scripts/replace.py "/api/users" "/api/v2/users"`, `node scripts/rename-route.js /api/users`: the
# program is a script of the project and the word is a URL route it works on, not a place it reads. Allow-list:
# a word is left out of the read scan only when EVERY condition holds, anything else is read as before:
#   - the command is a script call (_SCRIPT_CALLS, or a program word that is a relative path such as
#     `./run.sh`), the word stands after the script (never the script itself) and the call runs no inline code
#     (`-c`, `-e`, `--eval`, a `-` for standard input);
#   - the word starts with one `/` and holds no `..`, `~`, backslash, quote, space or shell operator, and its
#     first segment is plain text (_ROUTE_SEGMENT_RE: no drive, no variable, no glob, no `:`);
#   - the word is not the value of an option that names a file (_FILE_OPTIONS, _FILE_OPTION_RE);
#   - the first segment names nothing, looked up the way the check resolves any path (_root_entry_exists).
# A known file command (`cat`, `cp`, `ls` ...) is no script call: `cat "/api/users"` is judged as ever.


@dataclass(frozen=True)
class _ScriptCall:
    """How the words of one kind of script call are laid out, up to the first word after the script."""

    extensions: tuple[str, ...] = ()  # the script file; empty: the word is a package (`npx tsx`)
    subcommands: frozenset = frozenset()  # words between the program and the script (`deno run`)
    subcommand_optional: bool = False
    inline_letters: str = ""  # short options that make the next word code, also inside a group (`-uc`)
    value_options: frozenset = frozenset()  # options whose next word is their value, not the script
    script_options: frozenset = frozenset()  # options whose next word is the script (`php -f`)


_JS_EXTENSIONS = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx")
_TS_RUNNER = _ScriptCall(
    _JS_EXTENSIONS, subcommands=frozenset({"watch"}), subcommand_optional=True, inline_letters="ep",
    value_options=frozenset({"--tsconfig", "-P", "--project", "-r", "--require", "--import", "--env-file"}),
)
_SHELL_SCRIPT = _ScriptCall(
    (".sh", ".bash", ".zsh"), inline_letters="c", value_options=frozenset({"-o", "-O", "--rcfile", "--init-file"}),
)
_PACKAGE_OPTIONS = frozenset({"-p", "--package", "--registry", "--userconfig", "--cache", "-C", "--dir", "--cwd",
                              "--filter", "-F", "-w", "--workspace", "--prefix"})
_SCRIPT_CALLS: dict[str, _ScriptCall] = {
    "node": _ScriptCall(
        _JS_EXTENSIONS, inline_letters="epci",
        value_options=frozenset({"-r", "--require", "--import", "--loader", "--experimental-loader", "--env-file",
                                 "--conditions", "-C", "--input-type", "--title"}),
    ),
    "deno": _ScriptCall(
        _JS_EXTENSIONS, subcommands=frozenset({"run"}),
        value_options=frozenset({"-c", "--config", "--import-map", "--lock", "--cert", "--env-file", "--location",
                                 "--v8-flags", "--seed"}),
    ),
    "bun": _ScriptCall(
        _JS_EXTENSIONS, subcommands=frozenset({"run"}), subcommand_optional=True, inline_letters="ep",
        value_options=frozenset({"--cwd", "-c", "--config", "--env-file", "--port", "--tsconfig-override"}),
    ),
    "tsx": _TS_RUNNER,
    "ts-node": _TS_RUNNER,
    "ts-node-esm": _TS_RUNNER,
    "ts-node-script": _TS_RUNNER,
    "ruby": _ScriptCall((".rb",), inline_letters="e", value_options=frozenset({"-r", "-I", "-C"})),
    "php": _ScriptCall(
        (".php",), inline_letters="rR", script_options=frozenset({"-f"}), value_options=frozenset({"-d", "-c", "-z"}),
    ),
    "perl": _ScriptCall((".pl", ".t"), inline_letters="eE", value_options=frozenset({"-I"})),
    "lua": _ScriptCall((".lua",), inline_letters="e", value_options=frozenset({"-l"})),
    "bash": _SHELL_SCRIPT,
    "sh": _SHELL_SCRIPT,
    "zsh": _SHELL_SCRIPT,
    "dash": _SHELL_SCRIPT,
    "ksh": _SHELL_SCRIPT,
    "npx": _ScriptCall(inline_letters="c", value_options=_PACKAGE_OPTIONS),
    "bunx": _ScriptCall(inline_letters="c", value_options=_PACKAGE_OPTIONS),
    "pnpm": _ScriptCall(subcommands=frozenset({"exec", "dlx"}), inline_letters="c", value_options=_PACKAGE_OPTIONS),
    "yarn": _ScriptCall(subcommands=frozenset({"exec", "dlx"}), inline_letters="c", value_options=_PACKAGE_OPTIONS),
    "npm": _ScriptCall(subcommands=frozenset({"exec", "x"}), inline_letters="c", value_options=_PACKAGE_OPTIONS),
}
_PYTHON_CALL = _ScriptCall(
    (".py", ".pyw"), inline_letters="cm", value_options=frozenset({"-W", "-X", "-Q", "--check-hash-based-pycs"}),
)
_PYTHON_NAME_RE = re.compile(r"^(?:python|py|pythonw)\d*(?:\.\d+)*$")
# Long options that run inline code, and the same words after a package (`npx tsx -e ...`), where the program
# behind the package is not known.
_INLINE_LONG = frozenset({"--eval", "--print", "--command", "--call"})
_INLINE_AFTER_PACKAGE = _INLINE_LONG | {"-e", "-c", "-p"}
_RELATIVE_PROGRAM_RE = re.compile(r"^(?:\.[/\\]|[A-Za-z0-9_][A-Za-z0-9_.-]*[/\\])")
_ROUTE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.@+-]+$")
_ROUTE_BAD_CHARS_RE = re.compile(r"""[\s\\~'"`;&|<>()$%\x00]""")
# A brace group the shell expands (`{a,b}`, `{1..3}`); `{id}` stays text.
_ROUTE_BRACE_RE = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
# Options that name a file or a folder: what stands behind one is never read as a route. Matched on the option
# name without its dashes, lower case; a name that ends in one of _FILE_OPTION_RE's words counts as well.
_FILE_OPTIONS = frozenset({
    "o", "f", "i", "c", "d", "e", "l", "r", "output", "out", "outdir", "outfile", "file", "files", "input", "in",
    "infile", "config", "conf", "cfg", "cwd", "dir", "directory", "path", "paths", "root", "log", "cache", "dest",
    "destination", "target", "source", "src", "template", "schema", "tsconfig", "project", "key", "cert", "ca", "pem",
    "workdir", "base", "folder", "prefix", "data", "store", "db", "database", "to", "save", "save-to",
})
_FILE_OPTION_RE = re.compile(r"(?:file|dir|path|folder|directory|out|root|config|dest|target|save)s?$|(?:^|[-_])to$")
# Names a POSIX root has, for a path of the POSIX side on Windows (`/etc` is no folder of any drive there, but the
# shell the call runs in has it).
_POSIX_ROOT_NAMES = frozenset({
    "bin", "boot", "dev", "etc", "home", "lib", "lib32", "lib64", "mnt", "opt", "proc", "root", "run", "sbin", "srv",
    "sys", "tmp", "usr", "var", "media", "mingw32", "mingw64", "ucrt64", "clang64", "clangarm64", "cygdrive",
    "system", "users", "library", "applications", "volumes", "private",
})


def _bare(word: object) -> str:
    return str(word).strip().strip("'\"")


def _script_call_for(name: str) -> Optional[_ScriptCall]:
    if _PYTHON_NAME_RE.match(name):
        return _PYTHON_CALL
    return _SCRIPT_CALLS.get("node" if name == "nodejs" else name)


def _is_relative_program(program: str) -> bool:
    text = _bare(program)
    return bool(
        text and _RELATIVE_PROGRAM_RE.match(text) and ".." not in _SEGMENT_SPLIT_RE.split(text)
        and not _URL_RE.match(text)
    )


def _script_arg_start(name: str, program: str, args: list[str]) -> Optional[int]:
    """Index in `args` of the first word after the script of a script call, or None when the command is none
    (a known file command, an unknown program), runs inline code, or its script cannot be told."""
    call = _script_call_for(name)
    if call is None:
        return 0 if _is_relative_program(program) else None  # `./run.sh /api/x`: the program is the script
    index = 0
    subcommand_done = not call.subcommands
    after_dashes = False
    while index < len(args):
        word = _bare(args[index])
        if not after_dashes and word == "--":
            after_dashes = True
            index += 1
            continue
        if not after_dashes and word.startswith("-") and len(word) > 1:
            flag, equals, _value = word.partition("=")
            if flag in _INLINE_LONG:
                return None
            if flag in call.script_options and not equals:
                found = index + 1 < len(args) and _bare(args[index + 1]).lower().endswith(call.extensions)
                return index + 2 if found else None
            if not word.startswith("--") and not equals and any(letter in call.inline_letters for letter in word[1:]):
                if not any(flag.startswith(option) and len(flag) > len(option) for option in call.value_options):
                    return None  # `-c`, `-e`, `-uc`: the next word is code
            index += 1 if equals or flag not in call.value_options else 2
            continue
        # A word that is no option.
        if not subcommand_done:
            if word in call.subcommands:
                subcommand_done = True
                index += 1
                continue
            if not call.subcommand_optional:
                return None
            subcommand_done = True
        if not call.extensions:
            # A package (`npx tsx`, `pnpm dlx tool`): what runs behind it is unknown, so code options after it
            # take the exception away.
            rest = [_bare(arg) for arg in args[index + 1:]]
            if any(arg.split("=", 1)[0] in _INLINE_AFTER_PACKAGE for arg in rest):
                return None
            return index + 1
        return index + 1 if word.lower().endswith(call.extensions) else None
    return None


def _names_a_file_option(word: str) -> bool:
    """True when `word` is an option (without a value in the same word) that takes a file or a folder."""
    text = _bare(word)
    if not text.startswith("-") or len(text) < 2 or "=" in text:
        return False
    name = text.lstrip("-").lower()
    if name in _FILE_OPTIONS or _FILE_OPTION_RE.search(name):
        return True
    # A bundle of short options ends in the one that takes the value (`-vo /backup/x`).
    return not text.startswith("--") and len(name) > 1 and name.isalpha() and name[-1] in _FILE_OPTIONS


def _route_first_segment(word: str) -> Optional[str]:
    """The first segment of `word` when it has the shape of a URL route (one leading `/`, plain first segment, no
    `..`, `~`, backslash, quote, space, shell operator, variable, `%` or expanding brace group anywhere), else
    None."""
    text = _bare(word)
    if (
        not text.startswith("/") or text.startswith("//") or _ROUTE_BAD_CHARS_RE.search(text)
        or _ROUTE_BRACE_RE.search(text)
    ):
        return None
    segments = text[1:].split("/")
    if ".." in segments or not _ROUTE_SEGMENT_RE.match(segments[0]) or segments[0] == ".":
        return None
    return segments[0]


def _is_route_argument(args: list[str], index: int, start: int) -> bool:
    """True when `args[index]` (at or after `start`, the first word behind the script) has the shape of a route
    and no file option stands in front of it."""
    if _route_first_segment(args[index]) is None:
        return False
    return not (index > start and _names_a_file_option(args[index - 1]))


_LOCAL_DRIVE_RE = re.compile(r"^[A-Za-z]:")


@functools.lru_cache(maxsize=1)
def _git_bash_roots() -> tuple[str, ...]:
    """The root folders of a Git for Windows shell (the `/` of its `/etc`), taken from the places the installer
    uses and nothing else: no PATH search (an entry that points at an unreachable share can hang the hook). Only a
    local drive form is looked at, and only a folder that holds `usr` and `etc` counts. Empty off Windows."""
    if sys.platform != "win32":
        return ()
    candidates: list[str] = []
    for variable, tail in (
        ("GIT_INSTALL_ROOT", ""), ("ProgramFiles", "Git"), ("ProgramW6432", "Git"), ("ProgramFiles(x86)", "Git"),
        ("LOCALAPPDATA", os.path.join("Programs", "Git")), ("USERPROFILE", os.path.join("scoop", "apps", "git", "current")),
    ):
        value = os.environ.get(variable)
        if value:
            candidates.append(os.path.join(value, tail) if tail else value)
    candidates.append("C:/Program Files/Git")
    roots: list[str] = []
    for candidate in candidates:
        if (
            _LOCAL_DRIVE_RE.match(candidate) and candidate not in roots
            and os.path.isdir(os.path.join(candidate, "usr")) and os.path.isdir(os.path.join(candidate, "etc"))
        ):
            roots.append(candidate)
    return tuple(roots)


def _root_entry_exists(first: str, base: Optional[str], bash: bool) -> bool:
    """True when `/<first>` names something, or cannot be told: resolved the way the check resolves any path
    (_resolve_text). On Windows a POSIX-rooted word has several readings and one existing reading is enough: the
    drive form (`/q/x` is `Q:/x` in a Git shell), a folder of the drive the program runs on (a native program
    opens `/q/x` as `<drive>:/q/x`; the drive of the base folder and of the process), a name every POSIX root has
    (_POSIX_ROOT_NAMES), a folder of a Git shell's root (_git_bash_roots)."""
    # Asked with one more segment: a one-segment word (`/api`) is a switch on Windows and resolves to nothing.
    text = _resolve_text("/" + first + "/_", base, bash)
    if text is None:
        return True
    if sys.platform != "win32":
        return os.path.lexists(os.path.dirname(text))
    if not text.startswith(_POSIX_PREFIX) and os.path.lexists(os.path.dirname(text)):
        return True
    if first.lower() in _POSIX_ROOT_NAMES:
        return True
    roots = list(_git_bash_roots())
    try:
        working = os.getcwd()
    except OSError:
        working = ""
    for origin in (base or "", working):
        drive = _LOCAL_DRIVE_RE.match(origin)
        if drive and drive.group(0) + "\\" not in roots:
            roots.append(drive.group(0) + "\\")
    return any(os.path.lexists(os.path.join(root, first)) for root in roots)


# --- a pattern in inline code or in the text of a heredoc ------------------------------------------
#
# `python -c "re.sub(r'/usr/(bin|lib)/.*', '', s)"`: a string literal that starts with `/` and holds a character of a
# regular expression or a glob is the text of a pattern, no place that is read. Only this shape is left out, and only
# where the program is a Python or Node interpreter that runs the inline code of this very word (`python -c <code>`,
# `node -e|-p <code>`) and the command line names no file API (_FILE_API_RE): a call that opens files itself (`glob`,
# `open(`, `readFile`, `Path(` ...) judges every literal as before. A literal without such a character (`/etc/passwd`),
# one that does not start with `/`, and every other program keep their verdict.
_PATTERN_TEXT_RE = re.compile(r"[\\^*+?()\[\]{}|\s]|\$(?![A-Za-z_{])")
_INLINE_CODE_FLAGS = {
    "python": frozenset({"-c"}), "python2": frozenset({"-c"}), "python3": frozenset({"-c"}), "py": frozenset({"-c"}),
    "node": frozenset({"-e", "-p", "--eval", "--print"}), "nodejs": frozenset({"-e", "-p", "--eval", "--print"}),
}


def _is_pattern_text(text: str) -> bool:
    """True for a string that starts with `/` and holds a character of a pattern (a backslash, `^ * + ? ( ) [ ] { } |`,
    a blank, or a `$` that no letter, `_` or `{` follows): the text of a regular expression or a glob, not a place. A
    string that starts with `//` is one only with such a character of its own (`//nas/share` is a place)."""
    return text.startswith("/") and bool(_PATTERN_TEXT_RE.search(text))


def _is_inline_code_word(name: str, args: list[str], index: int) -> bool:
    """True when `args[index]` is the code of `python -c` / `node -e` (the word right behind the flag) and the command
    line names no file API: the words where _is_pattern_text lets a literal go."""
    flags = _INLINE_CODE_FLAGS.get(name)
    return (
        flags is not None and index > 0 and args[index - 1] in flags and not _FILE_API_RE.search(" ".join(args))
    )


def _read_candidates(
    name: str, args: list[str], feeds_xargs: bool = False, powershell: bool = False,
    program: str = "", route_absent: Optional[Callable[[str], bool]] = None, quoted_name: bool = False,
    marked: Optional[list[str]] = None, feedback_at_root: bool = False, cmd_text: bool = False,
) -> list[tuple[str, bool]]:
    """(word, strict) pairs of a simple command that may name a place; `strict` marks a string
    literal of inline interpreter code, where a `..` is no path. With `route_absent` (does the first
    segment of this word name nothing?) a URL route behind the script of a script call is left out
    (_script_arg_start); `program` is the program word as written, `quoted_name` says it was quoted, `marked`
    are the arguments with their quoting marks (both only for _is_division); `feedback_at_root` says the command
    is the first plain command of the call and runs the project's feedback script (_non_path_positions);
    `cmd_text` says the words are the text of `cmd /c`, where `%NAME%` is a variable (_expand_leading_variable)."""
    if name in _TEXT_COMMANDS and not feeds_xargs:
        return []
    skip = _non_path_positions(name, args, feedback_at_root)
    found: list[tuple[str, bool]] = []
    route_from = _script_arg_start(name, program, args) if route_absent is not None else None
    for index, word in enumerate(args):
        if index in skip:
            continue
        if (
            route_from is not None and index >= route_from and _is_route_argument(args, index, route_from)
            and route_absent is not None and route_absent(word)
        ):
            continue  # a URL route for a script: text it works on, no place it reads
        inline_code = _is_inline_code_word(name, args, index)
        if name == "sed" and word.startswith("-f") and not word.startswith("--") and len(word) > 2:
            word = word[2:]  # `-f<file>`: the script file glued to its option is judged as a path
        for position, candidate in enumerate(_candidate_words(word)):
            if inline_code and _is_pattern_text(candidate.strip().strip("'\"")):
                continue  # the code is only a literal, or `x='/usr/(bin|lib)/'`: the text of a pattern
            if candidate.strip().strip("'\"") == "/" and (
                position or _is_division(name, args, index, powershell, quoted_name, marked)
                or _is_separator_value(name, args, index)
            ):
                # `--grep=/` (the value of an option), `6 / 2` (a division) and `cut -d /` (a delimiter)
                # name no place
                continue
            if _looks_like_path(candidate, variables=(not powershell, cmd_text)):
                found.append((candidate, False))
        if name in _INTERPRETERS and (" " in word or '"' in word or "'" in word):
            matches = list(_LITERAL_RE.finditer(word))
            plain: set[int] = set()
            if matches and name in _JS_INTERPRETERS and not _FILE_API_RE.search(" ".join(args)):
                plain = _url_argument_literals(word, [match.start() for match in matches])
            for match in matches:
                literal = match.group(1)
                if not _looks_like_path(literal, strict=True):
                    continue
                if inline_code and _is_pattern_text(literal):
                    continue  # the text of a pattern in `python -c` / `node -e` code, no place
                if match.start() in plain and not _FILE_URL_RE.match(literal.strip()):
                    continue  # the argument of a URL or path normalisation: text, no read
                found.append((literal, True))
    if name == "curl":
        found.extend(
            (path, False) for path in _curl_form_reads(args)
            if _looks_like_path(path, variables=(not powershell, cmd_text))
        )
    return found


# `-F` alone or behind curl's short options that take no value (`-sF`): an `F` behind one that takes a value
# (`-d'F=x'`, `-H'F: x'`) belongs to that value.
_CURL_FORM_CLUSTER_RE = re.compile(r"-[#0-46aBfgGiIjJklLMnNOpqRsSvVZ]*F")


def _curl_form_reads(args: list[str]) -> list[str]:
    """The files `curl` reads for a form part `name=<path` (`-F`, attached or clustered, `--form`, `--form=`): the
    part's content comes from that file, as with `name=@path`, whose value the word scan already sees. A
    `;type=...` (or other) parameter and quotes around the name are cut off; `<-` is standard input.
    `--form-string` takes its value as text."""
    values: list[str] = []
    for index, word in enumerate(args):
        value = None
        if word == "--form":
            value = args[index + 1] if index + 1 < len(args) else None
        elif word.startswith("--form="):
            value = word[len("--form="):]
        elif (match := _CURL_FORM_CLUSTER_RE.match(word)):
            value = word[match.end():] or (args[index + 1] if index + 1 < len(args) else None)
        if value is not None:
            values.append(value)
    paths: list[str] = []
    for value in values:
        _name, equals, content = value.partition("=")
        if not equals or not content.startswith("<"):
            continue
        path = content[1:].strip()
        path = path[1:].split('"')[0] if path.startswith('"') else path.split(";")[0].rstrip()
        if path and path != "-":
            paths.append(path)
    return paths


# --- writes that can create the marker folder ---------------------------------------------------
#
# A write whose target is the marker folder or below it is found by the write-target scanners. What
# they do not see is a copy, an unpacking or a sync whose *destination* is a parent of the folder
# (`.act-local`, the project root) and whose source brings an `outside-allow/` along:
#   cp -r /tmp/x/outside-allow .act-local/     tar -xf a.tar -C .act-local     rsync -a /tmp/x/ .act-local/
# The rules, with the false alarms they accept or avoid:
#   - unpacking and syncing into a parent of the folder (`tar -x -C`, `unzip -d`, `Expand-Archive
#     -DestinationPath`, `7z x -o`, `rsync`, `robocopy`, `xcopy`) is always a finding: an archive or
#     a tree from elsewhere can hold the folder, and nobody has to unpack into `.act-local`. Without
#     an explicit destination only a shell that already stands in `.act-local` counts, since
#     `tar -xf release.tgz` in the project root is everyday work.
#   - `cp`/`mv`/`Copy-Item`/`Move-Item` count by what lands where: `<destination>/<name of the
#     source>` is the marker folder or below it, or (copying recursively or moving) the parent
#     `.act-local` itself. `cp -r src/ build/` creates `build/src` and stays free.
#   - a source whose name is not known (`.` / `dir/.`, a glob, a variable) counts when copying
#     recursively into `.act-local` itself; into the project root or above it only a source outside
#     the project that can bring a hidden folder along (`dir/.`, `.*`), since a plain `*` never
#     matches `.act-local`. `cp -r /tmp/scaffold/* .` stays free.
#   - not followed: a tree staged inside the project first and copied later, links (`ln -s`), and
#     programs that copy on their own. Another write inside the project (a plain `mkdir` and
#     `echo >`) into the folder is a write target and caught as such.

_COPY_COMMANDS = {
    "cp": False, "copy": False, "copy-item": False, "cpi": False,
    "mv": True, "move": True, "move-item": True, "mi": True,
}
_PS_STYLE = frozenset({"copy", "copy-item", "cpi", "move", "move-item", "mi", "expand-archive"})
_SYNC_DEST_INDEX = {"rsync": -1, "robocopy": 1, "xcopy": 1}
_EXTRACT_COMMANDS = frozenset({"tar", "bsdtar", "unzip", "expand-archive", "7z", "7za", "7zz"})
_PS_VALUE_PARAMS = ("path", "literalpath", "destination", "destinationpath")


def _last_segment(word: str) -> str:
    return _SEGMENT_SPLIT_RE.split(word.strip().strip("'\"").rstrip("\\/"))[-1]


def _last_value(values: dict[str, list[str]], *flags: str) -> Optional[str]:
    """The value of the first of `flags` that was given with a non-empty value; of a repeated flag the
    last one, since for `cp -t`, `tar -C` and `unzip -d` the later option overrides the earlier."""
    return next((values[flag][-1] for flag in flags if values.get(flag) and values[flag][-1]), None)


def _ps_operands(args: list[str]) -> tuple[list[str], dict[str, str], set[str]]:
    """(operands, parameter -> value, switches) of a PowerShell command line; a parameter name may be
    shortened (`-Dest`), `-Name:value` is a value."""
    operands: list[str] = []
    named: dict[str, str] = {}
    switches: set[str] = set()
    index = 0
    while index < len(args):
        arg = args[index]
        if arg.startswith("-") and len(arg) > 1 and arg[1].isalpha():
            body, _, inline = arg[1:].partition(":")
            low = body.lower()
            full = next((name for name in _PS_VALUE_PARAMS if len(low) >= 3 and name.startswith(low)), None)
            if full is not None:
                if inline:
                    named[full] = inline
                elif index + 1 < len(args):
                    named[full] = args[index + 1]
                    index += 1
            else:
                switches.add(low)
        else:
            operands.append(arg)
        index += 1
    return operands, named, switches


def _is_recursive(args: list[str]) -> bool:
    return any(
        arg in ("--recursive", "--archive") or re.fullmatch(r"-[A-Za-z]*[rRa][A-Za-z]*", arg)
        for arg in args if arg.startswith("-")
    )


def _copy_plan(name: str, args: list[str]) -> Optional[tuple[list[str], str, bool]]:
    """(sources, destination, recursive) of a copy or move command line, or None."""
    if name in _PS_STYLE:
        operands, named, switches = _ps_operands(args)
        slots = {"path": named.get("path") or named.get("literalpath"), "destination": named.get("destination")}
        spare = iter(operands)
        for slot in ("path", "destination"):
            if slots[slot] is None:
                slots[slot] = next(spare, None)
        if not slots["path"] or not slots["destination"]:
            return None
        recursive = any(item and "recurse".startswith(item) for item in switches)
        return [part for part in slots["path"].split(",") if part], slots["destination"], recursive
    operands, values = _operands(args, frozenset({"-t", "--target-directory"}))
    target = _last_value(values, "-t", "--target-directory")
    if target:
        return (operands, target, _is_recursive(args)) if operands else None
    if len(operands) < 2:
        return None
    return operands[:-1], operands[-1], _is_recursive(args)


def _extract_destination(name: str, args: list[str]) -> Optional[tuple[Optional[str]]]:
    """(destination or None) wrapped in a tuple when the command unpacks an archive; None when it does
    not. A missing destination means the current directory."""
    if name in ("tar", "bsdtar"):
        extracts = any(
            arg in ("--extract", "--get")
            or (not arg.startswith("--") and arg.startswith("-") and "x" in arg[1:] and not arg.startswith("-C"))
            or (index == 0 and re.fullmatch(r"[A-Za-z]+", arg) is not None and "x" in arg)
            for index, arg in enumerate(args)
        )
        if not extracts:
            return None
        _, values = _operands(args, frozenset({"-C", "--directory"}))
        return (_last_value(values, "-C", "--directory"),)
    if name == "unzip":
        _, values = _operands(args, frozenset({"-d"}))
        return (values.get("-d", [None])[-1],)
    if name == "expand-archive":
        operands, named, _ = _ps_operands(args)
        spare = iter(operands)
        if not (named.get("path") or named.get("literalpath")):
            next(spare, None)
        return (named.get("destinationpath") or named.get("destination") or next(spare, None),)
    if name in ("7z", "7za", "7zz"):
        first = next((arg for arg in args if not arg.startswith("-")), "")
        if first not in ("x", "e"):
            return None
        out = next((arg[2:] for arg in args if arg.startswith("-o") and len(arg) > 2), None)
        return (out,)
    return None


def _lock_scan(judge: _Judge, name: str, args: list[str], bases: list[Optional[str]]) -> None:
    """Reports a copy, an unpacking or a sync that can create the marker folder (see above)."""
    if name in _COPY_COMMANDS:
        plan = _copy_plan(name, args)
        if plan is None:
            return
        sources, destination, recursive = plan
        recursive = recursive or _COPY_COMMANDS[name]
        for base in judge.capped(bases):
            dest_text = _resolve_text(destination, base, judge.bash)
            if not dest_text or dest_text.startswith(_POSIX_PREFIX):
                continue
            dest_key = _key(dest_text)
            if _under(dest_key, judge.lock_key):
                judge.lock(destination, dest_text)
                return
            for source in sources:
                if _copy_creates_lock(judge, source, dest_text, dest_key, recursive, base):
                    judge.lock(destination, dest_text)
                    return
        return
    destinations: list[Optional[str]]
    if name in _SYNC_DEST_INDEX:
        operands = [arg for arg in args if not arg.startswith("-") and not _SWITCH_RE.match(arg)]
        index = _SYNC_DEST_INDEX[name]
        if len(operands) < 2 or index >= len(operands):
            return
        destinations = [operands[index]]
    elif name in _EXTRACT_COMMANDS:
        found = _extract_destination(name, args)
        if found is None:
            return
        destinations = [found[0]]
    else:
        return
    for destination in destinations:
        for base in judge.capped(bases):
            if destination is None:
                # No explicit destination: the shell's own directory, but only `.act-local` itself.
                if base and _resolve_key(base, None, judge.bash) == judge.lock_parent_key:
                    judge.lock(".", base or "")
                    return
                continue
            dest_text = _resolve_text(destination, base, judge.bash)
            if not dest_text or dest_text.startswith(_POSIX_PREFIX):
                continue
            dest_key = _key(dest_text)
            if _under(dest_key, judge.lock_key) or judge.is_parent_of_lock(dest_key):
                judge.lock(destination, dest_text)
                return


def _copy_creates_lock(
    judge: _Judge, source: str, dest_text: str, dest_key: str, recursive: bool, base: Optional[str],
) -> bool:
    leaf = _last_segment(source)
    known = bool(leaf) and leaf not in (".", "..") and not any(char in leaf for char in _GLOB_CHARS) \
        and not _DYNAMIC_RE.search(leaf)
    if known:
        landed = _key(dest_text.rstrip("\\/") + "/" + leaf)
        return _under(landed, judge.lock_key) or (recursive and judge.is_parent_of_lock(landed))
    if not recursive:
        return False
    if dest_key == judge.lock_parent_key:
        # Into `.act-local` itself: anything that can be named `outside-allow` (or holds it).
        if not leaf or leaf in (".", "..") or _DYNAMIC_RE.search(leaf):
            return True
        return fnmatch.fnmatchcase(_MARKER_PARTS[1], leaf)
    if judge.is_parent_of_lock(dest_key):
        # Into the project root or above: only a source from outside the project, and one that
        # can bring a hidden folder along (`dir/.`, `.*`) - a plain `*` never matches `.act-local`.
        brings_hidden = leaf in ("", ".", "..") or (leaf.startswith(".") and fnmatch.fnmatchcase(_MARKER_PARTS[0], leaf))
        if not brings_hidden or _DYNAMIC_RE.search(leaf):
            return False
        source_key = _resolve_key(source, base, judge.bash)
        return bool(source_key) and not _under(source_key, judge.root_key)
    return False


def _scan_word_lists(judge: _Judge, word_lists: list[list[str]], cwd: str) -> None:
    _scan_from(judge, word_lists, [cwd], 0)


def _scan_wsl(judge: _Judge, args: list[str], bases: list[Optional[str]], depth: int) -> bool:
    """The command line of a `wsl`/`wsl.exe` call read as the commands it runs inside WSL: its words with
    `/mnt/<x>/...` as drive <X>: (shell_targets._wsl_native_word, the mapping the write-target scanners
    apply to the same line), split by the shell lexer where wsl hands the text to the distribution's
    shell, taken as they stand under `--exec`. A `--cd` directory in Windows or `/mnt` form is a read and
    the base of what follows; a Linux one (`~`, `/home/...`) leaves the base unknown. False when the call
    runs no command line (`wsl --list`, `--export`, ...): the caller then reads the words as before."""
    parsed = _wsl_command_line(args)
    if parsed is None:
        return False
    rest, cd_dir, exec_mode = parsed
    if cd_dir is not None:
        moved = str(_wsl_native_word(cd_dir))
        if _DRIVE_RE.match(moved) or _UNC_RE.match(moved):
            judge.judge(moved, False, bases)
            texts = [
                text for base in judge.capped(bases)
                for text in [_resolve_text(moved, base, judge.bash)]
                if text and not text.startswith(_POSIX_PREFIX)
            ]
            bases = list(dict.fromkeys(texts)) if texts else [None]
        else:
            bases = [None]
    lists: list[list[str]] = []
    if exec_mode:
        lists.append(_Words(str(_wsl_native_word(word)) for word in rest))
    else:
        nested = Parse("Bash", " ".join(str(word) for word in rest))  # the nested text: its own reading
        for words in _shell_word_lists(nested):
            item = _Words(str(_wsl_native_word(word)) for word in words)
            item.feeds_xargs = bool(getattr(words, "feeds_xargs", False))
            lists.append(item)
    _scan_from(judge, lists, bases, depth + 1, in_wsl=True)
    return True


def _cut_from_quoted_word(text: str, words: list[str]) -> bool:
    """True when `text` is cut out of a longer word of `words` that has a quoted or escaped character (a mark
    other than "L" in its `live`): the shell does not brace-expand what such a word holds as typed. A word whose
    quoting is not known (no `live`) counts as unquoted."""
    for word in words:
        live = getattr(word, "live", None)
        if live is not None and len(live) == len(word) and text in str(word) and text != str(word):
            if any(mark != "L" for mark in live):
                return True
    return False


def _scan_from(
    judge: _Judge, word_lists: list[list[str]], bases: list[Optional[str]], depth: int, in_wsl: bool = False,
) -> None:
    """Read the commands of `word_lists`. `in_wsl`: they run inside a WSL distribution, whose `/` is not any
    folder the check can look at, so no URL route is left out there (_script_arg_start)."""
    for words in word_lists:
        split = _command_split(words)
        if split is None:
            continue
        name, args = split
        if name == "wsl" and depth < 2 and _scan_wsl(judge, args, bases, depth):
            continue  # the words of the wsl call itself are its options and the line read above
        feeds = bool(getattr(words, "feeds_xargs", False))
        lives = {str(word): word.live for word in words if getattr(word, "live", None) is not None}
        def route_absent(word: str, bases: list[Optional[str]] = bases) -> bool:
            first = _route_first_segment(word)
            return first is not None and not any(
                _root_entry_exists(first, base, judge.bash) for base in judge.capped(bases or [None])
            )

        ps_text = bool(getattr(words, "ps_text", False))  # a quoted first word is a string only in PowerShell text
        for text, strict in _read_candidates(
            name, args, feeds, not judge.bash, _program_word(words), None if in_wsl else route_absent,
            ps_text and _program_quoted(words), _marked_arguments(words, len(args)) if ps_text else None,
            # The `--text` exception: only the first plain command of the whole call, at the top level, outside WSL.
            depth == 0 and not in_wsl and bool(getattr(words, "first_plain", False))
            and _feedback_script_at_root(judge, name, args, judge.capped(bases)),
            judge.cmd_text,
        ):
            expand = not getattr(words, "literal_values", False)
            if expand and (strict or (text not in lives and _cut_from_quoted_word(text, words))):
                # A candidate cut out of a word (an option value, a string literal of inline code) is read
                # as bash would leave it when its word has a quoted or escaped character: no brace expansion.
                expand = False
            judge.judge(text, False, bases, expand=expand, live=lives.get(text))
        if len(words) > 2 and _PS_ASSIGN_RE.match(str(words[0])) and words[1] == "=":
            # `$t = "C:\\x"`: the value of an assignment is a word like any other.
            if _looks_like_path(str(words[2]), variables=(judge.bash, judge.cmd_text)):
                judge.judge(str(words[2]), False, bases)
        if name == "cmd" and depth < 2:
            # `cmd /c "type C:\\x"`: the string after /c is read by cmd, where a backslash is a
            # separator - not by the shell lexer, which would take it for an escape.
            flag = next((i for i, arg in enumerate(args) if arg.lower() in ("/c", "/k", "/r")), None)
            if flag is not None:
                try:
                    inner = Parse("PowerShell", " ".join(args[flag + 1:])).ps_words()  # the nested text: its own reading
                except Exception as exc:  # noqa: BLE001 - the command counts as not checked
                    judge.scanner_failed(exc)
                    inner = []
                if inner:
                    outer_cmd_text, judge.cmd_text = judge.cmd_text, True  # `%NAME%` is a variable in this text
                    try:
                        _scan_from(judge, inner, bases, depth + 1, in_wsl)
                    finally:
                        judge.cmd_text = outer_cmd_text
        try:
            _lock_scan(judge, name, args, bases)
        except Exception as exc:  # noqa: BLE001 - the plain read scan keeps its findings, the call is refused
            judge.scanner_failed(exc)
        if name not in _TEXT_COMMANDS and name not in _CD_NAMES and name != "export":
            # A command that runs in a directory outside the allowed places acts there, whatever its
            # words are (`cat a.txt` after the session started elsewhere).
            judge.judge(".", False, bases)
        if name in _CD_NAMES:
            index = _positional_after(args)
            if index is not None and args[index] not in ("-", "--"):
                moved = [
                    text for base in judge.capped(bases)
                    for text in [_resolve_text(args[index], base, judge.bash)]
                    if text and not text.startswith(_POSIX_PREFIX)
                ]
                if moved:
                    bases = list(dict.fromkeys(moved))


_QUOTED_HEREDOC_RE = re.compile(r"""<<(-?)\s*(?:'([^'\s]+)'|"([^"\s]+)"|\\(\w+))""")


def _arithmetic_open_before(command: str) -> list[bool]:
    """For every index of `command`: True when an arithmetic expression (`$(( ... ))`, `(( ... ))` at a command
    start, `$[ ... ]`) is still open there, counted across lines. Quotes are not followed, on purpose: a quote
    that hides an opener only makes more of the command count as arithmetic, where a `<<` is a shift and no heredoc
    (so less is stripped, never more)."""
    openers = {match.end() - 2 for match in _ARITHMETIC_START_RE.finditer(command)}
    flags = [False] * (len(command) + 1)
    stack: list[str] = []
    index = 0
    while index < len(command):
        flags[index] = "A" in stack or "B" in stack
        char = command[index]
        if index in openers or (char == "$" and command.startswith("$((", index)):
            if char == "$":
                flags[index + 1] = flags[index + 2] = True
                index += 1
            stack.append("A")
            flags[index + 1] = True
            index += 2
            continue
        if char == "$" and command.startswith("$[", index):
            stack.append("B")
        elif char == "(" and stack:
            stack.append("p")
        elif char == ")" and stack:
            if stack[-1] == "A":
                stack.pop()
                if command.startswith(")", index + 1):
                    flags[index + 1] = True
                    index += 1
            elif stack[-1] == "p":
                stack.pop()
        elif char == "]" and stack and stack[-1] == "B":
            stack.pop()
        index += 1
    return flags


def _without_arithmetic_shifts(command: str) -> str:
    """`command` with every `<<` inside an arithmetic expression blanked out (same length): the word lexers
    take `<<'EOF'` there for a heredoc and skip the lines up to `EOF`, which in bash are commands (`(( 1
    <<'EOF' ))` followed by `touch /x`). Nothing in an arithmetic expression is a path, so nothing is lost."""
    if "<<" not in command:
        return command
    inside = _arithmetic_open_before(command)
    chars = list(command)
    for index in range(len(chars) - 1):
        if chars[index] == "<" and chars[index + 1] == "<" and inside[index]:
            chars[index] = chars[index + 1] = " "
    return "".join(chars)


def _without_quoted_heredocs(command: str) -> str:
    """`command` without the body lines of every heredoc with a quoted delimiter (`<<'EOF'`,
    `<<"EOF"`, a backslash before the word), which the shell never runs; the opener and the
    terminator lines stay. Line based on purpose: it works when an earlier line holds a quote the
    lexers cannot close, the case where they would read the body as commands. Unquoted delimiters
    are left alone, since the shell expands (and runs) `$(...)` in their body."""
    kept: list[str] = []
    pending: list[tuple[str, bool]] = []
    for line in command.split("\n"):
        if pending:
            terminator, strip_tabs = pending[0]
            if (line.lstrip("\t") if strip_tabs else line).rstrip("\r") == terminator:
                pending.pop(0)
                kept.append(line)
            continue
        kept.append(line)
        for match in _QUOTED_HEREDOC_RE.finditer(line):
            pending.append((match.group(2) or match.group(3) or match.group(4), bool(match.group(1))))
    return "\n".join(kept)


# A heredoc with an unquoted delimiter whose body is only text: the words of its body that are the text of a pattern
# (_is_pattern_text) are no places. Only a heredoc that `cat`, `tee`, `git` or `gh` reads, alone on its line apart from
# output redirections, in a command that names no shell next to a `<<` (_heredoc_may_feed_shell): a body that a shell
# runs, or any other program, is read as before. A body line that holds a command substitution (`$(`, a backtick) is
# read as before, whole: the shell runs what is in it.
_PLAIN_HEREDOC_RE = re.compile(r"(?<!<)<<(-?)[ \t]*([A-Za-z_][A-Za-z0-9_]*)(?![\w'\"])")
_TEXT_HEREDOC_PROGRAMS = frozenset({"cat", "tee", "git", "gh"})
_HEREDOC_TAIL_RE = re.compile(r"^\s*(?:\d*>>?\s*[^\s;&|<>()]+\s*)*$")
_COMMAND_BREAK_RE = re.compile(r"&&|\|\||[;|&(\n]")


def _opens_text_heredoc(line: str) -> Optional[tuple[str, bool]]:
    """(delimiter, tabs stripped) when `line` opens exactly one heredoc with an unquoted delimiter for a program that
    reads its body as text (_TEXT_HEREDOC_PROGRAMS) and carries nothing after the delimiter but output redirections,
    else None."""
    if line.count("<<") != 1:
        return None
    match = _PLAIN_HEREDOC_RE.search(line)
    if match is None or not _HEREDOC_TAIL_RE.match(line[match.end():]):
        return None
    words = _COMMAND_BREAK_RE.split(line[:match.start()])[-1].split()
    while words and _ASSIGNMENT_RE.match(words[0]):
        words = words[1:]
    if not words or _command_name(words[0]) not in _TEXT_HEREDOC_PROGRAMS:
        return None
    return match.group(2), bool(match.group(1))


def _without_pattern_words_in_text_heredocs(command: str) -> str:
    """`command` with every word of a text heredoc body (_opens_text_heredoc) that is the text of a pattern
    (_is_pattern_text) replaced by `_`; the lines of the body that run a substitution, the opener and the terminator
    lines, and everything else stay. For the read scan only: a write is found in the command as it was typed."""
    if "<<" not in command or _heredoc_may_feed_shell(command):
        return command
    lines = command.split("\n")
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        out.append(line)
        index += 1
        opened = _opens_text_heredoc(line)
        if opened is None:
            continue
        delimiter, strip_tabs = opened
        end = next(
            (
                at for at in range(index, len(lines))
                if (lines[at].lstrip("\t") if strip_tabs else lines[at]).rstrip("\r") == delimiter
            ),
            None,
        )
        if end is None:
            continue  # no terminator: the rest is read as commands, as before
        for body in lines[index:end]:
            if "`" in body or "$(" in body:
                out.append(body)
            else:
                out.append(re.sub(r"\S+", lambda word: "_" if _is_pattern_text(word.group(0)) else word.group(0), body))
        index = end
    return "\n".join(out)


def _coarse_word_lists(command: str) -> list[list[str]]:
    return [fragment.split() for fragment in re.split(r"[;&|\n]+", command) if fragment.split()]


_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_]\w*\+?=")


def _leading_assignments(words: list[str]) -> list[str]:
    """The `NAME=value` words in front of a command (`T=/x cmd`, `env T=/x cmd`, or a line of only
    assignments): `_strip_command_prefix` drops them, but the value is a path like any other."""
    found: list[str] = []
    for word in words:
        text = str(word)
        if _ASSIGNMENT_RE.match(text):
            found.append(text)
        elif _command_name(text) != "env":
            break
    return found


def _shell_word_lists(parse: Parse) -> list[list[str]]:
    """The simple commands of `parse.command` as word lists, read the way every other check reads them
    (`Parse.words`); a coarse split only when the lexer fails. An assignment in front of a
    command is returned as the arguments of its own `export`; the command that feeds `xargs` is
    marked (`_Words`)."""
    try:
        raw = parse.words()
        lists: list[list[str]] = []
        for index, (words, _separator) in enumerate(raw):
            assigned = _leading_assignments(words)
            if assigned:
                exported = _Words(["export", *assigned])
                exported.literal_values = True
                lists.append(exported)
            stripped = _strip_command_prefix(words)
            if not stripped:
                continue
            item = _Words(stripped)
            # Only the first command of the call, with no assignment and no prefix word taken off (`env`, `nohup`,
            # `sudo`, `time` ...), can be the plain first command (_Words.first_plain).
            item.first_plain = (
                index == 0 and len(stripped) == len(words)
                and _is_first_plain(parse.command, stripped, bool(assigned))
            )
            following = raw[index + 1] if index + 1 < len(raw) else None
            if following and following[1] in ("|", "|&") and following[0]:
                item.feeds_xargs = _command_name(following[0][0]) in ("xargs", "parallel")
            lists.append(item)
        return lists
    except Exception:  # noqa: BLE001 - a scanner bug must not turn into a silent allow
        return _coarse_word_lists(parse.command)


_MAX_BARE_READ_DEPTH = 4  # nesting of `$(...)` texts looked into for a read without a program
# The redirections of other descriptors than the input one (a descriptor number in front of them is theirs).
_OUTPUT_REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>", ">&"})


def _substitution_texts(word: str) -> list[str]:
    """The text inside each `$(...)` that the lexer left in `word` (a `"..."` run: an unquoted one is cut into
    tokens that are read as they are) and the backtick spans of `word` (`word.subs`), each once. A `$(` the
    lexer read inside single quotes (live mark "'") or as an escaped `$` inside double quotes (mark "E") is text and gives
    nothing; a word without `live` (read by a nested scan) counts as live, as it does for the lexer. The end of
    a `$(` is found by the lexer's own walk (`_collect_dq_expansion`), so a substitution inside it is read when
    that text is, and the work grows with the length of the word, not with the number of its substitutions."""
    texts: list[str] = [str(span) for span in getattr(word, "subs", ())]
    for piece in getattr(word, "parts", (word,)):
        shown = str(piece)
        live = getattr(piece, "live", None)
        at = shown.find("$(")
        while at >= 0:
            if live is not None and len(live) == len(shown) and live[at] in ("'", "E"):
                at = shown.find("$(", at + 2)
                continue
            end = _collect_dq_expansion(shown, at + 1, [])
            texts.append(shown[at + 2:end - 1] if end > at + 2 and shown[end - 1] == ")" else shown[at + 2:end])
            at = shown.find("$(", end)
    return texts


def _shell_c_text(words: list[str]) -> Optional[str]:
    """The command line behind the `-c` flag of a shell (`bash -c '...'`), read the way the lexer hands it on
    (`_command_word_lists_new`): a flag `-c`, `-command`, `/c` or a short-flag group with a `c`, the next word with
    its quotes resolved. None for any other command."""
    stripped = _strip_command_prefix(words)
    if not stripped or _command_name(stripped[0]) not in _SHELL_NAMES:
        return None
    args = stripped[1:]
    for index, arg in enumerate(args[:-1]):
        flag = str(arg)
        if flag.lower() in ("-c", "-command", "/c") or (
            flag.startswith("-") and not flag.startswith("--") and "c" in flag[1:]
        ):
            return _ansi_c_unquote(_drop_escaping_backslashes(args[index + 1]))
    return None


def _bare_input_reads(command: str, depth: int = 0) -> list[str]:
    """The operands of every read by input redirection without a program: a simple command whose only word is
    the operand of one plain `<` (`$(< F)`, `$(<F)`, a backtick span `< F`, a statement `< F`), with at most
    redirections of other descriptors next to it (`2>/dev/null`, `2>&1`, `>/dev/null`). The lexer drops the `<`,
    so such a command comes back as a command named `F`, which no scan reads as a place; the tokens are read here
    to tell it from `$(F)`. Looked into: the commands of the text, the texts of `$(...)` inside double quotes and
    of backtick spans (not of single-quoted ones; the unquoted `$(...)` are tokens of the text itself) and the
    `-c` text of a shell (`bash -c 'x=$(< F)'`). A command with another word, a descriptor in front of the `<`,
    another input operator (`<<`, `<<<`, `<&`, `<>`, `<(`) or a second `<` is not one: it keeps the reading it
    always had."""
    if depth > _MAX_BARE_READ_DEPTH or "<" not in command:
        return []
    command = _join_line_continuations(command)
    tokens = None
    for attempt in (lambda: _line_mode_tokens(command, True), lambda: _shell_tokens(command, True, True)):
        try:
            tokens = attempt()
            break
        except ValueError:
            continue
    if tokens is None:
        return []
    tokens = _join_substitutions(tokens, command)
    found: list[str] = []
    nested: list[str] = []
    plain: list[str] = []  # the words of the simple command that are no operand of a redirection and no descriptor
    operators: list[str] = []
    operand = ""
    operator = ""  # the redirection whose operand is read next
    for token, is_operator in [*tokens, ("\n", True)]:
        if not is_operator:
            if operator == "<":
                operand = str(token)
            elif not operator:
                plain.append(token)
            operator = ""
            nested.extend(_substitution_texts(token))
            continue
        if token not in _SEPARATOR_OPS:
            if token in _OUTPUT_REDIRECTS and plain and str(plain[-1]).isdigit():
                plain.pop()  # `2>/dev/null`: the 2 is the descriptor of the redirection
            operators.append(str(token))
            operator = str(token)
            continue
        operator = ""
        if not plain and operand and sorted(operators)[:1] == ["<"] and operators.count("<") == 1 and all(
            item == "<" or item in _OUTPUT_REDIRECTS for item in operators
        ):
            found.append(operand)
        elif plain:
            text = _shell_c_text(plain)
            if text is not None:
                nested.append(text)
        plain = []
        operators = []
        operand = ""
    for text in nested:
        found.extend(_bare_input_reads(text, depth + 1))
    return found


def _bare_reads_as_cat(lists: list[list[str]], command: str) -> list[list[str]]:
    """`lists` (the commands of `command` as `_shell_word_lists` reads them) with a `cat <operand>` put behind
    each command that is a read by input redirection without a program (`_bare_input_reads`): the command is
    named `F` (and may carry the words of other redirections), and what it stands for is judged the way `cat F`
    is at the same place (the directory it runs in, the allowed places, a variable or substitution in `F`). The
    command itself stays as it was read, so nothing is judged less than before: as many commands as there are
    such reads get the `cat`, each against a read of the same text."""
    pending: dict[str, int] = {}
    for operand in _bare_input_reads(command):
        pending[operand] = pending.get(operand, 0) + 1
    if not pending:
        return lists
    result: list[list[str]] = []
    for words in lists:
        result.append(words)
        key = str(words[0]) if words else ""
        if key and pending.get(key, 0) > 0 and not getattr(words, "ps_text", False):
            pending[key] -= 1
            item = _Words(["cat", words[0]])
            item.literal_values = bool(getattr(words, "literal_values", False))
            result.append(item)
    return result


# Programs whose `-c` text is code of a language, not a command line.
_CODE_INTERPRETERS = _INTERPRETERS - {"pwsh", "powershell"}


# Programs that run their text as PowerShell: the words read from it stand for PowerShell text (_Words.ps_text).
_PS_TEXT_PROGRAMS = frozenset({"pwsh", "powershell", "iex", "invoke-expression"})
# Programs whose text the shell lexer reads again as commands of another language or shell (command_words'
# nested reading), so the lists it hands out after one of them are no PowerShell text.
_FOREIGN_TEXT_PROGRAMS = _SHELL_NAMES | {"eval", "find", "parallel", "cmd"}


def _ps_lists(parse: Parse, depth: int = 0, ps_text: bool = True) -> list[list[str]]:
    """`Parse.ps_words(2)` with one change: in the `-c` text of a language interpreter (`python -c "print(7
    // 2)"`) a word of only slashes is an operator or a comment of that language, not a path, so it is
    left out. The text of a nested shell or PowerShell (`pwsh -c "ls //"`) is a command line and keeps
    every word. Each list says whether it was read from PowerShell text (`ps_text`): the text itself is, the
    `-c` text of a call is only when the program is `pwsh` or `powershell` (`bash -c "'ls' / 2"` holds bash
    text, which the PowerShell tokenizer reads as it can)."""
    lists: list[list[str]] = []
    for words in parse.ps_words(2):  # 2: the nested text is read here, not there
        marked = _Words(words)
        marked.ps_text = ps_text
        # The first list of the top-level call is its first command; a nested text (below, appended after its
        # command) never stands at index 0 and is read at depth + 1, where nothing is marked.
        marked.first_plain = depth == 0 and not lists and _is_first_plain(parse.command, words)
        lists.append(marked)
        inner = _extract_ps_command_flag(words[1:]) if depth < 2 else None
        if not inner:
            continue
        # the nested text: its own reading
        nested = _ps_lists(Parse(parse.tool_name, inner), depth + 1, ps_text and _runs_ps_text(words))
        if _command_name(words[0]) in _CODE_INTERPRETERS:
            trimmed = ([word for word in item if not _BARE_SLASHES_RE.match(word)] for item in nested)
            kept = []
            for item, before in zip(trimmed, nested):
                if item:
                    cut = _Words(item)
                    cut.ps_text = bool(getattr(before, "ps_text", False))
                    kept.append(cut)
            nested = kept
        lists.extend(nested)
    return lists


def _runs_ps_text(words: list[str]) -> bool:
    """True when the program of one simple command runs its text as PowerShell (`pwsh`, `powershell`, `iex`),
    looked through an assignment prefix, the call operator `&` and wrapper commands."""
    plain = [str(word) for word in words]
    while len(plain) > 2 and _PS_ASSIGN_RE.match(plain[0]) and plain[1] == "=":
        plain = plain[2:]
    if plain and plain[0] == "&":
        plain = plain[1:]
    stripped = _strip_command_prefix(plain)
    return bool(stripped) and _command_name(stripped[0]) in _PS_TEXT_PROGRAMS


def _mark_shell_lists(lists: list[list[str]]) -> list[list[str]]:
    """The shell lexer's lists of a PowerShell call's text, each marked as PowerShell text (_Words.ps_text) unless
    it comes after a program that runs text of another language (`bash -c "'ls' / 2"`: the lexer reads the nested
    text after the call, in order). The lexer hands out the top-level commands and the nested texts in one list
    without a depth, so a program of that kind anywhere before a list takes it out of PowerShell text: a
    quoted first word is then no string there, and the call is read the way it always was."""
    marked: list[list[str]] = []
    foreign = False
    for words in lists:
        item = _Words(words)
        item.feeds_xargs = bool(getattr(words, "feeds_xargs", False))
        item.literal_values = bool(getattr(words, "literal_values", False))
        item.first_plain = bool(getattr(words, "first_plain", False))
        item.ps_text = not foreign
        marked.append(item)
        plain = [str(word) for word in words]
        while len(plain) > 2 and _PS_ASSIGN_RE.match(plain[0]) and plain[1] == "=":
            plain = plain[2:]
        if plain and plain[0] == "&":
            plain = plain[1:]
        stripped = _strip_command_prefix(plain)
        if stripped and _command_name(stripped[0]) in _FOREIGN_TEXT_PROGRAMS:
            foreign = True
    return marked


# --- loop words that are only the tail of a URL ---------------------------------------------------
#
# `for p in /a /b; do curl "https://host$p"; done`: the words after `in` are no files, they only ever
# stand directly behind `<scheme>://<host>` or `<scheme>://<host>/<path>` (written out) in a URL.
# Allow-list: the words are left out of the read scan only when the loop is literal and EVERY use of the
# variable in the command is such a URL tail inside its body; anything else (a use outside the body, a plain `$p`, `${p:-x}`, `${!p}`, a `file:` URL, a
# body with a command substitution, a nested loop, `eval` ...) reads the words as before.

_LOOP_WORD = r"[^\s;&|<>$`'\"\\(){}*?\[\]~#!=]+"
_LOOP_HEAD_RE = re.compile(
    r"(?:^|(?<=[;&|\n]))[ \t]*for[ \t]+(?P<var>[A-Za-z_]\w*)[ \t]+in[ \t]+"
    r"(?P<words>" + _LOOP_WORD + r"(?:[ \t]+" + _LOOP_WORD + r")*)[ \t]*(?:;|\n)[ \t\n]*do(?=[\s;])"
)
_LOOP_DONE_RE = re.compile(r"(?:^|(?<=[\s;]))done(?=[\s;&|)]|$)")
_LOOP_BODY_BAD_RE = re.compile(
    r"`|\$\(|<<|\$\{!|(?:^|(?<=[;&|(\n]))[ \t]*\.(?=\s|$)"
    r"|\b(?:for|while|until|do|case|select|function|coproc|eval|declare|typeset|source"
    r"|export|local|readonly|set|IFS)\b"
)
_URL_TAIL_SCHEMES = "https?|ftps?|wss?"


def _in_quotes_at(command: str, position: int) -> bool:
    """True when `position` lies inside a quoted string of the shell command (a plain left-to-right
    reading, good enough to keep a loop that is only text out of the allow-list)."""
    state = ""
    index = 0
    while index < position:
        char = command[index]
        if state == "'":
            if char == "'":
                state = ""
        elif char == "\\":
            index += 1
        elif state == '"':
            if char == '"':
                state = ""
        elif char in ("'", '"'):
            state = char
        index += 1
    return state != ""


_URL_PATH_STOP = frozenset("$`'\"\\;&|<>(){}")
_URL_START_RE = re.compile(rf"(?:^|(?<==))(?:{_URL_TAIL_SCHEMES})://[^/]", re.IGNORECASE)
_BASE_NAME_RE = re.compile(r"\$(?:(\w+)|\{(\w+)\})\Z")
_BASE_SEGMENT_RE = re.compile(r"(?P<name>[A-Za-z_]\w*)(?:/.*)?\Z", re.DOTALL)


def _loop_ref_re(name: str) -> "re.Pattern[str]":
    """`$name` or `${name}` as a whole (`name` already escaped)."""
    return re.compile(rf"\$(?:{name}(?!\w)|\{{{name}\}})")


def _url_segment(command: str, ref: int) -> tuple[int, str]:
    """The run of characters directly before `ref` that may belong to one URL word (no whitespace, `$`, quote,
    backtick, backslash or one of `;&|<>(){}`) and where it starts. Runs of different refs never overlap."""
    start = ref
    while start > 0 and not command[start - 1].isspace() and command[start - 1] not in _URL_PATH_STOP:
        start -= 1
    return start, command[start:ref]


def _url_tail_at(command: str, ref: int) -> bool:
    """True when the variable reference at `ref` stands directly behind a written-out `<scheme>://<host>` or
    `<scheme>://<host>/<path>` that begins a word or follows an `=` (linear: only the run before `ref` is read)."""
    start, segment = _url_segment(command, ref)
    for match in _URL_START_RE.finditer(segment):
        if match.start() > 0 or start == 0 or command[start - 1].isspace() or command[start - 1] in "'\"":
            return True
    return False


def _url_assigned_names(command: str) -> frozenset[str]:
    """The names the command assigns a value that starts with `<scheme>://` (collected once per command, so the
    hint stays linear in the number of uses)."""
    return frozenset(
        match.group(1)
        for match in re.finditer(
            rf"(?:^|(?<=[\s;&|(]))([A-Za-z_]\w*)=[\"']?(?:{_URL_TAIL_SCHEMES})://", command, re.IGNORECASE
        )
    )


def _url_base_at(command: str, ref: int, assigned: frozenset[str]) -> bool:
    """True when the reference at `ref` stands behind `$NAME` or `${NAME}` (a written-out `/path` may sit between)
    and NAME is in `assigned` (`_url_assigned_names`: the command assigns it a value that starts with `<scheme>://`)."""
    start, segment = _url_segment(command, ref)
    name = ""
    if start > 0 and command[start - 1] == "$":
        found = _BASE_SEGMENT_RE.match(segment)
        name = found.group("name") if found else ""
    elif start > 0 and command[start - 1] == "}" and (not segment or segment.startswith("/")):
        found = _BASE_NAME_RE.search(command[max(0, start - 70):start])
        name = (found.group(2) or "") if found else ""
    return bool(name) and name in assigned


def _url_loop_words(command: str) -> list[tuple[int, int]]:
    """The (start, end) spans of the word lists after `in` of the `for` loops whose variable is used
    only as the tail of a `<scheme>://<host>` or `<scheme>://<host>/<path>` URL inside the loop's body (see
    above)."""
    if "<<" in command:
        return []
    spans: list[tuple[int, int]] = []
    for head in _LOOP_HEAD_RE.finditer(command):
        var = head.group("var")
        if _in_quotes_at(command, head.start("var")):
            continue
        done = next(
            (m for m in _LOOP_DONE_RE.finditer(command, head.end()) if not _in_quotes_at(command, m.start())),
            None,
        )
        if done is None:
            continue
        body_start, body_end = head.end(), done.start()
        if _LOOP_BODY_BAD_RE.search(command[body_start:body_end]):
            continue
        name = re.escape(var)
        uses = {
            match.start()
            for match in re.finditer(rf"\$(?:{name}(?!\w)|\{{[^}}]*(?<!\w){name}(?!\w)[^}}]*\}})", command)
        }
        tails = {
            match.start()
            for match in _loop_ref_re(name).finditer(command, body_start, body_end)
            if _url_tail_at(command, match.start())
        }
        # The bare name may occur only in the head and in the tails: `x=p; cat "${!x}"` and `printenv p`
        # use the variable by name alone.
        names = len(re.findall(rf"(?<!\w){name}(?!\w)", command))
        if uses and uses == tails and names == 1 + len(tails):
            spans.append((head.start("words"), head.end("words")))
    return spans


_URL_LOOP_HINT = (
    "The loop puts its variable into a URL: write whole URLs as the loop words, or write the address out "
    "before the variable (`https://host/path$p`)."
)


def _url_loop_hint(command: str, found: list["_Finding"]) -> str:
    """A short way out (with a leading space, ending in a period) when a finding falls on a word of a `for`
    loop that `_url_loop_words` did not free and whose body uses the loop variable only inside URL words (behind
    a written-out address, or behind a variable assigned a `<scheme>://` value); empty otherwise."""
    try:
        if "<<" in command or "://" not in command or not found:
            return ""
        freed = set(_url_loop_words(command))
        assigned = _url_assigned_names(command)
        raws = {item.raw for item in found if not item.write}
        for head in _LOOP_HEAD_RE.finditer(command):
            if (head.start("words"), head.end("words")) in freed or _in_quotes_at(command, head.start("var")):
                continue
            if not raws.intersection(head.group("words").split()):
                continue
            done = next(
                (m for m in _LOOP_DONE_RE.finditer(command, head.end()) if not _in_quotes_at(command, m.start())),
                None,
            )
            if done is None:
                continue
            body_start, body_end = head.end(), done.start()
            name = re.escape(head.group("var"))
            uses = [
                match.start()
                for match in re.finditer(rf"\$(?:{name}(?!\w)|\{{[^}}]*(?<!\w){name}(?!\w)[^}}]*\}})", command)
                if body_start <= match.start() < body_end
            ]
            refs = {m.start() for m in _loop_ref_re(name).finditer(command, body_start, body_end)}
            if uses and all(
                use in refs and (_url_tail_at(command, use) or _url_base_at(command, use, assigned)) for use in uses
            ):
                return " " + _URL_LOOP_HINT
    except Exception:  # noqa: BLE001 - no hint then
        return ""
    return ""


def _without_url_loop_words(command: str) -> str:
    """`command` with the words of every loop of `_url_loop_words` replaced by a plain word, for the read
    scan only (the write-target scanners get the command as it is)."""
    try:
        spans = _url_loop_words(command)
    except Exception:  # noqa: BLE001 - no allow-list then, the words are read as before
        return command
    for start, end in reversed(spans):
        command = command[:start] + "_" + command[end:]
    return command


# `eval`/`source` next to a `/` is a path segment (`src/eval/notes.md`), not the shell word.
_EVAL_LINE_RE = re.compile(r"(?<![\w./-])(?:eval|source)(?![\w./-])|(?:^|[\s;&|(])\.\s+<\(")
_ANY_HEREDOC_RE = re.compile(r"(?<!<)<<(-?)[ \t]*(?:'([^'\s]+)'|\"([^\"\s]+)\"|\\?([A-Za-z_]\w*))")


_MAX_EVAL_BODY_LINES = 500  # the most body lines read from eval heredocs; no real command line holds more


class _EvalBodiesTooLarge(Exception):
    """The heredoc bodies run by eval hold more lines than _MAX_EVAL_BODY_LINES."""


def _bodies_run_by_eval(command: str) -> str:
    """The body lines of every heredoc that is opened on a line with `eval`, `source` or `. <(`, as extra lines (each
    starting a new line): `eval "$(cat <<EOF` and `source <(cat <<EOF` print the body and the shell then runs it, so
    its words are commands, quoted delimiter or not. A heredoc without a terminator line adds nothing (the lexer reads
    the rest as commands already). The scan goes on after the end of a body, and a second heredoc opened on the same
    line is read after it; more than _MAX_EVAL_BODY_LINES body lines raise _EvalBodiesTooLarge."""
    if "<<" not in command:
        return ""
    lines = command.split("\n")
    extra: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if "<<" not in line or not _EVAL_LINE_RE.search(line):
            continue
        for match in _ANY_HEREDOC_RE.finditer(line):
            delimiter = match.group(2) or match.group(3) or match.group(4)
            strip_tabs = bool(match.group(1))
            end = next(
                (
                    at for at in range(index, len(lines))
                    if (lines[at].lstrip("\t") if strip_tabs else lines[at]).rstrip("\r") == delimiter
                ),
                None,
            )
            if end is None:
                continue
            extra.extend(lines[index:end])
            if len(extra) > _MAX_EVAL_BODY_LINES:
                raise _EvalBodiesTooLarge(len(extra))
            index = end + 1  # a second heredoc of this line starts after the body just read
    return "".join("\n" + body for body in extra)


# --- words of a Bash line with their place in the text ------------------------------------------
#
# The word lists of the shared lexer hand back the operand of a redirection among the arguments and say nothing
# about where a word stood. The two forms read as no place (`tr` operands, a `/mnt` variable for wsl) need both, so
# this reader goes over the text once more. It knows only what it can read for sure: anything else (a heredoc, a
# backtick, arithmetic, an unbalanced quote or parenthesis) makes it give up, and the line is judged as it stands.

_DOLLAR_NAME_RE = re.compile(r"\$(?:\{(?P<braced>[A-Za-z_]\w*)\}|(?P<plain>[A-Za-z_]\w*))")


class _Unread(Exception):
    """The line holds syntax _LineReader does not read."""


@dataclass
class _LineWord:
    start: int
    end: int = 0
    value: str = ""  # quotes and escapes removed; only meaningful for a literal word
    literal: bool = True  # no expansion and no substitution in it
    uses: list = field(default_factory=list)  # (start, end, name) of each plain `$name` / `${name}` the shell expands


class _LineReader:
    """The simple commands of a Bash line, each as its words without the operands of its redirections."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.commands: list[list[_LineWord]] = []
        # A redirection with no program word in front of it (`< f tr a b`, `{ ...; } < f`, `( ... ) < f`,
        # `done < f`): the word lists take its target for a program, which is never judged.
        self.loose_redirect = False

    def read(self, index: int = 0, closer: str = "") -> int:
        text = self.text
        words: list[_LineWord] = []
        target_next = False
        while index < len(text):
            char = text[index]
            if char in " \t\r":
                index += 1
            elif char == "#":
                end = text.find("\n", index)
                index = len(text) if end < 0 else end
            elif char in "<>" and not text.startswith(("<(", ">("), index):
                if text.startswith("<<", index) and not text.startswith("<<<", index):
                    raise _Unread
                index += 3 if text.startswith("<<<", index) else 1
                if not text.startswith("<<<", index - 3) and index < len(text) and text[index] in ">&|":
                    index += 1
                target_next = True
                self.loose_redirect = self.loose_redirect or _program_at(text, words) is None
            elif text.startswith("&>", index):
                index += 3 if text.startswith("&>>", index) else 2
                target_next = True
                self.loose_redirect = self.loose_redirect or _program_at(text, words) is None
            elif char == "(" and index and text[index - 1] == "=":  # an array: its words are values, no command
                raise _Unread
            elif char in ";&|\n(":
                if words:
                    self.commands.append(words)
                words, target_next = [], False
                index = self.read(index + 1, ")") if char == "(" else index + 1
            elif char == ")":
                if closer != ")":
                    raise _Unread
                if words:
                    self.commands.append(words)
                return index + 1
            else:
                word, index = self._word(index)
                raw = text[word.start:word.end]
                if target_next:
                    target_next = False
                elif not (index < len(text) and text[index] in "<>" and re.fullmatch(r"\d+|\{\w+\}", raw)):
                    words.append(word)  # else the descriptor of the redirection behind it
        if closer:
            raise _Unread
        if words:
            self.commands.append(words)
        return index

    def _word(self, index: int) -> tuple[_LineWord, int]:
        text = self.text
        word = _LineWord(index)
        value: list[str] = []
        while index < len(text):
            char = text[index]
            if char in "<>" and index == word.start:  # a process substitution
                word.literal = False
                index = self.read(index + 2, ")")
            elif char in " \t\r\n;&|()<>":
                break
            elif char == "'":
                end = text.find("'", index + 1)
                if end < 0:
                    raise _Unread
                value.append(text[index + 1:end])
                index = end + 1
            elif char == "\\":
                value.append(text[index + 1:index + 2])
                index += 2
            elif char == '"':
                index = self._quoted(index + 1, word, value)
            elif char == "`":
                raise _Unread
            elif text.startswith("$'", index):
                end = index + 2
                while end < len(text) and text[end] != "'":
                    end += 2 if text[end] == "\\" else 1
                if end >= len(text):
                    raise _Unread
                value.append(text[index + 2:end])
                index = end + 1
            elif char == "$":
                index = self._dollar(index, word, value)
            else:
                value.append(char)
                index += 1
        word.end = index
        word.value = "".join(value)
        return word, index

    def _quoted(self, index: int, word: _LineWord, value: list[str]) -> int:
        text = self.text
        while index < len(text):
            char = text[index]
            if char == '"':
                return index + 1
            if char == "`":
                raise _Unread
            if char == "\\" and text[index + 1:index + 2] in ("$", "`", '"', "\\"):
                value.append(text[index + 1])
                index += 2
            elif char == "$":
                index = self._dollar(index, word, value)
            else:
                value.append(char)
                index += 1
        raise _Unread

    def _dollar(self, index: int, word: _LineWord, value: list[str]) -> int:
        text = self.text
        if text.startswith("$((", index):
            raise _Unread
        if text.startswith("$(", index):
            word.literal = False
            return self.read(index + 2, ")")
        match = _DOLLAR_NAME_RE.match(text, index)
        if match:
            word.literal = False
            word.uses.append((index, match.end(), match.group("braced") or match.group("plain")))
            return match.end()
        if text.startswith("${", index):
            end = text.find("}", index)
            if end < 0 or any(char in text[index + 2:end] for char in "{'\"`$("):
                raise _Unread
            word.literal = False
            return end + 1
        following = text[index + 1:index + 2]
        if following and (following in "?#@*!$-" or following.isalnum()):
            word.literal = False
            return index + 2
        value.append("$")
        return index + 1


def _line_commands(text: str) -> Optional[_LineReader]:
    """`text` (line continuations joined) read by _LineReader, or None when it gives up."""
    reader = _LineReader(text)
    try:
        reader.read()
    except (_Unread, RecursionError):
        return None
    return reader


def _program_at(text: str, words: list[_LineWord]) -> Optional[int]:
    """Index of the program word of one command of _LineReader, behind assignments, reserved words and wrapper
    commands with their numbers (`timeout 5`). None when a wrapper has an option, whose value could be taken for
    the program, when the wrapper is `parallel` (it hands its words to a shell), or when no word is left."""
    wrapped = False
    for index, word in enumerate(words):
        raw = text[word.start:word.end]
        if _ASSIGNMENT_RE.match(raw) or raw in _RESERVED_PREFIXES:
            continue
        if wrapped and re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", raw):
            continue
        if raw.startswith("-"):
            return None
        name = _command_name(raw)
        if name not in _WRAPPER_COMMANDS:
            return index
        if name == "parallel":
            return None
        wrapped = True
    return None


_TR_REDEFINED_RE = re.compile(r"(?<![\w-])(?:function\s+tr(?![\w-])|tr\s*\(\s*\)|alias\s[^;\n]*(?<![\w-])tr=|hash\s+-p|BASH_CMDS|BASH_ALIASES)")


def _without_tr_operands(command: str) -> str:
    """`command` with the literal operands of every command whose program word is exactly `tr` blanked: tr takes
    two character sets (`tr / _`) and opens no file. Its redirections stay where they are, and so does every word
    with a variable or a substitution. A line that defines its own `tr`, and one with a redirection that stands
    behind no program word, stays as it is."""
    if "tr" not in command:
        return command
    text = _join_line_continuations(command)
    if _TR_REDEFINED_RE.search(text):
        return command
    reader = _line_commands(text)
    if reader is None or reader.loose_redirect:
        return command
    chars = list(text)
    changed = False
    for words in reader.commands:
        at = _program_at(text, words)
        if at is None or words[at].value != "tr" or not words[at].literal:
            continue
        for word in words[at + 1:]:
            if word.literal:
                chars[word.start:word.end] = " " * (word.end - word.start)
                changed = True
    return "".join(chars) if changed else command


_WSL_VALUE_RE = re.compile(r"/mnt/[A-Za-z](?:/[\w .+,@=:%^-]*)*")
# Variables the shell itself reads, so that a use of them is not written in the line.
_SHELL_READ_NAMES = frozenset({
    "_", "CDPATH", "DIRSTACK", "ENV", "FUNCNAME", "GLOBIGNORE", "GROUPS", "HISTFILE", "HOME", "IFS", "OLDPWD", "PATH",
    "PIPESTATUS", "PS4", "PWD", "SHELL", "TMPDIR",
})
# What may stand in front of such an assignment: blanks, comments and assignments of literal values (`export` too),
# each of which runs in any case. And what may end it: the line, `;` or `&&`, not a pipe, `&` or `||`.
_LEADING_ASSIGNMENTS_RE = re.compile(
    r"(?:\s|#[^\n]*\n|(?:export[ \t]+)?[A-Za-z_]\w*=(?:'[^']*'|\"[^\"$`\\]*\"|[\w./:,@+=%^-])*[ \t]*(?:;|&&|\n))*"
)
_STATEMENT_END_RE = re.compile(r"[ \t\r]*(?:;|&&|\n)")
_HIDDEN_USE_RE = re.compile(
    r"(?<![\w./-])(?:eval|source|allexport|IFS)(?![\w./-])|(?<![\w-])set\s+-\w*a|(?:^|[;&|({\n])[ \t]*\.[ \t]"
)


def _wsl_line_words(text: str, words: list[_LineWord]) -> list[_LineWord]:
    """The words of one command that belong to what a `wsl`/`wsl.exe` call runs inside WSL: its command line and
    the value of `--cd`. Empty for any other command."""
    at = _program_at(text, words)
    if at is None or words[at].value.lower() not in ("wsl", "wsl.exe"):
        return []
    args = words[at + 1:]
    values = [word.value if word.literal else text[word.start:word.end] for word in args]
    parsed = _wsl_command_line(values)
    if parsed is None:
        return []
    start = len(values) - len(parsed[0])
    line = args[start:]
    if "--cd" in values[:start]:
        line = args[values.index("--cd") + 1:][:1] + line
    return line


def _with_wsl_variables(command: str) -> str:
    """`command` with each variable that only carries a drive path into wsl written out: `P=/mnt/d/x; wsl cat
    "$P"` reads like `P='D:/x'; wsl cat "/mnt/d/x"`, so both scans judge the value as drive D: and each use as wsl
    reads it (a `..` behind the variable included). Only on Windows, and only when the assignment is a statement of
    its own at the start of the line (only other literal assignments before it) with a literal value, the name is no variable of the environment or one the shell reads itself, and
    every occurrence of the name in the line is that assignment or a plain `$NAME` / `${NAME}` in the command line
    of a wsl call, at least one of them. The value is written in as it is, so an unquoted use splits at a blank as
    the shell does. Anything else leaves the line as it is."""
    if sys.platform != "win32" or "/mnt/" not in command:
        return command
    text = _join_line_continuations(command)
    if _HIDDEN_USE_RE.search(text):
        return command
    reader = _line_commands(text)
    if reader is None:
        return command
    commands = reader.commands
    uses: dict[tuple[int, int], str] = {}
    for words in commands:
        for word in _wsl_line_words(text, words):
            uses.update({(start, end): name for start, end, name in word.uses})
    environment = {key.upper() for key in os.environ}
    edits: list[tuple[int, int, str]] = []
    for words in commands:
        if not all(_ASSIGNMENT_RE.match(text[word.start:word.end]) for word in words):
            continue
        if not (_LEADING_ASSIGNMENTS_RE.fullmatch(text, 0, words[0].start)
                and _STATEMENT_END_RE.match(text, words[-1].end)):
            continue  # it may not have run, or not yet, when the variable is used
        for word in words:
            name, _equals, value = word.value.partition("=")
            if (
                not word.literal or not text.startswith(f"{name}=", word.start) or not _WSL_VALUE_RE.fullmatch(value)
                or name.upper() in environment or name.upper() in _SHELL_READ_NAMES or name.upper().startswith("BASH")
            ):
                continue
            own = [(start, end) for (start, end), used in uses.items() if used == name]
            occurrences = [
                match.span() for match in re.finditer(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])", text)
                if not word.start <= match.start() < word.end
            ]
            covered = all(any(start <= at and to <= end for start, end in own) for at, to in occurrences)
            if not own or len(occurrences) != len(own) or not covered:
                continue
            edits.append((word.start, word.end, f"{name}='{_wsl_native_word(value)}'"))
            edits.extend((start, end, value) for start, end in own)
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    return text if edits else command


def _shell_findings(judge: _Judge, tool: str, command: str, cwd: str, parse: Parse) -> None:
    powershell = tool == "PowerShell"
    if not powershell:
        try:
            command = _with_wsl_variables(command)  # both scans below read the drive the value stands for
        except Exception as exc:  # noqa: BLE001 - the line as typed is scanned, the call is refused
            judge.scanner_failed(exc)
    whole = command  # the write scan below reads the program a quoted heredoc feeds to an interpreter, like `-c`/`-e`
    # The text of a quoted heredoc is never run; cut out first, so that a line of the command that
    # does not tokenize cannot push a scanner into reading the body as commands (`<id>` in a commit
    # message would be a redirection). A body a shell may run (`bash <<'EOF'`) stays.
    if not powershell:
        try:
            command = _without_arithmetic_shifts(command)
            if not _heredoc_may_feed_shell(command):
                command = _without_quoted_heredocs(command)
        except Exception:  # noqa: BLE001 - the whole command is scanned then
            pass
        try:
            command += _bodies_run_by_eval(whole)
        except _EvalBodiesTooLarge:
            judge.unchecked.append(
                f"it holds more than {_MAX_EVAL_BODY_LINES} lines of heredoc bodies run by eval or source, "
                "more than can be read; split the command"
            )
        except Exception:  # noqa: BLE001 - the command stays as it is
            pass
    # Writes first: a word that is also a write target is reported as the write.
    try:
        if len(_CD_WORD_RE.findall(command)) > _MAX_CD_FOR_TARGET_SCAN:
            # The shared write-target scanners follow every directory change and their cost grows with
            # the cube of a `cd a; cd b; ...` chain (800 of them: 20 s, past any hook timeout). They are
            # not run beyond a chain no real command line has, and the call is refused rather than let
            # through unchecked: a write behind such a chain would not be seen. A word that names the
            # marker folder is still reported as a write to it.
            judge.unchecked.append(
                f"it holds more than {_MAX_CD_FOR_TARGET_SCAN} directory changes (cd, pushd, Set-Location ...), "
                "more than the write-target scanners can follow"
            )
            if "outside-allow" in command.lower():
                judge.lock(".act-local/outside-allow", judge.lock_dir)
        elif powershell:
            reading = parse.for_text(command)
            targets = reading.write_targets(cwd, _GIT_WRITES_WORKER_SCOPE)
            if targets is None:
                targets = reading.ps_raw_redirects()
            for target in sorted(targets):
                if _is_unplaced_target(target):
                    # The scanner could not place this write (a relative one behind more directory changes than
                    # it tracks, a command larger than its budget): not checked in full, refused like a scanner
                    # failure — never resolved against the directory the command started in.
                    reason = f"it holds a write the scanner could not place ({_unplaced_reason(target)})"
                    if reason not in judge.unchecked:
                        judge.unchecked.append(reason)
                    continue
                judge.judge(target, True, [cwd], live=getattr(target, "live", None))
        else:
            scanned = parse.for_text(whole if mentions_interpreter(whole) else command)
            for target, base in scanned.bash_write_targets(cwd, _GIT_WRITES_WORKER_SCOPE):
                if _is_unplaced_target(target):
                    judge.unchecked.append(f"it holds a write the scanner could not place ({_unplaced_reason(target)})")
                    continue
                judge.judge(str(target), True, [base if base is not None else cwd], live=getattr(target, "live", None))
    except Exception as exc:  # noqa: BLE001 - the read scan below still runs, the call is refused
        judge.scanner_failed(exc)
    groups: list[list[list[str]]] = []
    if powershell:
        try:
            groups.append(_ps_lists(parse.for_text(command)))
        except Exception as exc:  # noqa: BLE001
            judge.scanner_failed(exc)
    try:
        # The inside of a shell arithmetic expression is no command line (PowerShell has none of that syntax).
        shell_text = command if powershell else _without_url_loop_words(_without_arithmetic(command))
        if not powershell:
            try:
                shell_text = _without_tr_operands(shell_text)
            except Exception:  # noqa: BLE001 - the operands are judged then, as any word
                pass
            try:
                shell_text = _without_pattern_words_in_text_heredocs(shell_text)
            except Exception:  # noqa: BLE001 - the text is read whole then, as before
                pass
        shell_lists = _shell_word_lists(parse.for_text(shell_text))
        if not powershell:
            # `$(< F)`, `` `< F` `` and a statement `< F` read F like `cat F` (Bash only: not a syntax of PowerShell)
            shell_lists = _bare_reads_as_cat(shell_lists, shell_text)
        groups.append(_mark_shell_lists(shell_lists) if powershell else shell_lists)
    except Exception as exc:  # noqa: BLE001
        judge.scanner_failed(exc)
    for lists in groups:
        try:
            _scan_word_lists(judge, lists, cwd)
        except Exception as exc:  # noqa: BLE001 - one group failing leaves the other, the call is refused
            judge.scanner_failed(exc)


# --- the check ---------------------------------------------------------------------------------

def _project_root() -> Optional[Path]:
    starts: list[Optional[Path]] = []
    project_dir = os.environ.get("CLAUDE_PROJECT_DIR", "").strip()
    if project_dir:
        starts.append(Path(project_dir))
    starts.append(None)
    for start in starts:
        try:
            return actlib.repo_root(start)
        except (RuntimeError, OSError):
            continue
    return None


_ALLOWED_SHOWN = 6  # places named in a refusal message; the rest is counted


def _allowed_places_text(places: Optional[_Places]) -> str:
    """` (allowed: <place>, <place> (read-only), +<n> more)`: the places the project and its owner opened, or ""."""
    if places is None or not places.named:
        return ""
    items = [f"{text} (read-only)" if read_only else text for text, read_only in places.named[:_ALLOWED_SHOWN]]
    if len(places.named) > _ALLOWED_SHOWN:
        items.append(f"+{len(places.named) - _ALLOWED_SHOWN} more")
    return f" (allowed: {', '.join(items)})"


def _message(
    findings: list[_Finding], tool: str, mode: str, hint: str = "", places: Optional[_Places] = None,
) -> str:
    lead = "[act] warning --" if mode == "warn" else "[act] outside-root refused --"
    first = findings[0]
    shown = f"`{first.raw}`" if first.raw.replace("\\", "/") == first.shown else f"`{first.raw}` ({first.shown})"
    if first.typed and first.typed != first.raw:
        shown = f"`{first.typed}` (a brace expansion, expanded to {shown})"
    if first.lock:
        what = (
            f"{tool} writes {shown}: `.act-local/outside-allow/` is reserved for the act-adopt "
            "scripts (R-safe-outside-root)."
        )
        ways = (
            "The owner can set `outside-root` to `warn` or `off` in docs/ai/config.md § Checks, or "
            f"for one run with {_ENV_OVERRIDE}=warn"
        )
    else:
        action = "writes" if first.write else "reads"
        what = (
            f"{tool} {action} {shown}, outside the project and its allowed places{_allowed_places_text(places)} "
            "(R-safe-outside-root)."
        )
        ways = (
            "Ways out, only on the owner's word for this case (never add one yourself): an entry in "
            "`outside-root-allow` (docs/ai/config.md § Checks; `<path>` or `<path> (read)`; for a program "
            "folder outside the project and the home directory, such as a browser, the absolute path "
            "`D:/Program Files/Browser` or `/opt/browser`, which is read-only: for reading and starting a "
            "program, not for writing), the folder under `permissions.additionalDirectories`, or "
            f"{_ENV_OVERRIDE}=warn for one run"
        )
    more = ""
    if len(findings) > 1:
        more = f" {len(findings) - 1} more path(s) outside, the same way."
    return f"{lead} {what}{more}{hint} {ways}"


def _mnt_hint(found: list[_Finding]) -> str:
    """For a refused `/mnt/<x>/...` word of a shell command on Windows: the allowed form. There it is a path below
    `/mnt`; drive <X>: it is only inside wsl."""
    if sys.platform != "win32" or not any(_WSL_MOUNT_RE.match(item.raw) for item in found):
        return ""
    return (
        " `/mnt/<x>/...` is a Windows drive only inside WSL: write the path out as an argument of wsl "
        "(`wsl <command> /mnt/<x>/...`)."
    )


def _unchecked_message(reasons: list[str], tool: str, found: list[_Finding]) -> str:
    if not found:
        named = ""
    elif found[0].lock:
        named = f" It also writes where the `.act-local/outside-allow` folder could be created (`{found[0].raw}`)."
    else:
        named = f" It also reads or writes `{found[0].raw}`, outside the project and its allowed places."
    bug = " A scanner failure is a bug of the template: report it." if any("failed" in item for item in reasons) else ""
    return (
        f"[act] outside-root refused -- {tool} command not checked in full: {'; '.join(reasons)}, so what it "
        f"touches is unknown (R-safe-outside-root).{named} Split it into shorter commands.{bug} The owner can set "
        f"`outside-root` to `off` in docs/ai/config.md § Checks, or for one run with {_ENV_OVERRIDE}=off"
    )


def check_outside_root(payload: dict) -> int:
    """Check: a tool call that reads or writes outside the project and its allowed places (see this
    module's header). Runs for every caller; `warn` lets the call through and reports it on stdout."""
    root = _project_root()
    if root is None:
        return 0  # not inside a template-managed project: nothing to enforce against
    config = actlib.read_config(root)
    mode = _check_mode(config, "outside-root", default="warn")
    override = os.environ.get(_ENV_OVERRIDE, "").strip().lower()
    if override in ("block", "warn", "off"):
        mode = override
    if mode == "off":
        return 0
    tool = payload.get("tool_name")
    if not isinstance(tool, str):
        return 0
    cwd_raw = payload.get("cwd")
    cwd = cwd_raw if isinstance(cwd_raw, str) and cwd_raw else str(root)
    shell = _shell_command(payload)
    if shell is None and not isinstance(payload.get("tool_input"), dict):
        return 0
    places = _build_places(root, payload, config)
    judge = _Judge(root, places, bash=tool != "PowerShell")
    if shell is not None:
        _shell_findings(judge, shell[0], shell[1], cwd, parse_for(payload, shell[1]))
    else:
        _file_tool_findings(judge, payload, cwd)
    if shell is not None and judge.unchecked:
        # Fail closed, like a failing check module (dispatch.py): a command the scanners did not see in full
        # may hold what they would have refused. Whatever mode says, short of `off`.
        print(_unchecked_message(judge.unchecked, tool, judge.found), file=sys.stderr)
        return 2
    if not judge.found:
        return 0
    hint = _url_loop_hint(shell[1], judge.found) if shell is not None and tool != "PowerShell" else ""
    if shell is not None:
        hint += _mnt_hint(judge.found)
    message = _message(judge.found, tool, mode, hint, places)
    if mode == "warn":
        # the incident log counts a hit only when the call wrote (a read outside is a hint nobody needs to act on);
        # reported here, not left to the printed text, so that an override from the environment counts as well
        writes = [item for item in judge.found if item.write]
        shown = (writes or judge.found)[0]
        _note_hit("outside-root", ("reserved-folder" if shown.lock else "outside-write") if writes else "outside-read",
                  _target_class(shown.shown, root), acts=bool(writes))
        print(message)
        return 0
    print(message + ". A worker names the path in its result instead", file=sys.stderr)
    return 2
