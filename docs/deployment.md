# Where the sessions run

[Back to the overview](../README.md) · previous: [Humans in the loop](humans-in-the-loop.md) · next: [Context management](context-management.md)

A harness is a set of long-lived Claude sessions that never talk to each other directly. Each works in a
checkout of its own, and the repository is the only channel between them. That is what lets them run on one
machine or on several, and what lets an expert sit in an isolated environment next to material that must not
leave it.

![Where the sessions run: the supervisor, coordinators and experts each on their own checkout, possibly on different machines, with the repository as the only channel](img/deployment.svg)

(Deploying your *software* is a different subject: it is the `06-Deploy` state of a task and is described in
your project's `AI/Context.md`. This page is about where the harness itself runs.)

## The sessions and their folders

| Session | Runs in | Reads and writes | Reaches the others through |
|---|---|---|---|
| **Supervisor** | the main checkout, on the main line | task files, plans, the handover; code only by landing reviewed work | commits to the main line |
| **Agents** (executor, reviewer, ...) | a worktree or working copy of their own, started by the supervisor | the task's branch; a report file | a pull request and a short final message to the supervisor |
| **Coordinator** (teams) | another developer's own checkout | task files of that developer's tasks, up to `02-Ready` | commits to the main line |
| **Expert** (optional) | a home folder outside every checkout; it uses a checkout of its own through the shell | its answers on the board and its own folder in the repository | commits to the main line |

Every running board and watcher updates its checkout every minute, every writer updates right before a board
write and commits right after. A question asked in one checkout is on every other one a minute or two later,
and the watcher of the session it is for wakes that session.

## Layouts

### One machine, one person

The default. One checkout, one supervisor session, the web board on `127.0.0.1`. Agents get their worktrees
under the checkout (git) or next to it (Subversion).

### A second device of your own

To read the board and answer from another device (a laptop, a tablet), open the supervisor's web board over
the network: see "The web board on the network" below. Nothing has to be installed there.

To *move* the supervisor to another machine, end its session on the first one (it commits and pushes the task
files and the handover), clone or update the project on the second, run `tb me <your name> --role supervisor`
there and start `/supervisor`. The handover is versioned, so the new session reads the same state. Only one
supervisor runs at a time.

### A team

One supervisor, in its user's checkout. Every other developer has a checkout on their own machine with a
coordinator session (`/coordinator`), their own web board and their own watcher (`tb watch --for <name>`). The
coordinator's board can commit that developer's answers and notes by itself.

### An expert on the same machine

`/make-expert` in the toolkit sets it up:

- a **home folder** outside every checkout, with the expert's own `CLAUDE.md` (its domain rules and sources,
  written with you, and its role, generated);
- the **expert's own checkout** of the project, in which it is the board's person (`tb me <Expert>`) and runs
  its watcher (`tb watch --for <Expert>`);
- the project's side: the expert as a person on the board, the "Experts" rules in `AI/Methodology.md`, the
  `expert-ask` skill for the supervisor.

The expert's session starts in its home folder, not in a checkout, on purpose: the project's `CLAUDE.md`,
settings and hooks are the supervisor's and must not apply to it. On one machine the expert can also read the
supervisor's checkout (read only), which is where the agents' untracked report files are.

### An expert on another machine, in an isolated environment

Because the board is the only interface, the expert's machine needs nothing but a checkout of the repository
and the expert's home. Its sources (the standard, the methodology, the contract, the customer's documents)
live in that environment and are **never committed**: only what the expert writes into an answer or into its
folder (`Facts.md`, `Traps.md`, `briefs/<task>.md`) leaves the machine.

That gives a clean separation:

| | On the supervisor's side | On the expert's side |
|---|---|---|
| Code, agents, deployments, credentials | yes | not needed |
| The domain's source documents | not needed, and not present | yes |
| Model, tools, permissions, network access | the project's settings | the home folder's own settings |
| What the other side sees | the expert's answers, briefs and cited facts | task files, plans, code on the main line |

The supervisor never needs the sources: it passes on ids and paths, and an executor reads the brief the expert
wrote for its task. The expert never needs the build environment: it reads the task, the plan and the code as
committed.

**What is not there yet.** The generated expert role is written for the same-machine layout. On a separate
machine three things are your responsibility today:

1. **The home is generated for two folders on one machine**: the supervisor's checkout, which the expert
   reads only, and the expert's own checkout. On a separate machine make both there (a second clone of the
   repository stands in for the supervisor's checkout) and build the home there with `build.py --expert`,
   passing the project's `harness-answers.json` with `--answers`. The expert then reads code and task files as
   committed, not from the supervisor's working folder.
2. **Untracked files do not travel.** Agent reports (`AI/Temp/reports/`) and plan drafts stay on the
   supervisor's machine. A "result reading" by the expert needs the report: commit it where the project allows
   that, or move it yourself.
3. **Material that must not enter the repository has no channel.** A private document for the expert, or a
   result from sensitive data for the supervisor, crosses machines outside the harness, by whatever means your
   environment permits. There is no file exchange pipeline apart from the repository yet.

Until that exists, treat the rule of thumb as binding: **what is committed is visible to every session and
every person with access to the repository.** An expert that works with sensitive material must be told, in
the part of its `CLAUDE.md` you write, what may be quoted in an answer and what may only be referred to.

## What stays on a machine

| Stays | Because |
|---|---|
| `.claude/board/local.json` | per checkout and untracked: who works here (`tb me`), the supervisor role, board commits, extra task sources, the reload list, `allowed_hosts` |
| `AI/Temp/` | untracked: agent reports, plan drafts, candidates of a harness update |
| the board's log, worktrees and working copies | local by nature |
| an expert's home folder and its sources | outside every checkout |
| credentials, deployment notes | never given to AI tools, never committed |
| each session's context | not shared at all; what matters is written to the task file or the handover |

## The web board on the network

The web board listens on the loopback address only, because it has no login. To read and answer from another
machine in a network you trust (a laptop, a tablet, a phone: the board has a layout for a narrow window), name the addresses by which this machine is reached in
the checkout's `.claude/board/local.json` and restart the board:

```json
{"me": "Alex", "allowed_hosts": ["192.168.1.20", "devbox.local"]}
```

The board then listens on every network interface and accepts requests addressed to a loopback name or to one
of the entries. Everyone who can reach the port can read every task and plan and answer as that checkout's
person, so restrict the port with the machine's firewall where the network is not yours alone. An agent never
sets this key; it is your decision.

## Rules that keep several sessions safe

- **One writer per file kind.** Task files change only on the main line and only through `tb`; code changes
  only on task branches; an expert's folder has one writer, the expert; the handover belongs to the
  supervisor.
- **Update before a write, commit right after.** A conflict in a task file is resolved by taking the incoming
  file and redoing the change with `tb`, never by merging by hand.
- **One supervisor.** Only it starts code-writing agents, lands and deploys.
- **Two writers never share a branch or a worktree.** Independent tasks run in parallel, each in its own.
- **Heavy commands take a slot.** The full test suite and whatever else a project names as a resource run
  through `tb run --wait`, one at a time per machine however many agents work, in a folder of locks shared by
  every worktree and project on that machine; the others queue, and the projects take turns
  (`.claude/board/README.md`, "Slots for heavy commands").
- **An agent stops a process by its id or port**, never by name: another session's board or test run may be a
  process of the same name.
