"""
Tests for the cache of parsed task files (taskboard/cache.py): it returns what load_tasks() returns, parses a
file again only when it changed, and never trusts a file that was written a moment ago.
"""
import os
import threading

import pytest

from taskboard.cache import FRESH_SECONDS, TaskCache
from taskboard.model import STATES, load_tasks

TASK = """---
id: T001
title: A task
type: bug
priority: high
owner: null
created: 2026-10-01
updated: 2026-10-02
waiting_on: null
blocked_by: []
plan: null
branch: null
pr: null
---

## Problem
Something.

## Approach

## Acceptance

## Questions

## Decisions

## Log
- 2026-10-01 supervisor: created.
"""

# A modification time far enough in the past for every file to count as settled.
OLD = 1_700_000_000


def write(path, text: str, mtime: float = OLD) -> None:
    path.write_bytes(text.encode())
    os.utime(path, (mtime, mtime))


def task_text(number: int, extra: str = "") -> str:
    return TASK.replace("T001", f"T{number:03d}").replace("Something.", f"Something {number}. {extra}".strip())


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "Tasks"
    for state in STATES:
        (root / state).mkdir(parents=True)
    write(root / "00-Conception" / "T001-first.md", task_text(1))
    write(root / "01-Refinement" / "T002-second.md", task_text(2))
    write(root / "07-Done" / "T003-third.md", task_text(3))
    return root


class TestSameAsLoadTasks:
    def test_a_board_with_everything_load_tasks_handles(self, root):
        (root / "README.md").write_text("not a task\n", encoding="utf-8")
        (root / "00-Conception" / ".gitkeep").write_text("", encoding="utf-8")
        (root / "00-Conception" / "folder").mkdir()
        (root / "Extra").mkdir()
        write(root / "02-Ready" / "T004-broken.md", "no header\n")
        (root / "02-Ready" / "T005-binary.md").write_bytes(b"\xff\xfe not utf-8")
        cache = TaskCache()
        assert cache.load(str(root)) == load_tasks(str(root))
        assert cache.load(str(root)) == load_tasks(str(root))

    def test_a_missing_state_folder_is_reported(self, root):
        (root / "08-Dropped").rmdir()
        cache = TaskCache()
        assert cache.load(str(root)) == load_tasks(str(root))
        assert "08-Dropped/: missing state folder" in cache.load(str(root))["errors"]

    def test_a_missing_folder_raises_as_load_tasks_does(self, tmp_path):
        cache = TaskCache()
        with pytest.raises(OSError):
            cache.load(str(tmp_path / "nowhere"))
        with pytest.raises(OSError):
            cache.load(str(tmp_path / "nowhere"))

    def test_each_load_returns_a_list_of_its_own(self, root):
        cache = TaskCache()
        first = cache.load(str(root))
        first["tasks"].clear()
        assert len(cache.load(str(root))["tasks"]) == 3


class TestParsesOnlyWhatChanged:
    def test_settled_files_are_parsed_once(self, root):
        cache = TaskCache()
        first = cache.load(str(root))
        assert cache.parsed == 3
        second = cache.load(str(root))
        assert cache.parsed == 3
        assert all(a is b for a, b in zip(first["tasks"], second["tasks"]))

    def test_a_longer_file_is_read_again(self, root):
        cache = TaskCache()
        cache.load(str(root))
        write(root / "01-Refinement" / "T002-second.md", task_text(2, "More text."))
        assert cache.load(str(root)) == load_tasks(str(root))
        assert cache.parsed == 4

    def test_the_same_length_with_another_time_is_read_again(self, root):
        cache = TaskCache()
        cache.load(str(root))
        write(root / "01-Refinement" / "T002-second.md", task_text(2).replace("Something", "Otherwise"), OLD + 60)
        board = cache.load(str(root))
        assert board == load_tasks(str(root))
        assert "Otherwise 2." in board["tasks"][1]["sections"]["Problem"]

    def test_a_replaced_file_of_the_same_length_and_time_is_read_again(self, root):
        """What an atomic write does (a temporary file renamed over the task file), with the time put back."""
        path = root / "01-Refinement" / "T002-second.md"
        cache = TaskCache()
        cache.load(str(root))
        temp = root / "01-Refinement" / ".temp"
        write(temp, task_text(2).replace("Something", "Otherwise"))
        before = os.stat(path)
        os.replace(temp, path)
        after = os.stat(path)
        assert (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        if before.st_ino == after.st_ino:
            pytest.skip("this file system gave the replacing file the same file number")
        assert "Otherwise 2." in cache.load(str(root))["tasks"][1]["sections"]["Problem"]

    def test_a_moved_file_is_in_its_new_state_only(self, root):
        cache = TaskCache()
        cache.load(str(root))
        os.rename(root / "01-Refinement" / "T002-second.md", root / "02-Ready" / "T002-second.md")
        board = cache.load(str(root))
        assert board == load_tasks(str(root))
        assert [(t["state"], t["file"]) for t in board["tasks"]] == [
            ("00-Conception", "T001-first.md"), ("02-Ready", "T002-second.md"), ("07-Done", "T003-third.md")]

    def test_deleted_and_new_files(self, root):
        cache = TaskCache()
        cache.load(str(root))
        os.remove(root / "07-Done" / "T003-third.md")
        write(root / "00-Conception" / "T004-fourth.md", task_text(4))
        assert cache.load(str(root)) == load_tasks(str(root))
        assert cache.parsed == 4

    def test_a_file_that_comes_back_is_read_again(self, root):
        """Gone at one load, back at the next with the same length and time: nothing of the old entry is used."""
        path = root / "07-Done" / "T003-third.md"
        cache = TaskCache()
        cache.load(str(root))
        os.remove(path)
        cache.load(str(root))
        write(path, task_text(3).replace("Something", "Otherwise"))
        assert "Otherwise 3." in cache.load(str(root))["tasks"][2]["sections"]["Problem"]

    def test_two_folders_do_not_share_entries(self, root, tmp_path):
        other = tmp_path / "Other"
        for state in STATES:
            (other / state).mkdir(parents=True)
        write(other / "00-Conception" / "T001-first.md", task_text(1, "The other folder."))
        cache = TaskCache()
        assert cache.load(str(root)) == load_tasks(str(root))
        assert cache.load(str(other)) == load_tasks(str(other))
        assert cache.load(str(root)) == load_tasks(str(root))
        assert cache.parsed == 4


class Clock:
    def __init__(self, now: float):
        self.now = now

    def __call__(self) -> float:
        return self.now


class TestFreshFiles:
    """A file written less than FRESH_SECONDS before it was parsed is not trusted: a second write of the same
    length inside the file system's clock step would carry the same time stamp."""

    def test_a_fresh_file_is_parsed_at_every_load_until_it_settled(self, root):
        clock = Clock(OLD + 1)
        cache = TaskCache(clock=clock)
        cache.load(str(root))
        cache.load(str(root))
        assert cache.parsed == 6
        clock.now = OLD + FRESH_SECONDS
        cache.load(str(root))
        assert cache.parsed == 9
        cache.load(str(root))
        assert cache.parsed == 9

    def test_a_second_write_with_the_first_ones_time_stamp_is_seen(self, root):
        path = root / "01-Refinement" / "T002-second.md"
        clock = Clock(OLD + 1)
        cache = TaskCache(clock=clock)
        cache.load(str(root))
        # In place (same file number), same length, same time: only the content differs.
        with open(path, "r+b") as f:
            f.write(task_text(2).replace("Something", "Otherwise").encode())
        os.utime(path, (OLD, OLD))
        clock.now = OLD + 60
        assert "Otherwise 2." in cache.load(str(root))["tasks"][1]["sections"]["Problem"]

    def test_a_time_stamp_in_the_future_is_never_trusted(self, root):
        clock = Clock(OLD - 3600)
        cache = TaskCache(clock=clock)
        cache.load(str(root))
        cache.load(str(root))
        assert cache.parsed == 6

    def test_the_default_clock_trusts_old_files_and_not_new_ones(self, root):
        (root / "00-Conception" / "T009-new.md").write_bytes(task_text(9).encode())  # written now
        cache = TaskCache()
        cache.load(str(root))
        cache.load(str(root))
        assert cache.parsed == 5  # three old files once, the new one twice


class TestMemo:
    def test_a_value_is_computed_once_per_entry(self, root):
        cache = TaskCache()
        calls = []

        def title(task):
            calls.append(task["file"])
            return task["header"]["title"]

        for _ in range(3):
            for task in cache.load(str(root))["tasks"]:
                assert cache.memo(task, "title", title) == "A task"
        assert sorted(calls) == ["T001-first.md", "T002-second.md", "T003-third.md"]

    def test_a_changed_file_gets_a_new_value(self, root):
        cache = TaskCache()
        task = cache.load(str(root))["tasks"][1]
        assert "something 2." in cache.memo(task, "text", lambda t: t["sections"]["Problem"].lower())
        write(root / "01-Refinement" / "T002-second.md", task_text(2, "Changed."))
        task = cache.load(str(root))["tasks"][1]
        assert "changed." in cache.memo(task, "text", lambda t: t["sections"]["Problem"].lower())

    def test_names_are_kept_apart(self, root):
        cache = TaskCache()
        task = cache.load(str(root))["tasks"][0]
        assert cache.memo(task, "a", lambda t: 1) == 1
        assert cache.memo(task, "b", lambda t: 2) == 2
        assert cache.memo(task, "a", lambda t: 3) == 1

    def test_an_entry_the_cache_does_not_hold_is_computed_every_time(self, root):
        cache = TaskCache()
        cache.load(str(root))
        stranger = load_tasks(str(root))["tasks"][0]
        calls = []
        for _ in range(2):
            cache.memo(stranger, "x", lambda t: calls.append(1))
        assert len(calls) == 2

    def test_values_of_dropped_entries_are_dropped(self, root):
        cache = TaskCache()
        for task in cache.load(str(root))["tasks"]:
            cache.memo(task, "x", lambda t: 1)
        os.remove(root / "07-Done" / "T003-third.md")
        write(root / "01-Refinement" / "T002-second.md", task_text(2, "Changed."))
        cache.load(str(root))
        assert len(cache._memo) == 2
        assert sum("x" in values for values in cache._memo.values()) == 1


class TestThreads:
    def test_loads_from_several_threads_while_files_change(self, root):
        cache = TaskCache()
        errors = []
        stop = threading.Event()

        def reader():
            try:
                while not stop.is_set():
                    board = cache.load(str(root))
                    for task in board["tasks"]:
                        cache.memo(task, "title", lambda t: t["header"].get("title"))
                    assert len(board["tasks"]) >= 3
            except Exception as exc:  # noqa: BLE001 - the test reports whatever a thread hit
                errors.append(exc)

        threads = [threading.Thread(target=reader) for _ in range(6)]
        for thread in threads:
            thread.start()
        for round_ in range(40):
            write(root / "01-Refinement" / "T002-second.md", task_text(2, f"Round {round_}."), OLD + round_)
            write(root / "00-Conception" / f"T{100 + round_}-more.md", task_text(100 + round_))
        stop.set()
        for thread in threads:
            thread.join()
        assert not errors
        assert cache.load(str(root)) == load_tasks(str(root))


class TestWatcher:
    """The watcher (watch.py) loads the board through a cache of its own at every poll."""

    def config(self, root) -> dict:
        return {"sources": [{"name": "tasks", "root_path": str(root)}]}

    def test_an_idle_poll_parses_nothing(self, root):
        from taskboard import watch
        watch.snapshot(self.config(root))
        before = watch._CACHE.parsed
        for _ in range(3):
            assert watch.snapshot(self.config(root)) == set()
            assert watch.state(self.config(root))
        assert watch._CACHE.parsed == before

    def test_a_board_line_in_a_settled_file_is_seen_at_the_next_poll(self, root):
        from taskboard import watch
        path = root / "01-Refinement" / "T002-second.md"
        base = watch.snapshot(self.config(root))
        line = "- 2026-10-08 Alex (board): answered Q1."
        write(path, task_text(2) + line + "\n", OLD + 60)
        assert watch.snapshot(self.config(root)) - base == {("tasks", "T002", line)}

    def test_a_board_line_written_now_is_seen_at_the_next_poll(self, root):
        from taskboard import watch
        path = root / "01-Refinement" / "T002-second.md"
        base = watch.snapshot(self.config(root))
        line = "- 2026-10-08 Alex (board): a note."
        with open(path, "ab") as f:
            f.write((line + "\n").encode())
        assert watch.snapshot(self.config(root)) - base == {("tasks", "T002", line)}
        # A second line of the same length right after it, in place: the file is still fresh, so it is read.
        with open(path, "r+b") as f:
            f.write(path.read_bytes().replace(b"a note.", b"a vote."))
        assert ("tasks", "T002", line.replace("note", "vote")) in watch.snapshot(self.config(root))
