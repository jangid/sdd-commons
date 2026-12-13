---
name: backfill
description: Finishes a migration to marker 6 — launches the sdd:backfill workflow over the approved derived specification (the change `backfill`, one chunk per area), which names each criterion in the existing tests that pin it, writes tests for the rest and checks they bite; puts every dispute and unspecified behaviour to the operator and resumes; then runs `gate backfill`, and only when it passes writes the marker. It never pushes. Use when sdd:migrate hands over, or when sdd:status reports `migrating` or a phase of the change `backfill`. Do not use before the derived specification is approved and planned (use sdd:migrate), on a project already at marker 6, or to build an ordinary change (use sdd:build).
---

# Backfilling the derived specification

The workflow writes and checks the tests; this skill launches it, puts what it
cannot settle to the operator, and hands the verdict to the gate. Never edit
code or tests here, never settle a dispute or a gap on the operator's behalf,
and never push. The marker is written last, only after `gate backfill` passes:
until then `sdd:status` reads `migrating`. The gate fails a backfill whose
range changes any source file: the code is tested as it stands.

The gate also fails a backfill whose range edits `.sdd/config.toml` at all,
adding `focused_test_command` included, and the backfill's base cannot move
forward past the derived areas (they are its delta). So the commands are set
before the base, in `sdd:migrate`'s first step; a config edit made later can be
placed before the base only by rewriting the branch, which is the operator's
call.

## Before launching

These refusals come first and change nothing tracked; refuse unless each holds:

1. **Migrating.** `docs/.sdd-version` holds a number below 6, or nothing, and
   `docs/sdd/changes/backfill/plan.md` is committed; else point to `sdd:migrate`
   (a committed `6`: it is already migrated).
2. **The phase allows it.** Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status backfill` (exit 2:
   relay it and stop). `draft` or `approval-stale`: an answer is being recorded;
   finish it as in "Resuming". `plan-stale`: approved again, `plan.md` not yet
   amended; do the `amend plan` commit of "Resuming". `building`: launch. `built`:
   go to "Report, gate". `fail`: see "After a failed gate". `pass`: the marker step.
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

One area per chunk of `docs/sdd/changes/backfill/plan.md`, in plan order:
`name` its title, `chunk` its id, `criteria` its `AC:` ids with their text from
`docs/sdd/spec/<area>.md`, `paths` its `Paths:` split on commas, `done` its
tick, `expectedFailures` the ids of the area listed under the note's
`## Expected failures` (`[]` if none). Launch by name:

```
Workflow {name: "sdd:backfill", args: {
  base:               "<the backfill note's base:>",
  head:               "<git rev-parse HEAD>",
  testCommand:        "<test_command from .sdd/config.toml>",
  focusedTestCommand: "<focused_test_command, or the empty string>",
  pluginRoot:         "${CLAUDE_PLUGIN_ROOT}",
  areas:              [{name, chunk, criteria, paths, done, expectedFailures}]
}}
```

Pass `maxAttempts` only if asked. If refused, Read `${CLAUDE_PLUGIN_ROOT}/workflows/backfill.js`
and pass its text as `script`, with the same `args`. Once the workflow has ended,
returned or thrown, run `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py"
clear-worktrees`: it removes the clean worktrees finished agents left under
`.claude/worktrees/` (their branches stay). Never while a workflow is running,
and remove none it reports `kept`. If the run threw, relay the error and stop.

## What the operator settles

When a run returns `blocked`, relay kind, where, detail and whether it rewound.
`agent-died`: launch again. `integrity`: inspect the paths with the operator; a
wrong `Paths:` line is corrected in `plan.md` and committed as
`chore(backfill): amend plan`.
`suite`: the test command fails for a reason no area caused (before any merge,
or in a test the merged area did not change): show the failing tests; the
operator fixes the suite or its environment (a local file the tests read, a
sandbox that blocks a port), never by a commit on this branch that changes
source, a test or `.sdd/config.toml`; then launch again.

When a run returns `done` or `disputed`, before any gate, read every open entry
of `docs/sdd/changes/backfill/sabotage.json` (the result lists only this run's
areas) and put each, with each dispute, to the operator one at a time:

- **Disputes** (status `disputed`): a new test fails on the existing code, or a
  test was marked as an expected failure without a ruling; the area was rewound
  and left open. Is the code wrong, or the criterion? A criterion ruled wrong is
  amended or removed. A code bug goes under the note's `## Expected failures` as
  `- <id>: <test> — <failure>`: its criterion stays, and the relaunched test
  writer keeps the test, marked as an expected failure in the project's own test
  framework. A later change fixes the code, with a `## Defects` entry naming
  that criterion. The rewind keeps the area's branch `sdd/backfill/<area>/tests`:
  the relaunched test writer starts from it and redoes only what the rulings
  changed. Never delete it; to have an area written afresh, the operator does.
- **`unspecified` entries**: the question, answered with a new criterion or a
  line under the area's `## Left open on purpose`. A new criterion takes the
  area's `next:` number, and `next:` then increases by one.
- **`survived` entries**: the operator marks one `equivalent` with a reason, or
  commits a catching test as `test(backfill):` and marks it `test-added`; commit
  the ledger as `chore(backfill): settle sabotage entries`.

## Resuming

Set the note's `status: draft`, make the edits the answers call for (area files
and `## Expected failures` only), show them, and on the operator's clear yes set
`status: approved` and `approved_by: operator` first (the hash covers the
label), then the new `contract_sha256:` from
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" contract-hash backfill`;
commit as `docs(backfill): approve`. Then write that hash into `plan.md`,
untick the chunk of every area an answer touched (its tests and ledger entries
are redone at its close), add a chunk for a new area, delete the chunk line,
area file and index line of an area whose criteria were all ruled wrong, and
commit as `chore(backfill): amend plan`. Launch again; repeat until `done`.

## After a failed gate

Every area ticked and `fail`: read the report's `## Gate`. Open sabotage entries
are settled as above (reopening an area where an answer changed it); once they
are settled, run the gate again ("Report, gate" below). A coverage, test or
integrity failure (for example a changed source file or a config edit) is not
repaired automatically: show it to the operator, who decides what to amend, and
stop; never re-run the gate unchanged.

## Report, gate, then `docs/.sdd-version`

1. **Write `docs/sdd/changes/backfill/report.md`** as `sdd:build` does
   (frontmatter `change: backfill`, `base:`, `head:`, `status: fail`; `## Summary`,
   `## Counts`, `## Sabotage`, `## Unspecified behaviour`, `## Known limits`,
   `## Gate` placeholder), plus `## Expected failures`: each test so marked, its
   criterion, and that a later change takes it as a `## Defects` entry.
2. **Run the gate**:
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" gate backfill`. Its probe
   covers every test file naming a derived criterion (it lists them first) and
   is batched. How many runs of the whole test command that takes depends on the
   runner: one when it reports every unparseable file with its offending line,
   one per file, plus one, when it reports none or stops at the first. Tell the
   operator how many files, and run it in the background when even a few runs
   may pass ten minutes.
3. **Commit** the report as `chore(backfill): gate`, and relay the gate's output.
4. **Only when the gate passes**, write `6` to `docs/.sdd-version` and stage by
   name every uncommitted path of the migration's own outputs (as `sdd:migrate`
   lists them): `git commit -m "chore(sdd): migrate to marker 6" -- <those paths>`.
   A project test or instruction file may pin the old marker: name each and ask
   before changing it; an agreed change is its own later commit. Give the
   branch and the report; the operator pushes it and opens the pull request.
