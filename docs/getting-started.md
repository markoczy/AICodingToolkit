# Getting started

[Back to the overview](../README.md) · next: [The task board](task-board.md)

This page takes you from this repository to a working harness in your project, through a first session and a
normal working day, and shows how the harness is kept current afterwards.

![Using the toolkit: answer the questions, build the harness, unzip it into the project, update it later](img/toolkit.svg)

## What you need

| | |
|---|---|
| Claude Code | the CLI, the desktop app or an IDE extension; the harness is a set of files Claude Code reads (`CLAUDE.md`, `.claude/`) |
| Python 3.10 or newer | for the builder and for the board tool `tb`; the board's command line and its watcher use the standard library only, the web board needs Flask and markdown-it-py |
| git projects | `git` and the GitHub CLI `gh`, logged in: reviews are pull requests |
| Subversion projects | the `svn` command line client (TortoiseSVN's command line tools are enough) |

The toolkit itself is used once per project and once per update. The generated harness has no dependency on
it at run time.

## 1. Build the harness

Clone this repository, open Claude Code in it and run `/harness-setup`. The skill asks the questions below,
several per message, each with options and a default, then builds the harness and writes
`dist/<project>-harness.zip`.

| Question | You choose |
|---|---|
| Version control | git (branches, worktrees, pull requests) or Subversion (branches, working copies, landing with `sv`) |
| One person or a team | single user, or multi-user with a coordinator session per further developer and an ownership rule (open or strict) |
| Quality | thorough (every change tested and reviewed by a second agent), balanced (fewer tests, still reviewed) or simple (few tests, no reviewer, finished work lands at once) |
| Deployment | production, a test server, or none: decides what `06-Deploy` means |
| Analyst | whether an agent that computes on a read-only data copy is part of the team |
| Look and plumbing | task types, the web board's colours and port, the python command, what counts as confidential |
| Advanced | compaction windows, watcher timings, tools removed from the sessions; shown as one table with defaults that suit most projects |

The answers are saved as `harness-answers.json` inside the zip. Keep that file: it rebuilds the same harness
after a toolkit update. The reference for every question is "What the questions decide" in the
[README](../README.md#what-the-questions-decide).

Without Claude Code:

```bash
python build/build.py --example git > answers.json        # or svn; edit the answers
python build/build.py --answers answers.json --out out/myproject --zip dist/myproject-harness.zip
```

## 2. Install it in the project

The zip's `SETUP.md` is written for your answers and lists the exact commands. In short:

1. Unzip into the root of the project's main checkout. An existing `CLAUDE.md` is the one file to merge by hand.
2. Ignore the local files (`harness.gitignore` for git, the `svn propset` commands for Subversion).
3. `pip install -r .claude/board/requirements.txt`, then `python -m pytest .claude/board/tests -q` as a check.
4. Fill in `AI/Context.md`: what the project is, its structure, its coding rules, how to test, build and
   deploy. Every executor and reviewer reads it at the start of every run, so keep it short and binding.
5. Name the commands that are heavy on your machine, above all the full test suite, as `resources` in
   `.claude/board/board.json`. Agents then run them one at a time (`tb run --wait`), however many of them work.
6. `python .claude/board/tb.py me <your name>`, commit, push.

What you now have in the project:

```
CLAUDE.md                 entry point for Claude Code: how this project is worked on
AI/
  Context.md              the project's own facts and rules (yours to write)
  Methodology.md          roles, ground rules, the board, branches and reviews: binding for every agent
  Testing.md              how much is tested, at the level you chose
  SupervisorHandover.md   the supervisor's live state
  Tasks/                  one file per task, one folder per state
  Plans/                  one file per plan
.claude/
  settings.json           permissions, the compaction window, the reload hook
  agents/                 executor, executor-light, reviewer, researcher (analyst)
  skills/                 supervisor, task-new, task-refine, task-delegate, task-land, board-watch, ...
  hooks/reload.py         puts the supervisor's role and handover back after a compaction or /clear
  board/                  the board tool tb: command line, watcher, web board, tests
  svn/                    the Subversion workflow tool sv (Subversion projects only)
  harness.json            the toolkit version this harness was built from, and a hash of every generated file
```

## 3. The first session

```bash
python .claude/board/tb.py me <your name> --role supervisor
```

This marks the checkout as the supervisor's: the reload hook then injects the supervisor role into every
Claude Code session started here, also after a `/clear`. Start Claude Code in the checkout and run
`/supervisor`. The supervisor reads `AI/Context.md`, `AI/Methodology.md` and the handover, updates the
checkout, prints the board, and starts the watcher in the background, which starts the web board at
`http://127.0.0.1:5070/` (your port if you chose another).

Then tell it what needs doing, in your own words. It records each item as a task.

## A normal working day

| You | The supervisor |
|---|---|
| "The export should also offer CSV." | records a task in `00-Conception`, works out approach and acceptance, asks its questions in the task file and tells you where they are: "T012 Q1-Q2 wait on you" |
| answer with a letter, in chat or with a click on the web board | records the answer and the decision; for non-trivial work it has an executor write a plan and summarises it for you |
| "approved", later "start T012" | moves the task to `02-Ready`, then starts an executor in its own worktree on the task's branch |
| nothing: you can close the browser | records the pull request, starts the reviewer, sends a fix list back if needed, merges on approval, deploys, verifies |
| read three lines: what landed, its impact, anything you must do | closes the task in `07-Done` with the agents' token counts and updates its handover |

Things worth knowing on the first day:

- **You never have to read a task file to answer.** The web board shows each open question with one button per
  option; chat works as well. An answered question is never asked again.
- **Questions are not repeated in chat.** The supervisor names the task and the question numbers; ask it to
  show the text if you want it there.
- **Several tasks run in parallel**, each on its own branch and worktree. Say "start" for each.
- **The supervisor does not write large changes itself** and does not read diffs: that keeps its context small
  and its attention on you and the board.
- **Closing the session loses nothing.** The live state is in `AI/SupervisorHandover.md` and the task files;
  the next session reads them first. See [Context management](context-management.md).
- **Found something in passing?** Tell the supervisor; it becomes a task in `00-Conception` instead of silent
  scope creep.

## Keeping the harness current

**A new toolkit version.** Pull this repository and run `/harness-update` in it (or
`python build/build.py --upgrade <project>` for the report and `--apply` to do it). The update prints the
changelog since the project's version, replaces the generated files the project never edited, and puts the new
version of an edited file next to it for a merge by hand. `AI/Context.md` and the handover are never replaced.
The supervisor of the running project gets one line in its handover that tells it which changelog entries to
read. Details: "Versions" in the [README](../README.md#versions).

**A rule for this project only.** Edit the generated file in the project. The next update then offers a merge
for that file instead of replacing it.

**A rule for every project.** Change it in the toolkit's `template/` and update the projects.

**An expert.** `/make-expert` in the toolkit adds an independent session that answers one domain's questions
on the board. See [Where the sessions run](deployment.md) and "Experts" in the [README](../README.md#experts).

## When something does not work

| Symptom | Look at |
|---|---|
| The supervisor does not know its role after `/clear` | `tb me` must print your name and `role supervisor`; otherwise `tb me <name> --role supervisor`, or run `/supervisor` again |
| The web board is not reachable | the watcher starts it and stops it 15 minutes after its last request; `python .claude/board/tb.py serve` starts it by hand; the port is `port` in `.claude/board/board.json` |
| The board refuses an answer | `tb me <name>` is not set in this checkout, the checkout is not on the main line, or the task is in `03` or `04` (a question there moves the task to `05-UserReview`) |
| The watcher reports that the update stopped | the checkout has uncommitted task edits, unpushed commits or has diverged; commit and push, or resolve as the `board-watch` skill describes |
| The machine slows down or freezes while several agents work | name the full suite as a resource in `board.json`, set this machine's numbers with `tb slots set`, and look at `tb slots` |
| `tb check` reports problems | each line names the file and the rule; fix through `tb`, never by editing around it |
| The board from another machine | `allowed_hosts` in `.claude/board/local.json`; see [Where the sessions run](deployment.md#the-web-board-on-the-network) |
