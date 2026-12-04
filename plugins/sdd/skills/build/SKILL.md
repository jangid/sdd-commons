---
name: build
description: Builds an approved sdd feature unattended — launches the sdd:build workflow (plan, independent implementer and test writer per chunk, sabotage check, cold review), then writes report.md, runs the gate and, only on a pass and the operator's yes, opens the pull request. Use when a feature's spec is approved, or to resume or re-run a build that blocked or failed. Do not use while the spec is missing or draft (use sdd:spec), to see where features stand (use sdd:status), or to fix code or tests by hand.
---

# Building an approved feature

The workflow does the building; this skill makes sure it starts from the right
place, turns its result into `docs/sdd/<feature>/report.md`, and hands the
verdict to the gate. You never edit code or tests yourself here, and you never
override a gate finding — the point of the run is that the evidence comes from
agents and commands, not from this session's judgement. Commands run from the
repository root; the checker needs Python 3.11+ (an `import tomllib` error
means an older `python3`).

## Before launching

Take the feature from the operator's request, or from the branch name, and ask
if it is unclear. Then check, and refuse to start until each holds:

1. **`docs/.sdd-version` is `5`.** Missing: point to `sdd:spec`, which sets the
   project up. An older number: point to `sdd:migrate`.
2. **The spec is approved.** Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status <feature>`. On
   `no-spec` or `spec-draft`, say which and point to `sdd:spec`; stop. On
   `pass`, the feature is already built and gated: offer the pull request step
   below instead of rebuilding.
3. **The plan is current.** On `plan-stale`, the spec changed after `plan.md`
   was written (its `spec_sha256` no longer equals
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" spec-hash <feature>`).
   Do not build the old spec: ask whether to re-plan, and on yes delete
   `plan.md` and `sabotage.json` in one commit (`chore(<feature>): re-plan`)
   and continue. Chunks already on the branch stay; the new plan starts there.
4. **The branch is not the default branch** (the remote's `HEAD`, else `main`).
   The workflow commits to the current branch.
5. **The working tree is clean** — `git status --porcelain` prints nothing.
   When a chunk cannot be finished the workflow rewinds the feature branch with
   `git reset --hard`, which would destroy uncommitted work. Ask the operator
   to commit or set it aside; do not do it for them.
6. **The Workflow tool is available.** If not, say so and stop.

Resuming needs nothing special: run the same launch. Chunks ticked in
`plan.md` are passed as done and skipped; the review always runs at the end.

## Launching

Gather: `base` — the plan's `base:` when `plan.md` exists, else
`git merge-base HEAD <default branch>`; `head` — `git rev-parse HEAD`; the
test and mutation commands from `.sdd/config.toml`. Workflow agents in
worktrees start from the remote default branch, not from this branch, which
is why the tip is passed explicitly. Launch by name:

```
Workflow {name: "sdd:build", args: {
  feature:         "<feature>",
  base:            "<base sha>",
  head:            "<git rev-parse HEAD>",
  testCommand:     "<test_command from .sdd/config.toml>",
  mutationCommand: "<mutation_command, or the empty string>",
  pluginRoot:      "${CLAUDE_PLUGIN_ROOT}",
  chunks:          null,
  maxAttempts:     3,
  maxReviewRounds: 3
}}
```

`chunks` is `null` when there is no `plan.md` (the workflow plans first).
Otherwise read every chunk from `plan.md` into
`{id, title, acs, interface, paths, dependsOn, done}`: `acs` and `paths` and
`dependsOn` as lists (`none` is the empty list), `done` true when its box is
ticked. `maxAttempts` (repair rounds per chunk, sabotage survivor or confirmed
finding) and `maxReviewRounds` are the points where the run stops and hands
the item to the operator; keep the workflow's default of 3 unless the operator
asks otherwise.

If the named launch is refused, Read `${CLAUDE_PLUGIN_ROOT}/workflows/build.js`
and pass its text as the inline `script` with the same `args`. A permission
prompt to review the workflow is the operator's.

## After it returns

If the run threw instead of returning a result, relay the error and stop.

1. **Write `report.md`** afresh from the result, replacing any earlier one, in
   the layout of `references/result-layout.md`. Its `status:` is `blocked`
   when the workflow returned `blocked` — whatever the gate later says,
   including a review that hit its round limit after landing fixes — else
   `fail` until the gate says otherwise. A report never says `pass` before the
   gate has said so.
2. **Run the gate**:
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" gate <feature> --base <base>`.
   It runs the full test command and checks coverage, test integrity and the
   sabotage ledger, then rewrites `report.md`'s `status:`, `base:`, `head:` and
   `## Gate` section itself. It sets `pass` only when every check passes, and
   never lifts a `blocked`. It fails on any uncommitted path except this
   feature's `report.md`, so the report need not be committed first.
3. **Commit** `docs/sdd/<feature>/report.md`, staged by name, as
   `chore(<feature>): gate`. The tree is clean again.

So the report says `pass` only when the workflow returned `built` and the gate
exited 0. Relay the gate's output and the report's summary; on `blocked`, the
kind, where, detail, whether the branch was rewound, and the next action the
layout gives for that kind (`spec`: show the question — the operator amends
the spec through `sdd:spec` and re-approves it).

**A surviving sabotage edit the operator judges equivalent** is theirs to
accept: they set its entry in `sabotage.json` to `equivalent` with a reason,
commit it saying why, and then the gate is re-run and its change committed as
above. Never change the ledger, a test or the code on the operator's behalf.

## The pull request (gate two)

Offer this only when the report says `pass`. Never push or open a pull request
without asking: the operator decides, after reading the report. On a yes, push
the branch (`git push -u origin <branch>`) and run `gh pr create` against the
default branch, with the report's summary and counts as the body. Never merge.

Close by stating the convention for later defects: a regression test for a bug
found in this feature after merge carries `escaped: <feature>` in its name,
docstring or comment; their count per feature is how the harness is judged.
