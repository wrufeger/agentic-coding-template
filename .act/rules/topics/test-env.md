# Test servers: `test_env.py`

summary: start, stop, list and tidy test servers on slots of the project's own port range; registry under .act-local/test-env/

Detail page for `R-safe-dev-server` (`.act/rules/shared/10-safety.md`). `.act/scripts/test_env.py` starts a test
server on a free slot of the project's port range, records it, and stops only servers of its own, after checking the
port and the command line itself. Read this before starting or stopping a test server in a project that has the
section below. `list` and `tidy` work without the section; `start` and `stop` need it and otherwise do nothing (exit 2,
nothing written): `R-safe-dev-server` and the stack's own recipe apply as before, which is also the way back.

## The section in `docs/project/testing.md`

Found by the mark `<!-- act:test-env -->` (the heading is free), keys as `- key: value` lines:

- `ports:` the range of test ports, e.g. `3260-3269` (required; a range only, no list).
- `owner-ports:` the owner's default ports, never touched, even inside the range (default: none). A port that `run` in
  `docs/ai/config.md` names (`--port N`, `--port=N`, `-p N`, or `:N` in a `host:port` or URL) counts as an owner port
  too: `stop` refuses it and `start` skips its slot.
- `slots:` number of parallel servers (default: number of ports).
- `max-runtime:` minutes before a server is stopped (default 60).
- `build-dir:` pattern for a run folder with `{slot}` and `{task}` (optional).
- `test-data-prefix:` prefix of test data (documentation only).

    <!-- act:test-env -->
    - ports: 3260-3269
    - owner-ports: 3000, 3001

## Commands

- `start [--slot N] [--task ID] [--worker NAME] [--dir PATH] [--max-runtime MIN] [--wait SEC] -- <command …>`:
  takes a free slot, replaces `{port}`, `{slot}`, `{dir}` in the arguments (and sets `PORT` in the environment),
  waits for the port; the first stdout line is the port number only, the rest goes to stderr. It reports success
  only when what answers is an own process of this call (below) and the slot's entry is still its own. The port counts
  as open on `127.0.0.1` or `::1`. Some dev servers on Windows (`nuxt dev`) listen on `::1` only, so a check of your own
  goes to `localhost`: `127.0.0.1` is refused there although the server runs.
- `stop <port> | --slot N | --task ID`: stops the own servers named, whole process tree.
- `list [--json]`: the registered servers and whether they run.
- `tidy [--task ID]`: drops dead entries and stops expired servers; with `--task` also every server of that task.
  An entry whose registered process is gone is dropped, and a listener on its port that is not shown to be the
  script's own is reported and left running.

## Exit codes

- 0 done.
- 1 `start` failed: nothing answered within `--wait`, what answers on the port is not the command this call started,
  the slot went to another call meanwhile, or the started process cannot be identified (what the call started is
  ended and its own entry removed, nothing else is touched); or the port is still taken after `stop`; or the registry
  lock was not free in time.
- 2 bad call or section (missing, malformed).
- 3 refused: port outside the range, an owner port, or a foreign process; it keeps running.
- 4 nothing listens on the port (entry removed).
- 5 no free slot.

## What counts as an own process

The port is in the range and no owner port, and the listening process is one this script started:

- the registered process: its PID still has the creation time and the command line recorded at the start (PID, time
  and line together; a reused PID has another time);
- a descendant of it: every process from the listener up to the registered one was created at or after the parent it
  names. A process older than its "parent" names a number that went to a new process: it and everything below it
  are foreign;
- with the registered process gone: only when that chain ends in a process that names the recorded PID as its parent
  and was created after the entry was made, and not before the registered process was; and then only the branch
  (that child and everything below it) that holds a listener of the port is ended, never another child of the same
  number. On POSIX a process whose parent ended is handed to another parent, so nothing passes this way there.

A creation time the system does not tell, or a stamp in the entry that cannot be read, is a refusal, never a pass; so
is a system tool that fails (PowerShell with a non-zero exit code, a process listing without the script's own
process): `stop` then refuses (exit 3) and keeps the entry. Remaining limit: with the registered process gone, a
foreign process that itself listens on the reserved port and names the recorded PID as its parent (its parent was a
process that had taken over the number, and has ended) cannot be told from the server's own branch.
Anything else is refused (exit 3, it keeps running) with a line naming the way without the script. The project
folder in a command line proves nothing: a server the owner starts from the project, such as `npx playwright test`
with a `webServer`, carries it too. Never the PID alone, never by name.

## Without the script

For a process the script refuses, or a project without the section (`R-safe-dev-server`): confirm it is a test server
you started, then end it by PID. Windows: the PID is
`(Get-NetTCPConnection -LocalPort <port> | Where-Object RemotePort -eq 0).OwningProcess` (not `-State Listen`), the
command line `(Get-CimInstance Win32_Process -Filter "ProcessId=<pid>").CommandLine`, and `Stop-Process -Id <pid>`
ends it. POSIX: `lsof -nP -iTCP:<port> -sTCP:LISTEN -t`, `ps -o args= -p <pid>`, `kill <pid>`. When in doubt, ask.

## How a server ends

- **Windows:** every own process is ended on its own, a parent before its children, through a process handle that
  also shows its creation time: a PID that went to another process since the check is left alone. No `taskkill /T`,
  which follows parent numbers without looking at any time. The PID comes from the listening port, command line and
  creation time from the system.
- **POSIX:** the own processes by signal, and the process group when the registered process leads it (the server
  starts in its own session); the listener is found with `lsof` or `ss`.

Afterwards the script waits until the port is free. Standard library only.

## Runtime limit

A detached watcher process of the script stops the server at its deadline (`max-runtime`); `tidy` stops expired
servers the same way.

## Registry `.act-local/test-env/`

One `slot-<n>.json` per server, created exclusively (it is the slot's lock): slot, port, PID, command, command line
and creation time of the process as the system reports them, start, deadline, task, worker, folder; the log is
`slot-<n>.log` beside it. Every change of an entry (taking a slot, recording the process, setting the deadline,
removing) happens under one lock of the registry, the empty file `.lock` there, and only while the file still holds
the entry the change was decided for: a slot that went to another call is not touched. The lock is the system's and
ends with its holder, so it never goes stale; leave the file alone.

- `act_local_tidy.py` leaves a folder standing that is or contains the folder of a live entry, with a line saying
  so (the age run, `--task` and `--folder <YYYYMMDD>-<slug>` alike). `--task <id>` stops that task's servers first. The
  daily run (`act-local-tidy: block`) drops dead entries but ends nothing. Without a readable registry a folder stays.
  The folder also stays when the registered process is gone but something still listens on the entry's port (a child
  of the root); the line says so. That holds for the age run and `--folder` (the entry is read as it is) and for
  `--task` (the entries dead with a listening port are noted before its own tidy drops them, and their folders stay
  while the port listens). Only when nothing listens on the port any more does the folder go.
- The session start prints a `[act] note:` for live entries (a PID check only).
- When a worker ends while its server runs (`SubagentStop`, `TaskStop`), the orchestrator gets a note: entries whose
  `--worker` is the worker's agent id or role, or, with no `--worker`, those created since the worker started.

## Permission

The template ships one narrow permission in `.claude/settings.json`: `stop`, `list` and `tidy` of this script, in
the `python` and `python3` forms. `init.py` and `act-update` add it, only adding, visible in the plan (the plan names
each entry). `start` is never allowed: it runs any command. Copilot has no such list; there the tool asks as before.

The way back is a `deny` entry for the same forms in `.claude/settings.json` (deny wins over allow). Deleting the
`allow` entries does not last: the add-only merge brings them back at the next `act-update`.

## Rules behind `R-safe-dev-server`

These apply whether or not `docs/project/testing.md` has the test-env section above.

- Default port of a server: what `run` in `docs/ai/config.md` or the framework config sets, else the framework's own;
  frontend and API have one each. The test server takes the port or range `docs/project/testing.md` names, which this
  project alone uses on this machine; only without such an entry its default plus 100, where every project on the same
  framework lands on the same number.
- A test setup that reuses a server already answering on its port first checks a mark of its own app (a route, a
  response header, the page title); a foreign answer counts as an occupied port, never as its own server.
- Where `docs/project/testing.md` has the test-env section, a test server is started and stopped with
  `.act/scripts/test_env.py`, which checks port range and command line itself.
- A browser opened for a check does not outlive its use: it is shut once the check has its result, with the task at the
  latest.
- Browser checks run headless. Before the first browser step of a session, read the launch arguments of the browser tool
  in use; if its headless switch is missing, ask, or change the setup on the human's word, and never open a visible
  window meanwhile. A script of our own starts its browser headless.
