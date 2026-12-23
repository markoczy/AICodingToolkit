# The task board

[Back to the overview](../README.md) · previous: [Getting started](getting-started.md) · next: [Humans in the loop](humans-in-the-loop.md)

The task board is a folder of Markdown files, a command line tool that keeps them consistent, a watcher that
wakes the supervisor, and a local web page for you. There is no server-side state and no database: the files
in the repository are the board.

![The web board: one column per state, a card per task](img/board.png)

## A task is one file

`AI/Tasks/<state>/<id>-<slug>.md`, for example `AI/Tasks/01-Refinement/T012-weekly-export-csv.md`. The folder
is the state. Moving a task is moving its file, with the version control's own move, so the history follows.

```markdown
---
id: T012
title: Export the weekly report as CSV
type: feature        # bug, feature, refactor, docs, research, ops (configurable)
priority: high
owner: null          # a person, or null for the default owner
waiting_on: user     # who has to act next: a role, or null
blocked_by: []
plan: null           # the plan in AI/Plans/ for non-trivial work
branch: null         # the task's branch
pr: null             # the pull request (git) or `rev`, the branch revision (svn)
---

## Problem
## Approach
## Acceptance
## Questions
- **Q1** (open, for user): Which separator? (a) comma (recommended) (b) semicolon
- **Q2** (answered 2026-10-07, Alex, for user): Include the totals row? → a: yes

## Decisions
- 2026-10-07, Alex: Q2 → a: yes

## Log
- 2026-10-07 supervisor: created in 00-Conception.
- 2026-10-07 Alex (board): answered Q2.
```

What the format guarantees:

- **The file is the memory of the task.** Whoever picks it up, a new supervisor session, an executor, a
  reviewer, another developer, reads the same problem, approach, acceptance and decisions.
- **Questions keep their number and are never lost**, so nothing is asked twice and every decision names who
  took it and when.
- **A long-running task stays short.** `tb fold` moves the answered questions and the older log lines of a task,
  word for word, into a history file next to the task folders (`AI/Tasks/History/<id>.md`). The open questions,
  every decision and the recent log stay in the task file, so an agent that picks the task up reads what is
  live and not weeks of history. The check names the tasks to fold; nothing folds by itself.
- **The log is append-only**: every state change and every material edit leaves a line.
- **`waiting_on` always says whose turn it is**, which is what the board's columns, badges and the watcher use.
- **A task can point at a ticket elsewhere.** The optional header line `external_ticket: PROJ-123` (a key, or
  the ticket's web address) shows on the card and is a link on the task page once `ticket_url` in `board.json`
  says where keys are found, for example `https://tracker.example/browse/{ticket}`. The harness never talks to
  that system; the line is a pointer for people.

## The states and what each is for

![The task states: from an idea in 00-Conception to 07-Done, with the points where a person decides](img/task-flow.svg)

| State | Goal of the state | It moves on when | Waits on |
|---|---|---|---|
| `00-Conception` | capture: no idea or problem is lost, nothing is decided yet | the problem is clear enough to work out a solution | nobody |
| `01-Refinement` | agree on the solution before anything is built: approach, scope, acceptance, the answers to every question, a plan for non-trivial work | you approved the approach and no question is open | supervisor (or you, while a question is open) |
| `02-Ready` | a queue of approved, unblocked work | you said "start" and an executor created the branch | nobody |
| `03-Implementation` | build it, in isolation: an executor on the task's branch, in its own worktree | the executor hands back a pull request (git) or a branch revision (svn) | executor |
| `04-CodeReview` | a second pair of eyes: intent, correctness, tests, scope, docs and impact | the reviewer approves; "changes needed" sends it back to 03 | reviewer |
| `05-UserReview` | your decision or your check of the result; optional | you answered | you |
| `06-Deploy` | the change is on the main line; get it onto the target and prove the acceptance there | the check passed | supervisor |
| `07-Done` | finished and verified; the agents' token counts are logged next to the estimate | final | nobody |
| `08-Dropped` | rejected, duplicate or obsolete, with the reason in the log | final (can be reopened into 00 or 01) | nobody |

Three rules shape the flow:

- **No new input while an agent works.** A task in `03` or `04` takes no question for you and no answer on the
  web board, so the implementation and its review see the same state. A decision that comes up there lets the
  running agent finish and moves the task to `05-UserReview` together with the question.
- **Backward moves need a reason.** Review to implementation, deploy back to implementation when the target
  shows a problem, a task reopened from `08`: each is allowed and each is logged with its reason.
- **Preconditions are checked by the tool.** Into `02` or `03`: no open question, problem, approach and
  acceptance filled in, nothing blocking. Into `03`: a branch. Into `04`: the pull request or revision. Into
  `05`: an open question for you. Into `07`: no open question, and the token counts.

Variants your answers generate:

| Project | Path |
|---|---|
| with code review and a deployment (default) | 00 → 01 → 02 → 03 → 04 → 06 → 07 |
| nothing is deployed, or the task has nothing to deploy (docs, tooling) | ... → 04 → 07 |
| without code review (`quality: simple`) | ... → 03 → 06 → 07: the supervisor lands what the executor hands back finished, and asks you only when something is open |
| a `research` task | 00 → 01 → 02 → 03 → 07: no branch, no review, no deploy; the result is logged |

## The web board

`tb serve` runs it; the supervisor's watcher starts it for you. It is a local page without a login.

- One column per state, a card per task with its type, priority, who it waits on and its last log line.
- Filters for type, priority, owner and "Waiting on: me / everyone" (and for the source, on a board with
  several task folders), and a search over id, title, external ticket and text. A task number and Enter opens
  that task.
- A board with thousands of tasks stays fast: a column shows its first 50 cards (`column_limit` in
  `board.json`) with "Show all" below them, the finished states show their newest tasks first, and a task that
  waits on you is never left out. The search always covers every task.
- The **waiting on you** badge marks the tasks with an open question for you.
- On a phone the board lists what waits on you first; below, every state is one line with its count that opens
  with a tap. A task page starts with your input, with larger buttons. To reach the board from the phone, see
  [The web board on the network](deployment.md#the-web-board-on-the-network).
- **Wake the supervisor now** ends the watcher's wait at once, when you do not want to wait for its batch.
- A read-only reader for the plans, and a sun/moon switch between the dark and the light theme.

![A task page: each open question with one button per option](img/board-task.png)

On a task's page every open question is shown with one button per option and an optional comment. A click
writes the answer into the file, under your name, exactly as `tb answer` would. You can also add a note. The
board writes only in a checkout of the main line, only when the file is unchanged since it was displayed, and
never moves a file.

## The watcher: how the supervisor learns about your answer

`tb watch` runs in the background of the supervisor's session. It starts the web board, keeps the checkout
current (it updates every minute), and sleeps until there is input for the supervisor: your answer or note on
the board, or, in a team, another developer's input that arrived with an update. Then it waits for a quiet
period so that several answers arrive together, prints the batch and exits. That exit is what wakes the
supervisor. While the watcher sleeps, the session costs nothing.

| The watcher ends with | Meaning |
|---|---|
| a batch of board input | the supervisor records it, acts on it and starts the watcher again |
| `WAKE NOW` | someone pressed the button on the board |
| an update problem | the checkout diverged, has a conflict or the update keeps failing; the supervisor resolves it first |
| session gone | its session ended; the watcher follows within seconds, and the board it started stops 15 minutes after its last request |

## The command line

`tb` is `python .claude/board/tb.py`. The agents use it for every change to a task file; you rarely need it,
but it is the fastest way to see what is going on.

```bash
tb board                      # the tasks per state, plus the consistency check (--all: every task)
tb board --mine               # only your tasks
tb find export csv            # the tasks that mention every word, in every state
tb show T012                  # one task: header, open questions, last log lines, allowed next states
tb fold T012                  # a long runner: answered questions and older log lines move to its history file
tb check                      # the consistency check alone; exit 1 on problems
tb new --title "..." --type bug --priority high --problem "..."
tb ask T012 --for user "Which separator? (a) comma (recommended) (b) semicolon"
tb answer T012 Q1 "a: comma" --via chat
tb decide T012 "start approved" --decided-by Alex
tb set T012 external_ticket=PROJ-123   # link the task to a ticket in another system
tb move T012 ready            # refused with the reason when a precondition is not met
tb done "T012 answered"       # check, commit (and push) the task files in one call
tb serve                      # the web board alone
tb run --wait suite           # a heavy command in a slot: one at a time per machine, the others queue
tb slots                      # who holds which slot, who waits, and the free memory
```

Rules the tool enforces so that people and agents cannot break the board by accident:

- Task files change only in a checkout of the main line, never on a task branch. A branch reports its result
  in the pull request and the agent's final message; the supervisor records it. That keeps the state in one
  place and task files out of merge conflicts.
- Every write sets `updated`, appends the log line and keeps `waiting_on` consistent with the open questions.
- `tb check` finds what would confuse the next reader: a task in `03` that waits on you, a finished task with an
  open question, a handover that grew too long or still names finished tasks, a task file that carries too much
  closed history.

The full reference is generated into every project: `AI/Tasks/README.md` (the file format) and
`.claude/board/README.md` (every command, every key of `board.json`, the watcher in detail).
