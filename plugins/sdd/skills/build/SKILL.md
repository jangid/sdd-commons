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
6. **The history so far is what the gate will accept.** Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" history <change>` (it runs
   no test). Exit 1: relay each finding and stop; the gate would fail on it
   after the whole build. A merge whose parent does not descend from the base
   is undone by the operator rewriting the branch, never by you.

Only then, on `plan-stale` (or `blocked` with a plan whose `contract_sha256` is
not the note's: approved again after `plan.md` was written), run
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" amendment <change>`. On
`"additive": true` the plan is kept (`build-input` adds `amend`). On
`"scoped": true` it is kept too, without asking: only the chunks under `redo`
(those naming a criterion the amendment changed, and their dependants) are
planned again, and every other finished chunk keeps its tick and its ledger
entries; say which chunks are planned again. Otherwise (both false) nothing
built can be kept: say why that costs every chunk, and ask
whether to re-plan. On no, stop. On yes, `git rm` exactly
`docs/sdd/changes/<change>/plan.md` and its `sabotage.json` (if it exists),
`git commit -m "chore(<change>): re-plan" -- <those paths>`. Exit 2 from
`amendment` or `unfinished`: relay the message and stop. Resuming otherwise is
the same launch: ticked chunks are passed as done and skipped.

## Launching

`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" build-input <change>` prints
the workflow's `args` as JSON, read from disk: `base` and `head`, the
`contract` (the delta, plus the note's `## Defects`), the `ledger`
(`sabotage.json`'s entries), the config's commands, `pluginRoot`, `chunks`
(`null` with no `plan.md`, else each with its tick as `done`), `reviewed` and, for an
additive amendment, `amend` (for a scoped one, with `redo` and `cover`). Pass that object unchanged, on a first launch and
on every resume; never put it together by hand:

```
Workflow {name: "sdd:build", args: <the JSON build-input printed>}
```

Add `maxAttempts` or `maxReviewRounds` only if asked. Exit 2: relay the message
and stop. If the named launch is refused, Read
`${CLAUDE_PLUGIN_ROOT}/workflows/build.js` and pass its text as `script`, with
the same `args`.

**While it builds**, each chunk's close commits its ledger entries, and the
workflow's progress names every `unspecified` one with its question;
`sddcheck.py status` prints them as `question` lines. Tell the operator so at
launch: an answer can be thought over while the later chunks build, but the
specification is amended only once the build has returned.

## After it returns

Once the workflow has ended, returned or thrown, first run
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" clear-worktrees`: it removes
the clean worktrees finished agents left under `.claude/worktrees/` (each holds
a build's output; their branches stay). Never while a workflow is running, and
remove none it reports `kept`. If the run threw, relay the error and stop.

1. **Write `docs/sdd/changes/<change>/report.md`** afresh. If the result's
   `review.kept` names a sha, the cold review was not run again (the earlier
   report's, at that head, read this same code): first Read the old report,
   carry its review section and its dropped and advisory findings over
   unchanged, and say there that it is the review of that head.
   - frontmatter `change:`, `base:` (as launched), `head:` (the result's),
     `status:` `blocked` if it blocked, else `fail` (the gate writes `pass`);
   - `## Summary`: what was built, what to look at first, the result's `note`;
   - `## Counts`: chunk attempts, test files added in `base..head`, sabotage
     edits by outcome (`crashed` among them), review rounds, findings by kind;
   - `## Blocked`, only when blocked: the result's `blocked` and then every
     other entry of `parked` (a chunk whose landing blocked was rewound and
     the chunks not needing it were built, so one amendment can answer them
     all), then the `waiting` chunks; for each: kind, where, the detail
     verbatim, whether the branch was rewound, and the next action: `spec`, amend with `sdd:spec`
     and approve again; `plan`, the detail says which of four cases and whether
     to build again, amend `plan.md` or re-plan; `attempts`, read the detail and
     re-run or amend; `integrity`, inspect the paths; `agent-died`, re-run;
     `go-ahead`, the plan is committed and nothing is built: show what it
     needs, and only on the operator's clear yes run `sdd:build` again;
   - `## Sabotage`: the entries (id, chunk, behaviour, outcome, reason), each
     survivor with its route (below), apart any `unfinishedSurvivors` (rebuilt),
     and apart the `crashed` ones: the suite failed before any test ran, so
     each behaviour went unjudged; the gate lists them and fails on none;
   - `## Unspecified behaviour`: each `unspecified` entry, behaviour and question
     (`None.` if none). The operator settles one through `sdd:spec` (a new
     criterion or a `## Left open on purpose` line), then `sdd:build` re-classifies it;
   - `## Review` (rounds, then each confirmed, dropped and unverified claim),
     `## Changed existing tests` (the gate lists them under `changed existing
     tests:`), `## Equivalent sabotage edits`, `## Dropped and advisory findings`,
     `## Known limits` (review-landed code got no second sabotage pass; a
     re-plan discarded the earlier ledger), then `## Gate` with a placeholder.
2. **Run the gate, unless the run blocked**: a blocked build cannot pass, and
   the gate would run the whole test command to say so; write `Not run: the
   build blocked.` under `## Gate` and go to step 3. Otherwise
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" gate <change>`
   (from the note's base; ten-minute Bash timeout). It overwrites together the
   test files naming a criterion the change added or modified, or one a defect
   names (then one at a time any its output does not prove read); the
   `git checkout` it prints first recovers those a killed gate left.
3. **Commit** the report by name as `chore(<change>): gate`. Relay the gate's
   output (or that it was not run), the summary, each unspecified question,
   and any `## Blocked`. With the questions, say what each answer costs: a `## Left open on purpose` line
   builds nothing; a criterion is a chunk, and new code it asks for gets
   planted edits of its own, which can raise further questions.

**Surviving sabotage edits** fail the gate. The operator marks one `equivalent`
with a reason, or commits a catching test as `test(<change>):` and marks it
`test-added`, then re-runs the gate; never on their behalf.

## When it passes

Gate two is the operator's: this skill never pushes and never opens a pull
request. Give the branch and report path; you may show `gh pr create`. A test
for a bug found after merge carries `escaped: <change>`; their count is the measure.
