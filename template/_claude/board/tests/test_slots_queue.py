"""
Tests for the queue of `tb run --wait`, for the process group a run's command runs in (ending the run ends the
whole group, also when `tb` itself is killed) and for the label of other repositories' runs in `tb runs --all`.
The fixtures and helpers are those of test_slots.py.
"""
import contextlib
import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from taskboard import slots
from test_slots import (RAN, SLEEP, TB, alive, git_init, git_repo, held_by, in_use, make_repo, repo,  # noqa: F401
                        start_tb, tb, wait_until)


def gone(pid: int) -> bool:
    """The process ended (a zombie waiting for its parent to collect it counts as ended)."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as f:
            return f.read().rsplit(")", 1)[1].split()[0] in ("Z", "X")
    except OSError:
        return not alive(pid)


def family_script(tmp_path, leave: bool = False) -> str:
    """A script that starts a child, which starts a grandchild that sleeps; child and grandchild write their pid
    to pids.txt. With leave, the script ends at once (exit 0) and leaves the two running; else it waits."""
    pids = str(tmp_path / "pids.txt")
    grandchild = f"import os, time; open({pids!r}, 'a').write(str(os.getpid()) + chr(10)); time.sleep(60)"
    child = (f"import os, subprocess, sys; open({pids!r}, 'a').write(str(os.getpid()) + chr(10)); "
             f"subprocess.Popen([sys.executable, '-c', {grandchild!r}]).wait()")
    ending = (f"import os, time\nwhile not os.path.exists({pids!r}) or len(open({pids!r}).read().split()) < 2:\n"
              f"    time.sleep(0.05)\n") if leave else "c.wait()\n"
    code = f"import subprocess, sys\nc = subprocess.Popen([sys.executable, '-c', {child!r}])\n" + ending
    path = tmp_path / "family.py"
    path.write_text(code, encoding="utf-8")
    return str(path)


def family_pids(tmp_path) -> list[int]:
    path = tmp_path / "pids.txt"
    return [int(n) for n in path.read_text().split()] if path.exists() else []


def kill_family(tmp_path) -> None:
    """Kill child and grandchild, and the rest of their process group when it is not the test's own."""
    for pid in family_pids(tmp_path):
        with contextlib.suppress(OSError):
            group = os.getpgid(pid)
            if group != os.getpgrp():
                os.killpg(group, signal.SIGKILL)
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)


@pytest.mark.skipif(os.name == "nt", reason="process groups and SIGTERM are POSIX")
class TestProcessGroup:
    """Ending a run ends every process of its command, not only the shell that started it."""

    def configure(self, tree, command):
        import json
        board = tree / ".claude" / "board" / "board.json"
        config = json.loads(board.read_text(encoding="utf-8"))
        config["resources"]["suite"]["command"] = command
        board.write_text(json.dumps(config), encoding="utf-8")

    @pytest.mark.parametrize("through_shell", [True, False])
    def test_stopping_a_run_ends_child_and_grandchild(self, git_repo, tmp_path, through_shell):
        script = family_script(tmp_path)
        if through_shell:  # like the suite's command: `cd ... && python ...` leaves /bin/sh as the parent (dash)
            self.configure(git_repo, f'cd . && "{sys.executable}" "{script}"')
            holder = start_tb(git_repo, "run", "suite")
        else:
            holder = start_tb(git_repo, "run", "suite", "--", sys.executable, script)
        try:
            assert wait_until(lambda: len(family_pids(tmp_path)) == 2)
            pids = family_pids(tmp_path)
            started = time.monotonic()
            holder.terminate()
            assert holder.wait(timeout=30) == 128 + signal.SIGTERM
            assert time.monotonic() - started < 5
            assert wait_until(lambda: all(gone(pid) for pid in pids), 5)
            assert in_use("suite") == 0
        finally:
            if holder.poll() is None:
                holder.kill()
                holder.wait(timeout=30)
            kill_family(tmp_path)

    def test_a_process_that_ignores_sigterm_is_killed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(slots, "STOP_SECONDS", 1)
        pid_file = tmp_path / "pid"
        stubborn = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
        code = (f"import subprocess, sys, time; g = subprocess.Popen([sys.executable, '-c', {stubborn!r}]); "
                f"open({str(pid_file)!r}, 'w').write(str(g.pid)); time.sleep(60)")
        slot = slots.acquire("suite", 1, slots.slots_dir(), {})
        timer = threading.Timer(1.0, lambda: os.kill(os.getpid(), signal.SIGTERM))
        try:
            timer.start()
            started = time.monotonic()
            assert slots.run_command([sys.executable, "-c", code], False, slot) == 128 + signal.SIGTERM
            assert time.monotonic() - started < 10
            assert wait_until(lambda: gone(int(pid_file.read_text())), 5)
        finally:
            timer.cancel()
            slots.release(slot)
            if pid_file.exists():
                with contextlib.suppress(OSError, ValueError):
                    os.kill(int(pid_file.read_text()), signal.SIGKILL)

    def test_what_a_finished_command_leaves_running_is_ended(self, git_repo, tmp_path):
        script = family_script(tmp_path, leave=True)
        try:
            assert tb(git_repo, "run", "suite", "--", sys.executable, script) == 0
            pids = family_pids(tmp_path)
            assert len(pids) == 2 and wait_until(lambda: all(gone(pid) for pid in pids), 5)
        finally:
            kill_family(tmp_path)


class TestOtherRepository:
    """With --all, another repository's run is labelled and never judged by this one's command."""

    def test_a_legacy_run_of_another_repository_is_not_judged_by_this_command(self, git_repo, capfd):
        slots.record_run(slots.slots_dir(), {"resource": "suite", "exit": 0, "project": "elsewhere", "by": "other",
                                             "command": "something else", "head": "abc", "dirty": False,
                                             "ended": time.time()})
        assert tb(git_repo, "runs", "--all") == 0
        line, = [ln for ln in capfd.readouterr().out.splitlines() if "by other" in ln]
        assert "suite (other repository)  passed" in line and "(custom command)" not in line

    def test_a_custom_run_of_another_repository_keeps_its_label(self, git_repo, capfd):
        slots.record_run(slots.slots_dir(), {"resource": "suite", "exit": 0, "project": "elsewhere", "by": "other",
                                             "command": "x", "custom": True, "ended": time.time()})
        assert tb(git_repo, "runs", "--all") == 0
        assert "suite (other repository) (custom command)  passed" in capfd.readouterr().out

    def test_own_runs_have_no_label(self, git_repo, capfd):
        assert tb(git_repo, "run", "suite") == 0
        capfd.readouterr()
        assert tb(git_repo, "runs", "--all") == 0
        assert "(other repository)" not in capfd.readouterr().out


def tickets(name: str = "suite") -> list[dict]:
    return [note for _key, note in slots.queue(name, slots.slots_dir())]


def end(*processes) -> None:
    """Let each process end (it was asked to, or ends by itself); kill it when it has not within 30 s."""
    for process in processes:
        if process is None:
            continue
        try:
            process.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=30)


class TestQueue:
    """tb run --wait queues for the slot; inside one project first come, first served."""

    def test_waiters_get_the_slot_in_arrival_order(self, git_repo):
        holder = start_tb(git_repo, "run", "--by", "holder", "suite", "--", *SLEEP)
        waiters = []
        try:
            assert wait_until(lambda: held_by("suite", "holder"))
            for who in ("first", "second", "third"):
                waiters.append(start_tb(git_repo, "run", "--wait", "--by", who, "suite", "--", sys.executable,
                                        "-c", "import time; time.sleep(0.3)"))
                assert wait_until(lambda: len(tickets()) == len(waiters))
            assert [t["by"] for t in tickets()] == ["first", "second", "third"]
            holder.terminate()
            holder.wait(timeout=30)
            for waiter in waiters:
                out, _err = waiter.communicate(timeout=60)
                assert waiter.returncode == 0 and "WAITING for suite: " in out
        finally:
            end(holder, *waiters)
        runs = [r for r in slots.read_runs(slots.slots_dir()) if r["by"] != "holder"]
        assert [r["by"] for r in sorted(runs, key=lambda r: r["started"])] == ["first", "second", "third"]
        assert tickets() == [] and in_use("suite") == 0

    def test_a_waiter_that_died_is_skipped(self, git_repo):
        holder = start_tb(git_repo, "run", "--by", "holder", "suite", "--", *SLEEP)
        try:
            assert wait_until(lambda: held_by("suite", "holder"))
            dead = start_tb(git_repo, "run", "--wait", "--by", "dead", "suite")
            assert wait_until(lambda: len(tickets()) == 1)
            dead.kill()
            dead.communicate(timeout=30)
            assert any(".wait." in entry for entry in os.listdir(slots.slots_dir()))  # its ticket is left behind
            assert tickets() == []                                                     # but does not count
            assert not any(".wait." in entry for entry in os.listdir(slots.slots_dir()))
        finally:
            holder.terminate()
            end(holder)
        assert wait_until(lambda: in_use("suite") == 0)
        assert tb(git_repo, "run", "--wait", "--timeout", "10", "suite") == 0

    def test_timeout_exits_busy_and_runs_nothing(self, git_repo, capfd):
        holder = start_tb(git_repo, "run", "--by", "holder", "suite", "--", *SLEEP)
        try:
            assert wait_until(lambda: held_by("suite", "holder"))
            started = time.monotonic()
            assert tb(git_repo, "run", "--wait", "--timeout", "1", "suite") == slots.BUSY_EXIT
            assert time.monotonic() - started < 5
            out = capfd.readouterr().out
            assert "WAITING for suite: suite 1/1 in use, held by holder" in out
            assert "BUSY: waited 1 s (--timeout) for suite. Nothing was run." in out and RAN not in out
            assert tickets() == [] and slots.read_runs(slots.slots_dir()) == []
        finally:
            holder.terminate()
            end(holder)

    def test_a_free_slot_runs_at_once(self, git_repo, capfd):
        assert tb(git_repo, "run", "--wait", "suite") == 0
        out = capfd.readouterr().out
        assert RAN in out and "WAITING" not in out
        assert tickets() == [] and in_use("suite") == 0

    def test_a_run_without_wait_does_not_jump_the_queue(self, git_repo, capfd):
        holder = start_tb(git_repo, "run", "--by", "holder", "suite", "--", *SLEEP)
        waiter = None
        try:
            assert wait_until(lambda: held_by("suite", "holder"))
            waiter = start_tb(git_repo, "run", "--wait", "--by", "patient", "suite", "--", sys.executable, "-c",
                              "import time; time.sleep(1)")
            assert wait_until(lambda: len(tickets()) == 1)
            assert tb(git_repo, "run", "--by", "rude", "suite") == slots.BUSY_EXIT
            assert "BUSY: 1 waiting for suite in the queue (tb run --wait), next patient" in capfd.readouterr().out
            holder.terminate()
            holder.wait(timeout=30)
            out, _err = waiter.communicate(timeout=60)
            assert waiter.returncode == 0
        finally:
            end(holder, waiter)
        assert [r["by"] for r in slots.read_runs(slots.slots_dir()) if r["by"] != "holder"] == ["patient"]

    def test_the_queue_is_listed_by_tb_slots(self, git_repo, capfd):
        ticket = slots.enqueue(slots.slots_dir(), "suite", {"by": "reviewer T009", "pid": os.getpid()})
        try:
            assert tb(git_repo, "slots") == 0
            assert "  waiting 1: reviewer T009" in capfd.readouterr().out
        finally:
            slots.leave(ticket)
        assert tickets() == [] and not any(".wait." in entry for entry in os.listdir(slots.slots_dir()))

    def test_low_memory_keeps_a_waiter_waiting(self, git_repo, monkeypatch, capfd):
        monkeypatch.setattr(slots, "free_memory_mb", lambda: 50)
        assert tb(git_repo, "run", "--wait", "--timeout", "0.6", "replay", "--", sys.executable, "-c",
                  "pass") == slots.BUSY_EXIT
        assert "WAITING for replay: 50 MB of memory are free, replay starts only with 100 MB" in \
            capfd.readouterr().out
        assert in_use("replay", 2) == 0 and tickets("replay") == []

    @pytest.mark.skipif(os.name == "nt", reason="terminating a process on Windows gives it no chance to react")
    def test_the_slot_is_released_when_a_waited_run_is_stopped(self, git_repo, tmp_path):
        pid_file = tmp_path / "pid"
        code = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(30)"
        run = start_tb(git_repo, "run", "--wait", "suite", "--", sys.executable, "-c", code)
        try:
            assert wait_until(lambda: pid_file.exists() and pid_file.read_text() != "")
            run.terminate()
            assert run.wait(timeout=30) == 128 + signal.SIGTERM
            assert wait_until(lambda: gone(int(pid_file.read_text())))
            assert in_use("suite") == 0 and tickets() == []
        finally:
            end(run)

    @pytest.mark.parametrize("argv", [["run", "--timeout", "5", "suite"],
                                      ["run", "--wait", "--timeout", "-1", "suite"]])
    def test_wrong_timeouts(self, git_repo, capfd, argv):
        assert tb(git_repo, *argv) == 1
        assert "--timeout goes with --wait" in capfd.readouterr().err


@pytest.fixture
def other_repo(tmp_path_factory):
    """A second project of the machine: a repository of its own with the same resources and slots folder."""
    return git_init(make_repo(tmp_path_factory.mktemp("other")))


def project_of(tree) -> str:
    """The project of a repository as `tb run` notes it (git: its common git folder)."""
    return os.path.normcase(os.path.realpath(tree / ".git"))


def waiter(name: str, project=None, at: int = 0) -> tuple:
    """A waiter as `slots.queue` lists it: arrived at that time, of that project (None: a note without one)."""
    return (at, 1), {"by": name} if project is None else {"by": name, "project": project}


def names(order) -> list[str]:
    return [note["by"] for _key, note in order]


class TestTurnOrder:
    """slots.turn_order: the projects take turns, a project's own waiters go first come, first served."""

    def test_one_project_is_served_in_arrival_order(self):
        waiting = [waiter("a1", "A", 1), waiter("a2", "A", 2), waiter("a3", "A", 3)]
        assert names(slots.turn_order(waiting, {})) == ["a1", "a2", "a3"]
        assert names(slots.turn_order(waiting, {"A": 50.0})) == ["a1", "a2", "a3"]

    def test_a_project_that_had_the_slot_last_lets_the_other_one_go_first(self):
        waiting = [waiter("a1", "A", 1), waiter("a2", "A", 2), waiter("a3", "A", 3), waiter("b1", "B", 4)]
        assert names(slots.turn_order(waiting, {"A": 100.0, "B": 50.0})) == ["b1", "a1", "a2", "a3"]
        assert names(slots.turn_order(waiting, {"A": 100.0})) == ["b1", "a1", "a2", "a3"]  # B never had one

    def test_the_projects_alternate(self):
        waiting = [waiter("a1", "A", 1), waiter("a2", "A", 2), waiter("a3", "A", 3), waiter("b1", "B", 4),
                   waiter("b2", "B", 5)]
        assert names(slots.turn_order(waiting, {"A": 100.0})) == ["b1", "a1", "b2", "a2", "a3"]
        assert names(slots.turn_order(waiting, {"A": 50.0, "B": 100.0})) == ["a1", "b1", "a2", "b2", "a3"]

    def test_without_any_turn_the_project_of_the_first_waiter_starts(self):
        waiting = [waiter("a1", "A", 1), waiter("a2", "A", 2), waiter("b1", "B", 3), waiter("c1", "C", 4)]
        assert names(slots.turn_order(waiting, {})) == ["a1", "b1", "c1", "a2"]

    def test_three_projects_go_by_their_last_turn(self):
        waiting = [waiter("a1", "A", 1), waiter("b1", "B", 2), waiter("c1", "C", 3), waiter("a2", "A", 4)]
        assert names(slots.turn_order(waiting, {"A": 30.0, "B": 10.0, "C": 20.0})) == ["b1", "c1", "a1", "a2"]

    def test_waiters_that_name_no_project_are_one_project(self):
        waiting = [waiter("old1", None, 1), waiter("old2", None, 2), waiter("b1", "B", 3)]
        assert names(slots.turn_order(waiting, {"": 100.0})) == ["b1", "old1", "old2"]
        assert names(slots.turn_order(waiting, {"B": 100.0})) == ["old1", "b1", "old2"]

    def test_the_given_turns_and_waiters_are_left_as_they_are(self):
        waiting, turns = [waiter("a1", "A", 1), waiter("b1", "B", 2)], {"A": 5.0}
        slots.turn_order(waiting, turns)
        assert turns == {"A": 5.0} and names(waiting) == ["a1", "b1"]


class TestTurnsFile:
    """`<resource>.turns.json`: when each project last took a slot."""

    def test_a_turn_is_noted_and_a_later_one_replaces_it(self):
        folder = slots.slots_dir()
        assert slots.read_turns(folder, "suite") == {}
        slots.record_turn(folder, "suite", "A", 10.0)
        slots.record_turn(folder, "suite", "B", 20.0)
        slots.record_turn(folder, "suite", "A", 30.0)
        slots.record_turn(folder, "suite", "B", 5.0)   # an earlier turn never replaces a later one
        assert slots.read_turns(folder, "suite") == {"A": 30.0, "B": 20.0}
        assert slots.read_turns(folder, "replay") == {}  # each resource has its own turns

    def test_only_the_last_served_projects_are_kept(self, monkeypatch):
        monkeypatch.setattr(slots, "TURNS_KEEP", 3)
        folder = slots.slots_dir()
        for number in range(1, 6):
            slots.record_turn(folder, "suite", f"P{number}", float(number))
        assert slots.read_turns(folder, "suite") == {"P3": 3.0, "P4": 4.0, "P5": 5.0}

    @pytest.mark.parametrize("content", ["not json", "[1, 2]", '{"A": "soon", "B": true, "C": 7}'])
    def test_an_unreadable_file_counts_as_no_turns_and_is_replaced(self, content):
        folder = slots.slots_dir()
        with open(os.path.join(folder, "suite.turns.json"), "w", encoding="utf-8") as f:
            f.write(content)
        assert slots.read_turns(folder, "suite") == ({"C": 7} if "C" in content else {})
        slots.record_turn(folder, "suite", "A", 10.0)
        assert slots.read_turns(folder, "suite")["A"] == 10.0

    def test_a_folder_that_cannot_be_written_does_not_fail(self, tmp_path):
        (tmp_path / "file").write_text("", encoding="utf-8")
        folder = str(tmp_path / "file" / "sub")  # a file is in the way
        slots.record_turn(folder, "suite", "A", 10.0)
        assert slots.read_turns(folder, "suite") == {} and slots.turns_now(folder, "suite", 1, keep=True) == {}

    def test_a_file_that_cannot_be_replaced_leaves_nothing_behind(self, monkeypatch):
        folder = slots.slots_dir()
        slots.record_turn(folder, "suite", "A", 10.0)

        def refuse(_source, _target):
            raise PermissionError("the file is open elsewhere")  # as on Windows while another process reads it
        monkeypatch.setattr(slots.os, "replace", refuse)
        slots.record_turn(folder, "suite", "B", 20.0)
        monkeypatch.undo()
        assert slots.read_turns(folder, "suite") == {"A": 10.0}
        assert [entry for entry in os.listdir(folder) if entry.endswith(".tmp")] == []

    def test_the_holder_of_an_older_board_is_counted_and_kept(self):
        folder = slots.slots_dir()
        slot = slots.acquire("suite", 1, folder, {"by": "old", "started": 40.0})  # a note without a project
        try:
            assert slots.turns_now(folder, "suite", 1) == {"": 40.0}
            assert slots.read_turns(folder, "suite") == {}                        # looking alone writes nothing
            assert slots.turns_now(folder, "suite", 1, keep=True) == {"": 40.0}
        finally:
            slots.release(slot)
        assert slots.read_turns(folder, "suite") == {"": 40.0}                    # it still counts afterwards

    def test_a_holder_that_names_its_project_notes_its_turn_itself(self):
        folder = slots.slots_dir()
        slot = slots.acquire("suite", 1, folder, {"by": "new", "started": 40.0, "project": "A"})
        try:
            assert slots.turns_now(folder, "suite", 1, keep=True) == {}
        finally:
            slots.release(slot)

    def test_a_run_notes_the_turn_of_its_project(self, git_repo):
        before = time.time()
        assert tb(git_repo, "run", "suite") == 0
        turns = slots.read_turns(slots.slots_dir(), "suite")
        assert list(turns) == [project_of(git_repo)] and before <= turns[project_of(git_repo)] <= time.time()
        first = turns[project_of(git_repo)]
        assert tb(git_repo, "run", "--wait", "suite") == 0
        assert slots.read_turns(slots.slots_dir(), "suite")[project_of(git_repo)] > first

    def test_a_run_that_was_busy_notes_no_turn(self, git_repo, other_repo, monkeypatch, capfd):
        holder = slots.acquire("suite", 1, slots.slots_dir(), {"by": "holder", "project": "elsewhere"})
        try:
            assert tb(git_repo, "run", "suite") == slots.BUSY_EXIT
            assert tb(git_repo, "run", "--wait", "--timeout", "0.6", "suite") == slots.BUSY_EXIT
        finally:
            slots.release(holder)
        monkeypatch.setattr(slots, "free_memory_mb", lambda: 50)
        argv = ["replay", "--", sys.executable, "-c", "pass"]
        assert tb(git_repo, "run", *argv) == slots.BUSY_EXIT
        assert tb(git_repo, "run", "--wait", "--timeout", "0.6", *argv) == slots.BUSY_EXIT
        assert slots.read_turns(slots.slots_dir(), "suite") == {}
        assert slots.read_turns(slots.slots_dir(), "replay") == {}


SHORT = [sys.executable, "-c", "import time; time.sleep(0.3)"]


def served(*skip: str) -> list[str]:
    """Who ran, in the order the slots were taken (from the ledger), without those named."""
    runs = [r for r in slots.read_runs(slots.slots_dir()) if r["by"] not in skip]
    return [r["by"] for r in sorted(runs, key=lambda r: r["started"])]


class TestProjectsTakeTurns:
    """Two projects of one machine wait for the same slot: none of them keeps the other one out."""

    def queue_up(self, waiters, tree, who):
        waiters.append(start_tb(tree, "run", "--wait", "--by", who, "suite", "--", *SHORT))
        assert wait_until(lambda: len(tickets()) == len(waiters))

    def test_a_project_with_many_waiters_lets_the_other_project_in(self, git_repo, other_repo):
        holder = start_tb(git_repo, "run", "--by", "holder", "suite", "--", *SLEEP)
        waiters = []
        try:
            assert wait_until(lambda: held_by("suite", "holder"))
            assert wait_until(lambda: project_of(git_repo) in slots.read_turns(slots.slots_dir(), "suite"))
            for who in ("a1", "a2", "a3"):
                self.queue_up(waiters, git_repo, who)
            self.queue_up(waiters, other_repo, "b1")
            assert [t["by"] for t in tickets()] == ["a1", "a2", "a3", "b1"]          # as they came
            assert names(slots.in_turn("suite", 1, slots.slots_dir())) == ["b1", "a1", "a2", "a3"]
            holder.terminate()
            holder.wait(timeout=30)
            for process in waiters:
                process.communicate(timeout=60)
                assert process.returncode == 0
        finally:
            end(holder, *waiters)
        assert served("holder") == ["b1", "a1", "a2", "a3"]
        assert tickets() == [] and in_use("suite") == 0

    def test_two_projects_alternate(self, git_repo, other_repo):
        holder = start_tb(git_repo, "run", "--by", "holder", "suite", "--", *SLEEP)
        waiters = []
        try:
            assert wait_until(lambda: held_by("suite", "holder"))
            assert wait_until(lambda: project_of(git_repo) in slots.read_turns(slots.slots_dir(), "suite"))
            for tree, who in ((git_repo, "a1"), (git_repo, "a2"), (other_repo, "b1"), (other_repo, "b2")):
                self.queue_up(waiters, tree, who)
            holder.terminate()
            holder.wait(timeout=30)
            for process in waiters:
                process.communicate(timeout=60)
                assert process.returncode == 0
        finally:
            end(holder, *waiters)
        assert served("holder") == ["b1", "a1", "b2", "a2"]
        turns = slots.read_turns(slots.slots_dir(), "suite")
        assert set(turns) == {project_of(git_repo), project_of(other_repo)}

    def test_a_waiter_says_how_many_go_before_it(self, git_repo, other_repo):
        holder = start_tb(git_repo, "run", "--by", "holder", "suite", "--", *SLEEP)
        waiters = []
        try:
            assert wait_until(lambda: held_by("suite", "holder"))
            assert wait_until(lambda: project_of(git_repo) in slots.read_turns(slots.slots_dir(), "suite"))
            self.queue_up(waiters, git_repo, "a1")
            self.queue_up(waiters, other_repo, "b1")
            time.sleep(1.2)  # two looks of every waiter at the queue
            holder.terminate()
            holder.wait(timeout=30)
            first, _err = waiters[0].communicate(timeout=60)
            second, _err = waiters[1].communicate(timeout=60)
        finally:
            end(holder, *waiters)
        assert "WAITING for suite: 1 waiting before this one." in first      # a1 came first, b1 goes first
        assert "waiting before this one" not in second
        assert served("holder") == ["b1", "a1"]

    def test_tb_slots_lists_the_queue_in_turn_order(self, git_repo, other_repo, capfd):
        folder = slots.slots_dir()
        slots.record_turn(folder, "suite", project_of(git_repo), time.time())
        mine = slots.enqueue(folder, "suite", {"by": "executor T001", "project": project_of(git_repo)})
        theirs = slots.enqueue(folder, "suite", {"by": "executor T002", "project": project_of(other_repo)})
        try:
            assert tb(git_repo, "slots") == 0
            out = capfd.readouterr().out
            assert "  waiting 1: executor T002" in out and "  waiting 2: executor T001" in out
            assert tb(git_repo, "run", "--by", "rude", "suite") == slots.BUSY_EXIT
            assert "BUSY: 2 waiting for suite in the queue (tb run --wait), next executor T002" in \
                capfd.readouterr().out
        finally:
            slots.leave(mine)
            slots.leave(theirs)

    def test_a_waiter_goes_before_the_older_waiters_of_an_older_board_that_had_the_slot(self, git_repo, capfd):
        # A board from before the projects took turns: its holder's and its waiter's notes name no project.
        folder = slots.slots_dir()
        holder = slots.acquire("suite", 1, folder, {"by": "old holder", "pid": 1, "started": time.time()})
        old = slots.enqueue(folder, "suite", {"by": "old waiter", "pid": 1, "started": time.time()})
        timer = threading.Timer(1.5, lambda: slots.release(holder))
        try:
            timer.start()
            assert tb(git_repo, "run", "--wait", "--timeout", "20", "--by", "new", "suite") == 0
            out = capfd.readouterr().out
            assert RAN in out and "WAITING for suite: suite 1/1 in use, held by old holder" in out
            assert "waiting before this one" not in out
        finally:
            timer.cancel()
            timer.join()
            slots.release(holder)
            slots.leave(old)
        assert slots.read_turns(folder, "suite")[""] > 0  # the older board's turn was noted for it

    def test_a_waiter_lets_an_older_board_in_that_did_not_have_the_slot(self, git_repo, capfd):
        folder = slots.slots_dir()
        assert tb(git_repo, "run", "suite") == 0                # this project had the slot, the older board not
        old = slots.enqueue(folder, "suite", {"by": "old waiter", "pid": 1, "started": time.time()})
        try:
            capfd.readouterr()
            assert tb(git_repo, "run", "--wait", "--timeout", "1", "suite") == slots.BUSY_EXIT
            assert "WAITING for suite: 1 waiting before this one." in capfd.readouterr().out
        finally:
            slots.leave(old)


def watchdogs_of(parent: int) -> list[int]:
    """The live watchdogs (groupwatch.py) that are children of the process (Linux: read from /proc)."""
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", encoding="ascii", errors="replace") as f:
                fields = f.read().rsplit(")", 1)[1].split()
            with open(f"/proc/{entry}/cmdline", "rb") as f:
                cmdline = f.read()
        except OSError:
            continue
        if int(fields[1]) == parent and fields[0] not in ("Z", "X") and b"groupwatch.py" in cmdline:
            found.append(int(entry))
    return found


def open_files(pid: int) -> list[str]:
    folder = f"/proc/{pid}/fd"
    result = []
    for fd in os.listdir(folder):
        with contextlib.suppress(OSError):
            result.append(os.readlink(os.path.join(folder, fd)))
    return result


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="the checks read processes from /proc (Linux)")
class TestHardKill:
    """When tb itself dies (SIGKILL to it or to its process group), its watchdog ends the command's whole
    group and the slot frees; after a normal run no watchdog is left."""

    @pytest.mark.parametrize("target", ["pid", "group"])
    def test_a_hard_kill_of_tb_ends_the_group_and_the_next_waiter_runs(self, git_repo, tmp_path, target):
        script = family_script(tmp_path)
        holder = subprocess.Popen([sys.executable, TB, "--config", str(git_repo / ".claude" / "board" / "board.json"),
                                   "run", "--by", "holder", "suite", "--", sys.executable, script],
                                  cwd=git_repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  start_new_session=True)  # tb in a group of its own, as a harness's background task
        waiter = None
        try:
            assert wait_until(lambda: len(family_pids(tmp_path)) == 2 and held_by("suite", "holder"))
            dogs = watchdogs_of(holder.pid)
            assert len(dogs) == 1
            assert not any(".lock" in path for path in open_files(dogs[0]))  # it holds no slot
            waiter = start_tb(git_repo, "run", "--wait", "--by", "next", "suite")
            assert wait_until(lambda: len(tickets()) == 1)
            pids = family_pids(tmp_path)
            started = time.monotonic()
            if target == "pid":
                holder.kill()
            else:
                os.killpg(holder.pid, signal.SIGKILL)  # tb's group id: its pid (a new session)
            holder.wait(timeout=30)  # its output pipe may be held by the command
            assert wait_until(lambda: all(gone(pid) for pid in pids), 5)
            assert time.monotonic() - started < 5
            out, _err = waiter.communicate(timeout=30)
            assert waiter.returncode == 0 and RAN in out
            assert wait_until(lambda: gone(dogs[0]), 5)
            assert in_use("suite") == 0 and tickets() == []
        finally:
            if holder.poll() is None:
                holder.kill()
            kill_family(tmp_path)  # first: the command may hold the output pipes of tb
            end(holder, waiter)

    def test_no_watchdog_is_left_after_a_run(self, git_repo, tmp_path):
        script = family_script(tmp_path, leave=True)
        try:
            assert tb(git_repo, "run", "suite", "--", sys.executable, script) == 0
            assert watchdogs_of(os.getpid()) == []
            assert tb(git_repo, "run", "suite", "--", sys.executable, "-c", "raise SystemExit(3)") == 3
            assert watchdogs_of(os.getpid()) == []
        finally:
            kill_family(tmp_path)

    def test_no_watchdog_is_left_after_a_stopped_run(self, monkeypatch):
        monkeypatch.setattr(slots, "STOP_SECONDS", 1)
        slot = slots.acquire("suite", 1, slots.slots_dir(), {})
        timer = threading.Timer(1.0, lambda: os.kill(os.getpid(), signal.SIGTERM))
        try:
            timer.start()
            assert slots.run_command(SLEEP, False, slot) == 128 + signal.SIGTERM
            assert watchdogs_of(os.getpid()) == []
        finally:
            timer.cancel()
            slots.release(slot)

    def test_a_command_that_cannot_start_leaves_no_watchdog(self, tmp_path):
        slot = slots.acquire("suite", 1, slots.slots_dir(), {})
        try:
            with pytest.raises(FileNotFoundError):
                slots.run_command([str(tmp_path / "no-such-command")], False, slot)
            assert wait_until(lambda: watchdogs_of(os.getpid()) == [], 5)
        finally:
            slots.release(slot)


@pytest.mark.skipif(os.name == "nt", reason="process groups are POSIX")
class TestGroupWatch:
    """The watchdog itself (groupwatch.watch), on a group of its own."""

    def group(self, tmp_path):
        """A process group of a leader and a child that ignores SIGTERM: (the leader, the child's pid)."""
        pid_file = tmp_path / "pid"
        stubborn = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
        code = (f"import subprocess, sys, time; g = subprocess.Popen([sys.executable, '-c', {stubborn!r}]); "
                f"open({str(pid_file)!r}, 'w').write(str(g.pid)); time.sleep(60)")
        leader = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
        assert wait_until(lambda: pid_file.exists() and pid_file.read_text() != "")
        return leader, int(pid_file.read_text())

    def feed(self, text: str) -> int:
        """The read end of a pipe that says text and ends (as tb's end of it when tb is gone)."""
        read, write = os.pipe()
        os.write(write, text.encode("ascii"))
        os.close(write)
        return read

    @pytest.mark.parametrize("said, ends", [("{pgid}\n", True), ("{pgid}\ndone\n", False), ("", False)])
    def test_the_group_ends_only_when_tb_died_while_it_ran(self, tmp_path, said, ends):
        from taskboard import groupwatch
        leader, child = self.group(tmp_path)
        fd = self.feed(said.format(pgid=leader.pid))
        try:
            started = time.monotonic()
            assert groupwatch.watch(0.5, fd) is ends
            if ends:
                assert leader.wait(timeout=10) == -signal.SIGTERM
                assert wait_until(lambda: gone(child), 5) and time.monotonic() - started < 5
            else:
                assert leader.poll() is None and not gone(child)
        finally:
            os.close(fd)
            with contextlib.suppress(OSError):
                os.killpg(leader.pid, signal.SIGKILL)
            leader.wait(timeout=10)

    def test_a_group_that_already_ended_is_left_alone(self):
        from taskboard import groupwatch
        leader = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
        leader.wait(timeout=10)
        fd = self.feed(f"{leader.pid}\n")
        try:
            assert groupwatch.watch(0.5, fd) is False
        finally:
            os.close(fd)
