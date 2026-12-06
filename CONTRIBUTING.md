# Contributing

This repository is the source of the `sdd` plugin, published through the
`sdd-commons` marketplace. The plugin is the `plugins/sdd/` subtree; `tests/`
sits beside it and is not installed. `CLAUDE.md` states the conventions for
skills and agents.

## Requirements

- Python 3.11 or later (the gate script uses `tomllib`).
- Node 21 or later, to run the workflow tests.
- The `claude` CLI, for `claude plugin validate`.
- [pre-commit](https://pre-commit.com).

## Tests

```bash
python3 -m unittest discover -s tests -t .
node --test "tests/**/*.test.mjs"
claude plugin validate plugins/sdd
```

The Python tests cover `sddcheck.py`, the write hook, the fixture project and
the shape of the plugin (frontmatter, manifest, skill arguments against what the workflows read).
The Node tests run `build.js` and `backfill.js` against stubbed agents in a small
harness (`tests/workflow_harness.mjs`). `tests/test_fixture_project.py` keeps the
fixture below a valid starting point. Quote the Node glob: the bare directory
form (`node --test tests/`) fails on current Node.

## The commit gate

```bash
pip install pre-commit      # or: brew install pre-commit
pre-commit install
pre-commit run --all-files
```

The gate runs the three commands above and the file-hygiene hooks. Run it
before every commit. If you add a skill or an agent, add it to
`.claude-plugin/marketplace.json` too; a test compares the list with the
directory.

## Adding a skill or an agent

- Skill: `plugins/sdd/skills/<name>/SKILL.md`. Commit `feat(skills): add <name>`.
- Agent: `plugins/sdd/agents/<name>.md`. Commit `feat(agents): add <name>`.

## End-to-end runs, before a release

These are manual steps and are not part of the commit gate. They start
interactive Claude Code sessions and spend real tokens, so the operator runs
them or approves them. They check what the tests cannot: the workflows launching
by name from the plugin, a run driving several changes in one session, and a
real migration.

**The fixture.** `tests/fixture-project/` is a tiny Python project at marker 6
with a committed `.sdd/config.toml`, one area `pricing`
(`docs/sdd/spec/pricing.md`, `next: 3`) whose criteria `AC-pricing-1` and
`AC-pricing-2` describe `subtotal` and are named by `tests/test_pricing.py`, and
no change. `requests/discount.md` asks for a `discount(total, code)` function
with three behaviours, one a boundary (`total` exactly at the threshold) where a
naive implementation goes wrong. `requests/two-changes.md` asks for the same
discount, then a `tax(total, region)` function; one point in it is settled by
the specification and the code (every amount is an integer in pence) and one by
nothing written (how a tax that is not a whole penny is rounded).

The fixture must stay unbuilt: `tests/test_fixture_project.py` copies it to a
temporary repository and checks that `sddcheck.py status` prints `spec\t1\t2`,
that `coverage` exits 0, that no change exists and that `src/pricing.py` has no
`discount`. Never run anything in place: each run below starts from a fresh
copy in a scratch directory outside this repository, made a git repository with
one commit:

```bash
cp -R <this repo>/tests/fixture-project <scratch>/fixture
cd <scratch>/fixture
git init -b main && git add -A && git commit -m "chore: initial commit"
git rev-parse HEAD            # note this: the initial sha used below
claude --plugin-dir <this repo>/plugins/sdd
```

**(a) One change.** In the session: `/sdd:spec` with `requests/discount.md` as
the input; it creates the branch `discount`, edits the specification (a new area
or `pricing`, three criteria) and writes the note; approve it. Then
`/sdd:build discount`. It passes when all of these hold in the scratch copy:

- `python3 <repo>/plugins/sdd/tools/sddcheck.py gate discount` exits 0, and
  `status` prints `discount\tpass` and a `spec` line with five criteria;
- `git log --format=%s <initial sha>..HEAD` shows `docs(discount): approve`,
  `feat(discount):` and `test(discount):` commits;
- `git diff <initial sha>..HEAD --stat -- tests/test_pricing.py` is empty;
- `docs/sdd/changes/discount/sabotage.json` has at least one entry and none
  `survived` or `unspecified`;
- nothing was pushed and no pull request was opened.

Then check the tests have teeth: break the threshold comparison in
`src/pricing.py` so that `total` exactly at the threshold is excluded, whatever
form the build wrote it in (`>=` becomes `>`, `<` becomes `<=`, a reversed
operand order likewise), run the test command, and expect at least one failure.
Revert the change.

**(b) A run.** On a fresh copy: `/sdd:run requests/two-changes.md`. It passes
when the run plan names two changes, discount then tax, and is committed only
after the operator's yes; the pence point is answered without asking and
recorded under the tax change's `## Assumptions`; the run pauses to ask the
tax rounding rule while drafting the tax change (the ask rule: nothing written
settles it; the discount's rounding down is a different decision), and resumes
on `/sdd:run <run>` once answered; both changes reach `pass` on
stacked branches, the tax branch descending from the discount branch; and the
end lists the push and `gh pr create` commands without running them. Record
also whether one skill invocation launched the build workflow once per change,
or stopped after the first change telling the operator to run `/sdd:run <run>`
again: this run settles which. If the rounding question surfaces only as an
`unspecified` entry after the tax build, or is answered under `## Assumptions`
without a pause, record the run as "the ask rule missed it".

**(c) A migration.** Clone a real 1.x project (marker 5, with code beyond what
its features covered) into a scratch directory (`git clone <project>
<scratch>/<name>`; never in the original) and work on a separate branch. If its
suite is slow, commit `focused_test_command` in `.sdd/config.toml` first, as its
own commit. Run `/sdd:migrate`, approve the derived specification, then
`/sdd:backfill`, settling each dispute and unspecified entry. `gate backfill`
batches its collection probe: record how many rounds its `collection probe
round` lines show against the number of files it listed, and whether it fell
back to one run per file (a runner that echoes no unparseable line does), since
that decides how long the gate takes on a slow suite. It passes when
`sddcheck.py status` prints a `migrating` line from the first commit that
tracks the index `docs/sdd/spec/README.md`, an area file or the backfill note
(normally `chore(sdd): lay out the specification`) until `gate backfill` passes, and `docs/.sdd-version` reads `6` only
after; the layout commit deletes every 1.x feature directory,
`docs/sdd/features.md` and `docs/sdd/baseline.md` (`git show --stat` of it
names each as deleted, and
every criterion id of each old `spec.md` is in an area file or a draft note),
no other commit touches them, and every 0.x document is unchanged
(`git diff --stat <start>..HEAD` names none of them); each passed feature's
criteria keep their ids as an area; `git diff --stat <start>..HEAD` names no
source file; `/sdd:build backfill` is refused; and running `/sdd:migrate` again
reports it is already migrated and changes nothing.

Record what was run and observed under "Proof runs" below. Fix anything a run
turns up in its own commit, with a test where a test can pin it. If a run
changes the fixture, it is changed in a scratch copy, never here.

## Proof runs

The results of each release's end-to-end runs are recorded here, one entry per
release: what was run, what was observed, and what was corrected. Each entry
names commands as they were at that release.

- 2.0, not yet run: the three runs above are the operator's.

  | Run | Date | Plugin commit | Result | Observed | Corrected |
  |---|---|---|---|---|---|
  | (a) one change, `discount` |  |  |  |  |  |
  | (b) run, `requests/two-changes.md` |  |  |  |  |  |
  | (c) migration of a 1.x project |  |  |  |  |  |

- 1.0, run by the operator on 2026-12-04 with the plugin loaded by
  `--plugin-dir` from the unmerged branch at `215094f`.
  - **Build.** `/sdd:build discount` on a scratch copy of `tests/fixture-project/`,
    branch `feature/discount`. The named workflow launched. One chunk covering
    all three criteria merged on its first attempt (15 tests). 24 sabotage edits
    were planted: 23 caught, 1 ruled equivalent (the `ValueError` message, which
    the spec does not pin), 0 survived. One review round, no findings. The gate
    passed all four checks and probed `tests/test_discount.py`; the build pushed
    nothing and opened no pull request. Checked afterwards from outside the
    session: `sddcheck.py status` reads `pass`, `ac-coverage` and `sabotage`
    exit 0, and the suite passes. Two agent worktrees and the two `sdd/` chunk
    branches were left behind, as README §Leftovers says they may be.
  - **Migration.** `/sdd:migrate` in a marker-4 project with three cycles, on a
    branch kept apart from its main line. It refused while unrelated untracked
    files were present, noticed that `.gitignore` ignored `.sdd/` and that a
    hook restricts branch names, told a passed earlier cycle apart from the one
    in flight by `research_id:`, drafted one spec, left every old document
    alone and committed by named paths without pushing.
  - **Corrected.** The migration made a second commit changing a project test
    and `CLAUDE.md` that pinned the old marker, against the skill's own rule
    that it changes no tests. The skill now names such files and asks first.
  - **Seen, not corrected.** The project's test command takes about 14 minutes.
    The build runs it per merge and per sabotage edit, and the gate once per
    probed test file, so a build there would take hours; 1.0 has no narrower
    command for those runs. The migration's refusal on any untracked file is
    stricter than it needs to be.
