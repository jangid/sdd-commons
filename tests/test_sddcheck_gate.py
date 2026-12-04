"""Tests for gate check 4 (the sabotage ledger) and the `gate` command."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import (
    COLLECTING_COMMAND, commit, git, make_repo, run_cli, set_test_command, write_ledger,
    write_plan, write_spec,
)

import sddcheck  # noqa: E402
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

    def passing(self, test_file="tests/test_f.py"):
        """Make every check hold: the approved spec with a fully ticked plan written
        against it, a settled ledger, a test command that loads every test file, and a
        test file naming the AC that the command loads."""
        write_plan(self.repo, "f", chunks=1, ticked=1)
        write_ledger(self.repo, "f", CAUGHT)
        # Commits the spec, plan and ledger too: the gate wants a clean tree.
        set_test_command(self.repo, COLLECTING_COMMAND)
        commit(self.repo, "test(f): cover", {test_file: "# AC-f-1\n"})

    def report(self):
        return (self.repo / "docs/sdd/f/report.md").read_text()


class SabotageTests(GateBase):
    def test_every_ticked_chunk_needs_a_ledger_entry(self):
        # C2 is ticked but the ledger holds only C1's entries; C3 is not ticked yet.
        write_plan(self.repo, "f", chunks=3, ticked=2)
        write_ledger(self.repo, "f", CAUGHT)
        self.assertEqual(check_sabotage(self.repo, "f"), ["chunk C2 has no sabotage ledger entry"])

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
        write_plan(self.repo, "f", chunks=1, ticked=1)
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
        write_plan(self.repo, "f", chunks=1, ticked=1)  # re-planned against the new spec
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

    def test_agent_worktrees_do_not_dirty_the_tree(self):
        # Workflow worktrees live under .claude/worktrees/ and may outlast the run.
        self.passing()
        wt = self.repo / ".claude/worktrees/agent-1"
        wt.mkdir(parents=True)
        (wt / "leftover.py").write_text("x = 1\n")
        self.assertEqual(run_gate(self.repo, "f", self.base).status, "pass")
        # Only that directory: anything else under .claude/ still counts.
        (self.repo / ".claude/notes.txt").write_text("x\n")
        self.assertEqual(
            run_gate(self.repo, "f", self.base).checks["integrity"],
            ["working tree has uncommitted changes: .claude/notes.txt"],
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

    def test_a_project_in_a_subdirectory_is_refused(self):
        # The project lives in `outer/proj`: check 3 would read paths relative to the
        # wrong root, so every subcommand refuses rather than check less.
        outer = make_repo(self.repo.parent / "outer")
        proj = outer / "proj"
        commit(outer, "chore: project", {
            "proj/.sdd/config.toml": (self.repo / ".sdd/config.toml").read_text(),
        })
        write_spec(proj, "f", acs=1)
        base = git(outer, "rev-parse", "HEAD")
        commit(outer, "chore: spec", {})
        with self.assertRaisesRegex(SddError, "must be the root of its git repository"):
            run_gate(proj, "f", base)
        for args in (
            ["status"], ["spec-hash", "f"], ["ac-coverage", "f"], ["sabotage", "f"],
            ["test-integrity", "--role", "implementer", "--start", base, "--head", "HEAD"],
            ["gate", "f", "--base", base], ["unfinished", "f", "--base", base],
        ):
            r = run_cli("--root", proj, *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("the project must be the root of its git repository", r.stderr, args)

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


class ApprovedStateTests(GateBase):
    """The gate checks it is reading the approved, planned and fully built state."""

    def integrity(self):
        return run_gate(self.repo, "f", self.base).checks["integrity"]

    def test_a_draft_spec_fails(self):
        self.passing()
        write_spec(self.repo, "f", acs=1, status="draft")
        write_plan(self.repo, "f", chunks=1, ticked=1)  # hash kept current: only status differs
        commit(self.repo, "docs(f): reopen", {})
        self.assertEqual(self.integrity(), ["spec.md is not approved (status: draft)"])

    def test_a_missing_plan_fails(self):
        self.passing()
        commit(self.repo, "chore: drop plan", {"docs/sdd/f/plan.md": None})
        self.assertEqual(self.integrity(), ["plan.md missing"])

    def test_a_plan_for_another_spec_fails(self):
        self.passing()
        write_plan(self.repo, "f", chunks=1, ticked=1, spec_sha="0" * 64)
        commit(self.repo, "chore: stale plan", {})
        self.assertEqual(
            self.integrity(), ["plan.md spec_sha256 does not match the spec's current hash"]
        )

    def test_an_unticked_chunk_fails(self):
        self.passing()
        write_plan(self.repo, "f", chunks=2, ticked=1)
        commit(self.repo, "chore: second chunk", {})
        self.assertEqual(self.integrity(), ["chunk C2 is not ticked in plan.md"])

    def test_a_plan_with_no_chunks_fails(self):
        self.passing()
        write_plan(self.repo, "f", chunks=0)
        commit(self.repo, "chore: empty plan", {})
        self.assertEqual(self.integrity(), ["plan.md has no chunks"])


class CollectionProbeTests(GateBase):
    """A criterion counts only when named in a file the test command really runs."""

    NOT_RUN = "tests/NOTES.md names criteria but the test command does not run it"

    def test_a_criterion_named_only_in_a_note_fails(self):
        self.passing(test_file="tests/NOTES.md")
        r = run_gate(self.repo, "f", self.base)
        self.assertEqual(r.status, "fail")
        self.assertEqual(r.checks["coverage"], [self.NOT_RUN, "AC-f-1"])
        self.assertEqual(r.probed, ["tests/NOTES.md"])

    def test_a_collected_test_file_passes(self):
        self.passing()
        r = run_gate(self.repo, "f", self.base)
        self.assertEqual((r.status, r.checks["coverage"]), ("pass", []))
        self.assertEqual(r.probed, ["tests/test_f.py"])
        write_gate(self.repo, "f", r)
        self.assertIn("- probed test files:\n  - tests/test_f.py\n", self.report())

    def test_a_criterion_also_named_in_a_run_file_stays_covered(self):
        self.passing()
        commit(self.repo, "test(f): notes", {"tests/NOTES.md": "AC-f-1 is covered\n"})
        self.assertEqual(run_gate(self.repo, "f", self.base).checks["coverage"], [self.NOT_RUN])

    def test_files_are_byte_identical_afterwards(self):
        self.passing()
        commit(self.repo, "test(f): notes", {"tests/NOTES.md": "AC-f-1 is covered\n"})
        paths = ("tests/test_f.py", "tests/NOTES.md")
        before = {p: (self.repo / p).read_bytes() for p in paths}
        run_gate(self.repo, "f", self.base)
        for p, data in before.items():
            self.assertEqual((self.repo / p).read_bytes(), data, p)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_the_file_is_restored_even_when_the_test_command_raises(self):
        self.passing()
        path = self.repo / "tests/test_f.py"
        before = path.read_bytes()
        real, shell_calls = subprocess.run, []

        def fake(cmd, *args, **kwargs):
            # The first shell run is gate check 1; the second is the probe: make it raise.
            if kwargs.get("shell"):
                shell_calls.append(cmd)
                if len(shell_calls) > 1:
                    raise OSError("the shell vanished")
            return real(cmd, *args, **kwargs)

        with mock.patch.object(sddcheck.subprocess, "run", fake):
            with self.assertRaises(SddError):
                run_gate(self.repo, "f", self.base)
        self.assertEqual(len(shell_calls), 2)
        self.assertEqual(path.read_bytes(), before)

    def test_a_gate_terminated_mid_probe_restores_the_file(self):
        # A Bash timeout sends SIGTERM (a closed terminal SIGHUP). The test command
        # sends it to the gate itself ($PPID of the shell), but only while the probe
        # has the file overwritten, so check 1 passes first.
        for sig in ("TERM", "HUP"):
            with self.subTest(sig=sig):
                self.setUp()
                self.passing()
                cmd = f"if grep -q 'collection probe' tests/test_f.py; then kill -{sig} $PPID; sleep 5; fi"
                set_test_command(self.repo, cmd)
                path = self.repo / "tests/test_f.py"
                before = path.read_bytes()
                r = run_cli("--root", self.repo, "gate", "f", "--base", self.base)
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(git(self.repo, "status", "--porcelain"), "")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("interrupted", r.stderr)
                # Printed before the first overwrite, for a SIGKILL nothing can catch.
                self.assertIn("git checkout -- tests/test_f.py", r.stdout)

    def test_the_probe_puts_the_previous_signal_handlers_back(self):
        import signal
        self.passing()
        before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP))
        run_gate(self.repo, "f", self.base)
        self.assertEqual((signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)), before)

    def test_the_probe_runs_only_when_the_tests_pass_and_the_tree_is_clean(self):
        self.passing()
        set_test_command(self.repo, "false")
        r = run_gate(self.repo, "f", self.base)
        self.assertIsNone(r.probed)
        write_gate(self.repo, "f", r)
        self.assertIn("- probed test files: not run", self.report())
        set_test_command(self.repo, COLLECTING_COMMAND)
        (self.repo / "scratch.txt").write_text("x\n")
        self.assertIsNone(run_gate(self.repo, "f", self.base).probed)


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
