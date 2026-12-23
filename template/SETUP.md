# Setting up the AI coding harness in {{project}}

This bundle was generated for: **{{vcs_name}}**, main line `{{main}}`, {{#if multiuser}}multi-user ({{#if strict}}strict{{else}}open{{/if}} ownership; people: {{people_json}}){{else}}single user ({{user}}){{/if}},
{{#if analyst}}with{{else}}without{{/if}} the analyst agent, deploy target: {{deploy_where}}; testing level **{{testing}}**, {{#if review}}with{{else}}without{{/if}} code review. The answers are in `harness-answers.json`
(keep it: it rebuilds the same harness from the toolkit after an update). `.claude/harness.json` records the
toolkit version this bundle was built from and a hash of every generated file; commit it with the rest.

The harness is made from the AI Coding Toolkit's files and stays under the toolkit's license (Apache License
2.0): `.claude/harness-license.txt` and `.claude/harness-notice.txt` belong to it and are committed and passed
on with it. They cover the generated files only, not the project's own code and documents.

## 1. Copy the files

Unzip into the root of the project's main checkout ({{checkout_phrase}}). Nothing is overwritten
unless the project already has a file of the same name; `CLAUDE.md` is the one to merge by hand if it exists.
Files:

- `CLAUDE.md` (entry point for Claude Code), `AI/` (Context, Methodology, Testing, Tasks, Plans, SupervisorHandover),
- `.claude/settings.json` (permissions and hooks), `.claude/hooks/reload.py`, `.claude/agents/`, `.claude/skills/`,
- `.claude/board/` (the task board tool `tb`){{#if svn}}, `.claude/svn/` (the SVN workflow tool `sv`){{/if}}.

Delete `SETUP.md` and this bundle's `harness-answers.json` from the checkout when done, or keep the answers file
somewhere outside the repository.

## 2. Ignore the local files

{{#if git}}
Append the lines of `harness.gitignore` to the project's `.gitignore`, then delete `harness.gitignore`. The
board's own `.claude/board/.gitignore` is already in place (local.json, log/).
{{else}}
Run the `svn propset` commands in `svn-ignore.txt` once in the trunk checkout and commit; then delete the file.
{{/if}}

## 3. Install the board's dependencies

```bash
pip install -r .claude/board/requirements.txt
```

(Flask and markdown-it-py for the web board, pytest for the tests. The CLI and the watcher need only the standard
library; `{{python}}` must be Python 3.10 or newer.{{#if git}} `git` and the GitHub CLI `gh` (logged in) on PATH.{{else}} The `svn`
command line client on PATH (TortoiseSVN's command line tools are enough).{{/if}})

Check: `{{python}} -m pytest .claude/board/tests -q`{{#if svn}} and `{{python}} -m pytest .claude/svn/tests -q` (the latter
creates a throw-away repository with `svnadmin`){{/if}}.

## 4. Fill in the project context

`AI/Context.md` is a skeleton with TODO markers: the project description, structure, core design ideas, coding
guidelines, testing, documentation rules, build/run/deploy{{#if has_deploy}} (how {{main_ref}} reaches {{deploy_where}} and how the result is
checked){{/if}}. Every executor{{#if review}} and reviewer{{/if}} reads it completely at the start of every run; keep it under ~20 KB.
`/init` in Claude Code gives a first draft; shorten it to the rules an agent must not break.

Optional: give the web board the project's look by dropping a mark, a favicon and a background picture into
`.claude/board/brand/` (the README there lists the file names; nothing to configure).

Name the commands that are heavy on your machine, above all the full test suite, as `resources` in
`.claude/board/board.json`, e.g. `"resources": {"suite": {"command": "<the command that runs every test>"}}`.
Agents then run them through `tb run --wait suite`, one at a time on a machine however many agents work, and the
reviewer does not repeat a suite that already passed on the same head (`.claude/board/README.md`, "Slots for
heavy commands"). Without the key nothing is limited. Several projects on one machine that use the same
resource name share its slots and take turns: keep the name `suite` for a suite the machine carries only one
of, and choose another name for a command that may run beside it.

Review `.claude/agents/*.md` once: the templates speak of tests, docs and data in general terms; add the one or
two project-specific lines that matter (e.g. the test command, the reference data agents may use read-only).

## 5. First commit and first session

1. Set your name once per checkout: `{{python}} .claude/board/tb.py me {{user}}`.
{{#if git}}
2. `git add CLAUDE.md AI .claude .gitignore && git commit -m "AI coding harness" && git push`.
{{else}}
2. `svn add --force CLAUDE.md AI .claude && svn commit -m "AI coding harness"`.
{{/if}}
3. `{{python}} .claude/board/tb.py me {{user}} --role supervisor` (the reload hook then injects the supervisor role
   into every Claude Code session of this checkout, also after `/clear`; the environment variable
   `CLAUDE_ROLE=supervisor` does the same for one launch).
   Start Claude Code in the checkout and run `/supervisor`. It reads Context, Methodology and the handover,
   starts the watcher (which starts the web board at http://127.0.0.1:{{port}}/) and works the board. Record the
   first tasks with `/task-new` or by telling the supervisor what needs doing.
{{#if multiuser}}
4. Each other developer: {{own_checkout}}, `pip install` as above, `tb me <their name>`,
   `tb me <their name> --board-commits on`, then `/coordinator` in Claude Code. New developers are added to
   `people` in `.claude/board/board.json` by the supervisor's user first.
{{/if}}

Token usage: `.claude/settings.json` caps every session's automatic compaction window at {{compact_window_k}} tokens
(`autoCompactWindow`; the agents' own window of {{agent_window_k}} tokens is in their definitions) and lets an idle
session compact itself, and it removes tools nobody uses here from every request (`permissions.deny`, and
`disallowedTools` in the executor definitions; `AI/Methodology.md`, "Context size"); a long-lived supervisor whose context is re-read
at every wake-up costs a multiple of its context size, and the handover plus the reload hook make compaction and
`/clear` safe at any time. Change the cap with `/autocompact <tokens>` (per user) or in the setting.

## 6. Keeping the harness current

The harness is generated from a toolkit. To change a rule for every project, change it in the toolkit's
templates and rebuild with `harness-answers.json`; to change it for this project only, edit the files here (the
next rebuild then needs a merge). The board tool and its tests are plain code: fix them here and port the fix
back to the toolkit.

### Updating to a newer toolkit version

`.claude/harness.json` records the version this harness was built from and a hash of every generated file. In
the toolkit, with no agent running in this project and the task files {{committed_pushed}}:

```bash
python build/build.py --upgrade <this checkout> [--answers <harness-answers.json>]    # the report, changes nothing
python build/build.py --upgrade <this checkout> [--answers <harness-answers.json>] --apply
```

The report prints the toolkit's changelog since this harness's version (what changes for the agents, the steps
to do by hand, new settings) and what happens to each file. A file nobody edited here is replaced, added or
deleted. A file edited here stays: when the toolkit changed it as well, its new version is put into the
{{untracked}} `AI/Temp/harness-upgrade/` to merge by hand; delete each candidate when it is merged (a later
run lists the ones still there as pending). `AI/Context.md` and `AI/SupervisorHandover.md` are never replaced;
the handover gets one line that tells the supervisor which entries of `.claude/harness-changelog.md` (the
toolkit's changelog, part of the harness) to read. The toolkit's `/harness-update` skill does all of this.

### Adding an expert

An expert is an independent session outside this checkout that answers the board's questions of one domain
from its own sources{{#if experts}} (`AI/Methodology.md`, "Experts"){{/if}}. The toolkit's `/make-expert` skill adds one to this project:
it records the expert in the answers, updates this harness, makes the expert's own checkout and writes its
home folder.
Then do the changelog's upgrade steps, run the board's tests and commit{{#if svn}} (`svn add` and `svn rm` what the report
lists as added and deleted){{/if}}.

### Changing how much quality assurance the project gets

Two settings decide it; the `quality` answer is only a preset for their defaults (thorough: extensive tests and
code review; balanced: medium tests and code review; simple: low tests, no code review).

- **`testing`** (extensive, medium, low, off; here: **{{testing}}**) is the level of `AI/Testing.md`, the testing
  manifesto the executors{{#if review}} and the reviewer{{/if}} read. To change it, rebuild with the new answer and replace
  `AI/Testing.md` and `.claude/agents/executor.md`{{#if review}} and `reviewer.md`{{/if}} (the level is named there); `AI/Context.md` and
  `AI/Methodology.md` name it in one line each.
- **`review`** (here: **{{#if review}}on{{else}}off{{/if}}**) decides whether a reviewer agent checks every task in 04-CodeReview before it
  lands. Without it the supervisor lands a finished task straight from 03-Implementation and asks the user only
  when something is open. To change it, rebuild and replace `.claude/board/board.json` (`type_rules`),
  `.claude/agents/` (the reviewer comes or goes), `.claude/skills/`, `AI/Methodology.md`, `AI/Tasks/README.md`
  and `CLAUDE.md`; land or move back any task that sits in 04 before switching the review off.

In `harness-answers.json` the two settings are recorded next to `quality`: to switch the preset, change `quality`
and delete the `testing` and `review` lines (or set them), otherwise the recorded values win.
