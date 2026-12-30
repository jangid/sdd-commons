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
        # Six skills: spec, build, run, status, migrate (design §7.4), and backfill,
        # which holds the migration's §8.3 and §8.4, split off when the skill cap was
        # 120 lines (design §11 allows a sixth skill for exactly that).
        self.assertEqual(len(entry["skills"]), 6)

    def test_no_skill_has_references_dir_or_exceeds_160_lines(self):
        # The operator raised the cap from 120 to 150 on 2026-12-06, and to 160 on
        # 2026-12-07 (the migrate skill splitting an unfinished 1.x feature).
        for d in sorted(p for p in (PLUGIN / "skills").glob("*") if p.is_dir()):
            self.assertFalse((d / "references").exists(), d)
            self.assertTrue((d / "SKILL.md").is_file(), d)
            lines = (d / "SKILL.md").read_text().splitlines()
            self.assertLessEqual(len(lines), 160, d)

    def test_no_budget_vocabulary(self):
        # Every shipped file; __pycache__ is generated locally and never shipped.
        for f in sorted(p for p in PLUGIN.rglob("*") if p.is_file()):
            if "__pycache__" in f.parts:
                continue
            text = f.read_bytes().decode("utf-8", errors="replace")
            for word in BUDGET_WORDS:
                self.assertNotIn(word, text, f"{f.relative_to(PLUGIN)} contains {word!r}")


class SkillShapeTest(unittest.TestCase):
    """The six operator skills: their frontmatter, and every name they drive is real."""

    def test_the_six_skills_exist(self):
        self.assertEqual(
            {d.name for d in skill_dirs()},
            {"spec", "build", "run", "status", "migrate", "backfill"},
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

    def test_every_approval_writes_the_label_before_the_hash(self):
        # The contract hash covers `approved_by` and `contract-hash` refuses a note
        # without it, so each skill that approves sets the label, then hashes.
        for skill, label in (("spec", "approved_by: operator"), ("run", "approved_by: run"),
                             ("migrate", "approved_by: operator"),
                             ("backfill", "approved_by: operator")):
            with self.subTest(skill=skill):
                para = " ".join(paragraph_with(skill_text(skill), f"`{label}`").split())
                if "contract-hash" not in para:  # run's step 4 states the rule first
                    para = " ".join(paragraph_with(
                        skill_text(skill), f"`{label}` first").split())
                self.assertIn("contract-hash", para)
                self.assertLess(para.index(label), para.index("contract-hash"))
                self.assertIn("covers the label", para)

    def test_build_skill_launches_with_what_build_input_prints(self):
        # The args are read from disk by the checker, on a first launch and on a
        # resume alike, and passed on whole (tests/test_sddcheck_build_input.py
        # holds its keys against what build.js reads).
        flat = " ".join(skill_text("build").split())
        self.assertIn('sddcheck.py" build-input <change>', flat)
        self.assertIn("Pass that object unchanged, on a first launch and on every resume", flat)
        self.assertIn("never put it together by hand", flat)
        self.assertIn('Workflow {name: "sdd:build", args: <the JSON build-input printed>}', flat)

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
        launching = skill_text("build").split("## Launching")[1].split("## After it returns")[0]
        flat = " ".join(launching.split())
        self.assertIn("`contract` (the delta, plus the note's `## Defects`)", flat)
        self.assertIn("the `ledger` (`sabotage.json`'s entries)", flat)

    def test_build_skill_amends_an_additive_amendment_and_replans_otherwise(self):
        # Design §7.6: an additive amendment launches with `amend`; any other
        # amendment re-plans, and the amendment check comes before the re-plan.
        text = skill_text("build")
        flat = " ".join(text.split())
        self.assertIn('sddcheck.py" amendment <change>', text)
        self.assertIn("for an additive amendment, `amend`", flat)
        self.assertLess(text.index('sddcheck.py" amendment'), text.index("git rm"))
        self.assertIn("and ask whether to re-plan", flat)

    def test_build_says_questions_early_and_keeps_a_review_that_still_stands(self):
        text = (PLUGIN / "skills/build/SKILL.md").read_text()
        # Questions are on disk as each chunk closes; the operator is told where.
        self.assertIn("**While it builds**", text)
        self.assertIn("`question` lines", text)
        self.assertIn("amended only once the build has returned", text)
        # A review not run again is carried over from the old report, read first.
        self.assertIn("`review.kept`", text)
        self.assertIn("first Read the old report", text)
        # Crashed edits are listed apart and never called survivors.
        self.assertIn("apart the `crashed` ones", text)
        status = (PLUGIN / "skills/status/SKILL.md").read_text()
        self.assertIn("`question\\t<change>\\t<entry id>\\t<question>`", status)

    def test_build_report_lists_unspecified_behaviour_between_sabotage_and_review(self):
        text = skill_text("build")
        self.assertLess(text.index("`## Sabotage`"), text.index("`## Unspecified behaviour`"))
        self.assertLess(text.index("`## Unspecified behaviour`"), text.index("`## Review`"))
        # The two ways to settle an entry, both through sdd:spec.
        flat = " ".join(paragraph_with(text, "`## Unspecified behaviour`").split())
        self.assertIn("## Left open on purpose", flat)
        self.assertIn("sdd:spec", flat)

    def test_build_skill_says_what_each_answer_to_a_question_costs(self):
        # A criterion answering every question is what keeps a change in
        # rebuild rounds: its new code is sabotaged and asks questions in turn.
        flat = " ".join(skill_text("build").split())
        self.assertIn("say what each answer costs", flat)
        self.assertIn("a `## Left open on purpose` line builds nothing", flat)
        self.assertIn("planted edits of its own, which can raise further questions", flat)

    def test_skills_that_launch_a_workflow_clear_its_worktrees_once_it_has_ended(self):
        # Claude Code keeps every worktree an agent committed in; uncleared, one
        # long change fills a disk. Never during a run: a running agent's
        # worktree can be clean and would go too.
        for name in ("build", "backfill"):
            flat = " ".join(skill_text(name).split())
            self.assertIn('sddcheck.py" clear-worktrees', flat, name)
            self.assertIn("Never while a workflow is running", flat, name)
            self.assertIn("remove none it reports `kept`", flat, name)

    def test_run_skill_says_how_a_draft_written_ahead_joins_the_line(self):
        # Merged with the change before it, it fails that gate's history check
        # for good, which was found only after a whole build.
        flat = " ".join(skill_text("run").split())
        self.assertIn("A draft written ahead elsewhere", flat)
        self.assertIn("(a cherry-pick), never merged with it", flat)

    def test_build_skill_asks_for_the_history_findings_before_it_launches(self):
        # A merge the gate refuses for good is otherwise found after the whole build.
        text = skill_text("build")
        flat = " ".join(text.split())
        self.assertIn('sddcheck.py" history <change>', flat)
        self.assertLess(text.index('sddcheck.py" history'), text.index("## Launching"))
        self.assertIn("never by you", paragraph_with(text, 'sddcheck.py" history'))

    def test_a_block_naming_several_chunks_is_reported_and_answered_whole(self):
        # A blocked chunk is parked and the build goes on, so the result may name
        # several: leaving one out of the report costs another whole build.
        build = " ".join(skill_text("build").split())
        self.assertIn("the result's `blocked` and then every other entry of `parked`", build)
        self.assertIn("then the `waiting` chunks", build)
        run = " ".join(skill_text("run").split())
        self.assertIn("go on only if these rules settle every one, in one amendment; else pause", run)

    def test_a_scoped_amendment_keeps_the_plan_without_asking(self):
        # Hours of built chunks are lost only when nothing else is possible, and
        # then only on the operator's word.
        build = " ".join(skill_text("build").split())
        self.assertIn('On `"scoped": true` it is kept too, without asking', build)
        self.assertIn("Otherwise (both false) nothing built can be kept", build)
        self.assertLess(build.index('"scoped": true'), build.index("git rm"))

    def test_an_approved_run_plan_is_amended_only_between_two_changes(self):
        spec = " ".join(skill_text("spec").split())
        self.assertIn("**Amending an approved run plan** is the operator's alone, and only between two changes", spec)
        self.assertIn("the last one built has passed its gate and the next has no note yet", spec)
        run = " ".join(skill_text("run").split())
        self.assertIn("never edit an approved run plan yourself", run)

    def test_a_go_ahead_block_is_the_operators_to_lift(self):
        # The plan is committed and resuming builds it, so a resume the operator
        # did not ask for would be the go-ahead given by the wrong party.
        build = " ".join(skill_text("build").split())
        self.assertIn("`go-ahead`, the plan is committed and nothing is built", build)
        self.assertIn("only on the operator's clear yes run `sdd:build` again", build)
        run = " ".join(skill_text("run").split())
        self.assertIn("`go-ahead` (the plan needs something only the operator can allow: never resume it yourself)", run)

    def test_build_skill_runs_no_gate_on_a_blocked_build(self):
        # A blocked build cannot pass; the gate would run the whole suite to say so.
        flat = " ".join(skill_text("build").split())
        self.assertIn("Run the gate, unless the run blocked", flat)
        self.assertIn("write `Not run: the build blocked.` under `## Gate`", flat)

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

    def test_migrate_refuses_before_it_writes(self):
        # Refusals change nothing, so all of them come before the first step.
        text = skill_text("migrate")
        body = text[text.index("\n---\n", 4) :]  # past the frontmatter
        first_step = body.index("### 1.")
        for refusal in ("not a git repository", "already migrated", "no 0.x documents and no code",
                        "renames it under 1.x", "default branch", "uncommitted"):
            self.assertLess(body.index(refusal), first_step, refusal)
        # A project with neither old documents nor code is pointed to sdd:spec.
        self.assertLess(body.index("sdd:spec"), first_step)
        # A 1.x feature mid-build is no longer refused (the operator, 2026-12-07: a
        # build that keeps blocking is why a project leaves 1.x): step 2 splits it.
        self.assertNotIn("finish or abandon", text)

    def test_migrate_splits_an_unfinished_1x_feature(self):
        # Its built criteria (a ticked chunk lists them, or a tracked test names them)
        # passed no gate, so they go through the backfill as an area written after the
        # backfill's base; the rest stay a draft change. The list travels in the draft
        # note, so a resumed run finds it once the feature directory is deleted.
        _config, layout, derive = (" ".join(body.split()) for _, _, body in migrate_steps())
        for phrase in ("**An unfinished 1.x feature**", "`building`, `built`, `fail` or `blocked`",
                       "is split, never refused", "a ticked chunk (`- [x] **C<n>**`) lists it under `AC:`",
                       "or a tracked test names it", "Show the operator the split",
                       "the 1.x build is given up", "the backfill tests the built part",
                       "On a yes it becomes a draft change", "a line `Built under 1.x:`",
                       "their text as `spec.md` has it now", "the ticked chunks' `Paths:`"):
            self.assertIn(phrase, layout)
        # A criterion the operator moves to unbuilt leaves the specification, so a test
        # still naming it dangles; the backfill may only add comment lines to an existing
        # test, so the mention has to go before the backfill's base.
        for phrase in ("If the operator moves a built criterion to unbuilt",
                       "a dangling token the backfill cannot remove",
                       "in a commit of its own before step 3's `base:`"):
            self.assertIn(phrase, layout)
        for phrase in ("Each `Built under 1.x:` list first becomes the area `<feature>`",
                       "verbatim with their ids", "`next:` above every id the feature had",
                       "take the list out of the note", "one left with no criteria is the operator's to delete"):
            self.assertIn(phrase, derive)
        # The area is written in step 3, after the base, so it is in the backfill's delta.
        self.assertLess(derive.index("Built under 1.x"), derive.index("before any derived area"))
        # With one, there is always something to backfill.
        self.assertIn("and none was unfinished", derive)

    def test_migrate_names_its_outputs_once_for_the_refusal_and_the_marker_commit(self):
        # A re-run must accept, and the marker commit must stage, whatever an earlier
        # interrupted run wrote: both read the same one list.
        text = skill_text("migrate")
        phrase = "the migration's own outputs"
        definition = text.index(phrase)
        self.assertLess(definition, text.index("### 1."))
        self.assertIn("--untracked-files=all", text)
        refusals = " ".join(text[definition + len(phrase) : text.index("### 1.")].split())
        self.assertIn(phrase, refusals, "the clean-tree refusal refers to the list")
        marker = paragraph_with(skill_text("backfill"), "chore(sdd): migrate to marker 6")
        self.assertIn(phrase, " ".join(marker.split()), "the marker commit stages the list")
        # Step 1 checks the ignore rule even when the config already exists.
        config_step = " ".join(migrate_steps()[0][2].split())  # line breaks read as spaces
        self.assertIn("git check-ignore", config_step)
        self.assertIn("even when the file already existed", config_step)

    def test_migrate_commits_the_config_before_the_backfill_base(self):
        # Check 3 fails a change whose range edits `.sdd/config.toml`: the config,
        # and a focused command for the backfill, are committed before its base.
        config, _layout, derive = (" ".join(body.split()) for _, _, body in migrate_steps())
        self.assertIn('git commit -m "chore(sdd): set up the migration"', config)
        self.assertIn("before the backfill's base", config)
        self.assertIn("focused_test_command", config)
        self.assertIn("before any derived area", derive)
        # Said plainly: any edit fails the gate, and later only a rewrite helps.
        self.assertIn("edits the config at all, even to add `focused_test_command`", config)
        self.assertIn("by rewriting the branch", config)

    def test_migrate_lays_out_marker_five_features_keeping_their_ids(self):
        layout = " ".join(migrate_steps()[1][2].split())
        for phrase in ("Each `pass` feature becomes the area `<feature>`", "AC-<feature>-<n>",
                       "so no test is edited", "`## Behaviour that changes`",
                       "the operator confirming each",
                       "`spec-draft` or `spec-approved` feature becomes a draft change",
                       "From 0.x", "stay where they are"):
            self.assertIn(phrase, layout)

    def test_migrate_derives_the_backfill_and_takes_the_operators_approval(self):
        # Design §8.2: the derived specification is the change `backfill`, with one
        # chunk per area; the operator's approval is the migration's human gate.
        derive = " ".join(migrate_steps()[2][2].split())
        for phrase in ("docs/sdd/changes/backfill/change.md", "one chunk per area",
                       "chore(backfill): plan", "the one place they read all of it",
                       'sddcheck.py" contract-hash backfill', "## Expected failures",
                       "Where code and documents disagree, ask", "sdd:backfill"):
            self.assertIn(phrase, derive)

    def test_migrate_writes_marker_last(self):
        # The marker is what says "migrated". sdd:backfill writes it after the gate;
        # migrate's steps 1 and 2 never do; step 3 does only when nothing is left to
        # backfill, and only after the test command and `coverage` are clean.
        steps = migrate_steps()
        self.assertEqual([n for n, _, _ in steps], [1, 2, 3], "steps are numbered 1..n")
        for _, title, body in steps[:2]:
            self.assertNotIn(".sdd-version", title + body, f"step {title!r} writes the marker")
        flat = " ".join(skill_text("migrate").split())
        self.assertIn("by `sdd:backfill` once `gate backfill` passes", flat)
        none = " ".join(paragraph_with(steps[2][2], "nothing is uncovered").split())
        order = [none.index(p) for p in (
            "run the test command", 'sddcheck.py" coverage', "Only if both are clean",
            'git commit -m "chore(sdd): migrate to marker 6"',
        )]
        self.assertEqual(order, sorted(order))
        self.assertIn("dangling", none)
        # A finding is never waved through: an uncovered criterion is backfilled after
        # all; a dangling token or a failing suite goes to the operator, no marker.
        self.assertIn("something to backfill after all", none)
        self.assertIn("write no marker", none)
        self.assertEqual(none.count("docs/.sdd-version"), 1)

    def test_build_skill_refuses_the_backfill(self):
        # The backfill tests existing code; building it would let implementers change
        # source (the gate fails that too). It belongs to sdd:backfill.
        text = skill_text("build")
        before = text[: text.index("## Launching")]
        refusal = " ".join(paragraph_with(before, "the change is not `backfill`").split())
        self.assertIn("The change `backfill` is the migration's, never built here: `sdd:backfill`", refusal)

    def test_status_sends_the_backfill_to_its_own_skills(self):
        flat = " ".join(paragraph_with(skill_text("status"), "The change `backfill` is the migration's").split())
        self.assertIn("never built with `sdd:build`", flat)
        self.assertIn("its next command is `sdd:backfill`, or `sdd:migrate` while "
                      "`docs/sdd/changes/backfill/plan.md` is not yet committed", flat)

    def test_backfill_skill_handles_every_phase_it_can_meet(self):
        text = skill_text("backfill")
        refusal = " ".join(paragraph_with(text, "**The phase allows it.**").split())
        for phase in ("draft", "approval-stale", "plan-stale", "building", "built", "fail", "pass"):
            self.assertIn(f"`{phase}`", refusal)
        flat = " ".join(text.split())
        # A failed gate with every area ticked must not loop.
        failed = " ".join(paragraph_with(text, "Every area ticked and `fail`").split())
        self.assertIn("A coverage, test or integrity failure (for example a changed source "
                      "file or a config edit) is not repaired automatically", failed)
        self.assertIn("never re-run the gate unchanged", failed)
        # Settling open entries is followed by the gate again, not by a stop.
        self.assertIn("once they are settled, run the gate again", failed)
        # A config edit after the base fails the gate; the skill says so up front.
        self.assertIn("edits `.sdd/config.toml` at all, adding `focused_test_command` included", flat)
        self.assertIn("placed before the base only by rewriting the branch", flat)
        # Open entries are read from the ledger, not only from this run's result, and
        # settled before the gate; the ledger edit has its own subject.
        self.assertIn("read every open entry of `docs/sdd/changes/backfill/sabotage.json`", flat)
        self.assertIn("before any gate", flat)
        self.assertIn("chore(backfill): settle sabotage entries", flat)
        # Areas carry their chunk ids and the operator's expected failures.
        self.assertIn("`chunk` its id", flat)
        self.assertIn("`expectedFailures` the ids of the area listed under the note's `## Expected failures`", flat)
        self.assertIn("an area whose criteria were all ruled wrong", flat)
        self.assertIn("The gate fails a backfill whose range changes any source file", flat)
        self.assertNotIn("design §", text)

    def test_migrate_deletes_only_the_converted_1x_documents_and_never_pushes(self):
        # A passed feature's spec.md would keep the area's ids and drift from it: a
        # second copy of the specification. So the layout step deletes each converted
        # 1.x feature directory, features.md and baseline.md, after checking the
        # conversion, in the layout commit; 2.0's own directories and the 0.x
        # documents are kept.
        layout = " ".join(migrate_steps()[1][2].split())
        for phrase in ("git rm -r -q -- docs/sdd/<feature>", "git rm -q -- docs/sdd/features.md",
                       "git rm -q -- docs/sdd/baseline.md", "the baseline the backfill replaces",
                       "every criterion id",
                       "Never delete `docs/sdd/spec/`, `docs/sdd/changes/` or `docs/sdd/runs/`",
                       "git history keeps them"):
            self.assertIn(phrase, layout)
        # The check comes before the deletion, and the deletion before the commit.
        order = [layout.index(p) for p in ("every criterion id", "git rm -r -q",
                                           'git commit -m "chore(sdd): lay out the specification"')]
        self.assertEqual(order, sorted(order))
        # The 0.x documents stay; nothing else in either skill deletes.
        zero = " ".join(paragraph_with(migrate_steps()[1][2], "docs/handoff/").split())
        self.assertIn("stay where they are", zero)
        self.assertNotIn("git rm", zero)
        migrate = skill_text("migrate")
        self.assertEqual(migrate.count("git rm"), 3, "only the three layout deletions")
        backfill = skill_text("backfill")
        for forbidden in ("rm -r", "git rm"):
            self.assertNotIn(forbidden, backfill)
        for name in ("migrate", "backfill"):
            self.assertNotIn("git push", skill_text(name), name)
        self.assertIn("never pushes", migrate)
        self.assertIn("never push", backfill)
        # The promise at the top and the own-outputs list say the same.
        head = " ".join(migrate[: migrate.index("## Before changing anything")].split())
        self.assertNotIn("never deletes", head)
        self.assertIn("deletes only the 1.x feature documents step 2 converts", head)
        self.assertIn("the deletion of each converted `docs/sdd/<feature>/`, "
                      "`docs/sdd/features.md` and `docs/sdd/baseline.md`", head)

    def test_migrate_stops_on_an_id_unaccounted_for(self):
        # Read literally, "delete nothing" fell through to the layout commit and the
        # 1.x documents stayed for good: the skill stops before that commit instead.
        layout = " ".join(migrate_steps()[1][2].split())
        for phrase in ("or the operator confirms it retired",
                       "a later feature's `## Behaviour that changes` entry dropped it",
                       "An id unaccounted for: stop before the layout commit",
                       "fix the conversion or ask",
                       "delete and commit nothing until every id is accounted for"):
            self.assertIn(phrase, layout)
        self.assertLess(layout.index("stop before the layout commit"), layout.index("git rm -r"))

    def test_migrate_resumes_an_interrupted_layout(self):
        # After `git rm` and before the commit the directories are gone from disk: a
        # re-run reads them from HEAD, removes them by their own names, and the commit
        # names the deletions so none is left staged.
        layout = " ".join(migrate_steps()[1][2].split())
        for phrase in ("by each converted feature's original (not normalised) name",
                       "naming the deleted paths too",
                       "they block `sdd:backfill`'s clean tree",
                       "read a feature whose documents are staged for deletion from `HEAD`",
                       "git show HEAD:docs/sdd/<feature>/spec.md"):
            self.assertIn(phrase, layout)
        # The interrupted run's deletions are among the outputs the clean-tree
        # refusal accepts.
        head = " ".join(skill_text("migrate").split("## Before changing anything")[0].split())
        self.assertIn("the deletion of each converted", head)

    def test_migrate_reads_a_1x_feature_by_its_spec_frontmatter(self):
        # After the layout commit only 2.0's directories remain under docs/sdd/; a
        # resumed run must not take them for 1.x features. The test is the one
        # sddcheck's `_has_migration_state` uses: `feature:` frontmatter is 1.x,
        # `area:` is 2.0 (an area named `spec` is docs/sdd/spec/spec.md).
        flat = " ".join(skill_text("migrate").split())
        refusal = flat[flat.index("4. **No 1.x feature has a 2.0 name.**"):flat.index("5. **")]
        self.assertIn("A 1.x feature is a `docs/sdd/<feature>/` whose `spec.md` has "
                      "`feature:` frontmatter (2.0's area files have `area:`)", refusal)
        self.assertNotIn("each `docs/sdd/<feature>/` is", refusal)
        # A feature on a 2.0 path is one thing: stop until the operator renames it.
        self.assertIn("One named `spec`, `changes` or `runs` (a 2.0 path): stop until the "
                      "operator renames it under 1.x, in its own commit", refusal)
        self.assertNotIn("ask the operator", refusal)
        self.assertNotIn("was refused", flat)

    def test_approval_stale_names_the_label_where_it_is_explained(self):
        build = " ".join(skill_text("build").split())
        self.assertIn("`approval-stale` (a criterion, left-open line, the note or its "
                      "`approved_by` label changed after approval", build)
        status = skill_text("status")
        self.assertIn("| `approval-stale` | A criterion, a left-open line, the note or its "
                      "`approved_by` label changed after approval |", status)

    def test_migrate_feature_names_follow_the_token_rule(self):
        self.assertIn("[a-z0-9]+(-[a-z0-9]+)*", skill_text("migrate"))

    def test_backfill_launches_the_workflow_by_name_with_what_it_reads(self):
        text = skill_text("backfill")
        self.assertIn('name: "sdd:backfill"', text)
        self.assertNotIn("scriptPath", text)
        self.assertIn(
            "Read `${CLAUDE_PLUGIN_ROOT}/workflows/backfill.js` and pass its text as `script`",
            " ".join(text.split()),
        )
        required, optional = workflow_arg_keys("backfill")
        passed = skill_arg_keys("backfill")
        self.assertLessEqual(required | {"areas"}, passed, f"missing {required - passed}")
        self.assertLessEqual(passed, required | optional, f"unread {passed - required - optional}")
        self.assertIn('focusedTestCommand: "<focused_test_command', text)

    def test_backfill_refuses_before_it_launches(self):
        text = skill_text("backfill")
        launch = text.index("## Launching")
        for refusal in ("Not the default branch", "working tree is clean",
                        "Workflow tool is available", "test command passes",
                        'sddcheck.py" unfinished backfill', 'sddcheck.py" status backfill'):
            self.assertLess(text.index(refusal), launch, refusal)

    def test_backfill_puts_disputes_and_gaps_to_the_operator(self):
        # Design §8.3: disputes and gaps are the operator's; a code bug keeps its
        # criterion and its test, marked as an expected failure, and is listed.
        flat = " ".join(skill_text("backfill").split())
        for phrase in ("Is the code wrong, or the criterion?", "`unspecified`",
                       "`## Left open on purpose`", "`## Expected failures`",
                       "marked as an expected failure in the project's own test framework",
                       "`## Defects`", "never settle a dispute or a gap on the operator's behalf"):
            self.assertIn(phrase, flat)
        resume = " ".join(paragraph_with(skill_text("backfill"), "## Resuming").split()) + " "
        resume += " ".join(paragraph_with(skill_text("backfill"), "Set the note's").split())
        for phrase in ('sddcheck.py" contract-hash backfill', "untick",
                       "chore(backfill): amend plan", "docs(backfill): approve"):
            self.assertIn(phrase, resume)

    def test_backfill_corrects_a_wrong_paths_line_after_an_integrity_block(self):
        # backfill.js blocks with `integrity` when the saboteur planted no edits in the
        # area's paths, and its detail says to correct the area's `Paths:` line in
        # plan.md. That fix is the plan's, under the plan-amending subject `unfinished`
        # treats as a boundary, not an edit of code or tests.
        # The `blocked` handling is its own paragraph, not under the lead-in for
        # `done` or `disputed`.
        blocked = " ".join(
            paragraph_with(skill_text("backfill"), "When a run returns `blocked`").split()
        )
        self.assertNotIn("`disputed`", blocked)
        integrity = blocked[blocked.index("`integrity`"):]
        self.assertIn(
            "a wrong `Paths:` line is corrected in `plan.md` and committed as "
            "`chore(backfill): amend plan`",
            integrity,
        )

    def test_backfill_writes_the_marker_only_after_the_gate_passes(self):
        text = skill_text("backfill")
        gate = text.index('sddcheck.py" gate backfill')
        marker = text.index('git commit -m "chore(sdd): migrate to marker 6"')
        self.assertLess(gate, marker)
        self.assertIn("Only when the gate passes", paragraph_with(text, "chore(sdd): migrate to marker 6"))
        # The report lists each expected failure (design §8.3).
        self.assertLess(text.index("## Expected failures", text.index("## Report")), gate)

    def test_backfill_warns_of_the_probe_cost(self):
        # The gate probes every test file naming a derived criterion, batched, but
        # one whole-suite run each (plus one) when the runner echoes nothing; the
        # operator is told.
        flat = " ".join(skill_text("backfill").split())
        self.assertIn("every test file naming a derived criterion", flat)
        self.assertIn("is batched", flat)
        self.assertIn("one per file, plus one", flat)
        self.assertIn("in the background", flat)

    def test_status_reads_a_migration(self):
        text = skill_text("status")
        self.assertIn("migrating\\t<done>\\t<left>", text)
        self.assertIn("sdd:backfill", text)

    def test_saboteur_knows_a_backfill_job(self):
        text = (PLUGIN / "agents" / "saboteur.md").read_text()
        self.assertIn("backfill", text)
        writer = " ".join((PLUGIN / "agents" / "test-writer.md").read_text().split())
        self.assertIn(
            "A backfill job (a migration's existing code, no chunk) says so: the code is in "
            "your tree by design, but each assertion still comes from the criterion.",
            writer,
        )

    def test_the_baseline_is_gone(self):
        # backfill.js replaces baseline.js (design §8.3, §9): nothing may name it.
        self.assertFalse((PLUGIN / "workflows" / "baseline.js").exists())
        # The changelog is history: its 1.0 entry rightly names what 1.0 shipped.
        files = [p for p in PLUGIN.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                 and p.name != "CHANGELOG.md"]
        for f in [*files, MARKETPLACE]:
            text = f.read_bytes().decode("utf-8", errors="replace")
            for word in ("baseline.js", "sdd:baseline", "sabotage-baseline"):
                self.assertNotIn(word, text, f"{f.name} names {word!r}")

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
        self.assertIn("the config's commands", skill_text("build"))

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
        self.assertIn("| Change | Scope | Source | Depends on | Defects |", text)
        self.assertIn("A row's `Defects` cell names the criteria that change may fix as "
                      "`## Defects` entries (their ids), or `none`", text)
        # The first change's branch: named after it, made at the plan's commit, and
        # sdd:run switches to it rather than making another.
        self.assertIn("create the branch named after it at the plan's commit and switch "
                      "to it; then spec one change in this conversation", text)
        run = " ".join(skill_text("run").split())
        self.assertIn("The first change's branch starts at the plan's commit on the branch "
                      "`<run>`; `sdd:spec` may already have created it there", run)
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
        # A draft plan is not under way: shown for approval, never executed.
        draft = " ".join(paragraph_with(text, "A plan still at `status: draft`").split())
        self.assertIn("(`status` reports its run as `awaiting approval`) is not executed: "
                      "show it to the operator and ask for that yes", draft)
        self.assertIn("`awaiting approval` goes to step 1", flat)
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
        # lists an old test its plan did not name, nor one adding an unplanned
        # left-open line.
        text = skill_text("run")
        approval = " ".join(paragraph_with(text, "approved_by: run").split())
        self.assertIn("lists only paths the plan named in this change's `Other tests` cell", approval)
        self.assertIn("never edit an approved run plan yourself", approval)
        self.assertIn("no `## Left open on purpose` line the plan did not name", approval)
        self.assertIn("only criteria the plan named", approval)
        self.assertIn("no question under the ask rule is open", approval)
        self.assertIn("without changing what the plan intended", approval)
        # A defect licenses changing the tests that name its criterion: the run may
        # approve one only where the plan's Defects cell named it for this change.
        self.assertIn("every `## Defects` entry names a criterion the plan named as a "
                      "defect for this change", approval)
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
        # A full re-plan discards every chunk built: never the run's to accept.
        self.assertIn("neither additive nor scoped), pause", build)
        self.assertNotIn("answers yes", build)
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
        self.assertIn("records the operator's answer itself, as `sdd:spec` would", pause)
        # An answer touching what the ask rule reserves is the operator's to record.
        self.assertIn("what the ask rule reserves", pause)
        self.assertIn("the run does not record: the operator does, through `sdd:spec`", pause)
        # Every pause, a question or not, names what resumes it.
        self.assertIn("Every pause, a question or not", pause)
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
