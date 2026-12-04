# Changelog

This file ships with the `sdd` plugin (it lives under `plugins/sdd/`, the
plugin's source root, so a consumer's install delivers it). All notable
changes to the plugin are listed here. Versions follow semver as read from
`plugins/sdd/.claude-plugin/plugin.json`.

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
