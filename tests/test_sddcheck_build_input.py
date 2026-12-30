"""Tests for `sddcheck.py build-input`: the build workflow's args, read from disk."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from tests.helpers import (
    COLLECTING_COMMAND, PLUGIN, approve, commit, git, make_repo, run_cli, set_test_command,
    write_area, write_change, write_ledger, write_plan,
)

from sddcheck import _plan_chunks  # noqa: E402


class BuildInputTests(unittest.TestCase):
    """A repository holding change `c`, approved, which adds criterion AC-p-1."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = make_repo(Path(t.name) / "r")
        set_test_command(self.repo, COLLECTING_COMMAND)
        self.base = git(self.repo, "rev-parse", "HEAD")
        write_area(self.repo, "p", {1: "Behaviour 1 holds."}, left_open=["the order"])
        write_change(self.repo, "c", base=self.base,
                     defects=["AC-app-1 fails for 0: expected 1, got 2"])
        approve(self.repo, "c")

    def args(self):
        done = run_cli("--root", self.repo, "build-input", "c")
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_first_launch_has_the_contract_the_commands_and_no_chunks(self):
        got = self.args()
        self.assertEqual(got["change"], "c")
        self.assertEqual(got["base"], self.base)
        self.assertEqual(got["head"], git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(got["contract"], {
            "added": [{"id": "AC-p-1", "text": "Behaviour 1 holds."}],
            "modified": [],
            "removed": [],
            "leftOpenAdded": [{"area": "p", "line": "the order"}],
            "leftOpenRemoved": [],
            "defects": [{"id": "AC-app-1", "detail": "AC-app-1 fails for 0: expected 1, got 2"}],
        })
        self.assertEqual(got["testCommand"], COLLECTING_COMMAND)
        self.assertEqual((got["mutationCommand"], got["focusedTestCommand"]), ("", ""))
        # The directory the checker itself is installed in: the workflow's agents
        # call it by that path.
        self.assertEqual(Path(got["pluginRoot"]), PLUGIN.resolve())
        self.assertIsNone(got["chunks"])
        self.assertEqual(got["ledger"], [])
        self.assertNotIn("amend", got)

    def test_its_keys_are_the_ones_build_js_reads(self):
        # Every key build.js requires is printed; every key printed is one build.js
        # reads. The object is passed to the workflow whole, so neither may drift.
        js = (PLUGIN / "workflows/build.js").read_text()
        listed = re.search(r"for \(const key of \[([^\]]*)\]\)", js).group(1)
        required = set(re.findall(r"'(\w+)'", listed))
        read = set(re.findall(r"\binput\.(\w+)", js))
        write_plan(self.repo, "c", chunks=1, ticked=1)
        commit(self.repo, "chore(c): plan", {})
        write_area(self.repo, "p", {1: "Behaviour 1 holds.", 2: "Behaviour 2 holds."},
                   left_open=["the order"])
        approve(self.repo, "c")
        printed = set(self.args())  # with `amend`, the one optional key it prints
        self.assertIn("amend", printed)
        self.assertLessEqual(required, printed, f"missing {required - printed}")
        self.assertLessEqual(printed, required | read, f"unread {printed - required - read}")
        # The contract's kinds are the list build.js loops over.
        kinds = re.search(r"for \(const kind of \[([^\]]*)\]\) \{\n  const list = input\.contract", js)
        self.assertEqual(set(self.args()["contract"]), set(re.findall(r"'(\w+)'", kinds.group(1))))

    def test_a_resume_carries_the_plan_with_its_ticks_and_the_ledger(self):
        write_plan(self.repo, "c", chunks=2, ticked=1)
        write_ledger(self.repo, "c", [("C1-1", "caught", ""), ("C1-2", "unspecified", "")])
        commit(self.repo, "chore(c): close C1", {})
        got = self.args()
        self.assertEqual(got["chunks"], [
            {"id": "C1", "title": "Chunk 1", "acs": ["AC-c-1"], "interface": "none",
             "paths": ["src/c1.py", "tests/test_c1.py"], "dependsOn": [], "done": True},
            {"id": "C2", "title": "Chunk 2", "acs": ["AC-c-2"], "interface": "none",
             "paths": ["src/c2.py", "tests/test_c2.py"], "dependsOn": ["C1"], "done": False},
        ])
        self.assertEqual([e["id"] for e in got["ledger"]], ["C1-1", "C1-2"])
        self.assertEqual(got["ledger"][1]["outcome"], "unspecified")
        self.assertNotIn("amend", got)

    def test_reviewed_names_a_finished_report_while_only_sdd_documents_changed(self):
        def report(status, head):
            path = self.repo / "docs/sdd/changes/c/report.md"
            path.write_text(f"---\nchange: c\nstatus: {status}\nhead: {head}\n---\n")

        write_plan(self.repo, "c", chunks=1, ticked=1)
        head = commit(self.repo, "feat(c): build", {"src/c1.py": "x = 1\n"})
        self.assertEqual(self.args()["reviewed"], "")  # no report: nothing was reviewed
        report("fail", head)
        commit(self.repo, "chore(c): gate", {})
        self.assertEqual(self.args()["reviewed"], head)
        # An amendment's own files, and the ledger, leave the reviewed code as it was.
        write_area(self.repo, "p", {1: "Behaviour 1 holds."}, left_open=["the order", "ties"])
        approve(self.repo, "c")
        write_ledger(self.repo, "c", [("C1-1", "caught", "")])
        commit(self.repo, "docs(c): leave ties open", {})
        self.assertEqual(self.args()["reviewed"], head)
        # A blocked build never finished its review.
        report("blocked", head)
        commit(self.repo, "chore(c): gate", {})
        self.assertEqual(self.args()["reviewed"], "")
        # Any change outside docs/sdd/ since the report's head ends it.
        report("pass", head)
        commit(self.repo, "chore(c): gate", {})
        self.assertEqual(self.args()["reviewed"], head)
        commit(self.repo, "fix(c): by hand", {"src/c1.py": "x = 2\n"})
        self.assertEqual(self.args()["reviewed"], "")

    def test_an_additive_amendment_adds_amend_with_the_new_criteria(self):
        write_plan(self.repo, "c", chunks=1, ticked=1)
        commit(self.repo, "chore(c): plan", {})
        write_area(self.repo, "p", {1: "Behaviour 1 holds.", 2: "Behaviour 2 holds."},
                   left_open=["the order"])
        approve(self.repo, "c")
        got = self.args()
        self.assertEqual(got["amend"], {"added": [{"id": "AC-p-2", "text": "Behaviour 2 holds."}]})
        self.assertEqual([c["id"] for c in got["chunks"]], ["C1"])

    def test_a_scoped_amendment_keeps_the_untouched_chunks_and_their_ledger(self):
        # C1 built AC-p-1, C2 built AC-p-2, C3 (AC-p-3) was parked. The answer rewords
        # AC-p-3: only C3 is planned again, and C1 and C2 keep their ticks and entries.
        texts = {1: "Behaviour 1 holds.", 2: "Behaviour 2 holds.", 3: "Behaviour 3 holds."}
        write_area(self.repo, "p", texts, left_open=["the order"])
        approve(self.repo, "c")
        write_plan(self.repo, "c", chunks=3, ticked=2, acs=["AC-p-1, AC-app-1", "AC-p-2", "AC-p-3"],
                   depends=["none", "none", "none"])
        write_ledger(self.repo, "c", [("C1-1", "caught", ""), ("C2-1", "caught", "")])
        commit(self.repo, "chore(c): close C2", {})
        write_area(self.repo, "p", {**texts, 3: "Behaviour 3 holds, reworded."},
                   left_open=["the order"])
        approve(self.repo, "c")
        got = self.args()
        self.assertEqual(got["amend"], {"added": [], "redo": ["C3"], "cover": ["AC-p-3"]})
        self.assertEqual([(c["id"], c["done"]) for c in got["chunks"]],
                         [("C1", True), ("C2", True), ("C3", False)])
        self.assertEqual([e["id"] for e in got["ledger"]], ["C1-1", "C2-1"])
        # Rewording what a finished chunk built plans that chunk again, and drops its
        # entries from the ledger passed on; the other finished chunk still stands.
        write_area(self.repo, "p", {**texts, 1: "Behaviour 1 holds, reworded."},
                   left_open=["the order"])
        approve(self.repo, "c")
        got = self.args()
        self.assertEqual(got["amend"], {"added": [], "redo": ["C1"], "cover": ["AC-p-1", "AC-app-1"]})
        self.assertEqual([e["id"] for e in got["ledger"]], ["C2-1"])

    def test_an_amendment_that_is_not_additive_is_refused(self):
        write_plan(self.repo, "c", chunks=1, ticked=1, acs=["AC-p-1"])
        commit(self.repo, "chore(c): plan", {})
        write_area(self.repo, "p", {1: "Behaviour 1 holds, reworded."}, left_open=["the order"])
        approve(self.repo, "c")
        done = run_cli("--root", self.repo, "build-input", "c")
        self.assertEqual(done.returncode, 2)
        self.assertIn("neither additive nor scoped", done.stderr)

    def test_a_wrapped_interface_and_backticked_paths_are_read_whole(self):
        chunks = _plan_chunks(
            "---\nchange: c\n---\n\n"
            "- [ ] **C1** — Sign-in lock\n"
            "  AC: AC-auth-1, AC-auth-2\n"
            "  Interface: `lock(user) -> bool`, called from\n"
            "    the sign-in handler\n"
            "  Paths: `src/auth.rs`, `tests/auth_lock.rs`\n"
            "  Depends on: none\n"
            "\nSome prose after the chunks.\n"
        )
        self.assertEqual(chunks, [{
            "id": "C1", "title": "Sign-in lock", "acs": ["AC-auth-1", "AC-auth-2"],
            "interface": "`lock(user) -> bool`, called from the sign-in handler",
            "paths": ["src/auth.rs", "tests/auth_lock.rs"], "dependsOn": [], "done": False,
        }])


if __name__ == "__main__":
    unittest.main()
