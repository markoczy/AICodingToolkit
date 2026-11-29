---
name: expert-ask
description: Applies whenever a task, plan, question or result touches the domain of one of the project's experts ({{expert_names}}; the domains are in AI/Methodology.md, "Experts") - the supervisor's steps for asking the expert on the board, the expert brief before a plan, the plan check before a plan's questions reach the user, fact and decision answers, what the briefs to agents name, and the handover. Use before answering, recommending or planning anything in an expert's domain, and when an expert's answer arrives.
---

# Asking an expert (supervisor's steps)

Read `AI/Methodology.md`, "Experts", first: it has the experts with their domains and the rules both sides keep.
`tb` = `{{python}} .claude/board/tb.py`.

1. **Whose is it.** At refinement, and whenever a question, a plan or a result comes up: does it touch an
   expert's domain (the table; in doubt it does)? Then you never answer it yourself: not `--for supervisor`, not
   as your recommended option of a question for the user, not under a blanket "go". You ask the expert.
2. **Ask.** `tb ask <id> --to {{expert_arg}} "<question> (a) ... (b) ..."`, then `tb done "<id> asked
   {{expert_arg}}"`: the expert's watcher sees a question only once it is {{committed_pushed}}. Give task ids and
   paths (a plan, a report, a file in the expert's folder), never a retelling of their content. From 03 or 04 the
   question moves the task, after the running agent finished: `tb move <id> userreview --ask "<question>" --to
   {{expert_arg}}`. Add the task to "Waiting on the expert" in the handover, tell the user in one line what
   waits on the expert, and go on with other work: your watcher wakes you with `T<nnn> now waiting on
   supervisor`. An answer takes minutes at best (two watchers), and nothing at all while the expert's session is
   not running: say so to the user when a question stays open.
3. **Refinement of a task in the domain** (`task-refine`). The expert brief comes first: `tb ask <id> --to
   {{expert_arg}} "Expert brief"`, and wait for `<the expert's folder>/briefs/<id>.md` before you fix the approach
   or commission a plan. When the plan is back (`task-refine`, step 5.2), the plan check comes before its
   questions go to the user: `tb ask <id> --to {{expert_arg}} "Plan check <plan path>"`, again for every plan
   revision; the expert answers the plan's questions of its domain or passes them on. A small task without a
   plan: ask the expert the concrete questions instead of a brief.
4. **When the answer is there.** Read it in the task file (`tb show <id>`); don't restate it anywhere. A fact:
   act on it. A recommendation ("needs the user's yes"): the expert has asked the user on the same task; act on
   it only after that question is answered (a), and record the Decisions line from the user's choice. Take the
   task out of "Waiting on the expert".
5. **Move to 02-Ready** only after the brief and the plan check were asked and answered (your check; the CLI
   only refuses while a question is open).
6. **Delegation** (`task-delegate`). The plan executor's brief names the expert brief's path and asks for a
   traceability table in the plan: each clause of the brief and of every expert answer, and where the plan
   applies it. An implementing executor's brief names the same path.{{#if review}} The reviewer's brief names it too: the
   reviewer checks the change against the brief and puts a rule whose reading is in doubt into its report as a
   question for the expert; you ask it and land only after the answer.{{/if}}
7. **Results.** A result that states something in the expert's domain (a research answer{{#if analyst}}, an analyst's
   numbers{{/if}}, a measured outcome) is not passed to the user as settled: ask the expert to read it (`tb ask <id>
   --to {{expert_arg}} "Result reading <report path>"`).
8. **Never** write into an expert's folder, and never do the expert's work because its answer is slow: a
   question that blocks is said to the user, who decides whether to wait.
