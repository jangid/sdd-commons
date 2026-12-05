---
name: run
description: Drives the changes of an approved run plan (docs/sdd/runs/<run>/plan.md) one after another, unattended — for each, drafts the change as sdd:spec would, has it cold-checked, approves it itself only within what the plan named, then builds and gates it as sdd:build does — stacking each change's branch on the one before and pausing the whole run when a question needs the operator; it never pushes and never opens a pull request. Use when an input holds several changes and the operator wants them built after one approval, or to resume a paused or interrupted run. Do not use for a single change (use sdd:spec, then sdd:build), to draft or approve a run plan by hand (use sdd:spec), or to see where runs stand without acting (use sdd:status).
---

# Driving a run

A run is several changes planned from one input, driven in order in this main
session. The operator approves the run plan once; then the run specs, approves,
builds and gates each change itself, stopping only where the ask rule needs a
person. All run state is the files and git, so every step resumes from disk:
`sdd:run <run>` in a new session carries on where the last stopped. The run
never pushes and never opens a pull request; neither it nor a build agent edits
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

**Pausing** means: stop before the step, say in one message what is needed and
why, and name the one command that resumes, `sdd:run <run>`. Notify the
operator too if the session has a notification tool. A pause stops the whole
run at that change, whatever the later changes depend on: changes are stacked
in one line and criterion numbers are handed out along it, so a change built
past a paused one could mint the same id for a different criterion. When the
operator answers, record the answer in the specification or the note as
`sdd:spec` would and resume at the paused change.

## 1. The plan

The run needs an approved `docs/sdd/runs/<run>/plan.md`: frontmatter
`run: <run>`, `status: approved`, `base:`, and its `| Change | Scope | Source |
Depends on |` table in build order. Given an input document, not a run name,
write and approve the plan as `sdd:spec` says under "When the input holds more
than one change" (the run's branch, any set-up, then `docs(<run>): plan run`),
then go on here rather than specing the first change by hand. A `draft` plan is shown and approved
only on the operator's clear yes: the first human gate for the whole run.

## 2. Where the run stands

Refuse unless the project is its repository's root, `docs/.sdd-version` is
`6`, and the working tree is clean (as `sdd:build` checks it). Switch to the
branch of the last change in the table that has one (`git rev-parse --verify
--quiet refs/heads/<change>`), else the run's branch; every earlier change is
in its history. Then run `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py"
status`: in its `run\t<run>\t<position>` line, `done` goes to step 4, an error
is relayed and stops the run, and a change is the one to drive (its own line
gives its phase; with no note it has not started). Pick up step 3 at that
phase: no note, 3.1; `draft`, 3.2 (or 3.4, when the
branch already holds its `docs(<change>): cold check` commit); `approved`,
`plan-stale`, `building` or `built`, 3.5; `blocked` or `fail`, 3.6;
`approval-stale`, 3.4 (an amendment awaiting approval again).

## 3. Each change, in plan order

Each change starts only after the one before it has reached `pass`.
1. **Branch.** Create and switch to a branch named after the change, from the
   tip of the last change that passed (the run's branch, at the plan's commit,
   for the first). Changes are stacked in one line.
2. **Draft** the change as `sdd:spec` would ("The change note" and "Editing the
   specification"), within what the plan's heading for it says, with `base:`
   the commit the branch left from. Answer each question under the ask rule
   and record every answer, with what settles it, under `## Assumptions`.
3. **Cold check.** Run `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" delta
   <change>`, then dispatch the `sdd:reviewer` agent (`Agent`) for the cold
   check of a change, giving it the change name, the delta's output, the note's
   path `docs/sdd/changes/<change>/change.md` and the run plan's path. It is
   one pass: fix each finding once; the fixes are not re-reviewed. Commit the
   draft by name as `docs(<change>): cold check`, the findings and their fixes
   in the body, so a resumed run does not check it again.
4. **Approve** as `approved_by: run` only if all of these hold: the delta
   modifies or removes only criteria the plan named for this change and adds
   only in areas the plan named; it adds no `## Left open on purpose` line the
   plan did not name; no question under the ask rule is open; the cold check's
   findings were resolved without changing what the plan intended; `## Other
   tests that change` is `None.`. Otherwise pause. When they hold, approve as
   `sdd:spec`'s "Approval" says, with `base:` already written and unmoved (the
   hash covers it): set `status: approved` and `approved_by: run`, write what
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" contract-hash <change>`
   prints as `contract_sha256: <hex>`, and commit the area files, the index
   and the note by name as `docs(<change>): approve`.
5. **Build and gate** exactly as `sdd:build` does: invoke it for the change
   (it launches the `sdd:build` workflow by name, with `ledger` on every
   launch, falling back to the text of `${CLAUDE_PLUGIN_ROOT}/workflows/build.js`
   as `script`; writes the report; runs the gate; commits). `pass`: the next
   change. After each `pass` go straight on to the next change in this same
   invocation; if a further workflow launch is refused, stop and tell the
   operator to invoke `sdd:run <run>` again, which continues from disk.
6. **On `blocked`**, by the report's `## Blocked` kind: a `spec` question goes
   to the ask rule; if the run may answer it, amend as `sdd:spec`'s "Amending
   an approved change" says, approve again under 3.4 and build (3.5), else
   pause (an approval commit newer than the report's means it was amended:
   3.5). `attempts` and `agent-died` are retried once (a second blocked
   `chore(<change>): gate` commit means the retry is spent), then pause.
   `integrity`, `plan` or anything else: pause. **On `fail`** with
   `unspecified` entries: each goes to the ask rule; an answer the run may
   give is an amendment (a new criterion or a `## Left open on purpose` line)
   approved again under 3.4, then 3.5 re-classifies it. Any other `fail`
   (failing tests, a surviving sabotage edit, coverage): pause; marking an
   edit `equivalent` is the operator's alone.

## 4. The end

When `status` reports the run `done`, or the run pauses, list each change in
the table with its branch, its phase and how many items its `## Assumptions`
holds. For a finished run, give the commands that push the branches and open
the pull requests in order, each on the branch before it, shown to the
operator and never run by the run (gate two is theirs, one pull request at a time):
```
git push -u origin <change>
gh pr create --base <previous change's branch, or the default branch> --head <change>
```
