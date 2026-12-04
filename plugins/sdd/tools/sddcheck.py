#!/usr/bin/env python3
"""sddcheck: the SDD plugin's mechanical checker (standard library only, Python 3.11+).

Usage:
    sddcheck.py [--root DIR] status [FEATURE]   one `<feature>\\t<phase>` line per feature
    sddcheck.py [--root DIR] spec-hash FEATURE  print the sha256 of the feature's spec.md
    sddcheck.py [--root DIR] ac-coverage FEATURE  print each criterion id no test names (exit 1 if any)
    sddcheck.py --help

`--root` is the repository root (default: the current directory). Every subcommand
needs a valid `.sdd/config.toml` there.

Exit codes (the same for every subcommand in this file):
    0  clean
    1  findings (a check ran and reported problems)
    2  usage or configuration error

Phases, in the order they are decided (first match wins):
    no-spec, spec-draft, spec-approved, plan-stale, building, built,
    then the report's own status (pass | fail | blocked).

The file has four bounded sections: PARSING (on-disk formats -> dataclasses),
PHASE (what state a feature is in), GATE CHECKS and CLI.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

# A feature name: lowercase alphanumeric words joined by single hyphens.
FEATURE_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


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


def load_config(root: Path) -> Config:
    """Read `.sdd/config.toml`; `test_command` and `test_globs` are required."""
    path = root / ".sdd" / "config.toml"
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
    return Config(
        test_command=str(data["test_command"]),
        source_globs=list(data.get("source_globs", [])),
        test_globs=list(data["test_globs"]),
        mutation_command=str(data.get("mutation_command", "")),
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


def _read_text(path: Path) -> str:
    """Read a UTF-8 file; undecodable or unreadable files become SddError (exit 2)."""
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise SddError(f"cannot read {path}: {exc}") from None


def _feature_dir(root: Path, feature: str) -> Path:
    """`docs/sdd/<feature>`; rejects names that are not valid features (no path escapes)."""
    if not FEATURE_RE.fullmatch(feature):
        raise SddError(f"invalid feature name: {feature!r}")
    return root / "docs" / "sdd" / feature


@dataclass
class Spec:
    """A feature's `spec.md`."""

    feature: str
    status: str
    ac_ids: list[str]
    changes_behaviour: bool
    sha256: str


def load_spec(root: Path, feature: str) -> Spec:
    """Read `docs/sdd/<feature>/spec.md`."""
    path = _feature_dir(root, feature) / "spec.md"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise SddError(f"no spec for feature {feature!r}: {path}") from None
    except OSError as exc:
        raise SddError(f"cannot read {path}: {exc}") from None
    text = raw.decode("utf-8", errors="replace")
    # The token is exactly AC-<feature>-<digits>. The lookarounds keep feature `auth`
    # from matching `AC-auth-v2-1` (the digits must follow `auth-` directly) and keep
    # `AC-auth-1` from matching inside a longer word or id.
    token = re.compile(rf"(?<![\w-])AC-{re.escape(feature)}-\d+(?![\w-])")
    ac_ids: list[str] = []
    for m in token.finditer(_section(text, "Acceptance criteria") or ""):
        if m.group(0) not in ac_ids:  # distinct, in order of first appearance
            ac_ids.append(m.group(0))
    changes = _section(text, "Behaviour that changes")
    return Spec(
        feature=feature,
        status=_frontmatter(text).get("status", ""),
        ac_ids=ac_ids,
        # Only the literal word `None.` means "no behaviour changes"; a missing or
        # any other section is treated as changing behaviour (the safe direction).
        changes_behaviour=changes is None or changes.strip() != "None.",
        sha256=hashlib.sha256(raw).hexdigest(),
    )


@dataclass
class Plan:
    """A feature's `plan.md`: the spec hash it was written against and its chunks."""

    spec_sha256: str
    base: str
    chunks: list[tuple[str, bool]]  # (chunk id, ticked)


_CHUNK_RE = re.compile(r"^- \[([ xX])\] \*\*(C\d+)\*\*")


def load_plan(root: Path, feature: str) -> Plan | None:
    """Read `docs/sdd/<feature>/plan.md`, or None when the feature has no plan."""
    path = _feature_dir(root, feature) / "plan.md"
    if not path.exists():
        return None
    text = _read_text(path)
    meta = _frontmatter(text)
    chunks = [
        (m.group(2), m.group(1) != " ")
        for m in map(_CHUNK_RE.match, text.splitlines())
        if m
    ]
    return Plan(meta.get("spec_sha256", ""), meta.get("base", ""), chunks)


# ---------------------------------------------------------------------------
# PHASE: where a feature is in its life
# ---------------------------------------------------------------------------


def list_features(root: Path) -> list[str]:
    """Sorted names of the directories under `docs/sdd/` that hold a spec.md."""
    base = root / "docs" / "sdd"
    if not base.is_dir():
        return []
    return sorted(
        d.name
        for d in base.iterdir()
        if d.is_dir() and FEATURE_RE.fullmatch(d.name) and (d / "spec.md").is_file()
    )


def feature_phase(root: Path, feature: str) -> str:
    """The feature's phase; the first matching rule wins (see the module docstring)."""
    if not (_feature_dir(root, feature) / "spec.md").is_file():
        return "no-spec"
    spec = load_spec(root, feature)
    if spec.status != "approved":
        return "spec-draft"
    plan = load_plan(root, feature)
    if plan is None:
        return "spec-approved"
    if plan.spec_sha256 != spec.sha256:
        return "plan-stale"  # the spec changed after the plan was written
    # A plan that parsed to zero chunks has nothing built: all([]) must not read as done.
    if not plan.chunks or not all(ticked for _, ticked in plan.chunks):
        return "building"
    report = _feature_dir(root, feature) / "report.md"
    if not report.is_file():
        return "built"
    # A report with no `status:` line reads as built (the run has not concluded).
    return _frontmatter(_read_text(report)).get("status") or "built"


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


def check_ac_coverage(root: Path, cfg: Config, spec: Spec) -> list[str]:
    """Gate check 2: the spec's criterion ids that no tracked test file names.

    Matching rule: only tracked files matching `test_globs` count (so a token in
    source, docs or an untracked scratch file never satisfies a criterion). A token
    matches only when neither neighbouring character is a letter, digit or hyphen,
    so `AC-auth-1` is not found inside `AC-auth-10`, `AC-auth-v2-1` or `XAC-auth-1`.
    Files are read as UTF-8 with undecodable bytes ignored. Returns the missing ids
    in spec order.
    """
    if not spec.ac_ids:
        return ["spec has no acceptance criteria"]  # nothing to cover is not "covered"
    texts: list[str] = []
    for rel in _tracked_files(root):
        path = root / rel
        if not is_test_path(cfg, rel) or not path.is_file():
            continue  # not a test, or tracked but deleted/replaced by a directory
        try:
            texts.append(path.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue  # an unreadable test file names nothing
    found = "\n".join(texts)
    return [
        ac
        for ac in spec.ac_ids
        if not re.search(rf"(?<![A-Za-z0-9-]){re.escape(ac)}(?![A-Za-z0-9-])", found)
    ]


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
    status = sub.add_parser("status", help="print `<feature>\\t<phase>` per feature")
    status.add_argument("feature", nargs="?")
    spec_hash = sub.add_parser("spec-hash", help="print the sha256 of a feature's spec.md")
    spec_hash.add_argument("feature")
    coverage = sub.add_parser(
        "ac-coverage", help="print each acceptance-criterion id that no test names"
    )
    coverage.add_argument("feature")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the CLI; returns the process exit code."""
    try:
        args = _build_parser().parse_args(argv)
    except SystemExit as exc:  # argparse exits 2 on usage errors and 0 on --help
        return exc.code if isinstance(exc.code, int) else 2
    try:
        cfg = load_config(args.root)  # every subcommand requires a valid project config
        if args.command == "status":
            features = [args.feature] if args.feature else list_features(args.root)
            for feature in features:
                print(f"{feature}\t{feature_phase(args.root, feature)}")
        elif args.command == "spec-hash":
            print(load_spec(args.root, args.feature).sha256)
        elif args.command == "ac-coverage":
            missing = check_ac_coverage(args.root, cfg, load_spec(args.root, args.feature))
            for ac in missing:
                print(ac)
            return 1 if missing else 0
    except SddError as exc:
        print(f"sddcheck: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
