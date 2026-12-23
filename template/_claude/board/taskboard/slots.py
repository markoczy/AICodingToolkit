"""
Slots for the commands that are heavy on the machine (`tb run`, `tb slots`, `tb runs`).

A project names its heavy commands as `resources` in board.json (the full test suite, a data rebuild). A
resource has a number of slots: that many of its commands run at the same time on this machine, whichever
agent, worktree or project starts them. The rules:

- One folder per machine and user holds everything (`slots_dir`: `~/.claude/tb-slots`, or TB_SLOTS_DIR), because
  every agent works in a worktree or working copy of its own with its own copy of `.claude/board/`: a lock file
  there would exclude nobody.
- A slot is an OS lock (store's, the same kind as the write lock) on `<resource>.<n>.lock`, held by the process
  that runs the command. The OS releases it when that process ends, so there is no time limit to guess and
  nothing stale to clean up. Elsewhere than on Windows the command inherits the lock, so it stays taken while
  a process of the command lives; when `tb` itself is killed, its watchdog ends the command (see below).
- Without --wait nothing waits: a command that gets no slot ends at once with BUSY_EXIT and the holder's name.
  With --wait (`acquire_in_turn`) it queues: a ticket per waiter in the folder (`<resource>.wait.<ns>.<pid>.lock`,
  OS-locked by the waiter, with a `.json` note next to it). A ticket whose lock is free belongs to a waiter that
  died and is removed by whoever looks next. A run without --wait does not jump the queue: with live waiters it
  is BUSY.
- The projects of a machine take turns (`turn_order`): a free slot goes to the project that had one of this
  resource least recently, and to that project's oldest waiter. One project alone is served first come, first
  served; a project with many waiters cannot keep another one out. `<resource>.turns.json` notes when each
  project last took a slot. Every waiter works the order out by itself from the same files, and the slot's
  lock decides when two of them disagree for a moment.
- The command runs in a process group of its own (a new session elsewhere than on Windows; on Windows its
  process tree): ending the run ends the whole group, not only the shell that started it, and what the
  command leaves behind when it ends is ended too (`run_command`). Elsewhere than on Windows a watchdog
  (groupwatch.py) ends the group when `tb` dies without ending it (SIGKILL), so a hard kill frees the slot too.
- `min_free_mb` is a floor of free memory, measured when the command is about to start.
- The number of slots and the floor belong to the machine: `machine.json` in the folder overrides board.json
  (`tb slots set`).
- Every run is recorded in `runs.jsonl` (the ledger): resource, command, exit code, duration, and the revision
  it ran on with whether the tree was clean, so a reviewer can see that a suite already passed on a head
  instead of running it again.
"""

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime

from . import groupwatch
from .store import LockBusy, _os_unlock, _try_os_lock, write_lock

BUSY_EXIT = 75                      # EX_TEMPFAIL: no slot or too little memory, nothing was run; try again later
MACHINE_FILE = "machine.json"
LEDGER_FILE = "runs.jsonl"
LEDGER_LOCK = "runs.lock"
LEDGER_KEEP = 500                   # runs kept in the ledger (the oldest go first)
ACQUIRE_TRIES = 4                   # a `tb slots` that looks at a free slot holds it for an instant: try again
ACQUIRE_PAUSE_SECONDS = 0.1
RESOURCE_NAME = re.compile(r"[a-z][a-z0-9-]*")
MAX_SLOTS = 64
WAIT_STEP_SECONDS = 0.5             # how often a running command is looked at (for a stop request)
STOP_SECONDS = 10                   # a command that was asked to end is killed after this long
WAIT_POLL_SECONDS = 0.5             # how often a waiter (tb run --wait) looks at the queue and the slots
TURNS_KEEP = 100                    # projects kept in a resource's turns file (the longest unserved go first)
TURNS_LOCK_SECONDS = 2.0            # how long a writer of the turns file waits for another one
MIN_HEAD_PREFIX = 7                 # the shortest revision prefix `tb runs --head` accepts for a hash


class SlotsError(Exception):
    """The slots folder can't be used, or the machine file is wrong."""


def slots_dir() -> str:
    """The machine's folder of slots, settings and ledger (read at every call: tests and sandboxes set it)."""
    return os.environ.get("TB_SLOTS_DIR") or os.path.join(os.path.expanduser("~"), ".claude", "tb-slots")


def ensure_folder(folder: str) -> None:
    """Create the slots folder; SlotsError (naming TB_SLOTS_DIR) when that is not possible."""
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        raise SlotsError(f"cannot create the slots folder {folder} ({exc}); set TB_SLOTS_DIR to a folder "
                         "every agent on this machine can write") from exc


def check_limits(slots, min_free_mb, what: str) -> None:
    """Raise ValueError unless slots is 1..MAX_SLOTS and min_free_mb a whole number of at least 0 (None: unset)."""
    if slots is not None and (not isinstance(slots, int) or isinstance(slots, bool) or not 1 <= slots <= MAX_SLOTS):
        raise ValueError(f"{what}: slots must be a whole number from 1 to {MAX_SLOTS}, got {slots!r}")
    if min_free_mb is not None and (not isinstance(min_free_mb, int) or isinstance(min_free_mb, bool)
                                    or min_free_mb < 0):
        raise ValueError(f"{what}: min_free_mb must be a whole number of at least 0, got {min_free_mb!r}")


def machine_settings(folder: str) -> dict:
    """`machine.json` of the folder: {resource: {"slots": n, "min_free_mb": m}}, {} when there is none."""
    path = os.path.join(folder, MACHINE_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise SlotsError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
        raise SlotsError(f"{path} must be an object of resource names with slots and min_free_mb")
    for name, entry in data.items():
        try:
            check_limits(entry.get("slots"), entry.get("min_free_mb"), f"{path}: {name}")
        except ValueError as exc:
            raise SlotsError(str(exc)) from exc
    return data


def set_machine(folder: str, name: str, slots=None, min_free_mb=None, clear: bool = False) -> dict:
    """Write this machine's values of a resource into machine.json (clear: remove them); returns its entry."""
    ensure_folder(folder)
    check_limits(slots, min_free_mb, name)
    data = machine_settings(folder)
    entry = {} if clear else dict(data.get(name, {}))
    if slots is not None:
        entry["slots"] = slots
    if min_free_mb is not None:
        entry["min_free_mb"] = min_free_mb
    if entry:
        data[name] = entry
    else:
        data.pop(name, None)
    path = os.path.join(folder, MACHINE_FILE)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
    os.replace(temp, path)
    return entry


def limits(resource: dict, name: str, folder: str) -> tuple[int, int, bool]:
    """(slots, min_free_mb, from the machine file) of a resource: board.json's values unless this machine has
    its own."""
    own = machine_settings(folder).get(name, {})
    return (own.get("slots", resource["slots"]), own.get("min_free_mb", resource["min_free_mb"]), bool(own))


def free_memory_mb() -> int | None:
    """The memory a new process can still get, in MB, or None where this can't be told."""
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo", encoding="ascii", errors="replace") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) // 1024
            return None
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            status = Status()
            status.dwLength = ctypes.sizeof(Status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return int(status.ullAvailPhys // (1024 * 1024))
        if sys.platform == "darwin":
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=10).stdout
            size = re.search(r"page size of (\d+) bytes", out)
            pages = sum(int(m.group(1)) for m in re.finditer(r"Pages (?:free|inactive|speculative):\s+(\d+)", out))
            return pages * int(size.group(1)) // (1024 * 1024) if size and pages else None
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        return None
    return None


class Slot:
    """A taken slot: the open lock file, its number (from 1) and the file that says who holds it."""

    def __init__(self, fd: int, number: int, info_path: str):
        self.fd, self.number, self.info_path = fd, number, info_path


def _lock_path(folder: str, name: str, index: int) -> str:
    return os.path.join(folder, f"{name}.{index}.lock")


def _info_path(folder: str, name: str, index: int) -> str:
    return os.path.join(folder, f"{name}.{index}.json")


def _read_info(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def _try_slot(folder: str, name: str, index: int) -> int | None:
    """The open, locked lock file of one slot, or None when another process holds it."""
    try:
        fd = os.open(_lock_path(folder, name, index), os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as exc:
        raise SlotsError(f"cannot open a lock file in {folder} ({exc}); set TB_SLOTS_DIR to a folder every "
                         "agent on this machine can write") from exc
    if _try_os_lock(fd):
        return fd
    os.close(fd)
    return None


def acquire(name: str, slots: int, folder: str, info: dict, tries: int = ACQUIRE_TRIES) -> Slot | None:
    """Take a free slot of the resource and note who holds it; None when all are taken."""
    ensure_folder(folder)
    for attempt in range(tries):
        for index in range(slots):
            fd = _try_slot(folder, name, index)
            if fd is None:
                continue
            path = _info_path(folder, name, index)
            try:
                with open(path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(info) + "\n")
            except OSError:
                pass  # the lock counts; the note is only for the view
            return Slot(fd, index + 1, path)
        if attempt + 1 < tries:
            time.sleep(ACQUIRE_PAUSE_SECONDS)
    return None


def release(slot: Slot) -> None:
    with contextlib.suppress(OSError):
        os.remove(slot.info_path)
    _os_unlock(slot.fd)
    with contextlib.suppress(OSError):
        os.close(slot.fd)


def holders(name: str, slots: int, folder: str) -> list[dict | None]:
    """Per slot of the resource: None when it is free, else what its holder noted ({} when unreadable)."""
    result: list[dict | None] = []
    if not os.path.isdir(folder):
        return [None] * slots
    for index in range(slots):
        if not os.path.exists(_lock_path(folder, name, index)):
            result.append(None)
            continue
        fd = _try_slot(folder, name, index)
        if fd is None:
            result.append(_read_info(_info_path(folder, name, index)))
        else:
            _os_unlock(fd)
            os.close(fd)
            result.append(None)
    return result


def describe_holder(info: dict, now: float | None = None) -> str:
    """`executor T012 (pid 4711) since 17:02, 4 min, in <folder>` from a holder's note."""
    if not info:
        return "another process"
    text = str(info.get("by") or "someone")
    if info.get("pid"):
        text += f" (pid {info['pid']})"
    started = info.get("started")
    if isinstance(started, (int, float)):
        minutes = int(((now if now is not None else time.time()) - started) // 60)
        text += f" since {datetime.fromtimestamp(started).strftime('%H:%M')}, {minutes} min"
    if info.get("cwd"):
        text += f", in {info['cwd']}"
    return text


Waiter = tuple[tuple[int, int], dict]   # a live ticket: its key (arrival time in ns, pid) and its note


def project_key(note: dict) -> str:
    """The project of a holder's or a waiter's note. A note without one was written by a board from before the
    projects took turns: all of those count as one project ("")."""
    project = note.get("project")
    return project if isinstance(project, str) else ""


def _turns_path(folder: str, name: str) -> str:
    return os.path.join(folder, f"{name}.turns.json")


def _is_time(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def read_turns(folder: str, name: str) -> dict[str, float]:
    """When each project last took a slot of the resource: {project: time}; {} when nothing is noted."""
    return {project: taken for project, taken in _read_info(_turns_path(folder, name)).items() if _is_time(taken)}


def record_turn(folder: str, name: str, project: str, taken: float) -> None:
    """Note that the project took a slot of the resource at that time, unless a later turn of it is noted. A
    turns file that can't be written never fails the run: the order is then worked out without this turn."""
    path = _turns_path(folder, name)
    try:
        with write_lock(wait=TURNS_LOCK_SECONDS, path=os.path.join(folder, f"{name}.turns.lock")):
            turns = read_turns(folder, name)
            if turns.get(project, 0.0) >= taken:
                return
            turns[project] = taken
            kept = dict(sorted(turns.items(), key=lambda item: item[1])[-TURNS_KEEP:])
            temp = f"{path}.{os.getpid()}.tmp"
            try:
                with open(temp, "w", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(kept, indent=2, sort_keys=True) + "\n")
                os.replace(temp, path)
            finally:
                with contextlib.suppress(OSError):
                    os.remove(temp)  # still there only when it could not take the file's place
    except (OSError, LockBusy):
        pass


def turns_now(folder: str, name: str, slots: int, keep: bool = False) -> dict[str, float]:
    """
    The turns file plus the turns of the current holders that never note their own: those of a board from before
    the projects took turns (their note names no project). keep: such a turn is written into the turns file, so
    that it still counts when the holder is gone. A holder that names its project notes its turn itself, once
    it is sure to run (acquire_in_turn, `tb run`): its note alone says nothing, a slot is also taken for the
    moment in which the free memory is measured.
    """
    turns = read_turns(folder, name)
    for index in range(slots):
        note = _read_info(_info_path(folder, name, index))
        taken = note.get("started")
        if "project" not in note and _is_time(taken) and taken > turns.get("", 0.0):
            turns[""] = taken
            if keep:
                record_turn(folder, name, "", taken)
    return turns


def turn_order(waiting: list[Waiter], turns: dict[str, float]) -> list[Waiter]:
    """
    The waiters (in arrival order, as `queue` gives them) in the order they get a slot. The next slot goes to
    the project that took one least recently (a project that never had one first; between such projects the one
    whose waiter came first), and to that project's oldest waiter; the project then counts as served last.
    """
    last = dict(turns)
    stamp = max(last.values(), default=0.0)
    left = list(waiting)
    order = []
    while left:
        first: dict[str, Waiter] = {}
        for item in left:
            first.setdefault(project_key(item[1]), item)
        project = min(first, key=lambda key: (last.get(key, 0.0), first[key][0]))
        order.append(first[project])
        left.remove(first[project])
        stamp += 1.0
        last[project] = stamp
    return order


def in_turn(name: str, slots: int, folder: str) -> list[Waiter]:
    """The live waiters of the resource in the order they get a slot (see turn_order)."""
    return turn_order(queue(name, folder), turns_now(folder, name, slots))


class Ticket:
    """A waiter's place in the queue of a resource: its open, locked lock file and its note."""

    def __init__(self, fd: int, key: tuple[int, int], lock_path: str, info_path: str):
        self.fd, self.key, self.lock_path, self.info_path = fd, key, lock_path, info_path


def _ticket_pattern(name: str) -> re.Pattern:
    return re.compile(re.escape(name) + r"\.wait\.(\d+)\.(\d+)\.lock")


def enqueue(folder: str, name: str, info: dict) -> Ticket:
    """Put this process at the end of the resource's queue: a new ticket, locked by this process while it lives."""
    ensure_folder(folder)
    while True:
        key = (time.time_ns(), os.getpid())
        base = os.path.join(folder, f"{name}.wait.{key[0]:020d}.{key[1]}")
        try:
            with open(base + ".json", "w", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(info) + "\n")
        except OSError:
            pass  # the lock counts; the note is only for the view
        try:
            fd = os.open(base + ".lock", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            continue
        except OSError as exc:
            raise SlotsError(f"cannot create a queue ticket in {folder} ({exc}); set TB_SLOTS_DIR to a folder "
                             "every agent on this machine can write") from exc
        if _try_os_lock(fd):
            # Between the file's creation and its lock another waiter may have taken it for a dead one and
            # removed it: the ticket counts only when the locked file is still the one on disk.
            with contextlib.suppress(OSError):
                if os.path.samestat(os.fstat(fd), os.stat(base + ".lock")):
                    return Ticket(fd, key, base + ".lock", base + ".json")
            _os_unlock(fd)
        os.close(fd)


def leave(ticket: Ticket) -> None:
    """Remove this process's ticket from the queue."""
    with contextlib.suppress(OSError):
        os.remove(ticket.info_path)
    _os_unlock(ticket.fd)
    with contextlib.suppress(OSError):
        os.close(ticket.fd)
    with contextlib.suppress(OSError):
        os.remove(ticket.lock_path)


def queue(name: str, folder: str) -> list[Waiter]:
    """The live waiters of the resource in arrival order: (their key, their note). The tickets of waiters that
    died (their lock is free) are removed on the way."""
    pattern = _ticket_pattern(name)
    try:
        entries = os.listdir(folder)
    except OSError:
        return []
    live = []
    for entry in entries:
        match = pattern.fullmatch(entry)
        if not match:
            continue
        path = os.path.join(folder, entry)
        info_path = path[:-len(".lock")] + ".json"
        try:
            fd = os.open(path, os.O_RDWR)
        except OSError:
            continue  # removed meanwhile
        if _try_os_lock(fd):  # nobody holds it: its waiter is gone
            _os_unlock(fd)
            os.close(fd)
            for stale in (info_path, path):
                with contextlib.suppress(OSError):
                    os.remove(stale)
            continue
        os.close(fd)
        live.append(((int(match.group(1)), int(match.group(2))), _read_info(info_path)))
    return sorted(live, key=lambda item: item[0])


def acquire_in_turn(name: str, slots: int, folder: str, info: dict, min_free_mb: int = 0,
                    timeout: float | None = None, report=None) -> Slot | None:
    """
    Queue for a slot of the resource and take it when this waiter is the next in turn (turn_order: the projects
    take turns, a project's waiters go first come, first served), a slot is free and the free memory is at least
    min_free_mb. None when timeout seconds passed first. info is the note of the ticket and then of the slot
    (its "started" is set to the time the slot is taken, its "project" names whose turn this is). report(text)
    is called when the reason to wait changes.
    """
    ticket = enqueue(folder, name, info)
    deadline = None if timeout is None else time.monotonic() + timeout
    said = None
    try:
        while True:
            keys = [key for key, _note in turn_order(queue(name, folder), turns_now(folder, name, slots, keep=True))]
            position = keys.index(ticket.key) + 1 if ticket.key in keys else 1
            reason = f"{position - 1} waiting before this one" if position > 1 else None
            if position == 1:
                info["started"] = time.time()
                slot = acquire(name, slots, folder, info, tries=1)
                if slot is not None:
                    free = free_memory_mb() if min_free_mb else None
                    if free is None or free >= min_free_mb:
                        # The turn is noted while the ticket is still in the queue: until then the others
                        # still see this waiter as the next one.
                        record_turn(folder, name, project_key(info), info["started"])
                        return slot
                    release(slot)
                    reason = f"{free} MB of memory are free, {name} starts only with {min_free_mb} MB or more"
                else:
                    held = [describe_holder(note) for note in holders(name, slots, folder) if note is not None]
                    reason = f"{name} {slots}/{slots} in use, held by {'; '.join(held) or 'another process'}"
            if report is not None and reason != said:
                report(reason)
                said = reason
            if deadline is not None and time.monotonic() >= deadline:
                return None
            time.sleep(WAIT_POLL_SECONDS if deadline is None
                       else max(0.0, min(WAIT_POLL_SECONDS, deadline - time.monotonic())))
    finally:
        leave(ticket)


def _end_group(child: subprocess.Popen, kill: bool) -> None:
    """Ask the command's whole process group to end (kill: end it at once). On Windows, where a process gets no
    chance to react anyway, its process tree is ended at once."""
    if os.name == "nt":
        from .winproc import no_window_flags
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(child.pid)], capture_output=True, timeout=30,
                           creationflags=no_window_flags())
        with contextlib.suppress(OSError):
            child.kill()
        return
    with contextlib.suppress(OSError):
        os.killpg(child.pid, signal.SIGKILL if kill else signal.SIGTERM)


def _group_alive(pgid: int) -> bool:
    """Whether a process of the group still lives (elsewhere than on Windows)."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # a member we may not signal: it lives
    return True


def _end_leftovers(pgid: int, kill_at: float | None) -> None:
    """After the command itself ended: end what it left running in its group (SIGTERM, SIGKILL at kill_at or
    STOP_SECONDS later). A group id is not given to a new process while the group exists, so this never
    reaches a stranger."""
    if os.name == "nt" or not _group_alive(pgid):
        return
    if kill_at is None:
        with contextlib.suppress(OSError):
            os.killpg(pgid, signal.SIGTERM)
        kill_at = time.monotonic() + STOP_SECONDS
    while _group_alive(pgid) and time.monotonic() < kill_at:
        time.sleep(0.05)
    if _group_alive(pgid):
        with contextlib.suppress(OSError):
            os.killpg(pgid, signal.SIGKILL)


WATCHDOG_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "groupwatch.py")
WATCHDOG_WAIT_SECONDS = 5           # how long a finished run waits for its watchdog to exit


class Watchdog:
    """The watchdog of a running command (groupwatch.py): its process and the write end of its pipe."""

    def __init__(self, process: subprocess.Popen, fd: int):
        self.process, self.fd = process, fd
        self.armed = False  # it was told the command's group

    def say(self, word: str) -> None:
        with contextlib.suppress(OSError):
            os.write(self.fd, (word + "\n").encode("ascii"))

    def close(self) -> None:
        if self.fd >= 0:
            with contextlib.suppress(OSError):
                os.close(self.fd)
            self.fd = -1


def _start_watchdog() -> Watchdog | None:
    """Start the watchdog that ends the command's group when this process dies first (groupwatch.py); None on
    Windows or when it can't be started (the run goes on without it, with a note)."""
    if os.name == "nt" or not sys.executable:
        return None
    try:
        read, write = os.pipe()
    except OSError as exc:
        print(f"note: no watchdog for the command ({exc}); a hard kill of tb would leave it running",
              file=sys.stderr)
        return None
    try:
        # close_fds (the default) keeps the slot's lock and the write end out of it: only tb and the command
        # hold the slot, only tb holds the write end.
        process = subprocess.Popen([sys.executable, "-I", WATCHDOG_SCRIPT, str(STOP_SECONDS)], stdin=read,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, subprocess.SubprocessError) as exc:
        os.close(write)
        print(f"note: no watchdog for the command ({exc}); a hard kill of tb would leave it running",
              file=sys.stderr)
        return None
    finally:
        os.close(read)
    return Watchdog(process, write)


def _finish_watchdog(watchdog: Watchdog | None, done: bool) -> None:
    """Close the watchdog's pipe. done: the command's group has ended, or the command never started: the
    watchdog exits and is collected. Else (this process is failing while the command may run) the watchdog ends
    the group itself."""
    if watchdog is None:
        return
    if done:
        watchdog.say(groupwatch.DONE)
    watchdog.close()
    if done or not watchdog.armed:
        try:
            watchdog.process.wait(timeout=WATCHDOG_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            watchdog.process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                watchdog.process.wait(timeout=WATCHDOG_WAIT_SECONDS)


def run_command(command, shell: bool, slot: Slot) -> int:
    """
    Run the command with this process's input and output and return its exit code (128 + the signal when a
    signal ended it). The command runs in a process group of its own (a new session) and inherits the slot's
    lock where the OS allows it. A termination of this process is passed on to the whole group: it is asked to
    end, killed when it has not after STOP_SECONDS, and the code is 128 + that signal. An interrupt (Ctrl+C) is
    passed on to the group as well. When the command ends, what it left running in its group is ended too.
    Elsewhere than on Windows a watchdog (groupwatch.py) ends the group the same way when this process dies
    without having ended it (SIGKILL), so the slot frees then too.
    """
    stopped: list[int] = []
    running: list[subprocess.Popen] = []

    def stop(signum, _frame):
        stopped.append(signum)
        for child in running:
            _end_group(child, kill=False)

    previous = {}
    for name in ("SIGTERM", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None:
            with contextlib.suppress(ValueError, OSError):  # not in the main thread
                previous[number] = signal.signal(number, stop)
    kill_at = None
    watchdog = None
    done = False
    try:
        watchdog = _start_watchdog()
        options: dict = {"shell": shell}
        if os.name != "nt":
            os.set_inheritable(slot.fd, True)
            options["pass_fds"] = (slot.fd,)
            options["start_new_session"] = True
        child = subprocess.Popen(command, **options)
        running.append(child)
        if watchdog is not None:
            watchdog.say(str(child.pid))  # the group's id: the leader's pid (a new session)
            watchdog.armed = True
        if stopped:  # the signal came while the command was being started
            stop(stopped[0], None)
        while True:
            try:
                code = child.wait(timeout=WAIT_STEP_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if stopped and kill_at is None:
                    kill_at = time.monotonic() + STOP_SECONDS
                elif kill_at is not None and time.monotonic() >= kill_at:
                    _end_group(child, kill=True)
            except KeyboardInterrupt:
                # The command's own group does not get the terminal's interrupt: pass it on, wait for the end.
                if os.name != "nt":
                    with contextlib.suppress(OSError):
                        os.killpg(child.pid, signal.SIGINT)
                continue
        if os.name != "nt":
            _end_leftovers(child.pid, kill_at)
        done = True
    finally:
        _finish_watchdog(watchdog, done)
        for number, handler in previous.items():
            with contextlib.suppress(ValueError, OSError):
                signal.signal(number, handler)
    if stopped:
        return 128 + stopped[0]
    return 128 - code if code < 0 else code


def record_run(folder: str, entry: dict) -> None:
    """Append a run to the ledger and keep its newest LEDGER_KEEP lines; a ledger that can't be written is
    reported on stderr and never fails the run."""
    path = os.path.join(folder, LEDGER_FILE)
    try:
        with write_lock(path=os.path.join(folder, LEDGER_LOCK)):
            lines = []
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    lines = [line for line in f.read().split("\n") if line.strip()]
            lines.append(json.dumps(entry, sort_keys=True))
            temp = path + ".tmp"
            with open(temp, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(lines[-LEDGER_KEEP:]) + "\n")
            os.replace(temp, path)
    except (OSError, LockBusy) as exc:
        print(f"note: the run was not recorded in {path}: {exc}", file=sys.stderr)


def read_runs(folder: str) -> list[dict]:
    """The ledger's runs, oldest first (lines that are not objects are skipped)."""
    runs = []
    try:
        with open(os.path.join(folder, LEDGER_FILE), encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict):
                    runs.append(entry)
    except OSError:
        return []
    return runs


def head_matches(recorded, wanted: str) -> bool:
    """Whether a recorded revision is the wanted one: equal, or a hash given by a prefix of at least
    MIN_HEAD_PREFIX characters. `r12` and `12` are the same revision number."""
    if not recorded or not wanted:
        return False
    recorded, wanted = str(recorded).lower().lstrip("r"), wanted.lower().lstrip("r")
    if recorded == wanted:
        return True
    return len(wanted) >= MIN_HEAD_PREFIX and not wanted.isdigit() and recorded.startswith(wanted)


def is_custom(entry: dict, configured: str) -> bool:
    """Whether a recorded run was a command of its own (`tb run <resource> -- <cmd>`), not the resource's
    configured command. Runs recorded before the `custom` field existed are judged by their command."""
    if isinstance(entry.get("custom"), bool):
        return entry["custom"]
    return entry.get("command") != configured


def describe_run(entry: dict, configured: str | None = None, other: bool = False) -> str:
    """One ledger line for people: when, resource, result, duration, revision, tree, who, command. With the
    resource's configured command given, an entry without a `custom` field is judged by its command. other: the
    run is of another repository (labelled so, and judged only by its own `custom` field)."""
    when = entry.get("ended")
    stamp = datetime.fromtimestamp(when).strftime("%Y-%m-%d %H:%M") if isinstance(when, (int, float)) else "?"
    code = entry.get("exit")
    result = "passed" if code == 0 else f"failed (exit {code})"
    seconds = int(entry.get("seconds") or 0)
    head = str(entry.get("head") or "no revision")
    head = head[:12] if len(head) > 12 and not head.isdigit() else head
    tree = {True: "uncommitted changes", False: "clean"}.get(entry.get("dirty"), "tree unknown")
    custom = entry.get("custom") is True if configured is None else is_custom(entry, configured)
    kind = (" (other repository)" if other else "") + (" (custom command)" if custom else "")
    return (f"{stamp}  {entry.get('resource', '?')}{kind}  {result}  {seconds // 60}m{seconds % 60:02d}s  {head} "
            f"({tree})  by {entry.get('by') or '?'}  [{entry.get('command', '')}]")
