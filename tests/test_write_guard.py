"""Tests for the write-guard PreToolUse hook (plugins/sdd/hooks/write_guard.py)."""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import DEFAULT_CONFIG, commit, git, make_repo

HOOKS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "sdd" / "hooks"
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

import write_guard  # noqa: E402  (importable only after the path tweak above)
from write_guard import decide, role_of  # noqa: E402


def payload(repo, agent_type, path, key="file_path"):
    """Build a hook payload for an Edit by `agent_type` on `path` (repo-relative or absolute)."""
    target = path if os.path.isabs(str(path)) else str(Path(repo) / path)
    return {
        "tool_name": "Edit",
        "cwd": str(repo),
        "agent_type": agent_type,
        "tool_input": {key: target},
    }


class WriteGuardTest(unittest.TestCase):
    """Behaviour of role_of, decide and main."""

    def setUp(self):
        """Two scratch directories, removed on cleanup."""
        self._d1 = tempfile.TemporaryDirectory()
        self._d2 = tempfile.TemporaryDirectory()
        self.addCleanup(self._d1.cleanup)
        self.addCleanup(self._d2.cleanup)
        self.tmp = Path(self._d1.name) / "repo"
        self.tmp2 = Path(self._d2.name) / "bare"

    def test_role_of_matches_last_segment(self):
        self.assertEqual(role_of("sdd:implementer"), "implementer")
        self.assertEqual(role_of("implementer"), "implementer")
        self.assertEqual(role_of("sdd:test-writer"), "test-writer")
        self.assertIsNone(role_of("sdd:reviewer"))
        self.assertIsNone(role_of("workflow-subagent"))
        self.assertIsNone(role_of(None))
        self.assertIsNone(role_of(7))

    def test_allows_when_unrecognised(self):
        repo = make_repo(self.tmp)
        self.assertEqual(decide(payload(repo, None, "tests/test_app.py"))[0], "allow")
        self.assertEqual(decide(payload(repo, "sdd:reviewer", "tests/test_app.py"))[0], "allow")
        self.assertEqual(decide(payload(repo, "workflow-subagent", "tests/test_app.py"))[0], "allow")
        bare = make_repo(self.tmp2, config=None)
        self.assertEqual(decide(payload(bare, "sdd:test-writer", "src/app.py"))[0], "allow")
        self.assertEqual(
            decide(
                {
                    "tool_name": "Edit",
                    "cwd": str(repo),
                    "agent_type": "sdd:implementer",
                    "tool_input": {"file_path": "/elsewhere/tests/x.py"},
                }
            )[0],
            "allow",
        )
        self.assertEqual(decide({})[0], "allow")

    def test_allows_when_cwd_is_not_a_repository(self):
        plain = Path(self._d2.name) / "plain"
        plain.mkdir()
        self.assertEqual(decide(payload(plain, "sdd:test-writer", "src/app.py"))[0], "allow")

    def test_allows_when_config_is_unreadable(self):
        repo = make_repo(self.tmp)
        (repo / ".sdd" / "config.toml").write_text("this is = not [valid toml")
        self.assertEqual(decide(payload(repo, "sdd:test-writer", "src/app.py"))[0], "allow")

    def test_test_writer_confined_to_test_globs(self):
        repo = make_repo(self.tmp)
        self.assertEqual(decide(payload(repo, "sdd:test-writer", "tests/test_new.py"))[0], "allow")
        verdict, reason = decide(payload(repo, "sdd:test-writer", "src/app.py"))
        self.assertEqual(verdict, "deny")
        self.assertEqual(reason, "test-writer may write only under: tests/**")

    def test_notebook_path_is_honoured(self):
        repo = make_repo(self.tmp)
        pl = payload(repo, "sdd:test-writer", "src/n.ipynb", key="notebook_path")
        self.assertEqual(decide(pl)[0], "deny")

    def test_relative_file_path_resolves_against_cwd(self):
        repo = make_repo(self.tmp)
        pl = {
            "cwd": str(repo),
            "agent_type": "sdd:test-writer",
            "tool_input": {"file_path": "src/app.py"},
        }
        self.assertEqual(decide(pl)[0], "deny")

    def test_implementer_cannot_change_existing_test(self):
        repo = make_repo(self.tmp)
        verdict, reason = decide(payload(repo, "sdd:implementer", "tests/test_app.py"))
        self.assertEqual(verdict, "deny")
        self.assertEqual(
            reason, "implementer may add test files but not change existing ones: tests/test_app.py"
        )
        self.assertEqual(decide(payload(repo, "sdd:implementer", "tests/test_brand_new.py"))[0], "allow")
        self.assertEqual(decide(payload(repo, "sdd:implementer", "src/app.py"))[0], "allow")

    def test_implementer_may_edit_a_test_it_added_in_this_worktree(self):
        """Also measures that refs/worktree/* is private to each worktree."""
        repo = make_repo(self.tmp)
        wt = Path(self._d2.name) / "wt"
        git(repo, "worktree", "add", "-q", "-b", "agent", str(wt))
        git(wt, "update-ref", "refs/worktree/sdd-start", "HEAD")
        commit(wt, "test(x): add", {"tests/test_mine.py": "def test_mine():\n    pass\n"})
        self.assertEqual(decide(payload(wt, "sdd:implementer", "tests/test_mine.py"))[0], "allow")
        self.assertEqual(decide(payload(wt, "sdd:implementer", "tests/test_app.py"))[0], "deny")
        # The start ref set in the worktree must not be visible from the main checkout.
        probe = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", "refs/worktree/sdd-start"],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(probe.returncode, 0)
        self.assertEqual(probe.stdout.strip(), "")

    def test_without_start_ref_head_is_the_start(self):
        """No refs/worktree/sdd-start: a test file already committed counts as existing."""
        repo = make_repo(self.tmp)
        commit(repo, "test(x): add", {"tests/test_mine.py": "def test_mine():\n    pass\n"})
        self.assertEqual(decide(payload(repo, "sdd:implementer", "tests/test_mine.py"))[0], "deny")

    def test_implementer_may_edit_its_own_test_from_an_earlier_job(self):
        """With refs/worktree/sdd-base: a test added after the base by an implementer
        commit, and never touched by a test( commit, stays the implementer's."""
        repo = make_repo(self.tmp)
        base = git(repo, "rev-parse", "HEAD")
        commit(repo, "feat(f): add", {"tests/test_impl.py": "a\n"})
        commit(repo, "feat(f): add more", {"tests/test_shared.py": "a\n"})
        commit(repo, "test(f): extend", {"tests/test_shared.py": "a\nb\n"})
        wt = Path(self._d2.name) / "wt"
        git(repo, "worktree", "add", "-q", "-b", "agent", str(wt))
        git(wt, "update-ref", "refs/worktree/sdd-start", "HEAD")
        # No base ref yet: everything at the start commit is protected, as before.
        self.assertEqual(decide(payload(wt, "sdd:implementer", "tests/test_impl.py"))[0], "deny")
        git(wt, "update-ref", "refs/worktree/sdd-base", base)
        self.assertEqual(decide(payload(wt, "sdd:implementer", "tests/test_impl.py"))[0], "allow")
        self.assertEqual(decide(payload(wt, "sdd:implementer", "tests/test_shared.py"))[0], "deny")
        self.assertEqual(decide(payload(wt, "sdd:implementer", "tests/test_app.py"))[0], "deny")

    def test_implementer_may_not_write_sdd_state(self):
        repo = make_repo(self.tmp)
        for rel in ("docs/sdd/f/sabotage.json", "docs/sdd/f/plan.md", ".sdd/config.toml"):
            verdict, reason = decide(payload(repo, "sdd:implementer", rel))
            self.assertEqual(verdict, "deny", rel)
            self.assertEqual(reason, f"implementer may not change SDD state: {rel}")

    def test_both_roles_denied_the_specification_and_change_note(self):
        repo = make_repo(self.tmp)
        for role in ("sdd:implementer", "sdd:test-writer"):
            for rel in ("docs/sdd/spec/pricing.md", "docs/sdd/changes/c/change.md"):
                verdict, reason = decide(payload(repo, role, rel))
                self.assertEqual(verdict, "deny", (role, rel))
                self.assertIn("sdd:spec", reason)
                self.assertIn(rel, reason)

    def test_specification_rule_precedes_a_test_glob_covering_docs(self):
        """A test glob over docs/ must not let the test writer edit the specification."""
        repo = make_repo(
            self.tmp,
            config={**DEFAULT_CONFIG, "test_globs": ["tests/**", "docs/**"]},
        )
        for rel in ("docs/sdd/spec/pricing.md", "docs/sdd/changes/c/change.md"):
            self.assertEqual(decide(payload(repo, "sdd:test-writer", rel))[0], "deny", rel)
        # Unlisted docs still follow the test globs: the new rule is narrow.
        self.assertEqual(decide(payload(repo, "sdd:test-writer", "docs/notes.md"))[0], "allow")

    def test_other_change_files_keep_their_1x_verdicts(self):
        repo = make_repo(self.tmp)
        rel = "docs/sdd/changes/c/plan.md"
        self.assertEqual(
            decide(payload(repo, "sdd:implementer", rel)),
            ("deny", f"implementer may not change SDD state: {rel}"),
        )
        self.assertEqual(
            decide(payload(repo, "sdd:test-writer", rel)),
            ("deny", "test-writer may write only under: tests/**"),
        )
        # A deeper file named change.md is not a change note.
        deep = "docs/sdd/changes/c/sub/change.md"
        self.assertNotIn("sdd:spec", decide(payload(repo, "sdd:test-writer", deep))[1])

    def test_specification_paths_allowed_without_a_role_or_config(self):
        repo = make_repo(self.tmp)
        self.assertEqual(decide(payload(repo, None, "docs/sdd/spec/pricing.md"))[0], "allow")
        self.assertEqual(decide(payload(repo, "sdd:reviewer", "docs/sdd/changes/c/change.md"))[0], "allow")
        bare = make_repo(self.tmp2, config=None)
        self.assertEqual(decide(payload(bare, "sdd:implementer", "docs/sdd/spec/p.md"))[0], "allow")

    def test_symlinked_cwd_prefix_mismatch(self):
        """cwd reached through a symlink while file_path is the real path (macOS /private)."""
        repo = make_repo(self.tmp)
        link = Path(self._d2.name) / "link"
        link.symlink_to(repo)
        pl = {
            "cwd": str(link),
            "agent_type": "sdd:implementer",
            "tool_input": {"file_path": str(repo.resolve() / "tests" / "test_app.py")},
        }
        self.assertEqual(decide(pl)[0], "deny")
        pl["agent_type"] = "sdd:test-writer"
        pl["tool_input"] = {"file_path": str(link / "src" / "app.py")}
        self.assertEqual(decide(pl)[0], "deny")

    def test_exception_inside_decide_allows(self):
        original = write_guard._decide
        write_guard._decide = lambda p: 1 / 0
        try:
            self.assertEqual(decide({"agent_type": "sdd:implementer"}), ("allow", ""))
        finally:
            write_guard._decide = original

    def _run_main(self, stdin: str) -> subprocess.CompletedProcess:
        """Run the hook script as Claude Code would, feeding `stdin`."""
        return subprocess.run(
            [sys.executable, str(HOOKS_DIR / "write_guard.py")],
            input=stdin,
            capture_output=True,
            text=True,
        )

    def test_main_prints_deny_json_and_exits_zero(self):
        repo = make_repo(self.tmp)
        out = self._run_main(json.dumps(payload(repo, "sdd:test-writer", "src/app.py")))
        self.assertEqual(out.returncode, 0)
        spec = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(spec["hookEventName"], "PreToolUse")
        self.assertEqual(spec["permissionDecision"], "deny")
        self.assertIn("test-writer may write only under", spec["permissionDecisionReason"])

    def test_main_silent_on_allow(self):
        repo = make_repo(self.tmp)
        out = self._run_main(json.dumps(payload(repo, "sdd:test-writer", "tests/test_x.py")))
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_main_survives_garbage_stdin(self):
        for text in ("not json", "", "[1, 2]"):
            out = self._run_main(text)
            self.assertEqual((out.returncode, out.stdout), (0, ""), text)

    def test_main_survives_sddcheck_import_failure(self):
        """A copy of the hook with no tools/ beside it cannot import sddcheck: still exit 0, silent."""
        repo = make_repo(self.tmp)
        fake = Path(self._d2.name) / "plugin" / "hooks"
        fake.mkdir(parents=True)
        shutil.copy(HOOKS_DIR / "write_guard.py", fake / "write_guard.py")
        for agent in ("sdd:implementer", "sdd:test-writer", None):
            pl = payload(repo, agent, "tests/test_app.py" if agent != "sdd:test-writer" else "src/app.py")
            out = subprocess.run(
                [sys.executable, str(fake / "write_guard.py")],
                input=json.dumps(pl),
                capture_output=True,
                text=True,
            )
            self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""), agent)

    def test_source_parses_as_python_39_without_match(self):
        """Stock macOS python3 is 3.9: the file must keep to 3.9 grammar."""
        source = (HOOKS_DIR / "write_guard.py").read_text()
        tree = ast.parse(source, feature_version=(3, 9))
        self.assertFalse([n for n in ast.walk(tree) if type(n).__name__ == "Match"])

    def test_hooks_json_registers_one_pretooluse_entry(self):
        data = json.loads((HOOKS_DIR / "hooks.json").read_text())
        entries = data["hooks"]["PreToolUse"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["matcher"], "Write|Edit|NotebookEdit")
        self.assertEqual(
            entries[0]["hooks"][0]["command"],
            'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/write_guard.py"',
        )


if __name__ == "__main__":
    unittest.main()
