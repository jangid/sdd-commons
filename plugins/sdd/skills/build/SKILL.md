---
name: build
description: Builds an approved sdd feature unattended — launches the sdd:build workflow (plan, independent implementer and test writer per chunk, sabotage check, cold review), then writes docs/sdd/<feature>/report.md and runs the gate; it never pushes and never opens a pull request. Use when a feature's spec is approved, or to resume or re-run a build that blocked or failed. Do not use while the spec is missing or draft (use sdd:spec), to see where features stand (use sdd:status), or to fix code or tests by hand.
---

# Building an approved feature

The workflow builds; this skill starts it from the right place, writes
`docs/sdd/<feature>/report.md` and hands the verdict to the gate. Never edit
code or tests here and never override a gate finding: the evidence must come
from agents and commands, not this session's judgement. The checker needs
Python 3.11+ (an `import tomllib` error means an older `python3`).

## Before launching

Take the feature from the request or the branch name (ask if unclear). These
refusals come first and change nothing tracked; refuse unless each holds:

1. **`docs/.sdd-version` is `5`.** Missing: point to `sdd:spec`, which sets the
   project up. An older number: point to `sdd:migrate`.
2. **The spec is approved.** Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status <feature>`. Exit 2
   (missing or invalid config, unreadable spec, not the repository root): relay
   its message, point to `sdd:spec`. `no-spec` or `spec-draft`: say which, point
   to `sdd:spec`. `pass`: already built and gated; say so instead of rebuilding.
   `blocked` hides the spec's state: refuse as `spec-draft` unless its `status:` is `approved`.
3. **The branch is not the default branch** (the remote's `HEAD`, else `main`).
4. **The working tree is clean.** Agent worktrees in `.claude/worktrees/` may
   outlast a run: if `git check-ignore -q .claude/worktrees/x` exits non-zero,
   first append `.claude/worktrees/` to the local, never-committed exclude file
   (`git rev-parse --git-path info/exclude`). Then
   `git status --porcelain -- . ':(exclude).claude/worktrees'` must print
   nothing: a failed chunk is undone by `git reset --hard`.
5. **The Workflow tool is available.**
6. **No dead run left work behind.** With a `plan.md`, run
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" unfinished <feature> --base <its base:>`.
   Exit 1: a run died mid-chunk, leaving its merges on the branch. Show the
   output and its `git reset --hard <boundary>` for the operator to run (never
   you), and any commits of their own it lists, to cherry-pick afterwards.

Only then, on `plan-stale` (or `blocked` with a `spec_sha256` other than
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" spec-hash <feature>`): the
spec changed after `plan.md` was written. Do not build the old spec: ask
whether to re-plan. On yes, `git rm` exactly `docs/sdd/<feature>/plan.md` and
`docs/sdd/<feature>/sabotage.json` (if it exists) and commit only those paths,
`git commit -m "chore(<feature>): re-plan" -- <those paths>`. Resuming
otherwise is the same launch: ticked chunks are passed as done and skipped.

## Launching

`base` is the plan's `base:`, else `git merge-base HEAD <default branch>`;
`head` is `git rev-parse HEAD` (worktree agents start elsewhere, so the tip
must be passed); the commands come from `.sdd/config.toml`. Launch by name:

```
Workflow {name: "sdd:build", args: {
  feature:         "<feature>",
  base:            "<base sha>",
  head:            "<git rev-parse HEAD>",
  testCommand:     "<test_command from .sdd/config.toml>",
  mutationCommand: "<mutation_command, or the empty string>",
  focusedTestCommand: "<focused_test_command, or the empty string>",
  pluginRoot:      "${CLAUDE_PLUGIN_ROOT}", chunks: null
}}
```

`chunks` is `null` with no `plan.md` (the workflow plans first); otherwise
every plan chunk as `{id, title, acs, interface, paths, dependsOn, done}`, the
three lists split on commas (`none` is empty), `done` true when ticked. Pass
`maxAttempts` or `maxReviewRounds` only if the operator asks. If the named
launch is refused, Read `${CLAUDE_PLUGIN_ROOT}/workflows/build.js` and pass its
text as the inline `script` with the same `args`.

## After it returns

If the run threw instead of returning a result, relay the error and stop.

1. **Write `docs/sdd/<feature>/report.md`** afresh, replacing any earlier one:
   - frontmatter `feature:`, `base:` (as launched), `head:` (the result's) and
     `status:` — the bare word `blocked` if the workflow returned blocked, else
     `fail`. Only the gate writes `pass`; it keeps exactly `blocked`;
   - `## Summary`: what was built and what the operator should look at first;
   - `## Counts`: chunk attempts, test files added in `base..head`, sabotage
     edits by outcome and `crashed`, review rounds, findings by kind;
   - `## Blocked`, only when blocked: kind, where, the detail verbatim, whether
     the branch was rewound, and the next action — `spec`: amend the spec with
     `sdd:spec` and re-approve; `attempts`: read the detail, then re-run or
     amend; `integrity`: inspect the named paths; `agent-died`: re-run;
   - `## Sabotage`: a table of entries (id, chunk, behaviour, outcome, reason),
     each of the result's `survivors` with its route (below), and, apart, any
     `unfinishedSurvivors`: for information only, as their chunk was rewound and
     is rebuilt on the next run, so they are not in the ledger;
   - `## Review` (the rounds, then every confirmed, dropped and unverified
     claim), `## Changed existing tests` (a line saying the gate lists them),
     `## Equivalent sabotage edits`, `## Dropped and advisory findings`;
   - `## Known limits`: review-landed code got no second sabotage pass; after a re-plan, the earlier ledger was discarded;
   - `## Gate`, last, holding only a placeholder line.
2. **Run the gate**:
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" gate <feature> --base <base>`,
   with a ten-minute Bash timeout: it runs the test command once per test file
   naming a criterion, overwriting each in turn, and a killed gate can leave one
   overwritten (the `git checkout` it prints first recovers it). It rewrites
   `status:` (`pass` only on all four checks, never over `blocked`) and `## Gate`.
3. **Commit** `docs/sdd/<feature>/report.md`, staged by name, as
   `chore(<feature>): gate`. Relay the gate's output, the summary, and on
   `blocked` the `## Blocked` section.

**Surviving sabotage edits** do not block the run: each stays in the ledger as
`survived`, so the gate fails. Route: one the operator judges equivalent they
set to `equivalent` with a reason; a real gap needs a catching test they commit
as `test(<feature>):`, setting the entry to `test-added`; then they re-run the
gate. Never change the ledger, a test or the code on their behalf.

## When it passes

Gate two is the operator's: this skill never pushes and never opens a pull
request. Tell them the branch and where `report.md` is; you may show
`gh pr create --base <default branch>` with the summary as body, for them to
run. A regression test for a bug found here after merge carries `escaped:
<feature>` in its name, docstring or comment; their count is the harness's measure.
