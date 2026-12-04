"""Tests for gate check 3: existing tests are not weakened."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import commit, git, make_repo, run_cli, write_spec

from sddcheck import (  # noqa: E402
    SddError,
    check_branch,
    check_history,
    load_config,
    load_spec,
)


class IntegrityBase(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = make_repo(Path(t.name) / "r")
        self.cfg = load_config(self.repo)
        self.start = git(self.repo, "rev-parse", "HEAD")

    def branch(self, role, head="HEAD"):
        return check_branch(self.repo, self.cfg, role, self.start, head)

    def spec(self, changes):
        write_spec(self.repo, "f", changes=changes)
        return load_spec(self.repo, "f")


class BranchTests(IntegrityBase):
    def test_implementer_may_add_but_not_edit(self):
        commit(self.repo, "feat(f): x", {"src/app.py": "x=2\n", "tests/test_new.py": "pass\n"})
        self.assertEqual(self.branch("implementer"), [])
        commit(self.repo, "feat(f): y", {"tests/test_app.py": "weakened\n"})
        self.assertEqual(self.branch("implementer"), ["tests/test_app.py"])

    def test_implementer_test_may_not_name_a_criterion(self):
        # Only the test writer's tests may cover a criterion (design anti-goal 1).
        commit(self.repo, "feat(f): x", {"tests/test_impl.py": "# AC-f-1\npass\n"})
        self.assertEqual(
            self.branch("implementer"),
            ["tests/test_impl.py names an acceptance criterion (only the test writer's tests may)"],
        )

    def test_implementer_test_without_token_is_fine(self):
        # Near-misses on the token's boundary rule are not tokens either.
        commit(self.repo, "feat(f): x", {"tests/test_impl.py": "# XAC-f-1 AC-f-1x\npass\n"})
        self.assertEqual(self.branch("implementer"), [])

    def test_test_writer_may_name_a_criterion(self):
        commit(self.repo, "test(f): x", {"tests/test_impl.py": "# AC-f-1\npass\n"})
        self.assertEqual(self.branch("test-writer"), [])

    def test_rename_counts(self):
        git(self.repo, "mv", "tests/test_app.py", "tests/test_old.py")
        git(self.repo, "commit", "-q", "-m", "feat(f): rename")
        self.assertEqual(self.branch("implementer"), ["tests/test_app.py"])

    def test_delete_counts(self):
        commit(self.repo, "feat(f): rm", {"tests/test_app.py": None})
        self.assertEqual(self.branch("implementer"), ["tests/test_app.py"])

    def test_test_writer_may_not_touch_source(self):
        commit(self.repo, "test(f): x", {"tests/test_new.py": "pass\n", "src/app.py": "x=3\n"})
        self.assertEqual(self.branch("test-writer"), ["src/app.py"])

    def test_branch_must_descend_from_start(self):
        # `old` leaves the initial commit; `main` has moved on, so main's tip is
        # not an ancestor of `old`.
        git(self.repo, "branch", "old", self.start)
        later = commit(self.repo, "feat(f): a", {"src/app.py": "x=2\n"})
        git(self.repo, "checkout", "-q", "old")
        commit(self.repo, "feat(f): b", {"src/b.py": "y\n"})
        for role in ("implementer", "test-writer"):
            self.assertEqual(
                check_branch(self.repo, self.cfg, role, later, "old"),
                [f"old does not descend from {later}"],
            )

    def test_unknown_ref_or_role_raises(self):
        with self.assertRaises(SddError):
            check_branch(self.repo, self.cfg, "implementer", "nope", "HEAD")
        with self.assertRaises(SddError):
            check_branch(self.repo, self.cfg, "implementer", self.start, "nope")
        with self.assertRaises(SddError):
            check_branch(self.repo, self.cfg, "reviewer", self.start, "HEAD")

    def test_cli(self):
        commit(self.repo, "feat(f): y", {"tests/test_app.py": "weakened\n"})
        base = ["--root", self.repo, "test-integrity", "--start", self.start, "--head", "HEAD"]
        r = run_cli(*base, "--role", "implementer")
        self.assertEqual((r.returncode, r.stdout), (1, "tests/test_app.py\n"))
        r = run_cli(*base, "--role", "test-writer")
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        r = run_cli("--root", self.repo, "test-integrity", "--role", "implementer",
                    "--start", "nope", "--head", "HEAD")
        self.assertEqual(r.returncode, 2)


class HistoryTests(IntegrityBase):
    def history(self, changes):
        return check_history(self.repo, self.cfg, self.spec(changes), self.start, "HEAD")

    def test_non_test_commit_editing_a_run_test_is_a_violation(self):
        commit(self.repo, "test(f): add", {"tests/test_new.py": "a\n"})
        sha = commit(self.repo, "fix(f): tweak", {"tests/test_new.py": "b\n"})
        self.assertEqual(self.history("None."), ([f"{sha[:7]} tests/test_new.py"], []))

    def test_test_commit_on_base_test_needs_declared_change(self):
        sha = commit(self.repo, "test(f): update", {"tests/test_app.py": "new expectation\n"})
        line = f"{sha[:7]} tests/test_app.py"
        self.assertEqual(self.history("None."), ([line], []))
        self.assertEqual(self.history("- changes x"), ([], [line]))

    def test_test_commit_editing_its_own_new_test_is_fine(self):
        commit(self.repo, "test(f): add", {"tests/test_new.py": "a\n"})
        commit(self.repo, "test(f): fix", {"tests/test_new.py": "b\n"})
        self.assertEqual(self.history("None."), ([], []))

    def test_rename_is_a_violation_reported_by_old_path(self):
        git(self.repo, "mv", "tests/test_app.py", "tests/test_old.py")
        git(self.repo, "commit", "-q", "-m", "feat(f): rename")
        sha = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(self.history("None."), ([f"{sha[:7]} tests/test_app.py"], []))

    def test_non_test_commit_deleting_a_test_is_a_violation(self):
        sha = commit(self.repo, "fix(f): drop", {"tests/test_app.py": None})
        self.assertEqual(self.history("- changes x"), ([f"{sha[:7]} tests/test_app.py"], []))

    def test_test_commit_renaming_a_base_test_needs_declared_change(self):
        git(self.repo, "mv", "tests/test_app.py", "tests/test_moved.py")
        git(self.repo, "commit", "-q", "-m", "test(f): move")
        line = f"{git(self.repo, 'rev-parse', 'HEAD')[:7]} tests/test_app.py"
        self.assertEqual(self.history("None."), ([line], []))
        self.assertEqual(self.history("- changes x"), ([], [line]))

    def _side_and_main(self):
        """Branch `side` adds a test file; main edits source; leave main checked out."""
        git(self.repo, "checkout", "-q", "-b", "side")
        commit(self.repo, "test(f): add", {"tests/test_side.py": "a\n"})
        git(self.repo, "checkout", "-q", "main")
        commit(self.repo, "feat(f): src", {"src/app.py": "x=2\n"})

    def test_clean_merge_adds_no_violation(self):
        self._side_and_main()
        git(self.repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
        self.assertEqual(self.history("None."), ([], []))

    def test_test_edited_inside_a_merge_commit_is_a_violation(self):
        self._side_and_main()
        git(self.repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        (self.repo / "tests/test_app.py").write_text("weakened in the merge\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "Merge side")
        sha = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(
            self.history("- changes x"),
            ([f"{sha[:7]} tests/test_app.py (changed in merge)"], []),
        )

    def test_head_must_descend_from_base(self):
        git(self.repo, "branch", "old", self.start)
        later = commit(self.repo, "feat(f): a", {"src/app.py": "x=2\n"})
        git(self.repo, "checkout", "-q", "old")
        commit(self.repo, "feat(f): b", {"src/b.py": "y\n"})
        self.assertEqual(
            check_history(self.repo, self.cfg, self.spec("None."), later, "old"),
            (["old does not descend from " + later], []),
        )


if __name__ == "__main__":
    unittest.main()
