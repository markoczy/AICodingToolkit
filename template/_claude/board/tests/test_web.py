"""
Tests for the web board and the shared write path: the board's text edits (answer, note), the guarded file
write (hash conflict, read-only source, main-branch guard, paths), the config, the Flask routes and the
renderer. Everything runs on task folders in tmp_path.
"""
import json
import os
import re
import socket
import threading
import time

import pytest

from taskboard import cli, store
from taskboard.config import BoardConfigError, listen_host, load_board_config, validate_board_config
from taskboard.model import STATES, check_tasks, load_tasks, parse_task
from taskboard.store import content_hash
from taskboard.vcs import git as gitvcs
from taskboard.vcs import svn as svnvcs
from taskboard.textedit import (ConflictError, EditError, ForbiddenError, NotFoundError, add_note,
                                answer_question, fold)
from taskboard.web.app import create_app, search_text
from taskboard.web.options import parse_options, question_texts
from taskboard.web.render import render_markdown

BOARD_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOARD_WEB_DIR = os.path.join(BOARD_DIR, "taskboard", "web")
PACKAGE_CONFIG = os.path.join(BOARD_DIR, "board.json")


def apply_edit(*args, **kwargs):
    kwargs.setdefault("main_branch", "master")
    return store.apply_edit(*args, **kwargs)


def packaged_config() -> dict:
    """The board.json next to the package, or a skip: the project's build renders it from a template."""
    try:
        return load_board_config(PACKAGE_CONFIG, with_local=False)
    except BoardConfigError:
        pytest.skip("no readable board.json next to the package (the project's build renders it)")

TODAY = "2026-10-08"

TASK = """---
id: T001
title: A task
type: bug
priority: high
owner: null
created: 2026-10-01
updated: 2026-10-02
waiting_on: user     # null | user | supervisor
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
- **Q1** (answered 2026-10-02, user): Old? → yes
- **Q2** (open, for user): Which one?
- **Q3** (open, for supervisor): Internal?

## Decisions
- 2026-10-02, user: old decision.

## Log
- 2026-10-01 supervisor: created.
"""

ANSWERED_Q2 = """---
id: T001
title: A task
type: bug
priority: high
owner: null
created: 2026-10-01
updated: 2026-10-08
waiting_on: supervisor     # null | user | supervisor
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
- **Q1** (answered 2026-10-02, user): Old? → yes
- **Q2** (answered 2026-10-08, user, for user): Which one? → the second
- **Q3** (open, for supervisor): Internal?

## Decisions
- 2026-10-02, user: old decision.
- 2026-10-08, user: Q2 → the second

## Log
- 2026-10-01 supervisor: created.
- 2026-10-08 user (board): answered Q2.
"""


BUSY_PROBLEM = "03-Implementation/T002-busy.md: a task in 03-Implementation can't wait on the user"


def without_busy(problems: list[str]) -> list[str]:
    """The check's problems without the one of the `root` fixture's T002: a task with a question for the user
    in 03-Implementation, kept to show that the page takes no input there."""
    return [p for p in problems if not p.startswith(BUSY_PROBLEM)]


def problems_of(text: str) -> list[str]:
    return check_tasks({"states": STATES, "tasks": [parse_task(text, "01-Refinement", "T001-a.md", "x")],
                        "errors": []})


class TestAnswerQuestion:
    def test_exact_file_change(self):
        assert answer_question(TASK, "Q2", "the second", TODAY) == ANSWERED_Q2
        assert problems_of(ANSWERED_Q2) == []

    def test_waiting_on_stays_user_while_another_user_question_is_open(self):
        text = TASK.replace("- **Q3** (open, for supervisor)", "- **Q3** (open, for user)")
        result = answer_question(text, "Q2", "x", TODAY)
        assert "waiting_on: user     # null" in result
        assert "- **Q3** (open, for user): Internal?" in result
        assert problems_of(result) == []

    @pytest.mark.parametrize("qid, message", [("Q1", "already answered"), ("Q9", "no question Q9")])
    def test_refused_questions(self, qid, message):
        with pytest.raises(EditError, match=message):
            answer_question(TASK, qid, "x", TODAY)

    def test_multi_line_question_gets_the_answer_on_its_last_line(self):
        text = TASK.replace("- **Q2** (open, for user): Which one?",
                            "- **Q2** (open, for user): Which one,\n  the first or the second?")
        result = answer_question(text, "Q2", "first", TODAY)
        assert "- **Q2** (answered 2026-10-08, user, for user): Which one,\n  the first or the second? → first\n" \
            in result
        assert problems_of(result) == []

    def test_empty_decisions_section(self):
        text = TASK.replace("## Decisions\n- 2026-10-02, user: old decision.\n", "## Decisions\n")
        result = answer_question(text, "Q2", "a", TODAY)
        assert "## Decisions\n- 2026-10-08, user: Q2 → a\n\n## Log" in result

    def test_crlf_file_keeps_crlf(self):
        result = answer_question(TASK.replace("\n", "\r\n"), "Q2", "the second", TODAY)
        assert result == ANSWERED_Q2.replace("\n", "\r\n")

    def test_mixed_line_endings_change_only_the_edited_lines(self):
        lf_mostly = TASK.replace("Something.\n", "Something.\r\n")
        assert answer_question(lf_mostly, "Q2", "the second", TODAY) == \
            ANSWERED_Q2.replace("Something.\n", "Something.\r\n")
        crlf_mostly = TASK.replace("\n", "\r\n").replace("Something.\r\n", "Something.\n")
        assert answer_question(crlf_mostly, "Q2", "the second", TODAY) == \
            ANSWERED_Q2.replace("\n", "\r\n").replace("Something.\r\n", "Something.\n")

    def test_file_without_final_newline(self):
        result = add_note(TASK.rstrip("\n"), "n", TODAY)
        assert result.endswith("- 2026-10-01 supervisor: created.\n- 2026-10-08 user (board): n")

    def test_control_characters_are_removed(self):
        result = add_note(TASK, "a b\x00c\x1bd\x7fe\tf\x0bg", TODAY)
        assert "user (board): a bcde f g\n" in result

    def test_input_is_one_line(self):
        result = answer_question(TASK, "Q2", "  line one\n\nline   two  ", TODAY)
        assert "Which one? → line one line two\n" in result

    @pytest.mark.parametrize("answer, message", [("   \n ", "empty"), ("x" * 2001, "longer than 2000")])
    def test_invalid_input(self, answer, message):
        with pytest.raises(EditError, match=message):
            answer_question(TASK, "Q2", answer, TODAY)

    def test_markup_in_answer_cannot_start_a_section(self):
        result = answer_question(TASK, "Q2", "a\n## Log\n- injected", TODAY)
        assert result.count("\n## Log\n") == 1 and problems_of(result) == []


class TestAddNote:
    def test_exact_file_change(self):
        text = TASK.replace("waiting_on: user", "waiting_on: executor").replace(
            "- **Q2** (open, for user)", "- **Q2** (open, for supervisor)")
        result = add_note(text, "please also check X", TODAY)
        expected = text.replace("updated: 2026-10-02", "updated: 2026-10-08").replace(
            "waiting_on: executor", "waiting_on: supervisor").replace(
            "- 2026-10-01 supervisor: created.\n",
            "- 2026-10-01 supervisor: created.\n- 2026-10-08 user (board): please also check X\n")
        assert result == expected
        assert problems_of(result) == []

    def test_note_with_open_user_question_keeps_waiting_on_user(self):
        result = add_note(TASK, "a note", TODAY)
        assert "waiting_on: user" in result
        assert problems_of(result) == []

    def test_empty_note_refused(self):
        with pytest.raises(EditError):
            add_note(TASK, "", TODAY)


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "Tasks"
    for state in STATES:
        (root / state).mkdir(parents=True)
    (root / "01-Refinement" / "T001-a-task.md").write_bytes(TASK.encode())
    (root / "03-Implementation" / "T002-busy.md").write_bytes(
        TASK.replace("T001", "T002").encode())
    return root


def source(root, editable=True) -> dict:
    return {"name": "public", "root": str(root), "root_path": str(root), "prefix": "T", "editable": editable}


def file_hash(path) -> str:
    return content_hash(path.read_bytes())


class TestApplyEdit:
    def answer(self, text):
        return answer_question(text, "Q2", "the second", TODAY)

    def test_writes_the_edit(self, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        problems = apply_edit(source(root), "01-Refinement", path.name, file_hash(path), self.answer)
        assert path.read_bytes() == ANSWERED_Q2.encode()
        assert problems == []
        assert sorted(os.listdir(root)) == sorted(STATES)

    def test_stale_hash_is_a_conflict_and_leaves_the_file(self, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        with pytest.raises(ConflictError):
            apply_edit(source(root), "01-Refinement", path.name, content_hash(b"older"), self.answer)
        assert path.read_bytes() == TASK.encode()

    def test_read_only_source(self, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        with pytest.raises(ForbiddenError, match="read-only"):
            apply_edit(source(root, editable=False), "01-Refinement", path.name, file_hash(path), self.answer)

    @pytest.mark.parametrize("state, name", [("01-Refinement", "..%2F..%2Fx.md"), ("..", "T001-a-task.md"),
                                             ("01-Refinement", "README.md"), ("01-Refinement", "T009-none.md")])
    def test_paths_outside_task_files_are_refused(self, root, state, name):
        with pytest.raises(NotFoundError):
            apply_edit(source(root), state, name, "", self.answer)

    def test_edit_that_adds_a_problem_is_refused(self, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        with pytest.raises(EditError, match="inconsistent"):
            apply_edit(source(root), "01-Refinement", path.name, file_hash(path),
                       lambda t: t.replace("priority: high", "priority: urgent"))
        assert path.read_bytes() == TASK.encode()

    def test_failed_replace_removes_the_temporary_file(self, root, monkeypatch):
        path = root / "01-Refinement" / "T001-a-task.md"

        def failing_replace(src, dst):
            raise PermissionError("in use")
        monkeypatch.setattr(store.os, "replace", failing_replace)
        with pytest.raises(EditError, match="Could not write"):
            apply_edit(source(root), "01-Refinement", path.name, file_hash(path), self.answer)
        assert path.read_bytes() == TASK.encode()
        assert sorted(os.listdir(root)) == sorted(STATES)


class TestConcurrentWrites:
    def test_second_writer_waits_and_gets_a_conflict(self, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        displayed = file_hash(path)
        first_editing = threading.Event()
        results: dict = {}

        def slow_note(text):
            first_editing.set()
            time.sleep(0.3)
            return add_note(text, "first", TODAY)

        def run(name, edit):
            try:
                apply_edit(source(root), "01-Refinement", path.name, displayed, edit)
                results[name] = "written"
            except ConflictError:
                results[name] = "conflict"

        first = threading.Thread(target=run, args=("first", slow_note))
        first.start()
        assert first_editing.wait(5)
        second = threading.Thread(target=run, args=("second", lambda t: add_note(t, "second", TODAY)))
        second.start()
        first.join(5)
        second.join(5)
        assert results == {"first": "written", "second": "conflict"}
        text = path.read_text(encoding="utf-8")
        assert "user (board): first" in text and "user (board): second" not in text


class TestGitGuard:
    def make_tasks(self, tmp_path):
        tasks = tmp_path / "doc" / "Tasks"
        for state in STATES:
            (tasks / state).mkdir(parents=True)
        path = tasks / "01-Refinement" / "T001-a-task.md"
        path.write_bytes(TASK.encode())
        return tasks, path

    @pytest.mark.parametrize("branch,tracked", [("master", True), (None, False), (None, True),
                                                ("t066-feature", False)])
    def test_master_no_checkout_or_an_untracked_folder_is_allowed(self, tmp_path, monkeypatch, branch, tracked):
        tasks, path = self.make_tasks(tmp_path)
        monkeypatch.setattr(gitvcs, "git_branch", lambda p: branch)
        monkeypatch.setattr(gitvcs, "has_tracked_files", lambda p: tracked)
        apply_edit(source(tasks), "01-Refinement", path.name, file_hash(path),
                   lambda t: add_note(t, "n", TODAY))
        assert "user (board): n" in path.read_text(encoding="utf-8")

    @pytest.mark.parametrize("branch", ["t066-feature", "master-old", "main", "HEAD"])
    def test_other_branches_are_refused(self, tmp_path, monkeypatch, branch):
        tasks, path = self.make_tasks(tmp_path)
        monkeypatch.setattr(gitvcs, "git_branch", lambda p: branch)
        monkeypatch.setattr(gitvcs, "has_tracked_files", lambda p: True)
        with pytest.raises(ForbiddenError, match=r"not of 'master'"):
            apply_edit(source(tasks), "01-Refinement", path.name, file_hash(path),
                       lambda t: add_note(t, "n", TODAY))
        assert path.read_bytes() == TASK.encode()

    def test_outside_any_checkout(self, tmp_path):
        if gitvcs.git_branch(str(tmp_path.parent)) is not None:
            pytest.skip("the temp folder is inside a git checkout")
        assert gitvcs.git_branch(str(tmp_path)) is None


class TestSvnGuard:
    def make_tasks(self, tmp_path):
        tasks = tmp_path / "doc" / "Tasks"
        for state in STATES:
            (tasks / state).mkdir(parents=True)
        path = tasks / "01-Refinement" / "T001-a-task.md"
        path.write_bytes(TASK.encode())
        return tasks, path

    @pytest.mark.parametrize("location", ["^/trunk", "^/trunk/doc/Tasks", None])
    def test_trunk_or_no_working_copy_is_allowed(self, tmp_path, monkeypatch, location):
        tasks, path = self.make_tasks(tmp_path)
        monkeypatch.setattr(svnvcs, "svn_location", lambda p: location)
        apply_edit(source(tasks), "01-Refinement", path.name, file_hash(path),
                   lambda t: add_note(t, "n", TODAY), main_branch="trunk", vcs="svn")
        assert "user (board): n" in path.read_text(encoding="utf-8")

    @pytest.mark.parametrize("location", ["^/branches/t066-feature/doc/Tasks", "^/trunk-old/doc/Tasks",
                                          "^/tags/1.0"])
    def test_other_lines_are_refused(self, tmp_path, monkeypatch, location):
        tasks, path = self.make_tasks(tmp_path)
        monkeypatch.setattr(svnvcs, "svn_location", lambda p: location)
        with pytest.raises(ForbiddenError, match=r"not of '\^/trunk'"):
            apply_edit(source(tasks), "01-Refinement", path.name, file_hash(path),
                       lambda t: add_note(t, "n", TODAY), main_branch="trunk", vcs="svn")
        assert path.read_bytes() == TASK.encode()

    def test_outside_any_working_copy(self, tmp_path):
        assert svnvcs.svn_location(str(tmp_path)) is None

    def test_the_guard_follows_the_configured_vcs(self, tmp_path, monkeypatch):
        """The git guard never runs on an svn board and the other way round."""
        tasks, path = self.make_tasks(tmp_path)
        monkeypatch.setattr(gitvcs, "git_branch", lambda p: "t066-feature")
        monkeypatch.setattr(gitvcs, "has_tracked_files", lambda p: True)
        monkeypatch.setattr(svnvcs, "svn_location", lambda p: "^/branches/x/doc/Tasks")
        with pytest.raises(ForbiddenError, match="git checkout"):
            apply_edit(source(tasks), "01-Refinement", path.name, file_hash(path),
                       lambda t: add_note(t, "n", TODAY), main_branch="master", vcs="git")
        with pytest.raises(ForbiddenError, match="SVN working copy"):
            apply_edit(source(tasks), "01-Refinement", path.name, file_hash(path),
                       lambda t: add_note(t, "n", TODAY), main_branch="trunk", vcs="svn")
        monkeypatch.setattr(gitvcs, "git_branch", lambda p: "master")
        apply_edit(source(tasks), "01-Refinement", path.name, file_hash(path),
                   lambda t: add_note(t, "n", TODAY), main_branch="master", vcs="git")
        assert "user (board): n" in path.read_text(encoding="utf-8")


def config_dict(root, **overrides) -> dict:
    config = {"sources": [{"name": "public", "root": str(root), "editable": True}], "main_branch": "master"}
    config.update(overrides)
    return config


class TestConfig:
    def test_defaults(self, root):
        config = validate_board_config(config_dict(root))
        assert (config["host"], config["port"], config["refresh_seconds"]) == ("127.0.0.1", 5070, 5)
        assert config["sources"][0]["root_path"] == str(root)

    def test_ticket_url_is_optional(self, root):
        assert validate_board_config(config_dict(root))["ticket_url"] is None
        config = validate_board_config(config_dict(root, ticket_url="https://tracker.example/browse/{ticket}"))
        assert config["ticket_url"] == "https://tracker.example/browse/{ticket}"

    def test_editable_defaults_to_false(self, root):
        config = validate_board_config({"sources": [{"name": "a", "root": str(root)}]})
        assert config["sources"][0]["editable"] is False

    @pytest.mark.parametrize("change, message", [
        ({"colour": "red"}, "Unknown config key"),
        ({"ticket_url": "tracker.example/{ticket}"}, "ticket_url"),
        ({"ticket_url": "https://tracker.example/browse/"}, "ticket_url"),
        ({"ticket_url": "https://tracker.example/{ticket}/{ticket}"}, "ticket_url"),
        ({"ticket_url": "javascript:alert('{ticket}')"}, "ticket_url"),
        ({"ticket_url": ["https://tracker.example/{ticket}"]}, "ticket_url"),
        ({"host": "0.0.0.0"}, "loopback"),
        ({"host": "example.com"}, "loopback"),
        ({"port": 0}, "port"),
        ({"port": True}, "port"),
        ({"refresh_seconds": 0}, "refresh_seconds"),
        ({"sources": []}, "non-empty"),
        ({"sources": [{"name": "a b", "root": "x"}]}, "name must match"),
        ({"sources": [{"name": "a", "root": "root:does/not/exist"}]}, "not found"),
        ({"sources": [{"name": "a", "root": "ROOT", "writable": True}]}, "unknown key"),
        ({"sources": [{"name": "a", "root": "ROOT"}, {"name": "a", "root": "ROOT"}]}, "duplicate"),
        ({"sources": [{"name": "a", "root": "ROOT", "editable": "yes"}]}, "editable"),
        ({"sources": [{"name": "a", "root": "ROOT"}, {"name": "b", "root": "ROOT"}]}, "prefix T is used"),
        ({"sources": [{"name": "a", "root": "ROOT", "prefix": "t1"}]}, "uppercase"),
        ({"roles": ["executor"]}, "must contain supervisor, user"),
        ({"types": []}, "types"),
        ({"main_branch": ""}, "main_branch"),
        ({"vcs": "hg"}, "vcs must be one of git, svn"),
        ({"vcs": 1}, "vcs must be one of"),
        ({"ownership": "loose"}, "ownership must be one of strict, open"),
        ({"watch": {"board_idle_minutes": -1}}, "board_idle_minutes"),
        ({"watch": {"quiet": 3}}, "watch"),
        ({"reload": {"budget": 3}}, "reload must be an object"),
        ({"reload": {"budget_bytes": 0}}, "reload.budget_bytes"),
        ({"reload": {"budget_bytes": True}}, "reload.budget_bytes"),
        ({"reload": 5}, "reload must be an object"),
    ])
    def test_invalid(self, root, change, message):
        change = json.loads(json.dumps(change).replace('"ROOT"', json.dumps(str(root))))
        with pytest.raises(BoardConfigError, match=message):
            validate_board_config(config_dict(root, **change))

    def test_reload_budget_is_accepted(self, root):
        validate_board_config(config_dict(root, reload={"budget_bytes": 1000}))

    @pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
    def test_loopback_hosts(self, root, host):
        assert validate_board_config(config_dict(root, host=host))["host"] == host

    def test_packaged_config(self):
        config = packaged_config()
        assert config["sources"] and config["sources"][0]["editable"]
        assert config["host"] == "127.0.0.1" and config["vcs"] in ("git", "svn")
        assert config["main_branch"] and config["ownership"] in ("strict", "open")

    def test_vcs_and_ownership_defaults(self, root):
        config = validate_board_config(config_dict(root))
        assert config["vcs"] == "git" and config["ownership"] == "strict"
        config = validate_board_config({**config_dict(root), "vcs": "svn", "ownership": "open"})
        assert config["ownership"] == "open" and config["watch"]["board_idle_minutes"] == 15

    def test_paths_are_relative_to_the_repo_root(self, tmp_path):
        (tmp_path / "repo" / "tasks").mkdir(parents=True)
        (tmp_path / "repo" / "cfg").mkdir()
        path = tmp_path / "repo" / "cfg" / "board.json"
        path.write_text(json.dumps({"repo_root": "..", "sources": [{"name": "a", "root": "tasks"}]}),
                        encoding="utf-8")
        config = load_board_config(str(path))
        assert config["sources"][0]["root_path"] == str(tmp_path / "repo" / "tasks")

    def test_missing_file(self, tmp_path):
        with pytest.raises(BoardConfigError):
            load_board_config(str(tmp_path / "missing.json"))


class FixedDate:
    @staticmethod
    def today():
        import datetime
        return datetime.date.fromisoformat(TODAY)


@pytest.fixture
def client(root, tmp_path, monkeypatch):
    monkeypatch.setattr("taskboard.web.app.date", FixedDate)
    private = tmp_path / "Private"
    for state in STATES:
        (private / state).mkdir(parents=True)
    (private / "02-Ready" / "P001-secret.md").write_bytes(
        TASK.replace("T001", "P001").replace("priority: high", "priority: low").encode())
    (private / "00-Conception" / "P002-broken.md").write_text("no header\n", encoding="utf-8")
    config = validate_board_config({"sources": [
        {"name": "public", "root": str(root), "editable": True},
        {"name": "private", "root": str(private), "prefix": "P"},
    ], "main_branch": "master"})
    return LocalClient(create_app(config).test_client())


BASE_URL = "http://127.0.0.1:5070"


class LocalClient:
    """The Flask test client, addressing the board as the browser does (loopback host and its port)."""

    def __init__(self, client):
        self.client = client

    def get(self, url, **kwargs):
        kwargs.setdefault("base_url", BASE_URL)
        return self.client.get(url, **kwargs)

    def post(self, url, **kwargs):
        kwargs.setdefault("base_url", BASE_URL)
        return self.client.post(url, **kwargs)


def form_fields(html: str) -> dict:
    return {"token": re.search(r'name="token" value="([^"]+)"', html).group(1),
            "hash": re.search(r'name="hash" value="([^"]+)"', html).group(1)}


TASK_URL = "/task/public/01-Refinement/T001-a-task.md"


class TestApp:
    def column(self, html: str, state: str) -> str:
        start = html.index(f"<h2>{state} ")
        end = html.find('<section class="column"', start)
        return html[start:end if end >= 0 else len(html)]

    def test_board_shows_every_task_in_its_column(self, client):
        html = client.get("/").get_data(as_text=True)
        assert "T001" in self.column(html, "01-Refinement")
        assert "T002" in self.column(html, "03-Implementation")
        assert "P001" in self.column(html, "02-Ready")
        assert "P002-broken.md" in self.column(html, "00-Conception")
        assert "private: 00-Conception/P002-broken.md" in html

    def test_a_state_no_type_can_reach_has_no_column_while_it_is_empty(self, root):
        skip = {"moves": {"03": ["01", "02", "05", "06", "07", "08"], "05": ["01", "02", "03", "06", "07", "08"]},
                "refuse": {"03": ["04"], "05": ["04"]}}

        def board(types, rules):
            config = validate_board_config(config_dict(root, types=types, type_rules=rules))
            return LocalClient(create_app(config).test_client()).get("/").get_data(as_text=True)

        assert "<h2>04-CodeReview " in board(["bug", "feature"], {"bug": skip})
        html = board(["bug", "feature"], {"bug": skip, "feature": skip})
        assert "<h2>04-CodeReview " not in html and "<h2>03-Implementation " in html and "<h2>06-Deploy " in html
        # A task that sits there (from before the rules changed) keeps its column.
        review = root / "04-CodeReview"
        review.mkdir(exist_ok=True)
        (review / "T009-old.md").write_bytes(TASK.replace("T001", "T009").encode())
        assert "T009" in self.column(board(["bug", "feature"], {"bug": skip, "feature": skip}), "04-CodeReview")

    def test_card_fields(self, client):
        html = self.column(client.get("/").get_data(as_text=True), "01-Refinement")
        for text in ("A task", "bug", "high", "public", "waiting on you", "2026-10-02",
                     "2026-10-01 supervisor: created."):
            assert text in html

    def test_filters(self, client, root):
        html = client.get("/?source=private").get_data(as_text=True)
        assert "P001" in html and "T001" not in html
        html = client.get("/?priority=low").get_data(as_text=True)
        assert "P001" in html and "T001" not in html
        (root / "02-Ready" / "T003-other.md").write_bytes(
            TASK.replace("T001", "T003").replace("waiting_on: user", "waiting_on: supervisor").replace(
                "(open, for user)", "(open, for supervisor)").encode())
        html = client.get("/?waiting=everyone").get_data(as_text=True)
        assert "T001" in html and "T003" not in html and "P001" in html

    def test_the_search_finds_a_task_by_its_text(self, client, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        path.write_bytes(TASK.replace("Something.", 'Only-In-Body "quoted" <b>&amp;</b>').encode())
        assert sorted(found(client, "")) == ["P001", "P002-broken.md", "T001", "T002"]
        assert found(client, "only-in-body") == ["T001"]
        assert found(client, '"quoted"') == ["T001"] and found(client, "<b>&amp;</b>") == ["T001"]
        assert found(client, "t001-a-task.md") == ["T001"]
        assert found(client, "p002-broken") == ["P002-broken.md"]

    def test_cards_do_not_carry_the_tasks_text(self, client, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        path.write_bytes(TASK.replace("Something.", "Only-In-Body").encode())
        html = client.get("/").get_data(as_text=True)
        assert "data-search" not in html and "only-in-body" not in html.lower()

    def test_board_has_the_search_field_in_the_header_outside_the_refreshed_part(self, client):
        html = client.get("/").get_data(as_text=True)
        header = re.search(r'<header class="tb-header">.*?</header>', html, flags=re.DOTALL).group(0)
        assert '<div class="search" hidden>' in header and 'id="search"' in header
        assert html.count('id="search"') == 1
        assert html.index("</header>") < html.index('id="board-live"') < html.index('class="board"')
        assert 'data-state="00-Conception"' in html
        assert 'id="search"' not in client.get(TASK_URL).get_data(as_text=True)

    def test_a_task_number_in_the_search_field_is_located(self, client, root):
        assert 'data-locate-url="/api/locate"' in client.get("/").get_data(as_text=True)
        for query, source, task_id in (("1", "public", "T001"), ("T001", "public", "T001"), ("t2", "public", "T002"),
                                       (" 002 ", "public", "T002"), ("p001", "private", "P001")):
            response = client.get("/api/locate", query_string={"q": query})
            assert response.get_json() == {"id": task_id, "url": f"/task/{source}/{task_id}"}, query
        # The filters play no role, and the url follows the task to its file.
        assert client.get("/task/public/T001").headers["Location"].endswith(TASK_URL)
        for query in ("", "9", "X001", "T", "a task", "T001-a-task", "1.5", "-1", "1" * 10):
            assert client.get("/api/locate", query_string={"q": query}).status_code == 404, query
        # A task in a later state and with a longer number.
        (root / "07-Done").mkdir(exist_ok=True)
        (root / "07-Done" / "T1234-done.md").write_bytes(TASK.replace("T001", "T1234").encode())
        assert client.get("/api/locate", query_string={"q": "1234"}).get_json()["id"] == "T1234"

    def test_search_field_is_not_part_of_the_filters_form(self, client):
        html = client.get("/").get_data(as_text=True)
        filters = re.search(r'<form class="filters.*?</form>', html, flags=re.DOTALL).group(0)
        assert 'id="search"' not in filters
        field = re.search(r'<input type="search"[^>]*>', html).group(0)
        assert "name=" not in field and "form=" not in field

    def test_detail_view_escapes_and_offers_forms(self, client, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        path.write_bytes(TASK.replace("Something.", "<script>alert(1)</script>").encode())
        html = client.get(TASK_URL).get_data(as_text=True)
        assert "<script>alert(1)" not in html and "&lt;script&gt;" in html
        assert "Answer Q2" in html and "Answer Q3" in html and "Add note" in html

    def test_no_forms_for_read_only_source_or_locked_state(self, client):
        html = client.get("/task/private/02-Ready/P001-secret.md").get_data(as_text=True)
        assert "read-only" in html and "Add note" not in html
        html = client.get("/task/public/03-Implementation/T002-busy.md").get_data(as_text=True)
        assert "Add note" not in html

    def test_check_flags_a_task_that_waits_on_the_user_where_the_page_takes_no_answer(self, root):
        flagged = [p for p in check_tasks(load_tasks(str(root))) if p.startswith(BUSY_PROBLEM)]
        assert len(flagged) == 1 and flagged[0].endswith("move it to 05-UserReview")

    def test_answer_and_note_are_written(self, client, root):
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        response = client.post(TASK_URL + "/answer", data={**fields, "question": "Q2", "answer": "the second"})
        assert response.status_code == 302
        path = root / "01-Refinement" / "T001-a-task.md"
        text = path.read_text(encoding="utf-8")
        assert text.replace("updated: 2026-10-08", "").replace("2026-10-08", "D") == \
            ANSWERED_Q2.replace("updated: 2026-10-08", "").replace("2026-10-08", "D").replace(
                "updated: " + TODAY, "") or "Which one? → the second" in text
        assert "Answer saved." in client.get(response.headers["Location"]).get_data(as_text=True)

        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        assert client.post(TASK_URL + "/note", data={**fields, "note": "thanks"}).status_code == 302
        assert "user (board): thanks" in path.read_text(encoding="utf-8")
        assert without_busy(check_tasks(load_tasks(str(root)))) == []

    def test_stale_hash_keeps_the_typed_text(self, client, root):
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        path = root / "01-Refinement" / "T001-a-task.md"
        path.write_bytes(TASK.replace("Something.", "Changed meanwhile.").encode())
        response = client.post(TASK_URL + "/note", data={**fields, "note": "my long note"})
        assert response.status_code == 409
        html = response.get_data(as_text=True)
        assert "changed since you opened it" in html and "my long note" in html and "Changed meanwhile." in html
        assert "my long note" not in path.read_text(encoding="utf-8")

    def test_bad_token_is_refused(self, client, root):
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        response = client.post(TASK_URL + "/note", data={**fields, "token": "guess", "note": "x"})
        assert response.status_code == 403
        assert (root / "01-Refinement" / "T001-a-task.md").read_bytes() == TASK.encode()

    @pytest.mark.parametrize("base_url, status", [
        ("http://127.0.0.1:5070", 200), ("http://localhost:5070", 200), ("http://[::1]:5070", 200),
        ("http://attacker.example:5070", 403), ("http://127.0.0.1:5071", 403), ("http://localhost", 403),
    ])
    def test_host_and_port_are_checked(self, client, base_url, status):
        assert client.get("/", base_url=base_url).status_code == status

    @pytest.mark.parametrize("base_url, status", [
        ("http://127.0.0.1:5070", 200), ("http://192.168.1.20:5070", 200), ("http://DEVBOX.local:5070", 200),
        ("http://[fd00::1]:5070", 200), ("http://[FD00:0:0:0:0:0:0:1]:5070", 200),
        ("http://192.168.1.21:5070", 403), ("http://attacker.example:5070", 403),
        ("http://192.168.1.20:5071", 403), ("http://192.168.1.20", 403), ("http://devbox.local.:5070", 403),
    ])
    def test_allowed_hosts_are_accepted_besides_loopback(self, root, base_url, status):
        config = validate_board_config(config_dict(root))
        config["allowed_hosts"] = ["192.168.1.20", "devbox.local", "fd00::1"]
        assert create_app(config).test_client().get("/", base_url=base_url).status_code == status

    def test_request_body_is_limited(self, client, root):
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        response = client.post(TASK_URL + "/note", data={**fields, "note": "x" * 70000})
        assert response.status_code == 413
        assert (root / "01-Refinement" / "T001-a-task.md").read_bytes() == TASK.encode()

    def test_unknown_source_or_file(self, client):
        assert client.get("/task/nope/01-Refinement/T001-a-task.md").status_code == 404
        assert client.get("/task/public/01-Refinement/T999-none.md").status_code == 404
        assert client.get("/task/public/Other/T001-a-task.md").status_code == 404

    def test_fingerprint_changes_with_the_files(self, client, root):
        first = client.get("/api/fingerprint").get_json()["fingerprint"]
        assert client.get("/api/fingerprint").get_json()["fingerprint"] == first
        (root / "02-Ready" / "T003-new.md").write_bytes(TASK.replace("T001", "T003").encode())
        assert client.get("/api/fingerprint").get_json()["fingerprint"] != first


PEOPLE = ["Alex", "Robin", "Owens"]


class TestAnswerAsPerson:
    """textedit: anyone may answer any open question; the answer is recorded under their name."""

    def test_person_answers_a_user_question(self):
        result = answer_question(TASK, "Q2", "the second", TODAY, by="Robin", actor="Robin (board)")
        assert result == ANSWERED_Q2.replace("(answered 2026-10-08, user, for user)",
                                             "(answered 2026-10-08, Robin, for user)").replace(
            "- 2026-10-08, user: Q2", "- 2026-10-08, Robin: Q2").replace(
            "- 2026-10-08 user (board): answered Q2.", "- 2026-10-08 Robin (board): answered Q2.")
        assert problems_of_people(result) == []

    def test_person_answers_a_supervisor_question(self):
        result = answer_question(TASK, "Q3", "no", TODAY, by="Alex", actor="Alex (board)")
        assert "- **Q3** (answered 2026-10-08, Alex, for supervisor): Internal? → no\n" in result
        assert "- 2026-10-08, Alex: Q3 → no\n" in result
        assert result.endswith("- 2026-10-08 Alex (board): answered Q3.\n")
        assert "waiting_on: user" in result  # Q2 for the user is still open
        assert problems_of_people(result) == []

    def test_recorded_by_someone_else(self):
        result = answer_question(TASK, "Q2", "x", TODAY, by="Alex", actor="supervisor", via="chat")
        assert result.endswith("- 2026-10-08 supervisor: recorded Alex's answer to Q2 (chat).\n")
        result = answer_question(TASK, "Q2", "x", TODAY, by="Robin", actor="coordinator (Robin)")
        assert result.endswith("- 2026-10-08 coordinator (Robin): recorded Robin's answer to Q2.\n")

    def test_already_answered(self):
        with pytest.raises(EditError, match="Q1 is already answered"):
            answer_question(TASK, "Q1", "x", TODAY, by="Robin", actor="Robin (board)")
        answered = answer_question(TASK, "Q2", "x", TODAY, by="Robin", actor="Robin (board)")
        with pytest.raises(EditError, match="Q2 is already answered"):
            answer_question(answered, "Q2", "y", TODAY, by="Alex", actor="Alex (board)")

    def test_multi_line_question_and_crlf(self):
        text = TASK.replace("- **Q3** (open, for supervisor): Internal?",
                            "- **Q3** (open, for supervisor): Internal,\n  or external?").replace("\n", "\r\n")
        result = answer_question(text, "Q3", "internal", TODAY, by="Owens", actor="Owens (board)")
        expected = text.replace("updated: 2026-10-02", "updated: 2026-10-08").replace(
            "- **Q3** (open, for supervisor): Internal,\r\n  or external?",
            "- **Q3** (answered 2026-10-08, Owens, for supervisor): Internal,\r\n  or external? → internal").replace(
            "- 2026-10-02, user: old decision.\r\n",
            "- 2026-10-02, user: old decision.\r\n- 2026-10-08, Owens: Q3 → internal\r\n").replace(
            "- 2026-10-01 supervisor: created.\r\n",
            "- 2026-10-01 supervisor: created.\r\n- 2026-10-08 Owens (board): answered Q3.\r\n")
        assert result == expected

    def test_note_with_a_name(self):
        result = add_note(TASK, "please do T015 first", TODAY, actor="Alex (board)")
        assert result.endswith("- 2026-10-01 supervisor: created.\n"
                               "- 2026-10-08 Alex (board): please do T015 first\n")


def problems_of_people(text: str) -> list[str]:
    schema = {"types": ["bug"], "roles": ["user", "supervisor"], "people": PEOPLE}
    return check_tasks({"states": STATES, "tasks": [parse_task(text, "01-Refinement", "T001-a.md", "x")],
                        "errors": []}, schema=schema)


class TestPeopleConfig:
    def test_people_default_to_none(self, root):
        config = validate_board_config(config_dict(root))
        assert config["people"] == [] and config["me"] is None

    def test_people(self, root):
        assert validate_board_config(config_dict(root, people=PEOPLE))["people"] == PEOPLE

    @pytest.mark.parametrize("people, message", [
        (["user"], "must not repeat a role: user"),
        (["Robin", "Robin"], "Robin more than once"),
        (["Anna Maria"], "single words"),
        (["Anna:"], "single words"),
        ("Robin", "single words"),
        ([""], "single words"),
    ])
    def test_invalid_people(self, root, people, message):
        with pytest.raises(BoardConfigError, match=message):
            validate_board_config(config_dict(root, people=people))

    def write_config(self, tmp_path, root, local=None):
        folder = tmp_path / "cfg"
        folder.mkdir()
        (folder / "board.json").write_text(json.dumps(config_dict(root, people=PEOPLE)), encoding="utf-8")
        if local is not None:
            (folder / "local.json").write_text(local, encoding="utf-8")
        return str(folder / "board.json")

    def test_local_json_missing_is_fine(self, tmp_path, root):
        assert load_board_config(self.write_config(tmp_path, root))["me"] is None

    def test_local_json_names_me(self, tmp_path, root):
        assert load_board_config(self.write_config(tmp_path, root, '{"me": "Robin"}'))["me"] == "Robin"

    def test_local_json_accepts_the_reload_list(self, tmp_path, root):
        config = load_board_config(self.write_config(tmp_path, root, '{"me": "Robin", "reload": ["a.md", "d/b.md"]}'))
        assert config["me"] == "Robin"

    @pytest.mark.parametrize("local, message", [
        ('{"me": "Bob"}', "me must be one of the people"),
        ('{"me": "Robin", "colour": 1}', "unknown key"),
        ('["Robin"]', "must be an object"),
        ("{not json", "Cannot read"),
        ('{"reload": "x.md"}', "reload must be a list"),
        ('{"reload": [1]}', "reload entries must be non-empty strings"),
        ('{"reload": ["/etc/x.md"]}', "must be repo-relative"),
        ('{"reload": ["a/../../x.md"]}', "must be repo-relative"),
        ('{"reload": ["\\\\x.md"]}', "must be repo-relative"),
        ('{"reload": ["C:x.md"]}', "must be repo-relative"),
        ('{"reload": ["C:/x.md"]}', "must be repo-relative"),
        ('{"allowed_hosts": "192.168.1.20"}', "allowed_hosts must be a list"),
        ('{"allowed_hosts": ["192.168.1.20:5070"]}', "allowed_hosts entries"),
        ('{"allowed_hosts": ["*"]}', "allowed_hosts entries"),
        ('{"allowed_hosts": ["0.0.0.0"]}', "allowed_hosts entries"),
        ('{"allowed_hosts": ["http://devbox"]}', "allowed_hosts entries"),
        ('{"allowed_hosts": [""]}', "allowed_hosts entries"),
        ('{"allowed_hosts": [5070]}', "allowed_hosts entries"),
    ])
    def test_invalid_local_json(self, tmp_path, root, local, message):
        with pytest.raises(BoardConfigError, match=message):
            load_board_config(self.write_config(tmp_path, root, local))

    def test_allowed_hosts_default_to_loopback_only(self, tmp_path, root):
        config = load_board_config(self.write_config(tmp_path, root, '{"me": "Robin"}'))
        assert config["allowed_hosts"] == [] and listen_host(config) == "127.0.0.1"
        assert validate_board_config(config_dict(root))["allowed_hosts"] == []

    def test_allowed_hosts_open_the_board_to_the_network(self, tmp_path, root):
        local = '{"allowed_hosts": ["192.168.1.20", "DevBox.local", "FD00::0001", "devbox.local"]}'
        config = load_board_config(self.write_config(tmp_path, root, local))
        assert config["allowed_hosts"] == ["192.168.1.20", "devbox.local", "fd00::1"]
        assert config["host"] == "127.0.0.1" and listen_host(config) == "0.0.0.0"
        assert listen_host({**config, "host": "::1"}) == "::"

    def test_allowed_hosts_are_ignored_without_local(self, tmp_path, root):
        path = self.write_config(tmp_path, root, '{"allowed_hosts": ["192.168.1.20"]}')
        assert load_board_config(path, with_local=False)["allowed_hosts"] == []

    def test_default_owner(self, root):
        assert validate_board_config(config_dict(root, people=PEOPLE))["default_owner"] is None
        config = validate_board_config(config_dict(root, people=PEOPLE, default_owner="Alex"))
        assert config["default_owner"] == "Alex"
        with pytest.raises(BoardConfigError, match="default_owner must be one of the people"):
            validate_board_config(config_dict(root, people=PEOPLE, default_owner="Bob"))
        with pytest.raises(BoardConfigError, match=r"default_owner must be one of the people \(none configured\)"):
            validate_board_config(config_dict(root, default_owner="Alex"))

    def test_packaged_people(self):
        config = packaged_config()
        assert isinstance(config["people"], list)
        assert config["default_owner"] is None or config["default_owner"] in config["people"]


def people_app(root, monkeypatch, people=PEOPLE, me=None):
    monkeypatch.setattr("taskboard.web.app.date", FixedDate)
    config = validate_board_config(config_dict(root, people=people))
    config["me"] = me
    return LocalClient(create_app(config).test_client())


def answering_as(html: str) -> list[str]:
    """The "Answering as" lines of every form on the page."""
    return re.findall(r'<p class="answering-as tb-muted">(.*?)</p>', html, flags=re.DOTALL)


OPTION_QUESTION = ("Hit definition: (a) score >= 80, with 70 and 90 as sensitivity (recommended, because it is "
                   "the stricter one) (b) top 10 per tier per day (c) score >= 70")


class TestOptionParser:
    def test_three_options_and_the_text_before_them(self):
        intro, options = parse_options(OPTION_QUESTION)
        assert intro == "Hit definition:"
        assert [(o.letter, o.text, o.recommended) for o in options] == [
            ("a", "score >= 80, with 70 and 90 as sensitivity", True),
            ("b", "top 10 per tier per day", False),
            ("c", "score >= 70", False)]

    def test_recommended_marker_with_nested_parentheses_and_in_any_option(self):
        _, options = parse_options("Which? (a) one (b) two (recommended by the planner: the (cheaper) one; "
                                   "reusable) (c) three")
        assert [(o.letter, o.text, o.recommended) for o in options] == [
            ("a", "one", False), ("b", "two", True), ("c", "three", False)]

    def test_options_spanning_lines(self):
        section = ("- **Q2** (open, for user): Which one? (a) the first,\n  which is long (recommended)\n"
                   "  (b) the second\n- **Q3** (open, for user): Other?")
        texts = question_texts(section)
        assert texts == {"Q2": "Which one? (a) the first, which is long (recommended) (b) the second",
                         "Q3": "Other?"}
        intro, options = parse_options(texts["Q2"])
        assert intro == "Which one?"
        assert [(o.letter, o.text, o.recommended) for o in options] == [
            ("a", "the first, which is long", True), ("b", "the second", False)]

    @pytest.mark.parametrize("text", [
        "Which one?", "Only (a) one option", "Letters (b) out (c) of order", "Glued (a)one (b)two",
        "Empty (a) (b) option", "A (a) case but no b"])
    def test_no_options(self, text):
        assert parse_options(text)[1] == []

    def test_a_reference_before_the_options_is_skipped(self):
        intro, options = parse_options("In case (a) of T1: (a) yes (b) no")
        assert intro == "In case (a) of T1:" and [o.letter for o in options] == ["a", "b"]


OPTIONS_TASK = TASK.replace(
    "- **Q2** (open, for user): Which one?",
    "- **Q2** (open, for user): Pick one: (a) approve and start (recommended, because it is quick)\n"
    "  (b) approve, start later (c) drop it")


class TestOptionAnswers:
    @pytest.fixture
    def path(self, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        path.write_bytes(OPTIONS_TASK.encode())
        return path

    def test_three_options_render_three_buttons_and_a_comment_field(self, client, path):
        html = client.get(TASK_URL).get_data(as_text=True)
        form = html[html.index('data-form="answer:Q2"'):html.index('data-form="answer:Q3"')]
        assert len(re.findall(r'<button type="submit" name="option"', form)) == 3
        for letter, text in [("a", "approve and start"), ("b", "approve, start later"), ("c", "drop it")]:
            assert f'name="option" value="{letter}"' in form and text in form
        assert form.count("option-recommended") == 1 and "(recommended" not in form
        assert 'name="comment"' in form and 'name="answer"' not in form
        assert "Pick one:" in form
        # Q3 has no options and keeps the free-text form.
        assert 'name="answer"' in html[html.index('data-form="answer:Q3"'):]

    def test_option_with_a_comment_is_recorded(self, client, path):
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        response = client.post(TASK_URL + "/answer", data={**fields, "question": "Q2", "option": "b",
                                                           "comment": "after the\n holidays"})
        assert response.status_code == 302
        text = path.read_text(encoding="utf-8")
        answer = "b: approve, start later; after the holidays"
        assert f"(answered 2026-10-08, user, for user): Pick one: (a) approve and start (recommended, because it " \
               f"is quick)\n  (b) approve, start later (c) drop it → {answer}\n" in text
        assert f"- 2026-10-08, user: Q2 → {answer}\n" in text
        assert text.endswith("- 2026-10-08 user (board): answered Q2.\n")
        assert without_busy(check_tasks(load_tasks(str(path.parent.parent)))) == []

    def test_option_without_a_comment_and_the_recommended_one(self, client, path):
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        assert client.post(TASK_URL + "/answer", data={**fields, "question": "Q2", "option": "a",
                                                       "comment": "  "}).status_code == 302
        assert "→ a: approve and start\n" in path.read_text(encoding="utf-8")

    def test_free_text_for_a_question_without_options(self, client, path):
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        assert client.post(TASK_URL + "/answer", data={**fields, "question": "Q3", "answer": "no, internal"}
                           ).status_code == 302
        assert "Internal? → no, internal\n" in path.read_text(encoding="utf-8")

    def test_answered_as_the_checkouts_person(self, root, path, monkeypatch):
        client = people_app(root, monkeypatch, me="Robin")
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        assert client.post(TASK_URL + "/answer", data={**fields, "question": "Q2", "option": "c"}
                           ).status_code == 302
        text = path.read_text(encoding="utf-8")
        assert "(answered 2026-10-08, Robin, for user)" in text and "- 2026-10-08, Robin: Q2 → c: drop it\n" in text

    @pytest.mark.parametrize("data", [{"question": "Q2", "option": "d"}, {"question": "Q3", "option": "a"}])
    def test_unknown_option_is_refused_and_the_comment_kept(self, client, path, data):
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        before = path.read_bytes()
        response = client.post(TASK_URL + "/answer", data={**fields, **data, "comment": "my comment"})
        assert response.status_code == 400
        assert path.read_bytes() == before
        assert "my comment" in response.get_data(as_text=True)

    def test_stale_hash_is_refused(self, client, path):
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        path.write_bytes(OPTIONS_TASK.replace("Something.", "Changed.").encode())
        response = client.post(TASK_URL + "/answer", data={**fields, "question": "Q2", "option": "a"})
        assert response.status_code == 409 and "→ a:" not in path.read_text(encoding="utf-8")


class TestBoardAnswerer:
    def test_all_open_questions_with_their_role_user_questions_first(self, root, monkeypatch):
        path = root / "01-Refinement" / "T001-a-task.md"
        path.write_bytes(TASK.replace("- **Q2** (open, for user): Which one?\n- **Q3** (open, for supervisor): "
                                      "Internal?", "- **Q2** (open, for supervisor): Internal?\n"
                                      "- **Q3** (open, for user): Which one?").encode())
        html = people_app(root, monkeypatch).get(TASK_URL).get_data(as_text=True)
        assert html.index("Answer Q3") < html.index("Answer Q2")
        assert '<span class="tb-badge tb-badge-accent">for user</span> Which one?' in html
        assert '<span class="tb-badge">for supervisor</span> Internal?' in html
        assert "Answer Q1" not in html

    def test_answer_is_written_as_the_checkouts_person(self, root, monkeypatch):
        client = people_app(root, monkeypatch, me="Robin")
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        response = client.post(TASK_URL + "/answer",
                               data={**fields, "question": "Q2", "answer": "the second", "by": "Owens"})
        assert response.status_code == 302
        text = (root / "01-Refinement" / "T001-a-task.md").read_text(encoding="utf-8")
        assert "- **Q2** (answered 2026-10-08, Robin, for user): Which one? → the second\n" in text
        assert "- 2026-10-08, Robin: Q2 → the second\n" in text
        assert text.endswith("- 2026-10-08 Robin (board): answered Q2.\n")
        assert "Set-Cookie" not in response.headers
        assert without_busy(check_tasks(load_tasks(str(root)), schema={"types": ["bug"],
                                                                       "roles": ["user", "supervisor"],
                                                                       "people": PEOPLE})) == []

    def test_answer_to_a_supervisor_question(self, root, monkeypatch):
        client = people_app(root, monkeypatch, me="Owens")
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        assert client.post(TASK_URL + "/answer", data={**fields, "question": "Q3", "answer": "no"}
                           ).status_code == 302
        text = (root / "01-Refinement" / "T001-a-task.md").read_text(encoding="utf-8")
        assert "- **Q3** (answered 2026-10-08, Owens, for supervisor): Internal? → no\n" in text
        assert "waiting_on: user" in text

    def test_note_with_a_name(self, root, monkeypatch):
        client = people_app(root, monkeypatch, me="Alex")
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        response = client.post(TASK_URL + "/note", data={**fields, "note": "do T015 first"})
        assert response.status_code == 302
        text = (root / "01-Refinement" / "T001-a-task.md").read_text(encoding="utf-8")
        assert text.endswith("- 2026-10-08 Alex (board): do T015 first\n")

    @pytest.mark.parametrize("kind", ["answer", "note"])
    def test_without_tb_me_the_board_refuses_to_write_and_keeps_the_text(self, root, monkeypatch, kind):
        client = people_app(root, monkeypatch)
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        data = {**fields, "question": "Q2", "answer": "my typed answer"} if kind == "answer" else {
            **fields, "note": "my typed answer"}
        response = client.post(f"{TASK_URL}/{kind}", data=data)
        assert response.status_code == 400
        html = response.get_data(as_text=True)
        assert "python .claude/board/tb.py me &lt;name&gt;" in html or "python .claude/board/tb.py me <name>" in html
        assert "my typed answer" in html
        assert (root / "01-Refinement" / "T001-a-task.md").read_bytes() == TASK.encode()

    def test_a_posted_name_or_cookie_is_ignored(self, root, monkeypatch):
        client = people_app(root, monkeypatch, me="Robin")
        client.client.set_cookie("tb_me", "Owens", domain="127.0.0.1")
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        response = client.post(TASK_URL + "/note", data={**fields, "note": "n", "by": "Owens"})
        assert response.status_code == 302 and "Set-Cookie" not in response.headers
        text = (root / "01-Refinement" / "T001-a-task.md").read_text(encoding="utf-8")
        assert text.endswith("- 2026-10-08 Robin (board): n\n")

    def test_answering_as_is_shown_read_only(self, root, monkeypatch):
        html = people_app(root, monkeypatch).get(TASK_URL).get_data(as_text=True)
        assert 'name="by"' not in html and "You: not set" in html
        assert all("not set" in line for line in answering_as(html)) and len(answering_as(html)) == 3
        client = people_app(root, monkeypatch, me="Robin")
        client.client.set_cookie("tb_me", "Owens", domain="127.0.0.1")
        html = client.get(TASK_URL).get_data(as_text=True)
        assert answering_as(html) == ["Answering as Robin"] * 3 and "You: Robin" in html
        assert 'name="by"' not in html and "You: Robin" in client.get("/").get_data(as_text=True)

    def test_without_people_the_board_writes_user_board_lines(self, client, root):
        """Regression: with no people in board.json there is no name choice, and the board writes exactly the
        lines it wrote before answerers were named (the question line in the new form)."""
        html = client.get(TASK_URL).get_data(as_text=True)
        assert 'name="by"' not in html and "You:" not in html
        fields = form_fields(html)
        response = client.post(TASK_URL + "/answer", data={**fields, "question": "Q2", "answer": "the second",
                                                           "by": "Robin"})
        assert response.status_code == 302 and "Set-Cookie" not in response.headers
        path = root / "01-Refinement" / "T001-a-task.md"
        assert path.read_text(encoding="utf-8") == ANSWERED_Q2
        fields = form_fields(client.get(TASK_URL).get_data(as_text=True))
        assert client.post(TASK_URL + "/note", data={**fields, "note": "thanks"}).status_code == 302
        assert path.read_text(encoding="utf-8").endswith(
            "- 2026-10-08 user (board): answered Q2.\n- 2026-10-08 user (board): thanks\n")


OWNERS = ["Alex", "Robin"]


def owner_app(root, monkeypatch, me=None):
    monkeypatch.setattr("taskboard.web.app.date", FixedDate)
    config = validate_board_config(config_dict(root, people=OWNERS, default_owner="Alex"))
    config["me"] = me
    return LocalClient(create_app(config).test_client())


def cards(html: str) -> dict[str, str]:
    """The HTML of every card on the board by task id."""
    out = {}
    for chunk in html.split('<a class="card')[1:]:
        out[re.search(r'<span class="id">([^<]+)</span>', chunk).group(1)] = chunk.split("</a>")[0]
    return out


class TestOwnerOnTheBoard:
    @pytest.fixture
    def owned(self, root):
        """T001: null owner, unaddressed user question; T003: Robin's, unaddressed user question; T004: null
        owner, a user question addressed to Robin; T005: Robin's, priority low, no question."""
        (root / "01-Refinement" / "T003-hers.md").write_bytes(
            TASK.replace("T001", "T003").replace("owner: null", "owner: Robin").encode())
        (root / "01-Refinement" / "T004-addressed.md").write_bytes(
            TASK.replace("T001", "T004").replace("Which one?", "@Robin: Which one?").encode())
        (root / "02-Ready" / "T005-quiet.md").write_bytes(
            TASK.replace("T001", "T005").replace("owner: null", "owner: Robin").replace(
                "priority: high", "priority: low").replace("waiting_on: user", "waiting_on: null").replace(
                "- **Q2** (open, for user): Which one?\n", "").encode())
        return root

    def test_card_label_and_owner_filter(self, owned, monkeypatch):
        client = owner_app(owned, monkeypatch)
        html = client.get("/").get_data(as_text=True)
        assert '<select name="owner">' in html
        by_id = cards(html)
        assert "<span>owner Robin</span>" in by_id["T003"] and "<span>owner" not in by_id["T001"]
        assert set(cards(client.get("/?owner=Alex").get_data(as_text=True))) == {"T001", "T002", "T004"}
        assert set(cards(client.get("/?owner=Robin").get_data(as_text=True))) == {"T003", "T005"}
        assert set(cards(client.get("/?owner=Robin&priority=high").get_data(as_text=True))) == {"T003"}
        assert set(cards(client.get("/?owner=Bob").get_data(as_text=True))) == {"T001", "T002", "T003", "T004",
                                                                                "T005"}
        assert '<option value="Robin" selected>' in client.get("/?owner=Robin").get_data(as_text=True)

    def test_the_source_filter_shows_only_with_several_sources(self, client, root, monkeypatch):
        html = client.get("/").get_data(as_text=True)
        assert '<select name="source">' in html and '<option value="private" >private</option>' in html
        single = owner_app(root, monkeypatch)
        assert 'name="source"' not in single.get("/").get_data(as_text=True)
        # The address still works there: one source is all of them.
        assert set(cards(single.get("/?source=public").get_data(as_text=True))) == {"T001", "T002"}

    def test_type_filter(self, root, monkeypatch):
        (root / "02-Ready" / "T003-feature.md").write_bytes(
            TASK.replace("T001", "T003").replace("type: bug", "type: feature").replace(
                "waiting_on: user", "waiting_on: null").replace("- **Q2** (open, for user): Which one?\n", "").encode())
        client = owner_app(root, monkeypatch)
        html = client.get("/").get_data(as_text=True)
        select = html[html.index('<select name="type">'):]
        select = select[:select.index("</select>")]
        assert re.findall(r'<option value="([^"]*)"', select) == ["", "bug", "feature", "refactor", "docs",
                                                                  "research", "ops"]
        assert set(cards(html)) == {"T001", "T002", "T003"}
        html = client.get("/?type=feature").get_data(as_text=True)
        assert set(cards(html)) == {"T003"} and '<option value="feature" selected>' in html
        assert set(cards(client.get("/?type=bug&priority=high").get_data(as_text=True))) == {"T001", "T002"}
        assert set(cards(client.get("/?type=docs").get_data(as_text=True))) == set()
        # A type the board does not have is no filter.
        html = client.get("/?type=chore").get_data(as_text=True)
        assert set(cards(html)) == {"T001", "T002", "T003"} and " selected>" not in html.split('name="type"')[1].split("</select>")[0]

    def test_the_type_filter_lists_the_boards_own_types(self, root):
        config = validate_board_config(config_dict(root, types=["bug", "chore"]))
        html = LocalClient(create_app(config).test_client()).get("/").get_data(as_text=True)
        select = html[html.index('<select name="type">'):]
        assert re.findall(r'<option value="([^"]*)"', select[:select.index("</select>")]) == ["", "bug", "chore"]

    def test_no_owner_filter_without_people(self, client):
        assert 'name="owner"' not in client.get("/").get_data(as_text=True)

    def test_task_page_owner_line(self, owned, monkeypatch):
        client = owner_app(owned, monkeypatch)
        html = client.get("/task/public/01-Refinement/T003-hers.md").get_data(as_text=True)
        assert "01-Refinement / T003-hers.md · owner Robin</p>" in html
        html = client.get(TASK_URL).get_data(as_text=True)
        assert "01-Refinement / T001-a-task.md · owner Alex (default)</p>" in html

    def test_search_finds_the_owner(self, owned, monkeypatch):
        client = owner_app(owned, monkeypatch)
        assert "T003" in found(client, "robin") and "T001" not in found(client, "robin")

    def test_waiting_on_me_follows_the_checkouts_person(self, owned, monkeypatch):
        client = owner_app(owned, monkeypatch, me="Alex")
        html = client.get("/?waiting=me").get_data(as_text=True)
        assert set(cards(html)) == {"T001", "T002"}
        all_cards = cards(client.get("/").get_data(as_text=True))
        assert "waiting on you" in all_cards["T001"] and "waiting on you" not in all_cards["T003"]
        assert "<span>waiting on user</span>" in all_cards["T003"]
        client = owner_app(owned, monkeypatch, me="Robin")
        client.client.set_cookie("tb_me", "Alex", domain="127.0.0.1")
        assert set(cards(client.get("/?waiting=me").get_data(as_text=True))) == {"T003", "T004"}

    def test_waiting_on_everyone_is_every_open_user_question(self, owned, monkeypatch):
        for me in ("Alex", "Robin", None):
            html = owner_app(owned, monkeypatch, me=me).get("/?waiting=everyone").get_data(as_text=True)
            assert set(cards(html)) == {"T001", "T002", "T003", "T004"}

    def test_waiting_on_me_without_tb_me_is_any_user_question(self, owned, monkeypatch):
        html = owner_app(owned, monkeypatch).get("/?waiting=me").get_data(as_text=True)
        assert set(cards(html)) == {"T001", "T002", "T003", "T004"}

    def test_waiting_dropdown_and_its_selection(self, owned, monkeypatch):
        client = owner_app(owned, monkeypatch, me="Alex")
        html = client.get("/").get_data(as_text=True)
        assert '<select name="waiting">' in html and 'type="checkbox"' not in html
        assert set(cards(html)) == {"T001", "T002", "T003", "T004", "T005"}
        assert '<option value="everyone" selected>' in client.get("/?waiting=everyone").get_data(as_text=True)
        assert '<option value="me" selected>' in client.get("/?waiting=me").get_data(as_text=True)
        assert '<option value="me" selected>' in client.get("/?waiting=user").get_data(as_text=True)


def live_data(html: str) -> dict[str, str]:
    """The data-* attributes of the task page's #task-live wrapper."""
    tag = re.search(r'<div id="task-live"([^>]*)>', html).group(1)
    return dict(re.findall(r'data-([a-z-]+)="([^"]*)"', tag))


class TestTaskPageRefresh:
    """What the task page's in-place refresh relies on: the lookup by task id and the wrapper's data."""

    def test_task_page_carries_its_urls_and_version(self, client):
        html = client.get(TASK_URL).get_data(as_text=True)
        data = live_data(html)
        assert data == {"task-url": TASK_URL, "locate-url": "/task/public/T001", "state": "01-Refinement",
                        "hash": form_fields(html)["hash"]}
        assert html.index('id="task-head"') < html.index('id="task-live"') < html.index('class="input')
        assert 'data-form="answer:Q2"' in html and 'data-form="note"' in html

    def test_messages_stay_outside_the_refreshed_part(self, client):
        html = client.get(TASK_URL + "?saved=note").get_data(as_text=True)
        assert html.index("Note saved.") < html.index('id="task-live"')

    def test_lookup_redirects_to_the_task_page(self, client):
        response = client.get("/task/public/T001")
        assert response.status_code == 302 and response.headers["Location"] == TASK_URL
        response = client.get("/task/private/P002")
        assert response.headers["Location"] == "/task/private/00-Conception/P002-broken.md"

    def test_lookup_follows_a_moved_or_renamed_task(self, client, root):
        os.replace(root / "01-Refinement" / "T001-a-task.md", root / "02-Ready" / "T001-renamed.md")
        response = client.get("/task/public/T001")
        assert response.headers["Location"] == "/task/public/02-Ready/T001-renamed.md"
        assert client.get(TASK_URL).status_code == 404
        assert live_data(client.get(response.headers["Location"]).get_data(as_text=True))["state"] == "02-Ready"

    def test_lookup_of_a_missing_or_doubled_task(self, client, root):
        assert client.get("/task/public/T999").status_code == 404
        assert client.get("/task/nope/T001").status_code == 404
        (root / "07-Done" / "T001-copy.md").write_bytes(TASK.encode())
        response = client.get("/task/public/T001")
        assert response.status_code == 409 and "07-Done/T001-copy.md" in response.get_data(as_text=True)

    def test_lookup_ignores_files_that_only_start_alike(self, client, root):
        (root / "02-Ready" / "T0010-other.md").write_bytes(TASK.replace("T001", "T0010").encode())
        (root / "02-Ready" / "T001-notes.txt").write_text("x", encoding="utf-8")
        assert client.get("/task/public/T001").headers["Location"] == TASK_URL

    def test_answer_after_a_swap_uses_the_new_version(self, client, root):
        """The page swaps in the fetched content's hash: a post with it is accepted, one with the old refused."""
        old = form_fields(client.get(TASK_URL).get_data(as_text=True))
        path = root / "01-Refinement" / "T001-a-task.md"
        path.write_bytes(TASK.replace("Something.", "Changed meanwhile.").encode())
        swapped = client.get(client.get("/task/public/T001").headers["Location"]).get_data(as_text=True)
        new = form_fields(swapped)
        assert new["hash"] != old["hash"] and live_data(swapped)["hash"] == new["hash"]
        refused = client.post(TASK_URL + "/answer", data={**old, "question": "Q2", "answer": "kept text"})
        assert refused.status_code == 409 and "kept text" in refused.get_data(as_text=True)
        accepted = client.post(TASK_URL + "/answer", data={**new, "question": "Q2", "answer": "the second"})
        assert accepted.status_code == 302
        assert "the second" in path.read_text(encoding="utf-8")
        assert "Changed meanwhile." in path.read_text(encoding="utf-8")


def found(client, query: str, **params) -> list[str]:
    """The ids of the cards the board shows for a search (`?q=`), in the order of the page."""
    html = client.get("/", query_string={"q": query, **params}).get_data(as_text=True)
    return list(cards(html))


def counts(html: str) -> dict[str, str]:
    """The count in every column's header, by state."""
    return dict(re.findall(r'<section class="column" data-state="([^"]+)">\s*<h2>[^<]+<span class="count">([^<]*)</span>',
                           html))


def links(html: str) -> dict[str, tuple[str, str]]:
    """(address, text) of the link below a column's cards ("Show all ..."), by state, where there is one."""
    import html as html_lib
    out = {}
    for chunk in html.split('<section class="column" data-state="')[1:]:
        m = re.search(r'<a class="more" href="([^"]*)">([^<]*)</a>', chunk)
        if m:
            out[chunk.split('"', 1)[0]] = (html_lib.unescape(m.group(1)), m.group(2))
    return out


def many_tasks(root, state: str, numbers, replace: dict | None = None) -> None:
    """Task files T<number> in state, from TASK with waiting_on null and no open question; replace: one
    (old, new) text by number, e.g. {7: ("priority: high", "priority: low")}."""
    replace = replace or {}
    for number in numbers:
        text = TASK.replace("T001", f"T{number:03d}").replace("waiting_on: user ", "waiting_on: null ").replace(
            "(open, for user): Which one?", "(answered 2026-10-02, user): Which one? → this").replace(
            "(open, for supervisor): Internal?", "(answered 2026-10-02, supervisor): Internal? → no")
        for old, new in [replace[number]] if number in replace else []:
            assert old in text
            text = text.replace(old, new)
        (root / state / f"T{number:03d}-task-{number}.md").write_bytes(text.encode())


class TestSearchOnTheServer:
    @pytest.fixture
    def sample(self, root):
        many_tasks(root, "00-Conception", range(10, 16))
        texts = {10: "The yf_trailing_pe field of data_access/sqlite.py", 11: "Export the Weekly report as CSV",
                 12: "export only", 13: "Weekly", 14: "ÄÖÜ straße Müller", 15: "a b c"}
        for number, body in texts.items():
            path = root / "00-Conception" / f"T{number:03d}-task-{number}.md"
            path.write_bytes(path.read_bytes().replace(b"Something.", body.encode()))
        return LocalClient(create_app(validate_board_config(config_dict(root))).test_client())

    def test_every_word_must_occur(self, sample):
        assert found(sample, "export") == ["T011", "T012"]
        assert found(sample, "export weekly") == ["T011"]
        assert found(sample, "  weekly   EXPORT ") == ["T011"]
        assert found(sample, "export nowhere") == []

    def test_a_word_matches_inside_a_word(self, sample):
        assert found(sample, "trailing_pe") == ["T010"] and found(sample, "access/sql") == ["T010"]
        assert found(sample, "ekl") == ["T011", "T013"]

    def test_case_and_umlauts(self, sample):
        assert found(sample, "äöü") == ["T014"] and found(sample, "MÜLLER") == ["T014"]

    def test_it_is_the_rule_of_search_text(self, sample, root):
        """The board shows exactly the tasks whose search_text() holds every word (the rule the cards' own
        text had while the browser searched)."""
        tasks = load_tasks(str(root))["tasks"]
        for query in ("export", "weekly csv", "t01", "task", "a b", "2026-10-01", "created.", "bug high", "zzz",
                      "problem", "T012", "task-13.md"):
            words = query.lower().split()
            expected = sorted(t["header"]["id"] for t in tasks if all(w in search_text(t) for w in words))
            assert sorted(found(sample, query)) == expected, query

    def test_the_search_works_with_the_filters(self, sample, root):
        many_tasks(root, "00-Conception", [16], {16: ("priority: high", "priority: low")})
        path = root / "00-Conception" / "T016-task-16.md"
        path.write_bytes(path.read_bytes().replace(b"Something.", b"export too"))
        assert found(sample, "export") == ["T011", "T012", "T016"]
        assert found(sample, "export", priority="low") == ["T016"]

    def test_the_count_compares_with_the_column(self, sample):
        html = sample.get("/", query_string={"q": "export"}).get_data(as_text=True)
        assert counts(html)["00-Conception"] == "2 of 6" and counts(html)["01-Refinement"] == "0 of 1"
        assert counts(sample.get("/").get_data(as_text=True))["00-Conception"] == "6"

    def test_a_changed_file_is_found_by_its_new_text(self, sample, root):
        assert found(sample, "weekly") == ["T011", "T013"]
        path = root / "00-Conception" / "T013-task-13.md"
        path.write_bytes(path.read_bytes().replace(b"Weekly", b"Monthly report"))
        assert found(sample, "weekly") == ["T011"] and found(sample, "monthly") == ["T013"]

    def test_a_settled_file_is_found_by_its_new_text_too(self, sample, root):
        """Old modification times before and after: the cached entry of the first search is not used."""
        path = root / "00-Conception" / "T013-task-13.md"
        os.utime(path, (1_700_000_000, 1_700_000_000))
        assert found(sample, "weekly") == ["T011", "T013"]
        assert found(sample, "weekly") == ["T011", "T013"]
        path.write_bytes(path.read_bytes().replace(b"Weekly", b"Yearly"))
        os.utime(path, (1_700_000_060, 1_700_000_060))
        assert found(sample, "weekly") == ["T011"] and found(sample, "yearly") == ["T013"]

    def test_the_search_text_reaches_the_page_only_escaped(self, sample):
        """The page's address is in the wake form (where the button leads back to), percent-encoded."""
        html = sample.get("/", query_string={"q": '"><script>alert(1)</script>'}).get_data(as_text=True)
        assert "<script>alert" not in html and '"><script' not in html

    def test_a_very_long_search_is_cut(self, sample):
        """After 200 characters the rest is ignored (the field takes no more either)."""
        assert found(sample, "export" + " x" * 5000) == ["T011", "T012"]
        assert found(sample, "export" + " " * 200 + "nowhere") == ["T011", "T012"]
        html = sample.get("/").get_data(as_text=True)
        assert 'maxlength="200"' in re.search(r'<input type="search"[^>]*>', html).group(0)


class TestColumnLimit:
    def app(self, root, **config):
        return LocalClient(create_app(validate_board_config(config_dict(root, **config))).test_client())

    def test_the_default_is_50_and_0_means_no_limit(self, root):
        assert validate_board_config(config_dict(root))["column_limit"] == 50
        assert validate_board_config(config_dict(root, column_limit=0))["column_limit"] == 0
        for bad in (-1, 2.5, "50", True, None):
            with pytest.raises(BoardConfigError, match="column_limit"):
                validate_board_config(config_dict(root, column_limit=bad))

    def test_a_short_column_is_shown_as_before(self, root):
        many_tasks(root, "00-Conception", range(10, 15))
        html = self.app(root, column_limit=5).get("/").get_data(as_text=True)
        assert counts(html)["00-Conception"] == "5" and "00-Conception" not in links(html)

    def test_a_long_column_shows_its_first_cards_and_a_link_to_all(self, root):
        many_tasks(root, "00-Conception", range(10, 22), {
            20: ("priority: high", "priority: low"), 21: ("priority: high", "priority: medium")})
        client = self.app(root, column_limit=5)
        html = client.get("/").get_data(as_text=True)
        assert [i for i in cards(html) if i >= "T010"] == ["T010", "T011", "T012", "T013", "T014"]
        assert counts(html)["00-Conception"] == "5 of 12"
        address, text = links(html)["00-Conception"]
        assert text == "Show all 12" and address == "/?all=00-Conception"
        html = client.get(address).get_data(as_text=True)
        # In full, in the column's order: by priority, then by id.
        assert [i for i in cards(html) if i >= "T010"] == [f"T{n:03d}" for n in (*range(10, 20), 21, 20)]
        assert counts(html)["00-Conception"] == "12"
        assert links(html)["00-Conception"] == ("/", "Show 5 only")

    def test_the_link_keeps_the_filters_and_the_other_columns(self, root):
        many_tasks(root, "00-Conception", range(10, 20))
        many_tasks(root, "02-Ready", range(30, 40))
        client = self.app(root, column_limit=3)
        html = client.get("/?priority=high&type=bug&all=02-Ready&all=nonsense").get_data(as_text=True)
        assert counts(html)["00-Conception"] == "3 of 10" and counts(html)["02-Ready"] == "10"
        assert links(html)["00-Conception"][0] == "/?type=bug&priority=high&all=00-Conception&all=02-Ready"
        assert links(html)["02-Ready"] == ("/?type=bug&priority=high", "Show 3 only")

    def test_a_task_that_waits_on_you_is_never_left_out(self, root):
        many_tasks(root, "00-Conception", range(10, 20), {19: ("priority: high", "priority: low")})
        path = root / "00-Conception" / "T019-task-19.md"
        path.write_bytes(path.read_bytes().replace(b"waiting_on: null ", b"waiting_on: user ").replace(
            "(answered 2026-10-02, user): Which one? → this".encode(), b"(open, for user): Which one?"))
        html = self.app(root, column_limit=3).get("/").get_data(as_text=True)
        assert [i for i in cards(html) if i >= "T010"] == ["T010", "T011", "T019"]
        assert "waiting on you" in cards(html)["T019"]

    def test_a_broken_file_is_never_left_out(self, root):
        many_tasks(root, "00-Conception", range(10, 20))
        (root / "00-Conception" / "T099-broken.md").write_text("no header\n", encoding="utf-8")
        html = self.app(root, column_limit=3).get("/").get_data(as_text=True)
        assert list(cards(html))[:3] == ["T010", "T011", "T099-broken.md"]

    def test_more_waiting_tasks_than_the_limit_are_all_shown(self, root):
        many_tasks(root, "00-Conception", range(10, 16))
        for number in (11, 12, 13, 14):
            path = root / "00-Conception" / f"T{number:03d}-task-{number}.md"
            path.write_bytes(path.read_bytes().replace(b"waiting_on: null ", b"waiting_on: user ").replace(
                "(answered 2026-10-02, user): Which one? → this".encode(), b"(open, for user): Which one?"))
        html = self.app(root, column_limit=2).get("/").get_data(as_text=True)
        assert [i for i in cards(html) if i >= "T010"] == ["T011", "T012", "T013", "T014"]
        assert counts(html)["00-Conception"] == "4 of 6" and links(html)["00-Conception"][1] == "Show all 6"

    def test_a_final_state_shows_its_newest_tasks_first(self, root):
        many_tasks(root, "07-Done", range(10, 16), {
            10: ("updated: 2026-10-02", "updated: 2026-11-30"), 12: ("updated: 2026-10-02", "updated: 2026-12-01"),
            13: ("updated: 2026-10-02", "updated: not a date"),
            15: ("priority: high", "priority: low")})
        client = self.app(root, column_limit=3)
        html = client.get("/").get_data(as_text=True)
        assert [i for i in cards(html) if i >= "T010"] == ["T012", "T010", "T015"]
        html = client.get("/?all=07-Done").get_data(as_text=True)
        assert [i for i in cards(html) if i >= "T010"] == ["T012", "T010", "T015", "T014", "T011", "T013"]

    def test_ids_are_ordered_by_their_number(self, root):
        """T999 before T1000 (as text it is the other way round), in a final state the higher number first."""
        for state in ("00-Conception", "07-Done"):
            for number in (998, 1000, 999, 1001):
                text = TASK.replace("T001", f"T{number}").replace("waiting_on: user ", "waiting_on: null ").replace(
                    "(open, for user): Which one?", "(answered 2026-10-02, user): Which one? → this").replace(
                    "(open, for supervisor): Internal?", "(answered 2026-10-02, supervisor): Internal? → no")
                n = number if state == "00-Conception" else number + 1000
                (root / state / f"T{n}-task.md").write_bytes(text.replace(f"T{number}", f"T{n}").encode())
        html = self.app(root).get("/").get_data(as_text=True)
        assert [i for i in cards(html) if len(i) == 4 and i > "T900" or len(i) == 5] == [
            "T998", "T999", "T1000", "T1001", "T2001", "T2000", "T1999", "T1998"]

    def test_no_limit(self, root):
        many_tasks(root, "00-Conception", range(10, 80))
        html = self.app(root, column_limit=0).get("/").get_data(as_text=True)
        assert counts(html)["00-Conception"] == "70" and not links(html)

    def test_the_limit_applies_to_what_a_search_finds(self, root):
        many_tasks(root, "00-Conception", range(10, 20))
        many_tasks(root, "00-Conception", range(20, 24), {n: ("Something.", "Elsewhere.") for n in range(20, 24)})
        client = self.app(root, column_limit=4)
        html = client.get("/?q=something").get_data(as_text=True)
        assert [i for i in cards(html) if i >= "T010"] == ["T010", "T011", "T012", "T013"]
        assert counts(html)["00-Conception"] == "4 of 14"
        assert links(html)["00-Conception"] == ("/?all=00-Conception", "Show all 10 found")
        html = client.get("/?q=elsewhere").get_data(as_text=True)
        assert counts(html)["00-Conception"] == "4 of 14" and "00-Conception" not in links(html)

    def test_a_task_beyond_the_limit_is_still_found_and_opened(self, root):
        many_tasks(root, "00-Conception", range(10, 30))
        client = self.app(root, column_limit=3)
        assert "T029" not in cards(client.get("/").get_data(as_text=True))
        assert found(client, "t029") == ["T029"]
        assert client.get("/api/locate?q=29").get_json()["id"] == "T029"
        assert client.get("/task/public/00-Conception/T029-task-29.md").status_code == 200


class TestSearchText:
    def task(self, text: str, file: str = "T001-a-task.md") -> dict:
        return parse_task(text, "01-Refinement", file, "x")

    def test_id_file_title_and_every_section(self):
        text = search_text(self.task(TASK))
        for word in ("t001", "t001-a-task.md", "a", "task", "something.", "internal?", "old", "decision.",
                     "created.", "problem", "log"):
            assert word in text.split(), word

    def test_lowercased_and_each_word_once(self):
        text = search_text(self.task(TASK.replace("Something.", "Keyword KEYWORD keyword other")))
        words = text.split()
        assert "keyword" in words and words.count("keyword") == 1
        assert text == text.lower()
        assert len(words) == len(set(words))

    def test_substring_of_the_full_text_is_a_substring_of_the_search_text(self):
        task = self.task(TASK.replace("Something.", "The yf_trailing_pe field\n  and data_access/sqlite.py"))
        text = search_text(task)
        for query in ("trailing_pe", "access/sql", "yf_", ".py", "field"):
            assert query in text

    def test_unreadable_file_still_matches_its_file_name(self):
        assert search_text(parse_task(None, "00-Conception", "P002-broken.md", "x")) == "p002-broken.md"


_COLOUR_LITERAL = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|\b(?:rgba?|hsla?)\(|style=|"
                             r"(?<![\w-])(?:white|black|red|green|blue)(?![\w-])")


class TestSharedStyles:
    def test_pages_load_the_base_stylesheet_before_the_board_rules(self, client):
        for url in ("/", TASK_URL):
            html = client.get(url).get_data(as_text=True)
            base = html.find('href="/static/base.css"')
            board = html.find('href="/static/board.css"')
            assert 0 < base < board, url

    def test_static_files_are_served(self, client):
        response = client.get("/static/board.css")
        assert response.status_code == 200 and response.mimetype == "text/css"

    def test_static_files_also_need_a_loopback_host(self, client):
        assert client.get("/static/board.css", base_url="http://attacker.example:5070").status_code == 403

    @pytest.mark.parametrize("name", ["static/board.css", "templates/base.html", "templates/board.html",
                                      "templates/task.html"])
    def test_no_colours_or_inline_styles_in_board_files(self, name):
        with open(os.path.join(BOARD_WEB_DIR, name), encoding="utf-8") as f:
            text = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.DOTALL)
        assert _COLOUR_LITERAL.findall(text) == []

    def test_board_css_declares_no_tokens_of_its_own(self):
        with open(os.path.join(BOARD_WEB_DIR, "static", "board.css"), encoding="utf-8") as f:
            css = f.read()
        assert ":root" not in css and "prefers-color-scheme" not in css


class TestRender:
    def test_subset(self):
        html = str(render_markdown("## Head\nText **bold** and `<code>`.\n\n- item one\n  continued\n- two\n"))
        assert "<h2>Head</h2>" in html
        assert "<p>Text <strong>bold</strong> and <code>&lt;code&gt;</code>.</p>" in html
        assert "<ul><li>item one continued</li><li>two</li></ul>" in html

    def test_html_is_escaped(self):
        assert "<img" not in str(render_markdown("<img src=x onerror=alert(1)>"))

    def test_fenced_block(self):
        assert "<pre><code>a &lt; b\n**x**</code></pre>" in str(render_markdown("```\na < b\n**x**\n```"))


class TestServe:
    def test_bad_config_returns_two(self, tmp_path):
        path = tmp_path / "board.json"
        path.write_text(json.dumps({"sources": [], "host": "127.0.0.1"}), encoding="utf-8")
        assert cli.main(["--config", str(path), "serve"]) == 2

    def test_valid_config_runs_the_app(self, root, tmp_path, monkeypatch):
        path = tmp_path / "board.json"
        path.write_text(json.dumps(config_dict(root, port=5999)), encoding="utf-8")
        calls = []
        monkeypatch.setattr(cli, "run_board", lambda app, host, port, *a: calls.append({"host": host, "port": port}))
        assert cli.main(["--config", str(path), "serve", "--no-update"]) == 0
        assert calls[0]["host"] == "127.0.0.1" and calls[0]["port"] == 5999

    def test_allowed_hosts_make_the_board_listen_on_the_network(self, root, tmp_path, monkeypatch, capsys):
        path = tmp_path / "board.json"
        path.write_text(json.dumps(config_dict(root, port=5999)), encoding="utf-8")
        (tmp_path / "local.json").write_text('{"allowed_hosts": ["192.168.1.20", "fd00::1"]}', encoding="utf-8")
        calls, checked = [], []
        monkeypatch.setattr(cli, "run_board", lambda app, host, port, *a: calls.append((host, port)))
        monkeypatch.setattr(cli, "port_problem", lambda host, port: checked.append((host, port)))
        assert cli.main(["--config", str(path), "serve", "--no-update"]) == 0
        assert calls == [("0.0.0.0", 5999)] and checked == [("0.0.0.0", 5999)]
        out = capsys.readouterr().out
        assert "Task board on http://127.0.0.1:5999/" in out
        assert "on the network (no authentication) as http://192.168.1.20:5999/, http://[fd00::1]:5999/" in out

    def test_bind_failure_returns_one(self, root, tmp_path, monkeypatch, capsys):
        with socket.socket() as held:  # a port this test reserves itself, never the default 5070
            held.bind(("127.0.0.1", 0))
            port = held.getsockname()[1]
            path = tmp_path / "board.json"
            path.write_text(json.dumps(config_dict(root, port=port)), encoding="utf-8")

            def fail(*args):
                raise OSError("address in use")
            monkeypatch.setattr(cli, "run_board", fail)
            monkeypatch.setattr(cli, "port_problem", lambda host, port: None)  # reach the run_board failure path
            assert cli.main(["--config", str(path), "serve", "--no-update"]) == 1
        err = capsys.readouterr().err
        assert f"Cannot start the server on 127.0.0.1:{port}: address in use" in err
        assert "is not free" not in err
        assert_port_advice(err, port)

    def test_occupied_port_returns_one_before_running(self, root, tmp_path, monkeypatch, capsys):
        with socket.socket() as held:
            held.bind(("127.0.0.1", 0))
            port = held.getsockname()[1]
            path = tmp_path / "board.json"
            path.write_text(json.dumps(config_dict(root, port=port)), encoding="utf-8")
            monkeypatch.setattr(cli, "run_board", lambda *a: pytest.fail("run_board must not be reached"))
            assert cli.main(["--config", str(path), "serve", "--no-update"]) == 1
        err = capsys.readouterr().err
        assert f"127.0.0.1:{port} is not free" in err
        assert_port_advice(err, port)


def assert_port_advice(err, port):
    """Another port is offered; the program that holds this one is only named (its listener), never stopped."""
    assert "--port N" in err and "An agent never stops what holds the port; the user does" in err
    assert "Stop " not in err and "stop it" not in err
    listener = f"findstr LISTENING | findstr :{port}" if os.name == "nt" else f"lsof -iTCP:{port} -sTCP:LISTEN"
    assert listener in err

PLAN = """# A plan

Task: [T001](../Tasks/01-Refinement/T001-a-task.md), next [other plan](2610-02-Other.md#part),
[outside](../secret.md) and [web](https://example.com).

| Col | Value |
| --- | --- |
| a | <b>x</b> |
"""


@pytest.fixture
def plan_client(root, tmp_path, monkeypatch):
    """A board whose repo is tmp_path, with the tasks in Tasks/ and two plans in Plans/; T001 names the first."""
    plans = tmp_path / "Plans"
    plans.mkdir()
    (plans / "2610-01-A-Plan.md").write_text(PLAN, encoding="utf-8")
    (plans / "2610-02-Other.md").write_text("# Other\n", encoding="utf-8")
    (tmp_path / "secret.md").write_text("secret\n", encoding="utf-8")
    (root / "01-Refinement" / "T001-a-task.md").write_bytes(TASK.replace(
        "plan: null", "plan: Plans/2610-01-A-Plan.md").replace(
        "Something.", "See `Plans/2610-01-A-Plan.md` and Plans/2610-02-Other.md, not Plans/missing.md.").replace(
        "Which one?", "Approve Plans/2610-02-Other.md <b>?").encode())
    config = validate_board_config({"repo_root": str(tmp_path), "plans_dir": "Plans", "main_branch": "master",
                                    "sources": [{"name": "public", "root": "Tasks", "editable": True}]})
    return LocalClient(create_app(config).test_client())


class TestPlanView:
    def test_task_header_and_body_link_the_plans(self, plan_client):
        html = plan_client.get(TASK_URL).get_data(as_text=True)
        assert '<td><a href="/plan/2610-01-A-Plan.md">Plans/2610-01-A-Plan.md</a></td>' in html
        assert '<code><a href="/plan/2610-01-A-Plan.md">Plans/2610-01-A-Plan.md</a></code>' in html
        assert '<a href="/plan/2610-02-Other.md">Plans/2610-02-Other.md</a>' in html
        assert "not Plans/missing.md." in html
        assert 'Approve <a href="/plan/2610-02-Other.md">Plans/2610-02-Other.md</a> &lt;b&gt;?' in html

    def test_plan_is_rendered_read_only(self, plan_client):
        response = plan_client.get("/plan/2610-01-A-Plan.md")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "<h1>A plan</h1>" in html and "<table>" in html and "&lt;b&gt;x&lt;/b&gt;" in html
        assert "<form" not in html.split("</header>", 1)[1] and 'data-mode="plan"' in html

    def test_links_in_a_plan_lead_to_tasks_and_plans(self, plan_client):
        html = plan_client.get("/plan/2610-01-A-Plan.md").get_data(as_text=True)
        assert '<a href="/task/public/T001">T001</a>' in html
        assert '<a href="/plan/2610-02-Other.md">other plan</a>' in html
        assert '<a href="https://example.com">web</a>' in html
        assert "<a>outside</a>" in html

    @pytest.mark.parametrize("name", ["missing.md", "..%2Fsecret.md", ".hidden.md", "2610-01-A-Plan.txt"])
    def test_only_existing_plan_files(self, plan_client, name):
        assert plan_client.get(f"/plan/{name}").status_code == 404

    def test_plan_view_needs_a_loopback_host(self, plan_client):
        assert plan_client.get("/plan/2610-01-A-Plan.md",
                               base_url="http://attacker.example:5070").status_code == 403


@pytest.fixture
def folded_client(root, tmp_path):
    """A board whose repo is tmp_path; T001 is folded: its answered question (the only place that names a
    quagga) and its Log line are in Tasks/History/T001.md."""
    text, history, _ = fold(TASK.replace("Old?", "Old quagga?"), None, "T001", "Tasks/History/T001.md",
                            "2026-10-07", "supervisor", keep_log=1)
    (root / "01-Refinement" / "T001-a-task.md").write_bytes(text.encode())
    (root / "History").mkdir()
    (root / "History" / "T001.md").write_bytes(history.encode())
    config = validate_board_config({"repo_root": str(tmp_path), "main_branch": "master",
                                    "sources": [{"name": "public", "root": "Tasks", "editable": True}]})
    return LocalClient(create_app(config).test_client())


class TestHistoryView:
    """A folded task (tb fold) links its history; the history is a read-only page and part of the search."""

    def test_the_task_page_links_the_history(self, folded_client):
        html = folded_client.get(TASK_URL).get_data(as_text=True)
        link = '<a href="/history/public/T001">Tasks/History/T001.md</a>'
        assert f"<p>Folded: 1 answered question (Q1) in {link}</p>" in html
        assert f"<p>Folded: 1 earlier log line in {link}</p>" in html
        assert "quagga" not in html and "Which one?" in html

    def test_the_history_is_rendered_read_only(self, folded_client):
        response = folded_client.get("/history/public/T001")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "<h1>T001 history</h1>" in html and "Old quagga? → yes" in html and "supervisor: created." in html
        assert '<a href="/task/public/T001">Back to T001</a><a href="/">Back to the board</a>' in html
        assert "Tasks/History/T001.md · read-only" in html
        assert "<form" not in html.split("</header>", 1)[1] and 'data-mode="plan"' in html

    def test_a_task_without_history_and_a_wrong_address_are_not_found(self, folded_client, root):
        (root / "History" / "notes.md").write_text("# Notes\n", encoding="utf-8")  # a file, but no task's history
        for url in ("/history/public/T002", "/history/public/T999", "/history/public/a-task",
                    "/history/public/notes", "/history/nowhere/T001",
                    "/history/public/..%2F01-Refinement%2FT001-a-task"):
            assert folded_client.get(url).status_code == 404, url

    def test_a_path_that_is_not_a_history_file_stays_text(self, folded_client, root):
        path = root / "01-Refinement" / "T001-a-task.md"
        text = "See Tasks/History/T002.md and Tasks/History/notes.md and Tasks/01-Refinement/T001-a-task.md."
        path.write_text(path.read_text(encoding="utf-8").replace("Something.", text), encoding="utf-8")
        (root / "History" / "notes.md").write_text("notes\n", encoding="utf-8")
        assert f"<p>{text}</p>" in folded_client.get(TASK_URL).get_data(as_text=True)

    def test_the_search_reads_the_history(self, folded_client):
        assert found(folded_client, "quagga") == ["T001"]
        assert found(folded_client, "quagga which") == ["T001"]
        assert found(folded_client, "quagga zebra") == []

    def test_the_history_folder_is_no_problem_on_the_board(self, folded_client):
        html = folded_client.get("/").get_data(as_text=True)
        assert "not a state folder" not in html and set(cards(html)) == {"T001", "T002"}


class TestTheme:
    def test_every_page_has_the_toggle_and_applies_the_stored_theme_early(self, plan_client):
        for url in ("/", TASK_URL, "/plan/2610-01-A-Plan.md"):
            html = plan_client.get(url).get_data(as_text=True)
            assert 'id="theme-toggle"' in html, url
            assert html.index("taskBoardTheme") < html.index('href="/static/base.css"'), url

    def test_the_toggle_is_a_sun_and_moon_switch_with_a_name(self, plan_client):
        html = plan_client.get("/").get_data(as_text=True)
        button = html[html.index('<button type="button" id="theme-toggle"'):]
        button = button[:button.index("</button>")]
        assert 'role="switch"' in button and 'aria-checked="true"' in button and 'aria-label="Dark theme"' in button
        assert "theme-sun" in button and "theme-moon" in button and " hidden>" in button
        # Icons only: the name is the label, and the script must not replace the icons by text.
        assert re.sub(r"<[^>]+>", "", button).strip() == ""
        with open(os.path.join(BOARD_WEB_DIR, "static", "board.js"), encoding="utf-8") as f:
            script = f.read()
        assert "themeToggle.textContent" not in script and 'setAttribute("aria-checked"' in script

    def test_base_css_has_a_light_token_block(self):
        base = os.path.join(BOARD_WEB_DIR, "static", "base.css")
        if not os.path.exists(base):
            pytest.skip("base.css (the colour tokens) is the project's theme file, written by its build")
        with open(base, encoding="utf-8") as f:
            css = f.read()
        assert ':root[data-theme="light"]' in css


class TestPhoneLayout:
    """What the pages carry for the phone layout. Which states are open, the list of what waits and the
    buttons' effect are board.js and board.css (below 720px); a wide window shows none of it."""

    def css(self) -> str:
        with open(os.path.join(BOARD_WEB_DIR, "static", "board.css"), encoding="utf-8") as f:
            return f.read()

    def test_every_page_marks_that_scripts_run_before_the_stylesheets(self, plan_client):
        for url in ("/", TASK_URL, "/plan/2610-01-A-Plan.md"):
            html = plan_client.get(url).get_data(as_text=True)
            assert html.index('classList.add("tb-js")') < html.index('href="/static/base.css"'), url

    def test_every_column_heading_has_a_closed_toggle_named_after_its_state(self, client):
        html = client.get("/").get_data(as_text=True)
        toggles = re.findall(r'<section class="column" data-state="([^"]+)">\s*<h2>[^<]+<span class="count">[^<]*'
                             r'</span><button type="button" class="column-toggle" aria-expanded="false" '
                             r'aria-label="Show or hide ([^"]+)"></button></h2>', html)
        assert toggles == [(state, state) for state in STATES]
        # The cards are in the page whatever is open: a window without scripts shows every state.
        assert set(cards(html)) >= {"T001", "P001"}

    def test_the_filters_button_names_how_many_filters_are_set(self, client):
        def button(**params) -> str:
            html = client.get("/", query_string=params).get_data(as_text=True)
            assert html.index('<form class="filters tb-nav" id="filters"') < html.index('id="filters-toggle"')
            return re.search(r'id="filters-toggle"[^>]*aria-controls="filters">([^<]*)</button>', html).group(1)

        assert button() == "Filters"
        assert button(priority="high") == "Filters (1)"
        assert button(priority="high", source="public", waiting="me") == "Filters (3)"
        # A value the board does not know is no filter; the search is none either.
        assert button(type="nonsense", owner="Nobody", q="task") == "Filters"

    def test_the_wake_button_has_a_short_label_and_keeps_its_name(self, client):
        html = client.get("/").get_data(as_text=True)
        button = html[html.index('class="tb-btn tb-btn-quiet wake-btn"'):]
        button = button[:button.index("</button>")]
        assert 'aria-label="Wake the supervisor now"' in button
        assert '<span class="wake-long">Wake the supervisor now</span>' in button
        assert '<span class="wake-short" aria-hidden="true">Wake now</span>' in button

    def test_a_task_page_has_details_around_its_header_fields(self, client):
        html = client.get(TASK_URL).get_data(as_text=True)
        fields = html[html.index('<div class="task-fields">'):]
        assert html.index('id="task-live"') < html.index('<div class="task-fields">') < html.index('class="input')
        assert fields.index('class="fields-toggle" aria-expanded="false">Details</button>') < fields.index(
            '<table class="header">') < fields.index("</table>") < fields.index("</div>")

    def test_the_phone_controls_show_at_phone_width_only(self):
        css = re.sub(r"/\*.*?\*/", "", self.css(), flags=re.DOTALL)
        hidden = ".column-toggle, .filters-toggle, .fields-toggle, .wake-short, .waiting-list { display: none; }"
        phone = "@media (max-width: 719px)"
        # Hidden outside the phone block, which is the last rule of the file (so it applies over all others).
        assert css.count(hidden) == 1 and css.count(phone) == 1
        assert css.index(hidden) < css.index(phone) == css.rindex("@media")
        before, block = css.split(phone)
        assert ".tb-js" not in before and block.rstrip().endswith("}")
        for rule in (".tb-js .column:not(.open) > :not(h2) { display: none; }",
                     ".tb-js .filters:not(.open) { display: none; }",
                     ".tb-js .task-fields:not(.open) table.header { display: none; }"):
            assert rule in block, rule

    def test_the_script_keeps_what_is_open(self):
        with open(os.path.join(BOARD_WEB_DIR, "static", "board.js"), encoding="utf-8") as f:
            script = f.read()
        for name in ('"taskBoardOpenStates"', '"taskBoardDetails"', 'closest(".column-toggle")',
                     'closest(".fields-toggle")', 'getElementById("filters-toggle")'):
            assert name in script, name
        # The board is dressed after every rendering: on load and after each swap of a refresh or a search.
        assert script.count("dressBoard();") == 2 and script.count("dressTask();") == 2


def brand_folder(tmp_path, *names):
    """A brand folder in tmp_path holding the named files (and one that is never used)."""
    content = {".svg": b'<svg xmlns="http://www.w3.org/2000/svg"/>', ".ico": b"\0\0\1\0", ".webp": b"RIFF....WEBP",
               ".jpg": b"\xff\xd8\xff", ".png": b"\x89PNG"}
    folder = tmp_path / "brand"
    folder.mkdir()
    for name in (*names, "notes.txt", "README.md"):
        (folder / name).write_bytes(content.get(os.path.splitext(name)[1], b"x"))
    return folder


def brand_client(tmp_path, root, monkeypatch, *names):
    monkeypatch.setattr("taskboard.web.app.date", FixedDate)
    folder = brand_folder(tmp_path, *names)
    return LocalClient(create_app(validate_board_config(config_dict(root)), brand_dir=str(folder)).test_client())


class TestBrandFolder:
    """The optional images in brand/ next to board.json (web/brand.py): used when they exist, never configured."""

    def test_find_brand(self, tmp_path):
        from taskboard.web.brand import find_brand
        assert find_brand(str(tmp_path / "missing")) == {
            "mark": None, "favicons": [], "background": None, "background_fallback": None, "versions": {}}
        folder = brand_folder(tmp_path, "mark.png", "mark.svg", "background.jpg", "background.webp", "Mark.SVG")
        brand = find_brand(str(folder))
        assert (brand["mark"], brand["favicons"]) == ("mark.svg", ["mark.svg"])       # the favicon defaults to the mark
        assert (brand["background"], brand["background_fallback"]) == ("background.webp", "background.jpg")
        assert sorted(brand["versions"]) == ["background.jpg", "background.webp", "mark.svg"]

    def test_a_single_background_has_no_fallback_and_a_folder_named_like_an_image_is_ignored(self, tmp_path):
        from taskboard.web.brand import find_brand
        folder = brand_folder(tmp_path, "background.png", "favicon.ico", "favicon.png")
        (folder / "mark.svg").mkdir()
        brand = find_brand(str(folder))
        assert (brand["background"], brand["background_fallback"], brand["mark"]) == ("background.png", None, None)
        assert brand["favicons"] == ["favicon.ico", "favicon.png"]

    def test_pages_carry_mark_favicons_and_art(self, tmp_path, root, monkeypatch):
        client = brand_client(tmp_path, root, monkeypatch, "mark.svg", "favicon.ico", "background.webp",
                              "background.jpg")
        for url in ("/", TASK_URL):
            html = client.get(url).get_data(as_text=True)
            assert re.search(r'<link rel="icon" href="/brand/favicon\.ico\?v=\d+" type="image/x-icon">', html), url
            assert re.search(r'<img class="tb-brand-mark" src="/brand/mark\.svg\?v=\d+"', html), url
            assert 'class="tb-brand tb-brand-has-mark"' in html and '<body class="tb-art"' in html
            style = html.split("<style>", 1)[1].split("</style>", 1)[0]
            assert re.search(r'image-set\(url\("/brand/background\.webp\?v=\d+"\) type\("image/webp"\), '
                             r'url\("/brand/background\.jpg\?v=\d+"\) type\("image/jpeg"\)\)', style)
            assert html.index("board.css") < html.index("<style>"), url

    def test_only_a_mark(self, tmp_path, root, monkeypatch):
        html = brand_client(tmp_path, root, monkeypatch, "mark.png").get("/").get_data(as_text=True)
        assert re.search(r'<link rel="icon" href="/brand/mark\.png\?v=\d+" type="image/png">', html)
        assert "tb-brand-mark" in html and "tb-art" not in html and "<style>" not in html

    def test_a_file_dropped_in_shows_on_the_next_page(self, tmp_path, root, monkeypatch):
        client = brand_client(tmp_path, root, monkeypatch)
        assert "tb-art" not in client.get("/").get_data(as_text=True)
        (tmp_path / "brand" / "background.jpg").write_bytes(b"\xff\xd8\xff")
        html = client.get("/").get_data(as_text=True)
        assert '<body class="tb-art"' in html and "image-set" not in html
        assert re.search(r'\.tb-art::before \{ background-image: url\("/brand/background\.jpg\?v=\d+"\); \}', html)

    def test_brand_files_are_served_with_their_type(self, tmp_path, root, monkeypatch):
        client = brand_client(tmp_path, root, monkeypatch, "mark.svg", "background.jpg")
        response = client.get("/brand/mark.svg")
        assert response.status_code == 200 and response.mimetype == "image/svg+xml"
        assert response.get_data().startswith(b"<svg")
        assert client.get("/brand/background.jpg").mimetype == "image/jpeg"

    @pytest.mark.parametrize("name", ["notes.txt", "README.md", "mark.png", "..%2Fboard.json", "brand"])
    def test_only_the_brand_names_that_exist_are_served(self, tmp_path, root, monkeypatch, name):
        client = brand_client(tmp_path, root, monkeypatch, "mark.svg")
        assert client.get(f"/brand/{name}").status_code == 404

    def test_brand_files_need_a_loopback_host(self, tmp_path, root, monkeypatch):
        client = brand_client(tmp_path, root, monkeypatch, "mark.svg")
        assert client.get("/brand/mark.svg", base_url="http://attacker.example:5070").status_code == 403

    def test_without_brand_files_the_page_stays_plain(self, tmp_path, root, monkeypatch):
        client = brand_client(tmp_path, root, monkeypatch)
        html = client.get("/").get_data(as_text=True)
        assert "<style>" not in html and "tb-art" not in html and 'rel="icon"' not in html
        assert 'class="tb-brand"' in html and "tb-brand-mark" not in html
        assert client.get("/brand/mark.svg").status_code == 404


class TestExternalTicketOnTheBoard:
    TEMPLATE = "https://tracker.example/browse/{ticket}"

    def board(self, root, ticket, **config):
        text = TASK.replace("pr: null\n", f"pr: null\nexternal_ticket: {ticket}\n")
        (root / "01-Refinement" / "T001-a-task.md").write_bytes(text.encode())
        return LocalClient(create_app(validate_board_config(config_dict(root, **config))).test_client())

    def ticket_cell(self, html: str) -> str:
        return re.search(r"<tr><th>external_ticket</th><td>(.*?)</td></tr>", html).group(1)

    def test_the_card_shows_the_key_and_the_search_finds_it(self, root):
        html = self.board(root, "PROJ-123").get("/").get_data(as_text=True)
        by_id = cards(html)
        assert "<span>PROJ-123</span>" in by_id["T001"] and "PROJ-123" not in by_id["T002"]
        assert found(self.board(root, "PROJ-123"), "proj-123") == ["T001"]

    def test_the_card_shows_the_key_of_an_address(self, root):
        html = self.board(root, "https://tracker.example/browse/PROJ-123").get("/").get_data(as_text=True)
        assert "<span>PROJ-123</span>" in cards(html)["T001"]

    def test_a_task_without_a_ticket_has_no_row_and_no_label(self, client):
        assert "external_ticket" not in client.get(TASK_URL).get_data(as_text=True)

    def test_the_task_page_links_a_key_through_the_boards_address(self, root):
        html = self.board(root, "PROJ-123", ticket_url=self.TEMPLATE).get(TASK_URL).get_data(as_text=True)
        assert self.ticket_cell(html) == ('<a href="https://tracker.example/browse/PROJ-123" target="_blank" '
                                          'rel="noopener noreferrer">PROJ-123</a>')

    def test_a_key_without_an_address_is_text(self, root):
        assert self.ticket_cell(self.board(root, "PROJ-123").get(TASK_URL).get_data(as_text=True)) == "PROJ-123"
        assert self.ticket_cell(self.board(root, "null").get(TASK_URL).get_data(as_text=True)) == "-"

    def test_an_address_is_its_own_link(self, root):
        html = self.board(root, "https://other.example/i/5").get(TASK_URL).get_data(as_text=True)
        assert self.ticket_cell(html).startswith('<a href="https://other.example/i/5" target="_blank"')

    @pytest.mark.parametrize("ticket", ["javascript:alert(1)", '"<script>alert(1)</script>"'])
    def test_nothing_but_an_http_address_becomes_a_link(self, root, ticket):
        html = self.board(root, ticket).get(TASK_URL).get_data(as_text=True)
        assert "<a " not in self.ticket_cell(html) and "<script>alert" not in html
        html = self.board(root, ticket, ticket_url=self.TEMPLATE).get(TASK_URL).get_data(as_text=True)
        assert self.ticket_cell(html).startswith('<a href="https://tracker.example/browse/')
        assert "<script>alert" not in html and 'href="javascript:' not in html

    def test_a_malformed_ticket_is_a_problem_not_an_error(self, root):
        client = self.board(root, "PROJ 123", ticket_url=self.TEMPLATE)
        board = client.get("/")
        assert board.status_code == 200 and "external_ticket must be null or text without spaces" in \
            board.get_data(as_text=True)
        assert "<span>PROJ 123</span>" not in board.get_data(as_text=True)
        page = client.get(TASK_URL)
        assert page.status_code == 200 and self.ticket_cell(page.get_data(as_text=True)) == "PROJ 123"
