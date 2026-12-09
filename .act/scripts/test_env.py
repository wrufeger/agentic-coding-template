#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Purpose: Start, list and stop the test servers of a project on the ports it reserved for them, and clean up what is
#          left. A server started here gets a slot (one port of the reserved range, one entry file that is also the
#          lock of the slot), runs detached so it outlives the call that started it, and is ended again by port and
#          command line, together with its whole process tree. A process is ended only when this script started it:
#          the port is inside the range, is not a default port of the owner (`owner-ports`, or a port the `run` setting
#          of docs/ai/config.md names), and the listening process is the registered process or a descendant of it.
#          The registered process is known by PID, creation time and command line, all three recorded at the start.
#          A descendant counts only when every process from it up to the registered one was created at or after
#          its parent, and so after the entry was made; with the registered process gone, only when that chain ends in
#          a process that names the recorded PID as its parent and was created after the entry, and only the branch
#          below that process that holds a listener of the port is ended, never a sibling branch. A time the system
#          does not tell, or a stamp that cannot be read, is a refusal. A project folder in a command line proves
#          nothing. Never by process name, never by PID alone: the processes found that way are ended one by one, on
#          Windows each only while its PID still has the creation time that was checked. Every change of an entry file
#          happens under one lock of the registry, and only while the file still holds the entry the change was
#          decided for. A watchdog (a hidden subcommand of this script, started detached) ends a server at its
#          deadline. The module also serves other scripts and hooks: `Entry`, `load_entries`, `entry_alive`,
#          `live_entries`, `tidy`. Stdlib only (plus actlib for the project root).
#
# Configuration: a section of docs/project/testing.md, found by the line `<!-- act:test-env -->` and read up to the
#          next `## ` heading, as `- key: value` lines:
#            - ports: 3260-3269           required: the range of the test servers (slot n has port first + n - 1)
#            - owner-ports: 3000, 3001    default ports of the owner; never touched, even inside the range (a port
#                                         `run` in docs/ai/config.md names, as `--port N`, `-p N` or `:N`, counts too)
#            - slots: 10                  default: the number of ports
#            - max-runtime: 60            minutes (a decimal is fine), default 60
#            - build-dir: .test/{slot}    pattern for `{dir}` when `--dir` is not given; `{slot}` and `{task}`
#            - test-data-prefix: e2e-     documentation only, not read here
#
# Usage:   python .act/scripts/test_env.py start [--slot N] [--task ID] [--worker NAME] [--dir PATH]
#                                          [--max-runtime MIN] [--wait SEC] -- <command> [args ...]
#          python .act/scripts/test_env.py stop <port> | --slot N | --task ID
#          python .act/scripts/test_env.py list [--json]
#          python .act/scripts/test_env.py tidy [--task ID]
#          In the arguments of `start`, `{port}`, `{slot}` and `{dir}` are replaced; the environment gets `PORT`.
#          `{dir}` is `--dir`, else the `build-dir` pattern (a relative path is taken from the project root).
#          The command runs with the project root as working directory, `argv[0]` resolved like a shell would
#          (so `npm` finds `npm.cmd`); its output goes to `.act-local/test-env/slot-<n>.log`.
# Writes:  `.act-local/test-env/slot-<n>.json` (the entry: slot, port, pid, command, cmdline and created as the
#          system reports them, started, deadline, task, worker, dir, log), `slot-<n>.log` and the empty lock file
#          `.lock`; nothing else. The deadline counts `max-runtime` from the moment the port answers. Processes are
#          ended only through the rules above.
# Exit:    0 done; 1 `start` failed: the server did not answer within `--wait`, what answers on the port is not the
#          command this call started, the slot was taken over meanwhile or the started process cannot be identified
#          (what this call started is ended and its own entry removed, nothing else is touched); also 1 when the port
#          is still in use after `stop` or the registry lock was not free in time; 2 a usage error or a missing or
#          bad section (nothing written); 3 refused: the port is outside the range or an owner port, or the listener
#          is not one this script started (it keeps running, nothing is touched); 4 nothing listens on the port (a
#          leftover entry is removed); 5 no free slot. On success `start` prints the port alone as the first line of
#          stdout, details on stderr.
# Platforms: Windows (PowerShell for listeners, command lines and creation times; a process is ended through a handle
#          that also proves its creation time) and POSIX (lsof or ss, ps, signals, process groups, flock); the POSIX
#          branches are written to the same rules but have not been run by the author. There a process whose parent
#          ended is handed to another parent, so with the registered process gone nothing counts as its descendant.

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import actlib  # noqa: E402

WIN = sys.platform == "win32"
TESTING_MD = "docs/project/testing.md"
ENV_FOLDER = ".act-local/test-env"
LOCK_NAME = ".lock"
_MARK_RE = re.compile(r"<!--\s*act:test-env\s*-->")
_KEY_RE = re.compile(r"^\s*[-*]\s+([A-Za-z][A-Za-z0-9-]*)\s*:\s*(.*?)\s*$")
_RANGE_RE = re.compile(r"^(\d{1,5})\s*[-–—]\s*(\d{1,5})$")

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_NOTHING, EXIT_NO_SLOT = 0, 1, 2, 3, 4, 5

FREE_WAIT_SECONDS = 10.0       # after ending a server: how long the port may stay in use
STARTING_GRACE_SECONDS = 300.0  # an entry without a PID this young is a start still in progress
LOCK_WAIT_SECONDS = 30.0       # how long a call waits for the registry lock (it is held for a moment only)
END_WAIT_SECONDS = 3.0         # how long an ended process may take to be gone
# How far two readings of one creation time may lie apart. Windows tells it exactly, so none. POSIX tools tell it to
# the second, and some work it out from the uptime, so the same process can show the next second in a later call.
TIME_SLACK = timedelta(0) if WIN else timedelta(seconds=1)
WATCH_POLL_SECONDS = 1.0
DEFAULT_WAIT_SECONDS = 60.0
DEFAULT_MAX_RUNTIME_MINUTES = 60.0
TOOL_TIMEOUT_SECONDS = 60.0


class ConfigError(Exception):
    """The testing.md section is missing or malformed; the message says what to write."""


class ToolError(Exception):
    """A system tool needed to find a listener or a command line did not work."""


class RegistryBusy(Exception):
    """The registry lock was not free in time; nothing was changed under it."""


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Config:
    low: int
    high: int
    owner_ports: frozenset[int]
    slots: int
    max_runtime: float  # minutes
    build_dir: str
    run_ports: frozenset[int] = frozenset()  # ports `run` in docs/ai/config.md names; also part of owner_ports

    def port_of(self, slot: int) -> int:
        return self.low + slot - 1


def _parse_port(text: str, what: str) -> int:
    if not re.fullmatch(r"\d{1,5}", text) or not 1 <= int(text) <= 65535:
        raise ConfigError(f"{what}: `{text}` is not a port (1-65535)")
    return int(text)


_RUN_PORT_RES = (
    re.compile(r"(?<![\w-])(?:--port|-p)(?:\s+|=)(\d{1,5})(?!\d)"),  # --port N, --port=N, -p N
    re.compile(r"(?<!:):(\d{1,5})(?![\w:])"),                     # :N in host:port, a URL or a bare :N
)


def run_ports(text: str) -> frozenset[int]:
    """The ports a `run` command line names (`--port N`, `--port=N`, `-p N`, `:N`): the owner's, never touched."""
    found = {int(item) for pattern in _RUN_PORT_RES for item in pattern.findall(text)}
    return frozenset(port for port in found if 1 <= port <= 65535)


def load_config(root: Path) -> Config:
    """Read the `<!-- act:test-env -->` section of docs/project/testing.md; ConfigError names what is wrong."""
    path = root / TESTING_MD
    hint = f"add a section marked `<!-- act:test-env -->` with a line `- ports: <first>-<last>` to {TESTING_MD}"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ConfigError(f"{TESTING_MD} cannot be read ({exc.strerror or exc}); {hint}") from exc
    start = next((i for i, line in enumerate(lines) if _MARK_RE.search(line)), None)
    if start is None:
        raise ConfigError(f"{TESTING_MD} has no `<!-- act:test-env -->` section; {hint}")
    values: dict[str, str] = {}
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        match = _KEY_RE.match(line)
        if match:
            values[match.group(1).lower()] = match.group(2).strip().strip("`").strip()
    if "ports" not in values:
        raise ConfigError(f"the test-env section of {TESTING_MD} has no `- ports: <first>-<last>` line")
    match = _RANGE_RE.match(values["ports"])
    if not match:
        raise ConfigError(f"`ports: {values['ports']}` is not a range like `3260-3269`")
    low, high = _parse_port(match.group(1), "ports"), _parse_port(match.group(2), "ports")
    if low > high:
        raise ConfigError(f"`ports: {values['ports']}`: the first port is above the last")
    owner: set[int] = set()
    for part in values.get("owner-ports", "").split(","):
        if part.strip():
            owner.add(_parse_port(part.strip(), "owner-ports"))
    count = high - low + 1
    slots = count
    if "slots" in values:
        if not re.fullmatch(r"\d{1,5}", values["slots"]) or not 1 <= int(values["slots"]) <= count:
            raise ConfigError(f"`slots: {values['slots']}` must be a number from 1 to {count} (the number of ports)")
        slots = int(values["slots"])
    runtime = DEFAULT_MAX_RUNTIME_MINUTES
    if "max-runtime" in values:
        runtime = _parse_minutes(values["max-runtime"], "max-runtime")
    from_run = run_ports(actlib.read_config(root).get("run", ""))
    return Config(low, high, frozenset(owner) | from_run, slots, runtime, values.get("build-dir", ""), from_run)


def _parse_minutes(text: str, what: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise ConfigError(f"`{what}: {text}` is not a number of minutes") from None
    if not value > 0 or value > 24 * 60 * 30:
        raise ConfigError(f"`{what}: {text}` must be above 0 minutes (and at most 30 days)")
    return value


# ---------------------------------------------------------------------------
# Entries (.act-local/test-env/slot-<n>.json)
# ---------------------------------------------------------------------------

@dataclass
class Entry:
    slot: int
    port: int
    pid: int = 0        # the registered process: the command `start` ran (0 until it runs)
    command: list[str] = field(default_factory=list)
    cmdline: str = ""   # its command line as the system reported it at the start
    created: str = ""   # its creation time as the system reported it at the start (to the microsecond where known)
    started: str = ""   # when the slot was taken; with `pid` and `created` it tells this entry from any other
    deadline: str = ""
    task: str = ""
    worker: str = ""
    dir: str = ""
    log: str = ""

    def deadline_time(self) -> Optional[datetime]:
        return _parse_time(self.deadline)

    def started_time(self) -> Optional[datetime]:
        return _parse_time(self.started)

    def created_time(self) -> Optional[datetime]:
        return _parse_time(self.created)


def _now() -> datetime:
    return datetime.now().astimezone()


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds")


def _exact_stamp(moment: datetime) -> str:
    """A time with everything the system told (microseconds): a creation time is compared for equality."""
    return moment.isoformat(timespec="microseconds")


def _parse_time(text: str) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.astimezone()


def _parse_stamp(text: str) -> Optional[datetime]:
    """An ISO time as PowerShell's `ToString('o')` (up to 7 fraction digits, `Z`) or `isoformat` writes it."""
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?", text.strip())
    if not match:
        return None
    fraction = (match.group(2) or "0")[:6].ljust(6, "0")
    zone = "+00:00" if match.group(3) == "Z" else (match.group(3) or "")
    return _parse_time(f"{match.group(1)}.{fraction}{zone}")


def env_folder(root: Path) -> Path:
    return root / ENV_FOLDER


def entry_path(root: Path, slot: int) -> Path:
    return env_folder(root) / f"slot-{slot}.json"


def log_path(root: Path, slot: int) -> Path:
    return env_folder(root) / f"slot-{slot}.log"


def _entry_from_data(data: object) -> Entry:
    if not isinstance(data, dict):
        raise ValueError("entry is not an object")
    try:
        command = data.get("command", [])
        return Entry(
            slot=int(data["slot"]), port=int(data["port"]), pid=int(data.get("pid", 0)),
            command=[str(item) for item in command] if isinstance(command, list) else [],
            cmdline=str(data.get("cmdline", "")), created=str(data.get("created", "")),
            started=str(data.get("started", "")),
            deadline=str(data.get("deadline", "")), task=str(data.get("task", "")),
            worker=str(data.get("worker", "")), dir=str(data.get("dir", "")), log=str(data.get("log", "")))
    except (KeyError, TypeError) as exc:
        raise ValueError(f"entry field missing or wrong: {exc!r}") from exc


def _read_entry(path: Path) -> Optional[Entry]:
    try:
        return _entry_from_data(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def load_entries(root: Path) -> list[Entry]:
    """Every readable entry under .act-local/test-env/, ordered by slot; an unreadable file is skipped."""
    found: list[Entry] = []
    try:
        paths = list(env_folder(root).glob("slot-*.json"))
    except OSError:
        return []
    for path in paths:
        entry = _read_entry(path)
        if entry is not None:
            found.append(entry)
    return sorted(found, key=lambda item: item.slot)


def _entry_bytes(entry: Entry) -> bytes:
    return (json.dumps(asdict(entry), indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _write_entry(root: Path, entry: Entry) -> None:
    """Replace the entry file in one step (a reader never sees half of it)."""
    path = entry_path(root, entry.slot)
    temp = path.with_name(f"{path.name}.tmp")
    temp.write_bytes(_entry_bytes(entry))
    _replace_file(temp, path)


def _replace_file(source: Path, target: Path, attempts: int = 20, pause: float = 0.1) -> None:
    """os.replace, retried for about two seconds when Windows refuses it because a reader holds the target open."""
    for number in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if number == attempts - 1:
                raise
            time.sleep(pause)


def _create_entry(root: Path, entry: Entry) -> bool:
    """Create the entry file exclusively: that is the lock of the slot. False when the file exists."""
    env_folder(root).mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(entry_path(root, entry.slot), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(fd, "wb") as handle:
        handle.write(_entry_bytes(entry))
    return True


def _remove_entry(root: Path, slot: int, attempts: int = 20, pause: float = 0.1) -> bool:
    """Remove the entry file of a slot, then its log. True when the entry file is gone (the log may stay while a
    process still writes it). Windows refuses the removal while a reader holds the file open, so it is retried for
    about two seconds; False when the entry file is still there after that (the log is left with it)."""
    path = entry_path(root, slot)
    for number in range(attempts):
        try:
            path.unlink()
            break
        except FileNotFoundError:
            break
        except OSError:
            if number == attempts - 1:
                return False
            time.sleep(pause)
    try:
        log_path(root, slot).unlink()
    except OSError:
        pass
    return True


def _open_locked(path: Path) -> int:
    """Open the file and take the system's exclusive lock on it without waiting. OSError when it cannot be had now."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        if WIN:
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise
    return fd


@contextmanager
def _registry_lock(root: Path) -> Iterator[None]:
    """Hold the one lock of this project's registry. Every creation, replacement and removal of an entry file happens
    under it, together with the reading that decides it, so two calls never judge or change the same file at once.
    It is a lock of the system on `.act-local/test-env/.lock` (the file stays, empty): the system releases it when
    its holder ends, so there is never a stale lock to judge. Not reentrant: nothing that is called under it takes it
    again. RegistryBusy when it is not free within LOCK_WAIT_SECONDS."""
    folder = env_folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    end = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fd = _open_locked(folder / LOCK_NAME)
            break
        except OSError as exc:
            if time.monotonic() >= end:
                raise RegistryBusy(f"the registry lock {ENV_FOLDER}/{LOCK_NAME} was not free within "
                                   f"{LOCK_WAIT_SECONDS:g} s ({type(exc).__name__}: {exc})") from exc
            time.sleep(0.05)
    try:
        yield
    finally:
        if WIN:  # release the byte lock explicitly; closing alone leaves it to the system's own timing
            import msvcrt
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass  # closing the file below releases it all the same
        os.close(fd)


def _same_entry(current: Optional[Entry], known: Entry) -> bool:
    """True when `current` (what the file holds now) is the entry `known`: same start, PID and creation time."""
    return current is not None and (current.started, current.pid, current.created) == (
        known.started, known.pid, known.created)


def _drop_entry(root: Path, entry: Entry) -> bool:
    """Remove an entry that was read or written earlier (with its log), under the registry lock and only while the
    file still holds that very entry: a slot taken over in the meantime stays. True when it was removed."""
    with _registry_lock(root):
        if not _same_entry(_read_entry(entry_path(root, entry.slot)), entry):
            return False
        return _remove_entry(root, entry.slot)


def _update_entry(root: Path, known: Entry, new: Entry) -> bool:
    """Replace the entry `known` by `new`, under the registry lock and only while the file still holds `known`.
    False when it holds another entry or is gone: nothing is written then. OSError when the writing fails."""
    with _registry_lock(root):
        if not _same_entry(_read_entry(entry_path(root, known.slot)), known):
            return False
        _write_entry(root, new)
        return True


# ---------------------------------------------------------------------------
# Processes and ports
# ---------------------------------------------------------------------------

def pid_alive(pid: int) -> bool:
    """Cheap check that a process with this PID exists (no PowerShell, no child process)."""
    if pid <= 0:
        return False
    if WIN:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: the process exists
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    try:  # a zombie (ended, not yet collected) is gone for our purpose
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        return stat.rsplit(")", 1)[-1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def entry_alive(entry: Entry) -> bool:
    """True when the registered process still exists (a PID check only; the port is not looked at)."""
    return pid_alive(entry.pid)


def live_entries(root: Path) -> list[Entry]:
    return [entry for entry in load_entries(root) if entry_alive(entry)]


def port_listening(port: int) -> bool:
    """True when something accepts a connection on the port, on IPv4 or IPv6 loopback (a connection to itself, which an
    ephemeral target port can give, does not count)."""
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.5)
                sock.connect((host, port))
                if sock.getsockname() == sock.getpeername():
                    continue  # the OS chose the target port as the source port: the socket connected to itself
                return True
        except OSError:
            continue
    return False


def _wait_free(port: int, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while True:
        if not port_listening(port):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)


def _run_tool(argv: list[str], what: str, env: Optional[dict[str, str]] = None) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=TOOL_TIMEOUT_SECONDS,
                              check=False, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ToolError(f"{what} failed ({type(exc).__name__}: {exc})") from exc


def _powershell(script: str) -> str:
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        raise ToolError("PowerShell not found")
    done = _run_tool([exe, "-NoProfile", "-NonInteractive", "-Command",
                      "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + script], "PowerShell")
    if done.returncode != 0:  # an empty answer from a failed call must never read as "nothing there"
        raise ToolError(f"PowerShell ended with exit code {done.returncode} "
                        f"({done.stderr.decode('utf-8', errors='replace').strip()[:160] or 'no error text'})")
    return done.stdout.decode("utf-8-sig", errors="replace")


def _ints(text: str) -> list[int]:
    return [int(item) for item in re.findall(r"\d+", text)]


def listener_pids(port: int) -> list[int]:
    """PIDs of the live processes that listen on the port; ToolError when no tool could tell."""
    if WIN:
        out = _powershell(f"(Get-NetTCPConnection -LocalPort {port} -ErrorAction SilentlyContinue"
                          f" | Where-Object RemotePort -eq 0).OwningProcess")
        pids = _ints(out)
    else:
        lsof, ss = shutil.which("lsof"), shutil.which("ss")
        if lsof:
            pids = _ints(_run_tool([lsof, "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], "lsof").stdout.decode(
                "utf-8", errors="replace"))
        elif ss:
            pids = []
            text = _run_tool([ss, "-ltnp"], "ss").stdout.decode("utf-8", errors="replace")
            for line in text.splitlines():
                columns = line.split()
                if len(columns) > 3 and columns[3].endswith(f":{port}"):
                    pids += [int(item) for item in re.findall(r"pid=(\d+)", line)]
        else:
            raise ToolError("neither lsof nor ss is installed: the listener of a port cannot be found")
    return sorted({pid for pid in pids if pid > 0 and pid_alive(pid)})


@dataclass(frozen=True)
class ProcInfo:
    ppid: int
    created: Optional[datetime]  # timezone-aware; None when the system did not say (POSIX: whole seconds only)
    cmdline: str


_PS_LINE_RE = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\w{3}\s+\w{3}\s+\d+\s+\d\d:\d\d:\d\d\s+\d{4})\s+(.*)$")


def process_table() -> dict[int, ProcInfo]:
    """PID -> parent, creation time and command line of every process, from one call of the system tool: one
    snapshot, so what is concluded from it holds for one moment. Windows: line breaks and tabs inside a command line
    come as one blank, so one process is exactly one line and no command line can pass for another row. ToolError
    when the snapshot does not list this very process: a listing that misses the one process known to exist is not
    to be trusted for any other."""
    table: dict[int, ProcInfo] = {}
    if WIN:
        out = _powershell(
            "Get-CimInstance Win32_Process | ForEach-Object { $c = ''; if ($_.CreationDate) "
            "{ $c = $_.CreationDate.ToUniversalTime().ToString('o') }; "
            "$l = \"$($_.CommandLine)\" -replace '[\\r\\n\\t]+', ' '; "
            '"$($_.ProcessId)`t$($_.ParentProcessId)`t$c`t$l" }')
        for line in out.split("\n"):
            parts = line.split("\t")
            if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit():
                table[int(parts[0])] = ProcInfo(int(parts[1]), _parse_stamp(parts[2]), parts[3].strip())
    else:
        _read_ps_table(table)
    if os.getpid() not in table:
        raise ToolError(f"the process listing does not show this process ({os.getpid()}), so it cannot be trusted "
                        f"({len(table)} processes listed)")
    return table


def _read_ps_table(table: dict[int, ProcInfo]) -> None:
    """POSIX: fill `table` from `ps`."""
    done = _run_tool(["ps", "-e", "-o", "pid=,ppid=,lstart=,args="], "ps", env=dict(os.environ, LC_ALL="C"))
    for line in done.stdout.decode("utf-8", errors="replace").splitlines():
        match = _PS_LINE_RE.match(line)
        if not match:
            continue
        try:
            created: Optional[datetime] = datetime.strptime(match.group(3), "%a %b %d %H:%M:%S %Y").astimezone()
        except ValueError:
            created = None
        table[int(match.group(1))] = ProcInfo(int(match.group(2)), created, match.group(4).strip())


def _own_processes(entry: Optional[Entry], table: dict[int, ProcInfo], listeners: Optional[list[int]] = None
                   ) -> list[int]:
    """The processes of the snapshot `table` that this script started for `entry`, a parent always before its
    children; empty when none is shown to be one. `listeners` are the PIDs that listen on the entry's port.

    The registered process counts when the snapshot has its PID with the creation time and the command line that were
    recorded at the start, and that time is not before the entry was made (PID, time and line together: a reused PID
    has another time). Below it a process counts when its creation time is known and not before that of the parent
    it names; a process older than its "parent" names a number that went to a new process, and nothing below it is
    looked at. With the registered PID gone from the snapshot, the same holds below that number, and the first level
    must not be older than the entry (to the second) nor than the recorded creation time; of the first-level
    branches (a child of that number with all its descendants) only those that hold one of `listeners` count: a
    process that merely names the number as its parent, with no listener in its branch, is left alone (the number
    may have gone to a new process that started it). Two readings of the same time may differ by TIME_SLACK. What cannot be compared (no time from the system, a stamp in the entry
    that cannot be read) is never taken."""
    if entry is None or entry.pid <= 0:
        return []
    begun = entry.started_time()
    if begun is None:
        return []
    floor = begun.replace(microsecond=0) - TIME_SLACK
    born = entry.created_time()
    root = table.get(entry.pid)
    if root is None:
        since = floor if born is None else max(floor, born - TIME_SLACK)
    elif (born is not None and born >= floor and root.created is not None and abs(root.created - born) <= TIME_SLACK
          and entry.cmdline and root.cmdline == entry.cmdline):
        since = root.created  # the snapshot's own value: what is compared below comes from the same call
    else:
        return []  # the PID lives on as another process, or what was recorded cannot be compared
    children: dict[int, list[int]] = {}
    for pid, info in table.items():
        children.setdefault(info.ppid, []).append(pid)
    seen = {entry.pid}

    def below(parent: int, parent_time: datetime) -> list[int]:
        found: list[int] = []
        pending = [(parent, parent_time)]
        while pending:
            top, top_time = pending.pop()
            for pid in sorted(children.get(top, [])):
                made = table[pid].created
                if pid in seen or made is None or made < top_time:
                    continue
                seen.add(pid)
                found.append(pid)
                pending.append((pid, made))
        return found

    if root is not None:
        return [entry.pid] + below(entry.pid, since)
    own: list[int] = []
    for first in sorted(children.get(entry.pid, [])):
        made = table[first].created
        if first in seen or made is None or made < since:
            continue
        seen.add(first)
        branch = [first] + below(first, made)
        if any(pid in branch for pid in listeners or []):
            own += branch
    return own


def _own_group(entry: Optional[Entry], own: list[int]) -> Optional[int]:
    """POSIX: the process group of the registered process, when that process is among the own ones and leads its
    group (`start` gave it a session of its own). None otherwise, and on Windows."""
    if WIN or entry is None or entry.pid not in own:
        return None
    try:
        return entry.pid if os.getpgid(entry.pid) == entry.pid else None
    except OSError:
        return None


def _handle_created_windows(kernel32: object, handle: object) -> Optional[datetime]:
    """The creation time a process handle shows (also after the process ended, while the handle is open), or None.
    `kernel32` has `GetProcessTimes` declared as in `_end_process_windows`."""
    import ctypes
    from ctypes import wintypes
    times = [wintypes.FILETIME() for _ in range(4)]  # creation, exit, kernel, user
    if not kernel32.GetProcessTimes(handle, *(ctypes.byref(item) for item in times)):  # type: ignore[attr-defined]
        return None
    ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime  # steps of 100 ns since 1601-01-01 UTC
    return datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ticks // 10)


def _popen_created(proc: subprocess.Popen[bytes]) -> Optional[datetime]:
    """Windows: the creation time of the command a `start` call started, from the handle `Popen` holds. That handle
    stays valid after the command ended, as long as it is open, so this works for a command that ended at once;
    the PID cannot have gone to another process meanwhile. None on POSIX and when the system does not tell."""
    handle = getattr(proc, "_handle", None)
    if not WIN or handle is None:
        return None
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    return _handle_created_windows(kernel32, int(handle))


def _end_process_windows(pid: int, created: Optional[datetime]) -> None:
    """End one process through a handle, and only when that very handle shows the creation time `created` (the
    snapshot's; the system tool has it to the microsecond): a PID that went to another process since the snapshot is
    left alone. Waits a moment until the process is gone. Nothing happens when the process cannot be opened (it is
    gone, or it is not this user's)."""
    import ctypes
    from ctypes import wintypes
    if created is None:
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    handle = kernel32.OpenProcess(0x0001 | 0x1000 | 0x00100000, False, pid)
    if not handle:
        return
    try:
        if _handle_created_windows(kernel32, handle) != created:
            return
        if kernel32.TerminateProcess(handle, 1):
            kernel32.WaitForSingleObject(handle, int(END_WAIT_SECONDS * 1000))
    finally:
        kernel32.CloseHandle(handle)


def _end_pids_posix(pids: list[int], group: Optional[int]) -> None:
    import signal
    own = {os.getpid(), os.getppid(), 0, 1}
    pids = [pid for pid in pids if pid not in own]

    def alive_left() -> list[int]:
        return [pid for pid in pids if pid_alive(pid)]

    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        if group is not None and group not in own:
            try:
                os.killpg(group, sig)
            except OSError:
                pass
        for pid in reversed(pids):  # children first
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        end = time.monotonic() + END_WAIT_SECONDS
        while alive_left() and time.monotonic() < end:
            time.sleep(0.1)
        if not alive_left():
            return


def _end_processes(pids: list[int], table: dict[int, ProcInfo], group: Optional[int] = None) -> None:
    """End processes of the snapshot `table`, each on its own (`pids` lists a parent before its children). Windows:
    in that order, so a parent that would start an ended child again is gone first; each through a handle that
    proves the creation time, and with no tree walk by a system tool, which would follow parent numbers without
    looking at any time. POSIX: signals, to `group` as well (the process group the registered process leads).
    Never this process itself. Best effort, never raises."""
    pids = [pid for pid in pids if pid != os.getpid()]
    if WIN:
        for pid in pids:
            _end_process_windows(pid, table[pid].created)
    else:
        _end_pids_posix(pids, group)


# ---------------------------------------------------------------------------
# Stopping: the checks of "is this a test server of this project"
# ---------------------------------------------------------------------------

FALLBACK_HINT = ("to end it anyway, first check by hand that it is yours, then follow the recipe in "
                 ".act/rules/topics/test-env.md (section \"Without the script\"), R-safe-dev-server")


def _foreign_lines(port: int, pids: list[int], table: dict[int, ProcInfo]) -> list[str]:
    """One line for each of these listeners (none of them is among the own processes), saying what it is."""
    lines: list[str] = []
    for pid in pids:
        info = table.get(pid)
        if info is None or not info.cmdline:
            lines.append(f"the command line of process {pid} (port {port}) cannot be read")
        else:
            lines.append(f"process {pid} on port {port} is not a test server this script started "
                         f"(command line: {info.cmdline[:160]})")
    return lines


def _own_listeners(entry: Entry) -> list[int]:
    """The listeners of the entry's port that are among its own processes. ToolError when a tool cannot tell."""
    pids = listener_pids(entry.port)
    if not pids:
        return []
    own = _own_processes(entry, process_table(), pids)
    return [pid for pid in pids if pid in own]


def _end_own(entry: Entry) -> None:
    """End every process this script started for the entry, as a new snapshot shows them (with its process gone, the
    branches that hold a listener of its port). Best effort: nothing is ended when the snapshot cannot be had."""
    try:
        table = process_table()
        listeners = [] if entry.pid in table else listener_pids(entry.port)  # needed only with the root gone
    except ToolError:
        return
    own = _own_processes(entry, table, listeners)
    _end_processes(own, table, _own_group(entry, own))


def stop_port(root: Path, cfg: Config, port: int, entry: Optional[Entry]) -> tuple[int, list[str]]:
    """The `stop` of one port. Returns (exit code, report lines); on a refusal nothing was touched. Every listener
    must be among the own processes of the entry (`_own_processes`, one snapshot); then all of those are ended."""
    if not cfg.low <= port <= cfg.high:
        return EXIT_REFUSED, [f"port {port} is outside the test range {cfg.low}-{cfg.high}: refused, nothing touched"]
    if port in cfg.owner_ports:
        source = "run in docs/ai/config.md" if port in cfg.run_ports else "owner-ports"
        return EXIT_REFUSED, [f"port {port} is a default port of the owner ({source}): refused, nothing touched"]
    try:
        pids = listener_pids(port)
        table = process_table() if (pids or entry is not None) else {}
    except ToolError as exc:
        return EXIT_REFUSED, [f"port {port}: cannot verify the listener ({exc}): refused, nothing touched"]
    own = _own_processes(entry, table, pids)
    foreign = _foreign_lines(port, [pid for pid in pids if pid not in own], table)
    if foreign:
        return EXIT_REFUSED, [f"{line}: refused, nothing touched" for line in foreign] + [FALLBACK_HINT]
    if not pids:
        if entry is not None and entry.pid in own:  # started, never listened (or stopped listening): still ours
            _end_processes(own, table, _own_group(entry, own))
        dropped = entry is not None and _drop_entry(root, entry)
        return EXIT_NOTHING, [f"nothing listens on port {port}" + ("; the entry was removed" if dropped else "")]
    _end_processes(own, table, _own_group(entry, own))
    if not _wait_free(port, FREE_WAIT_SECONDS):
        return EXIT_FAILED, [f"port {port} is still in use {FREE_WAIT_SECONDS:.0f} s after the server was ended"]
    if entry is not None:
        _drop_entry(root, entry)
    return EXIT_OK, [f"stopped the test server on port {port}"]


def _entry_for_port(root: Path, port: int) -> Optional[Entry]:
    return next((entry for entry in load_entries(root) if entry.port == port), None)


# ---------------------------------------------------------------------------
# Tidy
# ---------------------------------------------------------------------------

def _tidy(root: Path, task: Optional[str], stop: bool) -> tuple[list[str], bool]:
    lines: list[str] = []
    failed = False
    try:
        cfg: Optional[Config] = load_config(root)
    except ConfigError:
        cfg = None
    now = _now()
    entries = load_entries(root)
    for entry in entries:
        label = f"slot {entry.slot} (port {entry.port})"
        if entry.pid <= 0:
            begun = entry.started_time()
            if begun is not None and (now - begun).total_seconds() < STARTING_GRACE_SECONDS:
                continue  # a start in progress
        alive = entry_alive(entry)
        listening = port_listening(entry.port)
        due = entry.deadline_time()
        expired = due is not None and now >= due
        chosen = stop and ((task is not None and entry.task == task) or expired)
        if not alive and not listening:
            if _drop_entry(root, entry):
                lines.append(f"{label}: process gone and port free: entry removed")
            continue
        if chosen:
            why = f"task {task}" if task is not None and entry.task == task else "deadline passed"
            if cfg is None:
                lines.append(f"{label}: {why}, but {TESTING_MD} has no usable test-env section: left alone")
                continue
            code, report = stop_port(root, cfg, entry.port, entry)
            if code == EXIT_REFUSED and not alive and not any("cannot verify" in item for item in report):
                # the registered process is gone and the listener is not shown to be ours
                if _drop_entry(root, entry):
                    lines.append(f"{label}: {why}: process {entry.pid} is gone and another process listens on port "
                                 f"{entry.port}: entry dropped, that process is not ended")
                continue
            outcome = {EXIT_OK: "stopped", EXIT_NOTHING: "nothing was listening, entry removed",
                       EXIT_REFUSED: "refused: a foreign listener is not ended", EXIT_FAILED: "port still in use"}[code]
            lines.append(f"{label}: {why}: {outcome}")
            lines += [f"  {item}" for item in report if code in (EXIT_REFUSED, EXIT_FAILED)]
            failed = failed or code == EXIT_FAILED
            continue
        if not alive and listening:
            lines.append(f"{label}: process {entry.pid} is gone but another process listens on port {entry.port}: "
                         "entry kept, that process is not ended")
    known = {entry.slot for entry in entries}
    try:
        for path in env_folder(root).glob("slot-*.log"):
            match = re.fullmatch(r"slot-(\d+)\.log", path.name)
            if not match or int(match.group(1)) in known:
                continue
            with _registry_lock(root):  # no start takes the slot between the look and the removal
                if not entry_path(root, int(match.group(1))).exists():
                    path.unlink()
                    lines.append(f"removed log without an entry: {path.name}")
    except OSError:
        pass
    return lines, failed


def tidy(root: Path, task: Optional[str] = None, stop: bool = True) -> list[str]:
    """Remove the entries whose process is gone and whose port is free (with their log) and report the rest.
    With `stop`, a live server whose deadline passed, and with `task` also the live ones of that task, are stopped
    by the same checks as `stop`; a listener not shown to be this script's own on a registered port is reported,
    never ended, and an entry whose registered process is gone is dropped then. With
    `stop=False` nothing is ended. Returns report lines."""
    return _tidy(root, task, stop)[0]


# ---------------------------------------------------------------------------
# Starting
# ---------------------------------------------------------------------------

def _spawn_detached(argv: list[str], cwd: Path, env: Optional[dict[str, str]], out: object) -> subprocess.Popen[bytes]:
    """Start a process that outlives this one: its own process group or session, no visible console, output to `out`."""
    kwargs: dict[str, object] = dict(cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
    if not WIN:
        return subprocess.Popen(argv, start_new_session=True, **kwargs)  # type: ignore[arg-type]
    # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW: a hidden console, so a `.cmd` root's children open no window
    flags = 0x00000200 | 0x08000000
    try:
        return subprocess.Popen(argv, creationflags=flags | 0x01000000, **kwargs)  # type: ignore[arg-type]
    except OSError:  # CREATE_BREAKAWAY_FROM_JOB: refused when the job does not allow a breakaway
        _say("test_env: note: the job this call runs in does not allow a breakaway; the process starts inside it and "
             "may end when that job ends")
        return subprocess.Popen(argv, creationflags=flags, **kwargs)  # type: ignore[arg-type]


def _neutral_cwd() -> Path:
    """A working directory outside the project, so a lingering watchdog never pins a project folder."""
    return Path(os.environ.get("SystemRoot", "C:/Windows")) if WIN else Path("/")


def _claim_slot(root: Path, entry: Entry) -> bool:
    """Take the slot: create its entry file exclusively. A leftover entry is removed first, with its log: its
    registered process is gone and its port is free, or it never got a process and is older than a start takes, or
    the file cannot be read and is older than a minute. Looking, removing and creating happen under the registry
    lock, so no second call judges the same file or takes the slot in between. False when the slot is in use."""
    with _registry_lock(root):
        if _create_entry(root, entry):
            return True
        path = entry_path(root, entry.slot)
        old = _read_entry(path)
        if old is None:
            try:
                if time.time() - path.stat().st_mtime < 60:
                    return False  # not readable and young: left alone
            except OSError:
                pass  # gone meanwhile (not through this script, which holds the lock)
        else:
            begun = old.started_time()
            if old.pid <= 0 and begun is not None and (_now() - begun).total_seconds() < STARTING_GRACE_SECONDS:
                return False  # a start in progress
            if entry_alive(old) or port_listening(old.port):
                return False
        return _remove_entry(root, entry.slot) and _create_entry(root, entry)


def _log_tail(path: Path, lines: int = 12) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def _say(text: str) -> None:
    print(text, file=sys.stderr)


def _end_started(entry: Entry, proc: subprocess.Popen[bytes]) -> None:
    """End what a `start` call started, and nothing else: the own processes of its entry by the rules of `stop`; the
    command itself, when it still runs then, through the handle this call holds (exact, whatever a snapshot could
    show), and after it what it had started (those name the recorded PID as their parent)."""
    _end_own(entry)
    if proc.poll() is None:
        proc.kill()
        try:
            proc.wait(timeout=END_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        _end_own(entry)


def _fail_start(root: Path, entry: Entry, proc: subprocess.Popen[bytes], why: str) -> int:
    """A `start` that failed after its command ran takes back what it did, and only that: its processes are ended,
    and its entry (with the log) is removed while the file still holds it; a slot that holds the entry of another
    call by now is left as it is. Says `why` and what was done, with the end of the log when it was this call's."""
    tail = _log_tail(root / entry.log)
    _end_started(entry, proc)
    if _drop_entry(root, entry):
        _say(f"test_env: {why}: what this call started was ended and its entry removed"
             + (f"\nlast log lines:\n{tail}" if tail else ""))
    else:
        _say(f"test_env: {why}: what this call started was ended; slot {entry.slot} holds the entry of another call "
             "by now, which is untouched")
    return EXIT_FAILED


def _finish_start(root: Path, entry: Entry, proc: subprocess.Popen[bytes], wait: float, runtime: float) -> int:
    """`start` from the moment its command runs: record which process it is, wait for the port, and report success
    only when the answer comes from that command and the slot is still this call's. `entry` is the slot's entry as
    the file holds it (no PID yet); it is filled here. The handle `proc` stays open to the end of the call: until
    then Windows gives its PID to no other process, so what the system says about that PID now is said about the
    command started here."""
    claimed = replace(entry)
    entry.pid = proc.pid
    problem = ""
    try:
        info = process_table().get(proc.pid)
        if info is not None and info.created is not None and info.cmdline:
            entry.created, entry.cmdline = _exact_stamp(info.created), info.cmdline
        elif proc.poll() is None:
            problem = "the system tells no creation time or command line for it"
        else:  # the command ended at once; only something it started can still answer (found by the recorded PID)
            made = _popen_created(proc)  # the handle still knows when it was made (no command line is known then)
            if made is not None:
                entry.created = _exact_stamp(made)
    except ToolError as exc:
        problem = str(exc)
    if problem:
        _end_started(entry, proc)
        _drop_entry(root, claimed)
        _say(f"test_env: process {proc.pid} cannot be identified ({problem}), so `stop` could never take it for a "
             "server of this script: it was ended and the entry removed")
        return EXIT_FAILED
    try:
        registered = _update_entry(root, claimed, entry)
    except OSError as exc:
        _end_started(entry, proc)
        _drop_entry(root, claimed)
        _say(f"test_env: cannot write the entry of slot {entry.slot} ({type(exc).__name__}: {exc}); the server was "
             "stopped")
        return EXIT_FAILED
    if not registered:
        _end_started(entry, proc)
        _say(f"test_env: slot {entry.slot} went to another call before this one had registered its process: what "
             "this call started was ended, the other entry is untouched")
        return EXIT_FAILED
    try:
        _spawn_detached([sys.executable, str(Path(__file__).resolve()), "_watch", "--root", str(root),
                         "--slot", str(entry.slot), "--token", entry.started],
                        _neutral_cwd(), None, subprocess.DEVNULL)
    except OSError as exc:
        _say(f"test_env: warning: the watchdog did not start ({exc}); the deadline is enforced by `tidy` only")

    end = time.monotonic() + wait
    while not port_listening(entry.port):
        if time.monotonic() >= end:
            return _fail_start(root, entry, proc, f"nothing answers on port {entry.port} after {wait:g} s")
        time.sleep(0.2)
    # The port answers. That alone says nothing: the command may have ended and another call may have taken the slot
    # and serve there, or a foreign process may listen. Success needs a listener among this entry's own processes
    # and, under the registry lock, a file that still holds this entry.
    reason = ""
    try:
        if not _own_listeners(entry):
            reason = f"port {entry.port} answers, but not from a process this call started"
    except ToolError as exc:
        reason = f"what answers on port {entry.port} cannot be verified ({exc})"
    if not reason:
        ready = replace(entry, deadline=_stamp(_now() + timedelta(seconds=runtime * 60)))
        try:
            if _update_entry(root, entry, ready):
                entry = ready
            else:
                reason = f"slot {entry.slot} went to another call while this one waited for its port"
        except OSError as exc:  # the entry keeps its earlier, shorter deadline; the server runs, the caller needs it
            _say(f"test_env: warning: the entry of slot {entry.slot} could not be updated ({type(exc).__name__}: "
                 f"{exc}); its deadline stays at the first estimate")
    if reason:
        return _fail_start(root, entry, proc, reason)
    print(entry.port, flush=True)
    _say(f"test_env: slot {entry.slot}, port {entry.port}, process {entry.pid}, until {entry.deadline}, "
         f"log {entry.log}" + (f", dir {entry.dir}" if entry.dir else ""))
    return EXIT_OK


def cmd_start(root: Path, cfg: Config, args: argparse.Namespace, command: list[str]) -> int:
    if not command:
        _say("test_env: no command: write it after `--`, e.g. `start -- npm run dev -- --port {port}`")
        return EXIT_USAGE
    if args.slot is not None and not 1 <= args.slot <= cfg.slots:
        _say(f"test_env: --slot must be from 1 to {cfg.slots}")
        return EXIT_USAGE
    runtime = cfg.max_runtime
    if args.max_runtime is not None:
        try:
            runtime = _parse_minutes(str(args.max_runtime), "--max-runtime")
        except ConfigError as exc:
            _say(f"test_env: {exc}")
            return EXIT_USAGE
    if args.wait < 0:
        _say("test_env: --wait must not be negative")
        return EXIT_USAGE
    pattern = args.dir or cfg.build_dir
    if any("{dir}" in item for item in command) and not pattern:
        _say("test_env: the command uses {dir}: give --dir or a `build-dir` line in the test-env section")
        return EXIT_USAGE
    program = shutil.which(command[0])
    if program is None:
        _say(f"test_env: `{command[0]}` is not found on PATH")
        return EXIT_USAGE

    started = _now()
    entry: Optional[Entry] = None
    for slot in ([args.slot] if args.slot is not None else range(1, cfg.slots + 1)):
        port = cfg.port_of(slot)
        if port in cfg.owner_ports:
            continue
        folder = ""
        if pattern:
            folder = pattern.replace("{slot}", str(slot)).replace("{task}", args.task or "adhoc")
            if not Path(folder).is_absolute():
                folder = str(root / folder)
        candidate = Entry(slot=slot, port=port, command=list(command), started=_stamp(started),
                          deadline=_stamp(started + timedelta(seconds=args.wait + runtime * 60)),
                          task=args.task or "", worker=args.worker or "", dir=folder,
                          log=f"{ENV_FOLDER}/slot-{slot}.log")
        if not _claim_slot(root, candidate):
            continue
        if port_listening(port):  # in use by someone else: not ours to take
            _drop_entry(root, candidate)
            continue
        entry = candidate
        break
    if entry is None:
        _say(f"test_env: no free slot in {cfg.low}-{cfg.high} (slots: {cfg.slots}); `list` shows the entries, "
             "`tidy` removes dead ones")
        return EXIT_NO_SLOT

    argv = [program] + [item.replace("{port}", str(entry.port)).replace("{slot}", str(entry.slot))
                        .replace("{dir}", entry.dir) for item in command[1:]]
    env = dict(os.environ, PORT=str(entry.port))
    try:
        with open(root / entry.log, "ab") as log:
            proc = _spawn_detached(argv, root, env, log)
    except OSError as exc:
        _drop_entry(root, entry)
        _say(f"test_env: cannot start `{command[0]}` ({type(exc).__name__}: {exc})")
        return EXIT_FAILED
    try:
        return _finish_start(root, entry, proc, args.wait, runtime)
    except RegistryBusy:  # the registry cannot be had: end what runs, `main` says why; the entry is left to `tidy`
        entry.pid = proc.pid
        _end_started(entry, proc)
        raise


# ---------------------------------------------------------------------------
# Stop, list, watchdog
# ---------------------------------------------------------------------------

def cmd_stop(root: Path, cfg: Config, args: argparse.Namespace) -> int:
    chosen = [value is not None for value in (args.port, args.slot, args.task)]
    if sum(chosen) != 1:
        _say("test_env: stop takes exactly one of <port>, --slot N, --task ID")
        return EXIT_USAGE
    if args.port is not None:
        ports = [args.port]
    elif args.slot is not None:
        if not 1 <= args.slot <= cfg.slots:
            _say(f"test_env: --slot must be from 1 to {cfg.slots}")
            return EXIT_USAGE
        ports = [cfg.port_of(args.slot)]
    else:
        ports = [entry.port for entry in load_entries(root) if entry.task == args.task]
        if not ports:
            print(f"no entry for task {args.task}")
            return EXIT_NOTHING
    codes: list[int] = []
    for port in ports:
        code, report = stop_port(root, cfg, port, _entry_for_port(root, port))
        codes.append(code)
        for line in report:
            print(line, file=sys.stdout if code == EXIT_OK else sys.stderr)
    for code in (EXIT_FAILED, EXIT_REFUSED, EXIT_OK):
        if code in codes:
            return code
    return EXIT_NOTHING


def cmd_list(root: Path, as_json: bool) -> int:
    rows = []
    for entry in load_entries(root):
        row = asdict(entry)
        row["alive"] = entry_alive(entry)
        row["listening"] = port_listening(entry.port)
        rows.append(row)
    if as_json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return EXIT_OK
    if not rows:
        print("no test servers registered")
        return EXIT_OK
    print(f"{'slot':>4} {'port':>5} {'pid':>7} {'alive':<5} {'listening':<9} {'task':<10} {'worker':<12} until")
    for row in rows:
        print(f"{row['slot']:>4} {row['port']:>5} {row['pid']:>7} {str(row['alive']).lower():<5} "
              f"{str(row['listening']).lower():<9} {row['task']:<10} {row['worker']:<12} {row['deadline']}")
    return EXIT_OK


def cmd_watch(root: Path, slot: int, token: str) -> int:
    """The watchdog: ends the server of a slot when its deadline passes; exits when the entry is gone or replaced,
    or when the server is gone on its own (it leaves the entry to `tidy`)."""
    while True:
        entry = _read_entry(entry_path(root, slot))
        if entry is None or entry.started != token:
            return EXIT_OK
        due = entry.deadline_time()
        if due is not None and _now() >= due:
            try:
                cfg = load_config(root)
            except ConfigError:
                return EXIT_FAILED
            stop_port(root, cfg, entry.port, entry)
            return EXIT_OK
        if entry.pid > 0 and not entry_alive(entry) and not port_listening(entry.port):
            return EXIT_OK  # nothing left to end; `tidy` removes the entry
        time.sleep(WATCH_POLL_SECONDS)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Start, list and stop the test servers of this project on the port range of the "
                    "`<!-- act:test-env -->` section of docs/project/testing.md. Only servers this script started "
                    "are ended: port in the range, not an owner port, and the registered process or its descendant. "
                    "Exit 0 done, 1 failed, 2 usage or section error, 3 refused, "
                    "4 nothing listens, 5 no free slot.")
    sub = parser.add_subparsers(dest="command", metavar="command", required=True)
    start = sub.add_parser("start", help="start a command on a free slot; prints the port",
                           description="Start a command detached on a free slot and wait until its port answers. "
                                       "Write the command after `--`; {port}, {slot} and {dir} in its arguments "
                                       "are replaced, PORT is in its environment.",
                           usage="%(prog)s [--slot N] [--task ID] [--worker NAME] [--dir PATH] [--max-runtime MIN] "
                                 "[--wait SEC] -- command [args ...]")
    start.add_argument("--slot", type=int, help="use this slot only (default: the first free one)")
    start.add_argument("--task", help="task id the server belongs to (`stop --task`, `tidy --task`)")
    start.add_argument("--worker", help="name of the worker that starts it")
    start.add_argument("--dir", help="value of {dir}; default: the `build-dir` pattern of the section")
    start.add_argument("--max-runtime", type=float, metavar="MIN",
                       help="minutes until the watchdog ends the server (default: `max-runtime` of the section)")
    start.add_argument("--wait", type=float, default=DEFAULT_WAIT_SECONDS, metavar="SEC",
                       help=f"seconds to wait for the port (default {DEFAULT_WAIT_SECONDS:g})")
    stop = sub.add_parser("stop", help="stop a test server of this project by port, slot or task",
                          description="Stop a test server of this project and its process tree.")
    stop.add_argument("port", nargs="?", type=int, help="the port to stop")
    stop.add_argument("--slot", type=int, help="the slot to stop")
    stop.add_argument("--task", help="every server registered for this task")
    lister = sub.add_parser("list", help="list the registered test servers")
    lister.add_argument("--json", action="store_true", help="print JSON, with `alive` and `listening` per entry")
    tidy_parser = sub.add_parser("tidy", help="remove dead entries, stop expired servers",
                                 description="Remove entries whose process is gone and whose port is free, stop "
                                             "servers past their deadline and, with --task, those of that task.")
    tidy_parser.add_argument("--task", help="also stop the servers of this task")
    watch = sub.add_parser("_watch")  # hidden: the watchdog `start` launches
    watch.add_argument("--root", required=True)
    watch.add_argument("--slot", type=int, required=True)
    watch.add_argument("--token", required=True)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args_list = list(sys.argv[1:] if argv is None else argv)
    command: list[str] = []
    if "--" in args_list:
        cut = args_list.index("--")
        args_list, command = args_list[:cut], args_list[cut + 1:]
    args = _build_parser().parse_args(args_list)
    if command and args.command != "start":
        _say("test_env: `--` and a command belong to `start` only")
        return EXIT_USAGE
    try:
        root = Path(args.root) if args.command == "_watch" else actlib.repo_root()
    except RuntimeError as exc:
        _say(f"test_env: {exc}")
        return EXIT_USAGE
    try:
        return _run_command(root, args, command)
    except RegistryBusy as exc:  # never passed over in silence: what the lock guards was not done
        _say(f"test_env: {exc}")
        return EXIT_FAILED


def _run_command(root: Path, args: argparse.Namespace, command: list[str]) -> int:
    if args.command == "list":
        return cmd_list(root, args.json)
    if args.command == "tidy":
        lines, failed = _tidy(root, args.task, True)
        for line in lines or ["nothing to tidy"]:
            print(line)
        return EXIT_FAILED if failed else EXIT_OK
    if args.command == "_watch":
        return cmd_watch(root, args.slot, args.token)
    try:
        cfg = load_config(root)
    except ConfigError as exc:
        _say(f"test_env: {exc}")
        return EXIT_USAGE
    if args.command == "start":
        return cmd_start(root, cfg, args, command)
    return cmd_stop(root, cfg, args)


if __name__ == "__main__":
    try:
        from usage import count_script_run
        count_script_run(__file__)
    except ImportError:
        pass
    sys.exit(main())
