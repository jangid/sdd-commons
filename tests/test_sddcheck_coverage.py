"""Tests for gate check 2: every acceptance criterion is named by a test."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import DEFAULT_CONFIG, _toml, _write, commit, make_repo, run_cli, write_spec

from sddcheck import check_ac_coverage, load_config, load_spec  # noqa: E402


class CoverageTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name) / "r"

    def missing(self, repo, feature="auth"):
        return check_ac_coverage(repo, load_config(repo), load_spec(repo, feature))

    def test_all_covered(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=2)
        commit(repo, "test(auth): add", {"tests/test_auth.py": "def test_a():\n    '''AC-auth-1'''\n# AC-auth-2\n"})
        self.assertEqual(self.missing(repo), [])

    def test_token_is_matched_whole(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=1)
        commit(repo, "test: x", {"tests/t.py": "# AC-auth-10\n# AC-auth-v2-1\n# XAC-auth-1\n"})
        self.assertEqual(self.missing(repo), ["AC-auth-1"])

    def test_token_outside_test_globs_does_not_count(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=1)
        commit(repo, "feat: x", {"src/app.py": "# AC-auth-1\n"})
        self.assertEqual(self.missing(repo), ["AC-auth-1"])

    def test_missing_ids_in_spec_order_and_untracked_ignored(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=3)
        commit(repo, "test: x", {"tests/t.py": "# AC-auth-2\n"})
        (repo / "tests/untracked.py").write_text("# AC-auth-1 AC-auth-3\n")  # not tracked
        self.assertEqual(self.missing(repo), ["AC-auth-1", "AC-auth-3"])

    def test_token_adjacent_to_punctuation_matches(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=2)
        commit(repo, "test: x", {"tests/t.py": "# (AC-auth-1), `AC-auth-2`.\n"})
        self.assertEqual(self.missing(repo), [])

    def test_non_utf8_test_file_is_tolerated(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=1)
        commit(repo, "test: x", {"tests/t.py": "placeholder\n"})
        (repo / "tests/t.py").write_bytes(b"\xff\xfe AC-auth-1 \xff\n")
        self.assertEqual(self.missing(repo), [])

    def test_cli_exit_1_lists_missing(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=1)
        r = run_cli("--root", repo, "ac-coverage", "auth")
        self.assertEqual((r.returncode, r.stdout), (1, "AC-auth-1\n"))

    def test_cli_exit_0_when_covered(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=1)
        commit(repo, "test: x", {"tests/t.py": "# AC-auth-1\n"})
        r = run_cli("--root", repo, "ac-coverage", "auth")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_spec_without_criteria_is_a_finding(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=0)
        self.assertEqual(self.missing(repo), ["spec has no acceptance criteria"])
        r = run_cli("--root", repo, "ac-coverage", "auth")
        self.assertEqual((r.returncode, r.stdout), (1, "spec has no acceptance criteria\n"))

    def test_not_a_git_repository_exits_2(self):
        self.tmp.mkdir(parents=True)
        _write(self.tmp, ".sdd/config.toml", _toml(DEFAULT_CONFIG))
        write_spec(self.tmp, "auth", acs=1)
        self.assertEqual(run_cli("--root", self.tmp, "ac-coverage", "auth").returncode, 2)

    def test_tracked_test_file_deleted_from_disk_is_skipped(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth", acs=1)
        commit(repo, "test: x", {"tests/t.py": "# AC-auth-1\n"})
        (repo / "tests/t.py").unlink()  # still tracked, gone from disk
        self.assertEqual(self.missing(repo), ["AC-auth-1"])

    def test_cli_no_spec_exits_2(self):
        repo = make_repo(self.tmp)
        self.assertEqual(run_cli("--root", repo, "ac-coverage", "auth").returncode, 2)


if __name__ == "__main__":
    unittest.main()
