#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Watches a test or probe run while it is still going and reports the first red line at once,
#          instead of leaving the failure unnoticed until the final report. It reads a log (a file it
#          follows, or standard input), prints the first line that matches a failure pattern as one line
#          with a fixed prefix, keeps reading without aborting anything, only counts further matches, and
#          ends at the run's end-of-run line with one summary line. Stdlib only.
#
# Rules:
#   - Report early, never abort: the watched run is not touched; a first red attempt may still be
#     followed by retries, and the run goes on to its end.
#   - Never silent: every end is one line starting with `watch_run:` - end of run, end of input,
#     standstill (no new line for `--idle` seconds) or a file that never appeared.
#   - ANSI colour codes and a UTF-8 byte order mark are stripped before matching.
#   - A built-in pattern is only what the runner's documentation or installed reporter source shows (see
#     the comment at each pattern in RUNNERS below); a runner with another reporter or output format
#     needs `--pattern` / `--end`.
#   - After the end-of-run line reading goes on (to end of input; for a file until `--grace` seconds
#     without a new line), so lines printed after it still count.
#   - The first red line is printed at once even though retries may still follow. Where the runner prints a
#     final summary (`--runner`), the exit code follows the summary: no failed/interrupted/error count in
#     it means exit 0 and the summary line says the red line was an expected failure or a retry (flaky).
#     A match of `--pattern` always counts.
#   - Input that ends without an end-of-run line (a runner fatal error, a crashed job) is never green:
#     with `--runner` or `--end` it exits 2 with a message.
#   - Exit codes: 0 ended without a failure, 1 ended with a failure, 2 standstill, input ended without an
#     end-of-run line, file that never appeared, or usage error.
#
# Call:
#   python .act/scripts/watch_run.py --runner playwright|vitest|pytest [--file <log>] [--idle <s>]
#   python .act/scripts/watch_run.py --pattern <regex> [--end <regex>] [--file <log>] [--grace <s>]
#   <command that prints the log> | python .act/scripts/watch_run.py --runner pytest
#   Without `--file` standard input is read. `--runner` and `--pattern` may be given together: either
#   matches. `--end` replaces the end-of-run pattern. Without any end-of-run pattern (`--pattern` alone)
#   the run ends at end of input (by the matches) or at standstill (exit 2).
#
# Runner commands whose output to watch (the runner's own reporter must be the one named below):
#   Playwright `--reporter=list`, Vitest `--reporter=default`, pytest with `-v` (the per-test lines;
#   without it only the short summary at the end of the run names a failure).
#   Redirect the output to a file in the background and follow it with `--file`, or pipe it in.
#
# CI use - pipe the job log in:
#   GitLab:  glab ci trace <job> | python .act/scripts/watch_run.py --runner playwright
#            (`glab ci trace` streams the job log in real time while the job runs - documented.)
#   GitHub:  there is no documented live log stream. `gh run watch --exit-status` shows the step status
#            only (no log lines) and gives the first red step; `gh run view --log-failed` prints the log of
#            the failed steps after the job. This script is for what a live log stream offers.

from __future__ import annotations

import argparse
import math
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from typing import Optional

PREFIX = "watch_run:"
DEFAULT_IDLE_SECONDS = 600
DEFAULT_GRACE_SECONDS = 5  # file mode: seconds without a new line after the end-of-run line
FILE_WAIT_SECONDS = 30  # how long a file that does not exist yet is waited for
POLL_SECONDS = 0.2

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

# Per runner: (failure pattern, end-of-run pattern, summary-failure pattern). Every pattern names its source.
# The summary-failure pattern matches a final-summary line that reports a failed/interrupted/error count;
# it decides the exit code where the runner prints a summary.
RUNNERS: dict[str, tuple[str, str, str]] = {
    # pytest - source: https://docs.pytest.org/en/stable/how-to/output.html (no local install read).
    #   Failure: the per-test line of `-v`, `<file>::<test> FAILED  [ 50%]`, and the short test summary
    #   line, `FAILED test_x.py::test_y - AssertionError: ...` (also `ERROR` for a failure in setup); the
    #   test id (`<file>::<test>`) is the key, so the two lines of one test count once. The pytest-xdist
    #   form `[gw0] [ 50%] FAILED t.py::a` is a third alternative (added on a review's finding; the
    #   pytest-xdist docs were not fetched here, so that form is not documented in this repository).
    #   End: the `=`-padded final summary, `== 3 failed, 1 passed in 0.12s ==`; the same line carries
    #   the failed/error count that makes the run red (`1 xfailed` does not match `1 failed`).
    "pytest": (
        r"^(?:(?P<id>\S+::\S+)\s+(?:FAILED|ERROR)\b"
        r"|(?:FAILED|ERROR)\s+(?P<id2>\S+::\S+)"
        r"|\[gw\d+\]\s+\[\s*\d+%\]\s+(?:FAILED|ERROR)\s+(?P<id3>\S+::\S+))",
        r"^=+ .*\bin \d+(?:\.\d+)?s\b.*=+\s*$",
        r"^=+ .*\b[1-9]\d* (?:failed|errors?)\b.*=+\s*$",
    ),
    # Playwright Test 1.64.1 - source: installed reporter source (playwright/lib/runner/index.js).
    #   Failure: class ListReporter prints a finished attempt as `<2 spaces><mark><padding><index> <title>
    #   (<time>)`; the mark of a result that is not the expected one is NEGATIVE_STATUS_MARK, `✘` (U+2718),
    #   or `x` where the terminal does not support UTF-8 (Windows outside VS Code / Windows Terminal);
    #   passed is `✓`/`ok`. A failed attempt that will be retried is printed too (`(retry #1)` follows on
    #   the next attempt), so this is the first red attempt with retries still pending. Needs the `list`
    #   reporter. Also failure: generateSummaryMessage's `  1 error was not a part of any test` /
    #   `  <n> errors were not a part of any test` (a fatal error outside a test).
    #   End: generateSummaryMessage prints `  <n> failed`, `  <n> interrupted`, `  <n> flaky`,
    #   `  <n> skipped`, `  <n> did not run`, `  <n> passed (<time>)` - the first of these lines ends the
    #   run (documented: https://playwright.dev/docs/test-reporters, list reporter). Summary failure:
    #   a `failed` or `interrupted` count, or the fatal-error line; `flaky` is not a failure (exit 0 there).
    "playwright": (
        r"^\s*(?:✘|x)\s+\d+\s|^\s*\d+ errors? (?:was|were) not a part of any test",
        r"^\s+\d+ (?:failed|interrupted|flaky|skipped|did not run|passed)\b",
        r"^\s+[1-9]\d* (?:failed|interrupted)\b|^\s*[1-9]\d* errors? (?:was|were) not a part of any test",
    ),
    # Vitest 5.1.0 - source: installed source (vitest/dist/chunks/cli-api.*.js and utils.*.js).
    #   Failure: the default reporter prints a failed test as ` <indent>× <name>` (taskFail = `×`, U+00D7,
    #   F_CROSS in utils); a file that fails to load prints no such line (` ❯ a.test.ts (0 test)`).
    #   Summary: printTestSummary logs `Test Files  <state> (<n>)`, `Tests  <state> (<n>)` (`no tests` when
    #   nothing ran), `Type Errors  <n> failed` / `no errors`, `Errors  <n> error(s)`, `Start at`, then
    #   `Duration  <time>`: the `Duration` line ends the run, and any of the four lines before it that
    #   carries `<n> failed` or `<n> error(s)` is the failure count.
    "vitest": (
        r"^\s*×\s+\S",
        r"^\s*Duration\s",
        r"^\s*(?:Test Files|Tests|Errors|Type Errors)\s+.*\b[1-9]\d* (?:failed|errors?)\b",
    ),
}


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text).lstrip("\ufeff")


def say(text: str) -> None:
    print(text, flush=True)


def start_file_reader(path: Path, out: "queue.Queue[Optional[str]]", stop: threading.Event) -> None:
    """Follows `path`: waits for the file, then forwards each new line; never ends by itself."""

    def run() -> None:
        deadline = time.monotonic() + FILE_WAIT_SECONDS
        while not path.exists():
            if stop.is_set():
                return
            if time.monotonic() > deadline:
                out.put(f"\0missing:{path}")
                return
            time.sleep(POLL_SECONDS)
        pending = b""
        position = 0
        while not stop.is_set():
            try:
                size = path.stat().st_size
                if size < position:  # truncated or replaced: start over
                    position = 0
                    pending = b""
                if size > position:
                    with path.open("rb") as handle:
                        handle.seek(position)
                        chunk = handle.read()
                    position += len(chunk)
                    pending += chunk
                    *lines, pending = pending.split(b"\n")
                    for raw in lines:
                        out.put(raw.decode("utf-8", errors="replace").rstrip("\r"))
                    continue
            except OSError:
                pass
            time.sleep(POLL_SECONDS)

    threading.Thread(target=run, daemon=True).start()


def start_stdin_reader(out: "queue.Queue[Optional[str]]") -> None:
    def run() -> None:
        for raw in sys.stdin.buffer:
            out.put(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        out.put(None)  # end of input

    threading.Thread(target=run, daemon=True).start()


def compile_or_exit(label: str, pattern: str) -> "re.Pattern[str]":
    try:
        return re.compile(pattern)
    except re.error as error:
        say(f"{PREFIX} usage error: {label} is not a valid regular expression: {error}")
        sys.exit(2)


def positive_finite(label: str, value: float) -> bool:
    if math.isfinite(value) and value > 0:
        return True
    say(f"{PREFIX} usage error: {label} must be a positive finite number of seconds")
    return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Watch a test or probe run while it goes on: print the first failure line at once, keep "
            "reading, count further matches, end at the end-of-run line. Never aborts the run."
        ),
        epilog=(
            "Exit codes: 0 ended without a failure, 1 ended with a failure, 2 standstill, input ended "
            "without an end-of-run line, or usage error."
        ),
    )
    parser.add_argument("--file", metavar="PATH", help="log file to follow (default: standard input)")
    parser.add_argument("--runner", choices=sorted(RUNNERS), help="built-in failure and end-of-run pattern")
    parser.add_argument("--pattern", metavar="REGEX", help="own failure pattern (with --runner: either matches)")
    parser.add_argument("--end", metavar="REGEX", help="end-of-run pattern, replaces the built-in one")
    parser.add_argument(
        "--idle",
        type=float,
        default=DEFAULT_IDLE_SECONDS,
        metavar="SECONDS",
        help=f"standstill: seconds without a new line before it ends with exit 2 (default {DEFAULT_IDLE_SECONDS})",
    )
    parser.add_argument(
        "--grace",
        type=float,
        default=DEFAULT_GRACE_SECONDS,
        metavar="SECONDS",
        help=(
            "with --file: after the end-of-run line, seconds without a new line before the summary "
            f"(default {DEFAULT_GRACE_SECONDS}); standard input is read to its end"
        ),
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:  # UTF-8 so a failure line with a mark such as U+2718 survives a pipe on Windows
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    if not args.runner and not args.pattern:
        say(f"{PREFIX} usage error: give --runner or --pattern (or both)")
        return 2
    if not positive_finite("--idle", args.idle) or not positive_finite("--grace", args.grace):
        return 2

    fail_patterns: list[tuple["re.Pattern[str]", bool]] = []  # (pattern, own: counts whatever the summary says)
    end_text: Optional[str] = None
    summary_red: Optional["re.Pattern[str]"] = None
    if args.runner:
        fail_text, end_text, summary_text = RUNNERS[args.runner]
        fail_patterns.append((compile_or_exit(f"built-in pattern of {args.runner}", fail_text), False))
        summary_red = compile_or_exit(f"built-in summary pattern of {args.runner}", summary_text)
    if args.pattern:
        fail_patterns.append((compile_or_exit("--pattern", args.pattern), True))
    if args.end:
        end_text = args.end
    end_pattern = compile_or_exit("--end", end_text) if end_text else None

    lines: "queue.Queue[Optional[str]]" = queue.Queue()
    stop = threading.Event()
    from_file = bool(args.file)
    if from_file:
        start_file_reader(Path(args.file), lines, stop)
    else:
        start_stdin_reader(lines)

    keys: set[str] = set()
    own_hit = False  # a match of --pattern (or a runner line without a summary to judge it)
    summary_red_seen = False
    ended = False  # the end-of-run line has been read
    last_line_at = time.monotonic()

    def counted() -> str:
        return f"{len(keys)} failure line{'' if len(keys) == 1 else 's'}"

    def register(key: str, text: str) -> None:
        if not keys:
            say(f"{PREFIX} first red: {text}")
        keys.add(key)

    def verdict(how: str) -> int:
        """The summary line and exit code once the run is over (end line read)."""
        judged = summary_red is not None and not own_hit
        red = bool(keys) if not judged else summary_red_seen
        if red:
            say(f"{PREFIX} {how}: {counted()}")
            return 1
        if keys:
            say(
                f"{PREFIX} {how}: no failure in the run's summary; the first red line was an expected "
                f"failure or a retry (flaky), {counted()}"
            )
        else:
            say(f"{PREFIX} {how}: no failure line")
        return 0

    try:
        while True:
            try:
                raw = lines.get(timeout=POLL_SECONDS)
            except queue.Empty:
                waited = time.monotonic() - last_line_at
                if ended and from_file and waited >= args.grace:
                    return verdict("end of run")
                if waited >= args.idle:
                    if ended:
                        return verdict("end of run (input not closed)")
                    say(f"{PREFIX} standstill: no new line for {waited:.0f} s, run not ended; {counted()} so far")
                    return 2
                continue
            if raw is None:
                if ended:
                    return verdict("end of run")
                if end_pattern is not None:
                    say(f"{PREFIX} end of input without an end-of-run line, run not finished; {counted()} so far")
                    return 2
                return verdict("end of input")
            if raw.startswith("\0missing:"):
                say(f"{PREFIX} no file appeared at {raw[len(chr(0) + 'missing:'):]} within {FILE_WAIT_SECONDS} s")
                return 2
            last_line_at = time.monotonic()
            plain = strip_ansi(raw).rstrip()  # patterns see the indentation, the report does not
            text = plain.strip()
            if summary_red is not None and summary_red.search(plain):
                summary_red_seen = True
                if not keys:  # a summary line is the first red line only when nothing matched before
                    register(text, text)
            if not ended and end_pattern is not None and end_pattern.search(plain):
                ended = True
                continue
            for pattern, own in fail_patterns:
                match = pattern.search(plain)
                if match:
                    named = match.groupdict()
                    register(next((v for v in named.values() if v), text), text)
                    own_hit = own_hit or own
                    break
    finally:
        stop.set()


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    code = main(sys.argv[1:])
    sys.stdout.flush()
    # A reader thread may still block on standard input; leaving through os._exit avoids the fatal
    # "could not acquire lock ... at interpreter shutdown" a daemon thread causes there.
    os._exit(code)
