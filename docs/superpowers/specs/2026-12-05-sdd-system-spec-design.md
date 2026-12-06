# SDD 2.0: one system specification, and a run that drives the cycle

Status: approved by the operator on 2026-12-05; amended during implementation
in §7.3, §7.5, §7.6 and §7.7, and §5's skill line cap raised to 150 on
2026-12-06 (all listed in §13). Date: 2026-12-05.
Builds on the 1.0 design (`2026-12-04-sdd-rewrite-design.md`), which stays the
authority for everything this document does not change.

## 1. Intent

SDD 1.x is spec driven, but its specs are layered: each feature has its own
spec, a later feature may override an earlier one, and nothing keeps an
earlier spec true. Reading what the system does today means reading every
spec in order. And the operator drives the cycle by hand: one command per
spec, one per build, one feature at a time.

2.0 changes two things.

1. **One system specification is the only specification.** It describes the
   system as it stands, by area. A feature, change request or bug becomes a
   *change*: an edit to that specification on a branch. The build's contract
   is the difference the edit makes. Nothing is copied, so nothing drifts.
2. **A run drives the whole cycle.** Given a document, a request or a bug, it
   plans the changes, takes one approval for that plan, then specs, builds and
   gates each change in turn, stopping only when a question is not safely
   answerable without the operator.

The operator's words for why: one source of truth, no copying; a
specification that can be circulated; one that gets more solid with every
iteration, with ambiguities removed; and nothing in the system that is not in
the specification.

## 2. Goals

- G1. The system specification under `docs/sdd/spec/` is complete and current
  on every commit of the default branch: every behaviour the project promises
  is a criterion there, and every criterion is named by a test that runs.
- G2. A change is expressed only as a diff to the system specification plus a
  short change note. No criterion text exists in a second place.
- G3. Which existing tests a change may alter is derived from the diff, not
  declared by hand.
- G4. One command takes a document through plan, specs, builds and gates with
  one planned approval, and makes every decision it took on the operator's
  behalf visible.
- G5. The two human gates remain: approval of what will change (now the run
  plan, or a single change in manual use), and the pull request.
- G6. An existing project reaches the new layout through `sdd:migrate`, and is
  migrated only when every derived criterion is named by a passing test.
- G7. Behaviour the tests cannot distinguish because the specification is
  silent is surfaced as a gap in the specification, not waved through.

## 3. Non-goals

- Separate research or requirements documents, or a review stage per
  document. Research and requirements thinking happen in the spec
  conversation, as in 1.x.
- An export of the specification to PDF, a site or one compiled file. The
  area files and their index are ordinary Markdown and are what is circulated.
- Pushing, opening pull requests or merging. The run and the build never do.
- Parallel builds of several changes. A run builds changes one after another
  on stacked branches.
- Proving that code has no behaviour outside the specification. G7 narrows the
  gap through sabotage; it is not a proof.

## 4. Anti-goals: failure even if it works

- A1. A criterion's text stored in two places, or a step that copies criteria
  from one file to another.
- A2. A run that approves on the operator's behalf something the ask rule
  (§7.7) says to ask about, or that hides a decision it made.
- A3. A gate that can be passed by editing an existing test outside what the
  diff licenses.
- A4. A migration that marks a project migrated while a criterion has no
  passing test.
- A5. The 0.x document chain coming back under new names: budgets, turn
  limits, review loops over documents.
- A6. A status recorded by hand that can disagree with the files and git.

## 5. Constraints

- Everything in 1.0 §5 still holds (Claude Code workflows, worktree agents,
  hooks failing open, standard library only for `sddcheck.py`, Python 3.11+).
- A workflow runs in the background and cannot ask the operator anything. So
  the run is a skill in the main session that launches workflows; it is not
  itself a workflow.
- The project's test command may be slow. 1.2's `focused_test_command` stays,
  and nothing in 2.0 may add a whole-suite run per criterion or per test file
  across the whole specification (§7.5).
- Plugin conventions stay: four agent files with the same frontmatter rules,
  skills at most 150 lines (120 when approved) with no `references/`, British spelling.
- Version 2.0.0, layout marker `6`. Breaking. The last 1.x commit is tagged
  `v1.2.0` before work starts.

## 6. Approaches considered

1. **A generated view.** Keep per-feature specs; compile them into one
   read-only document. Cheap, but the truth stays layered and the view is
   only as good as the tool's reading of every override.
2. **A system spec that feature specs are folded into.** Each feature spec
   states additions, changes and removals; the build copies them in after the
   gate. Criteria live in two places and the fold-in is a step that can drift.
3. **The system spec is the only spec; a change is a diff to it.** Chosen by
   the operator on 2026-12-05. One source of truth, git as the change
   history, and the licence to alter existing tests derived from the diff.
   The cost is a rework of the gate script and the build's inputs.

## 7. Design

### 7.1 Vocabulary

- **Area**: one file of the system specification; a part of the system a
  reader would look up by name (`pricing`, `auth`).
- **Criterion**: one numbered, testable statement in an area.
- **Change**: one unit of work with its own branch, change note, plan, build
  and report. It replaces 1.x's "feature". A change may be a new feature, an
  alteration, a removal or a defect fix.
- **Delta**: the criteria a change adds, modifies or removes, computed from
  git.
- **Run**: several changes planned from one input and driven in order.

### 7.2 Artifacts

```
docs/.sdd-version                      6
.sdd/config.toml                       as 1.2
docs/sdd/spec/README.md                index: one line per area
docs/sdd/spec/<area>.md                the system specification
docs/sdd/changes/<change>/change.md    the change note
docs/sdd/changes/<change>/plan.md      chunks, as 1.x
docs/sdd/changes/<change>/sabotage.json
docs/sdd/changes/<change>/report.md
docs/sdd/runs/<run>/plan.md            the run plan
```

Area, change and run names match `[a-z0-9]+(-[a-z0-9]+)*`.

**Area file.** Frontmatter `area: <area>` and `next: <n>`, the next unused
criterion number. Sections:

- `## Purpose`: a few lines on what the area is for.
- `## Criteria`: list items beginning `**AC-<area>-<n>**`, each a behaviour
  observable from outside the code with at least one concrete input and its
  expected result (the 1.x rule, unchanged).
- `## Left open on purpose` (optional): aspects the project deliberately does
  not pin, each one line, for example "the wording of error messages". This
  is how silence is made explicit (G7).
- Any other section the area needs (terms, notes).

A criterion number is never reused. Adding a criterion uses `next` and
increments it; the checker refuses a new id below the base's `next`, and a
`next` not above every id in the file.

**Change note** (`change.md`). Frontmatter:

- `change: <change>`
- `status: draft | approved`
- `base: <sha>`: the commit the change branch started from
- `contract_sha256: <hex>`: written at approval (§7.4)
- `approved_by: operator | run`

Sections: `## Intent`, `## Non-goals`, `## Assumptions` (each decision taken
without asking, with what it rests on; `None.` if none), `## Defects` (§7.3;
`None.` if none), `## Other tests that change` (§7.5; `None.` if none), and
any notes the build will need. It holds no criterion text.

**Run plan** (`runs/<run>/plan.md`). Frontmatter `run:`, `status: draft |
approved`, `base:`. Then the source's path, a table of changes in build order
(`| Change | Scope | Source | Depends on |`), and under a heading per change
the criteria it intends to add, modify or remove, one line each in plain
words (ids for existing criteria; areas for new ones), the run's assumptions,
and whatever in the source no change covers. It holds no status per change:
that is read from disk. It supersedes 1.1's `docs/sdd/features.md`.

`plan.md`, `sabotage.json` and `report.md` keep their 1.x formats, except
that `plan.md` records `contract_sha256:` where it recorded `spec_sha256:`,
chunk `AC:` lines name area ids, and the ledger gains one outcome (§7.6).

### 7.3 The contract of a change

`sddcheck.py delta <change>` compares the criteria of every area file at the
change's `base` with those at `HEAD`:

- **added**: an id at `HEAD` that the base lacks;
- **modified**: an id in both whose text differs after whitespace is
  normalised;
- **removed**: an id the base has and `HEAD` lacks.

It also reports each line added to or removed from an area's `## Left open on
purpose`, since such a line changes what the tests are held to. It prints all
of this as JSON with the texts. Other prose in an area file (`## Purpose`,
notes) is not part of the delta and may be edited by an ordinary `docs:`
commit. The **contract** is that delta plus the change note's `## Defects`. A defect names an existing criterion the code
violates and gives the input that shows it; it needs a new failing test and a
code fix, and changes no criterion. A change with an empty delta and no
defects is refused; one that only adds a `## Left open on purpose` line is a
valid change.

`contract_sha256` is the SHA-256 of the canonical delta JSON, then the full
sha of the note's `base:`, then the note's `approved_by` (`operator` or `run`;
`contract-hash` refuses a note with any other value or none, so approval
writes the label before it computes the hash), then the change note with its
frontmatter removed, each separated by a newline. The base is in the hash
because every check measures from it: moving it forward would otherwise narrow
what the gate inspects without disturbing the approval. The label is in it
because it decides what the gate allows: a run may not approve a change
listing other tests to change. Approval writes it. Any later edit
to a criterion, to the note or to its base or label makes the recorded hash wrong: `sdd:build` and
the gate then refuse until the change is approved again, and a `plan.md`
carrying the old hash is stale. This replaces 1.x's convention that the skill
resets `status:` by hand.

A change branch that takes in another change's edits to the specification
has a different delta against its recorded base. When the default branch's tip
descends from the change's `base:`, a merge of it is fine: the criteria it
brings are added to the delta (`amendment` reports them, `additive: true`), the
gate fails only on the stale approval and plan, and approving again (base
unmoved) and extending the plan let it pass. The merge fails check 3 (§7.5)
for good when that tip does not descend from the base (a stacked or
squash-merged predecessor, or a base made by a set-up commit on the change
branch itself: a parent that does not descend from the base), or when the
merged-in commits edit a test file that existed at the base or
`.sdd/config.toml`. There, as built, the change can take the edits in only by
a rebase onto the default branch, then moving `base:` and approving again;
whether to exempt such a merge is an open decision. Changes in different areas
need nothing; stacked runs avoid the rest; it is a known limit for hand-run
parallel changes.

### 7.4 Skills (five)

- **`sdd:spec`**: intake and the spec conversation for one change. On the
  change's branch it edits the area files (creating an area and its index
  line when needed), writes `change.md`, and on the operator's clear yes sets
  `status: approved`, `approved_by: operator`, writes `contract_sha256` and
  commits. Given an input that holds several changes it writes the run plan
  first and asks the operator to confirm it, as 1.1 does with the feature
  map. For a defect it decides with the operator which case applies: the code
  violates a criterion (a `## Defects` entry), or the specification is silent
  or wrong (a delta). It still sets up a project that has no source code
  yet. A project that has code (a tracked file matches the source globs it
  would write) but has never used sdd is pointed to `sdd:migrate`, which
  takes it through derive and backfill (§8.2): the specification must cover
  what already exists before changes are made against it.
- **`sdd:build`**: as 1.x, with the contract in place of the spec: refuses
  unless the change is approved and its hash matches; launches the build
  workflow; writes the report; runs the gate. Never pushes.
- **`sdd:run`**: new (§7.7).
- **`sdd:status`**: each change's phase from disk, each run's position, and
  the specification's totals (areas, criteria).
- **`sdd:migrate`**: to marker 6 (§8).

### 7.5 The gate

`sddcheck.py gate <change>` keeps the four checks and their order. What
changes:

1. **Tests.** Unchanged: the project's test command exits 0.
2. **Coverage.** Every criterion in the whole specification at `HEAD` is
   named by a tracked test file (a static scan). No test file names an id the
   specification lacks (a removed criterion's token left behind is a
   finding). The collection probe, which costs one whole-suite run per file,
   runs only on files naming a criterion this change added or modified.
   `sddcheck.py verify-all` probes every naming file, for a scheduled or CI
   run; the gate does not.
3. **Integrity.** A test file that existed at the base may be modified or
   deleted only by a test-writer commit, and only if at the base it named at
   least one criterion the delta modifies or removes or a `## Defects` entry
   names (a test may have been asserting the faulty behaviour, or be marked
   as an expected failure by a migration), or its path is listed
   under the change note's `## Other tests that change`. That section exists
   for an old test that names no criterion; it is part of the hashed
   contract, and a run may never approve a change that uses it. The 1.x
   ownership rule for tests the implementer added is unchanged. The
   criteria, the left-open lines and the change note may not change after
   approval (the hash), and neither role may edit them. The id rules of §7.2
   are checked here. One more licence exists, for the change named `backfill`
   only (§8.3): a `test(backfill):` commit may change an existing test file
   if the change deletes no line and every line it adds holds nothing but a
   line-comment marker (`#`, `//`, `--`, `;` or `%`) followed by criterion
   tokens separated by spaces or commas. Block-comment markers and
   preprocessor lines therefore never qualify. The checker enforces that
   shape. One known gap remains: such a line added inside a multi-line string
   literal changes that string.
   Two further rules close routes around the check: a merge commit in the
   range with a parent that does not descend from the base is a finding (it
   could carry an old version of a test in unseen), and `.sdd/config.toml`,
   where it existed at the base, may not change in the range (narrowing the
   test globs would take a test out of the check's sight).
4. **Sabotage.** Unchanged, plus: no entry left `unspecified` (§7.6).

The approved-state checks become: `status: approved`, `contract_sha256`
matches, `plan.md` current and fully ticked.

Other subcommands: `status`, `delta`, `contract-hash`, `coverage`,
`test-integrity`, `sabotage`, `gate`, `unfinished`, `verify-all`. Each still
refuses a project that is not its repository's root.

### 7.6 The build workflow

The 1.x flow stands. Differences:

- The planner, implementer and test writer are given the contract: added and
  modified criteria with their text, removed ids, and defects. The test
  writer works from criteria text only, as before, and names area ids.
- For a modified or removed criterion the test writer changes or deletes the
  existing tests that name it; that is the licence of check 3.
- **Unspecified behaviour.** The classifier that rules on a sabotage survivor
  gains a third answer. `equivalent`: the edit changes nothing observable, or
  only something an area's `## Left open on purpose` names. `unspecified`:
  the edit changes something a caller could observe, and the specification
  neither requires nor releases it. Otherwise a kill test is written, as now.
  An `unspecified` entry is recorded and the build continues; the gate fails
  on it and the report lists it under `## Unspecified behaviour` with the
  question it poses. It is settled by amending the specification: a new
  criterion, or a line under `## Left open on purpose`.
- **A chunk that changes no source.** A criterion reworded to remove an
  ambiguity, or one added for behaviour the code already has, gives a chunk
  whose diff holds tests only. 1.x blocks there because the saboteur has
  nothing to plant in. In 2.0 the saboteur then plants in the source files
  the chunk's `Paths:` line names, restricted to the behaviour the chunk's
  criteria describe, and the ledger gets its entries as usual.
- **Nothing to build.** A change whose contract holds only `## Left open on
  purpose` lines gets a plan with no chunks; the workflow builds nothing and
  the gate accepts the empty plan and an empty sabotage ledger for it, and for
  no other contract.
- **Additive amendment.** When an approved change is amended and the new
  delta differs from the planned one (the delta at the newest commit that
  wrote the plan's `contract_sha256`: its `plan` or latest `amend plan`
  commit) only by added criteria or added
  `## Left open on purpose` lines, `sdd:build` does not re-plan: a planning
  agent appends chunks for the added criteria, `plan.md` takes the new hash,
  finished chunks and the sabotage ledger are kept, and `unspecified` entries
  the amendment settles are re-classified. Any other amendment re-plans, as
  1.x does.

### 7.7 The run

`sdd:run <input>` works in the main session.

1. **Plan.** Read the specification, the code and the input. Write the run
   plan (§7.2). Ask only what the ask rule requires. Show the plan and take
   the operator's approval: this is the first human gate for the whole run.
   Commit it on a branch named after the run.
2. **For each change, in plan order**, each only after the one before it has
   reached `pass`:
   1. Branch from the tip of the last change that passed (the run's branch
      for the first). Changes are stacked in one line.
   2. Draft the change as `sdd:spec` would, answering under the ask rule and
      recording every answer under `## Assumptions`.
   3. One cold check: the reviewer agent reads the delta and the note against
      the specification and reports criteria no test could fail on,
      contradictions with other criteria, and edits outside the plan. One
      pass; findings are fixed once and not re-reviewed.
   4. Approve as `approved_by: run` only if all hold: the delta modifies or
      removes only criteria the plan named for this change and adds only in
      areas the plan named; it adds no `## Left open on purpose` line the
      plan did not name; no question under the ask rule is open; the cold
      check's findings are resolved without changing what the plan intended;
      `## Other tests that change` is `None.`. Otherwise pause. (Amended in
      implementation: every `## Defects` entry must also name a criterion the
      run plan's `Defects` column named for that change, since a defect
      licenses changing tests; and the gate fails a note `approved_by: run`
      whose `## Other tests that change` is not `None.`.)
   5. Build and gate, as `sdd:build`.
   6. On `blocked`: a `spec` question is put to the ask rule (answer, amend,
      approve again, resume, or pause); `attempts` and `agent-died` are
      retried once, then pause; `integrity` pauses. On `fail` with
      `unspecified` entries: each is put to the ask rule.

A pause stops the whole run at that change, whatever the later changes depend
on (the operator's decision, 2026-12-05). Changes are stacked in one line and
criterion numbers are handed out along it, so a change that went past a paused
one could mint the same id for a different criterion. The run resumes at the
paused change when the operator answers.

3. **End.** List each change's branch, phase, assumptions count and the
   commands that push the branches and open the pull requests in order.
   Nothing is pushed.

**The ask rule.** The run may answer a question itself only when the answer
is determined by the input document, the specification, or how the existing
code already behaves. It must pause and ask when any of these holds:

- two reasonable readings would lead to different tests;
- the answer would modify or remove a criterion the plan did not name;
- it touches security, loss of data or money;
- nothing written settles it.

**Pausing** means: stop before the step, say what is needed and why in one
message, notify the operator if the session has a notification tool, and
resume from disk when they answer. All run state is the files and git, so a
new session resumes with `sdd:run <run>`.

### 7.8 Agents

The four agents keep their roles and frontmatter rules. The reviewer gains
the cold check of a change as a second job, given by prompt. No new agent.

## 8. Migration (`sdd:migrate`, to marker 6)

Migration runs on its own branch and writes the marker last.

**8.1 Layout.** From marker 5:

- Each feature whose phase is `pass` becomes an area with the feature's name,
  its criteria moved with their ids unchanged, so no test is edited. Later
  features' `## Behaviour that changes` entries are applied to the earlier
  areas' text, with the operator confirming each.
- A feature that is `spec-draft` or `spec-approved` becomes a draft change:
  its intent and notes in `change.md`, its criteria listed in the note's
  notes for `sdd:spec` to place.
- A feature that is `building`, `built`, `fail` or `blocked`: refuse; finish
  or abandon it under 1.x first.
- `docs/sdd/features.md` becomes a run plan if any listed feature is unbuilt.
- Once every criterion id of each converted feature is checked present in its
  area file or draft note (or confirmed retired by the operator), each 1.x
  feature directory, `docs/sdd/features.md` and `docs/sdd/baseline.md` are
  deleted (`git rm`) in the same layout commit: a passed feature's `spec.md`
  would otherwise be a second copy of the specification, drifting from it. Git
  history keeps them. An id unaccounted for stops the migration before that
  commit. `docs/sdd/spec/`, `changes/` and `runs/` are never deleted; a 1.x
  feature with one of those names stops the migration until the operator
  renames it under 1.x, in its own commit.

From 0.x: the 1.x steps (config, 0.x documents left alone), then the same.
From a project with code that never used sdd: write the config, then derive.

**8.2 Derive.** For behaviour no migrated area covers (all of it, in a
project that was never on 1.x): read the code, the tests and the 0.x
documents (the 1.x ones are laid out by then); propose areas; draft criteria per area. Where code and documents
disagree, ask. The operator approves the derived specification: the human
gate of the migration. It is recorded as a change named `backfill` whose
delta is every derived criterion and whose plan has one chunk per area.

**8.3 Backfill.** A `sdd:backfill` workflow (replacing `baseline.js`), per
area:

1. A test writer adds the criterion's token to existing tests that already
   pin it (a comment line, nothing else: §7.5) and writes tests for criteria
   nothing pins. Commits are `test(backfill):`.
2. The tests run. A new test that fails is a dispute: the code is wrong or
   the criterion is. Disputes are returned, not guessed.
3. Sabotage over the area's source, with kill tests for survivors and
   `unspecified` for gaps, as in a build.

The skill puts disputes and gaps to the operator, amends, and resumes. A
dispute ruled a code bug becomes a `## Defects` entry of a later change; its
criterion stays, its test is kept and marked as an expected failure in the
project's own test framework, and the migration's report lists it. This is
the one exception to A4, and it is visible.

**8.4 Marker.** `docs/.sdd-version` becomes `6` only when `gate backfill`
passes: every criterion named, sabotage ledger clean. Until then
`sdd:status` reads `migrating` with the areas done and left.

**8.5 `alpha-tradr`.** Marker 5 with one unbuilt draft. Layout turns the
draft into a draft change; derive covers three cycles of code; backfill needs
`focused_test_command` set first.

**8.6 This repository.** Marker 5 with no feature. Its own behaviour is
pinned by `tests/`; whether it derives a specification for itself is left to
the builder to propose, not required for 2.0.

## 9. What changes in the code

- `sddcheck.py`: area and change loaders; `delta`; `contract-hash`; phases
  per change and per run; whole-specification coverage with dangling-token
  detection; the probe narrowed to the change; integrity licensed per file by
  the delta; id rules; `verify-all`; `unspecified` in the ledger check.
- `build.js`: contract inputs; the third classifier answer; additive
  amendment (appending chunks); terms renamed from feature to change.
- `backfill.js`: new; `baseline.js` removed.
- Skills: `spec`, `build`, `status`, `migrate` rewritten; `run` new.
- Hook: unchanged in purpose; it also stops both roles editing
  `docs/sdd/spec/` and `change.md` (best-effort, as before).
- `tests/fixture-project/`: marker 6, an area `pricing` holding `subtotal`'s
  criteria with tests naming them, and an approved change `discount` adding
  three criteria.

## 10. Testing the plugin itself

As 1.0 §10: Python unit tests for every `sddcheck.py` function against
temporary repositories, Node tests for both workflows against stubbed agents,
shape tests for skills and agents, `claude plugin validate`. Proof runs,
recorded in `CONTRIBUTING.md`: `/sdd:build discount` on the fixture; `/sdd:run`
on a two-change document against the fixture, with one question that must be
asked and one that may be assumed; `/sdd:migrate` on `alpha-tradr`.

## 11. Left to the builder

- The canonical JSON form of the delta and how list items spanning several
  lines are normalised.
- How the test writer marks an expected failure per test framework (§8.3).
- How `sdd:run` words its pauses and which notification tool it uses.
- Whether instructions that do not fit `sdd:migrate`'s 120 lines move into
  the backfill workflow's agent prompts or into a sixth skill; not into
  `references/`.
- Chunking of the work and the order of tasks.

## 12. Spikes before planning

1. A skill in the main session launches a workflow, is re-invoked by its
   completion, and launches the next, several times in one unattended
   session, including after context compaction. If it does not: `sdd:run`
   takes one change per invocation, ends by naming the same command to run
   again, and resumes from disk; the plan approval and the ask rule are
   unchanged.
2. A worktree agent started from a stacked branch tip (not the default
   branch) resets and works as in 1.x. If it does not: no stacking; the run
   pauses after each change for the operator to merge it.
3. The static coverage scan and `delta` on a specification of a few hundred
   criteria run in well under a second.

## 13. Amendments made during implementation

- **§7.3**: the full sha of the note's `base:` is inside the contract hash, so
  moving the base after approval reads as an edit. A hand-run change can merge
  in the default branch's specification edits when its tip descends from the
  change's base (then approve again and extend the plan); when it does not, or
  the merged-in commits edit an existing test or `.sdd/config.toml`, only a
  rebase works (exempting such a merge is an open decision).
- **§7.5**: the annotation rule for `test(backfill):` commits was tightened to
  line-comment markers followed by criterion tokens only; a merge parent that
  does not descend from the base is a finding; `.sdd/config.toml` may not
  change in the range once it existed at the base.
- **§7.6**: an additive amendment is measured against the planned delta (the
  delta at the commit that wrote the plan's hash); a contract of left-open
  lines only has nothing to build (a chunkless plan, no ledger).
- **§7.7**: a run self-approves a `## Defects` entry only for a criterion the
  run plan's `Defects` column named for that change, and the gate fails a note
  `approved_by: run` that lists other tests to change.
- **§7.3**: `approved_by` is inside the contract hash (operator, 2026-12-06),
  between the base's sha and the note's body; `contract-hash` refuses a note
  whose label is not `operator` or `run`, and an approved note with any other
  label reads `approval-stale`. Relabelling a run's approval `operator` after
  approval no longer slips past the gate's rule on other tests.
- **§8.1**: the layout deletes each 1.x feature directory it converts, and
  `docs/sdd/features.md`, with `git rm` in the layout commit, after checking
  every criterion id carried over (operator, 2026-12-06); the 0.x documents
  still stay. The deletions sit at or before the backfill's base, so check 3
  never sees them; when step 3's base is the layout commit's parent they are
  in range but match no source or test glob unless a project's globs reach
  `docs/`, which already fails on the laid-out area files.
- **§5**: the operator raised the skill line cap from 120 to 150 on
  2026-12-06; the agents' 60-line cap is unchanged.
- **§5, §7.5 check 2**: `verify-all` (every test file naming a criterion) and
  the gate of the change `backfill` (every test file naming a derived criterion,
  its delta) batch the collection probe (operator, 2026-12-06): every file is overwritten at once with a line
  carrying its own token, a file is proven read when a failing run's output
  holds its token, rounds repeat over the unproven files until one proves none,
  and those left are probed one at a time as before (at most one run more than
  one per file). Every other gate keeps the one-at-a-time probe.
