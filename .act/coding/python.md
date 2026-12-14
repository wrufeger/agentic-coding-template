# Coding rules — Python

summary: strict annotations, stdlib-first, data models, module layout, toolchain, tests
paths: **/*.py, **/pyproject.toml, **/requirements*.txt

Rules for Python 3 with type annotations, a stdlib-first preference and automated linting. Group IDs
(`CR-python-<name>`) are stable and never reassigned; a group whose purpose no longer holds gets a new ID
and is listed as `retired:` in this header.

## `CR-python-basics` — Established Python defaults

summary: annotations, f-strings, context managers, exception handling, venv, lint

- Annotate every function signature (parameters and return value), including internal/private functions.
- Use f-strings, not `%` formatting or `.format()`.
- Use `with` for anything that must be opened and closed (files, locks, connections).
- Never use a mutable default argument (`def f(x: list = [])`) — default to `None` and initialize inside
  the function body.
- Catch specific exception types; never a bare `except Exception` without re-raising or logging it. Every
  raised or logged error states what failed and with what value — a caller or log reader must find the
  cause without opening the source. Never a credential or personal data as that value: an identifier
  or masked value instead (`R-safe-no-secret-log`).
- Use `is`/`is not` only for identity comparisons (`None`, singletons), never for values.
- One virtual environment (`venv`) per project, dependencies pinned in a lockfile (`requirements.txt`,
  `poetry.lock`); never a global install of project dependencies.
- Lint is the stack's standard and belongs in the project; run what is installed, install nothing unasked.

## `CR-python-stdlib-first` — Standard library before a new dependency

summary: reach for the stdlib before adding a package

- Prefer the standard library over adding an external dependency; add one only where the stdlib genuinely
  falls short.

## `CR-python-data-models` — Typed data instead of loose dicts

summary: dataclasses, TypedDict or pydantic for structured data

- Model structured data with `dataclasses`, `TypedDict` or `pydantic`, not a loose `dict`.

## `CR-python-module-structure` — One module per responsibility

summary: module boundaries, no circular imports

- One module per functional responsibility, no catch-all module without a clear boundary.
- Resolve circular imports by fixing the module boundaries, not by working around them with deferred or
  local imports.

## `CR-python-toolchain` — Lint and format tooling

summary: ruff by default for lint and formatting, or what the project has set up

- `ruff` for both linting and formatting is the template's usual choice; `black` remains a common
  alternative for formatting in existing projects — either way, run what the project actually has
  configured (see `R-code-tools`).

## `CR-python-tests` — Unit tests

summary: pytest by default, or the test runner the project has set up

- `pytest` is the template's usual choice, with fixtures instead of repeating setup code in every
  test module; use the test runner the project actually has configured (see `R-code-tools`).
- After a red run, rerun the failed tests alone first (`--lf`); once they pass, the tiers of `R-code-commit` follow
  (affected tests, lint and typecheck within a step, the test command before a commit), the whole suite only where
  that rule names it (before a push, after a framework or dependency update). Stop after N failures
  (`-x`, `--maxfail=N`) only where the project wants it; it hides every further failure.
- Watch a long run (past about five minutes) with `.act/scripts/watch_run.py --runner pytest` on `-v` output, so the
  first red test is seen while the run goes on.
