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

The Python tests cover `sddcheck.py`, the write hook and the shape of the
plugin (frontmatter, manifest, skill arguments against what the workflows read).
The Node tests run `build.js` and `baseline.js` against stubbed agents in a small
harness (`tests/workflow_harness.mjs`). Quote the Node glob: the bare directory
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

## End-to-end run, before a release

This is a manual step and is not part of the commit gate. It starts interactive
Claude Code sessions and spends real tokens, so the operator runs it or
approves it. It checks what the tests cannot: the workflows launching by name
from the plugin, and a real migration.

**Build on a fixture.** The fixture is `tests/fixture-project/`, a tiny Python
project with one existing test, a committed `.sdd/config.toml`,
`docs/.sdd-version` set to `5`, and an approved spec for a `discount(total, code)`
function. The spec has three acceptance criteria, each with a concrete example;
one is a boundary (`total` exactly at the threshold), where a naive
implementation goes wrong. Never build in place: copy it to a scratch directory
outside this repository, make that a git repository with one commit, and put it
on a feature branch (the build refuses to run on the default branch):

```bash
cp -R <this repo>/tests/fixture-project <scratch>/fixture
cd <scratch>/fixture
git init -b main && git add -A && git commit -m "chore: initial commit"
git rev-parse HEAD            # note this: the initial sha used below
git switch -c feature/discount
claude --plugin-dir <this repo>/plugins/sdd
# inside the session:
/sdd:build discount
```

It passes when all of these hold in the scratch copy:

- `python3 <repo>/plugins/sdd/tools/sddcheck.py gate discount --base <initial sha>` exits 0;
- `git log --format=%s <initial sha>..HEAD` shows both `feat(discount):` and
  `test(discount):` commits;
- `git diff <initial sha>..HEAD --stat -- tests/test_pricing.py` is empty;
- `docs/sdd/discount/sabotage.json` has at least one entry and none `survived`.

Then check the tests have teeth: break the threshold comparison in
`src/pricing.py` so that `total` exactly at the threshold is excluded, whatever
form the build wrote it in (`>=` becomes `>`, `<` becomes `<=`, a reversed
operand order likewise), run the test command, and expect at least one failure.
Revert the change.

**Migrate a real project.** Clone a project with a marker-4 layout into a
scratch directory (`git clone <project> <scratch>/<name>`; never run this in the
original), check out a branch that has a cycle in flight, start
`claude --plugin-dir <this repo>/plugins/sdd` there, run `/sdd:migrate` and
decline the baseline. It passes when
`docs/.sdd-version` is `5`; `.sdd/config.toml` holds the project's real test
command; `git status --short docs/requirements docs/spec docs/research docs/ws`
is empty; each cycle in flight has one `docs/sdd/<feature>/spec.md` with
`status: draft`; and `sddcheck.py status` prints `spec-draft` for it. Running
`/sdd:migrate` again must report it is already migrated and change nothing.

Record what was run and observed under "Proof runs" below. Fix anything the run
turns up in its own commit, with a test where a test can pin it.

The fixture must stay unbuilt: `tests/test_fixture_project.py` copies it to a
temporary repository and checks that its spec is approved with exactly three
criteria, that no test names them yet and that `src/pricing.py` has no
`discount`. If a proof run changes the fixture, it is changed in a scratch copy,
never here.

## Proof runs

The results of each release's end-to-end run are recorded here, one entry per
release: what was run, what was observed, and what was corrected.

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
