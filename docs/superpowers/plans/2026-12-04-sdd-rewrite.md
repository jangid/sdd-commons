# SDD 1.0 Rewrite Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the `sdd` plugin's ten prose-driven skills and 12,600 lines of tooling with four short skills, four agents, one Workflow script, one hook and one gate script, so that every cycle ends in independently written tests that are shown to fail when the code is wrong.

**Architecture:** `sdd:spec` produces a human-approved spec. `sdd:build` launches `workflows/build.js`, which sequences agents (implementer and test writer in separate worktrees, saboteur, cold reviewer) and returns a JSON result. The skill then runs `tools/sddcheck.py gate` in the main session; that command, not the workflow, decides pass or fail. A `PreToolUse` hook blocks out-of-role writes before they happen.

**Tech Stack:** Markdown skills and agents; one JavaScript Workflow script (plain JS, no Node APIs); Python 3.11+ standard library only (`tomllib`, `unittest`, `subprocess`); `node --test` for the workflow's control-flow tests; git.

**Spec:** `docs/superpowers/specs/2026-12-04-sdd-rewrite-design.md` — read it first; section numbers below (§) refer to it.

## Global Constraints

- Plugin name `sdd`, marketplace `sdd-commons`, version `1.0.0`. Layout marker `docs/.sdd-version` = `5`.
- No agent file sets `model`. No skill, agent or script contains a tool-call budget, turn limit or chunk-size rule.
- Python tools use the standard library only and run on Python 3.11+. No third-party test runner.
- The plugin ships exactly one tool, `tools/sddcheck.py`. Tests live at the repository root under `tests/`, outside the installed plugin.
- A skill body stays under about 120 lines and has no `references/` directory.
- The hook must **allow** every call it does not positively recognise: no agent role, no `.sdd/config.toml`, unreadable input. It is installed in every project that has the plugin.
- `sdd:build` never pushes and never opens a pull request. No run edits `spec.md`.
- Acceptance-criterion token: `AC-<feature>-<n>`; `<feature>` matches `[a-z0-9]+(-[a-z0-9]+)*`.
- Commit subjects: implementer commits start `feat(<feature>):` or `fix(<feature>):`; test-writer commits start `test(<feature>):`. Gate check 3 depends on this.
- Commits follow the operator's rules: conventional format, no `Co-Authored-By`, no generated-by line; run `pre-commit run --all-files` before each commit once Task 2 has replaced the gate.
- Work on branch `sdd-1.0`, never on `main`. Do not push; do not touch `/Users/pankaj/work/sui/alphafi/alpha-tradr` (use a clone).

## Review Focus

Failure modes the spec implies that are most likely to bite; each is pinned by a named test in the task shown.

1. **Token prefix collision** — `AC-auth-1` must not be satisfied by a test naming `AC-auth-10` or `AC-auth-v2-1`. → Task 4, `test_token_is_matched_whole`.
2. **Hook fires in a non-SDD project or the main session** — no config, no `agent_type`, or a path outside the repo must be allowed silently. → Task 7, `test_allows_when_unrecognised`.
3. **A test is weakened by rename or deletion, not edit** — `R` and `D` statuses count as modification. → Task 5, `test_rename_and_delete_count`.
4. **The test command is missing, or is a shell line with `&&`** — the gate reports check 1 failed; it does not crash or pass. → Task 6, `test_gate_test_command_failure_modes`.
5. **A workflow agent dies and returns `null`** — the run ends `blocked` with kind `agent-died`; it never reads as progress. → Task 9, `null agent result blocks the run`.

## File Structure

```
.claude-plugin/marketplace.json        modify — four skills, four agents
.pre-commit-config.yaml                rewrite — hygiene + plugin validate + both test suites
CLAUDE.md  README.md  CONTRIBUTING.md  rewrite for 1.0
plugins/sdd/
  .claude-plugin/plugin.json           version 1.0.0, new description
  CHANGELOG.md                         1.0.0 entry with old-name → new-name table
  skills/{spec,build,status,migrate}/SKILL.md
  agents/{implementer,test-writer,saboteur,reviewer}.md
  workflows/build.js                   the build driver
  workflows/baseline.js                one-off sabotage baseline (migrate, optional)
  hooks/hooks.json
  hooks/write_guard.py                 PreToolUse decision
  tools/sddcheck.py                    config, spec/plan parsing, four gate checks, CLI
tests/
  helpers.py                           temp-repo builders shared by Python tests
  test_sddcheck_*.py  test_write_guard.py
  workflow_harness.mjs                 runs a workflow script against stubbed agents
  build.test.mjs  baseline.test.mjs
  fixture-project/                     tiny project with a planted defect, for the manual end-to-end run
```

Deleted in Task 2: the ten old skill directories, `agents/chunk-verifier.md`, `agents/red-team.md`, every file under `plugins/sdd/tools/`, `docs/requirements/`, `docs/spec/`, `docs/research/`, `docs/ws/`, `docs/spikes/`, `.sdd/`.

## On-disk formats (shared by all tasks)

`.sdd/config.toml`
```toml
test_command = "make test"
source_globs = ["src/**"]
test_globs = ["tests/**"]
mutation_command = ""        # optional; empty means none
```

`docs/sdd/<feature>/spec.md` — frontmatter `feature:`, `status: draft | approved`. Required headings: `## Acceptance criteria` (each criterion a list item beginning `**AC-<feature>-<n>**`) and `## Behaviour that changes` (the single word `None.` or a list).

`docs/sdd/<feature>/plan.md` — frontmatter `feature:`, `spec_sha256:`, `base:` (the commit the feature branch left `main` at). One line per chunk: `- [ ] **C<n>** — <title>`, followed by indented `AC:`, `Interface:`, `Paths:`, `Depends on:` lines.

`docs/sdd/<feature>/sabotage.json` — `{"entries": [{"id": "C1-1", "chunk": "C1", "behaviour": "...", "outcome": "caught|test-added|equivalent|survived", "reason": "..."}]}`.

`docs/sdd/<feature>/report.md` — frontmatter `feature:`, `status: pass | fail | blocked`, `base:`, `head:`; body sections `## Summary`, `## Counts`, `## Changed existing tests`, `## Equivalent sabotage edits`, `## Dropped and advisory findings`, `## Gate`.

Branch names, published explicitly by each agent with `git branch -f <name> HEAD`: `sdd/<feature>/C<n>/impl` and `sdd/<feature>/C<n>/tests`. The tests branch holds everything before the chunk plus the chunk's tests and never the chunk's implementation; every later test repair for that chunk starts from it (§7.4).

---

### Task 1: Three spikes

**Files:**
- Create (throwaway, scratch directory, not committed): a minimal plugin with one agent, one `hooks/hooks.json` that appends its stdin to a log file, and one `workflows/probe.js`
- Modify: `docs/superpowers/specs/2026-12-04-sdd-rewrite-design.md` §12 — append a `### Results` subsection

**Interfaces:**
- Produces: three recorded facts that Tasks 7, 9 and 11 read from §12 Results.

- [ ] **Step 1: Build the probe.** In a scratch git repository, load the throwaway plugin with `claude -p --plugin-dir <dir>` and have it run `probe.js`, which calls `agent()` twice: once with `agentType: '<plugin>:<agent>'` and `isolation: 'worktree'`, once with neither. Each agent writes one file, runs `git rev-parse HEAD`, `git branch --show-current` and `git rev-list -g HEAD | tail -1`, runs `git branch -f probe/<n> HEAD`, and returns those values through a schema.
- [ ] **Step 2: Record S1** — did the hook log receive a `PreToolUse` entry for each agent's `Write`, and what exact strings were in `agent_type` and `cwd`.
- [ ] **Step 3: Record S2** — launch the same script from a skill in the plugin as `scriptPath: ${CLAUDE_PLUGIN_ROOT}/workflows/probe.js`; record whether it ran without an added permission step. If not, try the skill reading the file and passing it as inline `script`.
- [ ] **Step 4: Record S3** — the worktree agent's start commit versus the session HEAD, whether `probe/<n>` is visible from the main checkout after the run, and whether `git rev-list -g HEAD | tail -1` equalled the start commit.
- [ ] **Step 5: Apply the decision rules and write them into §12 Results.**

| Spike | If it holds | If it does not |
|---|---|---|
| S1 | Task 7 matches roles on the recorded `agent_type` string | Task 7 still ships (it covers Agent-tool dispatch); the per-branch check in Task 5 is the only enforcement inside a workflow, and §7.6 is amended to say so |
| S2 | `sdd:build` passes `scriptPath` | `sdd:build` reads the file and passes inline `script` |
| S3 start commit | Task 7 uses the oldest HEAD reflog entry as the agent's start commit | The implementer and test-writer prompts in Task 9 begin with `git branch -f sdd/<feature>/C<n>/start HEAD`, and Task 7 reads that ref |

- [ ] **Step 6: Commit** — `docs(design): record the three spike results`.

### Task 2: Tag, branch, clear the old tree, minimal commit gate

**Files:**
- Delete: everything listed under "Deleted in Task 2" above
- Rewrite: `.pre-commit-config.yaml`
- Modify: `.claude-plugin/marketplace.json` (empty `skills` and `agents` arrays for now), `.gitignore` (drop the `.sdd/telemetry.jsonl` line)
- Create: `tests/__init__.py`, `tests/helpers.py`

**Interfaces:**
- Produces, in `tests/helpers.py`:
  - `make_repo(tmp: Path, config: dict | None = DEFAULT_CONFIG) -> Path` — `git init`, identity set, one initial commit containing `src/app.py`, `tests/test_app.py` and, unless `config is None`, `.sdd/config.toml`. `DEFAULT_CONFIG` is the example in "On-disk formats" with `test_command = "true"`.
  - `write_spec(repo: Path, feature: str, acs: int = 2, status: str = "approved", changes: str = "None.") -> Path`
  - `write_plan(repo: Path, feature: str, chunks: int = 2, ticked: int = 0, spec_sha: str | None = None) -> Path` — `spec_sha=None` means the real hash.
  - `commit(repo: Path, subject: str, files: dict[str, str | None]) -> str` — writes (or, for `None`, deletes) the files, commits, returns the sha.
  - `git(repo: Path, *args: str) -> str`

- [ ] **Step 1:** `git tag v0.2.0-final` on current `main`; `git switch -c sdd-1.0`.
- [ ] **Step 2:** Delete the listed paths with `git rm -r`.
- [ ] **Step 3:** Rewrite `.pre-commit-config.yaml`: keep the four upstream hygiene hooks and the `\.claude/` and `docs/superpowers/` exclusions; replace the two local hooks with three — `python3 -m unittest discover -s tests -t .`, `node --test tests/`, and `claude plugin validate plugins/sdd` — each `pass_filenames: false`, `always_run: true`.
- [ ] **Step 4:** Write `tests/helpers.py` with the five helpers above.
- [ ] **Step 5:** Run `python3 -m unittest discover -s tests -t .` — expected: `Ran 0 tests`, exit 0. Run `pre-commit run --all-files` — expected: all pass (the two test hooks with nothing to run; if `node --test` exits non-zero on an empty directory, add `tests/smoke.test.mjs` with one passing test).
- [ ] **Step 6: Commit** — `refactor!: remove the 0.2.0 skills, tools and cycle records ahead of the 1.0 rewrite`.

### Task 3: `sddcheck.py` — config, spec, plan, phase

**Files:**
- Create: `plugins/sdd/tools/sddcheck.py`
- Test: `tests/test_sddcheck_model.py`

**Interfaces:**
- Produces:
  - `class SddError(Exception)`
  - `@dataclass Config(test_command: str, source_globs: list[str], test_globs: list[str], mutation_command: str)`
  - `load_config(root: Path) -> Config` — raises `SddError` when the file is missing, is not valid TOML, or lacks `test_command` or `test_globs`.
  - `is_test_path(cfg: Config, rel: str) -> bool` — `**` matches any number of directories.
  - `@dataclass Spec(feature: str, status: str, ac_ids: list[str], changes_behaviour: bool, sha256: str)`
  - `load_spec(root: Path, feature: str) -> Spec` — `ac_ids` are the distinct `AC-<feature>-<n>` tokens under `## Acceptance criteria`, in order; `changes_behaviour` is false only when the `## Behaviour that changes` section's text is `None.`; `sha256` is of the file's bytes.
  - `@dataclass Plan(spec_sha256: str, base: str, chunks: list[tuple[str, bool]])` and `load_plan(root: Path, feature: str) -> Plan | None`
  - `feature_phase(root: Path, feature: str) -> str` — first match wins: no spec → `no-spec`; spec status not `approved` → `spec-draft`; no plan → `spec-approved`; plan hash ≠ spec hash → `plan-stale`; any chunk unticked → `building`; no report → `built`; otherwise the report's `status` value.
  - `list_features(root: Path) -> list[str]`
  - CLI `sddcheck.py [--root DIR] status [FEATURE]` (one line per feature, `<feature>\t<phase>`) and `spec-hash FEATURE`. Exit codes for every subcommand in this file: `0` clean, `1` findings, `2` usage or configuration error.

- [ ] **Step 1: Write the failing tests.**

```python
class ModelTests(unittest.TestCase):
    def test_load_config_reads_all_fields(self):
        cfg = load_config(make_repo(self.tmp))
        self.assertEqual((cfg.test_command, cfg.test_globs), ("true", ["tests/**"]))
    def test_load_config_missing_raises(self):
        with self.assertRaises(SddError): load_config(make_repo(self.tmp, config=None))
    def test_is_test_path(self):
        cfg = load_config(make_repo(self.tmp))
        self.assertTrue(is_test_path(cfg, "tests/unit/deep/test_x.py"))
        self.assertFalse(is_test_path(cfg, "src/tests_helper.py"))
    def test_load_spec(self):
        repo = make_repo(self.tmp); write_spec(repo, "auth-v2", acs=3)
        spec = load_spec(repo, "auth-v2")
        self.assertEqual(spec.ac_ids, ["AC-auth-v2-1", "AC-auth-v2-2", "AC-auth-v2-3"])
        self.assertFalse(spec.changes_behaviour)
    def test_spec_with_changes(self):
        repo = make_repo(self.tmp); write_spec(repo, "f", changes="- login now rejects empty passwords")
        self.assertTrue(load_spec(repo, "f").changes_behaviour)
    def test_phase_progression(self):
        repo = make_repo(self.tmp)
        self.assertEqual(feature_phase(repo, "f"), "no-spec")
        write_spec(repo, "f", status="draft");  self.assertEqual(feature_phase(repo, "f"), "spec-draft")
        write_spec(repo, "f");                  self.assertEqual(feature_phase(repo, "f"), "spec-approved")
        write_plan(repo, "f", spec_sha="0"*64); self.assertEqual(feature_phase(repo, "f"), "plan-stale")
        write_plan(repo, "f", ticked=1);        self.assertEqual(feature_phase(repo, "f"), "building")
        write_plan(repo, "f", ticked=2);        self.assertEqual(feature_phase(repo, "f"), "built")
        (repo/"docs/sdd/f/report.md").write_text("---\nfeature: f\nstatus: blocked\n---\n")
        self.assertEqual(feature_phase(repo, "f"), "blocked")
    def test_cli_status_exit_codes(self):
        repo = make_repo(self.tmp); write_spec(repo, "f")
        r = run_cli("--root", repo, "status");  self.assertEqual((r.returncode, r.stdout), (0, "f\tspec-approved\n"))
        self.assertEqual(run_cli("--root", make_repo(self.tmp2, config=None), "spec-hash", "f").returncode, 2)
```

- [ ] **Step 2:** Run `python3 -m unittest tests.test_sddcheck_model -v` — expected: import error.
- [ ] **Step 3:** Implement the interfaces above in `plugins/sdd/tools/sddcheck.py`. Frontmatter is parsed by a small `key: value` reader, not a YAML library. Add a `--help` usage text.
- [ ] **Step 4:** Run the same command — expected: all pass.
- [ ] **Step 5: Commit** — `feat(tools): add sddcheck config, spec and phase reading`.

### Task 4: Gate check 2 — every criterion has a test

**Files:**
- Modify: `plugins/sdd/tools/sddcheck.py`
- Test: `tests/test_sddcheck_coverage.py`

**Interfaces:**
- Consumes: `Config`, `Spec`, `is_test_path` (Task 3).
- Produces: `check_ac_coverage(root: Path, cfg: Config, spec: Spec) -> list[str]` — the criterion ids named in no tracked file matching `test_globs`, in spec order. CLI `ac-coverage FEATURE` prints one missing id per line.

- [ ] **Step 1: Write the failing tests.**

```python
def test_all_covered(self):
    repo = make_repo(self.tmp); write_spec(repo, "auth", acs=2)
    commit(repo, "test(auth): add", {"tests/test_auth.py": "def test_a():\n    '''AC-auth-1'''\n# AC-auth-2\n"})
    self.assertEqual(check_ac_coverage(repo, load_config(repo), load_spec(repo, "auth")), [])
def test_token_is_matched_whole(self):
    repo = make_repo(self.tmp); write_spec(repo, "auth", acs=1)
    commit(repo, "test: x", {"tests/t.py": "# AC-auth-10\n# AC-auth-v2-1\n# XAC-auth-1\n"})
    self.assertEqual(check_ac_coverage(repo, load_config(repo), load_spec(repo, "auth")), ["AC-auth-1"])
def test_token_outside_test_globs_does_not_count(self):
    repo = make_repo(self.tmp); write_spec(repo, "auth", acs=1)
    commit(repo, "feat: x", {"src/app.py": "# AC-auth-1\n"})
    self.assertEqual(check_ac_coverage(repo, load_config(repo), load_spec(repo, "auth")), ["AC-auth-1"])
def test_cli_exit_1_lists_missing(self):  # stdout == "AC-auth-1\n", returncode == 1
```

- [ ] **Step 2:** Run `python3 -m unittest tests.test_sddcheck_coverage -v` — expected: `check_ac_coverage` not defined.
- [ ] **Step 3:** Implement. A token matches only when neither neighbour is a letter, digit or hyphen. Read files as UTF-8 with `errors="ignore"`; enumerate with `git ls-files`.
- [ ] **Step 4:** Run — expected: all pass.
- [ ] **Step 5: Commit** — `feat(tools): add acceptance-criterion coverage check`.

### Task 5: Gate check 3 — existing tests are not weakened

**Files:**
- Modify: `plugins/sdd/tools/sddcheck.py`
- Test: `tests/test_sddcheck_integrity.py`

**Interfaces:**
- Consumes: `Config`, `Spec`, `is_test_path`.
- Produces:
  - `check_branch(root: Path, cfg: Config, role: str, start: str, head: str) -> list[str]` — for `role == "implementer"`: every test path that existed at `start` and is modified, deleted or renamed in `start..head`. For `role == "test-writer"`: every changed path that is not a test path. Used before each merge.
  - `check_history(root: Path, cfg: Config, spec: Spec, base: str, head: str) -> tuple[list[str], list[str]]` — `(violations, allowed)`. Walk the non-merge commits of `base..head`. A commit whose subject does not start `test(` and which modifies, deletes or renames a test path that existed in its parent is a violation (`"<sha7> <path>"`). A `test(` commit that does the same to a path that existed at `base` is `allowed` when `spec.changes_behaviour`, otherwise a violation.
  - CLI `test-integrity --role ROLE --start SHA --head REF` (branch form).

- [ ] **Step 1: Write the failing tests.**

```python
def test_implementer_may_add_but_not_edit(self):
    repo = make_repo(self.tmp); start = git(repo, "rev-parse", "HEAD")
    commit(repo, "feat(f): x", {"src/app.py": "x=2\n", "tests/test_new.py": "pass\n"})
    self.assertEqual(check_branch(repo, cfg, "implementer", start, "HEAD"), [])
    commit(repo, "feat(f): y", {"tests/test_app.py": "weakened\n"})
    self.assertEqual(check_branch(repo, cfg, "implementer", start, "HEAD"), ["tests/test_app.py"])
def test_rename_and_delete_count(self):
    # git mv tests/test_app.py tests/test_old.py in one commit; delete in another repo
    # both → ["tests/test_app.py"]
def test_test_writer_may_not_touch_source(self):
    commit(repo, "test(f): x", {"tests/test_new.py": "pass\n", "src/app.py": "x=3\n"})
    self.assertEqual(check_branch(repo, cfg, "test-writer", start, "HEAD"), ["src/app.py"])
def test_history_non_test_commit_editing_a_run_test_is_a_violation(self):
    base = HEAD; commit(repo, "test(f): add", {"tests/test_new.py": "a\n"})
    sha = commit(repo, "fix(f): tweak", {"tests/test_new.py": "b\n"})
    v, a = check_history(repo, cfg, spec_no_changes, base, "HEAD")
    self.assertEqual((v, a), ([f"{sha[:7]} tests/test_new.py"], []))
def test_history_test_commit_on_base_test_needs_declared_change(self):
    sha = commit(repo, "test(f): update", {"tests/test_app.py": "new expectation\n"})
    self.assertEqual(check_history(repo, cfg, spec_no_changes, base, "HEAD")[0], [f"{sha[:7]} tests/test_app.py"])
    self.assertEqual(check_history(repo, cfg, spec_with_changes, base, "HEAD"), ([], [f"{sha[:7]} tests/test_app.py"]))
def test_history_ignores_merge_commits(self):  # a --no-ff merge of a clean branch adds no violation
```

- [ ] **Step 2:** Run `python3 -m unittest tests.test_sddcheck_integrity -v` — expected: names not defined.
- [ ] **Step 3:** Implement with `git diff --name-status -M` and `git log --no-merges --format=%H%x00%s --name-status -M`. For a rename, the old path is the one reported.
- [ ] **Step 4:** Run — expected: all pass.
- [ ] **Step 5: Commit** — `feat(tools): add test-integrity checks for branches and history`.

### Task 6: Gate check 4 and the `gate` command

**Files:**
- Modify: `plugins/sdd/tools/sddcheck.py`
- Test: `tests/test_sddcheck_gate.py`

**Interfaces:**
- Consumes: Tasks 3–5.
- Produces:
  - `check_sabotage(root: Path, feature: str) -> list[str]` — ids whose `outcome` is `survived`, plus ids with `outcome == "equivalent"` and an empty `reason`, plus the single string `"sabotage.json missing"` when the file is absent.
  - `@dataclass GateResult(status: str, checks: dict[str, list[str]], allowed_test_changes: list[str])` — keys `tests`, `coverage`, `integrity`, `sabotage`; an empty list means that check passed.
  - `run_gate(root: Path, feature: str, base: str) -> GateResult` — runs `cfg.test_command` through the shell at `root`; a non-zero exit puts `"exit <code>"` in `checks["tests"]`. `status` is `pass` only when all four lists are empty, else `fail`.
  - `write_gate(root: Path, feature: str, result: GateResult) -> None` — sets the `status:` frontmatter line of `report.md` (creating a minimal report if none exists) and replaces the `## Gate` section. It leaves a report already marked `blocked` as `blocked` and still writes the section.
  - CLI `sabotage FEATURE` and `gate FEATURE --base SHA` (calls both functions; exit 0 only on `pass`).

- [ ] **Step 1: Write the failing tests.**

```python
def test_sabotage_open_entries(self):
    write_ledger(repo, "f", [("C1-1","caught",""),("C1-2","survived",""),("C1-3","equivalent",""),("C1-4","equivalent","dead branch")])
    self.assertEqual(check_sabotage(repo, "f"), ["C1-2", "C1-3"])
def test_sabotage_missing_file(self):
    self.assertEqual(check_sabotage(repo, "f"), ["sabotage.json missing"])
def test_gate_passes_when_all_four_hold(self):
    # approved spec (1 AC), test naming it, clean history, ledger all caught, test_command "true"
    r = run_gate(repo, "f", base); self.assertEqual(r.status, "pass")
    self.assertTrue(all(v == [] for v in r.checks.values()))
def test_gate_test_command_failure_modes(self):
    for cmd, expected in (("false", ["exit 1"]), ("true && false", ["exit 1"]), ("no-such-command-xyz", ["exit 127"])):
        set_test_command(repo, cmd); self.assertEqual(run_gate(repo, "f", base).checks["tests"], expected)
def test_gate_reports_every_failing_check_not_only_the_first(self):
    # test_command "false", no test names the AC, ledger has a survivor
    r = run_gate(repo, "f", base)
    self.assertEqual((r.status, sorted(k for k, v in r.checks.items() if v)), ("fail", ["coverage", "sabotage", "tests"]))
def test_write_gate_sets_status_and_section(self):
    write_gate(repo, "f", GateResult("pass", {...all empty...}, []))
    text = (repo/"docs/sdd/f/report.md").read_text()
    self.assertIn("status: pass", text); self.assertEqual(text.count("## Gate"), 1)
def test_write_gate_keeps_blocked(self):
    # report already "status: blocked" → stays blocked after write_gate with a pass result
def test_cli_gate_exit_codes(self):  # 0 on pass, 1 on fail, 2 when the spec is missing
```

- [ ] **Step 2:** Run `python3 -m unittest tests.test_sddcheck_gate -v` — expected: names not defined.
- [ ] **Step 3:** Implement. All four checks always run; none short-circuits another.
- [ ] **Step 4:** Run the whole Python suite: `python3 -m unittest discover -s tests -t .` — expected: all pass.
- [ ] **Step 5: Commit** — `feat(tools): add the sabotage ledger check and the gate command`.

### Task 7: The write-guard hook

**Files:**
- Create: `plugins/sdd/hooks/write_guard.py`, `plugins/sdd/hooks/hooks.json`
- Test: `tests/test_write_guard.py`

**Interfaces:**
- Consumes: `load_config`, `is_test_path`, `SddError` (Task 3, imported by adding `../tools` to `sys.path`); the `agent_type` string and start-commit method recorded in §12 Results (Task 1).
- Produces:
  - `role_of(agent_type: str | None) -> str | None` — `"implementer"`, `"test-writer"` or `None`; matches the last `:`-separated segment.
  - `decide(payload: dict) -> tuple[str, str]` — `("allow", "")` or `("deny", reason)`.
  - `main()` — reads the hook JSON on stdin, prints `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "<reason>"}}` on deny and nothing on allow; always exits 0.
  - `hooks.json` — one `PreToolUse` entry, matcher `Write|Edit|NotebookEdit`, command `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/write_guard.py"`.

Rules, in order: no role → allow. Config missing or unreadable → allow. Path outside the repository at `cwd` → allow. Test writer and the path is not a test path → deny, reason `test-writer may write only under: <test_globs>`. Implementer, test path, and the file exists at the agent's start commit → deny, reason `implementer may add test files but not change existing ones: <path>`. Otherwise allow.

- [ ] **Step 1: Write the failing tests.**

```python
def payload(repo, agent_type, path): return {"tool_name": "Edit", "cwd": str(repo), "agent_type": agent_type, "tool_input": {"file_path": str(repo/path)}}
def test_allows_when_unrecognised(self):
    repo = make_repo(self.tmp)
    self.assertEqual(decide(payload(repo, None, "tests/test_app.py"))[0], "allow")             # main session
    self.assertEqual(decide(payload(repo, "sdd:reviewer", "tests/test_app.py"))[0], "allow")  # other role
    bare = make_repo(self.tmp2, config=None)
    self.assertEqual(decide(payload(bare, "sdd:test-writer", "src/app.py"))[0], "allow")      # non-SDD project
    self.assertEqual(decide({"tool_name": "Edit", "cwd": str(repo), "agent_type": "sdd:implementer",
                             "tool_input": {"file_path": "/elsewhere/tests/x.py"}})[0], "allow")
    self.assertEqual(decide({})[0], "allow")
def test_test_writer_confined_to_test_globs(self):
    self.assertEqual(decide(payload(repo, "sdd:test-writer", "tests/test_new.py"))[0], "allow")
    self.assertEqual(decide(payload(repo, "sdd:test-writer", "src/app.py"))[0], "deny")
def test_implementer_cannot_change_existing_test(self):
    self.assertEqual(decide(payload(repo, "sdd:implementer", "tests/test_app.py"))[0], "deny")
    self.assertEqual(decide(payload(repo, "sdd:implementer", "tests/test_brand_new.py"))[0], "allow")
    self.assertEqual(decide(payload(repo, "sdd:implementer", "src/app.py"))[0], "allow")
def test_implementer_may_edit_a_test_it_added_in_this_worktree(self):
    # git worktree add; in it commit tests/test_mine.py; decide(...test_mine.py) → allow, ...test_app.py → deny
def test_main_prints_deny_json_and_exits_zero(self):  # subprocess with stdin; stdout parses; returncode 0
def test_main_survives_garbage_stdin(self):           # stdin "not json" → no output, returncode 0
```

- [ ] **Step 2:** Run `python3 -m unittest tests.test_write_guard -v` — expected: import error.
- [ ] **Step 3:** Implement. Any exception inside `decide` results in allow.
- [ ] **Step 4:** Run — expected: all pass. Run `claude plugin validate plugins/sdd` — expected: valid.
- [ ] **Step 5: Commit** — `feat(hooks): block out-of-role writes by implementer and test writer`.

### Task 8: The four agents

**Files:**
- Create: `plugins/sdd/agents/implementer.md`, `test-writer.md`, `saboteur.md`, `reviewer.md`
- Modify: `.claude-plugin/marketplace.json` — list the four
- Test: `tests/test_plugin_shape.py`

**Interfaces:**
- Produces: agent types `sdd:implementer`, `sdd:test-writer`, `sdd:saboteur`, `sdd:reviewer`. Frontmatter is `name`, `description` (ending in a trigger clause), `tools`, `color` — and no `model`. `reviewer` lists `Read, Grep, Glob, Bash` only.

Each body is under 60 lines and states the role, what it may read and write, and what it returns. What each must say:

- **implementer** — make the chunk's planned interface real; read the spec and `plan.md`; may add test files, never change an existing one; commit with `feat(<feature>):` or `fix(<feature>):`; finish with `git branch -f <branch named in the prompt> HEAD`.
- **test-writer** — write tests from the spec's acceptance criteria and the planned interface, one or more per criterion, each naming its `AC-<feature>-<n>` token; include boundary and failure inputs the criterion implies; the implementation is absent on purpose, so do not look for it or stub it; write only under the test globs; commit with `test(<feature>):`; publish the branch the same way.
- **saboteur** — in its own worktree, plant behaviour-changing edits in the chunk's changed source one at a time, run the project's test command after each, revert, and report each edit as a *behaviour description* (input, wrong result, right result) with whether the suite caught it; nothing it writes is kept; never describe an edit by quoting code.
- **reviewer** — read the spec and the full diff cold, as a senior engineer; report what is wrong; a behavioural finding must give the input and the expected and actual result; anything else is advisory. No checklist and no verdict token appear in the file.

- [ ] **Step 1: Write the failing test** — `tests/test_plugin_shape.py`:

```python
def test_agents_have_no_model_and_match_filename(self):
    for p in sorted((PLUGIN/"agents").glob("*.md")):
        fm = frontmatter(p)
        self.assertEqual(fm["name"], p.stem); self.assertNotIn("model", fm)
    self.assertEqual({p.stem for p in (PLUGIN/"agents").glob("*.md")}, {"implementer","test-writer","saboteur","reviewer"})
def test_reviewer_cannot_write(self):
    self.assertTrue({"Write","Edit","NotebookEdit"}.isdisjoint(tools("reviewer")))
def test_marketplace_lists_exactly_what_exists(self):
    # manifest skills == directories under skills/ ; manifest agents == files under agents/
def test_no_skill_has_references_dir_or_exceeds_120_lines(self):
def test_no_budget_vocabulary(self):
    # no file under plugins/sdd contains "Budget:", "maxTurns", "tool calls" or "REDO_MAX"
```

- [ ] **Step 2:** Run `python3 -m unittest tests.test_plugin_shape -v` — expected: fails on missing agents.
- [ ] **Step 3:** Write the four agent files and update the manifest. The saboteur needs `Edit` to plant edits, so only `reviewer` is checked for write tools.
- [ ] **Step 4:** Run — expected: all pass. `claude plugin validate plugins/sdd` — expected: valid.
- [ ] **Step 5: Commit** — `feat(agents): add implementer, test-writer, saboteur and reviewer`.

### Task 9: Workflow harness and `build.js` — plan and chunk loop

**Files:**
- Create: `tests/workflow_harness.mjs`, `plugins/sdd/workflows/build.js`
- Test: `tests/build.test.mjs`

**Interfaces:**
- Produces, harness: `runWorkflow(scriptPath, {args, agent}) -> Promise<{result, calls}>`. It reads the script, rewrites `export const meta` to `const meta`, and runs the body as an async function given `agent`, `parallel`, `pipeline`, `phase`, `log`, `args`, `budget`, `workflow`. `parallel` and `pipeline` behave as the Workflow tool documents (a throwing thunk yields `null`). `calls` is the ordered list of `{label, prompt, opts}`. The supplied `agent(prompt, opts)` stub is looked up by `opts.label`.
- Produces, `build.js`:
  - `args`: `{feature, base, testCommand, mutationCommand, pluginRoot, chunks, maxAttempts, maxReviewRounds}`; `chunks` is `null` when planning is needed, else `[{id, title, acs, interface, paths, dependsOn, done}]`; both limits default to `3`.
  - returns `{status: 'built' | 'blocked', blocked: null | {kind, where, detail}, chunks: [{id, attempts}], sabotage: [entry], review: {rounds, confirmed, dropped, advisory}}` with `blocked.kind` one of `spec`, `attempts`, `agent-died`, `integrity`.
  - Agent labels (the test stubs key on these): `plan`, `impl:<C>`, `tests:<C>`, `merge:<C>`, `arbiter:<C>`, `fix-code:<C>`, `fix-test:<C>`, `replan:<C>`, `close:<C>`.
  - Schemas: `WORK {branch, summary}`; `MERGE {integrityViolations: string[], testsPass: boolean, failures: [{test, message}]}`; `ARBITER {rulings: [{test, ruling: 'code'|'test'|'plan'|'spec', citation, behaviour}]}`; `PLAN {chunks: [...]}`.

Control flow this task implements (§7.5 steps 1–3 and 5):

1. `chunks === null` → `plan` agent writes `plan.md` and returns the chunks. Chunks with `done: true` are skipped.
2. Chunks are grouped into waves by `dependsOn`. Within a wave, `impl` (`agentType: 'sdd:implementer'`, `isolation: 'worktree'`) and `tests` (`agentType: 'sdd:test-writer'`, `isolation: 'worktree'`) run concurrently for every chunk; merges run one chunk at a time.
3. `merge:<C>` runs `sddcheck.py test-integrity` for both branches, merges both into the feature branch with `--no-ff`, and runs `testCommand`. Any `integrityViolations` → `blocked`, kind `integrity`.
4. While tests fail and attempts remain: `arbiter:<C>` rules on each failure. Any `spec` ruling → `blocked`, kind `spec`, `detail` the citation and question. A `plan` ruling → `replan:<C>` amends `plan.md`, and the chunk restarts from step 2. `code` → `fix-code:<C>`; `test` → `fix-test:<C>`, whose prompt carries only `citation` and `behaviour` and tells it to start with `git reset --hard sdd/<feature>/<C>/tests`. Then `merge:<C>` again. Attempts exhausted → `blocked`, kind `attempts`.
5. `close:<C>` ticks the chunk's checkbox and commits `chore(<feature>): close <C>`.
6. Any agent returning `null` → `blocked`, kind `agent-died`, `where` the label.

- [ ] **Step 1: Write the harness and the failing tests** (`node:test`, `node:assert/strict`).

```js
test('happy path: two independent chunks build and close', async () => {
  const {result, calls} = await runWorkflow(BUILD, {args: A({chunks: [C('C1'), C('C2')]}), agent: stub({})})
  assert.equal(result.status, 'built')
  assert.deepEqual(labels(calls).filter(l => l.startsWith('close:')), ['close:C1', 'close:C2'])
  assert.ok(index(calls, 'tests:C2') < index(calls, 'merge:C1'))      // wave runs before merges
})
test('implementer and test writer use their agent types in worktrees', ...)   // opts.agentType, opts.isolation
test('dependent chunk waits for its dependency to close', ...)                // C2 dependsOn C1 → impl:C2 after close:C1
test('done chunks are skipped; null chunks triggers plan', ...)
test('code ruling → fix-code then merge again', ...)                          // merge fails once, then passes; attempts === 1
test('fix-test prompt carries behaviour and reset, never the failure message', async () => {
  // MERGE failure message 'SECRET-TRACE'; ARBITER ruling 'test' with behaviour 'B-TEXT'
  const p = prompt(calls, 'fix-test:C1')
  assert.ok(p.includes('B-TEXT') && p.includes('git reset --hard sdd/f/C1/tests') && !p.includes('SECRET-TRACE'))
})
test('plan ruling → replan and the chunk restarts', ...)                      // impl:C1 appears twice
test('spec ruling blocks the run and nothing further is dispatched', ...)     // result.blocked.kind === 'spec'; last label 'arbiter:C1'
test('attempt limit blocks the run', ...)                                     // merge always fails, maxAttempts 2 → kind 'attempts', two arbiter calls
test('integrity violation blocks the run', ...)
test('null agent result blocks the run', ...)                                 // impl:C1 → null → kind 'agent-died', where 'impl:C1'
test('no agent call sets a model', ...)                                       // calls.every(c => c.opts.model === undefined)
```

- [ ] **Step 2:** Run `node --test tests/` — expected: fails, `build.js` missing.
- [ ] **Step 3:** Write `build.js` with `meta` (`name: 'build'`, phases `Plan`, `Build`, `Sabotage`, `Review`) and the control flow above. Prompts are built by small functions at the bottom of the file; each names the exact commands the agent must run. Leave the Sabotage and Review phases as calls to two functions that return empty results; Task 10 fills them.
- [ ] **Step 4:** Run `node --test tests/` — expected: all pass.
- [ ] **Step 5: Commit** — `feat(workflows): add the build driver's plan and chunk loop`.

### Task 10: `build.js` — sabotage check, cold review, stop rule

**Files:**
- Modify: `plugins/sdd/workflows/build.js`
- Test: `tests/build.test.mjs`

**Interfaces:**
- Consumes: Task 9's harness, labels and return shape.
- Produces: additional labels `sabotage:<C>`, `classify:<C>`, `kill-test:<C>:<id>`, `verify-kill:<C>:<id>`, `review:<round>`, `finding-test:<id>`, `finding-run:<id>`, `finding-fix:<id>`, `suite:<round>`. Schemas: `SABOTAGE {edits: [{id, behaviour, caught}]}`; `CLASSIFY {rulings: [{id, equivalent, reason}]}`; `VERIFY {caught}`; `REVIEW {findings: [{id, kind: 'behaviour'|'advisory', chunk, claim, behaviour}]}`; `RUN {fails, branch}`.

Control flow (§7.5 steps 4, 6, 7):

- **Sabotage, per chunk, after its merge passes and before `close`.** `sabotage:<C>` (`agentType: 'sdd:saboteur'`, `isolation: 'worktree'`) returns its edits; if `mutationCommand` is set the prompt tells it to run that first and report survivors as edits. Caught → ledger `caught`. Survivors go to `classify:<C>`: `equivalent` with its reason, or real. For each real survivor, up to `maxAttempts`: `kill-test:<C>:<id>` (test writer, blind, from the chunk's tests branch, given only `behaviour`), merged by `merge:<C>`, then `verify-kill:<C>:<id>` re-plants that one edit and reports `caught`. Caught → ledger `test-added`. Still not caught → ledger `survived`, run `blocked`, kind `attempts`. `close:<C>` writes the chunk's ledger entries into `sabotage.json` in the same commit as the checkbox.
- **Review, after the last chunk.** Round `r` from 1: `review:<r>` (`agentType: 'sdd:reviewer'`, `effort: 'high'`). `advisory` findings are collected and never acted on. Each `behaviour` finding goes through a pipeline: `finding-test:<id>` (test writer, blind, from the named chunk's tests branch, given only `claim` and `behaviour`) → `finding-run:<id>` runs that test against the feature branch in a worktree. `fails: false` → dropped. `fails: true` → confirmed: `finding-fix:<id>` (implementer), then both branches merged and `suite:<r>` runs the whole test command.
- **Stop rule.** A round with no confirmed finding ends the review; `status: 'built'`. Reaching `maxReviewRounds` with a confirmed finding in the last round → `blocked`, kind `attempts`, `where: 'review'`.

- [ ] **Step 1: Write the failing tests.**

```js
test('caught edits are recorded and nothing else is dispatched', ...)            // ledger outcome 'caught'; no classify call
test('survivor judged equivalent is recorded with its reason', ...)               // outcome 'equivalent', reason kept
test('real survivor gets a blind test and a verified kill', async () => {
  // sabotage → [{id:'C1-1', behaviour:'B', caught:false}]; classify → not equivalent; verify-kill → {caught:true}
  assert.equal(result.sabotage[0].outcome, 'test-added')
  assert.ok(prompt(calls, 'kill-test:C1:C1-1').includes('git reset --hard sdd/f/C1/tests'))
})
test('survivor that is never killed blocks the run as survived', ...)             // verify-kill always false → outcome 'survived', kind 'attempts'
test('sabotage runs before close, and close carries the ledger', ...)             // order; close prompt includes the entry ids
test('mutation command is passed to the saboteur only when configured', ...)
test('review stops after a round that confirms nothing', ...)                     // review:1 → [] → rounds === 1
test('finding whose test passes on current code is dropped', ...)                 // finding-run {fails:false} → dropped, no finding-fix
test('confirmed finding is fixed and a second round runs', ...)                   // labels include finding-fix:R1-1 and review:2
test('advisory findings never trigger a test or a fix', ...)
test('review round limit blocks the run', ...)                                    // always one confirmed, maxReviewRounds 2 → blocked, where 'review'
test('reviewer prompt contains no checklist or verdict vocabulary', ...)          // no 'VERDICT', 'APPROVE', 'checklist'
```

- [ ] **Step 2:** Run `node --test tests/` — expected: the new tests fail.
- [ ] **Step 3:** Implement the two phases in `build.js`.
- [ ] **Step 4:** Run `node --test tests/` — expected: all pass.
- [ ] **Step 5: Commit** — `feat(workflows): add the sabotage check and the cold review loop`.

### Task 11: Skills `spec`, `build`, `status`

**Files:**
- Create: `plugins/sdd/skills/spec/SKILL.md`, `skills/build/SKILL.md`, `skills/status/SKILL.md`
- Modify: `.claude-plugin/marketplace.json`
- Test: `tests/test_plugin_shape.py` (already covers size, manifest and vocabulary)

**Interfaces:**
- Consumes: `sddcheck.py` CLI (Tasks 3–6); `build.js` args and return shape (Tasks 9–10); the launch method from §12 Results (Task 1).

What each skill must say:

- **`spec`** — Take the idea to an approved spec through conversation: intent, non-goals, then acceptance criteria. Every criterion is observable behaviour with at least one concrete input and expected result, and is numbered `AC-<feature>-<n>`. Fill `## Behaviour that changes` or write `None.`. Explore the code or the web as needed and record findings in the spec. In a repository with no marker, first: create branch `<feature>`, detect the test command and globs, write `.sdd/config.toml` (confirm with `git check-ignore` that it is not ignored; ask only if detection fails), write `docs/.sdd-version` = `5`. Under an older marker, stop and point to `sdd:migrate`. The operator, not the skill, changes `status:` to `approved`; the skill asks and then sets it on a clear yes.
- **`build`** — Run `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" status <feature>`. On `no-spec` or `spec-draft`, say which and point to `sdd:spec`; stop. If the Workflow tool is unavailable, say so and stop. Otherwise compute `base` (`git merge-base HEAD main`, or the plan's `base:`), read the config and any current plan, and launch `build.js` with the args object. When it returns, write `report.md` from the result (sections as in "On-disk formats"), then run `sddcheck.py gate <feature> --base <base>` and relay its output. On `blocked` with kind `spec`, show the question and say the spec needs the operator's amendment and re-approval. Never push or open a pull request. Close by stating the convention for later defects: a regression test for a bug found after merge carries `escaped: <feature>`.
- **`status`** — Run `sddcheck.py status` and, per feature, add one sentence on what `sdd:build` would do next.

- [ ] **Step 1:** Extend `tests/test_plugin_shape.py`: `test_build_skill_names_the_gate_command` (the body contains `sddcheck.py" gate`), `test_build_skill_forbids_push` (contains `never push`), `test_spec_skill_states_the_token_format`.
- [ ] **Step 2:** Run `python3 -m unittest tests.test_plugin_shape -v` — expected: fails on missing skills.
- [ ] **Step 3:** Write the three skills and list them in the manifest.
- [ ] **Step 4:** Run — expected: all pass; `claude plugin validate plugins/sdd` valid.
- [ ] **Step 5: Commit** — `feat(skills): add spec, build and status`.

### Task 12: `sdd:migrate` and the baseline workflow

**Files:**
- Create: `plugins/sdd/skills/migrate/SKILL.md`, `plugins/sdd/workflows/baseline.js`
- Modify: `.claude-plugin/marketplace.json`
- Test: `tests/baseline.test.mjs`, `tests/test_plugin_shape.py`

**Interfaces:**
- Consumes: the harness (Task 9); `sdd:saboteur` (Task 8).
- Produces: `baseline.js` — `args {modules: string[], testCommand, samplesPerModule}` (default 5); one `sabotage-baseline:<module>` agent per module in parallel; returns `{modules: [{module, tried, survived, survivors: [behaviour]}]}`; a module whose agent returns `null` is listed with `tried: 0` and `error: 'agent-died'`, never omitted.

What `migrate` must say (§8.1): refuse on marker `5` ("already migrated"). From any older marker or none: (1) write `.sdd/config.toml` from what the repository declares; (2) leave `docs/requirements/`, `docs/spec/`, `docs/research/`, `docs/ws/`, `docs/plan.md` and `docs/verification.md` untouched; (3) if a cycle is in flight — a kickoff without a passing verification under `docs/ws/<id>/` (marker `4`) or `docs/handoff/` (markers `1`–`3`) — draft `docs/sdd/<feature>/spec.md`, `status: draft`, from the kickoff, its research findings and the unticked plan tasks, with the open tasks as the first criteria; (4) write the marker last; (5) offer the baseline: launch `baseline.js` over the top-level source modules and write `docs/sdd/baseline.md`. State that the result is information, not a threshold. Re-running after an interruption is safe: each step first checks whether its output exists.

- [ ] **Step 1: Write the failing tests.**

```js
test('one saboteur per module, in parallel, with the saboteur agent type', ...)
test('survivors are counted per module', ...)                 // stub: 5 edits, 2 uncaught → {tried:5, survived:2}
test('a dead agent is reported, not dropped', ...)            // null → {tried:0, error:'agent-died'}; modules.length unchanged
```
and in `test_plugin_shape.py`: `test_migrate_writes_marker_last` (the body's numbered steps end with the marker step before the optional baseline).

- [ ] **Step 2:** Run `node --test tests/` and the shape test — expected: fail.
- [ ] **Step 3:** Write `baseline.js` and the skill; list the skill in the manifest.
- [ ] **Step 4:** Run both suites — expected: all pass.
- [ ] **Step 5: Commit** — `feat(skills): add migrate to marker 5 with an optional sabotage baseline`.

### Task 13: Project documents and manifests

**Files:**
- Rewrite: `CLAUDE.md`, `README.md`, `CONTRIBUTING.md`
- Modify: `plugins/sdd/.claude-plugin/plugin.json` (version `1.0.0`; description: `Spec-Driven Development for Claude Code: an approved spec, an unattended build, and independently written tests proven to fail when the code is wrong.`), `.claude-plugin/marketplace.json` (plugin description to match), `plugins/sdd/CHANGELOG.md`
- Write: `docs/.sdd-version` = `5`

- [ ] **Step 1:** `CLAUDE.md` — repository structure as in "File Structure"; the two-command cycle; the four gate checks; the on-disk formats; how to run the two test suites. Remove every section describing gates, telemetry, workstreams, staleness and markers `3`/`4`. Target under 120 lines.
- [ ] **Step 2:** `README.md` — what it is, install, start a new project (`/sdd:spec <idea>` → approve → `/sdd:build`), migrate an existing one, requirements (Claude Code with the Workflow tool enabled, Python 3.11+, git), and running the gate in CI (`python3 <plugin>/tools/sddcheck.py gate <feature> --base <sha>`).
- [ ] **Step 3:** `CONTRIBUTING.md` — the two test commands, `pre-commit install`, and the manual end-to-end run from Task 14.
- [ ] **Step 4:** `CHANGELOG.md` 1.0.0 entry: breaking; the old-name → new-name table (research, requirements, specs → `spec`; plan, implement, verify, replan, review, orchestrate → `build`; migrate → `migrate`, rewritten); removed tools; the tag `v0.2.0-final`.
- [ ] **Step 5:** Run `pre-commit run --all-files` — expected: all hooks pass. Run `grep -rn "orchestrate\|telemetry\|gc.py\|skill-lint" CLAUDE.md README.md CONTRIBUTING.md plugins/sdd --include=*.md -l` — expected: only `plugins/sdd/CHANGELOG.md`.
- [ ] **Step 6: Commit** — `docs!: describe SDD 1.0`.

### Task 14: End-to-end proof on the fixture, and a migration dry run

**Files:**
- Create: `tests/fixture-project/` — `src/pricing.py`, `tests/test_pricing.py` (one existing test), `.sdd/config.toml` (`test_command = "python3 -m unittest discover -s tests"`), `docs/.sdd-version` (`5`), `docs/sdd/discount/spec.md` (`status: approved`)
- Modify: `CONTRIBUTING.md` — record the procedure and the expected result

The fixture's spec has three criteria for a `discount(total, code)` function, each with a concrete example; one concerns a boundary (`total` exactly at the threshold). This is where a naive implementation goes wrong and where the saboteur's edits are most likely to survive a thin suite.

- [ ] **Step 1:** Copy the fixture to a scratch directory, `git init`, commit, and run `claude --plugin-dir plugins/sdd` there with `/sdd:build discount`.
- [ ] **Step 2: Verify, by command, in the scratch copy:**
  - `python3 <repo>/plugins/sdd/tools/sddcheck.py gate discount --base <initial sha>` exits 0;
  - `git log --format=%s <initial sha>..HEAD` shows both `feat(discount):` and `test(discount):` commits;
  - `git diff <initial sha>..HEAD --stat -- tests/test_pricing.py` is empty;
  - `docs/sdd/discount/sabotage.json` has at least one entry and none `survived`.
- [ ] **Step 3: Prove the suite has teeth by hand.** Change the boundary comparison in `src/pricing.py` (`>=` to `>`), run the test command — expected: at least one failure. Revert.
- [ ] **Step 4: Migration dry run.** `git clone /Users/pankaj/work/sui/alphafi/alpha-tradr <scratch>/alpha-tradr`, check out `feature/alpha-tradr-c3`, run `/sdd:migrate` there, decline the baseline. Verify: `docs/.sdd-version` is `5`; `.sdd/config.toml` has `test_command = "make test"`; `git status --short docs/requirements docs/spec docs/research docs/ws` is empty; one `docs/sdd/<feature>/spec.md` exists with `status: draft` and mentions KICKOFF-017; `sddcheck.py status` prints `spec-draft`. Run `/sdd:migrate` again — expected: "already migrated", no changes.
- [ ] **Step 5:** Record in `CONTRIBUTING.md` what was run and observed, and anything that had to be corrected in Tasks 8–12 (make those corrections in their own commits, with a test where a test can pin it).
- [ ] **Step 6: Commit** — `test: add the end-to-end fixture and record the 1.0 proof run`.

Steps 1 and 4 start interactive Claude Code sessions and spend real tokens; they are run by the operator or with the operator's go-ahead, not silently by an agent.

---

## Spec coverage

| Design section | Task |
|---|---|
| §5 unverified constraints, §12 | 1 |
| §7.2 artifacts and formats | 3, 6, 11 |
| §7.3 skills, bootstrap in a new project | 11, 12 |
| §7.4 agents, independence in every repair | 8, 9, 10 |
| §7.5 build workflow, four arbiter outcomes, stop rule | 9, 10 |
| §7.6 gate (four checks), hooks | 4, 5, 6, 7 |
| §7.7 report and outcome measure | 6, 11 |
| §7.8 model independence | 8 (`no model`), 9 (`no agent call sets a model`) |
| §8.1 migrate, §8.2 `alpha-tradr`, baseline | 12, 14 |
| §8.3 this repository | 2, 13 |
| §10 testing the plugin | 2–12, 14 |

The `escaped: <feature>` marker of §7.7 needs no code: it is a convention stated in the `spec` and `build` skills and in `README.md` (Tasks 11 and 13).
