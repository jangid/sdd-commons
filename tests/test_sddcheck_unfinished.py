"""Tests for `sddcheck.py unfinished`: work a dead run left on the change's branch."""
import re
import tempfile
import unittest
from pathlib import Path

from tests.helpers import (
    PLUGIN, approve, commit, git, make_repo, run_cli, write_area, write_change, write_plan,
)

from sddcheck import classify_subject, find_unfinished  # noqa: E402

# The placeholder a workflow or skill writes for the change's name, in the form each
# file uses (the 1.x name `feature`, or `change`), so the test reads either.
JS_NAME = r"\$\{(?:FEATURE|CHANGE)\}"
SKILL_NAME = r"<(?:feature|change)>"


class ClassifyTests(unittest.TestCase):
    def test_every_commit_subject_the_build_instructs_is_classified(self):
        # Read the subjects from the files that instruct them, so a new subject added
        # to build.js or the build skill fails here until it is classified.
        js = (PLUGIN / "workflows/build.js").read_text()
        skill = (PLUGIN / "skills/build/SKILL.md").read_text()
        found = {
            re.sub(r"\$\{[^}]*\}", "C1", re.sub(JS_NAME, "f", s))
            # The subject ends at a quote or at the backslash of an escaped backtick.
            for s in re.findall(rf"(?:chore|feat|fix|test)\({JS_NAME}\):[^`\"\n\\]*", js)
        } | {
            re.sub(SKILL_NAME, "f", s)
            for s in re.findall(rf"(?:chore|feat|fix|test)\({SKILL_NAME}\):[^`\"\n]*", skill)
        }
        expected = {
            "chore(f): plan": "boundary",
            "chore(f): amend plan for C1": "boundary",
            # The additive amendment's commit (plan-amend or record-amend).
            "chore(f): amend plan": "boundary",
            # The record of re-classified sabotage entries (record-ledger).
            "chore(f): reclassify sabotage entries": "boundary",
            # The end of a landed review finding (land:<id>).
            "chore(f): land review finding C1": "boundary",
            "chore(f): close C1": "boundary",
            "chore(f): re-plan": "boundary",
            "chore(f): merge C1 tests": "work",
            "chore(f): merge C1 implementation": "work",
            # Agents commit these in their own worktrees; they reach the change's
            # branch only through a `chore(f): merge` commit, so on the first-parent
            # line a commit with one of these subjects is the operator's own.
            "feat(f):": None,
            "fix(f):": None,
            "test(f):": None,
            # Made only in a finding runner's throwaway worktree: never on the branch.
            "chore(f): try C1 test": None,
            # The report commit, after the gate: not chunk work.
            "chore(f): gate": None,
        }
        self.assertEqual({s.strip() for s in found}, set(expected))
        for subject, kind in expected.items():
            self.assertEqual(classify_subject("f", subject), kind, subject)

    def test_another_changes_bookkeeping_is_neither(self):
        self.assertIsNone(classify_subject("f", "chore(g): close C1"))
        self.assertIsNone(classify_subject("f", "chore(g): merge C1 tests"))
        self.assertIsNone(classify_subject("f", "chore(g): amend plan"))

    def test_the_runs_spec_commits_are_neither(self):
        # sdd:run commits a draft before a pause and the draft after its cold check,
        # both before any plan exists: neither is chunk work nor a boundary.
        for subject in ("docs(f): draft", "docs(f): cold check", "docs(f): approve"):
            self.assertIsNone(classify_subject("f", subject), subject)

    def test_every_commit_subject_the_backfill_instructs_is_classified(self):
        # The migration's change is named `backfill` literally. Every normal ending of a
        # backfill run (the plan commit, the last close, an amend plan) must be a
        # boundary, or `unfinished` would report a finished backfill as a dead run.
        js = (PLUGIN / "workflows/backfill.js").read_text()
        skills = "".join(
            (PLUGIN / f"skills/{name}/SKILL.md").read_text() for name in ("migrate", "backfill")
        )
        found = {
            # The change first, then any other placeholder (`${area.chunk}`, `C<n>`).
            re.sub(r"\$\{[^}]*\}|C<n>", "C1", s.replace("${CHANGE}", "backfill")).strip()
            for s in re.findall(
                r"(?:chore|test|docs)\((?:\$\{CHANGE\}|backfill)\):[^`\"\n\\]*", js + skills
            )
        }
        expected = {
            "chore(backfill): plan": "boundary",
            "chore(backfill): close C1": "boundary",
            "chore(backfill): amend plan": "boundary",
            "chore(backfill): merge C1 tests": "work",
            # Made in the test writer's worktree; on the branch only through a merge.
            "test(backfill):": None,
            # The skills' own commits: the approval and the report.
            "docs(backfill): approve": None,
            "chore(backfill): gate": None,
            # The operator's ledger edit, outside any run: neither a boundary (it must
            # not hide a dead run's merges before it) nor workflow work.
            "chore(backfill): settle sabotage entries": None,
        }
        self.assertEqual(found, set(expected))
        for subject, kind in expected.items():
            self.assertEqual(classify_subject("backfill", subject), kind, subject)


class UnfinishedTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = make_repo(Path(t.name) / "r")
        # One commit before the base, so `unfinished` has an ancestor to search back to.
        self.base = commit(self.repo, "chore: start", {"start.txt": "x\n"})
        write_area(self.repo, "p", {1: "one", 2: "two"})
        write_change(self.repo, "c", base=self.base)
        approve(self.repo, "c")
        write_plan(self.repo, "c", chunks=2)
        self.plan = commit(self.repo, "chore(c): plan", {})

    def tick(self, n):
        """Tick the first `n` chunks and commit as the close of chunk C<n>."""
        write_plan(self.repo, "c", chunks=2, ticked=n)
        return commit(self.repo, f"chore(c): close C{n}", {})

    def merge_chunk(self, chunk):
        """Land a chunk's tests and implementation as the merge agent does."""
        for kind, subject in (("tests", "test(c): t"), ("impl", "feat(c): x")):
            git(self.repo, "checkout", "-q", "-b", f"{chunk}-{kind}")
            folder = "tests" if kind == "tests" else "src"
            commit(self.repo, subject, {f"{folder}/{chunk}_{kind}.py": "x\n"})
            git(self.repo, "checkout", "-q", "main")
            git(self.repo, "merge", "-q", "--no-ff", "-m", f"chore(c): merge {chunk} {kind}", f"{chunk}-{kind}")

    def test_nothing_after_the_last_boundary_is_finished(self):
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))
        self.merge_chunk("C1")
        self.tick(1)
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))

    def test_a_dead_runs_merges_after_the_boundary_are_unfinished(self):
        self.merge_chunk("C1")
        boundary, merges, operator = find_unfinished(self.repo, "c", self.base)
        self.assertEqual(boundary, f"{self.plan} chore(c): plan")
        # First parent only: the agents' own commits come in through the merges.
        self.assertEqual(
            [line.split(" ", 1)[1] for line in merges],
            ["chore(c): merge C1 tests", "chore(c): merge C1 impl"],
        )
        self.assertEqual(operator, [])

    def test_the_operators_own_commit_after_a_close_is_never_a_refusal(self):
        # The survivor route: the operator commits a catching test after C1 closed,
        # with C2 still unticked. A re-run must not be refused, nor told to reset.
        self.merge_chunk("C1")
        self.tick(1)
        commit(self.repo, "test(c): catch C1-2", {"tests/test_catch.py": "x\n"})
        commit(self.repo, "fix(c): by hand", {"src/hand.py": "x\n"})
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))

    def test_operator_commits_beside_a_dead_run_are_listed_apart(self):
        self.merge_chunk("C1")
        close = self.tick(1)
        mine = commit(self.repo, "test(c): catch C1-2", {"tests/test_catch.py": "x\n"})
        self.merge_chunk("C2")
        boundary, merges, operator = find_unfinished(self.repo, "c", self.base)
        self.assertEqual(boundary, f"{close} chore(c): close C1")
        self.assertEqual(len(merges), 2)
        self.assertEqual(operator, [f"{mine} test(c): catch C1-2"])

    def test_a_merge_of_the_default_branch_is_not_a_refusal(self):
        self.merge_chunk("C1")
        self.tick(1)
        git(self.repo, "checkout", "-q", "-b", "upstream", self.base)
        commit(self.repo, "feat(other): elsewhere", {"src/other.py": "x\n"})
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "Merge branch 'upstream'", "upstream")
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))

    def test_amend_plan_commit_is_a_boundary_for_unfinished(self):
        # An additive amendment appends chunks and commits `chore(<c>): amend plan`;
        # a run that dies after it must reset to it, not to the plan before.
        self.assertEqual(classify_subject("c", "chore(c): amend plan"), "boundary")
        self.merge_chunk("C1")
        self.assertEqual(find_unfinished(self.repo, "c", self.base)[0], f"{self.plan} chore(c): plan")
        amended = commit(self.repo, "chore(c): amend plan", {"docs/sdd/changes/c/notes.md": "x\n"})
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))
        self.merge_chunk("C3")
        self.assertEqual(
            find_unfinished(self.repo, "c", self.base)[0], f"{amended} chore(c): amend plan"
        )

    def test_the_most_recent_boundary_is_used(self):
        self.merge_chunk("C1")
        close = self.tick(1)
        self.merge_chunk("C2")
        self.assertEqual(find_unfinished(self.repo, "c", self.base)[0], f"{close} chore(c): close C1")
        amended = commit(self.repo, "chore(c): amend plan for C2", {"docs/sdd/changes/c/notes.md": "x\n"})
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))
        self.merge_chunk("C2b")
        self.assertEqual(
            find_unfinished(self.repo, "c", self.base)[0], f"{amended} chore(c): amend plan for C2"
        )

    def finish(self):
        """Land and close both chunks, as a run that reached the review does."""
        self.merge_chunk("C1")
        self.tick(1)
        self.merge_chunk("C2")
        return self.tick(2)

    def test_a_completed_build_reports_nothing(self):
        # Every way a normal run ends is a boundary: the last close, the record of a
        # re-classification, and each landed review finding.
        self.finish()
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))
        self.merge_chunk("C1k")  # a re-classified entry's kill merge
        commit(self.repo, "chore(c): reclassify sabotage entries", {"docs/sdd/changes/c/n1.md": "x\n"})
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))
        self.merge_chunk("R1-1")  # a review finding's suite merges
        commit(self.repo, "chore(c): land review finding R1-1", {"docs/sdd/changes/c/n2.md": "x\n"})
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))

    def test_a_dead_re_classification_on_a_ticked_plan_is_unfinished(self):
        # A run that died after a re-classified entry's kill merge and before
        # `record-ledger`: every chunk is ticked, and its merges are still dead work.
        close = self.finish()
        self.merge_chunk("C1k")
        boundary, merges, operator = find_unfinished(self.repo, "c", self.base)
        self.assertEqual(boundary, f"{close} chore(c): close C2")
        self.assertEqual(
            [line.split(" ", 1)[1] for line in merges],
            ["chore(c): merge C1k tests", "chore(c): merge C1k impl"],
        )
        self.assertEqual(operator, [])

    def test_a_dead_review_landing_is_unfinished(self):
        self.finish()
        landed = commit(self.repo, "chore(c): land review finding R1-1", {"docs/sdd/changes/c/n.md": "x\n"})
        self.merge_chunk("R1-2")
        boundary, merges, _ = find_unfinished(self.repo, "c", self.base)
        self.assertEqual(boundary, f"{landed} chore(c): land review finding R1-1")
        self.assertEqual(len(merges), 2)

    def test_operator_commits_after_a_finished_build_are_never_a_refusal(self):
        self.finish()
        commit(self.repo, "test(c): catch C1-2", {"tests/test_catch.py": "x\n"})
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))

    def test_no_plan_is_never_unfinished(self):
        self.merge_chunk("C1")
        commit(self.repo, "chore: drop plan", {"docs/sdd/changes/c/plan.md": None})
        self.assertIsNone(find_unfinished(self.repo, "c", self.base))

    def test_cli(self):
        r = run_cli("--root", self.repo, "unfinished", "c", "--base", self.base)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.merge_chunk("C1")
        mine = commit(self.repo, "docs(c): note", {"notes.md": "x\n"})
        # Without --base the note's `base:` is used.
        for extra in ([], ["--base", self.base]):
            r = run_cli("--root", self.repo, "unfinished", "c", *extra)
            self.assertEqual(r.returncode, 1, extra)
            lines = r.stdout.splitlines()
            self.assertEqual(lines[0], f"boundary: {self.plan} chore(c): plan")
            self.assertTrue(lines[1].endswith("chore(c): merge C1 tests"))
            self.assertTrue(lines[2].endswith("chore(c): merge C1 impl"))
            self.assertIn("discard", lines[3])
            self.assertIn("cherry-pick", lines[3])
            self.assertEqual(lines[4], f"{mine} docs(c): note")
            self.assertEqual(lines[-1], f"reset with: git reset --hard {self.plan}")
        r = run_cli("--root", self.repo, "unfinished", "c", "--base", "nope")
        self.assertEqual(r.returncode, 2)

    def test_a_later_base_is_refused_and_an_earlier_one_accepted(self):
        self.merge_chunk("C1")
        # From after the plan commit, the boundary would be out of sight.
        r = run_cli("--root", self.repo, "unfinished", "c", "--base", self.plan)
        self.assertEqual(r.returncode, 2)
        self.assertIn(f"--base must name the note's base {self.base} or an ancestor", r.stderr)
        self.assertEqual(r.stdout, "")
        # The base itself by another name, and its ancestor (the search only goes
        # further back), are accepted.
        git(self.repo, "branch", "start", self.base)
        for base in ("start", f"{self.base}^"):
            r = run_cli("--root", self.repo, "unfinished", "c", "--base", base)
            self.assertEqual(r.returncode, 1, base + r.stderr)
            self.assertIn(f"reset with: git reset --hard {self.plan}", r.stdout)


if __name__ == "__main__":
    unittest.main()
