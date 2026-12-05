# SDD 2.0 Implementation Plan: one system specification, and a run

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `docs/sdd/spec/` the only specification of a project, make a change a diff to it whose build contract is computed from git, and add `sdd:run`, which drives several changes through spec, build and gate after one approval.

**Architecture:** `sddcheck.py` gains a model of areas, changes and runs, computes a change's delta and contract hash from git, and derives from the delta which existing tests may change. `build.js` takes the contract in place of a spec, records `unspecified` sabotage survivors, and can extend a plan instead of redoing it. `sdd:run` is a main-session skill that loops spec → cold check → approval → build → gate per change and stops at its first pause. `sdd:migrate` reaches marker 6 through a layout step, a derived specification the operator approves, and a `backfill.js` workflow.

**Tech Stack:** as 1.x: Markdown skills and agents; plain-JavaScript Workflow scripts; Python 3.11+ standard library; `unittest` and `node --test`; git.

**Spec:** `docs/superpowers/specs/2026-12-05-sdd-system-spec-design.md` (§ numbers below refer to it). It builds on `docs/superpowers/specs/2026-12-04-sdd-rewrite-design.md`, which stays the authority for what it does not change. Where a brief and the design disagree, the design wins.

## Global Constraints

- Plugin version `2.0.0`; layout marker `docs/.sdd-version` = `6`. The last 1.x commit is tagged `v1.2.0`.
- Names of areas, changes and runs match `[a-z0-9]+(-[a-z0-9]+)*`. Criterion token: `AC-<area>-<n>`.
- No criterion text is stored anywhere but `docs/sdd/spec/<area>.md` (anti-goal A1). No file written by a tool or agent copies a criterion's text; only ids travel. Prompts and JSON printed to stdout may carry text.
- Skills: frontmatter exactly `name`, `description` (with `Use when` and `Do not use`); at most 120 lines; no `references/`; no model names, effort or `VERDICT` tokens. Agents: frontmatter exactly `name`, `description`, `tools`, `color`; under 60 lines; four agents, no new one.
- No tool-call budgets, turn limits or chunk-size rules. `sddcheck.py` and the hook use the standard library only.
- Nothing in 2.0 adds a whole-suite test run per criterion or per test file across the whole specification. `focused_test_command` keeps its 1.2 meaning.
- `sdd:build` and `sdd:run` never push and never open a pull request.
- Commit subjects: implementer `feat(<change>):` / `fix(<change>):`; test writer `test(<change>):`; bookkeeping `chore(<change>): plan | merge … | close C<n> | amend plan | re-plan | gate`.
- Commits follow the operator's rules: conventional format, no `Co-Authored-By`, no generated-by line; `pre-commit run --all-files` passes before each commit.
- Work on branch `sdd-2.0` in a worktree, never on `main`. Do not push. Do not touch `/Users/pankaj/work/sui/alphafi/alpha-tradr`.
- British spelling. Comments wherever a reader would otherwise have to guess.

## Review Focus

Failure modes the design implies that are most likely to bite; each is pinned by a named test in the task shown.

1. **A reflowed criterion reads as modified**, which would license changing its tests. Text is compared after whitespace is normalised. → Task 2, `test_reflow_is_not_a_modification`.
2. **A criterion id is reused or minted twice**: a new id below the base's `next`, or `next` not above every id. → Task 2, `test_new_id_below_base_next_is_refused`.
3. **Area-name prefix collision**: `AC-auth-1` must not be read as area `auth-v2`'s, and a test naming `AC-auth-10` must not cover `AC-auth-1`. → Task 3, `test_token_is_matched_whole_across_areas`.
4. **The annotation licence is used to change a test**: an added line that is code with a trailing token comment, or any deleted line. → Task 4, `test_backfill_annotation_must_be_comment_only`.
5. **A criterion is edited after approval**: the recorded hash no longer matches and the gate must refuse, not build the edited contract. → Task 5, `test_gate_refuses_contract_edited_after_approval`.

## File Structure

```
plugins/sdd/tools/sddcheck.py          modify: areas, changes, runs, delta, contract hash, checks, CLI
plugins/sdd/hooks/write_guard.py       modify: both roles blocked from docs/sdd/spec/ and change.md
plugins/sdd/workflows/build.js         modify: contract inputs, unspecified, no-source chunks, amendment
plugins/sdd/workflows/backfill.js      create; workflows/baseline.js delete
plugins/sdd/agents/*.md                modify: contract wording; reviewer's cold check
plugins/sdd/skills/{spec,build,status,migrate}/SKILL.md   rewrite
plugins/sdd/skills/run/SKILL.md        create
plugins/sdd/.claude-plugin/plugin.json, .claude-plugin/marketplace.json, plugins/sdd/CHANGELOG.md
CLAUDE.md  README.md  CONTRIBUTING.md  rewrite the changed parts
tests/helpers.py                       modify: builders for areas, changes, runs
tests/test_sddcheck_{model,delta,coverage,integrity,gate,unfinished}.py
tests/test_write_guard.py  tests/test_plugin_shape.py  tests/test_fixture_project.py
tests/build.test.mjs  tests/backfill.test.mjs (replaces baseline.test.mjs)
tests/fixture-project/                 marker 6, area `pricing`, two request documents
docs/.sdd-version                      6;  docs/sdd/spec/README.md  (no areas)
```

`sddcheck.py` stays one file (the plugin ships one tool). Its sections keep their order: model, phase, coverage, history, sabotage, gate, CLI.

---

### Task 1: Tag, worktree, and the run-chaining spike

**Files:** none in the tree; ledger notes only.

- [ ] **Step 1:** `git tag v1.2.0 6ce8d91` (the last 1.x commit on `main`). Enter a worktree on branch `sdd-2.0` (it exists and holds the design and this plan).
- [ ] **Step 2: Spike 1 (§12.1), evidence first.** The 1.0 proof run already showed a skill launching a named workflow and continuing after its completion (`CONTRIBUTING.md`, Proof runs). What is not shown is three launches in a row in one session. Write a throwaway inline workflow that returns `{n: args.n}` from one agent, and a throwaway skill text that launches it three times, each after the previous completes, writing `n` to a scratch file each time. If the controller has no Workflow opt-in from the operator, record the spike as **not run**, plan Task 9 for the looping form, and keep the §12.1 fallback wording ready; the proof run in Task 13 then settles it.
- [ ] **Step 3: Spike 2 (§12.2).** Settled by reading: every isolated agent prompt in `build.js` begins `git reset --hard <sha>` (`resetTo`), and the 1.0 proof ran on `feature/discount`. Record "settled by 1.x behaviour" in the ledger.
- [ ] **Step 4:** Record both results in the ledger as rulings. No commit.

### Task 2: `sddcheck.py` model: areas, changes, runs, delta, contract hash, phase

**Files:**
- Modify: `plugins/sdd/tools/sddcheck.py` (replace `Spec`, `load_spec`, `list_features`, `feature_phase`, `_feature_dir`; keep `Config`, `Plan`)
- Modify: `tests/helpers.py`; rewrite `tests/test_sddcheck_model.py`; create `tests/test_sddcheck_delta.py`

**Interfaces — Produces:**

```python
NAME_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
TOKEN_RE  # (?<![\w-])AC-(<name>)-(\d+)(?![\w-]) ; group 1 area, group 2 number

@dataclass
class Criterion:  id: str; area: str; number: int; text: str   # text whitespace-normalised
@dataclass
class Area:       name: str; next: int; criteria: list[Criterion]; left_open: list[str]
@dataclass
class Change:     name: str; status: str; base: str; contract_sha256: str; approved_by: str
                  defects: list[str]        # criterion ids named under ## Defects
                  other_tests: list[str]    # paths under ## Other tests that change
                  body: str                 # the note with its frontmatter removed
@dataclass
class Delta:      added: list[Criterion]; modified: list[tuple[Criterion, Criterion]]  # (before, after)
                  removed: list[Criterion]; left_open_added: list[tuple[str, str]]     # (area, line)
                  left_open_removed: list[tuple[str, str]]
@dataclass
class Run:        name: str; status: str; base: str; changes: list[str]   # table order

def parse_area(name: str, text: str) -> Area
def load_system_spec(root: Path, ref: str | None = None) -> dict[str, Area]   # ref None: working tree; else `git show <ref>:<path>`
def list_changes(root: Path) -> list[str]
def load_change(root: Path, change: str) -> Change
def compute_delta(root: Path, base: str, head: str | None = None) -> Delta
def delta_json(delta: Delta) -> str                 # canonical: sorted by id, sort_keys, separators (",", ":")
def contract_hash(root: Path, change: str) -> str   # sha256(delta_json(base..HEAD) + "\n" + change.body)
def check_ids(root: Path, base: str) -> list[str]   # findings; [] when the id rules hold
def change_phase(root: Path, change: str) -> str
def list_runs(root: Path) -> list[str];  def load_run(root: Path, run: str) -> Run
def run_position(root: Path, run: str) -> str | None   # first change whose phase is not `pass`
```

`Plan.spec_sha256` is renamed `contract_sha256` (frontmatter key `contract_sha256:`). Paths: `docs/sdd/spec/<area>.md`, `docs/sdd/changes/<change>/`, `docs/sdd/runs/<run>/plan.md`. A criterion is a list item under `## Criteria` beginning `**AC-<area>-<n>**`; its text runs to the next list item or heading. An area file whose criteria name another area, or a duplicate id, raises `SddError`. `## Defects` and `## Other tests that change` hold `None.` or list items; a defect item must contain one token.

Phases, first match wins: `blocked` (report says so); `draft` (`status` not `approved`); `approval-stale` (approved, `contract_sha256` ≠ `contract_hash`); `approved` (no plan); `plan-stale` (plan's hash ≠ change's); `building`; `built`; then the report's status (`pass`/`fail`).

Helpers produced in `tests/helpers.py`: `write_area(repo, name, criteria: dict[int, str], next=None, left_open=())`, `write_change(repo, name, **frontmatter_and_sections)`, `approve(repo, name)` (sets status, writes the hash, commits), `write_run(repo, name, changes)`; `make_repo` writes marker `6`.

- [ ] **Step 1: Write the failing tests.** `test_sddcheck_model.py`: area parsing (multi-line criterion text, `next`, `left_open`), a criterion of another area raises, duplicate id raises, `load_system_spec(ref=<sha>)` reads the old tree, change note parsing (`None.` sections give empty lists), every phase, run parsing and `run_position`. `test_sddcheck_delta.py`:

```python
def test_added_modified_removed(self):
    # base: AC-p-1 "a", AC-p-2 "b"; head: AC-p-1 "a changed", AC-p-3 "c"
    d = compute_delta(repo, base)
    self.assertEqual([c.id for c in d.added], ["AC-p-3"])
    self.assertEqual([(b.text, a.text) for b, a in d.modified], [("a", "a changed")])
    self.assertEqual([c.id for c in d.removed], ["AC-p-2"])

def test_reflow_is_not_a_modification(self):
    # the same words re-wrapped across lines and re-indented
    self.assertEqual(compute_delta(repo, base).modified, [])

def test_left_open_lines_are_in_the_delta_and_the_hash(self):
    before = contract_hash(repo, "c")
    # append a line under `## Left open on purpose`, commit
    self.assertEqual(compute_delta(repo, base).left_open_added, [("p", "the wording of error messages")])
    self.assertNotEqual(contract_hash(repo, "c"), before)

def test_purpose_prose_is_not_in_the_hash(self): ...        # editing ## Purpose leaves contract_hash unchanged
def test_hash_changes_with_the_note_body_not_its_frontmatter(self): ...
def test_new_id_below_base_next_is_refused(self):
    # base next: 3; head adds AC-p-2 (a retired number)
    self.assertTrue(any("AC-p-2" in f for f in check_ids(repo, base)))
def test_next_must_exceed_every_id(self): ...               # head has AC-p-3 with next: 3 -> finding
def test_delta_json_is_stable(self): ...                    # same delta built in two orders -> equal strings
```

- [ ] **Step 2:** Run `python3 -m unittest tests.test_sddcheck_model tests.test_sddcheck_delta`; expect failures on the missing names.
- [ ] **Step 3: Implement** the interfaces above. `load_system_spec(ref=...)` lists area files with `git ls-tree --name-only <ref> docs/sdd/spec/` and reads each with `git show`; a base with no `docs/sdd/spec/` is an empty specification. Comment the token regex's lookarounds (they are what Review Focus 3 rests on).
- [ ] **Step 4:** Run the two test modules; expect pass. Other test modules still fail to import: expected until Tasks 3 to 5.
- [ ] **Step 5: Commit** `feat(tools): model areas, changes and runs, and compute a change's delta`. (Until Task 5 the pre-commit unit-test hook fails on the unconverted modules; commit Tasks 2 to 5 with `SKIP=python-unit-tests pre-commit run --all-files` and say so in each report. Check the hook id in `.pre-commit-config.yaml` first.)

### Task 3: Gate check 2 over the whole specification

**Files:** Modify `sddcheck.py` (coverage section); rewrite `tests/test_sddcheck_coverage.py`.

**Interfaces — Consumes:** `load_system_spec`, `Delta`, `Change`, `TOKEN_RE`. **Produces:**

```python
def check_coverage(root: Path, cfg: Config, spec: dict[str, Area]) -> list[str]
    # findings: each criterion no tracked test file names; each token in a test file the spec lacks
def touched_ids(delta: Delta, change: Change) -> set[str]      # added ∪ modified(after) ∪ defects
def probe_collection(root, cfg, ids: set[str], announce=None) -> list[str]
    # as 1.x (overwrite, expect failure, restore in finally, signals trapped) but only for files naming an id in `ids`
```

- [ ] **Step 1: Failing tests:**

```python
def test_every_criterion_in_every_area_needs_a_test(self): ...   # two areas, one id unnamed -> one finding naming it
def test_token_is_matched_whole_across_areas(self):
    # areas `auth` (AC-auth-1) and `auth-v2` (AC-auth-v2-1); tests name only AC-auth-10 and AC-auth-v2-1
    self.assertEqual(len([f for f in check_coverage(repo, cfg, spec) if "AC-auth-1 " in f + " "]), 1)
def test_dangling_token_is_a_finding(self): ...                  # a test names AC-p-9, the spec has no such id
def test_probe_runs_only_on_files_naming_touched_ids(self):
    # three naming files, ids={"AC-p-3"} named by one; the announce line lists exactly that file
def test_probe_restores_on_failure_and_signal(self): ...         # keep the 1.x cases, re-pointed at `ids`
```

- [ ] **Step 2:** Run the module; expect failures. **Step 3:** Implement; the scan reads each tracked test file once and maps file → ids. **Step 4:** Run; expect pass.
- [ ] **Step 5: Commit** `feat(tools): cover the whole specification and probe only the change's tests`.

### Task 4: Gate check 3 licensed by the delta

**Files:** Modify `sddcheck.py` (history section); rewrite `tests/test_sddcheck_integrity.py`.

**Interfaces — Consumes:** `compute_delta`, `load_change`, `check_ids`. **Produces:**

```python
def licensed_ids(delta: Delta, change: Change) -> set[str]     # modified(before) ∪ removed ∪ defects
def check_history(root, cfg, change: Change, base: str, head: str) -> list[str]
def check_branch(root, cfg, change: Change, role: str, start: str, head: str) -> list[str]   # 1.x rules, renamed inputs
def annotation_only(root: Path, commit: str, rel: str) -> bool
    # True when the commit's diff to `rel` deletes no line and every added line, after leading
    # whitespace, starts with one of  #  //  --  ;  %  /*  *  and contains a criterion token
```

Rule: a test file that existed at `base` may be modified, renamed or deleted only by a `test(<change>):` commit, and only if at `base` it named an id in `licensed_ids`, or its path is in `change.other_tests`. For the change named `backfill` only, a `test(backfill):` commit may also change an existing test file when `annotation_only` holds. Merge commits are inspected as in 1.x. The implementer-ownership rule is unchanged. `check_history` also returns `check_ids` findings. `is_sdd_state` already covers `docs/sdd/`; keep it, so neither role may touch the specification or the note.

- [ ] **Step 1: Failing tests:**

```python
def test_test_naming_a_modified_criterion_may_change(self): ...
def test_test_naming_only_untouched_criteria_may_not_change(self): ...   # same change, other file -> finding
def test_defect_licenses_the_tests_of_its_criterion(self): ...
def test_other_tests_section_licenses_a_listed_path_only(self): ...
def test_rename_and_delete_count(self): ...                              # R and D on an unlicensed file -> findings
def test_implementer_commit_never_licensed(self): ...                    # feat(c): touching a licensed file -> finding
def test_backfill_annotation_must_be_comment_only(self):
    ok   = "    # AC-p-1\n"                       # added comment line
    bad1 = "    assert total == 0  # AC-p-1\n"    # code with a trailing token
    bad2 = deleting any line
    # change "backfill": ok -> no finding; bad1, bad2 -> finding. Change "other": ok -> finding.
def test_id_rules_are_part_of_the_history_check(self): ...
```

- [ ] **Step 2 to 4:** run (fail), implement, run (pass).
- [ ] **Step 5: Commit** `feat(tools): license test changes from the delta`.

### Task 5: Check 4, the gate, `unfinished` and the CLI

**Files:** Modify `sddcheck.py` (sabotage, gate, CLI, module docstring); rewrite `tests/test_sddcheck_gate.py`, `tests/test_sddcheck_unfinished.py`; fix `tests/test_helpers.py`.

**Interfaces — Produces:**

```python
SABOTAGE_OUTCOMES = ("caught", "test-added", "equivalent", "survived", "unspecified")
def check_sabotage(root, change: str) -> list[str]        # findings for `survived`, `unspecified`, a ticked chunk with no entry
def amendment(root, change: str) -> dict                  # {"additive": bool, "added": [ids], "left_open_added": [[area, line]]}
def run_gate(root, change: str, base: str | None = None, announce=None) -> GateResult   # base defaults to change.base
def verify_all(root, cfg, announce=None) -> list[str]     # check_coverage + probe over every naming file
```

`amendment` compares the delta at the commit that added `plan.md` (`git log --diff-filter=A --format=%H -- <plan path>`) with the delta at `HEAD`; `additive` is true when nothing was modified or removed relative to the planned delta, no planned addition changed text, and no left-open line was removed. Approved-state findings, in order: status not `approved`; `contract_sha256` ≠ `contract_hash` ("the contract was edited after approval; approve it again with sdd:spec"); a change with an empty delta and no defects; no plan; plan hash stale; unticked chunks. `classify_subject` treats `chore(<change>): amend plan` as a boundary. Any subcommand in a project whose marker is not `6` exits 2 with `marker <n>: run sdd:migrate`.

CLI: `status` (one `change\tphase` line per change, then one `run\t<name>\t<position or done>` line per run, then `spec\t<areas>\t<criteria>`), `delta <change>`, `contract-hash <change>`, `amendment <change>`, `coverage`, `test-integrity --change --role --start --head`, `sabotage <change>`, `gate <change> [--base]`, `unfinished <change> [--base]`, `verify-all`.

- [ ] **Step 1: Failing tests,** including:

```python
def test_gate_refuses_contract_edited_after_approval(self):
    approve(repo, "c"); edit one criterion's text; commit
    r = run_gate(repo, "c")
    self.assertFalse(r.passed); self.assertTrue(any("edited after approval" in f for f in r.findings))
def test_unspecified_entry_fails_the_sabotage_check(self): ...
def test_amendment_additive_and_not(self): ...            # add a criterion -> additive; reword a planned one -> not
def test_amend_plan_commit_is_a_boundary_for_unfinished(self): ...
def test_marker_five_is_refused_with_the_migrate_message(self): ...
def test_gate_passes_on_a_complete_change(self): ...      # all four checks, report status rewritten to pass
def test_verify_all_probes_every_naming_file(self): ...
def test_status_lists_changes_runs_and_totals(self): ...
```

- [ ] **Step 2 to 4:** run (fail), implement, run the whole Python suite (`python3 -m unittest discover -s tests -t .`); the sddcheck modules pass. `test_plugin_shape.py` and `test_fixture_project.py` may still fail until Tasks 8 to 12.
- [ ] **Step 5: Commit** `feat(tools): gate a change against its approved contract`.

### Task 6: The write hook

**Files:** Modify `plugins/sdd/hooks/write_guard.py`, `tests/test_write_guard.py`.

- [ ] **Step 1: Failing tests:** for each role, a write to `docs/sdd/spec/pricing.md` and to `docs/sdd/changes/c/change.md` is denied with a reason naming `sdd:spec`; a write to `docs/sdd/changes/c/plan.md` by a role is unchanged from 1.x behaviour; no role, no config, unreadable input and an old Python all still allow.
- [ ] **Step 2 to 4:** run (fail), add the two path rules ahead of the role-specific rules, run (pass).
- [ ] **Step 5: Commit** `feat(hooks): keep build agents out of the specification and the change note`.

### Task 7: `build.js`: the contract, `unspecified`, and chunks that change no source

**Files:** Modify `plugins/sdd/workflows/build.js`, `tests/build.test.mjs`.

**Interfaces — Consumes:** CLI `test-integrity --change`. **Produces** (workflow `args`): `change` (was `feature`), `base`, `head`, `testCommand`, `mutationCommand`, `focusedTestCommand`, `pluginRoot`, `chunks`, `maxAttempts`, `maxReviewRounds`, and

```js
contract: {
  added:    [{id, text}],
  modified: [{id, before, after}],
  removed:  [{id, text}],
  leftOpenAdded: [{area, line}],
  defects:  [{id, detail}],
}
```

`args.contract` is required; a contract with nothing added, modified or removed and no defects throws. Result entries in `sabotage` may carry `outcome: 'unspecified'` with `question`.

- [ ] **Step 1: Failing tests** in `build.test.mjs` (extend `A()` with a `contract`):
  - `the planner, implementer and test writer are given the contract`: each prompt contains an added criterion's id and text; the test-writer prompt contains a modified criterion's `before` and `after` and the words telling it to change or delete the existing tests naming modified and removed ids; no prompt mentions `spec.md`.
  - `a defect is given to both sides as a failing test to write and a fix to make`.
  - `the classifier may answer unspecified, which is recorded and does not block`: `classify` stub returns `{id, ruling: 'unspecified', question: 'Q'}`; result status `built`; the entry has `outcome: 'unspecified'`; no `kill-test` label was dispatched for it.
  - `the classifier is shown the left-open lines of the areas` (prompt contains "Left open on purpose").
  - `a chunk with no source diff is sabotaged through its Paths`: `merge` stub reports `sourceChanged: false`; the `sabotage:C1` prompt names the chunk's `paths` and its criteria and does not block as `integrity`.
  - `a contract with nothing in it is refused`.
  - Rename expectations from `feat(f):` to the change name throughout.
- [ ] **Step 2:** `node --test "tests/**/*.test.mjs"`; expect the new tests to fail.
- [ ] **Step 3: Implement.** `CLASSIFY` schema: `rulings: [{id, ruling: 'equivalent' | 'unspecified' | 'test', reason, question}]`. `MERGE` schema gains `sourceChanged: boolean` (the merge agent reports whether `git diff --name-only <preMerge>..HEAD` lists any file outside the test globs and `docs/sdd/`). `sabotagePrompt` branches on it. `specPath()` becomes a note path helper plus a `describeContract()` used by `planPrompt`, `implPrompt`, `testsPrompt`, `arbiterPrompt`, `classifyPrompt` and `reviewPrompt`. Update the header comment.
- [ ] **Step 4:** Run; expect pass. **Step 5: Commit** `feat(workflows): build from a change's contract and record unspecified behaviour`.

### Task 8: `build.js`: additive amendment

**Files:** Modify `build.js`, `tests/build.test.mjs`.

**Interfaces — Produces:** `args.amend: null | {added: [{id, text}], ledger: [{id, chunk, behaviour, outcome, reason}]}`. With `amend` set, `chunks` holds the existing plan (all `done`).

- [ ] **Step 1: Failing tests:**
  - `an amendment appends chunks and keeps finished ones`: with `amend.added` of one criterion, the first label is `plan-amend`; its prompt names the added criterion, tells the agent to append chunks numbered after the last, to write the new `contract_sha256` into `plan.md`, and to commit `chore(<change>): amend plan`; `impl:C1` is never dispatched; the appended chunk is built.
  - `unspecified ledger entries are reclassified first`: `reclassify:C1` is dispatched with the entry; a ruling `equivalent` updates the entry in the returned ledger; a ruling `test` enters the kill flow for `C1`; a ruling `unspecified` stays.
  - `an amendment that adds only left-open lines plans nothing` (`amend.added` empty: no `plan-amend`, reclassify only, then review).
- [ ] **Step 2 to 4:** run (fail), implement (`PLAN_AMEND` reuses the `PLAN` schema; reclassify reuses `classifyPrompt` and `kill`), run (pass).
- [ ] **Step 5: Commit** `feat(workflows): extend a plan for an additive amendment`.

### Task 9: Agents and the skills `spec`, `build`, `status`

**Files:** Modify `plugins/sdd/agents/{implementer,test-writer,saboteur,reviewer}.md`; rewrite `plugins/sdd/skills/{spec,build,status}/SKILL.md`; modify `tests/test_plugin_shape.py`.

- [ ] **Step 1: Failing shape tests** (each asserts phrases, line breaks read as spaces):
  - spec: `docs/sdd/spec/`, `AC-<area>-<n>`, `next:`, `## Left open on purpose`, `change.md`, `## Assumptions`, `## Defects`, `## Other tests that change`, `contract-hash`, `approved_by: operator`, `docs/sdd/runs/`, and that a project with existing code and no marker is pointed to `sdd:migrate`.
  - build: refuses on `approval-stale`; passes `contract:` built from `sddcheck.py delta`; launches with `amend:` when `sddcheck.py amendment` says additive and re-plans otherwise; the report has `## Unspecified behaviour`; `never pushes`.
  - status: the phase table has `draft`, `approved`, `approval-stale`; mentions runs and the totals line.
  - agents: test-writer says it changes or deletes tests naming modified or removed criteria; reviewer names the cold check of a change; frontmatter and length rules still hold.
- [ ] **Step 2:** Run `tests.test_plugin_shape`; expect failures.
- [ ] **Step 3: Write the skills and agent edits** from design §7.2 to §7.6. `sdd:spec` works on the change's branch, edits area files and the index line, records `base:` (the commit the branch left its parent), and at approval runs `contract-hash`, writes it with `status: approved` and `approved_by: operator`, and commits `docs(<change>): approve`. For several changes it writes the run plan and stops after one change, naming `sdd:run` as the unattended route. `sdd:build` builds `contract` from `delta` plus the note's defects, and writes `## Unspecified behaviour` (each entry's question) between Sabotage and Review.
- [ ] **Step 4:** Run the shape tests and `claude plugin validate plugins/sdd`; expect pass. **Step 5: Commit** `feat(skills): spec and build a change against the system specification`.

### Task 10: The skill `sdd:run`

**Files:** Create `plugins/sdd/skills/run/SKILL.md`; modify `.claude-plugin/marketplace.json`, `tests/test_plugin_shape.py`.

- [ ] **Step 1: Failing shape tests:** the skill names the run plan path and its `status: approved` gate; lists the four ask-rule conditions (assert each: "two reasonable readings", "the plan did not name", "security, loss of data or money", "nothing written settles it"); lists the four approval conditions including `## Other tests that change` being `None.` and no unplanned left-open line; says `approved_by: run`; dispatches the reviewer once ("one pass"); says a pause stops the whole run; says it resumes from disk with `sdd:run <run>`; says `never pushes`; the marketplace lists five skills.
- [ ] **Step 2:** run (fail). **Step 3: Write the skill** from §7.7, in its numbered order. Stacking: each change branches from the tip of the change before it. Blocked handling as §7.7 step 2.6. If Task 1's spike was not run or failed, write the §12.1 fallback form (one change per invocation, ending with the command to run again) and say which in the report. The cold check is an `Agent` call to `sdd:reviewer` with the change name, `sddcheck.py delta` output and the note path. **Step 4:** run (pass), `claude plugin validate`.
- [ ] **Step 5: Commit** `feat(skills): add sdd:run to drive several changes after one approval`.

### Task 11: `backfill.js` and `sdd:migrate`

**Files:** Create `plugins/sdd/workflows/backfill.js`, `tests/backfill.test.mjs`; delete `workflows/baseline.js`, `tests/baseline.test.mjs`; rewrite `plugins/sdd/skills/migrate/SKILL.md`; modify `tests/test_plugin_shape.py`, `plugins/sdd/agents/saboteur.md` (drop the baseline wording).

**Interfaces — Produces** (workflow `sdd:backfill`): args `{base, head, testCommand, focusedTestCommand, pluginRoot, maxAttempts, areas: [{name, criteria: [{id, text}], paths: [string], done: boolean}]}`; returns

```js
{status: 'done' | 'disputed' | 'blocked', head,
 blocked: null | {kind, where, detail},
 areas: [{name, disputes: [{id, test, failure}], closed: boolean}],
 sabotage: [{id, chunk, behaviour, outcome, reason, question}]}   // chunk is the area's chunk id
```

Per area, in order, one at a time: `tests:<area>` (test writer in a worktree, branch `sdd/backfill/<area>/tests`, commits `test(backfill):`) → `merge:<area>` (merges, runs the test command, runs `test-integrity --change backfill --role test-writer`, reports failing tests) → a failing new test becomes a dispute and the area is left unclosed, the run continuing with the next area → `sabotage:<area>` over the area's `paths`, then classify, kill test and verify as in `build.js` → `close:<area>` ticks the area's chunk in `docs/sdd/changes/backfill/plan.md` and writes its ledger entries. `status` is `disputed` when any area has a dispute and none blocked.

- [ ] **Step 1: Failing Node tests:** the label order for one clean area; a failing new test yields a dispute and no `close` for that area while the next area still runs; the tests prompt tells the writer that an existing test may only gain comment lines carrying a token; sabotage prompts name the area's paths and use the focused command when given; an agent returning `null` blocks as `agent-died`; `done` areas are skipped.
- [ ] **Step 2 to 4:** run (fail), implement, run (pass). The sabotage prompt builders are written again here (a workflow script cannot import); a test asserts the classifier's three rulings match `build.js`'s by reading both files.
- [ ] **Step 5: Shape tests for migrate, then the skill** (§8): refusals first and unchanged in kind; from marker 5, each `pass` feature becomes an area with its ids kept, later `## Behaviour that changes` entries applied with the operator confirming each, a `spec-draft` or `spec-approved` feature becomes a draft change, a feature that is `building`, `built`, `fail` or `blocked` is refused; from 0.x the 1.x steps first; from a project with code and no marker, the config then derive. Derive writes the areas and the `backfill` change (one chunk per area), and takes the operator's approval. Then launch `sdd:backfill`, put disputes and `unspecified` entries to the operator, resume; a dispute ruled a code bug is marked as an expected failure and listed. The marker is written only after `gate backfill` passes. If the text cannot fit 120 lines, move §8.3 and §8.4 into `plugins/sdd/skills/backfill/SKILL.md`, add it to the marketplace and the shape tests, and say so in the report.
- [ ] **Step 6:** run all suites and `claude plugin validate`. **Commit** `feat(skills): migrate to marker 6 by deriving and backfilling the specification`.

### Task 12: Fixture, documents and manifests

**Files:** `tests/fixture-project/**`, `tests/test_fixture_project.py`, `CLAUDE.md`, `README.md`, `CONTRIBUTING.md`, `plugins/sdd/CHANGELOG.md`, `plugins/sdd/.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `docs/.sdd-version`, `docs/sdd/spec/README.md`.

- [ ] **Step 1: Fixture.** Marker `6`. `docs/sdd/spec/README.md` and `docs/sdd/spec/pricing.md` (`next: 3`, `AC-pricing-1` and `AC-pricing-2` describing `subtotal`, each named in `tests/test_pricing.py`). Remove `docs/sdd/discount/`. Add `requests/discount.md` (the 1.0 discount feature as a request: three behaviours) and `requests/two-changes.md` (discount, then a `tax(total, region)` function; it contains one point the code and document settle, and one that nothing settles: the rounding rule for tax). Update `test_fixture_project.py`: copied to a temporary repository, `sddcheck.py status` prints `spec\t1\t2`, `coverage` exits 0, no change exists, `src/pricing.py` has no `discount`.
- [ ] **Step 2: Documents.** `CLAUDE.md`: structure, the cycle (change, contract, run), the gate's four checks as changed, on-disk formats (§7.2), conventions, known limits (add: hand-run parallel changes must re-base and re-approve; the run stops at its first pause; `verify-all` is not part of the gate). `README.md`: the cycle, "Start from a larger idea" rewritten around `sdd:run`, migration, the stop states (`approval-stale`, unspecified behaviour), CI (`gate`, `verify-all`). `CONTRIBUTING.md`: the proof procedure of Task 13 and an empty `2.0` entry under Proof runs. `CHANGELOG.md`: `2.0.0 (breaking)` with a 1.x → 2.0 table (feature → change, `spec.md` → area files plus `change.md`, `features.md` → run plan, baseline → backfill, phases renamed). Versions to `2.0.0`. This repository: marker `6`, `docs/sdd/spec/README.md` saying it has no areas (§8.6).
- [ ] **Step 3:** `pre-commit run --all-files` with no skips; expect every hook to pass.
- [ ] **Step 4: Commit** `docs: describe 2.0 and move the fixture to marker 6`.

### Task 13: Proof runs (the operator's, recorded by the controller)

**Files:** `CONTRIBUTING.md` (Proof runs).

- [ ] **Step 1:** Tell the operator the three runs and their commands, on a scratch copy of the fixture with the plugin loaded by `--plugin-dir`: (a) `/sdd:spec` from `requests/discount.md`, approve, `/sdd:build discount`; expect gate `pass`, an area file with five criteria, tests naming them. (b) On a fresh copy, `/sdd:run requests/two-changes.md`; expect one plan approval, the tax rounding question asked (a pause), the settled point recorded under `## Assumptions`, two stacked branches, nothing pushed. This also settles spike 1. (c) `/sdd:migrate` in `alpha-tradr` on a branch kept apart, with `focused_test_command` set first.
- [ ] **Step 2:** Wait for the operator's results. Record what was run and observed; fix what the runs expose, each fix its own commit with a test where one can pin it.

---

## Self-review notes

- Coverage of the design: §7.2 → Tasks 2, 9; §7.3 → Tasks 2, 5; §7.4 → Tasks 9, 10, 11; §7.5 → Tasks 3, 4, 5; §7.6 → Tasks 7, 8; §7.7 → Task 10; §7.8 → Task 9; §8 → Task 11; §9 → all; §10 → Tasks 12, 13; §12 → Task 1 (spike 3 is covered by Task 3's scan reading each file once; no separate measurement).
- The spec's A1 is held by the Global Constraints line and by `amendment` reading git, not a stored copy of the delta.
