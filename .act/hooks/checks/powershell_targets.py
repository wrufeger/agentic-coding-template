#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: PowerShell write-target scanner — the PowerShell counterpart of shell_targets.py, for
#          the same two callers (checks/write_guard.py check 1, checks/write_scope.py check 1c).
#          Claude Code on Windows offers a `PowerShell` tool next to `Bash` (tool_input.command,
#          seen in a live probe); both checks used to look at Bash only. This module
#          answers the same question shell_targets.py answers for Bash — which paths does a
#          command
#          write to — but for PowerShell syntax, and with a deliberately different return shape:
#
#          _powershell_write_targets(command, base_cwd, git_writes, broad=False, depth=0)
#              -> set[str] | None
#
#          Bash's _bash_write_targets returns (raw, base) pairs because a Bash command can leave
#          several *possible* current directories active at the same point (an `||` list, a `cd`
#          inside a subshell) — resolution is deferred to the caller. A PowerShell script runs one
#          statement after another, but a directory change may fail and the script goes on, so this
#          module tracks the small set of directories the shell may be in itself (Set-Location/cd/
#          Push-Location/pushd/chdir, Pop-Location/popd; see _follow_cd and _TrackedDirs) and resolves
#          every target it can, against each of them, to an
#          absolute, forward-slash path before returning it; a target it cannot resolve (still
#          carries a variable/sub-expression, or its base directory turned unknown after an
#          unresolvable Set-Location) is returned as its own literal text instead — a caller can
#          tell the two apart with shell_targets._is_absolute_target/_is_dynamic_target exactly the
#          way it already does for a Bash target whose base came back None. Returns None instead of
#          a (possibly empty) set when the command as a whole is not safely evaluable this way
#          (Invoke-Expression/iex, an unterminated quote or here-string) — checks/write_guard.py
#          (check 1, "when in doubt, deny") then denies if _PROTECTED_PATH_RE matches anywhere in
#          the raw command text; checks/write_scope.py (check 1c) falls back to
#          _ps_raw_redirect_targets, the same operator-based fallback Bash's own scanner uses.
#
#          `broad` (2026-09-23 review, BLOCK) is check 1's own extra, deliberately over-inclusive
#          pass (see _broad_guard_candidates): every positional and every flag value — recognized
#          or not — of a call to a recognized write cmdlet, every word of a `$var = ...`
#          assignment's right-hand side, and every word of a statement using the call operator `&`
#          or a script block `{ ... }`, added as raw (unresolved) text candidates alongside the
#          precise ones. check 1c passes broad=False (the default) and stays exact — a worker's
#          write scope is enforced against the one real target, not against everything a command
#          merely mentions. `depth` caps pwsh/powershell -c/-Command recursion (see
#          _PS_INTERP_NAMES) the same way shell_targets._MAX_SCAN_DEPTH caps Bash's own recursion.
#
#          `reads_free` (only with `broad`, off by default) takes a call of a program that only reads files
#          (_PS_READ_PROGRAMS) with plain arguments out of the `broad` candidates of the two over-inclusive
#          readings: behind `$var =` and inside `{ ... }` / after `&` (see _read_call_words). Asked by
#          checks/git_metadata_guard.py alone; check 1 (checks/write_guard.py) keeps the full reading. It is
#          off for a command that defines or replaces a command or an alias (_ps_reads_free_off), where a
#          program name may mean something else. A redirection target and every other statement of the
#          command, a write cmdlet among them, are read as before. The scan itself runs once whatever `reads_free`
#          says: it returns the full reading (`reads_free` False) as a _PsTargets, which also names the candidates
#          that come only from such a read call (`read_only`); `reads_free` takes those out afterwards, and a caller
#          that asks both readings of one command (checks/command_parse.py) computes it once.
#
# Recognized as a write (see _ALIASES/_CD_ALIASES/_FLAG_ONLY_KEYS and _flush_ps_statement for the
# exact mapping):
#   - redirections `>`, `>>`, `*>`, `2>` (also `*>>`/`2>>`/`3>`.../a glued fd digit, harmless
#     extras) — but not a target that is itself just a stream duplication/null device, see
#     _ps_is_ignorable (`2>&1`, `2>$null`, `*> $null`, `> NUL`, `> nul:`);
#   - Set-Content/sc, Add-Content/ac, Clear-Content/clc, Set-Item/si, Rename-Item/ren/rni,
#     Export-Csv, Export-Clixml (-Path/-LiteralPath or 1st positional);
#   - Out-File, Tee-Object and its alias `tee` (-FilePath/-Path/-LiteralPath or 1st positional; the value
#     of `-Variable` is no file);
#   - New-Item/ni/mkdir/md (-Path and/or -Name, joined; 1st positional is -Path);
#   - Copy-Item/cp/copy/cpi, Move-Item/mv/move/mi (-Destination, or the 2nd positional — the 1st is
#     the source, never itself a target, unless -Path named the source explicitly, in which case
#     the sole remaining positional is the destination). Move-Item also counts its source (-Path/
#     -LiteralPath, else the first positional; every positional when -Destination is named): the move
#     removes it, as Bash `mv` counts its sources;
#   - Remove-Item/rm/del/ri/rd/rmdir/erase (every -Path/-LiteralPath value plus every positional);
#   - Expand-Archive (-DestinationPath); Invoke-WebRequest/iwr (-OutFile);
#   - [System.IO.File]/[IO.File]/[global::System.IO.File] and [IO.Directory] calls of the shared method set
#     (_ps_io_write_name: WriteAll*/AppendAll* also as *Async, CreateText/AppendText/OpenWrite/Create/Delete/
#     CreateDirectory/CreateSubdirectory/Encrypt/Decrypt/Set*, not SetCurrentDirectory; the list reader of
#     list_feeds.py uses the same set), also written `.Invoke(` (1st argument); `Open` unless it opens an
#     existing file for reading (_ps_open_is_read_only, decided on the argument text with its quotes kept: mode
#     `Open` and access `Read`, each one quoted word or the enum member, an optional share one quoted word or a
#     FileShare member; a quoted string with a comma in it is a write); `Replace` (each of its
#     first three arguments that is not `$null`); File::Copy/Move and Directory::Move (2nd argument); and
#     [...IO.StreamWriter]::new(...) (1st argument) — matched against the statement's words
#     rejoined with a single space each, so whitespace right after the opening "(" does not split
#     the match across two words;
#   - `git mv|rm|checkout|restore` (git_writes chooses which, same split as shell_targets.py: check
#     1 only mv/rm, check 1c also checkout/restore), via shell_targets._git_targets, reused as-is;
#   - `bash -c "..."` / `sh -c "..."`, scanned with shell_targets._bash_write_targets (the Bash
#     scanner); `cmd`/`cmd.exe /c "..."`, scanned the same way (an approximation — cmd.exe's own
#     redirect syntax is close enough to Bash's for `>`/`>>`/`2>`, not identical);
#   - `pwsh`/`powershell`(.exe) `-c`/`-Command "..."`, scanned recursively with *this* module
#     (still PowerShell syntax), up to _PS_MAX_SCAN_DEPTH deep;
#   - `wsl`/`wsl.exe [options] [--] <command line>`, scanned with shell_targets._wsl_targets: the line
#     runs inside WSL, where `/mnt/<x>/...` is drive <X>: (nowhere else in the command);
#   - Set-Location/cd/sl/chdir/Push-Location/pushd update the tracked current directories for what follows
#     (_follow_cd): a move to a literal directory that exists moves each tracked directory; a move to one
#     that does not exist (yet — an earlier statement may create it) or to a dynamic target keeps the old
#     directory next to the new one (or next to "unknown"), since a failed move only reports an error and
#     the script goes on; Pop-Location/popd and `Set-Location -`/`+` make every directory seen so far
#     possible again. A directory at or below a target collected earlier in the same command (removed,
#     moved, copied over) counts as missing too: the move may fail. A directory made earlier in the command by
#     a literal `New-Item -ItemType Directory`/`mkdir`/`md` that certainly runs (first in the command or behind
#     `;`/a line break, outside any script block or condition) counts as existing (_ps_directory_creation,
#     _TrackedDirs.note_created) and is no written place; a removal or move after it still wins. The set stays small
#     (_MAX_TRACKED_DIRECTORIES): past the cap the followed directory, "unknown", the directories confirmed
#     to exist and the shortest paths are kept, and from then on every relative target also comes back as
#     the one target no check may place (_unplaced_target, refused by every check that reads this module).
#     Next to the set, the one directory this module followed before it tracked a set (cd/sl/Set-Location/
#     Push-Location, moved whether the target exists or not) is still followed and is never dropped, so no
#     target found that way is lost (_TrackedDirs). A nested PowerShell scan (`pwsh -c`, a script piped in)
#     runs once, from the tracked set; the work of one command, nested scans included, is bounded
#     (_RESOLUTION_BUDGET) — past the bound the whole command is that one unplaceable target.
#   - native programs of the Bash table (`touch`, `sed -i`, `tar -x`, `find -delete`, `chmod`, `curl.exe -o`,
#     `git clone` ...), read by their arguments with shell_targets._simple_command_targets; a name that is also
#     a cmdlet alias keeps its cmdlet reading, and `curl`/`wget` without `.exe` (Invoke-WebRequest aliases in
#     Windows PowerShell 5.1) add the file of `-OutFile` as well;
#   - inline interpreter code (`python -c`, a literal piped into `python -`): its write calls are read once and
#     resolved against every directory the call may run in; a crash of that reader comes back as one dynamic
#     target holding the command text, never as an empty answer.
#   - with `broad=True` only (see _broad_guard_candidates; asked by check 1, checks/write_guard.py, and by
#     checks/git_metadata_guard.py, which both get this one reading): additionally, every word of a
#     Start-Process/Invoke-Command (and `saps`, `start`, `icm`)/python(3)/py invocation (their own write
#     behaviour is opaque — this is a literal-text net, not a resolved target), every piece of the program text
#     behind a code flag of perl/ruby that reads as a path (_inline_code_paths; the text is judged for what it
#     names, not read as code), every word after `& $sb`/`& { ... }` appearing anywhere in a statement,
#     and every word to the right of `$var =`.
#   - `${C:\dir\file} = value` (one-letter drive in a braced variable name; also `+=`, a glued `=`) is a write to that
#     file (_braced_drive_assignment_target); a drive made by New-PSDrive is not seen.
#   - a variable assignment in front of a command is read in every form PowerShell writes it (_ps_assignment_head): the
#     operators `=`, `+=`, `-=`, `*=`, `/=`, `%=`, `??=`, glued to the target or to the command (`$r=git`), a typed
#     target, a braced name (`${x}`), a property (`$x.y`, `$x.$y`), an index, a list of targets (`$a, $b =`; up to 63
#     targets written with a blank after each comma, measured). The readers of a git call (_ps_calls and what
#     follows them) and the program-call reading of `$x = git ...` (_strip_program_assignment) use that one reader.
#     In front of the subcommand of a read-only `git` call behind an assignment only `-C <folder>` and the global options
#     without a value may stand (_assigned_read_words); any other option keeps every word a candidate.
#   - the readers that follow the folder of the calls (`Parse.commands()` and secret_scan, deps_scan: _PsLocation) get the
#     calls with the places they stand in (_ScopedWords, _ps_calls): the text of `cmd /c`, `bash -c` and `pwsh
#     -Command` runs as a child process, so a location change there is not passed on to the calls behind that place.
#     A script block keeps no place of its own: a location change in its body moves the folder of the calls behind it
#     also when the block is only assigned and never run (a known limit). Set-Location and Push-Location skip the
#     parameters that take a value (_ps_without_value_parameters: written in full, as an alias or as the one prefix
#     that fits it), read an ambiguous abbreviation as a location that is not known, and read a drive that is no single
#     letter (`HKLM:`, `1:`) as a folder that is not known. The write-target scan above (_follow_cd) does not use any
#     of this.
#   - an alias a statement defines (`Set-Alias`/`sal`/`New-Alias`/`nal`) counts for the statements after it, in this
#     scan only: not in a nested scan, not before the definition. One rule for every name: a statement whose command
#     word has been given an alias is read as written and once with each value the name has had so far (_apply_ps_aliases:
#     no value is replaced, an alias of an alias is followed for each of them), because the text does not show whether
#     a definition takes effect (`-WhatIf`, a read-only or existing name, a definer another alias took over). Every
#     consumer takes every reading: the write targets, a script piped into a shell, the inline interpreter code, the
#     alias definitions, the directory moves (the tracked directories are the union of what the readings lead to)
#     and the literal output that goes down a pipe. So a statement is never read for less than the committed reader
#     read it for, and an alias that shadows a writer stays blocked. Each reading charges the budget.
#   - the written-out form of a command (_ps_written_out: a read-only assignment as the call alone, `& $v ...`
#     with `$v` set once to a literal as that call) is another text, not a reading of this scanner: check 1 alone
#     asks for it, for every PowerShell command whose targets this scanner found (not for one it could not read),
#     and reads that text like any other command; the answer can only change the targets to those of that text.
#
# Statement separators: `;`, `|`, a bare newline, `&&`/`||` (PS 7) — see _ps_tokens.
# Quoting: '...' verbatim except '' -> a literal '; "..." with a backtick as the escape character
# and "" -> a literal " (both PowerShell rules); a backtick followed by a newline is a line
# continuation (dropped, not a separator); a "#" at the start of a word starts a comment to the end of the
# line (a "#" inside a word, `a#b`, is part of it), `<# ... #>` at the start of a word is a block comment (never
# closed: the command is not evaluable, None); a carriage return alone is a line break like a line feed; the
# typographic quotes (_PS_SINGLE_QUOTES, _PS_DOUBLE_QUOTES) open and close a string like ' and "; @'...'@ / @"..."@
# here-strings become a single opaque word each — their content is never scanned as commands or
# redirections and never enters a `broad` candidate either (see _is_here_string_word), which is
# also why `> .act/x` written *inside* a here-string body is not read as a redirection or a write.
#
# Known limits (a target missed here is simply not checked — see the two _ALIASES gaps noted
# above for Copy-Item/Move-Item in mixed positional/named form, beyond the one `-Path`-as-source
# shape this module does understand):
#   - a .NET call written `[IO.File]::Copy.Invoke(`/`Move.Invoke(` (only the other methods are read with `.Invoke(`),
#     and `CreateSymbolicLink`, `CreateAsSymbolicLink`, `OpenHandle` (they make or open a link or a handle, not read);
#   - Invoke-Expression/iex anywhere in the command makes the whole command bail to None — what it
#     runs is opaque to a syntactic scan, but check 1 still denies if the raw command text mentions
#     .act/ anywhere (see this module's docstring and checks/write_guard.py);
#   - a target built from a variable ($var, $env:X) or a sub-expression ($(...)) is never resolved
#     — kept as its own literal text, denied only if that text itself names .act/ (check 1) or is
#     out of scope by definition (check 1c, same as an unresolved Bash target); a Join-Path/other
#     expression call is not evaluated either, only caught (check 1 only) via `broad`'s literal-text
#     net over the call's own positionals/flag values, or its assignment's right-hand side;
#   - a comma-separated array argument (`-Path a,b`) is read as one glued word, not two targets;
#   - an abbreviated/partial parameter name (`-Fi` for `-FilePath`) is not matched to its flag —
#     it is dropped as an unrecognized switch, which usually still leaves its value as a stray
#     positional (recovered by the cmdlet's own positional fallback) rather than lost outright;
#   - only the literal fd number "2" is gated like Bash's fd-glue special case (`file2>x` stays one
#     word) for the length-3/gated length-2 operators; another digit glued the same way (`file3>x`)
#     is read as a generic `>` at that position — `3>` on its own (nothing accumulated yet) is still
#     recognized as a redirection, just via the ungated ">" match, same end result.

from __future__ import annotations

import functools
import itertools
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from . import inline_code as _inline_code
from .common import MAX_NESTING, _is_unplaced_target, _unplaced_reason, _unplaced_target  # noqa: F401 - re-exported
from . import shell_targets as _shell_targets  # the module itself, for the rsync flag it holds while scanning
from .command_words import (  # command_words imports no PowerShell reader
    _command_word_lists, _strip_command_prefix, _wsl_git_invocations,
)
from .shell_targets import (
    _GIT_WRITES_WORKER_SCOPE,
    _bash_write_targets,
    _creation_keys,
    _place_at_or_below,
    _expand_directory_wildcard,
    _git_targets,
    _attribute_targets,
    _is_absolute_target,
    _ALL_OPERAND_WRITERS,
    _LAST_OPERAND_WRITERS,
    _is_dynamic_target,
    _is_remote_unc,
    _perl_inplace_targets,
    _ps_reads_stdin,
    _reads_script_from_stdin,
    _resolve_path,
    _robocopy_targets,
    _simple_command_targets,
    _to_native_path,
    _wsl_targets,
)

__all__ = [
    "_PS_OPERATORS_LEN3", "_PS_OPERATORS_LEN2", "_PS_OPERATORS_LEN2_GATED", "_PS_OPERATORS_LEN1",
    "_PS_REDIRECT_OPS", "_PS_VALUE_FLAGS", "_ALIASES", "_CD_ALIASES",
    "_FLAG_ONLY_KEYS", "_PS_INTERP_NAMES", "_CMD_NAMES", "_GUARD_OPAQUE_ALL_ARGS",
    "_GUARD_OPAQUE_DASH_C", "_BROAD_EXCLUDE_VALUE_FLAGS", "_BROAD_SKIP_KINDS", "_IEX_WORDS",
    "_IO_FILE_WRITE_RE", "_IO_FILE_COPY_MOVE_RE", "_ps_io_write_name", "_ps_open_is_read_only",
    "_ps_split_arguments", "_ps_unquote",
    "_IO_STREAMWRITER_RE", "_PS_IGNORABLE_RE", "_PS_RAW_REDIRECT_RE", "_PS_MAX_SCAN_DEPTH", "_Token",
    "_match_ps_operator", "_consume_here_string", "_ps_tokens", "_uses_invoke_expression",
    "_ps_command_name", "_ps_split_args", "_target_from_flags", "_ps_dir", "_ps_location_target", "_PsLocation",
    "_target_destination",
    "_target_new_item", "_targets_remove", "_cmdlet_targets", "_extract_dash_c",
    "_extract_ps_command_flag", "_ps_word_lists", "_extract_cmd_c", "_ps_is_ignorable", "_is_here_string_word",
    "_ps_calls", "_ps_git_invocations", "_ScopedWords", "_copy_words",
    "_broad_guard_candidates", "_resolve_ps_target", "_resolve_ps_targets", "_resolve_cd_target",
    "_join_directory", "_directory_exists", "_place_key", "_TrackedDirs", "_follow_cd", "_flush_ps_statement",
    "_scan_ps_tokens", "_ps_raw_redirect_targets", "_powershell_write_targets",
    "_PsInlineTarget", "_powershell_inline_code_targets", "_MAX_TRACKED_DIRECTORIES", "_RESOLUTION_BUDGET",
    "_unplaced_target", "_is_unplaced_target", "_unplaced_reason", "_ScanLimit", "_ScanBudget", "_InlineSink",
    "_collect_ps_inline", "_inline_sink_targets", "_scan_ps_inline", "_ps_written_out",
]

_Token = tuple[str, bool]  # (text, is_operator) — same shape as shell_targets._Token

# Redirect-style operators, grouped by how they are matched (see _match_ps_operator): the length-3
# and length-2-gated ones only count as an operator right at the start of a fresh word (`word`
# empty) — otherwise "file2>x"/"abc*>x" would lose their leading digit/"*" into the operator, the
# same fd-glue problem shell_targets.py solves differently (post-hoc, via a token stream) because
# this scanner works character by character instead.
_PS_OPERATORS_LEN3 = ("*>>", "2>>")          # gated
_PS_OPERATORS_LEN2 = (">>", "&&", "||")      # ungated
_PS_OPERATORS_LEN2_GATED = ("*>", "2>")      # gated
_PS_OPERATORS_LEN1 = (">", "|", ";")         # ungated
_PS_REDIRECT_OPS = frozenset({">", ">>", "*>", "*>>", "2>", "2>>"})
# The quote characters PowerShell reads as a single or a double quote: the ASCII one and the typographic ones
# (U+2018 to U+201B and U+201C to U+201E). A string opens and closes with any of its class; inside a string of one
# class the other class is plain text.
_PS_SINGLE_QUOTES = "'‘’‚‛"
_PS_DOUBLE_QUOTES = '"“”„'
_PS_LINE_END_RE = re.compile(r"[\r\n]")  # a line comment ends at the first of these

# Flags whose next word (space or ":" form) is a value, never a switch — see _ps_split_args.
# 2026-09-23 review (BLOCK): a flag missing here shifts every later positional by one, which can
# both miss a real target and (for check 1c) misjudge an unrelated word as the target instead —
# widened past what this module's own extraction functions read, to whatever a write cmdlet in
# _ALIASES/_FLAG_ONLY_KEYS plausibly takes, so the shift itself cannot happen.
_PS_VALUE_FLAGS = frozenset({
    "path", "literalpath", "destination", "filepath", "name", "newname", "value", "itemtype",
    "encoding", "delimiter", "width", "filter", "include", "exclude", "stream", "credential",
    "destinationpath", "outfile", "argumentlist", "scriptblock", "type", "variable",
})

# lower-cased cmdlet/alias name -> extraction kind, dispatched in _cmdlet_targets.
_ALIASES = {
    "set-content": "path_target", "sc": "path_target",
    "add-content": "path_target", "ac": "path_target",
    "clear-content": "path_target", "clc": "path_target",
    "set-item": "path_target", "si": "path_target",
    "rename-item": "path_target", "ren": "path_target", "rni": "path_target",
    "export-csv": "path_target", "export-clixml": "path_target",
    "out-file": "outfile",
    "tee-object": "outfile", "tee": "outfile",
    "new-item": "newitem", "ni": "newitem", "mkdir": "newitem", "md": "newitem",
    "copy-item": "destination2nd", "cp": "destination2nd", "copy": "destination2nd", "cpi": "destination2nd",
    "move-item": "move", "mv": "move", "move": "move", "mi": "move",
    "robocopy": "robocopy", "perl": "perl_inplace", "ruby": "perl_inplace",
    "chmod": "attribute", "chown": "attribute", "chgrp": "attribute",
    "remove-item": "all_operands", "rm": "all_operands", "del": "all_operands", "ri": "all_operands",
    "rd": "all_operands", "rmdir": "all_operands", "erase": "all_operands",
    "expand-archive": "flag_only",
    "invoke-webrequest": "flag_only", "iwr": "flag_only",
}
# `pushd` and `chdir` are PowerShell aliases of Push-Location and Set-Location. The scan tracks the directories the
# shell may be in (_follow_cd, _TrackedDirs): a move to a literal directory that exists moves them; a move to a
# missing or dynamic one keeps the old directory next to the new one, since the move may fail (a missing directory
# is a non-terminating error and the script goes on); Pop-Location/`popd`/`Set-Location -`/`+` add every
# directory seen so far back.
# Native programs (Git for Windows ships them, `curl.exe` and `tar.exe` come with Windows) that write files and
# that the Bash scanner reads by their arguments: the same table serves here, so `touch f`, `sed -i s/a/b/ f`,
# `curl.exe -o f url`, `tar -xf a.tar -C d` give the same targets under PowerShell as under Bash. A name that is
# also a cmdlet alias (`cp`, `mv`, `rm`, `mkdir`, `rmdir`) keeps its cmdlet reading (_ALIASES).
_NATIVE_WRITERS = (
    (_ALL_OPERAND_WRITERS | _LAST_OPERAND_WRITERS | frozenset({"sed", "dd", "tar", "unzip", "find", "curl", "wget"}))
    - frozenset(_ALIASES)
)
_CD_ALIASES = frozenset({"cd", "chdir", "set-location", "sl", "push-location", "pushd"})
# The names this module followed as one current directory before it tracked a set (`pushd` and `chdir` were not
# among them, and a move counted whether the target existed or not). That one directory is still followed the same
# way next to the set (_TrackedDirs.followed), so nothing found before is lost.
_CD_ALIASES_FOLLOWED = frozenset({"cd", "set-location", "sl", "push-location"})
# Windows PowerShell 5.1 aliases of Invoke-WebRequest (`curl.exe` and `wget.exe` are the programs).
_WEB_ALIASES = frozenset({"curl", "wget"})
_POP_ALIASES = frozenset({"pop-location", "popd"})
_PUSH_ALIASES = frozenset({"push-location", "pushd"})
# The most directories tracked at once (_follow_cd). Every target of a statement is resolved against each of
# them, so the cap bounds the cost of a long chain of directory changes; past it the followed directory,
# "unknown" (None), the directories confirmed to exist and the shortest paths stay, the rest is dropped — and
# from then on every relative target also comes back as the one target no check may place (_unplaced_target),
# since the directory it is relative to may be a dropped one (_TrackedDirs.capped).
_MAX_TRACKED_DIRECTORIES = 24
# How much work one scan of a command may do — statements, resolutions of a target against a directory,
# directory changes followed, nested scans — counted by _ScanBudget in units and shared with every nested scan:
# a step that only looks something up costs one unit, a file-system round trip (_TrackedDirs.resolve,
# _TrackedDirs.followed_after) _RESOLUTION_COST. Past the budget the command comes back as the one target no
# check may place, the way a scanner crash is refused: a command no one writes by hand is refused rather than
# checked only in part.
_RESOLUTION_BUDGET = 100_000
_RESOLUTION_COST = 5
_TOO_DEEP = f"command text nested deeper than {MAX_NESTING} levels"
_LOST_DIRECTORY = "a directory the shell may be in was dropped past the cap of tracked directories"
_BUDGET_USED_UP = "the command is larger than the scan follows (its resolution budget is used up)"
_IEX_WORDS = frozenset({"invoke-expression", "iex"})

# (path literal, the directory it resolves against or None when unknown, interpreter language)
_PsInlineTarget = tuple[str, Optional[str], str]


class _ScanLimit(RuntimeError):
    """One scan used up its budget (_RESOLUTION_BUDGET): _powershell_write_targets turns it into the target
    no check may place (_unplaced_target); a nested scan lets it through to the top-level one."""


@dataclass
class _ScanBudget:
    """The work one scan of a command may still do (_RESOLUTION_BUDGET), shared by every state the scan
    goes through, nested scans included."""

    left: int = _RESOLUTION_BUDGET

    def charge(self, cost: int = 1) -> None:
        self.left -= cost
        if self.left < 0:
            raise _ScanLimit(_BUDGET_USED_UP)


@dataclass
class _InlineSink:
    """Where the walk of the statements puts the path literals of inline interpreter code (_collect_ps_inline).
    `swallow` says what a failure of the reader does: noted in `failed` and the walk goes on (the targets scan,
    which then reports one dynamic target for the command), or it propagates (the worker write scope's own
    reading, which reports it)."""

    swallow: bool = False
    failed: bool = False
    found: list[_PsInlineTarget] = field(default_factory=list)

# kind == "flag_only": the target is exactly this flag's value, no positional fallback at all (an
# Expand-Archive/Invoke-WebRequest call with none named simply writes nowhere this module can name).
_FLAG_ONLY_KEYS = {
    "expand-archive": ("destinationpath",),
    "invoke-webrequest": ("outfile",),
    "iwr": ("outfile",),
}

# check 1 only (`broad`): a call to one of these is opaque — its own write behaviour cannot be
# read from its arguments — so every argument word is added as a raw literal-text candidate
# instead of a resolved target (2026-09-23 review: Start-Process/Invoke-Command each carry a
# string/script-block argument that is itself effectively a second command line). The aliases `saps`, `start` and
# `icm` act like their cmdlets. The program text behind a code flag of Perl and Ruby (`-e`, _inline_code_values)
# gives the pieces that read as a path (_inline_code_paths); their file operands have their own reading
# (_perl_inplace_targets).
_GUARD_OPAQUE_ALL_ARGS = frozenset({"start-process", "saps", "start", "invoke-command", "icm"})
# check 1 only (`broad`): narrower than the above — only the value of an actual `-c` flag is
# opaque-scanned, not every argument, so `python some_script.py` (the script's own writes are
# invisible here regardless, same as any external program — see the module docstring's known
# limits) does not get every one of its arguments treated as a literal .act/ candidate merely for
# being python's own arguments.
_GUARD_OPAQUE_DASH_C = frozenset({"python", "python3", "py"})
# check 1 only (`broad`): a flag value that names something other than a write target and must
# not become a candidate merely by co-occurring with a recognized write cmdlet — Rename-Item's
# -NewName is a bare leaf name, not the item being changed (that is -Path/the positional, already
# a candidate); a -NewName value that happened to read ".act" would otherwise falsely deny.
_BROAD_EXCLUDE_VALUE_FLAGS = {"rename-item": {"newname"}, "ren": {"newname"}, "rni": {"newname"}}
# check 1 only (`broad`): kinds whose *precise* extraction already picks the one real target out
# of two "positional-shaped" candidates (Copy-Item/Move-Item: source then destination) — widening
# to "every positional" here would turn the source (being read, not written) into a false positive.
_BROAD_SKIP_KINDS = frozenset({"destination2nd", "robocopy", "perl_inplace"})

# The .NET calls of `[IO.File]` and `[IO.Directory]` that change, create or remove a file or folder, by lower-case name:
# one definition for the literal reader here and the list reader of list_feeds.py. Besides these names, every
# WriteAll*/AppendAll* (also *Async) and every Set* but SetCurrentDirectory counts (_ps_io_write_name).
_PS_IO_STATIC_WRITES = frozenset({
    "create", "createtext", "appendtext", "openwrite", "open", "delete", "copy", "move", "replace", "encrypt",
    "decrypt", "createdirectory", "createsubdirectory",
})
_PS_IO_GENERIC_PREFIXES = ("writeall", "appendall", "set")


def _ps_io_write_name(name: str) -> bool:
    """True when the .NET method `name` of `[IO.File]`/`[IO.Directory]` writes (_PS_IO_STATIC_WRITES, the generic
    WriteAll*/AppendAll*/Set* families, `SetCurrentDirectory` aside)."""
    low = name.lower()
    return low in _PS_IO_STATIC_WRITES or (low.startswith(_PS_IO_GENERIC_PREFIXES) and low != "setcurrentdirectory")


# The names whose 1st argument is the one target; Open, Replace, Copy and Move have their own reading below.
_IO_FIRST_ARGUMENT_NAMES = "|".join(sorted(_PS_IO_STATIC_WRITES - {"open", "replace", "copy", "move"}))
_IO_CLASS = r"\[(?:global::)?(?:System\.)?IO\.(?:File|Directory)\]::"
_IO_FILE_WRITE_RE = re.compile(
    _IO_CLASS + rf"(?:{_IO_FIRST_ARGUMENT_NAMES}|(?:writeall|appendall)\w*|set(?!currentdirectory)\w*)"
    r"(?:\.Invoke)?\(\s*([^,)]+)",
    re.IGNORECASE,
)
def _ps_split_arguments(text: str) -> list[str]:
    """The arguments of a call written as `text` (what stands between its parentheses, quotes kept): cut at the
    commas outside quotes, parentheses, brackets and braces, each one stripped. A quoted string ends at its own
    quote (`''` or `""` inside it is a quote character, a backtick escapes in `"..."`); a backtick outside quotes
    escapes the next character."""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        index += 1
        current.append(char)
        if char == "`" and quote != "'" and index < len(text):
            current.append(text[index])
            index += 1
        elif quote:
            if char == quote:
                if index < len(text) and text[index] == quote:
                    current.append(char)
                    index += 1
                else:
                    quote = ""
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            current.pop()
            parts.append("".join(current).strip())
            current = []
    parts.append("".join(current).strip())
    return parts


def _ps_unquote(text: str) -> str:
    """`text` without the quotes around it when it is one quoted string (`'a'`, `"a"`); else as it is."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1].replace(text[0] * 2, text[0])
    return text


# The one reading of `Open` that is no write: mode `Open` and access `Read`, each one quoted word or the enum member;
# a share argument, when given, is one quoted word or an enum member of FileShare. Everything else is a write.
_PS_QUOTED_WORD_RE = re.compile(r"'(\w+)'|\"(\w+)\"")
_PS_OPEN_MODE_RE = re.compile(r"\[(?:global::)?(?:system\.)?io\.filemode\]::open", re.IGNORECASE)
_PS_OPEN_ACCESS_RE = re.compile(r"\[(?:global::)?(?:system\.)?io\.fileaccess\]::read", re.IGNORECASE)
_PS_OPEN_SHARE_RE = re.compile(r"\[(?:global::)?(?:system\.)?io\.fileshare\]::\w+", re.IGNORECASE)


def _ps_quoted_word(part: str) -> Optional[str]:
    """The lower-case word of `part` when it is exactly one quoted word (`'Open'`, `"Open"`: letters, digits and
    underscore, no comma, no space); None otherwise."""
    match = _PS_QUOTED_WORD_RE.fullmatch(part)
    return (match.group(1) or match.group(2)).lower() if match else None


def _ps_open_is_read_only(arguments: str, has_path: bool) -> bool:
    """True when the arguments of an `Open` call - their text with the quotes kept - are literally mode `Open` and
    access `Read` and nothing else but an optional share argument: `File.Open(path, mode, access[, share])` with
    `has_path` (the path is the first argument and not looked at), `FileInfo.Open(mode, access[, share])` without.
    The text is cut at the top-level commas (_ps_split_arguments); mode and access must each be exactly one quoted
    word (`'Open'`, `"Read"`) or the enum member (`[IO.FileMode]::Open`, `[System.IO.FileAccess]::Read`), the share
    exactly one quoted word or an enum member `[IO.FileShare]::<Name>`. A quoted string that holds a comma
    (`'Open,Read'`), a bare word, a variable, a FileStreamOptions object, another count of arguments: a write."""
    parts = _ps_split_arguments(arguments)
    if has_path:
        parts = parts[1:]
    if not 2 <= len(parts) <= 3:
        return False
    mode, access = parts[0], parts[1]
    if not (_ps_quoted_word(mode) == "open" or _PS_OPEN_MODE_RE.fullmatch(mode)):
        return False
    if not (_ps_quoted_word(access) == "read" or _PS_OPEN_ACCESS_RE.fullmatch(access)):
        return False
    return len(parts) == 2 or _ps_quoted_word(parts[2]) is not None or bool(_PS_OPEN_SHARE_RE.fullmatch(parts[2]))


def _ps_call_arguments(text: str, start: int) -> str:
    """The text of the arguments of the call whose opening parenthesis ends just before `text[start]`: up to the
    parenthesis that closes it (one inside a quoted string does not count), the rest of `text` when none does."""
    depth = 1
    quote = ""
    index = start
    while index < len(text):
        char = text[index]
        if char == "`" and quote != "'":
            index += 2
            continue
        if quote:
            quote = "" if char == quote else quote  # a doubled quote closes and reopens: same state
        elif char in "'\"":
            quote = char
        else:
            depth += (char == "(") - (char == ")")
            if depth == 0:
                return text[start:index]
        index += 1
    return text[start:]


def _ps_io_call_targets(joined: str) -> list[str]:
    """The targets of the `[IO.File]::Open(...)` calls that are not a read of an existing file (the path, unquoted)
    and of the `[IO.File]::Replace(...)` calls (each of the first three arguments that is not `$null`, unquoted)
    in `joined`, the words of a statement with their quotes kept (`_RawWord.raw`)."""
    found: list[str] = []
    for match in _IO_OPEN_CALL_RE.finditer(joined):
        arguments = _ps_call_arguments(joined, match.end())
        if not _ps_open_is_read_only(arguments, True):
            found.append(_ps_unquote(_ps_split_arguments(arguments)[0]))
    for match in _IO_REPLACE_CALL_RE.finditer(joined):
        found += [part for part in map(_ps_unquote, _ps_split_arguments(_ps_call_arguments(joined, match.end()))[:3])
                  if part and part.lower() != "$null"]
    return found


# File.Open(path, mode, access[, share]) and File.Replace(source, destination, backup[, ignoreErrors]).
_IO_OPEN_CALL_RE = re.compile(_IO_CLASS + r"Open(?:\.Invoke)?\(", re.IGNORECASE)
_IO_REPLACE_CALL_RE = re.compile(_IO_CLASS + r"Replace(?:\.Invoke)?\(", re.IGNORECASE)
# File.Copy(sourceFileName, destFileName)/File.Move(...) and Directory.Move: the *2nd* argument is the target, unlike
# every other File method above (1st argument) — a separate pattern, not a shared capture group.
# File.Move and Directory.Move also take the 1st argument away (the source), like Move-Item.
_IO_MOVE_SOURCE_RE = re.compile(
    r"\[(?:global::)?(?:System\.)?IO\.(?:File|Directory)\]::Move\(\s*([^,)]+)",
    re.IGNORECASE,
)
_IO_FILE_COPY_MOVE_RE = re.compile(
    r"\[(?:global::)?(?:System\.)?IO\.(?:File\]::(?:Copy|Move)|Directory\]::Move)\(\s*[^,]+,\s*([^,)]+)",
    re.IGNORECASE,
)
_IO_STREAMWRITER_RE = re.compile(
    r"\[(?:global::)?(?:System\.)?IO\.StreamWriter\]::new\(\s*([^,)]+)",
    re.IGNORECASE,
)

# A redirect target that names a stream duplication or the null device, never a file — the
# PowerShell analogue of shell_targets._IGNORABLE_TARGETS (`2>&1`, `2>$null`, `> NUL`, `> nul:`).
# "&1"/"&2"/... reaches here as its own word: "2>&1" tokenizes to the operator "2>" (see
# _match_ps_operator) followed by the plain word "&1" ("&" alone is not itself an operator in this
# module's operator set, see _PS_OPERATORS_LEN2/_PS_OPERATORS_LEN1, so it is read as an ordinary
# character and stays glued to the following digit).
_PS_IGNORABLE_RE = re.compile(r"^(?:\$null|nul:?|&\d+)$", re.IGNORECASE)

# check 1 only (`broad`): a here-string word (see _is_here_string_word) is exactly the delimiters
# plus its raw, never-executed body — added as its own word only so ordinary scanning can skip
# past it as one unit; broad candidates must never repeat that body's contents as if they were
# real command text (that is the whole point of a here-string, see the module docstring's FP case).
_HERE_STRING_PREFIXES = ("@'", '@"')

# pwsh/powershell(.exe) -c/-Command "..." recurse into *this* scanner (still PowerShell syntax);
# cmd/cmd.exe /c "..." recurse into shell_targets' Bash scanner as a close-enough approximation.
_PS_INTERP_NAMES = frozenset({"pwsh", "powershell"})
_CMD_NAMES = frozenset({"cmd"})
_PS_MAX_SCAN_DEPTH = MAX_NESTING

# Last-resort raw-text scan (see _ps_raw_redirect_targets), the PowerShell twin of
# shell_targets._RAW_REDIRECT_RE: every word right after a redirect-style operator anywhere in the
# raw text, fd/`*` gating not attempted (raw text has no word boundaries to check against).
_PS_RAW_REDIRECT_RE = re.compile(r"(?:2>>|2>|\*>>|\*>|>>|>)\s*([^\s;|&]+)")


def _match_ps_operator(command: str, index: int, word_is_empty: bool) -> Optional[str]:
    """The operator token starting at `command[index]`, longest match first, or None. The
    length-3/length-2-gated groups (leading digit or "*") only match when `word_is_empty` — see
    the comment above _PS_OPERATORS_LEN3 for why."""
    if word_is_empty:
        for op in _PS_OPERATORS_LEN3:
            if command.startswith(op, index):
                return op
    for op in _PS_OPERATORS_LEN2:
        if command.startswith(op, index):
            return op
    if word_is_empty:
        for op in _PS_OPERATORS_LEN2_GATED:
            if command.startswith(op, index):
                return op
    for op in _PS_OPERATORS_LEN1:
        if command.startswith(op, index):
            return op
    return None


def _consume_here_string(command: str, index: int) -> Optional[tuple[str, int]]:
    """`command[index]` is the "@" of an @'...'@ / @"..."@ here-string opener. Returns (word_text,
    index_after) with the *whole* here-string (open marker, content, close marker) folded into one
    opaque word — its content is never re-scanned as commands (see the module docstring) — or None
    if it is not actually followed by a newline (not a valid here-string opener; the "@" is then
    just an ordinary character to the caller) or no terminator line is ever found (bails the whole
    command, the same "cannot place it safely" response as an unterminated ordinary quote)."""
    quote = command[index + 1]
    newline = command.find("\n", index)
    if newline == -1 or command[index + 2:newline].strip(" \t\r"):
        return None  # not a real here-string opener: needs nothing but whitespace before the newline
    terminator = quote + "@"
    content_start = newline + 1
    pos = content_start
    while True:
        line_end = command.find("\n", pos)
        line = command[pos:line_end if line_end != -1 else len(command)]
        if line.lstrip(" \t").startswith(terminator):
            term_offset = pos + (len(line) - len(line.lstrip(" \t")))
            return command[index:term_offset + len(terminator)], term_offset + len(terminator)
        if line_end == -1:
            return None  # no terminator line anywhere -> unsafe, caller bails the whole command
        pos = line_end + 1


class _RawWord(str):
    """The text of a word token (quotes removed, as every consumer reads it) that also holds the word as written,
    quotes and escapes kept, in `raw`: a `'Open,Read'` and a `'Open','Read'` read the same without it. `start` is
    where the word begins in the command (`raw` is the command text from there on), for _ps_written_out."""

    raw: str
    start: int


def _ps_tokens(command: str) -> Optional[list[_Token]]:
    """Tokenize a PowerShell command into (text, is_operator) pairs. None if a quote or a
    here-string is never closed — the command is then not safely evaluable (see the module
    docstring's None contract). The text of a word is a _RawWord: a str that also carries the word as written."""
    return _ps_tokens_as(command, True)


def _ps_tokens_plain(command: str) -> Optional[list[_Token]]:
    """The reading _ps_tokens had before it read typographic quotes, `<# #>` and a lone carriage return as
    PowerShell does: those are plain text here, any `#` starts a comment. Only _ps_word_lists asks for it, so that a
    text that is not PowerShell (the text behind `bash -c`, `cmd /c`) keeps every word it ever gave."""
    return _ps_tokens_as(command, False)


def _ps_tokens_as(command: str, powershell: bool) -> Optional[list[_Token]]:
    """_ps_tokens (`powershell` True) or _ps_tokens_plain (False)."""
    singles = _PS_SINGLE_QUOTES if powershell else "'"
    doubles = _PS_DOUBLE_QUOTES if powershell else '"'
    tokens: list[_Token] = []
    word: list[str] = []
    i = 0
    n = len(command)
    start = 0  # where the word being read began in `command`

    def flush() -> None:
        if word:
            text = _RawWord("".join(word))
            text.raw = command[start:i]
            text.start = start
            tokens.append((text, False))
            word.clear()

    while i < n:
        ch = command[i]
        if not word:
            start = i
        if ch == "`" and i + 1 < n and command[i + 1] in "\r\n":
            i += 2
            if command[i - 1] == "\r" and i < n and command[i] == "\n":
                i += 1
            continue
        if ch == "`" and i + 1 < n:
            word.append(command[i + 1])
            i += 2
            continue
        if ch in singles:
            j = i + 1
            buf: list[str] = []
            closed = False
            while j < n:
                if command[j] in singles:
                    if j + 1 < n and command[j + 1] in singles:
                        buf.append("'")
                        j += 2
                        continue
                    j += 1
                    closed = True
                    break
                buf.append(command[j])
                j += 1
            if not closed:
                return None
            word.append("".join(buf))
            i = j
            continue
        if ch in doubles:
            j = i + 1
            buf = []
            closed = False
            while j < n:
                c = command[j]
                if c == "`" and j + 1 < n:
                    buf.append(command[j + 1])
                    j += 2
                    continue
                if c in doubles:
                    if j + 1 < n and command[j + 1] in doubles:
                        buf.append('"')
                        j += 2
                        continue
                    j += 1
                    closed = True
                    break
                buf.append(c)
                j += 1
            if not closed:
                return None
            word.append("".join(buf))
            i = j
            continue
        if ch == "@" and i + 1 < n and command[i + 1] in "'\"":
            here = _consume_here_string(command, i)
            if here is not None:
                text, end = here
                word.append(text)
                i = end
                continue
            if command.find("\n", i) != -1:
                # looked like an opener but never closed -> unsafe, see _consume_here_string
                return None
            # else: no newline anywhere left -> not actually an opener, ordinary "@" character
        if powershell and ch == "<" and not word and command.startswith("<#", i):
            # A block comment (`<# ... #>`) starts at the start of a word and may sit in front of a command. One that
            # is never closed is read like an unterminated quote: the command cannot be told apart safely.
            closer = command.find("#>", i + 2)
            if closer == -1:
                return None
            i = closer + 2
            continue
        if ch == "#" and (not word or not powershell):
            # A `#` starts a line comment only at the start of a word (`a#b` is one word); the line ends at a line
            # feed or at a carriage return alone, which PowerShell reads as a line break too. The plain reading
            # ends a comment at a line feed only and starts one inside a word as well.
            flush()
            if powershell:
                line_end = _PS_LINE_END_RE.search(command, i)
                i = line_end.start() if line_end else n
            else:
                feed = command.find("\n", i)
                i = feed if feed != -1 else n
            continue
        if ch in " \t":
            flush()
            i += 1
            continue
        if ch == "\r":
            if not powershell or (i + 1 < n and command[i + 1] == "\n"):
                i += 1  # CR LF: the line feed ends the line (the plain reading drops every carriage return)
                continue
            flush()  # a carriage return alone is a line break to PowerShell
            tokens.append(("\n", True))
            i += 1
            continue
        if ch == "\n":
            flush()
            tokens.append(("\n", True))
            i += 1
            continue
        op = _match_ps_operator(command, i, not word)
        if op is not None:
            flush()
            tokens.append((op, True))
            i += len(op)
            continue
        word.append(ch)
        i += 1
    flush()
    return tokens


def _uses_invoke_expression(tokens: list[_Token]) -> bool:
    """True if any word (in any position, not just a statement's first) is exactly
    Invoke-Expression/iex — see the module docstring's None contract."""
    return any(not is_op and text.lower() in _IEX_WORDS for text, is_op in tokens)


def _ps_command_name(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _ps_split_args(args: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """Split a cmdlet's arguments into positionals and the values of _PS_VALUE_FLAGS ("-Path X",
    "-Path:X"). Any other "-Flag" is treated as a switch — dropped, not added to positionals, its
    value (if any) not consumed, so an abbreviated/unrecognized flag's value usually still survives
    as a stray positional rather than being lost outright (see the module docstring's known limits)."""
    positionals: list[str] = []
    values: dict[str, list[str]] = {}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg.startswith("-") and len(arg) > 1:
            body = arg[1:]
            if ":" in body:
                key, _, val = body.partition(":")
                if key.lower() in _PS_VALUE_FLAGS:
                    values.setdefault(key.lower(), []).append(val)
                i += 1
                continue
            key = body.lower()
            if key in _PS_VALUE_FLAGS:
                if i + 1 < len(args):
                    values.setdefault(key, []).append(args[i + 1])
                    i += 2
                else:
                    i += 1
                continue
            i += 1  # unrecognized flag: a switch, simply dropped
            continue
        positionals.append(arg)
        i += 1
    return positionals, values


def _expand_outfile_flag(args: list[str]) -> list[str]:
    """`args` with every abbreviation of `-OutFile` (`-o`, `-Out`, `-OutF:x`) written out in full, as PowerShell
    reads a unique prefix of a parameter name; over-inclusive for `-o` (ambiguous in PowerShell itself)."""
    expanded: list[str] = []
    for arg in args:
        if arg.startswith("-") and len(arg) > 1:
            key, separator, value = arg[1:].partition(":")
            if key and "outfile".startswith(key.lower()):
                arg = f"-outfile{separator}{value}"
        expanded.append(arg)
    return expanded


def _target_from_flags(
    positionals: list[str], values: dict[str, list[str]], flag_keys: tuple[str, ...],
    allow_positional_fallback: bool = True,
) -> Optional[str]:
    for key in flag_keys:
        vals = values.get(key)
        if vals:
            return vals[0]
    return positionals[0] if allow_positional_fallback and positionals else None


# A literal folder PowerShell's `cd`-like commands take: word characters, `.`, `/`, `:`, a backslash, a blank and the
# brackets of a name like `Program Files (x86)`; no `$`, backtick, `{`, `*`, `?`, `[` or leading `~`.
_PS_DIR_RE = re.compile(r"^[\w./:\\ ()+@,-]+$")
_PS_DRIVE_ONLY_RE = re.compile(r"^[A-Za-z]:$")  # `Set-Location D:` goes to that drive's own current folder
# A drive that is not a single letter (`HKLM:`, `Env:`, `Cert:`, a PSDrive of a script, `1:`) is no folder of the file system,
# and a provider-qualified path (`Microsoft.PowerShell.Core\FileSystem::C:\x`) names its provider with `::`: the place
# such a target leads to is not known here.
_PS_NAMED_DRIVE_RE = re.compile(r"^(?:[^A-Za-z\\/:]|[^\\/:]{2,}):")
# The parameters Set-Location and Push-Location take besides -Path and -LiteralPath. The ones that take a value are
# skipped together with it (_ps_without_value_parameters). A parameter is named in full, by its alias, or by a prefix
# that fits exactly one parameter: PowerShell refuses a prefix that fits several (even when all of them take a value)
# and moves nowhere, so such a word leaves the folder unknown (_ps_location_parameter).
_PS_LOCATION_VALUE_PARAMETERS = (
    "erroraction", "errorvariable", "warningaction", "warningvariable", "informationaction", "informationvariable",
    "outvariable", "outbuffer", "pipelinevariable", "progressaction", "stackname",
)
_PS_LOCATION_OTHER_PARAMETERS = ("path", "literalpath", "passthru", "usetransaction", "verbose", "debug", "pspath")
_PS_LOCATION_VALUE_ALIASES = frozenset({"ea", "wa", "infa", "ev", "wv", "iv", "ov", "ob", "pv", "proga"})


def _ps_location_parameter(name: str) -> str:
    """What `name` (a parameter written without its dash) stands for on Set-Location/Push-Location: "value" for a
    parameter that takes a value other than a folder (_PS_LOCATION_VALUE_PARAMETERS) written in full, as an alias or
    as the one prefix that fits it, "ambiguous" for a prefix that fits several parameters, "other" for the rest."""
    lowered = name.lower()
    names = (*_PS_LOCATION_VALUE_PARAMETERS, *_PS_LOCATION_OTHER_PARAMETERS)
    if lowered in _PS_LOCATION_VALUE_ALIASES or lowered in _PS_LOCATION_VALUE_PARAMETERS:
        return "value"
    if lowered in names:
        return "other"
    candidates = [parameter for parameter in names if parameter.startswith(lowered)]
    if len(candidates) > 1:
        return "ambiguous"
    return "value" if candidates and candidates[0] in _PS_LOCATION_VALUE_PARAMETERS else "other"


def _ps_without_value_parameters(args: list[str]) -> Optional[list[str]]:
    """`args` of a location command without the parameters that take a value and their value (`-ErrorAction Stop`,
    `-StackName s`, a unique abbreviation of one); None when a parameter is an ambiguous abbreviation, which
    PowerShell refuses. The `-Name:Value` form is one word and stays for _ps_split_args, which drops a parameter it
    does not know (an ambiguous name before the colon gives None too)."""
    kept: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg.startswith("-") and len(arg) > 1:
            kind = _ps_location_parameter(arg[1:].partition(":")[0])
            if kind == "ambiguous":
                return None
            if kind == "value" and ":" not in arg:
                index += 2
                continue
        kept.append(arg)
        index += 1
    return kept


def _ps_dir(raw: str) -> str:
    """A folder as a PowerShell call wrote it, in the form this platform's path code reads. A backslash separates
    folders in PowerShell whatever the platform; off Windows it is a name character to the path code, so it is
    read as `/` there. Unchanged on Windows."""
    return raw if sys.platform == "win32" else raw.replace("\\", "/")


def _ps_location_target(words: list[str]) -> tuple[bool, Optional[str]]:
    """(whether `words` is a PowerShell command that changes the location, the literal folder it moves to or None).
    `cd`, `chdir`, `Set-Location`, `sl`, `Push-Location` and `pushd` (any case, `-Path`/`-LiteralPath` or the
    operand) give their folder; `Pop-Location`/`popd`, `-`/`+`, a bare drive and a folder that is not a plain
    literal (a variable, a wildcard, `~`, a substitution), a drive that is not a single letter (`HKLM:`, `1:`), a
    provider-qualified path and an ambiguous parameter abbreviation (`-e`) give None: the folder is not known. The
    parameters that take a value (`-ErrorAction Stop`, `-StackName s`, also abbreviated to a unique prefix:
    _ps_without_value_parameters) are skipped with their value, so the value is no folder. The words are those of Parse.commands() (backslash kept)."""
    if not words:
        return False, None
    name = _ps_command_name(str(words[0]))
    if name in _POP_ALIASES:
        return True, None
    if name not in _CD_ALIASES:
        return False, None
    kept = _ps_without_value_parameters([str(word) for word in words[1:]])
    if kept is None:
        return True, None  # an ambiguous abbreviation: PowerShell refuses it, the folder is not known
    positionals, values = _ps_split_args(kept)
    target = _target_from_flags(positionals, values, ("path", "literalpath"))
    if (
        not target or target in ("-", "+") or target.startswith("-")
        or not _PS_DIR_RE.match(target) or _PS_DRIVE_ONLY_RE.match(target)
        or _PS_NAMED_DRIVE_RE.match(target) or "::" in target
    ):
        return True, None
    return True, target


class _ScopedWords(list):
    """The words of one call that stands in a place a location change does not leave (_PsLocation.sync_scope), with
    what the readers of `Parse.commands()` and `Parse.ps_calls()` need to tell. `scope` names the places the call
    stands in, the outermost first, one number each: the text a call hands to another shell (`bash -c`, `cmd /c`,
    `pwsh -Command`), which runs as a child process whose location is gone when it ends."""

    scope: tuple = ()


_SCOPE_IDS = itertools.count(1)


def _scoped(words: list[str], scope: tuple) -> list[str]:
    """`words` as a call in `scope` (itself when it stands in none)."""
    if not scope:
        return words
    marked = _ScopedWords(words)
    marked.scope = scope
    return marked


def _copy_words(words: list[str]) -> list[str]:
    """A copy of `words` that keeps its scope mark; a plain list copy for a list without one."""
    return _scoped(list(words), getattr(words, "scope", ()))


@dataclass
class _PsLocation:
    """The location of a PowerShell session as the calls of one command line move it: the current folder (None: not
    known) and the location stack. `Push-Location`/`pushd` push the folder they leave and then move like
    `Set-Location`; `Pop-Location`/`popd` return to the folder on top of the stack. The location and the stack
    belong to the session, not to the block a command stands in, so a move inside `{ }`, `( )` or `$( )` holds
    after it: no scoping, also when the block is only assigned and never run (a known limit). One place is the
    exception: the text a call hands to another shell (`bash -c`, `cmd /c`, `pwsh -Command`) runs as a child
    process; its calls come as _ScopedWords and sync_scope puts the location and the stack back when the calls
    behind it have left that place. A named stack (`-StackName`) is not told apart from the default one."""

    cwd: Optional[str]
    stack: list[Optional[str]] = field(default_factory=list)
    entered: list[tuple[int, Optional[str], list[Optional[str]]]] = field(default_factory=list)

    def sync_scope(self, words: list[str]) -> None:
        """Brings the places the next call `words` stands in to its `scope` (_ScopedWords.scope): a place the call is
        no longer in gives back the folder and the stack it was entered with, a new place keeps the ones it is entered
        with."""
        scope = getattr(words, "scope", ())
        while self.entered and (len(self.entered) > len(scope) or self.entered[-1][0] != scope[len(self.entered) - 1]):
            _, self.cwd, self.stack = self.entered.pop()
        for number in scope[len(self.entered):]:
            self.entered.append((number, self.cwd, list(self.stack)))

    def follow(
        self, words: list[str], resolve: Callable[[str, str], Optional[str]], keep_unknown: bool,
    ) -> bool:
        """Applies `words` when they change the location and returns whether they did. `resolve(folder, cwd)` gives
        the folder a literal target leads to (a native path) or None when it cannot be placed. A folder that is not
        known (a target that is not literal, one `resolve` cannot place, a `Pop-Location` with an empty stack) leaves
        `cwd` where it is when `keep_unknown` is set, else makes it None."""
        is_location, target = _ps_location_target(words)
        if not is_location:
            return False
        if _ps_command_name(str(words[0])) in _POP_ALIASES:
            if self.stack:
                self.cwd = self.stack.pop()
            elif not keep_unknown:
                self.cwd = None
            return True
        if _ps_command_name(str(words[0])) in _PUSH_ALIASES:
            self.stack.append(self.cwd)
        moved = resolve(_ps_dir(target), self.cwd) if target is not None and self.cwd is not None else None
        if moved is not None or not keep_unknown:
            self.cwd = moved
        return True


def _target_destination(positionals: list[str], values: dict[str, list[str]]) -> Optional[str]:
    """Copy-Item/Move-Item: -Destination, else the 2nd positional (the 1st is the source and not
    itself a target — see the module docstring). If the source was instead named via -Path/
    -LiteralPath, the sole remaining positional is the destination (2026-09-23 review: `Copy-Item
    -Path a .act/x` was missed entirely before this)."""
    vals = values.get("destination")
    if vals:
        return vals[0]
    if values.get("path") or values.get("literalpath"):
        return positionals[0] if positionals else None
    return positionals[1] if len(positionals) >= 2 else None


def _targets_move(positionals: list[str], values: dict[str, list[str]]) -> list[str]:
    """Move-Item: the destination (as Copy-Item reads it) and the source, which the move changes too -
    Bash `mv` counts its sources the same way. The source is -Path/-LiteralPath, else the first positional
    (every positional when -Destination names the destination)."""
    destination = _target_destination(positionals, values)
    named = list(values.get("path", [])) + list(values.get("literalpath", []))
    if values.get("destination"):
        sources = positionals
    elif named:
        sources = positionals[1:]
    else:
        sources = positionals[:1]
    return ([destination] if destination else []) + named + list(sources)


def _target_new_item(positionals: list[str], values: dict[str, list[str]]) -> list[str]:
    path = (values.get("path") or [None])[0] or (positionals[0] if positionals else None)
    name = (values.get("name") or [None])[0]
    if path and name:
        return [path.replace("\\", "/").rstrip("/") + "/" + name]
    if path:
        return [path]
    if name:
        return [name]
    return []


def _targets_remove(positionals: list[str], values: dict[str, list[str]]) -> list[str]:
    return list(values.get("path") or []) + list(values.get("literalpath") or []) + list(positionals)


# A directory made by a `New-Item -ItemType Directory`/`mkdir`/`md` statement earlier in the same command counts as
# existing for a later `cd` to the same place (_TrackedDirs.note_created): the scan runs before the command does,
# so the folder is not on disk yet. An allowlist: exactly these creation commands with a literal path.
_PS_CREATED_DIR_RE = re.compile(r"^(?:[A-Za-z]:)?[\w./\\ +@-]+$")
_PS_CREATION_UNSAFE_WORDS = frozenset({
    "if", "elseif", "else", "foreach", "for", "while", "until", "do", "switch", "try", "catch", "finally",
    "function", "filter", "trap",
})
# `-WhatIf` and `-Confirm` (and every abbreviation PowerShell accepts) make the cmdlet create nothing, or ask first.
_PS_NO_EFFECT_FLAGS = ("whatif", "confirm")


def _ps_directory_creation(name: str, args: list[str]) -> Optional[tuple[list[str], bool]]:
    """(the literal paths, whether the missing parents are made too) of a statement that creates directories:
    `New-Item`/`ni` with `-ItemType`/`-Type` `Directory` (or `dir`), `mkdir`/`md`; None for anything else, a path
    that is not a plain literal (a variable, a wildcard, a list `a,b`, a provider path `env:X`) and a call
    with `-WhatIf`/`-Confirm`."""
    if _ALIASES.get(name) != "newitem":
        return None
    for arg in args:
        if arg.startswith("-") and len(arg) > 1:
            flag = arg[1:].partition(":")[0].lower()
            if flag and (any(word.startswith(flag) for word in _PS_NO_EFFECT_FLAGS) or flag in ("cf", "wi")):
                return None
    positionals, values = _ps_split_args(args)
    kinds = [str(kind).lower() for kind in values.get("itemtype", []) + values.get("type", [])]
    if name in ("mkdir", "md"):
        if kinds:
            return None
        parents = sys.platform == "win32"  # the function makes the parents too; a native `mkdir` elsewhere does not
    else:
        if len(kinds) != 1 or kinds[0] not in ("directory", "dir"):
            return None
        parents = True
    raws = _target_new_item(positionals, values)
    if not raws or any(_is_dynamic_target(raw) or not _PS_CREATED_DIR_RE.match(raw) for raw in raws):
        return None
    return raws, parents


def _cmdlet_targets(name: str, args: list[str]) -> list[str]:
    kind = _ALIASES.get(name)
    if kind is None:
        return []
    positionals, values = _ps_split_args(args)
    if kind == "path_target":
        target = _target_from_flags(positionals, values, ("path", "literalpath"))
        return [target] if target else []
    if kind == "outfile":
        target = _target_from_flags(positionals, values, ("filepath", "path", "literalpath"))
        return [target] if target else []
    if kind == "newitem":
        return _target_new_item(positionals, values)
    if kind == "destination2nd":
        target = _target_destination(positionals, values)
        return [target] if target else []
    if kind == "move":
        return _targets_move(positionals, values)
    if kind == "robocopy":
        return _robocopy_targets(args)
    if kind == "perl_inplace":
        return _perl_inplace_targets(args, name)
    if kind == "attribute":
        return _attribute_targets(name, args)
    if kind == "all_operands":
        return _targets_remove(positionals, values)
    if kind == "flag_only":
        target = _target_from_flags(positionals, values, _FLAG_ONLY_KEYS[name], allow_positional_fallback=False)
        return [target] if target else []
    return []  # pragma: no cover — every _ALIASES value has a branch above


def _literal_path_argument(name: str, args: list[str]) -> Optional[str]:
    """The argument of `-LiteralPath` (written in full, as `-LiteralPath X` or `-LiteralPath:X`) of a cmdlet that
    takes its one target from `-Path`/`-LiteralPath` (the `path_target` and `outfile` kinds of _ALIASES: Set-Content,
    Add-Content, Clear-Content, Set-Item, Rename-Item, Export-Csv, Export-Clixml, Out-File, Tee-Object), which
    PowerShell reads as that one path with no wildcard; None for any other cmdlet or form, and where `-Path` or
    `-FilePath` is given too (_target_from_flags then names that one). An abbreviation of the parameter is no
    `-LiteralPath` here."""
    kind = _ALIASES.get(name)
    if kind not in ("path_target", "outfile"):
        return None
    positionals, values = _ps_split_args(args)
    if any(values.get(key) for key in (("filepath", "path") if kind == "outfile" else ("path",))):
        return None
    given = values.get("literalpath")
    return given[0] if given else None


def _extract_dash_c(args: list[str]) -> Optional[str]:
    for index, arg in enumerate(args):
        if arg == "-c" and index + 1 < len(args):
            return args[index + 1]
    return None


_PS_CODE_FLAG_RE = re.compile(r"^-[A-Za-z0-9]*[eE]$")


# A perl code flag with its code glued to it as one quoted text (`-e'...'`, `-le"..."`): the flag is letters only and
# ends in `e` or `E`, the text behind it is one single-quoted or one double-quoted string written as the word is.
_PS_GLUED_CODE_RE = re.compile(
    r"""^(-[A-Za-z]*[eE])(?:'(?:[^']|'')*'|"(?:[^"`]|`.|"")*")$""", re.DOTALL
)


def _inline_code_values(args: list[str], glued: bool = False) -> list[str]:
    """The words behind the code flags of a perl/ruby call (`-e`, `-E`, `-ne`, `-pe` ...: a flag that ends in `e`),
    the program text the call runs; the only words of such a call that are no file operands. With `glued` (a perl
    call) the code written as one quoted text right behind the flag (`-e'...'`, `-le"..."`) is one too: the word
    as the tokenizer read it, without the flag (`_PS_GLUED_CODE_RE`, matched on the word as it was written)."""
    values = [args[index + 1] for index, arg in enumerate(args[:-1]) if _PS_CODE_FLAG_RE.match(arg)]
    if glued:
        for arg in args:
            match = _PS_GLUED_CODE_RE.match(str(getattr(arg, "raw", arg)))
            if match and str(arg).startswith(match.group(1)):
                values.append(str(arg)[len(match.group(1)):])
    return values


# Where the text of a perl/ruby program is cut into pieces: blanks, quotes, brackets and the characters that join
# or end a statement or an argument, so that `open(F,">.act/x")` leaves `.act/x`. `$`, a backtick, `{`, `}` and `~`
# stay in a piece: such a piece is a dynamic target, judged by its text.
_PS_CODE_CUT_RE = re.compile(r"""[\s'"()<>|;,=&\[\]]+""")


def _inline_code_paths(code: str) -> list[str]:
    """The pieces of the program text `code` of a perl/ruby call that read as a path (_PS_CODE_CUT_RE cuts it; a
    piece with a slash or a backslash in it, or one that starts with a dot) - the text is judged for what it names,
    as neither language is read for what its calls do: `File.write('.act/x','y')` names `.act/x`, `puts 1` names
    nothing."""
    return [
        piece for piece in _PS_CODE_CUT_RE.split(code)
        if piece and ("/" in piece or "\\" in piece or piece.startswith("."))
    ]


def _extract_ps_command_flag(args: list[str]) -> Optional[str]:
    """pwsh/powershell(.exe) `-c`/`-Command <script>` — the script string, or None."""
    for index, arg in enumerate(args):
        if arg.lower() in ("-c", "-command") and index + 1 < len(args):
            return args[index + 1]
    return None


_PS_START_NAMES = frozenset({"start-process", "saps", "start"})
_PS_CHILD_SHELLS = frozenset({"pwsh", "powershell"})
# The parameters of Start-Process that take the next word as their value (the program and the argument list are
# looked for among the words that are no parameter and no such value).
_PS_START_VALUE_FLAGS = frozenset({
    "filepath", "argumentlist", "args", "workingdirectory", "verb", "windowstyle", "credential",
    "redirectstandarderror", "redirectstandardinput", "redirectstandardoutput",
})
_PS_CODE_ELEMENT_RE = re.compile(r"^-(?:c|command)\s+(.+)$", re.IGNORECASE | re.DOTALL)


def _ps_paren_depth(text: str) -> int:
    """How many parentheses `text` leaves open outside quotes (a quote ends at its own quote, `''`/`""` inside it
    is a quote character, a backtick escapes outside single quotes)."""
    depth = 0
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        index += 1
        if char == "`" and quote != "'":
            index += 1
        elif quote:
            if char == quote:
                if index < len(text) and text[index] == quote:
                    index += 1
                else:
                    quote = ""
        elif char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
    return depth


def _ps_argument_list(args: list[str], index: int) -> tuple[str, int]:
    """The argument list that starts at the word `args[index]`, as written, and the index behind it. The
    tokenizer cuts a list at its blanks: the following words belong to it while the text so far ends with a comma
    or the next word starts with one (`'-c', 'x'`, `'-c' , 'x'`), and in `@( ... )` until the parenthesis closes."""
    text = str(getattr(args[index], "raw", args[index]))
    index += 1
    while index < len(args):
        following = str(getattr(args[index], "raw", args[index]))
        if text.lstrip().startswith("@(") and _ps_paren_depth(text) > 0:
            pass
        elif not (text.endswith(",") or following.startswith(",")):
            break
        text += " " + following
        index += 1
    return text, index


def _start_process_pwsh_code(words: list[str]) -> Optional[str]:
    """The code a `Start-Process` (`saps`, `start`) of `pwsh` or `powershell` hands to the child shell with `-c` or
    `-Command`. The program is the value of `-FilePath` or the first positional word (also `.exe`, also with a
    folder in front: its last part counts). The argument list is the value of `-ArgumentList` or `-Args`, or the
    next positional word after the program; read as written (`_ps_argument_list`: a comma list with or without a
    blank at the comma, also in `@( ... )`, or one string). The code is the element behind an element `-c`/`-Command`
    (any case), or the rest of an element that starts with `-c ` or `-Command `. None for any other call, program or
    argument list: those keep the reading they always had."""
    if not words or str(words[0]).lower() not in _PS_START_NAMES:
        return None
    program: Optional[str] = None
    listed: Optional[str] = None
    args = words[1:]
    index = 0
    while index < len(args):
        raw = str(getattr(args[index], "raw", args[index]))
        if raw.startswith("-") and len(raw) > 1:
            key = raw[1:].lower()
            if ":" in key:  # `-Name:value`: the value is attached, the next word is another one
                index += 1
            elif key in ("argumentlist", "args") and index + 1 < len(args):
                listed, index = _ps_argument_list(args, index + 1)
            elif key == "filepath" and index + 1 < len(args):
                program = str(args[index + 1])
                index += 2
            elif key in _PS_START_VALUE_FLAGS:
                index += 2
            else:
                index += 1
            continue
        if program is None:
            program = str(args[index])
            index += 1
        elif listed is None:
            listed, index = _ps_argument_list(args, index)
        else:
            index += 1
    if program is None or listed is None:
        return None
    name = program.lower().replace("\\", "/").rsplit("/", 1)[-1]
    if name.endswith(".exe"):
        name = name[:-4]
    if name not in _PS_CHILD_SHELLS:
        return None
    text = listed.strip()
    if text.startswith("@(") and text.endswith(")"):
        text = text[2:-1]
    elements = [_ps_unquote(part) for part in _ps_split_arguments(text)]
    for position, element in enumerate(elements):
        if element.lower() in ("-c", "-command"):
            return elements[position + 1] if position + 1 < len(elements) else None
        match = _PS_CODE_ELEMENT_RE.match(element)
        if match:
            return match.group(1)
    return None


def _ps_word_lists(command: str, depth: int = 0) -> list[list[str]]:
    """The simple commands of a PowerShell command line as word lists, read with PowerShell's own
    tokenizer (a backslash is a path separator there, not an escape), including the text behind a
    nested `pwsh -Command`; empty when the line cannot be tokenized (an unterminated quote). A crash of
    the tokenizer is not caught here: check_secret_read refuses the call for it. The lists of the text behind a nested
    `-Command` come as _ScopedWords, a place of their own (a child process). Eight checks read the text behind
    `bash -c` or `cmd /c` with this reader too, text that is no PowerShell: a command that holds a character
    the two readings treat differently (_PS_READS_DIFFERENTLY_RE: a typographic quote, `#`, a carriage return) is
    read both ways (_ps_tokens, then _ps_tokens_plain) and the lists of the second reading that the first one did
    not give are added, so that no caller gets fewer words than the plain reading alone gave."""
    lists = _ps_word_lists_of(_ps_tokens(command), depth)
    if _PS_READS_DIFFERENTLY_RE.search(command):
        known = {tuple(words) for words in lists}
        for words in _ps_word_lists_of(_ps_tokens_plain(command), depth):
            if tuple(words) not in known:
                known.add(tuple(words))
                lists.append(words)
    return lists


# What the two readings of a command (_ps_tokens and _ps_tokens_plain) treat differently: a typographic quote, a `#`
# (a comment start inside a word, `<#`) and a carriage return.
_PS_READS_DIFFERENTLY_RE = re.compile("[‘’‚‛“”„#\r]")


def _ps_is_git_directory_option(words: list[str]) -> bool:
    """True when the `-c`/`-Command` word that _extract_ps_command_flag would take from `words[1:]` is git's own `-C`
    (capital, case-sensitive) in the arguments of a git call (the program name read with path, `.exe` and case ignored,
    what stands before it - an assignment, `&`, `.`, a wrapper - skipped). The word behind git's `-C` is a directory,
    not a command text, so reading it as a nested command line refused `git -C "<text>" status` for that text. Git's
    lowercase `-c` (a config value) and a `-C` before the program word stay read as they were."""
    head = _strip_command_prefix(_ps_trim_head(list(words)))
    if not head or _ps_command_name(head[0]) != "git":
        return False
    args = words[1:]
    for index, arg in enumerate(args):
        if arg.lower() in ("-c", "-command") and index + 1 < len(args):
            # head is the tail of words: its arguments start behind position len(words) - len(head)
            return arg == "-C" and index + 1 > len(words) - len(head)
    return False


def _ps_word_lists_of(tokens: Optional[list[_Token]], depth: int) -> list[list[str]]:
    """The word lists of tokens (_ps_word_lists): one per simple command, the text behind a nested `-Command`
    read on its own (not behind git's `-C`, a directory: _ps_is_git_directory_option), its lists marked as a place of
    their own (_ScopedWords: it runs as a child process, whose location change is gone when it ends); empty for None."""
    if tokens is None:
        return []
    lists: list[list[str]] = []
    words: list[str] = []
    for text, is_operator in [*tokens, ("", True)]:
        if not is_operator:
            words.append(text)
            continue
        if words:
            lists.append(words)
            if depth < 2 and not _ps_is_git_directory_option(words):
                inner = _extract_ps_command_flag(words[1:])
                if inner:
                    place = next(_SCOPE_IDS)
                    for inner_words in _ps_word_lists(inner, depth + 1):
                        lists.append(_scoped(inner_words, (place, *getattr(inner_words, "scope", ()))))
        words = []
    return lists


def _extract_cmd_c(args: list[str]) -> Optional[str]:
    """cmd/cmd.exe `/c <command>` (also accepts "-c", cmd.exe understands both) — the command
    string, or None."""
    for index, arg in enumerate(args):
        if arg.lower() in ("/c", "-c") and index + 1 < len(args):
            return args[index + 1]
    return None


def _ps_is_ignorable(raw: str) -> bool:
    return bool(_PS_IGNORABLE_RE.match(raw.strip()))


def _is_here_string_word(word: str) -> bool:
    return word.startswith(_HERE_STRING_PREFIXES)


def _strip_literal_call(words: list[str]) -> list[str]:
    """`& <literal program> args...` read as the direct call `<program> args...`: the call operator at
    the start of a statement followed by a plain word (a program name or a path, quotes already
    removed by the tokenizer). A dynamic program (`& $var`, `& (expr)`, `& { ... }`, `& @splat`, any
    word containing `$`) is left alone, so the caller still treats it
    as an opaque call; the statement's arguments are then checked like those of a direct call."""
    if len(words) < 2 or words[0] != "&" or not _is_literal_program(words[1]):
        return words
    return words[1:]


def _is_literal_program(program: str) -> bool:
    """The word behind a call operator names a program or a path (_strip_literal_call), not a variable, an
    expression, a script block or a splat."""
    return not (
        not program or program[0] in "({@$&-" or "$" in program or "(" in program or program in ("{", "}")
    )


# `$name = <program> args...` with one of these programs is read as the call `<program> args...` alone by the
# statement handlers (_strip_program_assignment). For check 1 (broad), the words right of the `=` stay
# candidates as before, minus the few words that name what the program only reads (_assigned_read_words).
_PS_ASSIGNED_PROGRAMS = frozenset({"py", "python", "python3", "git"})
_PS_PYTHON_PROGRAMS = frozenset({"py", "python", "python3"})
_PS_ASSIGN_VAR_RE = re.compile(r"^\$(?:\w+:)?\w+$")
_PS_PROGRAM_WORD_RE = re.compile(r"^[\w.:/\ -]+$")
# An argument that cannot start another command or build a list of words: no sub-expression, script block,
# array comma, escape or statement separator. One that can keeps the whole assignment under the
# over-inclusive reading.
_PS_PLAIN_ARG_RE = re.compile(r"^[^(){}`;,]*$")
# Interpreter options that take no value and cannot run other code (`-3`, `-3.12`, `-u`, `-B` ...): the first
# word after them is the script. `-m`, `-c` and options with a value (`-X`, `-W`) are not among them.
_PS_PYTHON_PLAIN_OPTION_RE = re.compile(r"^-(?:\d(?:\.\d+)?(?:-\d+)?|[uBOEsSIqdvb]+)$")
# git subcommands that only read the repository; their path and revision words are no write target. `stash show`
# (two words) is read the same way (_assigned_read_words).
_PS_GIT_READ_SUBCOMMANDS = frozenset({
    "log", "diff", "show", "status", "blame", "ls-files", "rev-parse", "grep",
    "diff-tree", "diff-index", "diff-files", "whatchanged",
})
# git's global options that may stand in front of the subcommand of a read-only call without making it a write
# target of its own: `-C <folder>` and these, none of which takes a value. Any other option in front of the
# subcommand (`-c k=v`, `--git-dir`, `--work-tree`, `--exec-path`, `--namespace`, `--config-env`, an unknown one)
# leaves the call as strict as it was.
_PS_GIT_PLAIN_GLOBAL_OPTIONS = frozenset({
    "--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs",
    "--icase-pathspecs", "--no-replace-objects", "--bare", "-p", "--paginate",
})
# What stands in front of the command of an assignment (`$r = git ...`): the target and the operator, in one word or
# several. The operators are `=`, `+=`, `-=`, `*=`, `/=`, `%=` and `??=`; the target is a variable (also typed, with a
# scope or drive prefix, a property or an index) or a comma-separated list of them (`$a, $b`). The words are not
# read further than this many.
_PS_ASSIGN_OPERATOR_RE = re.compile(r"^(.*?)(\?\?=|[-+*/%]?=)(?!=)(.*)$", re.DOTALL)
# A variable name is `$name`, `$scope:name` or `${any text}` (the braced name also stands as `${...}` once a statement has
# been cut into calls); a member is `.name` or `.$name`.
_PS_ASSIGN_VARIABLE = r"\$(?:\{[^{}]*\}|(?:\w+:)?\w+)"
_PS_ASSIGN_TARGET_ELEMENT = (
    rf"(?:\[[\w.,\[\] ]+\])*{_PS_ASSIGN_VARIABLE}(?:\.\w+|\.{_PS_ASSIGN_VARIABLE}|\[[^\[\]]*\])*"
)
_PS_ASSIGN_TARGET_RE = re.compile(rf"^{_PS_ASSIGN_TARGET_ELEMENT}(?:,{_PS_ASSIGN_TARGET_ELEMENT})*$")
_PS_ASSIGN_HEAD_WORDS = 64  # a head of more words (a word per target and one for the operator: 63 targets, a blank after each comma) is no assignment here
_PS_QUOTING_CHARS = "`'\"" + _PS_SINGLE_QUOTES + _PS_DOUBLE_QUOTES


def _ps_assignment_head(words: list[str]) -> Optional[tuple[int, str]]:
    """When `words` start with a variable assignment, (how many leading words hold its target and operator, the text
    of the last of them that stands behind the operator: the command word of `$r=git`, else an empty string); None
    when they do not. The target and the operator are one word (`$r=git`) or several (`$a, $b = git`, `$r =git`,
    `[string]$r= git`, `$x ??= git`); a target or operator that is quoted or escaped is none."""
    target = ""
    for index, word in enumerate(words[:_PS_ASSIGN_HEAD_WORDS]):
        text = str(word)
        if index == 0 and text[:1] not in ("$", "["):
            return None
        raw = str(getattr(word, "raw", text))
        match = _PS_ASSIGN_OPERATOR_RE.match(text)
        own = text if match is None else match.group(1)  # what the word adds to the target
        if own and target and not (target.endswith(",") or own.startswith(",") or (target.endswith("]") and own.startswith("$"))):
            return None  # two words that no assignment target is made of
        if match is None:
            if any(char in _PS_QUOTING_CHARS for char in raw):
                return None
            target += text
            continue
        if any(char in _PS_QUOTING_CHARS for char in raw.partition("=")[0]):
            return None
        if _PS_ASSIGN_TARGET_RE.match(target + own) is None:
            return None
        return index + 1, match.group(3)
    return None


def _ps_after_assignment(words: list[str]) -> Optional[list[str]]:
    """`words` without the target and operator of a variable assignment in front (_ps_assignment_head); None when
    they start with none or nothing stands behind it."""
    head = _ps_assignment_head(words)
    if head is None:
        return None
    count, rest = head
    after = ([rest] if rest else []) + list(words[count:])
    return after or None


def _strip_program_assignment(words: list[str]) -> tuple[list[str], list[str]]:
    """`$name = <program> args...` split into (the call `<program> args...` alone, the words right of the `=`
    that stay over-inclusive candidates for check 1). The assignment is read in every form _ps_assignment_head
    knows: the operators `=`, `+=`, `-=`, `*=`, `/=`, `%=` and `??=`, also glued to the target or to the program
    (`$r=git`), a typed target, a property or an index, a list of targets. The call alone is what the statement
    handlers read (its redirections, `git mv`, ...), for a program of _PS_ASSIGNED_PROGRAMS with plain arguments
    (_PS_PLAIN_ARG_RE). The candidates are every word right of the `=` except those _assigned_read_words
    names - the script of a python call, the path and revision words of a read-only git call. Anything
    else - a cmdlet, a string, an expression, a call operator, a sub-expression or array among the
    arguments - is returned as it is, with no extra candidates (the whole statement is read as before)."""
    after = _ps_after_assignment(words)
    if after is None:
        return words, []
    program = after[0]
    if not _PS_PROGRAM_WORD_RE.match(program) or _ps_command_name(program) not in _PS_ASSIGNED_PROGRAMS:
        return words, []
    if not all(_PS_PLAIN_ARG_RE.match(word) for word in after[1:]):
        return words, []
    dropped = _assigned_read_words(after)
    return after, [word for index, word in enumerate(after) if index not in dropped]


def _ps_git_subcommand_index(call: list[str]) -> int:
    """The index in `call` (`git` first) of the word behind git's global options, as many as the allow-list
    reads: `-C <folder>` and the options of _PS_GIT_PLAIN_GLOBAL_OPTIONS. Any other option stops at itself, so the
    word it returns starts with `-`, and an end of the call returns len(call)."""
    index = 1
    while index < len(call):
        if call[index] == "-C" and index + 1 < len(call):
            index += 2
        elif call[index] in _PS_GIT_PLAIN_GLOBAL_OPTIONS:
            index += 1
        else:
            break
    return index


def _assigned_read_words(call: list[str]) -> frozenset[int]:
    """Indexes in `call` (program word first) of the words that are no write target: the script word of
    `py|python|python3 [plain interpreter options] <script> ...` (never with `-m`, `-c` or an option with a
    value), and the non-option words (paths, revisions) of `git [-C <folder>] [--no-pager ...] <log|diff|show|
    status|blame|ls-files|rev-parse|grep|diff-tree|diff-index|diff-files|whatchanged|stash show> ...` without `-o`
    or an option that starts with `--ou` (`--output`, or an abbreviation of it that takes a file). The global options
    in front of the subcommand are `-C <folder>` and the ones without a value in _PS_GIT_PLAIN_GLOBAL_OPTIONS;
    behind any other (`-c k=v`, `--git-dir`, an unknown one) the call is read as strictly as without the
    allow-list. Empty for every other call."""
    name = _ps_command_name(call[0])
    if name in _PS_PYTHON_PROGRAMS:
        for index in range(1, len(call)):
            word = call[index]
            if _PS_PYTHON_PLAIN_OPTION_RE.match(word):
                continue
            return frozenset() if word.startswith("-") else frozenset({index})
        return frozenset()
    if name == "git" and len(call) > 1:
        at = _ps_git_subcommand_index(call)
        if at >= len(call) or call[at].startswith("-"):
            return frozenset()
        stash_show = call[at] == "stash" and call[at + 1:at + 2] == ["show"]
        first = at + 2 if stash_show else at + 1  # where the options of the read call start
        if call[at] not in _PS_GIT_READ_SUBCOMMANDS and not stash_show:
            return frozenset()
        if any(
            word.startswith("--ou") or word == "-o" or (word.startswith("-") and not word.startswith("--") and "o" in word[1:])
            for word in call[first:]
        ):
            return frozenset()
        return frozenset(index for index in range(first, len(call)) if not call[index].startswith("-"))
    return frozenset()


def _block_script_words(words: list[str]) -> frozenset[int]:
    """Indexes in `words` of the script word of a plain `py|python|python3 [plain options] <script> args...`
    call that starts the statement or follows a `{` (the body of a loop or script block, which the scanner
    reads as one statement with the `{`/`}` words in it): the script is only run, as it is without the loop
    (_assigned_read_words). Allow-list: the call ends at the next word holding a brace, and every word of it
    must be a plain argument (_PS_PLAIN_ARG_RE); any other call keeps every word a candidate."""
    skipped: set[int] = set()
    for index, word in enumerate(words):
        if index and words[index - 1] != "{":
            continue
        if not _PS_PROGRAM_WORD_RE.match(word) or _ps_command_name(word) not in _PS_PYTHON_PROGRAMS:
            continue
        end = next((i for i in range(index + 1, len(words)) if "{" in words[i] or "}" in words[i]), len(words))
        call = words[index:end]
        if all(_PS_PLAIN_ARG_RE.match(arg) for arg in call[1:]):
            skipped.update(index + offset for offset in _assigned_read_words(call))
    return frozenset(skipped)


def _assigned_git_invocations(word_lists: list[list[str]]) -> list[tuple[list[str], list[str]]]:
    """The git calls of PowerShell statements (`word_lists`, as _ps_word_lists reads them) that sit behind a
    variable assignment (`$null = git config core.hooksPath x`, `$r = git commit -m x`), as (prefix, argv)
    pairs the way the Bash word reader hands out its git calls (Parse.git_invocations_with_prefix): that
    reader takes `$r` for the command there and never sees the git call. The assignment is cut off by
    _strip_program_assignment, the helper the write scan uses, so both read the same forms."""
    found: list[tuple[list[str], list[str]]] = []
    for words in word_lists:
        call = _strip_literal_call(words)
        stripped, _ = _strip_program_assignment(call)
        if stripped is not call and stripped and _ps_command_name(stripped[0]) == "git":
            found.append(([], stripped[1:]))
    return found


# The calls of a PowerShell command, as the readers of a git call need them (_ps_calls, _ps_git_invocations). A word
# list of _ps_word_lists is one statement; a call starts where a command name can stand: the first word, a word behind
# `&` or the dot operator, behind a variable assignment, and the first word inside `( )`, `$( )`, `@( )` and `{ }`.
_PS_GROUP_HOLDERS = {"{": "{...}"}  # the word a closed group leaves in the call around it; any other opener: `$(...)`
_PS_CMD_FLAGS = frozenset({"/c", "/k", "/r", "-c", "-k"})
_PS_POSIX_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
_PS_SHELL_COMMAND_FLAG_RE = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")
_PS_FIND_EXEC_FLAGS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_PS_CALL_DEPTH = 4  # nested command lines (`cmd /c "..."`, `$(...)` in a string, `-exec`) read before giving up


def _ps_dequote(piece: str) -> str:
    """`piece` of a word as written, read the way the tokenizer reads a word (quotes and escapes removed)."""
    if not any(char in piece for char in "`'\"‘’‚‛“”„"):
        return piece
    tokens = _ps_tokens(piece)
    if tokens and len(tokens) == 1 and not tokens[0][1]:
        return str(tokens[0][0])
    return piece


def _ps_word_pieces(word: str) -> tuple[list[tuple[str, str]], list[str]]:
    """(the pieces of `word`, the texts of the `$( )` sub-expressions inside its double-quoted spans). A piece is
    ("word"|"open"|"close", text): the word is cut at every bracket that is written unquoted and not escaped by a
    backtick (`$(`, `@(`, `(`, `{` open, `)` and `}` close); a bracket in quotes stays in its word. The pieces after
    the first one follow the one before with no space. A word read from a text without its raw form
    (`_RawWord.raw`) is cut by its own text, which can only read more brackets."""
    raw = getattr(word, "raw", None)
    if raw is None:
        raw = str(word)
    if not any(char in raw for char in "(){}"):
        return [("word", str(word))], []
    pieces: list[tuple[str, str]] = []
    subs: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            pieces.append(("word", _ps_dequote("".join(buf))))
            buf.clear()

    i, n = 0, len(raw)
    while i < n:
        char = raw[i]
        if char == "`" and i + 1 < n:
            buf.append(raw[i:i + 2])
            i += 2
        elif char in _PS_SINGLE_QUOTES:
            j = i + 1
            while j < n and raw[j] not in _PS_SINGLE_QUOTES:
                j += 1
            buf.append(raw[i:j + 1])
            i = j + 1
        elif char in _PS_DOUBLE_QUOTES:
            j = i + 1
            while j < n and raw[j] not in _PS_DOUBLE_QUOTES:
                if raw[j] == "`":
                    j += 1
                elif raw.startswith("$(", j):
                    depth, end = 1, j + 2
                    while end < n and depth:
                        depth += (raw[end] == "(") - (raw[end] == ")")
                        end += 1
                    subs.append(raw[j + 2:end - 1 if depth == 0 else end])
                    j = end - 1
                j += 1
            buf.append(raw[i:j + 1])
            i = j + 1
        elif raw.startswith(("$(", "@("), i):
            flush()
            pieces.append(("open", raw[i:i + 2]))
            i += 2
        elif char in "({":
            flush()
            pieces.append(("open", char))
            i += 1
        elif char in ")}":
            flush()
            pieces.append(("close", char))
            i += 1
        else:
            buf.append(char)
            i += 1
    flush()
    return pieces, subs


def _ps_statement_calls(words: list[str]) -> tuple[list[list[str]], list[str]]:
    """(the calls inside one statement `words`, in the order they start; the texts of the sub-expressions inside its
    double-quoted spans). Each group (`( )`, `$( )`, `@( )`, `{ }`) is a call of its own; it leaves one dynamic word
    (`$(...)`, `{...}`) in the call around it, glued to the word it touches, so `-C $(Get-Location).Path` stays one
    value. A closer with no opener is ignored, a group that does not close ends with the statement."""
    root: list[str] = []
    calls = [root]
    stack: list[tuple[list[str], str, bool]] = [(root, "", False)]
    texts: list[str] = []
    for word in words:
        pieces, subs = _ps_word_pieces(word)
        texts.extend(subs)
        for position, (kind, text) in enumerate(pieces):
            frame = stack[-1][0]
            if kind == "word":
                if position and frame:
                    frame[-1] += text
                else:
                    frame.append(text)
            elif kind == "open":
                child: list[str] = []
                calls.append(child)
                stack.append((child, text, position > 0))
            elif len(stack) > 1:
                _, opener, glued = stack.pop()
                parent = stack[-1][0]
                if parent:
                    holder = _PS_GROUP_HOLDERS.get(opener, "$(...)")
                    if glued:
                        parent[-1] += holder
                    else:
                        parent.append(holder)
    return [call for call in calls if call], texts


def _ps_trim_head(call: list[str]) -> list[str]:
    """`call` without what stands before the command word: a variable assignment (`$name = `, `$name+=`, `$r=git`,
    `$a, $b =`, `[string]$r =`, `$x.y =`, `$x[0] =`, `$x ??=`; every form _ps_assignment_head reads), the call operator
    `&` and the dot operator `.` (alone or glued to the word, `&git`)."""
    while call:
        after = _ps_after_assignment(call)
        if after is not None:
            call = after
        elif call[0] in ("&", "."):
            call = call[1:]
        elif len(call[0]) > 1 and call[0][0] == "&" and not call[0][1:].isdigit():
            call = [call[0][1:], *call[1:]]
        else:
            break
    return call


def _ps_collect_call(
    call: list[str], depth: int, found: list[tuple[list[str], list[str]]], lead: list[str], scope: tuple = (),
) -> None:
    """Adds (prefix words, the call from its command word on) for `call` to `found`, and for the commands it hands a
    command line to: `cmd /c`, `/k`, `/r` (the words behind the flag, or the one text read as PowerShell, a backslash
    kept), `sh`/`bash`/`zsh`/`dash`/`ksh -c <text>` (read as Bash text, which it is) and the tail of a `find -exec`
    (`-execdir`, `-ok`, `-okdir`). The calls of the text handed to `cmd /c` or to a POSIX shell run as a child process:
    they come as _ScopedWords in a place of their own inside `scope`, the places `call` stands in, so a location
    change in that text is gone when it ends. The text of `iex` runs in this session and the tail of `find -exec` is
    no place of its own: both stay in `scope`."""
    prefix = list(lead)
    while call:
        trimmed = _ps_trim_head(call)
        stripped = _strip_command_prefix(trimmed)
        prefix += trimmed[:len(trimmed) - len(stripped)]
        progress = len(stripped) != len(call)
        call = stripped
        if not progress:
            break
    if not call or depth > _PS_CALL_DEPTH:
        return
    found.append((prefix, _scoped(call, scope)))
    name = _ps_command_name(call[0])
    if name == "cmd":
        index = next((at for at, word in enumerate(call) if at and word.lower() in _PS_CMD_FLAGS), None)
        if index is not None and index + 1 < len(call):
            rest = call[index + 1:]
            place = (*scope, next(_SCOPE_IDS))
            if len(rest) == 1:
                for words in _ps_word_lists(rest[0], 1):
                    for inner in _ps_statement_calls(words)[0]:
                        _ps_collect_call(
                            inner, depth + 1, found, prefix + call[:index + 1],
                            (*place, *getattr(words, "scope", ())))
            else:
                _ps_collect_call(rest, depth + 1, found, prefix + call[:index + 1], place)
    elif name in _IEX_WORDS:
        for word in call[1:]:
            if not word.startswith("-"):
                for words in _ps_word_lists(word, 1):
                    for inner in _ps_statement_calls(words)[0]:
                        _ps_collect_call(inner, depth + 1, found, [], (*scope, *getattr(words, "scope", ())))
    elif name in _PS_POSIX_SHELLS:
        for at, word in enumerate(call[1:-1], 1):
            if _PS_SHELL_COMMAND_FLAG_RE.match(word):
                place = (*scope, next(_SCOPE_IDS))
                for words, _separator in _command_word_lists(call[at + 1]):
                    inner = _strip_command_prefix(words)
                    if inner:
                        found.append((words[:len(words) - len(inner)], _scoped(inner, place)))
                break
    for at, word in enumerate(call):
        if word in _PS_FIND_EXEC_FLAGS:
            tail: list[str] = []
            for after in call[at + 1:]:
                if after in (";", "\\;", "+"):
                    break
                tail.append(after)
            _ps_collect_call(tail, depth + 1, found, [], scope)


def _ps_calls(
    word_lists: list[list[str]], depth: int = 0, scope: tuple = (),
) -> list[tuple[list[str], list[str]]]:
    """Every call of a PowerShell command as (prefix words, the call from its command word on), in the order they
    start, read from its word lists (_ps_word_lists): the statements and the calls inside their groups and script
    blocks, a variable assignment, `&` and `.` taken off, the prefix words (`env`, `xargs`, ...) split off
    (command_words._strip_command_prefix) and the command lines handed on (_ps_collect_call, a `$( )` inside a
    double-quoted string). The PowerShell reader keeps a backslash and reads a backtick as the escape it is. A call
    in the text of `bash -c`, `cmd /c` or `pwsh -Command` is a _ScopedWords with the places it stands in (`scope`,
    the places the word lists stand in too): a location change there does not reach the calls behind that place
    (_PsLocation.sync_scope)."""
    found: list[tuple[list[str], list[str]]] = []
    for words in word_lists:
        here = (*scope, *getattr(words, "scope", ()))
        calls, texts = _ps_statement_calls(words)
        for call in calls:
            _ps_collect_call(call, depth, found, [], here)
        if depth < _PS_CALL_DEPTH:
            for text in texts:
                found.extend(_ps_calls(_ps_word_lists(text, 1), depth + 1, here))
    return found


def _ps_git_invocations(calls: list[tuple[list[str], list[str]]]) -> list[tuple[list[str], list[str]]]:
    """The git calls among `calls` (_ps_calls) as (prefix, git's argv) like Parse.git_invocations_with_prefix: git's
    own name dropped, and the stop-parsing word `--%` too (PowerShell does not hand it to the program). A git call
    behind `wsl`/`wsl.exe` is one too (command_words._wsl_git_invocations): the words of the wsl call are in its
    prefix, the line behind wsl is read as the distribution's shell reads it (Bash rules, a backslash an escape) or,
    after `--exec`, as the words stand. The calls `_ps_calls` hands to other readers stay as they are."""
    found: list[tuple[list[str], list[str]]] = []
    for prefix, call in calls:
        name = _ps_command_name(call[0])
        if name not in ("git", "wsl"):
            continue
        argv = list(call[1:])
        for index, word in enumerate(argv):
            if getattr(word, "raw", word) == "--%":
                del argv[index]
                break
        if name == "wsl":
            # a git call behind wsl: the line is read in Bash rules by command_words (the wsl words go to the prefix)
            found.extend(_wsl_git_invocations([*prefix, call[0]], argv))
        else:
            found.append((list(prefix), argv))
    return found


# Programs that only read the files their arguments name (`reads_free`): Select-String and its alias, Get-Content
# with its aliases, `type`, `cat`, `head`, `tail`, `grep`, `rg`, `findstr`. Matched against the whole word as written,
# lower-case: a path (`./cat`), an extension (`grep.exe`), a quoted word or an escape never counts.
_PS_READ_PROGRAMS = frozenset({
    "select-string", "sls", "get-content", "gc", "type", "cat", "head", "tail", "grep", "rg", "findstr",
})
_PS_READ_PROGRAM_RE = re.compile(r"^[A-Za-z][A-Za-z-]*$")


def _read_call_words(words: list[str]) -> frozenset[int]:
    """Indexes in `words` of every call of a read-only program (_PS_READ_PROGRAMS), its name and its arguments, for
    `reads_free`. A call starts the statement, follows a `{` (the body of a loop or script block, which the scanner
    reads as one statement with the `{`/`}` words in it) or stands behind `$name =`; it ends at the next word that
    holds a brace. The call counts only when the name stands as written (no quote or escape) and every argument is a
    plain word (_PS_PLAIN_ARG_RE: no sub-expression, script block, array comma, escape or statement separator), with
    no `&` or `|` and no here-string: an option, an operand and the value of an option are all read, none is
    written. Any other call keeps every word a candidate."""
    found: set[int] = set()
    for index, word in enumerate(words):
        starts = index == 0 or words[index - 1] == "{" or (
            words[index - 1] == "=" and index >= 2 and _PS_READ_ASSIGN_VAR_RE.match(words[index - 2]) is not None
        )
        if not starts or getattr(word, "raw", word) != word or not _PS_READ_PROGRAM_RE.match(word):
            continue
        if word.lower() not in _PS_READ_PROGRAMS:
            continue
        end = next((i for i in range(index + 1, len(words)) if "{" in words[i] or "}" in words[i]), len(words))
        if all(
            "&" not in arg and "|" not in arg and not _is_here_string_word(arg) and _PS_PLAIN_ARG_RE.match(arg)
            for arg in words[index + 1:end]
        ):
            found.update(range(index, end))
    return frozenset(found)


def _broad_guard_candidates(words: list[str], reads_free: bool = False) -> list[str]:
    """Extra, deliberately over-inclusive raw-text candidates for check 1 (write_guard) only — see
    the module docstring's `broad` paragraph and the _GUARD_OPAQUE_CMDLETS/_BROAD_EXCLUDE_VALUE_
    FLAGS/_BROAD_SKIP_KINDS comments for the exceptions. Never includes a here-string word (its
    content is not command text, see _is_here_string_word) or an ignorable target (_ps_is_ignorable
    — filtered by the caller, _flush_ps_statement, the same way a precise target is). With `reads_free`
    the words of a call of a read-only program (_read_call_words) are no candidate, behind `$var =` and in
    a statement with `&` or a script block."""
    if not words:
        return []
    candidates: list[str] = []
    words = _strip_literal_call(words)
    effective = words
    reads: frozenset[int] = frozenset()
    if len(words) >= 2 and words[0].startswith("$") and words[1] == "=":
        effective = _strip_literal_call(words[2:])
        words = words[:2] + effective
        reads = _read_call_words(words) if reads_free else frozenset()
        candidates.extend(word for index, word in enumerate(effective, 2) if index not in reads)
    elif reads_free:
        reads = _read_call_words(words)
    if any(w in ("&", "{", "}") for w in words):
        skipped = _block_script_words(words) | reads
        candidates.extend(word for index, word in enumerate(words) if index not in skipped)
    if effective:
        name = _ps_command_name(effective[0])
        kind = _ALIASES.get(name)
        if name in _GUARD_OPAQUE_ALL_ARGS:
            candidates.extend(effective[1:])
        elif name in _GUARD_OPAQUE_DASH_C:
            value = _extract_dash_c(effective[1:])
            if value is not None:
                candidates.append(value)
        elif kind == "perl_inplace":
            for code in _inline_code_values(effective[1:], glued=name == "perl"):
                candidates.extend(_inline_code_paths(code))
        elif kind is not None and kind not in _BROAD_SKIP_KINDS:
            positionals, values = _ps_split_args(effective[1:])
            excluded = _BROAD_EXCLUDE_VALUE_FLAGS.get(name, frozenset())
            candidates.extend(positionals)
            for key, vals in values.items():
                if key not in excluded:
                    candidates.extend(vals)
    return [c for c in candidates if c and not _is_here_string_word(c)]


def _resolve_ps_target(raw: Optional[str], cwd: Optional[str]) -> Optional[str]:
    """`raw` resolved to an absolute, forward-slash path against `cwd` — or `raw` itself,
    unresolved, when it is dynamic, `cwd` is unknown, or resolution fails outright (see the module
    docstring for how a caller tells the two apart). None for a falsy `raw`, or one that names a
    stream duplication/the null device rather than a file (_ps_is_ignorable). A file-system round trip
    (_resolve_path): the scan asks it once per (target, directory) through _TrackedDirs.resolve."""
    if not raw or _ps_is_ignorable(raw):
        return None
    if _is_dynamic_target(raw):
        return raw
    if not _is_absolute_target(raw) and cwd is None:
        return raw
    resolved = _resolve_path(raw, cwd)
    return resolved.as_posix() if resolved is not None else raw


def _resolve_ps_targets(raw: Optional[str], tracked: "_TrackedDirs", note: bool = True) -> set[str]:
    """_resolve_ps_target for every directory the shell may be in (`tracked.possible`): a dynamic or
    absolute `raw` is resolved once (no directory takes part), a relative one against each of them
    (itself, unresolved, for the unknown directory None) — and, once a tracked directory was dropped at
    the cap (`tracked.capped`), also as the target no check may place (_unplaced_target), since the
    directory it is relative to may be a dropped one. Empty for a falsy or ignorable `raw`. Every answer
    is noted as a written place (_TrackedDirs.note_written) unless `note` is False (a directory a statement only
    creates takes nothing away)."""
    if not raw or _ps_is_ignorable(raw):
        return set()
    raw = str(raw)
    found: set[str] = set()
    if _is_dynamic_target(raw) or _is_absolute_target(raw):
        resolved = tracked.resolve(raw, None)
        if resolved:
            found.add(str(resolved))
    else:
        for cwd in tracked.possible:
            resolved = tracked.resolve(raw, cwd)
            if resolved:
                found.add(str(resolved))
        if tracked.capped:
            found.add(_unplaced_target(_LOST_DIRECTORY))
    if note:
        tracked.note_written(found)
    return found


def _add_resolved_pairs(
    pairs: Iterable[tuple[str, Optional[str]]], result: set[str], tracked: "_TrackedDirs"
) -> None:
    """Add the (raw target, base directory) pairs a shell_targets helper returns to `result`, each resolved
    against its base — the raw text itself for a dynamic target or an unknown base; a relative target also
    as the target no check may place once a tracked directory was dropped at the cap (_resolve_ps_targets)."""
    found: set[str] = set()
    for raw, base in pairs:
        text = str(raw)
        if base is None or _is_dynamic_target(text):
            tracked.budget.charge()
            resolved: Optional[str] = text
        else:
            resolved = tracked.resolve(text, base)
        if resolved:
            found.add(str(resolved))
        if tracked.capped and not _is_dynamic_target(text) and not _is_absolute_target(text):
            found.add(_unplaced_target(_LOST_DIRECTORY))
    tracked.note_written(found)
    tracked.note_filed(found)
    result.update(found)


def _effective_bases(cwds: frozenset, base_cwd: str) -> list[str]:
    """The distinct directories a nested Bash scan (`bash -c`, a script piped into `bash`) runs in: each tracked
    directory, `base_cwd` standing in for the unknown one (None), sorted so the scan order is stable. A nested
    PowerShell scan does not take this road: it starts from the tracked set itself (_powershell_write_targets
    with `start`)."""
    return sorted({cwd if cwd is not None else base_cwd for cwd in cwds})


def _resolve_cd_target(target: Optional[str], cwd: Optional[str]) -> Optional[str]:
    """The new tracked current directory after Set-Location/cd/Push-Location to `target` — an
    absolute native path string, or None if it cannot be pinned down (no/dynamic target, or a
    relative one while `cwd` is already unknown) — the reading of the one followed directory, see
    _follow_cd."""
    if not target or _is_dynamic_target(target):
        return None
    if not _is_absolute_target(target) and cwd is None:
        return None
    resolved = _resolve_path(target, cwd)
    return str(resolved) if resolved is not None else None


# A directory operand PowerShell reads as a wildcard pattern: `-Path` (and a bare operand) does, `-LiteralPath` does not.
_PS_WILDCARD_RE = re.compile(r"[*?\[]")


def _wildcard_directories(target: str, cwd: Optional[str], budget: _ScanBudget) -> Optional[list[str]]:
    """The directories (absolute native paths, sorted) a wildcard `target` names when `cwd` is the current
    directory (shell_targets._expand_directory_wildcard); empty when none matches, None when it cannot be told
    (a relative target while `cwd` is unknown, a share on another host, too many candidates)."""
    joined = _join_directory(target, cwd)
    if joined is None:
        return None
    budget.charge(_RESOLUTION_COST)
    return _expand_directory_wildcard(joined)


@functools.lru_cache(maxsize=8192)
def _join_directory(target: Optional[str], cwd: Optional[str]) -> Optional[str]:
    """`target` joined onto `cwd` as one absolute native path, lexically (`.`/`..` collapsed, no file-system
    round trip — the write targets read against it are resolved for real later, see _resolve_ps_target),
    or None when it cannot be placed (no or dynamic target, a relative one while `cwd` is unknown). The
    cheap reading _follow_cd uses for the set of possible directories, where every statement may add
    many of them; a pure function of its arguments, so its answers are kept."""
    if not target or _is_dynamic_target(target):
        return None
    try:
        candidate = Path(_to_native_path(target))
        if not candidate.is_absolute():
            if cwd is None:
                return None
            candidate = Path(_to_native_path(cwd)) / candidate
        return os.path.normpath(str(candidate))
    except (OSError, ValueError):
        return None


def _directory_exists(path: str, known: dict[str, bool]) -> bool:
    """True when `path` is a directory on this machine now; `known` keeps the answers of one scan (nothing
    runs between them: a command is scanned before it runs), and a path below a directory known to be
    missing is missing too, without asking. A UNC path to another host is never asked (a network round
    trip from a hook, see shell_targets._is_remote_unc) and counts as not known to exist. Whether an
    earlier statement of the same command took the directory away is a separate question
    (_TrackedDirs.is_written)."""
    answer = known.get(path)
    if answer is not None:
        return answer
    parent = os.path.dirname(path)
    if parent and parent != path and known.get(parent) is False:
        answer = False
    else:
        try:
            answer = not _is_remote_unc(Path(path)) and os.path.isdir(path)
        except (OSError, ValueError):
            answer = False
    known[path] = answer
    return answer


def _place_key(target: str) -> Optional[str]:
    """`target` (an absolute path in any spelling) as the key a written place is kept under: native, `.`/`..`
    collapsed, case folded as this file system folds it; None for a relative or dynamic target, which names no
    place of its own."""
    if not target or _is_dynamic_target(target) or not _is_absolute_target(target):
        return None
    try:
        return os.path.normcase(os.path.normpath(_to_native_path(target)))
    except (OSError, ValueError):
        return None


@dataclass(frozen=True)
class _TrackedDirs:
    """The directories a PowerShell script may be in at one point of the scan. `possible` is the set every
    target is resolved against (None = unknown); `followed` is the one directory this module followed before
    it tracked a set (cd/sl/Set-Location/Push-Location, moved whether the target exists or not, None once a
    move could not be placed) and is always in `possible`, so no target found that way is lost; `seen` is
    every directory that was possible so far, what Pop-Location and `Set-Location -` go back to; `confirmed`
    is every directory a move found existing (and not written earlier in the command) — what the cap keeps
    first; `capped` says that a directory was dropped at the cap, from then on every relative target also
    comes back as the one no check may place (_unplaced_target). `known` (the existence answers,
    _directory_exists), `moves` (where the followed directory went from where), `written` (the places the
    targets collected so far name, see is_written), `resolved` (the answers of _resolve_ps_target, see
    resolve) and `budget` (the work left to this scan, _ScanBudget) are shared by every state the scan goes
    through, nested scans included: the file system does not change in between."""

    followed: Optional[str]
    possible: frozenset
    seen: frozenset
    confirmed: frozenset = frozenset()
    capped: bool = False
    known: dict[str, bool] = field(default_factory=dict, compare=False, repr=False)
    moves: dict[tuple[Optional[str], Optional[str]], Optional[str]] = field(
        default_factory=dict, compare=False, repr=False
    )
    written: set[str] = field(default_factory=set, compare=False, repr=False)
    resolved: dict[tuple[str, Optional[str]], Optional[str]] = field(default_factory=dict, compare=False, repr=False)
    budget: _ScanBudget = field(default_factory=_ScanBudget, compare=False, repr=False)
    created: set[str] = field(default_factory=set, compare=False, repr=False)
    recreated: set[str] = field(default_factory=set, compare=False, repr=False)  # created again after a target
    filed: set[str] = field(default_factory=set, compare=False, repr=False)  # places a command may have made a file at

    @classmethod
    def start(cls, base_cwd: str) -> "_TrackedDirs":
        return cls(base_cwd, frozenset({base_cwd}), frozenset({base_cwd}), frozenset({base_cwd}))

    def followed_after(self, target: Optional[str]) -> Optional[str]:
        """Where the followed directory is after a move to `target` (_resolve_cd_target, a file-system
        round trip per path segment on Windows), asked once per (target, directory) in this scan."""
        key = (target, self.followed)
        if key not in self.moves:
            self.budget.charge(_RESOLUTION_COST)
            self.moves[key] = _resolve_cd_target(target, self.followed)
        return self.moves[key]

    def resolve(self, raw: str, cwd: Optional[str]) -> Optional[str]:
        """_resolve_ps_target, asked once per (target, directory) in this scan: the same target is resolved
        against the same directory many times while the shell may be in several directories, and the file
        system does not change while a command is scanned. A round trip costs the budget _RESOLUTION_COST,
        a kept answer one unit."""
        key = (raw, cwd)
        if key in self.resolved:
            self.budget.charge()
            return self.resolved[key]
        self.budget.charge(_RESOLUTION_COST)
        answer = _resolve_ps_target(raw, cwd)
        self.resolved[key] = answer
        return answer

    def moved_to(
        self, followed: Optional[str], possible: Iterable[Optional[str]], confirmed: Iterable[str] = ()
    ) -> "_TrackedDirs":
        """The state after a move: `possible` plus `followed`, capped at _MAX_TRACKED_DIRECTORIES — past the
        cap the followed directory and the unknown one (None, when it is there) stay in any case, then the
        directories confirmed to exist, shortest first, then the shortest of the rest; dropping any marks
        the state `capped` for good. `seen` grows by everything that was possible, `confirmed` by what
        this move confirmed."""
        merged = frozenset(possible) | {followed}
        confirmed_dirs = self.confirmed | frozenset(confirmed)
        capped = self.capped
        if len(merged) > _MAX_TRACKED_DIRECTORIES:
            pinned = frozenset({followed}) | (merged & frozenset({None}))
            rest = sorted(
                (p for p in merged if p not in pinned), key=lambda p: (p not in confirmed_dirs, len(p), p)
            )
            merged = pinned | frozenset(rest[:_MAX_TRACKED_DIRECTORIES - len(pinned)])
            capped = True
        return _TrackedDirs(
            followed, merged, self.seen | merged, confirmed_dirs, capped,
            self.known, self.moves, self.written, self.resolved, self.budget, self.created, self.recreated,
            self.filed,
        )

    def note_written(self, targets: Iterable[str]) -> None:
        """Remember the places the absolute targets among `targets` name (is_written)."""
        for target in targets:
            key = _place_key(target)
            if key is not None:
                self.written.add(key)
                if self.recreated:  # a removal after the creation wins again
                    self.recreated.difference_update([place for place in self.recreated if _place_at_or_below(place, key)])

    def note_created(self, raws: Iterable[str], parents: bool) -> None:
        """Remember the places a statement that certainly runs and creates the directories `raws` makes in each
        directory the shell may be in (is_created): those among them _directory_creatable accepts. One a target
        named before (a removal, a move) is made again then: it exists (is_written leaves it out)."""
        made = _creation_keys(list(raws), parents, self.possible, self.is_created, _to_native_path)
        self.created.update(made)
        # A place a command made a file at (a move or copy to it, a redirection, `Set-Content`) is not made again:
        # the creation fails there and a move after it stays where it was.
        self.recreated.update(key for key in made if key in self.written and key not in self.filed)

    def note_filed(self, targets: Iterable[str], removal: bool = False) -> None:
        """The absolute `targets` of one statement: places it may have made a file at, or (`removal`) took away, so
        that an earlier file there no longer stands in the way of a creation."""
        for target in targets:
            key = _place_key(target)
            if key is not None:
                self.filed.discard(key) if removal else self.filed.add(key)

    def is_created(self, directory: str) -> bool:
        """True when `directory` (an absolute native path) is a place a creation noted (note_created) makes, or a
        parent of one: it counts as existing for a move there, unless is_written says it is taken away again."""
        if not self.created:
            return False
        key = os.path.normcase(os.path.normpath(directory))
        prefix = key.rstrip("\\/") + os.sep
        return any(made == key or made.startswith(prefix) for made in self.created)

    def is_written(self, directory: str) -> bool:
        """True when `directory` (an absolute native path) is at or below a place a target collected so far
        names: a removal, a move or a copy earlier in the same command may have taken it away or changed it,
        so a move there may fail and the shell stay where it was — the directory counts as missing then
        (_follow_cd keeps the old directory next to the new one). Not so for a place a certain creation made again
        after that (note_created): it exists, what lies below it does not."""
        key = os.path.normcase(os.path.normpath(directory))
        made_again = key in self.recreated
        while True:
            if key in self.written and not made_again:
                return True
            made_again = False
            parent = os.path.dirname(key)
            if not parent or parent == key:
                return False
            key = parent


def _follow_cd(statement: list[str], tracked: _TrackedDirs) -> Optional[_TrackedDirs]:
    """What a statement does to the directories the shell may be in: the state after it, or None when it moves
    nothing. A move (`cd`, `Set-Location`, `Push-Location`, `pushd`, `chdir`) to a literal directory that exists
    or that a directory-creating statement earlier in the command certainly makes (_TrackedDirs.is_created) — and
    that no target collected earlier in the command names or contains (_TrackedDirs.is_written: a
    removal before the move) — moves each possible directory there; to one that does not exist (an earlier
    statement may create it) or to a dynamic target it keeps the old directory next to the new one (or next
    to unknown), since a failed move is a non-terminating error and the script goes on. `Pop-Location`,
    `popd` and `Set-Location -`/`+` go back to a directory of an earlier statement (or nowhere): every
    directory seen so far is possible again. The followed directory (_TrackedDirs) moves as it always did:
    on cd/sl/Set-Location/Push-Location, whether the target exists or not, `-` and `+` read as names."""
    if not statement:
        return None
    name = _ps_command_name(statement[0])
    if name in _POP_ALIASES:
        return tracked.moved_to(tracked.followed, tracked.possible | tracked.seen)
    if name not in _CD_ALIASES:
        return None
    positionals, values = _ps_split_args(statement[1:])
    target = _target_from_flags(positionals, values, ("path", "literalpath"))
    tracked.budget.charge()
    wildcard = target is not None and not values.get("literalpath") and bool(_PS_WILDCARD_RE.search(target))
    if wildcard:
        # PowerShell resolves the pattern itself: the shell may be in any directory it names now, or still in the
        # old one (a move that fails, or one that matches several, goes on); a pattern that names none (or too many
        # to follow) leaves the directory unknown next to the old one.
        found = _wildcard_directories(target, tracked.followed, tracked.budget)
        followed = (found[0] if found else None) if name in _CD_ALIASES_FOLLOWED else tracked.followed
        possible_wild: set[Optional[str]] = set()
        for cwd in tracked.possible:
            tracked.budget.charge()
            matches = _wildcard_directories(target, cwd, tracked.budget)
            possible_wild.add(cwd)
            possible_wild.update(matches if matches else (None,))
        return tracked.moved_to(followed, possible_wild)
    followed = tracked.followed_after(target) if name in _CD_ALIASES_FOLLOWED else tracked.followed
    if target in ("-", "+"):
        return tracked.moved_to(followed, tracked.possible | tracked.seen)
    possible: set[Optional[str]] = set()
    confirmed: set[str] = set()
    for cwd in tracked.possible:
        tracked.budget.charge()
        joined = _join_directory(target, cwd)
        if joined is None:
            possible.update((cwd, None))
        elif (
            (_directory_exists(joined, tracked.known) or tracked.is_created(joined)) and not tracked.is_written(joined)
        ):
            possible.add(joined)
            confirmed.add(joined)
        else:
            possible.update((cwd, joined))
    return tracked.moved_to(followed, possible, confirmed)


# `${C:\dir\file} = value`: a variable named like a path on a one-letter drive. An assignment to a name with a
# provider drive writes to the provider (the file here), as `$env:X = 1` sets an environment variable; the drive part
# is read as a path. Only one-letter drives count: `${env:X}` and `${function:f}` name other providers, and a drive
# made by New-PSDrive is not seen. The type literal in front (`[string]`) is allowed, and the operator may be glued to
# the name (`${C:\f}='x'`, `${C:\f}+='x'`).
_PS_BRACED_DRIVE_RE = re.compile(
    r"^(?:\[[\w.]+\])?\$\{([A-Za-z]):([^}]+)\}((?:[-+*/%]?=(?!=)).*)?$", re.DOTALL
)
_PS_ASSIGN_OPERATORS = frozenset({"=", "+=", "-=", "*=", "/=", "%="})


def _braced_drive_assignment_target(words: list[str]) -> Optional[str]:
    """The path a statement `${X:path} = value` (also `+=` and the other assignment operators, a glued operator, a
    type literal in front, any `$name =` in front of it) assigns to, as `X:path`; None for anything else. The name
    is one word unless it holds a space, then the words up to the one that closes the brace are joined (blanks
    collapse to one). A name that is only read (`Write-Output ${C:\\f}`) is no assignment."""
    index = 0
    while len(words) - index >= 3 and words[index + 1] == "=" and _PS_ASSIGN_VAR_RE.match(words[index]):
        index += 2
    if index >= len(words):
        return None
    head = words[index]
    end = index + 1
    if "${" in head and "}" not in head:
        # The end is looked for first and the name joined once: joining word by word copies the text again with every
        # word (a name that is never closed, followed by many words, would cost time quadratic in its length).
        while end < len(words) and "}" not in words[end]:
            end += 1
        end = min(end + 1, len(words))
        head = " ".join(words[index:end])
    match = _PS_BRACED_DRIVE_RE.match(head)
    if match is None:
        return None
    if match.group(3) is None and not (end < len(words) and words[end] in _PS_ASSIGN_OPERATORS):
        return None
    return f"{match.group(1)}:{match.group(2)}"


class _PsTargets(set):
    """A set of write targets that also knows which of its members come only from a call of a read-only program
    (`read_only`, see _read_call_words): the over-inclusive `broad` candidates `reads_free` takes out. A member is
    read-only while every source that added it is such a call; any other add (add, update, |=) makes it an ordinary
    member for good, whatever the order. update() keeps the marks of another _PsTargets (a nested scan).

    `literal` names the members that come only from a path the cmdlet takes literally: the argument of `-LiteralPath`
    (_literal_path_argument) and a string literal of `python -c` / `node -e` code (_inline_sink_targets). A
    member stays literal while every source that added it is such a path; any other add (a `-Path` word, a
    redirection, a native program) makes it an ordinary member for good, whatever the order. The worker write
    scope reads a literal member as the one path it names, no wildcard (checks/write_scope.py).

    `via_path_cmdlet` names the members that come only from the `-Path` or positional target of a cmdlet that also
    takes `-LiteralPath` (_literal_path_argument): the refusal text may point to `-LiteralPath` for those and for
    no other member. It follows the same rule as `literal`."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.read_only: set[str] = set()
        self.literal: set[str] = set()
        self.via_path_cmdlet: set[str] = set()

    def add(self, item: str) -> None:
        self.read_only.discard(item)
        self.literal.discard(item)
        self.via_path_cmdlet.discard(item)
        super().add(item)

    def add_read_only(self, item: str) -> None:
        """Add `item` as a candidate that only a read call names; it stays as it is when another source has it."""
        self.literal.discard(item)
        self.via_path_cmdlet.discard(item)
        if item not in self:
            self.read_only.add(item)
            super().add(item)

    def add_literal(self, item: str) -> None:
        """Add `item` as a path a call names literally; a member another source already has stays as it is, except
        that a read-only mark goes: a literal source writes, so the member is no longer one only a read call names."""
        was_read_only = item in self.read_only
        self.read_only.discard(item)
        if item not in self or was_read_only:
            self.literal.add(item)
            super().add(item)

    def add_via_path_cmdlet(self, item: str) -> None:
        """Add `item` as the `-Path` or positional target of a cmdlet that takes `-LiteralPath` too; a member another
        source already has stays as it is, except that a read-only mark goes (this source writes) and a literal mark
        goes (a `-Path` word is read as a wildcard)."""
        reopened = item in self.read_only or item in self.literal
        self.read_only.discard(item)
        self.literal.discard(item)
        if item not in self or reopened:
            self.via_path_cmdlet.add(item)
            super().add(item)

    def update(self, *others: Any) -> None:
        for other in others:
            marks = getattr(other, "read_only", ())
            literal = getattr(other, "literal", ())
            via = getattr(other, "via_path_cmdlet", ())
            for item in other:
                if item in marks:
                    self.add_read_only(item)
                elif item in literal:
                    self.add_literal(item)
                elif item in via:
                    self.add_via_path_cmdlet(item)
                else:
                    self.add(item)

    def __ior__(self, other: Any) -> "_PsTargets":
        self.update(other)
        return self


def _flush_ps_statement(
    words: list[str], redirect_targets: list[str], tracked: _TrackedDirs, base_cwd: str,
    git_writes: frozenset, result: _PsTargets, broad: bool, depth: int, creation_certain: bool = False,
) -> None:
    """Handle one statement (its words and any redirection targets collected for it) and add every write
    target it names to `result`. The statement is read once; each relative target is resolved against every
    directory the shell may be in (`tracked.possible`, None = unknown, see _TrackedDirs). A nested PowerShell
    scan (`pwsh -c`, `cmd /c`) runs once, from the tracked set itself; a nested Bash scan (`bash -c`) once per
    distinct directory (the Bash scanner takes one). A directory change is followed by the caller (_follow_cd).
    `creation_certain` says that the statement runs for sure (the caller's reading), so a directory it creates
    is noted for a later move there (_TrackedDirs.note_created).
    See the module docstring for which cmdlets/constructs are recognized, and for what `broad`/`depth` do."""
    cwds = tracked.possible

    def _read_nested_ps(inner: Optional[str]) -> None:
        """The text a nested `pwsh -c` (or `cmd /c`, or the code of a `Start-Process pwsh`) runs, scanned once with
        this same scanner from the whole tracked set."""
        if inner is not None and depth >= _PS_MAX_SCAN_DEPTH:
            result.add(_unplaced_target(_TOO_DEEP))
        elif inner is not None:
            inner_targets = _powershell_write_targets(inner, base_cwd, git_writes, broad, depth + 1, tracked)
            if inner_targets is None:
                # Not evaluable (Invoke-Expression, an open quote): where it writes is unknown. It stays one
                # dynamic target holding the inner text, which the checks refuse by that text (the guard of
                # the template's own files) or by definition (the worker write scope), never a silent pass.
                result.add(f"$(nested command: {inner})")
            else:
                result.update(inner_targets)

    for raw in redirect_targets:
        resolved_targets = _resolve_ps_targets(raw, tracked)
        result.update(resolved_targets)
        tracked.note_filed(resolved_targets)
    braced = _braced_drive_assignment_target(words)
    if braced is not None:
        resolved_targets = _resolve_ps_targets(braced, tracked)
        result.update(resolved_targets)
        tracked.note_filed(resolved_targets)
    words, assigned_candidates = _strip_program_assignment(_strip_literal_call(words))
    if words:
        name = _ps_command_name(words[0])
        args = words[1:]
        if name in _CD_ALIASES or name in _POP_ALIASES:
            pass  # moves the tracked directories: _scan_ps_tokens does that for every statement (_follow_cd)
        elif name == "git":
            _add_resolved_pairs(_git_targets(args, cwds, git_writes), result, tracked)
        elif name in ("bash", "sh"):
            inner = _extract_dash_c(args)
            if inner is not None:
                for where in _effective_bases(cwds, base_cwd):
                    tracked.budget.charge()
                    _add_resolved_pairs(_bash_write_targets(inner, where, git_writes), result, tracked)
        elif name in _CMD_NAMES or name in _PS_INTERP_NAMES:
            # cmd.exe's own quoting/variable syntax is not identical to PowerShell's, but its
            # redirect operators and backslash-as-separator convention are — much closer to this
            # module's own tokenizer than to Bash's (which reads "\x" as an escaped "x", silently
            # corrupting a Windows path; 2026-09-23 review fix). Recursed with this same scanner
            # for both, not shell_targets' Bash one — once, from the whole tracked set.
            _read_nested_ps(_extract_cmd_c(args) if name in _CMD_NAMES else _extract_ps_command_flag(args))
        elif name == "wsl":
            # `wsl [options] [--] <command line>`: the line runs inside WSL and is read by the Bash
            # scanner (shell_targets._wsl_targets), where `/mnt/<x>/...` is drive <X>:; the words are
            # PowerShell's, their quoting already applied.
            _add_resolved_pairs(_wsl_targets([str(arg) for arg in args], cwds, git_writes, depth), result, tracked)
        elif name in _NATIVE_WRITERS:
            _add_resolved_pairs(
                _simple_command_targets([name] + [str(arg) for arg in args], cwds, git_writes, depth)[0],
                result, tracked,
            )
            if name in _WEB_ALIASES and not words[0].lower().endswith(".exe"):
                # Windows PowerShell 5.1: `curl` and `wget` are aliases of Invoke-WebRequest, whose `-OutFile`
                # (also abbreviated: `-Out`) names the file. The reading of the program above stays as well.
                for raw in _cmdlet_targets("invoke-webrequest", _expand_outfile_flag(args)):
                    result.update(_resolve_ps_targets(raw, tracked))
        else:
            creation = _ps_directory_creation(name, args)
            kind = _ALIASES.get(name)
            destination = _target_destination(*_ps_split_args(args)) if kind == "move" else None
            literal_raw = _literal_path_argument(name, args)
            path_cmdlet = kind in ("path_target", "outfile")
            for raw in _cmdlet_targets(name, args):
                if creation is not None and raw in creation[0]:
                    result.update(_resolve_ps_targets(raw, tracked, note=False))  # making a directory takes nothing away
                else:
                    resolved_targets = _resolve_ps_targets(raw, tracked)
                    if raw == literal_raw and not _is_dynamic_target(raw):
                        for item in resolved_targets:  # the argument of -LiteralPath: no wildcard (_PsTargets.literal)
                            if _is_dynamic_target(item) or _is_unplaced_target(item):
                                result.add(item)
                            else:
                                result.add_literal(item)
                    elif path_cmdlet:
                        for item in resolved_targets:  # the -Path target of a cmdlet that has -LiteralPath too
                            if _is_dynamic_target(item) or _is_unplaced_target(item):
                                result.add(item)
                            else:
                                result.add_via_path_cmdlet(item)
                    else:
                        result.update(resolved_targets)
                    # What the statement may have made a file at, and what it took away (a move takes its sources).
                    tracked.note_filed(resolved_targets, removal=kind == "all_operands" or (kind == "move" and raw != destination))
            if creation is not None and creation_certain:
                tracked.note_created(creation[0], creation[1])
            # The code a `Start-Process pwsh -ArgumentList '-c', '<code>'` hands to the child shell: read like `pwsh -c`.
            _read_nested_ps(_start_process_pwsh_code(words))
        if broad:
            # The candidates of a read call only (_read_call_words) are marked, so `reads_free` can take them out
            # of the one reading later (_powershell_write_targets); the same text from any other word stays.
            kept = {raw.strip() for raw in _broad_guard_candidates(words, True)}
            for raw in _broad_guard_candidates(words):
                candidate = raw.strip()
                if candidate and not _ps_is_ignorable(candidate):
                    if candidate in kept:
                        result.add(candidate)
                    else:
                        result.add_read_only(candidate)
            for raw in assigned_candidates:
                candidate = raw.strip()
                if candidate and not _ps_is_ignorable(candidate):
                    result.add(candidate)
    joined = " ".join(words + redirect_targets)
    for pattern in (_IO_FILE_WRITE_RE, _IO_FILE_COPY_MOVE_RE, _IO_MOVE_SOURCE_RE, _IO_STREAMWRITER_RE):
        for match in pattern.finditer(joined):
            result.update(_resolve_ps_targets(match.group(1).strip(), tracked))
    for raw in _ps_io_call_targets(" ".join(getattr(word, "raw", word) for word in words + redirect_targets)):
        result.update(_resolve_ps_targets(raw, tracked))


# The commands that define an alias (`Set-Alias cat Set-Content`).
_PS_ALIAS_DEFINERS = frozenset({"set-alias", "sal", "new-alias", "nal"})
# The parameters of those commands that take a value; every other `-Flag` is a switch.
_PS_ALIAS_PARAMETERS = ("name", "value", "scope", "option", "description")

def _ps_head_index(words: list[str], budget: _ScanBudget) -> int:
    """The index of the word that names the command of a statement: the first word, or the one behind a call
    operator in front of a literal program (_is_literal_program) and behind any `$name =` assignments, each of
    those steps charged to `budget`. Past the end of `words` when there is none."""
    index = 0
    count = len(words)
    while True:
        if index + 1 < count and words[index] == "&" and _is_literal_program(words[index + 1]):
            return index + 1
        if count - index >= 3 and words[index + 1] == "=" and _PS_ASSIGN_VAR_RE.match(words[index]):
            budget.charge()
            index += 2
            continue
        return index


def _ps_alias_definition(words: list[str], budget: _ScanBudget) -> Optional[tuple[str, str]]:
    """(alias name, value) of a statement `Set-Alias|sal|New-Alias|nal [-Name] <name> [-Value] <value> [switches]`,
    in lower case for the name; None for any other statement, and for a name or value that holds no literal command
    word (a variable, an expression, a path)."""
    index = _ps_head_index(words, budget)
    if index >= len(words) or _ps_command_name(words[index]) not in _PS_ALIAS_DEFINERS:
        return None
    named: dict[str, str] = {}
    positionals: list[str] = []
    args = words[index + 1:]
    position = 0
    while position < len(args):
        arg = args[position]
        position += 1
        if not (arg.startswith("-") and len(arg) > 1):
            positionals.append(arg)
            continue
        key, colon, value = arg[1:].partition(":")
        parameter = next((p for p in _PS_ALIAS_PARAMETERS if key and p.startswith(key.lower())), None)
        if parameter is None:
            continue  # a switch (-Force, -PassThru, -WhatIf ...)
        if not colon and position < len(args):
            value = args[position]
            position += 1
        named.setdefault(parameter, value)
    positionals.reverse()
    name = named.get("name") or (positionals.pop() if positionals else "")
    value = named.get("value") or (positionals.pop() if positionals else "")
    if not name or not value:
        return None
    if any(char in name for char in "/\\$(){}*?[]") or any(char in value for char in "$(){}*?[]"):
        return None
    return name.lower(), str(value)


def _apply_ps_aliases(
    words: list[str], aliases: dict[str, dict[str, str]], budget: _ScanBudget
) -> list[list[str]]:
    """Every reading of a statement: `words` as written, first, and once with each value an alias defined earlier
    in the same command has stood for at the command word (`Set-Alias cat Set-Content`, then `cat .act/x y` is
    also read as `Set-Content .act/x y`), also behind a call operator and `$name =`. `aliases` holds every value a
    name was given, none replaced: a definition may not take effect (`-WhatIf`, a name that exists and is
    read-only, a later `New-Alias` of a name that is taken), and the text does not show which. An alias of an alias
    is followed, for each of its values; a loop adds nothing. Each value charges `budget`. `[words]` when no alias
    applies. Every consumer of the statement takes every reading, so what the name as written does is never hidden
    by an alias."""
    if not aliases or not words:
        return [words]
    index = _ps_head_index(words, budget)
    if index >= len(words) or "/" in words[index] or "\\" in words[index]:
        return [words]
    readings = [words]
    seen = {words[index].lower()}
    pending = [words[index].lower()]
    while pending:
        for key, value in aliases.get(pending.pop(), {}).items():
            budget.charge(1 + len(words) // 50)  # a reading copies the words
            if key not in seen:
                seen.add(key)
                pending.append(key)
                readings.append([*words[:index], value, *words[index + 1:]])
    return readings


def _merge_moves(stays: _TrackedDirs, moves: list[_TrackedDirs], readings: int) -> _TrackedDirs:
    """The directories the shell may be in after a statement that has several readings (_apply_ps_aliases), where
    `moves` are the states the readings that move it lead to (_follow_cd) and `stays` the state before it: the
    union of them, and the state before it as well when a reading does not move at all. The followed directory is
    that of the first reading that moves."""
    states = [*moves, stays] if len(moves) < readings else moves
    if len(states) == 1:
        return states[0]
    base = next((state for state in states if state.capped), states[0])
    return base.moved_to(
        moves[0].followed,
        frozenset().union(*(state.possible for state in states)),
        frozenset().union(*(state.confirmed for state in states)),
    )


def _scan_ps_tokens(
    tokens: list[_Token], base_cwd: str, git_writes: frozenset, broad: bool, depth: int,
    start: Optional[_TrackedDirs] = None, inline: Optional[_InlineSink] = None,
) -> _PsTargets:
    """The write targets of a tokenized command, every statement read once against the directories the shell
    may be in (_follow_cd, from `start` or `base_cwd` alone) — see _flush_ps_statement. With `inline`, the
    same walk also collects the path literals of inline interpreter code (_collect_ps_inline), so both
    readings follow the directory changes the same way. An alias a statement defines (`Set-Alias cat
    Set-Content`) counts for the statements after it in this scan only (_apply_ps_aliases): not for a nested
    scan, and not for one before it. Raises _ScanLimit once the scan's budget is used up."""
    result = _PsTargets()
    tracked = start if start is not None else _TrackedDirs.start(base_cwd)
    # lower-cased alias name -> every value it has been given in this scan, by lower-cased value
    aliases: dict[str, dict[str, str]] = {}
    words: list[str] = []
    redirect_targets: list[str] = []
    piped: list[str] = []  # the literal texts the previous stage of a pipeline sends down, one per reading
    # A directory-creating statement is certain to run (and so to have made its directory) when it starts the
    # command or follows `;` or a line break, at the top level, in a command without a script block or a
    # construct whose body may not run.
    creation_stream_ok = depth == 0 and not any(
        "{" in text or "}" in text or (not is_op and text.lower() in _PS_CREATION_UNSAFE_WORDS) for text, is_op in tokens
    )
    previous_op: Optional[str] = None
    index = 0
    n = len(tokens)
    while True:
        at_end = index >= n
        text, is_op = tokens[index] if not at_end else ("", True)
        if not at_end and not is_op:
            words.append(text)
            index += 1
            continue
        if not at_end and text in _PS_REDIRECT_OPS:
            if index + 1 < n and not tokens[index + 1][1]:
                redirect_targets.append(tokens[index + 1][0])
                index += 2
            else:
                index += 1
            continue
        produced: list[str] = []
        if words or redirect_targets:
            tracked.budget.charge()
            # One rule for an alias: the statement is read as written and once with every value its command word has
            # had as an alias (_apply_ps_aliases), and every consumer takes every reading, so no definition that
            # fails or does not apply, and no later one, hides what the name as written does.
            readings = _apply_ps_aliases(words, aliases, tracked.budget)
            certain = creation_stream_ok and previous_op in (None, ";", "\n") and len(readings) == 1
            moves: list[_TrackedDirs] = []
            defined: list[tuple[str, str]] = []
            for number, reading in enumerate(readings):
                if number:
                    tracked.budget.charge()
                statement = _strip_literal_call(reading)
                for text_piped in piped:
                    result.update(_piped_script_targets(
                        text_piped, statement, tracked, base_cwd, git_writes, broad, depth))
                _flush_ps_statement(
                    reading, redirect_targets, tracked, base_cwd, git_writes, result, broad, depth, certain,
                )
                if inline is not None and statement:
                    _collect_ps_inline(statement, piped, tracked, inline)
                moved = _follow_cd(_strip_program_assignment(statement)[0], tracked)
                if moved is not None:
                    moves.append(moved)
                definition = _ps_alias_definition(reading, tracked.budget)
                if definition is not None:
                    defined.append(definition)
                literal = _ps_literal_output(statement)
                if literal is not None and literal not in produced:
                    produced.append(literal)
            if moves:
                tracked = _merge_moves(tracked, moves, len(readings))
            for alias_name, alias_value in defined:
                aliases.setdefault(alias_name, {}).setdefault(alias_value.lower(), alias_value)
            words = []
            redirect_targets = []
        if at_end:
            return result
        piped = produced if text == "|" else []
        previous_op = text
        index += 1


def _piped_script_targets(
    piped: str, statement: list[str], tracked: _TrackedDirs, base_cwd: str, git_writes: frozenset, broad: bool,
    depth: int,
) -> set[str]:
    """The write targets of a text a pipeline sends into a shell that runs it as its script: `powershell`
    or `pwsh` reading standard input (`'cmd' | powershell -`, a here-string piped in), `bash` or `sh` doing
    so (`'cmd' | bash`). The text is read like the one behind `-Command` — a PowerShell script once, from the
    tracked set, a Bash script once per directory; a text that cannot be evaluated that way (Invoke-Expression
    in it, an unterminated quote) counts with its raw redirections. Empty for any other receiver."""
    if not statement:
        return set()
    name = _ps_command_name(statement[0])
    if name in _PS_INTERP_NAMES and _ps_reads_stdin(statement[1:]):
        if depth >= _PS_MAX_SCAN_DEPTH:
            return {*_ps_raw_redirect_targets(piped), _unplaced_target(_TOO_DEEP)}
        found = _powershell_write_targets(piped, base_cwd, git_writes, broad, depth + 1, tracked)
        return set(_ps_raw_redirect_targets(piped)) if found is None else found
    if name in ("bash", "sh") and _reads_script_from_stdin(statement):
        result: set[str] = set()
        for where in _effective_bases(tracked.possible, base_cwd):
            tracked.budget.charge()
            _add_resolved_pairs(_bash_write_targets(piped, where, git_writes), result, tracked)
        return result
    return set()


def _ps_raw_redirect_targets(command: str) -> set[str]:
    """Coarse last resort for a command _powershell_write_targets returned None for (an
    unterminated quote/here-string, Invoke-Expression/iex): every word right after a redirect-style
    operator anywhere in the raw text, quotes stripped off its ends — the PowerShell twin of
    shell_targets._raw_redirect_targets, over-inclusive by design. Used by checks/write_scope.py's
    own None fallback (check 1c stays "the same way as the Bash fallback" — checks/write_guard.py's check 1
    instead searches the whole raw command text directly, see this module's docstring)."""
    return {match.group(1).strip("'\"") for match in _PS_RAW_REDIRECT_RE.finditer(command)}


def _collect_ps_inline(
    statement: list[str], piped: list[str], tracked: _TrackedDirs, sink: _InlineSink
) -> None:
    """The path literals of one statement's inline interpreter code (`python -c '<code>'`, `node -e "..."`, a
    literal piped into `python -` / `python` / `node`, `piped` holding the literal each reading of the statement
    before the pipe sends), each once per directory the statement may run in
    (`tracked.possible`), appended to `sink.found`; a relative one also as the target no check may place once
    a tracked directory was dropped at the cap. A failure of the reader is noted in `sink.failed` when the
    sink swallows (the walk goes on, the caller reports one dynamic target), else it propagates. A call can
    start more than once in a statement: the scanner reads a `{ }` body as part of one statement, so the calls
    in a loop or script block are found too (_inline_call_starts)."""
    for start, program in _inline_call_starts(statement):
        language = _inline_code.interpreter_language(_ps_command_name(program))
        if language is None:
            continue
        kind, code = _inline_code.code_source(language, statement[start + 1:])
        codes: list[str] = []
        if kind == _inline_code.SOURCE_STDIN:
            codes = list(piped) if start == 0 else []  # one text per reading of the statement before the pipe
        elif kind == _inline_code.SOURCE_CODE and code is not None:
            codes = [_unwrap_here_string(code)]
        for code in codes:
            reader = _inline_code.write_targets
            try:
                if kind == _inline_code.SOURCE_CODE and (start > 0 or program != statement[0]):
                    paths = _read_with_glued_closers(reader, language, code)
                else:
                    paths = list(reader(language, code))
            except Exception:  # noqa: BLE001 - the fail-closed path: a crash of the reader ends as one dynamic target, never as an allow
                if not sink.swallow:
                    raise
                sink.failed = True
                return
            cwds = sorted(tracked.possible, key=lambda cwd: (cwd is None, cwd or ""))
            for path in paths:
                tracked.budget.charge()
                sink.found.extend((path, cwd, language) for cwd in cwds)
                if tracked.capped and not _is_dynamic_target(path) and not _is_absolute_target(path):
                    sink.found.append((_unplaced_target(_LOST_DIRECTORY), None, language))


def _read_with_glued_closers(reader: Callable[[str, str], Iterable[str]], language: str, code: str) -> list[str]:
    """The paths the inline code of a call inside `{ }` or `( )` writes. The tokenizer glues the closing `}` or `)`
    to a quoted code word (`{python -c "..."}` is one word `...}`), and the text cannot tell that closer from one
    the code itself ends with, so the code is read as it stands and with up to three trailing closers cut; the
    paths of all readings are joined. A reading that could not place a write (an unplaced target) only counts when
    no other reading found a path, and a crash only when no reading succeeded: a cut that does not belong to the
    code breaks it, the one that does makes it readable."""
    variants = [code]
    for _ in range(3):
        if not variants[-1].endswith((")", "}")):
            break
        variants.append(variants[-1][:-1])
    found: list[str] = []
    unplaced: list[str] = []
    failure: Optional[Exception] = None
    read_any = False
    for variant in variants:
        try:
            paths = list(reader(language, variant))
        except Exception as error:  # noqa: BLE001 - a cut that breaks the code; judged after all readings
            failure = error
            continue
        read_any = True
        found.extend(path for path in paths if not _is_unplaced_target(path))
        unplaced.extend(path for path in paths if _is_unplaced_target(path))
    if not read_any and failure is not None:
        raise failure
    return list(dict.fromkeys(found or unplaced))


# What may stand in front of a program word that starts a call inside a statement: `{`, `(`, `$(`, `@(`.
_PS_CALL_OPENER_RE = re.compile(r"^(?:\$\(|@\(|[{(])+")


def _inline_call_starts(statement: list[str]) -> list[tuple[int, str]]:
    """(index, program word) of every place a call can start in a statement: its first word and, in a body the
    scanner reads as part of the statement, the word after `{`, `(`, `$(`, `&`, `.` or the `=` of an
    assignment, or a word that carries such an opener itself (`{python`, `$(python`) — the opener cut off."""
    starts: list[tuple[int, str]] = []
    for index, word in enumerate(statement):
        bare = _PS_CALL_OPENER_RE.sub("", word)
        if index == 0 or bare != word or statement[index - 1].endswith(("{", "(")) or statement[index - 1] in ("&", ".", "="):
            starts.append((index, bare))
    return starts


def _inline_sink_targets(sink: _InlineSink, base_cwd: str, command: str, tracked: _TrackedDirs) -> set[str]:
    """The files the inline interpreter code of a scanned command writes, from what the walk put into `sink`,
    resolved like any other target; a rooted path without a drive takes the drive of the directory the program
    runs in on Windows, as the interpreter reads it. A failure of the reader is no silent allow: the command text
    comes back as one dynamic target (`$(inline code: ...)`), which the worker write scope refuses and which the
    guard of the template's own files reads by its text."""
    if sink.failed:
        return {f"$(inline code: {command})"}
    found: set[str] = set()
    for path, cwd, _language in sink.found:
        if sys.platform == "win32" and path.startswith(("/", "\\")) and path[1:2] not in ("/", "\\"):
            drive = Path(cwd if cwd is not None else base_cwd).drive
            path = f"{drive}{path}" if drive else path
        resolved = tracked.resolve(path, cwd)
        if resolved:
            found.add(str(resolved))
    tracked.note_written(found)
    return found


def _powershell_write_targets(
    command: str, base_cwd: str, git_writes: frozenset = _GIT_WRITES_WORKER_SCOPE,
    broad: bool = False, depth: int = 0, start: Optional[_TrackedDirs] = None, reads_free: bool = False,
) -> Optional[set[str]]:
    """The paths a PowerShell command writes to, each already resolved to an absolute forward-slash
    path where possible (see the module docstring for what an unresolved entry looks like instead),
    or None when the command is not safely evaluable this way at all (Invoke-Expression/iex, an
    unterminated quote or here-string) — see the module docstring for what each caller does then.
    `git_writes` is the same choice of git subcommands shell_targets._bash_write_targets takes
    (_GIT_WRITES_TEMPLATE_GUARD for check 1, _GIT_WRITES_WORKER_SCOPE for check 1c); `broad` and
    `depth` are documented in the module docstring's `broad` paragraph, `reads_free` in its paragraph of that name:
    without it the answer is a _PsTargets (the set, plus `read_only`, the members only a read call names, empty
    when `reads_free` does not apply to the command), with it a plain set without those members.
    `start` is given by a nested
    scan only (`pwsh -c`, a script piped into `pwsh`): the command then starts from the directories the
    outer one may be in and shares its budget, and a crash or the end of the budget goes up to the top-level
    scan, which answers for the whole command: None for a crash (the caller's own fallback), the one target
    no check may place (_unplaced_target) once the budget is used up — a command no one writes by hand is
    refused rather than checked only in part. A `bash -c` text inside the
    command is scanned by shell_targets._bash_write_targets, which drops an rsync destination on another
    machine only while the PowerShell line as a whole is nothing but one rsync call with plain words
    (`$env:RSYNC_RSH = ...; bash -c 'rsync ...'` keeps the destination a local path): the flag
    shell_targets._RSYNC_ENV_NAMED is set here for the whole scan, a True from an outer scan kept."""
    nested = start is not None
    previous_named = _shell_targets._RSYNC_ENV_NAMED
    _shell_targets._RSYNC_ENV_NAMED = bool(previous_named) or _shell_targets._names_rsync_variable(command)
    try:
        tokens = _ps_tokens(command)
        if tokens is None or _uses_invoke_expression(tokens):
            return None
        tracked = start if start is not None else _TrackedDirs.start(base_cwd)
        sink = _InlineSink(swallow=True) if _inline_code.mentions_interpreter(command) else None
        result = _scan_ps_tokens(tokens, base_cwd, git_writes, broad, depth, tracked, sink)
        if sink is not None:
            for item in _inline_sink_targets(sink, base_cwd, command, tracked):
                # A string literal of `python -c` / `node -e` code is the one path it names (_PsTargets.literal);
                # a failed reader, a dynamic or an unplaced target stays an ordinary member.
                if sink.failed or _is_dynamic_target(item) or _is_unplaced_target(item):
                    result.add(item)
                else:
                    result.add_literal(item)
        # The candidates of a read call stay marked only where `reads_free` may apply to this command; a command
        # it is off for (_ps_reads_free_off) hands its read-call candidates on as ordinary targets.
        if result.read_only and not (broad and not _ps_reads_free_off(command, tokens)):
            result.read_only.clear()
        if reads_free:
            return set(result - result.read_only)
        return result
    except _ScanLimit as limit:
        if nested:
            raise
        return {_unplaced_target(str(limit))}
    except Exception:
        # A bug in this scanner must never turn into a silent allow (dispatch.py's docstring,
        # "when in doubt, deny"): None makes the caller fall back to its own raw-text search.
        if nested:
            raise
        return None
    finally:
        _shell_targets._RSYNC_ENV_NAMED = previous_named


def _unwrap_here_string(word: str) -> str:
    """The text of a here-string word (`@'`, a line break, the body, a line break, `'@`) without its
    markers; any other word comes back as it is."""
    if not _is_here_string_word(word) or len(word) < 4:
        return word
    inner = word[2:-2].replace("\r\n", "\n")
    newline = inner.find("\n")
    body = inner[newline + 1:] if newline >= 0 else inner
    return body.rstrip(" \t").removesuffix("\n")


def _ps_literal_output(words: list[str]) -> Optional[str]:
    """The text a PowerShell statement sends down the pipeline when it is literally known: a lone string
    or here-string, or `echo`/`Write-Output` with literal arguments. Quoting is gone from the words, so a
    lone word that is really a command name counts as text too, which holds no write call anyway."""
    if not words:
        return None
    if len(words) == 1:
        return _unwrap_here_string(words[0])
    if _ps_command_name(words[0]) in ("echo", "write-output"):
        return " ".join(_unwrap_here_string(word) for word in words[1:])
    return None


def _scan_ps_inline(
    tokens: list[_Token], base_cwd: str, start: Optional[_TrackedDirs] = None
) -> list[_PsInlineTarget]:
    """The path literals of inline interpreter code in a tokenized command, collected by the one walk of the
    statements (_scan_ps_tokens with an _InlineSink, from `start` or `base_cwd` alone): `python -c '<code>'`,
    `node -e "..."`, and a literal piped into `python -` / `python` / `node`. A literal comes once per directory
    it may run in. A failure of the reader propagates (the worker write scope reports it)."""
    sink = _InlineSink()
    tracked = start if start is not None else _TrackedDirs.start(base_cwd)
    _scan_ps_tokens(tokens, base_cwd, _GIT_WRITES_WORKER_SCOPE, False, 0, tracked, sink)
    return sink.found


def _powershell_inline_code_targets(command: str, base_cwd: str) -> list[_PsInlineTarget]:
    """The PowerShell counterpart of shell_targets._bash_inline_code_targets, for the worker write scope
    only: the path literals that inline interpreter code names next to a write call, each with the
    directory a relative one resolves against (None when a Set-Location target could not be followed)
    and the language. Empty when the command is not safely evaluable (an unterminated quote or
    here-string, Invoke-Expression), is larger than the scan follows (the targets scan refuses it then,
    see _powershell_write_targets) or does not mention an interpreter."""
    if not _inline_code.mentions_interpreter(command):
        return []
    try:
        tokens = _ps_tokens(command)
        if tokens is None or _uses_invoke_expression(tokens):
            return []
        return list(dict.fromkeys(_scan_ps_inline(tokens, base_cwd)))
    except (ValueError, RecursionError, _ScanLimit) as error:
        # What the PowerShell tokenizer and the scan raise on text they cannot read, and the end of the scan's
        # budget: the inline part ends here. Another kind of error is a bug and propagates to the dispatcher.
        _inline_code.report_skipped("PowerShell scan", error)
        return []


# The written-out form of a command (_ps_written_out). It is no reading of the scanner above, which stays the same
# for every caller: check 1 (checks/write_guard.py) alone asks for this text, for every PowerShell command whose
# targets the scanner found (not for one it could not read), and reads it like any other command; when that text
# has targets, they replace those of the command, and that is all the written-out form can change. Two forms are
# written out, each an allow-list; everything else stays:
#   - `$name = <read-only cmdlet> <plain words>` becomes the call alone (`Get-Content .act/x`), which names no
#     target and no candidate;
#   - `& $v args` becomes `& '<literal>' args` when the command sets `$v` once, before the call, to a quoted literal.
# A command has no written-out form when it may give a cmdlet name or a variable another meaning
# (_ps_written_out_off, _ps_computed_command) or when PowerShell may cut it into words and statements another way
# than _ps_tokens does (_ps_reads_differently). A nested `-c` text is a quoted word and is never written out.

# Cmdlets (and their aliases) that only read. Matched against the word as written, lower-cased: a path (`./cat`), a
# quoted word or an escape never counts.
_PS_READ_ONLY_ASSIGNED = frozenset({
    "get-content", "gc", "cat", "type", "get-item", "gi", "get-childitem", "gci", "ls", "dir",
    "select-string", "sls", "test-path", "measure-object",
})
# The variable of a read-only assignment: a plain name, or one with a scope (`$script:x`). Not `$env:x`, `$d:x`,
# `$function:x` or another provider drive: an assignment there writes to the provider.
_PS_READ_ASSIGN_VAR_RE = re.compile(r"^\$(?:(?:global|local|script|private):)?\w+$", re.IGNORECASE)
# Words and text that may define or replace a command, or set a variable under a name the text does not show: the
# alias and function commands and drives, a new drive (`New-PSDrive a Alias ''` reaches the aliases as `a:`), a module
# or a script loaded into the session, the commands that run a text or a script block, the commands and objects
# that get, set, clear or remove a variable (`(gv p?).Value = ...` sets the variable it got), a changed search path.
_PS_WRITTEN_OUT_OFF_RE = re.compile(
    r"(?<![\w-])(?:set-alias|sal|new-alias|nal|import-alias|ipal|remove-alias|ral|alias|function|filter"
    r"|new-psdrive|ndr|mount|import-module|ipmo|using|invoke-command|icm|invoke-expression|iex"
    r"|set-variable|sv|new-variable|nv|clear-variable|clv|remove-variable|rv|get-variable|gv|set)(?![\w-])"
    r"|variable|executioncontext|sessionstate|scriptblock|\.value|\.ps1|env:path",
    re.IGNORECASE,
)
# Quote characters PowerShell accepts next to `'` and `"` (U+2018 to U+201E). The tokenizer reads them as quotes too
# (_PS_SINGLE_QUOTES, _PS_DOUBLE_QUOTES); a command that holds one still gets no written-out form below.
_PS_TYPOGRAPHIC_QUOTES = "‘’‚‛“”„"
_PS_LONE_CR_RE = re.compile(r"\r(?!\n)")
_PS_STATEMENT_SEPARATORS = frozenset({";", "\n", "|", "&&", "||"})
_PS_STREAM_TARGET_RE = re.compile(r"^&\d+$")  # the word behind `2>` in `2>&1`
_PS_DOT_CALL_RE = re.compile(r"""^\.[$'"({@]""")
# The literal a variable is set to, as written: a single-quoted string, or a double-quoted one without `$` or a
# backtick (nothing in it expands). A bare word is none: `$v = python` runs the command `python` and stores its
# output.
_PS_LITERAL_RAW_RE = re.compile(r"""^(?:'[^']*'|"[^"$`]*")$""")
_PS_VAR_RAW_RE = re.compile(r"^\$([A-Za-z0-9_]+)$")
_PS_NAME_RUN_RE = re.compile(r"\w+")
# No variable is written out for a command with more assignments than this.
_PS_MAX_WRITTEN_OUT_ASSIGNMENTS = 20


def _ps_written_out_off(tokens: list[_Token]) -> bool:
    """True when a word of the command holds a brace (a script block, a function body, `${name}`: another scope or
    another spelling) or a word or text of _PS_WRITTEN_OUT_OFF_RE: then a cmdlet name or a variable in it may not
    be what it seems. Each word is read as text and as written, so a quote or an escape hides nothing."""
    for text, is_op in tokens:
        if is_op:
            continue
        for part in (str(text), getattr(text, "raw", text)):
            if "{" in part or "}" in part or _PS_WRITTEN_OUT_OFF_RE.search(part):
                return True
    return False


def _ps_reads_differently(command: str, tokens: list[_Token]) -> bool:
    """True when PowerShell may cut `command` into words and statements another way than _ps_tokens does, so that a
    statement is not safely told from its neighbours: a typographic quote (a quote to PowerShell), a carriage
    return outside a CR LF line break (a line break to PowerShell), a `#` right behind a word (`a#b`, `<# ... #>`:
    PowerShell reads on, the tokenizer takes the rest of the line for a comment) or the stop-parsing token `--%`."""
    if any(quote in command for quote in _PS_TYPOGRAPHIC_QUOTES) or _PS_LONE_CR_RE.search(command):
        return True
    for text, is_op in tokens:
        if is_op:
            continue
        raw = getattr(text, "raw", text)
        end = getattr(text, "start", 0) + len(raw)
        if raw == "--%" or command[end:end + 1] == "#":
            return True
    return False


def _ps_reads_free_off(command: str, tokens: list[_Token]) -> bool:
    """True when `reads_free` does not apply to `command`: a word or text of _PS_WRITTEN_OUT_OFF_RE (an alias, a
    function or a drive defined, a script block run, a variable set under a name the text does not show: a program
    name may then stand for another command), or a text PowerShell may cut into words another way than _ps_tokens
    does (_ps_reads_differently). Each word is read as text and as written, so a quote or an escape hides nothing.
    A script block alone does not turn it off: the calls in it are read word by word (_read_call_words)."""
    if _ps_reads_differently(command, tokens):
        return True
    for text, is_op in tokens:
        if is_op:
            continue
        for part in (str(text), getattr(text, "raw", text)):
            if _PS_WRITTEN_OUT_OFF_RE.search(part):
                return True
    return False


def _ps_statements(tokens: list[_Token]) -> list[list[int]]:
    """The token indexes of each statement of a tokenized command, cut at `;`, a line break, `|`, `&&` and `||`; a
    redirection operator stays in its statement."""
    statements: list[list[int]] = [[]]
    for index, (text, is_op) in enumerate(tokens):
        if is_op and text in _PS_STATEMENT_SEPARATORS:
            statements.append([])
        else:
            statements[-1].append(index)
    return statements


def _is_read_only_assignment(words: list[str]) -> bool:
    """True for the statement `$name = <read-only cmdlet> <argument>...` (_PS_READ_ONLY_ASSIGNED) whose every
    argument is a plain word (_PS_PLAIN_ARG_RE: no sub-expression, script block, array comma, escape or
    statement separator) without a `&`. The variable (_PS_READ_ASSIGN_VAR_RE: a plain name or one with a scope,
    no provider drive) and the cmdlet must stand as written, with no quotes or escapes (the word equals its raw
    text). Anything else - another program, a string, an expression - is no read-only assignment."""
    if len(words) < 3 or words[1] != "=" or not _PS_READ_ASSIGN_VAR_RE.match(words[0]):
        return False
    for word in words[:3]:
        if getattr(word, "raw", word) != word:
            return False
    if not words[2].isascii() or words[2].lower() not in _PS_READ_ONLY_ASSIGNED:
        return False
    return all(
        "&" not in word and not _is_here_string_word(word) and _PS_PLAIN_ARG_RE.match(word) for word in words[3:]
    )


def _ps_name_runs(text: str) -> list[str]:
    """The names `text` may spell: every run of word characters, in each form a comparison that ignores case may
    take it for (lower case, upper case turned back, case folded). A run glued to a path, an extension or a
    parameter dash (`board.py`, `/py/`, `-py`) is no name."""
    found: list[str] = []
    for match in _PS_NAME_RUN_RE.finditer(text):
        if match.start() and text[match.start() - 1] in "./\\-":
            continue
        run = match.group(0)
        found.extend({run.lower(), run.upper().lower(), run.casefold()})
    return found


def _ps_statement_certain(tokens: list[_Token], members: list[int]) -> bool:
    """True when the statement `members` certainly runs, as a statement of its own: it starts the command or
    follows `;` or line breaks behind a word or `;`, and it ends the command, is followed by `;`, or by line breaks
    behind which no `|`, `&&` or `||` goes on (PowerShell 7 continues a pipeline with a `|` that starts the next
    line). In front of or behind `|`, `&&` or `||` it may not run, or its value is the output of the whole chain."""
    index = members[0] - 1
    while index >= 0 and tokens[index] == ("\n", True):
        index -= 1
    if index >= 0 and tokens[index][1] and tokens[index][0] != ";":
        return False
    index = members[-1] + 1
    if index < len(tokens) and tokens[index] == (";", True):
        return True
    while index < len(tokens) and tokens[index] == ("\n", True):
        index += 1
    return index >= len(tokens) or not tokens[index][1] or tokens[index][0] == ";"


def _ps_literal_calls(tokens: list[_Token], statements: list[list[int]]) -> dict[int, int]:
    """{token index of the `$v` word of a call `& $v ...`: token index of the literal `$v` stands for}, for every
    call the written-out form replaces. Allow-list, any other call stays as it is: the call starts its statement
    as `& $v`; the command sets `$v` exactly once, before the call, in the statement `$v = '<text>'` (or a
    double-quoted text with nothing to expand, _PS_LITERAL_RAW_RE) that certainly runs (_ps_statement_certain);
    the name appears nowhere else but in that assignment and in such calls (not as `$script:v`, a bare name in a
    parameter such as `-OutVariable v`, or in a string; _ps_name_runs); no word of the command holds a
    parenthesis (a group, a method call or a name put together) unless the word is one quoted literal, which
    is data (`-c "print(1)"`); the command has at most _PS_MAX_WRITTEN_OUT_ASSIGNMENTS assignments. One pass
    over the statements and one over the words."""

    def raw(index: int) -> str:
        text = tokens[index][0]
        return getattr(text, "raw", text)

    calls: dict[str, list[tuple[int, int]]] = {}  # name -> (statement number, token index of the `$v` word)
    assigned: dict[str, list[tuple[int, list[int]]]] = {}  # name -> (statement number, tokens) of `$v = <word>`
    assignments = 0
    for number, members in enumerate(statements):
        if len(members) < 2 or tokens[members[0]][1] or tokens[members[1]][1]:
            continue
        if raw(members[0]) == "&":
            matched = _PS_VAR_RAW_RE.match(raw(members[1]))
            if matched:
                calls.setdefault(matched.group(1).lower(), []).append((number, members[1]))
        elif raw(members[1]) == "=":
            assignments += 1
            matched = _PS_VAR_RAW_RE.match(raw(members[0]))
            if matched and len(members) == 3 and not tokens[members[2]][1]:
                assigned.setdefault(matched.group(1).lower(), []).append((number, members))
    if not calls or assignments > _PS_MAX_WRITTEN_OUT_ASSIGNMENTS:
        return {}
    words = [raw(index) for index in range(len(tokens)) if not tokens[index][1]]
    if any(("(" in word or ")" in word) and not _PS_LITERAL_RAW_RE.match(word) for word in words):
        return {}
    appearances = Counter(name for word in words for name in _ps_name_runs(word))
    found: dict[int, int] = {}
    for name, name_calls in calls.items():
        candidates = assigned.get(name, [])
        if len(candidates) != 1:
            continue
        number, members = candidates[0]
        value = members[2]
        if not _PS_LITERAL_RAW_RE.match(raw(value)) or not _ps_statement_certain(tokens, members):
            continue
        # Every appearance of the name: the variable word of the assignment and one `$v` per call, and no other
        # (the literal itself may spell the name: `$python = 'python'`).
        if appearances[name] - _ps_name_runs(raw(value)).count(name) != 1 + len(name_calls):
            continue
        for call_number, index in name_calls:
            if call_number > number:
                found[index] = value
    return found


def _ps_computed_command(tokens: list[_Token], statements: list[list[int]], literal_calls: dict[int, int]) -> bool:
    """True when a statement of the command dot-sources (`. file`, `$x = . file`), or calls through `&` something
    that is neither a literal program (_strip_literal_call) nor a variable the written-out form replaces
    (`literal_calls`): what such a call runs in the session is not in the text, it may define any command or
    variable. A word that holds a `&` other than the call operator itself or the stream of a redirection (`2>&1`)
    counts as well."""
    for members in statements:
        for position, index in enumerate(members):
            text, is_op = tokens[index]
            if is_op:
                continue
            raw = getattr(text, "raw", text)
            before = tokens[members[position - 1]] if position else None
            if raw == "&":
                following = members[position + 1] if position + 1 < len(members) else None
                if following is None or tokens[following][1]:
                    return True
                if following not in literal_calls and len(_strip_literal_call([text, tokens[following][0]])) != 1:
                    return True
            elif "&" in raw and not (before is not None and before[1] and _PS_STREAM_TARGET_RE.match(raw)):
                return True
            starts_call = position == 0 or (
                before is not None and not before[1] and getattr(before[0], "raw", before[0]).endswith(("=", "("))
            )
            if raw.endswith(("=.", "(.")) or (starts_call and (raw == "." or _PS_DOT_CALL_RE.match(raw))):
                return True
    return False


def _ps_written_out(command: str) -> Optional[str]:
    """The written-out form of the PowerShell `command`, or None when it has none: the command text with every
    read-only assignment `$name = <read-only cmdlet> <plain words>` (_is_read_only_assignment, in a statement
    without a redirection) cut down to the call alone, and every `& $v` whose `$v` the command sets once to a
    literal (_ps_literal_calls) replaced by `& '<literal>'`. None for a command that cannot be tokenized, that may
    give a cmdlet name or a variable another meaning (_ps_written_out_off, _ps_computed_command), that PowerShell
    may read another way than the tokenizer (_ps_reads_differently), or that holds neither form. The text is
    tokenized again before it is handed out: it must give exactly the words it was built from."""
    tokens = _ps_tokens(command)
    if tokens is None or any(not is_op and not isinstance(text, _RawWord) for text, is_op in tokens):
        return None
    if _ps_written_out_off(tokens) or _ps_reads_differently(command, tokens):
        return None
    statements = _ps_statements(tokens)
    literal_calls = _ps_literal_calls(tokens, statements)
    if _ps_computed_command(tokens, statements, literal_calls):
        return None
    # A word that holds `$(` or `@(` may put together a name the text does not show (`"Al$($null)ias:cat"`): no
    # form is written out then. Only the literal a call is replaced by (data, never expanded) is left out.
    literals = set(literal_calls.values())
    for index, (text, is_op) in enumerate(tokens):
        if is_op or index in literals:
            continue
        if any("$(" in part or "@(" in part for part in (str(text), getattr(text, "raw", text))):
            return None
    removed: set[int] = set()
    edits: list[tuple[int, int, str]] = []  # (from, to, the text that replaces command[from:to])
    for members in statements:
        if all(not tokens[index][1] for index in members):
            words = [tokens[index][0] for index in members]
            # Only a statement that certainly runs on its own (_ps_statement_certain): in or next to a pipeline or
            # `&&`/`||` the assignment may not run, or its value is the output of the whole chain.
            if _is_read_only_assignment(words) and _ps_statement_certain(tokens, members):
                edits.append((getattr(words[0], "start"), getattr(words[2], "start"), ""))
                removed.update(members[:2])
    for call, value in literal_calls.items():
        word = tokens[call][0]
        start = getattr(word, "start")
        edits.append((start, start + len(getattr(word, "raw")), getattr(tokens[value][0], "raw")))
    if not edits:
        return None
    pieces: list[str] = []
    position = 0
    for start, end, replacement in sorted(edits):
        pieces += [command[position:start], replacement]
        position = end
    written = "".join(pieces) + command[position:]
    expected =[tokens[literal_calls.get(index, index)] for index in range(len(tokens)) if index not in removed]
    again = _ps_tokens(written)
    if again is None or len(again) != len(expected):
        return None
    for (text, is_op), (want, want_op) in zip(again, expected):
        if is_op != want_op or text != want or getattr(text, "raw", text) != getattr(want, "raw", want):
            return None
    return written
