# -*- coding: utf-8 -*-
#
# Purpose: Where the compiled modules of the hooks go. start.py and dispatch.py both call configure() before they import
#          anything else of .act/: the caches go to <project>/.act-local/pyc (sys.pycache_prefix) instead of __pycache__/
#          folders under the template tree. Keeping them (rather than sys.dont_write_bytecode) saves ~35 ms per hook call,
#          and the hook runs for every tool call. The project, not the system temp directory: a cache there grows with
#          every project path and is never cleaned up; here it is gitignored with the rest of .act-local/ and goes away
#          with the project.
#
#          The limit: pycache_prefix mirrors the full source path (without the drive letter) below the prefix, so inside
#          the project the cache path is about twice as long as the source path, and Windows fails at 260 characters
#          (deleting the folder, `git clean`). A `.act-local` or `.act-local/pyc` that is a link or junction, or whose real
#          path leaves the project, gets no cache either (nothing is compiled into a place outside the project). If the
#          longest cache path of this tree or of the standard library (cached below the prefix too) could pass the budget,
#          no cache is written at all (sys.dont_write_bytecode), so there is no __pycache__/ under .act/ either. Writing a
#          cache is best effort in Python: a failure there never fails the hook.
#
#          This module itself is imported with sys.dont_write_bytecode on by its two callers (the prefix is not set before
#          they have it), so it is the one file that is compiled again at every start; it is small on purpose.
#          Standard library only: it runs before anything of .act/ can be imported.
#
# Usage:   import hook_cache; hook_cache.configure(__file__)    # __file__ of .act/hooks/start.py or dispatch.py
#          hook_cache.way_is_clear(project_root, (".act-local",))   # no link on the way to a folder below the project

import os
import stat
import sys
from pathlib import Path

__all__ = ["PATH_BUDGET", "LONGEST_TAIL", "configure", "way_is_clear"]

PATH_BUDGET = 240  # characters; Windows' limit is 260 including the drive and the file name
LONGEST_TAIL = 70  # below .act/: "/hooks/checks/<longest module>.cpython-3NN.pyc" is about 50 today

_configured = False


def way_is_clear(project_root: Path, parts: "tuple[str, ...]" = (".act-local", "pyc")) -> bool:
    """False when `.act-local` or `.act-local/pyc` (the folders of `parts`) is a symbolic link, a Windows junction or
    another name-surrogate reparse point, or when the real path of the last folder lies outside the project: Python
    would write the compiled caches through it. The same test as actlib.link_problem."""
    folder = project_root
    for part in parts:
        folder = folder / part
        try:
            info = os.lstat(folder)
        except OSError:
            return True  # not there yet: Python creates a real folder
        attributes = getattr(info, "st_file_attributes", 0)
        tag = getattr(info, "st_reparse_tag", 0)
        if stat.S_ISLNK(info.st_mode) or (attributes & 0x400 and (not tag or tag & 0x20000000)):
            return False
    try:
        real_root = os.path.normcase(os.path.realpath(project_root))
        real = os.path.normcase(os.path.realpath(folder))
        return os.path.commonpath([real_root, real]) == real_root
    except (OSError, ValueError):  # a path that cannot be resolved is not safe; ValueError: another drive
        return False


def configure(script: str, budget: "int | None" = None, tail: "int | None" = None) -> None:
    """Point the compiled caches of this process at <project>/.act-local/pyc, or switch writing them off when that is
    not safe (see the header). `script` is the file of the hook entry point, <project>/.act/hooks/<name>.py. Only the
    first call does anything: dispatch.py calls it again with its own budget when it is started directly, and must not
    undo what start.py decided. Never raises."""
    global _configured
    if _configured:
        return
    _configured = True
    try:
        project_root = Path(script).resolve().parents[2]
        prefix = project_root / ".act-local" / "pyc"
        # The mirrored path drops only a drive letter ("D:"); a UNC share stays in it.
        sources = (str(project_root / ".act"), os.path.dirname(os.__file__))
        longest = max(len(s) - 2 if s[1:2] == ":" else len(s) for s in sources)
        if (len(str(prefix)) + longest + (LONGEST_TAIL if tail is None else tail) > (PATH_BUDGET if budget is None else budget)
                or not way_is_clear(project_root)):
            sys.dont_write_bytecode = True
        else:
            sys.pycache_prefix = str(prefix)
    except (IndexError, OSError, ValueError, RuntimeError):  # no usable project path: no cache either
        sys.dont_write_bytecode = True
