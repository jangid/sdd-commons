"""Shape of the installed plugin: its agents, skills, manifest entry, and words it must not contain."""
import argparse
import json
import re
import unittest
from pathlib import Path

from tests.helpers import PLUGIN, frontmatter, tools

import sddcheck  # noqa: E402  (importable once tests.helpers has put tools/ on sys.path)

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

    def test_no_skill_exceeds_120_lines(self):
        # A bulky template may live in the skill's `references/` (checked below);
        # the SKILL.md body itself stays short.
        for d in skill_dirs():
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


class SkillShapeTest(unittest.TestCase):
    """The three operator skills: their frontmatter, and every name they drive is real."""

    def test_the_three_skills_exist(self):
        self.assertEqual({d.name for d in skill_dirs()}, {"spec", "build", "status"})

    def test_skill_frontmatter_is_name_and_description_only(self):
        for d in skill_dirs():
            fm = frontmatter(d / "SKILL.md")
            self.assertEqual(set(fm), {"name", "description"}, d.name)
            self.assertEqual(fm["name"], d.name)
            # The description is what a session matches on: when to use, and when not.
            self.assertIn("Use when", fm["description"], d.name)
            self.assertIn("Do not use", fm["description"], d.name)

    def test_skills_carry_no_model_or_verdict_vocabulary(self):
        for d in skill_dirs():
            for f in sorted(d.rglob("*.md")):
                text = f.read_text()
                found = SKILL_FORBIDDEN.findall(text)
                self.assertEqual(found, [], f"{f.relative_to(PLUGIN)} names {found}")

    def test_named_sddcheck_subcommands_exist(self):
        real = sddcheck_subcommands()
        named = set()
        for d in skill_dirs():
            for f in sorted(d.rglob("*.md")):
                found = set(SDDCHECK_CALL.findall(f.read_text()))
                self.assertLessEqual(found, real, f"{f.relative_to(PLUGIN)} names {found - real}")
                named |= found
        # The skills drive at least these; an empty match would make the check vacuous.
        self.assertLessEqual({"status", "spec-hash", "gate"}, named)

    def test_build_args_match_what_build_js_reads(self):
        self.assertEqual(build_skill_arg_keys(), build_js_arg_keys())

    def test_build_skill_launches_the_workflow_by_name(self):
        text = skill_text("build")
        self.assertIn('name: "sdd:build"', text)
        # Measured: a scriptPath into the plugin directory is refused (design §12, S2).
        self.assertNotIn("scriptPath", text)

    def test_build_skill_names_the_gate_command(self):
        self.assertIn('sddcheck.py" gate', skill_text("build"))

    def test_build_skill_never_pushes_unasked(self):
        text = skill_text("build")
        self.assertIn("never push", text.lower())
        self.assertIn("gh pr create", text)

    def test_spec_skill_states_the_token_format(self):
        text = skill_text("spec")
        self.assertIn("AC-<feature>-<n>", text)
        self.assertIn("## Behaviour that changes", text + reference_text("spec"))

    def test_named_references_exist_and_every_reference_is_named(self):
        for d in skill_dirs():
            text = (d / "SKILL.md").read_text()
            named = set(REFERENCE.findall(text))
            for rel in named:
                self.assertTrue((d / rel).is_file(), f"{d.name} names missing {rel}")
            on_disk = {
                f"references/{f.name}" for f in (d / "references").glob("*") if f.is_file()
            }
            self.assertEqual(on_disk - named, set(), f"{d.name}: unnamed reference files")


# --- Helpers for the skill tests -----------------------------------------------

# A model name or effort setting (tuned to one model), or a verdict token of the
# 0.2 harness (`VERDICT:`, `CHUNK_VERDICT`, ...). Model words match in any case;
# verdict tokens are upper-case, so the plain English word "verdict" is allowed.
SKILL_FORBIDDEN = re.compile(
    r"(?i:\b(?:opus|sonnet|haiku|effort|maxTurns)\b)|[A-Z_]*VERDICT\b"
)

# `sddcheck.py" <subcommand>` or `sddcheck.py <subcommand>`, with an optional `--root DIR`.
SDDCHECK_CALL = re.compile(r'sddcheck\.py"?\s+(?:--root\s+\S+\s+)?([a-z][a-z-]*)')

# A path into the skill's own `references/` directory.
REFERENCE = re.compile(r"references/[A-Za-z0-9_.-]+\.md")


def skill_dirs() -> list[Path]:
    """The plugin's skill directories, sorted."""
    return sorted(p for p in (PLUGIN / "skills").glob("*") if p.is_dir())


def skill_text(name: str) -> str:
    return (PLUGIN / "skills" / name / "SKILL.md").read_text()


def reference_text(name: str) -> str:
    """All of a skill's reference files, concatenated ('' when it has none)."""
    refs = sorted((PLUGIN / "skills" / name / "references").glob("*.md"))
    return "\n".join(f.read_text() for f in refs)


def sddcheck_subcommands() -> set[str]:
    """The subcommand names sddcheck's argparse parser accepts."""
    parser = sddcheck._build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return set(sub.choices)


def build_skill_arg_keys() -> set[str]:
    """The keys of the `args` object in the build skill's Workflow launch block.

    The block runs from `args: {` to the closing `}}`; each key opens its own line.
    """
    text = skill_text("build")
    start = text.index("args: {")
    block = text[start + len("args: {") : text.index("}}", start)]
    return set(re.findall(r"^\s*([A-Za-z]\w*):", block, re.MULTILINE))


def build_js_arg_keys() -> set[str]:
    """Every `args` key build.js reads: its required-key list and each `input.<key>`."""
    js = (PLUGIN / "workflows" / "build.js").read_text()
    required = re.search(r"for \(const key of \[([^\]]*)\]\)", js).group(1)
    keys = set(re.findall(r"'(\w+)'", required))
    keys |= set(re.findall(r"\binput\.(\w+)", js))
    return keys


if __name__ == "__main__":
    unittest.main()
