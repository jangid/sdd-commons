"""Smoke test for the shared helpers; also keeps the unittest hook from exiting 5 on an empty suite."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from tests.helpers import commit, git, make_repo, write_plan, write_spec


class HelpersTest(unittest.TestCase):
    """The helpers build repositories in the documented on-disk formats."""

    def test_repo_spec_plan_commit(self):
        with tempfile.TemporaryDirectory() as d:
            repo = make_repo(Path(d) / "r")
            self.assertTrue((repo / ".sdd/config.toml").exists())
            spec = write_spec(repo, "demo", acs=3)
            self.assertIn("**AC-demo-3**", spec.read_text())
            self.assertIn("## Behaviour that changes\n\nNone.", spec.read_text())
            plan = write_plan(repo, "demo", chunks=2, ticked=1)
            text = plan.read_text()
            self.assertIn("- [x] **C1** — ", text)
            self.assertIn("- [ ] **C2** — ", text)
            self.assertIn(hashlib.sha256(spec.read_bytes()).hexdigest(), text)
            sha = commit(repo, "feat(demo): x", {"src/new.py": "x = 1\n", "src/app.py": None})
            self.assertEqual(sha, git(repo, "rev-parse", "HEAD"))
            self.assertFalse((repo / "src/app.py").exists())
            self.assertFalse((make_repo(Path(d) / "n", None) / ".sdd").exists())


if __name__ == "__main__":
    unittest.main()
