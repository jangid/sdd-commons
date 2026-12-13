---
name: migrate
description: Starts a project's move to marker 6, the one system specification — writes the config, lays out what 1.x or 0.x left (passed features become areas keeping their criterion ids, unbuilt ones draft changes, and the 1.x feature documents are then deleted), derives criteria for the code nothing covers and takes the operator's approval of them as the change `backfill` with one chunk per area, then hands over to sdd:backfill, which tests them and writes the marker. Use when docs/.sdd-version holds a number below 6, when a project with code has never used sdd, or when another sdd skill points here. Do not use on a project already at marker 6, on one with no code that has never used sdd (sdd:spec sets it up), to resume a migration whose backfill plan is committed (use sdd:backfill), or to write or approve an ordinary change (use sdd:spec).
---

# Migrating to marker 6

This never pushes, never rewrites an old document, deletes only the 1.x feature
documents step 2 converts (git history keeps them), and never edits code or
tests. It works on its own branch and commits each step; the marker is written
last: by `sdd:backfill` once `gate backfill` passes, or by step 3 when nothing
is left to backfill and the suite and coverage are clean. It resumes from disk:
a step whose commit is in `git log` is done, and once
`docs/sdd/changes/backfill/plan.md` is committed the migration continues with
`sdd:backfill`. Below, the migration's own outputs are exactly:
`.sdd/config.toml` and step 1's `.gitignore` edits (both its rules);
`docs/sdd/spec/`; `docs/sdd/changes/<change>/` for each draft change and for
`backfill`; `docs/sdd/runs/<run>/plan.md`; the deletion of each converted
`docs/sdd/<feature>/`, `docs/sdd/features.md` and `docs/sdd/baseline.md`; and
`docs/.sdd-version`.

## Before changing anything

These refusals come first and change nothing; refuse unless each holds:

1. **A git repository.** If `git rev-parse --is-inside-work-tree` fails, stop:
   not a git repository.
2. **Not migrated yet.** If `docs/.sdd-version` holds a committed `6`, stop:
   already migrated.
3. **Something to migrate.** A marker below 6; or none, with 0.x documents
   (`docs/requirements/`, `docs/ws/`, `docs/handoff/`, `docs/plan.md`) or
   tracked source code. With neither (no 0.x documents and no code): stop and
   point to `sdd:spec`, which sets a new project up.
4. **No 1.x feature has a 2.0 name.** A 1.x feature is a `docs/sdd/<feature>/`
   whose `spec.md` has `feature:` frontmatter (2.0's area files have `area:`).
   One named `spec`, `changes` or `runs` (a 2.0 path): stop until the operator
   renames it under 1.x, in its own commit.
5. **Not the default branch** (the remote's `HEAD`, else `main`): offer
   `git switch -c sdd-migrate`; on no, stop.
6. **No uncommitted work of the operator's**: `git status --porcelain
   --untracked-files=all -- . ':(exclude).claude/worktrees'` lists only the
   migration's own outputs (an interrupted run's), nothing else; else stop.

### 1. Set up the configuration

If `.sdd/config.toml` exists, keep it. Otherwise detect what the repository
declares (a Makefile `test` target, `package.json`, `pyproject.toml`,
`Cargo.toml`, `go.mod` or the like, the source and test dirs), preferring its
own entry point (`make test` over a bare `pytest`). Once the operator confirms,
write `test_command`, `source_globs`, `test_globs` and `mutation_command` (`""`
for none); the globs are TOML lists of strings, such as `["src/**"]`, never one
string. Offer `focused_test_command` (it must contain `{files}`): the backfill
runs the tests after every edit it plants, so a slow suite needs it most here.
Run `git check-ignore -q .sdd/config.toml` even when the file already existed
(exit 1: not ignored). If ignored, offer to add `!.sdd/config.toml` to
`.gitignore`, turning a rule `.sdd/` into `.sdd/*`. Commit what changed: `git
commit -m "chore(sdd): set up the migration" -- <those paths>`: before the
backfill's base, since the gate fails a change whose range edits the config at
all, even to add `focused_test_command`: settle every command now. Once the
backfill's base exists, a config edit can be placed before it only by rewriting
the branch.

### 2. Lay out what 1.x and 0.x left

The 0.x documents stay where they are, as history: `docs/requirements/`,
`docs/spec/`, `docs/research/`, `docs/ws/`, `docs/handoff/`, `docs/plan.md`,
`docs/plan-history/` and `docs/verification.md`. The 1.x ones go (below): a
passed feature's `spec.md` would be a second, drifting copy of the
specification. An area file has frontmatter `area:` and `next:` (above every id
in it), `## Purpose`, `## Criteria` (items `**AC-<area>-<n>** ...`), optionally
`## Left open on purpose`, and a line in the index, `docs/sdd/spec/README.md`.
Always write and commit the index in this step, even with no area to list: the
tool recognises a migration only from tracked files, so until then every
`sddcheck.py` call below is refused with `run sdd:migrate`.

- **From marker 5.** Each `pass` feature becomes the
  area `<feature>`, its criteria moved verbatim with their ids
  (`AC-<feature>-<n>`), so no test is edited. Apply each later feature's
  `## Behaviour that changes` entries to the earlier areas' text, the operator
  confirming each. Each `spec-draft` or `spec-approved` feature becomes a draft
  change: `change.md` with `status: draft`, its intent and non-goals, and its
  criteria under `## Notes` for `sdd:spec` to place. Write no `base:` in it: any
  migration commit as its base would put the derived areas in its delta, so
  `sdd:spec` writes one on the change's own branch. A `features.md` listing an
  unbuilt feature becomes a draft run plan.
- **An unfinished 1.x feature** (a `plan.md` and no `pass`: `building`, `built`,
  `fail` or `blocked`) is split, never refused. A criterion is *built* when a
  ticked chunk (`- [x] **C<n>**`) lists it under `AC:` or a tracked test names
  it (`git grep -l -w <id>`); the rest are unbuilt. Show the operator the split:
  the 1.x build is given up (its `sdd/<feature>/...` branches are stale) and, no
  gate having passed, the backfill tests the built part. On a no, stop, changing
  nothing. On a yes it becomes a draft change as above; after the unbuilt
  criteria its `## Notes` has a line `Built under 1.x:`, then the built ones
  with their ids, their text as `spec.md` has it now, and the ticked chunks'
  `Paths:`. If the operator moves a built criterion to unbuilt, a file under
  `test_globs` still naming it is a dangling token the backfill cannot remove:
  have the mention taken out in a commit of its own before step 3's `base:`.
- **From 0.x** (markers 1 to 4, or 0.x documents with no marker): each cycle in
  flight (a `kickoff.md` under `docs/ws/<id>/`, or `docs/handoff/`, whose
  verification is missing or not `status: pass`) becomes a draft change, with
  the kickoff's intent and its plan's unticked tasks under `## Notes`.
- A name is lower-cased, each run outside `[a-z0-9]` made one hyphen, outer
  hyphens dropped, and must match `[a-z0-9]+(-[a-z0-9]+)*`; on a clash, ask.

Then check the conversion: every criterion id in each converted feature's
`spec.md` is in its area file (passed) or under its draft note's `## Notes`
(unbuilt), or the operator confirms it retired (a later feature's `## Behaviour
that changes` entry dropped it); a `features.md` naming an unbuilt feature has
its run plan. An id unaccounted for: stop before the layout commit, fix the conversion or ask, and delete and
commit nothing until every id is accounted for. Then, by each converted
feature's original (not normalised) name, run `git rm -r -q --
docs/sdd/<feature>`, then `git rm -q -- docs/sdd/features.md` and `git rm -q -- docs/sdd/baseline.md` (the baseline the backfill replaces) where they exist; git history keeps them. Never delete `docs/sdd/spec/`,
`docs/sdd/changes/` or `docs/sdd/runs/`. Commit it all, naming the deleted paths
too (left staged, they block `sdd:backfill`'s clean tree): `git commit -m
"chore(sdd): lay out the specification" -- <those paths>`. Re-run after an
interruption, read a feature whose documents are staged for deletion from `HEAD`
(`git show HEAD:docs/sdd/<feature>/spec.md`).

### 3. Derive the rest; the operator approves it

Each `Built under 1.x:` list first becomes the area `<feature>`: its criteria
verbatim with their ids, `next:` above every id the feature had (`sdd:spec`
renumbers the unbuilt), in the derived specification below with a chunk in the
plan (`Paths:` from the list); take the list out of the note (one left with no
criteria is the operator's to delete). Then, for behaviour no area covers (all
of it, in a project never on 1.x): read the code, the tests and the 0.x
documents (the 1.x ones are laid out); propose areas; draft criteria per area,
each observable from outside the code with a concrete input and its expected
result, and what is deliberately unpinned under `## Left open on purpose`. Where
code and documents disagree, ask. Write the areas and their index lines, then
`docs/sdd/changes/backfill/change.md`: `change: backfill`, `status: draft`,
`base:` the output of `git rev-parse HEAD` (step 2's commit, before any derived
area), `## Intent`, `## Non-goals`, `## Assumptions`, and `None.` under `##
Defects`, `## Other tests that change` and `## Expected failures`. Show the
operator the whole derived specification: the one place they read all of it, and
the human gate of the migration. Revise until a clear yes; then set `status:
approved` and `approved_by: operator` first (the hash covers the label), then
`contract_sha256:` to what `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py"
contract-hash backfill` prints, and `git commit -m "docs(backfill): approve" --
<the areas, the index, the note>`.

Then write `docs/sdd/changes/backfill/plan.md`: frontmatter `change: backfill`,
the same `contract_sha256:` and `base:`; one chunk per area, `- [ ] **C<n>** —
<area>`, with indented `AC:` (the area's derived ids), `Interface: existing
code`, `Paths:` (the source files carrying its behaviour) and `Depends on:
none`. Commit it alone as `chore(backfill): plan`; continue with `sdd:backfill`.

If the operator agrees that nothing is uncovered (every behaviour sits in areas
whose 1.x features passed their gate, and none was unfinished), there is no backfill, so check instead:
run the test command, then `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py"
coverage` (uncovered and dangling tokens). Only if both are clean, write `6` to
`docs/.sdd-version` and `git commit -m "chore(sdd): migrate to marker 6" --
<those paths>` (the migration's own outputs, uncommitted). A criterion no test
names means there is something to backfill after all: write the backfill note
and plan as above with `base:` the parent of step 2's commit, so the laid-out
areas are its delta. That parent is step 1's commit, or, when step 1 committed
nothing (the config kept as it was), the commit the migration started from. Then
continue with `sdd:backfill`. A dangling token or a failing suite: show it to
the operator; write no marker.
