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


class SkillShapeTest(unittest.TestCase):
    """The four operator skills: their frontmatter, and every name they drive is real."""

    def test_the_four_skills_exist(self):
        self.assertEqual({d.name for d in skill_dirs()}, {"spec", "build", "status", "migrate"})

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
        # Every key build.js requires is passed; every key passed is one build.js
        # reads. Optional keys (those with a default) may be omitted.
        required, optional = workflow_arg_keys("build")
        passed = skill_arg_keys("build")
        self.assertLessEqual(required, passed, f"missing {required - passed}")
        self.assertLessEqual(passed, required | optional, f"unread {passed - required - optional}")

    def test_build_skill_refuses_before_it_replans(self):
        # The re-plan is the only pre-launch step that changes the repository; it
        # must come after every refusal, and delete exactly its two paths by name.
        text = skill_text("build")
        last_refusal = max(
            text.index("not the default branch"),
            text.index("working tree is clean"),
            text.index("Workflow tool is available"),
        )
        self.assertLess(last_refusal, text.index("git rm"))
        self.assertIn('git commit -m "chore(<feature>): re-plan" --', text)

    def test_build_skill_launches_the_workflow_by_name(self):
        text = skill_text("build")
        self.assertIn('name: "sdd:build"', text)
        # Measured: a scriptPath into the plugin directory is refused (design §12, S2).
        self.assertNotIn("scriptPath", text)

    def test_build_skill_names_the_gate_command(self):
        self.assertIn('sddcheck.py" gate', skill_text("build"))

    def test_build_skill_never_pushes_or_opens_a_pull_request(self):
        # Gate two is the operator's from the first outward step (design §7.1).
        text = skill_text("build")
        self.assertIn("never pushes", text)
        self.assertIn("never opens a pull request", text)
        self.assertNotIn("git push", text)

    def test_build_skill_names_the_result_file(self):
        self.assertIn("docs/sdd/<feature>/report.md", skill_text("build"))

    def test_migrate_writes_marker_last(self):
        # The marker is what says "migrated": a run interrupted before it must
        # read as unmigrated, so every required step comes before it, and only
        # the optional baseline after it (design §8.1).
        steps = migrate_steps()
        numbers = [n for n, _, _ in steps]
        self.assertEqual(numbers, list(range(1, len(steps) + 1)), "steps are numbered 1..n")
        self.assertGreaterEqual(len(steps), 5)
        *required, marker, baseline = steps
        self.assertIn("docs/.sdd-version", marker[1])
        self.assertIn("chore(sdd): migrate to marker 5", marker[2])
        self.assertIn("baseline", baseline[1].lower())
        self.assertIn("optional", baseline[1].lower())
        for _, title, body in required:
            self.assertNotIn(".sdd-version", title + body, f"step {title!r} writes the marker early")

    def test_migrate_launches_the_baseline_by_name(self):
        text = skill_text("migrate")
        self.assertIn('name: "sdd:baseline"', text)
        self.assertNotIn("scriptPath", text)

    def test_migrate_args_match_what_baseline_js_reads(self):
        required, optional = workflow_arg_keys("baseline")
        passed = skill_arg_keys("migrate")
        self.assertLessEqual(required, passed, f"missing {required - passed}")
        self.assertLessEqual(passed, required | optional, f"unread {passed - required - optional}")

    def test_migrate_never_deletes_old_documents_or_pushes(self):
        text = skill_text("migrate")
        for forbidden in ("rm -r", "git rm", "git push"):
            self.assertNotIn(forbidden, text)
        self.assertIn("never pushes", text)

    def test_migrate_refuses_before_it_writes(self):
        # Refusals change nothing, so all of them come before the first step.
        text = skill_text("migrate")
        first_step = text.index("### 1.")
        body = text[text.index("\n---\n", 4) :]  # past the frontmatter
        for refusal in ("already migrated", "not a git repository", "uncommitted", "no 0.x documents"):
            self.assertLess(body.index(refusal), body.index("### 1."), refusal)
        # A project that never used the old layout is pointed to sdd:spec.
        self.assertLess(body.index("sdd:spec"), body.index("### 1."))

    def test_migrate_names_its_outputs_once_for_the_refusal_and_the_commit(self):
        # A re-run must accept, and the commit must stage, whatever an earlier
        # interrupted run wrote: both read the same one list.
        text = skill_text("migrate")
        phrase = "the migration's own outputs"
        definition = text.index(phrase)
        self.assertLess(definition, text.index("### 1."))
        self.assertIn("--untracked-files=all", text)
        refusals = text[definition + len(phrase) : text.index("### 1.")]
        self.assertIn(phrase, refusals, "refusal 3 refers to the list")
        marker_step = migrate_steps()[-2][2]
        self.assertIn(phrase, marker_step, "step 4 stages the list")
        # Step 1 checks the ignore rule even when the config already exists.
        config_step = " ".join(migrate_steps()[0][2].split())  # line breaks read as spaces
        self.assertIn("git check-ignore", config_step)
        self.assertIn("even when the file already existed", config_step)

    def test_migrate_feature_names_follow_the_token_rule(self):
        self.assertIn("[a-z0-9]+(-[a-z0-9]+)*", skill_text("migrate"))

    def test_migrate_pins_the_baseline_commit_and_explains_every_error(self):
        text = skill_text("migrate")
        self.assertIn('git commit -m "docs(sdd): record sabotage baseline" -- docs/sdd/baseline.md', text)
        for error in ("baseline-failed", "agent-died", "nothing-measured"):
            self.assertIn(error, text)

    def test_saboteur_knows_a_job_may_name_whole_modules(self):
        text = (PLUGIN / "agents" / "saboteur.md").read_text()
        self.assertIn("baseline", text)

    def test_spec_skill_states_the_token_format(self):
        text = skill_text("spec")
        self.assertIn("AC-<feature>-<n>", text)
        self.assertIn("## Acceptance criteria", text)
        self.assertIn("## Behaviour that changes", text)

    def test_focused_test_command_reaches_the_workflow_from_the_config(self):
        # The setting is offered where the config is written and passed on by
        # the build skill; otherwise the workflow never sees it.
        self.assertIn("focused_test_command", skill_text("spec"))
        self.assertIn("focused_test_command", skill_text("migrate"))
        self.assertIn('focusedTestCommand: "<focused_test_command', skill_text("build"))

    def test_spec_skill_splits_a_larger_idea_into_a_feature_map(self):
        # An input holding several features is split, confirmed by the operator
        # and recorded before any spec is written; one feature is specced per run.
        text = " ".join(skill_text("spec").split())  # line breaks read as spaces
        self.assertIn("docs/sdd/features.md", text)
        self.assertIn("| Feature | Scope | Source | Depends on |", text)
        self.assertIn("ask the operator to confirm", text)
        self.assertIn("spec one feature in this run", text)
        # The map carries no status of its own: sdd:status derives it from disk
        # and reports mapped features that have no spec yet.
        self.assertIn("It holds no status", text)
        self.assertIn("docs/sdd/features.md", skill_text("status"))


# --- Helpers for the skill tests -----------------------------------------------

# A model name or effort setting (tuned to one model), or a verdict token of the
# 0.2 harness (`VERDICT:`, `CHUNK_VERDICT`, ...). Model words match in any case;
# verdict tokens are upper-case, so the plain English word "verdict" is allowed.
SKILL_FORBIDDEN = re.compile(
    r"(?i:\b(?:opus|sonnet|haiku|effort|maxTurns)\b)|[A-Z_]*VERDICT\b"
)

# `sddcheck.py" <subcommand>` or `sddcheck.py <subcommand>`, with an optional `--root DIR`.
SDDCHECK_CALL = re.compile(r'sddcheck\.py"?\s+(?:--root\s+\S+\s+)?([a-z][a-z-]*)')

def skill_dirs() -> list[Path]:
    """The plugin's skill directories, sorted."""
    return sorted(p for p in (PLUGIN / "skills").glob("*") if p.is_dir())


def skill_text(name: str) -> str:
    return (PLUGIN / "skills" / name / "SKILL.md").read_text()


def sddcheck_subcommands() -> set[str]:
    """The subcommand names sddcheck's argparse parser accepts."""
    parser = sddcheck._build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return set(sub.choices)


def migrate_steps() -> list[tuple[int, str, str]]:
    """The migrate skill's numbered steps as `(number, title, body)`, in order.

    A step is a `### <n>. <title>` heading; its body runs to the next heading.
    """
    text = skill_text("migrate")
    parts = re.split(r"^(### (\d+)\. .+)$", text, flags=re.MULTILINE)
    # re.split yields [before, heading, number, body, heading, number, body, ...].
    return [
        (int(parts[i + 1]), parts[i].removeprefix(f"### {parts[i + 1]}. "), parts[i + 2].split("\n## ")[0])
        for i in range(1, len(parts), 3)
    ]


def skill_arg_keys(skill: str) -> set[str]:
    """The keys of the `args` object in a skill's Workflow launch block.

    The block runs from `args: {` to the closing `}}`; each key opens its own line.
    """
    text = skill_text(skill)
    start = text.index("args: {")
    block = text[start + len("args: {") : text.index("}}", start)]
    return set(re.findall(r"^\s*([A-Za-z]\w*):", block, re.MULTILINE))


def workflow_arg_keys(name: str) -> tuple[set[str], set[str]]:
    """`(required, optional)` `args` keys of `workflows/<name>.js`.

    Required: the list its validation loop checks. Optional: every other
    `input.<key>` it reads (each has a default or a null/empty meaning).
    """
    js = (PLUGIN / "workflows" / f"{name}.js").read_text()
    listed = re.search(r"for \(const key of \[([^\]]*)\]\)", js).group(1)
    required = set(re.findall(r"'(\w+)'", listed))
    optional = set(re.findall(r"\binput\.(\w+)", js)) - required
    return required, optional


if __name__ == "__main__":
    unittest.main()
