"""Tests for `sddcheck.py clear-worktrees`: removing what finished agents left behind."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import git, make_repo, run_cli

# The ref every sdd worktree agent writes first; only a worktree carrying it is cleared.
AGENT_REF = "refs/worktree/sdd-start"


def add_worktree(repo: Path, rel: str, marked: bool = True) -> Path:
    """Add a worktree at `repo/rel` on a branch of its own, as Claude Code does for an
    agent; `marked` writes the ref an sdd agent's first commands write."""
    path = repo / rel
    git(repo, "worktree", "add", "-q", "-b", "worktree-" + path.name, str(path))
    if marked:
        git(path, "update-ref", AGENT_REF, "HEAD")
    return path


class ClearWorktreesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Resolved: git prints real paths, and macOS temp directories sit behind a symlink.
        self.repo = make_repo(Path(tmp.name).resolve() / "repo")
        # Build output is ignored, as in a real project (info/exclude is shared by
        # every worktree and leaves the tree clean).
        with open(self.repo / ".git/info/exclude", "a") as fh:
            fh.write("build/\n.claude/worktrees/\n")

    def clear(self) -> dict[str, str]:
        """Run the subcommand; `{path: verdict}` from its output."""
        done = run_cli("--root", self.repo, "clear-worktrees")
        self.assertEqual(done.returncode, 0, done.stderr)
        return {line.split("\t")[1]: line.split("\t")[0] for line in done.stdout.splitlines()}

    def test_a_finished_agents_worktree_goes_with_its_build_output_and_its_branch_stays(self):
        wt = add_worktree(self.repo, ".claude/worktrees/wf_1-1")
        (wt / "src/app.py").write_text("def app():\n    return 2\n")
        git(wt, "commit", "-q", "-am", "feat(c): change")
        published = git(wt, "rev-parse", "HEAD")
        (wt / "build").mkdir()
        (wt / "build/out.bin").write_text("x" * 1000)

        self.assertEqual(self.clear(), {str(wt): "removed"})
        self.assertFalse(wt.exists())
        # The commit the agent made is still reachable from its branch.
        self.assertEqual(git(self.repo, "rev-parse", "worktree-wf_1-1"), published)

    def test_a_worktree_with_a_modified_or_an_untracked_file_is_kept_and_says_why(self):
        modified = add_worktree(self.repo, ".claude/worktrees/wf_1-1")
        (modified / "src/app.py").write_text("def app():\n    return 3\n")
        untracked = add_worktree(self.repo, ".claude/worktrees/wf_1-2")
        (untracked / "notes.txt").write_text("not committed\n")

        done = run_cli("--root", self.repo, "clear-worktrees")
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = sorted(done.stdout.splitlines())
        self.assertEqual(len(lines), 2)
        for line, wt in zip(lines, (modified, untracked)):
            verdict, path, reason = line.split("\t")
            self.assertEqual((verdict, path), ("kept", str(wt)))
            self.assertTrue(reason)
            self.assertTrue(wt.exists())

    def test_a_worktree_no_sdd_agent_marked_is_not_touched(self):
        own = add_worktree(self.repo, ".claude/worktrees/mine", marked=False)
        self.assertEqual(self.clear(), {})
        self.assertTrue(own.exists())

    def test_a_marked_worktree_outside_the_agents_directory_is_not_touched(self):
        elsewhere = add_worktree(self.repo, "elsewhere/wf_1-1")
        self.assertEqual(self.clear(), {})
        self.assertTrue(elsewhere.exists())

    def test_it_runs_without_a_marker_or_a_config_as_during_a_migration(self):
        (self.repo / "docs/.sdd-version").unlink()
        (self.repo / ".sdd/config.toml").unlink()
        wt = add_worktree(self.repo, ".claude/worktrees/wf_1-1")
        self.assertEqual(self.clear(), {str(wt): "removed"})

    def test_it_refuses_a_directory_that_is_not_the_repository_root(self):
        done = run_cli("--root", self.repo / "src", "clear-worktrees")
        self.assertEqual(done.returncode, 2)


if __name__ == "__main__":
    unittest.main()
