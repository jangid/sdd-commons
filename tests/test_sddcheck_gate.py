"""Tests for gate check 4 (the sabotage ledger), the gate, `amendment`, `verify-all`,
`status` and the refusals every subcommand makes."""
import dataclasses
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import (
    COLLECTING_COMMAND,
    _set_frontmatter,
    approve,
    commit,
    git,
    make_repo,
    run_cli,
    set_test_command,
    write_area,
    write_change,
    write_ledger,
    write_plan,
    write_run,
)

import sddcheck  # noqa: E402
from sddcheck import (  # noqa: E402
    SABOTAGE_OUTCOMES,
    GateResult,
    SddError,
    amendment as full_amendment,
    check_sabotage,
    load_config,
    run_gate,
    verify_all,
    write_gate,
)

CAUGHT = [("C1-1", "caught", ""), ("C1-2", "test-added", "")]
EDITED = "the contract was edited after approval; approve it again with sdd:spec"
PLAN_STALE = "plan.md contract_sha256 does not match the contract's current hash"
NO_CHUNKS = "the plan has no chunks but the contract changes criteria"


class GateBase(unittest.TestCase):
    """A repository holding change `c`, approved, which adds criterion AC-p-1."""

    def setUp(self):
        self.make()

    def make(self, command=COLLECTING_COMMAND, before=None):
        """Build the repository afresh.

        The test command is set before the base: `.sdd/config.toml` may not change
        after it (check 3). `before(repo)`, when given, writes more files that are
        committed with it, so they are part of the specification and tests the change
        starts from.
        """
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = make_repo(Path(t.name) / "r")
        set_test_command(self.repo, command)
        if before is not None:
            before(self.repo)
            if git(self.repo, "status", "--porcelain"):  # `before` may have committed
                commit(self.repo, "chore: what the change starts from", {})
        self.base = git(self.repo, "rev-parse", "HEAD")
        write_area(self.repo, "p", {1: "Behaviour 1 holds."})
        write_change(self.repo, "c", base=self.base)
        approve(self.repo, "c")

    def passing(self, test_file="tests/test_c.py"):
        """Make every check hold: a fully ticked plan written against the approved
        contract, a settled ledger, and a test file naming AC-p-1 that the (collecting)
        test command loads, committed by the change's test writer."""
        write_plan(self.repo, "c", chunks=1, ticked=1)
        write_ledger(self.repo, "c", CAUGHT)
        commit(self.repo, "chore(c): plan", {})
        commit(self.repo, "test(c): cover", {test_file: "# AC-p-1\n"})

    def report(self):
        return (self.repo / "docs/sdd/changes/c/report.md").read_text()


def area_q(repo):
    """An area the change does not touch, named only in a note the test command never
    runs: covered by the static scan, caught only by a probe that reaches it."""
    write_area(repo, "q", {1: "Q holds."})
    commit(repo, "test: q", {"tests/notes_q.md": "AC-q-1 is checked by hand\n"})


def amendment(root, change):
    """The additive part of `amendment`'s verdict; `ScopedAmendmentTests` reads the rest."""
    got = full_amendment(root, change)
    return {k: got[k] for k in ("additive", "added", "left_open_added")}


class SabotageTests(GateBase):
    def test_the_outcomes(self):
        self.assertEqual(
            SABOTAGE_OUTCOMES,
            ("caught", "test-added", "equivalent", "survived", "unspecified", "crashed"),
        )

    def test_every_ticked_chunk_needs_a_ledger_entry(self):
        # C2 is ticked but the ledger holds only C1's entries; C3 is not ticked yet.
        write_plan(self.repo, "c", chunks=3, ticked=2)
        write_ledger(self.repo, "c", CAUGHT)
        self.assertEqual(check_sabotage(self.repo, "c"), ["chunk C2 has no sabotage ledger entry"])

    def test_a_crashed_entry_is_not_open_but_is_no_entry_for_its_chunk(self):
        # An edit that crashed the suite ran no test: nothing to settle, nothing shown.
        write_plan(self.repo, "c", chunks=2, ticked=2)
        write_ledger(self.repo, "c", [
            ("C1-1", "crashed", "the suite failed"), ("C1-2", "caught", ""),
            ("C2-1", "crashed", "the suite failed"),
        ])
        self.assertEqual(
            check_sabotage(self.repo, "c"), ["chunk C2 has only crashed sabotage entries"]
        )
        self.assertEqual(
            sddcheck.crashed_edits(self.repo, "c"), ["C1-1 (chunk C1)", "C2-1 (chunk C2)"]
        )

    def test_the_gate_lists_crashed_edits_without_failing_on_them(self):
        self.passing()
        write_ledger(self.repo, "c", [("C1-1", "caught", ""), ("C1-2", "crashed", "it crashed")])
        commit(self.repo, "chore(c): close C1", {})
        r = run_gate(self.repo, "c")
        self.assertEqual((r.status, r.crashed), ("pass", ["C1-2 (chunk C1)"]))
        write_gate(self.repo, "c", r)
        text = self.report()
        self.assertIn("- sabotage: pass", text)
        self.assertIn("- crashed sabotage edits: these judged nothing", text)
        self.assertIn("  - C1-2 (chunk C1)", text)
        # A ledger with none says nothing of them.
        write_gate(self.repo, "c", dataclasses.replace(r, crashed=[]))
        self.assertNotIn("crashed", self.report())

    def test_status_prints_each_open_question_after_its_change(self):
        # The close commit of a chunk writes its entries, so the questions are on disk
        # while the later chunks are still unticked.
        write_plan(self.repo, "c", chunks=2, ticked=1)
        ledger = {"entries": [
            {"id": "C1-1", "chunk": "C1", "behaviour": "b", "outcome": "caught", "reason": ""},
            {"id": "C1-2", "chunk": "C1", "behaviour": "b", "outcome": "unspecified",
             "reason": "", "question": "Which order\nshould ties take?"},
        ]}
        (self.repo / "docs/sdd/changes/c/sabotage.json").write_text(json.dumps(ledger))
        commit(self.repo, "chore(c): close C1", {})
        lines = run_cli("--root", self.repo, "status").stdout.splitlines()
        self.assertEqual(
            lines[:2], ["c\tbuilding", "question\tc\tC1-2\tWhich order should ties take?"]
        )
        # Named, a change still prints its phase line alone.
        self.assertEqual(run_cli("--root", self.repo, "status", "c").stdout, "c\tbuilding\n")

    def test_open_entries(self):
        write_ledger(self.repo, "c", [
            ("C1-1", "caught", ""), ("C1-2", "survived", ""),
            ("C1-3", "equivalent", ""), ("C1-4", "equivalent", "dead branch"),
        ])
        self.assertEqual(
            check_sabotage(self.repo, "c"),
            ["C1-2 (survived)", "C1-3 (equivalent with no reason)"],
        )

    def test_unspecified_entry_fails_the_sabotage_check(self):
        write_ledger(self.repo, "c", [
            ("C1-1", "caught", ""), ("C1-2", "unspecified", "callers could see the order"),
        ])
        self.assertEqual(check_sabotage(self.repo, "c"), ["C1-2 (unspecified)"])
        # At the gate it is the only failing check: the build continued past it.
        self.passing()
        write_ledger(self.repo, "c", [("C1-1", "caught", ""), ("C1-2", "unspecified", "")])
        commit(self.repo, "chore(c): close C1", {})
        r = run_gate(self.repo, "c")
        self.assertEqual(
            (r.status, {k: v for k, v in r.checks.items() if v}),
            ("fail", {"sabotage": ["C1-2 (unspecified)"]}),
        )

    def test_blank_reason_and_unknown_outcome_are_open(self):
        write_ledger(self.repo, "c", [("C1-1", "equivalent", "  "), ("C1-2", "pending", "")])
        self.assertEqual(
            check_sabotage(self.repo, "c"),
            ["C1-1 (equivalent with no reason)", "C1-2 (unknown outcome 'pending')"],
        )

    def test_empty_ledger_is_a_finding(self):
        write_ledger(self.repo, "c", [])
        self.assertEqual(check_sabotage(self.repo, "c"), ["sabotage.json has no entries"])

    def test_missing_file(self):
        self.assertEqual(check_sabotage(self.repo, "c"), ["sabotage.json missing"])

    def test_malformed_ledger_is_a_config_error(self):
        path = self.repo / "docs/sdd/changes/c/sabotage.json"
        for text in ("{not json", '{"entries": 3}', "[]", '{"entries": ["x"]}'):
            path.write_text(text)
            with self.assertRaises(SddError):
                check_sabotage(self.repo, "c")
            r = run_cli("--root", self.repo, "sabotage", "c")
            self.assertEqual(r.returncode, 2)

    def test_cli(self):
        write_ledger(self.repo, "c", [("C1-1", "survived", "")])
        r = run_cli("--root", self.repo, "sabotage", "c")
        self.assertEqual((r.returncode, r.stdout), (1, "C1-1 (survived)\n"))
        write_ledger(self.repo, "c", CAUGHT)
        r = run_cli("--root", self.repo, "sabotage", "c")
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class RunGateTests(GateBase):
    def test_gate_passes_on_a_complete_change(self):
        self.passing()
        r = run_gate(self.repo, "c")
        self.assertEqual(r.status, "pass")
        self.assertTrue(r.passed)
        self.assertEqual(r.checks, {"tests": [], "coverage": [], "integrity": [], "sabotage": []})
        # Through the command: an earlier `fail` in the report is rewritten to `pass`.
        (self.repo / "docs/sdd/changes/c/report.md").write_text(
            "---\nchange: c\nstatus: fail\n---\n\n## Summary\n\nbuilt\n"
        )
        cli = run_cli("--root", self.repo, "gate", "c")
        self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
        self.assertIn("gate: pass", cli.stdout)
        self.assertIn("status: pass", self.report())
        self.assertNotIn("status: fail", self.report())

    def test_gate_refuses_contract_edited_after_approval(self):
        self.passing()
        write_area(self.repo, "p", {1: "Behaviour 1 holds, reworded."})
        commit(self.repo, "docs(c): reword", {})
        r = run_gate(self.repo, "c")
        self.assertFalse(r.passed)
        self.assertTrue(any("edited after approval" in f for f in r.findings))
        self.assertIn(EDITED, r.checks["integrity"])

    def test_an_edit_to_the_note_is_an_edit_to_the_contract(self):
        self.passing()
        note = self.repo / "docs/sdd/changes/c/change.md"
        note.write_text(note.read_text().replace("Make c happen.", "Make c happen, faster."))
        commit(self.repo, "docs(c): intent", {})
        self.assertIn(EDITED, run_gate(self.repo, "c").checks["integrity"])

    def test_test_command_failure_modes(self):
        self.passing()
        for cmd, expected in (
            ("false", ["exit 1"]), ("true && false", ["exit 1"]),
            ("no-such-command-xyz", ["exit 127"]),
        ):
            set_test_command(self.repo, cmd)
            self.assertEqual(run_gate(self.repo, "c").checks["tests"], expected)

    def test_reports_every_failing_check_not_only_the_first(self):
        self.make("false")
        write_plan(self.repo, "c", chunks=1, ticked=1)
        write_ledger(self.repo, "c", [("C1-1", "survived", "")])
        commit(self.repo, "chore(c): plan", {})  # no test names AC-p-1
        r = run_gate(self.repo, "c")
        failing = sorted(k for k, v in r.checks.items() if v)
        self.assertEqual((r.status, failing), ("fail", ["coverage", "sabotage", "tests"]))

    def test_integrity_findings_and_changed_existing_tests_are_carried(self):
        self.passing()
        self.assertEqual(run_gate(self.repo, "c").changed_tests, [])
        sha = commit(self.repo, "fix(c): weaken", {"tests/test_app.py": "weak = 1\n"})
        r = run_gate(self.repo, "c")
        self.assertEqual(
            (r.status, r.checks["integrity"]),
            ("fail", [f"{sha[:7]} tests/test_app.py (not a test(c): commit)"]),
        )
        self.assertEqual(r.changed_tests, ["tests/test_app.py"])
        write_gate(self.repo, "c", r)
        self.assertIn("- changed existing tests:\n  - tests/test_app.py\n", self.report())
        self.assertNotIn("allowed test changes", self.report())

    def test_changed_existing_tests_lists_deleted_and_renamed_tests_by_their_old_path(self):
        self.make(before=lambda repo: commit(repo, "test: more", {"tests/test_b.py": "b = 1\n"}))
        self.passing()
        git(self.repo, "mv", "tests/test_b.py", "tests/test_moved.py")
        commit(self.repo, "fix(c): move", {"tests/test_app.py": None})
        self.assertEqual(
            run_gate(self.repo, "c").changed_tests, ["tests/test_app.py", "tests/test_b.py"]
        )

    def test_modified_tracked_test_fails_integrity(self):
        self.passing()
        (self.repo / "tests/test_app.py").write_text("weakened = 'uncommitted'\n")
        r = run_gate(self.repo, "c")
        self.assertEqual(r.status, "fail")
        self.assertEqual(
            r.checks["integrity"], ["working tree has uncommitted changes: tests/test_app.py"]
        )

    def test_untracked_file_fails_integrity(self):
        self.passing()
        (self.repo / "scratch.txt").write_text("x\n")
        self.assertEqual(
            run_gate(self.repo, "c").checks["integrity"],
            ["working tree has uncommitted changes: scratch.txt"],
        )

    def test_agent_worktrees_do_not_dirty_the_tree(self):
        # Workflow worktrees live under .claude/worktrees/ and may outlast the run.
        self.passing()
        wt = self.repo / ".claude/worktrees/agent-1"
        wt.mkdir(parents=True)
        (wt / "leftover.py").write_text("x = 1\n")
        self.assertEqual(run_gate(self.repo, "c").status, "pass")
        # Only that directory: anything else under .claude/ still counts.
        (self.repo / ".claude/notes.txt").write_text("x\n")
        self.assertEqual(
            run_gate(self.repo, "c").checks["integrity"],
            ["working tree has uncommitted changes: .claude/notes.txt"],
        )

    def test_staged_rename_reports_both_paths(self):
        self.passing()
        git(self.repo, "mv", "tests/test_app.py", "moved.py")
        found = run_gate(self.repo, "c").checks["integrity"]
        self.assertEqual(sorted(found), [
            "working tree has uncommitted changes: moved.py",
            "working tree has uncommitted changes: tests/test_app.py",
        ])

    def test_rename_onto_the_report_still_reports_the_source(self):
        self.passing()
        git(self.repo, "mv", "tests/test_app.py", "docs/sdd/changes/c/report.md")
        r = run_gate(self.repo, "c")
        self.assertEqual(r.status, "fail")
        self.assertEqual(
            r.checks["integrity"], ["working tree has uncommitted changes: tests/test_app.py"]
        )

    def test_a_project_in_a_subdirectory_is_refused(self):
        # The project lives in `outer/proj`: check 3 would read paths relative to the
        # wrong root, so every subcommand refuses rather than check less.
        outer = make_repo(self.repo.parent / "outer")
        proj = outer / "proj"
        commit(outer, "chore: project", {
            "proj/.sdd/config.toml": (self.repo / ".sdd/config.toml").read_text(),
            "proj/docs/.sdd-version": "6\n",
        })
        write_area(proj, "p", {1: "one"})
        write_change(proj, "c")
        base = git(outer, "rev-parse", "HEAD")
        commit(outer, "chore: change", {})
        with self.assertRaisesRegex(SddError, "must be the root of its git repository"):
            run_gate(proj, "c", base)
        for args in all_subcommands(base):
            r = run_cli("--root", proj, *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("the project must be the root of its git repository", r.stderr, args)

    def test_base_defaults_to_the_notes_and_is_recorded_as_the_resolved_sha(self):
        self.passing()
        self.assertEqual(run_gate(self.repo, "c").base, self.base)
        git(self.repo, "branch", "start", self.base)
        r = run_gate(self.repo, "c", "start")
        self.assertEqual(r.base, self.base)
        write_gate(self.repo, "c", r)
        self.assertIn(f"base: {self.base}", self.report())

    def test_a_note_without_a_base_is_an_error(self):
        self.passing()
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"base": ""})
        commit(self.repo, "docs(c): lose the base", {})
        with self.assertRaisesRegex(SddError, "no `base:`"):
            run_gate(self.repo, "c")

    def test_the_changes_own_report_does_not_dirty_the_tree(self):
        self.passing()
        report = self.repo / "docs/sdd/changes/c/report.md"
        report.write_text("---\nchange: c\n---\n")  # untracked
        self.assertEqual(run_gate(self.repo, "c").status, "pass")
        commit(self.repo, "chore(c): report", {})
        report.write_text("---\nchange: c\nstatus: fail\n---\n")  # modified
        self.assertEqual(run_gate(self.repo, "c").status, "pass")

    def test_gate_twice_in_a_row_passes_both_times(self):
        self.passing()
        for _ in range(2):
            r = run_gate(self.repo, "c")
            self.assertEqual(r.status, "pass")
            write_gate(self.repo, "c", r)

    def test_test_output_is_captured(self):
        self.make("echo noisy-output")
        self.passing()
        r = run_cli("--root", self.repo, "gate", "c")
        self.assertNotIn("noisy-output", r.stdout + r.stderr)


class ApprovedStateTests(GateBase):
    """The gate checks it is reading the approved contract, planned and fully built."""

    def integrity(self, change="c"):
        return run_gate(self.repo, change).checks["integrity"]

    def test_a_draft_note_fails(self):
        self.passing()
        # Frontmatter only: the contract hash is unchanged, so only the status differs.
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"status": "draft"})
        commit(self.repo, "docs(c): reopen", {})
        self.assertEqual(self.integrity(), ["change.md is not approved (status: draft)"])

    def test_an_edited_contract_also_makes_the_plan_stale_in_that_order(self):
        self.passing()
        write_area(self.repo, "p", {1: "Behaviour 1 holds, reworded."})
        commit(self.repo, "docs(c): reword", {})
        self.assertEqual(self.integrity(), [EDITED, PLAN_STALE])

    def build(self, change):
        """Approve, plan, tick and settle `change` (already written), on top of `c`."""
        approve(self.repo, change)
        write_plan(self.repo, change, chunks=1, ticked=1)
        write_ledger(self.repo, change, CAUGHT)
        commit(self.repo, f"chore({change}): plan", {})

    def test_an_empty_contract_fails(self):
        self.passing()
        write_change(self.repo, "e")  # based at HEAD, where nothing else changes
        self.build("e")
        self.assertEqual(self.integrity("e"), [
            "the contract is empty: the change adds, modifies and removes no criterion "
            "or left-open line and names no defect"
        ])

    def test_a_defect_or_a_left_open_line_alone_is_a_contract(self):
        self.passing()
        write_change(self.repo, "d", defects=["AC-p-1 fails for 0: expected 1, got 2"])
        self.build("d")
        self.assertEqual(self.integrity("d"), [])
        write_change(self.repo, "l")
        write_area(self.repo, "p", {1: "Behaviour 1 holds."}, left_open=["the wording of errors"])
        self.build("l")
        self.assertEqual(self.integrity("l"), [])

    RUN_OTHER_TESTS = (
        "a run may not approve a change that lists other tests to change beyond those "
        "its run plan named for it: tests/test_app.py"
    )

    def test_a_run_may_not_approve_a_change_listing_other_tests(self):
        # `## Other tests that change` licenses the test writer to alter old tests
        # that name no criterion: only the operator may grant that (design §7.7).
        self.passing()
        for by in ("operator", "run"):
            with self.subTest(by=by):
                name = f"o-{by}"
                write_change(self.repo, name, defects=["AC-p-1 fails for 0"],
                             other_tests=["tests/test_app.py"])
                approve(self.repo, name, by=by)
                write_plan(self.repo, name, chunks=1, ticked=1)
                write_ledger(self.repo, name, CAUGHT)
                commit(self.repo, f"chore({name}): plan", {})
                found = self.integrity(name)
                if by == "run":
                    self.assertEqual(found, [self.RUN_OTHER_TESTS])
                else:
                    self.assertEqual(found, [])
        # A run-approved change listing none is fine.
        write_change(self.repo, "n", defects=["AC-p-1 fails for 0"])
        approve(self.repo, "n", by="run")
        write_plan(self.repo, "n", chunks=1, ticked=1)
        write_ledger(self.repo, "n", CAUGHT)
        commit(self.repo, "chore(n): plan", {})
        self.assertEqual(self.integrity("n"), [])

    def run_change(self, name, plan_cell, listed, status="approved", plan_after=False):
        """A run plan naming `plan_cell` as change `name`'s old tests, then the change
        approved by the run listing `listed`, built and ticked; its integrity findings.
        `plan_after` writes the plan only after the change's base."""
        if not plan_after:
            write_run(self.repo, "r", [name], status=status, other_tests={name: plan_cell})
            commit(self.repo, "docs(r): plan run", {})
        write_change(self.repo, name, defects=["AC-p-1 fails for 0"], other_tests=listed)
        if plan_after:
            write_run(self.repo, "r", [name], status=status, other_tests={name: plan_cell})
        approve(self.repo, name, by="run")
        write_plan(self.repo, name, chunks=1, ticked=1)
        write_ledger(self.repo, name, CAUGHT)
        commit(self.repo, f"chore({name}): plan", {})
        return self.integrity(name)

    def test_a_run_may_approve_the_other_tests_its_plan_named_for_the_change(self):
        self.passing()
        both = "`tests/test_app.py`, tests/test_old.py"
        self.assertEqual(self.run_change("a", both, ["tests/test_app.py"]), [])
        self.assertEqual(
            self.run_change("b", both, ["tests/test_old.py", "`tests/test_app.py`"]), []
        )

    def test_a_run_may_not_go_beyond_the_plan_or_borrow_another_changes_licence(self):
        self.passing()
        beyond = self.run_change("a", "tests/test_old.py", ["tests/test_old.py", "tests/test_app.py"])
        self.assertEqual(beyond, [self.RUN_OTHER_TESTS])
        # The plan names the path, but for another change.
        write_run(self.repo, "r2", ["x", "b"], other_tests={"x": "tests/test_app.py"})
        commit(self.repo, "docs(r2): plan run", {})
        write_change(self.repo, "b", defects=["AC-p-1 fails for 0"],
                     other_tests=["tests/test_app.py"])
        approve(self.repo, "b", by="run")
        write_plan(self.repo, "b", chunks=1, ticked=1)
        write_ledger(self.repo, "b", CAUGHT)
        commit(self.repo, "chore(b): plan", {})
        self.assertEqual(self.integrity("b"), [self.RUN_OTHER_TESTS])

    def test_only_an_approved_plan_as_it_stood_at_the_base_licenses(self):
        # A draft plan is not the operator's word yet; a plan written or widened
        # after the change's base may be the run's own edit.
        for name, kwargs in (("a", dict(status="draft")), ("b", dict(plan_after=True))):
            with self.subTest(**kwargs):
                self.make()
                self.passing()
                found = self.run_change(name, "tests/test_app.py", ["tests/test_app.py"], **kwargs)
                self.assertEqual(found, [self.RUN_OTHER_TESTS])

    def test_a_run_plan_may_not_change_under_a_change_the_run_approves(self):
        # Widening the plan mid-change does not license the path (the plan is read at
        # the base), and the edit itself is a finding: the plan changes between
        # changes, never under one.
        self.passing()
        self.assertEqual(self.run_change("a", "none", []), [])
        write_run(self.repo, "r", ["a"], other_tests={"a": "tests/test_app.py"})
        commit(self.repo, "docs(r): widen", {})
        self.assertEqual(self.integrity("a"), [
            "docs/sdd/runs/r/plan.md (a run's plan may not change while a change it approves is built)"
        ])
        history = run_cli("--root", self.repo, "history", "a")
        self.assertEqual(history.returncode, 1)
        self.assertIn("docs/sdd/runs/r/plan.md", history.stdout)
        # The same edit made before the next change's base is in no change's range.
        write_change(self.repo, "b", defects=["AC-p-1 fails for 0"],
                     other_tests=["tests/test_app.py"])
        write_run(self.repo, "r", ["a", "b"],
                  other_tests={"a": "tests/test_app.py", "b": "tests/test_app.py"})
        commit(self.repo, "docs(r): plan run", {})
        _set_frontmatter(self.repo / "docs/sdd/changes/b/change.md",
                         {"base": git(self.repo, "rev-parse", "HEAD")})
        approve(self.repo, "b", by="run")
        write_plan(self.repo, "b", chunks=1, ticked=1)
        write_ledger(self.repo, "b", CAUGHT)
        commit(self.repo, "chore(b): plan", {})
        self.assertEqual(self.integrity("b"), [])
        # An operator-approved change is not held to it.
        write_change(self.repo, "o", defects=["AC-p-1 fails for 0"])
        approve(self.repo, "o")
        write_run(self.repo, "r", ["a", "b", "o"])
        write_plan(self.repo, "o", chunks=1, ticked=1)
        write_ledger(self.repo, "o", CAUGHT)
        commit(self.repo, "chore(o): plan", {})
        self.assertEqual(self.integrity("o"), [])

    def test_prose_in_an_other_tests_cell_is_an_error(self):
        write_run(self.repo, "r", ["a"], other_tests={"a": "whatever the build needs"})
        with self.assertRaises(SddError):
            sddcheck.load_run(self.repo, "r")

        # A run may not license other tests; relabelling its approval `operator`
        # afterwards edits the contract (the label is in the hash), so the gate
        # refuses it as it would any edit after approval.
        self.passing()
        write_change(self.repo, "o", defects=["AC-p-1 fails for 0"],
                     other_tests=["tests/test_app.py"])
        approve(self.repo, "o", by="run")
        write_plan(self.repo, "o", chunks=1, ticked=1)
        write_ledger(self.repo, "o", CAUGHT)
        commit(self.repo, "chore(o): plan", {})
        self.assertEqual(self.integrity("o"), [self.RUN_OTHER_TESTS])
        _set_frontmatter(self.repo / "docs/sdd/changes/o/change.md", {"approved_by": "operator"})
        commit(self.repo, "docs(o): relabel", {})
        self.assertEqual(sddcheck.change_phase(self.repo, "o"), "approval-stale")
        self.assertEqual(self.integrity("o"), [EDITED, PLAN_STALE])
        self.assertNotEqual(run_cli("--root", self.repo, "gate", "o").returncode, 0)

    def test_an_approved_note_without_a_known_label_says_so(self):
        self.passing()
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"approved_by": ""})
        commit(self.repo, "docs(c): lose the label", {})
        self.assertEqual(self.integrity(), [
            "change.md is approved but its approved_by is not operator or run; "
            "approve it again with sdd:spec",
        ])

    def test_an_approved_note_without_a_hash_says_so(self):
        self.passing()
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"contract_sha256": ""})
        commit(self.repo, "docs(c): lose the hash", {})
        self.assertIn(
            "change.md is approved but has no recorded contract hash; "
            "approve it again with sdd:spec",
            self.integrity(),
        )
        self.assertNotIn(EDITED, self.integrity())

    def test_a_missing_plan_fails(self):
        self.passing()
        commit(self.repo, "chore: drop plan", {"docs/sdd/changes/c/plan.md": None})
        self.assertEqual(self.integrity(), ["plan.md missing"])

    def test_a_plan_for_another_contract_fails(self):
        self.passing()
        write_plan(self.repo, "c", chunks=1, ticked=1, contract_sha="0" * 64)
        commit(self.repo, "chore: stale plan", {})
        self.assertEqual(self.integrity(), [PLAN_STALE])

    def test_an_unticked_chunk_fails(self):
        self.passing()
        write_plan(self.repo, "c", chunks=2, ticked=1)
        commit(self.repo, "chore: second chunk", {})
        self.assertEqual(self.integrity(), ["chunk C2 is not ticked in plan.md"])

    def test_a_plan_with_no_chunks_fails_for_a_contract_that_changes_criteria(self):
        self.passing()
        write_plan(self.repo, "c", chunks=0)
        commit(self.repo, "chore: empty plan", {})
        self.assertEqual(self.integrity(), [NO_CHUNKS])
        # A defect needs a test and a fix too, so it is something to build.
        write_change(self.repo, "d", defects=["AC-p-1 fails for 0: expected 1, got 2"])
        approve(self.repo, "d")
        write_plan(self.repo, "d", chunks=0)
        commit(self.repo, "chore(d): plan", {})
        self.assertEqual(self.integrity("d"), [NO_CHUNKS])
        # And its missing ledger is still a finding.
        self.assertEqual(run_gate(self.repo, "d").checks["sabotage"], ["sabotage.json missing"])

    def left_open_only(self, name, left_open, ledger=None):
        """A change `name` on top of what is committed whose contract is only these
        left-open lines (area `p` is rewritten with them), approved and planned with no
        chunks; `ledger` (a list of entries) is written when given, else no
        sabotage.json exists."""
        write_change(self.repo, name)
        write_area(self.repo, "p", {1: "Behaviour 1 holds."}, left_open=left_open)
        approve(self.repo, name)
        write_plan(self.repo, name, chunks=0)
        if ledger is not None:
            write_ledger(self.repo, name, ledger)
        commit(self.repo, f"chore({name}): plan", {})

    def test_a_left_open_only_change_needs_no_chunk_and_no_ledger(self):
        self.passing()
        self.left_open_only("l", ["the wording of errors"])
        r = run_gate(self.repo, "l")
        self.assertEqual(r.checks, {"tests": [], "coverage": [], "integrity": [], "sabotage": []})
        self.assertEqual(sddcheck.change_phase(self.repo, "l"), "built")
        # End to end, through the command: the report reads pass.
        cli = run_cli("--root", self.repo, "gate", "l")
        self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
        self.assertIn("gate: pass", cli.stdout)
        self.assertEqual(sddcheck.change_phase(self.repo, "l"), "pass")

    def test_a_left_open_only_change_accepts_an_empty_ledger(self):
        self.passing()
        self.left_open_only("l", ["the wording of errors"], ledger=[])
        self.assertEqual(check_sabotage(self.repo, "l"), [])
        self.assertEqual(run_gate(self.repo, "l").status, "pass")

    def test_a_left_open_only_change_may_not_change_source(self):
        # Its exemption from chunks and sabotage holds only while nothing was built:
        # a source edit on its branch would reach the gate with no test or sabotage.
        self.passing()
        self.left_open_only("l", ["the wording of errors"])
        commit(self.repo, "feat(l): sneak", {"src/app.py": "x = 2\n"})
        self.assertEqual(
            self.integrity("l"), ["the contract has nothing to build, but src/app.py changed"]
        )
        self.assertEqual(run_gate(self.repo, "l").status, "fail")

    def test_a_left_open_only_change_may_not_add_a_test(self):
        self.passing()
        self.left_open_only("l", ["the wording of errors"])
        commit(self.repo, "test(l): extra", {"tests/test_l.py": "# AC-p-1\n"})
        self.assertEqual(
            self.integrity("l"), ["the contract has nothing to build, but tests/test_l.py changed"]
        )

    def test_a_left_open_only_change_reports_both_paths_of_a_rename(self):
        self.passing()
        self.left_open_only("l", ["the wording of errors"])
        content = (self.repo / "src/app.py").read_text()
        commit(self.repo, "refactor: move", {"src/app.py": None, "src/core.py": content})
        self.assertEqual(self.integrity("l"), [
            "the contract has nothing to build, but src/app.py changed",
            "the contract has nothing to build, but src/core.py changed",
        ])

    def test_a_left_open_only_change_with_only_its_documents_is_clean(self):
        # The area file, the note, the plan and the ledger are its own documents: they
        # match neither glob, so they are no finding.
        self.passing()
        self.left_open_only("l", ["the wording of errors"], ledger=[])
        commit(self.repo, "docs: a note", {"docs/notes.md": "prose\n"})
        self.assertEqual(self.integrity("l"), [])

    def test_removing_a_left_open_line_alone_also_needs_no_chunk(self):
        self.passing()
        self.left_open_only("a", ["the order of results"])  # adds the line
        self.left_open_only("r", [])  # based after it, takes it away
        self.assertEqual(self.integrity("r"), [])
        self.assertEqual(run_gate(self.repo, "r").status, "pass")


class CollectionProbeTests(GateBase):
    """A criterion counts only when named in a file the test command really runs."""

    NOT_RUN = "tests/NOTES.md names criteria but the test command does not run it"
    UNRUN = "AC-p-1 is named only by test files the test command does not run"

    def test_a_criterion_named_only_in_a_note_fails(self):
        self.passing(test_file="tests/NOTES.md")
        r = run_gate(self.repo, "c")
        self.assertEqual(r.status, "fail")
        self.assertEqual(r.checks["coverage"], [self.NOT_RUN, self.UNRUN])
        self.assertEqual(r.probed, ["tests/NOTES.md"])

    def test_a_collected_test_file_passes(self):
        self.passing()
        r = run_gate(self.repo, "c")
        self.assertEqual((r.status, r.checks["coverage"]), ("pass", []))
        self.assertEqual(r.probed, ["tests/test_c.py"])
        write_gate(self.repo, "c", r)
        self.assertIn("- probed test files:\n  - tests/test_c.py\n", self.report())

    def test_only_files_naming_a_criterion_the_change_touched_are_probed(self):
        # notes_q.md is never run, but names only AC-q-1, which the change leaves alone.
        self.make(before=area_q)
        self.passing()
        r = run_gate(self.repo, "c")
        self.assertEqual((r.status, r.probed), ("pass", ["tests/test_c.py"]))

    def test_a_criterion_also_named_in_a_run_file_stays_covered(self):
        self.passing()
        commit(self.repo, "test(c): notes", {"tests/NOTES.md": "AC-p-1 is covered\n"})
        self.assertEqual(run_gate(self.repo, "c").checks["coverage"], [self.NOT_RUN])

    def test_files_are_byte_identical_afterwards(self):
        self.passing()
        commit(self.repo, "test(c): notes", {"tests/NOTES.md": "AC-p-1 is covered\n"})
        paths = ("tests/test_c.py", "tests/NOTES.md")
        before = {p: (self.repo / p).read_bytes() for p in paths}
        run_gate(self.repo, "c")
        for p, data in before.items():
            self.assertEqual((self.repo / p).read_bytes(), data, p)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_the_file_is_restored_even_when_the_test_command_raises(self):
        self.passing()
        path = self.repo / "tests/test_c.py"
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
                run_gate(self.repo, "c")
        self.assertEqual(len(shell_calls), 2)
        self.assertEqual(path.read_bytes(), before)

    def test_a_gate_terminated_mid_probe_restores_the_file(self):
        # A Bash timeout sends SIGTERM (a closed terminal SIGHUP). The test command
        # sends it to the gate itself ($PPID of the shell), but only while the probe
        # has the file overwritten, so check 1 passes first.
        for sig in ("TERM", "HUP"):
            with self.subTest(sig=sig):
                self.make(
                    "if grep -q 'collection probe' tests/test_c.py; "
                    f"then kill -{sig} $PPID; sleep 5; fi"
                )
                self.passing()
                path = self.repo / "tests/test_c.py"
                before = path.read_bytes()
                r = run_cli("--root", self.repo, "gate", "c")
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(git(self.repo, "status", "--porcelain"), "")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("interrupted", r.stderr)
                # Printed before the first overwrite, for a SIGKILL nothing can catch.
                self.assertIn("git checkout -- tests/test_c.py", r.stdout)

    def test_the_probe_puts_the_previous_signal_handlers_back(self):
        import signal
        self.passing()
        before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP))
        run_gate(self.repo, "c")
        self.assertEqual((signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)), before)

    def test_an_ordinary_change_batches_the_probe_too(self):
        # One whole-suite run per file made a slow suite's gate take hours, so every
        # gate batches, as verify-all does: here one round proves the one file.
        self.passing()
        lines = []
        self.assertEqual(run_gate(self.repo, "c", announce=lines.append).status, "pass")
        self.assertEqual(len(lines), 2)
        self.assertIn("overwriting 1 test files together", lines[0])
        self.assertIn("git checkout -- tests/test_c.py", lines[0])
        self.assertIn("round 1: 1 test files overwritten", lines[1])
        self.assertIn("1 proven read", lines[1])

    def test_the_probe_runs_only_when_tests_coverage_and_integrity_found_nothing(self):
        self.make("false")
        self.passing()
        r = run_gate(self.repo, "c")
        self.assertIsNone(r.probed)
        write_gate(self.repo, "c", r)
        self.assertIn("- probed test files: not run", self.report())
        self.make()
        self.passing()
        (self.repo / "scratch.txt").write_text("x\n")  # integrity: the tree is not clean
        self.assertIsNone(run_gate(self.repo, "c").probed)
        self.make()
        self.passing()
        commit(self.repo, "test(c): typo", {"tests/test_typo.py": "# AC-p-9\n"})  # dangling
        r = run_gate(self.repo, "c")
        self.assertTrue(r.checks["coverage"])
        self.assertIsNone(r.probed)


class DefaultBranchMergeTests(GateBase):
    """Taking the default branch into a change branch by a merge: when it is fine, and
    when it fails the gate for good (README §Known limits)."""

    def branches(self, before=None):
        """Change `c` built and gated on branch `c`; `main` reset to where `c` left
        it (the base, or the base's parent when `before` made a set-up commit)."""
        self.make(before=before)
        self.passing()
        self.assertEqual(run_gate(self.repo, "c").status, "pass")
        git(self.repo, "branch", "-m", "main", "c")
        start = self.base if before is None else f"{self.base}~1"
        git(self.repo, "branch", "main", start)

    def merge_main(self, files, subject="test(q): cover q"):
        """On `main`: add area q with its own tests (plus `files`), then merge `main`
        into `c`."""
        git(self.repo, "checkout", "-q", "main")
        write_area(self.repo, "q", {1: "Q holds."})
        commit(self.repo, "docs(q): approve the change", {})
        commit(self.repo, subject, {"tests/test_q.py": "# AC-q-1\n", **files})
        git(self.repo, "checkout", "-q", "c")
        git(self.repo, "merge", "-q", "--no-edit", "main")

    def test_merging_a_descendant_of_the_base_needs_only_a_new_approval(self):
        self.branches()
        self.merge_main({})
        self.assertEqual(
            amendment(self.repo, "c"), {"additive": True, "added": ["AC-q-1"], "left_open_added": []}
        )
        r = run_gate(self.repo, "c")
        self.assertEqual(r.checks["integrity"], [EDITED, PLAN_STALE])
        # Draft, approve again (base unmoved), extend the plan: the gate passes.
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"status": "draft"})
        commit(self.repo, "docs(c): draft", {})
        approve(self.repo, "c")
        write_plan(self.repo, "c", chunks=2, ticked=2)
        write_ledger(self.repo, "c", CAUGHT + [("C2-1", "caught", "")])
        commit(self.repo, "chore(c): amend plan", {})
        r = run_gate(self.repo, "c")
        self.assertEqual(r.status, "pass", r.checks)

    def test_merging_a_tip_that_does_not_descend_from_the_base_fails_for_good(self):
        # The base is a set-up commit on the change branch itself, so main's tip does
        # not descend from it.
        self.branches(
            before=lambda repo: commit(repo, "chore: set up", {"docs/setup.md": "set up\n"})
        )
        self.merge_main({})
        unseen = "which does not descend from the base"
        integrity = run_gate(self.repo, "c").checks["integrity"]
        self.assertTrue(any(unseen in f for f in integrity), integrity)
        # Approving again does not help: the merge stays in the range.
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"status": "draft"})
        commit(self.repo, "docs(c): draft", {})
        approve(self.repo, "c")
        integrity = run_gate(self.repo, "c").checks["integrity"]
        self.assertTrue(any(unseen in f for f in integrity), integrity)

    def test_history_reports_such_a_merge_without_running_a_test(self):
        # What a build asks before it launches: a draft written ahead and merged with
        # the change it follows is otherwise found only by the gate, after the build.
        self.branches(
            before=lambda repo: commit(repo, "chore: set up", {"docs/setup.md": "set up\n"})
        )
        clean = run_cli("--root", self.repo, "history", "c")
        self.assertEqual((clean.returncode, clean.stdout), (0, ""), clean.stderr)
        self.merge_main({})
        # A test command that cannot pass: `history` must not need it.
        set_test_command(self.repo, "false")
        found = run_cli("--root", self.repo, "history", "c")
        self.assertEqual(found.returncode, 1, found.stderr)
        self.assertIn("which does not descend from the base", found.stdout)

    def test_merging_an_edit_of_an_existing_test_or_the_config_fails(self):
        for rel, text in (
            ("tests/test_app.py", "def test_app():\n    assert 1\n"),
            (".sdd/config.toml", None),
        ):
            with self.subTest(rel=rel):
                self.branches()
                if text is None:  # the config with one more key
                    text = (self.repo / rel).read_text() + 'focused_test_command = "x {files}"\n'
                self.merge_main({rel: text}, subject="chore: tidy")
                integrity = run_gate(self.repo, "c").checks["integrity"]
                self.assertTrue(any(rel in f for f in integrity), integrity)


class VerifyAllTests(GateBase):
    def test_verify_all_probes_every_naming_file(self):
        self.make(before=area_q)
        self.passing()
        lines = []
        found = verify_all(self.repo, load_config(self.repo), lines.append)
        self.assertEqual(found, [
            "tests/notes_q.md names criteria but the test command does not run it",
            "AC-q-1 is named only by test files the test command does not run",
        ])
        # Every naming file was probed, the change's and the untouched area's alike,
        # overwritten together first (verify-all batches the probe).
        self.assertIn("2 test files together", lines[0])
        self.assertIn("tests/notes_q.md", lines[0])
        self.assertIn("tests/test_c.py", lines[0])
        # The note is never read, so it is left to the one-at-a-time fallback.
        self.assertIn("one at a time: tests/notes_q.md", lines[-1])
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        r = run_cli("--root", self.repo, "verify-all")
        self.assertEqual(r.returncode, 1)
        self.assertIn("git checkout -- ", r.stdout)
        self.assertIn("AC-q-1 is named only by", r.stdout)

    def test_verify_all_includes_the_static_scan(self):
        found = verify_all(self.repo, load_config(self.repo))  # nothing names AC-p-1 yet
        self.assertEqual(found, ["AC-p-1 is named by no tracked test file"])
        self.passing()
        self.assertEqual(verify_all(self.repo, load_config(self.repo)), [])
        self.assertEqual(run_cli("--root", self.repo, "verify-all").returncode, 0)

    def test_the_probe_needs_a_passing_suite_and_a_clean_tree(self):
        self.make("false")
        self.passing()
        lines = []
        self.assertEqual(
            verify_all(self.repo, load_config(self.repo), lines.append),
            ["test command exits 1; the collection probe needs a passing suite"],
        )
        self.make()
        self.passing()
        (self.repo / "scratch.txt").write_text("x\n")
        self.assertEqual(
            verify_all(self.repo, load_config(self.repo), lines.append),
            ["working tree has uncommitted changes: scratch.txt"],
        )
        self.assertEqual(lines, [])  # never announced: the probe did not run


class AmendmentTests(GateBase):
    def test_amendment_additive_and_not(self):
        self.passing()  # commits plan.md: the planned delta adds AC-p-1
        self.assertEqual(
            amendment(self.repo, "c"), {"additive": True, "added": [], "left_open_added": []}
        )
        write_area(self.repo, "p", {1: "Behaviour 1 holds.", 2: "Behaviour 2 holds."})
        commit(self.repo, "docs(c): add a criterion", {})
        self.assertEqual(
            amendment(self.repo, "c"),
            {"additive": True, "added": ["AC-p-2"], "left_open_added": []},
        )
        write_area(
            self.repo, "p", {1: "Behaviour 1 holds.", 2: "Behaviour 2 holds."},
            left_open=["the wording of errors"],
        )
        commit(self.repo, "docs(c): leave a line open", {})
        self.assertEqual(
            amendment(self.repo, "c"),
            {"additive": True, "added": ["AC-p-2"],
             "left_open_added": [["p", "the wording of errors"]]},
        )
        # Rewording the planned addition is not additive; the additions still show.
        write_area(
            self.repo, "p", {1: "Behaviour 1 holds, reworded.", 2: "Behaviour 2 holds."},
            left_open=["the wording of errors"],
        )
        commit(self.repo, "docs(c): reword", {})
        self.assertEqual(
            amendment(self.repo, "c"),
            {"additive": False, "added": ["AC-p-2"],
             "left_open_added": [["p", "the wording of errors"]]},
        )
        r = run_cli("--root", self.repo, "amendment", "c")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["additive"], False)

    def start_from_q(self, repo):
        write_area(repo, "q", {1: "Q holds.", 2: "Q2 holds."}, left_open=["q's colour"])

    def amend_q(self, **kwargs):
        """Rewrite area q after the plan, commit, and return whether that was additive."""
        write_area(self.repo, "q", **kwargs)
        commit(self.repo, "docs(c): amend q", {})
        return amendment(self.repo, "c")["additive"]

    def test_touching_what_the_base_had_is_not_additive(self):
        cases = {
            "modify": dict(criteria={1: "Q holds, changed.", 2: "Q2 holds."},
                           left_open=["q's colour"]),
            "remove": dict(criteria={1: "Q holds."}, next=3, left_open=["q's colour"]),
            "close a left-open line": dict(criteria={1: "Q holds.", 2: "Q2 holds."}),
        }
        for name, kwargs in cases.items():
            with self.subTest(name):
                self.make(before=self.start_from_q)
                self.passing()
                self.assertFalse(self.amend_q(**kwargs))

    def test_dropping_a_planned_left_open_line_is_not_additive(self):
        write_area(self.repo, "p", {1: "Behaviour 1 holds."}, left_open=["the order"])
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"status": "draft"})
        approve(self.repo, "c")
        self.passing()
        write_area(self.repo, "p", {1: "Behaviour 1 holds."})
        commit(self.repo, "docs(c): close it again", {})
        self.assertFalse(amendment(self.repo, "c")["additive"])

    def test_a_new_defect_is_not_additive(self):
        self.passing()
        note = self.repo / "docs/sdd/changes/c/change.md"
        note.write_text(note.read_text().replace(
            "## Defects\n\nNone.", "## Defects\n\n- AC-p-1 fails for 0: expected 1, got 2"
        ))
        commit(self.repo, "docs(c): a defect", {})
        self.assertFalse(amendment(self.repo, "c")["additive"])

    def relist(self, *paths):
        """Rewrite the note's licensed old tests after the plan, commit, and return
        whether that was additive."""
        write_change(self.repo, "c", base=self.base, other_tests=list(paths))
        commit(self.repo, "docs(c): relist old tests", {})
        return amendment(self.repo, "c")["additive"]

    def test_licensing_one_more_old_test_is_additive_and_withdrawing_one_is_not(self):
        # A build that blocks on an old test the note did not list is amended by
        # adding its path: that must not cost the finished chunks a re-plan.
        write_change(self.repo, "c", base=self.base, other_tests=["tests/a.py"])
        approve(self.repo, "c")
        self.passing()
        self.assertTrue(self.relist("tests/a.py", "tests/b.py"))
        self.assertFalse(self.relist("tests/b.py"))
        self.assertFalse(self.relist())

    def replan(self, in_place):
        """Re-approve the contract as it stands and re-plan against the new hash: the
        plan rewritten in place, or removed and written again by a new `plan` commit."""
        approve(self.repo, "c")
        if not in_place:
            commit(self.repo, "chore(c): re-plan", {"docs/sdd/changes/c/plan.md": None})
        write_plan(self.repo, "c", chunks=1, ticked=0)
        commit(self.repo, "chore(c): re-plan" if in_place else "chore(c): plan", {})

    def test_the_planned_delta_is_the_plan_in_force_after_a_re_plan(self):
        for in_place in (True, False):
            with self.subTest(in_place=in_place):
                self.make()
                self.passing()  # planned for text A
                write_area(self.repo, "p", {1: "Behaviour 1 holds, as B."})
                commit(self.repo, "docs(c): reword to B", {})
                self.replan(in_place)
                # Nothing has changed since the plan now in force.
                self.assertEqual(
                    amendment(self.repo, "c"),
                    {"additive": True, "added": [], "left_open_added": []},
                )
                # Rewording back to A changes a planned criterion's text.
                write_area(self.repo, "p", {1: "Behaviour 1 holds."})
                commit(self.repo, "docs(c): reword back to A", {})
                self.assertFalse(amendment(self.repo, "c")["additive"])

    def test_a_second_amendment_is_measured_from_the_amend_plan_commit(self):
        self.passing()
        write_area(self.repo, "p", {1: "Behaviour 1 holds.", 2: "Behaviour 2 holds."})
        commit(self.repo, "docs(c): add AC-p-2", {})
        approve(self.repo, "c")
        write_plan(self.repo, "c", chunks=2, ticked=1)  # takes the new hash
        commit(self.repo, "chore(c): amend plan", {})
        write_area(
            self.repo, "p",
            {1: "Behaviour 1 holds.", 2: "Behaviour 2 holds.", 3: "Behaviour 3 holds."},
        )
        commit(self.repo, "docs(c): add AC-p-3", {})
        self.assertEqual(
            amendment(self.repo, "c"),
            {"additive": True, "added": ["AC-p-3"], "left_open_added": []},
        )

    def test_reordering_defects_or_licensed_tests_is_still_additive(self):
        write_change(
            self.repo, "c", base=self.base,
            defects=["AC-p-1 fails for 0", "AC-p-9 fails for 1"],
            other_tests=["tests/a.py", "tests/b.py"],
        )
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"status": "draft"})
        approve(self.repo, "c")
        self.passing()
        write_area(self.repo, "q", {1: "Q holds."})
        write_change(
            self.repo, "c", base=self.base,
            defects=["AC-p-9 fails for 1", "AC-p-1 fails for 0"],
            other_tests=["tests/b.py", "tests/a.py"],
        )
        commit(self.repo, "docs(c): reorder and add AC-q-1", {})
        self.assertEqual(
            amendment(self.repo, "c"),
            {"additive": True, "added": ["AC-q-1"], "left_open_added": []},
        )

    def test_a_plan_without_a_contract_hash_is_an_error(self):
        self.passing()
        write_plan(self.repo, "c", chunks=1, ticked=1, contract_sha="")
        commit(self.repo, "chore(c): lose the plan's hash", {})
        with self.assertRaisesRegex(SddError, "no `contract_sha256`"):
            amendment(self.repo, "c")

    def test_no_committed_plan_is_an_error(self):
        with self.assertRaisesRegex(SddError, "no committed plan.md"):
            amendment(self.repo, "c")
        self.assertEqual(run_cli("--root", self.repo, "amendment", "c").returncode, 2)


class ScopedAmendmentTests(GateBase):
    """What a non-additive amendment costs: only the chunks naming what it changed."""

    TEXTS = {1: "Behaviour 1 holds.", 2: "Behaviour 2 holds.", 3: "Behaviour 3 holds.",
             4: "Behaviour 4 holds."}

    def planned(self, ticked, depends=None, left_open=None):
        """Change `c` adding AC-p-1..4, a chunk each, those in `ticked` built."""
        write_area(self.repo, "p", self.TEXTS, left_open=left_open or ())
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"status": "draft"})
        approve(self.repo, "c")
        write_plan(self.repo, "c", chunks=4, ticked=ticked,
                   acs=[f"AC-p-{n}" for n in range(1, 5)],
                   depends=depends or ["none"] * 4)
        commit(self.repo, "chore(c): plan", {})

    def scope(self, texts=None, **kwargs):
        if texts is not None:
            write_area(self.repo, "p", texts, **kwargs)
            commit(self.repo, "docs(c): amend", {})
        got = full_amendment(self.repo, "c")
        return got["scoped"], got["redo"], got["cover"]

    def test_rewording_a_parked_chunks_criterion_costs_only_that_chunk(self):
        self.planned(ticked=[1, 2, 4])
        got = self.scope({**self.TEXTS, 3: "Behaviour 3 holds, reworded."})
        self.assertEqual(got, (True, ["C3"], ["AC-p-3"]))
        self.assertFalse(full_amendment(self.repo, "c")["additive"])

    def test_a_chunk_depending_on_one_planned_again_goes_with_it(self):
        self.planned(ticked=[1, 2, 3], depends=["none", "C1", "none", "C2"])
        got = self.scope({**self.TEXTS, 1: "Behaviour 1 holds, reworded."})
        self.assertEqual(got, (True, ["C1", "C2", "C4"], ["AC-p-1", "AC-p-2", "AC-p-4"]))

    def test_a_new_criterion_alongside_is_covered_too(self):
        self.planned(ticked=[1, 2])
        got = self.scope({**self.TEXTS, 3: "Behaviour 3 holds, reworded.", 5: "Behaviour 5 holds."})
        self.assertEqual(got, (True, ["C3"], ["AC-p-3", "AC-p-5"]))

    def test_withdrawing_what_no_chunk_built_is_scoped_and_what_one_built_is_not(self):
        self.planned(ticked=[1, 2])
        three = {n: t for n, t in self.TEXTS.items() if n != 3}
        # AC-p-3's chunk was never built: nothing of it is on the branch.
        self.assertEqual(self.scope(three, next=5), (True, ["C3"], []))
        # AC-p-1's was: its code and tests are there, and no chunk would take them out.
        gone = {n: t for n, t in three.items() if n != 1}
        self.assertEqual(self.scope(gone, next=5), (False, [], []))

    def test_nothing_built_that_would_be_kept_is_a_full_re_plan(self):
        self.planned(ticked=[1])
        got = self.scope({**self.TEXTS, 1: "Behaviour 1 holds, reworded."})
        self.assertEqual(got, (False, [], []))

    def test_removing_a_left_open_line_cannot_be_pinned_to_a_chunk(self):
        self.planned(ticked=[1, 2], left_open=["the order"])
        got = self.scope({**self.TEXTS, 3: "Behaviour 3 holds, reworded."})
        self.assertEqual(got, (False, [], []))

    def test_an_additive_amendment_is_not_scoped(self):
        self.planned(ticked=[1, 2])
        self.assertEqual(self.scope({**self.TEXTS, 5: "Behaviour 5 holds."}), (False, [], []))


class WriteGateTests(GateBase):
    CLEAN = {"tests": [], "coverage": [], "integrity": [], "sabotage": []}

    def test_sets_status_and_section(self):
        write_gate(self.repo, "c", GateResult("pass", dict(self.CLEAN), []))
        text = self.report()
        self.assertTrue(text.startswith("---\nchange: c\nstatus: pass\n---\n"))
        self.assertEqual(text.count("## Gate"), 1)
        for name in self.CLEAN:
            self.assertIn(f"- {name}: pass", text)
        self.assertIn("- changed existing tests: none", text)

    def test_records_base_and_head(self):
        result = GateResult("pass", dict(self.CLEAN), [], base="b" * 40, head="h" * 40)
        write_gate(self.repo, "c", result)
        write_gate(self.repo, "c", result)  # replaced, not duplicated
        text = self.report()
        self.assertEqual((text.count("base: " + "b" * 40), text.count("head: " + "h" * 40)), (1, 1))

    def test_run_gate_result_carries_base_and_head(self):
        self.passing()
        r = run_gate(self.repo, "c")
        self.assertEqual((r.base, r.head), (self.base, git(self.repo, "rev-parse", "HEAD")))

    def test_lists_findings_and_changed_tests(self):
        checks = {**self.CLEAN, "coverage": ["AC-p-1 x", "AC-p-2 y"]}
        write_gate(self.repo, "c", GateResult("fail", checks, ["tests/test_app.py"]))
        text = self.report()
        self.assertIn("status: fail", text)
        self.assertIn("- coverage:\n  - AC-p-1 x\n  - AC-p-2 y\n", text)
        self.assertIn("- changed existing tests:\n  - tests/test_app.py\n", text)

    def test_idempotent_and_preserves_other_sections(self):
        (self.repo / "docs/sdd/changes/c/report.md").write_text(
            "---\nchange: c\nstatus: fail\n---\n\n## Summary\n\nhello\n\n"
            "## Gate\n\nstale\n\n## Counts\n\nn=1\n"
        )
        result = GateResult("pass", dict(self.CLEAN), [])
        write_gate(self.repo, "c", result)
        first = self.report()
        write_gate(self.repo, "c", result)
        self.assertEqual(self.report(), first)
        self.assertEqual(first.count("## Gate"), 1)
        self.assertNotIn("stale", first)
        self.assertIn("status: pass", first)
        self.assertIn("## Summary\n\nhello", first)
        self.assertIn("## Counts\n\nn=1", first)

    def test_keeps_blocked(self):
        (self.repo / "docs/sdd/changes/c/report.md").write_text(
            "---\nchange: c\nstatus: blocked\n---\n\n## Summary\n\nstuck\n"
        )
        write_gate(self.repo, "c", GateResult("pass", dict(self.CLEAN), []))
        text = self.report()
        self.assertIn("status: blocked", text)
        self.assertNotIn("status: pass", text)
        self.assertEqual(text.count("## Gate"), 1)

    def test_report_without_frontmatter_gains_it(self):
        (self.repo / "docs/sdd/changes/c/report.md").write_text("## Summary\n\nbare\n")
        write_gate(self.repo, "c", GateResult("fail", {**self.CLEAN, "tests": ["exit 1"]}, []))
        self.assertTrue(self.report().startswith("---\nchange: c\nstatus: fail\n---\n"))
        self.assertIn("bare", self.report())


class GateCliTests(GateBase):
    def gate(self, *extra):
        return run_cli("--root", self.repo, "gate", "c", *extra)

    def test_exit_codes(self):
        self.passing()
        r = self.gate("--base", self.base)
        self.assertEqual(r.returncode, 0)
        self.assertIn("gate: pass", r.stdout)
        self.assertIn("status: pass", self.report())
        set_test_command(self.repo, "false")
        r = self.gate()
        self.assertEqual(r.returncode, 1)
        self.assertIn("tests: FAIL (1)", r.stdout)
        self.assertIn("status: fail", self.report())
        # A second failing check must be reported alongside the first.
        write_ledger(self.repo, "c", [("C1-1", "survived", "")])
        commit(self.repo, "chore(c): ledger", {})
        r = self.gate()
        self.assertIn("tests: FAIL (1)", r.stdout)
        self.assertIn("sabotage: FAIL (1)", r.stdout)
        r = run_cli("--root", self.repo, "gate", "missing")
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.repo / "docs/sdd/changes/missing").exists())

    def test_blocked_report_is_not_a_pass(self):
        self.passing()
        (self.repo / "docs/sdd/changes/c/report.md").write_text(
            "---\nchange: c\nstatus: blocked\n---\n\n## Summary\n\nstuck\n"
        )
        r = self.gate()
        self.assertEqual(r.returncode, 1)
        self.assertIn("gate: blocked (checks pass; the report is marked blocked)", r.stdout)
        self.assertNotIn("gate: pass", r.stdout)

    def test_error_marks_an_existing_report_failed(self):
        self.passing()
        self.assertEqual(self.gate().returncode, 0)
        self.assertIn("status: pass", self.report())
        (self.repo / "docs/sdd/changes/c/sabotage.json").write_text("{not json")
        commit(self.repo, "chore(c): break ledger", {})
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        text = self.report()
        self.assertIn("status: fail", text)
        self.assertNotIn("status: pass", text)
        self.assertEqual(text.count("## Gate"), 1)
        self.assertIn("invalid JSON", text)

    def test_error_without_a_report_writes_nothing(self):
        self.passing()
        r = self.gate("--base", "no-such-ref")
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.repo / "docs/sdd/changes/c/report.md").exists())

    def assert_marked_failed(self, r, message):
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        text = self.report()
        self.assertIn("status: fail", text)
        self.assertNotIn("status: pass", text)
        self.assertIn(message, text)

    def test_a_setup_error_marks_an_existing_report_failed(self):
        # A broken config, then (afresh) a wrong marker: both fail before the checks.
        self.passing()
        self.assertEqual(self.gate().returncode, 0)
        commit(self.repo, "chore: break config", {".sdd/config.toml": "test_command = [[[\n"})
        self.assert_marked_failed(self.gate(), "invalid TOML")
        self.make()
        self.passing()
        self.assertEqual(self.gate().returncode, 0)
        # Marker 5 with the 2.0 area files committed reads as a migration under way,
        # in which only the change backfill may be gated.
        (self.repo / "docs/.sdd-version").write_text("5\n")
        self.assert_marked_failed(self.gate(), "migrating to marker 6: only the change backfill")

    def test_a_later_base_is_refused(self):
        self.passing()
        commit(self.repo, "fix(c): weaken", {"tests/test_app.py": "weak = 1\n"})
        self.assertEqual(self.gate().returncode, 1)
        # HEAD is after the note's base: from there the weakening is out of sight.
        with self.assertRaisesRegex(SddError, self.base):
            run_gate(self.repo, "c", "HEAD")
        self.assert_marked_failed(self.gate("--base", "HEAD"), self.base)

    def test_an_earlier_base_is_refused_too(self):
        # The base commit adds tests/test_old.py; measured from its parent, that file
        # would look like a test the implementer added, so weakening it would pass.
        self.make(before=lambda repo: commit(repo, "test: old", {"tests/test_old.py": "x = 1\n"}))
        self.passing()
        commit(self.repo, "feat(c): weaken", {"tests/test_old.py": "x = 0\n"})
        self.assertTrue(run_gate(self.repo, "c").checks["integrity"])
        earlier = git(self.repo, "rev-parse", f"{self.base}^")
        with self.assertRaisesRegex(SddError, self.base):
            run_gate(self.repo, "c", earlier)
        self.assertEqual(self.gate().returncode, 1)  # leaves a report to mark
        self.assert_marked_failed(self.gate("--base", earlier), self.base)

    def test_an_unrelated_base_is_refused_with_what_is_required(self):
        self.passing()
        git(self.repo, "checkout", "-q", "--orphan", "elsewhere")
        other = commit(self.repo, "chore: unrelated history", {})
        git(self.repo, "checkout", "-q", "main")
        with self.assertRaises(SddError) as caught:
            run_gate(self.repo, "c", other)
        message = str(caught.exception)
        self.assertIn(f"must name the note's base {self.base}", message)
        self.assertNotIn("later", message)

    def test_the_notes_base_by_another_name_is_accepted(self):
        self.passing()
        git(self.repo, "tag", "start", self.base)
        for name in (self.base[:10], "start"):
            self.assertEqual(run_gate(self.repo, "c", name).base, self.base, name)
        self.assertEqual(self.gate("--base", self.base[:10]).returncode, 0)

    def test_moving_the_base_after_approval_is_refused(self):
        self.passing()
        self.assertEqual(sddcheck.change_phase(self.repo, "c"), "built")
        # The base's parent holds no specification either, so the delta and the note's
        # body are unchanged: only the base itself differs. (test_sddcheck_delta moves
        # it forward to a commit with the same specification.)
        moved = git(self.repo, "rev-parse", f"{self.base}^")
        _set_frontmatter(self.repo / "docs/sdd/changes/c/change.md", {"base": moved})
        commit(self.repo, "docs(c): move the base", {})
        self.assertEqual(sddcheck.change_phase(self.repo, "c"), "approval-stale")
        self.assertIn(EDITED, run_gate(self.repo, "c").checks["integrity"])

    def test_running_twice_leaves_one_section(self):
        self.passing()
        self.gate()
        first = self.report()
        self.gate()
        self.assertEqual((self.report(), self.report().count("## Gate")), (first, 1))


def all_subcommands(base):
    """One invocation of every subcommand, for the refusals all of them make."""
    return (
        ["status"], ["delta", "c"], ["contract-hash", "c"], ["amendment", "c"],
        ["coverage"], ["sabotage", "c"], ["verify-all"],
        ["test-integrity", "--change", "c", "--role", "implementer",
         "--start", base, "--head", "HEAD"],
        ["gate", "c", "--base", base], ["unfinished", "c", "--base", base],
    )


class CommandTests(GateBase):
    def test_marker_five_is_refused_with_the_migrate_message(self):
        # A 1.x project: no area file and no backfill note committed (either would
        # make it a migration under way).
        commit(self.repo, "chore: a 1.x project", {"docs/sdd/spec/p.md": None})
        marker = self.repo / "docs/.sdd-version"
        marker.write_text("5\n")
        with self.assertRaisesRegex(SddError, r"^marker 5: run sdd:migrate$"):
            run_gate(self.repo, "c")
        for args in all_subcommands(self.base):
            r = run_cli("--root", self.repo, *args)
            self.assertEqual((r.returncode, r.stderr), (2, "sddcheck: marker 5: run sdd:migrate\n"), args)
        # With no marker: a project sdd never set up, or a 0.x one (it has docs/sdd/).
        marker.unlink()
        r = run_cli("--root", self.repo, "status")
        self.assertEqual((r.returncode, r.stderr), (2, "sddcheck: no marker: run sdd:migrate\n"))
        bare = make_repo(self.repo.parent / "bare")
        (bare / "docs/.sdd-version").unlink()
        r = run_cli("--root", bare, "coverage")
        self.assertEqual(
            (r.returncode, r.stderr),
            (2, "sddcheck: no marker: run sdd:spec to set the project up\n"),
        )

    def test_a_one_x_feature_named_spec_is_not_a_migration(self):
        # A 1.x feature named `spec` lives at docs/sdd/spec/, the 2.0 specification's
        # directory, with its spec, plan and report there. None of those is an area
        # file (frontmatter `area:`) or the index README.md, so the project is still
        # plain marker 5, not a migration under way.
        commit(self.repo, "chore: a 1.x project with a feature named spec", {
            "docs/sdd/spec/p.md": None,
            "docs/sdd/changes/c/change.md": None,
            "docs/sdd/spec/spec.md": "---\nfeature: spec\nstatus: approved\n---\n\n"
                                     "## Acceptance criteria\n\n- **AC-spec-1** One.\n",
            "docs/sdd/spec/plan.md": "---\nfeature: spec\nspec_sha256: x\nbase: y\n---\n",
            "docs/sdd/spec/report.md": "---\nfeature: spec\nstatus: pass\n---\n",
            "docs/.sdd-version": "5\n",
        })
        for args in all_subcommands(self.base):
            r = run_cli("--root", self.repo, *args)
            self.assertEqual((r.returncode, r.stderr), (2, "sddcheck: marker 5: run sdd:migrate\n"), args)
        # The tracked index alone is 2.0 state: the layout has begun.
        commit(self.repo, "chore(sdd): lay out the specification", {
            "docs/sdd/spec/README.md": "# Specification\n",
        })
        r = run_cli("--root", self.repo, "status")
        self.assertEqual((r.returncode, r.stdout.splitlines()[0]), (0, "migrating\t0\t0"), r.stderr)

    def test_status_lists_changes_runs_and_totals(self):
        # Area q is there before the change starts: added later, it would be part of
        # c's delta and make c approval-stale.
        self.make(before=lambda repo: write_area(repo, "q", {1: "one", 2: "two"}))
        self.passing()
        (self.repo / "docs/sdd/changes/c/report.md").write_text("---\nchange: c\nstatus: pass\n---\n")
        write_change(self.repo, "d")
        # Approved with a base that resolves to nothing: its phase cannot be read.
        write_change(self.repo, "x", status="approved", base="deadbeef" * 5)
        write_run(self.repo, "r", ["c", "d"])
        write_run(self.repo, "s", ["c"])
        r = run_cli("--root", self.repo, "status")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[:2], ["c\tpass", "d\tdraft"])
        self.assertTrue(lines[2].startswith("x\terror: unknown ref 'deadbeef"), lines[2])
        self.assertEqual(lines[3:], ["run\tr\td", "run\ts\tdone", "spec\t2\t3"])
        # Named, a change prints its line alone, and a broken one is an error.
        self.assertEqual(run_cli("--root", self.repo, "status", "c").stdout, "c\tpass\n")
        self.assertEqual(run_cli("--root", self.repo, "status", "x").returncode, 2)

    def test_delta_and_contract_hash(self):
        r = run_cli("--root", self.repo, "delta", "c")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            [c["id"] for c in json.loads(r.stdout)["added"]], ["AC-p-1"]
        )
        r = run_cli("--root", self.repo, "contract-hash", "c")
        note = (self.repo / "docs/sdd/changes/c/change.md").read_text()
        self.assertIn(f"contract_sha256: {r.stdout.strip()}\n", note)

    def test_test_integrity_takes_the_change(self):
        start = git(self.repo, "rev-parse", "HEAD")
        commit(self.repo, "feat(c): weaken", {"tests/test_app.py": "weak = 1\n"})
        r = run_cli(
            "--root", self.repo, "test-integrity", "--change", "c", "--role", "implementer",
            "--start", start, "--head", "HEAD",
        )
        self.assertEqual((r.returncode, r.stdout), (1, "tests/test_app.py\n"))


class MigrationTests(unittest.TestCase):
    """A project part-way through sdd:migrate: an older marker (or none) and the change
    `backfill`. The migration writes marker 6 only after `gate backfill` passes (design
    §8.4), so the tool must read the backfill before the marker says 6."""

    REFUSED = (
        "sddcheck: migrating to marker 6: only the change backfill can be checked "
        "until sdd:backfill writes the marker\n"
    )

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = make_repo(Path(t.name) / "r")
        # The migration's set-up commit: the old marker, and the config written before
        # the backfill's base (check 3 forbids changing it inside the change).
        (self.repo / "docs/.sdd-version").write_text("5\n")
        set_test_command(self.repo, COLLECTING_COMMAND)
        self.base = git(self.repo, "rev-parse", "HEAD")
        write_area(self.repo, "pricing", {1: "Totals add up.", 2: "Tax is rounded."})
        write_change(self.repo, "backfill", base=self.base)
        approve(self.repo, "backfill")

    def backfilled(self):
        """The workflow's result: the plan, an existing test annotated, a new test."""
        write_plan(self.repo, "backfill", chunks=1, ticked=1)
        write_ledger(self.repo, "backfill", CAUGHT)
        commit(self.repo, "chore(backfill): plan", {})
        original = (self.repo / "tests/test_app.py").read_text()
        commit(self.repo, "test(backfill): name what the tests pin", {
            "tests/test_app.py": "# AC-pricing-1\n" + original,
            "tests/test_pricing.py": "# AC-pricing-2\ndef test_tax():\n    assert True\n",
        })

    def cli(self, *args):
        return run_cli("--root", self.repo, *args)

    def test_gate_backfill_passes_before_the_marker_says_six(self):
        self.backfilled()
        r = self.cli("gate", "backfill")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("gate: pass", r.stdout)
        report = (self.repo / "docs/sdd/changes/backfill/report.md").read_text()
        self.assertIn("status: pass", report)
        commit(self.repo, "chore(backfill): gate", {})
        # Until the marker is written, status says the project is migrating, with the
        # areas (the backfill plan's chunks) done and left.
        r = self.cli("status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout.splitlines(), ["migrating\t1\t0", "backfill\tpass", "spec\t1\t2"]
        )
        # The marker, last: the backfill stays passed and the migrating line goes.
        commit(self.repo, "chore(sdd): migrate to marker 6", {"docs/.sdd-version": "6\n"})
        r = self.cli("status")
        self.assertEqual(r.stdout.splitlines(), ["backfill\tpass", "spec\t1\t2"])

    def test_gate_backfill_batches_the_collection_probe(self):
        # Every test file naming a criterion is probed for a backfill: overwritten
        # together, and proven by the command's output rather than one run each.
        self.backfilled()
        lines = []
        r = run_gate(self.repo, "backfill", announce=lines.append)
        self.assertEqual(r.status, "pass", r.checks)
        self.assertEqual(r.probed, ["tests/test_app.py", "tests/test_pricing.py"])
        self.assertIn("2 test files together", lines[0])
        self.assertIn("git checkout -- tests/test_app.py tests/test_pricing.py", lines[0])
        self.assertIn("round 1", lines[1])
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_status_counts_the_areas_left(self):
        # Before the plan: every area the backfill adds criteria to is left.
        write_area(self.repo, "auth", {1: "Logins expire."})
        commit(self.repo, "docs(backfill): derive auth", {})
        self.assertEqual(self.cli("status").stdout.splitlines()[0], "migrating\t0\t2")
        write_plan(self.repo, "backfill", chunks=3, ticked=1, contract_sha="x")
        self.assertEqual(self.cli("status").stdout.splitlines()[0], "migrating\t1\t2")

    def test_only_the_backfill_is_read_while_migrating(self):
        write_change(self.repo, "c")
        commit(self.repo, "docs(c): a draft change from the layout", {})
        for args in (["delta", "c"], ["contract-hash", "c"], ["status", "c"],
                     ["sabotage", "c"], ["amendment", "c"], ["gate", "c"],
                     ["unfinished", "c"],
                     ["test-integrity", "--change", "c", "--role", "implementer",
                      "--start", self.base, "--head", "HEAD"]):
            r = self.cli(*args)
            self.assertEqual((r.returncode, r.stderr), (2, self.REFUSED), args)
        with self.assertRaises(SddError):
            run_gate(self.repo, "c")
        for args in (["delta", "backfill"], ["status", "backfill"], ["coverage"]):
            r = self.cli(*args)
            self.assertNotEqual(r.returncode, 2, (args, r.stderr))
        # Listing everything shows the draft change too.
        self.assertIn("c\tdraft", self.cli("status").stdout.splitlines())

    def test_a_project_with_no_marker_migrates_the_same_way(self):
        # A project with code that never used sdd: the config, then derive.
        commit(self.repo, "chore: no marker", {"docs/.sdd-version": None})
        self.assertEqual(self.cli("status").stdout.splitlines()[0], "migrating\t0\t1")

    SOURCE = "a backfill may not change source: src/app.py"

    def test_a_backfill_may_not_change_source(self):
        # The backfill tests the code as it is: a source edit, by an implementer's
        # commit or by hand, would make a disputed test pass without the operator.
        self.backfilled()
        clean = run_gate(self.repo, "backfill")
        self.assertEqual((clean.status, clean.checks["integrity"]), ("pass", []))
        for subject in ("feat(backfill): make the test pass", "chore: tweak by hand"):
            with self.subTest(subject=subject):
                start = git(self.repo, "rev-parse", "HEAD")
                commit(self.repo, subject, {"src/app.py": "def app():\n    return 2\n"})
                r = run_gate(self.repo, "backfill")
                self.assertEqual(r.status, "fail")
                self.assertIn(self.SOURCE, r.checks["integrity"])
                git(self.repo, "reset", "-q", "--hard", start)

    def test_backfill_source_paths_lists_each_changed_source_file(self):
        # The gate applies it to the change named backfill only; any other change
        # builds code.
        self.assertEqual(
            sddcheck.backfill_source_paths(self.repo, load_config(self.repo), self.base, "HEAD"),
            [],
        )
        commit(self.repo, "feat(c): code", {"src/app.py": "def app():\n    return 2\n"})
        self.assertEqual(
            sddcheck.backfill_source_paths(self.repo, load_config(self.repo), self.base, "HEAD"),
            [self.SOURCE],
        )

    def test_coverage_runs_after_layout_with_no_backfill(self):
        # Nothing left to derive: no backfill note, only the laid-out areas. sdd:migrate
        # runs `coverage` before writing the marker, so it must run in this state, and
        # report dangling tokens too.
        commit(self.repo, "chore: drop the note", {"docs/sdd/changes/backfill/change.md": None})
        r = self.cli("coverage")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("AC-pricing-1 is named by no tracked test file", r.stdout)
        commit(self.repo, "test: name both, and one more", {
            "tests/test_pricing.py": "# AC-pricing-1, AC-pricing-2, AC-pricing-9\n",
        })
        r = self.cli("coverage")
        self.assertEqual(
            (r.returncode, r.stdout),
            (1, "tests/test_pricing.py names AC-pricing-9, which the specification does not define (dangling)\n"),
        )
        self.assertEqual(self.cli("status").stdout.splitlines()[0], "migrating\t0\t0")

    def with_a_1x_feature(self):
        """The repository afresh, a passed 1.x feature `gadget` committed before the
        backfill's base, and its directory deleted by the layout commit after it.

        This is step 3's base when the operator first agreed nothing was uncovered and
        `coverage` then found a criterion no test names: the parent of the layout
        commit, so the layout commit, and the deletion with it, is inside the range.
        """
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo = make_repo(Path(t.name) / "r")
        (self.repo / "docs/.sdd-version").write_text("5\n")
        commit(self.repo, "chore: a 1.x feature", {
            "docs/sdd/gadget/spec.md": "---\nfeature: gadget\nstatus: approved\n---\n\n"
                                       "- **AC-gadget-1** It hums.\n",
            "docs/sdd/gadget/report.md": "---\nfeature: gadget\nstatus: pass\n---\n",
            "docs/sdd/features.md": "# Features\n\n- gadget\n",
        })
        set_test_command(self.repo, COLLECTING_COMMAND)
        self.base = git(self.repo, "rev-parse", "HEAD")
        write_area(self.repo, "pricing", {1: "Totals add up.", 2: "Tax is rounded."})
        commit(self.repo, "chore(sdd): lay out the specification", {
            "docs/sdd/spec/README.md": "# Specification\n\n- pricing\n",
            "docs/sdd/gadget/spec.md": None, "docs/sdd/gadget/report.md": None,
            "docs/sdd/features.md": None,
        })
        write_change(self.repo, "backfill", base=self.base)
        approve(self.repo, "backfill")

    def test_the_layout_deletions_are_neither_source_nor_test_changes(self):
        # With the usual globs the deleted 1.x documents match neither, so check 3 and
        # the backfill's source rule pass them over, and the gate passes.
        self.with_a_1x_feature()
        self.assertEqual(self.cli("status").stdout.splitlines()[0], "migrating\t0\t1")
        self.backfilled()
        r = run_gate(self.repo, "backfill")
        self.assertEqual((r.status, r.checks["integrity"]), ("pass", []))
        diff = git(self.repo, "diff", "--name-status", self.base, "HEAD")
        self.assertIn("D\tdocs/sdd/gadget/spec.md", diff.splitlines())

    def test_globs_reaching_docs_count_the_deletions(self):
        # A project whose globs match `docs/` sees each deleted document as a changed
        # source or test file, exactly as it sees the area files the migration adds:
        # such globs fail any backfill whose range holds the layout commit.
        self.with_a_1x_feature()
        self.backfilled()
        cfg = load_config(self.repo)
        as_source = dataclasses.replace(cfg, source_globs=[*cfg.source_globs, "docs/**"])
        found = sddcheck.backfill_source_paths(self.repo, as_source, self.base, "HEAD")
        self.assertIn("a backfill may not change source: docs/sdd/gadget/spec.md", found)
        self.assertIn("a backfill may not change source: docs/sdd/spec/pricing.md", found)
        as_test = dataclasses.replace(cfg, test_globs=[*cfg.test_globs, "docs/sdd/**/*.md"])
        change = sddcheck.load_change(self.repo, "backfill")
        history = sddcheck.check_history(self.repo, as_test, change, self.base, "HEAD")
        self.assertTrue(any("docs/sdd/gadget/spec.md" in f for f in history), history)

    def test_an_untracked_backfill_note_is_not_a_migration(self):
        # Only committed migration state counts: a stray, untracked note does not open
        # an older project to the tool.
        bare = make_repo(self.repo.parent / "bare")
        (bare / "docs/.sdd-version").write_text("5\n")
        commit(bare, "chore: marker 5", {})
        write_change(bare, "backfill")
        r = run_cli("--root", bare, "status")
        self.assertEqual((r.returncode, r.stderr), (2, "sddcheck: marker 5: run sdd:migrate\n"))

    def test_without_the_backfill_or_with_a_newer_marker_nothing_is_migrating(self):
        (self.repo / "docs/.sdd-version").write_text("7\n")
        r = self.cli("status")
        self.assertEqual((r.returncode, r.stderr), (2, "sddcheck: marker 7: run sdd:migrate\n"))
        (self.repo / "docs/.sdd-version").write_text("5\n")
        # Neither a committed backfill note nor a committed area file: not migrating.
        commit(self.repo, "chore: undo the migration", {
            "docs/sdd/changes/backfill/change.md": None, "docs/sdd/spec/pricing.md": None,
        })
        r = self.cli("status")
        self.assertEqual((r.returncode, r.stderr), (2, "sddcheck: marker 5: run sdd:migrate\n"))


if __name__ == "__main__":
    unittest.main()
