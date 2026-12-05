---
name: backfill
description: Finishes a migration to marker 6 — launches the sdd:backfill workflow over the approved derived specification (the change `backfill`, one chunk per area), which names each criterion in the existing tests that pin it, writes tests for the rest and checks they bite; puts every dispute and unspecified behaviour to the operator and resumes; then runs `gate backfill`, and only when it passes writes the marker. It never pushes. Use when sdd:migrate hands over, or when sdd:status reports `migrating`. Do not use before the derived specification is approved and planned (use sdd:migrate), on a project already at marker 6, or to build an ordinary change (use sdd:build).
---

# Backfilling the derived specification

The workflow writes and checks the tests; this skill launches it, puts what it
cannot settle to the operator, and hands the verdict to the gate. Never edit
code or tests here, never settle a dispute or a gap on the operator's behalf,
and never push. The marker is written last, only after `gate backfill` passes
(design §8.4): until then `sdd:status` reads `migrating`.

## Before launching

These refusals come first and change nothing tracked; refuse unless each holds:

1. **Migrating.** `docs/.sdd-version` holds a number below 6, or nothing, and
   `docs/sdd/changes/backfill/plan.md` is committed; else point to `sdd:migrate`
   (a committed `6`: it is already migrated).
2. **The backfill is approved and current.** Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status backfill`. `draft` or
   `approval-stale`: an answer is being recorded; finish it as in "Resuming"
   below. `pass`: go to the last step. Exit 2: relay it and stop.
3. **Not the default branch** (the remote's `HEAD`, else `main`).
4. **The working tree is clean.** If `git check-ignore -q .claude/worktrees/x`
   fails, first add `.claude/worktrees/` to `git rev-parse --git-path
   info/exclude`; then `git status --porcelain -- . ':(exclude).claude/worktrees'`
   prints nothing.
5. **The test command passes** on `HEAD` (every dispute would otherwise be the
   suite's own failure), and **the Workflow tool is available**.
6. **No dead run left work behind.**
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" unfinished backfill`. Exit
   1: show its `git reset --hard <boundary>` for the operator to run (never you).

## Launching

The areas are the chunks of `docs/sdd/changes/backfill/plan.md`, in plan order:
each chunk's title is the area, its criteria are the `AC:` ids with their text
from `docs/sdd/spec/<area>.md`, `paths` its `Paths:` line split on commas, and
`done` whether it is ticked. Launch by name:

```
Workflow {name: "sdd:backfill", args: {
  base:               "<the backfill note's base:>",
  head:               "<git rev-parse HEAD>",
  testCommand:        "<test_command from .sdd/config.toml>",
  focusedTestCommand: "<focused_test_command, or the empty string>",
  pluginRoot:         "${CLAUDE_PLUGIN_ROOT}",
  areas:              [{name, criteria: [{id, text}], paths, done}, ...]
}}
```

Pass `maxAttempts` only if asked. If the named launch is refused, Read
`${CLAUDE_PLUGIN_ROOT}/workflows/backfill.js` and pass its text as `script`,
with the same `args`. If the run threw instead of returning, relay the error
and stop.

## What the operator settles

- **`blocked`**: relay kind, where and detail, and whether the branch was
  rewound. `agent-died`: launch again. `integrity`: inspect the paths with the
  operator (a wrong `Paths:` line is corrected in `plan.md`, committed as
  `chore(backfill): amend plan`).
- **Disputes** (status `disputed`): a new test fails on the existing code; the
  area was rewound and left open. Put each to the operator: is the code wrong,
  or the criterion? A criterion ruled wrong is amended or removed. A dispute
  ruled a code bug goes under the note's `## Expected failures` as `- <id>:
  <test> — <failure>`: its criterion stays, and the relaunched test writer keeps
  the test, marked as an expected failure in the project's own test framework.
  A later change fixes the code, with a `## Defects` entry naming the criterion.
- **`unspecified` entries**: each question to the operator, answered with a new
  criterion (numbered from the area's `next`, which then increases) or a line
  under the area's `## Left open on purpose`.
- **`survived` entries**: the operator marks one `equivalent` with a reason, or
  commits a catching test as `test(backfill):` and marks it `test-added`.

## Resuming

Set the note's `status: draft`, make the edits the answers call for (area files
and `## Expected failures` only), show them, and on the operator's clear yes set
`status: approved`, `approved_by: operator` and the new `contract_sha256:` from
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" contract-hash backfill`;
commit as `docs(backfill): approve`. Then write that hash into `plan.md`,
untick the chunk of every area an answer touched (its tests and ledger entries
are redone at its close), add a chunk for a new area, and commit `plan.md`
alone as `chore(backfill): amend plan`. Launch again; repeat until `done`.

## Report, gate, then `docs/.sdd-version`

1. **Write `docs/sdd/changes/backfill/report.md`** as `sdd:build` does
   (frontmatter `change: backfill`, `base:`, `head:`, `status: fail`; `## Summary`,
   `## Counts`, `## Sabotage`, `## Unspecified behaviour`, `## Known limits`,
   `## Gate` placeholder), plus `## Expected failures`: each test so marked, its
   criterion, and that a later change takes it as a `## Defects` entry.
2. **Run the gate**:
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" gate backfill`. Its probe runs the whole test command once per test
   file naming a derived criterion (it lists them first): tell the operator how
   many, and run it in the background when that may pass ten minutes.
3. **Commit** the report as `chore(backfill): gate`, and relay the gate's output.
4. **Only when the gate passes**, write `6` to `docs/.sdd-version` and stage by
   name every uncommitted path of the migration's own outputs (as `sdd:migrate`
   lists them): `git commit -m "chore(sdd): migrate to marker 6" -- <those paths>`.
   A project test or instruction file may pin the old marker: name each and ask
   before changing it; an agreed change is its own later commit. Give the
   branch and the report; the operator pushes it and opens the pull request.
