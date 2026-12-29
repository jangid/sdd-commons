---
name: run
description: Drives the changes of an approved run plan (docs/sdd/runs/<run>/plan.md) one after another, unattended — for each, drafts the change as sdd:spec would, has it cold-checked, approves it itself only within what the plan named, then builds and gates it as sdd:build does — stacking each change's branch on the one before and pausing the whole run when a question needs the operator; it never pushes and never opens a pull request. Use when an input holds several changes and the operator wants them built after one approval, or to resume a paused or interrupted run. Do not use for a single change (use sdd:spec, then sdd:build), to draft or approve a run plan by hand (use sdd:spec), or to see where runs stand without acting (use sdd:status).
---

# Driving a run

A run is several changes planned from one input, driven in order in this main
session: the operator approves the run plan once, then the run specs, approves,
builds and gates each change, stopping where the ask rule needs a person. All
state is files and git, so `sdd:run <run>` resumes from disk. The run never
pushes and never opens a pull request; neither it nor a build agent edits
`.sdd/config.toml` during a change; no criterion text goes anywhere but
`docs/sdd/spec/<area>.md`.

## The ask rule

The run may answer a question itself only when the input document, the
specification, or how the existing code already behaves determines the
answer. It must pause and ask when any of these holds:

- two reasonable readings would lead to different tests;
- the answer would modify or remove a criterion the plan did not name;
- it touches security, loss of data or money;
- nothing written settles it.

**Pausing** means: commit any work in progress by name (area files, index, the
note at `status: draft`) as `docs(<change>): draft`, so the tree is clean; stop
before the step; say in one message what is needed and why, and what resumes
it; notify the operator too if the session has a notification tool. Every
pause, a question or not (an `unfinished` refusal, an exit 2, attempts used up,
a failing gate), names `sdd:run <run>` as what resumes it, and first what the
operator must do where the skill knows it: run the `git reset --hard` an
`unfinished` refusal shows, fix what an exit 2's message names, or settle what
the report's `## Blocked` or `## Gate` section names.
The run records the operator's answer itself, as `sdd:spec` would, and resumes
the paused step on `sdd:run <run>`, only when the answer settles a reading or a
gap within what the plan named. An answer that touches what the ask rule
reserves (it modifies or removes a criterion the plan did not name, or touches
security, loss of data or money), or that leaves a change 3.4 cannot approve,
the run does not record: the operator does, through `sdd:spec`, so the message
names `sdd:spec <change>` (record the answer and approve, `approved_by:
operator`), then `sdd:run <run>`; on resume the newer approval commit sends a
`blocked` change to the build. A pause stops
the whole run at that change, whatever the later ones depend on: criterion
numbers are handed out along the stacked line, so a change built past a paused
one could mint the same id for a different criterion.

## 1. The plan

The run needs an approved `docs/sdd/runs/<run>/plan.md`: frontmatter
`run: <run>`, `status: approved`, `base:`, and its `| Change | Scope | Source |
Depends on | Defects | Other tests |` table in build order. Given an input document, not a run
name, write and approve the plan as `sdd:spec` says under "When the input holds
more than one change" (the branch `<run>`, any set-up, `docs(<run>): plan run`),
not specing the first change by hand. Only the operator's clear yes approves a
plan: the run's first human gate.

A plan still at `status: draft` (`status` reports its run as `awaiting
approval`) is not executed: show it to the operator and ask for that yes.

## 2. Where the run stands

Refuse unless the project is its repository's root, `docs/.sdd-version` is
`6`, and the working tree is clean (as `sdd:build` checks it). Switch to the
branch of the last change in the table that has one (`git rev-parse --verify
--quiet refs/heads/<change>`), else the run's branch `<run>`. Run
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status`: in its
`run\t<run>\t<position>` line, `done` goes to step 4, `awaiting approval` goes
to step 1, an error is relayed and stops the run, and a change is the one to
drive (its own line gives its phase).
Pick up step 3 at that phase: no note, 3.1; `draft`, 3.2 with the operator's
answer (3.4 once the branch holds `docs(<change>): cold check`); `approved`,
`plan-stale`, `building` or `built`, 3.5; `approval-stale`, 3.4; `fail`, 3.6;
`blocked`, 3.6, but 3.5 when an approval commit is newer than the report's.

## 3. Each change, in plan order

Each change starts only after the one before it has reached `pass`.
1. **Branch.** Switch to the branch named after the change, creating it from
   the tip of the last change that passed if it does not exist. The first
   change's branch starts at the plan's commit on the branch `<run>`; `sdd:spec`
   may already have created it there, in which case switch to it. Changes are
   stacked in one line. A draft written ahead elsewhere while the change
   before it built is put on that change's tip as commits of its own (a
   cherry-pick), never merged with it: the gate refuses for good a merge whose
   parent does not descend from the change's `base:`.
2. **Draft** the change as `sdd:spec` would, within the plan's heading for it,
   `base:` the commit the branch left from. Follow `sdd:spec`'s sections "The
   change note" and "Editing the specification". Answer each question under the
   ask rule and record every answer, with what settles it, under `## Assumptions`.
3. **Cold check.** Run `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" delta
   <change>`, then dispatch the `sdd:reviewer` agent (`Agent`) for the cold
   check of a change, giving it the change name, the delta's output and the
   paths of the note and the run plan. It is one pass: fix each finding once;
   the fixes are not re-reviewed. Commit by name as `docs(<change>): cold
   check`, the body giving each finding by criterion id (never its text) and its fix.
4. **Approve** as `approved_by: run` only if all of these hold: the delta
   modifies or removes only criteria the plan named for this change and adds
   only in areas the plan named; it adds no `## Left open on purpose` line the
   plan did not name; every `## Defects` entry names a criterion the plan named
   as a defect for this change (in its row's `Defects` cell), since a defect
   licenses changing the tests that name it; no question under the ask rule is
   open; the cold check's findings were resolved without changing what the
   plan intended; `## Other tests that change` lists only paths the plan named
   in this change's `Other tests` cell, else `None.` (the gate fails a run's
   approval of any other, reading the plan as it stood at the change's
   `base:`; never edit an approved run plan yourself: the gate fails a change
   under which it changed). Otherwise pause. When they
   hold, approve as
   `sdd:spec`'s "Approval" says, `base:` already written and unmoved (the hash
   covers it): set `status: approved` and `approved_by: run` first (the hash
   covers the label), then write what
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" contract-hash <change>`
   prints as `contract_sha256: <hex>`, and commit the area files, index and
   note by name as `docs(<change>): approve`.
5. **Build and gate** exactly as `sdd:build` does: invoke it for the change
   (it launches the `sdd:build` workflow by name with the args `build-input`
   prints; only if the named launch is refused, it Reads
   `${CLAUDE_PLUGIN_ROOT}/workflows/build.js` and passes its text as `script`;
   it writes the report, runs the gate and commits). Where it would ask
   whether to re-plan (an amendment neither additive nor scoped), pause: a full
   re-plan discards every chunk built, which is the operator's to accept; an `unfinished` refusal, or exit 2 from any check, is a pause that
   relays its message. `pass`: go straight on to the next change in this same
   invocation, without waiting for the operator; if a further
   workflow launch is refused, stop and tell the operator to run `sdd:run <run>`.
6. **On `blocked`**, by the report's `## Blocked` kind (with several parked
   chunks, go on only if these rules settle every one, in one amendment; else
   pause): a `spec` question, and
   on **`fail`** each `unspecified` entry, goes to the ask rule; an answer the
   run may give is an amendment as `sdd:spec`'s "Amending an approved change"
   says (the note back to draft first; for an entry, a new criterion or a
   `## Left open on purpose` line), approved again under 3.4, then built (3.5,
   which re-classifies entries); else pause. `attempts` and `agent-died` are
   retried once, then pause (an earlier `chore(<change>): gate` commit blocked
   with either kind spends the retry). `integrity`, `plan`, `go-ahead` (the plan needs something only the operator
   can allow: never resume it yourself), anything else, and
   any other `fail` (failing tests, a surviving sabotage edit, coverage): pause;
   marking an edit `equivalent` is the operator's alone.

## 4. The end

When the run is `done` or pauses, list each change in the table with its
branch, phase and number of `## Assumptions` items. For a finished run, give
the commands that push the branches and open the pull requests in order, each
on the branch before it, shown and never run by the run (gate two is theirs):
```
git push -u origin <change>
gh pr create --base <previous change's branch, or the default branch> --head <change>
```
