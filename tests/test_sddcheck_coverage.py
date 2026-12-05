"""Tests for gate check 2: the whole specification is named by tests, and only the
change's tests are probed."""
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import (
    COLLECTING_COMMAND,
    DEFAULT_CONFIG,
    _toml,
    _write,
    commit,
    git,
    make_repo,
    run_cli,
    set_test_command,
    write_area,
)

import sddcheck  # noqa: E402
from sddcheck import (  # noqa: E402
    Change,
    Delta,
    Criterion,
    SddError,
    check_coverage,
    load_config,
    load_system_spec,
    probe_collection,
    touched_ids,
)


class CoverageBase(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name) / "r"

    def findings(self, repo):
        return check_coverage(repo, load_config(repo), load_system_spec(repo))


class CoverageTests(CoverageBase):
    def test_all_covered(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one", 2: "two"})
        commit(repo, "test: add", {"tests/test_auth.py": "# AC-auth-1\n# AC-auth-2\n"})
        self.assertEqual(self.findings(repo), [])

    def test_every_criterion_in_every_area_needs_a_test(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one", 2: "two"})
        write_area(repo, "billing", {1: "one"})
        commit(repo, "test: x", {"tests/t.py": "# AC-auth-1\n# AC-billing-1\n"})
        found = self.findings(repo)
        self.assertEqual(len(found), 1)
        self.assertIn("AC-auth-2", found[0])

    def test_token_is_matched_whole_across_areas(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one"})
        write_area(repo, "auth-v2", {1: "one"})
        commit(repo, "test: x", {"tests/t.py": "# AC-auth-10\n# AC-auth-v2-1\n# XAC-auth-1\n"})
        found = self.findings(repo)
        self.assertEqual(len([f for f in found if "AC-auth-1 " in f + " "]), 1)
        # AC-auth-10 is a real, undefined token: dangling, not a cover for AC-auth-1.
        self.assertTrue(any("AC-auth-10" in f and "tests/t.py" in f for f in found))

    def test_dangling_token_is_a_finding(self):
        repo = make_repo(self.tmp)
        write_area(repo, "p", {1: "one"})
        commit(repo, "test: x", {"tests/t.py": "# AC-p-1\n# AC-p-9\n"})
        found = self.findings(repo)
        self.assertEqual(len(found), 1)
        self.assertIn("tests/t.py", found[0])
        self.assertIn("AC-p-9", found[0])

    def test_dangling_token_of_an_unknown_area_is_a_finding(self):
        repo = make_repo(self.tmp)
        write_area(repo, "p", {1: "one"})
        commit(repo, "test: x", {"tests/t.py": "# AC-p-1\n# AC-gone-1\n"})
        found = self.findings(repo)
        self.assertEqual(len(found), 1)
        self.assertIn("AC-gone-1", found[0])

    def test_token_outside_test_globs_does_not_count(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one"})
        commit(repo, "feat: x", {"src/app.py": "# AC-auth-1 AC-auth-9\n"})
        found = self.findings(repo)
        # Missing, and the source file's stray token is not a dangling finding either.
        self.assertEqual(len(found), 1)
        self.assertIn("AC-auth-1", found[0])

    def test_untracked_test_file_is_ignored_and_findings_follow_spec_order(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one", 2: "two", 10: "ten"})
        commit(repo, "test: x", {"tests/t.py": "# AC-auth-2\n"})
        (repo / "tests/untracked.py").write_text("# AC-auth-1 AC-auth-10\n")
        found = self.findings(repo)
        self.assertEqual(len(found), 2)
        self.assertIn("AC-auth-1 ", found[0] + " ")
        self.assertIn("AC-auth-10", found[1])  # numeric order, not text order

    def test_token_adjacent_to_punctuation_matches(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one", 2: "two"})
        commit(repo, "test: x", {"tests/t.py": "# (AC-auth-1), `AC-auth-2`.\n"})
        self.assertEqual(self.findings(repo), [])

    def test_non_utf8_test_file_is_tolerated(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one"})
        commit(repo, "test: x", {"tests/t.py": "placeholder\n"})
        (repo / "tests/t.py").write_bytes(b"\xff\xfe AC-auth-1 \xff\n")
        self.assertEqual(self.findings(repo), [])

    def test_tracked_test_file_deleted_from_disk_is_skipped(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one"})
        commit(repo, "test: x", {"tests/t.py": "# AC-auth-1\n"})
        (repo / "tests/t.py").unlink()  # still tracked, gone from disk
        self.assertEqual(len(self.findings(repo)), 1)

    def test_empty_specification_is_not_a_finding(self):
        repo = make_repo(self.tmp)
        self.assertEqual(self.findings(repo), [])
        commit(repo, "test: x", {"tests/t.py": "# AC-p-1\n"})
        found = self.findings(repo)  # a token against an empty spec is dangling
        self.assertEqual(len(found), 1)
        self.assertIn("AC-p-1", found[0])

    def test_names_ac_reads_a_committed_file_for_tokens(self):
        repo = make_repo(self.tmp)
        sha = commit(repo, "test: x", {"tests/a.py": "# AC-p-1\n", "tests/b.py": "# none\n"})
        self.assertTrue(sddcheck._names_ac(repo, sha, "tests/a.py"))
        self.assertFalse(sddcheck._names_ac(repo, sha, "tests/b.py"))

    def test_cli_exit_1_lists_findings(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one"})
        r = run_cli("--root", repo, "coverage")
        self.assertEqual(r.returncode, 1)
        self.assertIn("AC-auth-1", r.stdout)

    def test_cli_exit_0_when_covered(self):
        repo = make_repo(self.tmp)
        write_area(repo, "auth", {1: "one"})
        commit(repo, "test: x", {"tests/t.py": "# AC-auth-1\n"})
        r = run_cli("--root", repo, "coverage")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_not_a_git_repository_exits_2(self):
        self.tmp.mkdir(parents=True)
        _write(self.tmp, ".sdd/config.toml", _toml(DEFAULT_CONFIG))
        write_area(self.tmp, "auth", {1: "one"})
        self.assertEqual(run_cli("--root", self.tmp, "coverage").returncode, 2)


class TouchedIdsTests(unittest.TestCase):
    def test_added_modified_after_and_defects(self):
        def crit(n):
            return Criterion(f"AC-p-{n}", "p", n, f"text {n}")

        delta = Delta(
            added=[crit(1)],
            modified=[(crit(2), Criterion("AC-p-2", "p", 2, "new text"))],
            removed=[crit(3)],
            left_open_added=[],
            left_open_removed=[],
        )
        change = Change("c", "approved", "x", "", "", ["AC-p-4"], [], "")
        # Removed ids are not touched: their tests are deleted, not probed.
        self.assertEqual(touched_ids(delta, change), {"AC-p-1", "AC-p-2", "AC-p-4"})


class ProbeTests(CoverageBase):
    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.tmp)
        write_area(self.repo, "p", {1: "one", 2: "two", 3: "three"})
        commit(
            self.repo,
            "test: x",
            {
                "tests/test_a.py": "# AC-p-1\n",
                "tests/test_b.py": "# AC-p-2\n",
                "tests/test_c.py": "# AC-p-3\n",
            },
        )
        set_test_command(self.repo, COLLECTING_COMMAND)

    def probe(self, ids, announce=None):
        return probe_collection(self.repo, load_config(self.repo), ids, announce)

    def test_probe_runs_only_on_files_naming_touched_ids(self):
        lines = []
        self.assertEqual(self.probe({"AC-p-3"}, lines.append), [])
        self.assertEqual(len(lines), 1)
        self.assertIn("tests/test_c.py", lines[0])
        self.assertNotIn("test_a.py", lines[0])
        self.assertNotIn("test_b.py", lines[0])
        self.assertIn("git checkout -- tests/test_c.py", lines[0])

    def test_probe_with_no_ids_probes_nothing(self):
        lines = []
        real, shell_calls = subprocess.run, []

        def spy(cmd, *args, **kwargs):
            if kwargs.get("shell"):
                shell_calls.append(cmd)
            return real(cmd, *args, **kwargs)

        with mock.patch.object(sddcheck.subprocess, "run", spy):
            self.assertEqual(self.probe(set(), lines.append), [])
        self.assertEqual(shell_calls, [])
        self.assertEqual(lines, [])

    def test_a_file_the_command_does_not_run_is_a_finding(self):
        # `true` ignores the corrupted file, so the probe finds it unrun.
        set_test_command(self.repo, "true")
        found = self.probe({"AC-p-1", "AC-p-2"})
        self.assertEqual(len(found), 4)
        self.assertIn("tests/test_a.py", found[0])
        self.assertIn("tests/test_b.py", found[1])
        self.assertIn("AC-p-1", found[2])
        self.assertIn("AC-p-2", found[3])

    def test_an_id_also_named_by_a_run_file_is_not_uncovered(self):
        # Only test_a.py is ignored by the command; test_b.py also names AC-p-1.
        commit(self.repo, "test: y", {"tests/test_b.py": "# AC-p-2 AC-p-1\n"})
        set_test_command(
            self.repo,
            "python3 -c \"import ast; ast.parse(open('tests/test_b.py').read())\"",
        )
        found = self.probe({"AC-p-1"})
        self.assertEqual(len(found), 1)
        self.assertIn("tests/test_a.py", found[0])

    def test_files_are_byte_identical_afterwards(self):
        before = {p: (self.repo / p).read_bytes() for p in ("tests/test_a.py", "tests/test_b.py")}
        self.probe({"AC-p-1", "AC-p-2"})
        for p, data in before.items():
            self.assertEqual((self.repo / p).read_bytes(), data, p)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_the_file_is_restored_even_when_the_test_command_raises(self):
        path = self.repo / "tests/test_a.py"
        before = path.read_bytes()
        real = subprocess.run

        def fake(cmd, *args, **kwargs):
            if kwargs.get("shell"):
                raise OSError("the shell vanished")
            return real(cmd, *args, **kwargs)

        with mock.patch.object(sddcheck.subprocess, "run", fake):
            with self.assertRaises(SddError):
                self.probe({"AC-p-1"})
        self.assertEqual(path.read_bytes(), before)

    def test_a_signal_mid_probe_restores_the_file(self):
        # The test command signals the checker itself ($PPID of the shell), but only
        # while the probe has the file overwritten.
        for sig in ("TERM", "HUP"):
            with self.subTest(sig=sig):
                cmd = (
                    f"if grep -q 'collection probe' tests/test_a.py; "
                    f"then kill -{sig} $PPID; sleep 5; fi"
                )
                set_test_command(self.repo, cmd)
                path = self.repo / "tests/test_a.py"
                before = path.read_bytes()
                with self.assertRaises(SddError) as ctx:
                    self.probe({"AC-p-1"})
                self.assertIn("interrupted", str(ctx.exception))
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_the_probe_puts_the_previous_signal_handlers_back(self):
        before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP))
        self.probe({"AC-p-1"})
        after = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP))
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
