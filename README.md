# sdd-commons

Spec-Driven Development for Claude Code, packaged as the `sdd` plugin (1.2.0).

## What it is

You and Claude agree on one spec for a feature. You approve it. Then
`/sdd:build` builds the feature without you: an implementer writes the code, a
separate test writer writes the tests from the spec in a worktree that does not
contain the code (its instructions forbid looking for it elsewhere), and a
saboteur plants small breakages to check the tests notice. The cycle leaves
tests in your project's own test tree, which run under your own test command by
hand or in CI. Nothing from SDD is needed to run them.

There are two human gates: you approve the spec, and you review the pull
request. `/sdd:build` never pushes and never opens a pull request; you do.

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
- For an unattended run, session permissions that let the agents run their git
  commands and the test command without asking. An agent waiting on a prompt
  nobody answers stalls or dies, and the build stops `blocked`.

## Install

```
/plugin marketplace add jangid/sdd-commons
/plugin install sdd@sdd-commons
```

Restart the session so the skills, agents and hook load. The `owner/repo`
shorthand resolves the repository's default branch.

## Start a new project

There is no init step. In a git repository:

```
/sdd:spec <your idea>
```

The first `/sdd:spec` detects your test command and where source and tests live,
asks you to confirm, and writes `.sdd/config.toml` and `docs/.sdd-version`. It
then talks the idea through with you into `docs/sdd/<feature>/spec.md`: intent,
non-goals, numbered acceptance criteria (`AC-<feature>-<n>`, each with a
concrete example) and the existing behaviour the feature changes. Read it, and
approve it when it is right. Then, on a feature branch with a clean working tree:

```
/sdd:build <feature>
```

When it finishes, read `docs/sdd/<feature>/report.md`, push the branch and open
the pull request yourself. `/sdd:status` shows where each feature stands and what
to run next.

## When a build stops

`report.md`'s `status:` says how it ended; `/sdd:status` names the next step.

- **`blocked`**: the workflow stopped on something an unattended run may not
  settle, and rewound the branch to before the unfinished chunk. The
  `## Blocked` section gives the kind:
  - `spec`: the spec is silent or ambiguous; its question is in the detail.
    Amend the spec with `/sdd:spec`, approve it again, re-run `/sdd:build`.
  - `attempts`: a chunk or review finding still fails after its repair rounds.
    Read the detail; amend the spec or re-run.
  - `integrity`: a branch broke its role's rules, a merge of tests conflicted,
    or the tests fail before any sabotage edit. Inspect the named paths. Two
    sabotage blocks are also `integrity`: "saboteur planted no edits" (the chunk
    changed no source the saboteur could edit: check its `Paths:` and re-plan if
    it is not a real chunk) and "no planted edit ran the tests" (every edit
    crashed the suite before any test ran: make the test command tolerate an
    edited module, or re-run for a fresh sample).
  - `agent-died`: an agent returned nothing (often a permission prompt nobody
    answered). Fix the cause and re-run.
- **`fail`**: the workflow finished but the gate did not pass; its findings are
  in `## Gate`. A gate failure is not repaired automatically.
  - Surviving sabotage edits (check 4): an edit no test caught after its kill
    rounds is recorded `survived`. If it cannot change any result the spec
    cares about, set its entry to `equivalent` with a reason; otherwise write a
    test that catches it, commit it as `test(<feature>):` and set the entry to
    `test-added`. Commit, then re-run the gate.
  - Coverage (check 2): a criterion no run test names, or a file that names
    criteria but that the test command never runs. Add or rename the test,
    then re-run the gate.
  - Tests or integrity: fix the cause the finding names, then re-run the gate.

`/sdd:build` also refuses to start when a run that died mid-chunk left its
merges on the branch; it prints the `git reset --hard` that removes them, for
you to run, and lists apart any commits of your own after that point, which
the reset would also discard: cherry-pick them afterwards. Your own commits
alone never cause the refusal.

Run the gate with a long timeout (ten minutes): it runs the test command once
per test file that names a criterion. If it is killed anyway, it first printed
the `git checkout -- <paths>` that restores any test file it was overwriting.

**A slow test suite.** The build runs your test command after every merge and
once per planted sabotage edit, often twenty or more per chunk. If the command
takes minutes, set `focused_test_command` in `.sdd/config.toml` to a command
that runs only the test files it is given, with `{files}` where they go:

```toml
focused_test_command = "pytest {files}"
```

The sabotage runs then use it over the feature's own test files. Merges,
repairs and the gate, including its per-file probe, still use the whole
`test_command`. An edit only an unrelated test would have noticed is reported
as not caught, so the build may add a test the whole suite did not need; it
never hides a gap. Left empty, nothing changes.

**Leftovers.** Agent worktrees under `.claude/worktrees/` and branches
`sdd/<feature>/…` accumulate across runs. List and remove them with
`git worktree list`, `git worktree remove <path>` (then `git worktree prune`),
`git branch --list 'sdd/*'` and `git branch -D <branch>`.

## Start from a larger idea

Give `/sdd:spec` a document or idea that holds several features and it splits
it first: it proposes the features in build order, you confirm or change the
list, and it writes `docs/sdd/features.md` — the source's path, a table of
feature, scope, the part of the source each covers and what it depends on, and
anything in the source no feature covers. It then writes the spec for one
feature. Go through the full cycle for that feature (approve, `/sdd:build`,
pull request, merge) before running `/sdd:spec` for the next, so each spec is
written against code that exists. The map holds no status: `/sdd:status` lists
the mapped features that have no spec yet beside those in flight.

## Migrate an existing project

A project with 0.x documents (`docs/.sdd-version` below `5`, or none but
`docs/requirements/`, `docs/ws/`, `docs/handoff/` or `docs/plan.md` present) runs `/sdd:migrate`
once. It writes `.sdd/config.toml`, drafts a spec for each cycle still in flight,
writes the marker and commits. Your old documents are left untouched. It can
then offer an optional baseline: a saboteur samples each module and
`docs/sdd/baseline.md` records which planted breakages no existing test noticed.
That is information, not a threshold.

## Run the gate in CI

The gate runs your test command and three checks, and exits 0 only on pass:

```
python3 <plugin>/tools/sddcheck.py gate <feature> --base <sha>
```

`<plugin>` is the plugin directory (`plugins/sdd` in a checkout of this
repository, or the install directory) and `<sha>` is the commit the feature
branch left `main` at (`base:` in `plan.md`). Run from the project root, with the
`.sdd/config.toml` committed. The other subcommands (`status`, `spec-hash`,
`ac-coverage`, `test-integrity`, `sabotage`, `unfinished`) are listed by `--help`. CI runs
checks only; it does not run agents. The gate also checks it is reading an
approved spec with a current, fully ticked plan, and briefly overwrites each
test file that names a criterion (restoring it byte for byte) to prove the test
command reads it: the command must then fail. A command that only lints or
type-checks the test globs would fail too, so the probe proves a file is read,
not that its tests run (a known limit).

## Components

**Skills**

| Skill | What it does |
|---|---|
| `sdd:spec` | Conversation to an approved spec; sets up a new project |
| `sdd:build` | Launches the build workflow, writes the report, runs the gate |
| `sdd:status` | Reports each feature's phase and the next command |
| `sdd:migrate` | One-way move from the 0.x layout to marker 5 |

**Agents** (used by the build workflow)

| Agent | What it does |
|---|---|
| `sdd:implementer` | Writes the source for one chunk |
| `sdd:test-writer` | Writes the chunk's tests from the spec, without the implementation |
| `sdd:saboteur` | Plants behaviour-changing edits and reports which the tests missed |
| `sdd:reviewer` | Reviews the finished feature cold and reports what is wrong |

**Workflows**: `build` (driver for `sdd:build`) and `baseline` (optional step of
`sdd:migrate`). **Hook**: a `PreToolUse` write guard.

## The write hook is best-effort

The hook stops an implementer from editing existing tests and a test writer from
writing outside the test globs, while they work. It fails open: it allows
anything it does not recognise, and Claude Code skips it when the plugin's data
directory cannot be created. The gate's history check (no test that existed at
the base is changed or deleted, apart from behaviour the spec lists as changing)
is what enforces the rule.

## Known limits

- A project in a subdirectory of a larger git repository is not supported.
- Code landed by the review gets no second sabotage pass.
- A re-plan cannot change chunk dependencies.
- The history check attributes commits by subject: it trusts that a commit
  starting `test(` is the test writer's.
- `## Behaviour that changes` licenses changes to existing tests for the whole
  feature, not per listed behaviour.
- Test configuration outside the test globs (`conftest.py`, `pyproject.toml`, a
  Makefile target) is not protected by the integrity check.
- A `pass` is not re-checked against later commits; re-run the gate after any.
- A gate failure on coverage is not repaired automatically.
- The collection probe proves the test command reads each criterion-naming
  file, not that it runs the tests in it: a lint or type-check step over the
  test globs would also fail on the overwritten file.
- Launching the workflows by name from an installed plugin, and migrating a
  real project, are verified by the manual end-to-end run in `CONTRIBUTING.md`.

## Pointers

- [`CONTRIBUTING.md`](CONTRIBUTING.md): tests, commit gate, end-to-end run.
- [`plugins/sdd/CHANGELOG.md`](plugins/sdd/CHANGELOG.md): what changed. The 0.x
  version is at the git tag `v0.2.0-final`.
- [`LICENSE`](LICENSE): MIT.
