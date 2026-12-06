"""Tests for a change's delta, its canonical JSON, the contract hash and the id rules."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import commit, make_repo, write_area, write_change

from sddcheck import (  # noqa: E402  (path set up by tests.helpers)
    Criterion,
    Delta,
    check_ids,
    compute_delta,
    contract_hash,
    delta_json,
)


class DeltaTests(unittest.TestCase):
    def setUp(self):
        # Area `p` at the base holds AC-p-1 "a" and AC-p-2 "b" (next: 3); change `c`
        # starts there.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = make_repo(Path(tmp.name) / "r")
        write_area(self.repo, "p", {1: "a", 2: "b"})
        self.base = commit(self.repo, "docs: area p", {})
        # Labelled as sdd:spec labels it before hashing: contract-hash refuses a note
        # whose `approved_by` is not `operator` or `run`.
        write_change(self.repo, "c", base=self.base, approved_by="operator")
        self.area = self.repo / "docs/sdd/spec/p.md"

    def test_added_modified_removed(self):
        write_area(self.repo, "p", {1: "a changed", 3: "c"}, next=4)
        commit(self.repo, "docs: edit p", {})
        d = compute_delta(self.repo, self.base)
        self.assertEqual([c.id for c in d.added], ["AC-p-3"])
        self.assertEqual([(b.text, a.text) for b, a in d.modified], [("a", "a changed")])
        self.assertEqual([c.id for c in d.removed], ["AC-p-2"])

    def test_head_ref_and_new_area(self):
        write_area(self.repo, "q", {1: "q one"})
        head = commit(self.repo, "docs: area q", {})
        write_area(self.repo, "q", {1: "q one", 2: "uncommitted"})
        # head=None reads the working tree; a ref reads that commit.
        self.assertEqual([c.id for c in compute_delta(self.repo, self.base).added],
                         ["AC-q-1", "AC-q-2"])
        self.assertEqual([c.id for c in compute_delta(self.repo, self.base, head).added],
                         ["AC-q-1"])

    def test_reflow_is_not_a_modification(self):
        # The same words re-wrapped across lines and re-indented.
        text = self.area.read_text().replace(
            "- **AC-p-1** a", "-   **AC-p-1**\n      a"
        ).replace("- **AC-p-2** b", "- **AC-p-2**   b  ")
        # Both replacements took effect, or the test would compare a file with itself.
        self.assertNotIn("- **AC-p-1** a", text)
        self.assertNotIn("- **AC-p-2** b\n", text)
        commit(self.repo, "docs: reflow p", {"docs/sdd/spec/p.md": text})
        d = compute_delta(self.repo, self.base)
        self.assertEqual((d.added, d.modified, d.removed), ([], [], []))

    def test_left_open_lines_are_in_the_delta_and_the_hash(self):
        before = contract_hash(self.repo, "c")
        write_area(self.repo, "p", {1: "a", 2: "b"}, left_open=["the wording of error messages"])
        commit(self.repo, "docs: leave wording open", {})
        d = compute_delta(self.repo, self.base)
        self.assertEqual(d.left_open_added, [("p", "the wording of error messages")])
        self.assertEqual(d.left_open_removed, [])
        self.assertNotEqual(contract_hash(self.repo, "c"), before)
        # And taking the line away again is a removal against a base that had it.
        later = commit(self.repo, "docs: noop", {"x.txt": "x\n"})
        write_area(self.repo, "p", {1: "a", 2: "b"})
        self.assertEqual(
            compute_delta(self.repo, later).left_open_removed,
            [("p", "the wording of error messages")],
        )

    def test_purpose_prose_is_not_in_the_hash(self):
        before = contract_hash(self.repo, "c")
        write_area(self.repo, "p", {1: "a", 2: "b"}, purpose="Entirely new purpose prose.")
        self.assertEqual(contract_hash(self.repo, "c"), before)

    def test_hash_ignores_status_and_the_recorded_hash_but_not_the_body(self):
        # `status` and `contract_sha256` are written at approval, after the hash is
        # computed, so they stay outside it; the body is inside.
        note = self.repo / "docs/sdd/changes/c/change.md"
        before = contract_hash(self.repo, "c")
        text = note.read_text()
        self.assertIn("status: draft\n", text)  # so the edits below really edit
        self.assertIn("contract_sha256: \n", text)
        note.write_text(text.replace("status: draft\n", "status: approved\n")
                        .replace("contract_sha256: \n", f"contract_sha256: {'0' * 64}\n"))
        self.assertEqual(contract_hash(self.repo, "c"), before)
        note.write_text(note.read_text() + "\n## Notes\n\nOne more line for the build.\n")
        self.assertNotEqual(contract_hash(self.repo, "c"), before)

    def test_hash_covers_approved_by(self):
        # The label decides what the gate allows (a run may not license other tests),
        # so relabelling after approval must read as an edit to the contract.
        note = self.repo / "docs/sdd/changes/c/change.md"
        by_operator = contract_hash(self.repo, "c")
        note.write_text(note.read_text().replace("approved_by: operator\n", "approved_by: run\n"))
        by_run = contract_hash(self.repo, "c")
        self.assertNotEqual(by_run, by_operator)
        note.write_text(note.read_text().replace("approved_by: run\n", "approved_by: operator\n"))
        self.assertEqual(contract_hash(self.repo, "c"), by_operator)

    def test_contract_hash_refuses_a_note_without_a_known_label(self):
        # A missing, empty or misspelt label has no canonical value to hash: the
        # skills write `approved_by` first, and the tool refuses until they have.
        from sddcheck import SddError

        note = self.repo / "docs/sdd/changes/c/change.md"
        text = note.read_text()
        for line in ("approved_by: \n", "approved_by: Operator\n", "approved_by: runner\n", ""):
            with self.subTest(line=line):
                note.write_text(text.replace("approved_by: operator\n", line))
                with self.assertRaisesRegex(SddError, "approved_by"):
                    contract_hash(self.repo, "c")

    def test_hash_is_sha256_of_delta_json_base_sha_label_and_body(self):
        import hashlib

        from sddcheck import load_change

        write_area(self.repo, "p", {1: "a", 2: "b", 3: "c"})
        body = load_change(self.repo, "c").body
        expected = hashlib.sha256(
            (delta_json(compute_delta(self.repo, self.base)) + "\n" + self.base + "\n"
             + "operator" + "\n" + body).encode()
        ).hexdigest()
        self.assertEqual(contract_hash(self.repo, "c"), expected)

    def test_the_base_is_part_of_the_hash(self):
        # The base sits in the frontmatter the hash otherwise leaves out; moving it
        # would narrow every check without disturbing the approval.
        note = self.repo / "docs/sdd/changes/c/change.md"
        before = contract_hash(self.repo, "c")
        later = commit(self.repo, "chore: unrelated", {"x.txt": "x\n"})
        note.write_text(note.read_text().replace(f"base: {self.base}", f"base: {later}"))
        self.assertNotEqual(contract_hash(self.repo, "c"), before)
        # Spelt as a short sha it resolves to the same commit: the same hash.
        note.write_text(note.read_text().replace(f"base: {later}", f"base: {self.base[:12]}"))
        self.assertEqual(contract_hash(self.repo, "c"), before)

    def test_new_id_below_base_next_is_refused(self):
        # Base next is 3; the head takes AC-p-2 away and later mints it again for new
        # text, which is a reused number however it is spelled.
        write_area(self.repo, "p", {1: "a"}, next=3)
        mid = commit(self.repo, "docs: retire AC-p-2", {})
        write_area(self.repo, "p", {1: "a", 2: "something else"}, next=3)
        self.assertTrue(any("AC-p-2" in f for f in check_ids(self.repo, mid)))

    def test_next_must_exceed_every_id(self):
        write_area(self.repo, "p", {1: "a", 2: "b", 3: "c"}, next=3)
        findings = check_ids(self.repo, self.base)
        self.assertTrue(any("AC-p-3" in f for f in findings), findings)

    def test_next_may_not_go_down(self):
        write_area(self.repo, "p", {1: "a"}, next=2)  # 2 was handed out at the base
        self.assertTrue(check_ids(self.repo, self.base))

    def test_id_rules_hold_for_a_proper_change(self):
        write_area(self.repo, "p", {1: "a changed", 3: "c"}, next=4)
        write_area(self.repo, "q", {1: "new area"})
        self.assertEqual(check_ids(self.repo, self.base), [])

    def test_delta_json_is_stable(self):
        a = Criterion("AC-p-2", "p", 2, "two")
        b = Criterion("AC-p-10", "p", 10, "ten")
        c = Criterion("AC-q-1", "q", 1, "one")
        old, new = Criterion("AC-p-1", "p", 1, "x"), Criterion("AC-p-1", "p", 1, "y")
        one = Delta([a, b, c], [(old, new)], [], [("p", "z"), ("p", "y")], [])
        two = Delta([c, b, a], [(old, new)], [], [("p", "y"), ("p", "z")], [])
        self.assertEqual(delta_json(one), delta_json(two))
        for loose in (", ", ": "):  # compact separators
            self.assertNotIn(loose, delta_json(one))
        # Ordered by id with numbers compared as numbers: AC-p-2 before AC-p-10.
        self.assertLess(delta_json(one).index("AC-p-2"), delta_json(one).index("AC-p-10"))


if __name__ == "__main__":
    unittest.main()
