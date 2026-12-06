#!/usr/bin/env python3
"""PreToolUse hook: block out-of-role file writes by the sdd implementer and test-writer.

Claude Code feeds the hook one JSON object on stdin (`agent_type`, `cwd`,
`tool_input.file_path` or `tool_input.notebook_path`). The hook prints a deny
decision on stdout, or nothing to allow, and always exits 0.

Rules, applied in order; the first that matches wins:
  1. No recognised role (`implementer` or `test-writer`) -> allow. The role is the
     last `:`-separated segment of `agent_type` (`sdd:implementer`).
  2. `.sdd/config.toml` missing or unreadable at the repository root -> allow.
  3. The path lies outside the repository at `cwd` -> allow.
  4. Either role, path under `docs/sdd/spec/` (the system specification) or a change's
     `docs/sdd/changes/<change>/change.md` (the approved note) -> deny, naming `sdd:spec`:
     only the operator, through that skill, changes either.
  5. test-writer, path is not a test path -> deny.
  6. implementer, path under `.sdd/` or `docs/sdd/` (the run's own record) -> deny.
  7. implementer, path is a test path that exists at the agent's start commit -> deny
     (it may add test files but not change existing ones), unless the implementer
     owns it: it did not exist at the feature base and no `test(` commit touched it.
  8. Otherwise -> allow.

The start commit is `refs/worktree/sdd-start`, which each agent sets as its first
step (`git update-ref refs/worktree/sdd-start HEAD`; refs/worktree/* is private to
each worktree). When the ref is absent the hook uses HEAD, which is stricter.
The feature base is `refs/worktree/sdd-base`, set in the same first step; when it is
absent no test counts as the implementer's own, as before the rule existed.

This hook is best-effort. It installs in every project that has the plugin, so
anything it does not positively recognise is allowed, and any internal error is an
allow. Claude Code also skips it entirely when it cannot create the plugin's data
directory, and a skipped hook lets the tool call go ahead. The gate checks
(`sddcheck.py`) are the authority; this hook only stops the mistake early.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# The plugin's tool, imported lazily (see `_decide`): it needs Python 3.11+ (tomllib),
# and this file must still load and allow on an older interpreter.
TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"

ALLOW = ("allow", "")
ROLES = ("implementer", "test-writer")
START_REF = "refs/worktree/sdd-start"
BASE_REF = "refs/worktree/sdd-base"


def role_of(agent_type: str | None) -> str | None:
    """Return "implementer" or "test-writer" for the agent type's last segment, else None."""
    if not isinstance(agent_type, str):
        return None
    last = agent_type.rsplit(":", 1)[-1]
    return last if last in ROLES else None


def _git(cwd: str, *args: str) -> str | None:
    """Run git in `cwd`; return stripped stdout, or None when it fails."""
    try:
        out = subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _target_path(payload: dict, cwd: str) -> str | None:
    """The absolute, symlink-resolved path the tool call writes, or None if it has none."""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    raw = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(raw, str) or not raw:
        return None
    # A relative path is relative to the agent's cwd, not to this process's.
    return os.path.realpath(os.path.join(cwd, raw))


def _start_commit(cwd: str) -> str:
    """The agent's start commit: the private start ref, falling back to HEAD (stricter)."""
    start = _git(cwd, "rev-parse", "--verify", "--quiet", f"{START_REF}^{{commit}}")
    return start or "HEAD"


def _base_commit(cwd: str) -> str | None:
    """The feature base the agent recorded (`refs/worktree/sdd-base`), or None."""
    return _git(cwd, "rev-parse", "--verify", "--quiet", f"{BASE_REF}^{{commit}}")


def _exists_at(cwd: str, start: str, rel: str) -> bool:
    """True when `rel` exists in the tree of commit `start`."""
    return _git(cwd, "cat-file", "-e", f"{start}:{rel}") is not None


def _is_spec_document(rel: str) -> bool:
    """True for the system specification and for a change note, which only `sdd:spec` writes.

    Matched on the repository-relative path alone, so the rule needs no config. A
    change's other files (`plan.md`, `sabotage.json`, `report.md`) are not listed here:
    they fall to the role rules below, exactly as in 1.x.
    """
    if rel.startswith("docs/sdd/spec/"):
        return True
    parts = rel.split("/")
    return (
        len(parts) == 5
        and parts[:3] == ["docs", "sdd", "changes"]
        and parts[4] == "change.md"
    )


def _decide(payload: dict) -> tuple[str, str]:
    """The rules of the module docstring; may raise, `decide` turns that into allow."""
    role = role_of(payload.get("agent_type"))
    if role is None:
        return ALLOW
    # Import only now, so calls with no role never load it; a failed import is an allow
    # (decide catches it).
    sys.path.insert(0, str(TOOLS_DIR))
    from sddcheck import SddError, implementer_owns, is_sdd_state, is_test_path, load_config

    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        return ALLOW
    # `cwd` may carry a /private prefix that file_path lacks (macOS): compare resolved paths.
    cwd = os.path.realpath(cwd)
    top = _git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return ALLOW
    root = Path(os.path.realpath(top))
    try:
        cfg = load_config(root)
    except SddError:
        return ALLOW
    target = _target_path(payload, cwd)
    if target is None:
        return ALLOW
    try:
        rel = Path(target).relative_to(root).as_posix()
    except ValueError:
        return ALLOW  # outside the repository
    if _is_spec_document(rel):
        # Ahead of the role rules: a test glob that happens to cover docs/ must not
        # let the test writer through.
        return "deny", f"{role} may not change the specification or a change note; use sdd:spec: {rel}"
    if role == "test-writer":
        if not is_test_path(cfg, rel):
            return "deny", f"test-writer may write only under: {', '.join(cfg.test_globs)}"
        return ALLOW
    if is_sdd_state(rel):
        return "deny", f"implementer may not change SDD state: {rel}"
    if is_test_path(cfg, rel) and _exists_at(cwd, _start_commit(cwd), rel):
        base = _base_commit(cwd)
        # A test the implementer added in an earlier job is still its own (the gate's
        # rule, `implementer_owns`); without the base ref nothing can say so: deny.
        if base is None or not implementer_owns(root, base, "HEAD", rel):
            return "deny", f"implementer may add test files but not change existing ones: {rel}"
    return ALLOW


def decide(payload: dict) -> tuple[str, str]:
    """Return ("allow", "") or ("deny", reason); any error is an allow."""
    try:
        return _decide(payload)
    except Exception:  # noqa: BLE001 - a guard that crashes must never block work
        return ALLOW


def main() -> int:
    """Read the hook JSON on stdin, print a deny decision if one applies; always exit 0."""
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
        verdict, reason = decide(payload)
        if verdict == "deny":
            print(
                json.dumps(
                    {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": reason,
                        }
                    }
                )
            )
    except Exception:  # noqa: BLE001 - nothing here may produce a traceback or exit code
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
