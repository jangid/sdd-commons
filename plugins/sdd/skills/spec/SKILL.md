---
name: spec
description: Takes one change (a new feature, an alteration, a removal or a bug) through conversation with the operator to an approved edit of the system specification under docs/sdd/spec/ plus a short change note, docs/sdd/changes/<change>/change.md, on the change's own branch; splits an input holding several changes into a run plan the operator confirms first; also sets up a project with no source code yet. Use when starting a change, breaking a larger document into changes, or amending a change a build blocked on or the operator wants to alter. Do not use to build an approved change (use sdd:build), to drive several changes unattended (use sdd:run), to report progress (use sdd:status), or on a project that has code but has never used sdd (use sdd:migrate).
---

# Specifying a change

The system specification under `docs/sdd/spec/` describes the system as it
stands, one file per area. A change is an edit to it on its own branch plus a
note saying why; the difference the edit makes (`sddcheck.py delta`) is the
contract `sdd:build` runs from, unattended. Hold a conversation (ask, read the
code, search the web); record what the build will need in the note, such as an
API's real behaviour, a constraint in the existing code, or a decision and the
reason for it.

## Before the first word

The project must be the root of its git repository (`git rev-parse
--show-prefix` prints nothing). Read `docs/.sdd-version`:

- **`6`**: set up; go on.
- **Any other number, or no marker but a `docs/sdd/` directory**: an older
  layout. Stop and point to `sdd:migrate`.
- **No marker.** Detect the test command and where source and tests live
  (Makefile, `package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`) and propose:

  ```toml
  test_command = "make test"
  source_globs = ["src/**"]
  test_globs = ["tests/**"]
  mutation_command = ""        # optional diff-scoped mutation tool; empty means none
  focused_test_command = ""    # optional, for a slow suite: e.g. "pytest {files}"
  ```

  If a tracked file (`git ls-files`) matches the source globs, the project has
  code but has never used sdd: stop and point to `sdd:migrate`, which derives
  a specification of what exists first; write nothing. Otherwise the project
  is set up once its branch exists (next section).

## The branch, and set-up

Names (area, change, run) match `[a-z0-9]+(-[a-z0-9]+)*`. Name the change (or,
for several, the run: below); on the default branch, create and switch to a
branch named after it before committing anything. With no marker, now write
`.sdd/config.toml` and `docs/.sdd-version` containing `6` (if `git check-ignore
-q .sdd/config.toml` exits 0, stop and offer `!.sdd/config.toml` in
`.gitignore`) and commit both by name as `chore(sdd): set up`, the first commit
on that branch. For a single change, the set-up commit is the change's `base:`:
the gate refuses a change that edits a config its base already had.

## When the input holds more than one change

A document describing several behaviours, each useful alone, is split before
any change is written. Propose the changes in build order (a name, one line of
scope, the parts of the source each covers, what it depends on) and ask the
operator to confirm or change the list. Write `docs/sdd/runs/<run>/plan.md`:
frontmatter `run: <run>`, `status: draft`, `base: <sha>`; the source's path
(offer to copy one from outside the repository in); a table
`| Change | Scope | Source | Depends on | Defects | Other tests |`; under a heading per change the
criteria it intends to add, modify or remove, one plain line each (ids for
existing criteria, areas for new ones); the assumptions; and what in the source
no change covers. A row's `Defects` cell names the criteria that change may fix
as `## Defects` entries (their ids), or `none`: `sdd:run` approves no other
defect itself. Its `Other tests` cell names the old tests naming no criterion
that the change may list under `## Other tests that change` (paths), or `none`:
ask which a change to a shared object, list or count will break, since the run
stops for the operator on any other. It holds no status per change: that is read from disk. On a
clear yes set `status: approved` and commit it on the run's branch as
`docs(<run>): plan run`; in a new project set-up is the first commit on the
run's branch and the plan follows it. The run plan's `base:` is the commit the
plan is committed on top of, and the run's first change branches from the
plan's commit. To spec that first change now, create the branch named after it
at the plan's commit and switch to it; then spec one change in this
conversation, the first in the table, on that branch. `sdd:run <run>` is the
unattended route for the rest.

## The change note

Write `docs/sdd/changes/<change>/change.md`: frontmatter `change: <change>`,
`status: draft`, `base: <sha>` (the set-up commit if you just made one, the
plan's commit for a run's first change, else `git rev-parse HEAD` as the branch
leaves its parent); then `## Intent`, `## Non-goals`, `## Assumptions` (each
decision taken without asking and what it rests on, or `None.`), `## Defects`
(each item naming one criterion id and the input that shows it, or `None.`),
`## Other tests that change` (paths of old tests naming no criterion that the
change must alter, or `None.`), and notes. It holds no criterion text.

**A draft change laid out by `sdd:migrate`** has no `base:` and keeps its
criteria under `## Notes`. On picking one up, on its own branch: move each of
those criteria into its area file as "Editing the specification" says, delete
their text from the note, and write `base:` as above.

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

**A bug.** Decide with the operator: the code violates a criterion (a
`## Defects` item; no criterion changes), or the specification is silent or
wrong (add or modify criteria).

## Approval

When the edit is complete, run `python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py"
delta <change>`, show the operator its output with the defects and other tests,
and ask plainly whether they approve; anything short of a clear yes stays draft.
On yes, with `base:` already written (the hash covers `base:`, so it must not
move afterwards), set `status: approved` and `approved_by: operator` (the hash
covers the label too, and `contract-hash` refuses a note without it), then run
`python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" contract-hash <change>`,
write its output as `contract_sha256: <hex>`, and commit the area files, index
and note by name as `docs(<change>): approve`: the first human gate, before
`sdd:build`. No build agent edits the specification or note.

**Amending an approved change** (the operator's wish, a build's `spec` question
or an `## Unspecified behaviour` entry, settled by a new criterion or a
`## Left open on purpose` line): first set the note's `status: draft`, then edit
as above; passed or not, it reads `draft` (`blocked` while a blocked report
stands) until approved again the same way, which writes the new hash; the build
then extends the plan if the amendment only adds, plans again only the chunks
naming a criterion it changed when that can be pinned down, else re-plans.

**Amending an approved run plan** is the operator's alone, and only between
two changes: the last one built has passed its gate and the next has no note
yet. Set the plan to `status: draft`, edit it, and on a clear yes approve and
commit it as `docs(<run>): plan run` on the tip of the run's line, before the
next change branches. The gate fails a run-approved change under which a run
plan changed; a change already drafted that needs more than its row allows
takes the operator's own approval instead.
