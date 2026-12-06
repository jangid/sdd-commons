"""Tests for gate check 2: the whole specification is named by tests, and only the
change's tests are probed."""
import gc
import signal
import subprocess
import tempfile
import unittest
import warnings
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


class ProbeBase(CoverageBase):
    """Three committed test files, each naming one criterion of area `p`."""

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


class ProbeTests(ProbeBase):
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


# Loads every tests/*.py file in its own interpreter and lets each failure print its
# traceback, which quotes the offending line: every corrupted file's line is echoed,
# and the command exits non-zero if any file failed to parse.
ECHO_ALL = (
    "s=0; for f in tests/*.py; do "
    "python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' \"$f\" 2>&1 || s=1; "
    "done; exit $s"
)
# The same, but stopping at the first file that fails, as many runners do.
FIRST_ERROR = (
    "for f in tests/*.py; do "
    "python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' \"$f\" 2>&1 || exit 1; "
    "done"
)
# Fails on a corrupted file but prints nothing about it.
SILENT = COLLECTING_COMMAND + " 2>/dev/null"
PROBED = ("tests/test_a.py", "tests/test_b.py", "tests/test_c.py")
# Injected tokens in the shape `_probe_token` draws (`sddprobe` and 32 hex digits).
TOKENS = tuple(f"sddprobe{n:032x}" for n in (1, 2, 3))


class BatchedProbeTests(ProbeBase):
    """The batched probe (a backfill's gate, verify-all): every file is overwritten at
    once with a line carrying a token of its own, and a failing run whose output holds
    a file's token proves the command read that file."""

    ALL = {"AC-p-1", "AC-p-2", "AC-p-3"}

    def batched(self, ids, announce=None):
        """Run the batched probe; return (findings, number of test-command runs)."""
        real, runs = subprocess.run, []

        def spy(cmd, *args, **kwargs):
            if kwargs.get("shell"):
                runs.append(cmd)
            return real(cmd, *args, **kwargs)

        with mock.patch.object(sddcheck.subprocess, "run", spy):
            found = probe_collection(
                self.repo, load_config(self.repo), ids, announce, batched=True
            )
        return found, len(runs)

    def assert_untouched(self, before):
        for rel, data in before.items():
            self.assertEqual((self.repo / rel).read_bytes(), data, rel)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def snapshot(self):
        return {rel: (self.repo / rel).read_bytes() for rel in PROBED}

    def test_an_echoing_command_proves_every_file_in_one_run(self):
        set_test_command(self.repo, ECHO_ALL)
        before, lines = self.snapshot(), []
        self.assertEqual(self.batched(self.ALL, lines.append), ([], 1))
        # Announced before anything is touched: how many, together, and the recovery.
        self.assertIn("3 test files together", lines[0])
        self.assertIn("git checkout -- " + " ".join(PROBED), lines[0])
        self.assertIn("round 1", lines[1])
        self.assertEqual(len(lines), 2)
        self.assert_untouched(before)

    def test_a_command_stopping_at_the_first_error_needs_a_round_per_file(self):
        set_test_command(self.repo, FIRST_ERROR)
        before, lines = self.snapshot(), []
        self.assertEqual(self.batched(self.ALL, lines.append), ([], 3))
        self.assertIn("round 3", lines[-1])
        self.assert_untouched(before)

    def test_a_file_the_command_does_not_read_is_still_a_finding(self):
        write_area(self.repo, "p", {1: "one", 2: "two", 3: "three", 4: "four"})
        commit(self.repo, "test: notes", {"tests/NOTES.md": "AC-p-4 is checked by hand\n"})
        set_test_command(self.repo, ECHO_ALL)
        ids = {"AC-p-1", "AC-p-2", "AC-p-4"}
        today = self.probe(ids)
        self.assertEqual(today, [
            "tests/NOTES.md names criteria but the test command does not run it",
            "AC-p-4 is named only by test files the test command does not run",
        ])
        # Round 1 proves the two Python files; round 2 (the note alone) exits 0 and
        # proves nothing; the note is then probed on its own, as today.
        lines = []
        self.assertEqual(self.batched(ids, lines.append), (today, 3))
        self.assertIn("one at a time", lines[-1])
        self.assertIn("tests/NOTES.md", lines[-1])

    def test_a_command_failing_silently_falls_back_to_one_at_a_time(self):
        set_test_command(self.repo, SILENT)
        before = self.snapshot()
        # One round proving nothing, then each file on its own: one run more than today.
        self.assertEqual(self.batched(self.ALL), ([], 4))
        self.assert_untouched(before)

    def test_tokens_in_the_output_of_a_passing_run_prove_nothing(self):
        # `cat` prints every token but exits 0: the round does not count, and each
        # file probed on its own leaves the command passing, so each is a finding.
        set_test_command(self.repo, "cat tests/*.py")
        today = self.probe(self.ALL)
        self.assertEqual(len(today), 6)
        self.assertEqual(self.batched(self.ALL), (today, 4))

    def test_a_command_ignoring_every_file_gives_todays_findings(self):
        set_test_command(self.repo, "true")
        today = self.probe(self.ALL)
        self.assertEqual(self.batched(self.ALL), (today, 4))

    def test_the_paths_in_the_output_prove_nothing(self):
        # The command names every probed path and fails, but never reads a file: the
        # token is not derived from the path, so nothing is proven and the batch falls
        # back. The first line of the poisoned file is kept to show what was written.
        seen = self.tmp.parent / "seen.txt"
        set_test_command(
            self.repo, f"head -1 tests/test_a.py >> '{seen}'; echo {' '.join(PROBED)}; exit 1"
        )
        self.assertEqual(self.batched(self.ALL), ([], 4))
        poisoned = seen.read_text().splitlines()[0]
        self.assertIn("collection probe", poisoned)
        self.assertNotIn("test_a", poisoned)

    def test_a_file_is_proven_only_by_its_own_token(self):
        # Tokens are injectable: the command echoes the second file's token in every
        # run, so only that file is proven by output; the others fall back.
        tokens = iter(TOKENS)
        set_test_command(self.repo, f"echo {TOKENS[1]}; exit 1")
        lines = []
        with mock.patch.object(sddcheck, "_probe_token", lambda: next(tokens)):
            found, runs = self.batched(self.ALL, lines.append)
        self.assertEqual((found, runs), ([], 4))
        self.assertIn("1 proven", lines[1])
        self.assertIn("tests/test_a.py tests/test_c.py", lines[-1])

    def test_each_file_carries_its_own_token_on_the_offending_line(self):
        out = self.tmp.parent / "out.txt"
        tokens = iter(TOKENS)
        set_test_command(self.repo, f"cat {' '.join(PROBED)} > '{out}'; cat '{out}'; exit 1")
        with mock.patch.object(sddcheck, "_probe_token", lambda: next(tokens)):
            self.assertEqual(self.batched(self.ALL), ([], 1))
        written = out.read_text().splitlines()
        self.assertEqual(len(written), 3)
        for line, token in zip(written, TOKENS):
            self.assertTrue(line.startswith(")]}>"), line)
            self.assertIn(f"collection probe {token}", line)

    def test_a_repeated_or_misshapen_token_is_refused_before_any_file_is_touched(self):
        before = self.snapshot()
        for token in (TOKENS[0], "tok-one"):
            with self.subTest(token=token):
                with mock.patch.object(sddcheck, "_probe_token", lambda: token):
                    with self.assertRaises(SddError):
                        self.batched(self.ALL)
                self.assert_untouched(before)

    def interrupt_restore(self, exc, times=1):
        """Patch `_restore` so the restore of test_b.py is cut short `times` times:
        the file is emptied (a write cut off part-way), then `exc` is raised."""
        real, cut = sddcheck._restore, []

        def flaky(root, rel, original):
            if rel == "tests/test_b.py" and len(cut) < times:
                cut.append(rel)
                (root / rel).write_bytes(b"")
                raise exc
            return real(root, rel, original)

        return mock.patch.object(sddcheck, "_restore", flaky)

    def test_a_second_signal_during_the_restore_leaves_no_file_overwritten(self):
        # The command fails silently, so the batch proves nothing and its final
        # restore loop runs; the restore of the middle file is interrupted.
        set_test_command(self.repo, "exit 1")
        before = self.snapshot()
        with self.interrupt_restore(sddcheck._Terminated(15)):
            with self.assertRaises(SddError) as ctx:
                self.batched(self.ALL)
        self.assertIn("interrupted by signal 15; test files restored", str(ctx.exception))
        self.assert_untouched(before)

    def test_a_second_interrupt_during_the_restore_leaves_no_file_overwritten(self):
        set_test_command(self.repo, "exit 1")
        before = self.snapshot()
        with self.interrupt_restore(KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                self.batched(self.ALL)
        self.assert_untouched(before)

    def test_one_file_failing_to_restore_does_not_stop_the_others(self):
        # test_b.py never restores; the others must, and the error names test_b.py
        # alone, with the command that recovers it, and claims no restoration.
        set_test_command(self.repo, "exit 1")
        before = self.snapshot()
        with self.interrupt_restore(SddError("disk full"), times=99):
            with self.assertRaises(SddError) as ctx:
                self.batched(self.ALL)
        message = str(ctx.exception)
        self.assertIn("git checkout -- tests/test_b.py", message)
        self.assertNotIn("test_a", message)
        self.assertNotIn("test_c", message)
        for rel in ("tests/test_a.py", "tests/test_c.py"):
            self.assertEqual((self.repo / rel).read_bytes(), before[rel], rel)

    def test_the_one_at_a_time_restore_survives_a_second_signal(self):
        before = self.snapshot()
        with self.interrupt_restore(sddcheck._Terminated(15)):
            with self.assertRaises(SddError) as ctx:
                self.probe(self.ALL)
        self.assertIn("test files restored", str(ctx.exception))
        self.assert_untouched(before)

    def test_a_read_only_test_file_reports_why_it_cannot_be_overwritten(self):
        # Opening it for writing fails before truncating it, so nothing needs
        # restoring and the real cause surfaces, in both probes.
        path = self.repo / "tests/test_a.py"
        path.chmod(0o444)
        self.addCleanup(path.chmod, 0o644)
        before = self.snapshot()
        for probe in (lambda: self.batched(self.ALL), lambda: self.probe(self.ALL)):
            with self.assertRaises(SddError) as ctx:
                probe()
            self.assertIn("cannot overwrite tests/test_a.py", str(ctx.exception))
            self.assert_untouched(before)

    def test_every_file_is_restored_when_the_test_command_raises(self):
        before = self.snapshot()
        real = subprocess.run

        def fake(cmd, *args, **kwargs):
            if kwargs.get("shell"):
                raise OSError("the shell vanished")
            return real(cmd, *args, **kwargs)

        with mock.patch.object(sddcheck.subprocess, "run", fake):
            with self.assertRaises(SddError):
                probe_collection(self.repo, load_config(self.repo), self.ALL, batched=True)
        self.assert_untouched(before)

    def test_a_signal_mid_batch_restores_every_file(self):
        for sig in ("TERM", "HUP"):
            with self.subTest(sig=sig):
                set_test_command(
                    self.repo,
                    "if grep -q 'collection probe' tests/test_a.py; "
                    f"then kill -{sig} $PPID; sleep 5; fi",
                )
                before = self.snapshot()
                with self.assertRaises(SddError) as ctx:
                    self.batched(self.ALL)
                self.assertIn("interrupted", str(ctx.exception))
                self.assert_untouched(before)

    def test_an_interrupt_mid_batch_restores_every_file(self):
        # SIGINT raises KeyboardInterrupt, which the restore lets through.
        set_test_command(
            self.repo,
            "if grep -q 'collection probe' tests/test_a.py; then kill -INT $PPID; sleep 5; fi",
        )
        before = self.snapshot()
        # subprocess.run kills the shell on KeyboardInterrupt without reaping it, so
        # its Popen warns when collected: collect it here, warning silenced.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)
            with self.assertRaises(KeyboardInterrupt):
                self.batched(self.ALL)
            gc.collect()
        self.assert_untouched(before)

    def test_a_mode_the_command_changed_is_restored(self):
        path = self.repo / "tests/test_a.py"
        path.chmod(0o755)
        commit(self.repo, "test: executable", {})
        set_test_command(self.repo, "chmod 644 tests/test_a.py; " + ECHO_ALL)
        before = self.snapshot()
        self.assertEqual(self.batched(self.ALL), ([], 1))
        self.assertEqual(path.stat().st_mode & 0o777, 0o755)
        self.assert_untouched(before)

    def test_the_previous_signal_handlers_are_put_back(self):
        set_test_command(self.repo, ECHO_ALL)
        before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP))
        self.batched(self.ALL)
        after = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP))
        self.assertEqual(after, before)

    def test_the_default_probe_overwrites_one_file_at_a_time(self):
        set_test_command(self.repo, ECHO_ALL)
        lines = []
        self.assertEqual(self.probe(self.ALL, lines.append), [])
        self.assertIn("in turn", lines[0])
        self.assertNotIn("together", lines[0])


if __name__ == "__main__":
    unittest.main()
