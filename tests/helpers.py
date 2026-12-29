"""Shared test helpers: build throwaway repositories in the on-disk formats."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

# The tool lives in the plugin, outside the test package: make it importable
# (`import sddcheck`) once, here, so every test file that imports helpers gets it.
TOOLS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "sdd" / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

# The example .sdd/config.toml from the formats document, with a no-op test command.
DEFAULT_CONFIG = {
    "test_command": "true",
    "source_globs": ["src/**"],
    "test_globs": ["tests/**"],
    "mutation_command": "",
}

# A test command that loads (parses) every Python file under tests/, so a test file
# that cannot load makes it exit non-zero. The gate's collection probe needs a command
# that really reads the test files; `true` would pass with every file corrupted. It
# parses rather than imports, so it writes no `__pycache__` that would dirty the tree.
COLLECTING_COMMAND = (
    "python3 -c \"import ast, glob; "
    "[ast.parse(open(p).read()) for p in glob.glob('tests/**/*.py', recursive=True)]\""
)


def git(repo: Path, *args: str) -> str:
    """Run a git command in `repo` and return its stripped stdout (raises on failure)."""
    out = subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def run_cli(*args) -> subprocess.CompletedProcess:
    """Run sddcheck.py with `args` (paths are stringified); text mode, output captured."""
    return subprocess.run(
        [sys.executable, str(TOOLS_DIR / "sddcheck.py"), *map(str, args)],
        capture_output=True,
        text=True,
    )


def _toml(config: dict) -> str:
    """Render the flat config dict as TOML (strings and lists of strings only)."""
    lines = []
    for key, val in config.items():
        if isinstance(val, list):
            val = "[" + ", ".join(json.dumps(v) for v in val) + "]"
        else:
            val = json.dumps(val)  # a JSON string is a valid TOML basic string
        lines.append(f"{key} = {val}")
    return "\n".join(lines) + "\n"


def _write(repo: Path, rel: str, text: str) -> Path:
    """Write `text` to `repo/rel`, creating parent directories."""
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def make_repo(tmp: Path, config: dict | None = DEFAULT_CONFIG) -> Path:
    """Create a git repo in `tmp` with one commit: src/app.py, tests/test_app.py, config
    and the layout marker `docs/.sdd-version` (6)."""
    tmp.mkdir(parents=True, exist_ok=True)
    git(tmp, "init", "-q", "-b", "main")
    # Local identity, no signing, no hooks: the developer's global git config is irrelevant.
    git(tmp, "config", "user.name", "Test")
    git(tmp, "config", "user.email", "test@example.com")
    git(tmp, "config", "commit.gpgsign", "false")
    git(tmp, "config", "tag.gpgsign", "false")
    git(tmp, "config", "core.hooksPath", "/dev/null")
    _write(tmp, "src/app.py", "def app():\n    return 1\n")
    _write(tmp, "tests/test_app.py", "def test_app():\n    assert True\n")
    _write(tmp, "docs/.sdd-version", "6\n")
    if config is not None:
        _write(tmp, ".sdd/config.toml", _toml(config))
    git(tmp, "add", "-A")
    git(tmp, "commit", "-q", "-m", "chore: initial commit")
    return tmp


def write_area(
    repo: Path,
    name: str,
    criteria: dict[int, str],
    next: int | None = None,  # the frontmatter key's own name, shadowing the builtin here
    left_open: tuple[str, ...] | list[str] = (),
    purpose: str = "What this area is for.",
) -> Path:
    """Write docs/sdd/spec/<name>.md: criteria `{n: text}`, `next` and left-open lines.

    `next=None` writes one more than the highest criterion number (1 when there are
    none). A text holding newlines is written as continuation lines indented two
    spaces, which is how a long criterion wraps. Nothing is committed.
    """
    if next is None:
        next = max(criteria, default=0) + 1
    items = []
    for n, text in criteria.items():
        first, *rest = text.split("\n")
        items.append("\n".join([f"- **AC-{name}-{n}** {first}", *(f"  {r}" for r in rest)]))
    body = (
        f"---\narea: {name}\nnext: {next}\n---\n\n# {name}\n\n"
        f"## Purpose\n\n{purpose}\n\n## Criteria\n\n" + "\n".join(items) + "\n"
    )
    if left_open:
        body += "\n## Left open on purpose\n\n" + "".join(f"- {ln}\n" for ln in left_open)
    return _write(repo, f"docs/sdd/spec/{name}.md", body)


# write_change's section keywords -> the headings of change.md, in the order written.
CHANGE_SECTIONS = {
    "intent": "Intent",
    "non_goals": "Non-goals",
    "assumptions": "Assumptions",
    "defects": "Defects",
    "other_tests": "Other tests that change",
}


def write_change(repo: Path, name: str, **fields) -> Path:
    """Write docs/sdd/changes/<name>/change.md; nothing is committed.

    Frontmatter keywords: `status` (default `draft`), `base` (default HEAD),
    `contract_sha256` and `approved_by` (default empty). Section keywords are the keys
    of `CHANGE_SECTIONS`: a list becomes list items (an empty one `None.`), a string is
    written as given, and an omitted section reads `None.` (`intent` defaults to one
    line of prose). `notes` (a string) is appended as a `## Notes` section.
    """
    meta = {
        "change": name,
        "status": fields.pop("status", "draft"),
        "base": fields.pop("base", None) or git(repo, "rev-parse", "HEAD"),
        "contract_sha256": fields.pop("contract_sha256", ""),
        "approved_by": fields.pop("approved_by", ""),
    }
    notes = fields.pop("notes", None)
    sections = {"intent": f"Make {name} happen.", **fields}
    unknown = set(sections) - set(CHANGE_SECTIONS)
    if unknown:
        raise TypeError(f"write_change: unknown keywords {sorted(unknown)}")
    text = "---\n" + "".join(f"{k}: {v}\n" for k, v in meta.items()) + "---\n\n"
    text += f"# {name}\n"
    for key, heading in CHANGE_SECTIONS.items():
        value = sections.get(key, "None.")
        if isinstance(value, (list, tuple)):
            value = "\n".join(f"- {item}" for item in value) if value else "None."
        text += f"\n## {heading}\n\n{value}\n"
    if notes is not None:
        text += f"\n## Notes\n\n{notes}\n"
    return _write(repo, f"docs/sdd/changes/{name}/change.md", text)


def _set_frontmatter(path: Path, updates: dict[str, str]) -> None:
    """Rewrite existing `key: value` lines of `path`'s frontmatter."""
    lines = path.read_text().split("\n")
    end = lines.index("---", 1)
    for i in range(1, end):
        key = lines[i].partition(":")[0].strip()
        if key in updates:
            lines[i] = f"{key}: {updates[key]}"
    path.write_text("\n".join(lines))


def approve(repo: Path, name: str, by: str = "operator") -> str:
    """Approve change `name` as sdd:spec does: status, approver, hash; commit; return the sha.

    The label is written first because the hash covers it (and refuses a note
    without one); the rest of the frontmatter is outside the hash, so writing the
    hash into the note does not change it.
    Everything uncommitted in the repository is committed with it.
    """
    from sddcheck import contract_hash  # importable: this module has set sys.path

    path = repo / f"docs/sdd/changes/{name}/change.md"
    _set_frontmatter(path, {"status": "approved", "approved_by": by})
    _set_frontmatter(path, {"contract_sha256": contract_hash(repo, name)})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"docs({name}): approve the change")
    return git(repo, "rev-parse", "HEAD")


def write_run(
    repo: Path, name: str, changes: list[str], status: str = "approved",
    other_tests: dict[str, str] | None = None,
) -> Path:
    """Write docs/sdd/runs/<name>/plan.md listing `changes` in build order; base is HEAD.

    `other_tests` maps a change to its `Other tests` cell as written; given, the table
    has that column (`none` for a change it does not name).
    """
    def row(i: int, c: str) -> str:
        cells = [c, f"scope of {c}", "request.md", changes[i - 1] if i else "none"]
        if other_tests is not None:
            cells.append(other_tests.get(c, "none"))
        return "| " + " | ".join(cells) + " |\n"

    titles = ["Change", "Scope", "Source", "Depends on"]
    if other_tests is not None:
        titles.append("Other tests")
    rows = "".join(row(i, c) for i, c in enumerate(changes))
    text = (
        f"---\nrun: {name}\nstatus: {status}\nbase: {git(repo, 'rev-parse', 'HEAD')}\n---\n\n"
        f"# {name}\n\nSource: request.md\n\n"
        "| " + " | ".join(titles) + " |\n|" + "---|" * len(titles) + "\n" + rows
    )
    return _write(repo, f"docs/sdd/runs/{name}/plan.md", text)


def write_plan(
    repo: Path, change: str, chunks: int = 2, ticked: int | list[int] = 0,
    contract_sha: str | None = None, acs: list[str] | None = None,
    depends: list[str] | None = None,
) -> Path:
    """Write docs/sdd/changes/<change>/plan.md; the first `ticked` chunks are checked off
    (or, given a list, the chunks with those numbers).

    `acs` gives each chunk's `AC:` line and `depends` its `Depends on:` line, in chunk
    order; by default chunk n names `AC-<change>-<n>` and depends on the one before.

    `contract_sha=None` copies the `contract_sha256:` recorded in the change's note (so
    the note must exist); base is HEAD.
    """
    if contract_sha is None:
        note = (repo / f"docs/sdd/changes/{change}/change.md").read_text()
        contract_sha = next(
            ln.partition(":")[2].strip()
            for ln in note.splitlines()
            if ln.startswith("contract_sha256:")
        )
    base = git(repo, "rev-parse", "HEAD")
    body = []
    for n in range(1, chunks + 1):
        done = n in ticked if isinstance(ticked, list) else n <= ticked
        mark = "x" if done else " "
        dep = depends[n - 1] if depends else ("none" if n == 1 else f"C{n - 1}")
        ac = acs[n - 1] if acs else f"AC-{change}-{n}"
        body.append(
            f"- [{mark}] **C{n}** — Chunk {n}\n"
            f"  AC: {ac}\n"
            f"  Interface: none\n"
            f"  Paths: src/c{n}.py, tests/test_c{n}.py\n"
            f"  Depends on: {dep}"
        )
    text = (
        f"---\nchange: {change}\ncontract_sha256: {contract_sha}\nbase: {base}\n---\n\n"
        + "\n".join(body)
        + "\n"
    )
    return _write(repo, f"docs/sdd/changes/{change}/plan.md", text)


def commit(repo: Path, subject: str, files: dict[str, str | None]) -> str:
    """Write (or delete, for None) `files`, commit with `subject`, return the new sha."""
    for rel, text in files.items():
        if text is None:
            (repo / rel).unlink()
        else:
            _write(repo, rel, text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", subject)
    return git(repo, "rev-parse", "HEAD")


def write_ledger(repo: Path, change: str, entries: list[tuple[str, str, str]]) -> Path:
    """Write docs/sdd/changes/<change>/sabotage.json from `(id, outcome, reason)` triples."""
    ledger = {
        "entries": [
            {
                "id": entry_id,
                "chunk": entry_id.split("-")[0],
                "behaviour": f"behaviour of {entry_id}",
                "outcome": outcome,
                "reason": reason,
            }
            for entry_id, outcome, reason in entries
        ]
    }
    return _write(repo, f"docs/sdd/changes/{change}/sabotage.json", json.dumps(ledger, indent=2))


def set_test_command(repo: Path, command: str) -> str:
    """Rewrite `.sdd/config.toml` with `test_command = command`, commit it, return the sha."""
    config = {**DEFAULT_CONFIG, "test_command": command}
    return commit(repo, "chore: set test command", {".sdd/config.toml": _toml(config)})


# The installed plugin's root; the shape tests read its agent and skill files.
PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "sdd"


def frontmatter(path: Path) -> dict[str, str]:
    """Parse the leading `---` block of a Markdown file into a flat `key: value` dict.

    Values are stripped strings; nested YAML is not supported (agent and skill
    frontmatter is flat). Raises ValueError when the file has no closed block.
    """
    lines = path.read_text().splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"{path}: no frontmatter block")
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        key, sep, value = line.partition(":")
        # Only top-level keys: an indented line would be a nested value.
        if sep and key.strip() and not key.startswith((" ", "\t")):
            fields[key.strip()] = value.strip()
    raise ValueError(f"{path}: frontmatter block is not closed")


def tools(agent: str) -> set[str]:
    """The tool names the plugin's `agent` declares in its `tools:` field.

    Accepts both forms Claude Code reads: `Read, Grep` and `[Read, Grep]`.
    """
    raw = frontmatter(PLUGIN / "agents" / f"{agent}.md").get("tools", "")
    return {t.strip().strip("'\"") for t in raw.strip("[]").split(",") if t.strip()}
