# Testing manifesto

How much this project tests. Binding for the executors{{#if review}} and the reviewer{{/if}}. Where the tests live and how to run
them is in [Context.md](Context.md) ("Testing").

Level: **{{testing}}** (one of extensive, medium, low, off; chosen when the harness was built, `SETUP.md` says how
to change it). A task file that asks for more or less in its Acceptance wins for that task.

{{#if tests_extensive}}
## Extensive: every change is proven by a test

- Untested new functionality is not acceptable: every behavior change has a test, every bug fix a regression
  test.
- A test exercises the changed code path: it fails without the change (a test that passes on {{main_ref}} too
  proves nothing).
- A change that alters outputs or stored data is proven: a parity test against the old implementation when the
  behavior stays identical, or a test of the deliberate difference.
- Run the full suite before handing back; everything must pass.
{{/if}}
{{#if tests_medium}}
## Medium: test the logic, run the rest

- Every bug fix has a regression test.
- New or changed logic has tests: calculations, parsing, state changes, data transformations, anything with
  branches or edge cases. Cover the main path and the edge cases likely to break, one test per behavior.
- No tests for glue: wiring, configuration, layout, texts, logging, thin wrappers around a library. Run those
  once and say what you saw.
- A test exercises the changed code path: it fails without the change.
- A change that alters outputs or stored data is proven by a test (parity with the old implementation, or the
  deliberate difference).
- Run the full suite before handing back; everything must pass.
{{/if}}
{{#if tests_low}}
## Low: test only what would hurt

- Write a test only where a mistake would be costly or would go unnoticed: a core calculation, data that is
  stored or migrated, a bug that came back before. A handful of tests per task at most; none is a valid number.
- Everything else is verified by running it once (below).
- A change that alters outputs or stored data: compare old and new on one example and report the difference.
- Existing tests keep passing: run the suite once before handing back, update a test your change breaks on
  purpose, delete a test whose behavior is gone.
{{/if}}
{{#if tests_off}}
## Off: no new tests

- Don't write tests; the tokens go into the implementation.
- Verify by running what you built once (below).
- A change that alters outputs or stored data: compare old and new on one example and report the difference.
- Tests that exist keep passing: run them once before handing back, update a test your change breaks on purpose,
  delete a test whose behavior is gone. Don't add to them.
{{/if}}

## At every level

- Evidence in the hand-back: the test result, and for anything no test covers, what you ran (the command, the
  page, the function on a real example) and what you saw. "It should work" is not a result.
- No live network calls and no dependency on real production data in tests.
{{#if review}}
- The reviewer judges tests against this level: a missing test the level requires is a finding; a test the level
  does not require is not asked for.
{{/if}}

## Heavy commands take a slot

Several agents work on this machine at the same time, and it cannot carry several full test suites at once. The
commands that are heavy on the machine are therefore named as `resources` in `.claude/board/board.json`: the
full suite, and whatever else this project lists. `tb slots` (`tb` = `{{python}} .claude/board/tb.py`) prints
them, with who runs one right now.

- Run such a command only through `tb run --wait --by "<your role> <task id>" <resource>`, in the background;
  a command of your own that is as heavy runs as `tb run --wait <resource> -- <command>`. Never start it
  directly. The test files you are working on are not heavy: run those directly, as often as you need.
- `--wait` queues for the slot and runs the command when it is your turn and the machine has enough free
  memory; it prints `WAITING for ...` lines meanwhile. The projects of this machine take turns, and inside a
  project the first to ask is the first to run, so waiting always ends. Go on with other work of your task
  until the command ends; never write a retry loop of your own, never run the command directly instead, and
  never stop the one that holds the slot. `--timeout S` gives up after S seconds of waiting.
- Without `--wait`, `BUSY: ...` and exit code 75 mean that no slot was free, others wait in the queue or the
  machine was short of memory: nothing was run.
- Every run is recorded with the revision it ran on and whether the tree was clean. Run the full suite on the
  committed head you hand back, so that the record counts; a run on uncommitted changes is recorded as such,
  and a command of your own (`tb run <resource> -- <command>`) never counts as the resource passing.
{{#if review}}
- The reviewer does not repeat a full suite that already passed on the head it reviews: `tb runs <resource>
  --head <revision>` exits 0 when a run passed on that revision with a clean tree. It then runs only the test
  files the change adds or touches, and runs the full suite itself (through `tb run`) when that command exits 1.
{{/if}}
- A project that lists no resources has no slots: `tb slots` says so, and the commands run directly.
