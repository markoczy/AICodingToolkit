"""
Flask app of the task board: the board, the task detail view, the read-only plan view and the two write routes
(answer, note). With board commits on (commit.py) a write is committed right away; every accepted request is
noted for the idle exit (idle.py); `/api/fingerprint` carries the board's identity (config.board_id).
"""

import hashlib
import hmac
import os
import re
import secrets
from datetime import date

from flask import Flask, abort, jsonify, redirect, render_template, request, send_from_directory, url_for
from markupsafe import Markup, escape

from ..cache import TaskCache
from ..commit import write_and_commit
from ..config import board_id, host_allowed, schema_of
from ..idle import Activity
from ..model import (FILE_PATTERN, HISTORY_DIR, HISTORY_FILE, STATES, check_tasks, effective_owner, history_path,
                     id_order, is_date, is_ticket, parse_task, query_words, read_history, search_text, task_ids,
                     ticket_label, ticket_link, waits_on_person)
from ..store import (apply_edit, content_hash, find_task_files, find_task_id, main_branch_block,
                     task_file_path)
from ..textedit import MAX_INPUT_LENGTH, EditError, ForbiddenError, add_note, answer_question
from ..update import banner
from ..vcs import backend
from ..watch import request_wake
from ..workflow import unused_states
from .brand import BRAND_DIR, NAMES as BRAND_NAMES, art_css, find_brand, mimetype as brand_mimetype
from .options import parse_options, question_texts
from .render import link_paths, render_document, render_markdown

HERE = os.path.dirname(os.path.abspath(__file__))
PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}
# The executor and the reviewer work from the task file while it is in these states; user input waits.
LOCKED_STATES = {"03-Implementation", "04-CodeReview"}
# The states nothing leaves by itself: their columns show the newest tasks first.
FINAL_STATES = (STATES[-2], STATES[-1])
# The longest search the board takes (`?q=`); what is beyond it is ignored.
MAX_QUERY_LENGTH = 200
# A plan file name in plans_dir (no folders, no dot files).
PLAN_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.md")
# What the search field opens directly on Enter: a task number with or without its prefix (`123`, `T123`, `t051`).
TASK_NUMBER = re.compile(r"([A-Za-z]*)(\d{1,9})")


def fingerprint(sources: list[dict]) -> str:
    """A hash over name, size and modification time of every file in the state folders of all sources."""
    digest = hashlib.sha256()
    for source in sources:
        for state in STATES:
            folder = os.path.join(source["root_path"], state)
            try:
                entries = sorted(os.scandir(folder), key=lambda e: e.name)
            except OSError:
                digest.update(f"{source['name']}/{state}: missing\n".encode())
                continue
            for entry in entries:
                try:
                    st = entry.stat()
                except OSError:
                    continue
                digest.update(f"{source['name']}/{state}/{entry.name}:{st.st_size}:{st.st_mtime_ns}\n".encode())
    return digest.hexdigest()


MAX_REQUEST_BYTES = 64 * 1024


def split_host(host_header: str) -> tuple[str, int | None]:
    """(host name, port or None) of a Host header; IPv6 addresses come in brackets."""
    if host_header.startswith("["):
        name, _, rest = host_header[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
    elif host_header.count(":") == 1:
        name, port = host_header.split(":")
    else:
        name, port = host_header, ""
    return name, int(port) if port.isdigit() else None


def _last_log_line(task: dict) -> str:
    lines = [s.strip() for s in task["sections"].get("Log", "").split("\n") if s.strip().startswith("- ")]
    return lines[-1][2:] if lines else ""


def _card(source: dict, task: dict) -> dict:
    header = task["header"]
    blocked = header.get("blocked_by")
    return {
        "source": source["name"],
        "state": task["state"],
        "file": task["file"],
        "id": str(header.get("id") or task["file"]),
        "title": str(header.get("title") or ""),
        "type": header.get("type"),
        "priority": header.get("priority"),
        "owner": header.get("owner") if isinstance(header.get("owner"), str) else None,
        "waiting_on": header.get("waiting_on"),
        "blocked_by": blocked if isinstance(blocked, list) else ([str(blocked)] if blocked else []),
        "updated": header.get("updated"),
        "ticket": ticket_label(header["external_ticket"]) if is_ticket(header.get("external_ticket")) else None,
        "last_log": _last_log_line(task),
        "broken": bool(task["errors"]) or not header,
    }


def _entry(source: dict, task: dict, waiting_me: bool) -> dict:
    """What sorting and limiting a column needs of a task; its card (_card) is made only when it is shown."""
    header = task["header"]
    return {"source": source, "task": task, "id": str(header.get("id") or task["file"]),
            "priority": header.get("priority"), "updated": header.get("updated"), "waiting_me": waiting_me,
            "broken": bool(task["errors"]) or not header}


def _by_priority(entry: dict) -> tuple:
    return (PRIORITY_ORDER.get(str(entry["priority"]), 3), id_order(entry["id"]))


def _newest_first(entry: dict) -> tuple:
    """Sort key (reversed) of a final state's column: by `updated`, newest first, a task without a date last;
    then by id, highest first."""
    return (entry["updated"] if is_date(entry["updated"]) else "", id_order(entry["id"]))


def limit_entries(entries: list[dict], limit: int) -> list[dict]:
    """
    What a column shows of its sorted entries: all of them without a limit (0) or up to it; else the first
    `limit`, where a task that waits on this board's person or is broken is always among them (those are what
    the board is opened for; when they alone exceed the limit, all of them and nothing else).
    """
    if not limit or len(entries) <= limit:
        return entries
    free = limit - sum(1 for e in entries if e["waiting_me"] or e["broken"])
    shown = []
    for entry in entries:
        if entry["waiting_me"] or entry["broken"]:
            shown.append(entry)
        elif free > 0:
            shown.append(entry)
            free -= 1
    return shown


def _search_text(task: dict, root: str) -> str:
    """What the search matches a task against: its file and its folded history (model.search_text)."""
    m = FILE_PATTERN.match(task["file"])
    return search_text(task, read_history(root, m.group(1)) if m else None)


def _load_sources(config: dict, cache: TaskCache) -> dict[str, tuple[dict, list[str]]]:
    """Every source's load_tasks() result and its check problems (ids of all sources count as known). The task
    entries come from the cache: they are shared and must not be changed."""
    loaded: dict[str, dict] = {}
    failed: dict[str, str] = {}
    for source in config["sources"]:
        try:
            loaded[source["name"]] = cache.load(source["root_path"])
        except OSError as exc:
            failed[source["name"]] = f"cannot read the folder: {exc}"
    known = set().union(*(task_ids(b) for b in loaded.values())) if loaded else set()
    result = {}
    for source in config["sources"]:
        name = source["name"]
        if name in failed:
            result[name] = ({"states": list(STATES), "tasks": [], "errors": []}, [failed[name]])
        else:
            result[name] = (loaded[name], check_tasks(loaded[name], config["repo_root_path"], schema_of(config),
                                                      source["prefix"], known))
    return result


def _open_questions(task: dict) -> list[dict]:
    """
    Every open question ({"id", "for", "text", "options"}); anyone may answer any of them. Questions for the user
    first. text is the question as far as its options start (all of it without options), options the parsed
    (a)/(b)/(c) options (Option tuples; empty for a question answered in free text).
    """
    full = question_texts(task["sections"].get("Questions", ""))
    questions = []
    for q in task["questions"]:
        if q["status"] == "open":
            text, options = parse_options(full.get(q["id"], q["text"]))
            questions.append({"id": q["id"], "for": q["for"], "text": text, "options": options})
    return sorted(questions, key=lambda q: q["for"] != "user")


def option_answer(task: dict, question_id: str, letter: str, comment: str) -> str:
    """The answer text for the option `letter` of an open question: `<letter>: <option text>`, then
    `; <comment>` when a comment was given. Raises EditError for a question without such an option."""
    question = next((q for q in _open_questions(task) if q["id"] == question_id), None)
    if question is None:
        raise EditError(f"There is no open question {question_id}.")
    option = next((o for o in question["options"] if o.letter == letter), None)
    if option is None:
        raise EditError(f"{question_id} has no option '{letter}'.")
    comment = " ".join(comment.split())
    return f"{option.letter}: {option.text}" + (f"; {comment}" if comment else "")


def _edit_block_reason(source: dict, state: str, main_branch: str, vcs: str = "git") -> str | None:
    if not source["editable"]:
        return "This source is read-only."
    if state in LOCKED_STATES:
        return f"Tasks in {state} are being worked on and can't be edited here."
    return main_branch_block(source["root_path"], main_branch, vcs)


def create_app(config: dict, updater=None, activity: Activity | None = None, commits: bool = False,
               brand_dir: str = BRAND_DIR) -> Flask:
    """
    The board app for a validated config (see config.validate_board_config). updater: the update.Updater of the
    periodic update (`tb serve`), shown in the header and at /api/update; None when the board doesn't update.
    activity: notes the time of every accepted request (the idle exit of `tb serve --idle-exit`).
    commits: the board commits its own answers and notes (commit.py; coordinator checkouts only); off without
    the version control on PATH. brand_dir: the folder of the optional brand images (brand.py).
    """
    vcs = backend(config)
    commits_text = ""
    if commits:
        if vcs.available():
            commits_text = "Board commits on"
        else:
            commits, commits_text = False, f"Board commits off: {vcs.name} is not on PATH"
    app = Flask(__name__, template_folder=os.path.join(HERE, "templates"),
                static_folder=os.path.join(HERE, "static"))
    sources = {s["name"]: s for s in config["sources"]}
    token = secrets.token_urlsafe(32)
    refresh_ms = int(config["refresh_seconds"] * 1000)
    # One cache per app: every page loads the whole board, and only changed files are parsed again.
    cache = TaskCache()

    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    app.jinja_env.globals["board_title"] = config["title"]

    @app.get("/brand/<name>")
    def brand_file(name: str):
        """One of the brand images (brand.py names them); nothing else is served from the folder."""
        if name not in BRAND_NAMES:
            abort(404)
        return send_from_directory(brand_dir, name, mimetype=brand_mimetype(name), max_age=3600)

    @app.context_processor
    def brand_context():
        brand = find_brand(brand_dir)

        def url(name):
            return url_for("brand_file", name=name, v=brand["versions"][name]) if name else None

        fallback = brand["background_fallback"]
        return {"brand_mark": url(brand["mark"]), "brand_art": bool(brand["background"]),
                "brand_favicons": [(url(name), brand_mimetype(name)) for name in brand["favicons"]],
                "brand_css": art_css(url(brand["background"]), url(fallback),
                                     brand_mimetype(fallback) if fallback else "")}
    people = list(config.get("people", []))
    default_owner = config.get("default_owner")
    plans_path = os.path.normpath(os.path.join(config["repo_root_path"], config["plans_dir"]))

    def same_path(a: str, b: str) -> bool:
        return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))

    def plan_url(path: str) -> str | None:
        """The plan view's URL of an existing plan file at an absolute path, else None."""
        name = os.path.basename(path)
        if not same_path(os.path.dirname(path), plans_path) or not PLAN_FILE.fullmatch(name) \
                or not os.path.isfile(os.path.join(plans_path, name)):
            return None
        return url_for("plan", file_name=name)

    def repo_plan_url(path: str) -> str | None:
        """For a repo-relative path as tasks write it (`plan: AI/Plans/....md`)."""
        return plan_url(os.path.join(config["repo_root_path"], path))

    def history_url(path: str) -> str | None:
        """The history view's URL of a repo-relative path as `tb fold` writes it into a task file
        (`AI/Tasks/History/T012.md`), when that history file exists in a source; else None."""
        target = os.path.normpath(os.path.join(config["repo_root_path"], path))
        match = HISTORY_FILE.fullmatch(os.path.basename(target))
        for source in config["sources"]:
            if match and same_path(os.path.dirname(target), os.path.join(source["root_path"], HISTORY_DIR)) \
                    and os.path.isfile(target):
                return url_for("history", source_name=source["name"], task_id=match.group(1))
        return None

    def task_link_url(path: str) -> str | None:
        """For a path in a task's text: a plan, or a task's folded history."""
        return repo_plan_url(path) or history_url(path)

    def plan_link_url(href: str) -> str | None:
        """For a relative link in a plan: another plan, or a task file in a source (by id, wherever it is now)."""
        target = os.path.normpath(os.path.join(plans_path, href.split("#")[0].split("?")[0]))
        url = plan_url(target)
        if url:
            return url
        match = FILE_PATTERN.match(os.path.basename(target))
        for source in config["sources"]:
            if match and same_path(os.path.dirname(os.path.dirname(target)), source["root_path"]):
                return url_for("locate", source_name=source["name"], task_id=match.group(1))
        return None

    @app.template_filter("plan_links")
    def plan_links(text: str) -> Markup:
        """Plain text (a question) with its plan paths as links."""
        return Markup(link_paths(str(escape(text)), repo_plan_url))

    def current_person() -> str:
        """Who every write of this board is made as: this checkout's `tb me`, else nobody ("")."""
        return config.get("me") or ""

    @app.context_processor
    def person_context():
        return {"people": people, "me": current_person() if people else ""}

    def update_info() -> dict:
        state = dict(updater.state) if updater is not None else {"status": "off"}
        text, level = banner(state)
        return {**state, "text": text, "level": level}

    @app.context_processor
    def update_context():
        info = update_info()
        return {"update_text": info["text"], "update_level": info["level"], "updating": updater is not None,
                "commits_text": commits_text}

    def wake_label() -> str:
        """The header button: a coordinator checkout (board_commits on, `tb me` set) wakes its own session."""
        me = current_person()
        if config.get("board_commits") and me:
            return f"Wake {me}'s session now"
        return "Wake the supervisor now"

    def wake_next() -> str:
        """Where /wake sends the browser back to: this page (a re-rendered answer/note form: its task page)."""
        if request.method == "GET":
            return request.full_path.rstrip("?")
        path = request.path
        for suffix in ("/answer", "/note"):
            if path.endswith(suffix):
                return path[:-len(suffix)]
        return "/"

    @app.context_processor
    def wake_context():
        return {"wake_label": wake_label(), "wake_token": token,
                "wake_requested": request.args.get("wake") == "requested", "wake_next": wake_next()}

    @app.before_request
    def check_host():
        name, port = split_host(request.host)
        if not host_allowed(name, config) or (port or 80) != config["port"]:
            abort(403, "Requests must address the board by a loopback host name (or one of allowed_hosts in "
                       "local.json) and its port.")
        if activity is not None:
            activity.touch()

    def render_task(source_name: str, state: str, file_name: str, message: str | None = None,
                    error: str | None = None, keep: dict | None = None, status: int = 200):
        source = sources.get(source_name)
        if source is None:
            abort(404)
        try:
            path = task_file_path(source["root_path"], state, file_name)
        except EditError:
            abort(404)
        with open(path, "rb") as f:
            data = f.read()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            text = None
            error = error or f"The file is not UTF-8: {exc}"
        rel = f"{state}/{file_name}"
        task = parse_task(text, state, file_name, rel, read_error=error)
        _, source_problems = _load_sources(config, cache)[source_name]
        body = ""
        if text is not None:
            normalized = text.replace("\r\n", "\n")
            end = normalized.find("\n---", 3)
            body = normalized[end + 4:] if normalized.startswith("---") and end >= 0 else normalized
        return render_template(
            "task.html", source=source, state=state, file=file_name, task=task, header=task["header"],
            body=render_markdown(body, task_link_url), questions=_open_questions(task) if text is not None else [],
            problems=[p for p in source_problems if p.startswith(rel + ":")],
            block_reason=(_edit_block_reason(source, state, config["main_branch"], vcs.name) if text is not None
                          else "The file can't be read."),
            file_hash=content_hash(data), token=token, message=message, error=error, keep=keep or {},
            max_length=MAX_INPUT_LENGTH, refresh_ms=refresh_ms, fingerprint=fingerprint(config["sources"]),
            task_id=FILE_PATTERN.match(file_name).group(1), owner=_owner_label(task["header"]),
            plan_url=repo_plan_url(task["header"]["plan"]) if isinstance(task["header"].get("plan"), str) else None,
            ticket_url=ticket_link(task["header"].get("external_ticket"), config.get("ticket_url")),
            mode="task"), status

    def _owner_label(header: dict) -> str:
        """`owner Robin`, `owner Alex (default)` for null with a default owner, else ""."""
        if "owner" not in header:
            return ""
        if isinstance(header["owner"], str) and header["owner"]:
            return f"owner {header['owner']}"
        return f"owner {default_owner} (default)" if default_owner else ""

    def waits_on_me(task: dict, me: str) -> bool:
        """"Waiting on me": with this checkout's person, an open user question for them (addressed `@<me>:`, or
        unaddressed on a task they own); without one (or without people) any open user question (waiting_on)."""
        if me:
            return waits_on_person(task, me, default_owner)
        return task["header"].get("waiting_on") == "user"

    @app.get("/")
    def board():
        selected_source = request.args.get("source", "")
        selected_priority = request.args.get("priority", "")
        types = list(config.get("types") or [])
        selected_type = request.args.get("type", "")
        if selected_type not in types:
            selected_type = ""
        selected_owner = request.args.get("owner", "")
        if selected_owner not in people:
            selected_owner = ""
        # "me" (`user` is the old spelling of the checkbox) or "everyone"; anything else is no filter.
        selected_waiting = {"me": "me", "user": "me", "everyone": "everyone"}.get(request.args.get("waiting", ""), "")
        me = current_person() if people else ""
        query = request.args.get("q", "")
        words = query_words(query[:MAX_QUERY_LENGTH])
        # The columns shown in full (`?all=<state>`, once per column); every other one up to column_limit.
        expanded = [state for state in STATES if state in request.args.getlist("all")]
        limit = config["column_limit"]
        # Per state: the tasks the filters and the search leave, and how many the filters alone leave (the
        # number the column's header compares with).
        found: dict[str, list[dict]] = {state: [] for state in STATES}
        totals = dict.fromkeys(STATES, 0)
        problems: list[str] = []
        everything = _load_sources(config, cache)
        for source in config["sources"]:
            loaded, source_problems = everything[source["name"]]
            problems += [f"{source['name']}: {p}" for p in source_problems]
            if selected_source and source["name"] != selected_source:
                continue
            for task in loaded["tasks"]:
                header = task["header"]
                waiting_me = waits_on_me(task, me)
                if selected_priority and header.get("priority") != selected_priority:
                    continue
                if selected_type and header.get("type") != selected_type:
                    continue
                if selected_owner and effective_owner(header, default_owner) != selected_owner:
                    continue
                if selected_waiting == "me" and not waiting_me:
                    continue
                if selected_waiting == "everyone" and header.get("waiting_on") != "user":
                    continue
                totals[task["state"]] += 1
                if words:
                    # A fold rewrites the task file, so the memo of a task never outlives its history.
                    text = cache.memo(task, "search", lambda t, root=source["root_path"]: _search_text(t, root))
                    if not all(word in text for word in words):
                        continue
                found[task["state"]].append(_entry(source, task, waiting_me))
        hidden_states = [state for state in unused_states(config.get("types") or [], config.get("type_rules"))
                         if not totals[state]]

        def column_url(state: str, full: bool) -> str:
            """This page with the column of state shown in full, or up to the limit again. The search is not
            part of it: the page keeps it (board.js), as it does across a filter change."""
            states = [s for s in expanded if s != state] + ([state] if full else [])
            params = {name: value for name, value in (
                ("source", selected_source), ("type", selected_type), ("priority", selected_priority),
                ("owner", selected_owner), ("waiting", selected_waiting)) if value}
            return url_for("board", **params, all=[s for s in STATES if s in states])

        columns = []
        for state in STATES:
            if state in hidden_states:
                continue
            entries = found[state]
            if state in FINAL_STATES:
                entries.sort(key=_newest_first, reverse=True)
            else:
                entries.sort(key=_by_priority)
            full = state in expanded
            shown = entries if full else limit_entries(entries, limit)
            columns.append({
                "state": state, "total": totals[state], "found": len(entries),
                "cards": [{**_card(e["source"], e["task"]), "waiting_me": e["waiting_me"]} for e in shown],
                "more_url": column_url(state, True) if len(shown) < len(entries) else None,
                "less_url": column_url(state, False) if full and limit and len(entries) > limit else None,
            })
        return render_template(
            "board.html", columns=columns, problems=problems, sources=config["sources"],
            selected_source=selected_source, selected_priority=selected_priority, selected_owner=selected_owner,
            types=types, selected_type=selected_type, searching=bool(words), column_limit=limit,
            max_query=MAX_QUERY_LENGTH,
            active_filters=sum(1 for value in (selected_source, selected_type, selected_priority, selected_owner,
                                               selected_waiting) if value),
            selected_waiting=selected_waiting, refresh_ms=refresh_ms, fingerprint=fingerprint(config["sources"]),
            mode="board")

    @app.get("/task/<source_name>/<task_id>")
    def locate(source_name: str, task_id: str):
        """Redirect to a task's page wherever its file is now (it moves between state folders)."""
        source = sources.get(source_name)
        if source is None:
            abort(404)
        found = find_task_files(source["root_path"], task_id)
        if not found:
            abort(404, f"No task file for {task_id}.")
        if len(found) > 1:
            abort(409, f"More than one task file for {task_id}: {', '.join(f'{s}/{n}' for s, n in found)}.")
        state, file_name = found[0]
        return redirect(url_for("task", source_name=source_name, state=state, file_name=file_name))

    @app.get("/task/<source_name>/<state>/<file_name>")
    def task(source_name: str, state: str, file_name: str):
        saved = request.args.get("saved")
        message = {"answer": "Answer saved.", "note": "Note saved."}.get(saved or "")
        rev = request.args.get("rev", "")
        if message and rev == "committed":
            message = message[:-1] + " and committed."
        elif message and re.fullmatch(vcs.commit_revision_pattern(), rev):
            message = message[:-1] + f" and {vcs.commit_note(rev)}."
        return render_task(source_name, state, file_name, message=message)

    def post_edit(source_name: str, state: str, file_name: str, kind: str):
        source = sources.get(source_name)
        if source is None:
            abort(404)
        # An answer by option button sends `option` (the letter) and an optional `comment`; one in free text
        # sends `answer`.
        option = request.form.get("option", "") if kind == "answer" else ""
        field = "comment" if option else ("answer" if kind == "answer" else "note")
        keep = {"kind": kind, "question": request.form.get("question", ""), "text": request.form.get(field, "")}
        if not hmac.compare_digest(request.form.get("token", ""), token):
            return render_task(source_name, state, file_name, keep=keep, status=403,
                               error="The form is outdated (the board was restarted). Submit again.")
        by = current_person() if people else "user"
        if not by:
            return render_task(source_name, state, file_name, keep=keep, status=400,
                               error="This checkout has no person set, so the board can't write. Run "
                                     "`python .claude/board/tb.py me <name>` and reload.")
        actor = f"{by} (board)"
        today = date.today().isoformat()
        if kind == "answer":
            def edit(text: str) -> str:
                answer_text = keep["text"]
                if option:
                    answer_text = option_answer(parse_task(text, state, file_name, f"{state}/{file_name}"),
                                                keep["question"], option, keep["text"])
                return answer_question(text, keep["question"], answer_text, today, by=by, actor=actor)
        else:
            def edit(text: str) -> str:
                return add_note(text, keep["text"], today, actor=actor)
        result = None
        try:
            if state in LOCKED_STATES:
                raise ForbiddenError(f"Tasks in {state} can't be edited here.")
            if commits:
                result = write_and_commit(config, source, state, file_name, request.form.get("hash", ""), edit, by,
                                          schema_of(config))
            else:
                apply_edit(source, state, file_name, request.form.get("hash", ""), edit, config["main_branch"],
                           schema_of(config), config["repo_root_path"], vcs=vcs.name)
        except EditError as exc:
            if exc.status == 404:
                abort(404)
            return render_task(source_name, state, file_name, error=str(exc), keep=keep, status=exc.status)
        what = "Answer" if kind == "answer" else "Note"
        if result is not None and result.status == "refused":
            # The form may be gone (the question was answered meanwhile): the message carries the text too.
            error = f"{what} not saved: {result.message}. Your text: {keep['text']}"
            if not os.path.isfile(os.path.join(source["root_path"], state, file_name)):
                abort(409, error)
            return render_task(source_name, state, file_name, keep=keep, status=409, error=error)
        if result is not None and result.status in ("problems", "failed"):
            return render_task(source_name, state, file_name,
                               error=f"{what} saved, not committed: {result.message}. The coordinator commits it "
                                     f"({vcs.commit_by_hand}).")
        rev = None
        if result is not None and result.status == "committed":
            rev = str(result.revision) if result.revision is not None else "committed"
        return redirect(url_for("task", source_name=source_name, state=state, file_name=file_name, saved=kind,
                                rev=rev))

    @app.post("/task/<source_name>/<state>/<file_name>/answer")
    def answer(source_name: str, state: str, file_name: str):
        return post_edit(source_name, state, file_name, "answer")

    @app.post("/task/<source_name>/<state>/<file_name>/note")
    def note(source_name: str, state: str, file_name: str):
        return post_edit(source_name, state, file_name, "note")

    @app.post("/wake")
    def wake():
        """
        "Wake now": write the marker `log/wake-now.json` as this checkout's person (`user` without people) and go
        back to the page the button was on. The watcher deletes the marker and exits at its next poll; no task
        file changes, nothing is committed.
        """
        if not hmac.compare_digest(request.form.get("token", ""), token):
            abort(403, "The form is outdated (the board was restarted). Reload the page and press again.")
        by = (current_person() if people else "user") or "user"
        request_wake(config, by)
        target = request.form.get("next", "/")
        if not target.startswith("/") or target.startswith("//"):
            target = "/"
        base, _, query = target.partition("?")
        params = [p for p in query.split("&") if p and not p.startswith("wake=")] + ["wake=requested"]
        return redirect(f"{base}?{'&'.join(params)}")

    @app.get("/plan/<file_name>")
    def plan(file_name: str):
        """A plan from plans_dir, rendered read-only."""
        if not PLAN_FILE.fullmatch(file_name):
            abort(404)
        try:
            with open(os.path.join(plans_path, file_name), encoding="utf-8") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError):
            abort(404)
        title = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), file_name)
        return render_template("plan.html", file=file_name, path=f"{config['plans_dir']}/{file_name}",
                               title=title, body=render_document(text, plan_link_url), refresh_ms=refresh_ms,
                               fingerprint="", mode="plan")

    @app.get("/history/<source_name>/<task_id>")
    def history(source_name: str, task_id: str):
        """The folded history of a task (`tb fold`), rendered read-only like the task's text."""
        source = sources.get(source_name)
        if source is None or not HISTORY_FILE.fullmatch(f"{task_id}.md"):
            abort(404)
        text = read_history(source["root_path"], task_id)
        if text is None:
            abort(404)
        path = os.path.relpath(history_path(source["root_path"], task_id), config["repo_root_path"])
        back = None
        if find_task_files(source["root_path"], task_id):
            back = {"url": url_for("locate", source_name=source_name, task_id=task_id), "label": f"Back to {task_id}"}
        return render_template("plan.html", file=f"{task_id} history", path=path.replace(os.sep, "/"),
                               title=f"{task_id} history", body=render_markdown(text, task_link_url), back=back,
                               refresh_ms=refresh_ms, fingerprint="", mode="plan")

    @app.get("/api/update")
    def api_update():
        return jsonify(update_info())

    @app.get("/api/locate")
    def api_locate():
        """The page of the task a number or an id names (`?q=123`, `?q=T123`), whatever the board's filters show:
        the first source that has it, in the order of the config. 404 when q is neither or no task has it."""
        m = TASK_NUMBER.fullmatch(request.args.get("q", "").strip())
        if not m:
            abort(404)
        for source in config["sources"]:
            task_id = find_task_id(source["root_path"], int(m.group(2)), m.group(1).upper())
            if task_id:
                return jsonify({"id": task_id,
                                "url": url_for("locate", source_name=source["name"], task_id=task_id)})
        abort(404)

    @app.get("/api/fingerprint")
    def api_fingerprint():
        return jsonify({"fingerprint": fingerprint(config["sources"]), "board": board_id(config)})

    return app
