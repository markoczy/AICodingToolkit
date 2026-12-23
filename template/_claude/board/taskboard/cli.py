"""
Task board command line: the board, the consistency check, and every task-file change the supervisor makes.

Each write command reads the file, applies one edit (textedit), refuses it when it would break the format
(model.check_tasks) or the flow (workflow), and writes atomically on the main branch only (store). It sets
`updated` and appends the Log line itself, so a task change is one deterministic command, and it prints a
suggested commit message. It never commits: the supervisor commits task changes on the main line (git or
SVN, chosen by `vcs` in board.json; taskboard/vcs holds the backends).

Run `python .claude/board/tb.py --help` (from anywhere in the repo) for the commands.
"""

import argparse
import json
import os
import re
import socket
import sys
import threading
import time
from datetime import date

from . import slots, textedit, workflow
from .config import (BoardConfigError, check_hold_seconds, check_idle_minutes, check_update_seconds,
                     listen_host, load_board_config, local_path_of, schema_of, validate_local)
from .model import (FILE_PATTERN, HISTORY_DIR, MAX_TICKET_LENGTH, STATES, check_tasks, closed_history,
                    effective_owner, file_order, filter_board, format_board, history_ids, history_path, id_order,
                    is_id, is_ticket, latest_owner_decision, load_tasks, parse_task, query_words, read_history,
                    search_text, task_ids, task_line, ticket_link)
from .store import (apply_edit, atomic_write, content_hash, find_task_files, main_branch_block, move_file,
                    new_problems, next_id, task_write_lock)
from .textedit import EditError
from .vcs import REVIEW_FIELDS, backend, review_field

# `tb board` without --all: how many tasks a state lists (plus those waiting on someone); `tb find`: how many
# matches it prints.
BOARD_STATE_LIMIT = 30
FIND_LIMIT = 30

BASE_SETTABLE = ["title", "type", "priority", "owner", "waiting_on", "blocked_by", "plan", "branch"]
# The optional header fields come last, after the review field, as in the header itself.
OPTIONAL_SETTABLE = ["external_ticket"]
# Every key any board takes (settable() per config).
SETTABLE = BASE_SETTABLE + [r.name for r in REVIEW_FIELDS.values()] + OPTIONAL_SETTABLE
OWNER_DECISION_TEXT = re.compile(r"^\s*owner\s*:", re.IGNORECASE)
EDITABLE_SECTIONS = ["Problem", "Approach", "Acceptance"]


class CliError(Exception):
    pass


def today() -> str:
    return date.today().isoformat()


def rel(config: dict, path: str) -> str:
    return os.path.relpath(path, config["repo_root_path"]).replace(os.sep, "/")


def settable(config: dict) -> list[str]:
    """The header fields `tb set` takes for this board: the base fields, the vcs's review field and the
    optional fields."""
    return BASE_SETTABLE + [review_field(config).name] + OPTIONAL_SETTABLE


def strict_ownership(config: dict) -> bool:
    """board.json `ownership`: strict (the default) or open; see config.OWNERSHIP_MODES."""
    return config.get("ownership", "strict") == "strict"


def vcs_of(config: dict) -> str:
    return config.get("vcs") or "git"


def guard(config: dict, source: dict) -> None:
    """Refuse a write outside a checkout of the main line (the backend's guard)."""
    block = main_branch_block(source["root_path"], config["main_branch"], vcs_of(config))
    if block:
        raise CliError(block)


def source_for_id(config: dict, task_id: str) -> dict:
    if not is_id(task_id):
        raise CliError(f"{task_id!r} is not a task id (e.g. T012)")
    prefix = re.match(r"[A-Z]+", task_id).group(0)
    for source in config["sources"]:
        if source["prefix"] == prefix:
            return source
    raise CliError(f"No source has the prefix {prefix} (sources: "
                   + ", ".join(f"{s['name']}={s['prefix']}" for s in config["sources"]) + ")")


def source_by_name(config: dict, name: str | None) -> dict:
    if name is None:
        return config["sources"][0]
    for source in config["sources"]:
        if source["name"] == name:
            return source
    raise CliError(f"No source named {name!r}")


def locate(config: dict, task_id: str) -> tuple[dict, str, str]:
    """(source, state, file name) of a task."""
    task_id = task_id.upper()
    source = source_for_id(config, task_id)
    found = find_task_files(source["root_path"], task_id)
    if not found:
        raise CliError(f"No task file for {task_id} in {rel(config, source['root_path'])}")
    if len(found) > 1:
        raise CliError(f"More than one file for {task_id}: " + ", ".join(f"{s}/{n}" for s, n in found))
    return source, found[0][0], found[0][1]


def read_task(source: dict, state: str, name: str) -> tuple[str, dict]:
    with open(os.path.join(source["root_path"], state, name), encoding="utf-8") as f:
        text = f.read()
    return text, parse_task(text, state, name, f"{state}/{name}")


def all_ids(config: dict) -> set[str]:
    ids: set[str] = set()
    for source in config["sources"]:
        ids |= task_ids(load_tasks(source["root_path"]))
    return ids


def check_all(config: dict) -> tuple[list[tuple[dict, dict]], list[str]]:
    boards = [(s, load_tasks(s["root_path"])) for s in config["sources"]]
    known = set().union(*(task_ids(b) for _, b in boards))
    problems: list[str] = []
    many = len(boards) > 1
    for source, board in boards:
        found = check_tasks(board, config["repo_root_path"], schema_of(config), source["prefix"], known)
        for p in found + history_problems(source, board):
            problems.append(f"{source['name']}: {p}" if many else p)
    return boards, problems


def history_problems(source: dict, board: dict) -> list[str]:
    """What is wrong between the task files of a source and their folded histories (textedit.fold): a question
    that is in both (a fold was interrupted), and a task file that names a history which is not there."""
    root = source["root_path"]
    with_history = history_ids(root)
    problems = []
    for task in board["tasks"]:
        m = FILE_PATTERN.match(task["file"])
        if not m:
            continue
        task_id, where = m.group(1), f"{task['state']}/{task['file']}"
        if task_id in with_history:
            held = textedit.history_questions(read_history(root, task_id))
            twice = [q["id"] for q in task["questions"] if q["id"] in held]
            if twice:
                problems.append(f"{where}: {', '.join(twice)} also in {HISTORY_DIR}/{task_id}.md (a fold was "
                                f"interrupted): tb fold {task_id}")
        elif any(textedit.FOLD_MARK.match(line) for name in ("Questions", "Log")
                 for line in task["sections"].get(name, "").split("\n")):
            problems.append(f"{where}: names a folded history, but {HISTORY_DIR}/{task_id}.md does not exist "
                            f"(bring the file back from version control)")
    return problems


def fold_candidates(config: dict, boards) -> list[tuple[dict, dict, dict]]:
    """(source, task, closed_history) of every task that carries more closed history than `fold.warn_chars`, the
    most first. A task in 03 or 04 is left out (an agent works with the file), and so is a finished one (nobody
    reads it to work on it)."""
    limit, keep_log = config["fold"]["warn_chars"], config["fold"]["keep_log"]
    found = []
    for source, board in boards:
        for task in board["tasks"]:
            if task["state"] in workflow.WORKING + tuple(STATES[-2:]) or not FILE_PATTERN.match(task["file"]):
                continue
            closed = closed_history(task, keep_log)
            if limit and closed["chars"] > limit:
                found.append((source, task, closed))
    return sorted(found, key=lambda item: -item[2]["chars"])


FOLD_IDS_SHOWN = 3


def fold_warnings(config: dict, boards) -> list[str]:
    """One line that names the tasks `tb fold` should take (fold_candidates); none when there is none."""
    found = [(FILE_PATTERN.match(task["file"]).group(1), closed) for _, task, closed in fold_candidates(config, boards)]
    if not found:
        return []
    if len(found) == 1:
        task_id, closed = found[0]
        return [f"{task_id} carries {closed['chars']} characters of closed history ({closed['questions']} answered "
                f"question(s), {closed['log']} earlier log line(s)): tb fold {task_id}"]
    shown = ", ".join(f"{task_id} {closed['chars']}" for task_id, closed in found[:FOLD_IDS_SHOWN])
    more = f" and {len(found) - FOLD_IDS_SHOWN} more" if len(found) > FOLD_IDS_SHOWN else ""
    return [f"{len(found)} tasks carry more than {config['fold']['warn_chars']} characters of closed history each "
            f"({shown}{more}): tb fold <id>, or tb fold --all"]


def board_warnings(config: dict, boards) -> list[str]:
    """Every warning of the check: the handover's, then the tasks to fold."""
    return handover_warnings(config, boards) + fold_warnings(config, boards)


TASK_ID_IN_TEXT = re.compile(r"(?<![A-Za-z0-9])[A-Z]+\d{3,}(?![A-Za-z0-9])")
HANDOVER_NOTES = re.compile(r"^##\s+notes\b", re.IGNORECASE)
HANDOVER_HEADING = re.compile(r"^##\s")
HANDOVER_IDS_SHOWN = 10


def handover_finished(lines: list[str], finished: set[str]) -> list[str]:
    """
    The finished tasks (ids, by number) a handover's lines name outside its notes: under a `## Notes...` heading
    a finished task may stand as the source of a pitfall, anywhere else its line is history.
    """
    named: set[str] = set()
    in_notes = False
    for line in lines:
        if HANDOVER_HEADING.match(line):
            in_notes = HANDOVER_NOTES.match(line) is not None
        elif not in_notes:
            named.update(TASK_ID_IN_TEXT.findall(line))
    return sorted(named & finished, key=id_order)


def handover_warnings(config: dict, boards) -> list[str]:
    """
    One line per finding in the handover file: a measure over its limit, and the finished tasks it still names.
    The limits of lines and characters grow with the tasks in work (every state but the first and the two
    final ones, over all sources), so that they stay reachable on a busy board. Silent without the key or the
    file.
    """
    limits = config.get("handover")
    if not limits:
        return []
    try:
        with open(limits["path_abs"], encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return []
    name = limits["path"]
    lines = text.splitlines()
    tasks = [t for _, board in boards for t in board["tasks"]]
    in_work = sum(1 for t in tasks if t["state"] in STATES[1:-2])

    def limit_of(base_key: str, per_task_key: str) -> tuple[int, str]:
        base, per_task = limits[base_key], limits[per_task_key]
        if not in_work or not per_task:
            return base, ""
        return base + per_task * in_work, (f" ({base}, plus {per_task} for each of the {in_work} task(s) from "
                                           f"{STATES[1]} to {STATES[-3]})")

    warnings = []
    max_lines, how = limit_of("max_lines", "lines_per_task")
    if len(lines) > max_lines:
        warnings.append(f"{name} has {len(lines)} lines, {len(lines) - max_lines} over the limit of {max_lines}{how}")
    max_chars, how = limit_of("max_chars", "chars_per_task")
    if len(text) > max_chars:
        warnings.append(f"{name} has {len(text)} characters, {len(text) - max_chars} over "
                        f"the limit of {max_chars}{how}")
    long = [len(line) for line in lines if len(line) > limits["max_line_chars"]]
    if long:
        warnings.append(f"{name} has {len(long)} line(s) over {limits['max_line_chars']} characters "
                        f"(longest {max(long)})")
    finished = set()
    for t in tasks:
        m = FILE_PATTERN.match(t["file"])
        if m and t["state"] in STATES[-2:]:
            finished.add(m.group(1))
    named = handover_finished(lines, finished)
    if named:
        shown = ", ".join(named[:HANDOVER_IDS_SHOWN])
        more = f" and {len(named) - HANDOVER_IDS_SHOWN} more" if len(named) > HANDOVER_IDS_SHOWN else ""
        warnings.append(f"{name} names {len(named)} finished task(s) outside its notes ({shown}{more}): "
                        f"remove what is done, the task files keep it")
    return warnings


def report_edit(config: dict, source: dict, state: str, name: str, what: str, commit: str,
                problems: list[str]) -> int:
    print(f"{what}\nfile: {rel(config, os.path.join(source['root_path'], state, name))}")
    for p in problems:
        print(f"  problem: {p}", file=sys.stderr)
    print(f"commit: tasks: {commit}")
    return 1 if problems else 0


def edit_task(config: dict, task_id: str, edit, what: str, commit: str) -> int:
    source, state, name = locate(config, task_id)
    problems = apply_edit(source, state, name, None, edit, config["main_branch"], schema_of(config),
                          config["repo_root_path"], vcs=vcs_of(config))
    return report_edit(config, source, state, name, what, commit, problems)


def read_text_arg(text: str | None, file: str | None) -> str:
    if file is not None:
        if file == "-":
            return sys.stdin.read()
        with open(file, encoding="utf-8") as f:
            return f.read()
    return text or ""


def person_or_role(config: dict, name: str | None, option: str) -> str:
    """
    Who answered or decided: the name given. With strict ownership the flag is mandatory (no default to
    `tb me`); with open ownership it defaults to this checkout's person (`tb me`), else `user`.
    """
    if name is None and not strict_ownership(config):
        name = config.get("me") or "user"
    if name is None:
        raise CliError(f"{option} is needed: a person in board.json people "
                       f"({', '.join(config.get('people', [])) or 'none configured'}) or a role "
                       f"({', '.join(config['roles'])})")
    if name not in config["roles"] and name not in config.get("people", []):
        raise CliError(f"{option} must be a person in board.json people "
                       f"({', '.join(config.get('people', [])) or 'none configured'}) or a role "
                       f"({', '.join(config['roles'])}), got {name!r}")
    return name


def person(config: dict, name: str | None, option: str) -> str:
    """A person from board.json people: name when given, else this checkout's `tb me`; never a role."""
    people = config.get("people", [])
    name = name if name is not None else config.get("me")
    if name is None:
        raise CliError(f"{option} is needed (or set this checkout's person: tb me <name>)")
    if name not in people:
        raise CliError(f"{option} must be a person in board.json people "
                       f"({', '.join(people) or 'none configured'}), got {name!r}")
    return name


def owner_value(config: dict, raw: str | None) -> str | None:
    """The owner to store for raw: None for null/none/empty or for default_owner, else a person."""
    value = (raw or "").strip()
    if value.lower() in ("null", "none", ""):
        return None
    if value not in config.get("people", []):
        raise CliError(f"owner must be null or a person in board.json people "
                       f"({', '.join(config.get('people', [])) or 'none configured'}), got {raw!r}")
    return None if value == config.get("default_owner") else value


def parse_value(key: str, raw: str, review=None):
    """The header value for a `key=raw` pair; review is the board's review field (vcs.review_field)."""
    value = raw.strip()
    if value.lower() in ("null", "none", ""):
        return [] if key == "blocked_by" else None
    if review is not None and key == review.name:
        try:
            return review.parse(value)
        except ValueError as exc:
            raise CliError(str(exc)) from None
    if key == "blocked_by":
        items = [v.strip().upper() for v in value.strip("[]").split(",") if v.strip()]
        bad = [v for v in items if not is_id(v)]
        if bad:
            raise CliError(f"blocked_by: not task ids: {', '.join(bad)}")
        return items
    if key == "waiting_on" and is_id(value.upper()):
        return value.upper()
    if key == "external_ticket":
        return ticket_value(value)
    return value


def ticket_value(raw: str) -> str:
    """A value for `external_ticket` as given on the command line, or a CliError that says what it may be."""
    value = raw.strip()
    if not is_ticket(value):
        raise CliError(f"external_ticket is a ticket key or its web address: text without spaces, at most "
                       f"{MAX_TICKET_LENGTH} characters, got {raw!r}")
    return value


# ---- commands ----

def cmd_board(config: dict, args) -> int:
    owner = args.owner
    if args.mine:
        if not config.get("me"):
            raise CliError("--mine needs this checkout's person: tb me <name>")
        owner = config["me"]
    elif owner is not None and owner not in config.get("people", []):
        raise CliError(f"--owner must be a person in board.json people "
                       f"({', '.join(config.get('people', [])) or 'none configured'}), got {owner!r}")
    states = states_arg(args.state)
    if args.limit < 0:
        raise CliError("--limit must be 0 (no limit) or more")
    boards, problems = check_all(config)  # the check always covers every task
    for source, board in boards:
        if args.source and source["name"] != args.source:
            continue
        if owner is not None:
            board = filter_board(board, owner, config.get("default_owner"))
        print(format_board(board, source["name"] if len(boards) > 1 else None, review_field(config).name,
                           state_limit=0 if args.all else args.limit, final_counts=not args.all, states=states))
    return print_problems(config, boards, problems)


def states_arg(names: list[str] | None) -> list[str] | None:
    """The states of a repeated --state (full name, number or name without the number), None without one."""
    if not names:
        return None
    try:
        return [workflow.resolve_state(name) for name in names]
    except ValueError as exc:
        raise CliError(str(exc)) from exc


def history_of(source: dict, task: dict) -> str | None:
    """The folded history of a task (model.read_history); None when it has none."""
    m = FILE_PATTERN.match(task["file"])
    path = history_path(source["root_path"], m.group(1)) if m else None
    return read_history(source["root_path"], m.group(1)) if path and os.path.isfile(path) else None


def cmd_find(config: dict, args) -> int:
    """The tasks whose text holds every word (model.search_text: id, file name, title, owner, external ticket,
    every section and the folded history), in every state unless --state narrows it. No check, no change."""
    words = query_words(" ".join(args.words))
    if not words:
        raise CliError("tb find needs at least one word")
    if args.limit < 0:
        raise CliError("--limit must be 0 (no limit) or more")
    states = states_arg(args.state)
    if args.source:
        source_by_name(config, args.source)
    many = len(config["sources"]) > 1
    review = review_field(config).name
    searched = matches = 0
    for source in config["sources"]:
        if args.source and source["name"] != args.source:
            continue
        tasks = [t for t in load_tasks(source["root_path"])["tasks"] if states is None or t["state"] in states]
        searched += len(tasks)
        found = [t for t in tasks if all(word in text for text in [search_text(t, history_of(source, t))]
                                         for word in words)]
        found.sort(key=lambda t: (STATES.index(t["state"]), file_order(t)))
        if found and many:
            print(f"== {source['name']} ==")
        for task in found:
            matches += 1
            if not args.limit or matches <= args.limit:
                print(task_line(task, review, state=True))
    if args.limit and matches > args.limit:
        print(f"  ... {matches - args.limit} more: add a word, or --limit 0")
    print(f"\n{matches} of {searched} tasks match." if matches else f"No task matches ({searched} searched).")
    return 0


def print_problems(config: dict, boards, problems: list[str]) -> int:
    total = sum(len(b["tasks"]) for _, b in boards)
    for w in board_warnings(config, boards):
        print(f"\nwarning: {w}")
    if problems:
        print(f"\n{len(problems)} problem(s):", file=sys.stderr)
        for p in problems:
            print(f"  {p}", file=sys.stderr)
        return 1
    print(f"\n{total} tasks, no problems.")
    return 0


def cmd_check(config: dict, args) -> int:
    boards, problems = check_all(config)
    return print_problems(config, boards, problems)


def owner_text(config: dict, header: dict) -> str:
    """`Robin`, `- (Alex)` for null with a default owner, `-` when unowned."""
    if "owner" not in header:
        return "missing (run: tb migrate-owner)"
    if header["owner"]:
        return str(header["owner"])
    default = config.get("default_owner")
    return f"- ({default})" if default else "-"


def show_questions(config: dict, source: dict, task_id: str, text: str, history: str | None,
                   wanted: list[str]) -> int:
    """`tb show ID Q<n>...`: the full line of each question, from the task file or from its history."""
    here = textedit.history_questions("## Questions\n" + parse_task(text, "", "", "")["sections"].get("Questions", ""))
    held = textedit.history_questions(history)
    for raw in wanted:
        qid = raw.upper()
        if qid in here:
            print(f"{task_id} {qid}:\n{here[qid]}")
        elif qid in held:
            print(f"{task_id} {qid} (history, {rel(config, history_path(source['root_path'], task_id))}):\n{held[qid]}")
        else:
            top = max([int(q[1:]) for q in list(here) + list(held)], default=0)
            raise CliError(f"{task_id} has no {raw} (its questions go up to Q{top})" if top
                           else f"{task_id} has no question")
    return 0


def cmd_show(config: dict, args) -> int:
    source, state, name = locate(config, args.id)
    text, task = read_task(source, state, name)
    task_id = FILE_PATTERN.match(name).group(1)
    history = read_history(source["root_path"], task_id)
    if args.questions:
        return show_questions(config, source, task_id, text, history, args.questions)
    h = task["header"]
    print(f"{h.get('id')}: {h.get('title')}")
    print(f"file: {rel(config, os.path.join(source['root_path'], state, name))}")
    print(f"state: {state}   priority: {h.get('priority')}   type: {h.get('type')}   "
          f"waiting_on: {h.get('waiting_on')}   blocked_by: {', '.join(h.get('blocked_by') or []) or '-'}")
    print(f"owner: {owner_text(config, h)}")
    review = review_field(config)
    print(f"plan: {h.get('plan') or '-'}   branch: {h.get('branch') or '-'}   "
          f"{review.name}: {review.label(h.get(review.name)) or '-'}")
    if h.get("external_ticket") is not None:
        link = ticket_link(h["external_ticket"], config.get("ticket_url"))
        shown = link is not None and link != h["external_ticket"]
        print(f"external_ticket: {h['external_ticket']}" + (f"   {link}" if shown else ""))
    open_q = [q for q in task["questions"] if q["status"] == "open"]
    print("open questions: " + ("none" if not open_q else ""))
    for q in open_q:
        print(f"  {q['id']} (for {q['for']}): {q['text']}")
    log = [s for s in task["sections"].get("Log", "").split("\n") if s.startswith("- ")]
    if history is None:
        print(f"last log lines ({len(log)} total):")
    else:
        old_log = sum(1 for line in textedit.history_lines(history, "Log") if line.startswith("- "))
        print(f"history: {rel(config, history_path(source['root_path'], task_id))} "
              f"({len(textedit.history_questions(history))} answered questions, {old_log} log lines; "
              f"tb show {task_id} Q<n> prints one question)")
        print(f"last log lines ({len(log) + old_log} total, {old_log} of them in the history):")
    for line in log[-args.log_lines:]:
        print(f"  {line}")
    allowed = workflow.allowed_moves(h.get("type"), state, config["type_rules"])
    print("next states: " + (", ".join(allowed) or "none (final)"))
    if args.full:
        print("\n" + text)
    return 0


def cmd_next_id(config: dict, args) -> int:
    source = source_by_name(config, args.source)
    print(next_id(source["root_path"], source["prefix"]))
    return 0


def cmd_new(config: dict, args) -> int:
    source = source_by_name(config, args.source)
    if not source["editable"]:
        raise CliError(f"The source '{source['name']}' is read-only.")
    guard(config, source)
    state = workflow.resolve_state(args.state)
    if state not in (workflow.C, workflow.R):
        raise CliError("A new task starts in 00-Conception or 01-Refinement; move it from there.")
    if args.type not in config["types"]:
        raise CliError(f"type must be one of {', '.join(config['types'])}")
    task_id = next_id(source["root_path"], source["prefix"])
    slug = args.slug or textedit.slugify(args.title)
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        raise CliError(f"slug must be lowercase words joined by '-', got {slug!r}")
    name = f"{task_id}-{slug}.md"
    owner = owner_value(config, args.owner) if args.owner is not None else None
    ticket = ticket_value(args.external_ticket) if args.external_ticket is not None else None
    text = textedit.new_task_text(task_id, args.title, args.type, args.priority, today(), state, args.by,
                                  read_text_arg(args.problem, args.problem_file), workflow.WAITING_ON[state],
                                  owner=owner, review_field=review_field(config).name, external_ticket=ticket)
    added = new_problems(None, text, state, name, schema_of(config), source["prefix"])
    if added:
        raise CliError("The new task would be inconsistent: " + "; ".join(added))
    path = os.path.join(source["root_path"], state, name)
    atomic_write(os.path.join(source["root_path"], state), path, text.encode("utf-8"), None)
    return report_edit(config, source, state, name, f"{task_id} created in {state}.",
                       f"{task_id} created ({textedit.clean_input(args.title, 'title', 200)})", [])


def cmd_move(config: dict, args) -> int:
    source, src, name = locate(config, args.id)
    dst = workflow.resolve_state(args.state)
    guard(config, source)
    if not source["editable"]:
        raise CliError(f"The source '{source['name']}' is read-only.")
    text, task = read_task(source, src, name)
    task_id = task["header"].get("id")
    review = review_field(config)
    original_text = text
    asked = None
    if args.to is not None and args.ask is None:
        raise CliError("--to names the person a question of --ask is for; it needs --ask")
    if args.ask is not None:  # the question for the user that the move into 05-UserReview is about
        if dst != workflow.UR:
            raise CliError(f"--ask adds a question for the user and belongs to a move into {workflow.UR}; use "
                           f"`tb ask` for a question in {dst}")
        question = args.ask
        if args.to is not None:
            if args.to not in config.get("people", []):
                raise CliError(f"--to must be a person in board.json people "
                               f"({', '.join(config.get('people', [])) or 'none configured'}), got {args.to!r}")
            question = textedit.addressed(args.to, question)
        after = textedit.history_top(read_history(source["root_path"], FILE_PATTERN.match(name).group(1)))
        text, asked = textedit.ask_question(text, "user", question, today(), args.by, after)

    fields: dict = {}
    if args.branch is not None:
        fields["branch"] = parse_value("branch", args.branch)
    for vcs_name, other in REVIEW_FIELDS.items():
        given = getattr(args, other.name, None)
        if given is None:
            continue
        if other.name != review.name:
            raise CliError(f"{other.flag} is the review field of {vcs_name} boards; this board's vcs is "
                           f"{vcs_of(config)}, use {review.flag}")
        fields[review.name] = parse_value(review.name, given, review)
    preview = parse_task(textedit.set_fields(text, fields, today(), args.by, log=False) if fields else text,
                         src, name, task["path"])
    problems = workflow.move_problems(preview, src, dst, args.reason, args.tokens, config["type_rules"], review)
    if problems and not args.force:
        print(f"{task_id}: {src} -> {dst} refused:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        print("Fix these (or pass --force with a --reason, which is logged).", file=sys.stderr)
        return 1
    if args.force and problems and not args.reason:
        raise CliError("--force needs a --reason")

    closed: list[str] = []
    if dst == workflow.DROP:
        text, closed = close_open_questions(config, text, args.reason, args.by)
        preview = parse_task(textedit.set_fields(text, fields, today(), args.by, log=False) if fields else text,
                             src, name, task["path"])
    fields["waiting_on"] = workflow.waiting_after_move(preview, dst)
    entry = f"{src} → {dst}"
    details = []
    if closed:
        details.append(f"closed {', '.join(closed)} as obsolete")
    if "branch" in fields:
        details.append(f"branch {fields['branch']}")
    if review.name in fields:
        details.append(review.detail(fields[review.name]))
    if args.reason:
        details.append(textedit.clean_input(args.reason, "reason"))
    if details:
        entry += f" ({'; '.join(details)})"
    if args.force and problems:
        entry += " [forced past: " + "; ".join(problems) + "]"
    new_text = textedit.set_fields(text, fields, today(), args.by, log=False)
    doc = textedit.Lines(new_text)
    textedit.append_to_section(doc, "Log", textedit.log_line(today(), args.by, entry + "."))
    if args.tokens:
        textedit.append_to_section(doc, "Log", textedit.log_line(
            today(), args.by, "tokens: " + textedit.clean_input(args.tokens, "tokens").rstrip(".") + "."))
    textedit.set_header(doc.lines, "updated", today())
    new_text = doc.text()
    added = new_problems(original_text, new_text, dst, name, schema_of(config), source["prefix"], old_state=src)
    if added and not args.force:  # --force overrides the move preconditions; the log line names what it passed
        raise CliError("The move would make the file inconsistent: " + "; ".join(added))

    src_path = os.path.join(source["root_path"], src, name)
    dst_path = os.path.join(source["root_path"], dst, name)
    with task_write_lock():  # no periodic update between the rewrite and the move
        atomic_write(os.path.join(source["root_path"], src), src_path, new_text.encode("utf-8"),
                     _hash_of(original_text))
        how = move_file(config["repo_root_path"], src_path, dst_path, vcs_of(config))
    after = [p for p in check_tasks(load_tasks(source["root_path"]), config["repo_root_path"], schema_of(config),
                                    source["prefix"], all_ids(config))
             if p.startswith(f"{dst}/{name}:")]
    return report_edit(config, source, dst, name,
                       f"{task_id}: {src} → {dst} ({how})." + (f" {asked} asked (for user)." if asked else ""),
                       f"{task_id} {src} → {dst}", after)


def answered_by_mover(config: dict, by: str) -> str:
    """
    The person or role that closes the questions of a dropped task: --by when it is one, else its first word
    ("supervisor (T187)" is the supervisor), else this checkout's person (`tb me`), else user. A move takes any
    --by text for the Log, with or without open questions, so it must not fail here.
    """
    valid = set(config["roles"]) | set(config.get("people", []))
    if by in valid:
        return by
    words = by.split()
    if words and words[0] in valid:
        return words[0]
    return config.get("me") or "user"


def close_open_questions(config: dict, text: str, reason: str, by: str) -> tuple[str, list[str]]:
    """Answer every open question of a task that is being dropped: "obsolete: task dropped (<reason>)", answered
    by the mover, no Decisions line. Returns (new text, the closed question ids)."""
    open_ids = [q["id"] for q in textedit.open_questions(text)]
    if not open_ids:
        return text, []
    answerer = answered_by_mover(config, by)
    answer = f"obsolete: task dropped ({textedit.clean_input(reason, 'reason')})"
    for qid in open_ids:
        text = textedit.answer_question(text, qid, answer, today(), by=answerer, actor=by, decision=False,
                                        waiting_after=None, waiting_always=True)
    return text, open_ids


def _hash_of(text: str) -> str:
    from .store import content_hash
    return content_hash(text.encode("utf-8"))


def cmd_log(config: dict, args) -> int:
    task_id = args.id.upper()
    return edit_task(config, task_id, lambda t: textedit.add_log(t, args.by, args.text, today()),
                     f"{task_id}: log line added.", f"{task_id} log")


def fold_task(config: dict, source: dict, state: str, name: str, keep_log: int, by: str) -> tuple[str, list[str]]:
    """
    Fold one task file (textedit.fold): the history file is written first, then the task file, both under the
    write lock; when the task file can't be written the history is put back as it was. Returns (what happened,
    the problems of the written file).
    """
    root = source["root_path"]
    task_id = FILE_PATTERN.match(name).group(1)
    path = history_path(root, task_id)
    ref = rel(config, path)
    done: dict = {}

    def edit(text: str) -> str:
        try:
            with open(path, "rb") as f:
                before = f.read()
        except FileNotFoundError:
            before = None
        try:
            history = before.decode("utf-8") if before is not None else None
        except UnicodeDecodeError as exc:
            raise EditError(f"The history file is not UTF-8: {exc} ({ref})") from exc
        new_text, new_history, moved = textedit.fold(text, history, task_id, ref, today(), by, keep_log)
        data = new_history.encode("utf-8")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write(os.path.dirname(path), path, data, content_hash(before) if before is not None else None)
        done.update(before=before, written=content_hash(data), moved=moved, sizes=(len(text), len(new_text)))
        return new_text

    try:
        problems = apply_edit(source, state, name, None, edit, config["main_branch"], schema_of(config),
                              config["repo_root_path"], vcs=vcs_of(config))
    except BaseException:
        if "written" in done:  # the task file was not written: the history goes back to what it was
            try:
                if done["before"] is None:
                    os.remove(path)
                else:
                    atomic_write(os.path.dirname(path), path, done["before"], done["written"])
            except (OSError, EditError):
                pass
        raise
    moved, (before_size, after_size) = done["moved"], done["sizes"]
    parts = []
    if moved["question_count"]:
        parts.append(f"{moved['question_count']} answered question(s)")
    if moved["log_count"]:
        parts.append(f"{moved['log_count']} log line(s)")
    return (f"{task_id}: folded {' and '.join(parts)} into {ref} ({before_size} -> {after_size} characters).",
            problems)


def cmd_fold(config: dict, args) -> int:
    """
    Move the closed part of a task file (answered questions, older Log lines) into its history file, word for
    word. One task by id, or --all: every task the check names (fold_candidates). Refused in 03-Implementation
    and 04-CodeReview, where an agent works with the file.
    """
    keep_log = config["fold"]["keep_log"] if args.keep_log is None else args.keep_log
    if keep_log < 1:
        raise CliError("--keep-log must be 1 or more")
    if bool(args.id) == args.all:
        raise CliError("give one task id, or --all")
    if not args.all:
        task_id = args.id.upper()
        source, state, name = locate(config, task_id)
        if state in workflow.WORKING:
            raise CliError(f"{task_id} is in {state}: an agent works with the file. Fold it when it has left "
                           f"{workflow.IMPL} and {workflow.CR}.")
        what, problems = fold_task(config, source, state, name, keep_log, args.by)
        return report_edit(config, source, state, name, what, f"{task_id} folded", problems)
    boards, _ = check_all(config)
    folded, failed = [], 0
    for source, task, _ in fold_candidates(config, boards):
        task_id = FILE_PATTERN.match(task["file"]).group(1)
        try:
            what, problems = fold_task(config, source, task["state"], task["file"], keep_log, args.by)
        except EditError as exc:
            failed += 1
            print(f"{task_id}: not folded: {exc}", file=sys.stderr)
            continue
        folded.append(task_id)
        print(what)
        for p in problems:
            failed += 1
            print(f"  problem: {p}", file=sys.stderr)
    if not folded and not failed:
        print("Nothing to fold: no task carries more closed history than fold.warn_chars "
              f"({config['fold']['warn_chars']}).")
        return 0
    if folded:
        more = f" and {len(folded) - 5} more" if len(folded) > 5 else ""
        print(f"commit: tasks: folded {', '.join(folded[:5])}{more}")
    return 1 if failed else 0


def cmd_ask(config: dict, args) -> int:
    task_id = args.id.upper()
    question = args.text
    if args.to is not None:
        if args.to not in config.get("people", []):
            raise CliError(f"--to must be a person in board.json people "
                           f"({', '.join(config.get('people', [])) or 'none configured'}), got {args.to!r}")
        args.for_role = "user"
        question = textedit.addressed(args.to, question)
    if args.for_role not in config["roles"]:
        raise CliError(f"--for must be one of {', '.join(config['roles'])}")
    asked = {}

    source, state, name = locate(config, task_id)

    def edit(text: str) -> str:
        after = textedit.history_top(read_history(source["root_path"], task_id))
        new_text, qid = textedit.ask_question(text, args.for_role, question, today(), args.by, after)
        asked["id"] = qid
        return new_text
    if state in (workflow.DONE, workflow.DROP):
        raise CliError(f"{task_id} is in {state}; reopen it first or create a new task.")
    if args.for_role == "user" and state in workflow.WORKING:
        raise CliError(workflow.user_input_refusal(task_id, state))
    problems = apply_edit(source, state, name, None, edit, config["main_branch"], schema_of(config),
                          config["repo_root_path"], vcs=vcs_of(config))
    return report_edit(config, source, state, name, f"{task_id}: {asked['id']} asked (for {args.for_role}).",
                       f"{task_id} {asked['id']} for {args.for_role}", problems)


def cmd_answer(config: dict, args) -> int:
    task_id = args.id.upper()
    qid = args.question.upper()
    waiting = None if args.waiting in (None, "null") else args.waiting
    if waiting is not None and waiting not in config["roles"] and not is_id(waiting):
        raise CliError(f"--waiting must be null, a role or a task id, got {waiting!r}")
    by = person_or_role(config, args.answered_by, "--answered-by")
    return edit_task(
        config, task_id,
        lambda t: textedit.answer_question(t, qid, args.text, today(), by=by, actor=args.by,
                                           decision=not args.no_decision, waiting_after=waiting,
                                           via=args.via, waiting_always=args.waiting is not None),
        f"{task_id}: {qid} answered by {by}.", f"{task_id} {qid} answered ({by})")


def cmd_decide(config: dict, args) -> int:
    task_id = args.id.upper()
    if OWNER_DECISION_TEXT.match(args.text):
        raise CliError(f"ownership is the owner header field; use: tb set {task_id} owner=<name> "
                       "[--decided-by <current owner>] (it writes the decision line)")
    by = person_or_role(config, args.decided_by, "--decided-by")
    return edit_task(config, task_id,
                     lambda t: textedit.add_decision(t, by, args.text, today(), args.by),
                     f"{task_id}: decision by {by} recorded.", f"{task_id} decision ({by})")


def read_local(path: str) -> dict:
    """The checkout's local.json as an object ({} when missing or unreadable: a new file starts)."""
    try:
        with open(path, encoding="utf-8") as f:
            local = json.load(f)
    except (OSError, ValueError):
        return {}
    return local if isinstance(local, dict) else {}


def cmd_me(config: dict, args) -> int:
    """
    Print or set the person working in this checkout, its board commits opt-in and its role (local.json next to
    board.json, never versioned). The other keys of local.json (private sources, the reload list) are kept.
    """
    path = local_path_of(config)
    people = config.get("people", [])
    if args.name is None and args.board_commits is None and args.role is None:
        try:
            with open(path, encoding="utf-8") as f:
                local = json.load(f)
            me = validate_local(local, people)
        except FileNotFoundError:
            local, me = {}, None
        except (OSError, ValueError) as exc:
            raise CliError(f"{path}: {exc}") from exc
        if me is None:
            print(f"not set (run: tb me <name>, one of {', '.join(people) or 'none configured in board.json'})")
            return 1
        print(me)
        if local.get("board_commits") is True:
            print("board commits on")
        if local.get("role") == "supervisor":
            print("role supervisor")
        return 0
    local = read_local(path)
    if args.name is not None:
        if args.name not in people:
            raise CliError(f"{args.name!r} is not in board.json people ({', '.join(people) or 'none configured'})")
        local["me"] = args.name
    elif local.get("me") not in people:
        raise CliError("set the person first: tb me <name> --board-commits on|off / --role supervisor|none")
    if args.board_commits is not None:
        local["board_commits"] = args.board_commits == "on"
    if args.role == "none":
        local.pop("role", None)
    elif args.role is not None:
        local["role"] = args.role
    temp = path + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(local, indent=2) + "\n")
        os.replace(temp, path)
    except OSError as exc:
        raise CliError(f"Cannot write {path}: {exc}") from exc
    commits = " (board commits on)" if local.get("board_commits") is True else ""
    role = " (role supervisor)" if local.get("role") == "supervisor" else ""
    print(f"me = {local['me']}{commits}{role} ({rel(config, path)}, not versioned)")
    return 0


def cmd_set(config: dict, args) -> int:
    task_id = args.id.upper()
    values = {}
    raw_values = {}
    keys = settable(config)
    review = review_field(config)
    for pair in args.pairs:
        key, sep, raw = pair.partition("=")
        key = key.strip()
        if sep and key in SETTABLE and key not in keys:
            raise CliError(f"{key}= is the review field of another version control; this board's vcs is "
                           f"{vcs_of(config)}, its review field is {review.name}=")
        if not sep or key not in keys:
            raise CliError(f"expected key=value with key one of {', '.join(keys)}, got {pair!r}")
        raw_values[key] = raw
        values[key] = None if key == "owner" else parse_value(key, raw, review)
    if "owner" in values:
        if len(values) > 1:
            raise CliError("owner= can't be combined with other keys (a transfer is a decision of its own)")
        return set_owner(config, task_id, owner_value(config, raw_values["owner"]), args)
    if args.decided_by is not None or args.force or args.reason is not None:
        raise CliError("--decided-by, --force and --reason only apply to owner=")
    if "plan" in values and values["plan"] and not os.path.isfile(
            os.path.join(config["repo_root_path"], values["plan"])):
        raise CliError(f"plan {values['plan']} does not exist (path relative to the repo root)")
    known = all_ids(config)
    for blocker in values.get("blocked_by") or []:
        if blocker not in known:
            raise CliError(f"blocked_by: unknown task {blocker}")
    return edit_task(config, task_id, lambda t: textedit.set_fields(t, values, today(), args.by),
                     f"{task_id}: set {', '.join(values)}.", f"{task_id} set {', '.join(values)}")


def set_owner(config: dict, task_id: str, owner: str | None, args) -> int:
    """
    `tb set <id> owner=<name>`: header, Decisions and Log in one write. With strict ownership (board.json
    `ownership`) a transfer by the current owner (--decided-by, default `tb me`); --force --reason lets someone
    else transfer it (e.g. for a dev who left). With open ownership anyone sets the owner (--decided-by, default
    `tb me`), the decision line says who did (`set by <who>, from <old>`), and --force is not needed.
    """
    default = config.get("default_owner")
    strict = strict_ownership(config)
    if args.force and not args.reason:
        raise CliError("--force needs a --reason")
    if not strict and (args.force or args.reason is not None):
        raise CliError("--force and --reason are for strict ownership; with ownership \"open\" anyone sets the "
                       "owner (tb set <id> owner=<name> [--decided-by <who>])")
    source, state, name = locate(config, task_id)
    _, current = read_task(source, state, name)
    if "owner" not in current["header"]:
        raise CliError(f"{task_id} has no owner field yet; run: tb migrate-owner")
    new = owner or default
    if effective_owner(current["header"], default) == new:
        print(f"{task_id}: owner is already {new or 'null'}; nothing changed.")
        return 0
    giver = person(config, args.decided_by, "--decided-by")
    outcome = {}

    def edit(text: str) -> str:
        old = effective_owner(parse_task(text, state, name, "")["header"], default)
        forced = None
        if strict and old is not None and giver != old:
            if not args.force:
                raise CliError(f"{task_id} is owned by {old}; only {old} can transfer it (--decided-by {old}), "
                               "or --force --reason \"...\"")
            forced = args.reason
        outcome["old"] = old
        return textedit.set_owner(text, owner, giver, today(), args.by, default, forced=forced,
                                  transfer=strict)
    problems = apply_edit(source, state, name, None, edit, config["main_branch"], schema_of(config),
                          config["repo_root_path"], vcs=vcs_of(config))
    return report_edit(config, source, state, name,
                       f"{task_id}: owner {outcome.get('old') or 'null'} → {new or 'null'} (decided by {giver}).",
                       f"{task_id} owner {new or 'null'}", problems)


def cmd_migrate_owner(config: dict, args) -> int:
    """
    One-off format conversion: give every task file without an `owner` header line one (see
    textedit.migrate_owner). Idempotent; --dry-run writes nothing. No Log line, no `updated` change.
    """
    default = config.get("default_owner")
    people = config.get("people", [])
    changed = kept = 0
    notes: list[str] = []
    for source in config["sources"]:
        if not source["editable"]:
            continue
        if not args.dry_run:
            guard(config, source)
        with task_write_lock():
            for state in STATES:
                folder = os.path.join(source["root_path"], state)
                if not os.path.isdir(folder):
                    continue
                for file_name in sorted(os.listdir(folder)):
                    path = os.path.join(folder, file_name)
                    if not FILE_PATTERN.match(file_name) or not os.path.isfile(path):
                        continue
                    shown = rel(config, path)
                    with open(path, "rb") as f:
                        data = f.read()
                    try:
                        text = data.decode("utf-8")
                        new_text, value = textedit.migrate_owner(text, default)
                    except (UnicodeDecodeError, EditError) as exc:
                        notes.append(f"{shown}: skipped ({exc})")
                        continue
                    if value is not None and value not in people:
                        fix = " --force --reason \"...\"" if strict_ownership(config) else ""
                        notes.append(f"{shown}: owner {value} is not in board.json people "
                                     f"(fix: tb set <id> owner=<name>{fix})")
                    if new_text == text:
                        kept += 1
                        task = parse_task(text, state, file_name, shown)
                        found, decided = latest_owner_decision(task["sections"].get("Decisions", ""))
                        effective = effective_owner(task["header"], default)
                        if found and decided != effective:
                            notes.append(f"{shown}: Decisions name owner {decided or 'null'}, header owner is "
                                         f"{effective or 'null'} (left as is)")
                        continue
                    changed += 1
                    print(f"{'would set' if args.dry_run else 'set'} owner: {value or 'null'}  {shown}")
                    if not args.dry_run:
                        atomic_write(folder, path, new_text.encode("utf-8"), content_hash(data))
    for note in notes:
        print(f"  note: {note}", file=sys.stderr)
    verb = "would get" if args.dry_run else "got"
    print(f"{changed} file(s) {verb} an owner line, {kept} already had one"
          + (" (dry run, nothing written)." if args.dry_run else "."))
    if changed and not args.dry_run:
        print("commit: tasks: owner header migration")
    return 0


def cmd_section(config: dict, args) -> int:
    task_id = args.id.upper()
    name = args.name.capitalize()
    if name not in EDITABLE_SECTIONS:
        raise CliError(f"only {', '.join(EDITABLE_SECTIONS)} can be rewritten; Questions, Decisions and Log "
                       "change through ask/answer/decide/log")
    body = read_text_arg(args.text, args.file)
    if re.search(r"^## ", body, re.MULTILINE):
        raise CliError("the text must not contain '## ' headings (use ### inside a section)")
    return edit_task(config, task_id, lambda t: textedit.set_section(t, name, body, today(), args.by),
                     f"{task_id}: {name} rewritten.", f"{task_id} {name}")


def cmd_next_plan(config: dict, args) -> int:
    plans = os.path.join(config["repo_root_path"], config["plans_dir"])
    stamp = date.today().strftime("%y%m")
    highest = 0
    if os.path.isdir(plans):
        for entry in os.listdir(plans):
            m = re.match(rf"^{stamp}-(\d+)-", entry)
            if m:
                highest = max(highest, int(m.group(1)))
    title = "-".join(w.capitalize() for w in re.findall(r"[A-Za-z0-9]+", args.title)) or "Plan"
    print(rel(config, os.path.join(plans, f"{stamp}-{highest + 1:02d}-{title}.md")))
    return 0


def port_problem(host: str, port: int) -> str | None:
    """Why the board can't listen on host:port (e.g. another board runs there), or None."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError as exc:
            return (f"{host}:{port} is not free ({exc}). Another task board (e.g. a coordinator's or the "
                    f"supervisor's on this machine) or another program is probably listening there. Use another "
                    f"port: tb serve --port N (tb watch --port N), or set \"port\" in board.json. An agent never "
                    f"stops what holds the port; the user does ({pid_hint(port)}).")
    return None


def pid_hint(port: int) -> str:
    """How to see which program listens on port (listeners only), to tell the user: an agent never stops it."""
    if os.name == "nt":
        return f"to see which program it is: netstat -ano | findstr LISTENING | findstr :{port}"
    return f"to see which program it is: lsof -iTCP:{port} -sTCP:LISTEN"


QUIET_PATHS = ("/api/fingerprint", "/api/update", "/static/", "/brand/")


def quiet_handler_class():
    """The request handler of the board: werkzeug's, minus the log line of successful routine polls."""
    from werkzeug.serving import WSGIRequestHandler

    class QuietHandler(WSGIRequestHandler):
        def log_request(self, code="-", size="-"):
            path = (self.path or "").split("?", 1)[0]
            if str(code)[:1] == "2" or str(code) == "304":
                if any(path == q or (q.endswith("/") and path.startswith(q)) for q in QUIET_PATHS):
                    return
            super().log_request(code, size)

    return QuietHandler


def run_board(app, host: str, port: int, activity=None, idle_seconds: float = 0.0) -> None:
    """Serve app until it is stopped (Ctrl+C, or the idle exit when idle_seconds > 0)."""
    from werkzeug.serving import make_server

    from .idle import start_idle_thread
    from .store import _WRITE_LOCK
    try:
        server = make_server(host, port, app, threaded=True, request_handler=quiet_handler_class())
    except SystemExit as exc:  # werkzeug reports a failed bind on stderr and exits
        raise OSError(f"could not listen ({exc})") from exc
    if idle_seconds:
        start_idle_thread(activity, idle_seconds, _WRITE_LOCK, server.shutdown)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def cmd_serve(config: dict, args) -> int:
    try:
        from .web.app import create_app
    except ImportError as exc:
        print(f"The web board needs Flask (pip install -r .claude/board/requirements.txt): {exc}",
              file=sys.stderr)
        return 1
    from .idle import Activity, describe, idle_limit_seconds
    from .store import _WRITE_LOCK
    from .update import Updater, serve_updates
    interval = 0 if args.no_update else config["watch"]["update_seconds"]
    updater = Updater(config, interval) if interval else None
    activity = Activity()
    idle_seconds = idle_limit_seconds(args.idle_exit or 0)
    commits = bool(config.get("board_commits")) and not args.no_commit
    app = create_app(config, updater=updater, activity=activity, commits=commits)
    vcs = backend(config)
    # Where the server binds: `host`, or every interface when local.json's allowed_hosts opens it to the network.
    listen = listen_host(config)
    network = ", ".join(f"http://{f'[{h}]' if ':' in h else h}:{config['port']}/" for h in config["allowed_hosts"])
    print(f"Task board on http://{config['host']}:{config['port']}/ "
          f"({', '.join(s['name'] for s in config['sources'])})"
          + (f"; on the network (no authentication) as {network}" if network else "")
          + (f"; {vcs.update_description(config, interval)}" if updater
             else f"; no automatic {vcs.name} update")
          + (f"; stops after {describe(idle_seconds)} without a request" if idle_seconds else "")
          + ("; commits board answers and notes" if commits else ""), flush=True)
    # Start (and update) only once it is clear the board can run here (the port is free).
    problem = port_problem(listen, config["port"])
    if problem:
        print(f"Cannot start the server: {problem}", file=sys.stderr)
        return 1
    if updater:
        threading.Thread(target=serve_updates, args=(updater, _WRITE_LOCK), name="periodic-update",
                         daemon=True).start()
    try:
        run_board(app, listen, config["port"], activity, idle_seconds)
    except OSError as exc:
        print(f"Cannot start the server on {listen}:{config['port']}: {exc}. Use another port: tb serve --port N, "
              f"or set \"port\" in board.json. An agent never stops what holds the port; the user does "
              f"({pid_hint(config['port'])}).", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


def done_paths(config: dict) -> list[str]:
    """The repo-relative paths `tb done` commits: the update paths, plus the handover file when it lies outside
    them."""
    paths = list(config["watch"]["update_paths"])
    handover = config.get("handover")
    if handover:
        path = handover["path"].replace("\\", "/").strip("/")
        if not any(path == p or path.startswith(p + "/") for p in paths):
            paths.append(path)
    return paths


def done_message(message: str) -> str:
    """The commit message with the `tasks: ` prefix (kept when already there)."""
    text = textedit.clean_input(message, "message", 500)
    return text if re.match(r"^tasks:\s", text) else f"tasks: {text}"


def cmd_done(config: dict, args) -> int:
    """
    The supervisor's end of a wake: the check (any problem: printed, exit 1, nothing committed), then one commit
    of the task files (done_paths) through the backend, pushed with git unless --no-push. Refused outside a
    checkout of the main line like every write.
    """
    for source in config["sources"]:
        if source["editable"]:
            guard(config, source)
    message = done_message(args.message)
    boards, problems = check_all(config)
    for w in board_warnings(config, boards):
        print(f"warning: {w}")
    if problems:
        print(f"{len(problems)} problem(s), nothing committed:", file=sys.stderr)
        for p in problems:
            print(f"  {p}", file=sys.stderr)
        return 1
    vcs = backend(config)
    if not vcs.available():
        raise CliError(f"{vcs.name} is not on PATH; commit the task files by hand")
    paths = done_paths(config)
    with task_write_lock():  # no periodic update between the add and the commit
        revision, note, error = vcs.commit_paths(config, paths, message, push=not args.no_push)
    if revision is None and not error:
        print(f"nothing to commit under {', '.join(paths)}")
        return 0
    if revision is None:
        raise CliError(error)
    shown = vcs.format_revision(revision)
    if error:
        print(f"committed {shown} ({message}); {error}", file=sys.stderr)
        return 1
    print(f"committed {shown} ({message})" + (f"; {note}" if note else ""))
    return 0


def cmd_watch(config: dict, args) -> int:
    from .session import SessionGuard, ancestors
    from .watch import watch
    person = args.for_person
    if person is not None and person not in config.get("people", []):
        print(f"error: --for {person!r} is not in board.json people "
              f"({', '.join(config.get('people', [])) or 'none configured'})", file=sys.stderr)
        return 2
    update_seconds = None
    if args.update_seconds is not None:
        update_seconds = check_update_seconds(args.update_seconds, "--update-seconds")
    hold_seconds = None
    if args.hold is not None:
        hold_seconds = check_hold_seconds(args.hold, "--hold")
    session_guard = None
    if not args.once and not args.no_parent_check:
        chain = ancestors()
        if chain:
            session_guard = SessionGuard(chain)
        else:
            print("note: the parent processes could not be determined; the watcher won't stop with its session",
                  flush=True)
    return watch(config, start_server=not args.no_server, quiet_seconds=args.quiet, once=args.once,
                 update=not args.no_update, update_seconds=update_seconds, guard=session_guard, person=person,
                 hold_seconds=hold_seconds)


def _resource(config: dict, name: str) -> dict:
    resources = config["resources"]
    if name not in resources:
        known = ", ".join(sorted(resources)) or "none configured"
        raise CliError(f"{name!r} is not a resource of this board ({known}); resources are listed in board.json "
                       "under \"resources\"")
    return resources[name]


def cmd_run(config: dict, args) -> int:
    """
    Run a heavy command in a slot of its resource (slots.py): the command's own exit code, or slots.BUSY_EXIT
    when no slot is free, others wait in the queue or the machine has too little free memory (nothing was run
    then). With --wait it queues for the slot instead (the projects of the machine take turns, inside a project
    first come, first served), until --timeout seconds have passed (then BUSY_EXIT). The run is recorded in the
    machine's ledger with the revision it ran on.
    """
    resource = _resource(config, args.name)
    # argparse keeps or drops the separating '--' depending on the Python version
    words = args.command[1:] if args.command[:1] == ["--"] else args.command
    if words and words[0].startswith("-"):
        raise CliError(f"tb run [--by WHO] {args.name} [-- <command>]: options go before the resource, the "
                       f"command after '--' (got {' '.join(words)!r})")
    if words:
        command, shell, shown = words, False, " ".join(words)
        custom = True  # any '--' command is a run of its own, even when it spells the configured one
    elif resource["command"]:
        command, shell, shown = resource["command"], True, resource["command"]
        custom = False
    else:
        raise CliError(f"resources.{args.name} has no command in board.json: give one after '--' "
                       f"(tb run {args.name} -- <command>)")
    if args.timeout is not None and (not args.wait or args.timeout < 0):
        raise CliError("--timeout goes with --wait and is a number of seconds of at least 0")
    again = ("Run it as tb run --wait to queue for the slot, or the same command again later (tb slots shows "
             "the state).")
    try:
        folder = slots.slots_dir()
        slots.ensure_folder(folder)
        count, floor, _own = slots.limits(resource, args.name, folder)
        cwd = os.getcwd()
        by = args.by or os.path.basename(cwd) or "someone"
        # whose turn it is: the project as the ledger names it (shared by its worktrees), else this folder
        project = backend(config).work_state(cwd).get("project") or cwd
        info = {"by": by, "pid": os.getpid(), "started": time.time(), "cwd": cwd, "command": shown,
                "project": project}
        waiting: list = []
        if args.wait:
            waited = time.monotonic()
            slot = slots.acquire_in_turn(
                args.name, count, folder, info, floor, args.timeout,
                lambda reason: print(f"WAITING for {args.name}: {reason or 'next in turn'}.", flush=True))
            if slot is None:
                print(f"BUSY: waited {int(time.monotonic() - waited)} s (--timeout) for {args.name}. Nothing was "
                      f"run.", flush=True)
                return slots.BUSY_EXIT
        else:
            waiting = slots.in_turn(args.name, count, folder)
            slot = None if waiting else slots.acquire(args.name, count, folder, info)
    except slots.SlotsError as exc:
        raise CliError(str(exc)) from exc
    if slot is None:
        if waiting:
            print(f"BUSY: {len(waiting)} waiting for {args.name} in the queue (tb run --wait), next "
                  f"{slots.describe_holder(waiting[0][1])}. Nothing was run. {again}", flush=True)
            return slots.BUSY_EXIT
        held = [slots.describe_holder(note) for note in slots.holders(args.name, count, folder) if note is not None]
        print(f"BUSY: {args.name} {count}/{count} in use, held by {'; '.join(held) or 'another process'}. Nothing "
              f"was run. {again}", flush=True)
        return slots.BUSY_EXIT
    started = info["started"]
    try:
        free = slots.free_memory_mb() if floor and not args.wait else None
        if free is not None and free < floor:
            print(f"BUSY: {free} MB of memory are free, {args.name} starts only with {floor} MB or more. Nothing "
                  f"was run. {again}", flush=True)
            return slots.BUSY_EXIT
        if not args.wait:  # a waiter noted its turn when it took the slot
            slots.record_turn(folder, args.name, project, started)
        state = backend(config).work_state(cwd)
        sys.stdout.flush()
        try:
            code = slots.run_command(command, shell, slot)
        except OSError as exc:
            raise CliError(f"cannot start the command: {exc}") from exc
    finally:
        slots.release(slot)
    ended = time.time()
    slots.record_run(folder, {"resource": args.name, "command": shown, "custom": custom, "exit": code,
                              "started": started,
                              "ended": ended, "seconds": round(ended - started, 1), "by": by, "cwd": cwd,
                              "project": state.get("project"), "head": state.get("head"),
                              "dirty": state.get("dirty")})
    seconds = int(ended - started)
    tree = {True: ", with uncommitted changes", False: ", clean"}.get(state.get("dirty"), "")
    print(f"tb run {args.name}: exit {code} after {seconds // 60}m{seconds % 60:02d}s on "
          f"{state.get('head') or 'no revision'}{tree}; recorded (tb runs {args.name}).", file=sys.stderr)
    return code


def cmd_slots(config: dict, args) -> int:
    """Print the resources with their slots, who holds each and the free memory; `set` writes this machine's
    own number of slots and memory floor of a resource."""
    try:
        folder = slots.slots_dir()
        if args.action == "set":
            if not args.name:
                raise CliError("tb slots set <resource> [--slots N] [--min-free-mb MB] [--clear]")
            if args.slots is None and args.min_free_mb is None and not args.clear:
                raise CliError("give --slots, --min-free-mb or --clear")
            _resource(config, args.name)
            try:
                entry = slots.set_machine(folder, args.name, args.slots, args.min_free_mb, args.clear)
            except (ValueError, OSError) as exc:
                raise CliError(str(exc)) from exc
            print(f"{args.name} on this machine: " + (", ".join(f"{k} {v}" for k, v in sorted(entry.items()))
                                                     or "the values of board.json")
                  + f" ({os.path.join(folder, slots.MACHINE_FILE)})")
            return 0
        if args.name or args.slots is not None or args.min_free_mb is not None or args.clear:
            raise CliError("tb slots takes no arguments; to change a resource: tb slots set <resource> ...")
        if not config["resources"]:
            print("No resources: board.json has no \"resources\" (the commands that are heavy on the machine).")
            return 0
        free = slots.free_memory_mb()
        for name in sorted(config["resources"]):
            count, floor, own = slots.limits(config["resources"][name], name, folder)
            held = slots.holders(name, count, folder)
            used = sum(1 for info in held if info is not None)
            notes = ["this machine's value" if own else "board.json"]
            if floor:
                notes.append(f"starts with {floor} MB free or more")
            print(f"{name}: {used}/{count} in use ({'; '.join(notes)})")
            for number, info in enumerate(held, 1):
                if info is not None:
                    print(f"  slot {number}: {slots.describe_holder(info)}")
            for number, (_key, info) in enumerate(slots.in_turn(name, count, folder), 1):
                print(f"  waiting {number}: {slots.describe_holder(info)}")
        print(f"Free memory: {f'{free} MB' if free is not None else 'unknown on this system'}. "
              f"Slots folder: {folder}")
    except slots.SlotsError as exc:
        raise CliError(str(exc)) from exc
    return 0


def cmd_runs(config: dict, args) -> int:
    """
    Print the recorded runs of this repository (newest first). With --head: exit 0 when the resource passed on
    that revision with a clean tree (a reviewer then need not run it again), else exit 1.
    """
    if args.name:
        _resource(config, args.name)
    if args.head and not args.name:
        raise CliError("--head needs the resource: tb runs <resource> --head <revision>")
    project = backend(config).work_state(os.getcwd()).get("project")
    runs = [r for r in slots.read_runs(slots.slots_dir())
            if (args.all or project is None or r.get("project") == project)
            and (not args.name or r.get("resource") == args.name)]

    def other(run):
        return project is not None and run.get("project") != project

    def configured_of(run):
        # another repository's run is never judged by this repository's command (its own `custom` field counts)
        known = config["resources"].get(run.get("resource"))
        return (known["command"] or "") if known and not other(run) else None

    if args.head:
        on_head = [r for r in runs if slots.head_matches(r.get("head"), args.head)]
        good = [r for r in on_head if r.get("exit") == 0 and r.get("dirty") is False
                and not slots.is_custom(r, configured_of(r))]
        for run in reversed(on_head[-args.last:]):
            print(slots.describe_run(run, configured_of(run), other(run)))
        if good:
            print(f"{args.name} passed on {args.head} with a clean tree.")
            return 0
        print(f"No run of {args.name} that passed on {args.head} with a clean tree is recorded on this machine "
              f"(a run of a command of its own, tb run {args.name} -- <command>, does not count).")
        return 1
    if not runs:
        print("No runs recorded" + (f" for {args.name}" if args.name else "") + " on this machine.")
        return 0
    for run in reversed(runs[-args.last:]):
        print(slots.describe_run(run, configured_of(run), other(run)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tb", description="Task board: list, check and change task files (AI/Tasks/README.md).")
    parser.add_argument("--config", help="board config (default: .claude/board/board.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    def by(p, default="supervisor"):
        p.add_argument("--by", default=default, help=f"who makes the change, for the Log line (default {default})")

    p = sub.add_parser("board", help="list the tasks per state and run the check; a long state is cut short and "
                                     "the final states print their count (--all, --state for more)")
    p.add_argument("--source")
    owned = p.add_mutually_exclusive_group()
    owned.add_argument("--owner", help="only the tasks this person owns (null tasks count for default_owner)")
    owned.add_argument("--mine", action="store_true", help="only the tasks of this checkout's person (tb me)")
    shown = p.add_mutually_exclusive_group()
    shown.add_argument("--all", action="store_true", help="every task of every state")
    shown.add_argument("--state", action="append", metavar="STATE",
                       help="only this state, in full (name or number; may be given several times)")
    p.add_argument("--limit", type=int, default=BOARD_STATE_LIMIT, metavar="N",
                   help=f"tasks a state lists before it says how many more it has (default {BOARD_STATE_LIMIT}; "
                        "0: no limit; tasks waiting on someone are always listed)")
    p.set_defaults(func=cmd_board)
    p = sub.add_parser("find", help="the tasks whose id, title or text holds every word, in every state")
    p.add_argument("words", nargs="+", help="every word must occur, as part of a word, in any case")
    p.add_argument("--state", action="append", metavar="STATE", help="only in this state (may be given several times)")
    p.add_argument("--source")
    p.add_argument("--limit", type=int, default=FIND_LIMIT, metavar="N",
                   help=f"matches printed (default {FIND_LIMIT}; 0: all)")
    p.set_defaults(func=cmd_find)
    p = sub.add_parser("check", help="consistency check only (exit 1 on problems)")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("show", help="one task: state, header, open questions, last log lines, next states")
    p.add_argument("id")
    p.add_argument("questions", nargs="*", metavar="Q<n>",
                   help="print these questions in full instead, from the task file or its folded history")
    p.add_argument("--log-lines", type=int, default=5)
    p.add_argument("--full", action="store_true", help="also print the whole file")
    p.set_defaults(func=cmd_show)
    p = sub.add_parser("next-id", help="the id the next new task gets")
    p.add_argument("--source")
    p.set_defaults(func=cmd_next_id)
    p = sub.add_parser("next-plan", help="the path for a new plan (<plans_dir>/<YYMM>-<NN>-<Title>.md)")
    p.add_argument("title")
    p.set_defaults(func=cmd_next_plan)

    p = sub.add_parser("new", help="create a task with the next id")
    p.add_argument("--title", required=True)
    p.add_argument("--type", required=True)
    p.add_argument("--priority", required=True, choices=["high", "medium", "low"])
    p.add_argument("--problem", help="text of the Problem section")
    p.add_argument("--problem-file", help="read the Problem section from a file ('-' = stdin)")
    p.add_argument("--state", default="00-Conception", help="00-Conception (default) or 01-Refinement")
    p.add_argument("--slug", help="file name slug (default: from the title)")
    p.add_argument("--source", help="source name (default: the first source)")
    p.add_argument("--owner", help="a person from board.json people (default: null = default_owner)")
    p.add_argument("--external-ticket", help="the ticket of another system this task belongs to: its key "
                                             "(PROJ-123) or its web address")
    by(p)
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("move", help="move a task to another state (checks the flow, logs, moves the file with "
                                    "the version control)")
    p.add_argument("id")
    p.add_argument("state", help="target state: 02-Ready, 02, 2 or ready")
    p.add_argument("--reason", help="why; required for backward moves, 08-Dropped and landing a branch")
    p.add_argument("--branch", help="set branch (needed for 03-Implementation)")
    p.add_argument("--pr", help="git boards: set the pull request number handed to review (needed for "
                                "04-CodeReview)")
    p.add_argument("--rev", help="svn boards: set the branch revision handed to review (needed for 04-CodeReview)")
    p.add_argument("--tokens", help="agent token counts, logged at 07-Done")
    p.add_argument("--ask", metavar="QUESTION", help="into 05-UserReview: add this open question for the user "
                                                     "with the move (the way to ask the user about a task in "
                                                     "03-Implementation or 04-CodeReview)")
    p.add_argument("--to", help="with --ask: a person (board.json people); the question is prefixed '@<name>: '")
    p.add_argument("--force", action="store_true", help="move despite failed preconditions (logged)")
    by(p)
    p.set_defaults(func=cmd_move)

    p = sub.add_parser("log", help="append a Log line")
    p.add_argument("id")
    p.add_argument("text")
    by(p)
    p.set_defaults(func=cmd_log)

    p = sub.add_parser("fold", help="move a task's answered questions and older Log lines into its history file "
                                    "(AI/Tasks/History/<id>.md), word for word; refused in 03-Implementation and "
                                    "04-CodeReview")
    p.add_argument("id", nargs="?")
    p.add_argument("--all", action="store_true", help="every task the check names as carrying too much closed "
                                                      "history (fold.warn_chars)")
    p.add_argument("--keep-log", type=int, metavar="N", help="the Log lines that stay in the task file "
                                                             "(default: fold.keep_log, 20)")
    by(p)
    p.set_defaults(func=cmd_fold)

    p = sub.add_parser("ask", help="add an open question (next Q number); for the user sets waiting_on user "
                                   "(refused in 03-Implementation and 04-CodeReview: move ... userreview --ask)")
    p.add_argument("id")
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--for", dest="for_role", help="the role that must answer: user, supervisor, ...")
    who.add_argument("--to", help="a person (board.json people): same as --for user with the text "
                                  "prefixed '@<name>: '")
    p.add_argument("text")
    by(p)
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("answer", help="record the answer to an open question (+ Decisions line)")
    p.add_argument("id")
    p.add_argument("question", help="Q1, Q2, ...")
    p.add_argument("text")
    p.add_argument("--answered-by", help="who answered: a person or a role (required with strict ownership; "
                                         "default tb me, else user, with open ownership); anyone may answer "
                                         "any open question")
    p.add_argument("--via", help="where the answer came from, e.g. chat")
    p.add_argument("--no-decision", action="store_true", help="don't add a Decisions line")
    p.add_argument("--waiting", help="waiting_on afterwards when no user question is left (default: null if it "
                                     "was user, else unchanged)")
    by(p)
    p.set_defaults(func=cmd_answer)

    p = sub.add_parser("decide", help="record a decision")
    p.add_argument("id")
    p.add_argument("text")
    p.add_argument("--decided-by", help="who decided: a person or a role (required with strict ownership; "
                                        "default tb me, else user, with open ownership)")
    by(p)
    p.set_defaults(func=cmd_decide)

    p = sub.add_parser("set", help="set header fields: key=value ... (" + ", ".join(BASE_SETTABLE)
                                   + ", pr on git boards, rev on svn boards, "
                                   + ", ".join(OPTIONAL_SETTABLE) + "); owner= alone sets the owner and "
                                   "records the decision")
    p.add_argument("id")
    p.add_argument("pairs", nargs="+")
    p.add_argument("--decided-by", help="owner= only: who gives the task away (default: tb me); the current "
                                        "owner with strict ownership, anyone with open ownership")
    p.add_argument("--force", action="store_true", help="owner= only, strict ownership: transfer although "
                                                        "--decided-by is not the current owner (needs --reason, "
                                                        "recorded)")
    p.add_argument("--reason", help="owner= only: why --force")
    by(p)
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("migrate-owner", help="add the owner header line to task files without one (from the "
                                             "latest owner decision, else null); idempotent")
    p.add_argument("--dry-run", action="store_true", help="only print what would change")
    p.set_defaults(func=cmd_migrate_owner)

    p = sub.add_parser("section", help="rewrite Problem, Approach or Acceptance")
    p.add_argument("id")
    p.add_argument("name")
    p.add_argument("--text")
    p.add_argument("--file", help="read the text from a file ('-' = stdin)")
    by(p)
    p.set_defaults(func=cmd_section)

    p = sub.add_parser("me", help="print or set who works in this checkout (local.json, not versioned)")
    p.add_argument("name", nargs="?", help="a person from board.json people")
    p.add_argument("--board-commits", choices=["on", "off"],
                   help="the web board commits its own answers and notes (coordinator checkouts only, never the "
                        "supervisor's)")
    p.add_argument("--role", choices=["supervisor", "none"],
                   help="supervisor: the reload hook injects the supervisor role into every Claude Code session "
                        "of this checkout, also after /clear (the supervisor's checkout only); none removes it")
    p.set_defaults(func=cmd_me)

    p = sub.add_parser("serve", help="run the local web board (and update the checkout periodically)")
    p.add_argument("--no-update", action="store_true", help="no periodic update (tb watch starts its board so)")
    p.add_argument("--port", type=int, help="listen on this port instead of board.json port")
    p.add_argument("--idle-exit", type=float, metavar="MIN", help="stop after MIN minutes without any request "
                                                                  "(tb watch starts its board so; default: never)")
    p.add_argument("--no-commit", action="store_true", help="never commit board answers and notes, whatever "
                                                            "local.json board_commits says (the supervisor's "
                                                            "watcher starts its board so)")
    p.set_defaults(func=cmd_serve)
    p = sub.add_parser("done", help="the supervisor's end of a wake: run the check (problems: exit 1, nothing "
                                    "committed), then commit the task files (watch.update_paths and the handover "
                                    "file) with the message prefixed 'tasks: ' and push (git)")
    p.add_argument("message", help="the commit message ('tasks: ' is prefixed unless already there)")
    p.add_argument("--no-push", action="store_true", help="git: commit without pushing")
    p.set_defaults(func=cmd_done)
    p = sub.add_parser("watch", help="wait for input for the supervisor (web board, other devs' commits), print "
                                     "it and exit (3: update conflict or repeated failure); with --for <dev>, "
                                     "for a coordinator")
    p.add_argument("--for", dest="for_person", metavar="DEV",
                   help="the coordinator's watcher: wake only for input that concerns this person (board.json "
                        "people); its board commits per local.json")
    p.add_argument("--no-update", action="store_true", help="no periodic update of the checkout")
    p.add_argument("--update-seconds", type=float, help="seconds between updates (default "
                                                        "watch.update_seconds; 0 = off, else at least 10)")
    p.add_argument("--no-server", action="store_true", help="don't start the web board")
    p.add_argument("--port", type=int, help="the board's port instead of board.json port (passed to tb serve)")
    p.add_argument("--quiet", type=float, help="seconds without further input before reporting")
    p.add_argument("--hold", type=int, help="seconds since a batch's first input before reporting (default "
                                            "watch.hold_seconds; 0 = no hold)")
    p.add_argument("--once", action="store_true", help="report pending input once and exit (no waiting)")
    p.add_argument("--no-parent-check", action="store_true", help="keep running when the session (the parent "
                                                                  "processes) that started the watcher ends")
    p.set_defaults(func=cmd_watch)
    p = sub.add_parser("run", help="run a heavy command in a slot of its resource (board.json resources); exit "
                                   f"{slots.BUSY_EXIT} = busy, nothing was run; --wait queues for the slot")
    p.add_argument("--wait", action="store_true", help="queue for the slot and run when it is this one's turn, "
                                                       "instead of a BUSY exit (the projects of the machine take "
                                                       "turns; inside a project first come, first served)")
    p.add_argument("--timeout", type=float, help=f"with --wait: give up after this many seconds of waiting (exit "
                                                 f"{slots.BUSY_EXIT}, nothing was run)")
    p.add_argument("name", help="the resource, e.g. suite")
    p.add_argument("--by", help="who runs it, for the slot's holder and the ledger, e.g. 'executor T012' "
                                "(default: the name of the current folder)")
    p.add_argument("command", nargs=argparse.REMAINDER,
                   help="-- <command> to run instead of the resource's command in board.json")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("slots", help="the resources, who holds their slots and the free memory; 'set' writes "
                                     "this machine's own values")
    p.add_argument("action", nargs="?", choices=["set"])
    p.add_argument("name", nargs="?", help="with set: the resource")
    p.add_argument("--slots", type=int, help="with set: how many of its commands run at once on this machine")
    p.add_argument("--min-free-mb", type=int, help="with set: the free memory a run needs to start (0 = none)")
    p.add_argument("--clear", action="store_true", help="with set: back to the values of board.json")
    p.set_defaults(func=cmd_slots)
    p = sub.add_parser("runs", help="the recorded runs of tb run; with --head, exit 0 when the resource passed "
                                    "on that revision with a clean tree")
    p.add_argument("name", nargs="?", help="only this resource")
    p.add_argument("--head", help="the revision (a commit hash or at least 7 of its first characters; an svn "
                                  "revision number)")
    p.add_argument("--last", type=int, default=10, help="how many runs to print (default 10)")
    p.add_argument("--all", action="store_true", help="the runs of every repository on this machine")
    p.set_defaults(func=cmd_runs)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        if "(board)" in (getattr(args, "by", None) or ""):
            raise CliError("--by must not contain '(board)': that marks input through the web board, "
                           "which wakes the watcher")
        config = load_board_config(args.config, with_local=args.func is not cmd_me)
        if getattr(args, "port", None) is not None:
            if not 1 <= args.port <= 65535:
                raise CliError(f"--port must be a number from 1 to 65535, got {args.port}")
            config["port"] = args.port
            config["port_override"] = True
        if getattr(args, "idle_exit", None) is not None:
            check_idle_minutes(args.idle_exit, "--idle-exit")
        return args.func(config, args)
    except (BoardConfigError, CliError, EditError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2 if isinstance(exc, BoardConfigError) else 1
