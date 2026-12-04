---
name: migrate
description: Moves a project from the 0.x sdd layout (markers 1 to 4, or 0.x documents with no marker) to marker 5 — writes .sdd/config.toml, leaves the old documents as they are, drafts one spec per cycle still in flight, writes the marker and commits — then offers an optional baseline of how well the existing tests notice planted breakage. Use when docs/.sdd-version holds a number below 5, or another sdd skill points here. Do not use on a project already at marker 5, on one that has never used sdd (sdd:spec sets that up), or to finish or approve a drafted spec (use sdd:spec).
---

# Migrating to marker 5

Marker 5 freezes the old documents instead of converting them, so migrating is
the same from any older marker. It never deletes or rewrites an old document,
never touches code or tests, and never pushes.

## Before changing anything

These refusals come first and change nothing; refuse unless each holds:

1. **A git repository.** If `git rev-parse --is-inside-work-tree` fails, this is
   not a git repository: stop.
2. **Not migrated yet.** If `docs/.sdd-version` holds a committed `5`, stop: it
   is already migrated (the operator may still ask for step 5 alone). An
   uncommitted `5` is an earlier run that stopped before its commit: carry on.
3. **No uncommitted work of the operator's.** `git status --porcelain` may list
   only what an interrupted run of this skill wrote: `.sdd/config.toml`, drafts
   at `docs/sdd/<feature>/spec.md`, the marker, and `.gitignore` if its only
   change is step 1's `!.sdd/config.toml` rule. Anything else: stop; the
   migration is one reviewable commit, and their work must not be mixed in.

The old marker decides only where step 3 reads (none to `3`: flat; `4`: per
workstream). Each step first checks whether its output exists, so a re-run
after an interruption continues instead of duplicating.

### 1. Write `.sdd/config.toml`

If it exists, keep it and show it. Otherwise detect what the repository
declares (a Makefile `test` target, `package.json` scripts, `pyproject.toml`,
`pytest.ini`, `tox.ini`, `Cargo.toml`, `go.mod`, the source and test dirs),
preferring the project's own entry point (`make test` over a bare `pytest`: it
carries the environment setup the build's agents need too). Ask the operator to
confirm or correct the test command and test globs, then write, in this shape:
`test_command = "make test"`, `source_globs = ["src/**"]`,
`test_globs = ["tests/**"]`, `mutation_command = ""` (empty: none). Run
`git check-ignore -q .sdd/config.toml` (exit 1: not ignored). If ignored, stop:
the gate and write hook read it in every worktree, so it must be tracked; offer
to add `!.sdd/config.toml` to `.gitignore` (a rule `.sdd/` becomes `.sdd/*`).

### 2. Leave the old documents where they are

`docs/requirements/`, `docs/spec/`, `docs/research/`, `docs/ws/`,
`docs/handoff/`, `docs/plan.md`, `docs/plan-history/` and `docs/verification.md`
stay as they are: they are the project's history, and the new layout does not
read them (only `docs/sdd/` and `.sdd/config.toml`). Specs may cite them.

### 3. Draft a spec for each cycle in flight

Under marker `4` each `docs/ws/<id>/kickoff.md` is a cycle, its plan and
verification beside it; under the flat layout the one cycle is
`docs/handoff/kickoff.md`, with `docs/plan.md` and `docs/verification.md`. A
cycle is in flight when its verification is missing or not `status: pass`; a
pass counts only when the verification's `research_id:` equals the kickoff's
(if the kickoff has one). Each workstream in flight gets a draft; one whose
verification passed gets none.

The feature name is the workstream id lower-cased, each run outside `[a-z0-9]`
made one hyphen, outer hyphens dropped (`ISSUE_42` → `issue-42`); for `default`
or the flat layout, propose one from the kickoff's title for the operator.

If `docs/sdd/<feature>/spec.md` exists (an earlier run's or the operator's),
leave it. Otherwise write frontmatter `feature: <feature>`, `status: draft`, and:

- `## Intent` and `## Non-goals`, from the kickoff;
- `## Research notes`: what the findings the kickoff names settled
  (`docs/research/RS-*/findings.md`), and the path of every old document used;
- `## Acceptance criteria`: first the plan's unticked tasks, one list item each,
  `**AC-<feature>-<n>**` from 1 in the task's own words, then the kickoff's aims
  they do not cover. Open tasks in an earlier cycle's plan are still open work:
  include them and note which plan they came from. A cycle at research with no
  plan gets a draft from the kickoff alone, this section saying the criteria
  are still to be written;
- `## Behaviour that changes`: what the kickoff says, else that it is still to
  be decided — never `None.`, which claims no existing test changes.

The criteria are tasks, not yet testable behaviour: the operator finishes and
approves each draft with `sdd:spec`. Say which workstreams got drafts, and why.

### 4. Write `docs/.sdd-version` and commit

Last of the required steps, so an interrupted run still reads as unmigrated.
Write `5`; stage by name `.sdd/config.toml`, each draft, `.gitignore` if step 1
changed it, and `docs/.sdd-version`; then run
`git commit -m "chore(sdd): migrate to marker 5" -- <those paths>`.

### 5. Offer the baseline (optional)

Ask first: one agent per module plants small edits in the existing code, runs
the suite after each and reports which no test noticed (if `docs/sdd/baseline.md`
exists, offer only a redo). On yes, `modules` are the top-level source
directories or packages (for `src/**`, each one directly under `src/`), minus
anything matching `test_globs`; let the operator adjust them. Pass `head`:
worktree agents start from the remote default branch. Launch by name:

```
Workflow {name: "sdd:baseline", args: {
  modules:          ["<module>", "..."],
  testCommand:      "<test_command from .sdd/config.toml>",
  head:             "<git rev-parse HEAD>",
  samplesPerModule: 5
}}
```

If the named launch is refused, Read `${CLAUDE_PLUGIN_ROOT}/workflows/baseline.js`
and pass its text as the inline `script` with the same `args`.

Write `docs/sdd/baseline.md`: first, that the numbers are information about
where the existing tests are thin, not a threshold and not a gate (nothing
compares against them). Then the commit measured, one table row per module
(tried, survived, crashed, error) and each module's surviving behaviours.
Explain errors: `baseline-failed` means the tests fail in a clean worktree, so
nothing was measured (usually a virtualenv, build step or untracked file;
`sdd:build` hits the same wall until the command passes in a fresh checkout);
`agent-died` means run it again. Commit only that file as
`docs(sdd): record sabotage baseline`, and tell the operator the same.
