# Changelog

What changed in the harness, newest first, written for the agent that brings a running project up to date. The
version of the toolkit is in `VERSION`; the version a project was built from is in its `.claude/harness.json`.

Every entry has the same parts: what changed, **For the agents** (what the supervisor, executors and reviewer do
differently from now on), **Upgrade steps** (what a running project does by hand, beyond replacing the generated
files) and **Settings** (new or changed answers and their defaults). README.md ("Versions") has the rules.

## 1.16.0 - 2026-12-23

Six changes that a running project proposed after it had made them by hand: five rules for the agents and
readable board colours.

- **Stop only what you started.** The texts told agents to stop a process "by its id or port", and the board's
  busy-port messages said "stop it" with a lookup by port. A lookup with an empty or wrong value matches the
  user's own programs. Now an agent stops a process only by the pid it recorded at its start (or its background
  task's id), after checking that the pid still is that program; never by image name and never by what a port
  or name lookup returns. When a port is taken it uses another port or tells the user. `tb serve` and `tb watch`
  say so in their messages and name how to see the listener only (`lsof -iTCP:<port> -sTCP:LISTEN`,
  `netstat -ano | findstr LISTENING | findstr :<port>`): `lsof -i :<port>` also lists clients, the user's
  browser among them.
- **"Rules for agents" in `AI/Context.md`.** A new section holds the project's own rules for its agents, for
  every agent and per role. The analyst and the researcher now read it before they start; the executor and the
  reviewer read the whole file as before. Rules written into `.claude/agents/` had to be merged by hand at
  every update.
- **Each agent has its own scratch folder.** The agents of a session share its scratch directory. An agent
  works in a new subfolder of its own (`mktemp -d "<scratch directory>/<task id>-XXXXXX"`) and never deletes or
  overwrites what it did not create.
- **The pull request text is a file per task** (git). The executor writes it to
  `AI/Temp/reports/<task id>-pr.md` in its own worktree and opens the pull request with
  `gh pr create --body-file`; the text names the task id. Two executors that both wrote `pr.md` into the shared
  scratch directory gave a pull request the other task's text.
- **The branch is released after the last push** (git). A branch can be checked out in one worktree only. An
  executor now ends its run with `git switch --detach`, so the next agent can check the branch out, and a
  branch that moves no longer shows up in the old worktree as staged changes. The reviewer checks the pull
  request's head out detached (`git worktree add --detach <tmp> origin/<branch>`).
- **Derived board colours are readable.** The build moves a derived colour's lightness on until text in it has
  a contrast of 4.5:1: the link and the accent on every surface of their theme, the button's text on the
  primary, the hovered button's text on the hover colour. A colour that was readable is exactly what it was.
  With the default colours the dark theme's primary changes from `#8b5cf6` to `#8452f5` (white on it had 4.23)
  and the light theme's accent from `#1f9687` to `#19786c` (3.18 on the raised surface). The option letters of
  a question use the link colour.

**For the agents**

- Every agent: stop only a process you started, by its recorded pid; never by a port or name lookup, never the
  program that holds a port. Keep your scratch files in a subfolder of your own.
- Executors (git): the pull request text goes to `AI/Temp/reports/<task id>-pr.md` in your worktree and names
  the task id; after your last push `git switch --detach`. In a worktree that is detached: `git fetch`, then
  `git switch <branch>` first.
- Reviewers (git): `git worktree add --detach <tmp> origin/<branch>`.
- Analyst and researcher: read "Rules for agents" in `AI/Context.md` first.
- Supervisor: when a pull request comes back, check that it is this task's without reading it
  (`gh pr view <n> --json body -q '.body | contains("<id>")'`, `task-delegate` skill). A worktree whose HEAD is
  detached at a commit contained in the main branch may be removed like one whose branch is merged
  (`task-land` skill). A board on a foreign port is never stopped by a session: use `--port N` or tell the user.

**Upgrade steps**

- `AI/Context.md` is the project's own file: add a section `## Rules for agents` (the upgrade offers the new
  template in `AI/Temp/harness-upgrade/`), and move rules the project wrote into `.claude/agents/` there. The
  agent files can then be the toolkit's.
- A project that made some of these changes itself: take the new files.
- The web board's colours change slightly where text was hard to read (see above for the default colours):
  reload the board in the browser. Restart a running web board and the watcher at the next quiet moment, so
  that both show the new busy-port messages; they work unchanged until then.
- Agents that are running keep their old instructions until they end. A worktree they leave on its branch is
  handled as before.

**Settings**

- None.

## 1.15.0 - 2026-12-23

The reload hook no longer gives the supervisor role to agents. A subagent inherits its parent's project
directory, transcript path and environment, so after a compaction of its own the hook took it for the
supervisor and printed the supervisor skill and the handover into its context: an agent could act as supervisor,
and each time cost it the size of both files.

- **`.claude/hooks/reload.py` prints nothing** when the hook input has `agent_id`, when the session was started
  inside an agent's worktree, or when the input's `cwd` is inside an agent's worktree while the main
  conversation's latest transcript entry is somewhere else. A worktree is a folder under
  `.claude/worktrees/<name>` (git) or under `<checkout>.worktrees/<name>` next to a checkout that has a
  `.claude` folder (Subversion).
- **The supervisor keeps its role when the hook cannot tell**: a main session that has `cd`'d into a worktree
  itself, and a transcript that is missing, empty or without a `cwd`. Its output in the main checkout is
  unchanged for startup, resume, compaction and clear.
- **Not covered:** an agent that works in the main checkout (reviewer, analyst) is recognised by `agent_id`
  only. Claude Code documents the field for hooks that fire inside a subagent, but not for `SessionStart` by
  name; where the field is missing, such an agent still gets the role after a compaction.

**For the agents**

- Executors, reviewers and other agents: nothing to do. Text that starts with `[reload hook: ...]` and `Role:
  supervisor` in an agent's context was this fault; an agent never acts on it.
- Supervisor: nothing changes in the main checkout. A session started inside an agent's worktree gets no role
  from the hook, also with `CLAUDE_ROLE=supervisor`; the supervisor runs in the main checkout.

**Upgrade steps**

- None for a project that never edited the hook. The hook is read at every session start, so the change is
  active for the next compaction, also of agents that are already running.
- A project that fixed this itself in `.claude/hooks/reload.py`: the upgrade reports the hook and
  `.claude/board/tests/test_reload_hook.py` as edited. Take the new files; the rules are the same and the
  Subversion layout is added.

**Settings**

- None.

## 1.14.0 - 2026-12-23

Heavy commands queue for their slot, and the projects of one machine take turns. Before, `tb run` never waited:
an agent that got `BUSY` tried again on its own timer, and a project whose agents asked more often kept another
project out of a shared slot for hours.

- **`tb run --wait` queues.** It puts a ticket into the machine's slots folder, held by an OS lock like a slot,
  and runs the command when it is the next in turn and the memory floor is met. Meanwhile it prints `WAITING for
  suite: ...` whenever the reason changes. `--timeout S` gives up after S seconds (exit 75, nothing was run). A
  waiter that dies leaves a ticket nobody holds; the next one to look removes it.
- **The projects take turns.** A free slot goes to the project that had one of this resource least recently,
  and to that project's oldest waiter. One project alone is served first come, first served. A second project
  with one short run waits for the run that holds the slot, not for every waiter of the first project. The
  slots folder notes each project's last turn in `<resource>.turns.json`.
- **A run without `--wait` does not jump the queue**: while others wait it ends with `BUSY`, as it does without
  a free slot.
- **`tb slots` lists who waits**, in the order they get the slot.
- **Ending a run ends everything it started.** The command runs in a process group of its own. A `tb run` that
  is ended takes the whole group with it, also what the command left running when it ended by itself. Elsewhere
  than on Windows a small watchdog (`taskboard/groupwatch.py`) does the same when `tb` itself is killed hard, so
  a killed run no longer keeps the slot.
- **A command of its own is no pass of the resource.** `tb run suite -- <command>` is recorded as a custom
  command, and `tb runs suite --head <revision>` counts only the resource's own command. `tb runs --all` labels
  the runs of other repositories.

**For the agents**

- Executors and reviewers: run a heavy command as `tb run --wait --by "<role> <task id>" <resource>` in the
  background and go on with other work until it ends. No retry loops (`AI/Testing.md`, "Heavy commands take a
  slot").
- Reviewers: `tb runs <resource> --head <revision>` exits 1 when only a command of its own passed on that
  head. Run the full suite then.
- Supervisor: `tb slots` shows who holds a slot and who waits, with the folder of each. An agent that waits is
  not stuck; do not stop the run that holds the slot.

**Upgrade steps**

- Nothing to restart for the board. Agents that are running keep their old instructions until they end; a run
  they start without `--wait` still works and ends with `BUSY` while others wait.
- Several projects on one machine: update all of them. A project on an older version does not queue, so its
  retries lose against every waiter. Projects that share a resource name share its slots and must agree on the
  number of slots: `tb slots set <resource> --slots N` writes it for the machine.
- A command that leaves a process behind on purpose (a server that should keep running after `tb run` ends):
  that process is now ended with the run. Start it outside `tb run`, or let it leave the group (`setsid`).
- A project that built a queue of its own into `.claude/board/taskboard/slots.py`: the upgrade reports the
  edited files. Take the new files; tickets named `<resource>.wait.<time>.<pid>.lock` are read by both, so the
  two versions queue together meanwhile, and a holder or waiter that names no project counts as one project.

**Settings**

- None. The option is `tb run --wait [--timeout S]`.

## 1.13.0 - 2026-12-11

A long-running task file stays short: `tb fold` moves its closed history into a history file, word for word.

- **`tb fold <id>`.** Moves the answered questions and all but the last 20 Log lines of a task file to
  `AI/Tasks/History/<id>.md` (the folder `History` of the task folder). The header, Problem, Approach,
  Acceptance, the open questions, every decision and the recent Log stay in the task file. One line at the top
  of each folded section says what the history holds, for example `Folded: 63 answered questions (Q1 to Q63) in
  AI/Tasks/History/T012.md`. A later fold adds to the same history file. Measured on a real task file of 181,851
  characters with 63 answered questions: 58,498 characters afterwards.
- **Nothing is lost or renumbered.** `tb ask` numbers the next question after the highest one of the file and
  the history. `tb show <id> Q<n>` prints a question in full from either. `tb find` and the web board's search
  match the history, and the task's page links it; it opens as a read-only page.
- **The check names the tasks to fold.** `tb check`, `tb board` and `tb done` print one warning that names the
  tasks which carry more than 10,000 characters of closed history (`fold.warn_chars` in `board.json`), and
  `tb fold --all` folds them. Tasks in 03, 04, 07 and 08 are not named, and `tb fold` is refused in 03 and 04,
  where an agent works with the file. Nothing folds by itself.
- **Safe to interrupt.** The history file is written first, then the task file, both under the write lock; when
  the task file cannot be written, the history is put back. Should a fold be cut off in between, `tb check`
  reports the questions that are in both files, and `tb fold <id>` again repairs it.
- The task folder may hold the folder `History`: the check no longer calls it "not a state folder". Its files are
  named `<id>.md`, without a slug, so nothing that looks for task files finds them.

**For the agents**

- Supervisor: when `tb check` names tasks that carry closed history, fold them in that step (`tb fold <id>`, or
  `tb fold --all`) and commit as usual (`tb done` commits the history files). Never move lines by hand and never
  edit a history file.
- Supervisor: after a fold the answered questions are no longer in the task file. What binds is in Decisions,
  which never move; a question in full: `tb show <id> Q<n>`. The rules are in `AI/Tasks/README.md` ("History")
  and `AI/Methodology.md` ("Context management").
- Executors and reviewers: a line `Folded: ...` at the top of Questions or Log names the task's history. Work
  from the task file and open the history only for a question you need in full.
- Coordinators: fold your own tasks the same way.
- Nothing changes for a task that is never folded.

**Upgrade steps**

- Restart a running web board and the watcher, so that both run the new code (stop the watcher's background
  command and start it again as the `board-watch` skill describes; a board started by hand: `tb serve` again).
- This is the migration of the existing long runners, and it needs no script: after the update run `tb check`,
  then `tb fold --all`, `tb check` again and `tb done "folded long tasks"`. A task that is in 03 or 04 now is
  named once it has left those states.
- A project with its own tooling that reads the task folder: the folder `History` is new there.
- Optional, with the user: `"fold": {"warn_chars": <n>, "keep_log": <n>}` in `.claude/board/board.json`;
  `"warn_chars": 0` turns the warning off.

**Settings**

- None in the answers. `fold.warn_chars` (default 10000) and `fold.keep_log` (default 20) in `board.json`.

## 1.12.0 - 2026-12-11

The check of the supervisor's handover fits a busy board: its size limits grow with the tasks in work, and it
names the finished tasks the file still carries.

- **Limits that grow.** `max_lines` (60) and `max_chars` (6000) under `handover` in `board.json` are now the
  limits of a board with no task in work. Every task from `01-Refinement` to `06-Deploy` adds one line and 100
  characters, so a board with 60 such tasks allows 120 lines and 12,000 characters. A fixed 6,000 could not be
  kept there: the warning was always on and held nothing back. The warning names the limit and how it is made
  up. The new keys `lines_per_task` and `chars_per_task` set the amounts; `0` keeps a limit fixed as before.
- **Finished tasks are named.** `tb check`, `tb board` and `tb done` warn when the handover names a task that is
  in `07-Done` or `08-Dropped`, with the ids: `AI/SupervisorHandover.md names 3 finished task(s) outside its
  notes (T005, T999, T1000): remove what is done, the task files keep it`. The lines under a `## ` heading that
  starts with `Notes` are not checked: a pitfall there may name the finished task it came from.
- The limit of a line's length (`max_line_chars`, 160) is unchanged. All of these stay warnings: the exit codes
  and the commit of `tb done` are as before.
- `AI/Methodology.md` ("Context management") and the supervisor skill say two things more: the backlog does not
  go into the handover, and a handover warning is acted on in the step that shows it.

**For the agents**

- Supervisor: `tb check` may now list finished tasks that your handover still names. Remove their lines; what
  happened is in the task files. A pitfall you learnt from one of them goes under the notes, as one line.
- Supervisor: tasks that only wait for their turn (`00-Conception`, lists of low-priority ids) come out of the
  handover; `tb board` and `tb find` show them.
- Supervisor: a handover warning is no longer something to live with. The size limits follow the number of tasks
  in work, so trim the file in the step that shows a warning: finished tasks first, then the lines over 160
  characters, then the size.
- Coordinators, executors and reviewers: nothing changes.

**Upgrade steps**

- None by hand: the existing `handover` line of `board.json` keeps working, and the new keys have defaults. The
  board and the watcher need no restart.
- Optional, with the user: `"lines_per_task"` and `"chars_per_task"` under `handover` in
  `.claude/board/board.json` for other amounts, `0` for a fixed limit.

**Settings**

- None in the answers. `handover.lines_per_task` (default 1) and `handover.chars_per_task` (default 100) in
  `board.json`.

## 1.11.0 - 2026-12-10

The web board has a layout for a phone. It applies in a window narrower than 720px; a wider window looks and
works as before.

- **What waits on you comes first.** The board lists the tasks with an open question for you above the states,
  each with its state, or says that nothing waits on you.
- **A state is one line.** Every state shows its name and count; a tap opens or closes it, and the states you
  opened stay open (kept per browser). While a search is typed in or "Waiting on: me" is chosen, every state
  that holds cards is open instead.
- **A short header.** The filters sit behind a "Filters" button next to the search, which names how many are
  set; the wake button reads "Wake now".
- **The task page starts with your input.** The open questions and the note come first, with larger buttons;
  the header fields follow behind "Details", then the task's text.
- Without scripts every state is open and the filters show, as before.

**For the agents**

- Nothing changes: `tb`, the watcher and the task files are untouched. A person can now answer on a phone once
  the board is reachable from it (`allowed_hosts` in `local.json`, which only that person sets).

**Upgrade steps**

- None. A project that changed `board.css`, `board.js` or a template of the web board merges them by hand, as
  the upgrade says.

**Settings**

- None.

## 1.10.0 - 2026-12-10

The board's listing stays short on a long board, and a search replaces reading it. `tb board` printed every
task of every state: on a board of 1,000 tasks about 1,000 lines, read at every session start and before every
new task.

- **`tb board` is short.** A state lists at most 30 tasks, plus every task that waits on someone, and then says
  how many more it has (`... 520 more: tb board --state 00-Conception`). The two final states print their count
  only (`07-Done (385)  not listed: tb board --state 07-Done`). `tb board --state <state>` (name or number, may
  be repeated) lists those states in full, `tb board --all` every task of every state as before, `--limit N`
  changes the 30 (`0`: no limit). The check and the total at the end still cover every task. A board whose
  states are short looks as before, except that finished and dropped tasks are counted, not listed.
- **`tb find <words>`.** Lists the tasks whose id, title, owner, external ticket or text holds every word, in
  every state, one line each with its state: the web board's search on the command line. `--state` narrows it,
  `--limit N` changes the 30 lines it prints. It reads only and works in any checkout.
- **By task number.** Both listings order tasks by the number of their id (`T999` before `T1000`).
- Measured on a board of 1,060 tasks: `tb board` prints 113 lines instead of 1,071.

**For the agents**

- Everyone: `tb board` no longer shows every task. To see whether a task exists, search: `tb find <two or three
  key words>`. To read one state in full: `tb board --state <state>`. Never conclude from the short listing that
  a task does not exist.
- Supervisor and coordinators, before recording a task (`task-new` skill): the duplicate check is `tb find`, not
  `tb board`.
- Executors and reviewers, "check the tasks of an area before touching it" (`AI/Context.md`): `tb find <words>`.

**Upgrade steps**

- `AI/Context.md` is never replaced. Where it says that `tb board` lists the board, add with the user that
  `tb find <words>` finds the tasks that mention something, in every state.
- A script or note of the project that reads finished tasks from `tb board`: use `tb board --all` or
  `tb board --state done`.

**Settings**

- None.

## 1.9.0 - 2026-12-10

The web board and the watcher stay fast on a board with thousands of tasks. Nothing is archived or moved: every
task file stays where it is, and the views show less at once.

- **Column limit.** A column of the web board shows its first 50 cards; its header then reads `50 of 550` and
  "Show all 550" below the cards opens it in full (`?all=<state>`). The two final states, `07-Done` and
  `08-Dropped`, show their newest tasks first (by `updated`) instead of by priority. A task that waits on the
  board's person and a file the board can't read are never left out. The new key `column_limit` in `board.json`
  sets the number; `0` shows every card as before.
- **Search on the server.** The cards no longer carry their task's text. The page fetches the board with the
  search text a moment after the last keystroke, and the server searches every task of every state, whatever the
  columns show. The rule is unchanged: every word must occur, as part of a word, in any case, in the id, title,
  owner, external ticket or text.
- **Parse cache.** The web board and the watcher keep the parsed task files between loads and parse a file
  again only when its size, modification time or file number changed; a file written in the last seconds is
  always read again. Writes never use the cache: they read the file and compare its hash as before. The command
  line tool does not use it.
- **Order by task number.** Cards are ordered by the number of their id, so `T999` comes before `T1000`.
- Measured on a board of 2,000 tasks: the board page takes 0.07 s instead of 0.5 s and is 0.1 MB instead of
  4.6 MB, a task page 0.06 s instead of 0.3 s, and an idle poll of the watcher 0.02 s instead of 0.28 s.
- Tests only: a slots test looked for the text `42` in a message that also holds a time, a process id and a
  temporary path, and failed whenever one of them contained it. It now looks for a text nothing else prints.

**For the agents**

- Nothing changes in what agents do: every `tb` command and its output are as before, and `tb board`, `tb show`
  and the check still cover every task.
- Supervisor and coordinators, when the user misses a task on the web board: a long column shows its first 50
  cards; the search, a task number and Enter, or "Show all" find the rest.

**Upgrade steps**

- Restart a running web board and the watcher, so that both run the new code (stop the watcher's background
  command and start it again as the `board-watch` skill describes; a board started by hand: `tb serve` again).
- Optional, with the user: `"column_limit": <n>` in `.claude/board/board.json` for another number of cards per
  column, `0` for no limit.

**Settings**

- None in the answers. `column_limit` in `board.json`, default: 50.

## 1.8.0 - 2026-12-09

Four small changes to the task board.

- **External tickets.** A task may carry the optional header field `external_ticket`: the ticket of another
  system it belongs to (Jira, an issue tracker), as its key (`PROJ-123`) or its web address. `tb new
  --external-ticket <ticket>` and `tb set <id> external_ticket=<ticket>` write it (`=null` clears it), `tb show`
  prints it, the web board shows the key on the card, finds the task by it in the search and links it on the
  task page. A key becomes a link when `board.json` has the new key `ticket_url`, e.g.
  `"https://tracker.example/browse/{ticket}"`; a ticket that is a web address is its own link. Existing task
  files stay valid as they are: a file gets the line only when a ticket is set.
- **Type filter.** The web board's header has a "Type" dropdown with the board's `types`.
- **Source filter only where it filters.** The "Source" dropdown shows on a board with several task folders
  (`sources` in `board.json` or in a checkout's `local.json`) and no longer on a board with one.
- **Sun/moon switch.** The "Light mode" / "Dark mode" button is a switch with a sun and a moon. The stored
  choice and the dark default are unchanged.

**For the agents**

- Supervisor and coordinators: when the user or a report names the ticket of another system for a task, record
  it (`tb new ... --external-ticket <ticket>`, `tb set <id> external_ticket=<ticket>`); never invent one. The
  field is a pointer for people: nothing reads or changes the other system because of it
  (`AI/Tasks/README.md`).
- Nothing else changes for agents.

**Upgrade steps**

- Optional, with the user: add `"ticket_url": "<address with {ticket}>"` to `.claude/board/board.json` when the
  project's tickets live in one system, so that keys become links.
- Restart a running web board (`tb serve`, or the watcher that started it) to get the new header.
- Update every checkout of the project (coordinators, experts) before the first task gets a ticket: a board
  tool older than 1.8.0 reports `external_ticket` as an unknown header field.

**Settings**

- None in the answers. `ticket_url` in `board.json`, default: absent (keys are shown as text).

## 1.7.0 - 2026-12-09

Slots for heavy commands. Several agents work on one machine at once, and what overloads it is not their number
but a few commands, above all several full test suites with their parallel workers. A project now names those
as `resources` in `.claude/board/board.json`, and the board tool runs them one at a time per machine:

- `tb run [--by WHO] <resource> [-- <command>]` runs the command in a slot of its resource. Without a free slot,
  or with less free memory than the resource's `min_free_mb`, it prints `BUSY: ...` and ends with exit code 75;
  nothing was run then. A slot is an OS lock held while the command runs, so a crashed agent holds nothing.
- The locks live in one folder per machine and user (`~/.claude/tb-slots`, or `TB_SLOTS_DIR`), shared by every
  worktree, working copy and project on it. `tb slots` shows who holds what; `tb slots set <resource> --slots N
  --min-free-mb MB` writes this machine's own numbers.
- Every run is recorded with the revision it ran on. `tb runs <resource> --head <revision>` exits 0 when the
  resource passed on that revision with a clean tree.

A project without `resources` behaves as before. Reference: `.claude/board/README.md`, "Slots for heavy
commands".

**For the agents**

- Executors and reviewers: the full test suite and the other commands `tb slots` lists run only through
  `tb run`, never directly (`AI/Testing.md`, "Heavy commands take a slot"). `BUSY` and exit code 75 mean nothing
  ran: go on with other work or wait, and give the same command again after a few minutes.
- Executors: run the full suite on the committed head you hand back, so that its record counts.
- Reviewers: do not repeat a full suite that passed on the head you review (`tb runs <resource> --head
  <revision>` exits 0); run the test files the change adds or touches instead.
- Supervisor: `tb slots` shows what runs. The slots limit what agents run; how many agents you start is still
  your and the user's decision. Never raise a machine's numbers (`tb slots set`) without the user.

**Upgrade steps**

- Add the resources to `.claude/board/board.json`, with the user: at least the full suite, e.g.
  `"resources": {"suite": {"slots": 1, "command": "<the command that runs every test>"}}`; `AI/Context.md`
  ("Testing") names that command. Until then nothing is limited.
- On each machine that runs agents, set its numbers when the defaults do not fit: `tb slots set suite --slots 1
  --min-free-mb <MB>`.
- Agents that run in a sandbox without write access to the home folder: set `TB_SLOTS_DIR` in the `env` of
  `.claude/settings.json` to a folder all of them can write.
- A rule about parallel suites that the handover or `AI/Context.md` carries by hand can go once the resource is
  in place.

**Settings**

- None in the answers. `resources` in `board.json`, default: absent (no slots).

## 1.6.0 - 2026-12-01

The web board can be opened from other machines. A checkout's `.claude/board/local.json` takes a new optional
key `allowed_hosts`: the names and addresses by which the board may be addressed on the network, e.g.
`{"me": "Alex", "allowed_hosts": ["192.168.1.20", "devbox.local"]}`. With it `tb serve` (and the board the
watcher starts) listens on every network interface and accepts requests addressed to a loopback name or to one
of the entries; its start line names the network addresses. Without the key nothing changes: the board is
loopback only, as before. `host` in `board.json` stays a loopback address. The board still has no
authentication: everyone who can reach the port reads and writes as the checkout's person
(`.claude/board/README.md`, "`local.json`").

**For the agents**

- None. Never set `allowed_hosts` yourself: opening the board to the network is the user's decision, made by
  hand in `local.json`.

**Upgrade steps**

- None. To use it: add `allowed_hosts` to `.claude/board/local.json` and restart the board (stop the running
  one; the watcher starts it again).

**Settings**

- None in the answers. `allowed_hosts` in `local.json` (per checkout, not versioned), default: absent.

## 1.5.1 - 2026-12-01

License. The toolkit is now under the Apache License 2.0, with a copyright notice (`LICENSE` and `NOTICE` in
the toolkit; README.md, "License"). A harness is made from the toolkit's files, so every build writes both into
the harness: `.claude/harness-license.txt` and `.claude/harness-notice.txt`, recorded in the manifest like every
generated file. They cover the generated files, not the project's own code and documents. The notice also asks,
without making it a condition, for a mention of the toolkit where it is part of someone's work. `SETUP.md` has
a paragraph on it.

**For the agents**

- None. The two files are not instructions; leave them where they are and never edit them.

**Upgrade steps**

- Commit the two new files with the update. A project that is passed on or published keeps them with the
  harness.

**Settings**

- None.

## 1.5.0 - 2026-11-29

Experts. A project can have one or more experts: independent Claude sessions outside every checkout, each
answering the board's questions of one domain from its own sources. An expert is a person on the board; the
supervisor asks it instead of answering a question of that domain itself. The toolkit's `/make-expert` skill
adds an expert to a running project: the answer `experts`, this update, the expert's own checkout and its home
folder (`python build/build.py --expert <name> --project <project> --home <folder> --clone <folder>`). A
project without experts builds as before, apart from the watcher option below and a paragraph in `SETUP.md`.

- `tb watch --hold S` overrides `watch.hold_seconds` for one watcher (an expert's watcher runs with `--hold 0`).

**For the agents**

- None in a project without experts.
- With experts (`AI/Methodology.md`, "Experts", has the table of experts and domains):
  - Supervisor: never answers or recommends on anything in an expert's domain; asks on the board (`tb ask <id>
    --to <name>`), passes ids and paths and never the expert's text, waits for the expert brief before a plan
    is commissioned and for the plan check before a plan's questions reach the user, and keeps "Waiting on the
    expert" in the handover. The steps are in the new `expert-ask` skill.
  - Executor: a task in an expert's domain is planned from the expert brief the delegation names, with a
    traceability table; a question of that domain is never settled in a plan or in code.
  - Reviewer: checks the change against the expert brief; a rule whose reading is in doubt goes into the report
    as a question for the expert.

**Upgrade steps**

- None for a project without experts.
- A project that gets its first expert: add the section `## Waiting on the expert` to
  `AI/SupervisorHandover.md` (the handover is the project's own file; its new template is offered as a
  candidate). `/make-expert` does it.
- A project that already runs an expert by its own rules (a second person in `people`, rules in
  `AI/Context.md`, a skill of its own): record the expert in `experts` with the folder it already uses, then
  remove from `AI/Context.md` and from the project's own skill what "Experts" in `AI/Methodology.md` and
  `expert-ask` now say, and keep there only what is the project's own (further gates, its file names). Write
  the expert's home with `--expert`: an existing `CLAUDE.md` keeps every line and gets the generated role as a
  block at its end; go through the old text against it. A launcher the expert used for a shorter hold time is
  replaced by `tb watch --for <name> --no-server --hold 0`.

**Settings**

- `experts`: default `[]`. A list of `{name, domain, folder}`; `folder` defaults to `AI/Experts/<name>`. The
  names join the board's `people`. An answers file from before has no such key and builds without experts.

## 1.4.0 - 2026-11-28

The web board's search field opens a task directly: a task number with or without its prefix (`123`, `T123`) and
Enter goes to that task's page, in whatever state it is and whatever the filters show. A number no task has
leaves the board as it is with "No task ..." at the field. Typing still filters the cards as before.

**For the agents**

- None.

**Upgrade steps**

- None. Restart a running board (`tb serve` or the watcher) so it serves the new code.

**Settings**

- None.

## 1.3.0 - 2026-11-27

The default compaction window is 300k tokens instead of 150k, for the sessions (`compact_window`) and for the
agents (`agent_compact_window`). At 150k an executor on a large task had about 50k tokens of working room
between two compactions and looped (compact, read the same files again, compact), in two projects. Stability
comes before token cost by default; idle compaction stays at 100k (`idle_compact_tokens`), so a session that
sits idle still shrinks.

**For the agents**

- None. The executor's stop rule and the delegation in stages (1.0.0) stay as they are; with the larger window
  they apply to fewer tasks.

**Upgrade steps**

- An answers file records the completed answers, so a project built before keeps its 150000 on an upgrade. To
  take the new default, set `compact_window` and `agent_compact_window` to 300000 in the answers file (or delete
  both lines) and run the upgrade again; it then replaces `.claude/settings.json` and the agent definitions (a
  file the project edited goes to the merge candidates).
- A project that set `autoCompactWindow` by hand in `.claude/settings.json` records that value in its answers
  file, so the next upgrade does not put the old one back.

**Settings**

- `compact_window`: default 300000 (was 150000). `agent_compact_window`: default 300000 (was 150000), still capped
  at `compact_window`. A larger window costs more per turn of a long-lived session; a project that wants the
  cheaper setting answers 150000.

## 1.2.0 - 2026-11-26

The project's agents learn about an update. The toolkit's changelog is part of every harness
(`.claude/harness-changelog.md`), and an applied upgrade to a newer version leaves one line under the notes of
`AI/SupervisorHandover.md` that names the entries to read. The toolkit has a `/harness-update` skill that runs
the whole update of one project.

**For the agents**

- Supervisor: a line `- Harness updated <old> -> <new>: ...` under the handover's notes means the rules changed.
  Read "For the agents" of the entries it names in `.claude/harness-changelog.md`, read again the skill or
  document an entry points to, then remove the line (supervisor skill, "AI/SupervisorHandover.md").

**Upgrade steps**

- None.

**Settings**

- None.

## 1.1.0 - 2026-11-26

The toolkit can bring a running project up to date: `python build/build.py --upgrade <project>` rebuilds the
project's harness from its answers and compares every file with the project and with the manifest of the build
it came from. It prints the changelog since the project's version and what happens to each file; `--apply`
replaces, adds and deletes the files the project never edited and puts the new version of an edited one into
`AI/Temp/harness-upgrade/` for a merge by hand. `SETUP.md` ("Keeping the harness current") describes it.

**For the agents**

- None in daily work. The session that updates a project: run the report first, apply it only while no agent is
  running, merge and delete the candidates in `AI/Temp/harness-upgrade/`, do the upgrade steps of every
  changelog entry the report prints, run the board's tests, commit.

**Upgrade steps**

- A project built before 1.0.0 has no `.claude/harness.json`: its first upgrade lists every differing file under
  merge. Go through them once; `--apply` writes the manifest, and later upgrades know which files were edited.
- The upgrade needs the project's answers: keep `harness-answers.json` in the checkout or pass it with
  `--answers`.

**Settings**

- None.

## 1.0.0 - 2026-11-26

The first numbered version: the harness as it stands, plus the version file, this changelog and a manifest in
every build (`.claude/harness.json`: the toolkit version and a hash of each generated file). A project built
before this has no manifest; the changes below are the ones since mid November that such a project is most
likely missing.

- Quality presets: the `quality` answer (thorough, balanced, simple) sets the testing level and whether a
  reviewer agent exists; the testing rule moved into the new `AI/Testing.md`.
- The board refuses a question for the user while a task is in 03-Implementation or 04-CodeReview
  (`tb ask --for user`); the question moves the task to 05-UserReview instead (`tb move <id> userreview --ask`).
- The web board takes a mark, favicons and background art from `.claude/board/brand/` when the files exist.
- An executor stops and hands back instead of compacting in a loop; large tasks are delegated in stages.
- Every agent definition carries its own compaction window, and unused tools are removed from the sessions.

**For the agents**

- Supervisor: a plan that estimates more than about 1M tokens for one PR or branch is delegated one stage per
  executor; an executor that hands back "stopped: does not fit my context" is not resumed but continued in
  stages (`task-delegate`, "In stages").
- Supervisor: a question for the user from a running task goes through `tb move <id> userreview --ask`.
- Executor: reads `AI/Testing.md` for how much to test; commits per step and keeps a progress file; stops at the
  third compaction without a commit.
- Reviewer: judges tests against the level in `AI/Testing.md` and does not ask for tests it does not require.

**Upgrade steps**

- `AI/Context.md` belongs to the project and is not replaced: change its testing rule into a pointer to
  `AI/Testing.md`, as the new template's "Testing" section does.
- A `board.json` with a key the board does not know is refused. A project that carried its own branding there
  (a `brand` key) removes the key and puts the images into `.claude/board/brand/` under the names in the README
  there.
- A project that switches the code review off first lands or moves back every task in 04-CodeReview; a task
  type added by hand needs its own `type_rules` entry.
- Run the board's tests after the update (`python -m pytest .claude/board/tests -q`).

**Settings**

- `quality` (default `thorough`), and the advanced `testing` (follows the preset) and `review` (follows the
  preset). An answers file from before has none of them and builds the thorough harness, as before.
- Advanced: `agent_compact_window` (150000), `deny_tools` (`Artifact`), `executor_deny_tools` (the desktop app's
  task-list, session and widget tools).
