"""Tests for sddcheck's reading half: config, areas, changes, runs, plans and phases."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import (
    DEFAULT_CONFIG,
    approve,
    commit,
    git,
    make_repo,
    run_cli,
    write_area,
    write_change,
    write_plan,
    write_run,
)

from sddcheck import (  # noqa: E402  (path set up by tests.helpers)
    TOKEN_RE,
    SddError,
    change_phase,
    is_test_path,
    list_changes,
    list_runs,
    load_change,
    load_config,
    load_plan,
    load_run,
    load_system_spec,
    parse_area,
    run_position,
)


class ConfigTests(unittest.TestCase):
    """`.sdd/config.toml` and the test globs: unchanged from 1.x."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name) / "r"

    def test_load_config_reads_all_fields(self):
        cfg = load_config(make_repo(self.tmp))
        self.assertEqual((cfg.test_command, cfg.test_globs), ("true", ["tests/**"]))
        self.assertEqual((cfg.source_globs, cfg.mutation_command), (["src/**"], ""))

    def test_config_values_with_quotes_round_trip(self):
        # The helper writes TOML with json.dumps, so quotes and backslashes stay valid.
        cmd = 'echo "a\\b" && true'
        cfg = load_config(make_repo(self.tmp, config={**DEFAULT_CONFIG, "test_command": cmd}))
        self.assertEqual(cfg.test_command, cmd)

    def test_load_config_missing_raises(self):
        with self.assertRaises(SddError):
            load_config(make_repo(self.tmp, config=None))

    def test_load_config_invalid_or_incomplete_raises(self):
        repo = make_repo(self.tmp)
        cfg = repo / ".sdd/config.toml"
        for body in ("test_command = [oops", 'test_command = "x"\n', 'test_globs = ["t/**"]\n'):
            cfg.write_text(body)
            with self.assertRaises(SddError, msg=body):
                load_config(repo)

    def test_config_globs_must_be_lists_of_strings(self):
        repo = make_repo(self.tmp)
        cfg = repo / ".sdd/config.toml"
        for body in (
            'test_command = "x"\ntest_globs = "tests/**"\n',  # bare string
            'test_command = "x"\ntest_globs = ["a", 1]\n',  # non-string member
            'test_command = "x"\ntest_globs = ["a"]\nsource_globs = "src/**"\n',
        ):
            cfg.write_text(body)
            with self.assertRaises(SddError, msg=body):
                load_config(repo)

    def test_focused_test_command_is_optional_and_needs_its_placeholder(self):
        repo = make_repo(self.tmp)
        self.assertEqual(load_config(repo).focused_test_command, "")
        base = 'test_command = "x"\ntest_globs = ["t/**"]\n'
        (repo / ".sdd/config.toml").write_text(base + 'focused_test_command = "pytest {files}"\n')
        self.assertEqual(load_config(repo).focused_test_command, "pytest {files}")
        (repo / ".sdd/config.toml").write_text(base + 'focused_test_command = "pytest tests"\n')
        with self.assertRaises(SddError):
            load_config(repo)

    def test_is_test_path(self):
        cfg = load_config(make_repo(self.tmp))
        self.assertTrue(is_test_path(cfg, "tests/unit/deep/test_x.py"))
        self.assertFalse(is_test_path(cfg, "src/tests_helper.py"))
        self.assertFalse(is_test_path(cfg, "mytests/test_x.py"))
        cfg.test_globs[:] = ["src/**/test_*.py", "*.spec.js"]
        self.assertTrue(is_test_path(cfg, "src/test_a.py"))  # ** matches zero directories
        self.assertTrue(is_test_path(cfg, "src/a/b/test_a.py"))
        self.assertFalse(is_test_path(cfg, "a/x.spec.js"))  # a single * stays in one directory


AREA = """---
area: pricing
next: 4
---

# pricing

## Purpose

Prices of a basket.

## Criteria

- **AC-pricing-1** An empty basket
  costs 0.
    It is never negative.
- **AC-pricing-3** A basket of one item at 5 costs 5.

## Left open on purpose

- the wording of error messages
- rounding of half pennies

## Terms

- basket: a list of items
"""


class AreaTests(unittest.TestCase):
    """Area files: criteria, `next`, the left-open lines, and the whole specification."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name) / "r"

    def test_parse_area(self):
        area = parse_area("pricing", AREA)
        self.assertEqual((area.name, area.next), ("pricing", 4))
        self.assertEqual([c.id for c in area.criteria], ["AC-pricing-1", "AC-pricing-3"])
        first = area.criteria[0]
        self.assertEqual((first.area, first.number), ("pricing", 1))
        # The text spans its continuation lines, whitespace collapsed, marker removed.
        self.assertEqual(first.text, "An empty basket costs 0. It is never negative.")
        # The list under `## Terms` is not a criterion and does not extend the last one.
        self.assertEqual(area.criteria[1].text, "A basket of one item at 5 costs 5.")
        self.assertEqual(
            area.left_open, ["the wording of error messages", "rounding of half pennies"]
        )

    def test_area_without_left_open_section(self):
        text = AREA.split("## Left open on purpose")[0]
        self.assertEqual(parse_area("pricing", text).left_open, [])

    def test_a_top_level_item_that_is_not_a_criterion_raises(self):
        # A criterion written without the exact bold lead would otherwise parse to
        # nothing: no coverage finding, outside the delta and the hash, editable after
        # approval. So under `## Criteria` every item not nested in a criterion must be
        # one; the error names the file and the line (line 17 is the inserted one).
        for bad in (
            "- a remark, not a criterion",
            "- AC-pricing-2 text without the bold lead",
            "1. __AC-pricing-2__ underscores, not asterisks",
            "- ** AC-pricing-2** a space inside the bold",
            "* AC-pricing-2",
        ):
            text = AREA.replace("- **AC-pricing-3**", f"{bad}\n- **AC-pricing-3**")
            self.assertNotEqual(text, AREA)
            with self.subTest(bad=bad):
                with self.assertRaises(SddError) as ctx:
                    parse_area("pricing", text)
                self.assertIn("docs/sdd/spec/pricing.md:17", str(ctx.exception))
        # An item nested deeper than its criterion is part of that criterion's text.
        nested = AREA.replace("    It is never negative.", "  - a nested remark")
        self.assertNotEqual(nested, AREA)
        self.assertEqual(
            parse_area("pricing", nested).criteria[0].text,
            "An empty basket costs 0. - a nested remark",
        )

    def test_criterion_of_another_area_raises(self):
        with self.assertRaises(SddError) as ctx:
            parse_area("pricing", AREA.replace("**AC-pricing-3**", "**AC-auth-3**"))
        self.assertIn("AC-auth-3", str(ctx.exception))
        # Area `pricing-v2` is another area, not a criterion of `pricing`.
        with self.assertRaises(SddError):
            parse_area("pricing", AREA.replace("**AC-pricing-3**", "**AC-pricing-v2-3**"))

    def test_duplicate_id_raises(self):
        with self.assertRaises(SddError) as ctx:
            parse_area("pricing", AREA.replace("**AC-pricing-3**", "**AC-pricing-1**"))
        self.assertIn("AC-pricing-1", str(ctx.exception))

    def test_next_must_be_a_number(self):
        for bad in ("next: three\n", ""):
            with self.assertRaises(SddError, msg=bad):
                parse_area("pricing", AREA.replace("next: 4\n", bad))

    def test_an_area_may_not_be_named_readme(self):
        # docs/sdd/spec/readme.md and the index README.md are one file on a
        # case-insensitive filesystem.
        text = AREA.replace("pricing", "readme")
        self.assertNotEqual(text, AREA)
        with self.assertRaisesRegex(SddError, "readme"):
            parse_area("readme", text)

    def test_area_frontmatter_must_name_its_file(self):
        with self.assertRaises(SddError):
            parse_area("pricing", AREA.replace("area: pricing", "area: auth"))

    def test_token_re_reads_area_and_number(self):
        m = TOKEN_RE.search("see AC-auth-v2-12.")
        self.assertEqual((m.group(1), m.group(2)), ("auth-v2", "12"))
        # The lookarounds: no match inside a longer word or id.
        for text in ("XAC-auth-1", "AC-auth-1x", "AC-auth-1-", "-AC-auth-1", "AC-auth-1_"):
            self.assertIsNone(TOKEN_RE.search(text), text)

    def test_load_system_spec_working_tree_and_ref(self):
        repo = make_repo(self.tmp)
        old = git(repo, "rev-parse", "HEAD")  # before any area: an empty specification
        write_area(repo, "pricing", {1: "old text"})
        (repo / "docs/sdd/spec/README.md").write_text("- pricing: prices\n")  # the index
        first = commit(repo, "docs: add pricing", {})
        write_area(repo, "pricing", {1: "new text", 2: "two"})
        write_area(repo, "auth", {1: "log in"})
        spec = load_system_spec(repo)
        self.assertEqual(sorted(spec), ["auth", "pricing"])
        self.assertEqual(spec["pricing"].criteria[0].text, "new text")
        at_first = load_system_spec(repo, first)
        self.assertEqual(list(at_first), ["pricing"])
        self.assertEqual([c.text for c in at_first["pricing"].criteria], ["old text"])
        self.assertEqual(load_system_spec(repo, old), {})
        with self.assertRaises(SddError):
            load_system_spec(repo, "no-such-ref")


class ChangeTests(unittest.TestCase):
    """Change notes."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = make_repo(Path(tmp.name) / "r")

    def test_load_change_with_none_sections(self):
        write_change(self.repo, "c", base="abc123")
        c = load_change(self.repo, "c")
        self.assertEqual((c.name, c.status, c.base), ("c", "draft", "abc123"))
        self.assertEqual((c.contract_sha256, c.approved_by), ("", ""))
        self.assertEqual((c.defects, c.other_tests), ([], []))
        self.assertTrue(c.body.lstrip().startswith("# c"))
        self.assertNotIn("status:", c.body)

    def test_load_change_with_defects_and_other_tests(self):
        write_change(
            self.repo,
            "c",
            defects=["AC-p-2 is violated: an empty\n  basket costs 1", "AC-p-5: input 3 gives 4"],
            other_tests=["`tests/test_old.py`", "tests/legacy/test_x.py"],
        )
        c = load_change(self.repo, "c")
        self.assertEqual(c.defects, ["AC-p-2", "AC-p-5"])
        self.assertEqual(c.other_tests, ["tests/test_old.py", "tests/legacy/test_x.py"])

    def test_defect_item_must_name_one_criterion(self):
        for item in ("no token here", "AC-p-1 and AC-p-2 both"):
            write_change(self.repo, "c", defects=[item])
            with self.assertRaises(SddError, msg=item):
                load_change(self.repo, "c")

    def test_section_holding_prose_raises(self):
        write_change(self.repo, "c", other_tests="Some prose, neither None. nor a list.")
        with self.assertRaises(SddError):
            load_change(self.repo, "c")

    def test_missing_or_invalid_change_raises(self):
        with self.assertRaises(SddError):
            load_change(self.repo, "nope")
        with self.assertRaises(SddError):
            load_change(self.repo, "../escape")

    def test_list_changes(self):
        self.assertEqual(list_changes(self.repo), [])
        write_change(self.repo, "b")
        write_change(self.repo, "a")
        (self.repo / "docs/sdd/changes/stray").mkdir()  # no change.md: not a change
        self.assertEqual(list_changes(self.repo), ["a", "b"])

    def test_load_plan_reads_the_contract_hash(self):
        write_change(self.repo, "c", contract_sha256="f" * 64)
        self.assertIsNone(load_plan(self.repo, "c"))
        write_plan(self.repo, "c", chunks=3, ticked=2)
        plan = load_plan(self.repo, "c")
        self.assertEqual(plan.chunks, [("C1", True), ("C2", True), ("C3", False)])
        self.assertEqual(plan.contract_sha256, "f" * 64)
        self.assertEqual(len(plan.base), 40)


class PhaseTests(unittest.TestCase):
    """`change_phase`: every phase, first match wins."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = make_repo(Path(tmp.name) / "r")
        write_area(self.repo, "p", {1: "one"})
        self.base = commit(self.repo, "docs: area p", {})
        write_area(self.repo, "p", {1: "one", 2: "two"})
        write_change(self.repo, "c", base=self.base)
        self.report = self.repo / "docs/sdd/changes/c/report.md"

    def test_phase_progression(self):
        repo = self.repo
        self.assertEqual(change_phase(repo, "c"), "draft")
        approve(repo, "c")
        self.assertEqual(change_phase(repo, "c"), "approved")
        write_plan(repo, "c", contract_sha="0" * 64)
        self.assertEqual(change_phase(repo, "c"), "plan-stale")
        write_plan(repo, "c", ticked=1)
        self.assertEqual(change_phase(repo, "c"), "building")
        write_plan(repo, "c", chunks=0)  # zero chunks is nothing built
        self.assertEqual(change_phase(repo, "c"), "building")
        write_plan(repo, "c", ticked=2)
        self.assertEqual(change_phase(repo, "c"), "built")
        self.report.write_text("---\nchange: c\n---\n")  # no status line reads as built
        self.assertEqual(change_phase(repo, "c"), "built")
        for status in ("pass", "fail"):
            self.report.write_text(f"---\nchange: c\nstatus: {status}\n---\n")
            self.assertEqual(change_phase(repo, "c"), status)

    def test_editing_a_criterion_after_approval_is_approval_stale(self):
        approve(self.repo, "c")
        write_plan(self.repo, "c", ticked=2)
        write_area(self.repo, "p", {1: "one", 2: "two, reworded"})
        self.assertEqual(change_phase(self.repo, "c"), "approval-stale")

    def test_editing_the_note_after_approval_is_approval_stale(self):
        approve(self.repo, "c")
        note = self.repo / "docs/sdd/changes/c/change.md"
        note.write_text(note.read_text() + "\n## Notes\n\nA late remark.\n")
        self.assertEqual(change_phase(self.repo, "c"), "approval-stale")

    def test_relabelling_the_approver_after_approval_is_approval_stale(self):
        approve(self.repo, "c", by="run")
        note = self.repo / "docs/sdd/changes/c/change.md"
        note.write_text(note.read_text().replace("approved_by: run\n", "approved_by: operator\n"))
        self.assertEqual(change_phase(self.repo, "c"), "approval-stale")

    def test_an_approved_note_without_a_known_label_is_approval_stale(self):
        # Nothing could have hashed it, so the recorded hash cannot be current.
        approve(self.repo, "c")
        note = self.repo / "docs/sdd/changes/c/change.md"
        note.write_text(note.read_text().replace("approved_by: operator\n", "approved_by: \n"))
        self.assertEqual(change_phase(self.repo, "c"), "approval-stale")

    def test_blocked_outranks_every_other_phase(self):
        self.report.write_text("---\nchange: c\nstatus: blocked\n---\n")
        self.assertEqual(change_phase(self.repo, "c"), "blocked")  # even a draft
        approve(self.repo, "c")
        write_area(self.repo, "p", {1: "one", 2: "amended"})
        self.assertEqual(change_phase(self.repo, "c"), "blocked")

    def test_unreadable_report_raises(self):
        approve(self.repo, "c")
        write_plan(self.repo, "c", ticked=2)
        self.report.write_bytes(b"\xff\xfe\x00bad")
        with self.assertRaises(SddError):
            change_phase(self.repo, "c")


class RunTests(unittest.TestCase):
    """Run plans and where a run stands."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = make_repo(Path(tmp.name) / "r")

    def test_load_run_and_list_runs(self):
        self.assertEqual(list_runs(self.repo), [])
        write_run(self.repo, "r1", ["second-thing", "first-thing"])
        (self.repo / "docs/sdd/runs/stray").mkdir()  # no plan.md: not a run
        self.assertEqual(list_runs(self.repo), ["r1"])
        run = load_run(self.repo, "r1")
        self.assertEqual((run.name, run.status), ("r1", "approved"))
        self.assertEqual(len(run.base), 40)
        self.assertEqual(run.changes, ["second-thing", "first-thing"])  # table order

    def test_the_defects_column_names_per_change_what_it_fixes_as_defects(self):
        # The plan names, per change, the criteria it may fix as `## Defects` entries:
        # a run may self-approve a defect only where the plan named it.
        path = write_run(self.repo, "r1", ["a", "b", "c"])
        self.assertEqual(load_run(self.repo, "r1").defects, {"a": [], "b": [], "c": []})
        text = path.read_text()
        new = (text.replace("| Depends on |\n|---|---|---|---|", "| Depends on | Defects |\n|---|---|---|---|---|")
                   .replace("| none |\n", "| none | AC-p-1, `AC-q-2` |\n")
                   .replace("| a |\n", "| a | none |\n"))
        self.assertNotEqual(new, text)
        path.write_text(new)
        run = load_run(self.repo, "r1")
        self.assertEqual(run.changes, ["a", "b", "c"])
        self.assertEqual(run.defects, {"a": ["AC-p-1", "AC-q-2"], "b": [], "c": []})
        # A cell that is neither ids nor `none` is refused, not read as no defects.
        path.write_text(new.replace("| a | none |", "| a | the rounding bug |"))
        with self.assertRaisesRegex(SddError, "Defects"):
            load_run(self.repo, "r1")

    def test_run_with_an_invalid_change_name_raises(self):
        path = write_run(self.repo, "r1", ["ok"])
        path.write_text(path.read_text().replace("| ok |", "| Not_OK |"))
        with self.assertRaises(SddError):
            load_run(self.repo, "r1")

    def test_missing_run_raises(self):
        with self.assertRaises(SddError):
            load_run(self.repo, "nope")

    def test_a_draft_run_plan_awaits_approval(self):
        # Not under way: its first change is not the position until the operator's
        # yes. The position holds a space, so it can never be read as a change name.
        write_run(self.repo, "r1", ["a", "b"], status="draft")
        self.assertEqual(run_position(self.repo, "r1"), "awaiting approval")
        r = run_cli("--root", self.repo, "status")
        self.assertIn("run\tr1\tawaiting approval", r.stdout.splitlines(), r.stderr)
        write_run(self.repo, "r1", ["a", "b"])
        self.assertEqual(run_position(self.repo, "r1"), "a")

    def test_run_position(self):
        write_area(self.repo, "p", {1: "one"})
        base = commit(self.repo, "docs: area p", {})
        write_run(self.repo, "r1", ["a", "b"])
        self.assertEqual(run_position(self.repo, "r1"), "a")  # no change written yet
        write_area(self.repo, "p", {1: "one", 2: "two"})
        for name in ("a", "b"):
            write_change(self.repo, name, base=base)
            approve(self.repo, name)
            write_plan(self.repo, name, ticked=2)
        report = self.repo / "docs/sdd/changes/a/report.md"
        report.write_text("---\nchange: a\nstatus: fail\n---\n")
        self.assertEqual(run_position(self.repo, "r1"), "a")
        report.write_text("---\nchange: a\nstatus: pass\n---\n")
        self.assertEqual(run_position(self.repo, "r1"), "b")  # b is built, not passed
        (self.repo / "docs/sdd/changes/b/report.md").write_text("---\nstatus: pass\n---\n")
        self.assertIsNone(run_position(self.repo, "r1"))


class StackedPassTests(unittest.TestCase):
    """A passed change is judged at its report's head, not at a later HEAD.

    Once a later change stacked on it (or merged past it) edits the specification, the
    delta from the earlier change's base at HEAD holds the later criteria too, so its
    recorded hash would no longer match there. The known limit "a `pass` is not
    re-checked against later commits" is made explicit: read at its own head.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = make_repo(Path(tmp.name) / "r")
        write_area(self.repo, "p", {1: "one"})
        commit(self.repo, "docs: area p", {})
        write_run(self.repo, "r1", ["a", "b"])
        commit(self.repo, "docs(r1): plan run", {})

    def finish(self, name: str, criteria: dict[int, str]) -> str:
        """Spec, approve, build and pass change `name` on HEAD; return the report's head."""
        write_change(self.repo, name)  # base: HEAD, the tip the change branches from
        write_area(self.repo, "p", criteria)
        approve(self.repo, name, by="run")
        write_plan(self.repo, name, ticked=2)
        head = commit(self.repo, f"chore({name}): close C2", {})
        commit(self.repo, f"chore({name}): gate", {
            f"docs/sdd/changes/{name}/report.md":
                f"---\nchange: {name}\nstatus: pass\nbase: x\nhead: {head}\n---\n",
        })
        return head

    def test_an_earlier_change_stays_pass_when_the_next_edits_the_spec(self):
        self.finish("a", {1: "one", 2: "two"})
        self.assertEqual(change_phase(self.repo, "a"), "pass")
        # Change b, stacked on a's tip, adds a criterion: a still reads pass from b's tip.
        write_change(self.repo, "b")
        write_area(self.repo, "p", {1: "one", 2: "two", 3: "three"})
        approve(self.repo, "b", by="run")
        self.assertEqual(change_phase(self.repo, "a"), "pass")
        self.assertEqual(change_phase(self.repo, "b"), "approved")
        self.assertEqual(run_position(self.repo, "r1"), "b")

    def test_a_finished_run_is_done(self):
        self.finish("a", {1: "one", 2: "two"})
        self.finish("b", {1: "one", 2: "two", 3: "three"})
        self.assertEqual(change_phase(self.repo, "a"), "pass")
        self.assertEqual(change_phase(self.repo, "b"), "pass")
        self.assertIsNone(run_position(self.repo, "r1"))

    def test_a_note_edited_after_its_pass_is_judged_at_its_head(self):
        self.finish("a", {1: "one", 2: "two"})
        note = self.repo / "docs/sdd/changes/a/change.md"
        commit(self.repo, "docs: a late remark", {"docs/sdd/changes/a/change.md":
                                                  note.read_text() + "\n## Notes\n\nLate.\n"})
        self.assertEqual(change_phase(self.repo, "a"), "pass")

    def test_a_passed_change_set_back_to_draft_reads_draft(self):
        # sdd:spec begins an amendment by setting the note back to draft: the working
        # tree's note must agree with the one at the head for the pass to stand.
        self.finish("a", {1: "one", 2: "two"})
        note = self.repo / "docs/sdd/changes/a/change.md"
        note.write_text(note.read_text().replace("status: approved", "status: draft"))
        self.assertEqual(change_phase(self.repo, "a"), "draft")

    def test_a_passed_change_amended_and_approved_again_is_not_pass(self):
        # A new contract hash at HEAD: read the working tree, where the plan is stale.
        self.finish("a", {1: "one", 2: "two"})
        write_area(self.repo, "p", {1: "one", 2: "two, amended"})
        approve(self.repo, "a")
        self.assertEqual(change_phase(self.repo, "a"), "plan-stale")

    def test_a_pass_whose_hash_fails_at_its_head_falls_back(self):
        # The report names a head where the recorded hash does not match: read as today.
        head = self.finish("a", {1: "one", 2: "two"})
        note = self.repo / "docs/sdd/changes/a/change.md"
        bad = note.read_text().replace("Make a happen.", "Make a happen, differently.")
        commit(self.repo, "docs: reword", {"docs/sdd/changes/a/change.md": bad})
        report = self.repo / "docs/sdd/changes/a/report.md"
        later = git(self.repo, "rev-parse", "HEAD")
        report.write_text(report.read_text().replace(head, later))
        self.assertEqual(change_phase(self.repo, "a"), "approval-stale")

    def test_a_head_that_is_unknown_or_not_an_ancestor_falls_back(self):
        self.finish("a", {1: "one", 2: "two"})
        write_area(self.repo, "p", {1: "one", 2: "two", 3: "three"})
        commit(self.repo, "docs: a stacked edit", {})
        report = self.repo / "docs/sdd/changes/a/report.md"
        text = report.read_text()
        for head in ("0" * 40, "not-a-ref"):
            report.write_text(
                "\n".join(f"head: {head}" if ln.startswith("head:") else ln
                          for ln in text.split("\n"))
            )
            self.assertEqual(change_phase(self.repo, "a"), "approval-stale", head)
        # A commit off the line (not an ancestor of HEAD) does not count either.
        git(self.repo, "checkout", "-q", "-b", "side", "HEAD~1")
        side = commit(self.repo, "chore: elsewhere", {"src/other.py": "x = 1\n"})
        git(self.repo, "checkout", "-q", "main")
        report.write_text(
            "\n".join(f"head: {side}" if ln.startswith("head:") else ln for ln in text.split("\n"))
        )
        self.assertEqual(change_phase(self.repo, "a"), "approval-stale")


if __name__ == "__main__":
    unittest.main()
