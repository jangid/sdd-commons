# sdd-commons

Spec-Driven Development for Claude Code, packaged as the `sdd` plugin (2.1.0).

## What it is

Your project keeps one system specification under `docs/sdd/spec/`: what the
system does today, one file per area, every behaviour a numbered criterion with
a concrete example, every criterion named by a test that runs. A feature,
alteration, removal or bug fix is a *change*: an edit to that specification on
its own branch plus a short note saying why. You approve the edit. Then
`/sdd:build` builds the change without you, from the difference the edit makes:
an implementer writes the code, a separate test writer writes the tests from the
criteria in a worktree that does not contain the code (its instructions forbid
looking for it elsewhere), and a saboteur plants small breakages to check the
tests notice. Where a planted breakage changes something the specification
neither requires nor releases, the build says so: the specification has a gap.
The tests land in your project's own test tree and run under your own test
command by hand or in CI. Nothing from SDD is needed to run them.

There are two human gates: you approve what will change (one change, or a run
plan covering several), and you review the pull request. Nothing in SDD pushes
or opens a pull request; you do.

## Requirements

- Claude Code with the Workflow tool enabled. Without it `/sdd:build` says so
  and stops; there is no fallback.
- Python 3.11 or later (`python3`) for the gate script `tools/sddcheck.py`.
- git. The project must be the root of its git repository; `sddcheck.py`
  refuses a project in a subdirectory.
- A test command that passes in a fresh git worktree. Agents work in new
  worktrees, which hold only tracked files: dependencies that are untracked
  (`.venv`, `node_modules`) need either a setup step the test command performs
  itself or a tracked path.
- For an unattended build or run, session permissions that let the agents run
  their git commands and the test command without asking. An agent waiting on a
  prompt nobody answers stalls or dies, and the build stops `blocked`.

## Install

```
/plugin marketplace add jangid/sdd-commons
/plugin install sdd@sdd-commons
```

Restart the session so the skills, agents and hook load. The `owner/repo`
shorthand resolves the repository's default branch.

## Start a new project

There is no init step. In a git repository with no source code yet:

```
/sdd:spec <your idea>
```

`/sdd:spec` names the change and creates its branch. The first time, it detects
your test command and where source and tests live, asks you to confirm, and
commits `.sdd/config.toml` and `docs/.sdd-version` (`6`) as the branch's first
commit, which is the change's `base:`: the set-up sits outside the change's
range, which may not edit the config. It then talks the idea through with you and edits the specification:
area files `docs/sdd/spec/<area>.md` (criteria `AC-<area>-<n>`, each with a
concrete input and its expected result, and a `## Left open on purpose` list of
what is deliberately not pinned) and their index `docs/sdd/spec/README.md`. The
note `docs/sdd/changes/<change>/change.md` holds the intent, non-goals, the
assumptions taken, any defects (an existing criterion the code violates, with
the input that shows it) and any old tests that must change; it holds no
criterion text. `/sdd:spec` shows you the change's delta (what it adds, modifies
and removes) and approves only on your clear yes, recording a hash of the
contract (the delta, the base, who approved and the note). Then, with a clean working tree:

```
/sdd:build <change>
```

When it finishes, read `docs/sdd/changes/<change>/report.md`, push the branch
and open the pull request yourself. `/sdd:status` shows where each change and
run stands, the specification's totals, and what to run next.

A project that already has code but has never used SDD starts with
`/sdd:migrate` instead (below): the specification must cover what exists before
changes are made against it.

## When a build stops

`report.md`'s `status:` says how it ended; `/sdd:status` names the next step.

- **`approval-stale`** (a phase, before a build or after one): a criterion, a
  left-open line, the note or its base changed after approval. `/sdd:build` refuses until
  `/sdd:spec` shows you the edit and you approve again. To amend an approved
  change on purpose, `/sdd:spec` first sets its note back to `status: draft`.
  An amendment that only adds criteria, left-open lines or paths under
  `## Other tests that change` extends the plan and keeps the finished chunks.
  An amendment that rewords, modifies, removes or withdraws criteria, or adds
  or drops a defect, is scoped: only the chunks naming those criteria, and the
  chunks depending on them, are planned again; every other finished chunk
  keeps its tick and its sabotage entries. A full re-plan, which costs every
  chunk and is asked about first, is left for three cases: a left-open line
  removed or an old test's licence withdrawn (neither belongs to one chunk), a
  criterion withdrawn after its chunk was built, and an amendment that touches
  every finished chunk. What a new left-open line settles in the
  sabotage ledger is recorded as soon as the build resumes, before any chunk.
- **`blocked`**: the workflow met something an unattended build may not
  settle. It rewound the branch to before that chunk, parked it, and built the
  chunks that do not depend on it, so `## Blocked` may list several chunks:
  settle them in one amendment. A dead agent, or a rewind that failed, stops
  the build at once. For each, the section gives the kind:
  - `spec`: the specification is silent or ambiguous; its question is in the
    detail. Amend with `/sdd:spec`, approve again, re-run `/sdd:build`.
  - `plan`: the plan cannot be carried out as written; the detail says whether
    to build again, amend `plan.md` or re-plan.
  - `attempts`: a chunk or review finding still fails after its repair rounds.
    Read the detail; amend the change or re-run.
  - `integrity`: a branch broke its role's rules, a merge of tests conflicted,
    or the tests fail before any sabotage edit (the run tries that once more
    first, so a single flaky failure does not block). Inspect the named paths.
    Two sabotage blocks are `integrity` too: "saboteur planted no edits" (the
    chunk changed no source the saboteur could edit: check its `Paths:` line,
    and re-plan if it is not a real chunk) and "no planted edit ran the tests"
    (every edit crashed the suite before any test ran: make the test command
    tolerate an edited module, or re-run for a fresh sample; when only some
    crash, each is recorded `crashed` in the ledger and listed in the report
    and by the gate, which fails on none). A tests-only chunk
    whose `Paths:` names no source blocks as `plan` instead.
  - `agent-died`: an agent returned nothing (often a permission prompt nobody
    answered). Fix the cause and re-run.
  - `go-ahead`: the planner found that a chunk needs something only you can
    allow (an image, tool or data set no project file declares, a paid or
    external service, a credential). The plan is committed and nothing is
    built. Running `/sdd:build` again is your go-ahead; a run never gives it.
    Nothing in a build can pause mid-chunk, so this is asked once, up front.
- **`fail`**: the workflow finished but the gate did not pass; its findings are
  in `## Gate`. A gate failure is not repaired automatically.
  - **Unspecified behaviour** (check 4): a planted edit changed something a
    caller could observe that the specification neither requires nor releases.
    The report lists each under `## Unspecified behaviour` with the question it
    poses. Answer it through `/sdd:spec`: a new criterion, or a line under the
    area's `## Left open on purpose`. Approve again and re-run `/sdd:build`; it
    builds what the answer added and re-classifies the open entries.
    You need not wait for the report to see them: the build's progress names
    each question as its chunk closes, and `/sdd:status` lists those recorded
    so far, so an answer can be thought over while the rest builds. When the
    answers build nothing (left-open lines only), the relaunch only records
    them: the cold review of the unchanged code is kept, not run again.
    The two answers cost differently. A left-open line builds nothing. A
    criterion becomes a chunk, and where it asks for new code that code gets
    planted edits of its own, which can raise further questions; choose it when
    the behaviour must be guaranteed, not to close the question.
  - Surviving sabotage edits (check 4): an edit no test caught after its kill
    rounds is recorded `survived`. If it cannot change any result the
    specification cares about, set its entry to `equivalent` with a reason;
    otherwise write a test that catches it, commit it as `test(<change>):` and
    set the entry to `test-added`. Commit, then re-run the gate.
  - Coverage (check 2): a criterion no tracked test names, a test naming an id
    the specification does not define (a removed criterion's token left
    behind), or a file that names criteria but that the test command never
    runs. Add, rename or remove the token, then re-run the gate.
  - Tests or integrity: fix the cause the finding names, then re-run the gate.

`/sdd:build` also refuses to start when a run that died mid-chunk left its
merges on the branch, even on a fully ticked plan; it prints the
`git reset --hard` that removes them, for you to run, and lists apart any
commits of your own after that point, which the reset would also discard:
cherry-pick them afterwards. Your own commits alone never cause the refusal.

Run the gate with a long timeout (ten minutes): it runs the test command once
per test file naming a criterion the change added or modified, or one a defect
names. If it is killed
anyway, it first printed the `git checkout -- <paths>` that restores any test
file it was overwriting.

**Configuration changes.** The gate fails a change whose range edits
`.sdd/config.toml` at all (narrowing the test globs would hide a test from it).
Make any config change, such as adding `focused_test_command`, its own commit
before a change's base; once the base exists, only rewriting the branch can put
the edit before it (see Known limits).

**A slow test suite.** The build runs your test command after every merge and
once per planted sabotage edit, often twenty or more per chunk. If the command
takes minutes, set `focused_test_command` in `.sdd/config.toml` to a command
that runs only the test files it is given, with `{files}` where they go:

```toml
focused_test_command = "pytest {files}"
```

The sabotage runs then use it over the change's own test files. Merges,
repairs and the gate, including its per-file probe, still use the whole
`test_command`. An edit only an unrelated test would have noticed is reported
as not caught, so the build may add a test the whole suite did not need; it
never hides a gap. Left empty, nothing changes.

**Leftovers.** Every agent works in a worktree of its own under
`.claude/worktrees/`, and Claude Code keeps one whose agent committed in it,
which is all of them; with a build's output in each they can fill a disk within
one long change. So the workflows clear them as each chunk (or backfilled area)
closes, and the build and backfill skills once more when the workflow ends:
`sddcheck.py clear-worktrees` removes each worktree an sdd agent marked that
git holds clean, and reports any other as `kept`. A worktree of your own is
never touched. Run it by hand only while no build is running. Branches stay
(`sdd/<change>/…`, and the `worktree-…` branch Claude Code made for each
agent): list them with `git branch --list 'sdd/*' 'worktree-*'` and delete
with `git branch -D <branch>` once the change has merged.

## Start from a larger idea

Give `/sdd:run` a document, request or bug list that holds several changes:

```
/sdd:run <path to the document>
```

It reads the specification, the code and the document, and writes a run plan
`docs/sdd/runs/<run>/plan.md`: the changes in build order (name, scope, the part
of the source each covers, what it depends on), the criteria each intends to
add, modify or remove, the assumptions, and what in the document no change
covers. You approve the plan once: that is the first human gate for the whole
run. Then, one change after another, each on a branch stacked on the one
before, it drafts the change as `/sdd:spec` would, has the reviewer cold-check
the edit once, approves it itself (`approved_by: run`) only when the edit stays
within what the plan named (its defects included: the plan's `Defects` column
names, per change, the criteria it may fix as defects, and its `Other tests`
column the old tests it may alter; a change listing any other old test is
yours to approve), and builds and gates it as
`/sdd:build` does. The gate checks only that a note marked `approved_by: run`
lists no old test beyond those its run plan named for it; the label is inside the contract hash, so after a note
is relabelled the gate refuses the change until it is approved again (a change
not yet passed reads `approval-stale`). That a run's defects are ones its
plan named rests on the `sdd:run` skill, not the gate.

It answers a question itself only when the document, the specification or the
existing code settles it, and records every such answer under the change's
`## Assumptions`. It pauses and asks you when two reasonable readings would lead
to different tests, when the answer would modify or remove a criterion the plan
did not name, when it touches security, loss of data or money, or when nothing
written settles it. A pause stops the whole run at that change, whatever the
later changes depend on: criterion numbers are handed out along the stacked
line. All state is files and git, so `/sdd:run <run>` resumes it, in this
session or a new one. At the end it lists each change's branch, phase and
number of assumptions, and the commands that push the branches and open the
pull requests in order; it runs none of them.

`/sdd:spec` given such a document writes the same run plan and asks you to
confirm it, then specs the first change by hand; `/sdd:run <run>` takes over
for the rest.

## Migrate an existing project

A 1.x project (`docs/.sdd-version` is `5`), a 0.x one (below `5`, or none but
`docs/requirements/`, `docs/ws/`, `docs/handoff/` or `docs/plan.md` present), or
a project with code that has never used SDD runs `/sdd:migrate` once, on its own
branch. It writes `.sdd/config.toml` (offering `focused_test_command`, which a
slow suite needs most here) in its own commit; turns each 1.x feature that
passed its gate into an area keeping its criterion ids, so no test is edited,
and each unbuilt one into a draft change, then deletes those 1.x feature
directories, `docs/sdd/features.md` and `docs/sdd/baseline.md` in the same commit, once every criterion
id is checked carried over (a passed feature's `spec.md` would otherwise be a
second copy of the specification, drifting from it; the project's history, the
commit the migration started from, keeps them); reads the code, tests and 0.x
documents to derive criteria for everything else; and shows you the whole
derived specification. Your approval of it is the migration's human gate; it
is recorded as the change `backfill`, one chunk per area. A 1.x feature still
building, built, failed or blocked is split, with your agreement: the criteria
its ticked chunks built (or a test names) become an area the backfill tests,
since no gate passed them, and the rest a draft change. Its 1.x build is given
up. The 0.x documents stay where they are.

`/sdd:backfill` then finishes it: per area a test writer adds the criterion's
token as a comment line to existing tests that already pin it, and writes tests
for the rest; a new test that fails on the existing code is a dispute put to
you (is the code wrong, or the criterion?), and sabotage runs over the area's
source as in a build. It first runs the whole test command where the merges
run, and stops if that fails; it stops too when a merged area's tests leave a
test the area did not change failing, since neither is a question about a
criterion (fix the suite or its environment, then run it again). A disputed
area is rolled back, but its tests stay on the branch
`sdd/backfill/<area>/tests`; after your rulings the next run starts from them
and redoes only what the rulings changed (delete that branch to have the area
written afresh). A dispute you rule a code bug keeps its criterion and its
test, marked as an expected failure and listed in the report, for a later change
to fix. Only when `gate backfill` passes does it write `6` to
`docs/.sdd-version`. (When you agree nothing is left to derive, `/sdd:migrate`
writes the marker itself, but only once the test command and `coverage` are
clean.) Until then the project is *migrating*: `/sdd:status` prints
a `migrating` line with the areas done and left, and only `backfill` may be
named. `/sdd:build backfill` is refused; the backfill is never built as an
ordinary change, and it may not change source code.

## Run the gate in CI

The gate runs your test command and three checks, and exits 0 only on pass:

```
python3 <plugin>/tools/sddcheck.py gate <change>
```

`<plugin>` is the plugin directory (`plugins/sdd` in a checkout of this
repository, or the install directory). Run from the project root on the change's
branch, with `.sdd/config.toml` committed. The gate measures from the change
note's `base:`; a `--base <sha>` may be given, but must name that same commit.
It also checks it is reading an approved change whose contract hash is current,
with a current, fully ticked plan, and briefly overwrites each test file naming
a criterion the change added or modified, or one a defect names (restoring it
byte for byte), to prove
the test command reads it: the command must then fail. It does this one file at
a time, one whole-suite run each, except for the change `backfill`, whose probe
covers every test file naming a derived criterion and is batched as
`verify-all`'s is (below).

On the default branch, or on a schedule, run:

```
python3 <plugin>/tools/sddcheck.py verify-all
```

It checks that every criterion of the specification is named by a test and no
test names an undefined id, and runs that probe over every naming test file,
which is why the gate does not. Here the probe is batched: it
overwrites all of them at once, each with an unparseable line carrying a token
of its own, and runs the test command; when the command fails, each file whose
token appears in its output is proven read and restored. It repeats with the
files not yet proven (many runners stop at the first error) until a round proves
none, then probes those left one at a time as the gate does. How many runs that
takes depends on the runner: one when it reports every unparseable file with its
offending line, one per file plus one when it reports none or stops at the
first error, and never more. The other
subcommands (`status`, `delta`, `contract-hash`, `amendment`, `coverage`,
`test-integrity`, `sabotage`, `unfinished`, `history`, `build-input`,
`clear-worktrees`) are listed by `--help`. `history <change>` prints what the
gate's history check finds in the commits so far and runs no test: `/sdd:build`
asks it before launching, so a merge the gate refuses is found before the
build, not after. `build-input <change>` prints the build workflow's
arguments from disk, so a resume is one launch with nothing put together by
hand. CI runs
checks only; it does not run agents. A command that only lints or type-checks
the test globs would also fail on an overwritten file, so the probe proves a
file is read, not that its tests run (a known limit).

## Components

**Skills**

| Skill | What it does |
|---|---|
| `sdd:spec` | Conversation to an approved change of the specification; writes a run plan for a larger input; sets up a new project |
| `sdd:build` | Builds an approved change: launches the build workflow, writes the report, runs the gate |
| `sdd:run` | Drives the changes of an approved run plan, stacked, pausing only where the ask rule needs you |
| `sdd:status` | Each change's phase, each run's position, the specification's totals, and the next command |
| `sdd:migrate` | Starts the move to marker 6: config, layout of what 1.x or 0.x left, derived specification, approval |
| `sdd:backfill` | Finishes the migration: tests the derived specification, then writes the marker |

**Agents** (used by the workflows and `sdd:run`)

| Agent | What it does |
|---|---|
| `sdd:implementer` | Writes the source for one chunk |
| `sdd:test-writer` | Writes the chunk's tests from the criteria, without the implementation |
| `sdd:saboteur` | Plants behaviour-changing edits and reports which the tests missed |
| `sdd:reviewer` | Reviews the finished change cold; also cold-checks a drafted change in a run |

**Workflows**: `build` (driver for `sdd:build`) and `backfill` (driver for
`sdd:backfill`). **Hook**: a `PreToolUse` write guard.

## The write hook is best-effort

The hook stops either build role from editing the specification or a change
note, an implementer from editing existing tests, and a test writer from
writing outside the test globs, while they work. It fails open: it allows
anything it does not recognise, writes outside the repository root, and Claude
Code skips it when the plugin's data directory cannot be created. The gate's
history check (no test that existed at the base is changed or deleted, apart
from what the change's delta, defects or `## Other tests that change` license)
is what enforces the rule.

## Known limits

- A project in a subdirectory of a larger git repository is not supported.
- Code landed by the review gets no second sabotage pass.
- The history check attributes commits by subject: it trusts that a commit
  starting `test(` is the test writer's.
- A `pass` is not re-checked against later commits; re-run the gate after any.
- After a squash-merge, an earlier change may read `approval-stale` in
  `/sdd:status` once a later change edits the specification. It blocks nothing.
- Amending an earlier change of a stacked line after the next is stacked on it
  is not supported: make the amendment a new change.
- Changes run by hand in parallel: two that touch different areas, each merged
  to the default branch in turn, need nothing. One that must take in another's
  specification edits from the default branch can merge it when the default
  branch's tip descends from the change's `base:`: `amendment` reports the added
  criteria with `additive: true`, the gate then fails only because the contract
  was edited after approval and the plan is stale, and approving again (`base:`
  unmoved) and extending the plan let it pass. The merge fails the gate for
  good when that tip does not descend from the base ("merges <parent>, which
  does not descend from the base": a stacked or squash-merged predecessor, or a
  base made by a set-up commit on the change branch itself), or when the
  merged-in commits edit a test file that existed at the base or
  `.sdd/config.toml`. There the remedy today is a rebase onto the default
  branch, then moving `base:` in the note to the commit it was rebased onto and
  approving again; whether such a merge should be exempt is an open decision.
  Runs avoid all of this by stacking.
- That a run's `## Defects` entries are ones its plan named rests on the
  `sdd:run` skill, not the gate. The gate does fail a note marked
  `approved_by: run` that lists an old test its run plan did not name for it,
  reading the plan as it stood at the change's base, and any run-approved
  change under which a run plan changed.
- Any edit to `.sdd/config.toml` after a change's base fails the gate, adding
  `focused_test_command` included, and inside a backfill the base cannot move
  forward past the derived areas (they are its delta). Set the commands before
  the base (for a migration, in `/sdd:migrate`'s first step); otherwise the
  config edit has to be placed before the base by rewriting the branch.
- A run stops at its first pause, whatever the later changes depend on.
- A chunk planned again after a scoped amendment keeps its earlier code and
  tests on the branch; the chunk appended for it changes them. Its dependants
  are planned again with it, whether or not their interface changed.
- A run plan may change only between two changes. The gate fails a
  run-approved change under which a run plan changed, but it cannot tell who
  made an edit that lies between changes: that it is the operator's rests on
  the skills.
- `verify-all` is not part of the gate; schedule it in CI.
- A backfill annotation line added inside a multi-line string literal is not
  detected: it changes that string.
- The write hook is best-effort, fails open, and allows writes outside the
  repository root.
- Expected-failure markers in a backfill rest on the merge agent's report of
  which markers the area's tests added.
- The batched probe (a backfill's gate, `verify-all`) takes a file's token in
  the output of a failing run as proof that the command reads it. Anything in
  the test command that prints a file's content without failing on it (a `cat`,
  a verbose log, a report-only linter stage, a runner that only warns) gets that
  file accepted when another file fails the round, where the one-at-a-time
  probe would report it. A runner that echoes nothing about the files it cannot load falls
  back to one whole-suite run per file, plus one; `focused_test_command` speeds
  only the sabotage runs.
- A gate failure on coverage is not repaired automatically.
- A re-plan of one chunk during a build cannot change its `Depends on:` line
  (waves are fixed when the build starts), and an additive amendment only
  appends chunks (a scoped one also deletes the chunks it plans again). Only
  a full re-plan (the operator removes `plan.md`) can change the dependencies
  of a chunk that stands.
- A full re-plan discards the earlier sabotage ledger, its open `unspecified`
  entries included: their questions go unasked unless the new build's
  sabotage finds them again.
- A branch built by a version without `land` commits for review findings reads
  as unfinished.
- Test configuration outside the test globs (`conftest.py`, `pyproject.toml`, a
  Makefile target) is not protected by the integrity check.
- The collection probe proves the test command reads each criterion-naming
  file, not that it runs the tests in it: a lint or type-check step over the
  test globs would also fail on the overwritten file.
- Launching the workflows by name from an installed plugin, driving a run, and
  migrating a real project are verified by the manual proof runs in
  `CONTRIBUTING.md`.

## This repository

This repository does not run sdd on itself. Its `docs/.sdd-version` is `6` and
its specification has no areas (`docs/sdd/spec/README.md`), but it has no
`.sdd/config.toml`, so `sddcheck.py` refuses it and the write hook allows
everything here. The plugin's behaviour is pinned by `tests/`, which contain
AC-shaped strings (`AC-p-1`, `AC-pricing-1` and the like) as test data: if a
config were ever added, `coverage` would read them as dangling ids.

## Pointers

- [`CONTRIBUTING.md`](CONTRIBUTING.md): tests, commit gate, proof runs.
- [`plugins/sdd/CHANGELOG.md`](plugins/sdd/CHANGELOG.md): what changed, with a
  1.x to 2.0 table. 1.x is at the git tag `v1.2.0`, 0.x at `v0.2.0-final`.
- [`LICENSE`](LICENSE): MIT.
