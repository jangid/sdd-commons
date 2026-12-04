# sdd-commons

Source of the `sdd` plugin (1.2.0), published through the `sdd-commons`
marketplace. A two-command cycle: `/sdd:spec` takes a feature to an approved
spec, `/sdd:build` builds it unattended and leaves tests written independently
of the implementation and shown to fail when the code is wrong. The 0.x version
is at the git tag `v0.2.0-final`.

## Repository structure

```
.claude-plugin/marketplace.json   marketplace manifest: lists the plugin's skills and agents
.pre-commit-config.yaml           the commit gate
plugins/sdd/                      the plugin: this subtree is what gets installed
  .claude-plugin/plugin.json      plugin metadata and version
  CHANGELOG.md                    consumer-facing changelog
  skills/{spec,build,status,migrate}/SKILL.md
  agents/{implementer,test-writer,saboteur,reviewer}.md
  workflows/build.js              the build driver (sdd:build)
  workflows/baseline.js           optional sabotage baseline (run from sdd:migrate)
  hooks/{hooks.json,write_guard.py}  PreToolUse write guard
  tools/sddcheck.py               the only tool: parsing, phase, four gate checks, CLI
tests/                            Python and Node tests; outside the installed plugin
docs/.sdd-version                 `5`; docs/superpowers/: 1.0 design, plan, earlier notes
```

This repository's 0.x requirements, specs, research and workstream records are
historical: out of the tree, in git history (tag `v0.2.0-final`), never read.

## The cycle

1. `sdd:spec` — conversation to `docs/sdd/<feature>/spec.md`. The first one in a
   project also creates `.sdd/config.toml` and `docs/.sdd-version`. **Gate 1:
   the operator approves the spec.**
2. `sdd:build` — launches the `sdd:build` workflow, then writes `report.md` and
   runs the gate. Per chunk an implementer and a test writer work in separate
   worktrees; their branches are merged, an arbiter rules on failing tests, a
   saboteur plants edits to see if the tests notice, and after the last chunk a
   cold reviewer's findings count only if a test reproduces them.
   It never pushes and never opens a pull request. **Gate 2: the operator
   reviews the pull request.**
3. `sdd:status` reads each feature's phase from disk. `sdd:migrate` moves a 0.x
   project to marker 5 once, leaving old documents alone.

The build needs a clean tree and a feature branch: a failed chunk is undone by a
hard reset of the branch to before it.

## The gate

`python3 plugins/sdd/tools/sddcheck.py gate <feature> --base <sha>` runs four
checks, rewrites `status:` in `report.md`, and exits 0 only on `pass`. It, not the
workflow's own account, is the authority.

1. The project's test command exits 0.
2. Every `AC-<feature>-<n>` in the spec is named by at least one test file the
   test command reads (a collection probe overwrites each naming file in turn,
   expects the command to fail, and restores it).
3. No test file that existed at the base is modified or deleted, except by a
   test-writer commit for a behaviour listed under `## Behaviour that changes`;
   a test the implementer added and no `test(` commit touched stays its own.
   Subjects attribute commits: `feat(<f>):`/`fix(<f>):` implementer, `test(<f>):`
   test writer. The spec must be approved and `plan.md` current and fully ticked.
4. `sabotage.json` has no entry left `survived`, and an entry for every ticked
   chunk. A survivor no kill round caught is recorded, not a block.

Every subcommand refuses a project that is not its repository's root;
`unfinished` finds chunk work a dead run left after the last plan or close commit.

The write hook (`PreToolUse` on `Write|Edit|NotebookEdit`) stops a test writer
writing outside the test globs and an implementer editing an existing test. It
is best-effort and fails open (it allows anything it does not recognise, and
Claude Code skips it when the plugin data directory cannot be created). Check 3
is what enforces the rule; never describe the hook as a guarantee.

## On-disk formats

- `.sdd/config.toml`: `test_command`, `source_globs`, `test_globs`, optional
  `mutation_command` and `focused_test_command` (must contain `{files}`; used
  only by the sabotage runs, over the feature's test files). Tracked, not ignored.
- `docs/sdd/<feature>/spec.md`: frontmatter `feature:`, `status: draft | approved`;
  headings `## Acceptance criteria` (items start `**AC-<feature>-<n>**`) and
  `## Behaviour that changes` (`None.` or a list). Feature names match
  `[a-z0-9]+(-[a-z0-9]+)*`.
- `docs/sdd/features.md` (optional, written by `sdd:spec` when an input holds
  several features): the source's path, a table `| Feature | Scope | Source |
  Depends on |`, and what no feature covers. No status; no tool parses it.
- `plan.md`: frontmatter `feature:`, `spec_sha256:`, `base:`; one line per chunk
  `- [ ] **C<n>** — <title>` followed by indented `AC:`, `Interface:`, `Paths:`,
  `Depends on:` lines.
- `sabotage.json`: `{"entries": [{id, chunk, behaviour, outcome, reason}]}`, outcome
  `caught | test-added | equivalent | survived`.
- `report.md`: frontmatter `feature:`, `status: pass | fail | blocked`, `base:`, `head:`;
  sections Summary, Counts, Blocked (only when blocked), Sabotage, Review, Changed
  existing tests, Equivalent sabotage edits, Dropped and advisory findings, Known limits, Gate.
- Branches `sdd/<feature>/C<n>/impl` and `.../tests`.

## Conventions

Skills (`plugins/sdd/skills/<name>/SKILL.md`; `tests/test_plugin_shape.py`
enforces these):

- Frontmatter is exactly `name` (the directory name) and `description`, which
  says `Use when` and `Do not use`.
- At most 120 lines; no `references/`; no model names, effort or `VERDICT` tokens.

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
python3 -m unittest discover -s tests -t .     # sddcheck, hook, plugin shape
node --test "tests/**/*.test.mjs"              # workflows against stubbed agents; Node 21+
claude plugin validate plugins/sdd
pre-commit run --all-files                     # all three, plus file hygiene
```

Run `pre-commit install` once. Quote the Node glob (the bare directory form
fails). Launching the workflows by name from an installed plugin, and a real
migration, are checked by the manual run in `CONTRIBUTING.md`, not the gate.
Known limits: a project must be its git repository's root; review-landed code
gets no second sabotage pass; a re-plan cannot change chunk dependencies; the
history check trusts the `test(` prefix; `## Behaviour that changes` licenses
test changes feature-wide; test configuration outside the test globs is not
protected; a `pass` is not re-checked against later commits; a coverage
failure is not repaired automatically (README §Known limits).
