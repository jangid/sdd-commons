"""The end-to-end fixture stays a valid marker-6 project that a change can start from.

The fixture (`tests/fixture-project/`) is copied to a scratch directory by a person
proving a release; these tests copy it the same way and check that what `sdd:spec`,
`sdd:build` and `sdd:run` would find is what the procedure in CONTRIBUTING.md
assumes: a specification with one area, `pricing`, whose two criteria are named by
the existing tests, no change yet, and two request documents to start changes from.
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

    def test_status_reports_one_area_two_criteria_and_no_change(self) -> None:
        # Run with the copy as the working directory, as the operator would. With no
        # change and no run, the totals line is all status prints.
        out = subprocess.run(
            ["python3", str(Path(sddcheck.__file__)), "status"],
            cwd=self.work, capture_output=True, text=True,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, "spec\t1\t2\n")
        self.assertEqual(sddcheck.list_changes(self.work), [])
        self.assertEqual(sddcheck.list_runs(self.work), [])
        self.assertFalse((self.work / "docs/sdd/changes").exists())

    def test_config_and_marker_load(self) -> None:
        config = sddcheck.load_config(self.work)
        self.assertEqual(config.test_command, "python3 -m unittest discover -s tests")
        self.assertEqual((self.work / "docs/.sdd-version").read_text().strip(), "6")
        # The fixture's test file is a test by the fixture's own globs.
        self.assertTrue(sddcheck.is_test_path(config, "tests/test_pricing.py"))
        self.assertFalse(sddcheck.is_test_path(config, "src/pricing.py"))

    def test_the_pricing_area_describes_subtotal(self) -> None:
        spec = sddcheck.load_system_spec(self.work)
        self.assertEqual(list(spec), ["pricing"])
        area = spec["pricing"]
        self.assertEqual(area.next, 3)
        self.assertEqual([c.id for c in area.criteria], ["AC-pricing-1", "AC-pricing-2"])
        for criterion in area.criteria:
            self.assertIn("subtotal", criterion.text)
        # The index lists the area.
        index = (self.work / "docs/sdd/spec/README.md").read_text()
        self.assertIn("pricing.md", index)

    def test_coverage_is_clean(self) -> None:
        # Each criterion is named by tests/test_pricing.py, and no test names an id the
        # specification lacks.
        out = run_cli("--root", self.work, "coverage")
        self.assertEqual((out.returncode, out.stdout), (0, ""), out.stderr)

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

    def test_pricing_has_no_discount_yet(self) -> None:
        source = (self.work / "src/pricing.py").read_text()
        self.assertNotIn("discount", source)
        self.assertIn("def subtotal", source)

    def test_the_requests_the_proof_runs_start_from(self) -> None:
        # Proof run (a): one change, from requests/discount.md, holding the 1.0
        # discount's three behaviours: the 10% rounded down, the inclusive threshold,
        # and an unknown code as an error.
        discount = (self.work / "requests/discount.md").read_text()
        self.assertIn("discount(total, code)", discount)
        for n, examples in (
            (1, ('discount(20000, "SAVE10")` is `18000`', 'discount(10005, "SAVE10")` is `9005`')),
            (2, ('discount(10000, "SAVE10")` is `9000`', 'discount(9999, "SAVE10")`, is `9999`')),
            (3, ('discount(20000, "BOGUS")` raises `ValueError`',)),
        ):
            item = discount.split(f"\n{n}. ", 1)[1].split(f"\n{n + 1}. ", 1)[0]
            for example in examples:
                self.assertIn(example, " ".join(item.split()), n)
        # Proof run (b): two changes, discount then tax, from requests/two-changes.md.
        two = (self.work / "requests/two-changes.md").read_text()
        discount_part, tax_part = two.split("## 2. Tax", 1)
        self.assertIn("discount(total, code)", discount_part)
        self.assertIn("tax(total, region)", tax_part)
        # The pence point is settled in writing; the rounding of tax is not, and
        # nothing in the tax section borrows the discount's rounding down, so the
        # run's ask rule must pause on it.
        flat_tax = " ".join(tax_part.split())
        self.assertIn("a whole number of pence", flat_tax)
        self.assertIn("This request does not say how a tax", flat_tax)
        for settling in ("rounded down", "round down", "rounds down", "//", "floor",
                         "round up", "nearest"):
            self.assertNotIn(settling, flat_tax)
        # No 1.x layout is left in the fixture.
        self.assertFalse((self.work / "docs/sdd/discount").exists())


if __name__ == "__main__":
    unittest.main()
