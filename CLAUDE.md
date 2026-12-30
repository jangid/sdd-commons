# sdd-commons

Source of the `sdd` plugin (2.1.0), published through the `sdd-commons`
marketplace. One system specification under `docs/sdd/spec/` describes the
system as it stands; a change is an edit to it. `/sdd:spec` takes a change to
approval, `/sdd:build` builds it unattended from the difference the edit makes,
and `/sdd:run` drives several changes after one approval. Tests are written
independently of the implementation and shown to fail when the code is wrong.
1.x is at the git tag `v1.2.0`, 0.x at `v0.2.0-final`.

## Repository structure

```
.claude-plugin/marketplace.json   marketplace manifest: lists the plugin's skills and agents
.pre-commit-config.yaml           the commit gate
plugins/sdd/                      the plugin: this subtree is what gets installed
  .claude-plugin/plugin.json      plugin metadata and version
  CHANGELOG.md                    consumer-facing changelog
  skills/{spec,build,run,status,migrate,backfill}/SKILL.md
  agents/{implementer,test-writer,saboteur,reviewer}.md
  workflows/build.js              the build driver (sdd:build, and sdd:run through it)
  workflows/backfill.js           the migration's backfill driver (sdd:backfill)
  hooks/{hooks.json,write_guard.py}  PreToolUse write guard
  tools/sddcheck.py               the only tool: parsing, delta, phase, gate checks, CLI
tests/                            Python and Node tests, and tests/fixture-project/; outside the installed plugin
docs/.sdd-version                 `6`; docs/sdd/spec/README.md: no areas, no config; sdd does not run here
docs/superpowers/                 the 1.0 and 2.0 designs, plans and earlier notes
```

The 0.x and 1.x requirements, specs and records of this repository are
historical: in git history (tags `v0.2.0-final`, `v1.2.0`), never read.

## The cycle

Vocabulary: an **area** is one file of the specification; a **criterion** a
numbered testable statement in it (`AC-<area>-<n>`); a **change** one unit of
work with its own branch, note, plan, build and report (1.x's feature); the
**delta** the criteria a change adds, modifies or removes, computed from git; a
**run** several changes planned from one input.

1. `sdd:spec` — conversation on the change's branch: edits the area files,
   writes `docs/sdd/changes/<change>/change.md`, and on the operator's yes sets
   `status: approved`, `approved_by: operator` and `contract_sha256`. An input
   holding several changes gets a run plan first. The first one in a project
   with no code writes `.sdd/config.toml` and the marker; a project with code
   that never used sdd goes to `sdd:migrate`. **Gate 1: the operator approves.**
2. `sdd:build` — refuses unless the approval is current, launches the `sdd:build`
   workflow from the **contract** (the delta, plus the note's `## Defects`),
   writes `report.md` and runs the gate. Per chunk an implementer and a test
   writer work in separate worktrees; an arbiter rules on failing tests; a
   saboteur plants edits, and a survivor is caught by a kill test, ruled
   `equivalent`, or recorded `unspecified` (the specification is silent: a gap
   the operator settles with a criterion or a `## Left open on purpose` line).
   A cold reviewer's findings count only if a test reproduces them. An approved
   change amended only by additions (criteria, left-open lines, paths under
   `## Other tests that change`) extends its plan; one whose changes are
   pinned to criteria is scoped (`amendment` gives `redo` and `cover`): only
   the chunks naming them and their dependants are planned again, in the
   `amend plan` commit, and the rest keep ticks and ledger entries; any other
   re-plans (a left-open line removed, a licence withdrawn, a criterion
   withdrawn after its chunk was built, or no finished chunk left standing). A resumed build first records the open ledger entries a new
   left-open line releases. A blocked build's report gets no gate run. A
   planner that finds a chunk needs something only the operator can allow
   returns it as `goAhead`, and the build blocks (`go-ahead`) after the plan
   commit; building again is the go-ahead. A block inside one chunk's landing
   rewinds and parks that chunk and the build goes on with the chunks not
   depending on it, returning `blocked` with `parked` and `waiting` (no review,
   no re-classification); a dead agent or a failed rewind stops at once. Never pushes, never opens a pull request. **Gate 2: the operator
   reviews the pull request.**
3. `sdd:run <input>` — writes and takes approval of the run plan, then per
   change, stacked on the one before: drafts it as `sdd:spec` would under the
   ask rule, has the reviewer cold-check it once, approves it as `approved_by:
   run` only within what the plan named, builds and gates it as `sdd:build`. It
   stops the whole run at its first pause and resumes from disk.
4. `sdd:status` reads each change's phase, each run's position and the
   specification's totals from disk. `sdd:migrate` lays out a 1.x or 0.x project
   (splitting a 1.x feature left unfinished: what its ticked chunks built
   becomes an area the backfill tests, the rest a draft change; deleting each
   1.x feature directory, `features.md` and `baseline.md` once
   converted; git history keeps them; 0.x documents stay), derives criteria
   for the rest and records them as the change `backfill`; `sdd:backfill`
   tests them and writes marker 6 when `gate backfill` passes.

The contract hash covers the canonical delta JSON, the full sha of the note's
`base:`, its `approved_by` (`operator` or `run`; `contract-hash` refuses any other
value, so the label is written before the hash), and the note body. Any later
edit to a criterion, a left-open line, the note, its base or its label reads
`approval-stale`; amending starts by setting the note back
to `status: draft`. The build needs a clean tree and a non-default branch: a
failed chunk is undone by a hard reset of the branch to before it.

## The gate

`python3 plugins/sdd/tools/sddcheck.py gate <change> [--base <sha>]` runs four
checks, rewrites `status:` in `report.md`, and exits 0 only on `pass`. A `--base`
must name the note's `base:` or be left out. It, not the workflow's account, is
the authority. It first requires the note approved, `contract_sha256` current and
`plan.md` carrying that hash and fully ticked.

1. The project's test command exits 0.
2. Every criterion of the whole specification is named by a tracked test file,
   and no test file names an id the specification lacks (dangling). The
   collection probe (overwrite each naming file in turn, expect the command to
   fail, restore) runs only on files naming a criterion the change added or
   modified or a defect names; `verify-all` probes every naming file, for CI,
   and is not part of the gate. `verify-all` and the gate of `backfill` (over the
   files naming a derived criterion) batch the
   probe: every file overwritten at once with a line holding its own token, a
   file proven read when its token is in a failing run's output, rounds over the
   unproven until one proves none, then those left one at a time (at most one
   run more). An empty specification is not a finding.
3. A test file that existed at the base changes only in a `test(<change>):`
   commit, and only if at the base it named a criterion the delta modifies or
   removes or a defect names, or it is listed under `## Other tests that change`.
   A test the implementer added and no `test(` commit touched stays its own.
   Merges: a parent not descending from the base is a finding; each test path is
   judged three-way; an octopus merge is refused. `.sdd/config.toml` may not
   change in the range once it existed at the base (a config change is its own
   commit before a change's base). The id rules hold (`next:` above every id; no
   new id below the base's `next`). For `backfill` only: a `test(backfill):`
   commit may change an existing test if it deletes nothing and every added line
   is a line-comment marker (`#`, `//`, `--`, `;`, `%`) then criterion tokens
   separated by spaces or commas; and `backfill` may not change source. A change
   that builds nothing (it only adds or removes left-open lines) may not change
   source or test files, and has a chunkless plan and no ledger. A note
   `approved_by: run` may list under `## Other tests that change` only paths an
   approved run plan named for it in its `Other tests` column, read at the
   note's `base:`, and no run plan that existed at its base may differ at its
   head (a run plan changes only between two changes).
4. `sabotage.json` has no entry left `survived` or `unspecified`, and an entry
   that is not `crashed` for every ticked chunk. `crashed` entries are listed
   in `## Gate`, never a finding.

Subjects attribute commits: `feat(<c>):`/`fix(<c>):` implementer, `test(<c>):`
test writer. Every subcommand refuses a project that is not its repository's
root or not at marker 6, except while migrating (a marker below 6, or no marker,
plus a tracked backfill note, `docs/sdd/spec/README.md` or area file with
`area:` frontmatter; a 1.x feature named `spec` is none of these): only
`backfill` may be named, and
`status` prints a `migrating` line). `clear-worktrees` is the exception to all
of that: it needs only the repository root, and removes the worktrees under
`.claude/worktrees/` that an sdd agent marked (`refs/worktree/sdd-start`) and
git holds clean, leaving branches; a close agent runs it in both workflows (the
one point where no worktree agent is at work) and the build and backfill skills
when the workflow has ended. `history <change>` prints check 3's findings
for `base..HEAD` without running a test (the build skill asks before it
launches); `build-input <change>` prints the build workflow's `args` from disk
(the build skill passes them whole, on a first launch and a resume).
`unfinished` finds the work a dead run left
after the last boundary (`plan`, `close`, `amend plan`, `reclassify sabotage
entries`, `land review finding <id>`, `re-plan`), also on a fully ticked plan. A
passed change is judged at its report's head, and only while its note on disk
is still approved with the same hash.

The write hook (`PreToolUse` on `Write|Edit|NotebookEdit`) stops either role
writing the specification or a change note, a test writer writing outside the
test globs, and an implementer editing an existing test. It is best-effort and
fails open (it allows anything it does not recognise or outside the repository,
and Claude Code skips it when the plugin data directory cannot be created).
Check 3 is what enforces the rule; never describe the hook as a guarantee.

## On-disk formats

- `docs/.sdd-version`: `6`. `.sdd/config.toml`: `test_command`, `source_globs`,
  `test_globs`, optional `mutation_command` and `focused_test_command` (must
  contain `{files}`; used only by the sabotage runs). Tracked, not ignored.
- `docs/sdd/spec/README.md`: the index, one line per area.
- `docs/sdd/spec/<area>.md`: frontmatter `area:`, `next:` (the next unused
  number; never reused); `## Purpose`, `## Criteria` (items start
  `**AC-<area>-<n>**`, each with a concrete input and expected result), optional
  `## Left open on purpose` (one line per aspect deliberately not pinned).
- `docs/sdd/changes/<change>/change.md`: frontmatter `change:`, `status: draft |
  approved`, `base:`, `contract_sha256:`, `approved_by: operator | run`;
  `## Intent`, `## Non-goals`, `## Assumptions`, `## Defects`, `## Other tests
  that change` (`None.` when empty), notes; no criterion text. The backfill note
  adds `## Expected failures`.
- `docs/sdd/changes/<change>/plan.md`: frontmatter `change:`, `contract_sha256:`,
  `base:`; one line per chunk `- [ ] **C<n>** — <title>` with indented `AC:`,
  `Interface:`, `Paths:`, `Depends on:` lines. No chunk lines when nothing is built.
- `sabotage.json`: `{"entries": [{id, chunk, behaviour, outcome, reason}]}`,
  outcome `caught | test-added | equivalent | survived | unspecified | crashed`;
  an `unspecified` entry carries `question`; `crashed` (the suite failed before
  any test ran) judged nothing.
- `report.md`: frontmatter `change:`, `status: pass | fail | blocked`, `base:`,
  `head:`; sections Summary, Counts, Blocked (only when blocked), Sabotage,
  Unspecified behaviour, Review, Changed existing tests, Equivalent sabotage
  edits, Dropped and advisory findings, Known limits, Gate. The backfill's
  report also has `## Expected failures` (each marked test, its criterion, and
  that a later change takes it as a `## Defects` entry).
- `docs/sdd/runs/<run>/plan.md`: frontmatter `run:`, `status: draft | approved`,
  `base:`; the source's path, `| Change | Scope | Source | Depends on | Defects |
  Other tests |` in build order (`Defects`: the ids a change may fix as
  `## Defects` entries, or `none`; a run self-approves no other defect; `Other
  tests`: the old tests it may list, or `none`, an optional column), a heading per change with the
  criteria it intends to touch, the assumptions, and what no change covers. No
  status per change; `status` reads a draft plan as `awaiting approval`.
- Names of areas, changes and runs match `[a-z0-9]+(-[a-z0-9]+)*`. Branches
  `sdd/<change>/C<n>/impl` and `.../tests`; a run's changes on branches named
  after them.

## Conventions

Skills (`plugins/sdd/skills/<name>/SKILL.md`; `tests/test_plugin_shape.py`
enforces these):

- Frontmatter is exactly `name` (the directory name) and `description`, which
  says `Use when` and `Do not use`.
- At most 160 lines; no `references/`; no model names, effort or `VERDICT` tokens.

Agents (`plugins/sdd/agents/<name>.md`):

- Frontmatter is exactly `name` (the filename stem), `description` (has `Use when`),
  `tools`, `color`; no `model`. Under 60 lines. The reviewer has no `Write`,
  `Edit` or `NotebookEdit`.

No tool-call budgets, turn limits or chunk-size rules anywhere in the plugin.
`sddcheck.py` and the hook use the standard library only; `sddcheck.py` needs
Python 3.11+, and the hook allows everything on an older Python. A new skill or
agent goes in `.claude-plugin/marketplace.json` too. British spelling.

## Tests and the commit gate

```bash
python3 -m unittest discover -s tests -t .     # sddcheck, hook, plugin shape, fixture
node --test "tests/**/*.test.mjs"              # workflows against stubbed agents; Node 21+
claude plugin validate plugins/sdd
pre-commit run --all-files                     # all three, plus file hygiene
```

Run `pre-commit install` once. Quote the Node glob (the bare directory form
fails). Launching the workflows by name from an installed plugin, a run, and a
real migration are checked by the manual proof runs in `CONTRIBUTING.md`, not
the gate. Known limits (README §Known limits has the full list): a project must
be its git repository's root; review-landed code gets no second sabotage pass;
the history check trusts the `test(` prefix; a `pass` is not re-checked against
later commits; a hand-run change may merge the default branch in when its tip
descends from the change's base (then re-approve and extend the plan), but a
tip that does not, or merged-in edits to an existing test or the config, fail
the gate for good and need a rebase, moved `base:` and re-approval (exempting
that merge is open), while changes in different areas need nothing; a run's
defects staying within its plan rests on the skill; any `.sdd/config.toml` edit after
a change's base fails the gate (in a backfill only a branch rewrite can put it
before the base); the run stops at its first pause; a build goes on past a
parked chunk; a chunk planned again by a scoped amendment takes its dependants
with it; who edited a run plan between two changes is not checked; `verify-all` is not part
of the gate; the batched probe accepts a file whose content anything in the
test command printed without failing on it (a `cat`, a verbose log, a
report-only linter, a runner that only warns) when another file fails the
round, and a silent runner falls back to a run per file; test
configuration outside the test globs is not protected; a coverage failure is
not repaired automatically; a re-plan of one chunk during a build cannot
change its `Depends on:` and an additive amendment only appends chunks (only a
full re-plan can); a full re-plan discards the earlier ledger, open
`unspecified` entries included; the hook is best-effort.
