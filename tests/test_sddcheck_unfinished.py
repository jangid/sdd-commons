"""Tests for `sddcheck.py unfinished`: work a dead run left on the feature branch."""
import re
import tempfile
import unittest
from pathlib import Path

from tests.helpers import PLUGIN, commit, git, make_repo, run_cli, write_plan, write_spec

from sddcheck import classify_subject, find_unfinished  # noqa: E402


class ClassifyTests(unittest.TestCase):
    def test_every_commit_subject_the_build_instructs_is_classified(self):
        # Read the subjects from the files that instruct them, so a new subject added
        # to build.js or the build skill fails here until it is classified.
        js = (PLUGIN / "workflows/build.js").read_text()
        skill = (PLUGIN / "skills/build/SKILL.md").read_text()
        found = {
            re.sub(r"\$\{[^}]*\}", "C1", s.replace("${FEATURE}", "f"))
            # The subject ends at a quote or at the backslash of an escaped backtick.
            for s in re.findall(r"(?:chore|feat|fix|test)\(\$\{FEATURE\}\):[^`\"\n\\]*", js)
        } | {
            s.replace("<feature>", "f")
            for s in re.findall(r"(?:chore|feat|fix|test)\(<feature>\):[^`\"\n]*", skill)
        }
        expected = {
            "chore(f): plan": "boundary",
            "chore(f): amend plan for C1": "boundary",
            "chore(f): close C1": "boundary",
            "chore(f): re-plan": "boundary",
            "chore(f): merge C1 tests": "work",
            "chore(f): merge C1 implementation": "work",
            "feat(f):": "work",
            "fix(f):": "work",
            "test(f):": "work",
            # Made only in a finding runner's throwaway worktree: never on the branch.
            "chore(f): try C1 test": None,
            # The report commit, after the gate: not chunk work.
            "chore(f): gate": None,
        }
        self.assertEqual({s.strip() for s in found}, set(expected))
        for subject, kind in expected.items():
            self.assertEqual(classify_subject("f", subject), kind, subject)

    def test_another_features_bookkeeping_is_not_a_boundary(self):
        self.assertIsNone(classify_subject("f", "chore(g): close C1"))
        self.assertEqual(classify_subject("f", "feat(g): x"), "work")


class UnfinishedTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = make_repo(Path(t.name) / "r")
        self.base = git(self.repo, "rev-parse", "HEAD")
        write_spec(self.repo, "f")
        write_plan(self.repo, "f", chunks=2)
        self.plan = commit(self.repo, "chore(f): plan", {})

    def tick(self, n):
        """Tick the first `n` chunks and commit as the close of chunk C<n>."""
        write_plan(self.repo, "f", chunks=2, ticked=n)
        return commit(self.repo, f"chore(f): close C{n}", {})

    def merge_chunk(self, chunk):
        """Land a chunk's tests and implementation as the merge agent does."""
        for kind, subject in (("tests", "test(f): t"), ("impl", "feat(f): x")):
            git(self.repo, "checkout", "-q", "-b", f"{chunk}-{kind}")
            commit(self.repo, subject, {f"{'tests' if kind == 'tests' else 'src'}/{chunk}_{kind}.py": "x\n"})
            git(self.repo, "checkout", "-q", "main")
            git(self.repo, "merge", "-q", "--no-ff", "-m", f"chore(f): merge {chunk} {kind}", f"{chunk}-{kind}")

    def test_nothing_after_the_last_boundary_is_finished(self):
        self.assertIsNone(find_unfinished(self.repo, "f", self.base))
        self.merge_chunk("C1")
        self.tick(1)
        self.assertIsNone(find_unfinished(self.repo, "f", self.base))

    def test_merges_after_the_plan_commit_are_unfinished(self):
        self.merge_chunk("C1")
        boundary, later = find_unfinished(self.repo, "f", self.base)
        self.assertEqual(boundary, f"{self.plan} chore(f): plan")
        subjects = [line.split(" ", 1)[1] for line in later]
        self.assertEqual(sorted(subjects), sorted([
            "test(f): t", "chore(f): merge C1 tests", "feat(f): x", "chore(f): merge C1 impl",
        ]))

    def test_the_most_recent_boundary_is_used(self):
        self.merge_chunk("C1")
        close = self.tick(1)
        self.merge_chunk("C2")
        boundary, _ = find_unfinished(self.repo, "f", self.base)
        self.assertEqual(boundary, f"{close} chore(f): close C1")
        amended = commit(self.repo, "chore(f): amend plan for C2", {"docs/sdd/f/notes.md": "x\n"})
        self.assertIsNone(find_unfinished(self.repo, "f", self.base))
        commit(self.repo, "fix(f): y", {"src/y.py": "y\n"})
        self.assertEqual(find_unfinished(self.repo, "f", self.base)[0], f"{amended} chore(f): amend plan for C2")

    def test_a_fully_ticked_plan_or_no_plan_is_never_unfinished(self):
        self.merge_chunk("C1")
        self.tick(1)
        self.merge_chunk("C2")
        self.tick(2)
        commit(self.repo, "fix(f): review fix", {"src/z.py": "z\n"})
        self.assertIsNone(find_unfinished(self.repo, "f", self.base))
        commit(self.repo, "chore: drop plan", {"docs/sdd/f/plan.md": None})
        self.assertIsNone(find_unfinished(self.repo, "f", self.base))

    def test_commits_that_are_not_workflow_work_do_not_count(self):
        commit(self.repo, "chore(f): gate", {"docs/sdd/f/report.md": "x\n"})
        self.assertIsNone(find_unfinished(self.repo, "f", self.base))

    def test_cli(self):
        r = run_cli("--root", self.repo, "unfinished", "f", "--base", self.base)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.merge_chunk("C1")
        r = run_cli("--root", self.repo, "unfinished", "f", "--base", self.base)
        self.assertEqual(r.returncode, 1)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[0], f"boundary: {self.plan} chore(f): plan")
        self.assertEqual(len(lines), 6)
        self.assertEqual(lines[-1], f"reset with: git reset --hard {self.plan}")
        r = run_cli("--root", self.repo, "unfinished", "f", "--base", "nope")
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
