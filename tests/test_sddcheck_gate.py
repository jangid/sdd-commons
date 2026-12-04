"""Tests for gate check 4 (the sabotage ledger) and the `gate` command."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import (
    commit, git, make_repo, run_cli, set_test_command, write_ledger, write_spec,
)

from sddcheck import (  # noqa: E402
    GateResult,
    SddError,
    check_sabotage,
    run_gate,
    write_gate,
)

CAUGHT = [("C1-1", "caught", ""), ("C1-2", "test-added", "")]


class GateBase(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = make_repo(Path(t.name) / "r")
        self.base = git(self.repo, "rev-parse", "HEAD")
        write_spec(self.repo, "f", acs=1)

    def passing(self):
        """Make all four checks hold: a test naming the AC, a settled ledger, command true."""
        write_ledger(self.repo, "f", CAUGHT)
        # One commit carries the test, the spec and the ledger: the gate wants a clean tree.
        commit(self.repo, "test(f): cover", {"tests/test_f.py": "# AC-f-1\n"})

    def report(self):
        return (self.repo / "docs/sdd/f/report.md").read_text()


class SabotageTests(GateBase):
    def test_open_entries(self):
        write_ledger(self.repo, "f", [
            ("C1-1", "caught", ""), ("C1-2", "survived", ""),
            ("C1-3", "equivalent", ""), ("C1-4", "equivalent", "dead branch"),
        ])
        self.assertEqual(check_sabotage(self.repo, "f"), ["C1-2", "C1-3"])

    def test_blank_reason_and_unknown_outcome_are_open(self):
        write_ledger(self.repo, "f", [("C1-1", "equivalent", "  "), ("C1-2", "pending", "")])
        self.assertEqual(check_sabotage(self.repo, "f"), ["C1-1", "C1-2"])

    def test_empty_ledger_is_a_finding(self):
        write_ledger(self.repo, "f", [])
        self.assertEqual(check_sabotage(self.repo, "f"), ["sabotage.json has no entries"])

    def test_missing_file(self):
        self.assertEqual(check_sabotage(self.repo, "f"), ["sabotage.json missing"])

    def test_malformed_ledger_is_a_config_error(self):
        path = self.repo / "docs/sdd/f/sabotage.json"
        for text in ("{not json", '{"entries": 3}', "[]", '{"entries": ["x"]}'):
            path.write_text(text)
            with self.assertRaises(SddError):
                check_sabotage(self.repo, "f")
            r = run_cli("--root", self.repo, "sabotage", "f")
            self.assertEqual(r.returncode, 2)

    def test_cli(self):
        write_ledger(self.repo, "f", [("C1-1", "survived", "")])
        r = run_cli("--root", self.repo, "sabotage", "f")
        self.assertEqual((r.returncode, r.stdout), (1, "C1-1\n"))
        write_ledger(self.repo, "f", CAUGHT)
        r = run_cli("--root", self.repo, "sabotage", "f")
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class RunGateTests(GateBase):
    def test_passes_when_all_four_hold(self):
        self.passing()
        r = run_gate(self.repo, "f", self.base)
        self.assertEqual(r.status, "pass")
        self.assertTrue(all(v == [] for v in r.checks.values()))
        self.assertEqual(sorted(r.checks), ["coverage", "integrity", "sabotage", "tests"])

    def test_test_command_failure_modes(self):
        self.passing()
        for cmd, expected in (
            ("false", ["exit 1"]), ("true && false", ["exit 1"]),
            ("no-such-command-xyz", ["exit 127"]),
        ):
            set_test_command(self.repo, cmd)
            self.assertEqual(run_gate(self.repo, "f", self.base).checks["tests"], expected)

    def test_reports_every_failing_check_not_only_the_first(self):
        write_ledger(self.repo, "f", [("C1-1", "survived", "")])
        set_test_command(self.repo, "false")  # also commits the spec and ledger
        r = run_gate(self.repo, "f", self.base)
        failing = sorted(k for k, v in r.checks.items() if v)
        self.assertEqual((r.status, failing), ("fail", ["coverage", "sabotage", "tests"]))

    def test_integrity_findings_and_allowed_changes_are_carried(self):
        self.passing()
        sha = commit(self.repo, "fix(f): weaken", {"tests/test_app.py": "weak\n"})
        r = run_gate(self.repo, "f", self.base)
        self.assertEqual(
            (r.status, r.checks["integrity"]), ("fail", [f"{sha[:7]} tests/test_app.py"])
        )
        write_spec(self.repo, "f", acs=1, changes="- changes x")
        commit(self.repo, "test(f): update", {"tests/test_app.py": "new\n"})
        r = run_gate(self.repo, "f", self.base)
        self.assertEqual(len(r.allowed_test_changes), 1)

    def test_modified_tracked_test_fails_integrity(self):
        self.passing()
        (self.repo / "tests/test_app.py").write_text("weakened, uncommitted\n")
        r = run_gate(self.repo, "f", self.base)
        self.assertEqual(r.status, "fail")
        self.assertEqual(
            r.checks["integrity"],
            ["working tree has uncommitted changes: tests/test_app.py"],
        )

    def test_untracked_file_fails_integrity(self):
        self.passing()
        (self.repo / "scratch.txt").write_text("x\n")
        r = run_gate(self.repo, "f", self.base)
        self.assertEqual(
            r.checks["integrity"], ["working tree has uncommitted changes: scratch.txt"]
        )

    def test_staged_rename_reports_both_paths(self):
        self.passing()
        git(self.repo, "mv", "tests/test_app.py", "moved.py")
        found = run_gate(self.repo, "f", self.base).checks["integrity"]
        self.assertEqual(sorted(found), [
            "working tree has uncommitted changes: moved.py",
            "working tree has uncommitted changes: tests/test_app.py",
        ])

    def test_rename_onto_the_report_still_reports_the_source(self):
        self.passing()
        git(self.repo, "mv", "tests/test_app.py", "docs/sdd/f/report.md")
        r = run_gate(self.repo, "f", self.base)
        self.assertEqual(r.status, "fail")
        self.assertEqual(
            r.checks["integrity"],
            ["working tree has uncommitted changes: tests/test_app.py"],
        )

    def test_report_exemption_holds_in_a_subdirectory_project(self):
        # The project lives in `outer/proj`; git reports paths from the toplevel.
        outer = make_repo(self.repo.parent / "outer")
        proj = outer / "proj"
        make_repo_files = {
            "proj/.sdd/config.toml": (self.repo / ".sdd/config.toml").read_text(),
            "proj/tests/test_f.py": "# AC-f-1\n",
        }
        commit(outer, "chore: project", make_repo_files)
        write_spec(proj, "f", acs=1)
        write_ledger(proj, "f", CAUGHT)
        base = git(outer, "rev-parse", "HEAD")
        commit(outer, "chore: spec", {})
        (proj / "docs/sdd/f/report.md").write_text("---\nfeature: f\n---\n")
        found = run_gate(proj, "f", base).checks["integrity"]
        self.assertEqual([f for f in found if "uncommitted" in f], [])

    def test_base_is_recorded_as_the_resolved_sha(self):
        self.passing()
        git(self.repo, "branch", "start", self.base)
        r = run_gate(self.repo, "f", "start")
        self.assertEqual(r.base, self.base)
        write_gate(self.repo, "f", r)
        self.assertIn(f"base: {self.base}", self.report())

    def test_the_features_own_report_does_not_dirty_the_tree(self):
        self.passing()
        report = self.repo / "docs/sdd/f/report.md"
        report.write_text("---\nfeature: f\n---\n")  # untracked
        self.assertEqual(run_gate(self.repo, "f", self.base).status, "pass")
        commit(self.repo, "chore: report", {})
        report.write_text("---\nfeature: f\nstatus: fail\n---\n")  # modified
        self.assertEqual(run_gate(self.repo, "f", self.base).status, "pass")

    def test_gate_twice_in_a_row_passes_both_times(self):
        self.passing()
        for _ in range(2):
            self.assertEqual(run_gate(self.repo, "f", self.base).status, "pass")
            write_gate(self.repo, "f", run_gate(self.repo, "f", self.base))

    def test_test_output_is_captured(self):
        self.passing()
        set_test_command(self.repo, "echo noisy-output")
        r = run_cli("--root", self.repo, "gate", "f", "--base", self.base)
        self.assertNotIn("noisy-output", r.stdout + r.stderr)


class WriteGateTests(GateBase):
    CLEAN = {"tests": [], "coverage": [], "integrity": [], "sabotage": []}

    def test_sets_status_and_section(self):
        write_gate(self.repo, "f", GateResult("pass", dict(self.CLEAN), []))
        text = self.report()
        self.assertIn("status: pass", text)
        self.assertEqual(text.count("## Gate"), 1)
        for name in self.CLEAN:
            self.assertIn(f"- {name}: pass", text)

    def test_records_base_and_head(self):
        result = GateResult("pass", dict(self.CLEAN), [], base="b" * 40, head="h" * 40)
        write_gate(self.repo, "f", result)
        write_gate(self.repo, "f", result)  # replaced, not duplicated
        text = self.report()
        self.assertEqual((text.count("base: " + "b" * 40), text.count("head: " + "h" * 40)), (1, 1))

    def test_run_gate_result_carries_base_and_head(self):
        self.passing()
        r = run_gate(self.repo, "f", self.base)
        self.assertEqual((r.base, r.head), (self.base, git(self.repo, "rev-parse", "HEAD")))

    def test_lists_findings_and_allowed_changes(self):
        checks = {**self.CLEAN, "coverage": ["AC-f-1", "AC-f-2"]}
        write_gate(self.repo, "f", GateResult("fail", checks, ["abc1234 tests/test_app.py"]))
        text = self.report()
        self.assertIn("status: fail", text)
        self.assertIn("- coverage:\n  - AC-f-1\n  - AC-f-2\n", text)
        self.assertIn("  - abc1234 tests/test_app.py", text)

    def test_idempotent_and_preserves_other_sections(self):
        (self.repo / "docs/sdd/f/report.md").write_text(
            "---\nfeature: f\nstatus: fail\n---\n\n## Summary\n\nhello\n\n"
            "## Gate\n\nstale\n\n## Counts\n\nn=1\n"
        )
        result = GateResult("pass", dict(self.CLEAN), [])
        write_gate(self.repo, "f", result)
        first = self.report()
        write_gate(self.repo, "f", result)
        self.assertEqual(self.report(), first)
        self.assertEqual(first.count("## Gate"), 1)
        self.assertNotIn("stale", first)
        self.assertIn("status: pass", first)
        self.assertIn("## Summary\n\nhello", first)
        self.assertIn("## Counts\n\nn=1", first)

    def test_keeps_blocked(self):
        (self.repo / "docs/sdd/f/report.md").write_text(
            "---\nfeature: f\nstatus: blocked\n---\n\n## Summary\n\nstuck\n"
        )
        write_gate(self.repo, "f", GateResult("pass", dict(self.CLEAN), []))
        text = self.report()
        self.assertIn("status: blocked", text)
        self.assertNotIn("status: pass", text)
        self.assertEqual(text.count("## Gate"), 1)

    def test_report_without_frontmatter_gains_it(self):
        (self.repo / "docs/sdd/f").mkdir(parents=True, exist_ok=True)
        (self.repo / "docs/sdd/f/report.md").write_text("## Summary\n\nbare\n")
        write_gate(self.repo, "f", GateResult("fail", {**self.CLEAN, "tests": ["exit 1"]}, []))
        self.assertTrue(self.report().startswith("---\nfeature: f\nstatus: fail\n---\n"))
        self.assertIn("bare", self.report())


class GateCliTests(GateBase):
    def gate(self):
        return run_cli("--root", self.repo, "gate", "f", "--base", self.base)

    def test_exit_codes(self):
        self.passing()
        r = self.gate()
        self.assertEqual(r.returncode, 0)
        self.assertIn("gate: pass", r.stdout)
        self.assertIn("status: pass", self.report())
        set_test_command(self.repo, "false")
        r = self.gate()
        self.assertEqual(r.returncode, 1)
        self.assertIn("tests: FAIL (1)", r.stdout)
        self.assertIn("status: fail", self.report())
        # A second failing check must be reported alongside the first.
        write_ledger(self.repo, "f", [("C1-1", "survived", "")])
        commit(self.repo, "chore: ledger", {})
        r = self.gate()
        self.assertIn("tests: FAIL (1)", r.stdout)
        self.assertIn("sabotage: FAIL (1)", r.stdout)
        r = run_cli("--root", self.repo, "gate", "missing", "--base", self.base)
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.repo / "docs/sdd/missing").exists())

    def test_blocked_report_is_not_a_pass(self):
        self.passing()
        (self.repo / "docs/sdd/f/report.md").write_text(
            "---\nfeature: f\nstatus: blocked\n---\n\n## Summary\n\nstuck\n"
        )
        r = self.gate()
        self.assertEqual(r.returncode, 1)
        self.assertIn("gate: blocked (checks pass; the report is marked blocked)", r.stdout)
        self.assertNotIn("gate: pass", r.stdout)

    def test_error_marks_an_existing_report_failed(self):
        self.passing()
        self.assertEqual(self.gate().returncode, 0)
        self.assertIn("status: pass", self.report())
        (self.repo / "docs/sdd/f/sabotage.json").write_text("{not json")
        commit(self.repo, "chore: break ledger", {})
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        text = self.report()
        self.assertIn("status: fail", text)
        self.assertNotIn("status: pass", text)
        self.assertEqual(text.count("## Gate"), 1)
        self.assertIn("invalid JSON", text)

    def test_error_without_a_report_writes_nothing(self):
        self.passing()
        r = run_cli("--root", self.repo, "gate", "f", "--base", "no-such-ref")
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.repo / "docs/sdd/f/report.md").exists())

    def test_running_twice_leaves_one_section(self):
        self.passing()
        self.gate()
        first = self.report()
        self.gate()
        self.assertEqual((self.report(), self.report().count("## Gate")), (first, 1))


if __name__ == "__main__":
    unittest.main()
