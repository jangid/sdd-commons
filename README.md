# sdd-commons

Spec-Driven Development for Claude Code, packaged as the `sdd` plugin (1.0.0).

## What it is

You and Claude agree on one spec for a feature. You approve it. Then
`/sdd:build` builds the feature without you: an implementer writes the code, a
separate test writer writes the tests from the spec without seeing the code, and
a saboteur plants small breakages to check the tests notice. The cycle leaves
tests in your project's own test tree, which run under your own test command by
hand or in CI. Nothing from SDD is needed to run them.

There are two human gates: you approve the spec, and you review the pull
request. `/sdd:build` never pushes and never opens a pull request; you do.

## Requirements

- Claude Code with the Workflow tool enabled. Without it `/sdd:build` says so
  and stops; there is no fallback.
- Python 3.11 or later (`python3`) for the gate script `tools/sddcheck.py`.
- git. The project must be the root of its git repository.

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
`ac-coverage`, `test-integrity`, `sabotage`) are listed by `--help`. CI runs
checks only; it does not run agents.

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
- Launching the workflows by name from an installed plugin, and migrating a
  real project, are verified by the manual end-to-end run in `CONTRIBUTING.md`.

## Pointers

- [`CONTRIBUTING.md`](CONTRIBUTING.md): tests, commit gate, end-to-end run.
- [`plugins/sdd/CHANGELOG.md`](plugins/sdd/CHANGELOG.md): what changed. The 0.x
  version is at the git tag `v0.2.0-final`.
- [`LICENSE`](LICENSE): MIT.
