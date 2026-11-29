---
name: make-expert
description: Add an expert to a project that runs this toolkit's harness - an independent Claude session outside the project's checkout that answers the board's questions of one domain from its own sources. Asks for the expert's name, domain, home folder and sources, records it in the project's answers and updates the project's harness (the supervisor then asks the expert instead of answering itself), makes the expert's own checkout and writes its home folder with its instructions. A project can have several experts, one per domain. Use when the user wants an expert, a domain or methodology expert, a second pair of eyes for a domain, or another expert for a project ("make an expert for X", "add a legal expert to X", "set up the expert session"), and to refresh an existing expert's home after a toolkit update.
---

# Make an expert

An expert is a long-lived session of its own: it has a home folder outside every checkout, its own sources, and
a checkout of the project that only it uses. On the board it is a person, asked with `tb ask --to <name>`; the
project's rules for it are generated from the answer `experts` (`template/AI/Methodology.md`, "Experts", and
the `expert-ask` skill), the expert's own instructions from `expert/` here. You work in the project's checkout
and in two new folders, none of which is this repository: change there only what this skill describes.

## 1. What to ask

Find the project and its answers file as in the `harness-update` skill, step 1. Then ask the user, in one
message, offering the defaults:

1. **Name**: one word, as written in task files (default `Expert`; a second expert gets a name of its domain,
   e.g. `Legal`). Not a name of `people`, a role or another expert.
2. **Domain**: one sentence that completes "a task, plan, question or result is this expert's when it touches
   ...", e.g. "a definition, threshold, unit or default of the pricing method; the design or the reading of a
   study". It decides when the supervisor must ask, so it names things one can recognise in a task, and it does
   not overlap another expert's domain. Help the user sharpen it; never invent it.
3. **Sources**: the folders or files the expert reads its answers from (documents, a knowledge base, standards),
   and which of them decides when they disagree.
4. **Home**: the folder the expert's session runs in. Default: a new folder next to the project's checkout,
   `<checkout name>-<Name>-home`. An existing folder is fine (its `CLAUDE.md` keeps every line). It must lie
   outside the project's checkout and outside the expert's checkout.
5. **The expert's checkout**: default `<checkout name>-<Name>` next to the project's checkout.
6. **Folder in the repository** for the expert's files: default `AI/Experts/<Name>`. Name another one only when
   the project already keeps such files elsewhere.

## 2. The project learns about the expert

1. Add the expert to `experts` in the answers file: `{"name": ..., "domain": ..., "folder": ...}` (the list may
   not exist yet in a file from before 1.5.0). `python build/build.py --check <answers>` must pass.
2. Update the project's harness with the `harness-update` skill, steps 2 to 4: the report first, apply on the
   user's yes, merge the candidates, check, commit on the user's OK. The report shows the board's `people` with
   the new name, the `expert-ask` skill, the "Experts" section of `AI/Methodology.md` and the pointers in the
   supervisor's skills and the agent definitions. A project on an older toolkit version gets that update in the
   same run: tell the user so before applying.
3. The handover is the project's own file and is not rewritten: add the section `## Waiting on the expert`
   (`- Nothing.`) after "Waiting on the user" when it is missing, and one line under the notes: `- Expert <Name>
   added (<domain in a few words>): read "Experts" in AI/Methodology.md and the expert-ask skill, then remove
   this line.` Commit it with the update.
4. The expert's checkout comes from the server, so the update must be there: git: ask the user to push, or for
   the OK to push; svn: the commit is enough. Don't go on before that.

## 3. The expert's checkout

1. git: `git clone <url> <the expert's checkout>` with the url of `git -C <project> remote get-url origin`, on
   the main line. svn: `svn checkout <the trunk url of the project> <the expert's checkout>`. A folder that
   already holds such a checkout is updated instead; anything else in the way: stop and ask.
2. In it: `<python> .claude/board/tb.py me <Name>` (the checkout's untracked `local.json`), then
   `<python> .claude/board/tb.py watch --for <Name> --once --no-server` must run without an error. `<python>` is
   the project's python command; a virtual environment of the main checkout works from here by its full path
   (the board's command line needs the standard library only).
3. Nothing else is set up there: no session ever starts in this folder, so its `CLAUDE.md`, settings and hooks
   stay unused.

## 4. The expert's home

1. `python build/build.py --expert <Name> --project <project> --home <home> --clone <the expert's checkout>`
   (`--python <command>` when the expert runs `tb` with another python than the project's answer, `--answers
   <file>` for an answers file outside the project). It writes `<home>/CLAUDE.md`: a new file gets a skeleton
   for the expert's own rules and the generated role below it; an existing file keeps every line and gets the
   role as a block at its end. It refuses a home inside a checkout and an expert the project does not know yet.
2. Fill the parts above the generated block with the user: what the expert knows and decides, the domain rules
   that outrank everything else, the sources with their paths, their order and how they are cited, the writing
   style. Write what the user says; leave a part as it is rather than invent it. In an existing file, read the
   old text against the new block with the user and remove from the old text what the block now says.
3. Nothing else goes into the home. The expert creates its folder in the repository (`Facts.md`, `Traps.md`,
   `briefs/`) with its first answer.

## 5. Hand over

Tell the user, in a few lines:

- How to start the expert: a Claude Code session in the home folder, with the supervisor's checkout and the
  source folders added as further folders of the session, but **not** the expert's checkout (it is used through
  the shell only). First message: "start". It then updates its checkout, lists what waits on it and starts its
  watcher.
- What changes for the supervisor: it asks the expert on everything in the domain (`tb ask <id> --to <Name>`),
  waits for the expert brief before a plan and for the plan check before a plan's questions reach the user. A
  supervisor session that is running reads the new line in its handover at its next start or compaction.
- What it costs: one more long-lived session; an answer takes minutes while the expert's session runs and does
  not come at all while it is closed.
- The paths: home, the expert's checkout, its folder in the repository.

## Later

- **Another expert**: this skill again with another name and a domain that does not overlap.
- **After a toolkit update**: run step 4.1 again for every expert, after the project's own update; it replaces
  only the generated block. An open expert session reads the file again at its next start or compaction.
- **Changing a domain or removing an expert**: edit `experts` in the answers file and update the project (step
  2). A removed expert must have no open question on the board (`tb watch --for <Name> --once --no-server` in its
  checkout); its folder in the repository stays, the user deletes the home and the checkout.
