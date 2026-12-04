---
name: migrate
description: Moves a project from the 0.x sdd layout (markers 1 to 4, or 0.x documents with no marker) to marker 5 — writes .sdd/config.toml, leaves the old documents as they are, drafts one spec per cycle still in flight, writes the marker and commits — then offers an optional baseline of how well the existing tests notice planted breakage. Use when docs/.sdd-version holds a number below 5, or another sdd skill points here. Do not use on a project already at marker 5, on one that has never used sdd (sdd:spec sets that up), or to finish or approve a drafted spec (use sdd:spec).
---

# Migrating to marker 5

This never deletes or rewrites an old document, never pushes, and changes code
or tests only as step 4 allows. Below, the migration's own outputs are exactly:
`.sdd/config.toml`; step 1's `.gitignore` edits (the `!.sdd/config.toml` rule,
and a rule `.sdd/` turned into `.sdd/*`); each draft `docs/sdd/<feature>/spec.md`;
and `docs/.sdd-version`.

## Before changing anything

These refusals come first and change nothing; refuse unless each holds:

1. **A git repository.** If `git rev-parse --is-inside-work-tree` fails, stop:
   not a git repository.
2. **Not migrated yet.** If `docs/.sdd-version` holds a committed `5`, stop: it
   is already migrated (the operator may still ask for step 5 alone). An
   uncommitted `5` is an earlier run that stopped before its commit: carry on.
3. **The old layout is there.** With no marker and none of `docs/requirements/`,
   `docs/ws/`, `docs/handoff/` or `docs/plan.md`, it has no 0.x documents: stop
   and point to `sdd:spec`, which sets a new project up.
4. **No uncommitted work of the operator's.** `git status --porcelain
   --untracked-files=all` may list only the migration's own outputs (an
   interrupted run's). Anything else: stop; it must not mix into the one commit.

The old marker picks where step 3 reads (none to `3`: flat; `4`: per workstream).
Each step keeps output that already exists, so a re-run resumes.

### 1. Write `.sdd/config.toml`

If it exists, keep it. Otherwise detect what the repository declares (Makefile
`test` target, `package.json` scripts, `pyproject.toml`, `pytest.ini`,
`tox.ini`, `Cargo.toml`, `go.mod`, the source and test dirs), preferring its own
entry point (`make test` over a bare `pytest`: it carries the environment
setup). Ask the operator to confirm or correct the command and globs, then write
`test_command`, `source_globs`, `test_globs`, `mutation_command` and, for a slow
suite, `focused_test_command` (`""` for none; globs as TOML lists). Run `git check-ignore -q .sdd/config.toml` even
when the file already existed (exit 1: not ignored). If ignored, stop: the gate
and hook read it in every worktree; offer to add `!.sdd/config.toml` to
`.gitignore`, turning a rule `.sdd/` into `.sdd/*` so the exception applies.

### 2. Leave the old documents where they are

`docs/requirements/`, `docs/spec/`, `docs/research/`, `docs/ws/`, `docs/handoff/`,
`docs/plan.md`, `docs/plan-history/`, `docs/verification.md`: history, never read.

### 3. Draft a spec for each cycle in flight

Under marker `4` each `docs/ws/<id>/kickoff.md` is a cycle, its plan and
verification beside it; under the flat layout the one cycle is
`docs/handoff/kickoff.md`, with `docs/plan.md` and `docs/verification.md`. A
cycle is in flight when its verification is missing or not `status: pass`; a
pass counts only when the verification's `research_id:` equals the kickoff's
(if the kickoff has one). Each workstream in flight gets a draft; one whose
verification passed gets none. A flat `docs/plan.md` with unticked tasks and
no kickoff gets no draft: tell the operator it is open work left undrafted.

The feature name is the workstream id lower-cased, each run outside `[a-z0-9]`
made one hyphen, outer hyphens dropped (`ISSUE_42` → `issue-42`); for `default`
or the flat layout, propose one from the kickoff's title. A proposed or
corrected name gets the same treatment and must match `[a-z0-9]+(-[a-z0-9]+)*`.
If two workstreams come to the same name, ask for another for the second;
never skip it.

If `docs/sdd/<feature>/spec.md` exists (an earlier run's or the operator's),
leave it. Otherwise write frontmatter `feature: <feature>`, `status: draft`, and:

- `## Intent` and `## Non-goals`, from the kickoff;
- `## Research notes`: what the findings the kickoff names settled
  (`docs/research/RS-*/findings.md`), and the path of every old document used;
- `## Acceptance criteria`: first the plan's unticked tasks (an earlier cycle's
  plan too: open work is open; note which plan), one list item each,
  `**AC-<feature>-<n>**` from 1 in the task's own words, then the kickoff's aims
  they do not cover. With no plan yet (a cycle at research), the draft comes
  from the kickoff alone and this section says the criteria are still to come;
- `## Behaviour that changes`: what the kickoff says, else that it is still to
  be decided — never `None.`, which claims no existing test changes.

The operator finishes each draft with `sdd:spec`; say which got one, and why.

### 4. Write `docs/.sdd-version` and commit

Last, so an interrupted run reads as unmigrated. Write `5`, then stage by name
every uncommitted path of the migration's own outputs, whichever run wrote it:
`git commit -m "chore(sdd): migrate to marker 5" -- <those paths>`.
A project test or instruction file may pin the old marker and now be wrong:
name each and ask before changing it; an agreed change is its own later commit.

### 5. Offer the baseline (optional)

Ask first: one agent per module plants small edits in the existing code and
reports which no test noticed (if `docs/sdd/baseline.md` exists, offer a redo).
`modules` are the top-level source directories or packages (for `src/**`, each
under `src/`) minus `test_globs` matches, as the operator adjusts. Launch:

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
where the existing tests are thin, not a threshold and not a gate. Then the
commit measured, one table row per module (tried out of `samplesPerModule`,
survived, crashed, possibly equivalent, error), and each module's survivors,
the possibly equivalent ones apart. An error means nothing was measured:
`baseline-failed`, tests fail in a clean worktree (often a virtualenv;
`sdd:build` would fail too); `agent-died`, run it again; `nothing-measured`, no
edit ran the tests. Commit with
`git commit -m "docs(sdd): record sabotage baseline" -- docs/sdd/baseline.md`.
