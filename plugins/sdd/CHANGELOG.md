# Changelog

This file ships with the `sdd` plugin (it lives under `plugins/sdd/`, the
plugin's source root, so a consumer's install delivers it). All notable
changes to the plugin are listed here. Versions follow semver as read from
`plugins/sdd/.claude-plugin/plugin.json`.

## 2.1.1

- **Manifest.** The author carries an email address, in the plugin manifest and
  the marketplace entry. No behaviour change.

## 2.1.0

From the first long runs on a real project with a slow suite. No layout change;
nothing to migrate.

- **Resuming a build is one launch.** `sddcheck.py build-input <change>` prints
  the workflow's arguments from disk (base, head, contract, ledger, the
  config's commands, the plan's chunks with their ticks, and `amend` for an
  additive amendment). `/sdd:build` passes them whole; nothing is put together
  by hand.
- **History findings before the build, not after.** `sddcheck.py history
  <change>` prints what the gate's history check finds in the commits so far
  and runs no test. `/sdd:build` asks it before launching, so a merge whose
  parent does not descend from the base (a draft written ahead and merged with
  the change before it) stops the build at once.
- **Licensing one more old test keeps the plan.** A path added under
  `## Other tests that change` is an additive amendment: the plan and its
  finished chunks stand. Taking a path off the list still re-plans.
- **Settled questions leave the ledger at once.** When the contract opens a
  left-open line, a resumed build first asks which open `unspecified` entries
  it releases and records them, before any chunk. A build that blocks again
  no longer reports them as open. Entries a new criterion decides are still
  ruled on after the last chunk, when the code they need exists.
- **A blocked chunk no longer stops the build.** The chunk is rewound and
  parked, the chunks that do not depend on it are built, and the build then
  returns `blocked` with every parked chunk, so one amendment answers them
  all. Before, a long build met its second block only after the first had
  been answered and the build resumed, hours later. A dead agent or a failed
  rewind still stops at once.
- **An amendment costs only the chunks it touches.** Before, any amendment
  that was not purely additive re-planned the whole change and discarded
  every chunk built. Now `amendment` works out which criteria changed, and
  only the chunks naming them (and the chunks depending on those) are
  planned again, in the same `amend plan` commit; every other finished chunk
  keeps its tick and its sabotage entries, and nobody is asked. A full
  re-plan remains for a removed left-open line, a withdrawn old-test
  licence, a criterion withdrawn after its chunk was built, or an amendment
  touching every finished chunk; a run now pauses there and does not answer
  yes by itself.
- **A run plan changes only between two changes.** The gate fails a
  run-approved change under which a run plan changed. Amending an approved
  run plan is the operator's, once the last change has passed and before the
  next one branches.
- **A run may approve a change that alters old tests the plan named.** A run
  plan's table takes an optional `Other tests` column: per change, the old
  tests naming no criterion it may list under `## Other tests that change`.
  The gate accepts a run's approval of those paths and no other, reading the
  plan as it stood at the change's base. Before, any such change stopped the
  run for the operator.
- **A plan can ask for your go-ahead, once.** Nothing in a build can pause, so
  a plan that said a step "waits for the operator" promised what no agent
  kept. The planner now lists what a chunk needs that only you can allow (a
  download no project file declares, a paid service, a credential), and the
  build blocks as `go-ahead` right after the plan commit. Building again is
  the go-ahead. Ordinary declared dependencies are not asked about.
- **No gate run on a blocked build.** A blocked build cannot pass, and the
  gate ran the whole test command to say so. The report now says
  `Not run: the build blocked.` under `## Gate`.
- **The gate's probe is batched for every change.** It ran the whole test
  command once per probed test file, which took a slow suite's gate past two
  hours. It now overwrites them together and reads each file's token in the
  failing run's output, as `verify-all` and the backfill's gate already did,
  then probes one at a time only what that did not prove. The batch's known
  limit now applies to every gate: a file whose content the test command only
  prints, without failing on it, is accepted when another file fails the round.
- **Questions are shown as each chunk closes.** An `unspecified` entry used to
  reach you only in the final report, hours after it was found. The workflow's
  progress now names each one, with its question, when its chunk closes, and
  `sddcheck.py status` prints a `question` line for each from the ledger, also
  while the change is still `building`. The specification is still amended
  only once the build has returned.
- **A relaunch that builds nothing is not reviewed again.** `build-input`
  gives `reviewed`: the head of the last report of a finished build, while
  nothing outside `docs/sdd/` has changed since. A run that then merges
  nothing (it records what a new left-open line releases, say) keeps that
  review, and the report carries it over. Any chunk or kill test the run
  lands brings the review back.
- **Crashed sabotage edits are in the ledger.** An edit that crashed the suite
  before any test ran was only counted. It is now an entry with the outcome
  `crashed`, its chunk and its behaviour, so the report says what went
  unjudged. The gate lists these and fails on none, but a ticked chunk whose
  every entry crashed fails check 4. Entry ids now count every planted edit.

## 2.0.0 (breaking)

SDD keeps one system specification under `docs/sdd/spec/`, describing the
system as it stands, one file per area. A feature, alteration, removal or bug
fix becomes a *change*: an edit to that specification on its own branch plus a
short note. The build's contract is the difference the edit makes, computed
from git; no criterion text is copied anywhere. A new `/sdd:run` drives several
changes after one approval of a run plan. The last 1.x commit is tagged
`v1.2.0`.

**Breaking.** Layout marker `6`. Once 2.0 is installed, `/sdd:build` and every
`sddcheck.py` subcommand refuse a marker-5 project (`marker 5: run
sdd:migrate`). While a migration is under way (the marker still below 6, or
none, with the laid-out specification or the backfill note committed) the tool
reads the project, but only the change `backfill` may be named. The marker
becomes `6` when `gate backfill` passes, or, when the operator agrees nothing is
left to derive, when `/sdd:migrate` finds the test command and `coverage` clean
and writes it itself.

**Upgrading from 1.2.0**, in this order:

1. **Decide about each 1.x feature in flight.** Under 2.0 neither `/sdd:build`
   nor the gate reads a marker-5 project, so a feature that is `building`,
   `built`, `fail` or `blocked` cannot be finished after the upgrade. Either
   finish it on 1.2.0 first (install the plugin from the tag `v1.2.0`, or keep
   the installed version and do not update), or let `/sdd:migrate` split it:
   the criteria its ticked chunks built become an area the backfill tests, the
   rest a draft change, and its 1.x build is given up. Commit any spec
   amendment first; the migration needs a clean tree. Draft and
   approved-but-unbuilt features become draft changes.
2. **Upgrade** the plugin to 2.0.0 and restart the session.
3. **Run `/sdd:migrate`** on its own branch. It commits the config first (offer
   `focused_test_command` here if the suite is slow), lays out passed features
   as areas keeping their ids and unbuilt ones as draft changes, then deletes
   those `docs/sdd/<feature>/` directories and `docs/sdd/features.md` in the
   same commit, with `docs/sdd/baseline.md` (the commit before it, and the
   project's history, keep them; 0.x documents stay), derives criteria for the rest and takes your approval
   of them as the change `backfill`.
4. **Run `/sdd:backfill`**, settling each dispute and unspecified entry it puts
   to you, until `gate backfill` passes and it writes marker `6`. Merge that
   branch before starting changes.
5. **Change CI.** `gate <feature> --base <sha>` becomes `gate <change>`, run on
   the change's branch; `--base` may be left out, and is refused unless it names
   the change note's `base:`. Add `verify-all` as a scheduled check on the
   default branch: it probes every test file naming a criterion, which the gate
   no longer does.

| 1.x | 2.0 |
|---|---|
| feature, `docs/sdd/<feature>/` | change, `docs/sdd/changes/<change>/` |
| `spec.md` (criteria `AC-<feature>-<n>`, `## Behaviour that changes`) | area files `docs/sdd/spec/<area>.md` (criteria `AC-<area>-<n>`) plus `change.md` (intent, non-goals, assumptions, defects, other tests that change; no criteria) |
| `spec_sha256` of the spec | `contract_sha256` of the delta, the base's full sha, the note's `approved_by` and its body |
| `docs/sdd/features.md` | run plan `docs/sdd/runs/<run>/plan.md`, driven by `/sdd:run` |
| `workflows/baseline.js`, the optional baseline of `migrate` | `workflows/backfill.js` and the `/sdd:backfill` skill: the migration names or writes a test for every derived criterion |
| phases `no-spec`, `spec-draft`, `spec-approved`, `plan-stale`, `building`, `built`, `pass`, `fail`, `blocked` | `draft`, `approval-stale` (new), `approved`, `plan-stale`, `building`, `built`, `pass`, `fail`, `blocked`; a change with no note is not listed |
| subcommands `spec-hash`, `ac-coverage` | `contract-hash`, `delta`, `amendment`, `coverage`, `verify-all` |
| four skills | six: `spec`, `build`, `run`, `status`, `migrate`, `backfill` |

- **Skills.** `spec` edits the specification and writes the note, approving on
  the operator's yes by writing the contract hash; amending starts by setting
  the note back to draft. `build` refuses a stale approval, extends the plan for
  an amendment that only adds, and writes `## Unspecified behaviour` in the
  report. `run` (new) plans, approves once, then drafts, cold-checks,
  self-approves within the plan, builds and gates each change on stacked
  branches, pausing under an ask rule. `status` adds runs, the specification's
  totals and a `migrating` line. `migrate` lays out 1.x and 0.x, derives the
  rest and takes the operator's approval as the change `backfill`; `backfill`
  (new, split from `migrate` to keep each skill within its line cap) tests it
  and writes the marker. Skills may now run to 160 lines (1.x: 120).
- **Gate.** Check 2 covers the whole specification with a static scan, finds
  dangling tokens, and probes only files naming criteria the change added or
  modified or a defect names; `verify-all` probes every naming file for CI.
  `verify-all`, and `gate backfill` (over every test file naming a derived
  criterion), batch the probe: all files overwritten at once, each with its own
  token, a file proven read when a failing run prints its token, the rest
  probed one at a time. The number of whole-suite runs depends on the runner:
  one when it reports every unparseable file with its offending line, one per
  file plus one when it reports none or stops at the first.
  Check 3 licenses changes to an existing test from the delta (a test naming a
  modified or removed criterion, or one a defect names, or one listed under
  `## Other tests that change`); refuses a merge with a parent not descending
  from the base and an octopus merge, and judges merges three-way per test
  path; refuses any change to `.sdd/config.toml` in the range once it existed at
  the base; checks criterion ids against `next:`; gives the change `backfill`
  alone a licence for comment lines naming criteria, and forbids it source
  changes; and forbids a change that only adds or removes left-open lines from
  changing source or test files. Check 4 also fails on `unspecified` entries.
  A note `approved_by: run` may not list `## Other tests that change`; the
  label is inside the contract hash, so after relabelling the gate refuses the
  change until it is approved again; a change not yet passed reads
  `approval-stale`.
- **Sabotage.** A survivor may be ruled `unspecified`: it changes something
  observable that the specification neither requires nor releases. It carries
  a question, is answered through `/sdd:spec` with a criterion or a
  `## Left open on purpose` line, and is re-classified by the next build.
  The planted edits no test caught are killed together: one test writer adds
  a test for each, one merge brings them in, and one saboteur plants each edit
  again, a round at a time, so a chunk or area costs a few whole-suite runs
  for its kill tests where a run per edit cost three each. A sabotage step
  whose test command fails before any edit is planted is run once more before
  it blocks: the merge before it passed on the same tree, so one flaky test
  no longer rewinds a whole chunk or area.
  A chunk's edits are planted only in the code it added or changed, not in
  the rest of a file it touched, and an implementer whose chunk the code
  already satisfies commits nothing, so a criterion that pins existing
  behaviour is checked through its tests alone. Both keep an amendment from
  raising questions about code it never wrote. A kill test or a review
  finding's test is written from an older tree than the change branch; it now
  lists the paths taken there since (names only) and creates no file at one,
  where a reused name was a merge conflict that blocked the run.
- **Backfill.** The workflow runs the whole test command before its first
  area, in the checkout its merges use, and blocks (`suite`) if it fails. After
  a merge, a failing test in a file the area's merges did not change blocks the
  run the same way; only the area's own failing tests are disputes. A suite
  that a local file or a sandbox breaks no longer rolls back every area in turn.
  A disputed area's tests branch is kept, and the next run's test writer starts
  from it, redoing only what the operator's rulings changed, instead of writing
  the whole area again; a branch the merge's integrity check refused is deleted.
- **Worktrees.** Agent worktrees no longer pile up. Each agent works in its
  own, Claude Code keeps every one an agent committed in, and with build output
  in each a single long change could fill a disk. A new
  `sddcheck.py clear-worktrees` removes the worktrees under `.claude/worktrees/`
  that an sdd agent marked and git holds clean (branches stay; a dirty or
  unmarked one is left). The workflows run it as each chunk or backfilled area
  closes, and the build and backfill skills when the workflow ends.
- **Phase.** A passed change is judged at its report's head, and only while
  its note is still approved with the same hash, so a change stacked on it
  leaves it `pass`. `unfinished` reports a dead run's work on a fully ticked
  plan too.
- **Hook.** Both build roles are also kept out of `docs/sdd/spec/` and every
  `change.md`.

## 1.2.0 — 2026-12-05

- New optional `focused_test_command` in `.sdd/config.toml`, for projects whose
  whole test command is slow: a command with a `{files}` placeholder that runs
  only the test files it is given (for example `pytest {files}`). The sabotage
  runs of `/sdd:build` use it over the feature's own test files. Merges,
  repairs and the gate still run `test_command`. Empty or absent: no change.

## 1.1.0 — 2026-12-05

- `/sdd:spec` splits an idea or document that holds several features before
  writing any spec: it proposes the features in build order, asks the operator
  to confirm the list, records it in `docs/sdd/features.md` (feature, scope,
  the part of the source it covers, dependencies) and then specs one feature.
- `/sdd:status` lists mapped features that have no spec yet.
- `/sdd:migrate` asks before changing a project test or instruction file that
  pins the old marker.

## 1.0.0 — 2026-12-04 (breaking)

SDD is rewritten in place around a two-command cycle: `/sdd:spec` to an approved
spec, `/sdd:build` to an unattended build whose tests are written independently
of the implementation and checked by planted breakage. The 0.x version remains
at the git tag `v0.2.0-final`.

**Breaking.** The ten 0.x skills are removed with no redirect stubs. 0.x
artifacts are not converted: `/sdd:migrate` writes `.sdd/config.toml`, drafts a
spec for each cycle in flight and sets the marker to `5`, leaving the old
documents where they are.

| 0.x skill | 1.0 |
|---|---|
| `research`, `requirements`, `specs` | `spec` |
| `plan`, `implement`, `verify`, `replan`, `review`, `orchestrate` | `build` |
| `migrate` | `migrate`, rewritten: one-way to marker `5` from any older marker |
| (new) | `status`: each feature's phase and next command |

- **Agents**: `chunk-verifier` and `red-team` are removed; `reviewer` is
  rewritten. New: `implementer`, `test-writer`, `saboteur`. No agent sets a
  `model`.
- **Workflows and hook**: `workflows/build.js` is the build driver;
  `workflows/baseline.js` is the optional sabotage baseline of `migrate`;
  `hooks/write_guard.py` is a best-effort `PreToolUse` guard on test writes.
- **Gate**: `tools/sddcheck.py` runs four checks: the test command passes,
  every `AC-<feature>-<n>` is named by a test the test command runs, no
  existing test is weakened, no sabotage edit survives. It reads only an
  approved spec with a current, fully ticked plan, and refuses a project that
  is not its repository's root.
- **Removed tools**: `gc.py`, `skill-lint.py`, `telemetry.py`, `eval.py`,
  `scope-check-selftest.py` and the tool fixtures. `sddcheck.py` is the only
  tool.
- **Removed concepts**: workstreams, the per-stage gates, telemetry, drift
  sweeps, staleness chains, traceability tables and markers `1` to `4` as
  working layouts.
- **Layout**: marker `docs/.sdd-version` = `5`; `.sdd/config.toml`;
  `docs/sdd/<feature>/{spec.md, plan.md, sabotage.json, report.md}`.
- **Requirements**: Python 3.11+ for the gate script; Claude Code with the
  Workflow tool enabled. `sdd:build` never pushes and never opens a pull request.

## 0.2.0 — 2026-09-22 (pipeline-observability)

Changes a consumer repository will notice when it updates:

- **Two new `fail`-severity drift-sweep rules** in `plugins/sdd/tools/gc.py`:
  `self-matching-grep` (a counting `grep` whose quoted pattern matches its own
  line while the file is among its operands) and `qimpl-malformed` (under
  marker `4`, a bare `Q-IMPL-NNN` reference with no bare definition). Neither
  is auto-fixable. A corpus with pre-existing instances fails its commit gate
  until they are repaired — by fencing the criterion, excluding the file by
  path, or giving the reference its workstream segment. This repository needed
  forty such repairs in its own requirements.
- **Two new `warn`-severity rules**, folded per file: `literal-anchor` (a
  `file.md:line` citation on an unfenced line of a spec or requirement) and
  `dead-path-citation` (an inline-code path that resolves neither at the
  corpus root nor under `plugins/sdd/`). They never change the exit status.
- **`telemetry.py append`**: the orchestrator writes gate records through a
  validating subcommand; `TELEMETRY: rec <n>` renders only on its exit 0.
  `migrate` gains the `flat-cg` shape for schema-less records.
- **Review routing**: `APPROVE_WITH_FIXES` is fix-then-proceed with no
  re-review unless the operator opts in; the fix-loop cap counts consecutive
  consumed `REJECT`s; a manual intervention is followed by a `post-manual`
  review; a read-only leaf that mutates git state has its verdict voided.
- **One review report grammar** for both producers (`skills/review/SKILL.md`
  and `agents/reviewer.md`), with three disjoint verdict predicates; the gate
  consumes a report whose tiers disagree with its token as malformed.
- `skill-lint.py`: fifteen `REQUIRED` rows and one `FORBIDDEN` row pin the
  above; the rule-table population is asserted by a three-way equality
  (`--print-population` == code tables == `docs/spec/two-root-linter.md` §6).
- The `.claude/` directory is excluded from the hygiene hooks in
  `.pre-commit-config.yaml`.

## 0.1.0 — 2026-09-21

Initial marketplace release (see `docs/ws/marketplace/`).
