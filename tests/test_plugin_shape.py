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
        # Five skills: spec, build, run, status, migrate (design §7.4).
        self.assertEqual(len(entry["skills"]), 5)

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
    """The five operator skills: their frontmatter, and every name they drive is real."""

    def test_the_five_skills_exist(self):
        self.assertEqual(
            {d.name for d in skill_dirs()}, {"spec", "build", "run", "status", "migrate"}
        )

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
        self.assertLessEqual(
            {"status", "delta", "contract-hash", "amendment", "unfinished", "gate"}, named
        )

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
        self.assertIn('git commit -m "chore(<change>): re-plan" --', text)

    def test_build_skill_refuses_a_stale_approval(self):
        # An edit after approval makes the recorded contract hash wrong (design §7.3):
        # the build refuses before launching, and points back to sdd:spec.
        text = skill_text("build")
        before_launch = text[: text.index("## Launching")]
        self.assertIn("approval-stale", before_launch)
        self.assertIn("sdd:spec", paragraph_with(before_launch, "approval-stale"))

    def test_build_skill_passes_the_contract_from_the_delta(self):
        # The contract is `sddcheck.py delta` plus the note's defects (design §7.3);
        # the starting ledger is passed on every launch (build.js requires it).
        text = skill_text("build")
        self.assertIn('sddcheck.py" delta <change>', text)
        self.assertIn("## Defects", text)
        self.assertLessEqual({"contract", "ledger"}, skill_arg_keys("build"))

    def test_build_skill_amends_an_additive_amendment_and_replans_otherwise(self):
        # Design §7.6: an additive amendment launches with `amend`; any other
        # amendment re-plans, and the amendment check comes before the re-plan.
        text = skill_text("build")
        flat = " ".join(text.split())
        self.assertIn('sddcheck.py" amendment <change>', text)
        self.assertIn("amend", skill_arg_keys("build"))
        self.assertLess(text.index('sddcheck.py" amendment'), text.index("git rm"))
        self.assertIn("Otherwise ask whether to re-plan", flat)

    def test_build_report_lists_unspecified_behaviour_between_sabotage_and_review(self):
        text = skill_text("build")
        self.assertLess(text.index("`## Sabotage`"), text.index("`## Unspecified behaviour`"))
        self.assertLess(text.index("`## Unspecified behaviour`"), text.index("`## Review`"))
        # The two ways to settle an entry, both through sdd:spec.
        flat = " ".join(paragraph_with(text, "`## Unspecified behaviour`").split())
        self.assertIn("## Left open on purpose", flat)
        self.assertIn("sdd:spec", flat)

    def test_build_skill_measures_from_the_notes_base(self):
        # The gate and unfinished take the base from the note; a `--base` that
        # differs is refused, so the skill passes none.
        text = skill_text("build")
        self.assertIn('sddcheck.py" gate <change>', text)
        self.assertIn('sddcheck.py" unfinished <change>', text)
        # `gh pr create --base` is another command; no sddcheck call carries one.
        self.assertIsNone(re.search(r'sddcheck\.py"?[^\n`]*--base', text))

    def test_build_skill_stops_on_a_checker_error_or_a_declined_replan(self):
        flat = " ".join(skill_text("build").split())
        self.assertIn("Exit 2 from `amendment` or `unfinished`: relay the message and stop", flat)
        self.assertIn("On no, stop", flat)
        # The gate probes files naming a criterion the change added or modified,
        # or one a defect names (`touched_ids`).
        self.assertIn("added or modified, or one a defect names", flat)

    def test_build_skill_launches_the_workflow_by_name(self):
        text = skill_text("build")
        self.assertIn('name: "sdd:build"', text)
        # The fallback reads the script from the installed plugin and passes its
        # text: a relative path string would fail in a consumer repository.
        self.assertIn(
            "Read `${CLAUDE_PLUGIN_ROOT}/workflows/build.js` and pass its text as `script`",
            " ".join(text.split()),
        )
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
        self.assertIn("docs/sdd/changes/<change>/report.md", skill_text("build"))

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

    def test_spec_skill_states_the_area_format(self):
        # Design §7.2: criteria live in area files of the one system specification.
        text = skill_text("spec")
        for phrase in ("docs/sdd/spec/", "AC-<area>-<n>", "## Criteria", "next:",
                       "## Left open on purpose", "[a-z0-9]+(-[a-z0-9]+)*"):
            self.assertIn(phrase, text)
        self.assertNotIn("## Behaviour that changes", text)

    def test_spec_skill_writes_the_change_note_and_approves_by_hash(self):
        # Design §7.2 and §7.4: the note's sections, and approval writing the
        # contract hash after `base:`, which the hash covers.
        text = skill_text("spec")
        flat = " ".join(text.split())
        for phrase in ("change.md", "## Intent", "## Non-goals", "## Assumptions",
                       "## Defects", "## Other tests that change", "approved_by: operator",
                       "docs(<change>): approve"):
            self.assertIn(phrase, text)
        approval = text[text.index("## Approval"):]
        self.assertIn('sddcheck.py" contract-hash <change>', approval)
        self.assertIn("contract_sha256", approval)
        self.assertIn("the hash covers `base:`", " ".join(approval.split()))
        self.assertIn("no criterion text", flat)

    def test_spec_skill_sets_up_on_the_branch_and_makes_set_up_the_base(self):
        # The change (or run) is named and its branch created before the set-up
        # commit, and that commit is the change's base.
        text = skill_text("spec")
        flat = " ".join(text.split())
        self.assertLess(flat.index("create and switch to a branch"), flat.index("chore(sdd): set up"))
        self.assertIn("the set-up commit is the change's `base:`", flat)
        self.assertIn("the first commit on the run's branch", flat)
        # The plan cannot record its own commit: its base is the commit it sits on,
        # and the run's first change branches from the plan's commit.
        self.assertIn("The run plan's `base:` is the commit the plan is committed on top of", flat)
        self.assertIn("the run's first change branches from the plan's commit", flat)
        # Every list section of the note says `None.` when empty, or sddcheck refuses it.
        self.assertIn("`## Defects` (each item naming", flat)
        self.assertIn("or `None.`), `## Other tests that change`", flat)

    def test_spec_skill_points_a_project_with_code_to_migrate(self):
        # A project with code that never used sdd needs its specification derived
        # first (design §7.4); one with no source code yet is set up here.
        text = skill_text("spec")
        flat = " ".join(paragraph_with(text, "matches the source globs").split())
        self.assertIn("sdd:migrate", flat)
        self.assertIn("docs/.sdd-version", text)
        self.assertIn("focused_test_command", text)

    def test_focused_test_command_reaches_the_workflow_from_the_config(self):
        # The setting is offered where the config is written and passed on by
        # the build skill; otherwise the workflow never sees it.
        self.assertIn("focused_test_command", skill_text("spec"))
        self.assertIn("focused_test_command", skill_text("migrate"))
        self.assertIn('focusedTestCommand: "<focused_test_command', skill_text("build"))

    def test_spec_skill_amends_from_draft(self):
        # A passed change's pass is judged at its report's head while the note on disk
        # keeps its approval; an amendment sets the note back to draft first, so a
        # change being amended reads `draft`, passed or not, never a leftover `pass`.
        text = skill_text("spec")
        amend = " ".join(paragraph_with(text, "**Amending an approved change**").split())
        self.assertIn("first set the note's `status: draft`", amend)
        self.assertIn("passed or not, it reads `draft`", amend)
        self.assertNotIn("reads `approval-stale`", amend)

    def test_spec_skill_splits_a_larger_input_into_a_run_plan(self):
        # An input holding several changes is split into a run plan the operator
        # confirms; one change is specced per conversation, sdd:run drives the rest.
        text = " ".join(skill_text("spec").split())  # line breaks read as spaces
        self.assertIn("docs/sdd/runs/<run>/plan.md", text)
        self.assertIn("| Change | Scope | Source | Depends on |", text)
        self.assertIn("ask the operator to confirm", text)
        self.assertIn("spec one change in this conversation", text)
        self.assertIn("sdd:run <run>", text)
        # The plan carries no status per change: sdd:status derives it from disk.
        self.assertIn("no status per change", text)
        self.assertNotIn("features.md", text)

    def test_status_reads_changes_runs_and_the_specification(self):
        text = skill_text("status")
        flat = " ".join(text.split())
        for phase in ("draft", "approval-stale", "approved", "plan-stale", "building",
                      "built", "pass", "fail", "blocked"):
            self.assertIn(f"| `{phase}` |", text)
        self.assertIn("run\\t<run>", text)
        self.assertIn("spec\\t<areas>\\t<criteria>", text)
        self.assertIn("totals", flat)
        self.assertIn("error: <message>", text)
        self.assertIn("run\\t<run>\\terror:", text)
        self.assertIn("spec\\terror:", text)
        # A broken plan.md is re-planned by sdd:build, not fixed through sdd:spec.
        self.assertIn("a broken `plan.md` is re-planned by `sdd:build`", flat)
        self.assertNotIn("features.md", text)

    def test_run_skill_executes_an_approved_run_plan(self):
        # Design §7.7 step 1: the plan approved once is the run's first human gate.
        text = skill_text("run")
        flat = " ".join(text.split())
        # The plan section's paragraph (the description also names the path).
        plan = " ".join(paragraph_with(text, "The run needs an approved").split())
        self.assertIn("docs/sdd/runs/<run>/plan.md", plan)
        self.assertIn("status: approved", plan)
        # Stacking: each change branches from the tip of the one before it.
        self.assertIn("tip of the last change that passed", flat)

    def test_run_skill_states_the_ask_rule(self):
        # Design §7.7: the four conditions under which the run must pause and ask.
        flat = " ".join(skill_text("run").split())
        for condition in ("two reasonable readings",
                          "modify or remove a criterion the plan did not name",
                          "security, loss of data or money", "nothing written settles it"):
            self.assertIn(condition, flat)

    def test_run_skill_self_approves_only_within_the_plan(self):
        # Design §7.7 step 2.4 and §7.5 check 3: a run never approves a change that
        # uses `## Other tests that change`, nor one adding an unplanned left-open line.
        text = skill_text("run")
        approval = " ".join(paragraph_with(text, "approved_by: run").split())
        self.assertIn("`## Other tests that change` is `None.`", approval)
        self.assertIn("no `## Left open on purpose` line the plan did not name", approval)
        self.assertIn("only criteria the plan named", approval)
        self.assertIn("no question under the ask rule is open", approval)
        self.assertIn("without changing what the plan intended", approval)
        # The hash covers `base:`: it is written before `contract_sha256`, as sdd:spec does.
        self.assertIn('sddcheck.py" contract-hash <change>', text)
        self.assertLess(approval.index("base:"), approval.index("contract_sha256"))

    def test_run_skill_cold_checks_once_with_the_reviewer(self):
        # Design §7.7 step 2.3: the reviewer reads the delta and note, one pass.
        flat = " ".join(skill_text("run").split())
        self.assertIn("sdd:reviewer", flat)
        self.assertIn('sddcheck.py" delta <change>', flat)
        self.assertIn("one pass", flat)
        self.assertIn("not re-reviewed", flat)

    def test_run_skill_builds_as_sdd_build_and_handles_a_block(self):
        # Design §7.7 steps 2.5 and 2.6.
        flat = " ".join(skill_text("run").split())
        self.assertIn("sdd:build", flat)
        for kind in ("`spec`", "`attempts`", "`agent-died`", "`integrity`", "`unspecified`"):
            self.assertIn(kind, flat)
        self.assertIn("retried once", flat)
        # Where sdd:build would ask or stop: a non-additive amendment re-plans (design
        # §7.6), and an `unfinished` refusal or any exit 2 is a pause.
        build = " ".join(paragraph_with(skill_text("run"), "**Build and gate**").split())
        self.assertIn("re-plan", build)
        self.assertIn("answers yes", build)
        self.assertIn("`unfinished`", build)
        self.assertIn("exit 2", build)

    def test_run_skill_pauses_the_whole_run_and_resumes_from_disk(self):
        # A pause stops the whole run at that change (the operator's decision,
        # 2026-12-05); all state is files and git, so `sdd:run <run>` resumes.
        text = skill_text("run")
        flat = " ".join(text.split())
        self.assertIn("A pause stops the whole run at that change", flat)
        pause = " ".join(paragraph_with(text, "**Pausing**").split())
        # The tree is left clean so a new session can resume: the draft is committed.
        self.assertIn("docs(<change>): draft", pause)
        # A change the run may not approve is the operator's, through sdd:spec.
        self.assertIn("sdd:spec <change>", pause)
        self.assertIn("approved_by: operator", pause)
        self.assertIn("stop before the step", pause)
        # One rule for every operator answer: the run records one it may record and
        # resumes; any other goes through sdd:spec, whose newer approval commit then
        # sends a `blocked` change to the build (no loop back to the same pause).
        self.assertIn("records it as `sdd:spec` would", pause)
        self.assertIn("record the answer and approve", pause)
        self.assertIn("the newer approval commit sends a `blocked` change to the build", pause)
        self.assertIn("sdd:run <run>", flat)
        self.assertIn('sddcheck.py" status', flat)
        self.assertIn("from disk", flat)

    def test_run_skill_never_pushes_or_edits_the_config(self):
        text = skill_text("run")
        flat = " ".join(text.split())
        self.assertIn("never pushes", flat)
        self.assertIn("never opens a pull request", flat)
        self.assertIn(".sdd/config.toml", flat)
        # Push commands are shown to the operator at the end, never run.
        self.assertIn("never run", paragraph_with(text, "git push"))

    def test_test_writer_changes_tests_of_modified_or_removed_criteria(self):
        # That is check 3's licence (design §7.6).
        text = " ".join((PLUGIN / "agents" / "test-writer.md").read_text().split())
        self.assertIn(
            "changes or deletes the existing tests that name a modified or removed criterion", text
        )
        self.assertIn("AC-<area>-<n>", text)
        self.assertIn("## Other tests that change", text)

    def test_reviewer_knows_the_cold_check_of_a_change(self):
        # Its second job, given by prompt (design §7.7 step 3, §7.8).
        text = " ".join((PLUGIN / "agents" / "reviewer.md").read_text().split())
        self.assertIn("cold check of a change", text)
        self.assertIn('python3 "${CLAUDE_PLUGIN_ROOT}/tools/sddcheck.py" delta <change>', text)
        for phrase in ("no test could fail on", "contradict", "outside the plan"):
            self.assertIn(phrase, text)

    def test_agents_speak_of_changes_not_features(self):
        for p in sorted((PLUGIN / "agents").glob("*.md")):
            text = p.read_text()
            self.assertNotIn("<feature>", text, p.name)
            self.assertNotIn("spec.md", text, p.name)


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


def paragraph_with(text: str, phrase: str) -> str:
    """The blank-line-separated paragraph of `text` holding `phrase` (AssertionError if none)."""
    for para in re.split(r"\n\s*\n", text):
        if phrase in para:
            return para
    raise AssertionError(f"no paragraph holds {phrase!r}")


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
