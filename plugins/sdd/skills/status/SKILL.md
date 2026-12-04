---
name: status
description: Says where every sdd feature in the repository stands — its phase and the single command that moves it on — from the files on disk, changing nothing. Use when the operator asks what is in flight, what to do next, or before resuming work in a new session. Do not use to write or approve a spec (use sdd:spec), to start or resume a build (use sdd:build), or in a project that has never used sdd.
---

# Where every feature stands

This skill only reads. It never dispatches an agent, writes a file, commits or
switches branches; the operator decides what to run next.

All state lives on disk and in git, so a new session can tell exactly where
things are. Run:

```
python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status
```

It prints one `<feature>\t<phase>` line per directory under `docs/sdd/` that
holds a `spec.md` (it needs Python 3.11 or later; an `import tomllib` error
means an older `python3`). Exit 2 with a missing-config message means the
project is not set up: if `docs/.sdd-version` holds a number below `5`, point
to `sdd:migrate`; if there is no marker, say no feature has been started and
`sdd:spec` begins one. No lines at all means set up but no feature yet.

For each feature, say its phase in plain words and the one next command:

| Phase | What it means | Next |
|---|---|---|
| `spec-draft` | The spec is being written, or was edited after approval | `sdd:spec` to finish it and get the operator's approval |
| `spec-approved` | Approved, never planned | `sdd:build` plans it, then builds every chunk |
| `plan-stale` | The spec changed after `plan.md` was written | `sdd:build` stops and asks whether to re-plan |
| `building` | Some chunks in `plan.md` are unticked | `sdd:build` resumes from the first unticked chunk |
| `built` | Every chunk ticked, no report yet | `sdd:build` runs the review, writes the report and runs the gate |
| `pass` | Built and gated | Read `report.md`; the operator pushes and opens the pull request |
| `fail` | The gate found a problem | Read the `## Gate` section of `report.md`; fix the cause, or re-run `sdd:build` |
| `blocked` | The build stopped on something it may not settle; this outranks every phase above, so chunks may be unticked or the spec mid-amendment | Read the report's `## Blocked` section and act on its next step (a `spec` question: amend and re-approve with `sdd:spec`); then `sdd:build` |

If `docs/sdd/features.md` exists, it is the map of a larger idea: also list
each feature in its table that has no `docs/sdd/<feature>/spec.md` as not
started, next `sdd:spec`, and name any feature it depends on that is not yet
`pass`.

For `building`, the chunk count is useful: count the ticked and unticked
`- [ ] **C<n>**` lines in `docs/sdd/<feature>/plan.md`. For `blocked` and
`fail`, quote the one line of the report that names the cause, so the
operator does not have to open it to know whether it needs them.

When the session is on a feature's branch, say so; `sdd:build` runs on the
branch of the feature it builds.
