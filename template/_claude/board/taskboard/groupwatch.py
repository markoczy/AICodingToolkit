"""
The watchdog of a `tb run` command elsewhere than on Windows: it ends the command's process group when
`tb` itself dies without having ended it (SIGKILL to tb, or a kill of tb's own process group, which no longer
reaches the command since the command runs in a session of its own).

`tb run` (slots.run_command) starts it just before the command: in a session of its own (a kill of tb's group
or the terminal's signals do not reach it), without the slot's lock (it holds no file of tb's but its input),
with its output going nowhere, and with its input the read end of a pipe whose write end only `tb` holds. `tb`
writes the command's process group id into the pipe once the command has started, and `done` once the command
and what it left running have ended; then it closes the pipe. The watchdog acts only when the pipe ends: with
`done`, or without a group id (the command never started), it exits; otherwise `tb` died while the group may
still run, and the watchdog asks the group to end (SIGTERM), kills it when it has not after the grace (SIGKILL)
and exits. A group id is not given to a new process while the group exists, so the signals reach no stranger.

Standard library only: it runs as `python -I groupwatch.py <grace seconds>`.
"""

import os
import signal
import sys
import time

DONE = "done"
POLL_SECONDS = 0.05


def group_alive(pgid: int) -> bool:
    """Whether a process of the group still lives."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # a member we may not signal: it lives
    return True


def end_group(pgid: int, grace: float) -> None:
    """SIGTERM to the group, SIGKILL when a member still lives after grace seconds."""
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except OSError:
        pass
    deadline = time.monotonic() + grace
    while group_alive(pgid) and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    if group_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass


def read_words(fd: int) -> list[str]:
    """Everything written into the pipe until it ends, split into words."""
    data = b""
    while True:
        try:
            chunk = os.read(fd, 256)
        except OSError:
            break
        if not chunk:
            break
        data += chunk
    return data.decode("ascii", errors="replace").split()


def watch(grace: float, fd: int = 0) -> bool:
    """Wait until the pipe on fd ends; end the group when tb died before saying `done`. True when it did."""
    words = read_words(fd)
    if DONE in words:
        return False
    pgid = next((int(word) for word in words if word.isdigit()), None)
    if pgid is None or pgid <= 1 or not group_alive(pgid):
        return False
    end_group(pgid, grace)
    return True


if __name__ == "__main__":
    for name in ("SIGINT", "SIGHUP"):  # only tb's word or tb's death ends the watch
        signal.signal(getattr(signal, name), signal.SIG_IGN)
    watch(float(sys.argv[1]))
