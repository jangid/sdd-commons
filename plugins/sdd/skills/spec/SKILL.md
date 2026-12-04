---
name: spec
description: Takes a feature idea through conversation with the operator to one approved spec at docs/sdd/<feature>/spec.md, whose numbered acceptance criteria are what the build's tests are written from; splits an idea or document that holds several features into a confirmed feature map (docs/sdd/features.md) first; also sets up a project that has never used sdd. Use when starting a new feature or breaking a larger idea document into features, or when amending a spec that a build blocked on or that the operator wants to change. Do not use for a bug fix or small tweak that needs no spec, to build an approved spec (use sdd:build), or to report progress (use sdd:status).
---

# Writing a feature spec

You and the operator are converging on one file: `docs/sdd/<feature>/spec.md`.
Once approved, `sdd:build` runs unattended from it, and nobody in that run can
ask what was meant: the planner, the implementer and the test writer read only
this text, and the test writer never sees the code. Anything it leaves open is
guessed or, if the run notices, ends the build `blocked` with a question.

Run this as a conversation, not a form. Use plan mode, ask questions, read the
codebase, search the web — whatever gets the two of you to a clear shared
picture. Record what you learn that the build will need (an API's real
behaviour, a constraint in the existing code, a decision and why) in the spec
itself, under a research or notes section; there is no separate research stage.

## Before the first word of the spec

Read `docs/.sdd-version`. The project must be the root of its git repository
(`git rev-parse --show-prefix` prints nothing): the checker refuses otherwise.

- **It says `5`.** Set up; create `.sdd/config.toml` as below if it is missing.
- **It holds an older number.** The project still uses the 0.x layout. Stop and
  point the operator to `sdd:migrate`; write no spec beside the old corpus.
- **There is no marker** (and no `.sdd/config.toml`). This is the project's
  first sdd feature; set it up now. Detect the test command and where source
  and tests live — a Makefile `test` target, `package.json` scripts,
  `pyproject.toml` or `pytest.ini`, `Cargo.toml`, `go.mod` and the existing
  test directories are the usual tells — then propose what you found and ask
  the operator to confirm or correct it. Write `.sdd/config.toml` in this shape:

  ```toml
  test_command = "make test"
  source_globs = ["src/**"]
  test_globs = ["tests/**"]
  mutation_command = ""        # optional diff-scoped mutation tool; empty means none
  focused_test_command = ""    # optional, for a slow suite: e.g. "pytest {files}"
  ```

  Run `git check-ignore -q .sdd/config.toml` (exit 1: not ignored). If ignored,
  stop: the gate and write hook read the config in every worktree, so it must
  be tracked; offer to add `!.sdd/config.toml` to `.gitignore`, turning a rule
  `.sdd/` into `.sdd/*`. Then write `docs/.sdd-version` containing `5`. In an
  empty repository the stack and test framework are decisions for this first
  spec, and the build's first chunk sets up the test runner.

The test globs matter: they decide which files the test writer may write, and
which existing files count as tests the implementer may not touch.

## When the input holds more than one feature

An idea or document that describes several behaviours, each useful alone, is
split before any spec is written. Propose the features in build order — for
each a name, one line of scope, the parts of the source it covers and the
features it depends on — and ask the operator to confirm or change the list.
Write it to `docs/sdd/features.md`: the source's path (offer to copy a source
outside the repository in), a table `| Feature | Scope | Source | Depends on |`,
and whatever in the source no feature covers. It holds no status; `sdd:status`
reads that from disk. Then spec one feature in this run, the first whose
dependencies are built; each other one waits for its own run, so it is written
against the code as it then stands. When the file exists, read it, spec the
feature the operator names, and correct the map if scope moves. Commit it by
name with the spec, or alone as `docs(sdd): map features`.

Pick the feature name with the operator: lowercase words joined by single
hyphens (`recipe-loop`), matching `[a-z0-9]+(-[a-z0-9]+)*`. One feature, one
directory, one branch. If the session is on the default branch, create and
switch to a branch named after the feature before committing anything; the
build refuses to run on the default branch.

## What the spec says

Frontmatter `feature: <feature>` and `status: draft` (bare words; the checker
reads them), then `## Intent`, `## Non-goals`, `## Acceptance criteria` and
`## Behaviour that changes` — the checker finds the last two by these exact
headings — plus any section the feature needs, such as research notes.
Intent and non-goals bound everything after; the criteria are the centre.

**Acceptance criteria.** Each is a list item beginning `**AC-<feature>-<n>**`
(for example `**AC-recipe-loop-2** Given a recipe with no steps, run(recipe)
returns [] and logs nothing.`), numbered from 1. That token is how the
gate proves coverage: every criterion must be named by at least one test, and
the feature name in it stops a later feature's tests from satisfying this
one. Each criterion states behaviour observable from outside the code, with at
least one concrete input and its expected result, written so a test could fail
on it. Push back on a criterion no test could check — "the code is clean",
"it should be fast" with no number, "handles errors gracefully" — and work
with the operator until it names what a caller would see. Ask about the
boundaries and the failures: empty input, the largest input, the malformed
one, the dependency that is down. The test writer works only from this text,
so behaviour the spec does not state is behaviour no test will hold.

**Behaviour that changes.** List every existing behaviour this feature
deliberately alters, each as before → after, or write the single word `None.`
under `## Behaviour that changes`. During the build, existing tests may change only
where this section says so, and only by the test writer. Leave one out and the
build meets tests defending the old behaviour that it cannot change: it ends
blocked until the spec is amended and approved again. Read the code the
feature touches and ask specifically about this section.

## Approval

The spec is written with `status: draft`. When it is complete, show the
operator the acceptance criteria and the behaviour-that-changes section and
ask plainly whether they approve it. Only on a clear yes set `status:
approved`; anything short of that stays draft. Then commit the spec — with
`.sdd/config.toml` and `docs/.sdd-version` if you created them — staging those
paths by name, with a subject like `docs(<feature>): approve spec`.

Approval is the first of the two human gates; no build run edits the spec.
When the spec is committed, tell the operator the next step is `sdd:build`.

**Editing an approved spec** sets it back to `status: draft` until the
operator approves it again. Its hash then no longer matches the one recorded
in any existing `plan.md`, so the next `sdd:build` will ask whether to re-plan.
This is the normal route after a build blocks with a `spec` question: amend
the spec to answer it, re-approve, and run `sdd:build` again.
