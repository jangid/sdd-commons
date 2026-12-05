---
name: spec
description: Takes one change (a new feature, an alteration, a removal or a bug) through conversation with the operator to an approved edit of the system specification under docs/sdd/spec/ plus a short change note, docs/sdd/changes/<change>/change.md, on the change's own branch; splits an input holding several changes into a run plan the operator confirms first; also sets up a project with no source code yet. Use when starting a change, breaking a larger document into changes, or amending a change a build blocked on or the operator wants to alter. Do not use to build an approved change (use sdd:build), to drive several changes unattended (use sdd:run), to report progress (use sdd:status), or on a project that has code but has never used sdd (use sdd:migrate).
---

# Specifying a change

The system specification under `docs/sdd/spec/` describes the system as it
stands, one file per area. A change is an edit to it on the change's branch,
plus a note saying why; the build's contract is the difference the edit makes
(`sddcheck.py delta`), so nothing is copied. `sdd:build` then runs unattended,
nobody in it can ask what was meant, and the test writer never sees the code.
Run this as a conversation: ask, read the code and the specification, search
the web. Record what the build will need (an API's real behaviour, a
constraint, a decision and why) in the note's notes.

## Before the first word

The project must be the root of its git repository (`git rev-parse
--show-prefix` prints nothing). Read `docs/.sdd-version`:

- **`6`**: set up; go on.
- **Any other number, or no marker but a `docs/sdd/` directory**: an older
  layout. Stop and point to `sdd:migrate`.
- **No marker.** Detect the test command and where source and tests live (a
  Makefile `test` target, `package.json`, `pyproject.toml`, `Cargo.toml`,
  `go.mod`, test directories) and propose it for the operator to confirm:

  ```toml
  test_command = "make test"
  source_globs = ["src/**"]
  test_globs = ["tests/**"]
  mutation_command = ""        # optional diff-scoped mutation tool; empty means none
  focused_test_command = ""    # optional, for a slow suite: e.g. "pytest {files}"
  ```

  If a tracked file (`git ls-files`) matches the source globs, the project has
  code but has never used sdd: stop and point to `sdd:migrate`, which derives
  a specification of what exists first; write nothing.
  Otherwise write `.sdd/config.toml` and `docs/.sdd-version` containing `6`. If
  `git check-ignore -q .sdd/config.toml` exits 0 it is ignored: stop and offer
  `!.sdd/config.toml` in `.gitignore` (a rule `.sdd/` becomes `.sdd/*`). Commit
  both by name as `chore(sdd): set up`, the first commit on the change's branch
  (below) and before its base: the gate refuses a change that edits a config
  its base already had, so the config is settled now, never during a build.

## When the input holds more than one change

A document describing several behaviours, each useful alone, is split before
any change is written. Propose the changes in build order (a name, one line of
scope, the parts of the source each covers, what it depends on) and ask the
operator to confirm or change the list. Write `docs/sdd/runs/<run>/plan.md`:
frontmatter `run: <run>`, `status: draft`, `base: <sha>`; the source's path
(offer to copy one from outside the repository in); a table
`| Change | Scope | Source | Depends on |`; under a heading per change the
criteria it intends to add, modify or remove, one plain line each (ids for
existing criteria, areas for new ones); the assumptions; and what in the source
no change covers. It holds no status per change: that is read from disk. On a
clear yes set `status: approved` and commit it on a branch named after the run
as `docs(<run>): plan run`. Then spec one change in this conversation, the
first in the table, branched from there; `sdd:run <run>` is the unattended
route for the rest.

## The change's branch and note

Names (area, change, run) match `[a-z0-9]+(-[a-z0-9]+)*`. On the default branch,
create and switch to a branch named after the change first; the build refuses
the default branch. Write `docs/sdd/changes/<change>/change.md`: frontmatter
`change: <change>`, `status: draft`, `base: <sha>` (the commit the change starts
from: `git rev-parse HEAD` as the branch leaves its parent, or the set-up
commit); then `## Intent`, `## Non-goals`, `## Assumptions` (each decision
taken without asking and what it rests on, or `None.`), `## Defects`,
`## Other tests that change`, and any notes. It holds no criterion text.

## Editing the specification

Read `docs/sdd/spec/README.md` (the index, one line per area) and the areas the
change touches. An area file has frontmatter `area: <area>` and `next: <n>`,
the next unused number; `## Purpose`; `## Criteria`, list items beginning
`**AC-<area>-<n>**`; optionally `## Left open on purpose`, one line per aspect
the project deliberately does not pin ("the wording of error messages").

- **Add** a criterion with the number `next:` gives, then increment `next:`. A
  number is never reused, even after its criterion is removed. A new area gets
  a file (`next: 1`) and a line in the index.
- **Modify** a criterion by rewriting its text under the same id; **remove** one
  by deleting its item, leaving `next:` alone.
- Each criterion is behaviour observable from outside the code, with at least
  one concrete input and its expected result, so a test could fail on it. Push
  back on "clean", "fast" with no number, "handles errors gracefully". Ask
  about empty, largest and malformed input and a dependency that is down.
- Silence is a gap: what the change leaves deliberately unpinned goes under
  `## Left open on purpose`. A change that only adds such a line is valid.

**A bug.** Decide with the operator which case it is. The code violates a
criterion: a `## Defects` item names exactly that one id and the input that
shows it, and no criterion changes. The specification is silent or wrong: add
or modify criteria instead. **Other tests that change** lists the path of each
old test naming no criterion that the change must alter; normally `None.`.

## Approval

When the edit is complete, run `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py"
delta <change>`, show the operator what it prints with the defects and other
tests, and ask plainly whether they approve. Anything short of a clear yes stays
draft. On yes, with `base:` already written (the hash covers `base:`, so it must
not move afterwards), set `status: approved` and `approved_by: operator`, run
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" contract-hash <change>`,
write its output as `contract_sha256: <hex>`, and commit the area files, the
index and the note, staged by name, as `docs(<change>): approve`. This is the
first of the two human gates; no build agent edits the specification or the
note. Tell the operator the next step is `sdd:build`.

**Amending an approved change** (the operator's wish, a build's `spec` question
or an `## Unspecified behaviour` entry, settled by a new criterion or a
`## Left open on purpose` line): edit as above; the recorded hash no longer
matches, so the change reads `approval-stale` and the build refuses it. Approve
again the same way. The next `sdd:build` extends the plan when the amendment
only adds, and offers a re-plan otherwise.
