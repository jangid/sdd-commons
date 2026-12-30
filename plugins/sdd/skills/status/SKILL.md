---
name: status
description: Says where every sdd change in the repository stands — its phase and the single command that moves it on — where each run has reached, and the system specification's totals, from the files on disk, changing nothing. Use when the operator asks what is in flight, what to do next, or before resuming work in a new session. Do not use to write or approve a change (use sdd:spec), to start or resume a build (use sdd:build), to drive a run (use sdd:run), or in a project that has never used sdd.
---

# Where every change stands

This skill only reads. It never dispatches an agent, writes a file, commits or
switches branches; the operator decides what to run next.

All state lives on disk and in git, so a new session can tell exactly where
things are. Run:

```
python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status
```

It needs Python 3.11 or later (an `import tomllib` error means an older
`python3`). It prints, in this order:

- only while a migration is under way (an older marker or none, and a tracked
  backfill note, `docs/sdd/spec/README.md` or area file), first one `migrating\t<done>\t<left>` line: the areas the
  backfill has closed and has still to close. The project reaches marker 6 when
  `gate backfill` passes; next `sdd:backfill`, which resumes it (`sdd:migrate`
  while `docs/sdd/changes/backfill/plan.md` is not yet committed);
- one `<change>\t<phase>` line per directory under `docs/sdd/changes/` holding
  a `change.md`, or `<change>\terror: <message>` for one it cannot read; after
  it, one `question\t<change>\t<entry id>\t<question>` line per `unspecified`
  entry its sabotage ledger holds so far, also while it is still `building`;
- one `run\t<run>\t<position>` line per run plan under `docs/sdd/runs/`: the
  first change in its table not yet at `pass`, or `done`, or `awaiting approval`
  for a plan still `status: draft` (next: the operator approves it); or
  `run\t<run>\terror: <message>` for a run plan it cannot read;
- one `spec\t<areas>\t<criteria>` line: the specification's totals; or
  `spec\terror: <message>` when an area file cannot be read.

Relay each error with what fixes it: a broken change note or area file is
corrected through `sdd:spec` (and approved again); a broken run plan through
`sdd:spec` or `sdd:run`; a broken `plan.md` is re-planned by `sdd:build` (a
damaged hash reads `plan-stale`; one that cannot be read at all, the operator
removes in a `chore(<change>): re-plan` commit before running `sdd:build`).

Exit 2 means the project cannot be read. `marker <n>: run sdd:migrate`: the
project uses an older layout; point to `sdd:migrate`. No marker: no change has
been started; `sdd:spec` sets the project up (or `sdd:migrate`, as the message
says, where the project already has sdd documents or code). Any other message
(a missing or invalid config, not the repository root): relay it.

For each change, say its phase in plain words and the one next command:

| Phase | What it means | Next |
|---|---|---|
| `draft` | The change is being written and is not approved | `sdd:spec` to finish it and get the operator's approval |
| `approval-stale` | A criterion, a left-open line, the note or its `approved_by` label changed after approval | `sdd:spec` to show the operator the edit and approve again |
| `approved` | Approved, never planned | `sdd:build` plans it, then builds every chunk |
| `plan-stale` | Approved again after `plan.md` was written | `sdd:build` extends the plan if the amendment only adds (criteria, left-open lines, licensed old tests), plans again only the chunks it touched when it is scoped, else asks whether to re-plan |
| `building` | Some chunks in `plan.md` are unticked | `sdd:build` resumes from the first unticked chunk |
| `built` | Every chunk ticked (or nothing to build), no report yet | `sdd:build` runs the review, writes the report and runs the gate |
| `pass` | Built and gated | Read `report.md`; the operator pushes and opens the pull request |
| `fail` | The gate found a problem | Read the report's `## Gate`; an `## Unspecified behaviour` entry is settled through `sdd:spec`, then `sdd:build` |
| `blocked` | The build stopped on something it may not settle; this outranks every phase above | Read the report's `## Blocked` and act on its next step (a `spec` question: amend and approve again with `sdd:spec`); then `sdd:build` |

The change `backfill` is the migration's, never built with `sdd:build`: whatever
its phase, its next command is `sdd:backfill`, or `sdd:migrate` while
`docs/sdd/changes/backfill/plan.md` is not yet committed.

For each run, name the change it has reached and that change's phase; a change
in the run's table with no `change.md` yet has not started (next `sdd:run
<run>`, or `sdd:spec` by hand). Name any change it depends on that is not yet
`pass`. A run that is `done` needs only its pull requests.

Give the totals as one line: so many areas, so many criteria.

Give each `question` line to the operator with its change: it is settled
through `sdd:spec` (a criterion or a `## Left open on purpose` line) once the
build has returned, and can be thought over before.

For `building`, the chunk count helps: count the ticked and unticked
`- [ ] **C<n>**` lines in `docs/sdd/changes/<change>/plan.md`. For `blocked`
and `fail`, quote the one line of the report that names the cause, so the
operator knows without opening it whether it needs them.

When the session is on a change's branch, say so; `sdd:build` runs on the
branch of the change it builds.
