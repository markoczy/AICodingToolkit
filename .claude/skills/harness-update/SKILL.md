---
name: harness-update
description: Bring the AI coding harness of one running project to this toolkit's current version - prints what changed since the project's version, replaces the generated files the project never edited, merges the ones it did, carries out the changelog's upgrade steps, runs the board's tests and commits. Use when the user wants to update, upgrade, reintegrate or sync the harness of an existing project ("update the harness in X", "bring X to the new version", "what would an upgrade of X change").
---

# Harness update

You bring one project's harness to the version in this toolkit's `VERSION`. The tool is
`python build/build.py --upgrade <project>` (README.md, "Versions"); `CHANGELOG.md` says what each version
changed and what a project does by hand. You work in the project's checkout, which is not this repository: change
there only what this skill describes, and nothing in its task files, plans or code.

## 1. Find the project and its answers

1. The project is the folder of its main checkout (it has `.claude/` and `CLAUDE.md`). Ask if the user did not
   name it.
2. The answers: `harness-answers.json` in the project, else `dist/<project-slug>-answers.json` here, else ask
   the user where the file is. Pass a file outside the project with `--answers <file>`.
3. A project that was never built from the toolkit has no answers file. Write one in the scratchpad from
   `python build/build.py --questions`: read each answer from the project (`.claude/board/board.json` for the
   people, ownership, types, colours, port and timings; `CLAUDE.md` and `AI/Methodology.md` for the version
   control, the main line, the deploy meaning and whether a reviewer and an analyst exist; `.claude/settings.json`
   for the windows and the tool lists), show the list to the user and have it confirmed. Never decide an answer
   the files do not show. Validate with `python build/build.py --check <file>`.

## 2. Report first

1. The project must be quiet: its main checkout on the main line without uncommitted changes (`git status` /
   `svn status`), and no agent running (`AI/SupervisorHandover.md`, "Agents"). If not, say what is in the way
   and stop; the user decides.
2. Run the report: `python build/build.py --upgrade <project> [--answers <file>]`. It changes nothing.
3. Tell the user in a few lines: the versions, what changes for the agents (from the changelog entries), the
   upgrade steps to do by hand, the new settings and their defaults, and the counts per group, naming the files
   under `merge`, `own`, `orphan` and `pending`. Ask whether a new setting should differ from its default (then
   change it in the answers file and run the report again) and whether to apply. Apply only on a yes.

## 3. Apply and merge

1. `python build/build.py --upgrade <project> [--answers <file>] --apply`.
2. Every candidate in the project's `AI/Temp/harness-upgrade/` is the new version of a file that also differs
   in the project. Compare the two (`diff <project>/<path> <project>/AI/Temp/harness-upgrade/<path>`):
   - The project's file has nothing of its own (it is only older): replace it with the candidate.
   - The project edited it: bring the toolkit's change into the project's file and keep the edit. An edit that
     every project should have belongs in the toolkit: note it for the user as a proposal, don't drop it.
   - `AI/Context.md`: only take over what the new template adds or renames (a section, a pointer); the content
     is the project's.
   - Unsure which side is right: leave the file, keep the candidate and ask the user.
   Delete each candidate when its file is done. A candidate left over shows as `pending` in the next report.
3. A project without a manifest (built before 1.0.0) lists every differing file under `merge`. Most are only
   older; go through them all once.
4. Do the **Upgrade steps** of every changelog entry the report printed, in the project.
5. Subversion: `svn add` what the report added and `svn rm` what it deleted.

## 4. Check and commit

1. In the project: `python -m pytest .claude/board/tests -q` (and `.claude/svn/tests` for svn) must pass, and
   `python .claude/board/tb.py check` must report no problem. A failure after a merge is yours to fix; a
   failure in an untouched file is a toolkit bug: stop and report it.
2. Run the report once more: `replace`, `add`, `remove` and `merge` must be empty; `kept` lists the project's own
   edits.
3. Show the user the summary of the change (`git status --short` / `svn status`) and commit in the project on
   the user's OK: `harness: <old> -> <new>` as the message, the files of the harness and the handover only. Don't
   push; the project's supervisor or the user does.
4. Tell the user: the new version, the files merged by hand, the steps done, what is left (a candidate kept, a
   question), the proposals for the toolkit, and that the supervisor's handover has a line telling it to read
   the changelog. A supervisor session that is running reads it at its next start or compaction; the user can
   tell it to read `AI/SupervisorHandover.md` now.
