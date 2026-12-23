"""
Tests for the slots of heavy commands (taskboard/slots.py) and their commands `tb run`, `tb slots` and `tb runs`
(cli.py). Each test has its own slots folder (conftest: TB_SLOTS_DIR); the locks are real OS locks and the
commands real child processes.
"""
import contextlib
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from taskboard import cli, slots
from taskboard.config import BoardConfigError, validate_board_config
from taskboard.model import STATES

TB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tb.py")
# What the suite's command prints. Nothing else prints it: not the command's own text, and not a time, a
# process id or a temporary path in a message (a number such as 42 turns up in all three).
RAN = "ranranran"
RESOURCES = {"suite": {"slots": 1, "command": f'"{sys.executable}" -c "print(\'ran\' * 3)"'},
             "replay": {"slots": 2, "min_free_mb": 100}}
SLEEP = [sys.executable, "-c", "import time; time.sleep(30)"]


def make_repo(tree):
    """A project's files in the folder: the board's config with the resources, and the task folders."""
    (tree / ".claude" / "board").mkdir(parents=True)
    for state in STATES:
        (tree / "AI" / "Tasks" / state).mkdir(parents=True)
        (tree / "AI" / "Tasks" / state / ".gitkeep").write_text("", encoding="utf-8")
    config = {"main_branch": "master", "resources": RESOURCES,
              "sources": [{"name": "tasks", "root": "AI/Tasks", "prefix": "T", "editable": True}]}
    (tree / ".claude" / "board" / "board.json").write_text(json.dumps(config), encoding="utf-8")
    return tree


def git_init(tree):
    def git(*args):
        subprocess.run(["git", *args], cwd=tree, check=True, capture_output=True)
    git("init", "-q", "-b", "master")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    git("add", "-A")
    git("commit", "-q", "-m", "init")
    return tree


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


@pytest.fixture
def git_repo(repo, monkeypatch):
    git_init(repo)
    monkeypatch.chdir(repo)
    return repo


def tb(repo, *argv) -> int:
    return cli.main(["--config", str(repo / ".claude" / "board" / "board.json"), *argv])


def head_of(repo) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True,
                          check=True).stdout.strip()


def start_tb(repo, *argv) -> subprocess.Popen:
    """`tb` as a process of its own (it inherits TB_SLOTS_DIR)."""
    return subprocess.Popen([sys.executable, TB, "--config", str(repo / ".claude" / "board" / "board.json"), *argv],
                            cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def wait_until(condition, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def in_use(name: str, count: int = 1) -> int:
    return sum(1 for info in slots.holders(name, count, slots.slots_dir()) if info is not None)


def held_by(name: str, who: str, count: int = 1) -> bool:
    """A slot of the resource is taken and its holder's note is written (the lock comes first, the note after)."""
    return any(info and info.get("by") == who for info in slots.holders(name, count, slots.slots_dir()))


class TestConfig:
    def base(self, tmp_path, **keys):
        return {"sources": [{"name": "a", "root": str(tmp_path)}], **keys}

    def test_no_resources_by_default(self, tmp_path):
        assert validate_board_config(self.base(tmp_path))["resources"] == {}

    def test_defaults_of_a_resource(self, tmp_path):
        config = validate_board_config(self.base(tmp_path, resources={"suite": {}}))
        assert config["resources"] == {"suite": {"slots": 1, "command": None, "min_free_mb": 0}}

    @pytest.mark.parametrize("resources, message", [
        (["suite"], "resources must be an object"),
        ({"Suite": {}}, "lowercase word"),
        ({"suite": 1}, "resources.suite must be an object"),
        ({"suite": {"ttl": 5}}, "resources.suite must be an object"),
        ({"suite": {"slots": 0}}, "slots must be a whole number"),
        ({"suite": {"slots": True}}, "slots must be a whole number"),
        ({"suite": {"slots": 65}}, "slots must be a whole number"),
        ({"suite": {"command": " "}}, "command must be non-empty"),
        ({"suite": {"min_free_mb": -1}}, "min_free_mb must be a whole number"),
        ({"suite": {"min_free_mb": 1.5}}, "min_free_mb must be a whole number"),
    ])
    def test_invalid(self, tmp_path, resources, message):
        with pytest.raises(BoardConfigError, match=message):
            validate_board_config(self.base(tmp_path, resources=resources))


class TestSlots:
    def test_a_taken_slot_is_busy_until_released(self, tmp_path):
        folder = str(tmp_path / "s")
        first = slots.acquire("suite", 1, folder, {"by": "executor T001", "pid": 1, "started": time.time()})
        assert first is not None and first.number == 1
        assert slots.acquire("suite", 1, folder, {"by": "reviewer"}) is None
        held = slots.holders("suite", 1, folder)
        assert held[0]["by"] == "executor T001"
        assert "executor T001 (pid 1) since " in slots.describe_holder(held[0])
        slots.release(first)
        assert slots.holders("suite", 1, folder) == [None]
        again = slots.acquire("suite", 1, folder, {"by": "reviewer"})
        assert again is not None
        slots.release(again)

    def test_as_many_holders_as_slots(self, tmp_path):
        folder = str(tmp_path / "s")
        taken = [slots.acquire("replay", 2, folder, {"by": f"agent {n}"}) for n in (1, 2)]
        assert [slot.number for slot in taken] == [1, 2]
        assert slots.acquire("replay", 2, folder, {"by": "agent 3"}) is None
        slots.release(taken[0])
        third = slots.acquire("replay", 2, folder, {"by": "agent 3"})
        assert third.number == 1
        assert [info and info["by"] for info in slots.holders("replay", 2, folder)] == ["agent 3", "agent 2"]
        for slot in (third, taken[1]):
            slots.release(slot)

    def test_resources_do_not_share_slots(self, tmp_path):
        folder = str(tmp_path / "s")
        suite = slots.acquire("suite", 1, folder, {})
        replay = slots.acquire("replay", 1, folder, {})
        assert suite is not None and replay is not None
        slots.release(suite)
        slots.release(replay)

    def test_a_folder_that_does_not_exist_has_free_slots(self, tmp_path):
        assert slots.holders("suite", 2, str(tmp_path / "missing")) == [None, None]

    def test_the_slots_folder_comes_from_the_environment(self, monkeypatch, tmp_path):
        monkeypatch.setenv("TB_SLOTS_DIR", str(tmp_path / "x"))
        assert slots.slots_dir() == str(tmp_path / "x")
        monkeypatch.delenv("TB_SLOTS_DIR")
        assert slots.slots_dir() == os.path.join(os.path.expanduser("~"), ".claude", "tb-slots")

    def test_an_unusable_folder_is_an_error(self, tmp_path):
        (tmp_path / "file").write_text("x", encoding="utf-8")
        with pytest.raises(slots.SlotsError, match="TB_SLOTS_DIR"):
            slots.acquire("suite", 1, str(tmp_path / "file" / "sub"), {})

    def test_free_memory_is_a_number_or_unknown(self):
        free = slots.free_memory_mb()
        assert free is None or free > 0


class TestMachineValues:
    def test_board_values_without_a_machine_file(self, tmp_path):
        assert slots.limits({"slots": 3, "min_free_mb": 50}, "suite", str(tmp_path)) == (3, 50, False)

    def test_the_machine_file_overrides_each_value_alone(self, tmp_path):
        folder = str(tmp_path)
        assert slots.set_machine(folder, "suite", slots=1) == {"slots": 1}
        assert slots.limits({"slots": 3, "min_free_mb": 50}, "suite", folder) == (1, 50, True)
        assert slots.set_machine(folder, "suite", min_free_mb=4000) == {"slots": 1, "min_free_mb": 4000}
        assert slots.limits({"slots": 3, "min_free_mb": 50}, "suite", folder) == (1, 4000, True)
        assert slots.limits({"slots": 3, "min_free_mb": 50}, "replay", folder) == (3, 50, False)
        assert slots.set_machine(folder, "suite", clear=True) == {}
        assert slots.limits({"slots": 3, "min_free_mb": 50}, "suite", folder) == (3, 50, False)

    @pytest.mark.parametrize("values", [{"slots": 0}, {"slots": 100}, {"min_free_mb": -5}])
    def test_wrong_values_are_refused(self, tmp_path, values):
        with pytest.raises(ValueError):
            slots.set_machine(str(tmp_path), "suite", **values)
        assert not (tmp_path / slots.MACHINE_FILE).exists()

    @pytest.mark.parametrize("text", ["[1]", "{not json", '{"suite": 2}', '{"suite": {"slots": 0}}'])
    def test_a_broken_machine_file_is_an_error(self, tmp_path, text):
        (tmp_path / slots.MACHINE_FILE).write_text(text, encoding="utf-8")
        with pytest.raises(slots.SlotsError):
            slots.limits({"slots": 1, "min_free_mb": 0}, "suite", str(tmp_path))


class TestLedger:
    def test_runs_are_kept_in_order_and_trimmed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(slots, "LEDGER_KEEP", 3)
        for n in range(5):
            slots.record_run(str(tmp_path), {"resource": "suite", "exit": n})
        assert [run["exit"] for run in slots.read_runs(str(tmp_path))] == [2, 3, 4]
        assert "\r" not in (tmp_path / slots.LEDGER_FILE).read_bytes().decode()

    def test_broken_lines_are_skipped(self, tmp_path):
        (tmp_path / slots.LEDGER_FILE).write_text('{"exit": 0}\nnot json\n[1]\n', encoding="utf-8")
        assert slots.read_runs(str(tmp_path)) == [{"exit": 0}]
        assert slots.read_runs(str(tmp_path / "missing")) == []

    @pytest.mark.parametrize("recorded, wanted, same", [
        ("d5298ee8135f3e18355d6e122ae30eeeccca095c", "d5298ee8135f3e18355d6e122ae30eeeccca095c", True),
        ("d5298ee8135f3e18355d6e122ae30eeeccca095c", "D5298EE", True),
        ("d5298ee8135f3e18355d6e122ae30eeeccca095c", "d5298e", False),      # too short to be sure
        ("d5298ee8135f3e18355d6e122ae30eeeccca095c", "e5298ee8", False),
        ("1234567890", "1234567", False),                                   # numbers are never prefixes
        ("57", "57", True), ("57", "r57", True), ("57", "5", False), ("570", "57", False),
        (None, "57", False), ("57", "", False),
    ])
    def test_which_revision_a_run_was_on(self, recorded, wanted, same):
        assert slots.head_matches(recorded, wanted) is same

    def test_a_run_reads_as_one_line(self):
        line = slots.describe_run({"resource": "suite", "exit": 0, "seconds": 391.4, "ended": 0, "by": "executor",
                                   "head": "d5298ee8135f3e18355d6e122ae30eeeccca095c", "dirty": False,
                                   "command": "pytest -q"})
        assert "suite  passed  6m31s  d5298ee8135f (clean)  by executor  [pytest -q]" in line
        assert "failed (exit 1)" in slots.describe_run({"exit": 1, "dirty": True})
        assert "uncommitted changes" in slots.describe_run({"exit": 1, "dirty": True})


class TestRun:
    def test_the_configured_command_runs_and_is_recorded(self, git_repo, capfd):
        assert tb(git_repo, "run", "--by", "executor T001", "suite") == 0
        out, err = capfd.readouterr()
        assert RAN in out
        assert f"tb run suite: exit 0 after 0m00s on {head_of(git_repo)}, clean; recorded" in err
        run, = slots.read_runs(slots.slots_dir())
        assert (run["resource"], run["exit"], run["by"], run["dirty"]) == ("suite", 0, "executor T001", False)
        assert run["head"] == head_of(git_repo) and run["project"] and run["cwd"] == os.getcwd()
        assert in_use("suite") == 0

    def test_a_command_of_its_own_passes_its_exit_code_on(self, git_repo, capfd):
        assert tb(git_repo, "run", "replay", "--", sys.executable, "-c", "import sys; sys.exit(3)") == 3
        run, = slots.read_runs(slots.slots_dir())
        assert run["exit"] == 3 and run["command"].endswith("-c import sys; sys.exit(3)")
        assert run["by"] == os.path.basename(os.getcwd())

    def test_uncommitted_changes_are_recorded(self, git_repo, capfd):
        (git_repo / "new.txt").write_text("x", encoding="utf-8")
        assert tb(git_repo, "run", "suite") == 0
        assert slots.read_runs(slots.slots_dir())[0]["dirty"] is True
        assert "with uncommitted changes" in capfd.readouterr().err

    def test_outside_version_control_the_run_has_no_revision(self, repo, monkeypatch, capfd):
        monkeypatch.chdir(repo)
        assert tb(repo, "run", "suite") == 0
        run, = slots.read_runs(slots.slots_dir())
        assert (run["head"], run["dirty"]) == (None, None)
        assert "on no revision; recorded" in capfd.readouterr().err

    def test_busy_runs_nothing_and_names_the_holder(self, git_repo, capfd):
        holder = start_tb(git_repo, "run", "--by", "executor T003", "suite", "--", *SLEEP)
        try:
            assert wait_until(lambda: held_by("suite", "executor T003"))
            assert tb(git_repo, "run", "--by", "reviewer T002", "suite") == slots.BUSY_EXIT
            out = capfd.readouterr().out
            assert "BUSY: suite 1/1 in use, held by executor T003 (pid " in out and "Nothing was run" in out
            assert RAN not in out and slots.read_runs(slots.slots_dir()) == []
        finally:
            holder.terminate()
            holder.wait(timeout=20)
        assert wait_until(lambda: in_use("suite") == 0)
        assert tb(git_repo, "run", "suite") == 0

    @pytest.mark.skipif(os.name == "nt", reason="terminating a process on Windows gives it no chance to react")
    def test_a_terminated_run_ends_its_command_and_frees_the_slot(self, git_repo, tmp_path):
        holder, child = self.start_sleeper(git_repo, tmp_path)
        started = time.monotonic()
        holder.terminate()
        assert holder.wait(timeout=20) == 128 + signal.SIGTERM and time.monotonic() - started < 5
        assert wait_until(lambda: not alive(child)) and in_use("suite") == 0
        run, = slots.read_runs(slots.slots_dir())
        assert run["exit"] == 128 + signal.SIGTERM

    def start_sleeper(self, repo, tmp_path):
        """A `tb run suite` whose command wrote its pid and sleeps: (the tb process, the command's pid)."""
        pid_file = tmp_path / "pid"
        code = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(30)"
        holder = start_tb(repo, "run", "suite", "--", sys.executable, "-c", code)
        assert wait_until(lambda: pid_file.exists() and pid_file.read_text() != "")
        return holder, int(pid_file.read_text())

    @pytest.mark.skipif(os.name == "nt", reason="the watchdog of a run is POSIX")
    def test_a_killed_run_ends_its_command_and_frees_the_slot(self, git_repo, tmp_path):
        # The command does not run on with the slot: the run's watchdog ends it.
        holder, child = self.start_sleeper(git_repo, tmp_path)
        holder.kill()
        holder.wait(timeout=20)
        try:
            assert wait_until(lambda: not alive(child), 5)
            assert wait_until(lambda: in_use("suite") == 0, 5)
            assert tb(git_repo, "run", "suite") == 0
        finally:
            with contextlib.suppress(OSError):
                os.kill(child, signal.SIGKILL)

    def test_too_little_free_memory_is_busy(self, git_repo, monkeypatch, capfd):
        monkeypatch.setattr(slots, "free_memory_mb", lambda: 99)
        assert tb(git_repo, "run", "replay", "--", sys.executable, "-c", "print('ran')") == slots.BUSY_EXIT
        out = capfd.readouterr().out
        assert "BUSY: 99 MB of memory are free, replay starts only with 100 MB or more" in out and "ran" not in out
        assert in_use("replay", 2) == 0
        monkeypatch.setattr(slots, "free_memory_mb", lambda: 100)
        assert tb(git_repo, "run", "replay", "--", sys.executable, "-c", "print('ran')") == 0

    def test_unknown_free_memory_does_not_block(self, git_repo, monkeypatch):
        monkeypatch.setattr(slots, "free_memory_mb", lambda: None)
        assert tb(git_repo, "run", "replay", "--", sys.executable, "-c", "pass") == 0

    def test_the_machine_values_decide(self, git_repo, capfd):
        assert tb(git_repo, "slots", "set", "replay", "--slots", "1") == 0
        holder = start_tb(git_repo, "run", "replay", "--", *SLEEP)
        try:
            assert wait_until(lambda: in_use("replay") == 1)
            assert tb(git_repo, "run", "replay", "--", sys.executable, "-c", "pass") == slots.BUSY_EXIT
        finally:
            holder.terminate()
            holder.wait(timeout=20)

    @pytest.mark.parametrize("argv, message", [
        (["run", "nope"], "'nope' is not a resource of this board (replay, suite)"),
        (["run", "replay"], "resources.replay has no command in board.json"),
        (["run", "suite", "--by", "x"], "options go before the resource"),
        (["run", "suite", "--", "no-such-command-anywhere"], "cannot start the command"),
    ])
    def test_wrong_calls(self, git_repo, capfd, argv, message):
        assert tb(git_repo, *argv) == 1
        assert message in capfd.readouterr().err
        assert in_use("suite") == 0 and slots.read_runs(slots.slots_dir()) == []

    def test_an_unusable_slots_folder_runs_nothing(self, git_repo, monkeypatch, tmp_path, capfd):
        (tmp_path / "file").write_text("x", encoding="utf-8")
        monkeypatch.setenv("TB_SLOTS_DIR", str(tmp_path / "file" / "sub"))
        assert tb(git_repo, "run", "suite") == 1
        out, err = capfd.readouterr()
        assert "TB_SLOTS_DIR" in err and RAN not in out


class TestSlotsCommand:
    def test_the_view_lists_resources_holders_and_memory(self, git_repo, capfd):
        assert tb(git_repo, "slots") == 0
        out = capfd.readouterr().out
        assert "replay: 0/2 in use (board.json; starts with 100 MB free or more)" in out
        assert "suite: 0/1 in use (board.json)" in out and "Slots folder: " + slots.slots_dir() in out
        holder = start_tb(git_repo, "run", "--by", "executor T003", "suite", "--", *SLEEP)
        try:
            assert wait_until(lambda: held_by("suite", "executor T003"))
            assert tb(git_repo, "slots") == 0
            out = capfd.readouterr().out
            assert "suite: 1/1 in use" in out and "  slot 1: executor T003 (pid " in out
        finally:
            holder.terminate()
            holder.wait(timeout=20)

    def test_without_resources(self, git_repo, capfd):
        path = git_repo / ".claude" / "board" / "board.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        del config["resources"]
        path.write_text(json.dumps(config), encoding="utf-8")
        assert tb(git_repo, "slots") == 0
        assert "No resources" in capfd.readouterr().out
        assert tb(git_repo, "run", "suite") == 1
        assert "none configured" in capfd.readouterr().err

    def test_set_writes_this_machines_values(self, git_repo, capfd):
        assert tb(git_repo, "slots", "set", "suite", "--slots", "2", "--min-free-mb", "3000") == 0
        assert "suite on this machine: min_free_mb 3000, slots 2" in capfd.readouterr().out
        assert tb(git_repo, "slots") == 0
        assert "suite: 0/2 in use (this machine's value; starts with 3000 MB free or more)" in capfd.readouterr().out
        assert tb(git_repo, "slots", "set", "suite", "--clear") == 0
        assert "the values of board.json" in capfd.readouterr().out

    @pytest.mark.parametrize("argv, message", [
        (["slots", "set"], "tb slots set <resource>"),
        (["slots", "set", "suite"], "give --slots, --min-free-mb or --clear"),
        (["slots", "set", "nope", "--slots", "1"], "'nope' is not a resource"),
        (["slots", "set", "suite", "--slots", "0"], "slots must be a whole number"),
        (["slots", "--slots", "2"], "tb slots takes no arguments"),
    ])
    def test_wrong_calls(self, git_repo, capfd, argv, message):
        assert tb(git_repo, *argv) == 1
        assert message in capfd.readouterr().err
        assert not os.path.exists(os.path.join(slots.slots_dir(), slots.MACHINE_FILE))


class TestRunsCommand:
    def test_a_passed_run_on_a_clean_head_counts(self, git_repo, capfd):
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 1
        assert "No run of suite that passed on" in capfd.readouterr().out
        assert tb(git_repo, "run", "suite") == 0
        capfd.readouterr()
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)[:8]) == 0
        out = capfd.readouterr().out
        assert "suite  passed" in out and f"suite passed on {head_of(git_repo)[:8]} with a clean tree." in out

    def test_a_command_of_its_own_never_counts_as_the_resource_passing(self, git_repo, capfd):
        ok = sys.executable, "-c", "pass"
        assert tb(git_repo, "run", "suite", "--", *ok) == 0
        assert tb(git_repo, "run", "suite", "--", sys.executable, "-c", "import no_such_module_for_this_test") == 1
        capfd.readouterr()
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 1
        out = capfd.readouterr().out
        assert "(custom command)  passed" in out and "(custom command)  failed (exit 1)" in out
        assert "does not count" in out
        assert tb(git_repo, "run", "suite") == 0
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 0

    def test_ledger_entries_from_before_the_custom_field_are_judged_by_their_command(self, git_repo, capfd):
        assert tb(git_repo, "run", "suite", "--", sys.executable, "-c", "pass") == 0
        scratch = slots.read_runs(slots.slots_dir())[-1]
        scratch.pop("custom")  # an entry as older boards wrote it
        slots.record_run(slots.slots_dir(), scratch)
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 1
        assert tb(git_repo, "run", "suite") == 0
        legacy = slots.read_runs(slots.slots_dir())[-1]
        legacy.pop("custom")
        slots.record_run(slots.slots_dir(), legacy)
        assert slots.is_custom(legacy, legacy["command"]) is False
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 0

    def test_dash_dash_is_custom_even_when_the_words_equal_the_configured_command(self, git_repo, capfd):
        board = git_repo / ".claude" / "board" / "board.json"
        config = json.loads(board.read_text(encoding="utf-8"))
        config["resources"]["suite"]["command"] = f"{sys.executable} -c pass"
        board.write_text(json.dumps(config), encoding="utf-8")
        for git in (["add", "-A"], ["commit", "-q", "-m", "plain command"]):
            subprocess.run(["git", *git], cwd=git_repo, check=True, capture_output=True)
        assert tb(git_repo, "run", "suite", "--", sys.executable, "-c", "pass") == 0
        assert slots.read_runs(slots.slots_dir())[-1]["custom"] is True
        capfd.readouterr()
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 1
        assert "(custom command)  passed" in capfd.readouterr().out
        assert tb(git_repo, "run", "suite") == 0
        assert slots.read_runs(slots.slots_dir())[-1]["custom"] is False
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 0

    def test_a_legacy_entry_of_another_command_is_labelled_in_listings(self, git_repo, capfd):
        head = head_of(git_repo)
        base = {"resource": "suite", "exit": 0, "started": 1, "ended": 2, "seconds": 1.0, "by": "x",
                "project": cli.backend(json.loads((git_repo / ".claude" / "board" / "board.json").read_text()))
                .work_state(os.getcwd()).get("project"), "head": head, "dirty": False}
        slots.record_run(slots.slots_dir(), {**base, "command": "python -c pass"})
        slots.record_run(slots.slots_dir(), {**base, "command": RESOURCES["suite"]["command"]})
        capfd.readouterr()
        assert tb(git_repo, "runs", "suite", "--head", head) == 0
        lines = [ln for ln in capfd.readouterr().out.splitlines() if "suite" in ln and "passed" in ln]
        assert sum("(custom command)" in ln for ln in lines) == 1
        assert tb(git_repo, "runs", "suite") == 0
        assert capfd.readouterr().out.count("(custom command)") == 1

    def test_a_failed_or_a_dirty_run_does_not_count(self, git_repo, capfd):
        assert tb(git_repo, "run", "suite", "--", sys.executable, "-c", "import sys; sys.exit(1)") == 1
        (git_repo / "new.txt").write_text("x", encoding="utf-8")
        assert tb(git_repo, "run", "suite") == 0
        capfd.readouterr()
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 1
        out = capfd.readouterr().out
        assert "failed (exit 1)" in out and "uncommitted changes" in out and "No run of suite that passed" in out

    def test_another_head_or_resource_does_not_count(self, git_repo, capfd):
        assert tb(git_repo, "run", "suite") == 0
        old = head_of(git_repo)
        (git_repo / "new.txt").write_text("x", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=git_repo, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "more"], cwd=git_repo, check=True)
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 1
        assert tb(git_repo, "runs", "suite", "--head", old) == 0
        assert tb(git_repo, "runs", "replay", "--head", old) == 1

    def test_a_worktree_sees_the_runs_of_its_repository(self, git_repo, tmp_path, monkeypatch, capfd):
        assert tb(git_repo, "run", "--by", "executor", "suite") == 0
        tree = tmp_path / "tree"
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(tree)], cwd=git_repo, check=True)
        monkeypatch.chdir(tree)
        capfd.readouterr()
        assert tb(tree, "runs", "suite", "--head", head_of(git_repo)) == 0
        assert "by executor" in capfd.readouterr().out

    def test_other_repositories_are_listed_only_with_all(self, git_repo, capfd):
        slots.record_run(slots.slots_dir(), {"resource": "suite", "exit": 0, "project": "elsewhere", "by": "other",
                                             "head": head_of(git_repo), "dirty": False, "ended": time.time()})
        assert tb(git_repo, "runs") == 0
        assert "No runs recorded" in capfd.readouterr().out
        assert tb(git_repo, "runs", "suite", "--head", head_of(git_repo)) == 1
        capfd.readouterr()
        assert tb(git_repo, "runs", "--all") == 0
        assert "by other" in capfd.readouterr().out

    def test_the_newest_runs_come_first(self, git_repo, capfd):
        for n in (1, 2, 3):
            assert tb(git_repo, "run", "--by", f"run{n}", "suite") == 0
        capfd.readouterr()
        assert tb(git_repo, "runs", "--last", "2") == 0
        lines = capfd.readouterr().out.strip().split("\n")
        assert len(lines) == 2 and "by run3" in lines[0] and "by run2" in lines[1]

    @pytest.mark.parametrize("argv, message", [
        (["runs", "--head", "abc1234"], "--head needs the resource"),
        (["runs", "nope"], "'nope' is not a resource"),
    ])
    def test_wrong_calls(self, git_repo, capfd, argv, message):
        assert tb(git_repo, *argv) == 1
        assert message in capfd.readouterr().err
