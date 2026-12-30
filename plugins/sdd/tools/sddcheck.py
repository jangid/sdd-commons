#!/usr/bin/env python3
"""sddcheck: the SDD plugin's mechanical checker (standard library only, Python 3.11+).

Usage:
    sddcheck.py [--root DIR] status [CHANGE]
        one `<change>\\t<phase>` line per change (`<change>\\terror: <message>` for one
        that cannot be read), each followed by one
        `question\\t<change>\\t<entry id>\\t<question>` line per `unspecified` entry
        of its sabotage ledger, then one `run\\t<run>\\t<position or done>` line per run
        (the first change of the run not yet at `pass`; `awaiting approval` while the
        plan is not approved), then
        `spec\\t<areas>\\t<criteria>`; with CHANGE, only that change's line
    sddcheck.py [--root DIR] delta CHANGE
        print the change's delta (its note's `base:` to the working tree) as JSON
    sddcheck.py [--root DIR] contract-hash CHANGE
        print the sha256 of the change's contract (the delta, the base's full sha, the
        note's `approved_by` and its body); refused until `approved_by` is `operator`
        or `run`
    sddcheck.py [--root DIR] amendment CHANGE
        print JSON {"additive", "added", "left_open_added"}: whether the contract at
        HEAD grew only by added criteria or left-open lines since the commit that
        wrote the plan's contract_sha256
    sddcheck.py [--root DIR] coverage
        print each criterion no test names and each test token the spec lacks
        (exit 1 if any)
    sddcheck.py [--root DIR] test-integrity --change CHANGE --role ROLE --start SHA --head REF
        print each path ROLE (implementer | test-writer) changed on its branch that
        it may not (exit 1 if any)
    sddcheck.py [--root DIR] sabotage CHANGE
        print each open sabotage-ledger entry (exit 1 if any); a `crashed` entry
        is not open, but a ticked chunk with no other kind is a finding
    sddcheck.py [--root DIR] gate CHANGE [--base SHA]
        run all four checks, write report.md, print a summary (exit 0 only when the
        report reads `pass`; any error marks an existing report `fail`). The base is
        the note's `base:`; a `--base` must name that same commit (any other base
        changes what the checks judge). Its collection probe overwrites the test
        files naming a criterion the change touched one at a time, one run each; for
        the change `backfill` (every test file naming a derived criterion: its
        delta) it is batched, as in verify-all
    sddcheck.py [--root DIR] unfinished CHANGE [--base SHA]
        print chunk work a dead run left after the last boundary commit (plan, close,
        amend plan, reclassify sabotage entries, land review finding, re-plan), also
        on a fully ticked plan, and the reset (exit 1 if any). The base defaults to
        the note's `base:`; a `--base` must be that commit or an ancestor of it (an
        earlier one only searches further back)
    sddcheck.py [--root DIR] verify-all
        coverage plus the collection probe over every test file naming a criterion,
        for a scheduled or CI run (exit 1 on any finding); the gate does not run it.
        The probe is batched: every file is overwritten at once, each with a line
        carrying a token of its own, and a failing run whose output holds a file's
        token proves that file read; rounds repeat over the unproven files until one
        proves none, and those left are then probed one at a time. How many runs
        depends on the runner: one when it reports every unparseable file with its
        offending line, one per file plus one when it reports none or stops at the
        first; never more than that
    sddcheck.py [--root DIR] history CHANGE
        print what the gate's history check (check 3) finds in the change's commits
        so far, from the note's `base:` to HEAD (exit 1 if any): a merge whose parent
        does not descend from the base, an existing test changed outside the rules,
        a config or id-rule breach. It runs no test, so a build can ask before it
        launches for what the gate would otherwise find only after it
    sddcheck.py [--root DIR] build-input CHANGE
        print, as JSON, the `args` the `sdd:build` workflow takes for CHANGE: base,
        head, the contract (the delta plus the note's defects), the ledger, the
        config's commands, the plugin's directory, and the chunks of plan.md with
        their ticks (`null` with no plan), and `reviewed` (the head of an earlier
        report since which nothing outside docs/sdd/ changed, else ""). For a plan written before an additive
        amendment it adds `amend`; after any other amendment it refuses (exit 2)
        until the operator has decided on a re-plan
    sddcheck.py [--root DIR] clear-worktrees
        remove the worktrees finished workflow agents left under `.claude/worktrees/`:
        each one carrying the ref `refs/worktree/sdd-start` that git holds clean
        (nothing modified, nothing untracked that is not ignored). Prints
        `removed\t<path>` or `kept\t<path>\t<reason>` per worktree and always exits
        0. Branches stay, so no commit is lost. Needs only the repository root (no
        marker, no config). Run it only while no worktree agent is at work: a
        running agent's worktree can be clean too
    sddcheck.py --help

`--root` is the repository root (default: the current directory). Every subcommand
refuses a project that is not its repository's root, or whose `docs/.sdd-version`
is not `6` (`marker <n>: run sdd:migrate`; with no marker, `run sdd:spec to set the
project up`, or `run sdd:migrate` when `docs/sdd/` exists), and needs a valid
`.sdd/config.toml`. One exception: a project part-way through the migration (an
older marker or none, and a tracked backfill note `docs/sdd/changes/backfill/
change.md`, specification index `docs/sdd/spec/README.md`, or area file under
`docs/sdd/spec/` with `area:` frontmatter; a 1.x feature named `spec` is none of
these) is read, since
the migration writes marker 6 only after `gate backfill` passes; a subcommand naming
a change may then name only `backfill`, and `status` first prints
`migrating\\t<areas done>\\t<areas left>` (the backfill plan's ticked and unticked
chunks; before the plan, every area the backfill's delta adds to is left; before
the backfill note, 0 and 0). For the change `backfill` the gate also fails on every
source path it changed: the backfill tests the code as it stands.

Exit codes (the same for every subcommand in this file):
    0  clean
    1  findings (a check ran and reported problems)
    2  usage or configuration error

Phases of a change, in the order they are decided (first match wins):
    blocked (a report whose status is `blocked`), draft (the note is not approved),
    approval-stale (the recorded contract_sha256 is not the contract's hash now,
    or `approved_by` is not `operator` or `run`),
    approved (no plan), plan-stale (the plan's hash is not the note's), building,
    built, then the report's own status (pass | fail).
    Before all of these, a report reading `pass` whose `head:` is HEAD or an ancestor
    of it is judged at that head (the note, plan and delta there): if it holds there
    and the note on disk is still approved with the same hash, the phase is `pass`,
    whatever later commits (a stacked change, a merge) added. This
    is the known limit "a `pass` is not re-checked against later commits" made
    explicit; the gate itself always measures the working tree.

The file has five bounded sections: PARSING (on-disk formats -> dataclasses: areas,
changes, the delta and contract hash, runs, plans), PHASE (what state a change or a
run is in, an additive amendment, unfinished work), GATE CHECKS (checks 2 to 4),
GATE (running the four checks, writing the report) and CLI.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import signal
import stat
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

# A name of an area, a change or a run: lowercase alphanumeric words joined by single
# hyphens.
NAME_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")

# A criterion token, AC-<area>-<n>, anywhere in a text: group 1 is the area, group 2
# the number. The lookarounds are what keep areas apart:
# - (?<![\w-]): the token may not continue a word or an id to its left, so
#   `XAC-auth-1` and `x-AC-auth-1` name nothing;
# - (?![\w-]): nor continue to its right, so `AC-auth-1` is not found inside
#   `AC-auth-10`, `AC-auth-1x` or `AC-auth-1-b`.
# The area group is greedy and the digits must close the token, so `AC-auth-v2-1`
# reads as area `auth-v2`, number 1, and never as a criterion of area `auth`.
TOKEN_RE = re.compile(r"(?<![\w-])AC-([a-z0-9]+(?:-[a-z0-9]+)*)-(\d+)(?![\w-])")


# The project's configuration, relative to the root.
CONFIG_PATH = ".sdd/config.toml"


class SddError(Exception):
    """A usage or configuration problem (CLI exit code 2)."""


# ---------------------------------------------------------------------------
# PARSING: on-disk formats -> dataclasses
# ---------------------------------------------------------------------------


@dataclass
class Config:
    """The project's `.sdd/config.toml`."""

    test_command: str
    source_globs: list[str]
    test_globs: list[str]
    mutation_command: str
    # Optional narrower command for the sabotage runs; "" means use `test_command`.
    focused_test_command: str = ""


def load_config(root: Path) -> Config:
    """Read `.sdd/config.toml`; `test_command` and `test_globs` are required."""
    path = root / CONFIG_PATH
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SddError(f"missing config: {path}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise SddError(f"invalid TOML in {path}: {exc}") from None
    for key in ("test_command", "test_globs"):
        if key not in data:
            raise SddError(f"{path} lacks required key `{key}`")
    # A bare string would silently split into characters under list(); insist on lists.
    for key in ("source_globs", "test_globs"):
        value = data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise SddError(f"{path}: `{key}` must be a list of strings")
    # The focused command is run over a list of test files, so it must say where
    # they go; without the placeholder it would silently run something else.
    focused = str(data.get("focused_test_command", ""))
    if focused and "{files}" not in focused:
        raise SddError(f"{path}: `focused_test_command` must contain `{{files}}`")
    return Config(
        test_command=str(data["test_command"]),
        source_globs=list(data.get("source_globs", [])),
        test_globs=list(data["test_globs"]),
        mutation_command=str(data.get("mutation_command", "")),
        focused_test_command=focused,
    )


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """Translate a path glob to a regex: `**` spans directories, `*` and `?` do not."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")  # zero or more whole directories
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")  # `**` not followed by `/`: everything below
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out))


def is_test_path(cfg: Config, rel: str) -> bool:
    """True when the repo-relative path `rel` matches any of the config's test globs."""
    return any(_glob_regex(g).fullmatch(rel) for g in cfg.test_globs)


def _frontmatter(text: str) -> dict[str, str]:
    """Parse a leading `---` block of `key: value` lines (no YAML library, no nesting)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def _section(text: str, heading: str) -> str | None:
    """The body under `## <heading>` up to the next `## ` heading, or None if absent."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == f"## {heading}":
            body = []
            for nxt in lines[i + 1 :]:
                if nxt.startswith("## "):
                    break
                body.append(nxt)
            return "\n".join(body)
    return None


def _section_lines(text: str, heading: str) -> list[tuple[int, str]]:
    """The lines under `## <heading>` as `_section` finds them, each with its 1-based
    line number in `text`, so a finding can name the line in the file."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == f"## {heading}":
            found = []
            for j in range(i + 1, len(lines)):
                if lines[j].startswith("## "):
                    break
                found.append((j + 1, lines[j]))
            return found
    return []


def _read_text(path: Path) -> str:
    """Read a UTF-8 file; undecodable or unreadable files become SddError (exit 2)."""
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise SddError(f"cannot read {path}: {exc}") from None


def _named_dir(kind: str, parent: Path, name: str) -> Path:
    """`parent/<name>`; rejects names that are not valid (so no path escapes)."""
    if not NAME_RE.fullmatch(name):
        raise SddError(f"invalid {kind} name: {name!r}")
    return parent / name


# Where the specification, the changes and the runs live, relative to the root.
SPEC_DIR = "docs/sdd/spec"
CHANGES_DIR = "docs/sdd/changes"
RUNS_DIR = "docs/sdd/runs"


def _change_dir(root: Path, change: str) -> Path:
    """`docs/sdd/changes/<change>`: the note, plan, ledger and report of one change."""
    return _named_dir("change", root / CHANGES_DIR, change)


def _normalise(text: str) -> str:
    """Collapse every run of whitespace to one space and trim: reflowing is not editing."""
    return " ".join(text.split())


def _body(text: str) -> str:
    """`text` with its leading `---` frontmatter block removed (unchanged when it has none)."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "".join(lines[i + 1 :])
    return ""  # unterminated: `_frontmatter` reads every line as frontmatter too


# A Markdown list item, at any indentation: group 1 the indentation, group 2 the content.
_ITEM_RE = re.compile(r"^([ \t]*)(?:[-*+]|\d+[.)])[ \t]+(.*)$")
# A Markdown heading of any level (a `### ` inside a section ends a criterion too).
_HEADING_RE = re.compile(r"^#{1,6}[ \t]")
# The bold id that opens a criterion's list item: `**AC-<area>-<n>**`.
_LEAD_RE = re.compile(r"\*\*([^*]*)\*\*")


@dataclass
class Criterion:
    """One numbered criterion of an area; `text` is whitespace-normalised, id excluded."""

    id: str
    area: str
    number: int
    text: str


@dataclass
class Area:
    """One area file `docs/sdd/spec/<area>.md`."""

    name: str
    next: int  # the next unused criterion number
    criteria: list[Criterion]
    left_open: list[str]  # the lines under `## Left open on purpose`, normalised


def parse_area(name: str, text: str) -> Area:
    """Parse the text of area `name`'s file.

    A criterion is a list item under `## Criteria` whose content begins with the bold
    id `**AC-<name>-<n>**`. Its text is the rest of that line and every line after it
    up to the next heading or the next list item no deeper than its own (a deeper,
    indented list is part of the criterion), whitespace-normalised. Any other list
    item under `## Criteria` that is not nested in a criterion is SddError naming the
    file and line: a criterion written without the exact bold lead must not silently
    drop out of coverage, the delta and the hash. SddError too when the area is named
    `readme`, when `next:` is missing or not a number, when the frontmatter names
    another area, when a criterion's id is not a token, belongs to another area, or
    repeats an earlier id.
    """
    if name == "readme":
        # On a case-insensitive filesystem `readme.md` is the index `README.md`.
        raise SddError("an area may not be named readme: it collides with the index README.md")
    meta = _frontmatter(text)
    if meta.get("area", name) != name:
        raise SddError(f"area file {name}.md says `area: {meta['area']}`")
    try:
        next_number = int(meta["next"])
    except (KeyError, ValueError):
        raise SddError(f"area {name}: frontmatter needs `next:` with a number") from None
    criteria: list[Criterion] = []
    # The criterion being read: its fields so far, its item's indentation, its lines.
    current: tuple[str, int, int, list[str]] | None = None

    def close() -> None:
        if current is not None:
            cid, number, _, parts = current
            criteria.append(Criterion(cid, name, number, _normalise(" ".join(parts))))

    for number, line in _section_lines(text, "Criteria"):
        item = _ITEM_RE.match(line)
        lead = _LEAD_RE.match(item.group(2)) if item else None
        nested = item and current is not None and len(item.group(1)) > current[2]
        if item and not nested and not (lead and lead.group(1).startswith("AC-")):
            # A top-level item that is not a criterion: most likely one written without
            # the exact bold lead (`- AC-x-1 ...`, `__AC-x-1__`, `** AC-x-1**`), which
            # would otherwise be silently outside coverage, the delta and the hash.
            raise SddError(
                f"{SPEC_DIR}/{name}.md:{number}: a list item under `## Criteria` must "
                f"begin `**AC-{name}-<n>**`: {line.strip()!r}"
            )
        if lead and lead.group(1).startswith("AC-"):
            close()
            token = TOKEN_RE.fullmatch(lead.group(1))
            if token is None:
                raise SddError(f"area {name}: malformed criterion id {lead.group(1)!r}")
            if token.group(1) != name:
                raise SddError(f"area {name} holds criterion {lead.group(1)} of another area")
            if any(c.id == lead.group(1) for c in criteria):
                raise SddError(f"area {name}: duplicate criterion id {lead.group(1)}")
            rest = item.group(2)[lead.end() :]
            current = (lead.group(1), int(token.group(2)), len(item.group(1)), [rest])
        elif _HEADING_RE.match(line):
            close()  # a deeper heading (`### `) inside the section ends a criterion
            current = None
        elif current is not None:
            current[3].append(line)
    close()
    left_open = []
    for line in (_section(text, "Left open on purpose") or "").splitlines():
        item = _ITEM_RE.match(line)
        entry = _normalise(item.group(2) if item else line)
        if entry:
            left_open.append(entry)
    return Area(name, next_number, criteria, left_open)


def load_system_spec(root: Path, ref: str | None = None) -> dict[str, Area]:
    """Every area of the specification, by name: the working tree, or commit `ref`.

    An area is a file `docs/sdd/spec/<name>.md` whose name is valid; the index
    `README.md` (upper case) is not one. At a commit the files are listed with
    `git ls-tree` and read with `git show`; a commit with no `docs/sdd/spec/` has an
    empty specification. An unknown `ref` raises SddError.
    """
    texts: dict[str, str] = {}
    if ref is None:
        directory = root / SPEC_DIR
        if directory.is_dir():
            for path in directory.glob("*.md"):
                if path.is_file() and NAME_RE.fullmatch(path.stem):
                    texts[path.stem] = _read_text(path)
    else:
        sha = _require_commit(root, ref)
        listed = _git(root, "ls-tree", "--name-only", "-z", sha, f"{SPEC_DIR}/")
        if listed.returncode != 0:
            raise SddError(f"git ls-tree failed in {root}: {listed.stderr.decode().strip()}")
        for rel in listed.stdout.decode("utf-8", errors="replace").split("\0"):
            stem, dot, ext = rel.rpartition("/")[2].rpartition(".")
            if not (dot and ext == "md" and NAME_RE.fullmatch(stem)):
                continue
            shown = _git(root, "show", f"{sha}:{rel}")
            if shown.returncode != 0:
                raise SddError(f"cannot read {rel} at {ref}: {shown.stderr.decode().strip()}")
            try:
                texts[stem] = shown.stdout.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise SddError(f"cannot read {rel} at {ref}: {exc}") from None
    return {name: parse_area(name, texts[name]) for name in sorted(texts)}


@dataclass
class Change:
    """A change's note, `docs/sdd/changes/<change>/change.md`."""

    name: str
    status: str
    base: str
    contract_sha256: str
    approved_by: str
    defects: list[str]  # criterion ids named under ## Defects, first appearance order
    other_tests: list[str]  # paths under ## Other tests that change
    body: str  # the note with its frontmatter removed (the contract hash reads it)


def _list_items(text: str, heading: str, where: Path) -> list[str]:
    """The list items under `## <heading>`, each normalised to one line.

    The section holds `None.` (or is absent): no items. Otherwise every non-blank line
    is a list item or an indented continuation of one; anything else is SddError, so a
    section written as prose is never read as empty.
    """
    section = _section(text, heading)
    if section is None or section.strip() == "None.":
        return []
    items: list[str] = []
    for line in section.splitlines():
        item = _ITEM_RE.match(line)
        if item and not item.group(1):
            items.append(item.group(2))
        elif not line.strip():
            continue
        elif items and line[:1] in (" ", "\t"):
            items[-1] += " " + line  # a wrapped item
        else:
            raise SddError(f"{where}: `## {heading}` must hold `None.` or list items")
    return [_normalise(i) for i in items]


def load_change(root: Path, change: str) -> Change:
    """Read change `change`'s note.

    Each item under `## Defects` must name exactly one criterion id: a defect is one
    violated criterion and the input that shows it. Items under `## Other tests that
    change` are paths, surrounding backticks removed. SddError when the note is
    missing, unreadable, names another change in `change:`, or breaks those rules.
    """
    path = _change_dir(root, change) / "change.md"
    if not path.is_file():
        raise SddError(f"no change note for {change!r}: {path}")
    return _parse_change(change, _read_text(path), path)


def _parse_change(change: str, text: str, path: Path | str) -> Change:
    """Parse the text of change `change`'s note (see `load_change`); `path` names it in errors."""
    meta = _frontmatter(text)
    if meta.get("change", change) != change:
        raise SddError(f"{path} says `change: {meta['change']}`")
    defects: list[str] = []
    for item in _list_items(text, "Defects", path):
        ids = list(dict.fromkeys(m.group(0) for m in TOKEN_RE.finditer(item)))
        if len(ids) != 1:
            raise SddError(f"{path}: a defect must name exactly one criterion: {item!r}")
        if ids[0] not in defects:
            defects.append(ids[0])
    return Change(
        name=change,
        status=meta.get("status", ""),
        base=meta.get("base", ""),
        contract_sha256=meta.get("contract_sha256", ""),
        approved_by=meta.get("approved_by", ""),
        defects=defects,
        other_tests=[i.strip("`") for i in _list_items(text, "Other tests that change", path)],
        body=_body(text),
    )


def list_changes(root: Path) -> list[str]:
    """Sorted names of the directories under `docs/sdd/changes/` that hold a change.md."""
    base = root / CHANGES_DIR
    if not base.is_dir():
        return []
    return sorted(
        d.name
        for d in base.iterdir()
        if d.is_dir() and NAME_RE.fullmatch(d.name) and (d / "change.md").is_file()
    )


@dataclass
class Delta:
    """What a change does to the specification, between two trees (see compute_delta)."""

    added: list[Criterion]
    modified: list[tuple[Criterion, Criterion]]  # (before, after)
    removed: list[Criterion]
    left_open_added: list[tuple[str, str]]  # (area, line)
    left_open_removed: list[tuple[str, str]]


def _id_key(c: Criterion) -> tuple[str, int]:
    """Order criteria by area, then number as a number (AC-p-2 before AC-p-10)."""
    return (c.area, c.number)


def compute_delta(root: Path, base: str, head: str | None = None) -> Delta:
    """The criteria and left-open lines that differ between commit `base` and `head`.

    `head=None` reads the working tree (as `load_system_spec` does), so a contract is
    hashed over what is on disk; on the clean tree the gate requires that is HEAD.
    Added: an id at head the base lacks; modified: an id in both whose normalised text
    differs; removed: an id the base has and head lacks. Left-open lines are compared
    per area. Every list is sorted by id (area, then line, for the left-open lines).
    Prose outside `## Criteria` and `## Left open on purpose` is not part of it.
    """
    before, after = load_system_spec(root, base), load_system_spec(root, head)
    old = {c.id: c for area in before.values() for c in area.criteria}
    new = {c.id: c for area in after.values() for c in area.criteria}
    opened: list[tuple[str, str]] = []
    closed: list[tuple[str, str]] = []
    for name in set(before) | set(after):
        was = before[name].left_open if name in before else []
        now = after[name].left_open if name in after else []
        opened += [(name, line) for line in now if line not in was]
        closed += [(name, line) for line in was if line not in now]
    return Delta(
        added=sorted((c for i, c in new.items() if i not in old), key=_id_key),
        modified=sorted(
            ((old[i], c) for i, c in new.items() if i in old and old[i].text != c.text),
            key=lambda pair: _id_key(pair[1]),
        ),
        removed=sorted((c for i, c in old.items() if i not in new), key=_id_key),
        left_open_added=sorted(opened),
        left_open_removed=sorted(closed),
    )


def delta_json(delta: Delta) -> str:
    """The canonical JSON of `delta`: what the contract hash covers and `delta` prints.

    Each list is sorted here (by id, numbers as numbers; left-open lines by area then
    line), whatever order the Delta holds, and the JSON has sorted keys and no spaces
    between tokens, so the same delta always gives the same string.
    """
    def crit(c: Criterion) -> dict[str, str]:
        return {"id": c.id, "text": c.text}

    data = {
        "added": [crit(c) for c in sorted(delta.added, key=_id_key)],
        "modified": [
            {"id": after.id, "before": before.text, "after": after.text}
            for before, after in sorted(delta.modified, key=lambda pair: _id_key(pair[1]))
        ],
        "removed": [crit(c) for c in sorted(delta.removed, key=_id_key)],
        "left_open_added": [list(p) for p in sorted(delta.left_open_added)],
        "left_open_removed": [list(p) for p in sorted(delta.left_open_removed)],
    }
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


# The only values `approved_by` may hold: who approved the contract. The label is
# part of the contract hash, so it must be written before the hash is computed.
APPROVERS = ("operator", "run")


def contract_hash(root: Path, change: str) -> str:
    """The sha256 of the change's contract (design §7.3).

    The hashed text is the delta's JSON, a newline, the full sha the note's `base:`
    resolves to, a newline, the note's `approved_by` (`operator` or `run`), a newline,
    then the note's body. The delta runs from that base to the working tree
    (`compute_delta`). The base is in the hash because every check measures from it:
    moving it after approval would narrow what the gate inspects. Spelling the same
    commit differently (a short sha) changes nothing. The label is in it because it
    decides what the gate allows (a run licenses under `## Other tests that change` only
    what its plan named):
    relabelling after approval is an edit to the contract. The rest of the
    frontmatter is left out, so writing `status` and the hash itself at approval does
    not change the hash; any other edit to the note, to a criterion or to a
    left-open line does. SddError when `base:` is missing or unknown, or when
    `approved_by` is not `operator` or `run` (a draft not yet labelled has no
    contract to hash: the skills write the label first).
    """
    note = load_change(root, change)
    base_sha = _require_base(root, note)
    return _hash_contract(compute_delta(root, base_sha), note, base_sha)


def _hash_contract(delta: Delta, note: Change, base_sha: str) -> str:
    """The contract hash of an already computed `delta`, `note` and resolved base sha.

    The gate computes the delta once and hashes it here rather than recomputing it.
    SddError when the note's `approved_by` is not one of APPROVERS: only those two
    exact spellings are hashed, so the label has one canonical form.
    """
    if note.approved_by not in APPROVERS:
        raise SddError(
            f"change {note.name!r}: approved_by must be `operator` or `run` before the "
            f"contract is hashed (it is {note.approved_by!r})"
        )
    canonical = (
        delta_json(delta) + "\n" + base_sha + "\n" + note.approved_by + "\n" + note.body
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_ids(root: Path, base: str) -> list[str]:
    """Findings against the id rules, the working tree compared with commit `base`.

    A criterion number is never reused, so: every id in an area must be below its
    `next`; an area's `next` may not go below the base's; and an id the base lacks
    must not be below the base's `next` for its area (that number was handed out
    before, even if its criterion has since been removed). An area new since the base
    has no base `next`. [] when the rules hold.
    """
    before, after = load_system_spec(root, base), load_system_spec(root)
    findings: list[str] = []
    for name, area in after.items():
        findings += [
            f"{c.id} is not below `next: {area.next}` of area {name}"
            for c in area.criteria
            if c.number >= area.next
        ]
        old = before.get(name)
        if old is None:
            continue
        if area.next < old.next:
            findings.append(f"area {name}: `next` went down from {old.next} to {area.next}")
        old_ids = {c.id for c in old.criteria}
        findings += [
            f"{c.id} is new but below the base's `next: {old.next}`: numbers are never reused"
            for c in area.criteria
            if c.id not in old_ids and c.number < old.next
        ]
    return findings


@dataclass
class Run:
    """A run plan, `docs/sdd/runs/<run>/plan.md`."""

    name: str
    status: str
    base: str
    changes: list[str]  # in the table's (build) order
    # Per change, the criterion ids the plan names it may fix as `## Defects` entries
    # (the table's `Defects` column; every change maps to [] when there is none).
    defects: dict[str, list[str]] = field(default_factory=dict)
    # Per change, the old tests the plan names it may list under `## Other tests that
    # change` (the table's `Other tests` column; [] when there is none).
    other_tests: dict[str, list[str]] = field(default_factory=dict)


def _run_dir(root: Path, run: str) -> Path:
    """`docs/sdd/runs/<run>`."""
    return _named_dir("run", root / RUNS_DIR, run)


def list_runs(root: Path) -> list[str]:
    """Sorted names of the directories under `docs/sdd/runs/` that hold a plan.md."""
    base = root / RUNS_DIR
    if not base.is_dir():
        return []
    return sorted(
        d.name
        for d in base.iterdir()
        if d.is_dir() and NAME_RE.fullmatch(d.name) and (d / "plan.md").is_file()
    )


def _cells(line: str) -> list[str]:
    """The cells of a Markdown table row, stripped."""
    return [c.strip() for c in line.strip().strip("|").split("|")]


def load_run(root: Path, run: str) -> Run:
    """Read run `run`'s plan: frontmatter and the changes of its table, in order.

    The table is the one whose header's first cell is `Change`; a row's first cell is
    a change name (backticks allowed). A header cell `Defects` names the column of the
    criteria each change may fix as `## Defects` entries: criterion ids (backticks and
    commas allowed) or `none`; an empty or missing cell, or no such column, is none.
    A header cell `Other tests` names the column of the old tests each change may
    list under `## Other tests that change`: paths (backticks and commas allowed) or
    `none`, read the same way. SddError when the plan is missing, has no such table,
    a row names an invalid change, or a `Defects` cell is anything else.
    """
    path = _run_dir(root, run) / "plan.md"
    if not path.is_file():
        raise SddError(f"no run plan for {run!r}: {path}")
    return _parse_run(run, _read_text(path), path)


def _parse_run(run: str, text: str, path: Path | str) -> Run:
    """Parse the text of run `run`'s plan (see `load_run`); `path` names it in errors."""
    meta = _frontmatter(text)
    lines = text.splitlines()
    header = next(
        (i for i, ln in enumerate(lines) if ln.lstrip().startswith("|")
         and _cells(ln)[0].lower() == "change"),
        None,
    )
    if header is None:
        raise SddError(f"{path}: no `| Change | ... |` table")
    titles = [c.lower() for c in _cells(lines[header])]
    column = titles.index("defects") if "defects" in titles else None
    tests_column = titles.index("other tests") if "other tests" in titles else None
    changes: list[str] = []
    defects: dict[str, list[str]] = {}
    other_tests: dict[str, list[str]] = {}
    for line in lines[header + 1 :]:
        if not line.lstrip().startswith("|"):
            break  # the table ends at its first non-row line
        cells = _cells(line)
        first = cells[0].strip("`")
        if set(first) <= set("-: "):
            continue  # the header's separator row
        if not NAME_RE.fullmatch(first):
            raise SddError(f"{path}: invalid change name {first!r} in the table")
        changes.append(first)
        cell = cells[column] if column is not None and column < len(cells) else ""
        ids = [m.group(0) for m in TOKEN_RE.finditer(cell)]
        # Whatever is left once the ids, backticks, commas and spaces are gone must be
        # nothing (or `none` alone): prose would otherwise read as "no defects".
        rest = TOKEN_RE.sub("", cell).replace("`", "").replace(",", "").strip()
        if rest and not (rest.lower() == "none" and not ids):
            raise SddError(
                f"{path}: the Defects cell of {first} must hold criterion ids or `none`: {cell!r}"
            )
        defects[first] = ids
        cell = cells[tests_column] if tests_column is not None and tests_column < len(cells) else ""
        paths = [p.strip().strip("`").strip() for p in cell.split(",")]
        paths = [p for p in paths if p and p.lower() != "none"]
        # A path holds no space: prose in the cell must not read as a licence.
        if any(" " in p for p in paths):
            raise SddError(
                f"{path}: the Other tests cell of {first} must hold paths or `none`: {cell!r}"
            )
        other_tests[first] = paths
    return Run(
        run, meta.get("status", ""), meta.get("base", ""), changes, defects, other_tests
    )


def run_licensed_tests(root: Path, change: str, base_sha: str) -> set[str]:
    """The old tests an approved run plan licenses `change` to list, read at `base_sha`.

    A run approves a change only within what its plan named, and the plan is the
    operator's: its `Other tests` column says which old tests naming no criterion a
    change may alter. The plan is read as it stood at the change's `base:` (every
    `docs/sdd/runs/<run>/plan.md` there that says `status: approved` and lists the
    change), not from the working tree, so an edit made while this change was built
    licenses nothing. A plan that cannot be read there licenses nothing.
    """
    listed = _git(root, "ls-tree", "-r", "--name-only", base_sha, "--", RUNS_DIR)
    if listed.returncode != 0:
        return set()
    licensed: set[str] = set()
    for rel in listed.stdout.decode("utf-8", errors="replace").splitlines():
        parts = Path(rel).parts
        if len(parts) != len(Path(RUNS_DIR).parts) + 2 or parts[-1] != "plan.md":
            continue
        text = _show(root, base_sha, rel)
        if text is None:
            continue
        try:
            run = _parse_run(parts[-2], text, f"{rel} at {base_sha[:7]}")
        except SddError:
            continue
        if run.status == "approved":
            licensed.update(run.other_tests.get(change, []))
    return licensed


@dataclass
class Plan:
    """A change's `plan.md`: the contract hash it was written against and its chunks."""

    contract_sha256: str
    base: str
    chunks: list[tuple[str, bool]]  # (chunk id, ticked)


_CHUNK_RE = re.compile(r"^- \[([ xX])\] \*\*(C\d+)\*\*")


def load_plan(root: Path, change: str) -> Plan | None:
    """Read `docs/sdd/changes/<change>/plan.md`, or None when the change has no plan."""
    path = _change_dir(root, change) / "plan.md"
    if not path.exists():
        return None
    return _parse_plan(_read_text(path))


def _parse_plan(text: str) -> Plan:
    """Parse the text of a `plan.md` (see `load_plan`)."""
    meta = _frontmatter(text)
    chunks = [
        (m.group(2), m.group(1) != " ")
        for m in map(_CHUNK_RE.match, text.splitlines())
        if m
    ]
    return Plan(meta.get("contract_sha256", ""), meta.get("base", ""), chunks)


# ---------------------------------------------------------------------------
# PHASE: where a change, and a run, is in its life
# ---------------------------------------------------------------------------


def _show(root: Path, sha: str, rel: str) -> str | None:
    """The text of `rel` at commit `sha`, or None when it is absent or not UTF-8."""
    shown = _git(root, "show", f"{sha}:{rel}")
    if shown.returncode != 0:
        return None
    try:
        return shown.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _passed_at_head(root: Path, change: str) -> bool:
    """True when the change passed and still holds at the head its report names.

    The known limit "a `pass` is not re-checked against later commits", made explicit:
    a later change stacked on this one (or merged past it) that edits the
    specification puts its criteria in this change's delta from its base at HEAD, so
    the recorded hash would read stale there. So a report saying `status: pass` whose
    `head:` is HEAD or an ancestor of HEAD is judged at that head: the note and plan as
    they were there, the delta `base..head`. The hash must match, the plan be current
    and fully ticked (or empty, for a contract with nothing to build), and the note in
    the working tree still read `status: approved` with that same `contract_sha256`
    (an amendment sets it back to draft first; approving again changes the hash; an
    amendment's area edits alone cannot be told from a later change's). Anything else
    (no such head, not an ancestor, a mismatch, an unreadable file) is False, and the
    caller reads the working tree as before. The gate never uses this: it always
    measures the working tree at the change's tip.
    """
    report = _change_dir(root, change) / "report.md"
    if not report.is_file():
        return False
    meta = _frontmatter(_read_text(report))
    head = meta.get("head", "")
    if meta.get("status") != "pass" or not head:
        return False
    resolved = _git(root, "rev-parse", "--verify", "--quiet", f"{head}^{{commit}}")
    if resolved.returncode != 0:
        return False
    head_sha = resolved.stdout.decode().strip()
    if _git(root, "merge-base", "--is-ancestor", head_sha, "HEAD").returncode != 0:
        return False
    note_text = _show(root, head_sha, f"{CHANGES_DIR}/{change}/change.md")
    plan_text = _show(root, head_sha, f"{CHANGES_DIR}/{change}/plan.md")
    if note_text is None or plan_text is None:
        return False
    try:
        note = _parse_change(change, note_text, f"{change}/change.md at {head}")
        base_sha = _require_base(root, note)
        delta = compute_delta(root, base_sha, head_sha)
        # The label is in the hash: one not `operator` or `run` cannot have been hashed.
        hashed = _hash_contract(delta, note, base_sha)
    except SddError:
        return False
    plan = _parse_plan(plan_text)
    if note.status != "approved" or note.contract_sha256 != hashed:
        return False
    if plan.contract_sha256 != note.contract_sha256:
        return False
    # The note as it stands must still carry that approval: an amendment begins by
    # setting it back to draft (sdd:spec), and approving again writes a new hash, so
    # either makes the pass at the head no longer the change's state.
    try:
        now = load_change(root, change)
    except SddError:
        return False
    if now.status != "approved" or now.contract_sha256 != note.contract_sha256:
        return False
    if not plan.chunks:
        return builds_nothing(delta, note)
    return all(ticked for _, ticked in plan.chunks)


def change_phase(root: Path, change: str) -> str:
    """The change's phase; the first matching rule wins (see the module docstring)."""
    # A pass judged at its report's head stands whatever later commits added.
    if _passed_at_head(root, change):
        return "pass"
    # A recorded block outranks every phase below: a run that blocked mid-build leaves
    # chunks unticked, and its remedy is often amending the contract (draft or stale
    # approval, then a stale plan); reporting those would hide that the run stopped.
    if report_status(root, change) == "blocked":
        return "blocked"
    note = load_change(root, change)
    if note.status != "approved":
        return "draft"
    if note.approved_by not in APPROVERS:
        # No contract can have been hashed with this label, so the recorded hash is
        # not current: approving again (which writes the label first) is the remedy.
        # A `base:` that resolves to nothing is still an error, as it is below.
        _require_base(root, note)
        return "approval-stale"
    if note.contract_sha256 != contract_hash(root, change):
        # A criterion, left-open line, the note or its label changed since.
        return "approval-stale"
    plan = load_plan(root, change)
    if plan is None:
        return "approved"
    if plan.contract_sha256 != note.contract_sha256:
        return "plan-stale"  # approved again, on a different contract, after the plan
    # A plan that parsed to zero chunks has nothing built: all([]) must not read as
    # done, unless the contract asked for nothing to be built (left-open lines only).
    if not plan.chunks:
        if not _builds_nothing_on_disk(root, change):
            return "building"
    elif not all(ticked for _, ticked in plan.chunks):
        return "building"
    report = _change_dir(root, change) / "report.md"
    if not report.is_file():
        return "built"
    # A report with no `status:` line reads as built (the run has not concluded).
    return _frontmatter(_read_text(report)).get("status") or "built"


def run_position(root: Path, run: str) -> str | None:
    """The first change of the run, in table order, whose phase is not `pass`.

    A change with no note yet has not started, so it is the position. None when every
    change has passed: the run is done. A plan not yet `status: approved` is not under
    way at all: `awaiting approval` (a space, so never a change name).
    """
    plan = load_run(root, run)
    if plan.status != "approved":
        return "awaiting approval"
    for change in plan.changes:
        if not (_change_dir(root, change) / "change.md").is_file():
            return change
        if change_phase(root, change) != "pass":
            return change
    return None


def amendment(root: Path, change: str) -> dict:
    """Whether the change's contract has grown only additively since its plan was written.

    Everything is read from commits, not the working tree: the plan and the current
    contract at `HEAD`. The planned delta is the delta from the note's `base:` to the
    commit that wrote the `contract_sha256` plan.md holds at HEAD: the oldest of the
    newest run of first-parent commits touching plan.md that hold that hash (the
    `plan` commit, the latest `amend plan`, or a re-plan that rewrote the file in
    place; a re-plan that removes the file starts afresh at the next `plan` commit).
    Ticking chunks leaves the hash alone, so a `close` commit is never that commit.
    The current delta runs from the base to HEAD. `additive` is true when every part of the planned delta stands unchanged at HEAD
    (each planned addition with the same text, the same modifications with the same
    texts, the same removals, every planned left-open addition and exactly the planned
    left-open removals, so no left-open line was removed since), the note's
    `## Defects` name the same criteria as at the plan commit, and its `## Other tests
    that change` still lists every path it listed then (both compared as sets:
    reordering is no change). A new defect needs planning that appended chunks for
    added criteria would not give. A path added to the list does not: it widens what
    a test writer may alter and changes no criterion, the unfinished chunk that needs
    it reads the list from the note, and the operator has approved the note again; a
    path taken off the list withdraws a licence finished chunks may have used. `added` lists the ids HEAD adds beyond the plan and
    `left_open_added` the `[area, line]` pairs it opens beyond the plan; both are
    reported whether or not the amendment is additive. SddError when the change has no
    `base:`, no committed plan, or a plan at HEAD with no `contract_sha256`.

    An amendment that is not additive need not cost the chunks already built. It is
    `scoped` when what changed can be pinned to criteria: `redo` then lists the plan's
    chunks to plan again, and every other chunk stands, ticks and ledger entries
    included. A criterion is touched when its part of the contract differs from the
    plan's (a planned addition reworded or withdrawn, a modification or removal that
    is new, changed or withdrawn, a defect added or dropped). `redo` is every chunk
    whose `AC:` names a touched criterion, and every chunk depending on one of those
    (it was built, or planned, against an interface that may change). `cover` lists
    the criteria of the contract as it stands that no remaining chunk names: the
    chunks an amending planner appends cover exactly those. Not scoped, so a full
    re-plan: a left-open line the plan relied on is gone or one it left standing was
    removed, or an old test's licence was withdrawn (neither can be pinned to a
    chunk); a criterion withdrawn from the contract that a ticked chunk built (its
    code and tests are on the branch and no chunk of the new contract would take
    them out); or no ticked chunk would be kept (a full re-plan then loses nothing).
    """
    note = load_change(root, change)
    base_sha = _require_base(root, note)
    rel = f"{CHANGES_DIR}/{change}/plan.md"

    def plan_hash_at(ref: str) -> str | None:
        """The plan's `contract_sha256` at commit `ref`; None where it has no plan.md."""
        shown = _git(root, "show", f"{ref}:{rel}")
        if shown.returncode != 0:
            return None
        text = shown.stdout.decode("utf-8", errors="replace")
        return _frontmatter(text).get("contract_sha256", "")

    in_force = plan_hash_at("HEAD")
    if in_force is None:
        raise SddError(f"change {change!r} has no committed plan.md")
    if not in_force:
        # Without the hash there is no telling which commit wrote the plan in force.
        raise SddError(f"change {change!r}: plan.md at HEAD has no `contract_sha256`")
    done = _git(root, "log", "--first-parent", "--format=%H", "HEAD", "--", rel)
    if done.returncode != 0:
        raise SddError(f"git log failed in {root}: {done.stderr.decode().strip()}")
    # Newest first: walk back while the plan still holds the hash in force; the last
    # such commit is the one that wrote it. A different hash, or no plan (a re-plan's
    # removal), ends the walk.
    planned_at = ""
    for sha in done.stdout.decode().split():
        if plan_hash_at(sha) != in_force:
            break
        planned_at = sha
    if not planned_at:
        raise SddError(f"change {change!r}: no first-parent commit wrote its plan.md")
    planned = compute_delta(root, base_sha, planned_at)
    current = compute_delta(root, base_sha, "HEAD")
    shown = _git(root, "show", f"{planned_at}:{CHANGES_DIR}/{change}/change.md")
    if shown.returncode != 0:
        raise SddError(f"change {change!r} has no note at the plan commit {planned_at[:7]}")
    planned_note = _parse_change(
        change,
        shown.stdout.decode("utf-8", errors="replace"),
        f"{CHANGES_DIR}/{change}/change.md at {planned_at[:7]}",
    )

    def texts(criteria: list[Criterion]) -> dict[str, str]:
        return {c.id: c.text for c in criteria}

    def changes(delta: Delta) -> dict[str, tuple[str, str]]:
        return {after.id: (before.text, after.text) for before, after in delta.modified}

    planned_added, current_added = texts(planned.added), texts(current.added)
    additive = (
        all(current_added.get(i) == t for i, t in planned_added.items())
        and changes(current) == changes(planned)
        and texts(current.removed) == texts(planned.removed)
        and set(planned.left_open_added) <= set(current.left_open_added)
        and set(current.left_open_removed) == set(planned.left_open_removed)
        and set(note.defects) == set(planned_note.defects)
        and set(planned_note.other_tests) <= set(note.other_tests)
    )
    # --- What a non-additive amendment touches, by criterion ---------------------
    def differing(before: dict, after: dict) -> set[str]:
        return {i for i in set(before) | set(after) if before.get(i) != after.get(i)}

    touched = {i for i, t in planned_added.items() if current_added.get(i) != t}
    touched |= differing(changes(planned), changes(current))
    touched |= differing(texts(planned.removed), texts(current.removed))
    touched |= set(note.defects) ^ set(planned_note.defects)
    in_contract = (
        list(current_added) + list(changes(current)) + list(texts(current.removed))
        + list(note.defects)
    )
    # Changes no chunk can be held to account for: they bear on a whole area's tests.
    area_wide = not (
        set(planned.left_open_added) <= set(current.left_open_added)
        and set(current.left_open_removed) == set(planned.left_open_removed)
        and set(planned_note.other_tests) <= set(note.other_tests)
    )
    shown = _git(root, "show", f"HEAD:{rel}")
    chunks = _plan_chunks(shown.stdout.decode("utf-8", errors="replace"))
    redo = {c["id"] for c in chunks if touched & set(c["acs"])}
    while True:  # and whatever depends on a chunk planned again
        more = {c["id"] for c in chunks if c["id"] not in redo and redo & set(c["dependsOn"])}
        if not more:
            break
        redo |= more
    withdrawn = touched - set(in_contract)
    built_withdrawn = any(c["done"] and withdrawn & set(c["acs"]) for c in chunks)
    kept_ticked = any(c["done"] and c["id"] not in redo for c in chunks)
    scoped = not additive and not area_wide and not built_withdrawn and kept_ticked
    named = {i for c in chunks if c["id"] not in redo for i in c["acs"]}
    cover = [i for i in dict.fromkeys(in_contract) if i not in named]
    return {
        "additive": additive,
        "scoped": scoped,
        "redo": [c["id"] for c in chunks if c["id"] in redo] if scoped else [],
        "cover": cover if scoped else [],
        "added": [c.id for c in current.added if c.id not in planned_added],
        "left_open_added": [
            [area, line]
            for area, line in current.left_open_added
            if (area, line) not in planned.left_open_added
        ],
    }


def classify_subject(change: str, subject: str) -> str | None:
    """`boundary`, `work` or None for a commit subject on the change's branch.

    A boundary is a commit after which no chunk of the build is half-landed: the plan
    (`chore(<c>): plan`), a chunk's close (`chore(<c>): close …`), a plan amendment
    (`chore(<c>): amend plan …`: build.js's `plan-amend`, when an additive amendment
    appends chunks, or `record-amend`, when it adds only left-open lines, and its
    `replan` of one chunk), the record of re-classified sabotage entries
    (`chore(<c>): reclassify …`, build.js's `record-ledger`, which ends a
    re-classification's kill merges and never touches plan.md), the end of a landed
    review finding (`chore(<c>): land …`, build.js's `land:<id>`, after the finding's
    suite merges) and the build skill's re-plan (`chore(<c>): re-plan`). So every way a
    normal run ends (the last close, a chunkless plan, an amend plan, a recorded
    re-classification, a landed finding) ends on a boundary. Work is what the build
    lands between boundaries, and every such landing is a `--no-ff` merge by the merge
    agent, `chore(<c>): merge …`: the agents' own `feat(`, `fix(` and `test(` commits
    are made in worktrees and arrive only through those merges. On the first-parent
    line, any other subject is the operator's own commit (or a merge of the default
    branch), never a dead run's work.
    These are the subjects build.js and the build skill instruct; a test keeps the
    two in step.
    """
    own = f"chore({change}): "
    if subject in (own + "plan", own + "re-plan") or subject.startswith(
        (own + "close ", own + "amend plan", own + "reclassify", own + "land ")
    ):
        return "boundary"
    if subject.startswith(own + "merge"):
        return "work"
    return None


def find_unfinished(
    root: Path, change: str, base: str
) -> tuple[str, list[str], list[str]] | None:
    """Work a dead run left on the change's branch: `(boundary, merges, others)` or None.

    A run that dies mid-chunk (the session ends, the script throws) leaves the chunk's
    merges on the branch with the chunk unticked; a resumed run would then reset the
    test writer to a tip that holds the implementation. One that dies with every chunk
    ticked, during a re-classification's kill rounds or a review finding's landing,
    leaves merges no later run would remove either. So whenever plan.md exists, the
    most recent boundary commit on the first-parent line of `base..HEAD` is found, and
    the first-parent commits after it are split, oldest first, each as
    `<sha> <subject>`: workflow merges (`classify_subject` work) and everything else
    (the operator's own commits, which a reset to the boundary would also discard).
    Every way a normal run ends is a boundary (`classify_subject`), so a finished build
    reports nothing. Only merges are a reason to refuse: no plan, no boundary or no
    merge after it gives None, however many operator commits follow it.
    """
    if load_plan(root, change) is None:
        return None
    base_sha = _require_commit(root, base)

    def log(*args: str) -> list[str]:
        done = _git(root, "log", "--format=%H %s", *args)
        if done.returncode != 0:
            raise SddError(f"git log failed in {root}: {done.stderr.decode().strip()}")
        return done.stdout.decode("utf-8", errors="replace").splitlines()

    # First parent only: boundaries are committed on the change's branch itself, and a
    # side branch's commits never carry one.
    boundary = next(
        (
            line
            for line in log("--first-parent", f"{base_sha}..HEAD")
            if classify_subject(change, line.partition(" ")[2]) == "boundary"
        ),
        None,
    )
    if boundary is None:
        return None
    # First parent again: a merged side branch's commits (an agent's, or the default
    # branch's) are not separate landings on the change's branch.
    later = log("--first-parent", "--reverse", f"{boundary.split()[0]}..HEAD")
    merges = [ln for ln in later if classify_subject(change, ln.partition(" ")[2]) == "work"]
    if not merges:
        return None
    return boundary, merges, [ln for ln in later if ln not in merges]


# ---------------------------------------------------------------------------
# GATE CHECKS
# ---------------------------------------------------------------------------


def _tracked_files(root: Path) -> list[str]:
    """Repo-relative paths of every file git tracks (`git ls-files -z`)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            check=True,
            capture_output=True,
        ).stdout
    except (subprocess.CalledProcessError, OSError) as exc:
        raise SddError(f"cannot list tracked files in {root}: {exc}") from None
    return [p for p in out.decode("utf-8", errors="replace").split("\0") if p]


def _tokens_by_test_file(root: Path, cfg: Config) -> dict[str, set[str]]:
    """Each tracked test file that holds any criterion token -> the ids it names.

    Only tracked files matching `test_globs` count (so a token in source, docs or an
    untracked scratch file never satisfies a criterion). A token is matched whole by
    `TOKEN_RE`: `AC-auth-1` is not found inside `AC-auth-10`, `AC-auth-v2-1` or
    `XAC-auth-1`. Each file is read once, as UTF-8 with undecodable bytes ignored;
    the result is in path order so findings are stable.
    """
    found: dict[str, set[str]] = {}
    for rel in sorted(_tracked_files(root)):
        path = root / rel
        if not is_test_path(cfg, rel) or not path.is_file():
            continue  # not a test, or tracked but deleted/replaced by a directory
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue  # an unreadable test file names nothing
        ids = {f"AC-{m.group(1)}-{m.group(2)}" for m in TOKEN_RE.finditer(text)}
        if ids:
            found[rel] = ids
    return found


def _id_key_str(ac: str) -> tuple[str, int]:
    """Order id strings by area, then number as a number (AC-p-2 before AC-p-10)."""
    area, _, number = ac[len("AC-"):].rpartition("-")
    return (area, int(number) if number.isdigit() else 0)


def _spec_ids(spec: dict[str, Area]) -> list[str]:
    """Every criterion id of the specification, by area name then number."""
    return [c.id for name in sorted(spec) for c in spec[name].criteria]


def check_coverage(root: Path, cfg: Config, spec: dict[str, Area]) -> list[str]:
    """Gate check 2, static part: coverage of the whole specification.

    One finding per criterion (in any area) that no tracked test file names, in area
    then number order, then one per file and id where a test file names an id the
    specification lacks (a removed criterion's token left behind, or a typo). An
    empty specification is not a finding (a new project has none; the gate refuses an
    empty delta separately), though any token in a test file is then dangling.
    """
    by_file = _tokens_by_test_file(root, cfg)
    known = _spec_ids(spec)
    named: set[str] = set().union(*by_file.values())
    findings = [f"{ac} is named by no tracked test file" for ac in known if ac not in named]
    known_set = set(known)
    for rel, ids in by_file.items():
        findings += [
            f"{rel} names {ac}, which the specification does not define (dangling)"
            for ac in sorted(ids - known_set)
        ]
    return findings


def touched_ids(delta: Delta, change: Change) -> set[str]:
    """The ids a change makes the collection probe check: added, modified, defects.

    A modified criterion counts by its id after the change; a defect is a criterion
    the change repairs, so its tests are the ones that must really run.
    """
    return (
        {c.id for c in delta.added}
        | {after.id for _before, after in delta.modified}
        | set(change.defects)
    )


# What the collection probe writes over a test file: unbalanced brackets and quotes,
# which no language's parser accepts, so a test command that really loads the file
# must fail on it.
_UNLOADABLE = b")]}>'\"`(((<<sdd collection probe: this file must fail to load\n"


class _Terminated(Exception):
    """Raised from a SIGTERM/SIGHUP handler so the probe's `finally` can restore."""


def _raise_terminated(signum: int, _frame: object) -> None:
    raise _Terminated(signum)


def _trap_termination() -> dict[int, object]:
    """Turn SIGTERM and SIGHUP into `_Terminated`; return the handlers replaced.

    By default those signals end the process at once, skipping `finally`, and a Bash
    timeout sends SIGTERM. Where `signal.signal` is unavailable (no such signal on the
    platform, or not the main thread) nothing is installed: the probe still runs, and
    the announced `git checkout` is the recovery.
    """
    previous: dict[int, object] = {}
    for name in ("SIGTERM", "SIGHUP"):
        signum = getattr(signal, name, None)
        if signum is None:
            continue
        try:
            previous[signum] = signal.signal(signum, _raise_terminated)
        except (ValueError, OSError):
            continue  # not the main thread, or not settable here
    return previous


def _restore_handlers(previous: dict[int, object]) -> None:
    """Put back the handlers `_trap_termination` replaced."""
    for signum, handler in previous.items():
        try:
            signal.signal(signum, handler)
        except (ValueError, OSError, TypeError):
            pass  # an un-reinstallable handler (set from C) stays ours: still restores


def probe_targets(root: Path, cfg: Config, ids: set[str]) -> dict[str, set[str]]:
    """The test files the collection probe overwrites for `ids`, in path order.

    Each tracked test file naming one of `ids` maps to the ids of `ids` it names; a
    file naming none of them is not probed. The gate records these paths in its report.
    """
    return {
        rel: named & ids
        for rel, named in _tokens_by_test_file(root, cfg).items()
        if named & ids
    }


def _probe_token() -> str:
    """A fresh token for one file of one batched probe: 128 random bits, so no
    project's own output holds it by chance. Not derived from the file's path (a runner
    that prints paths proves nothing). A module function so that tests can replace it.
    """
    return f"sddprobe{secrets.token_hex(16)}"


# The shape of a `_probe_token`: the batch scans a run's output for it as bytes.
_TOKEN_SHAPE = re.compile(rb"sddprobe[0-9a-f]{32}")


def _poison(token: str) -> bytes:
    """What the batched probe writes over a test file: `_UNLOADABLE`'s shape, with
    `token` on the offending line, so a runner that quotes the line it cannot parse
    prints the token."""
    return (
        b")]}>'\"`(((<<sdd collection probe "
        + token.encode("ascii")
        + b": this file must fail to load\n"
    )


@dataclass
class _Original:
    """A test file's bytes and permission bits, taken before the probe touches it."""

    data: bytes
    mode: int


def _snapshot(path: Path) -> _Original:
    return _Original(path.read_bytes(), stat.S_IMODE(path.stat().st_mode))


def _matches(path: Path, original: _Original) -> bool:
    """True when `path` holds exactly `original`'s bytes and mode."""
    try:
        return (
            path.read_bytes() == original.data
            and stat.S_IMODE(path.stat().st_mode) == original.mode
        )
    except OSError:
        return False


def _restore(root: Path, rel: str, original: _Original) -> None:
    """Put back a probed file's bytes and mode, and prove it (SddError if it did not
    hold): the gate must never leave a test file changed. A file that already holds
    them is left alone, so a read-only file whose overwrite failed (before any byte
    was written) does not turn that error into a failed restore."""
    path = root / rel
    if _matches(path, original):
        return
    try:
        path.write_bytes(original.data)
        if stat.S_IMODE(path.stat().st_mode) != original.mode:
            path.chmod(original.mode)  # the test command changed it
    except OSError:
        pass  # judged just below
    if not _matches(path, original):
        raise SddError(f"could not restore {rel} after the collection probe")


# The signals that may interrupt a restore: Ctrl-C, a Bash timeout, a closed terminal.
_INTERRUPTING = tuple(
    getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)
)


def _restore_all(root: Path, files: list[tuple[str, _Original]]) -> None:
    """Restore every file of `files`, whatever arrives meanwhile.

    A second signal (or a second Ctrl-C) during the restore must not leave the rest
    overwritten. Where `signal.pthread_sigmask` exists, SIGINT, SIGTERM and SIGHUP are
    blocked for the loop, so they are delivered only when it ends. Not every platform
    has the mask and not every interruption is a signal, so each file's restore also
    catches anything (`BaseException`), tries that file once more, and goes on to the
    next. Afterwards: if a file is still not restored, SddError names every such file
    and the `git checkout` that recovers them (and claims no restoration); otherwise
    the first interruption caught (a deferred signal included) is raised again, so the
    caller still stops, with every file verified restored.
    """
    blocked = None
    mask = getattr(signal, "pthread_sigmask", None)
    if mask is not None and _INTERRUPTING:
        try:
            blocked = mask(signal.SIG_BLOCK, _INTERRUPTING)
        except (OSError, ValueError):
            blocked = None  # not settable here: the per-file catch still holds
    interruption: BaseException | None = None
    left: list[str] = []
    for rel, original in files:
        for attempt in (1, 2):
            try:
                _restore(root, rel, original)
                break
            except SddError:
                if attempt == 2:
                    left.append(rel)
            except BaseException as exc:  # noqa: BLE001 - a signal must not stop the loop
                interruption = interruption or exc
                if attempt == 2:
                    left.append(rel)
    if blocked is not None:
        try:
            # A signal that arrived during the loop is delivered here, as it unblocks.
            mask(signal.SIG_SETMASK, blocked)
        except BaseException as exc:  # noqa: BLE001
            interruption = interruption or exc
    if left:
        paths = " ".join(left)
        raise SddError(
            f"could not restore {paths} after the collection probe; "
            f"recover with: git checkout -- {paths}"
        ) from None
    if interruption is not None:
        raise interruption


def _run_probe_command(root: Path, cfg: Config, what: str) -> subprocess.CompletedProcess[bytes]:
    """One run of the test command for the probe, output captured. `what` names the
    run in the error when the command cannot be started."""
    try:
        # subprocess.run kills the child when an exception (ours) interrupts it.
        return subprocess.run(cfg.test_command, shell=True, cwd=root, capture_output=True)
    except OSError as exc:
        raise SddError(f"cannot run the test command while probing {what}: {exc}") from None


def _probe_one_at_a_time(root: Path, cfg: Config, rels: list[str]) -> set[str]:
    """Overwrite each file of `rels` in turn with `_UNLOADABLE` for one run of the test
    command; return the files whose corruption left the command passing (not run)."""
    unrun: set[str] = set()
    for rel in rels:
        original = _snapshot(root / rel)
        try:
            (root / rel).write_bytes(_UNLOADABLE)
            done = _run_probe_command(root, cfg, rel)
        except OSError as exc:
            raise SddError(f"cannot overwrite {rel} for the collection probe: {exc}") from None
        finally:
            _restore_all(root, [(rel, original)])  # whatever happened above
        if done.returncode == 0:
            unrun.add(rel)
    return unrun


def _probe_in_batches(root: Path, cfg: Config, rels: list[str], say) -> list[str]:
    """The batched rounds: return the files of `rels` the command's output did not prove.

    Every file is overwritten at once with `_poison` of a token of its own. Each round
    runs the test command once; when it exits non-zero, a file whose token is in the
    captured output (stdout and stderr) is proven read, and is restored. The rest stay
    overwritten for the next round (many runners stop at the first error). The rounds
    end when every file is proven or a round proves none. A round that exits 0 proves
    none, even when tokens appear in its output: the command read those files yet
    passed, which only the one-at-a-time probe can judge (and with nothing failing, the
    files still overwritten may also be ones it never reads). Each round costs one run
    and, but for the last, proves at least one file, so with the one-at-a-time probe of
    what is left the whole costs at most one run more than probing every file alone.
    Every overwritten file is restored on the way out, whatever happens.
    """
    originals = {rel: _snapshot(root / rel) for rel in rels}
    tokens = {rel: _probe_token().encode("ascii") for rel in rels}
    if not all(_TOKEN_SHAPE.fullmatch(t) for t in tokens.values()):
        raise SddError("the collection probe drew a token of the wrong shape")
    if len(set(tokens.values())) != len(tokens):
        raise SddError("the collection probe drew the same token twice; run it again")
    overwritten: list[str] = []
    left = list(rels)
    try:
        for rel in rels:
            overwritten.append(rel)  # first, so a partial write is restored too
            try:
                (root / rel).write_bytes(_poison(tokens[rel].decode("ascii")))
            except OSError as exc:
                raise SddError(f"cannot overwrite {rel} for the collection probe: {exc}") from None
        round_no = 0
        while left:
            round_no += 1
            done = _run_probe_command(root, cfg, f"{len(left)} files together")
            proven = []
            if done.returncode != 0:
                # One scan of each stream for anything token-shaped, as bytes: no copy
                # or decode of the output, however long, and no pass per token.
                seen = set(_TOKEN_SHAPE.findall(done.stdout))
                seen.update(_TOKEN_SHAPE.findall(done.stderr))
                proven = [rel for rel in left if tokens[rel] in seen]
            say(
                f"collection probe round {round_no}: {len(left)} test files overwritten, "
                f"test command exit {done.returncode}, {len(proven)} proven read by "
                "their token in its output"
            )
            if not proven:
                break
            # Still listed as overwritten until restored, so the `finally` covers them.
            _restore_all(root, [(rel, originals[rel]) for rel in proven])
            for rel in proven:
                overwritten.remove(rel)
            left = [rel for rel in left if rel not in proven]
    finally:
        _restore_all(root, [(rel, originals[rel]) for rel in overwritten])
    return left


def probe_collection(
    root: Path, cfg: Config, ids: set[str], announce=None, batched: bool = False
) -> list[str]:
    """The collection probe of gate check 2: its findings.

    Check 2 counts a criterion as covered when a test file names it, but a file the
    test command never runs (a wrong name for the runner, a note under the test globs)
    covers nothing. The probe runs on the tracked test files naming one of `ids` (the
    criteria a change touched: for a backfill, its derived criteria; for verify-all,
    every criterion). One at a time (the default), each such file is, in turn,
    overwritten in place with `_UNLOADABLE` while the test command runs, and the
    command must then exit non-zero: one whole-suite run per file. `batched` (a
    backfill's gate, verify-all) first runs `_probe_in_batches`, which proves files
    read from the command's output, and then probes one at a time only the files it
    did not prove (how many runs that takes depends on the runner), so the findings
    are those of the one-at-a-time probe. A file whose corruption leaves the command
    passing is a finding, and the ids of `ids` named only in such files count as
    uncovered (added after the file findings, in area then number order). Every file's
    bytes and mode are restored in a `finally` by `_restore_all`, which a second
    signal cannot cut short, and the restore is verified (SddError naming each file
    left overwritten and the `git checkout` that recovers it, if it did not hold).
    The caller runs this only on a clean tree whose test command passes, so a
    non-zero exit can only come from the corrupted files.
    For the probe's duration SIGTERM and SIGHUP raise instead of killing the process,
    so the restore still runs (then SddError, "interrupted"); SIGINT's
    KeyboardInterrupt passes through the same `finally`; the previous handlers are put
    back afterwards. SIGKILL cannot be caught, so before the first overwrite `announce`
    (when given) receives one line naming the files, how they are overwritten, and the
    `git checkout` that recovers them; the batched probe also announces each round and
    the fallback.
    """
    by_file = probe_targets(root, cfg, ids)
    say = announce if announce is not None else (lambda _line: None)
    rels = list(by_file)
    if rels:
        paths = " ".join(rels)
        how = (
            f"overwriting {len(rels)} test files together, then one at a time any the "
            f"output does not prove read: {paths}"
            if batched
            else f"overwriting in turn {paths}"
        )
        say(
            f"collection probe: {how}; "
            f"if this gate is killed, recover them with: git checkout -- {paths}"
        )
    previous = _trap_termination()
    try:
        if batched and rels:
            rels = _probe_in_batches(root, cfg, rels, say)
            if rels:
                say(f"collection probe: probing one at a time: {' '.join(rels)}")
        unrun = _probe_one_at_a_time(root, cfg, rels)
    except _Terminated as exc:
        # Caught here, not per file, so a signal between two files is handled too.
        # Reaching here means every overwritten file was verified restored: had one
        # not been, `_restore_all` would have raised SddError naming it instead.
        raise SddError(f"interrupted by signal {exc.args[0]}; test files restored") from None
    finally:
        _restore_handlers(previous)
    findings = [
        f"{rel} names criteria but the test command does not run it"
        for rel in by_file
        if rel in unrun
    ]
    run_ids = set().union(*(named for rel, named in by_file.items() if rel not in unrun))
    unrun_ids = set().union(*(named for rel, named in by_file.items() if rel in unrun))
    findings += [
        f"{ac} is named only by test files the test command does not run"
        for ac in sorted(unrun_ids - run_ids, key=_id_key_str)
    ]
    return findings


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    """Run git in `root` without raising on a non-zero exit; only a missing git raises."""
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    except OSError as exc:
        raise SddError(f"cannot run git: {exc}") from None


def _require_commit(root: Path, ref: str) -> str:
    """The full sha `ref` names, or SddError when it is not a commit (or not a repo)."""
    done = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if done.returncode != 0:
        raise SddError(f"unknown ref {ref!r} in {root}")
    return done.stdout.decode().strip()


def _name_status(root: Path, *args: str) -> list[tuple[str, list[str]]]:
    """Parse `git diff --name-status -M -z <args>` into (status letter, [paths]).

    A rename lists `[old, new]`; every other change lists the single path.
    """
    done = _git(root, "diff", "--name-status", "-M", "-z", *args)
    if done.returncode != 0:
        raise SddError(f"git diff failed in {root}: {done.stderr.decode().strip()}")
    fields = done.stdout.decode("utf-8", errors="replace").split("\0")
    entries, i = [], 0
    while i < len(fields) and fields[i]:
        status = fields[i][0]
        width = 2 if status in "RC" else 1
        entries.append((status, fields[i + 1 : i + 1 + width]))
        i += 1 + width
    return entries


def _names_ac(root: Path, commit: str, rel: str) -> bool:
    """Whether `rel` at `commit` contains any acceptance-criterion token."""
    done = _git(root, "show", f"{commit}:{rel}")
    if done.returncode != 0:
        return False  # not a blob at that commit (e.g. a submodule): names nothing
    return bool(TOKEN_RE.search(done.stdout.decode("utf-8", errors="ignore")))


def is_sdd_state(rel: str) -> bool:
    """True for paths the build's agents may not change: `.sdd/` and `docs/sdd/`.

    The config, spec, plan, ledger and report are the operator's or the run's own
    record; an implementer that edited them could, say, close a survivor in the ledger.
    """
    return rel.startswith((".sdd/", "docs/sdd/"))


def _exists_at(root: Path, commit: str, rel: str) -> bool:
    """Whether `rel` is in the tree of `commit`."""
    return _git(root, "cat-file", "-e", f"{commit}:{rel}").returncode == 0


def _test_commit_paths(root: Path, base: str, head: str) -> set[str]:
    """Every path a non-merge `test(` commit in `base..head` added, changed or removed.

    The test writer's commits are told apart by that subject prefix (the history check
    trusts it the same way). Both sides of a rename count as touched.
    """
    revs = _git(root, "rev-list", "--no-merges", "--format=%s", f"{base}..{head}")
    if revs.returncode != 0:
        raise SddError(f"git rev-list failed in {root}: {revs.stderr.decode().strip()}")
    touched: set[str] = set()
    lines = revs.stdout.decode("utf-8", errors="replace").splitlines()
    # `--format` output alternates a `commit <sha>` line with the subject line.
    for header, subject in zip(lines[::2], lines[1::2]):
        if subject.startswith("test("):
            sha = header.split()[1]
            for _, paths in _name_status(root, f"{sha}^", sha):
                touched.update(paths)
    return touched


def implementer_owns(root: Path, base: str, head: str, rel: str) -> bool:
    """Whether the test path `rel` is the implementer's own, so it may change it.

    A test that did not exist at the change's `base` and that no `test(` commit in
    `base..head` has touched was added by the implementer itself: nobody else can
    change it (the test writer's tree may never contain it), so barring the
    implementer too would freeze it for good.
    """
    return not _exists_at(root, base, rel) and rel not in _test_commit_paths(root, base, head)


def licensed_ids(delta: Delta, change: Change) -> set[str]:
    """The ids whose existing tests a change's test writer may change.

    A criterion the delta modifies (by its id before the change, the text the old
    tests were written to) or removes, and a criterion a `## Defects` entry names (its
    tests may have been asserting the faulty behaviour). An added criterion licenses
    nothing: no test that existed at the base can be about it.
    """
    return (
        {before.id for before, _after in delta.modified}
        | {c.id for c in delta.removed}
        | set(change.defects)
    )


def _ids_at(root: Path, commit: str, rel: str) -> set[str]:
    """The criterion ids `rel` names at `commit` (empty when it is not a blob there)."""
    done = _git(root, "show", f"{commit}:{rel}")
    if done.returncode != 0:
        return set()
    text = done.stdout.decode("utf-8", errors="ignore")
    return {f"AC-{m.group(1)}-{m.group(2)}" for m in TOKEN_RE.finditer(text)}


# The whole of an annotation line (§7.5): optional whitespace, one line-comment marker
# (`#`, `//`, `--`, `;`, `%`), then one or more criterion tokens separated by spaces or
# commas, then optional whitespace. Nothing else may be on the line, so a block
# comment (`/*`, `--[[`) or a preprocessor line (`#if 0 // AC-x-1`) never qualifies:
# either could switch code off. Known remaining gap: such a line added inside a
# multi-line string literal changes that string.
_ANNOTATION_RE = re.compile(
    rf"[ \t]*(?:#|//|--|;|%)[ \t]*{TOKEN_RE.pattern}(?:[ \t,]+{TOKEN_RE.pattern})*[ \t]*"
)
# A unified-diff hunk header: old start[,count] and new start[,count].
_HUNK_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def _is_annotation(diff: str) -> bool:
    """Whether a zero-context diff of one path only adds comment lines naming a criterion.

    The parse is strict about structure, so nothing can hide in it:

    - rows are split on `\n` only, as git writes them. `str.splitlines` would also
      split on `\r`, `\x0b`, `\x0c`, `\x1c`, `\x85` and U+2028, making the rest of
      one added git line a row of its own. Here such a character stays inside its
      row, where `_ANNOTATION_RE` refuses it (a bare `\r` is a newline to Python, so
      the rest of the line would run). One `\r` at the very end of an added row is
      dropped first, so annotating a CRLF file still qualifies;
    - the diff must open with exactly the four header rows of an ordinary content
      change (`diff --git`, `index`, `---`, `+++`), so a mode change, a binary file,
      a creation or a deletion refuses;
    - every later row must be a hunk header or be counted by one, plus a
      `\\ No newline at end of file` marker straight after a counted row. A stray
      row, header-like or not, refuses: nothing is ever skipped.

    A hunk that deletes a line refuses, as does any added row that is not wholly an
    annotation line (`_ANNOTATION_RE`), and a diff that adds nothing.
    """
    rows = diff.split("\n")
    if rows and rows[-1] == "":
        rows.pop()  # the newline that ends the last row
    header = ("diff --git ", "index ", "--- ", "+++ ")
    if len(rows) < len(header) or not all(
        row.startswith(tag) for row, tag in zip(rows, header)
    ):
        return False
    added, i = 0, len(header)
    while i < len(rows):
        hunk = _HUNK_RE.match(rows[i])
        i += 1
        if not hunk:
            return False  # a row outside any hunk
        old_count = int(hunk.group(1) if hunk.group(1) is not None else 1)
        new_count = int(hunk.group(2) if hunk.group(2) is not None else 1)
        if old_count or not new_count:
            return False  # a deleted (or replaced) line, or a hunk that adds nothing
        for _ in range(new_count):
            if i >= len(rows):
                return False  # a truncated hunk: refuse rather than guess
            row = rows[i]
            i += 1
            if row.endswith("\r"):
                row = row[:-1]  # a CRLF file's line ending, at most one
            if not row.startswith("+") or not _ANNOTATION_RE.fullmatch(row[1:]):
                return False
            added += 1
            if i < len(rows) and rows[i] == "\\ No newline at end of file":
                i += 1
    return added > 0


def _annotation_diff(root: Path, *args: str) -> bool:
    """Run a git diff command (zero context, no renames) and judge it (`_is_annotation`).

    `--literal-pathspecs` keeps a path holding `*` or `[` from being read as a glob.
    A failing command is no annotation.
    """
    done = _git(root, "--literal-pathspecs", *args)
    if done.returncode != 0:
        return False
    # Latin-1 maps every byte to one code point: it cannot raise, it never merges or
    # invents a `\n`, and a non-ASCII byte can only become a character the ASCII-only
    # annotation pattern refuses. (UTF-8 with `replace` would rewrite the very bytes
    # being judged.)
    return _is_annotation(done.stdout.decode("latin-1"))


def annotation_only(root: Path, commit: str, rel: str) -> bool:
    """True when `commit`'s diff to `rel` only adds comment lines naming a criterion.

    The commit's diff deletes no line of `rel`, and every line it adds holds nothing
    but a line-comment marker (`#`, `//`, `--`, `;` or `%`) followed by criterion
    tokens separated by spaces or commas (`_ANNOTATION_RE`). A deletion, a rename (seen here as a deletion: renames are not
    followed), a mode change, a merge commit (whose plain diff is empty) or a commit
    that does not touch `rel` is not an annotation. External diff drivers and textconv
    are off, so the diff is git's own. This is the backfill licence (§8.3).
    """
    return _annotation_diff(
        root, "diff-tree", "--no-commit-id", "-p", "-U0", "--no-renames", "--no-ext-diff",
        "--no-textconv", "--root", commit, "--", rel,
    )


def _licensed_path(
    root: Path,
    base: str,
    rel: str,
    licensed: set[str],
    change: Change,
    cache: dict[str, set[str]],
) -> bool:
    """Whether test path `rel`, which existed at `base`, is one the change may alter.

    At the base it named an id in `licensed` (read at the base, so adding a token
    first licenses nothing), or it is listed under the note's `## Other tests that
    change`. The backfill annotation licence is the caller's, since it is per commit.
    `cache` holds each path's ids at `base`, so a file many commits touch is read once.
    """
    if rel in change.other_tests:
        return True
    if rel not in cache:
        cache[rel] = _ids_at(root, base, rel)
    return bool(cache[rel] & licensed)


def _tree_entries(root: Path, commit: str | None) -> dict[str, str]:
    """Every path in `commit`'s tree -> `<mode> <object id>` (empty for None)."""
    if commit is None:
        return {}
    done = _git(root, "ls-tree", "-r", "-z", "--full-tree", commit)
    if done.returncode != 0:
        raise SddError(f"git ls-tree failed in {root}: {done.stderr.decode().strip()}")
    entries: dict[str, str] = {}
    for record in done.stdout.decode("utf-8", errors="surrogateescape").split("\0"):
        if record:
            meta, _, path = record.partition("\t")
            mode, _kind, oid = meta.split()
            entries[path] = f"{mode} {oid}"
    return entries


def _unclean_merge_paths(
    root: Path, merge: str, first: str, second: str
) -> list[tuple[str, bool]]:
    """The paths a two-parent merge did not resolve cleanly: `(path, discards)`, sorted.

    For each path in the result or either parent, with a = the first parent's entry,
    c = the second's, base = their merge base's and r = the result's (mode and blob
    id; absent is a value too), the path is clean only when both sides agree and the
    result takes them (a == c == r), or one side left it as the merge base had it and
    the result takes the other side (a == base, r == c; or c == base, r == a). Any
    other path is listed. `discards` is true when the result is absent or equals one
    of a, c or base: it throws a change away rather than making a new resolution.
    `git diff-tree -c` lists only paths whose result differs from every parent, so it
    misses a result that silently takes the older side; this sees those too.
    """
    found = _git(root, "merge-base", first, second)
    base = found.stdout.decode().strip() if found.returncode == 0 else None
    trees = [_tree_entries(root, ref) for ref in (first, second, base, merge)]
    unclean: list[tuple[str, bool]] = []
    for path in sorted(set(trees[0]) | set(trees[1]) | set(trees[3])):
        a, c, b, r = (tree.get(path) for tree in trees)
        if (a == c and r == a) or (a == b and r == c) or (c == b and r == a):
            continue
        unclean.append((path, r is None or r in (a, c, b)))
    return unclean


def _require_base(root: Path, change: Change) -> str:
    """The full sha of the change's `base:`; SddError when it has none or it is unknown."""
    if not change.base:
        # A draft sdd:migrate laid out has none until sdd:spec picks it up and places
        # its criteria: say so, since its status still reads `draft`.
        raise SddError(
            f"change {change.name!r} has no `base:` in its note; sdd:spec writes it "
            "when it places the change's criteria"
        )
    return _require_commit(root, change.base)


def _gate_base(root: Path, change: Change, base: str | None) -> str:
    """The full sha the gate measures `change` from: always the note's base.

    Any other base changes what the gate judges. A later one leaves earlier commits
    unchecked. An earlier one makes a test file added between it and the note's base
    look like the implementer's own (check 3 protects only tests that existed at the
    base), lowers the `next` the id rules hold numbers to, and licenses criteria that
    other changes modified in between. So a `base` given explicitly is accepted only
    when it names the same commit (a branch, a tag or a short sha is fine); anything
    else is SddError saying what is required.
    """
    note_base = _require_base(root, change)
    if base is not None and _require_commit(root, base) != note_base:
        raise SddError(
            f"--base must name the note's base {note_base} (or be left out); "
            f"{base!r} names another commit"
        )
    return note_base


def _search_base(root: Path, change: Change, base: str | None) -> str:
    """The full sha `unfinished` searches back to: the note's base or an ancestor of it.

    `unfinished` only looks for the newest boundary commit after the base, so an
    earlier base lets the search go back further and can hide nothing; a later one
    could skip the boundary a dead run left work after. Anything else is SddError
    saying what is required.
    """
    note_base = _require_base(root, change)
    if base is None:
        return note_base
    sha = _require_commit(root, base)
    earlier = _git(root, "merge-base", "--is-ancestor", sha, note_base).returncode == 0
    if sha != note_base and not earlier:
        raise SddError(
            f"--base must name the note's base {note_base} or an ancestor of it "
            f"(or be left out); {base!r} names neither"
        )
    return sha


def check_branch(
    root: Path, cfg: Config, change: Change, role: str, start: str, head: str
) -> list[str]:
    """Gate check 3, branch form: what `role` changed that it may not, in `start..head`.

    The run checks each agent's branch with this before merging it, so a breach can
    still be repaired rather than fail at the gate; `check_history` is the authority.
    Who owns a test is decided against the change's `base:`.

    implementer: test paths that existed at `start` and were modified, deleted or
    renamed (a rename reports the old path; added tests are fine), except tests the
    implementer owns (`implementer_owns`). Also every test path added or modified whose
    content at `head` names any criterion token, reported as "<path> names an
    acceptance criterion (only the test writer's tests may)": a test written beside the
    code must not be what covers a criterion.
    test-writer: every changed path that is not a test path (both sides of a rename),
    and every test path that existed at the change's base and was modified, deleted or
    renamed, unless the change licenses it (`_licensed_path`, against `licensed_ids` of
    the delta from the base to `head`) or, for the change named `backfill` only, the
    branch's whole diff to it only adds annotation lines (the `annotation_only` shape).
    Both roles: every changed path under `.sdd/` or `docs/sdd/` (`is_sdd_state`), so
    neither may touch the specification, the change note or the run's records.
    `head` must descend from `start`; otherwise the single finding says so, because
    the diff would then include unrelated work. Unknown refs or roles, and a change
    with no `base:`, raise SddError.
    """
    if role not in ("implementer", "test-writer"):
        raise SddError(f"unknown role {role!r} (implementer | test-writer)")
    start_sha, head_sha = _require_commit(root, start), _require_commit(root, head)
    base_sha = _require_base(root, change)
    if _git(root, "merge-base", "--is-ancestor", start_sha, head_sha).returncode != 0:
        return [f"{head} does not descend from {start}"]
    # Only the test writer is held to the licence, so only it needs the delta.
    licensed = (
        licensed_ids(compute_delta(root, base_sha, head_sha), change)
        if role == "test-writer"
        else set()
    )
    who = "implementer" if role == "implementer" else "test writer"
    base_ids: dict[str, set[str]] = {}  # `_licensed_path`'s cache
    found: set[str] = set()
    for status, paths in _name_status(root, start_sha, head_sha):
        old, new = paths[0], paths[-1]  # equal unless renamed or copied
        found.update(
            f"{p} is SDD state (the {who} may not change it)" for p in paths if is_sdd_state(p)
        )
        if role == "implementer":
            # Anything but an add touches a path that existed at start (old path first).
            if status != "A" and is_test_path(cfg, old):
                if not implementer_owns(root, base_sha, head_sha, old):
                    found.add(old)
            # The path as it stands at head (a rename's new side); deletions have none.
            if status != "D" and is_test_path(cfg, new) and _names_ac(root, head_sha, new):
                found.add(f"{new} names an acceptance criterion (only the test writer's tests may)")
            continue
        found.update(p for p in paths if not is_test_path(cfg, p) and not is_sdd_state(p))
        if status == "A" or not is_test_path(cfg, old) or not _exists_at(root, base_sha, old):
            continue  # not a test that existed at the base: the test writer's own to change
        if _licensed_path(root, base_sha, old, licensed, change, base_ids):
            continue
        # Backfill annotates existing tests; here judged on the branch's whole diff.
        if change.name == "backfill" and status == "M" and _annotation_diff(
            root, "diff", "-U0", "--no-renames", "--no-ext-diff", "--no-textconv",
            start_sha, head_sha, "--", old,
        ):
            continue
        found.add(f"{old} (existed at the change's base and the change does not license it)")
    return sorted(found)


def changed_run_plans(root: Path, base_sha: str, head_sha: str) -> list[str]:
    """The run plans that existed at `base_sha` and read differently at `head_sha`.

    A run plan says what a run may approve by itself (the changes, their defects,
    the old tests they may alter). It is the operator's, approved once, and the stable
    point to amend it is between two changes: the one before has passed its gate and
    the next has no base yet, so the edit lies in no change's range. An edit inside a
    run-approved change's range is the run rewriting its own licence, or the operator
    moving the ground under a change being built; either way the gate refuses it. A
    plan created in the range existed at no base and licenses nothing there.
    """
    diff = _git(root, "diff", "--name-only", "--no-renames", base_sha, head_sha, "--", RUNS_DIR)
    if diff.returncode != 0:
        raise SddError(f"git diff failed in {root}: {diff.stderr.decode().strip()}")
    depth = len(Path(RUNS_DIR).parts) + 2
    return [
        rel
        for rel in diff.stdout.decode("utf-8", errors="replace").splitlines()
        if Path(rel).name == "plan.md" and len(Path(rel).parts) == depth
        and _exists_at(root, base_sha, rel)
    ]


def check_history(
    root: Path, cfg: Config, change: Change, base: str, head: str, delta: Delta | None = None
) -> list[str]:
    """Gate check 3, history form: its findings over the commits of `base..head`.

    `base` is the change's base (the gate passes the note's `base:`); the licence is
    `licensed_ids` of the delta from `base` to `head` (`delta`, when the caller has
    already computed it, else computed here). Per non-merge commit, per test
    path it modifies, deletes or renames (the old path, for a rename):

    - a commit whose subject does not start `test(<change>):` is a finding, unless the
      path did not exist at `base` and no `test(` commit in the range touches it (the
      implementer's own test, see `implementer_owns`);
    - a `test(<change>):` commit may change a path that did not exist at `base` (the
      test writer's own); one that did is a finding unless `_licensed_path` holds or,
      for the change named `backfill` only, the commit is `test(backfill):` and
      `annotation_only` holds for it and the path.

    Findings read `<sha7> <path> (<why>)`. Merge commits:

    - a parent that does not descend from `base` is a finding, `<sha7> merges
      <parent7>, which does not descend from the base`: its history is unseen;
    - more than two parents is a finding, `<sha7> merges <n> parents (octopus merge)`;
    - otherwise every test path the merge did not resolve cleanly
      (`_unclean_merge_paths`, a three-way comparison of blob ids) is judged as if the
      merge commit had modified it, by its subject, under the rules above, reported
      `(changed in merge)`. A path that did not exist at `base` and that the merge
      drops or reverts is always a finding, `(dropped or reverted in merge)`. A clean
      merge reports nothing: the branch's own commits are checked individually.

    Where `.sdd/config.toml` existed at `base`, every commit in the range that changes it
    is a finding (narrowed test globs would hide a test from `cfg`, read at HEAD);
    where it did not, its creation is not. The id rules (`check_ids`: the working
    tree, which the gate requires to be HEAD, against `base`) follow. `head` must
    descend from `base`; otherwise the single finding says so.

    For a note `approved_by: run`, a run plan that existed at `base` and differs at
    `head` is a finding (`changed_run_plans`): a run's plan is the operator's word on
    what the run may approve, so it changes only between changes, never under one.
    """
    base_sha, head_sha = _require_commit(root, base), _require_commit(root, head)
    if _git(root, "merge-base", "--is-ancestor", base_sha, head_sha).returncode != 0:
        return [f"{head} does not descend from {base}"]
    revs = _git(root, "rev-list", "--parents", "--reverse", f"{base_sha}..{head_sha}")
    if revs.returncode != 0:
        raise SddError(f"git rev-list failed in {root}: {revs.stderr.decode().strip()}")
    if delta is None:
        delta = compute_delta(root, base_sha, head_sha)
    licensed = licensed_ids(delta, change)
    own_prefix = f"test({change.name}):"
    # Where the config existed at the base, it may not change in the range: narrowing
    # `test_globs` would take an existing test out of this check's sight, since `cfg`
    # is read from HEAD. A project's first change may create it.
    guard_config = _exists_at(root, base_sha, CONFIG_PATH)
    config_finding = f"{CONFIG_PATH} (changed after the base, where it existed)"
    base_ids: dict[str, set[str]] = {}  # `_licensed_path`'s cache
    findings: list[str] = []
    # Paths any test( commit touched, for the implementer-owned rule below. Over the
    # whole range, not "so far": a test the test writer has extended is never again
    # the implementer's alone, whichever came first.
    test_touched = _test_commit_paths(root, base_sha, head_sha)
    for line in revs.stdout.decode().splitlines():
        sha, *parents = line.split()
        if len(parents) > 1:
            # A parent that does not descend from the base brings history no commit in
            # base..head shows: its tree may carry an old version of a test, which
            # `diff-tree -c` does not list because it equals that parent.
            for parent in parents:
                if _git(root, "merge-base", "--is-ancestor", base_sha, parent).returncode != 0:
                    findings.append(
                        f"{sha[:7]} merges {parent[:7]}, which does not descend from the base"
                    )
            if len(parents) > 2:
                # Not judged path by path: three-way reasoning needs two sides.
                findings.append(f"{sha[:7]} merges {len(parents)} parents (octopus merge)")
                continue
            subject = _git(root, "log", "-1", "--format=%s", sha).stdout.decode().strip()
            is_test_commit = subject.startswith(own_prefix)
            for path, discards in _unclean_merge_paths(root, sha, parents[0], parents[1]):
                if path == CONFIG_PATH:
                    if guard_config:
                        findings.append(f"{sha[:7]} {config_finding}")
                    continue
                if not is_test_path(cfg, path):
                    continue
                existed_at_base = _exists_at(root, base_sha, path)
                if not existed_at_base and discards:
                    # A merge may never discard the test writer's (or anyone's) new test.
                    findings.append(f"{sha[:7]} {path} (dropped or reverted in merge)")
                    continue
                # Otherwise judged as a commit that modified the path, by its subject.
                if not is_test_commit:
                    if existed_at_base or path in test_touched:
                        findings.append(f"{sha[:7]} {path} (changed in merge)")
                    continue
                if not existed_at_base:
                    continue  # this change's test writer resolving its own new test
                if _licensed_path(root, base_sha, path, licensed, change, base_ids):
                    continue
                findings.append(f"{sha[:7]} {path} (changed in merge)")
            continue
        subject = _git(root, "log", "-1", "--format=%s", sha).stdout.decode().strip()
        # Only this change's test writer is licensed; another change's `test(` commit
        # is held to the implementer's rule.
        is_test_commit = subject.startswith(own_prefix)
        # A non-merge commit in base..head always has a parent: `sha^`.
        for status, paths in _name_status(root, f"{sha}^", sha):
            old = paths[0]
            if guard_config and CONFIG_PATH in paths:
                findings.append(f"{sha[:7]} {config_finding}")
            if status == "A" or not is_test_path(cfg, old):
                continue
            existed_at_base = _exists_at(root, base_sha, old)
            if not is_test_commit:
                # The implementer's own test (added after the base, never touched by a
                # test( commit) is the one test a non-test commit may change.
                if existed_at_base or old in test_touched:
                    findings.append(f"{sha[:7]} {old} (not a {own_prefix} commit)")
                continue
            if not existed_at_base:
                continue  # the test writer's own earlier test, not an existing one
            if _licensed_path(root, base_sha, old, licensed, change, base_ids):
                continue
            # For the change named backfill, `is_test_commit` already means the subject
            # starts `test(backfill):`, which the annotation licence requires.
            if change.name == "backfill" and annotation_only(root, sha, old):
                continue
            findings.append(
                f"{sha[:7]} {old} (existed at the base and the change does not license it)"
            )
    if change.approved_by == "run":
        findings += [
            f"{rel} (a run's plan may not change while a change it approves is built)"
            for rel in changed_run_plans(root, base_sha, head_sha)
        ]
    return findings + check_ids(root, base_sha)


# Every outcome a sabotage-ledger entry may carry. `caught`, `test-added` and
# `equivalent` (with a reason) are settled; `survived` (no kill test caught the edit)
# and `unspecified` (the edit changed something observable that the specification
# neither requires nor releases, §7.6) are not, and fail check 4. `crashed` (the suite
# failed before any test ran) judged nothing: it neither fails the check nor counts
# as an entry for its chunk.
SABOTAGE_OUTCOMES = (
    "caught",
    "test-added",
    "equivalent",
    "survived",
    "unspecified",
    "crashed",
)


def builds_nothing(delta: Delta, change: Change) -> bool:
    """True when the contract asks for no chunk: no criterion added, modified or
    removed and no defect, so at most `## Left open on purpose` lines changed.

    Such a change gets a plan with no chunks and needs no sabotage ledger (design
    §7.6, "Nothing to build"); the gate accepts both for it, and for no other contract.
    """
    return not (delta.added or delta.modified or delta.removed or change.defects)


def built_paths(root: Path, cfg: Config, base: str, head: str) -> list[str]:
    """Findings for a change that builds nothing: each path `base..head` touches that
    matches a source or a test glob (`the contract has nothing to build, but <path>
    changed`), in diff order; a rename yields both its paths.

    The "nothing to build" exemption (no chunk, no ledger) is sound only while nothing
    was built: a source or test edit on such a branch would otherwise reach the gate
    with no chunk, no sabotage and no review behind it. The area files, the note, the
    plan and the ledger match neither glob in a sound configuration.
    """
    globs = [_glob_regex(g) for g in cfg.source_globs + cfg.test_globs]
    found: list[str] = []
    for _status, paths in _name_status(root, base, head):
        for rel in paths:
            if any(g.fullmatch(rel) for g in globs):
                found.append(f"the contract has nothing to build, but {rel} changed")
    return found


def backfill_source_paths(root: Path, cfg: Config, base: str, head: str) -> list[str]:
    """Findings for the change named `backfill`: each path `base..head` touches that
    matches a source glob and no test glob (`a backfill may not change source:
    <path>`), in diff order; a rename yields both its paths.

    The backfill tests the code as it stands (design §8.3): a source edit, by an
    implementer's commit or by hand, could make a disputed test pass without the
    operator's ruling. A path matching a test glob too is a test, judged by check 3.
    """
    sources = [_glob_regex(g) for g in cfg.source_globs]
    found: list[str] = []
    for _status, paths in _name_status(root, base, head):
        for rel in paths:
            if any(g.fullmatch(rel) for g in sources) and not is_test_path(cfg, rel):
                found.append(f"a backfill may not change source: {rel}")
    return found


def _builds_nothing_on_disk(root: Path, change: str) -> bool:
    """`builds_nothing` for `change` as it stands, measured from its note's base."""
    note = load_change(root, change)
    return builds_nothing(compute_delta(root, _require_base(root, note)), note)


def check_sabotage(root: Path, change: str, nothing_to_build: bool | None = None) -> list[str]:
    """Gate check 4: the sabotage ledger's open entries, in file order.

    An entry is open when its outcome is `survived` or `unspecified` (`<id>
    (survived)`, `<id> (unspecified)`), when it is `equivalent` with an empty or blank
    `reason` (`<id> (equivalent with no reason)`), or when the outcome is not one of
    `SABOTAGE_OUTCOMES` (`<id> (unknown outcome '<outcome>')`: an unrecognised outcome
    must not read as settled). A missing ledger yields the single string
    `sabotage.json missing` and an empty `entries` list the single string
    `sabotage.json has no entries`. Each chunk ticked in plan.md with no entry adds
    `chunk <C> has no sabotage ledger entry`, and one whose every entry is `crashed`
    adds `chunk <C> has only crashed sabotage entries` (a crashed edit ran no test, so
    it is no finding itself and shows nothing about the chunk's tests). A ledger that is not valid JSON, has no
    `entries` list or holds a non-object entry is a configuration error (SddError).

    One exception: a plan with no chunks for a contract that builds nothing
    (`builds_nothing`) planted nothing, so a missing or empty ledger is no finding.
    `nothing_to_build` is that judgement when the caller has the delta already; None
    computes it from disk, and only when the plan has no chunks.
    """
    path = _change_dir(root, change) / "sabotage.json"
    plan = load_plan(root, change)

    def exempt() -> bool:
        """The ledger may be missing or empty: a chunkless plan, nothing to build."""
        if plan is None or plan.chunks:
            return False
        if nothing_to_build is not None:
            return nothing_to_build
        return _builds_nothing_on_disk(root, change)

    if not path.is_file():
        return [] if exempt() else ["sabotage.json missing"]
    try:
        data = json.loads(_read_text(path))
    except json.JSONDecodeError as exc:
        raise SddError(f"invalid JSON in {path}: {exc}") from None
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise SddError(f"{path}: expected an object with an `entries` list of objects")
    if not entries:
        # Nothing recorded is not "nothing survived", unless nothing was there to plant.
        return [] if exempt() else ["sabotage.json has no entries"]
    found: list[str] = []
    for entry in entries:
        entry_id = str(entry.get("id", "?"))
        outcome = entry.get("outcome")
        if outcome in ("survived", "unspecified"):
            found.append(f"{entry_id} ({outcome})")
        elif outcome == "equivalent" and not str(entry.get("reason") or "").strip():
            found.append(f"{entry_id} (equivalent with no reason)")  # it must say why
        elif outcome not in SABOTAGE_OUTCOMES:
            found.append(f"{entry_id} (unknown outcome {outcome!r})")
    # A chunk is ticked only after its sabotage check, so a ticked chunk with no entry
    # was closed without one (or its entries were removed): nothing shows its tests bite.
    recorded = {str(e.get("chunk", "")) for e in entries}
    judged = {str(e.get("chunk", "")) for e in entries if e.get("outcome") != "crashed"}
    for chunk, ticked in plan.chunks if plan else []:
        if ticked and chunk not in recorded:
            found.append(f"chunk {chunk} has no sabotage ledger entry")
        elif ticked and chunk not in judged:
            found.append(f"chunk {chunk} has only crashed sabotage entries")
    return found


def _ledger_entries(root: Path, change: str) -> list[dict]:
    """sabotage.json's entries for `change`, `[]` when the file is absent.

    A file that is not valid JSON, has no `entries` list or holds a non-object entry
    is a configuration error (SddError), as in `check_sabotage`.
    """
    path = _change_dir(root, change) / "sabotage.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(_read_text(path))
    except json.JSONDecodeError as exc:
        raise SddError(f"invalid JSON in {path}: {exc}") from None
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise SddError(f"{path}: expected an object with an `entries` list of objects")
    return entries


def crashed_edits(root: Path, change: str) -> list[str]:
    """The ledger's `crashed` entries as `<id> (chunk <C>)`, in file order.

    For the gate to list: these edits judged nothing. They need no rerun for the
    gate, which asks only that each ticked chunk has an entry that did run a test
    (`check_sabotage`); the list tells the operator which behaviours went unjudged.
    """
    return [
        f"{e.get('id', '?')} (chunk {e.get('chunk', '?')})"
        for e in _ledger_entries(root, change)
        if e.get("outcome") == "crashed"
    ]


def open_questions(root: Path, change: str) -> list[tuple[str, str]]:
    """The ledger's `unspecified` entries as `(id, question)`, in file order.

    A chunk's entries are committed when it closes, so `status` can show the
    operator each question while the later chunks are still being built.
    """
    return [
        (str(e.get("id", "?")), " ".join(str(e.get("question") or "").split()))
        for e in _ledger_entries(root, change)
        if e.get("outcome") == "unspecified"
    ]


def review_stands(root: Path, change: str) -> str:
    """The head of the change's report when its cold review still stands, else ''.

    It stands when the report says `pass` or `fail` (a blocked build never reached,
    or never finished, its review), its `head:` is HEAD or an ancestor of HEAD, and
    nothing outside `docs/sdd/` differs between that head and HEAD: the code and
    tests the reviewer read are the code and tests of the change now. The build
    workflow then leaves the review out of a run that merges nothing itself (one that
    only records what an added left-open line releases, say).
    """
    report = _change_dir(root, change) / "report.md"
    if not report.is_file():
        return ""
    meta = _frontmatter(_read_text(report))
    head = meta.get("head", "")
    if meta.get("status") not in ("pass", "fail") or not head:
        return ""
    resolved = _git(root, "rev-parse", "--verify", "--quiet", f"{head}^{{commit}}")
    if resolved.returncode != 0:
        return ""
    head_sha = resolved.stdout.decode().strip()
    if _git(root, "merge-base", "--is-ancestor", head_sha, "HEAD").returncode != 0:
        return ""
    for _status, paths in _name_status(root, head_sha, "HEAD"):
        if any(not rel.startswith("docs/sdd/") for rel in paths):
            return ""
    return head_sha


# ---------------------------------------------------------------------------
# GATE
# ---------------------------------------------------------------------------


# What the gate says of the ledger's `crashed` entries, in its section and output.
CRASHED_NOTE = (
    "these judged nothing (the suite failed before any test ran); the gate needs no "
    "rerun for them, since each ticked chunk must have an entry that ran a test"
)


@dataclass
class GateResult:
    """The outcome of `run_gate`: `checks` maps each check name to its findings."""

    status: str  # "pass" only when every list in `checks` is empty, else "fail"
    checks: dict[str, list[str]]  # tests, coverage, integrity, sabotage
    # Test files that existed at the base and differ at HEAD (modified, deleted, or
    # renamed away), for the operator to read; check 3 has already judged each one.
    changed_tests: list[str]
    base: str = ""  # full sha of the base the history was checked from
    head: str = ""  # full sha of HEAD the result was computed at
    # Test files the collection probe overwrote in turn; None when it did not run.
    probed: list[str] | None = None
    # The ledger's `crashed` entries (`crashed_edits`): listed, never a finding.
    crashed: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        """True only when every check found nothing."""
        return self.status == "pass"

    @property
    def findings(self) -> list[str]:
        """Every check's findings in one list, in check order."""
        return [f for found in self.checks.values() for f in found]


# The layout marker, relative to the root, and the value this version of the tool reads.
MARKER_PATH = "docs/.sdd-version"
MARKER = "6"


def _require_toplevel(root: Path) -> None:
    """SddError unless `root` is the top of its git repository.

    git reports paths from the toplevel, and check 3 compares them with globs written
    relative to the project; in a subdirectory project they never match, so the check
    would silently find nothing. A directory that is not a repository passes here and
    fails later, on the first git command that needs one.
    """
    done = _git(root, "rev-parse", "--show-prefix")
    if done.returncode == 0 and done.stdout.decode().strip():
        raise SddError("the project must be the root of its git repository")


# The change sdd:migrate records the derived specification as (design §8.2). Check 3
# grants its annotation licence to this name only.
BACKFILL = "backfill"


def _has_migration_state(root: Path) -> bool:
    """True when the index holds something only the 2.0 layout writes.

    That is the backfill's note `docs/sdd/changes/backfill/change.md`, the
    specification's index `docs/sdd/spec/README.md` (sdd:migrate's layout step always
    commits it, even with no area, before any call to this tool), or an area file `docs/sdd/spec/<area>.md` whose frontmatter
    has `area:`. A mere file under `docs/sdd/spec/` is not enough: a 1.x feature named
    `spec` keeps its `spec.md`, `plan.md` and `report.md` there, all with `feature:`
    frontmatter, and must still read as plain marker 5. Only tracked files count (read
    from the index, not the working tree), so a stray untracked or edited note does not
    open an older project to the tool.
    """
    listed = _git(
        root, "ls-files", "-z", "--", f"{CHANGES_DIR}/{BACKFILL}/change.md",
        f"{SPEC_DIR}/README.md", f"{SPEC_DIR}/*.md",
    )
    if listed.returncode != 0:
        return False
    for rel in listed.stdout.decode("utf-8", errors="replace").split("\0"):
        if rel in (f"{CHANGES_DIR}/{BACKFILL}/change.md", f"{SPEC_DIR}/README.md"):
            return True
        # An area file sits directly under the specification's directory.
        directory, _, name = rel.rpartition("/")
        if directory != SPEC_DIR or not NAME_RE.fullmatch(name.removesuffix(".md")):
            continue
        staged = _show(root, "", rel)  # `git show :<path>`: the staged (tracked) blob
        if staged is not None and "area" in _frontmatter(staged):
            return True
    return False


def migrating(root: Path) -> bool:
    """True while sdd:migrate and sdd:backfill are taking the project to marker 6.

    The marker is written only after `gate backfill` passes (or, with nothing to
    backfill, after `coverage` and the test command are clean), so until then the
    project has an older marker (a number below 6) or none, and committed migration
    state (`_has_migration_state`). A newer marker is never migrating.
    """
    if not _has_migration_state(root):
        return False
    path = root / MARKER_PATH
    if not path.is_file():
        return True
    value = _read_text(path).strip()
    return re.fullmatch(r"[0-9]+", value) is not None and int(value) < int(MARKER)


def migration_progress(root: Path) -> tuple[int, int]:
    """`(done, left)`: the areas the backfill has closed and has still to close.

    The backfill's plan has one chunk per area, so these are its ticked and unticked
    chunks. Before the plan is written every area the backfill's delta adds a criterion
    to is left; with no backfill note yet (layout done, derive not approved) both are 0.
    SddError when the note or the delta cannot be read.
    """
    plan = load_plan(root, BACKFILL)
    if plan is not None:
        done = sum(1 for _, ticked in plan.chunks if ticked)
        return done, len(plan.chunks) - done
    if not (root / CHANGES_DIR / BACKFILL / "change.md").is_file():
        return 0, 0
    note = load_change(root, BACKFILL)
    delta = compute_delta(root, _require_base(root, note))
    return 0, len({c.area for c in delta.added})


def _require_marker(root: Path, change: str | None = None) -> None:
    """SddError unless `docs/.sdd-version` holds `6`, the layout this tool reads.

    Another value is an older layout (`marker <n>: run sdd:migrate`). A missing marker
    is a project sdd has never set up (`no marker: run sdd:spec to set the project
    up`), unless it has `docs/sdd/`, which only a 0.x project without a marker has
    (`no marker: run sdd:migrate`).

    One exception: a project `migrating` is read already, but only as far as the
    migration needs: a subcommand naming a change (`change`) may name only `backfill`,
    since every other change waits for the specification the backfill completes.
    """
    if migrating(root):
        if change is not None and change != BACKFILL:
            raise SddError(
                "migrating to marker 6: only the change backfill can be checked "
                "until sdd:backfill writes the marker"
            )
        return
    path = root / MARKER_PATH
    if path.is_file():
        value = _read_text(path).strip()
        if value != MARKER:
            raise SddError(f"marker {value or '(empty)'}: run sdd:migrate")
    elif (root / "docs/sdd").is_dir():
        raise SddError("no marker: run sdd:migrate")
    else:
        raise SddError("no marker: run sdd:spec to set the project up")


def _require_project(root: Path, change: str | None = None) -> None:
    """The refusals every subcommand makes first: not the repository root, wrong marker
    (`change` is the change the subcommand names, for `_require_marker`)."""
    _require_toplevel(root)
    _require_marker(root, change)


def _dirty_paths(root: Path, change: str | None = None) -> list[str]:
    """Paths with uncommitted changes (untracked included), minus the change's report
    and anything under `.claude/worktrees/`.

    The report is exempt because the gate writes it and the build skill writes it
    just before running the gate (`change=None` exempts no report). Parsed from
    `git status --porcelain -z`, whose paths are relative to the repository toplevel,
    which `root` is (`_require_toplevel`). A rename or copy record (`XY new\\0old\\0`)
    yields both paths, each tested against the exemption on its own.
    """
    done = _git(root, "status", "--porcelain", "-z", "--untracked-files=all")
    if done.returncode != 0:
        raise SddError(f"git status failed in {root}: {done.stderr.decode().strip()}")
    fields = done.stdout.decode("utf-8", errors="replace").split("\0")
    exempt = f"{CHANGES_DIR}/{change}/report.md" if change else None
    found, i = [], 0
    while i < len(fields) and fields[i]:
        status = fields[i][:2]
        entry = [fields[i][3:]]
        i += 1
        if "R" in status or "C" in status:  # the record carries the old path next
            entry.append(fields[i])
            i += 1
        # Workflow agents' worktrees live under .claude/worktrees/ inside the repository
        # and may outlast the run; they are other checkouts, not changes to this one.
        found.extend(p for p in entry if p != exempt and not p.startswith(".claude/worktrees/"))
    return found


def _empty(delta: Delta) -> bool:
    """True when the delta adds, modifies and removes no criterion and no left-open line."""
    return not (
        delta.added or delta.modified or delta.removed
        or delta.left_open_added or delta.left_open_removed
    )


def _approved_state(root: Path, change: Change, delta: Delta) -> list[str]:
    """Integrity findings unless the gate is reading the approved, fully built state.

    `delta` is the change's delta from its `base:` (computed once by the gate). In
    order: the note is not approved; its recorded `contract_sha256` is not the
    contract's hash now (checked only for an approved note: a draft has no hash to
    compare; an approved note whose `approved_by` is not `operator` or `run`, which
    has no hash, or with no hash at all says so); `approved_by: run` on a
    note listing an old test its run plan did not name for it (`run_licensed_tests`:
    a run grants no licence of its own); the
    contract is empty (no delta and no defect: nothing to build); no plan.md (the
    remaining checks need one); the plan was written against another contract; the
    plan has no chunks while the contract changes a criterion or names a defect
    (`builds_nothing`); each unticked chunk. Otherwise the other checks would be judging a contract nobody
    approved, or a build that never finished.
    """
    found = []
    base_sha = _require_base(root, change)
    # A note whose label is not `operator` or `run` has no contract hash (the label is
    # in it); None then, and the findings below say why instead.
    labelled = change.approved_by in APPROVERS
    current = _hash_contract(delta, change, base_sha) if labelled else None
    if change.status != "approved":
        found.append(f"change.md is not approved (status: {change.status or 'none'})")
    elif not labelled:
        found.append(
            "change.md is approved but its approved_by is not operator or run; "
            "approve it again with sdd:spec"
        )
    elif not change.contract_sha256:
        found.append(
            "change.md is approved but has no recorded contract hash; "
            "approve it again with sdd:spec"
        )
    elif change.contract_sha256 != current:
        found.append("the contract was edited after approval; approve it again with sdd:spec")
    if change.approved_by == "run" and change.other_tests:
        # The list licenses changing old tests that name no criterion; only the
        # operator may grant that (design §7.7 step 4). A run's approval stands
        # for the paths the operator's run plan named for this change, and no other.
        try:
            licensed = run_licensed_tests(root, change.name, _require_base(root, change))
        except SddError:
            licensed = set()
        beyond = [p for p in change.other_tests if p not in licensed]
        if beyond:
            found.append(
                "a run may not approve a change that lists other tests to change beyond "
                f"those its run plan named for it: {', '.join(beyond)}"
            )
    if _empty(delta) and not change.defects:
        found.append(
            "the contract is empty: the change adds, modifies and removes no criterion "
            "or left-open line and names no defect"
        )
    plan = load_plan(root, change.name)
    if plan is None:
        return found + ["plan.md missing"]
    if current is not None and plan.contract_sha256 != current:
        found.append("plan.md contract_sha256 does not match the contract's current hash")
    # Zero chunks is nothing built, not "all ticked", unless the contract asked for
    # nothing to be built (only left-open lines changed).
    if not plan.chunks and not builds_nothing(delta, change):
        found.append("the plan has no chunks but the contract changes criteria")
    found += [f"chunk {c} is not ticked in plan.md" for c, ticked in plan.chunks if not ticked]
    return found


def _changed_tests(root: Path, cfg: Config, base: str, head: str) -> list[str]:
    """Test files that existed at `base` and differ at `head`, sorted.

    From one `git diff --name-status base head`: every entry but an addition touches a
    path that existed at the base (a rename's old path, listed first).
    """
    return sorted(
        {
            paths[0]
            for status, paths in _name_status(root, base, head)
            if status != "A" and is_test_path(cfg, paths[0])
        }
    )


def run_gate(
    root: Path, change: str, base: str | None = None, announce=None
) -> GateResult:
    """Run all four gate checks on `change` (none short-circuits another) and combine them.

    The base is the note's `base:`; a `base` given must name that same commit
    (`_gate_base`). The tests check runs `test_command` through the shell at `root`,
    output captured; a non-zero exit reports `exit <code>` (127
    when the shell cannot find the command). The coverage check is `check_coverage`
    over the whole specification. The integrity check is `check_history` over
    `base..HEAD`, plus the approved-state findings (`_approved_state`), plus, for a
    contract that builds nothing, every source or test path it changed (`built_paths`), plus,
    for the change named `backfill`, every source path it changed (`backfill_source_paths`), plus one
    finding per uncommitted path: the other checks read the working tree, so the tree
    must be exactly what HEAD holds for the history check to speak for it. The sabotage
    check is `check_sabotage`.

    The delta from the base is computed once: it is hashed for the approved state,
    licenses the history check, and names the
    criteria the collection probe checks (`touched_ids`). The probe (`probe_collection`)
    adds to the coverage check and runs only when the tests, coverage and integrity
    checks found nothing: it costs a whole-suite run per file (batched for the change
    `backfill`, whose delta is every derived criterion), it needs a passing test
    command so that a failure can only come from the overwritten file, and a clean tree
    so that the announced `git checkout` recovery loses nothing.
    """
    _require_project(root, change)
    cfg = load_config(root)
    note = load_change(root, change)
    base_sha = _gate_base(root, note, base)
    head_sha = _require_commit(root, "HEAD")
    delta = compute_delta(root, base_sha)
    try:
        done = subprocess.run(cfg.test_command, shell=True, cwd=root, capture_output=True)
    except OSError as exc:
        raise SddError(f"cannot run the test command: {exc}") from None
    integrity = check_history(root, cfg, note, base_sha, head_sha, delta)
    integrity += _approved_state(root, note, delta)
    if builds_nothing(delta, note):
        # Exempt from chunks and sabotage, so it may carry no source or test change.
        integrity += built_paths(root, cfg, base_sha, head_sha)
    if note.name == BACKFILL:
        # The backfill tests existing code; it may not change it.
        integrity += backfill_source_paths(root, cfg, base_sha, head_sha)
    integrity += [
        f"working tree has uncommitted changes: {p}" for p in _dirty_paths(root, change)
    ]
    checks = {
        "tests": [f"exit {done.returncode}"] if done.returncode != 0 else [],
        "coverage": check_coverage(root, cfg, load_system_spec(root)),
        "integrity": integrity,
        "sabotage": check_sabotage(root, change, builds_nothing(delta, note)),
    }
    probed = None
    if not (checks["tests"] or checks["coverage"] or checks["integrity"]):
        ids = touched_ids(delta, note)
        probed = list(probe_targets(root, cfg, ids))
        # A backfill's delta adds every derived criterion, so it probes every test
        # file naming one: batched, as verify-all is. Any other change probes a few,
        # one at a time.
        checks["coverage"] += probe_collection(
            root, cfg, ids, announce, batched=note.name == BACKFILL
        )
    status = "pass" if not any(checks.values()) else "fail"
    # Record the resolved shas, not the ref names as passed: a branch name moves.
    changed = _changed_tests(root, cfg, base_sha, head_sha)
    crashed = crashed_edits(root, change)
    return GateResult(status, checks, changed, base_sha, head_sha, probed, crashed)


def verify_all(root: Path, cfg: Config, announce=None) -> list[str]:
    """Coverage of the whole specification, with the collection probe over every naming file.

    The gate probes only files naming a criterion its change touched; this probes every
    tracked test file naming any criterion of the specification, for a scheduled or CI
    run, with the batched probe (`_probe_in_batches`, then one at a time for what it
    leaves). Findings: `check_coverage`'s, then the probe's. The probe needs a passing test
    command and a clean tree (see `run_gate`), so a failing command (`test command
    exits <code>; the collection probe needs a passing suite`) or an uncommitted path
    (`working tree has uncommitted changes: <path>`) is a finding instead, and the
    probe does not run.
    """
    spec = load_system_spec(root)
    findings = check_coverage(root, cfg, spec)
    try:
        done = subprocess.run(cfg.test_command, shell=True, cwd=root, capture_output=True)
    except OSError as exc:
        raise SddError(f"cannot run the test command: {exc}") from None
    blockers = [f"working tree has uncommitted changes: {p}" for p in _dirty_paths(root)]
    if done.returncode != 0:
        blockers.insert(
            0, f"test command exits {done.returncode}; the collection probe needs a passing suite"
        )
    if blockers:
        return findings + blockers
    return findings + probe_collection(
        root, cfg, set(_spec_ids(spec)), announce, batched=True
    )


def _gate_section(result: GateResult) -> str:
    """The `## Gate` section text: each check as `pass` or its findings, then the
    existing test files the change altered, then the files the probe overwrote."""
    lines = ["## Gate", ""]
    for name, findings in result.checks.items():
        if findings:
            lines.append(f"- {name}:")
            lines.extend(f"  - {f}" for f in findings)
        else:
            lines.append(f"- {name}: pass")
    if result.changed_tests:
        lines.append("- changed existing tests:")
        lines.extend(f"  - {c}" for c in result.changed_tests)
    else:
        lines.append("- changed existing tests: none")
    if result.probed is None:
        lines.append(
            "- probed test files: not run (it needs passing tests, coverage and integrity)"
        )
    elif result.probed:
        lines.append("- probed test files:")
        lines.extend(f"  - {p}" for p in result.probed)
    else:
        lines.append("- probed test files: none")
    if result.crashed:
        # Only when there are some, so a ledger without any reads as before.
        lines.append(f"- crashed sabotage edits: {CRASHED_NOTE}")
        lines.extend(f"  - {c}" for c in result.crashed)
    return "\n".join(lines) + "\n"


def write_gate(root: Path, change: str, result: GateResult) -> None:
    """Record `result` in the change's `report.md`: `status:`, `base:`, `head:`, `## Gate`.

    Creates a minimal report when none exists. A report already `blocked` stays
    `blocked` (a gate pass must not erase a recorded block) but still gets the section.
    The section is replaced in place when present, else appended, so the call is
    idempotent. `base:`/`head:` are written when the result carries them, tying a
    `pass` to the commit it was computed at.
    """
    fields = {"base": result.base, "head": result.head}
    _update_report(root, change, result.status, _gate_section(result), fields)


def write_gate_error(root: Path, change: str, message: str) -> None:
    """After a gate that could not run: an existing report becomes `fail` with the error.

    Writes nothing when the change has no report, so a typo cannot create files.
    """
    if (_change_dir(root, change) / "report.md").is_file():
        _update_report(root, change, "fail", f"## Gate\n\nerror: {message}\n", {})


def report_status(root: Path, change: str) -> str:
    """The `status:` currently written in the change's report ('' when none)."""
    path = _change_dir(root, change) / "report.md"
    return _frontmatter(_read_text(path)).get("status", "") if path.is_file() else ""


def _update_report(
    root: Path, change: str, status: str, section: str, fields: dict[str, str]
) -> None:
    """Set frontmatter `status` (and non-empty `fields`) and replace the `## Gate` section."""
    path = _change_dir(root, change) / "report.md"
    text = _read_text(path) if path.is_file() else f"---\nchange: {change}\n---\n"
    if _frontmatter(text).get("status") == "blocked":
        status = "blocked"
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        lines = ["---", f"change: {change}", "---", ""] + lines  # no frontmatter yet
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:  # unterminated frontmatter: close it right after the opening line
        lines.insert(1, "---")
        end = 1
    for key, value in {"status": status, **{k: v for k, v in fields.items() if v}}.items():
        for i in range(1, end):
            if lines[i].partition(":")[0].strip() == key:
                lines[i] = f"{key}: {value}"
                break
        else:
            lines.insert(end, f"{key}: {value}")
            end += 1
    # Cut the old Gate section (up to the next `## ` heading), remembering where it sat.
    start = next((i for i, ln in enumerate(lines) if ln.strip() == "## Gate"), None)
    tail: list[str] = []
    if start is not None:
        stop = next(
            (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines)
        )
        tail = lines[stop:]
        lines = lines[:start]
    body = "\n".join(lines).rstrip("\n") + "\n\n" + section
    if tail:
        body += "\n" + "\n".join(tail).rstrip("\n") + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


# ---------------------------------------------------------------------------
# The build workflow's input, from disk
# ---------------------------------------------------------------------------

# The indented lines under a chunk line of plan.md, and the key each fills.
_CHUNK_FIELDS = {"AC": "acs", "Interface": "interface", "Paths": "paths", "Depends on": "dependsOn"}
_CHUNK_FIELD_RE = re.compile(r"^[ \t]+(AC|Interface|Paths|Depends on):[ \t]*(.*)$")
_CHUNK_TITLE_RE = re.compile(r"^- \[[ xX]\] \*\*C\d+\*\*\s*(?:[—–-]\s*)?(.*)$")


def _plan_chunks(text: str) -> list[dict]:
    """The chunks of a plan.md as the build workflow takes them.

    Each is `{id, title, acs, interface, paths, dependsOn, done}`: the lists split on
    commas with backticks removed (`none` is the empty list), `interface` the text as
    written, `done` whether the chunk is ticked. An indented line under a field that
    starts no field of its own continues that field (a wrapped interface).
    """
    chunks: list[dict] = []
    field = None
    for line in text.splitlines():
        head = _CHUNK_RE.match(line)
        if head:
            title = _CHUNK_TITLE_RE.match(line)
            chunks.append({
                "id": head.group(2), "title": title.group(1).strip() if title else "",
                "acs": "", "interface": "", "paths": "", "dependsOn": "",
                "done": head.group(1) != " ",
            })
            field = None
            continue
        if not chunks:
            continue
        named = _CHUNK_FIELD_RE.match(line)
        if named:
            field = _CHUNK_FIELDS[named.group(1)]
            chunks[-1][field] = named.group(2).strip()
        elif field and line[:1] in (" ", "\t") and line.strip():
            chunks[-1][field] += " " + line.strip()
        else:
            field = None
    for chunk in chunks:
        for key in ("acs", "paths", "dependsOn"):
            items = [i.strip().strip("`").strip() for i in chunk[key].split(",")]
            chunk[key] = [i for i in items if i and i.lower() != "none"]
    return chunks


def build_input(root: Path, change: str, plugin_root: Path) -> dict:
    """The `args` of the `sdd:build` workflow for `change`, read from disk.

    What the build skill used to put together by hand on every launch and resume:
    `base` (the note's, as a full sha), `head` (HEAD), the `contract` (the delta from
    the base to the working tree in the workflow's key names, plus `defects` as
    `{id, detail}` per item under the note's `## Defects`), the `ledger`
    (sabotage.json's entries, `[]` when it is absent), the three commands of the
    config, `pluginRoot`, `chunks` (`None` with no plan.md, else `_plan_chunks`), and
    `reviewed` (`review_stands`: the head of an earlier report whose review covers
    the code as it is now, or `""`).

    When the plan was written against another contract than the note now holds, the
    plan is kept for an additive amendment (`amendment`): `amend` then carries
    the criteria added since, as `{id, text}`. It is kept too for a scoped one: `amend`
    then also carries `redo` (the chunks to plan again) and `cover` (the criteria the
    appended chunks must cover), and the ledger is passed without the entries of the
    `redo` chunks, which the amend commit removes. Any other amendment is SddError: the
    operator decides on a re-plan, which removes plan.md, and this is then called
    again. Nothing here judges whether the change may be built (approved, clean
    tree, no unfinished work): those refusals are the skill's, made first.
    """
    cfg = load_config(root)
    note = load_change(root, change)
    base_sha = _require_base(root, note)
    delta = compute_delta(root, base_sha)
    contract = json.loads(delta_json(delta))
    for key in ("added", "removed", "left_open_added", "left_open_removed"):
        contract.setdefault(key, [])
    note_path = _change_dir(root, change) / "change.md"
    defects = []
    for item in _list_items(_read_text(note_path), "Defects", note_path):
        found = TOKEN_RE.search(item)
        if found:  # load_change has already refused an item naming none or several
            defects.append({"id": found.group(0), "detail": item})
    args: dict = {
        "change": change,
        "base": base_sha,
        "head": _require_commit(root, "HEAD"),
        "contract": {
            "added": contract["added"],
            "modified": contract["modified"],
            "removed": contract["removed"],
            "leftOpenAdded": [{"area": a, "line": ln} for a, ln in contract["left_open_added"]],
            "leftOpenRemoved": [
                {"area": a, "line": ln} for a, ln in contract["left_open_removed"]
            ],
            "defects": defects,
        },
        "ledger": [],
        "testCommand": cfg.test_command,
        "mutationCommand": cfg.mutation_command,
        "focusedTestCommand": cfg.focused_test_command,
        "pluginRoot": str(plugin_root),
        "chunks": None,
        "reviewed": review_stands(root, change),
    }
    args["ledger"] = _ledger_entries(root, change)
    plan_path = _change_dir(root, change) / "plan.md"
    if plan_path.exists():
        text = _read_text(plan_path)
        args["chunks"] = _plan_chunks(text)
        if _frontmatter(text).get("contract_sha256", "") != note.contract_sha256:
            grown = amendment(root, change)
            if not grown["additive"] and not grown["scoped"]:
                raise SddError(
                    f"change {change!r}: plan.md was written for another contract and the "
                    "amendment since is neither additive nor scoped to some chunks; the "
                    "operator decides on a re-plan (see sdd:build)"
                )
            texts = {c.id: c.text for c in delta.added}
            args["amend"] = {"added": [{"id": i, "text": texts[i]} for i in grown["added"]]}
            if grown["scoped"]:
                args["amend"]["redo"] = grown["redo"]
                args["amend"]["cover"] = grown["cover"]
                args["ledger"] = [
                    e for e in args["ledger"] if e.get("chunk") not in grown["redo"]
                ]
    return args


# ---------------------------------------------------------------------------
# Clearing finished agents' worktrees
# ---------------------------------------------------------------------------

# Where Claude Code puts a workflow agent's worktree, and the ref every sdd worktree
# agent writes in it as its first step (the write guard reads it too). The ref is
# what tells an sdd agent's worktree from one the operator made by hand.
WORKTREES_DIR = ".claude/worktrees"
AGENT_REF = "refs/worktree/sdd-start"


def clear_worktrees(root: Path) -> list[tuple[str, str, str]]:
    """Remove the worktrees finished sdd agents left; `(verdict, path, reason)` each.

    Claude Code removes an agent's worktree only when the agent changed nothing in
    it, and every sdd agent resets and commits, so none goes on its own: with build
    output in each they fill a disk within one long change. An agent publishes its
    work on a named branch before it ends, and branches are not touched here, so a
    removed worktree loses no commit.

    Only a worktree under `.claude/worktrees/` that carries `AGENT_REF` is
    considered, and it is removed by `git worktree remove` without `--force`: git
    itself refuses one with a modified or untracked file, a lock or a submodule,
    and that refusal is reported as `kept`, never overridden. Ignored files (build
    output, installed packages) go with the worktree.

    Nothing here can tell a finished agent's worktree from a running one's, which
    is clean right after its reset: the caller runs this only while no worktree
    agent is at work (the workflows at a chunk's close, the skills around a launch).
    """
    listed = _git(root, "worktree", "list", "--porcelain")
    if listed.returncode != 0:
        raise SddError(f"git worktree list failed in {root}: {listed.stderr.decode().strip()}")
    home = (root / WORKTREES_DIR).resolve()
    results: list[tuple[str, str, str]] = []
    for line in listed.stdout.decode("utf-8", errors="replace").splitlines():
        if not line.startswith("worktree "):
            continue
        path = Path(line[len("worktree "):])
        # Resolved on both sides: git prints the real path, `root` may hold a symlink.
        if home not in path.resolve().parents or not path.is_dir():
            continue  # the main checkout, a worktree elsewhere, or one already gone
        if _git(path, "rev-parse", "--verify", "--quiet", AGENT_REF).returncode != 0:
            continue  # not an sdd agent's: the operator's own, or another tool's
        done = _git(root, "worktree", "remove", str(path))
        if done.returncode == 0:
            results.append(("removed", str(path), ""))
        else:
            lines = done.stderr.decode("utf-8", errors="replace").strip().splitlines()
            results.append(("kept", str(path), lines[0] if lines else "git refused"))
    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sddcheck.py",
        description="Mechanical checks for the SDD workflow. Exit: 0 clean, 1 findings, "
        "2 usage or configuration error.",
    )
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root")
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser(
        "status", help="print each change's phase, each run's position and the spec's totals"
    )
    status.add_argument("change", nargs="?")
    for name, text in (
        ("delta", "print the change's delta from its base as JSON"),
        ("contract-hash", "print the sha256 of the change's contract"),
        ("amendment", "print, as JSON, whether the contract grew only additively since the plan"),
    ):
        sub.add_parser(name, help=text).add_argument("change")
    sub.add_parser(
        "coverage",
        help="print each criterion no test names and each test token the spec lacks",
    )
    integrity = sub.add_parser(
        "test-integrity", help="print each path a role changed that it may not"
    )
    integrity.add_argument("--change", required=True, help="the change the branch builds")
    integrity.add_argument("--role", required=True, help="implementer | test-writer")
    integrity.add_argument("--start", required=True, help="commit the branch started from")
    integrity.add_argument("--head", required=True, help="branch tip to check")
    sabotage = sub.add_parser("sabotage", help="print each open sabotage-ledger entry")
    sabotage.add_argument("change")
    gate = sub.add_parser(
        "gate",
        help="run all four checks, write report.md, exit 0 only on pass "
        "(the probe is batched for the change backfill, over the test files naming a "
        "derived criterion)",
    )
    gate.add_argument("change")
    gate.add_argument(
        "--base", help="must name the commit the note's base: names (another name for it)"
    )
    unfinished = sub.add_parser(
        "unfinished", help="print a dead run's half-landed chunk work and the reset target"
    )
    unfinished.add_argument("change")
    unfinished.add_argument(
        "--base", help="the note's base: or an ancestor of it (default: the note's base:)"
    )
    sub.add_parser(
        "history", help="print the gate's history findings for the change's commits so far"
    ).add_argument("change")
    sub.add_parser(
        "build-input", help="print the sdd:build workflow's args for the change as JSON"
    ).add_argument("change")
    sub.add_parser(
        "clear-worktrees",
        help="remove the clean worktrees finished workflow agents left under "
        ".claude/worktrees/ (branches stay)",
    )
    sub.add_parser(
        "verify-all",
        help="coverage plus the collection probe, batched, over every test file naming "
        "a criterion",
    )
    return parser


def _print_status(root: Path, change: str | None) -> None:
    """The `status` subcommand's output (see the module docstring).

    With a change named, only its line is printed and an error in it is an error of
    the command. Listing everything, one broken change, run or area must not hide the
    rest: its line reads `error: <message>` and the listing goes on.
    """
    if change is not None:
        print(f"{change}\t{change_phase(root, change)}")
        return
    if migrating(root):
        try:
            done, left = migration_progress(root)
            print(f"migrating\t{done}\t{left}")
        except SddError as exc:
            print(f"migrating\terror: {exc}")
    for name in list_changes(root):
        try:
            print(f"{name}\t{change_phase(root, name)}")
            # Each question the sabotage check has recorded so far, so the operator
            # can think an answer over while the rest of the change builds.
            for entry_id, question in open_questions(root, name):
                print(f"question\t{name}\t{entry_id}\t{question}")
        except SddError as exc:
            print(f"{name}\terror: {exc}")
    for run in list_runs(root):
        try:
            print(f"run\t{run}\t{run_position(root, run) or 'done'}")
        except SddError as exc:
            print(f"run\t{run}\terror: {exc}")
    try:
        spec = load_system_spec(root)
        print(f"spec\t{len(spec)}\t{len(_spec_ids(spec))}")
    except SddError as exc:
        print(f"spec\terror: {exc}")


def main(argv: list[str] | None = None) -> int:
    """Run the CLI; returns the process exit code."""
    try:
        args = _build_parser().parse_args(argv)
    except SystemExit as exc:  # argparse exits 2 on usage errors and 0 on --help
        return exc.code if isinstance(exc.code, int) else 2
    try:
        if args.command == "clear-worktrees":
            # Housekeeping, not a check: it reads no specification, so it needs the
            # repository root only and runs during a migration as well.
            _require_toplevel(args.root)
            for verdict, path, reason in clear_worktrees(args.root):
                print("\t".join(part for part in (verdict, path, reason) if part))
            return 0
        # A subdirectory project would lose check 3 silently; another marker is a
        # layout this tool would misread.
        _require_project(args.root, getattr(args, "change", None))
        cfg = load_config(args.root)  # every subcommand requires a valid project config
        if args.command == "status":
            _print_status(args.root, args.change)
        elif args.command == "delta":
            note = load_change(args.root, args.change)
            print(delta_json(compute_delta(args.root, _require_base(args.root, note))))
        elif args.command == "contract-hash":
            print(contract_hash(args.root, args.change))
        elif args.command == "amendment":
            print(json.dumps(amendment(args.root, args.change), sort_keys=True))
        elif args.command == "history":
            note = load_change(args.root, args.change)
            base_sha = _require_base(args.root, note)
            found = check_history(
                args.root, cfg, note, base_sha, _require_commit(args.root, "HEAD"),
                compute_delta(args.root, base_sha),
            )
            for line in found:
                print(line)
            return 1 if found else 0
        elif args.command == "build-input":
            # The plugin's directory is where this file is installed: tools/ sits in it.
            plugin_root = Path(__file__).resolve().parent.parent
            print(json.dumps(build_input(args.root, args.change, plugin_root), indent=2))
        elif args.command == "coverage":
            found = check_coverage(args.root, cfg, load_system_spec(args.root))
            for line in found:
                print(line)
            return 1 if found else 0
        elif args.command == "test-integrity":
            note = load_change(args.root, args.change)
            found = check_branch(args.root, cfg, note, args.role, args.start, args.head)
            for line in found:
                print(line)
            return 1 if found else 0
        elif args.command == "sabotage":
            found = check_sabotage(args.root, args.change)
            for line in found:
                print(line)
            return 1 if found else 0
        elif args.command == "unfinished":
            base = _search_base(args.root, load_change(args.root, args.change), args.base)
            found = find_unfinished(args.root, args.change, base)
            if found is None:
                return 0
            boundary, merges, others = found
            print(f"boundary: {boundary}")
            for line in merges:
                print(line)
            if others:
                print(
                    "your own commits after the boundary (the reset would discard them "
                    "too; cherry-pick them after it):"
                )
                for line in others:
                    print(line)
            print(f"reset with: git reset --hard {boundary.split()[0]}")
            return 1
        elif args.command == "verify-all":
            # Flushed at once: the probe's recovery line must be out before a SIGKILL.
            found = verify_all(args.root, cfg, lambda line: print(line, flush=True))
            for line in found:
                print(line)
            return 1 if found else 0
        elif args.command == "gate":
            # Flushed at once: the line must be out before a SIGKILL can land.
            result = run_gate(
                args.root, args.change, args.base, lambda line: print(line, flush=True)
            )
            write_gate(args.root, args.change, result)
            for name, findings in result.checks.items():
                print(f"{name}: {'pass' if not findings else f'FAIL ({len(findings)})'}")
            if result.crashed:
                print(f"crashed sabotage edits: {len(result.crashed)}; {CRASHED_NOTE}")
            # The report's own status is the authority: a recorded block outranks a pass.
            written = report_status(args.root, args.change)
            if result.status == "pass" and written != "pass":
                print(f"gate: {written} (checks pass; the report is marked {written})")
            else:
                print(f"gate: {result.status}")
            return 0 if written == "pass" else 1
    except SddError as exc:
        if args.command == "gate":
            # Any error on the gate's path, the project and config refusals included,
            # must not leave an earlier `status: pass` standing.
            try:
                write_gate_error(args.root, args.change, str(exc))
            except SddError:
                pass  # the original error is the one to report
        print(f"sddcheck: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
