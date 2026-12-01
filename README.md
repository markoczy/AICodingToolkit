# AI Coding Toolkit

A toolkit that generates a **multi-agent software development harness for Claude Code** for one project: a
supervisor session that keeps the big picture with the user, a file-based task board with a local web UI and a
watcher, executor / reviewer / researcher (and optionally analyst) agents, skills for every step of the flow,
and the version-control plumbing for **git** (branches, worktrees, pull requests) or **Subversion** (branches,
working copies, landing with `sv`).

The harness itself is documented inside what it generates (`AI/Methodology.md` is the full definition). This
repository holds the templates, the builder and the setup skill.

## Use it

In Claude Code, in this repository: `/harness-setup`. The skill asks the project questions (listed in
`build/questions.json`), builds the harness and writes `dist/<project>-harness.zip`. The zip's `SETUP.md`
explains the steps in the target checkout.

Without Claude Code:

```bash
python build/build.py --example git > answers.json        # or svn; edit the answers
python build/build.py --answers answers.json --out out/myproject --zip dist/myproject-harness.zip
```

`python build/build.py --upgrade <project>` brings a built harness to the current version (see "Versions").
`/make-expert` adds an expert to a project that runs the harness (see "Experts").
`python build/build.py --questions` prints the question schema, `--check answers.json` validates answers and
prints the derived template context.

## What the questions decide

| Question | Effect |
|---|---|
| `vcs` git / svn | branch, worktree, review and landing vocabulary in every document and skill; `.claude/svn/` (the `sv` tool and its hooks) only for svn; `pr` or `rev` as the task header's review field; the board's `vcs` backend |
| `main_branch` | `master`, `main`, ... (git only; svn is always `^/trunk`) |
| `mode` single / multi | multi adds the `coordinator` skill (a developer's session next to the supervisor), the ownership rules, board commits and the coordinator watcher to the documents |
| `ownership` strict / open | strict: the owner decides, only the owner transfers, `--answered-by` is mandatory; open: anyone may refine, approve and answer any task and change its owner (the board's `ownership` key) |
| `analyst` | adds the analyst agent and the "data impact" measurement to the reviewer, the plans and the delegation templates |
| `deploy` production / test / none | what 06-Deploy means in the state table, the landing skill and the supervisor's queue |
| `task_types`, `port`, `python`, colours, `confidential` | board config, CSS tokens, the command every skill uses, the confidentiality rule's wording. A mark, favicon and background art for the web board are not questions: the project drops them into `.claude/board/brand/` (names in the README there) and the board uses what exists |
| `quality` | a preset for the two settings below: `thorough` (the default: extensive tests, code review), `balanced` (medium tests, code review), `simple` (low tests, no code review; a finished task lands at once and most tokens go into the implementation) |
| advanced: `testing` | the level of `AI/Testing.md`, the testing manifesto the executors and the reviewer read: `extensive` (every behavior change has a test), `medium` (logic and bug fixes), `low` (only where a mistake would be costly or silent), `off` (no new tests; existing ones keep passing). At every level the hand-back names the evidence: the test result, or what was run and seen. The rule lives only there; the executor, the reviewer and `AI/Context.md` point to it |
| advanced: `review` | `true`: a reviewer agent checks every task in 04-CodeReview before it lands. `false`: no reviewer agent; `board.json` gets a `type_rules` entry per task type that takes 04 out of its path (03 -> 06/07 allowed), the web board hides the empty column, the supervisor lands a finished task from 03 and moves it to 05-UserReview only when something is open; Methodology and the supervisor, task-delegate and task-land skills render the other flow |
| advanced: `experts` | the project's experts (see "Experts"); not asked at setup, `/make-expert` adds them one by one |
| advanced: `compact_window`, `agent_compact_window`, `idle_compact_tokens`, `deny_tools`, `executor_deny_tools`, `watch_quiet_seconds`, `watch_hold_seconds`, `watch_update_seconds`, `board_idle_minutes`, `reload_budget_bytes` | the compaction window and idle compaction in `settings.json` (every session re-reads its whole context at each turn, so the window is the main cost lever), the agents' own, lower window (`autoCompactWindow` in the agent definitions), the tools removed from every session (`permissions.deny`) and from the executors (`disallowedTools`) because every request carries each tool's definition, the watcher timings (quiet and hold seconds) and the reload budget in `board.json`; the skill shows them as one table with their defaults at the end and asks for an OK |

## Experts

An expert is an independent Claude session that owns the reading of one domain (a methodology, a standard, a
body of documents). It runs in a home folder outside every checkout, with its own sources and its own context,
and is a person on the project's board: the supervisor asks it (`tb ask <id> --to <name>`) instead of answering
a question of that domain itself, and the expert answers in full from a checkout of its own. A project can
have several experts, one per domain.

- **The project side** comes from the answer `experts` (a list of `{name, domain, folder}`): the experts join
  the board's `people`, `AI/Methodology.md` gets the role, the table of domains and the rules ("Experts": ids
  and paths instead of text, fact and decision answers, the expert brief before a plan, the plan check before
  a plan's questions reach the user), the `expert-ask` skill carries the supervisor's steps, and the
  supervisor, refinement and delegation skills and the executor and reviewer definitions point to it. Without
  experts none of this is in the build.
- **The expert side** is `expert/`: `python build/build.py --expert <name> --project <project> --home <folder>
  --clone <folder>` writes `<home>/CLAUDE.md`. `own.md` is the skeleton of the expert's own rules (domain rules,
  sources, style), written once; `home.md` is the role (places, session start, the watcher, answering, the
  brief, the expert's folder in the repository), a marked block that a later run replaces while every other
  line of the file stays. Both are rendered with the project's context plus `expert_name`, `expert_domain`,
  `expert_folder`, `home`, `checkout`, `clone`, `tb` and `toolkit_version`.
- **`/make-expert`** (`.claude/skills/make-expert/`) does the whole thing for one expert: the questions, the
  answers file and the project's update, the expert's own checkout with `tb me <name>`, the home.

## Versions

`VERSION` holds the toolkit's version, `CHANGELOG.md` one entry per version, newest first. Every build writes
`.claude/harness.json` into the harness: that version and a SHA-256 of each generated file (text hashed with LF
line endings), so a later update can tell a file the project edited from one it never touched.

- **major**: a running project must migrate something (the task file format, the states, a `board.json` key);
  **minor**: the agents behave differently (a new rule, a new setting); **patch**: a fix without a change in
  behaviour.
- A change to `template/` or to what the build writes bumps `VERSION` and gets its changelog entry in the same
  commit (the build tests fail without one). The entry is written for the agent that updates a running
  project: what changed, **For the agents**, **Upgrade steps**, **Settings**; "none" where a part is empty.
- Tag the commit `v<version>`.

**Updating a running project.** `python build/build.py --upgrade <project> [--answers answers.json]` builds the
project's harness anew from its answers (default: the project's `harness-answers.json`) and compares three
hashes per file: in the project, in the build the project came from (its manifest) and in the new build. It
prints the changelog entries since the project's version, the settings that are new (their defaults are used)
and what happens to each file; `--apply` does it and writes the new manifest and the completed answers.

| The file is | With `--apply` |
|---|---|
| untouched in the project, changed in the toolkit | replaced (`replace`) |
| new in the toolkit | added (`add`) |
| gone from the toolkit, untouched in the project | deleted (`remove`); edited in the project: kept (`orphan`) |
| edited in the project, unchanged in the toolkit | kept (`kept`) |
| edited in the project and changed in the toolkit | kept; the new version goes to `AI/Temp/harness-upgrade/<path>` in the project to merge by hand (`merge`) |
| `AI/Context.md`, `AI/SupervisorHandover.md` | never replaced; a changed template is offered the same way (`own`) |
| deleted in the project | not brought back (`missing`); `SETUP.md` and the ignore files are not mentioned |

A candidate in `AI/Temp/harness-upgrade/` is deleted when it is merged; a later run lists the ones still there
as `pending`. A project built before 1.0.0 has no manifest: its first upgrade lists every differing file under
`merge` and prints the whole changelog. The upgrade writes files only; committing (and `svn add`/`svn rm`) is
left to the project.

**Telling the project's agents.** `CHANGELOG.md` is part of every build as `.claude/harness-changelog.md`. An
applied upgrade to a newer version leaves one line under the notes of the project's `AI/SupervisorHandover.md`
(`- Harness updated <old> -> <new>: read "For the agents" in ...`); the supervisor skill tells the supervisor
to read the named entries and remove the line. A line still unread at the next upgrade is replaced and keeps
its older starting version. Agents started after the update read their new definitions anyway.

The `/harness-update` skill (`.claude/skills/harness-update/`) runs the whole update of one project: report,
the user's OK, apply, the merges, the changelog's upgrade steps, the board's tests, the commit.

## Layout

```
VERSION, CHANGELOG.md  the toolkit's version and what changed in each (see "Versions")
LICENSE, NOTICE        Apache License 2.0 and the copyright notice; copied into every harness (see "License")
build/
  build.py            the builder: template engine, answer validation, derived context, zip
  questions.json      the questions (id, prompt, type, options, default, when)
  tests/              pytest for the engine and smoke builds of both variants
template/             the harness, with {{...}} tags in the rendered files (.md, .json, .css, .txt, gitignore)
  CLAUDE.md, SETUP.md, harness.gitignore (git), svn-ignore.txt (svn)
  AI/                 Context.md (skeleton), Methodology.md, SupervisorHandover.md, Plans/, Tasks/
  _claude/            settings.json, hooks/reload.py, agents/, skills/, board/ (tb), svn/ (sv, svn only); becomes .claude/ in the build
expert/               the home of an expert session: own.md (skeleton, written once), home.md (the role, a replaceable block)
.claude/skills/harness-setup/   the skill that asks and builds
.claude/skills/harness-update/  the skill that brings a project's harness to the current version
.claude/skills/make-expert/     the skill that adds an expert to a project
dist/                 generated zips (ignored)
```

Template syntax: `{{name}}` for a value, `{{#if expr}} ... {{else}} ... {{/if}}` for conditional blocks (a tag
alone on its line takes the line with it; tags also work inline). The flags and values are built in
`build.context()`; an unknown name fails the build. Files that are not rendered (Python, JavaScript, Jinja
templates) are copied as they are; the board reads its configuration from `board.json` at run time.

## Develop the toolkit

```bash
python -m pytest build/tests -q                       # engine + smoke builds
python -m pytest template/_claude/board/tests -q      # the board tool (git and svn backends; needs git, svn, svnadmin)
python -m pytest template/_claude/svn/tests -q        # the svn tool (creates a throw-away repository)
```

Rules: change a workflow rule in `template/` once, for both variants (use `{{#if git}}` only where the
mechanics differ); no project names in templates (use the context's `{{user}}` and `{{dev}}`); the board
package stays VCS-neutral through `taskboard/vcs/`; keep `build/BOARD-MERGE-NOTES.md` current when the board
changes. Line endings are LF everywhere (`.gitattributes`).

## License

Apache License 2.0 (`LICENSE`), with the copyright notice in `NOTICE`. It allows using, changing and passing on
the toolkit and what it generates, also commercially and inside closed projects. Whoever passes it on keeps the
license text and the notice with it and marks the files they changed.

A harness is made from the toolkit's templates and tools, so the same terms cover the generated files in a
project (the ones listed in its `.claude/harness.json`), not the project's own code and documents. Every build
therefore writes the two files into the harness as `.claude/harness-license.txt` and
`.claude/harness-notice.txt`; they are recorded in the manifest like every generated file, and an update adds
them to a project built before 1.5.1.

Beyond the license, `NOTICE` asks for a mention: if the toolkit or a harness built with it is part of your
work, please name the AI Coding Toolkit and link to this repository. That is a request, not a condition.
