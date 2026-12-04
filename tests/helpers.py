"""Shared test helpers: build throwaway repositories in the on-disk formats."""
from __future__ import annotations

import hashlib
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
    """Create a git repo in `tmp` with one commit: src/app.py, tests/test_app.py, config."""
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
    if config is not None:
        _write(tmp, ".sdd/config.toml", _toml(config))
    git(tmp, "add", "-A")
    git(tmp, "commit", "-q", "-m", "chore: initial commit")
    return tmp


def write_spec(
    repo: Path, feature: str, acs: int = 2, status: str = "approved", changes: str = "None."
) -> Path:
    """Write docs/sdd/<feature>/spec.md with `acs` criteria and a changes section."""
    items = "\n".join(
        f"- **AC-{feature}-{n}** Behaviour {n} holds." for n in range(1, acs + 1)
    )
    text = (
        f"---\nfeature: {feature}\nstatus: {status}\n---\n\n"
        f"# {feature}\n\n## Acceptance criteria\n\n{items}\n\n"
        f"## Behaviour that changes\n\n{changes}\n"
    )
    return _write(repo, f"docs/sdd/{feature}/spec.md", text)


def write_plan(
    repo: Path, feature: str, chunks: int = 2, ticked: int = 0, spec_sha: str | None = None
) -> Path:
    """Write docs/sdd/<feature>/plan.md; the first `ticked` chunks are checked off.

    `spec_sha=None` hashes the spec on disk (so the spec must exist); base is HEAD.
    """
    if spec_sha is None:
        spec = repo / f"docs/sdd/{feature}/spec.md"
        spec_sha = hashlib.sha256(spec.read_bytes()).hexdigest()
    base = git(repo, "rev-parse", "HEAD")
    body = []
    for n in range(1, chunks + 1):
        mark = "x" if n <= ticked else " "
        dep = "none" if n == 1 else f"C{n - 1}"
        body.append(
            f"- [{mark}] **C{n}** — Chunk {n}\n"
            f"  AC: AC-{feature}-{n}\n"
            f"  Interface: none\n"
            f"  Paths: src/c{n}.py, tests/test_c{n}.py\n"
            f"  Depends on: {dep}"
        )
    text = (
        f"---\nfeature: {feature}\nspec_sha256: {spec_sha}\nbase: {base}\n---\n\n"
        + "\n".join(body)
        + "\n"
    )
    return _write(repo, f"docs/sdd/{feature}/plan.md", text)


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


def write_ledger(repo: Path, feature: str, entries: list[tuple[str, str, str]]) -> Path:
    """Write docs/sdd/<feature>/sabotage.json from `(id, outcome, reason)` triples."""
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
    return _write(repo, f"docs/sdd/{feature}/sabotage.json", json.dumps(ledger, indent=2))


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
