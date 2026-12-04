"""Shape of the installed plugin: its agents, its manifest entry, and words it must not contain."""
import json
import unittest

from tests.helpers import PLUGIN, frontmatter, tools

MARKETPLACE = PLUGIN.parent.parent / ".claude-plugin" / "marketplace.json"

# Strings that mark a tool-call budget or turn limit (anti-goal: numbers tuned to one model).
BUDGET_WORDS = ("Budget:", "maxTurns", "tool calls", "REDO_MAX")


class PluginShapeTest(unittest.TestCase):
    """The plugin ships four agents, lists exactly what exists, and carries no budgets."""

    def test_agents_have_no_model_and_match_filename(self):
        for p in sorted((PLUGIN / "agents").glob("*.md")):
            fm = frontmatter(p)
            self.assertEqual(set(fm), {"name", "description", "tools", "color"}, p.name)
            self.assertEqual(fm["name"], p.stem)
            self.assertIn("Use when", fm["description"], p.name)
            self.assertLess(len(p.read_text().splitlines()), 60, p.name)
        self.assertEqual(
            {p.stem for p in (PLUGIN / "agents").glob("*.md")},
            {"implementer", "test-writer", "saboteur", "reviewer"},
        )

    def test_reviewer_cannot_write(self):
        self.assertTrue({"Write", "Edit", "NotebookEdit"}.isdisjoint(tools("reviewer")))

    def test_marketplace_lists_exactly_what_exists(self):
        entry = next(
            p for p in json.loads(MARKETPLACE.read_text())["plugins"] if p["name"] == "sdd"
        )
        skills = {f"./skills/{d.name}" for d in (PLUGIN / "skills").glob("*") if d.is_dir()}
        agents = {f"./agents/{f.name}" for f in (PLUGIN / "agents").glob("*.md")}
        self.assertEqual(set(entry["skills"]), skills)
        self.assertEqual(set(entry["agents"]), agents)

    def test_no_skill_has_references_dir_or_exceeds_120_lines(self):
        for d in sorted(p for p in (PLUGIN / "skills").glob("*") if p.is_dir()):
            self.assertFalse((d / "references").exists(), d)
            self.assertTrue((d / "SKILL.md").is_file(), d)
            lines = (d / "SKILL.md").read_text().splitlines()
            self.assertLessEqual(len(lines), 120, d)

    def test_no_budget_vocabulary(self):
        # Every shipped file; __pycache__ is generated locally and never shipped.
        for f in sorted(p for p in PLUGIN.rglob("*") if p.is_file()):
            if "__pycache__" in f.parts:
                continue
            text = f.read_bytes().decode("utf-8", errors="replace")
            for word in BUDGET_WORDS:
                self.assertNotIn(word, text, f"{f.relative_to(PLUGIN)} contains {word!r}")


if __name__ == "__main__":
    unittest.main()
