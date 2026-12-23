# Task board tool

The tool behind the task board in `AI/Tasks/`: a CLI that lists, checks and changes task files, a local web
board for the user, and a watcher that wakes the supervisor session when the user writes on the board or when
an update brings another dev's input. It lives in `.claude/` because it is project tooling, not part of the
product; it imports nothing from the product's code.

The board works on a git checkout or an SVN working copy; `vcs` in `board.json` picks the backend
(`taskboard/vcs/git.py`, `taskboard/vcs/svn.py`). Everything version-control-specific (the main-line guard, the
versioned move of a task file, the periodic update, the watcher's revision tracking, board commits, the review
header field `pr` / `rev`) goes through that backend; the rest of the tool is the same for both.

- File format and states: `AI/Tasks/README.md`
- Flow, roles and move rules: `AI/Methodology.md`
- Supervisor procedures that use it: `.claude/skills/`
- The SVN workflow tool (branches, agent working copies, landing): `.claude/svn/README.md`

## Requirements

Python 3.10+ and the version control client on PATH (`git`, or `svn` with the command line tools). The CLI and
the watcher use only the standard library; the web board needs Flask and markdown-it-py
(`pip install -r .claude/board/requirements.txt`, which also installs pytest for the tests).

## Commands

`python .claude/board/tb.py <command>` from anywhere; `--help` on each command.

| Command | Does |
|---|---|
| `board [--source S] [--owner P \| --mine] [--all \| --state S ...] [--limit N]` | tasks per state by task number (id, priority, title, owner when set, waiting on, blocked by, `PR #n` or `r<n>`) + the check. So that a long board stays readable, a state lists at most 30 tasks (`--limit N`; `0`: no limit) plus every task that waits on someone, then `... 520 more: tb board --state 00-Conception`; the two final states print their count only (`07-Done (385)  not listed: tb board --state 07-Done`). `--state S` (name or number, may be repeated) lists only those states, in full; `--all` lists every task of every state. `--owner Alex` lists only his tasks (the `default_owner` includes the `null` ones), `--mine` = `--owner` of `tb me`. The check and the total always cover every task |
| `find WORD ... [--state S ...] [--source S] [--limit N]` | the tasks whose id, file name, title, owner, external ticket or text holds every word (as part of a word, in any case: the web board's search), in every state, one line each with its state; at most 30 lines (`--limit N`; `0`: all). Reads only: no check, usable in any checkout |
| `check` | consistency check only; exit 1 on problems |
| `show ID [Q<n> ...] [--full]` | state, header, owner (`- (Alex)` for `null`), the review field (`pr: PR #77` / `rev: r12`), open questions, last log lines, allowed next states; for a folded task also its history file and what it holds. With question ids: those questions in full instead, from the task file or its history |
| `fold ID [--keep-log N]` / `fold --all` | move the closed part of a task file to `<task folder>/History/<id>.md`, word for word: the answered questions and all but the last `fold.keep_log` Log lines. `--all`: every task the check names. Refused in `03-Implementation` and `04-CodeReview`. See "Folding a task's history" |
| `next-id [--source S]` | the id the next new task gets |
| `next-plan "TITLE"` | the path for a new plan (`<plans_dir>/<YYMM>-<NN>-<Title>.md`) |
| `new --title --type --priority [--problem/--problem-file] [--state 00/01] [--source] [--owner P] [--external-ticket K]` | create a task; `--external-ticket` the ticket of another system the task belongs to (its key or its web address; the header gets the line only then); `--owner` a person from `people` (default `null`; the `default_owner` is stored as `null`); the header gets `pr: null` on a git board, `rev: null` on an svn board |
| `move ID STATE [--reason] [--branch] [--pr N \| --rev N] [--tokens] [--force]` | move with flow checks, Log line and the versioned move (`git mv` / `svn mv`); `--pr` on git boards, `--rev` on svn boards (the other flag is refused with a message naming the configured vcs) |
| `log ID TEXT` | append a Log line |
| `ask ID (--for ROLE \| --to PERSON) TEXT` | add an open question with the next number; `--to Robin` = `--for user` with the text prefixed `@Robin: ` |
| `answer ID QN TEXT [--answered-by] [--via] [--no-decision] [--waiting]` | record an answer (+ Decisions line); anyone may answer any open question; `--answered-by` is a person or a role: required with strict ownership (without it the command stops, nothing is written), default `tb me`, else `user`, with open ownership |
| `decide ID TEXT [--decided-by]` | record a decision; `--decided-by` as `--answered-by`; a decision starting `owner:` is refused (use `set owner=`) |
| `me [NAME] [--board-commits on\|off]` | print (exit 1 when not set; a second line `board commits on` when opted in) or set the person working in this checkout and its opt-in for board commits (`local.json`; coordinator checkouts only, see Board commits) |
| `set ID key=value ...` | title, type, priority, waiting_on, blocked_by, plan, branch, the review field: `pr=77` or `pr=#77` on git boards, `rev=12` or `rev=r12` on svn boards (the other field is refused), and the optional `external_ticket=PROJ-123` (a ticket key or its web address, text without spaces; `=null` clears it; a file without the line gets it at the end of its header) |
| `set ID owner=P [--decided-by G] [--force --reason R]` | set the owner (alone, not with other keys): header, Decisions line and Log in one write; G is a person, default `tb me`. Strict ownership: G must be the current owner, else refused; `--force --reason` overrides and records it; the line is `- <date>, G: owner: P (transferred from <old>)` (`; forced: R`). Open ownership: anyone may, also a third person; the line is `- <date>, G: owner: P (set by G, from <old>)`; `--force` is refused. Same owner: no change. `owner=null` or the `default_owner` stores `null` |
| `migrate-owner [--dry-run]` | one-off format conversion: add `owner` after `priority` in every task file without it (the latest `owner:` Decisions line, else `null`; a `default_owner` name becomes `null`); no Log line, no `updated` change; idempotent; reports unknown names and header/decision mismatches |
| `section ID NAME --text/--file` | rewrite Problem, Approach or Acceptance |
| `serve [--no-update] [--port N] [--idle-exit MIN] [--no-commit]` | run the web board; it updates the checkout periodically unless `--no-update`; `--idle-exit MIN` stops it after MIN minutes without any request (the watcher starts its board so; by hand: no idle exit); it commits its own answers and notes when `local.json` has `board_commits` on, unless `--no-commit` (see Board commits) |
| `watch [--for DEV] [--once] [--quiet S] [--hold S] [--no-server] [--no-update] [--update-seconds N] [--port N] [--no-parent-check]` | update the checkout periodically, wait for input for the supervisor (with `--for DEV`: for that dev's coordinator, see Coordinator watcher), print it, exit; `--quiet` and `--hold` override `watch.quiet_seconds` and `watch.hold_seconds` for this watcher; it stops when its session ends unless `--no-parent-check` (see Lifecycle) |
| `run [--by WHO] [--wait [--timeout S]] RESOURCE [-- COMMAND ...]` | run a heavy command in a slot of its resource (see Slots for heavy commands): the resource's `command` of `board.json`, or the one after `--`. `--wait`: queue for the slot and run when it is this one's turn (the projects of the machine take turns; inside a project first come, first served); `--timeout S` gives up after S seconds of waiting (exit `75`). Exit code: the command's own; `75` with a `BUSY: ...` line when (without `--wait`) no slot is free, others wait in the queue or free memory is under the floor (nothing was run). The run is recorded in the machine's ledger. Options go before the resource |
| `slots` | the resources, how many of each one's slots are in use and by whom, who waits for one (in the order they get it), the free memory and the slots folder |
| `slots set RESOURCE [--slots N] [--min-free-mb MB] [--clear]` | this machine's own number of slots and memory floor of a resource (`machine.json` in the slots folder); `--clear` goes back to `board.json`'s values |
| `runs [RESOURCE] [--head REV] [--last N] [--all]` | the recorded runs of this repository, newest first (`--all`: of every repository on the machine; their runs are labelled `(other repository)` and judged only by their own `custom` field). With `--head`: exit 0 when the resource's own command passed on that revision with a clean tree (a `tb run <resource> -- <command>` never counts, even when the words equal the configured command), else 1; REV is a commit hash, at least 7 of its first characters, or an svn revision number |
| `done "MESSAGE" [--no-push]` | the supervisor's end of a wake: the check (any problem: printed, exit 1, nothing committed), then one commit of the task files (`watch.update_paths`, plus the `handover` file when it lies outside them) through the vcs backend: git `add -A` of those paths, commit and push (`--no-push`: commit only); svn `add --force` and commit. The message gets the prefix `tasks: ` unless it has it. Refused off the main line like every write; nothing to commit: says so, exit 0. Prints `committed a1b2c3d (tasks: ...); pushed` / `committed r57 (tasks: ...)` |

States can be given as `02-Ready`, `02`, `2` or `ready`. Every write command takes `--by` (default
`supervisor`), the actor of its Log line; a `--by` containing `(board)` is refused, so only the web board writes
the watcher's marker.

Guarantees of every write command:

- it runs only in a checkout of the main line (`main_branch`). git: the task folder's checkout is on that branch
  (`git rev-parse --abbrev-ref HEAD` in the folder), or the folder is in no git checkout at all, or git tracks
  nothing in it (a private, untracked task folder does not change with the branch); on a feature branch or a
  detached HEAD it refuses with "The task folder is in a git checkout of branch 'x', not of 'master'; task files
  change on master only". svn: the folder is in a working copy of `^/trunk` (`svn info`), or in no working copy
  at all; in a branch working copy it refuses with "... working copy of '^/branches/x', not of '^/trunk'";
- it sets `updated`, appends the Log line, and keeps `waiting_on` consistent with the open questions;
- it refuses an edit that would add a consistency problem, and writes atomically under the checkout's write
  lock (`log/write.lock`, shared with the periodic update; when it stays busy for 5 s the write fails with
  "could not write" and you retry);
- `move` checks the allowed moves and preconditions (`taskboard/workflow.py`, with per-type overrides in
  `type_rules` in `board.json`, below: a `research` task needs no branch, skips 04 and 06 and always needs
  `--tokens` at Done) and moves versioned files with `git mv` (`git ls-files --error-unmatch`; the rename is
  staged) or `svn mv` (`svn info`; history follows the file), a plain rename otherwise. Into 04-CodeReview it
  needs `branch` and the review field (`tb move T012 codereview --pr 77` / `--rev 12`); landing from 04/05 (or from 03, for a type whose
  `type_rules` allow it) into 06/07 needs a `--reason` (e.g. 'merged PR #77 into master, reviewer approved' / 'merged into trunk r57,
  reviewer approved'), Done after a review needs `--tokens`; into 05-UserReview it needs an open question for the
  user, which `--ask "<question>"` (with `--to <person>` to address it) adds with the move. A task in 03 or 04
  takes no question for the user (`ask --for user` and `--to` are refused there, a task with one can't move into
  04, `check` flags one that waits on the user): the web board takes no answer in those states;
- it never commits; it prints a suggested commit message (`commit: tasks: ...`). The exceptions are `tb done`
  (the supervisor's own commit of the task files at the end of a wake) and the web board of a coordinator
  checkout that opted in (Board commits).

Exit codes: 0 ok, 1 refused or problems found, 2 config error.

## Config: `board.json`

Plain JSON; keys starting with `_` are ignored (use them for comments). Paths are relative to the repo root.

| Key | Default | Meaning |
|---|---|---|
| `title` | `Task Board` | shown in the web board header |
| `repo_root` | `../..` | the repo root, relative to this config file |
| `vcs` | `git` | the version control of the checkout: `git` or `svn`; chooses the backend and the review header field (`pr` / `rev`); anything else is a config error |
| `main_branch` | `master` for git, `trunk` for svn | the main line; task files change only in a checkout of it. svn: `trunk`, `^/trunk` and `/trunk` all mean `^/trunk` |
| `ownership` | `strict` | who may set a task's owner and whether answers must name their author: `strict` = only the current owner transfers a task (`--force --reason` for anyone else) and `--answered-by` / `--decided-by` are mandatory; `open` = anyone sets the owner and the two flags default to `tb me`, else `user` |
| `plans_dir` | `AI/Plans` | where `next-plan` numbers plans |
| `types` | bug, feature, refactor, docs, research, ops | allowed `type` values |
| `roles` | user, supervisor, executor, reviewer, researcher | who may be named in `waiting_on` and questions; must include user and supervisor |
| `people` | `[]` | the people who answer, decide and own tasks, as written in task files (`["Alex", "Robin"]`): single words, no duplicates, no role names. With `[]` the board answers as `user`, and `owner` can only be `null` |
| `default_owner` | none | the person a task's `owner: null` means (`"Alex"`); must be one of `people`. Without it `null` means unowned and the owner filters have no default person |
| `host`, `port` | `127.0.0.1`, `5070` | web board address; `host` is loopback only (no authentication; `allowed_hosts` in `local.json` opens the board to the network, see there); `tb serve --port N` / `tb watch --port N` override the port |
| `refresh_seconds` | `5` | how often the web board checks for file changes |
| `column_limit` | `50` | how many cards a column of the web board shows before its "Show all" link; `0` shows every card. The search and `tb` always cover every task |
| `fold` | `{"warn_chars": 10000, "keep_log": 20}` | `warn_chars`: `tb check`, `tb board` and `tb done` print one `warning:` line naming the tasks that carry more closed history than this (answered questions and Log lines before the last `keep_log`, in characters; tasks in 03, 04, 07 and 08 are left out); `0` = no warning. `keep_log`: the Log lines `tb fold` leaves in the task file (at least 1) |
| `ticket_url` | - | where a task's `external_ticket` key is found on the web, with `{ticket}` in place of the key: `"https://tracker.example/browse/{ticket}"` (http or https, the placeholder once). The task page then links the key, and `tb show` prints the address; without it a key is shown as text. A ticket that is itself a web address is linked as it is |
| `resources` | `{}` | the commands that are heavy on the machine, run through `tb run <name>` (see Slots for heavy commands): `{"suite": {"slots": 1, "command": "python -m pytest -q", "min_free_mb": 3000}}`. `slots` (default `1`, 1 to 64): how many of its commands run at once on a machine; `command` (optional): what `tb run <name>` runs without a command of its own, through the shell; `min_free_mb` (default `0` = no floor): the free memory a run needs to start. Names are lowercase words |
| `watch.quiet_seconds` | `120` | the watcher reports after this long without further input |
| `watch.hold_seconds` | `0` | the watcher reports only when at least this long passed since the first input of the batch (a whole number of seconds; `0` = no hold); the hold starts when the first board line or waking INCOMING key is seen, so several answers over a slow conversation become one wake. `Wake now` overrides it; an update conflict or failure (exit 3) is never held |
| `watch.poll_seconds` | `5` | how often the watcher looks at the files |
| `watch.update_seconds` | `60` | seconds between the periodic updates of `tb serve` and `tb watch`; `0` = off; 1-9 are refused |
| `watch.update_paths` | `["AI"]` | the task folders (relative, inside the repo, no `..`). git: the folders whose uncommitted edits pause the update (git updates the whole checkout); svn: the folders that are updated, never the code |
| `watch.update_when_dirty` | `false` | `false`: no update while these folders hold uncommitted changes (untracked / unversioned files don't count, staged and added ones do); `true`: update anyway; git refuses a fast-forward that collides with a local edit (reported as a failure), svn merges and a conflict stops updating |
| `watch.board_idle_minutes` | `15` | a board started by `tb watch` stops after this many minutes without any request (`tb serve --idle-exit`); `0` = never |
| `handover` | none | check of the supervisor's live-state file: `tb check`, `tb board` and `tb done` print a `warning:` line (never a problem, the exit code stays 0) for each finding. Size: `max_lines` (60) and `max_chars` (6000) are the limits of a board with no task in work; every task from `01-Refinement` to `06-Deploy`, over all sources, adds `lines_per_task` (1) and `chars_per_task` (100) to them (`0` keeps a limit fixed), and the warning names the limit and by how much the file is over it. `max_line_chars` (160): a line over it counts as finished-work history. Content: the finished tasks (`07-Done`, `08-Dropped`) the file names by id anywhere but under a `## ` heading that starts with `Notes`, where a finished task may stand as the source of a pitfall. `path` (default `AI/SupervisorHandover.md`, relative to the repo root) is the file. Without the key, or with the file missing, the check is silent. Nothing is trimmed automatically |
| `reload.budget_bytes` | `20000` | read by the SessionStart reload hook (`tb` only validates it: a whole number of at least 1): the most the hook prints of the files it injects, so Claude Code keeps the output inline instead of persisting it to a file. Handover files (names ending in `Handover.md`) are never dropped; another file that does not fit becomes a one-line pointer. Details in the hook's docstring and below |
| `type_rules` | a built-in `research` entry (the one below) | per-type overrides of the move rules, `{type: rules}`; a type without an entry follows the default flow. Details below |
| `sources` | - | task folders: `name`, `root`, `prefix` (default `T`, unique), `editable` (default false) |

### `type_rules`

Each key is one of `types`; its value may hold these keys (all optional; states are written as `03-Implementation`,
`03` or `implementation`):

| Key | Meaning |
|---|---|
| `moves` | `{state: [states]}`: replaces the allowed moves out of that state for this type (other states keep the default moves) |
| `refuse` | `{state: [states]}`: moves out of that state that are refused with a message naming the type; must not also be in the type's allowed moves |
| `no_branch` | `true`: the type moves into 03-Implementation without a `--branch` |
| `tokens_from` | `[states]`: a move into 07-Done from one of these states needs `--tokens` |

Backward moves still need a `--reason`, and the other preconditions (open questions, sections, the review
field for 04-CodeReview, a reason for landing) are unchanged. `tb show` lists the next states for the task's
type. An unknown type or key, an unknown state, or a `refuse` entry that is also an allowed move is a config
error. The built-in fallback (used only when `board.json` has no `type_rules` key; `{}` means no overrides) is
the `research` entry shipped here: research tasks have no branch, review or deploy.

A project built without code review carries one more entry per other type, which takes 04-CodeReview out of the
type's path and lets a task land from 03 (give the review field with the landing move, e.g. `tb move T012 done
--pr 77 --reason ... --tokens ...`). The web board leaves out the column of a state that no type can move into
while it holds no task. A type added to `types` later needs the same entry:

```json
"feature": {
  "moves": {"03-Implementation": ["01-Refinement", "02-Ready", "05-UserReview", "06-Deploy", "07-Done", "08-Dropped"],
            "05-UserReview": ["01-Refinement", "02-Ready", "03-Implementation", "06-Deploy", "07-Done", "08-Dropped"]},
  "refuse": {"03-Implementation": ["04-CodeReview"], "05-UserReview": ["04-CodeReview"]}
}
```

```json
"type_rules": {
  "research": {
    "moves": {"03-Implementation": ["01-Refinement", "02-Ready", "05-UserReview", "07-Done", "08-Dropped"],
              "05-UserReview": ["01-Refinement", "02-Ready", "03-Implementation", "07-Done", "08-Dropped"]},
    "refuse": {"03-Implementation": ["04-CodeReview", "06-Deploy"], "05-UserReview": ["04-CodeReview", "06-Deploy"]},
    "no_branch": true,
    "tokens_from": ["03-Implementation", "05-UserReview"]
  }
}
```

Several sources: e.g. a private, untracked folder next to the project's tasks. A source that must not be named
in a tracked file goes into this checkout's `local.json` instead (below); it is appended to `board.json`'s:

```json
"sources": [
  {"name": "tasks", "root": "AI/Tasks", "prefix": "T", "editable": true},
  {"name": "private", "root": "PRIVATE_Tasks", "prefix": "P", "editable": true}
]
```

The folder needs the same nine state folders. Commands find the source from the id's prefix; `new` uses the
first source unless `--source` names another. `blocked_by` may name tasks of any source.

### `local.json` (per checkout, not versioned)

`{"me": "Alex"}` next to `board.json`, written by `tb me Alex`, ignored by version control
(`.claude/board/.gitignore` for git, which also ignores `log/`; `svn:ignore` for svn). It names the person
working in this checkout: the person every write of this checkout's web board is made as, and with open
ownership the default of `--answered-by` and `--decided-by`. `me` must be one of `people`; otherwise every
command stops with a config error until `tb me <name>` fixes it.

Optional `board_commits`: `true` (written by `tb me <name> --board-commits on`, `off` writes `false`) lets this
checkout's board commit its own answers and notes (Board commits); only coordinator checkouts set it, never the
supervisor's.

Optional `role`: `"supervisor"` (written by `tb me <name> --role supervisor`, `--role none` removes it) makes
the SessionStart reload hook inject the supervisor role into every Claude Code session of this checkout, also
after `/clear` (subagents and sessions in an agent's worktree get nothing); only the supervisor's checkout sets
it. `tb` only validates it (the value must be `"supervisor"`).

Optional `sources`: more task folders for this checkout only, same keys as in `board.json`, e.g.
`{"me": "Alex", "sources": [{"name": "private", "root": "PRIVATE_Tasks", "prefix": "P", "editable": true}]}`.
Names and prefixes must not clash with `board.json`'s sources. `tb me` keeps them when it changes `me`.

Optional `reload`: a list of repo-relative paths, e.g. `{"reload": ["notes/Handover.md"]}`. `tb` only validates it
(a list of non-empty relative strings without `..`); it is read by the SessionStart reload hook
(`.claude/hooks/reload.py`), which prints each existing file after the hook's own files in the same
`===== path =====` framing, and a one-line note for a file it cannot read. The hook also skips the body of a skill
(`.claude/skills/<name>/SKILL.md`) in its list on `compact` when the transcript shows that skill invoked (the harness
re-lists it itself), with the note `skill <name>: already in context`, and keeps its output within
`reload.budget_bytes` of `board.json` (handover files first in priority, a pointer for a file that does not fit, a
summary line at the end). A missing or invalid `local.json` changes nothing in the hook's output. `tb me` keeps
the key.

Optional `allowed_hosts`: the names and addresses by which this checkout's web board may be reached from other
machines, e.g. `{"me": "Alex", "allowed_hosts": ["192.168.1.20", "devbox.local"]}`: what a browser on the network
types before `:<port>`, usually this machine's LAN address and its host name. Without the key (or with `[]`) the
board is loopback only. With it the board listens on every network interface of the machine (`0.0.0.0`; `::`
when `host` is an IPv6 address) and accepts requests addressed to a loopback name or to one of the entries;
`host` stays the loopback address the watcher and the local browser use. Entries are host names or IP addresses
without port, scheme or wildcard (IPv6 without brackets); anything else is a config error. The board has no
authentication: everyone who can reach the port can read every task and plan, answer questions, add notes and
wake the session, and every such write is made as this checkout's `tb me` person. Set it only in a network you
trust, and limit the port with the machine's firewall where that is not everyone on it. It is read when the
board starts: stop a running board (or let it stop by its idle exit) after changing it. `tb me` keeps the key.

## Web board

`tb serve` (or `tb watch`, which starts it) -> http://127.0.0.1:5070/. One column per state (each scrolls on a
wide window; one line per state on a phone, see below), filters (type, priority, owner, "Waiting on: me / everyone", and the source on a
board with several task folders), a keyword search (id,
title, owner, external ticket, text; a task number such as `123` or `T123` and Enter opens that task directly), the check's problems, and a page per task that follows the task when it moves.

A board stays usable with thousands of tasks because a page shows only part of them. A column shows its first
`column_limit` cards (50) in its order: by priority, then by task number; the two final states, `07-Done` and
`08-Dropped`, show the newest first (by `updated`). The header then reads `50 of 550`, and "Show all 550" below
the cards opens the column in full (`?all=<state>` in the address, once per column; "Show 50 only" goes back). A
task that waits on you and a file the board can't read are never left out. The search runs on the server over
every task of every state, whatever the columns show: the page fetches the board with the search text a moment
after the last keystroke, every word must occur (as part of a word, in any case), and the count reads `2 of 550`.
The search matches a task's folded history too (`tb fold`), and the task's page links that history, which opens
as a read-only page. The search text is kept for the browser tab, not in the address; `/?q=<words>` works as a link. The board reads
the task files through a cache (`cache.py`): a file is parsed again only when its size, modification time or file
number changed, and a file written in the last seconds is always read again. Writes never use the cache.

On a phone (a window narrower than 720px) the same pages are laid out for one hand; a wider window shows none
of this. The board lists the tasks that wait on you first, each with its state, or says that nothing waits on
you. Below them every state is one line with its count: a tap opens or closes it, and the states you opened stay
open (kept per browser in localStorage). While a search is typed in or "Waiting on: me" is chosen, every state
that holds cards is open instead and the list is left out. The filters sit behind the "Filters" button next to
the search; the button names how many are set. A task page shows "Your input" first with larger buttons, then
the header fields behind "Details" (open or closed as you left it), then the task's text. Without scripts every
state is open and the filters show.

Cards of
tasks with an owner show `owner <name>`, cards of tasks with an `external_ticket` its key (of a web address the
last part of its path); the task page links the ticket (`ticket_url`, or the ticket's own address). The task page shows the owner after its path (`owner Alex (default)`
for `null`). The owner filter (with `people` only) uses the effective owner, so choosing the `default_owner`
includes the `null` tasks. The "Waiting on" dropdown (`-`, `me`, `everyone`; the choice is kept per browser in localStorage) and the
"waiting on you" badge: `me` is per person: with `people` configured and `tb me` set, a task waits on them when
it has an open question for the user addressed `@<them>:`, or one without an address and they own the task;
without people or without `tb me`, any open question for the user (`waiting_on: user`). `everyone` shows every
task with an open question for the user, for any person (any dev may answer any question). The board never changes
owners (owners are set through `tb set`). On a task outside 03-Implementation and
04-CodeReview anyone can answer any open question (questions for the user first, each tagged with its role) or
add a note. With `people` configured, every write is made as this checkout's `tb me` person (`local.json`): the forms
show it read-only ("Answering as Alex"), the header shows "You: <name>", and there is no person picker and
no cookie (each developer has their own checkout). Without `tb me` the board refuses writes with the message to
run `python .claude/board/tb.py me <name>`. The answer is written under that name
(`(answered <date>, Alex, for user)`, `- <date>, Alex: Q3 → ...`, Log `Alex (board): answered Q3.`).
A question whose text lists options as `(a) ... (b) ... (c) ...` (letters in order, at least two; they may span the
question's indented lines; `(recommended ...)` inside an option marks the recommended one) is answered with one
button per option and an optional comment; the answer is written as `<letter>: <option text>` (the recommended
marker left out), then `; <comment>` when given. A question without options keeps the free-text form.
The board writes only in a checkout of the main line, only when the file is unchanged since it was displayed,
never moves files and commits nothing except, in a coordinator checkout that opted in, the one task file of its
own answer or note (Board commits); requests must address it by a loopback host (or one of `local.json`'s
`allowed_hosts`) and its port.

Plans open read-only at `/plan/<file>` (files in `plans_dir` only), rendered as CommonMark with tables
(markdown-it-py; raw HTML is shown as text). A task's `plan:` field and every existing plan path in its text and
questions (`AI/Plans/....md`) link there; inside a plan, links to other plans and to task files lead to the plan
and to the task (by id). The header's sun/moon switch changes the theme (dark by default); the
choice is kept per browser in localStorage. The colour tokens live in `static/base.css`, the project's theme
file. Optional images in `brand/` next to `board.json` add the project's mark, favicon and background art: the
board uses a file when it exists under one of the names in `brand/README.md` (`mark.svg`, `favicon.ico`,
`background.webp`, ...) and keeps its plain look otherwise; nothing is configured, and only those names are
served (at `/brand/<name>`). Over the art the header turns translucent, while columns, cards and the task and
plan panels stay opaque, so text never sits on the picture.

The header's "Wake the supervisor now" button (in a coordinator checkout with board commits on: "Wake
<me>'s session now") ends the watcher's wait at once (Watcher, "Wake now"): it POSTs to `/wake`, which writes
the marker `log/wake-now.json` as this checkout's person and sends the browser back to the page it was on
("Wake requested" in the header); no task file changes, nothing is committed.

The header also shows the state of the periodic update ("Updated a1b2c3d, 14:02" / "Updated r123, 14:02",
"Update paused: waiting for local task edits to be committed and pushed (2 files)", "Update failed: git fetch
failed: ..., retrying" / "Update failed: E170013 ..., retrying", "Update stopped: local and origin diverged; pull
--rebase or push manually", "Update stopped: conflict in ...", "Update off: the checkout is on branch 't012-x',
not 'master'; ...") and, with board commits on, `Board commits on` (or `Board commits off: <vcs> is not on PATH`;
the board then only writes). `GET /api/update` returns the update state as JSON (`status`, `message`, `revision`
= the short HEAD commit or the working-copy revision, `vcs`, `last_attempt`, `last_ok`, `failures`,
`conflicts`, `text`, `level`). A board started with `--no-update` shows nothing and `/api/update` says `off`.
`GET /api/fingerprint` returns the file fingerprint the pages poll and `board`, this checkout's board identity
(Lifecycle). Open pages refresh through the file fingerprint; a form opened before an update that changed its
task is refused with "The file changed since you opened it" and keeps the typed text.

## Folding a task's history

`tb fold <id>` keeps a long-running task file short without losing a word. It moves the answered questions
(each with its indented continuation lines) and the Log lines before the last `fold.keep_log` (20) to
`<task folder>/History/<id>.md`, and leaves in the task file the header, Problem, Approach, Acceptance, the open
questions, every decision and the recent Log. At the top of a folded section stands one line that is written
anew at every fold, for example `Folded: 63 answered questions (Q1 to Q63) in AI/Tasks/History/T012.md`. The
fold adds a Log line and does not touch `updated`.

- The history file has the sections `## Questions` and `## Log`; a later fold adds to them. Its name has no
  slug, so nothing that looks for task files finds it, and it stays in place when the task changes its state.
  `tb done` commits it with the task files.
- `tb ask` numbers the next question after the highest number in the file and the history. `tb show ID Q<n>`
  prints a question from either; `tb find` and the web board's search match the history too; the task's page
  links the history, which opens as a read-only page.
- The history file is written first, then the task file, both under the write lock; when the task file cannot be
  written, the history is put back as it was. Should a fold be cut off between the two writes, `tb check`
  reports the questions that are now in both files, and `tb fold <id>` again removes them from the task file
  without writing them twice. A question that is in the history with another text stops the fold.
- `tb check` also reports a task file whose `Folded:` line names a history that is not there.
- Nothing folds by itself. The check names the tasks to fold (`fold.warn_chars`); `tb fold --all` takes them.

## Periodic update

`tb serve` and `tb watch` keep the checkout current: every `watch.update_seconds` the backend of `vcs` runs one
update. `taskboard/update.py` holds the schedule, the reporting and the header's state; the update itself and
its rules are in `taskboard/vcs/git.py` and `taskboard/vcs/svn.py`. The statuses are shared: `ok`, `changed`,
`conflict`, `dirty-skip`, `busy`, `error`, `no-vcs` (the client is not on PATH or the repo root is no
checkout: updating is disabled for the run), `off`; `off-branch` and `diverged` only happen with git.

### git

Every interval: `git fetch` and a fast-forward of the main branch from its upstream. git cannot update one
folder, so the whole checkout moves; uncommitted code edits elsewhere are fine unless the incoming commits
touch the same files, and then git refuses the fast-forward (reported as a failure; the tools never stash, reset
or force anything). The rules, in this order:

1. **Not on the main branch** (a feature branch, a detached HEAD): nothing happens, status `off-branch`
   ("Update off: the checkout is on branch 'x', not 'master'; updating resumes on master"). Not a failure.
2. **Unmerged paths** in the update paths (a merge or rebase the user runs left conflicts): status `conflict`,
   nothing is fetched or merged until the user finishes or aborts it with git.
3. **Local task edits pause it** (`update_when_dirty: false`): while the update paths hold uncommitted changes
   (staged or modified; untracked files don't count) nothing is fetched ("waiting for local task edits to be
   committed and pushed (N files)").
4. `git fetch --no-write-fetch-head --quiet` (plain `git fetch --quiet` on git older than 2.29), then the branch
   against `@{u}` (`git rev-list --left-right --count HEAD...@{u}`):
   - **ahead only** (unpushed commits): paused like local edits ("... (N unpushed commits)"); pushing ends it;
   - **ahead and behind** (diverged): status `diverged`, "local and origin diverged; pull --rebase or push
     manually"; nothing is resolved automatically; the watcher wakes the supervisor once (exit 3);
   - **behind only**: `git merge --ff-only @{u}` under the write lock, after the checks of 1-3 are repeated
     under it;
   - neither: `ok`.
   No upstream branch is a failure ("master has no upstream branch (git branch -u origin/master)").

Only the fast-forward holds the write lock (the fetch and the checks before it only read). Nothing can prompt
(`GIT_TERMINAL_PROMPT=0`, `GCM_INTERACTIVE=never`, no stdin); credentials are never read, stored or logged (git
uses whatever credential helper or SSH agent is already set up). A second updater's cycle is `busy` while git's
own `.git/index.lock` exists.

### svn

Every interval: `svn update --non-interactive --accept postpone <update_paths>` (default `AI`, never the code;
the working copy's `AI` is then often newer than the code folders, which is harmless: `sv sync`, `sv land` and a
full `svn update` equalize it, see `.claude/svn/README.md`). The rules:

- **A conflict stops it.** With a text, property or tree conflict in the update paths (`svn status`) nothing is
  updated. The tools never resolve anything. Recovery: `svn revert <file>` (gives back the incoming version),
  redo your change with `tb`, commit; updating resumes by itself.
- **Local edits pause it** (`update_when_dirty: false`): while the update paths hold uncommitted changes
  (unversioned `?` files don't count, added ones do), nothing is updated ("waiting for local task edits to be
  committed (N files)"). Committing the task edits ends the pause. This avoids the common conflict (two Log
  lines appended to the same task). With `update_when_dirty: true` the update merges, and a conflict stops it.
- The whole cycle (status, update) runs under the write lock. `--non-interactive` on every command: no prompt
  can hang the process; credentials are never read, stored or logged (cached credentials only). A second
  updater's cycle is `busy` on svn's working-copy lock (`E155004`).

### Both

- **One updater per checkout.** `tb serve` updates in a background thread; `tb watch` updates in its own loop
  and starts its board with `tb serve --no-update`. A second updater (a board started by hand) is harmless: the
  write lock and the client's own lock make a cycle `busy`, and it is retried at the next interval; `tb watch`
  prints a note when it finds such a board. `tb watch --once` and `tb board` never update. `tb serve` starts its
  update thread only when its port is free. When the port is taken (another board, e.g. a coordinator's and a
  supervisor's on one machine, or another program) `tb serve` exits 1 with a message naming the port, the options
  (`--port N`, or `port` in board.json) and how to see which program listens there
  (`netstat -ano | findstr LISTENING | findstr :5070` on Windows, `lsof -iTCP:5070 -sTCP:LISTEN` elsewhere): an
  agent never stops what holds the port, the user does; `tb watch` shows it as `BOARD FAILED: ...` (exit 2). `tb watch` also
  refuses a board on its port that is not this checkout's (see Lifecycle). There is deliberately no automatic
  fallback port: two boards on one checkout would race on the same files.
- **The write lock.** Within the board process a web write waits at most 5 s for a running update and then
  fails with "Could not write the file ... being updated", keeping the typed text. Across processes it is an
  OS lock on the file `log/write.lock` (msvcrt.locking on Windows, flock elsewhere), held on an open handle;
  the file stays on disk. The OS releases the lock when the holder's process ends, so a crashed `tb` never
  blocks the others and there is nothing stale to clean up. A writer waits up to 5 s for it, then fails with
  "could not write" and you retry. `TB_WRITE_LOCK` overrides the lock path (the tests use it). Replacing a task
  file is retried for about a second while Windows reports it as open in another process (a reader, a virus
  scanner).
- **Failures** (offline, authentication, a refused fast-forward, timeout after 120 s): the board keeps working
  on the local files. The first failure and every new message are printed once, repeats are silent, recovery
  prints "update ok again"; after 3 failures in a row the interval backs off to 5 minutes.
- **Logs:** `tb serve` prints one line per state change (for the watcher-started board in `log/server.log`).
  Successful polls (`/api/fingerprint`, `/api/update`, `/static/`) are not logged; errors and other requests are.
  A `server.log` over 1 MB is moved to `server.log.1` (one backup) when the watcher starts the board.

## Watcher

`tb watch` (supervisor session, started in the background; see `.claude/skills/board-watch/`; a coordinator's
`tb watch --for <dev>`: see Coordinator watcher) wakes the supervisor by exiting:

- **exit 0** with `BOARD INPUT:` for new Log lines `- <date> <name> (board): ...` of this checkout's board (old
  `user (board):` lines included), and/or `INCOMING (git pull, <old7> -> <new7>):` / `INCOMING (svn update,
  rA -> rB):` for other devs' input that arrived with an update: new tasks, new open questions for the
  supervisor, tasks now waiting on the supervisor, and board lines written on another dev's board. Whoever moved
  the local revision counts (the watcher, the supervisor's own `git pull` or `svn update`, a board that updates
  itself): the watcher looks at it on every poll (git: `git rev-parse HEAD`, only while the checkout is on the
  main branch; svn: the working-copy revision of the first update path, `svn info`) and reports what is new
  since it moved. The supervisor's own `tb` edits (which don't move the revision) never count. With git, HEAD
  moves that are only commits made in this checkout (every `git reflog` entry since the last look is a
  `commit`) are the supervisor's own and never count, and after any other move only tasks whose files changed
  between the two commits count (`git diff --name-only`), so an uncommitted `tb move` made in the same poll as
  a pull is not input; switching to a feature branch and back is not input either (off the main branch the last
  state is kept). svn cannot tell those apart, so every new key of a moved revision counts (known limitation:
  the supervisor's own task, committed and updated within one poll interval, is reported once). While an update
  runs (git: `.git/index.lock`; svn: locked paths in `svn status`), or when the revision moves while the files
  are read, it keeps the last state and looks again at the next poll, so input is never absorbed half-way. A
  failed look at the revision after one was seen also keeps the last state. A lock present for about 100 s (20
  polls in a row) prints one note (`git index is locked; remove .git/index.lock if no git command is running` /
  `the update paths are locked; run svn cleanup if no svn command is running`) without exiting; it re-arms after
  the lock clears (a crashed command's stale lock). With `--no-update` none of this runs. The `WAITING ON
  SUPERVISOR` list follows the report.
- **What wakes it.** Not every key starts a batch: a board line written on this checkout's board, a new open
  question for the supervisor (`question`) and a task now waiting on the supervisor (`waiting`) do. A new task
  (`task`) and another dev's board line (`board`) are reported with the next wake but never cause one (session
  start and `tb board` show them anyway). An update conflict, a divergence or 3 failed updates (exit 3) wake it
  whatever else is pending, held by nothing.
- **When it wakes.** A batch is reported when nothing more arrived for `quiet_seconds` AND at least
  `hold_seconds` passed since its first input. So a burst, or a slow conversation on the board, arrives as one
  report.
- **Wake now.** The marker `log/wake-now.json` (`{"by": "Alex", "at": "2026-10-20T10:00:00"}`, written by the
  board's header button through `POST /wake`) ends the wait at the next poll: hold and quiet are ignored, the
  marker is deleted, and the report is preceded by `WAKE NOW: requested by Alex at
  2026-10-20T10:00:00`. With nothing pending it prints that line and the WAITING ON section and still exits 0.
  A marker that exists when a watcher starts is deleted without a wake (it was meant for a watcher that was
  not there; session start shows what waits).
- **What it prints.** After the lines of every task that has board lines, or a `waiting` key in INCOMING, an
  indented block with the task's state, `waiting_on` and owner, and one question/answer pair per question the
  board lines answered (`answered Qn`): the question's first line (cut at 160 characters) and the answer as
  recorded in the task file (cut at 300), so the supervisor needs no `tb show` for the usual case. A note needs
  no extra line (its text is in the log line). For example:

  ```
  BOARD INPUT:
    T012: - 2026-10-20 Alex (board): answered Q2.
          state 01-Refinement, waiting on supervisor, owner Alex
          Q2: Which format should the export use? (a) CSV (recommended) (b) JSON
          answer (Alex): a: CSV
  WAITING ON SUPERVISOR:
    T012 Export (01-Refinement)
  ```
- **exit 3** with `UPDATE STOPPED: unmerged paths ...` / `UPDATE STOPPED: conflict in ...`, `UPDATE STOPPED:
  local and origin diverged; ...` (git) or `UPDATE FAILING: 3 <vcs> updates in a row failed (...)`. Each
  conflict, divergence or failure wakes the supervisor once: `log/watch-update.json` remembers it, so a restarted
  watcher keeps watching (and keeps the board running) instead of exiting again for the same one. A single
  failure only prints a line; a pause (local edits, unpushed commits) or `off-branch` never wakes it.
- **exit 4** with `SESSION GONE: <image> (pid N) ended; the watcher stops` when the session that started it is
  gone (see Lifecycle). Nobody normally reads it; a live session that sees it restarts the watcher.
- **exit 2** when the board can't be started, or with `BOARD FAILED: port 5070 is held by another task board
  (another checkout or project, or an older board version) or another program: use --port N. An agent never
  stops what holds the port; the user does (to see which program it is: ...)` when the port answers but not with
  this checkout's board; **130** on Ctrl+C.

The first update runs at start, before the base is taken: input that arrived while no watcher ran is already in
the files (session start and `tb watch --once` show it). While nothing arrives the watcher prints nothing and
never exits; it costs no model usage. The supervisor's end of a wake is `tb done "<message>"`: the check, then
one commit (and push) of the task files, so the next `watch` starts from a clean checkout.

## Slots for heavy commands

Several agents work on one machine at the same time, each in a worktree or working copy of its own. What
overloads the machine is not their number but a few commands: the full test suite with its parallel workers, a
data rebuild. A project names those as `resources` in `board.json`, and the agents run them through `tb run`:

```bash
tb run --wait --by "executor T012" suite          # the resource's command from board.json, queued for the slot
tb run --wait suite -- python -m pytest test/ -q  # a command of its own in the same slot
tb slots                                          # who holds what, who waits, and the free memory
tb runs suite --head 1d98eafb                     # did the suite pass on this head? exit 0 = yes
```

- **A slot is taken by a command, not by an agent**, and only while the command runs. Everything else an agent
  does (reading, editing, the test files it works on) is not limited.
- **One folder per machine and user** holds the locks, this machine's values and the ledger: `~/.claude/tb-slots`,
  or the folder the environment variable `TB_SLOTS_DIR` names. It is outside every checkout on purpose: each
  worktree has its own copy of `.claude/board/`, so a lock file there would exclude nobody. Every project on the
  machine that names a resource `suite` shares its slots. Where agents run in a sandbox that cannot write to
  the home folder, set `TB_SLOTS_DIR` (the `env` of `.claude/settings.json`) to a folder all of them can write;
  a folder that cannot be used fails the run with an error, it never runs unguarded.
- **A slot is an OS lock** on `<resource>.<n>.lock`, held by the running `tb run`. The OS releases it when that
  process ends, so there is no time limit to guess and a crashed agent holds nothing. Elsewhere than on Windows
  the command inherits the lock: it stays taken while a process of the command lives; a `tb` that is killed
  takes its command with it (the watchdog, below), so the slot frees. On Windows a killed `tb run` frees the
  slot although its command may still run.
- **`--wait` queues.** `tb run --wait` puts a ticket into the slots folder (`<resource>.wait.<time>.<pid>.lock`,
  OS-locked by the waiting `tb run`, with a `.json` note) and takes a free slot when it is the next in turn and
  the memory floor is met; meanwhile it prints `WAITING for suite: suite 1/1 in use, held by ...` or `WAITING
  for suite: 2 waiting before this one.` whenever the reason changes. A ticket whose lock is free belongs to a
  waiter that died (killed, its session gone) and is removed by whoever looks next, so a dead waiter never
  blocks the queue. `--timeout S` gives up after S seconds (exit 75, nothing was run). Agents run heavy commands
  with `--wait` in the background instead of retry loops of their own: a retry on a timer loses against every
  waiter in the queue.
- **The projects of a machine take turns.** A free slot goes to the project that had one of this resource
  least recently (a project that never had one first), and to that project's oldest waiter. One project alone
  is therefore served first come, first served, and a project with many agents cannot keep another project's
  single run out: it waits for the run that holds the slot, not for the whole queue. A project is the
  repository (git: shared by all its worktrees; svn: the repository's UUID). `<resource>.turns.json` in the
  slots folder notes when each project last took a slot; every waiter works the order out from the same files,
  and `tb slots` lists the waiters in that order. A waiter that is next in turn but short of memory keeps its
  place, and the others wait behind it.
- **Without `--wait` nothing waits.** Without a free slot `tb run` prints `BUSY: suite 1/1 in use, held by
  executor T003 (pid 4711) since 17:02, 4 min, in <folder>` and ends with exit code 75; nothing was run. It does
  not jump the queue either: while others wait with `--wait`, it is `BUSY` as well (`BUSY: 1 waiting for suite
  in the queue ...`).
- **The memory floor** (`min_free_mb`) is measured when the command is about to start (Linux: `MemAvailable`;
  Windows: available physical memory; macOS: free, inactive and speculative pages). Below it the answer is
  `BUSY` as well. Where it cannot be measured there is no floor. It is a check at the start, not a limit on
  what the command uses afterwards: a machine that must survive anything needs the operating system's own
  protection as well (on Linux `earlyoom` or `systemd-oomd`).
- **The machine decides the numbers.** `board.json` holds the project's defaults; `tb slots set suite --slots 1
  --min-free-mb 4000` writes this machine's own values into `machine.json` in the slots folder, for every
  worktree and project on it. Projects that share a resource name share its slots, so they must agree on the
  number of slots: set it with `tb slots set` when their `board.json` files differ.
- **The ledger** (`runs.jsonl` in the slots folder, the newest 500 runs) records each run: resource, command,
  exit code, duration, who, and the revision it ran on with whether the tree was clean (git: the commit, and
  untracked files count as changes; svn: the working copy's revision, so run `svn update` after a commit when
  the revision matters). A command of its own (`tb run suite -- <command>`) is recorded with `"custom": true`,
  listed as `(custom command)` and never counts as the resource passing (an entry from before the field existed
  is judged by its command). `tb runs <resource> --head <revision>` is how a reviewer sees that the suite already
  passed on the head it reviews. The ledger is evidence between the agents of one machine, not a security
  boundary.
- **The command runs in a process group of its own** (a new session; on Windows: its process tree). A `tb run`
  that is ended (SIGTERM, SIGHUP) asks the whole group to end (SIGTERM), kills the group after 10 seconds, and
  records the run with exit code 143; Ctrl+C is passed on to the group as SIGINT. When the command ends,
  whatever it left running in its group is ended the same way, so no stray worker keeps the slot's lock or the
  machine busy (a configured `cd dir && python -m pytest ...` runs under a shell, and signalling only the shell
  would leave pytest and its workers running). A command that must outlive the run has to leave the group
  itself (`setsid`). The command has no controlling terminal: it must not read from the keyboard.
- **A hard kill of `tb` ends the command too** (elsewhere than on Windows). Because the command runs in a
  session of its own, a SIGKILL to `tb` or to `tb`'s process group (a harness stopping a background task) does
  not reach it. Each `tb run` therefore starts a small watchdog (`taskboard/groupwatch.py`, standard library
  only) in a session of its own, without the slot's lock, reading a pipe whose write end only `tb` holds: `tb`
  writes the command's group id into it, and `done` once the command and its leftovers have ended. When the
  pipe ends without `done` (`tb` died), the watchdog ends the group as above (SIGTERM, SIGKILL after 10
  seconds) and exits; the slot frees and the next waiter starts. After a normal run `tb` collects the watchdog,
  so nothing stays behind. A watchdog that cannot be started (a note on stderr) leaves the run without it.

The rule for the agents is in `AI/Testing.md` ("Heavy commands take a slot").

## Board commits

In a coordinator's checkout (`local.json` `"board_commits": true`, set by `tb me <dev> --board-commits on`, which
the coordinator skill runs at session start) the board commits its own answers and notes right away
(`taskboard/commit.py`), so they reach the other checkouts with their next update and the board's own update
never pauses for them. Never in the supervisor's checkout: the supervisor's watcher (`tb watch` without `--for`)
always starts its board with `--no-commit`, and `tb serve --no-commit` overrides `local.json` for any board. When
`local.json` has the key on, the supervisor's watcher prints a note: a board already running in that checkout
that was started otherwise (by hand, or by `tb watch --for`) would commit. The header shows `Board commits on`
(or `Board commits off: <vcs> is not on PATH`; the board then only writes).

After an accepted write (the same guards as always) the board, under its write locks (no update or other write
interleaves):

1. checks the written file: when it has problems (`tb check` problems of that file; other tasks' problems don't
   block) nothing is committed and the page says so;
2. commits that one file with the message `tasks: <id> board input (<dev>)`, no attribution lines:
   - svn: `svn commit <file>` with the dev's cached credentials. The page says `Answer saved and committed
     (r2580).`;
   - git: `git add -- <file>` and `git commit -m ... -- <file>`, no push. The page says `Answer saved and
     committed locally (a1b2c3d); push with git push.` Until the coordinator pushes, the periodic update pauses
     for the unpushed commit as for any own commit;
3. svn only: when the commit is out of date (`E155011`, `E160024`, `E160028`, `E170004`) and the file had no
   local edits before the write, it reverts the file, updates it, redoes the same text edit on the incoming
   version, checks and commits once more (two Log lines appended to one file would conflict in a merge). When
   the incoming version refuses the edit (the question was answered meanwhile, the task moved or was deleted)
   the file stays as it came in and the page shows why, with the typed text. When the update of that file fails
   (locked working copy, offline), the edit is written again on the file as it is (saved, not committed), so it
   is never lost. A file that already had local edits (e.g. an uncommitted `tb ask`) is committed as a whole, but
   never reverted for a redo. A git commit is local and never out of date;
4. any other failure (offline, credentials, timeout after 120 s, a working-copy or index lock) keeps the write
   saved and uncommitted: `Answer saved, not committed: <message>. The coordinator commits it (svn commit AI /
   git commit -- AI, then git push).` The board's update then pauses as for any local edit, and the
   coordinator's watcher wakes for the line.

Known limit (svn): the redo's `svn update` of that one file brings other people's changes to it without moving
the revision of `AI`, so the coordinator's watcher does not report them as INCOMING; the board line itself still
wakes it, and its `WAITING ON <DEV>` list is complete. Other people's `(board)` lines in that file appear under
`BOARD INPUT` as if the dev had written them (they are new on disk, but no update brought them).

## Coordinator watcher

`tb watch --for <dev>` is the coordinator's watcher (`.claude/skills/coordinator/`), started in the background
like the supervisor's. Same loop, update, quiet period, hold, wake-now marker, exit codes, parent check
and board identity check; it starts the board only when none of this checkout runs, and that board follows
`local.json` `board_commits`. `--for` must name one of `people` (else exit 2). It exits 0 for:

- `BOARD INPUT:` every new line written on this checkout's board (the dev's own answers and notes, on any task);
- `INCOMING (...)`: what concerns the dev and arrived with an update: `T127 Q5 open, for Robin` (an open
  question for the user addressed `@Robin:`, or unaddressed on a task she owns: the board's "waiting on me"
  rule) and `T184 Alex (board): answered Q2.` (another person's board line on a task she owns) start a batch;
  `T136 now owned by Robin (01-Refinement)` (a task newly hers, also a new task created for her; `null` owners
  count for `default_owner`) is reported with the next wake but never causes one.

Nothing else wakes it: other devs' activity on their tasks, moves, agents' log lines, questions for the
supervisor, the coordinator's own `tb` edits. The report ends with `WAITING ON ROBIN:` (every task with an open
question for her) instead of `WAITING ON SUPERVISOR:`; `tb watch --for <dev> --once` prints only that list. The
supervisor's `tb watch` (without `--for`) is unchanged.

## Lifecycle

Who ends when (no process outlives its session for long, and the port is free again):

- **The watcher** records its parent-process chain at start (`taskboard/session.py`): the shells and launchers
  above it (`bash`, `sh`, `cmd`, `powershell`, `pwsh`, `python`, `py`, `env`, `timeout`, `winpty`, ...) and the
  first process that is not one of them (the Claude Code process, or the terminal when a person runs it), at
  most 6, each with its creation time (Windows: Toolhelp snapshot and `GetProcessTimes` through ctypes; Linux:
  `/proc/<pid>/stat`; elsewhere the immediate parent only). On every poll (5 s) it checks that each still runs;
  a pid reused by a new process has another creation time and counts as ended. When one ended it prints
  `SESSION GONE` and exits 4 without touching the board, so an orphaned watcher never restarts its board.
  `--no-parent-check` turns this off; when the chain can't be read it prints a note and runs as before.
- **The board `tb watch` starts** is detached (it survives the watcher's exit and restart between wake-ups) and
  runs with `--idle-exit` of `watch.board_idle_minutes` (15): any accepted request keeps it alive (the watcher's
  look at `/api/fingerprint` every poll, an open board or task page, which polls the same endpoint), and 15
  minutes after the last of them it logs `<time> idle for 15 min; the board stops` to `log/server.log` and
  exits 0. It stops under the board's write lock, so a write or an update in progress finishes first. A
  restarted watcher starts a new board when the old one ended (about 2 s; an open form then says the board was
  restarted and keeps the text).
- **A board started by hand** (`tb serve`) has no idle exit unless `--idle-exit` is given.
- **Limits:** an ancestor that can't be queried (access denied: another user's or an elevated process) counts
  as running, so the check can miss such a session's end. The idle thread starts just before the server serves;
  a stop due in that moment waits until serving began (only with test-size limits).
- **Identity:** `/api/fingerprint` returns `"board"`, a hash of the normalized config path (no path exposed).
  The watcher uses a board on its port only when that id is its own; another checkout's or project's board, a
  board of an older version (no id) or another program is `BOARD FAILED` (exit 2), never used silently.

## Layout

```
.claude/board/
  tb.py               entry point
  board.json          config
  brand/              optional images of the web board: mark, favicon, background art (README.md there)
  local.json          this checkout's person, board commits opt-in, extra sources, reload list, allowed hosts (tb me; not versioned)
  .gitignore          local.json, log/, .pytest_cache/, __pycache__/ (git boards)
  taskboard/
    model.py          parsing and the consistency check (plain data, reusable by any front end)
    cache.py          parsed task files kept between loads (web board and watcher): only changed files are parsed
    textedit.py       pure text edits (answer, ask, log, set, owner transfer and migration, sections, new file, fold)
    store.py          guarded atomic writes, the main-line guard and the versioned move (through the backend)
    workflow.py       allowed moves, preconditions, waiting_on per state
    cli.py            the commands
    watch.py          the watcher (supervisor; coordinator with --for)
    update.py         the periodic update's schedule, reporting and header state (the update is the backend's)
    commit.py         board commits of answers and notes (coordinator checkouts)
    session.py        the watcher's parent-process check (exit 4)
    idle.py           the idle exit of a watcher-started board
    winproc.py        no console window for git/svn children on Windows
    slots.py          slots for heavy commands, their queue and the projects' turns, this machine's values and
                      the run ledger (tb run, slots, runs)
    groupwatch.py     the watchdog of a tb run: ends the command's process group when tb itself is killed
    vcs/              the version control backends: __init__.py (interface, review field), git.py, svn.py
    web/              Flask app, templates, static (base.css holds the colour tokens), options.py (question options)
  tests/              pytest suite: python -m pytest .claude/board/tests -q (throw-away git and svn repositories)
  log/                server log of the watcher-started board, write.lock (OS-locked, stays), watch-update.json,
                      wake-now.json (the "Wake now" marker, deleted by the watcher)
```

Changing the flow means changing `workflow.py`, the state table in `AI/Tasks/README.md` and the move rules in
`AI/Methodology.md` together.
