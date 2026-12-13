---
name: build
description: Builds an approved sdd change unattended from its contract (the edit it makes to the system specification, plus its note's defects) — launches the sdd:build workflow (plan, independent implementer and test writer per chunk, sabotage check, cold review), then writes docs/sdd/changes/<change>/report.md and runs the gate; it never pushes and never opens a pull request. Use when a change is approved, or to resume or re-run a build that blocked or failed. Do not use while the change is draft or its approval is stale (use sdd:spec), to drive several changes after one approval (use sdd:run), to see where changes stand (use sdd:status), or to fix code or tests by hand.
---

# Building an approved change

The workflow builds; this skill starts it, writes the report and hands the
verdict to the gate. Never edit code, tests, `.sdd/config.toml` or the spec
here, nor override a gate finding. The checker needs Python 3.11+.

## Before launching

Take the change from the request or the branch name (ask if unclear). These
refusals come first and change nothing tracked; refuse unless each holds:

1. **`docs/.sdd-version` is `6`, and the change is not `backfill`.** Missing:
   point to `sdd:spec` (it sets the project up); another number, `sdd:migrate`.
   The change `backfill` is the migration's, never built here: `sdd:backfill`.
2. **The change is approved, and its approval is current.** Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status <change>`. Exit 2:
   relay it and point to `sdd:spec`, except when the message says `plan.md`
   cannot be read: then the advice is `sdd:status`'s, a re-plan (the operator
   removes `plan.md` in a `chore(<change>): re-plan` commit, then runs
   `sdd:build` again). So too `draft`, and `approval-stale` (a criterion,
   left-open line, the note or its `approved_by` label changed after approval:
   approve again).
   `pass`: say it is built and gated. `blocked` hides the rest: refuse unless the
   note says `status: approved` and its `contract_sha256` is what
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" contract-hash <change>` prints.
3. **The branch is not the default branch** (the remote's `HEAD`, else `main`); the **Workflow tool is available**.
4. **The working tree is clean** (a failed chunk is undone by a hard reset).
   If `git check-ignore -q .claude/worktrees/x` fails, first add
   `.claude/worktrees/` to `git rev-parse --git-path info/exclude`; then
   `git status --porcelain -- . ':(exclude).claude/worktrees'` prints nothing.
5. **No dead run left work behind.** With a `plan.md`, run
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" unfinished <change>`.
   Exit 1: show its `git reset --hard <boundary>` for the operator to run
   (never you), and the commits of theirs it lists, to cherry-pick afterwards.

Only then, on `plan-stale` (or `blocked` with a plan whose `contract_sha256` is
not the note's: approved again after `plan.md` was written), run
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" amendment <change>`. On
`"additive": true` the plan is kept: launch with `amend` (below). Otherwise ask
whether to re-plan. On no, stop. On yes, `git rm` exactly
`docs/sdd/changes/<change>/plan.md` and its `sabotage.json` (if it exists),
`git commit -m "chore(<change>): re-plan" -- <those paths>`. Exit 2 from
`amendment` or `unfinished`: relay the message and stop. Resuming otherwise is
the same launch: ticked chunks are passed as done and skipped.

## Launching

`base` is the note's `base:`; `head` is `git rev-parse HEAD`; the commands come
from `.sdd/config.toml`. `contract` is what
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" delta <change>` prints, its
`left_open_added`/`left_open_removed` pairs passed as `leftOpenAdded`/
`leftOpenRemoved` items `{area, line}`, plus `defects`: `{id, detail}` per item
under the note's `## Defects` (the id it names, its text). `ledger` is
`sabotage.json`'s `entries`, or `[]` when it is absent. Launch by name:

```
Workflow {name: "sdd:build", args: {
  change:          "<change>",
  base:            "<the note's base:>",
  head:            "<git rev-parse HEAD>",
  contract:        <the contract, as above>,
  ledger:          <sabotage.json's entries, or []>,
  amend:           <only for an additive amendment, as below>,
  testCommand:     "<test_command from .sdd/config.toml>",
  mutationCommand: "<mutation_command, or the empty string>",
  focusedTestCommand: "<focused_test_command, or the empty string>",
  pluginRoot:      "${CLAUDE_PLUGIN_ROOT}", chunks: null
}}
```

`chunks` is `null` with no `plan.md`, else each chunk as `{id, title, acs,
interface, paths, dependsOn, done}` (lists split on commas, `none` empty, `done`
when ticked). `amend` is `{added: [{id, text}]}`, the ids `amendment` lists
under `added` with their delta texts (none when no criterion was added); leave
it out otherwise. Pass `maxAttempts` or `maxReviewRounds` only if asked. If the
named launch is refused, Read `${CLAUDE_PLUGIN_ROOT}/workflows/build.js` and
pass its text as `script`, with the same `args`.

## After it returns

Once the workflow has ended, returned or thrown, first run
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" clear-worktrees`: it removes
the clean worktrees finished agents left under `.claude/worktrees/` (each holds
a build's output; their branches stay). Never while a workflow is running, and
remove none it reports `kept`. If the run threw, relay the error and stop.

1. **Write `docs/sdd/changes/<change>/report.md`** afresh:
   - frontmatter `change:`, `base:` (as launched), `head:` (the result's),
     `status:` `blocked` if it blocked, else `fail` (the gate writes `pass`);
   - `## Summary`: what was built, what to look at first, the result's `note`;
   - `## Counts`: chunk attempts, test files added in `base..head`, sabotage
     edits by outcome and `crashed`, review rounds, findings by kind;
   - `## Blocked`, only when blocked: kind, where, the detail verbatim, whether
     the branch was rewound, and the next action: `spec`, amend with `sdd:spec`
     and approve again; `plan`, the detail says which of four cases and whether
     to build again, amend `plan.md` or re-plan; `attempts`, read the detail and
     re-run or amend; `integrity`, inspect the paths; `agent-died`, re-run;
   - `## Sabotage`: the entries (id, chunk, behaviour, outcome, reason), each
     survivor with its route (below), apart any `unfinishedSurvivors` (rebuilt);
   - `## Unspecified behaviour`: each `unspecified` entry, behaviour and question
     (`None.` if none). The operator settles one through `sdd:spec` (a new
     criterion or a `## Left open on purpose` line), then `sdd:build` re-classifies it;
   - `## Review` (rounds, then each confirmed, dropped and unverified claim),
     `## Changed existing tests` (the gate lists them under `changed existing
     tests:`), `## Equivalent sabotage edits`, `## Dropped and advisory findings`,
     `## Known limits` (review-landed code got no second sabotage pass; a
     re-plan discarded the earlier ledger), then `## Gate` with a placeholder.
2. **Run the gate**: `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" gate <change>`
   (from the note's base; ten-minute Bash timeout). It overwrites in turn each
   test file naming a criterion the change added or modified, or one a defect
   names; the `git checkout` it prints first recovers one a killed gate left.
3. **Commit** the report by name as `chore(<change>): gate`. Relay the gate's
   output, the summary, each unspecified question, and any `## Blocked`. With
   the questions, say what each answer costs: a `## Left open on purpose` line
   builds nothing; a criterion is a chunk, and new code it asks for gets
   planted edits of its own, which can raise further questions.

**Surviving sabotage edits** fail the gate. The operator marks one `equivalent`
with a reason, or commits a catching test as `test(<change>):` and marks it
`test-added`, then re-runs the gate; never on their behalf.

## When it passes

Gate two is the operator's: this skill never pushes and never opens a pull
request. Give the branch and report path; you may show `gh pr create`. A test
for a bug found after merge carries `escaped: <change>`; their count is the measure.
