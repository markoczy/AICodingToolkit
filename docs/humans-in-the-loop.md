# Humans in the loop

[Back to the overview](../README.md) · previous: [The task board](task-board.md) · next: [Where the sessions run](deployment.md)

The harness is built around one division of labour: **people decide, agents work.** This page shows who the
actors are, where exactly a person is asked, and what the agents may do without asking.

## The roles

| Role | Who | Does | Never |
|---|---|---|---|
| **user** | you | sets goals and priorities, answers questions, approves approaches, plans and task starts, decides judgment calls | |
| **supervisor** | the main Claude session, in the main checkout | keeps the big picture, runs the board, writes or commissions plans, briefs and steers agents, records every result, lands, deploys and verifies | makes large code changes itself, asks you what a task file already answers, starts a task without your approval |
| **executor** | an agent, strongest model | implements one task or writes its plan, in its own worktree on the task's branch, and hands back a pull request | lands, deploys, edits task files, works outside its task |
| **executor-light** | an agent, cheaper model | the same for already specified work: a fix list, a small bug, docs, a refactor with a parity test | designs; it stops and hands back instead |
| **reviewer** | an agent, strong model | reviews one pull request for intent, correctness, tests, scope, docs and impact, and returns a verdict | edits, commits, lands |
| **researcher** | an agent | answers one reading-heavy question with a short, sourced summary | writes to the repository |
| **analyst** (optional) | an agent | answers one data question by computing on a read-only data copy | writes to the repository or to real data |
| **coordinator** (teams) | the main Claude session of another developer, in that developer's checkout | runs the board for that developer: creates and refines tasks, records decisions, commissions plans and research, up to `02-Ready` | starts code-writing agents, reviews, lands, deploys |
| **expert** (optional) | an independent Claude session with its own sources | answers the questions of its domain on the board, in full and under its name | writes code or plans, starts agents, moves tasks |

Only one supervisor runs per project. It is the only session that starts code-writing agents, lands and
deploys, so there is one place where work in flight is known.

## One task, from idea to done

![One task from idea to done: the messages between you, the supervisor, the executor and the reviewer, with the points where you decide](img/human-loop.svg)

## Where a person decides

| Gate | What you are asked | How you answer | What it protects against |
|---|---|---|---|
| **The approach** (`01-Refinement`) | the open questions of the task: scope, behaviour, trade-offs, each with options and a recommendation | a letter, in chat or on the web board | an agent building the wrong thing well |
| **The plan** (`01-Refinement`, non-trivial work) | a summary of the plan an executor wrote: the design and its alternatives, the expected impact, the effort in agent terms | "approved", or changes | a large change whose cost and consequences nobody looked at |
| **The start** (`02-Ready`) | nothing is asked twice; the task waits until you say "start" for it | "start T012" | work beginning because it was merely possible; one approval covers one task |
| **A judgment call** (`05-UserReview`) | a question that came up in implementation or review: a deviation from the task, a risk, a "needs decision" verdict | a letter | an agent settling a design question alone |
| **A check of the result** (`05-UserReview`, optional) | "does the result look right?" | yes, or what is wrong | a result that meets the acceptance on paper only |
| **An expert's recommendation** | when an expert had to choose because its sources are silent or allow two readings | yes, or changes | a domain decision passing as a fact |

An approved plan is not a start approval, and neither is `02-Ready`: the start is its own decision, recorded
in the task file with the name of the person who gave it.

## What runs without you

- **Landing.** Once the reviewer approved a pull request, the supervisor merges it without asking again, then
  deploys and verifies as `AI/Context.md` describes, and tells you in a few lines what landed and its impact.
- **Fix rounds.** "Changes needed" goes back to an executor as a fix list on the same branch and to review
  again. You hear about it only if it turns into a decision.
- **Research and analysis** the supervisor needs to refine a task.
- **Bookkeeping**: every result, answer and decision is written into the task file at once, the handover is
  kept current, task changes are committed with a `tasks: ...` message.
- **New findings.** What an agent found but did not fix becomes a new task in `00-Conception`. It is never
  fixed silently inside another task.

In a project built **without code review** there is no reviewer: the supervisor lands what the executor hands
back finished (acceptance met, evidence given, nothing left open) and brings everything else to you. You are
then the only check, which is why this is the `simple` preset.

## How you are asked

- **In the task file, not in chat.** A question is written into its task with a number. The chat only says
  where it is ("T012 Q3-Q5 wait on you") unless you ask for the text.
- **Answerable in a few characters.** Every question offers options (a), (b), (c) with the recommendation first
  and marked. "a" is a complete answer; free text is for the cases where options make no sense.
- **Once.** The supervisor reads the task file before asking; an answered question is never asked again, also
  not by the next session or another agent.
- **Short and decision-first.** A message from the supervisor starts with what it needs from you; the details
  follow.
- **On the board, at your pace.** The web board shows what waits on you. Your answers are collected and handed
  to the supervisor together; **Wake the supervisor now** skips the wait.

## Working as a team

A project built for several people keeps one supervisor and gives every other developer a **coordinator**
session in their own checkout. A coordinator does everything up to `02-Ready` for its developer and leaves
implementation, review, landing and deployment to the supervisor.

- **Each checkout names its person** (`tb me <name>`). Every answer and note is recorded under that name.
- **Anyone may answer any open question**; the answer stands under the answerer's name until a later decision
  overrules it.
- **Ownership** is either *open* (the owner is the creator and addressee and has no special rights; anyone may
  refine, approve and start) or *strict* (the owner decides the task's questions, plan and start, and only the
  owner transfers it).
- **A question for one developer** is addressed `@<name>:`; "Waiting on: me" on that developer's board shows
  it.
- **Everyone sees the same board**: each running board and watcher updates its checkout every minute, each
  writer updates right before a write and commits right after, and a conflict is never merged by hand.

## Experts: a second authority for one domain

Some questions should not be answered by the session that also wants to finish the task: what a standard
says, what a methodology allows, how a contract reads. An **expert** is an independent session that owns the
reading of one such domain. The supervisor stops at everything in that domain and asks the expert on the
board; the expert answers from its own sources, in full and under its name.

- **A fact** (what the sources say) binds at once. **A decision** (the sources are silent or allow two
  readings, or a default changes) is recorded as a recommendation and waits for your yes.
- **Two gates** for a task in the domain: the *expert brief* before a plan is commissioned, and the *plan
  check* before the plan's questions reach you.
- **The supervisor passes on ids and paths, never the text**: it does not shorten, rewrite or pre-empt an
  expert's answer.

How an expert is set up and where it runs: [Where the sessions run](deployment.md).

## Confidentiality

What must not be published (you name it when the harness is built: host names, credentials, customer data,
...) stays out of tracked files, commit messages, pull request texts and agent reports. It reaches an agent
only in its prompt, with the instruction never to write it anywhere tracked; reviewers check diffs for it.
Credentials and passwords are never given to AI tools at all.
