# Layout of docs/sdd/<feature>/report.md

`sdd:build` writes this file from the workflow's result, before the gate runs.
The gate (`sddcheck.py gate`) then rewrites the frontmatter `status:`, `base:`
and `head:` and replaces the `## Gate` section in place; leave that section as
the placeholder below. The gate does not touch any other section.

The workflow returns:

```
{status: 'built' | 'blocked', head,
 blocked: null | {kind, where, detail, rewound},
 chunks: [{id, attempts}],
 sabotage: [{id, chunk, behaviour, outcome, reason}],
 review: {rounds, confirmed, dropped, unverified, advisory}}
```

where each review list holds findings as `{id, kind, chunk, claim, behaviour}`.

`status:` is `blocked` when the workflow returned blocked, else `fail`; only the
gate sets `pass`. Write the bare word with nothing after it on the line: the
gate keeps a recorded `blocked` only when the value is exactly that word.

```markdown
---
feature: <feature>
status: <blocked | fail>
base: <base sha passed to the workflow>
head: <result.head>
---

# Build of <feature>

## Summary

Two or three sentences: what was built, whether the workflow returned `built` or
`blocked`, and what the operator should look at first.

## Counts

- Chunks worked on this run: C1 (1 attempt), C2 (3 attempts)
- Tests added: <number of test files added in base..head, by the config's test_globs>
- Sabotage edits: <tried> tried, <caught> caught, <test-added> test added,
  <equivalent> equivalent, <survived> survived
- Review: <rounds> rounds, <confirmed> confirmed, <dropped> dropped,
  <unverified> unverified, <advisory> advisory

## Blocked

Only when the workflow returned `blocked`; otherwise omit the section.

- Kind: <kind>
- Where: <where>
- Detail: <detail, verbatim>
- Branch rewound: <yes, reset to the tip before the unfinished work | no>
- Next action, by kind:
  - `spec`: the spec is silent or ambiguous and the detail is the question.
    Amend the spec with `sdd:spec`, re-approve it, run `sdd:build` again.
  - `attempts`: a repair loop reached its limit. Read the detail, then re-run
    `sdd:build`, or amend the spec if the detail shows it asks for the wrong thing.
  - `integrity`: an agent changed paths its role may not. Inspect the named
    paths and branches before re-running.
  - `agent-died`: an agent ended without a result. Re-run `sdd:build`; ticked
    chunks are skipped.

## Sabotage

| Id | Chunk | Behaviour changed | Outcome | Reason |
|----|-------|-------------------|---------|--------|
| C1-1 | C1 | <behaviour> | caught | |

## Review

<rounds> rounds. Each finding by its claim:

- Confirmed (a failing test proved it; fixed, and the test stays): <id> <claim>
- Dropped (no failing test could be written): <id> <claim>
- Unverified (neither confirmed nor dropped before the run stopped): <id> <claim>

## Changed existing tests

The gate lists every existing test the build changed under
`allowed test changes` in the Gate section below.

## Equivalent sabotage edits

Every entry closed as `equivalent`, with its reason, for the operator to judge.

## Dropped and advisory findings

Dropped behavioural findings, then the advisory ones (naming, structure) that
never block, each with its claim.

## Known limits

Code landed by the review's fixes got no second sabotage pass.

## Gate

Pending: written by `sddcheck.py gate`.
```
