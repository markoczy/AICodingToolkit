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
  the command lives even when `tb` itself is killed.
- Nothing waits in a queue: a command that gets no slot ends at once with BUSY_EXIT and the holder's name, and
  the agent runs it again later (an agent command has a time limit that a queue would eat).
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


def acquire(name: str, slots: int, folder: str, info: dict) -> Slot | None:
    """Take a free slot of the resource and note who holds it; None when all are taken."""
    ensure_folder(folder)
    for attempt in range(ACQUIRE_TRIES):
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
        if attempt + 1 < ACQUIRE_TRIES:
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


def run_command(command, shell: bool, slot: Slot) -> int:
    """
    Run the command with this process's input and output and return its exit code (128 + the signal when a
    signal ended it). The command inherits the slot's lock where the OS allows it. A termination of this
    process is passed on: the command is asked to end, killed when it has not after STOP_SECONDS, and the code
    is 128 + that signal.
    """
    stopped: list[int] = []
    running: list[subprocess.Popen] = []

    def stop(signum, _frame):
        stopped.append(signum)
        for child in running:
            with contextlib.suppress(OSError):
                child.terminate()

    previous = {}
    for name in ("SIGTERM", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None:
            with contextlib.suppress(ValueError, OSError):  # not in the main thread
                previous[number] = signal.signal(number, stop)
    try:
        options: dict = {"shell": shell}
        if os.name != "nt":
            os.set_inheritable(slot.fd, True)
            options["pass_fds"] = (slot.fd,)
        child = subprocess.Popen(command, **options)
        running.append(child)
        if stopped:  # the signal came while the command was being started
            stop(stopped[0], None)
        kill_at = None
        while True:
            try:
                code = child.wait(timeout=WAIT_STEP_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if stopped and kill_at is None:
                    kill_at = time.monotonic() + STOP_SECONDS
                elif kill_at is not None and time.monotonic() >= kill_at:
                    with contextlib.suppress(OSError):
                        child.kill()
            except KeyboardInterrupt:
                continue  # the command got the interrupt too: wait for it to end
    finally:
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


def describe_run(entry: dict) -> str:
    """One ledger line for people: when, resource, result, duration, revision, tree, who, command."""
    when = entry.get("ended")
    stamp = datetime.fromtimestamp(when).strftime("%Y-%m-%d %H:%M") if isinstance(when, (int, float)) else "?"
    code = entry.get("exit")
    result = "passed" if code == 0 else f"failed (exit {code})"
    seconds = int(entry.get("seconds") or 0)
    head = str(entry.get("head") or "no revision")
    head = head[:12] if len(head) > 12 and not head.isdigit() else head
    tree = {True: "uncommitted changes", False: "clean"}.get(entry.get("dirty"), "tree unknown")
    return (f"{stamp}  {entry.get('resource', '?')}  {result}  {seconds // 60}m{seconds % 60:02d}s  {head} "
            f"({tree})  by {entry.get('by') or '?'}  [{entry.get('command', '')}]")
