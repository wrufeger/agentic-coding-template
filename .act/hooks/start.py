# No annotations, f-strings or other newer syntax in this file: every Python has to read it, so a too old one ends with 97, not a SyntaxError.
#
# Purpose: The one start of every hook command (.act/bridges/settings.hooks.json): `<python> start.py <event> ...`. The
#          shell command starts the first interpreter it finds with this file directly, with no search probe of its own, and
#          reads the exit code to tell "this Python did not start" (go on with the next candidate) from "it ran". This file
#          is what makes the codes mean that:
#            97   Python older than 3.9: ends at once, nothing on stdout or stderr
#            0, 2 what dispatch.main() returned (2: a PreToolUse check refused the call), or the code of a SystemExit that
#                 dispatch.py raised while it was imported (its early exits and its refusal to run without actlib)
#            98   anything else: another return value, another exit code, an exception nobody caught (its traceback goes to
#                 stderr). The shell command maps 98 to exit 1 for PreToolUse, as a crash of dispatch.py always ended there.
#          Nothing else: the payload on stdin and sys.argv are left to dispatch.py, which reads them.
#
#          Before dispatch is imported this puts .act/hooks in front of sys.path (also when PYTHONSAFEPATH keeps the script
#          folder out of it) and has hook_cache choose the folder of the compiled modules, so no __pycache__ is ever made
#          below .act/; the modules of the checks and dispatch.py itself are then loaded from that cache. When hook_cache.py
#          is missing or cannot be imported, nothing is cached at all and the hook runs on: a PreToolUse check must never
#          end unchecked (exit 1) just because the cache module is gone.

import sys

if sys.version_info < (3, 9):
    sys.exit(97)

import os
import traceback

CRASH = 98


def _exit_code(value):
    """The code this process ends with for what dispatch did: 0 and 2 stay, everything else is CRASH."""
    if value is None:
        return 0  # sys.exit(None) is a success, as it was for `sys.exit(main(...))`
    if isinstance(value, int) and not isinstance(value, bool) and value in (0, 2):
        return value
    return CRASH


def _run():
    hooks = os.path.dirname(os.path.abspath(__file__))  # no link resolved: dispatch.py names its project from this path
    while hooks in sys.path:
        sys.path.remove(hooks)
    sys.path.insert(0, hooks)
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True  # hook_cache is compiled again each time: its own __pycache__ would be the one left
    try:
        import hook_cache
    except Exception:  # missing, unreadable or broken: no cache, the hook still runs (dispatch.py does the same)
        hook_cache = None
    sys.dont_write_bytecode = saved
    if hook_cache is None:
        sys.dont_write_bytecode = True  # nothing decides where the compiled files go: none are written below .act/
    else:
        hook_cache.configure(os.path.join(hooks, "start.py"))
    import dispatch
    return dispatch.main(sys.argv[1:])


def _main():
    try:
        code = _exit_code(_run())
    except SystemExit as exc:
        if exc.code is not None and not isinstance(exc.code, int):
            sys.stderr.write("%s\n" % (exc.code,))
        code = _exit_code(exc.code)
    except BaseException:
        traceback.print_exc()
        code = CRASH
    return code


if __name__ == "__main__":
    sys.exit(_main())
