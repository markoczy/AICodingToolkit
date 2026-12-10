"""
A cache of parsed task files for the long-running front ends: the web board, which loads the whole board for
every page, and the watcher, which loads it at every poll. Parsing is what a load costs; a file is parsed again
only when it changed.

`TaskCache.load()` returns what `model.load_tasks()` returns for the same folder. A cached entry is used when
the file's size, modification time and file number (inode) are what they were when it was parsed AND it was
parsed at least FRESH_SECONDS after that modification time. A file written a moment ago is therefore read again
at every load until it has settled, so a file system with a coarse clock (FAT: 2 s) can't hide a second write of
the same length behind the first one's time stamp. The remaining blind spot is a settled file replaced by one of
equal size, equal modification time and equal file number; a write through the board tool can't produce it (it
replaces the file, which changes the number, and stamps it with the current time).

The cache is for reading only. Every write reads its file itself and compares its hash (store.apply_edit);
the command line tool, a short-lived process, does not use the cache at all. The task entries are shared
between loads and threads: nobody may change them.
"""

import os
import threading
import time
from typing import Any, Callable

from .model import load_tasks, read_task_file

FRESH_SECONDS = 3.0


class TaskCache:
    """Parsed task files by path, for any number of task folders. Safe to use from several threads."""

    def __init__(self, fresh_seconds: float = FRESH_SECONDS, clock: Callable[[], float] = time.time):
        self._fresh = fresh_seconds
        self._clock = clock
        self._lock = threading.Lock()
        # {tasks_dir: {file path: (stat key, settled, task entry)}}; settled: parsed late enough after the
        # file's modification time to be trusted. A load replaces its folder's dict, so the entries of files
        # that are gone (moved to another state, deleted) go with it.
        self._roots: dict[str, dict[str, tuple[tuple, bool, dict]]] = {}
        # {id(task entry): {name: value}} for the entries the cache holds (memo()).
        self._memo: dict[int, dict[str, Any]] = {}
        self.parsed = 0  # files read and parsed so far (tests and measurements)

    def load(self, tasks_dir: str) -> dict:
        """model.load_tasks(tasks_dir), with unchanged files taken from the cache. OSError as load_tasks."""
        with self._lock:
            old = self._roots.get(tasks_dir, {})
            new: dict[str, tuple[tuple, bool, dict]] = {}

            def read(path: str, state: str, name: str, rel_path: str) -> dict:
                try:
                    st = os.stat(path)
                except OSError:
                    return read_task_file(path, state, name, rel_path)  # reports why; never cached
                key = (st.st_size, st.st_mtime_ns, st.st_ino)
                known = old.get(path)
                if known is not None and known[0] == key and known[1]:
                    new[path] = known
                    return known[2]
                # The time is taken before the read: what is read is at least as new as that moment.
                settled = self._clock() - st.st_mtime >= self._fresh
                self.parsed += 1
                task = read_task_file(path, state, name, rel_path)
                new[path] = (key, settled, task)
                return task

            try:
                return load_tasks(tasks_dir, read)
            finally:
                kept = {id(entry[2]) for entry in new.values()}
                for entry in old.values():
                    if id(entry[2]) not in kept:
                        self._memo.pop(id(entry[2]), None)
                for task_id in kept:
                    self._memo.setdefault(task_id, {})
                self._roots[tasks_dir] = new

    def memo(self, task: dict, name: str, compute: Callable[[dict], Any]) -> Any:
        """compute(task), kept under name for as long as the cache holds this task entry (a changed file gets a
        new entry). For an entry the cache does not hold it is computed every time."""
        with self._lock:
            values = self._memo.get(id(task))
            if values is not None and name in values:
                return values[name]
        value = compute(task)
        with self._lock:
            values = self._memo.get(id(task))
            if values is not None:
                values[name] = value
        return value
