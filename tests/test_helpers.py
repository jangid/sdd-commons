"""Smoke test for the shared helpers; also keeps the unittest hook from exiting 5 on an empty suite."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import approve, commit, git, make_repo, write_area, write_change, write_plan


class HelpersTest(unittest.TestCase):
    """The helpers build repositories in the documented on-disk formats."""

    def test_repo_area_change_plan_commit(self):
        with tempfile.TemporaryDirectory() as d:
            repo = make_repo(Path(d) / "r")
            self.assertTrue((repo / ".sdd/config.toml").exists())
            self.assertEqual((repo / "docs/.sdd-version").read_text(), "6\n")
            area = write_area(repo, "demo", {1: "one", 2: "two", 3: "three"})
            self.assertIn("**AC-demo-3** three", area.read_text())
            self.assertIn("next: 4", area.read_text())
            note = write_change(repo, "c")
            self.assertIn("## Defects\n\nNone.", note.read_text())
            approve(repo, "c")
            recorded = next(
                ln.partition(":")[2].strip()
                for ln in note.read_text().splitlines()
                if ln.startswith("contract_sha256:")
            )
            self.assertEqual(len(recorded), 64)
            self.assertIn("status: approved", note.read_text())
            plan = write_plan(repo, "c", chunks=2, ticked=1)
            text = plan.read_text()
            self.assertIn("- [x] **C1** — ", text)
            self.assertIn("- [ ] **C2** — ", text)
            self.assertIn(f"contract_sha256: {recorded}", text)  # copied from the note
            sha = commit(repo, "feat(c): x", {"src/new.py": "x = 1\n", "src/app.py": None})
            self.assertEqual(sha, git(repo, "rev-parse", "HEAD"))
            self.assertFalse((repo / "src/app.py").exists())
            self.assertFalse((make_repo(Path(d) / "n", None) / ".sdd").exists())


if __name__ == "__main__":
    unittest.main()
