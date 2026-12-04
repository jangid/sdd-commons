# SDD 1.0 — rewrite in place around native capabilities and an independent test suite

Date: 2026-12-04. Status: draft, awaiting operator approval.

Lines marked **(decided)** are the operator's decisions. Lines marked
**(my call)** are the author's proposals and are open to correction.

## 1. Intent

The `sdd` plugin (0.2.0) has grown to about 8,400 lines of skill text, 12,600
lines of tooling and a 71,000-line document corpus. Most of that exists to run
and police a review loop over documents, and to compensate for model weaknesses
that current models (Fable, Opus) no longer have. The operator observes that the
harness is now inferior to what the models and Claude Code do unaided.

The rewrite keeps what the models do not provide by themselves — durable state
on disk, a human-approved spec, traceability from criterion to test, concurrent
features on separate branches — and hands everything else to Claude Code.
Its own contribution becomes one thing: **every cycle leaves behind automated
tests, written independently of the implementation and shown to fail when the
code is wrong, that the project runs by hand or in CI.**

## 2. Goals

1. **(decided)** Rewrite `sdd` in place: same plugin name, same marketplace,
   version 1.0.0.
2. **(decided)** Use built-in capabilities wherever one exists: Workflow scripts
   for sequencing, hooks for scope, worktrees for isolation, schema-validated
   agent output for returns.
3. **(decided)** The tests are the product of a cycle. They live in the
   consuming project's own test tree, run under its own test command, and need
   nothing from SDD to run manually or in CI.
4. **(decided)** Tests are written by an agent independent of the implementer.
5. **(decided)** Review rounds rely on the model's judgement — no checklists,
   verdict grammar or phrase contracts.
6. **(decided)** One harness works unchanged on Fable and Opus.
7. **(decided)** Provide a migration for `alpha-tradr` (marker `4`, mid cycle 3).
8. **(decided)** Close all nine gaps from the gap analysis (§9 maps each).

## 3. Non-goals

- Compatibility with 0.2.0 artifacts beyond the one-way migration.
- Preserving telemetry, drift sweeps, staleness chains, traceability tables,
  workstream-prefixed ids, return-block grammar, budgets or loop caps as
  operator-visible concepts.
- A fallback that runs the pipeline as prose when the Workflow tool is
  unavailable. If Workflow is disabled, `sdd:build` says so and stops
  **(my call)** — a prose fallback is how the old harness grew back.
- Running SDD inside CI. CI runs the tests; it does not run agents.

## 4. Anti-goals — failure even if it works

- Tests that pass because they were written to match the implementation.
- A gate that can be passed by editing or deleting a test.
- Review rounds that continue on wording once no finding reproduces.
- Any number tuned to one model (tool-call budgets, chunk sizes, turn limits).
- A plugin whose own documents need a linter to stay consistent.

## 5. Constraints (verified 2026-12-04 against Claude Code 2.1.336 docs)

- A plugin may ship `workflows/*.js`; `agent()` accepts `schema`, `model`,
  `effort`, `isolation: 'worktree'` and `agentType` (resolved from the same
  registry as the Agent tool).
- Workflow scripts have no filesystem access and no clock; all file work is
  done by agents, and resume from cache is same-session only. Durable state
  must therefore live in git and on disk, not in the run.
- A plugin may ship `hooks/hooks.json`. `PreToolUse` fires inside subagents and
  receives `agent_id` and `agent_type`; a hook can deny with a reason the model
  sees. Frontmatter `hooks` on a plugin agent are ignored.
- `${CLAUDE_PLUGIN_ROOT}` expands in skill, agent and hook text, but is not in
  the environment of Bash-tool commands.
- Agent `model` may be omitted, in which case the agent inherits the session
  model.
- Subagents may now nest three levels deep. The old fan-out design assumed they
  could not; the rewrite does not need nesting at all.

**Not verified — settle by spike before the plan is written (§12).**

## 6. Approaches considered

| | Approach | Trade-off |
|---|---|---|
| A | New plugin beside the frozen old one | No disruption to `alpha-tradr`; two plugins to explain and retire |
| **B** | **Rewrite `sdd` in place, with a migration** | One name, one history; the old linter and corpus must go in the same change, and consumers must migrate when they update |
| C | Replace one piece per release | Smallest steps; the old corpus and its gates stay alive and resist every change |

**The operator chose B.**

## 7. Design

### 7.1 What a cycle looks like

```
sdd:spec    human + model converge on one feature spec        ── GATE 1: operator approves the spec
sdd:build   one Workflow run, unattended:
              plan → per chunk [implement ‖ write tests] → merge → run suite
                   → sabotage check → cold review → confirmed findings fixed
              writes report.md                               ── GATE 2: operator reviews the PR
```

Two human gates, down from one per stage **(my call)**.

`sdd:build` ends with commits on the local feature branch and `report.md`. It
never pushes and never opens a pull request **(my call)**; the operator does
both after reading the report, so gate 2 is theirs from the first outward step.

### 7.2 Artifacts

```
docs/.sdd-version            "5"
.sdd/config.toml             test command, source globs, test globs, optional mutation-tool command
docs/sdd/<feature>/
  spec.md                    intent, non-goals, numbered acceptance criteria AC-1…AC-n; status: draft | approved
  plan.md                    chunks with a checkbox each, the public interface each chunk exposes,
                             the paths it may write, and the hash of the spec it was planned from
  report.md                  what the run did (§7.7)
```

- One feature per directory, one branch per feature **(my call)**. That keeps
  concurrent work collision-free without workstream ids.
- An acceptance criterion states observable behaviour with at least one concrete
  example of input and expected result, so it can be turned into a test without
  interpretation.
- Traceability is the token `AC-<feature>-<n>` (for example
  `AC-recipe-loop-3`) in a test's name, docstring or comment **(my call)**. The
  feature name is part of the token so that a later feature's `AC-…-1` is not
  satisfied by an earlier feature's test. There is no table.
- The per-chunk write paths in `plan.md` are advisory **(my call)**: the planner
  uses them to decide which chunks may run in parallel. They are not enforced.
- A spec lists, under a heading "Behaviour that changes", every existing
  behaviour the feature deliberately alters. Only tests for those behaviours may
  be changed, and only by the test writer (§7.6).
- Phase detection is three checks: spec approved? every plan checkbox ticked?
  report present with `status: pass`? `plan.md` is replanned when the spec's hash
  differs from the one it records.
- Research is a section of the spec, written when needed, not a separate stage.

### 7.3 Skills (four, replacing ten)

| Skill | Does | Replaces |
|---|---|---|
| `sdd:spec` | Conversation to an approved `spec.md`; explores the codebase and the web as needed | research, requirements, specs |
| `sdd:build` | Checks the spec is approved, then launches `${CLAUDE_PLUGIN_ROOT}/workflows/build.js` with the feature name; relays the report | plan, implement, verify, replan, review, orchestrate |
| `sdd:status` | Reports each feature's phase and what `build` would do next | phase detection, workstream picker |
| `sdd:migrate` | One-way `4 → 5` (§8) | migrate |

**Starting in a project with no marker (my call).** There is no separate
kickoff or init step. The first `sdd:spec` in such a repository sets it up as
part of writing the spec: it creates the feature branch, detects the test
command and the source and test locations and writes `.sdd/config.toml`
(asking only when it cannot tell), and writes `docs/.sdd-version` = `5`. In an
empty repository the stack and test framework are decisions recorded in the
first spec, and the first chunk of its plan sets up the test runner so every
later chunk has a suite to add to. `sdd:migrate` is only for repositories that
carry an older marker.

There is no `orchestrate` skill and no driver above these four: `build.js` is
the driver. The nine old skill names are removed outright, with no redirect
stubs **(my call)**; `CHANGELOG.md` carries the old-name → new-name table.
`sdd:build` invoked without an approved spec does not fail silently — it says
which spec is missing or unapproved and points to `sdd:spec`.

Each skill body should fit on a screen or two. A skill that needs a
`references/` directory is a sign the design has slipped.

### 7.4 Agents (four)

No agent pins a `model`. All return through a JSON schema given by the script.

| Agent | Sees | Writes | Role |
|---|---|---|---|
| `implementer` | spec, plan, the codebase | source; new test files only | Makes the chunk's interface real |
| `test-writer` | spec, plan, the codebase **as it was before the chunk** | test paths only | Writes tests for the chunk's acceptance criteria from the spec and the planned interface |
| `saboteur` | merged code and tests | nothing that is kept | Plants behaviour-changing edits in the changed code, one at a time, in a throwaway worktree, and reports which the suite failed to notice |
| `reviewer` | spec and the full diff, cold | nothing | Reads as a senior engineer would and reports what is wrong |

**Independence by construction.** The implementer and the test writer run in
separate worktrees. As its first step, each worktree is reset to the same commit,
the feature branch tip (see §12 Results). The implementation does not
exist in the test writer's tree, so it cannot be read. Both work from the
interface fixed in `plan.md`.

**Independence holds for every later test change, not only the first
(my call).** Whenever the test writer is asked for more — a test the arbiter
ruled wrong, a surviving sabotage edit, a review finding — it again works in a
tree without the chunk's implementation and is given a description of
*behaviour* ("for input X the result is Y where the spec requires Z"), never a
diff or a source excerpt. A different agent runs the new test against the
current code. This costs an extra agent per repair and is the price of
anti-goal 1.

### 7.5 The build workflow

1. **Plan.** One agent reads the approved spec and the codebase and writes
   `plan.md`. Skipped when a current plan exists.
2. **Per chunk** (independent chunks in parallel, dependent ones in order):
   implementer and test writer run concurrently in worktrees; a merge agent
   combines both branches onto the feature branch and runs the project's whole
   test command.
3. **Disagreement.** When the new tests fail, an arbiter agent reads the spec
   and decides, per failing test, among four outcomes **(my call)**:
   - the code departs from the spec → the implementer fixes it;
   - the test departs from the spec → the test writer fixes it, given only the
     spec citation;
   - the planned interface is wrong → the run amends `plan.md` and redoes the
     chunk. The plan is the run's own artifact, so it may correct it;
   - the spec is silent or ambiguous → the run ends `status: blocked` with the
     question. The spec is the operator's approved artifact; an unattended run
     never edits it or picks an interpretation.
   This is the "fix it where it originates" rule, applied as far upstream as an
   unattended run is allowed to reach.
4. **Sabotage check.** The saboteur runs against the chunk's changed code. Each
   surviving edit goes to the test writer as "the suite does not notice this
   change"; the test writer adds a test or the arbiter records the edit as
   behaviour-preserving. Where the project configures a mutation tool, that
   tool's diff-scoped run is used as well.
5. **Tick and commit.** The chunk's checkbox is ticked in the same commit that
   lands it, so a new session resumes from git alone.
6. **Cold review**, after the last chunk. Each finding must carry a reproduction.
   A fresh test writer tries to turn it into a failing test:
   - the test fails on current code → confirmed; the implementer fixes it and the
     test stays in the suite;
   - no failing test can be written → dropped, and listed in the report.
   Findings that are not about behaviour (naming, structure) go into the report
   for the operator and never block.
7. **Stop rule.** Review repeats until a round confirms nothing. Every repair
   loop in the script has a fixed attempt limit; reaching it ends the run with
   `status: blocked` and the open items, for the operator to decide.

   > Note (2026-12-04, after the final review): one exception shipped. When the
   > kill rounds for a surviving sabotage edit run out, the edit is recorded
   > `survived` in the ledger and the build continues; the gate's check 4 then
   > fails on it, and the operator settles it (a catching test with the entry
   > set to `test-added`, or `equivalent` with a reason) and re-runs the gate.

### 7.6 The gate

The gate is not inside the workflow **(my call)**. A script cannot run commands,
so anything it knows about exit codes is an agent's report. After the workflow
returns, the `sdd:build` skill runs `sddcheck.py gate <feature>` in the main
session, and that command's result — not the workflow's — is what writes
`status:` into `report.md`. The same command can be run by hand or in CI.

`status: pass` requires all four:

1. The project's full test command exits 0 on the feature branch.
2. Every `AC-<feature>-<n>` in the spec is named by at least one test.
3. No test file that existed at the base commit is modified or deleted, except
   files changed on a test-writer branch for a behaviour the spec lists under
   "Behaviour that changes". Attribution comes from the branches: implementer
   and test writer each leave their work on their own branch, and the check
   runs per branch before the merge. Every such change is listed in the report
   for the operator to read in the PR.
4. The sabotage ledger (`docs/sdd/<feature>/sabotage.json`: one entry per edit
   tried, with its outcome) has no entry left `survived`. An entry closes as
   `caught`, `test-added`, or `equivalent` with a stated reason; `equivalent`
   entries are listed in the report.

`tools/sddcheck.py`, with its own unit tests, is the only tool the plugin
ships.

**Hooks** enforce the write rules before the fact: a `PreToolUse` hook on
`Write`/`Edit` denies a test writer writing outside the test globs and an
implementer editing an existing test file. Check 3 is the backstop for writes
made through the shell.

### 7.7 The report and the outcome measure

`report.md` records, per run: tests added, sabotage edits tried / caught /
added-a-test-for, review findings confirmed / dropped, repair attempts, and the
final status. When a defect in a shipped feature is found later, its regression
test carries `escaped: <feature>`; the count of those per feature is the measure
of whether the harness is working. Nothing else is logged.

### 7.8 Model independence

- Sequencing lives in `build.js`, which runs identically under either model.
- No budgets, turn limits or chunk-size rules.
- The gate is commands and exit codes.
- A weaker model shows up as more repair attempts in the report, not as a
  different procedure.

## 8. Migration

### 8.1 `sdd:migrate`, any older marker `→ 5`, for any consumer

`sdd:migrate` is rewritten, not kept. Its v1→v2→v3→v4 conversion steps are
deleted. Because marker `5` freezes old documents instead of converting them,
the migration is the same operation from any older marker (or none)
**(my call)**; the only difference is where an in-flight plan is read from
(flat `docs/plan.md` under markers `1`–`3`, `docs/ws/<id>/plan.md` under `4`).

Idempotent; the marker is written last.

1. Write `.sdd/config.toml` from what the repo already declares (for
   `alpha-tradr`: `make test`, `src/**`, `tests/**`).
2. Leave `docs/requirements/`, `docs/spec/`, `docs/research/` and `docs/ws/`
   untouched as frozen background **(my call)**. Nothing is converted or
   re-identified. New specs may cite them.
3. If a cycle is in flight, draft `docs/sdd/<feature>/spec.md` from its kickoff,
   research findings and open plan tasks, `status: draft`, for the operator to
   approve.
4. Write `docs/.sdd-version` = `5`.

### 8.2 `alpha-tradr` specifically

- Cycle 3 (KICKOFF-017, at the research gate) becomes one feature spec. The five
  open cycle-2 tasks become its first chunk, as the kickoff already intends.
- The repository is at `/Users/pankaj/work/sui/alphafi/alpha-tradr`, branch
  `feature/alpha-tradr-c3`. The migration is developed and checked against a
  throwaway clone; the run on the real repository is the operator's.
- **Baseline sabotage pass (my call: one-off, report only).** `sdd:migrate`
  offers it as an optional last step: the saboteur samples each module of the
  existing code and writes `docs/sdd/baseline.md`, showing which parts of the
  57,000 source lines the 83,000 lines of tests do not actually protect. It is
  information for choosing what to harden, not a stored threshold; no gate
  compares against it. New work is held to check 4 on its own changed code.
- The per-user memory rule there about upstream feedback is superseded by §7.5
  step 3. Removing the note is a manual step for the operator.

### 8.3 This repository

- Tag the last 0.2.0 commit, then remove from the tree **(my call)**: the ten
  old skills, `chunk-verifier` and `red-team`, `gc.py`, `skill-lint.py`,
  `telemetry.py`, `eval.py`, `scope-check-selftest.py`, the fixtures,
  `docs/requirements/`, `docs/spec/`, `docs/research/`, `docs/ws/` and
  `.sdd/telemetry.jsonl`.
- The drafted `pipeline-feedback` workstream is dropped; its idea is absorbed by
  §7.5 step 3.
- `CLAUDE.md`, `README.md`, `CONTRIBUTING.md` and the manifests are rewritten to
  describe 1.0. The commit gate keeps the file-hygiene hooks and gains
  `claude plugin validate` and the `sddcheck.py` unit tests.

## 9. How each gap is closed

| # | Gap | Closed by |
|---|---|---|
| 1 | Control flow is prose | `workflows/build.js`; schema-validated returns |
| 2 | Enforcement after the fact | Plugin `PreToolUse` hooks; worktree isolation |
| 3 | Sized for a weaker model | No budgets, caps or stuck heuristics in skill text |
| 4 | Review does not converge | A finding counts only with a failing test; stop on a dry round |
| 5 | Verifies the documents | Three small artifacts per feature; no corpus, no drift tools |
| 6 | Sequential, gated per stage | Parallel chunks, two human gates |
| 7 | Stale platform assumptions | Design built on the constraints verified in §5 |
| 8 | Weak outside its own repo | Everything resolves from the plugin root; tests need no SDD to run |
| 9 | No outcome measure | `report.md` counts and the `escaped:` marker |

## 10. Testing the plugin itself

- Unit tests for `sddcheck.py` and for the hook script.
- `claude plugin validate` in the commit gate.
- One end-to-end run on a small fixture project with a planted defect, run by
  hand before a release: the run must end with a test that catches the defect.

## 11. Left to the builder

- Exact schemas, prompt wording, the attempt limit for repair loops, and how
  chunk branches are named and merged.
- The format of `.sdd/config.toml` and how the hook reads it.
- How the saboteur chooses and counts its edits, and the sampling for the
  `alpha-tradr` baseline.
- Whether `sdd:status` is a skill or a section of `sdd:build`.

## 12. Spikes before planning

1. What `agent_type` a hook receives for a plugin agent started by a Workflow
   `agent()` call, and whether `PreToolUse` fires there at all. If it does not,
   scope falls back to gate check 3 alone.
2. Whether a skill can launch a plugin-shipped script by `scriptPath` from the
   installed plugin directory without an extra permission step.
3. How a script learns the branch a worktree agent left its work on, so the
   merge agent can combine two of them.

### Results

Measured 2026-12-04 on Claude Code 2.1.336. A throwaway plugin `spikeprobe`
(one agent `probe-worker` with tools `Read, Write, Bash`; a `hooks/hooks.json`
`PreToolUse` hook, matcher `*`, appending its stdin JSON to a log; a
`workflows/probe.js`; two skills) was loaded with `claude -p --plugin-dir` in a
scratch git repository with one commit on `main`. `probe.js` calls `agent()`
twice in `parallel()`: probe 1 with `agentType: 'spikeprobe:probe-worker'`
and `isolation: 'worktree'`, probe 2 with neither. Each probe writes one file
with `Write`, runs `git rev-parse HEAD`, `git branch --show-current`,
`git rev-list -g HEAD | tail -1` and `git branch -f probe/<n> HEAD`, and returns
the outputs through a schema. The scratch repository was recreated before each
run that spawned agents.

The first run, inside the command sandbox, completed but logged nothing: the
debug log shows
`Hook failed to run (PreToolUse:Bash): EPERM: operation not permitted, mkdir '/Users/pankaj/.claude/plugins/data/spikeprobe-inline'`.
Claude Code creates a per-plugin data directory before running a plugin hook.
A hook that could not create its data directory did not run, and **the tool
call went ahead**: in that case the hook fails open. All runs below were made
with the sandbox off.

**S1 — holds.** `PreToolUse` fired for every tool call of both workflow agents,
`Write` included: 17 entries in the run started by `scriptPath`. The inline-script
run below logged the same two `Write` rows (same `agent_type` values, its own
worktree path). Exact values on the two `Write` entries:

| Probe | `agent_type` | `cwd` | `tool_input.file_path` |
|---|---|---|---|
| 1 (plugin agent, worktree) | `spikeprobe:probe-worker` | `/private/tmp/claude-501/sdd-spike/repo/.claude/worktrees/wf_5062daed-0fa-1` | `…/.claude/worktrees/wf_5062daed-0fa-1/probe-1.txt` |
| 2 (default, no isolation) | `workflow-subagent` | `/private/tmp/claude-501/sdd-spike/repo` | `/tmp/claude-501/sdd-spike/repo/probe-2.txt` |

So a plugin agent is reported as `<plugin>:<agent>` and an `agent()` call with
no `agentType` is reported as `workflow-subagent`. `agent_id` is present on
both (`a38ea5e446807f379`, `a6617df43ea844eb9`). Tool calls made by the main
session itself, such as its `Workflow` call, have no `agent_type` or `agent_id`
key at all. `cwd` is the
worktree path for the isolated agent, written with the `/private` prefix.
`file_path` is whatever the model passed, which may or may not carry the same
prefix. A role check should therefore normalise paths with `realpath` before
comparing them. **Row applied:** Task 7 matches roles on the recorded
`agent_type` string, `<plugin>:<agent>`.

**S2 — does not hold.** The skill told the model to call `Workflow` with
`{"scriptPath": "${CLAUDE_PLUGIN_ROOT}/workflows/probe.js"}`. The variable
expanded to `/tmp/claude-501/sdd-spike/plugin/workflows/probe.js`. In
`--permission-mode default` the call was rejected, both with and without
`Workflow` in `--allowedTools`, and also after the model had `Read` the file:

```
scriptPath must be a script path this tool returned, or a file you can already read (the working directory or a directory you have added): /tmp/claude-501/sdd-spike/plugin/workflows/probe.js
A session that cannot call Read cannot load any scriptPath. Pass the whole script inline through Workflow's `script` input instead.
```

The same `scriptPath` *did* run under `--permission-mode bypassPermissions`,
which `sdd:build` cannot assume. The fallback was then measured: a second skill
`Read` the file and passed its text as `script`. With `Workflow` not allowed, the
call was refused as a permission denial with
`Review dynamic workflow before running`. With `Workflow` in `--allowedTools`,
it ran both agents to completion. Both measured forms (inline `script` and
launch by name, below) hit the same gate, so it is not a step added by
inlining. Two things this spike did
not settle:

- A plugin's workflow is also registered by name as `<plugin>:<meta.name>`. In
  this probe that was `spikeprobe:spikeprobe`. `{"name": "spikeprobe:spikeprobe"}`
  hit the same `Review dynamic workflow before running` gate when `Workflow`
  was not allowed, and ran to completion when it was. This form needs neither a
  path nor a `Read`, so it may suit `sdd:build` better than inlining.
- The plugin was loaded with `--plugin-dir`, not installed from a marketplace.
  An installed plugin lives under `~/.claude/plugins/cache/…`, which is also
  outside the working directories. That case was not measured.

**Row applied:** `sdd:build` reads the file and passes inline `script`.

> Note (2026-12-04, after the final review): the shipped `sdd:build` launches
> the workflow by name (`sdd:build`) first, and reads the file and passes inline
> `script` only as the fallback when the named launch is refused. The results
> above are unchanged.

**S3 — does not hold.** A first run in the single-commit scratch repository
could not tell the session HEAD from the default-branch tip or the first commit
(they were one SHA), so S3 was re-measured in a repository shaped like a real
project. A bare `origin` has `main` pushed, and a teammate's later push has
advanced `origin/main` past local `main`. The session is on a local `feature`
branch two commits ahead of local `main`: the first of those commits is pushed
as `origin/feature`, the second is not. No `worktree` setting is configured.
The five candidate starting points were all distinct:

| Candidate | SHA |
|---|---|
| first commit | `091160bd490f4527b95651c50c003cdb49850e87` |
| local `main` | `b5d1faa42b2e8ba92caf1a5706bd4f5203149ba7` |
| `origin/main` | `c515fa880009d449a8d3a7d246607be1c7823a3b` |
| `origin/feature` | `c5105cdd95cda547ba3402366550a8731acdb1a3` |
| local `feature` = session HEAD | `1282a0b4e619c4e5b620f7bb8deb98bff8b01388` |

A plugin agent started by `agent()` with `isolation: 'worktree'` reported:

- `git rev-parse HEAD`: `c515fa880009d449a8d3a7d246607be1c7823a3b`
- `git branch --show-current`: `worktree-wf_0894178f-a3d-1`
- `git rev-list -g HEAD | tail -1`: `c515fa880009d449a8d3a7d246607be1c7823a3b`
- `git merge-base HEAD main`: `b5d1faa42b2e8ba92caf1a5706bd4f5203149ba7`

**The worktree starts at `origin/main`, the remote default branch, not at the
session HEAD.** It contained neither of the feature commits. The agent wrote
nothing, and after the run the worktree and its branch
`worktree-wf_0894178f-a3d-1` were both gone: a worktree agent that leaves no
change leaves no branch. All refs are shared, so a branch an agent creates
inside its worktree (`probe/1` in the first run) is visible from the main
checkout.

Repair was then tested. The script passed the session HEAD SHA in the prompt,
and the agent's first command was
`git reset --hard 1282a0b4e619c4e5b620f7bb8deb98bff8b01388`. That put the
worktree on the session HEAD, with the unpushed commit included. After the
reset, however, `git rev-list -g HEAD | tail -1` still gave `c515fa8…`
(`origin/main`). The reflog read:

    1282a0b HEAD@{0}: reset: moving to 1282a0b4e619c4e5b620f7bb8deb98bff8b01388
    c515fa8 HEAD@{1}: reset: moving to HEAD
    c515fa8 HEAD@{2}:

The oldest HEAD reflog entry therefore names the default-branch tip, not the
commit the agent's work is based on. It is not a usable start commit.

`agent()` returns nothing about the worktree, so the script learns the branch
only from what the agent reports, and that branch follows the pattern
`worktree-wf_<run-id>-<n>`.

Two cases were not measured:

- Whether the base is chosen through `origin/HEAD` or by the name `main`. Here
  `origin/HEAD` pointed at `origin/main`, so the two could not be told apart.
- A repository with no remote.

Decision 1 below makes both irrelevant to correctness.

**Row applied:** the "If it does not" row, with one addition: before recording
its start ref, every worktree agent must first reset to a SHA passed in its
prompt. Without that reset, each worktree would start from `origin/<default>`,
without the earlier chunks' merged commits, and the start ref would record that
wrong base. The exact commands are fixed by the decisions below.

### Decisions following the results

These are controller decisions, dated 2026-12-04.

1. **Every worktree agent starts with two commands.** The first is
   `git reset --hard <sha>`, where the SHA is passed in the agent's prompt and
   is the feature branch tip at dispatch time. The second is
   `git update-ref refs/worktree/sdd-start HEAD`.
   - `refs/worktree/*` refs are per-worktree, so the write-guard hook can read
     the agent's start commit from that ref without knowing the feature or the
     chunk.
   - The build script threads the tip: it receives the initial tip in its
     `args`, and each merging agent returns the new tip.
2. **The reset is enforced after the fact, not trusted.** The per-branch check
   run before every merge fails any branch that does not descend from the start
   SHA it was given (`git merge-base --is-ancestor`).
3. **If `refs/worktree/sdd-start` is absent, the hook treats HEAD as the start
   commit.** This fallback is stricter, never looser.
