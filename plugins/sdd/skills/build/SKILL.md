---
name: build
description: Builds an approved sdd feature unattended — launches the sdd:build workflow (plan, independent implementer and test writer per chunk, sabotage check, cold review), then writes docs/sdd/<feature>/report.md and runs the gate; it never pushes and never opens a pull request. Use when a feature's spec is approved, or to resume or re-run a build that blocked or failed. Do not use while the spec is missing or draft (use sdd:spec), to see where features stand (use sdd:status), or to fix code or tests by hand.
---

# Building an approved feature

The workflow builds; this skill starts it from the right place, writes its
result to `docs/sdd/<feature>/report.md` and hands the verdict to the gate.
Never edit code or tests here and never override a gate finding: the evidence
must come from agents and commands, not this session's judgement. The checker
needs Python 3.11+ (an `import tomllib` error means an older `python3`).

## Before launching

Take the feature from the request or the branch name (ask if unclear). These
refusals come first and change nothing; refuse unless each holds:

1. **`docs/.sdd-version` is `5`.** Missing: point to `sdd:spec`, which sets the
   project up. An older number: point to `sdd:migrate`.
2. **The spec is approved.** Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status <feature>`. Exit 2
   (missing or invalid config, unreadable spec): relay its message, point to
   `sdd:spec`. `no-spec` or `spec-draft`: say which, point to `sdd:spec`.
   `pass`: it is already built and gated; say so instead of rebuilding.
3. **The branch is not the default branch** (the remote's `HEAD`, else `main`).
4. **The working tree is clean** (`git status --porcelain` prints nothing).
   When a chunk fails the workflow rewinds the branch with `git reset --hard`,
   which would destroy uncommitted work. The operator commits or sets it aside.
5. **The Workflow tool is available.**

Only then, on `plan-stale`: the spec changed after `plan.md` was written (its
`spec_sha256` no longer equals
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" spec-hash <feature>`). Do not
build the old spec: ask whether to re-plan. On yes, `git rm` exactly
`docs/sdd/<feature>/plan.md` and `docs/sdd/<feature>/sabotage.json` (if it
exists) and commit only those paths,
`git commit -m "chore(<feature>): re-plan" -- <those paths>`. Resuming
otherwise is the same launch: ticked chunks are passed as done and skipped.

## Launching

`base` is the plan's `base:` when `plan.md` exists, else
`git merge-base HEAD <default branch>`; `head` is `git rev-parse HEAD` (worktree
agents start from the remote default branch, so the tip must be passed); the
commands come from `.sdd/config.toml`. Launch by name:

```
Workflow {name: "sdd:build", args: {
  feature:         "<feature>",
  base:            "<base sha>",
  head:            "<git rev-parse HEAD>",
  testCommand:     "<test_command from .sdd/config.toml>",
  mutationCommand: "<mutation_command, or the empty string>",
  pluginRoot:      "${CLAUDE_PLUGIN_ROOT}",
  chunks:          null
}}
```

`chunks` is `null` with no `plan.md` (the workflow plans first); otherwise
every plan chunk as `{id, title, acs, interface, paths, dependsOn, done}`, the
three lists split on commas (`none` is empty), `done` true when ticked. Add
`maxAttempts` (repair rounds per chunk, survivor or finding) or
`maxReviewRounds` only when the operator asks for a different limit; otherwise
the workflow's defaults apply. If the named launch is refused, Read `${CLAUDE_PLUGIN_ROOT}/workflows/build.js`
and pass its text as the inline `script` with the same `args`.

## After it returns

If the run threw instead of returning a result, relay the error and stop.

1. **Write `docs/sdd/<feature>/report.md`** afresh, replacing any earlier one:
   - frontmatter `feature:`, `base:` (the base you launched with; the result
     carries only `head`), `head:` (the result's) and `status:` —
     the bare word `blocked` if the workflow returned blocked, whatever the
     gate later says (even a review that hit its round limit after landing
     fixes), else `fail`. Only the gate writes `pass`, and it keeps `blocked`
     only when the value is exactly that word;
   - `## Summary`: what was built and what the operator should look at first;
   - `## Counts`: each chunk with its attempts, test files added in
     `base..head`, sabotage edits by outcome, review rounds, findings by kind;
   - `## Blocked`, only when blocked: kind, where, the detail verbatim, whether
     the branch was rewound, and the next action — `spec`: amend the spec with
     `sdd:spec` and re-approve; `attempts`: read the detail, then re-run or
     amend; `integrity`: inspect the named paths; `agent-died`: re-run;
   - `## Sabotage`: a table of entries (id, chunk, behaviour, outcome, reason);
   - `## Review`: the rounds, then the claim of every confirmed, dropped and
     unverified finding;
   - `## Changed existing tests`: a line saying the gate lists them below;
   - `## Equivalent sabotage edits` and `## Dropped and advisory findings`;
   - `## Known limits`: code landed by the review got no second sabotage pass;
     after a re-plan, also that the earlier sabotage ledger was discarded;
   - `## Gate`, last, holding only a placeholder line.
2. **Run the gate**:
   `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" gate <feature> --base <base>`.
   It runs the tests and checks coverage, test integrity and the ledger, then
   rewrites `status:` (`pass` only if all pass, never over `blocked`), `base:`,
   `head:` and `## Gate`. Any uncommitted path fails it except this file.
3. **Commit** `docs/sdd/<feature>/report.md`, staged by name, as
   `chore(<feature>): gate`.

So `pass` means the workflow returned `built` and the gate exited 0. Relay the
gate's output, the summary, and on `blocked` the `## Blocked` section.

**A surviving sabotage edit the operator judges equivalent** is theirs to
accept: they set its ledger entry to `equivalent` with a reason and commit it
saying why; then re-run the gate and commit its change as above. Never change
the ledger, a test or the code on the operator's behalf.

## When it passes

The branch is ready for gate two, and gate two is the operator's from the
first outward step: this skill never pushes and never opens a pull request.
Tell them the branch, where `report.md` is, and that opening the pull request
is theirs; you may show `gh pr create --base <default branch>` with the
summary as its body, for them to run.

Close by stating the convention for later defects: a regression test for a bug
found in this feature after merge carries `escaped: <feature>` in its name,
docstring or comment; their count per feature is how the harness is judged.
