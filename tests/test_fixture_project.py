"""The end-to-end fixture stays a valid, unbuilt project that the build can start from.

The fixture (`tests/fixture-project/`) is copied to a scratch directory by a person
proving a release; these tests copy it the same way and check that what the build
would find is what the procedure in CONTRIBUTING.md assumes.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helpers import git, run_cli  # also puts the plugin's tools on sys.path

import sddcheck  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixture-project"


def _copy_to_repo(tmp: Path) -> Path:
    """Copy the fixture to `tmp/work` and commit it as the single initial commit."""
    work = tmp / "work"
    shutil.copytree(FIXTURE, work)
    git(work, "init", "-q", "-b", "main")
    # Local identity, no signing, no hooks: the developer's global git config is irrelevant.
    git(work, "config", "user.name", "Test")
    git(work, "config", "user.email", "test@example.com")
    git(work, "config", "commit.gpgsign", "false")
    git(work, "config", "core.hooksPath", "/dev/null")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "chore: initial commit")
    return work


class FixtureProjectTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.work = _copy_to_repo(Path(self._tmp.name))

    def test_status_reports_an_approved_spec_awaiting_a_build(self) -> None:
        # Run with the copy as the working directory, as the operator would.
        out = subprocess.run(
            ["python3", str(Path(sddcheck.__file__)), "status"],
            cwd=self.work, capture_output=True, text=True,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split(), ["discount", "spec-approved"])

    def test_config_and_marker_load(self) -> None:
        config = sddcheck.load_config(self.work)
        self.assertEqual(config.test_command, "python3 -m unittest discover -s tests")
        self.assertEqual((self.work / "docs/.sdd-version").read_text().strip(), "5")
        # The fixture's test file is a test by the fixture's own globs.
        self.assertTrue(sddcheck.is_test_path(config, "tests/test_pricing.py"))
        self.assertFalse(sddcheck.is_test_path(config, "src/pricing.py"))

    def test_own_test_command_passes(self) -> None:
        config = sddcheck.load_config(self.work)
        out = subprocess.run(
            config.test_command, shell=True, cwd=self.work, capture_output=True, text=True
        )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_own_test_command_fails_on_a_test_file_that_cannot_load(self) -> None:
        # The gate's collection probe relies on this: a test file the command loads
        # must, once corrupted, make the command fail.
        config = sddcheck.load_config(self.work)
        (self.work / "tests/test_pricing.py").write_bytes(sddcheck._UNLOADABLE)
        out = subprocess.run(
            config.test_command, shell=True, cwd=self.work, capture_output=True, text=True
        )
        self.assertNotEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_no_test_names_a_criterion_yet(self) -> None:
        out = run_cli("--root", self.work, "ac-coverage", "discount")
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        for n in (1, 2, 3):
            self.assertIn(f"AC-discount-{n}", out.stdout)

    def test_spec_hash_succeeds(self) -> None:
        out = run_cli("--root", self.work, "spec-hash", "discount")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(out.stdout.strip()), 64)

    def test_spec_has_three_criteria_and_changes_nothing(self) -> None:
        spec = sddcheck.load_spec(self.work, "discount")
        self.assertEqual(spec.status, "approved")
        self.assertEqual(spec.ac_ids, [f"AC-discount-{n}" for n in (1, 2, 3)])
        self.assertFalse(spec.changes_behaviour)

    def test_pricing_has_no_discount_yet(self) -> None:
        source = (self.work / "src/pricing.py").read_text()
        self.assertNotIn("def discount", source)
        self.assertIn("def subtotal", source)


if __name__ == "__main__":
    unittest.main()
