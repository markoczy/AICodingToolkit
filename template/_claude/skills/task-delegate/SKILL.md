---
name: task-delegate
description: Start an agent on a task - executor or executor-light to plan or implement on a task branch{{#if git}} and open a pull request{{/if}}{{#if review}}, reviewer to review a {{review_noun}}{{#if analyst}} and measure its data impact{{/if}}{{/if}}{{#if analyst}}, analyst to answer a data question{{/if}}, researcher to answer a reading-heavy question - with a complete brief, and record its result in the task file when it returns. Use whenever work should leave the supervisor's context.
---

# Delegation

`tb` = `{{python}} .claude/board/tb.py`{{#if svn}}, `sv` = `{{python}} .claude/svn/sv.py`{{/if}}. Agents are defined in `.claude/agents/`.
Start them with the Agent tool (`subagent_type`), in the background, so you stay responsive to the user.

## Pick the agent

| Work | Agent | Isolation |
|---|---|---|
| Plan for a non-trivial task; new design; first implementation of a large or logic-heavy change | `executor` | `worktree` (implementation); none for plan only |
| {{#if review}}Review fix list{{else}}Fix list{{/if}}; small contained bug; docs/config; refactor with a parity test | `executor-light` | `worktree` |
{{#if review}}
| Review one {{review_noun}}{{#if analyst}}, including its measured data impact{{/if}} | `reviewer` | none (it {{#if git}}checks the PR out into its own temporary worktree{{else}}makes its own working copy with `sv wt add`{{/if}}) |
{{/if}}
{{#if analyst}}
| Data question (how often, how much, does A agree with B) | `analyst` | none |
{{/if}}
| Reading-heavy question (library, API, data source, paper, unfamiliar code area) | `researcher` | none |

{{#if svn}}
`isolation: "worktree"` gives the agent a fresh trunk checkout in `<checkout>.worktrees/` (WorktreeCreate hook,
`.claude/svn/`); the agent switches it to its branch. {{/if}}Escalate `executor-light` -> `executor` after two {{#if review}}review{{else}}fix{{/if}}
rounds on the same task, or as soon as it reports a design question. Never start two writers on the same branch
or files at the same time.

**In stages.** An agent's context is compacted at {{agent_window_k}} tokens, and a change too large for it makes the
executor loop (compact, read again, compact). Delegate one plan stage per executor, one after the other on the
same branch (brief "Executor - one stage"), when the plan estimates more than about 1M tokens for one
{{#if git}}PR{{else}}branch{{/if}}, or when an executor handed back "stopped: does not fit my context". A plan without stages: take the
steps from the executor's progress file, or commission the split first (plan-only executor).
{{#if experts}}

**In an expert's domain** (`AI/Methodology.md`, "Experts"). Add to the brief of an executor{{#if review}} or reviewer{{/if}}: "Expert
brief: `<the expert's folder>/briefs/<id>.md` (read it; it and the expert's answers in the task file bind)". A
plan executor is also asked for the traceability table (`expert-ask` skill, step 6). Name the path; never copy
or summarize the brief.
{{/if}}

## Before starting

- **Implementation:** the task is in 02-Ready **and the start approval is recorded** (a Decisions line
  "start approved"{{#if open}}, by anyone{{else}} by its owner{{/if}}; ground rule 2). If not, ask for it (`tb ask <id> --for user "Start <id>?
  (a) yes (recommended) (b) not yet"`) and stop. Branch name `<id lowercase>-<slug>` (e.g.
  `t012-weekly-export-labels`): {{#if svn}}`sv branch create <branch> -m "<ID>: branch for <title>"`, then {{/if}}`tb move <id>
  implementation --branch <branch>`, {{commit_push}} the task file, update the handover, and start the executor
  with that branch name{{#if git}} (it creates the branch in its worktree){{/if}}.
- **Fix round:** the task is {{#if review}}back {{/if}}in 03 with its branch{{#if git}} and PR; the same branch and PR are{{else}}; the same branch is{{/if}} reused.
- **Plan only:** the task stays in 01; `tb set <id> waiting_on=executor`; `tb log <id> "plan commissioned"`.
{{#if review}}
- **Review:** the task is in 04 (`tb move <id> codereview {{review_flag}}` when the executor reported the
  {{#if git}}PR{{else}}revision{{/if}}).
{{/if}}
- **{{#if analyst}}Data question / research{{else}}Research{{/if}}:** `tb log <id> "{{#if analyst}}analysis|{{/if}}research: <question>"` if it belongs to a task. A
  task of `type: research` goes to 03 while the agent runs (`tb move <id> 3`, no branch) and from 03 straight to
  07 with `--tokens` and `--reason "result: ..."` when the answer is logged; it never uses 04 or 06.

Every start goes into `AI/SupervisorHandover.md` ("Agents"), every return out of it.

## Brief templates

The agent starts cold: everything it needs is in the prompt or in files it is told to read. Copy decisions from
the task file; don't paraphrase them away.

**Executor - implement**
{{#if git}}
```
Task <id>: <title>. Task file: <path> (read it; don't edit task files, don't run tb write commands).
Plan: <path or "none - small fix">. Branch: create <branch> from origin/{{main}} in your worktree.
Decisions already made with the user (binding):
- <copied from Decisions>
Done means: <acceptance, short>. Merge origin/{{main}} and run the full suite before handing back; push, write the
PR text to AI/Temp/reports/<id>-pr.md in your worktree (it names <id>), open the PR with gh pr create --body-file
on it, then git switch --detach. Final message short (your agent definition, "Short final message"): PR URL,
impact, tests, proposals, tokens, and the full path of your report file (AI/Temp/reports/ in your worktree) with
the details.
Out of scope: <...>. Context you may use but must never write into tracked files: <... or "none">.
Save tokens: reuse what you computed, no repeated full runs, no idle polling; stop and report on a design question.
```
{{else}}
```
Task <id>: <title>. Task file: <path> (read it; don't edit task files, don't run tb write commands).
Plan: <path or "none - small fix">. Branch: <branch> (exists; run `{{python}} .claude/svn/sv.py switch <branch>`
in your working copy first).
Decisions already made with the user (binding):
- <copied from Decisions>
Done means: <acceptance, short>. Commit with `sv commit`, sync with `sv sync` before handing back. Final message
short (your agent definition, "Short final message"): branch head revision, impact, tests, proposals, tokens, and
the report file in AI/Temp/reports/ with the details.
Out of scope: <...>. Context you may use but must never write into versioned files: <... or "none">.
Save tokens: reuse what you computed, no repeated full rebuilds, no idle polling; stop and report on a design question.
```
{{/if}}

**Executor - one stage** (`worktree`; a fresh executor per stage, never the one that stopped)
```
Task <id>: <title>, stage <n> of <m>: <the stage, one line>. Task file: <path> (read it; don't edit task files,
don't run tb write commands). Plan: <path>; read its overview and this stage's section, not the other stages.
Branch: <branch> ({{#if git}}create it from origin/{{main}} | exists: git fetch, then git switch <branch> in your worktree{{else}}exists: `{{python}} .claude/svn/sv.py switch <branch>` in your working copy{{/if}}).
Progress so far: <{{#if git}}full path of {{/if}}the progress file of the stage before, or "none - first stage">. Read it first{{#if git}}, copy it into
your worktree's AI/Temp/reports/{{/if}} and continue it; then read only the code this stage touches.
Decisions already made with the user (binding):
- <copied from Decisions>
Done means: <this stage's part of the acceptance>, its tests passing, committed{{#if git}} and pushed (no PR){{/if}}, progress file
updated (done, what the next stage must know, left){{#if git}}, then git switch --detach{{/if}}. <Last stage: {{#if git}}merge origin/{{main}}, full suite, open the PR{{else}}`sv sync`, full suite{{/if}},
as in your agent definition.> Final message short: head {{#if git}}commit{{else}}revision{{/if}}, the stage's result and tests in one line each,
tokens, the progress file{{#if git}} (full path){{/if}}.
Out of scope: the other stages; <...>. Context you may use but must never write into {{tracked}} files: <... or "none">.
```

**Executor - plan only** (no isolation needed)
```
Task <id>: <title>. Task file: <path>. Write a plan only (no implementation, no commits): template in
AI/Plans/README.md, file name from `{{python}} .claude/board/tb.py next-plan "<title>"`. Write the plan to the main
checkout's AI/Temp/plans/<file name>, not into your final message; I move it into AI/Plans and commit it. Final
message short: the file, a few lines of summary, the open questions one line each. Decisions so far: <...>.
Questions for the user go into the plan's "Open questions", each with options (a), (b)... and a recommendation.
Then stop and report.
```

**Executor-light - fix round**
{{#if git}}
```
Task <id>, branch <branch>, PR #<n> (in your worktree: git fetch, then git switch <branch>). Fix exactly these {{#if review}}review findings{{else}}points{{/if}}
on that branch:
1. <finding: file:line, what is wrong, the decided fix>
...
{{#if review}}
The reviewer's full report (evidence, repro scripts): <main checkout>/AI/Temp/reports/<id>-review-<sha7>.md.
{{else}}
The first executor's report: <the full path it gave>.
{{/if}}
Merge origin/{{main}}, run the full suite, push to the same branch (no new PR), then git switch --detach. Short
final message: new head commit, per finding the change and covering test in one line, tokens; before/after evidence in your report file
(AI/Temp/reports/ in your worktree, full path in the message). Stop and report if a fix needs a design choice.
```
{{else}}
```
Task <id>, branch <branch> (switch your working copy to it). Fix exactly these {{#if review}}review findings{{else}}points{{/if}} on that branch:
1. <finding: file:line, what is wrong, the decided fix>
...
{{#if review}}
The reviewer's full report (evidence, repro scripts): AI/Temp/reports/<id>-review-r<rev>.md in the main checkout.
{{else}}
The first executor's report: AI/Temp/reports/<id>-executor-r<rev>.md in the main checkout.
{{/if}}
Commit with `sv commit`, sync with `sv sync`; short final message: new branch head revision, per finding the change
and covering test in one line, tokens; evidence in your report file. Stop and report if a fix needs a design choice.
```
{{/if}}

{{#if review}}
**Reviewer**
{{#if git}}
```
Review PR #<n> (branch <branch>, head <sha>) for task <id>. Task file: <path>. Plan: <path or none>.
Decisions: <...>. The executor claims: <expected impact from its report>. Verify it{{#if analyst}} numerically{{/if}}.
Data/configs you may use read-only: <... or "none">. The executor's report file: <full path it gave, usually in its worktree>.
Short final message (verdict, findings one line each, impact, proposals, tokens); the full report with
deployment notes in AI/Temp/reports/<id>-review-<sha7>.md.
```
{{else}}
```
Review branch <branch> at r<rev> for task <id>. Task file: <path>. Plan: <path or none>. Decisions: <...>.
The executor claims: <expected impact from its report>. Verify it{{#if analyst}} numerically{{/if}}.
Data/configs you may use read-only: <... or "none">. The executor's report file: AI/Temp/reports/<id>-executor-r<rev>.md.
Short final message (verdict, findings one line each, impact, proposals, tokens); the full report with
deployment notes in AI/Temp/reports/<id>-review-r<rev>.md.
```
{{/if}}
{{/if}}
{{#if analyst}}

**Analyst**
```
Question: <one data question>. Why we ask: <the decision it informs, task id>. Data: <where, read-only>.
Short final message (answer with key numbers, method, report file); the details and how to reproduce in
AI/Temp/reports/; stop when answered.
```
{{/if}}

**Researcher**
```
Question: <one question>. Why we ask: <the decision it informs, task id>. Sources to prefer: <...>.
Short final message (answer, relevance, report file); the sourced details in AI/Temp/reports/; stop when answered.
```

## On return (do this immediately)

Read the agent's short final message and its token count from the completion notification. Open its report file
(`AI/Temp/reports/`) only for a detail you need now (a finding to pass on, a number to log); never paste it into a
brief: name the file instead, so the next agent reads it. Note the agent's {{worktree}} {{#if git}}path{{else}}name (its path under
`<checkout>.worktrees/`){{/if}} in the log, so it can be removed later.{{#if git}} An executor leaves its worktree detached
(`git switch --detach`), so the branch is free for the next agent.{{/if}}

{{#if git}}
- **A pull request, first:** it must be this task's. `gh pr view <n> --json body -q '.body | contains("<id>")'`
  prints `true` (a check that does not read the text). If not, the executor's text is in its worktree:
  `gh pr edit <n> --body-file <worktree>/AI/Temp/reports/<id>-pr.md`.
{{/if}}
{{#if review}}
{{#if git}}
- **Executor, PR opened:** `tb move <id> codereview --pr <n>`; `tb log <id> "executor: <one-line summary>;
  impact: <...>; worktree <path>; tokens <n>k"`; record proposed tasks (`task-new`); start the reviewer.
{{else}}
- **Executor, branch handed back:** `tb move <id> codereview --rev <n>`; `tb log <id> "executor: <one-line
  summary>; impact: <...>; working copy <name>; tokens <n>k"`; record proposed tasks (`task-new`); start the
  reviewer.
{{/if}}
{{else}}
- **Executor, {{#if git}}PR opened{{else}}branch handed back{{/if}}:** `tb log <id> "executor: {{review_ref}}; <one-line summary>; impact: <...>;
  {{worktree}} <{{#if git}}path{{else}}name{{/if}}>; tokens <n>k"`; record proposed tasks (`task-new`); then the `task-land` skill, which lands
  a finished task at once (no reviewer in this project; the task stays in 03 until then).
{{/if}}
- **Executor, stage done (not the last):** `tb log <id> "executor: stage <n>/<m> done at <head>; {{worktree}} <{{#if git}}path{{else}}name{{/if}}>;
  tokens <n>k"`; the task stays in 03; start the next stage with a fresh executor.
- **Executor stopped, "does not fit my context":** `tb log <id> "executor stopped (context): head <head>; done
  <steps>; {{worktree}} <{{#if git}}path{{else}}name{{/if}}>; tokens <n>k"`. Don't resume it (its context is the problem); continue
  "In stages" from its progress file. If one stage alone does not fit, the task is too large:
  `tb move <id> refinement --reason "split: <what does not fit>"`.
- **Executor, plan written:** move the file from `AI/Temp/plans/` to `AI/Plans/`{{#if svn}} (`mv`, then `svn add`){{/if}},
  `tb set <id> plan=<path> waiting_on=supervisor`; `tb log <id> "plan written; tokens <n>k"`; commit; continue
  in `task-refine` (step 5).
- **Executor stopped with a question:** for the supervisor, `tb ask <id> --for supervisor "<question>"`; for the
  user, the question moves the task to 05-UserReview in one call: `tb move <id> userreview --ask "<question,
  options (a)/(b)/..., its recommendation>"` (no new input while it is in 03/04: `tb ask --for user` is refused
  there); if it needs a redesign, `tb move <id> refinement --reason "<design question>"`.
{{#if review}}
- **Reviewer:** `tb log <id> "review {{#if git}}PR #<n> @<sha7>{{else}}r<rev>{{/if}}: <verdict>; <top findings>; tokens <n>k"`, then the
  `task-land` skill.
{{/if}}
- **{{#if analyst}}Analyst / researcher{{else}}Researcher{{/if}}:** `tb log <id> "{{#if analyst}}analysis|{{/if}}research: <answer in one or two lines>; tokens <n>k"`;
  act on it.
- **Agent failed or hit a usage limit:** resume it with SendMessage (it keeps its context and {{worktree}}) rather
  than starting a new one; log what happened.

Agents' final messages arrive in your context in full, so briefs and messages to agents stay short too: point to
files (task, plan, report) instead of copying them. Then update the handover, `tb check`, {{commit_push}}
(`{{vcs_commit_tasks}}`), and tell the user only what matters to them.
