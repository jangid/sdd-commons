"""Tests for gate check 3: an existing test changes only as the change's delta licenses."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import approve, commit, git, make_repo, write_area, write_change

from sddcheck import (  # noqa: E402
    SddError,
    _is_annotation,
    annotation_only,
    check_branch,
    check_history,
    compute_delta,
    licensed_ids,
    load_change,
    load_config,
)

# The two criteria of area `p` at the base, and the base's two test files naming them.
CRITERIA = {1: "An empty cart totals 0.", 2: "A cart of [1, 2] totals 3."}
BASE_TESTS = {
    "tests/test_one.py": "# AC-p-1\ndef test_one():\n    assert total([]) == 0\n",
    "tests/test_two.py": "# AC-p-2\ndef test_two():\n    assert total([1, 2]) == 3\n",
}


class IntegrityBase(unittest.TestCase):
    """A repository whose base holds area `p` (AC-p-1, AC-p-2), a test naming each and
    `tests/test_app.py`, which names no criterion."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = make_repo(Path(t.name) / "r")
        self.cfg = load_config(self.repo)
        write_area(self.repo, "p", CRITERIA)
        self.base = commit(self.repo, "docs: specify p", BASE_TESTS)

    def change(self, name="c", modify=(), remove=(), add=(), defects=(), other_tests=()):
        """Write and approve change `name` against the base; return its loaded note.

        `modify` rewrites those criteria's text, `remove` drops them, `add` adds new
        ones (numbered from `next`); the change note lists `defects` and `other_tests`.
        """
        criteria = {n: t for n, t in CRITERIA.items() if n not in remove}
        for n in modify:
            criteria[n] = criteria[n] + " Now it differs."
        nxt = max(CRITERIA) + 1
        for n in add:
            criteria[n] = f"Criterion {n} holds."
            nxt = max(nxt, n + 1)
        write_area(self.repo, "p", criteria, next=nxt)
        write_change(
            self.repo, name, base=self.base, defects=list(defects), other_tests=list(other_tests)
        )
        self.approved = approve(self.repo, name)
        return load_change(self.repo, name)

    def history(self, change):
        return check_history(self.repo, self.cfg, change, self.base, "HEAD")

    def reset(self):
        """Throw away every commit after the approval, so a test can try another variant."""
        git(self.repo, "reset", "-q", "--hard", self.approved)


class LicenceTests(IntegrityBase):
    def test_licensed_ids_are_modified_removed_and_defects(self):
        change = self.change(modify=[1], remove=[2], add=[3])
        delta = compute_delta(self.repo, self.base, "HEAD")
        self.assertEqual(licensed_ids(delta, change), {"AC-p-1", "AC-p-2"})  # not AC-p-3
        git(self.repo, "reset", "-q", "--hard", self.base)
        change = self.change(name="d", defects=["AC-p-2: [1, 2] totals 4, expected 3"])
        delta = compute_delta(self.repo, self.base, "HEAD")
        self.assertEqual(licensed_ids(delta, change), {"AC-p-2"})

    def test_test_naming_a_modified_criterion_may_change(self):
        change = self.change(modify=[1])
        commit(self.repo, "test(c): new expectation", {"tests/test_one.py": "# AC-p-1\nchanged\n"})
        self.assertEqual(self.history(change), [])

    def test_test_naming_only_untouched_criteria_may_not_change(self):
        change = self.change(modify=[1])
        sha = commit(self.repo, "test(c): weaken", {"tests/test_two.py": "# AC-p-2\npass\n"})
        found = self.history(change)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith(f"{sha[:7]} tests/test_two.py "), found)

    def test_test_naming_a_removed_criterion_may_change(self):
        change = self.change(remove=[2])
        commit(self.repo, "test(c): drop", {"tests/test_two.py": None})
        self.assertEqual(self.history(change), [])

    def test_defect_licenses_the_tests_of_its_criterion(self):
        change = self.change(defects=["AC-p-2: [1, 2] totals 4, expected 3"])
        commit(self.repo, "test(c): pin it", {"tests/test_two.py": "# AC-p-2\nstrict\n"})
        self.assertEqual(self.history(change), [])
        sha = commit(self.repo, "test(c): other", {"tests/test_one.py": "# AC-p-1\nloose\n"})
        found = self.history(change)
        self.assertEqual([f.split(" (")[0] for f in found], [f"{sha[:7]} tests/test_one.py"])

    def test_other_tests_section_licenses_a_listed_path_only(self):
        change = self.change(modify=[1], other_tests=["`tests/test_app.py`"])
        commit(self.repo, "test(c): app", {"tests/test_app.py": "def test_app():\n    pass\n"})
        self.assertEqual(self.history(change), [])
        sha = commit(self.repo, "test(c): two", {"tests/test_two.py": "# AC-p-2\npass\n"})
        found = self.history(change)
        self.assertEqual([f.split(" (")[0] for f in found], [f"{sha[:7]} tests/test_two.py"])

    def test_licence_is_read_at_the_base_not_at_head(self):
        # Adding a licensed token to an unlicensed test first does not license it later.
        change = self.change(modify=[1])
        first = commit(self.repo, "test(c): tag", {"tests/test_two.py": "# AC-p-1 AC-p-2\nx\n"})
        second = commit(self.repo, "test(c): weaken", {"tests/test_two.py": "# AC-p-1\npass\n"})
        found = self.history(change)
        self.assertEqual(
            [f.split(" (")[0] for f in found],
            [f"{first[:7]} tests/test_two.py", f"{second[:7]} tests/test_two.py"],
        )

    def test_rename_and_delete_count(self):
        change = self.change(modify=[1])
        git(self.repo, "mv", "tests/test_two.py", "tests/test_moved.py")
        git(self.repo, "commit", "-q", "-m", "test(c): move")
        moved = git(self.repo, "rev-parse", "HEAD")
        dropped = commit(self.repo, "test(c): drop", {"tests/test_app.py": None})
        found = self.history(change)
        self.assertEqual(
            [f.split(" (")[0] for f in found],
            [f"{moved[:7]} tests/test_two.py", f"{dropped[:7]} tests/test_app.py"],
        )
        # The licensed file may be renamed and deleted.
        self.reset()
        git(self.repo, "mv", "tests/test_one.py", "tests/test_first.py")
        git(self.repo, "commit", "-q", "-m", "test(c): move")
        commit(self.repo, "test(c): drop", {"tests/test_first.py": None})
        self.assertEqual(self.history(change), [])

    def test_implementer_commit_never_licensed(self):
        change = self.change(modify=[1], other_tests=["tests/test_app.py"])
        for subject, rel in [
            ("feat(c): adjust", "tests/test_one.py"),
            ("fix(c): adjust", "tests/test_app.py"),
            # Another change's test writer is not this change's.
            ("test(other): adjust", "tests/test_one.py"),
            ("test: adjust", "tests/test_one.py"),
        ]:
            with self.subTest(subject=subject):
                self.reset()
                sha = commit(self.repo, subject, {rel: "weak\n"})
                found = self.history(change)
                self.assertEqual([f.split(" (")[0] for f in found], [f"{sha[:7]} {rel}"])

    def test_backfill_annotation_must_be_comment_only(self):
        original = (self.repo / "tests/test_app.py").read_text()
        ok = original + "    # AC-p-1\n"  # an added comment line
        bad1 = original + "    assert total == 0  # AC-p-1\n"  # code with a trailing token
        bad2 = "def test_app():\n    # AC-p-1\n"  # deletes the assertion line
        change = self.change(name="backfill", add=[3])
        cases = [
            ("test(backfill): annotate", ok, False),
            ("test(backfill): annotate", bad1, True),
            ("test(backfill): annotate", bad2, True),
            ("feat(backfill): annotate", ok, True),  # the subject is part of the licence
        ]
        for subject, text, flagged in cases:
            with self.subTest(text=text, subject=subject):
                self.reset()
                commit(self.repo, subject, {"tests/test_app.py": text})
                self.assertEqual(bool(self.history(change)), flagged)
        # Any other change: the same comment-only edit is not licensed.
        git(self.repo, "reset", "-q", "--hard", self.base)
        other = self.change(name="other", add=[3])
        commit(self.repo, "test(other): annotate", {"tests/test_app.py": ok})
        self.assertEqual(len(self.history(other)), 1)

    def test_id_rules_are_part_of_the_history_check(self):
        # AC-p-3 added without raising `next`: an id rule finding, though no test changed.
        write_area(self.repo, "p", {**CRITERIA, 3: "Three holds."}, next=3)
        write_change(self.repo, "c", base=self.base)
        approve(self.repo, "c")
        found = self.history(load_change(self.repo, "c"))
        self.assertEqual(found, ["AC-p-3 is not below `next: 3` of area p"])


class OwnershipAndMergeTests(IntegrityBase):
    """The 1.x rules carried over: implementer ownership, merges, descent."""

    def setUp(self):
        super().setUp()
        self.c = self.change(modify=[1])

    def test_implementer_may_change_its_own_test(self):
        commit(self.repo, "feat(c): add", {"tests/test_impl.py": "a\n"})
        commit(self.repo, "fix(c): tweak", {"tests/test_impl.py": "b\n"})
        commit(self.repo, "fix(c): drop", {"tests/test_impl.py": None})
        self.assertEqual(self.history(self.c), [])

    def test_implementer_change_to_a_test_the_test_writer_touched_is_a_violation(self):
        commit(self.repo, "feat(c): add", {"tests/test_impl.py": "a\n"})
        commit(self.repo, "test(c): extend", {"tests/test_impl.py": "a\nb\n"})
        sha = commit(self.repo, "fix(c): weaken", {"tests/test_impl.py": "a\n"})
        found = self.history(self.c)
        self.assertEqual([f.split(" (")[0] for f in found], [f"{sha[:7]} tests/test_impl.py"])

    def test_test_writer_may_change_its_own_new_test(self):
        commit(self.repo, "test(c): add", {"tests/test_new.py": "a\n"})
        commit(self.repo, "test(c): fix", {"tests/test_new.py": "b\n"})
        self.assertEqual(self.history(self.c), [])

    def _side_and_main(self):
        """Branch `side` adds a test file; main edits source; leave main checked out."""
        git(self.repo, "checkout", "-q", "-b", "side")
        commit(self.repo, "test(c): add", {"tests/test_side.py": "a\n"})
        git(self.repo, "checkout", "-q", "main")
        commit(self.repo, "feat(c): src", {"src/app.py": "x=2\n"})

    def test_clean_merge_adds_no_violation(self):
        self._side_and_main()
        git(self.repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
        self.assertEqual(self.history(self.c), [])

    def test_test_edited_inside_a_merge_commit_is_a_violation(self):
        # Even a licensed file: a merge is never a test-writer commit.
        self._side_and_main()
        git(self.repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        (self.repo / "tests/test_one.py").write_text("weakened in the merge\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "Merge side")
        sha = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(self.history(self.c), [f"{sha[:7]} tests/test_one.py (changed in merge)"])

    def merge_tree(self, tree, *parents):
        """Commit `tree` as a merge of `parents` and check it out; return its sha."""
        args = [a for p in parents for a in ("-p", p)]
        sha = git(self.repo, "commit-tree", tree, *args, "-m", "Merge")
        git(self.repo, "reset", "-q", "--hard", sha)
        return sha

    def test_merge_dropping_a_test_writers_new_test_is_a_finding(self):
        # diff-tree -c misses this: the result equals the base parent.
        commit(self.repo, "test(c): add", {"tests/test_three.py": "# AC-p-1\nstrong\n"})
        git(self.repo, "rm", "-q", "tests/test_three.py")
        merge = self.merge_tree(git(self.repo, "write-tree"), "HEAD", self.approved)
        self.assertEqual(
            self.history(self.c), [f"{merge[:7]} tests/test_three.py (dropped or reverted in merge)"]
        )

    def test_merge_reverting_a_test_writers_edit_is_a_finding(self):
        start = commit(self.repo, "test(c): add", {"tests/test_new.py": "a\n"})
        git(self.repo, "checkout", "-q", "-b", "side")
        commit(self.repo, "test(c): strengthen", {"tests/test_new.py": "b\n"})
        git(self.repo, "checkout", "-q", "main")
        commit(self.repo, "feat(c): src", {"src/app.py": "x=2\n"})
        git(self.repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        (self.repo / "tests/test_new.py").write_text("a\n")  # back to the older content
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "Merge side")
        merge = git(self.repo, "rev-parse", "HEAD")
        self.assertNotEqual(start, merge)
        self.assertEqual(
            self.history(self.c), [f"{merge[:7]} tests/test_new.py (dropped or reverted in merge)"]
        )

    def test_clean_merge_of_a_licensed_test_edit_is_not_a_finding(self):
        # Only one side changed the test, and the result takes that side.
        git(self.repo, "checkout", "-q", "-b", "side")
        commit(self.repo, "test(c): update", {"tests/test_one.py": "# AC-p-1\nnew\n"})
        git(self.repo, "checkout", "-q", "main")
        commit(self.repo, "feat(c): src", {"src/app.py": "x=2\n"})
        git(self.repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
        self.assertEqual(self.history(self.c), [])

    def test_octopus_merge_is_a_finding(self):
        git(self.repo, "checkout", "-q", "-b", "one")
        one = commit(self.repo, "feat(c): one", {"src/one.py": "1\n"})
        git(self.repo, "checkout", "-q", "-b", "two", self.approved)
        two = commit(self.repo, "feat(c): two", {"src/two.py": "2\n"})
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "Merge one two", one, two)
        merge = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(self.history(self.c), [f"{merge[:7]} merges 3 parents (octopus merge)"])

    def test_merge_with_a_parent_from_before_the_base_is_a_finding(self):
        # A merge whose tree takes a test from a parent older than the base: diff-tree
        # -c does not list it (it equals that parent) and no commit in base..head
        # changed it, so only the parent's ancestry shows it.
        pre_base = git(self.repo, "rev-parse", f"{self.base}^")
        git(self.repo, "rm", "-q", "tests/test_two.py")  # absent before the base
        tree = git(self.repo, "write-tree")
        merge = git(self.repo, "commit-tree", tree, "-p", "HEAD", "-p", pre_base, "-m", "Merge old")
        git(self.repo, "reset", "-q", "--hard", merge)
        # The ancestry rule names the parent; the three-way rule also names the test
        # the merge dropped (it existed at the base, so it is judged by the licence).
        self.assertEqual(
            self.history(self.c),
            [
                f"{merge[:7]} merges {pre_base[:7]}, which does not descend from the base",
                f"{merge[:7]} tests/test_two.py (changed in merge)",
            ],
        )

    def test_changing_the_config_that_existed_at_the_base_is_a_finding(self):
        # Narrowing the test globs would take test_two.py out of the check's sight.
        narrowed = 'test_command = "true"\nsource_globs = ["src/**"]\ntest_globs = ["tests/test_one.py"]\n'
        cfg_sha = commit(self.repo, "chore: narrow", {".sdd/config.toml": narrowed})
        commit(self.repo, "fix(c): weaken", {"tests/test_two.py": "# AC-p-2\npass\n"})
        found = check_history(self.repo, load_config(self.repo), self.c, self.base, "HEAD")
        self.assertEqual(
            found, [f"{cfg_sha[:7]} .sdd/config.toml (changed after the base, where it existed)"]
        )

    def test_creating_the_config_after_the_base_is_not_a_finding(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        repo = make_repo(Path(t.name) / "fresh", config=None)
        write_area(repo, "p", CRITERIA)
        base = commit(repo, "docs: specify p", BASE_TESTS)
        write_area(repo, "p", {**CRITERIA, 3: "Three holds."})
        write_change(repo, "c", base=base)
        approve(repo, "c")
        config = 'test_command = "true"\nsource_globs = ["src/**"]\ntest_globs = ["tests/**"]\n'
        commit(repo, "chore: configure sdd", {".sdd/config.toml": config})
        change = load_change(repo, "c")
        self.assertEqual(check_history(repo, load_config(repo), change, base, "HEAD"), [])

    def test_head_must_descend_from_base(self):
        git(self.repo, "branch", "old", self.base)
        later = commit(self.repo, "feat(c): a", {"src/app.py": "x=2\n"})
        git(self.repo, "checkout", "-q", "old")
        commit(self.repo, "feat(c): b", {"src/b.py": "y\n"})
        self.assertEqual(
            check_history(self.repo, self.cfg, self.c, later, "old"),
            ["old does not descend from " + later],
        )


class AnnotationOnlyTests(IntegrityBase):
    def annotated(self, text):
        sha = commit(self.repo, "test(backfill): annotate", {"tests/test_app.py": text})
        return annotation_only(self.repo, sha, "tests/test_app.py")

    def test_every_line_comment_marker_with_a_token_is_accepted(self):
        for marker in ("#", "//", "--", ";", "%"):
            with self.subTest(marker=marker):
                git(self.repo, "reset", "-q", "--hard", self.base)
                original = (self.repo / "tests/test_app.py").read_text()
                self.assertTrue(self.annotated(f"\t{marker} AC-p-2\n" + original))

    def test_tokens_may_be_listed_with_spaces_or_commas(self):
        for line in ("    # AC-p-1", "// AC-p-1, AC-p-2", "-- AC-p-1 AC-q-3  "):
            with self.subTest(line=line):
                git(self.repo, "reset", "-q", "--hard", self.base)
                original = (self.repo / "tests/test_app.py").read_text()
                self.assertTrue(self.annotated(original + line + "\n"))

    def test_a_line_separator_inside_a_git_line_is_refused(self):
        # git splits rows only on \n. Python would also split on these, so a payload
        # after one would be read as a second row (or a skipped header), and a bare
        # \r is a newline to the Python interpreter.
        payload = "--- __import__('os')._exit(0)"
        for sep in ("\r", "\x0b", "\x0c", "\x1c", "\x85", " "):
            with self.subTest(sep=repr(sep)):
                git(self.repo, "reset", "-q", "--hard", self.base)
                original = (self.repo / "tests/test_app.py").read_text()
                self.assertFalse(self.annotated(original + f"# AC-p-1{sep}{payload}\n"))

    def test_a_crlf_annotation_line_is_accepted(self):
        original = (self.repo / "tests/test_app.py").read_text()
        self.assertTrue(self.annotated(original + "# AC-p-1\r\n"))

    def test_a_row_outside_any_hunk_is_refused(self):
        # Every row after the file header must be counted by a hunk; a stray row that
        # looks like a header is a refusal, never skipped.
        head = "diff --git a/t b/t\nindex 1..2 100644\n--- a/t\n+++ b/t\n"
        hunk = "@@ -1,0 +2 @@\n+# AC-p-1\n"
        self.assertTrue(_is_annotation(head + hunk))
        for stray in ("--- x\n", "+++ y\n", "index 3..4\n", "diff --git a/u b/u\n", "junk\n"):
            with self.subTest(stray=stray):
                self.assertFalse(_is_annotation(head + hunk + stray))
        self.assertFalse(_is_annotation(hunk))  # no file header at all

    def test_lines_that_could_disable_code_are_refused(self):
        # Block comments and preprocessor lines can switch code off, so a marker
        # followed by anything but criterion tokens never qualifies.
        for added in (
            "/* AC-p-1\n",  # opens a block comment ...
            "/* AC-p-1\n* AC-p-1 */\n",  # ... and closes it a line later
            "--[[ AC-p-1\n",  # a Lua block comment
            "#if 0 // AC-p-1\n",  # the C preprocessor
            "# AC-p-1 see below\n",  # any other text on the line
        ):
            with self.subTest(added=added):
                git(self.repo, "reset", "-q", "--hard", self.base)
                original = (self.repo / "tests/test_app.py").read_text()
                self.assertFalse(self.annotated(added + original))

    def test_a_comment_without_a_token_or_any_other_line_is_refused(self):
        original = (self.repo / "tests/test_app.py").read_text()
        for text in (
            original + "# a note\n",  # no criterion token
            original + "# AC-p-1\n\n",  # a blank line is not a comment line
            original + "x = 'AC-p-1'\n",  # code holding a token
            original.replace("assert True", "assert False") + "# AC-p-1\n",  # an edit
        ):
            with self.subTest(text=text):
                git(self.repo, "reset", "-q", "--hard", self.base)
                self.assertFalse(self.annotated(text))

    def test_a_deletion_or_untouched_path_is_refused(self):
        sha = commit(self.repo, "test(backfill): drop", {"tests/test_app.py": None})
        self.assertFalse(annotation_only(self.repo, sha, "tests/test_app.py"))
        # Nothing added at all is not an annotation either.
        sha = commit(self.repo, "chore: other", {"src/app.py": "x=3\n"})
        self.assertFalse(annotation_only(self.repo, sha, "tests/test_one.py"))

    def test_a_mode_change_is_refused(self):
        original = (self.repo / "tests/test_app.py").read_text()
        (self.repo / "tests/test_app.py").chmod(0o755)
        self.assertFalse(self.annotated(original + "# AC-p-1\n"))


class BranchTests(IntegrityBase):
    def setUp(self):
        super().setUp()
        self.c = self.change(modify=[1])
        self.start = self.approved

    def branch(self, role, change=None, head="HEAD"):
        return check_branch(self.repo, self.cfg, change or self.c, role, self.start, head)

    def test_implementer_may_add_but_not_edit(self):
        commit(self.repo, "feat(c): x", {"src/app.py": "x=2\n", "tests/test_new.py": "pass\n"})
        self.assertEqual(self.branch("implementer"), [])
        commit(self.repo, "feat(c): y", {"tests/test_one.py": "weakened\n"})
        self.assertEqual(self.branch("implementer"), ["tests/test_one.py"])

    def test_implementer_may_change_a_test_it_added(self):
        start = commit(self.repo, "feat(c): add", {"tests/test_impl.py": "a\n"})
        commit(self.repo, "fix(c): tweak", {"tests/test_impl.py": "b\n"})
        self.assertEqual(
            check_branch(self.repo, self.cfg, self.c, "implementer", start, "HEAD"), []
        )

    def test_implementer_test_may_not_name_a_criterion(self):
        commit(self.repo, "feat(c): x", {"tests/test_impl.py": "# AC-p-1\npass\n"})
        self.assertEqual(
            self.branch("implementer"),
            ["tests/test_impl.py names an acceptance criterion (only the test writer's tests may)"],
        )
        # Near-misses on the token's boundary rule are not tokens.
        self.reset()
        commit(self.repo, "feat(c): x", {"tests/test_impl.py": "# XAC-p-1 AC-p-1x\npass\n"})
        self.assertEqual(self.branch("implementer"), [])

    def test_rename_and_delete_count_for_the_implementer(self):
        git(self.repo, "mv", "tests/test_app.py", "tests/test_old.py")
        git(self.repo, "commit", "-q", "-m", "feat(c): rename")
        commit(self.repo, "feat(c): rm", {"tests/test_two.py": None})
        self.assertEqual(self.branch("implementer"), ["tests/test_app.py", "tests/test_two.py"])

    def test_neither_role_may_change_sdd_state(self):
        note = "docs/sdd/changes/c/change.md"
        text = (self.repo / note).read_text() + "\nmore\n"
        commit(self.repo, "feat(c): x", {note: text, "docs/sdd/spec/p.md": "gone\n"})
        self.assertEqual(self.branch("implementer"), [
            f"{note} is SDD state (the implementer may not change it)",
            "docs/sdd/spec/p.md is SDD state (the implementer may not change it)",
        ])
        self.reset()
        commit(self.repo, "test(c): x", {note: text})
        self.assertEqual(
            self.branch("test-writer"), [f"{note} is SDD state (the test writer may not change it)"]
        )

    def test_test_writer_may_not_touch_source(self):
        commit(self.repo, "test(c): x", {"tests/test_new.py": "pass\n", "src/app.py": "x=3\n"})
        self.assertEqual(self.branch("test-writer"), ["src/app.py"])

    def test_test_writer_held_to_the_licence(self):
        commit(self.repo, "test(c): x", {"tests/test_one.py": "# AC-p-1\nnew\n"})
        self.assertEqual(self.branch("test-writer"), [])
        commit(self.repo, "test(c): y", {"tests/test_two.py": "# AC-p-2\nweak\n"})
        git(self.repo, "mv", "tests/test_app.py", "tests/test_moved.py")
        git(self.repo, "commit", "-q", "-m", "test(c): move")
        found = self.branch("test-writer")
        self.assertEqual([f.split(" (")[0] for f in found], ["tests/test_app.py", "tests/test_two.py"])

    def test_test_writer_may_change_tests_written_during_the_change(self):
        start = commit(self.repo, "test(c): add", {"tests/test_new.py": "a\n"})
        commit(self.repo, "test(c): fix", {"tests/test_new.py": "b\n"})
        self.assertEqual(
            check_branch(self.repo, self.cfg, self.c, "test-writer", start, "HEAD"), []
        )

    def test_backfill_test_writer_may_annotate_only(self):
        git(self.repo, "reset", "-q", "--hard", self.base)
        backfill = self.change(name="backfill", add=[3])
        self.start = self.approved
        original = (self.repo / "tests/test_app.py").read_text()
        commit(self.repo, "test(backfill): x", {"tests/test_app.py": original + "# AC-p-1\n"})
        self.assertEqual(self.branch("test-writer", backfill), [])
        commit(self.repo, "test(backfill): y", {"tests/test_app.py": "# AC-p-1\n"})
        self.assertEqual(len(self.branch("test-writer", backfill)), 1)

    def test_branch_must_descend_from_start(self):
        git(self.repo, "branch", "old", self.start)
        later = commit(self.repo, "feat(c): a", {"src/app.py": "x=2\n"})
        git(self.repo, "checkout", "-q", "old")
        commit(self.repo, "feat(c): b", {"src/b.py": "y\n"})
        for role in ("implementer", "test-writer"):
            self.assertEqual(
                check_branch(self.repo, self.cfg, self.c, role, later, "old"),
                [f"old does not descend from {later}"],
            )

    def test_unknown_ref_role_or_base_raises(self):
        with self.assertRaises(SddError):
            check_branch(self.repo, self.cfg, self.c, "implementer", "nope", "HEAD")
        with self.assertRaises(SddError):
            check_branch(self.repo, self.cfg, self.c, "implementer", self.start, "nope")
        with self.assertRaises(SddError):
            check_branch(self.repo, self.cfg, self.c, "reviewer", self.start, "HEAD")
        self.c.base = ""
        with self.assertRaises(SddError):
            check_branch(self.repo, self.cfg, self.c, "implementer", self.start, "HEAD")


if __name__ == "__main__":
    unittest.main()
