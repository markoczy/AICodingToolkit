# Context management

[Back to the overview](../README.md) · previous: [Where the sessions run](deployment.md)

A supervisor session runs for days. Its context window does not: it fills up, it is compacted, it is cleared,
the machine restarts. The harness treats the context as disposable and keeps everything that matters on disk.
This page explains how, and what it means for cost.

![Context management: the supervisor's context is disposable because the live state is on disk and a hook puts it back](img/context.svg)

## Why the context is the cost

Every turn of a session sends its whole context to the model again. A supervisor that is woken by the watcher
and by returning agents makes many turns a day, so what it costs is roughly the size of its context times the
number of turns. The wake-ups themselves are cheap; a large context is not. Three consequences run through
the whole design:

- the supervisor delegates everything that means reading many files, writing code or reviewing a diff;
- what comes back from an agent is a few lines, with the details in a file;
- the supervisor's memory is on disk, so its conversation may be short and may be thrown away.

## The three memories

| Memory | Holds | Lifetime | Written |
|---|---|---|---|
| **The task file** | everything about one task: problem, approach, acceptance, every question with its answer, every decision, the log; for a long runner the answered questions and the older log lines are folded into its history file (`tb fold`) | forever, versioned | at once, through `tb`, whenever a result, an answer or a decision arrives |
| **`AI/SupervisorHandover.md`** | the live state of the session: tasks in progress and the exact step each is at, running agents with their branch and worktree, open decisions (ids, not texts), notes the next supervisor needs | as long as it is live; versioned | at every step of a running task, in the same breath as the `tb` write; rewritten, never appended to |
| **The context** | the conversation, tool output, agent messages | until the next compaction or clear | by itself |

The handover is kept short: a screen or two on a quiet board, about a line more for every task in work.
Finished work is removed from it, the backlog stays on the board, a pitfall is dropped once the tooling covers
it, and `tb check` warns when the file exceeds its limits or still names a finished task. The limits grow with
the tasks in work, so that they can be kept on a busy board too. A new supervisor reads it first; because it is
committed with the task commits, a supervisor on another machine reads the same state.

## What happens at a compaction

1. **The summary is kept minimal.** `CLAUDE.md` in the project carries "Compact Instructions" for the
   supervisor: at most a few thousand characters, only the role line, the step in progress, unresolved errors
   and what happened after the last handover edit. Everything the handover or the supervisor skill already
   says is left out. The usual long summary would cost tokens at every later turn and restate what is on disk.
2. **The reload hook puts the role back.** `.claude/hooks/reload.py` runs at every session start, resume,
   compaction and clear. When the session is the supervisor, it prints the supervisor skill and the handover
   into the context, plus any files the checkout lists under `reload` in its `local.json`. It keeps its output
   within a size budget (`reload.budget_bytes`, 20000 by default): the handover is never dropped, another file
   that does not fit gets a one-line pointer.
3. **The first action afterwards** is to write the few surviving items into the handover.

How the hook knows that a session is the supervisor: the checkout's `local.json` says so
(`tb me <name> --role supervisor`), or the session was launched with `CLAUDE_ROLE=supervisor`, or the
supervisor skill was invoked in this session. After a `/clear` or in a new session only the first two apply;
without them you run `/supervisor` again.

An agent never gets the role. A subagent inherits the supervisor's project directory, transcript and
environment, so after a compaction of its own all three signs would name it supervisor. The hook therefore
prints nothing for a subagent and for a session in an agent's worktree; when it cannot tell, it keeps the role,
because a supervisor without its handover is the costlier error.

## When the context is given up on purpose

- **Automatically, when the window is full.** `.claude/settings.json` caps the automatic compaction window for
  every session of the checkout (`autoCompactWindow`, 300,000 tokens by default).
- **When the session sat idle.** An idle session compacts itself above a threshold
  (`CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`, 100,000 by default), so the next wake-up does not pay for a large,
  cold context.
- **After a landed task.** When nothing is running and you are in chat, the supervisor starts fresh: in the
  desktop app it clears its own context, in the CLI it tells you that `/clear` is safe now.

All three are safe at any moment because of the handover and the hook. That is the point of the design: there
is no state worth protecting in the window.

## The agents' contexts

- **An agent starts cold.** Its brief names the task, the branch, the plan, the decisions already made and
  what done looks like. Briefs point to the task, plan and report files instead of copying them.
- **An agent has its own window** (`autoCompactWindow` in `.claude/agents/`, 300,000 tokens by default). An
  executor whose task does not fit stops and hands back instead of compacting in a loop; the supervisor then
  continues the task in stages.
- **A final message is about 15 lines**: the verdict or result, findings and proposals one line each, the token
  count, the path of the report. It lands in the supervisor's context in full, which is why it is short.
- **The details go into a report file** under the untracked `AI/Temp/reports/`. The supervisor does not read it
  by default: it opens it for a detail it needs now and passes its *path* to the next agent, for example the
  reviewer's report to the executor of a fix round.
- **Two tiers.** `executor-light` runs already specified work on a cheaper model; the full executor is for
  plans, new designs and large first implementations.

## The other levers

| Lever | Where | Effect |
|---|---|---|
| Tools removed from every request | `permissions.deny` in `.claude/settings.json`, `disallowedTools` in the executor definitions | every request carries each tool's definition; a tool nobody uses in the project only costs tokens |
| The watcher sleeps instead of polling | `tb watch` as a background command | an idle supervisor makes no turns at all |
| Batched wake-ups | `watch.quiet_seconds`, `watch.hold_seconds` in `board.json` | several answers across tasks arrive in one wake-up; the board's wake button overrides the wait |
| Wake only for what concerns the session | the watcher's filter | other people's commits that are not input for the supervisor do not wake it |
| One call to finish a step | `tb done "<message>"` | check, commit and push the task files in one command instead of several turns |
| A short board listing | `tb board`, `tb find <words>` | a long state is cut after 30 tasks and finished tasks are only counted, so the listing at every session start stays small however many tasks exist; a duplicate check searches instead of listing |
| Questions not repeated in chat | ground rule 1 | the text lives in the task file once |
| No repeated full suite | `tb runs <resource> --head <revision>` | a reviewer does not run a suite again that already passed on the head it reviews |
| The quality preset | `testing` and `review` at build time | a reviewer per task and extensive tests buy quality with tokens; `simple` spends them on the implementation |

## Measuring it

At `07-Done` the supervisor logs each agent's token count next to the plan's estimate, for example
`executor 108k, executor-light 30k, reviewer 56k (estimate ~150k)`. Over time that calibrates the estimates in
the plans. The supervisor's own tokens are not in that log; they show in your Claude usage, and they follow
the context size described above.

A larger window is not always dearer: with a small window a long-lived supervisor compacts more often, and
each compaction writes the restored role and handover into a fresh context again. Which window is cheapest
depends on how the project is worked; the defaults are a starting point, and the settings are per project
(`compact_window`, `agent_compact_window`, `idle_compact_tokens` in the answers, or the values in
`.claude/settings.json` and the agent definitions directly).

## Experts

An expert session follows the same idea with its own files: its `CLAUDE.md` in the home folder is its memory,
and what it verified goes into `Facts.md`, `Traps.md` and the briefs in its folder in the repository, in the
same turn. After a compaction only files remain, for an expert as for the supervisor.
