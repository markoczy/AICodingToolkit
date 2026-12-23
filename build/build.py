#!/usr/bin/env python3
"""
Build a project-specific AI coding harness from the templates in `template/`.

    python build/build.py --answers answers.json --out <dir> [--zip <file.zip>] [--force]
    python build/build.py --questions              # the question schema (JSON) the setup skill asks from
    python build/build.py --example git|svn        # example answers to start from
    python build/build.py --check answers.json     # validate answers, print the derived context, build nothing
    python build/build.py --upgrade <project> [--answers answers.json] [--apply]
                                                   # bring a built harness to this version (a report without --apply)
    python build/build.py --expert <name> --project <project> --home <folder> --clone <folder> [--python <cmd>]
                                                   # write the home of one of the project's experts (`expert/`)

Standard library only, Python 3.10+.

Template syntax (rendered files only, see RENDER_SUFFIXES / RENDER_NAMES):

    {{name}}                      a value from the derived context (unknown names are an error)
    {{#if expr}} ... {{/if}}      a block kept only when `expr` is true; `expr` is a Python boolean expression
    {{#if expr}} ... {{else}} ... {{/if}}   over the context's flags (`svn`, `git and multiuser`, `not analyst`)

A block tag alone on its line takes the whole line with it, so templates stay readable. Tags may also sit inline
(`merged {{#if git}}PR #<n>{{else}}r<n>{{/if}}`). Blocks nest. Every other file is copied verbatim.

Which files go into a build is decided by PATH_CONDITIONS (glob -> expression); a path without a rule is always
included. Empty directories are kept.
"""
from __future__ import annotations

import argparse
import colorsys
import fnmatch
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT / "template"
EXPERT_DIR = ROOT / "expert"           # the home of an expert session: own.md once, home.md as a replaceable block
QUESTIONS_FILE = Path(__file__).resolve().parent / "questions.json"
VERSION_FILE = ROOT / "VERSION"
CHANGELOG_FILE = ROOT / "CHANGELOG.md"
MANIFEST = ".claude/harness.json"      # in every build: the toolkit version and a hash of each generated file
ANSWERS = "harness-answers.json"
CHANGELOG_OUT = ".claude/harness-changelog.md"   # in every build: CHANGELOG.md, for the project's supervisor
# In every build, copied as they are: a harness is made from the toolkit's files, so the toolkit's license and
# notice go with it (the license requires that; README.md, "License").
LICENSE_OUT = [(ROOT / "LICENSE", ".claude/harness-license.txt"), (ROOT / "NOTICE", ".claude/harness-notice.txt")]
HANDOVER = "AI/SupervisorHandover.md"

# Files that are rendered (template tags replaced). Everything else is copied byte for byte: the board's Python,
# JavaScript and Jinja templates read their configuration from board.json at run time and contain `{{` of their own.
RENDER_SUFFIXES = {".md", ".json", ".css", ".txt", ".gitignore"}
RENDER_NAMES = {"CLAUDE.md", "gitignore", "svn-ignore.txt"}
NEVER_RENDER = {".claude/board/taskboard/web/templates"}  # Jinja templates: `{{ }}` belongs to Flask

# Paths (relative to template/, forward slashes, fnmatch globs) included only when the expression is true.
# A directory rule covers everything below it.
PATH_CONDITIONS = [
    (".claude/svn", "svn"),
    (".claude/svn/**", "svn"),
    (".claude/skills/coordinator", "multiuser"),
    (".claude/skills/coordinator/**", "multiuser"),
    (".claude/agents/analyst.md", "analyst"),
    (".claude/agents/reviewer.md", "review"),
    (".claude/skills/expert-ask", "experts"),
    (".claude/skills/expert-ask/**", "experts"),
    ("harness.gitignore", "git"),
    (".claude/board/gitignore", "git"),
    ("svn-ignore.txt", "svn"),
]

TAG = re.compile(r"\{\{(#if\s+(?P<cond>[^}]+?)|(?P<else>else)|(?P<end>/if)|(?P<var>[A-Za-z_][\w.]*))\}\}")
STANDALONE = re.compile(r"^[ \t]*(\{\{(?:#if\b[^}]*|else|/if)\}\})[ \t]*\r?\n", re.MULTILINE)


class BuildError(Exception):
    pass


# ---------------------------------------------------------------------------------------------------------------
# Template engine


def _parse(text: str, where: str):
    """Parse into a tree: list of str | ("var", name) | ("if", cond, then_nodes, else_nodes)."""
    text = STANDALONE.sub(r"\1", text)
    pos = 0
    stack = [[]]          # node lists being filled
    frames = []           # (cond, then_nodes) for open ifs; the current list is the branch being filled
    in_else = []
    for match in TAG.finditer(text):
        if match.start() > pos:
            stack[-1].append(text[pos:match.start()])
        pos = match.end()
        if match.group("cond") is not None:
            frames.append((match.group("cond").strip(), stack[-1]))
            in_else.append(False)
            stack.append([])
        elif match.group("else") is not None:
            if not frames or in_else[-1]:
                raise BuildError(f"{where}: {{{{else}}}} without an open {{{{#if}}}}")
            then_nodes = stack.pop()
            cond, parent = frames[-1]
            frames[-1] = (cond, parent, then_nodes)  # type: ignore[assignment]
            in_else[-1] = True
            stack.append([])
        elif match.group("end") is not None:
            if not frames:
                raise BuildError(f"{where}: {{{{/if}}}} without an open {{{{#if}}}}")
            branch = stack.pop()
            frame = frames.pop()
            if in_else.pop():
                cond, parent, then_nodes = frame
                parent.append(("if", cond, then_nodes, branch))
            else:
                cond, parent = frame
                parent.append(("if", cond, branch, []))
        else:
            stack[-1].append(("var", match.group("var")))
    if frames:
        raise BuildError(f"{where}: unclosed {{{{#if {frames[-1][0]}}}}}")
    if pos < len(text):
        stack[-1].append(text[pos:])
    return stack[0]


def _evaluate(cond: str, ctx: dict, where: str) -> bool:
    try:
        return bool(eval(cond, {"__builtins__": {}}, ctx))  # noqa: S307 - templates are the toolkit's own files
    except NameError as exc:
        raise BuildError(f"{where}: unknown name in condition {{{{#if {cond}}}}}: {exc}") from exc
    except SyntaxError as exc:
        raise BuildError(f"{where}: bad condition {{{{#if {cond}}}}}: {exc}") from exc


def _render_nodes(nodes, ctx: dict, where: str, out: list) -> None:
    for node in nodes:
        if isinstance(node, str):
            out.append(node)
        elif node[0] == "var":
            name = node[1]
            if name not in ctx:
                raise BuildError(f"{where}: unknown template value {{{{{name}}}}}")
            value = ctx[name]
            out.append(value if isinstance(value, str) else json.dumps(value))
        else:
            _, cond, then_nodes, else_nodes = node
            _render_nodes(then_nodes if _evaluate(cond, ctx, where) else else_nodes, ctx, where, out)


def render(text: str, ctx: dict, where: str = "<text>") -> str:
    out: list = []
    _render_nodes(_parse(text, where), ctx, where, out)
    result = "".join(out)
    if "{{" in result:
        line = result[: result.index("{{")].count("\n") + 1
        raise BuildError(f"{where}:{line}: '{{{{' left in the rendered text")
    return result


# ---------------------------------------------------------------------------------------------------------------
# Questions and answers


def load_questions() -> list:
    with open(QUESTIONS_FILE, encoding="utf-8") as handle:
        return json.load(handle)["questions"]


class _Answers(dict):
    """Answers as an eval namespace: an answer not given yet reads as None."""

    def __missing__(self, key):
        return None


def _applies(question: dict, answers: dict) -> bool:
    when = question.get("when")
    return True if not when else bool(eval(when, {"__builtins__": {}}, _Answers(answers)))  # noqa: S307


def _default(question: dict, answers: dict):
    default = question.get("default")
    if isinstance(default, dict):  # per value of another answer, e.g. main_branch by vcs
        key = default["by"]
        return default["values"].get(str(answers.get(key)), default.get("else"))
    return default


EXPERT_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
EXPERT_FOLDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*")
EXPERT_KEYS = {"name", "domain", "folder"}
# What a task file may name as a role (context(): `roles`); a person on the board must not carry one of them.
ROLE_NAMES = {"user", "supervisor", "executor", "reviewer", "researcher", "analyst"}


def _experts(value, answers: dict) -> tuple:
    """The `experts` answer completed (each entry gets its folder) and the problems found in it."""
    if not isinstance(value, list):
        return value, ["experts: expected a list of {name, domain, folder}"]
    people = [answers.get("user_name")] + list(answers.get("people") or [])
    result, problems, names, folders = [], [], set(), set()
    for index, entry in enumerate(value):
        where = f"experts[{index}]"
        if not isinstance(entry, dict) or set(entry) - EXPERT_KEYS:
            problems.append(f"{where}: expected {{name, domain, folder}}")
            continue
        name, domain = entry.get("name"), entry.get("domain")
        folder = entry.get("folder") or (f"AI/Experts/{name}" if isinstance(name, str) else "")
        if not isinstance(name, str) or not EXPERT_NAME.fullmatch(name):
            problems.append(f"{where}: name must be one word (letters, digits, '-', '_'), got {name!r}")
            continue
        if name in people or name.lower() in ROLE_NAMES or name in names:
            problems.append(f"{where}: the name {name} is taken (a person, a role or another expert)")
        if not isinstance(domain, str) or not domain.strip() or "\n" in domain or "|" in domain or "{{" in domain:
            problems.append(f"{where}: domain must be one line of text without '|'")
            domain = ""
        if not isinstance(folder, str) or not EXPERT_FOLDER.fullmatch(folder) or ".." in folder.split("/"):
            problems.append(f"{where}: folder must be a path inside the repository (letters, digits, '.', '_', "
                            f"'-', '/'), got {folder!r}")
        elif folder in folders:
            problems.append(f"{where}: the folder {folder} belongs to another expert")
        names.add(name)
        folders.add(folder)
        result.append({"name": name, "domain": domain.strip(), "folder": folder})
    return result, problems


def validate(answers: dict) -> dict:
    """Return the answers completed with defaults; raise BuildError on a missing or invalid one."""
    result = dict(answers)
    problems = []
    for question in load_questions():
        qid = question["id"]
        if not _applies(question, result):
            result.pop(qid, None)
            continue
        if qid not in result or result[qid] in (None, ""):
            default = _default(question, result)
            if default is None and question.get("required", True):
                problems.append(f"{qid}: missing ({question['prompt']})")
                continue
            result[qid] = list(default) if isinstance(default, list) else default
        value = result[qid]
        kind = question["type"]
        if kind == "choice":
            allowed = [option["value"] for option in question["options"]]
            if value not in allowed:
                problems.append(f"{qid}: {value!r} is not one of {allowed}")
        elif kind == "bool":
            if isinstance(value, str):
                value = value.strip().lower() in ("y", "yes", "true", "1", "on")
                result[qid] = value
            if not isinstance(value, bool):
                problems.append(f"{qid}: expected true/false")
        elif kind == "int":
            try:
                result[qid] = int(value)
            except (TypeError, ValueError):
                problems.append(f"{qid}: expected a whole number")
            else:
                low, high = question.get("min"), question.get("max")
                if (low is not None and result[qid] < low) or (high is not None and result[qid] > high):
                    problems.append(f"{qid}: {result[qid]} is not between {low} and {high}")
        elif kind == "list":
            if isinstance(value, str):
                value = [item.strip() for item in re.split(r"[,\s]+", value) if item.strip()]
                result[qid] = value
            if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
                problems.append(f"{qid}: expected a list of words")
            elif question.get("pattern") and any(not re.fullmatch(question["pattern"], item) for item in value):
                problems.append(f"{qid}: every entry must match {question['pattern']}")
        elif kind == "experts":
            result[qid], found = _experts(value, result)
            problems += found
        elif kind == "text":
            if not isinstance(value, str):
                problems.append(f"{qid}: expected text")
            elif question.get("pattern") and not re.fullmatch(question["pattern"], value):
                problems.append(f"{qid}: {value!r} must match {question['pattern']}")
    if result.get("mode") == "multi":
        people = result.get("people") or []
        if result.get("user_name") not in people:
            problems.append("user_name must be one of people")
    if problems:
        raise BuildError("invalid answers:\n  " + "\n  ".join(problems))
    return result


# ---------------------------------------------------------------------------------------------------------------
# Derived context


def _hex_to_rgb(value: str) -> tuple:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _rgb_to_hex(rgb: tuple) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02x}" for c in rgb)


def shade(color: str, lightness_delta: float) -> str:
    """The colour with its HLS lightness moved by `lightness_delta` (-1..1), clamped."""
    h, l, s = colorsys.rgb_to_hls(*_hex_to_rgb(color))
    return _rgb_to_hex(colorsys.hls_to_rgb(h, max(0.0, min(1.0, l + lightness_delta)), s))


# The board's derived colours stay readable: text needs this contrast (WCAG 2, level AA for normal text).
MIN_CONTRAST = 4.5
CONTRAST_STEP = 0.01  # how far one step moves a colour's lightness
# The surfaces text stands on, as `web/static/base.css` sets them: --tb-bg (also --tb-art-base), --tb-surface and
# --tb-surface-raised of each theme. A build test compares them with the stylesheet.
SURFACES = {"dark": ("#14151b", "#1d1f27", "#262935"), "light": ("#f4f4f7", "#ffffff", "#efeff4")}
ON_PRIMARY = ("#ffffff", "#1a1a1a")  # the two texts a primary button can carry


def contrast(first: str, second: str) -> float:
    """The WCAG contrast ratio of two colours (1 none .. 21 black on white)."""
    def luminance(color: str) -> float:
        linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in _hex_to_rgb(color)]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def readable(color: str, delta: float, step: float, others: tuple) -> float:
    """The lightness delta, from `delta` on in steps of `step`, at which `color` has MIN_CONTRAST with all `others`.

    `step` points away from the others (positive: lighter), so the search ends at white or black at the latest. A
    colour that is readable at `delta` keeps it: nothing moves that does not have to.
    """
    for _ in range(int(1 / abs(step)) + 2):
        if min(contrast(shade(color, delta), other) for other in others) >= MIN_CONTRAST:
            break
        delta += step
    return delta


def button_delta(primary: str, delta: float) -> tuple:
    """(lightness delta, text) of a primary button: `primary` at `delta`, moved on until a text is readable on it.

    The text is the more readable of the two (when one is readable, the other never is); with neither readable
    (a mid-tone) the background moves away from the better one.
    """
    start = shade(primary, delta)
    text = max(ON_PRIMARY, key=lambda candidate: contrast(start, candidate))
    step = -CONTRAST_STEP if text == ON_PRIMARY[0] else CONTRAST_STEP
    return readable(primary, delta, step, (text,)), text


def board_colors(primary: str, accent: str) -> dict:
    """The colour variables of the board's stylesheet, from the two colours of the answers.

    The dark theme starts from the given colours (hover and link lighter), the light theme from darker ones. Text
    in a derived colour then gets MIN_CONTRAST: the link and the accent on every surface of their theme, the
    button's text on the primary, and the page colour (the button's text while hovered) on the hover colour.
    Every colour is the given one at some lightness, so a colour that needs no move is exactly what it was.
    """
    dark, light = SURFACES["dark"], SURFACES["light"]
    button, on_button = button_delta(primary, 0.0)
    button_light, on_button_light = button_delta(primary, -0.08)
    return {
        "color_primary": shade(primary, button),
        "color_primary_hover": shade(primary, readable(primary, button + 0.10, CONTRAST_STEP, dark[:1])),
        "color_on_primary": on_button,
        "color_link": shade(primary, readable(primary, 0.12, CONTRAST_STEP, dark)),
        "color_accent": shade(accent, readable(accent, 0.0, CONTRAST_STEP, dark)),
        "color_primary_light": shade(primary, button_light),
        "color_primary_hover_light": shade(primary, readable(primary, button_light - 0.08, -CONTRAST_STEP, light[:1])),
        "color_on_primary_light": on_button_light,
        "color_link_light": shade(primary, readable(primary, -0.14, -CONTRAST_STEP, light)),
        "color_accent_light": shade(accent, readable(accent, -0.15, -CONTRAST_STEP, light)),
        "color_primary_rgb": ", ".join(str(round(c * 255)) for c in _hex_to_rgb(shade(primary, button))),
    }


def _no_review_rules(types: list) -> str:
    """
    The `type_rules` lines of board.json for a project without code review: every type but `research` (which has
    its own entry in the template) lands from 03-Implementation or 05-UserReview and never enters 04-CodeReview.
    """
    rule = ('{"moves": {"03-Implementation": ["01-Refinement", "02-Ready", "05-UserReview", "06-Deploy", "07-Done", '
            '"08-Dropped"], "05-UserReview": ["01-Refinement", "02-Ready", "03-Implementation", "06-Deploy", '
            '"07-Done", "08-Dropped"]}, "refuse": {"03-Implementation": ["04-CodeReview"], '
            '"05-UserReview": ["04-CodeReview"]}}')
    return "\n".join(f"    {json.dumps(name)}: {rule}," for name in types if name != "research")


def context(answers: dict) -> dict:
    """Flags and values the templates use, from validated answers."""
    a = validate(answers)
    vcs = a["vcs"]
    git, svn = vcs == "git", vcs == "svn"
    multiuser = a["mode"] == "multi"
    strict = multiuser and a.get("ownership") == "strict"
    people = list(a["people"]) if multiuser else [a["user_name"]]
    others = [p for p in people if p != a["user_name"]]
    main = a.get("main_branch") or ("trunk" if svn else "master")
    a["main_branch"] = main
    deploy = a["deploy"]
    types = list(a["task_types"])
    roles = ["user", "supervisor", "executor", "reviewer", "researcher"] + (["analyst"] if a["analyst"] else [])
    primary, accent = a["color_primary"].lower(), a["color_accent"].lower()
    review, testing = bool(a["review"]), a["testing"]
    experts = a["experts"]

    ctx = {
        # flags
        "git": git, "svn": svn, "vcs": vcs,
        "multiuser": multiuser, "single": not multiuser,
        "strict": strict, "open": multiuser and not strict,
        "analyst": bool(a["analyst"]),
        "deploy_prod": deploy == "production", "deploy_test": deploy == "test", "deploy_none": deploy == "none",
        "has_deploy": deploy != "none",
        # quality gears: the reviewer agent and 04-CodeReview, and the level of AI/Testing.md
        "review": review,
        "testing": testing,
        "tests_extensive": testing == "extensive", "tests_medium": testing == "medium",
        "tests_low": testing == "low", "tests_off": testing == "off",
        "approved_suffix": ", reviewer approved" if review else "",
        "land_from": "04" if review else "03",   # the state a finished task lands from
        "no_review_rules": _no_review_rules(types),
        # project
        "project": a["project_name"],
        "board_title": f"{a['project_name']} · AI Task Board",
        "user": a["user_name"],
        "dev": others[0] if others else "Robin",   # a second person for examples
        "people": people,
        "people_json": json.dumps(people),
        # experts: independent sessions that answer one domain's questions; each is a person on the board
        "experts": bool(experts),
        "one_expert": len(experts) == 1,
        "expert": experts[0]["name"] if experts else "Expert",   # a name for examples
        "expert_arg": experts[0]["name"] if len(experts) == 1 else "<expert>",   # in a command line
        "expert_names": ", ".join(f"`{e['name']}`" for e in experts),
        "experts_table": "\n".join(f"| `{e['name']}` | {e['domain']} | `{e['folder']}/` |" for e in experts),
        "board_people_json": json.dumps(people + [e["name"] for e in experts]),
        "roles_json": json.dumps(roles),
        "roles_list": " | ".join(roles),
        "types_json": json.dumps(types),
        "types_list": " | ".join(types),
        "port": str(a["port"]),
        "port_alt": str(a["port"] + 1),
        "python": a["python"],
        "confidential": a["confidential"],
        "main": main,
        **board_colors(primary, accent),
    }

    # Version-control vocabulary. Prose that differs by more than a word uses {{#if git}} blocks instead.
    if git:
        ctx.update({
            "main_ref": f"`{main}`",
            "vcs_name": "git",
            "vcs_update": f"git fetch -q origin && git merge --ff-only @{{u}}",
            "vcs_mv": "git mv",
            "vcs_commit_tasks": 'git add AI && git commit -m "tasks: ..." && git push',
            "commit_push": "commit and push",
            "committed_pushed": "committed and pushed",
            "review_field": "pr",
            "review_flag": "--pr <n>",
            "review_ref": "PR #<n>",
            "review_noun": "pull request",
            "landed_reason": f"merged PR #<n> into {main}" + (", reviewer approved" if review else ""),
            "landed_status": "implemented in PR #<n>",
            "worktree": "worktree",
            "worktrees": "worktrees",
            "worktrees_dir": ".claude/worktrees/",
            "tracked": "tracked",
            "untracked": "untracked",
            "checkout_phrase": f"the main checkout, which is always on `{main}`",
            "on_main": f"on `{main}`",
            "own_checkout": f"their own checkout on `{main}`",
        })
    else:
        ctx.update({
            "main_ref": "`^/trunk`",
            "vcs_name": "Subversion",
            "vcs_update": "svn update",
            "vcs_mv": "svn mv",
            "vcs_commit_tasks": 'svn add --force AI && svn commit AI -m "tasks: ..."',
            "commit_push": "commit",
            "committed_pushed": "committed",
            "review_field": "rev",
            "review_flag": "--rev <n>",
            "review_ref": "r<n>",
            "review_noun": "branch revision",
            "landed_reason": "merged into trunk r<n>" + (", reviewer approved" if review else ""),
            "landed_status": "implemented in trunk r<n>",
            "worktree": "working copy",
            "worktrees": "working copies",
            "worktrees_dir": "`<checkout>.worktrees/` next to the main checkout",
            "tracked": "versioned",
            "untracked": "unversioned",
            "checkout_phrase": "the main checkout, which is always on `^/trunk`",
            "on_main": "in the trunk checkout",
            "own_checkout": "their own trunk checkout",
        })
    if deploy == "production":
        ctx.update({"deploy_where": "production", "deploy_check": "production check",
                    "deploy_phrase": "deploy to production and check the production data"})
    elif deploy == "test":
        ctx.update({"deploy_where": "the test server", "deploy_check": "test server check",
                    "deploy_phrase": "deploy to the test server and verify there"})
    else:
        ctx.update({"deploy_where": "nowhere (no deploy step)", "deploy_check": "verification",
                    "deploy_phrase": "verify the landed change"})
    # Tuning values (the advanced questions): settings.json, board.json and the prose that names them.
    ctx.update({
        "compact_window": a["compact_window"],
        "compact_window_k": f"{a['compact_window'] // 1000}k",
        "idle_compact_tokens": a["idle_compact_tokens"],
        # An agent's own window only lowers the one it inherits from the session, so a larger answer is capped.
        "agent_compact_window": min(a["agent_compact_window"], a["compact_window"]),
        "agent_window_k": f"{min(a['agent_compact_window'], a['compact_window']) // 1000}k",
        "deny_tools_json": json.dumps(list(a["deny_tools"])),
        "deny_tools_list": ", ".join(f"`{tool}`" for tool in a["deny_tools"]),
        "has_deny_tools": bool(a["deny_tools"]),
        "executor_deny_tools": ", ".join(a["executor_deny_tools"]),
        "executor_deny_tools_list": ", ".join(f"`{tool}`" for tool in a["executor_deny_tools"]),
        "has_executor_deny_tools": bool(a["executor_deny_tools"]),
        "quiet_seconds": a["watch_quiet_seconds"],
        "hold_seconds": a["watch_hold_seconds"],
        "update_seconds": a["watch_update_seconds"],
        "board_idle_minutes": a["board_idle_minutes"],
        "reload_budget": a["reload_budget_bytes"],
    })
    ctx["answers"] = a
    return ctx


# ---------------------------------------------------------------------------------------------------------------
# Version, changelog and manifest

VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
ENTRY_RE = re.compile(r"^## (\d+\.\d+\.\d+) - (\d{4}-\d{2}-\d{2})[ \t]*$", re.MULTILINE)


def toolkit_version() -> str:
    """The toolkit's version from VERSION (major.minor.patch; README.md, "Versions")."""
    version = VERSION_FILE.read_text(encoding="utf-8").strip()
    if not VERSION_RE.fullmatch(version):
        raise BuildError(f"VERSION: {version!r} is not major.minor.patch")
    return version


def version_key(version: str) -> tuple:
    return tuple(int(part) for part in version.split("."))


def changelog() -> list:
    """The entries of CHANGELOG.md, newest first: [(version, date, text)], text being the lines below the heading."""
    text = CHANGELOG_FILE.read_text(encoding="utf-8")
    heads = list(ENTRY_RE.finditer(text))
    return [(head.group(1), head.group(2),
             text[head.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)].strip())
            for i, head in enumerate(heads)]


def file_hash(path: Path) -> str:
    """
    SHA-256 of a file as the manifest records it. Text is hashed with LF line endings, so a checkout that
    converted them (git autocrlf, svn:eol-style) still matches the build.
    """
    data = path.read_bytes()
    if b"\0" not in data:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------------------------------------------
# Build


def _included(rel: str, ctx: dict) -> bool:
    for pattern, cond in PATH_CONDITIONS:
        if fnmatch.fnmatchcase(rel, pattern) and not _evaluate(cond, ctx, f"PATH_CONDITIONS[{pattern}]"):
            return False
    return True


def _renders(rel: str) -> bool:
    path = Path(rel)
    if any(rel == never or rel.startswith(never + "/") for never in NEVER_RENDER):
        return False
    return path.suffix in RENDER_SUFFIXES or path.name in RENDER_NAMES


def _output_name(rel: str) -> str:
    """The path a template file gets in the build.

    `template/_claude/` becomes `.claude/` (a real `.claude/` inside template/ would make Claude Code treat the
    unrendered skills, agents and settings as this toolkit's own), and a file named `gitignore` becomes
    `.gitignore`.
    """
    parts = rel.split("/")
    if parts[0] == "_claude":
        parts[0] = ".claude"
    if parts[-1] == "gitignore":
        parts[-1] = ".gitignore"
    return "/".join(parts)


def build(answers: dict, out_dir: Path, zip_path: Path | None = None, force: bool = False) -> list:
    ctx = context(answers)
    if out_dir.exists():
        if not force:
            raise BuildError(f"{out_dir} exists; use --force to replace it")
        shutil.rmtree(out_dir)
    written = []
    for path in sorted(TEMPLATE_DIR.rglob("*")):
        rel = _output_name(path.relative_to(TEMPLATE_DIR).as_posix())  # rules speak of the output layout
        if "__pycache__" in rel or rel.endswith(".pyc") or "/.pytest_cache" in rel or "/log/" in rel:
            continue
        if not _included(rel, ctx):
            continue
        target = out_dir / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if _renders(rel):
            text = path.read_text(encoding="utf-8")
            target.write_text(render(text, ctx, rel), encoding="utf-8", newline="\n")
        else:
            shutil.copyfile(path, target)
        written.append(target.relative_to(out_dir).as_posix())
    shutil.copyfile(CHANGELOG_FILE, out_dir / CHANGELOG_OUT)
    written.append(CHANGELOG_OUT)
    for source, rel in LICENSE_OUT:
        shutil.copyfile(source, out_dir / rel)
        written.append(rel)
    manifest = {"version": toolkit_version(), "files": {rel: file_hash(out_dir / rel) for rel in written}}
    (out_dir / MANIFEST).write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n")
    written.append(MANIFEST)
    (out_dir / ANSWERS).write_text(json.dumps(ctx["answers"], indent=2) + "\n", encoding="utf-8")
    written.append(ANSWERS)
    if zip_path:
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(out_dir.rglob("*")):
                archive.write(path, path.relative_to(out_dir).as_posix())
    return written


# ---------------------------------------------------------------------------------------------------------------
# Upgrade of a built harness in a project

# Read once at setup and usually deleted afterwards: never brought back, updated only where the project kept them.
SETUP_ONLY = {"SETUP.md", "harness.gitignore", "svn-ignore.txt"}
# Skeletons the project fills in: never replaced. A changed template is offered as a candidate to compare with.
# (The handover gets one line from an upgrade, see _tell_supervisor.)
PROJECT_OWNED = {"AI/Context.md", HANDOVER}
CANDIDATES = "AI/Temp/harness-upgrade"   # unversioned in every project (AI/Temp/): new versions to merge by hand

UPGRADE_GROUPS = [   # (key, what the report says about it)
    ("replace", "changed in the toolkit, untouched in the project: replaced"),
    ("add", "new in the toolkit: added"),
    ("remove", "gone from the toolkit, untouched in the project: deleted"),
    ("merge", f"changed in the toolkit and different in the project: the new version goes to {CANDIDATES}/<path>; "
              "merge it by hand, then delete the candidate"),
    ("own", f"the project's own file, its template changed: the new template goes to {CANDIDATES}/<path>; "
            "take over what applies, then delete the candidate"),
    ("kept", "edited in the project, unchanged in the toolkit: kept"),
    ("orphan", "gone from the toolkit but edited in the project: kept, delete it by hand if it is not needed"),
    ("missing", "deleted in the project: not brought back"),
]


def _classify(rel: str, cur: str | None, old: str | None, new: str | None, has_manifest: bool) -> str | None:
    """
    What an upgrade does with one file, from its hash in the project (`cur`), in the build the project came from
    (`old`, from the manifest) and in the new build (`new`); None when there is nothing to do or to say.
    """
    if new is None:                                   # no longer part of the harness
        if cur is None:
            return None
        return "remove" if cur == old else "orphan"
    if cur == new:
        return None
    if rel in PROJECT_OWNED:
        return "own" if cur is not None and has_manifest and old != new else None
    if cur is None:
        if rel in SETUP_ONLY:
            return None
        return "missing" if old is not None else "add"
    if cur == old:
        return "replace"
    if old == new:
        return "kept"
    return "merge"                                    # also every differing file of a project without a manifest


NEWS_RE = re.compile(r"^- Harness updated (?:(\S+) -> \S+|to \S+): [^\r\n]*", re.MULTILINE)
NOTES_RE = re.compile(r"^## Notes for the next supervisor[^\r\n]*(\r?\n)", re.MULTILINE)


def _tell_supervisor(project: Path, since: str | None, version: str) -> bool:
    """
    Leave one line in the project's supervisor handover that names the changelog entries to read (the supervisor
    skill says what to do with it). A line an earlier upgrade left unread is replaced and keeps its older
    starting version. False when the project has no handover file.
    """
    path = project / HANDOVER
    if not path.is_file():
        return False
    text = path.read_bytes().decode("utf-8")
    eol = "\r\n" if "\r\n" in text else "\n"
    unread = NEWS_RE.search(text)
    if unread:
        since = unread.group(1)                       # None: that upgrade started without a version
    line = (f"- Harness updated {since} -> {version}: " if since else f"- Harness updated to {version}: ") \
        + f'read "For the agents" in {CHANGELOG_OUT} ' \
        + (f"(entries above {since})" if since else "(every entry)") + ", then remove this line."
    notes = NOTES_RE.search(text)
    if unread:
        text = text[:unread.start()] + line + text[unread.end():]
    elif notes:
        text = text[:notes.end()] + line + eol + text[notes.end():]
    else:
        text = text.rstrip("\r\n") + eol + eol + line + eol
    path.write_bytes(text.encode("utf-8"))
    return True


def upgrade(project: Path, answers_path: Path | None = None, apply: bool = False) -> str:
    """
    Bring the harness in `project` to this toolkit's version and return the report. Without `apply` nothing in the
    project changes. The project's answers come from `answers_path` (default: its harness-answers.json).
    """
    if not (project / ".claude").is_dir():
        raise BuildError(f"{project}: no .claude folder, not a project with a harness")
    answers_path = answers_path or project / ANSWERS
    if not answers_path.is_file():
        raise BuildError(f"{answers_path} not found; pass the project's answers with --answers")
    recorded = json.loads(answers_path.read_text(encoding="utf-8"))
    manifest_path = project / MANIFEST
    has_manifest = manifest_path.is_file()
    old = json.loads(manifest_path.read_text(encoding="utf-8")) if has_manifest else {"version": None, "files": {}}
    new_version = toolkit_version()
    if old["version"] and version_key(old["version"]) > version_key(new_version):
        raise BuildError(f"{project} was built from {old['version']}, this toolkit is the older {new_version}")

    with tempfile.TemporaryDirectory() as scratch:
        built = Path(scratch) / "new"
        build(recorded, built)
        new = json.loads((built / MANIFEST).read_text(encoding="utf-8"))
        completed = json.loads((built / ANSWERS).read_text(encoding="utf-8"))
        groups = {key: [] for key, _ in UPGRADE_GROUPS}
        unchanged = 0
        for rel in sorted(set(new["files"]) | set(old["files"])):
            target = project / rel
            cur = file_hash(target) if target.is_file() else None
            group = _classify(rel, cur, old["files"].get(rel), new["files"].get(rel), has_manifest)
            if group:
                groups[group].append(rel)
            elif cur is not None:
                unchanged += 1
        candidates = project / CANDIDATES
        offered = set(groups["merge"]) | set(groups["own"])
        pending = sorted(path.relative_to(candidates).as_posix() for path in candidates.rglob("*")
                         if path.is_file() and path.relative_to(candidates).as_posix() not in offered) \
            if candidates.is_dir() else []
        if apply:
            for rel in groups["replace"] + groups["add"]:
                (project / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(built / rel, project / rel)
            for rel in groups["remove"]:
                (project / rel).unlink()
                for folder in (project / rel).parents:
                    if folder == project or any(folder.iterdir()):
                        break
                    folder.rmdir()
            for rel in sorted(offered):
                (candidates / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(built / rel, candidates / rel)
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(built / MANIFEST, manifest_path)
            if completed != recorded:
                answers_path.write_text(json.dumps(completed, indent=2) + "\n", encoding="utf-8")
        told = apply and old["version"] != new_version and _tell_supervisor(project, old["version"], new_version)

    since = old["version"]
    lines = [f"harness upgrade of {project}: {since or 'no version (built before 1.0.0)'} -> {new_version}"
             + ("" if apply else "   (a report: nothing was changed; --apply does it)"), ""]
    entries = [entry for entry in changelog()
               if version_key(entry[0]) <= version_key(new_version)
               and (not since or version_key(entry[0]) > version_key(since))]
    if entries:
        lines.append("Changelog" + (f" since {since}" if since else " (every entry: the project has no version)") + ":")
        for version, date, text in entries:
            lines += ["", f"## {version} - {date}", "", text]
        lines.append("")
    added = {key: value for key, value in completed.items() if key not in recorded}
    if added:
        lines.append("New settings, default used (change them in the answers file and run the upgrade again):")
        lines += [f"  {key} = {json.dumps(value)}" for key, value in added.items()]
        lines.append("")
    if not has_manifest:
        lines += ["No manifest in the project: an upgrade cannot tell an edited file from an old one, so every "
                  "file that differs is listed under merge.", ""]
    for key, what in UPGRADE_GROUPS:
        if groups[key]:
            lines.append(f"{key} ({len(groups[key])}): {what}")
            lines += [f"  {rel}" for rel in groups[key]]
            lines.append("")
    if pending:
        lines.append(f"pending ({len(pending)}): candidates of an earlier upgrade still in {CANDIDATES}")
        lines += [f"  {rel}" for rel in pending]
        lines.append("")
    lines.append(f"unchanged: {unchanged} files")
    if apply:
        lines.append(f"{MANIFEST} now records {new_version}."
                     + (f" The answers file has the new settings." if added else ""))
        if told:
            lines.append(f"{HANDOVER} has a new line under its notes: it tells the supervisor to read the changelog.")
        if completed.get("vcs") == "svn" and (groups["add"] or groups["remove"]):
            lines.append("Subversion: `svn add` the added files and `svn rm` the deleted ones before committing.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------------------------
# The home of an expert session

EXPERT_FILE = "CLAUDE.md"
EXPERT_BLOCK = re.compile(r"<!-- harness:expert begin\b.*?<!-- harness:expert end -->\r?\n?", re.DOTALL)


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def expert_home(project: Path, name: str, home: Path, clone: Path, answers_path: Path | None = None,
                python: str | None = None) -> str:
    """
    Write the home of the project's expert `name`: `<home>/CLAUDE.md`, the instructions Claude Code loads when a
    session starts in that folder. The role is a generated block (expert/home.md); a new file gets the skeleton
    of the expert's own rules above it (expert/own.md), an existing file keeps every line outside the block.
    `clone` is the expert's own checkout of the project, made by the caller. Returns the report.
    """
    project, home, clone = project.resolve(), home.resolve(), clone.resolve()
    if not (project / ".claude").is_dir():
        raise BuildError(f"{project}: no .claude folder, not a project with a harness")
    answers_path = answers_path or project / ANSWERS
    if not answers_path.is_file():
        raise BuildError(f"{answers_path} not found; pass the project's answers with --answers")
    ctx = context(json.loads(answers_path.read_text(encoding="utf-8")))
    expert = next((e for e in ctx["answers"]["experts"] if e["name"] == name), None)
    if expert is None:
        known = ", ".join(e["name"] for e in ctx["answers"]["experts"]) or "none"
        raise BuildError(f"{name} is not one of the experts in {answers_path} ({known}); add it there and run "
                         "the upgrade of the project first")
    try:
        people = json.loads((project / ".claude/board/board.json").read_text(encoding="utf-8")).get("people", [])
    except (OSError, ValueError) as exc:
        raise BuildError(f"{project}: the board's config cannot be read ({exc})") from exc
    if name not in people:
        raise BuildError(f"{name} is not in the people of {project}'s board.json: run the upgrade of the project "
                         "first (--upgrade ... --apply), so the project knows the expert")
    for folder, what in ((project, "the project's checkout"), (clone, "the expert's checkout")):
        if _inside(home, folder):
            raise BuildError(f"the home {home} lies in {what}; it must be outside every checkout")
        if _inside(folder, home):
            raise BuildError(f"{what} {folder} lies in the home {home}; the project's CLAUDE.md would load there")
    if _inside(clone, project) or _inside(project, clone):
        raise BuildError(f"the expert's checkout {clone} must be a folder of its own, outside {project}")
    command = python or ctx["python"]
    if not python and re.search(r"[/\\]", command) and not Path(command).is_absolute():
        command = (project / command).as_posix()     # a virtual environment of the main checkout
    ctx.update({
        "toolkit_version": toolkit_version(),
        "expert_name": name, "expert_name_upper": name.upper(), "expert_domain": expert["domain"].rstrip("."), "expert_folder": expert["folder"],
        "home": home.as_posix(), "checkout": project.as_posix(), "clone": clone.as_posix(),
        "tb": f"{command} .claude/board/tb.py",
    })
    block = render((EXPERT_DIR / "home.md").read_text(encoding="utf-8"), ctx, "expert/home.md")
    target = home / EXPERT_FILE
    if not target.exists():
        text = render((EXPERT_DIR / "own.md").read_text(encoding="utf-8"), ctx, "expert/own.md") + block
        done = "written (fill in the parts above the generated block with the user)"
    else:
        old = target.read_text(encoding="utf-8")
        if len(EXPERT_BLOCK.findall(old)) > 1:
            raise BuildError(f"{target} has more than one generated block; keep one and run this again")
        if EXPERT_BLOCK.search(old):
            text = EXPERT_BLOCK.sub(lambda match: block, old)
            done = "unchanged" if text == old else "generated block replaced, the rest kept"
        else:
            text = old + ("" if old.endswith("\n") else "\n") + "\n" + block
            done = ("generated block added at the end of the existing file: go through the text above it with "
                    "the user, it may say the same thing differently")
    home.mkdir(parents=True, exist_ok=True)
    if not target.exists() or text != target.read_text(encoding="utf-8"):
        with open(target, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
    lines = [f"Expert {name} of {ctx['project']} (toolkit {ctx['toolkit_version']})",
             f"  {target}: {done}",
             f"  checkout of the expert: {clone}" + ("" if (clone / ".claude/board/tb.py").is_file()
                                                     else "  (no harness there yet: check the project out first)"),
             f"  folder in the repository: {expert['folder']}/",
             f"  tb: cd {ctx['clone']} && {ctx['tb']}"]
    return "\n".join(lines) + "\n"


def example_answers(vcs: str) -> dict:
    answers = {}
    for question in load_questions():
        example = question.get("example", {}).get(vcs) if isinstance(question.get("example"), dict) else \
            question.get("example")
        if example is None:
            example = question.get("default")
            if isinstance(example, dict):
                example = example["values"].get(vcs, example.get("else"))
        if example is not None:
            answers[question["id"]] = example
    answers["vcs"] = vcs
    return validate(answers)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--answers", help="answers JSON file")
    parser.add_argument("--out", help="output directory (replaced with --force)")
    parser.add_argument("--zip", help="also write this zip file")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--questions", action="store_true", help="print the question schema and exit")
    parser.add_argument("--example", choices=["git", "svn"], help="print example answers and exit")
    parser.add_argument("--check", help="validate this answers file and print the derived context")
    parser.add_argument("--upgrade", metavar="PROJECT", help="bring the harness in this project folder to this "
                        "toolkit's version: prints what would change and the changelog since the project's version")
    parser.add_argument("--apply", action="store_true", help="with --upgrade: change the files")
    parser.add_argument("--expert", metavar="NAME", help="write the home of this expert of --project (one of the "
                        "answers' experts): needs --home and --clone")
    parser.add_argument("--project", help="with --expert: the project's main checkout")
    parser.add_argument("--home", help="with --expert: the expert session's folder, outside every checkout")
    parser.add_argument("--clone", help="with --expert: the expert's own checkout of the project")
    parser.add_argument("--python", help="with --expert: the python command the expert runs tb with (default: the "
                        "project's answer)")
    args = parser.parse_args(argv)
    try:
        if args.questions:
            print(json.dumps(load_questions(), indent=2, ensure_ascii=False))
            return 0
        if args.example:
            print(json.dumps(example_answers(args.example), indent=2, ensure_ascii=False))
            return 0
        if args.check:
            with open(args.check, encoding="utf-8") as handle:
                ctx = context(json.load(handle))
            print(json.dumps({k: v for k, v in ctx.items() if k != "answers"}, indent=2, ensure_ascii=False))
            return 0
        if args.upgrade:
            sys.stdout.write(upgrade(Path(args.upgrade), Path(args.answers) if args.answers else None, args.apply))
            return 0
        if args.expert:
            if not (args.project and args.home and args.clone):
                parser.error("--expert needs --project, --home and --clone")
            sys.stdout.write(expert_home(Path(args.project), args.expert, Path(args.home), Path(args.clone),
                                         Path(args.answers) if args.answers else None, args.python))
            return 0
        if not args.answers or not args.out:
            parser.error("--answers and --out are required to build")
        with open(args.answers, encoding="utf-8") as handle:
            answers = json.load(handle)
        written = build(answers, Path(args.out), Path(args.zip) if args.zip else None, args.force)
        print(f"wrote {len(written)} files to {args.out}" + (f" and {args.zip}" if args.zip else ""))
        return 0
    except BuildError as exc:
        print(f"build: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
