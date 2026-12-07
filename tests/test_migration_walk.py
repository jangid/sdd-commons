"""Walk the commands sdd:migrate and sdd:backfill instruct, in their order, against the CLI.

The tool recognises a migration under way only from tracked files (`migrating`), so a
skill that calls `sddcheck.py` before the right file is committed is refused from
inside the migration (`no marker: run sdd:migrate`, `marker 5: run sdd:migrate`). Each
walk follows the skills' steps as written: step 1's configuration commit, step 2's
layout commit (which always holds the specification's index, and deletes the 1.x
feature documents it converted), step 3's derived area,
note, `contract-hash` and plan, then the backfill's checks, gate and marker. No
`sddcheck.py` call along the way may exit 2.
"""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import (
    COLLECTING_COMMAND,
    DEFAULT_CONFIG,
    _toml,
    _write,
    commit,
    git,
    make_repo,
    run_cli,
    write_area,
    write_ledger,
)

ROOT = Path(__file__).resolve().parent.parent
MIGRATE = ROOT / "plugins/sdd/skills/migrate/SKILL.md"

# A draft change as step 2 lays one out from an unbuilt feature or a cycle in flight:
# no `base:` (sdd:spec writes it when it places the criteria) and the criteria under
# `## Notes`, never in an area file.
DRAFT_NOTE = """---
change: {name}
status: draft
---

# {name}

## Intent

What the old document meant to build.

## Non-goals

None.

## Assumptions

None.

## Defects

None.

## Other tests that change

None.

## Notes

{notes}
"""


class MigrationWalkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "r"
        self.repo.mkdir()
        for args in (
            ("init", "-q", "-b", "main"),
            ("config", "user.name", "Test"),
            ("config", "user.email", "test@example.com"),
            ("config", "commit.gpgsign", "false"),
            ("config", "core.hooksPath", "/dev/null"),
        ):
            git(self.repo, *args)
        _write(self.repo, "src/app.py", "def app():\n    return 1\n")
        _write(self.repo, "tests/test_app.py", "def test_app():\n    assert True\n")
        self.calls: list[tuple[list[str], int, str]] = []

    def cli(self, *args: str, expect: int = 0):
        """Run one instructed `sddcheck.py` call; it must never be a refusal (exit 2)."""
        r = run_cli("--root", self.repo, *args)
        self.calls.append((list(args), r.returncode, r.stderr))
        self.assertNotEqual(r.returncode, 2, f"{args}: {r.stderr}")
        self.assertNotIn("run sdd:migrate", r.stderr, args)
        self.assertEqual(r.returncode, expect, f"{args}: {r.stdout}{r.stderr}")
        return r

    def walk(self, draft: str, notes: str, write_config: bool,
             areas: dict[str, dict[int, str]] | None = None,
             retired: dict[str, list[str]] | None = None) -> None:
        """sdd:migrate steps 1 to 3, then sdd:backfill to the marker.

        `areas` are the passed 1.x features step 2 lays out as areas, ids kept.
        `retired` maps each 1.x path step 2 deletes (a feature directory, or
        `docs/sdd/features.md`) to the criterion ids it held: as the skill
        instructs, each id is checked present in what step 2 wrote before the path is
        removed with `git rm` in the layout commit.
        """
        repo = self.repo
        git(repo, "switch", "-q", "-c", "sdd-migrate")
        # Step 1: the configuration (kept when it exists), committed before any base.
        if write_config:
            _write(repo, ".sdd/config.toml", _toml({**DEFAULT_CONFIG, "test_command": COLLECTING_COMMAND}))
            git(repo, "add", ".sdd/config.toml")
            git(repo, "commit", "-q", "-m", "chore(sdd): set up the migration", "--", ".sdd/config.toml")
        # Step 2: the layout. No passed feature means no area, but the index is written
        # and committed all the same: it is what tells the tool a migration has begun.
        index = "# Specification\n\nOne line per area.\n"
        laid = ["docs/sdd/spec/README.md", f"docs/sdd/changes/{draft}/change.md"]
        for area, criteria in (areas or {}).items():
            write_area(repo, area, criteria)
            index += f"\n- {area}: laid out from the 1.x feature\n"
            laid.append(f"docs/sdd/spec/{area}.md")
        _write(repo, "docs/sdd/spec/README.md", index)
        _write(repo, f"docs/sdd/changes/{draft}/change.md", DRAFT_NOTE.format(name=draft, notes=notes))
        git(repo, "add", *laid)
        # The check before deleting: every id the old document held is in what was
        # written (an area file, or the draft note's `## Notes`).
        written = "".join((repo / rel).read_text() for rel in laid)
        for rel, ids in (retired or {}).items():
            for cid in ids:
                self.assertIn(cid, written, f"{cid} of {rel} was not carried over")
            if (repo / rel).is_dir():
                git(repo, "rm", "-r", "-q", "--", rel)
            else:
                git(repo, "rm", "-q", "--", rel)
        gone = list(retired or {})
        git(repo, "commit", "-q", "-m", "chore(sdd): lay out the specification", "--", *laid, *gone)
        # The layout commit removed them, and git history keeps them.
        layout = git(repo, "rev-parse", "HEAD")
        for rel in gone:
            self.assertEqual(git(repo, "ls-files", "--", rel), "", rel)
            self.assertFalse((repo / rel).exists(), rel)
            self.assertNotEqual(git(repo, "ls-tree", "-r", "--name-only", "HEAD~1", "--", rel), "")
        self.assertEqual(git(repo, "status", "--porcelain"), "")
        # The tool reads the migration with the 1.x documents gone.
        self.assertEqual(self.cli("status").stdout.splitlines()[0], "migrating\t0\t0")
        # Step 3: derive; the note's base is step 2's commit, before any derived area.
        base = git(repo, "rev-parse", "HEAD")
        write_area(repo, "app", {1: "app() returns 1."})
        _write(repo, "docs/sdd/spec/README.md",
               (repo / "docs/sdd/spec/README.md").read_text() + "\n- app: the app\n")
        note = repo / "docs/sdd/changes/backfill/change.md"
        _write(repo, "docs/sdd/changes/backfill/change.md", (
            f"---\nchange: backfill\nstatus: approved\nbase: {base}\n"
            "approved_by: operator\n---\n\n# backfill\n\n## Intent\n\nPin what exists.\n\n"
            "## Non-goals\n\nNone.\n\n## Assumptions\n\nNone.\n\n## Defects\n\nNone.\n\n"
            "## Other tests that change\n\nNone.\n\n## Expected failures\n\nNone.\n"
        ))
        digest = self.cli("contract-hash", "backfill").stdout.strip()
        note.write_text(note.read_text().replace("approved_by: operator\n",
                                                 f"approved_by: operator\ncontract_sha256: {digest}\n"))
        approved = ["docs/sdd/spec/app.md", "docs/sdd/spec/README.md", str(note.relative_to(repo))]
        git(repo, "add", *approved)
        git(repo, "commit", "-q", "-m", "docs(backfill): approve", "--", *approved)
        plan = (
            f"---\nchange: backfill\ncontract_sha256: {digest}\nbase: {base}\n---\n\n"
            "- [ ] **C1** — app\n  AC: AC-app-1\n  Interface: existing code\n"
            "  Paths: src/app.py\n  Depends on: none\n"
        )
        commit(repo, "chore(backfill): plan", {"docs/sdd/changes/backfill/plan.md": plan})
        # sdd:backfill, before launching.
        self.assertEqual(self.cli("status", "backfill").stdout, "backfill\tbuilding\n")
        self.cli("unfinished", "backfill")
        # The workflow's commits, as backfill.js makes them.
        commit(repo, "test(backfill): pin app", {
            "tests/test_app_pinned.py": "# AC-app-1\ndef test_pinned():\n    assert True\n",
        })
        write_ledger(repo, "backfill", [("C1-1", "caught", "")])
        commit(repo, "chore(backfill): close C1", {
            "docs/sdd/changes/backfill/plan.md": plan.replace("- [ ]", "- [x]"),
        })
        self.assertEqual(self.cli("status").stdout.splitlines()[0], "migrating\t1\t0")
        # Report, gate, then the marker.
        _write(repo, "docs/sdd/changes/backfill/report.md",
               f"---\nchange: backfill\nbase: {base}\nhead: x\nstatus: fail\n---\n\n## Gate\n")
        self.cli("gate", "backfill")
        commit(repo, "chore(backfill): gate", {})
        commit(repo, "chore(sdd): migrate to marker 6", {"docs/.sdd-version": "6\n"})
        self.assertIn("backfill\tpass", self.cli("status").stdout.splitlines())
        # The deletions sit at the backfill's base, outside the range check 3 judges.
        self.assertEqual(base, layout)

    def test_a_marker_five_project_deletes_the_feature_documents_it_lays_out(self):
        # 1.x left a passed feature (its test names its criterion), an unbuilt one, the
        # feature map and the optional baseline. Step 2 lays the first out as an area
        # and the second as a draft change, then deletes all four in the layout commit.
        commit(self.repo, "chore: a 1.x project", {
            "docs/.sdd-version": "5\n",
            ".sdd/config.toml": _toml({**DEFAULT_CONFIG, "test_command": COLLECTING_COMMAND}),
            "docs/sdd/features.md": "# Features\n\n- gadget\n- widget\n",
            "docs/sdd/baseline.md": "# Sabotage baseline\n\n3 of 4 edits caught.\n",
            "docs/sdd/gadget/spec.md": "---\nfeature: gadget\nstatus: approved\n---\n\n"
                                       "## Acceptance criteria\n\n- **AC-gadget-1** It hums.\n",
            "docs/sdd/gadget/plan.md": "- [x] **C1** — hum\n",
            "docs/sdd/gadget/report.md": "---\nfeature: gadget\nstatus: pass\n---\n",
            "docs/sdd/widget/spec.md": "---\nfeature: widget\nstatus: draft\n---\n\n"
                                       "## Acceptance criteria\n\n- **AC-widget-1** It spins.\n",
            "tests/test_gadget.py": "# AC-gadget-1\ndef test_hums():\n    assert True\n",
        })
        self.walk("widget", "- AC-widget-1: It spins.", write_config=False,
                  areas={"gadget": {1: "It hums."}},
                  retired={"docs/sdd/gadget": ["AC-gadget-1"], "docs/sdd/widget": ["AC-widget-1"],
                           "docs/sdd/features.md": [], "docs/sdd/baseline.md": []})

    def test_an_unfinished_1x_feature_is_split_and_its_built_part_backfilled(self):
        # 1.x left `gadget` blocked: chunk C1 ticked (AC-gadget-1, its test on the
        # branch), C2 not (AC-gadget-2). Step 2 makes it a draft change whose note
        # lists the unbuilt criterion and, under `Built under 1.x:`, the built one;
        # step 3 writes the area `gadget` from that list, after the backfill's base,
        # so the gate treats AC-gadget-1 as derived and judges it like any other.
        repo = self.repo
        commit(repo, "chore: a 1.x project", {
            "docs/.sdd-version": "5\n",
            ".sdd/config.toml": _toml({**DEFAULT_CONFIG, "test_command": COLLECTING_COMMAND}),
            "docs/sdd/gadget/spec.md": "---\nfeature: gadget\nstatus: approved\n---\n\n"
                                       "## Acceptance criteria\n\n- **AC-gadget-1** It hums.\n"
                                       "- **AC-gadget-2** It glows.\n",
            "docs/sdd/gadget/plan.md": "- [x] **C1** — hum\n  AC: AC-gadget-1\n  Paths: src/app.py\n"
                                       "- [ ] **C2** — glow\n  AC: AC-gadget-2\n  Paths: src/app.py\n",
            "docs/sdd/gadget/report.md": "---\nfeature: gadget\nstatus: blocked\n---\n",
            "tests/test_gadget.py": "# AC-gadget-1\ndef test_hums():\n    assert True\n",
        })
        git(repo, "switch", "-q", "-c", "sdd-migrate")
        # Step 2: the index and the draft note, then the feature directory goes.
        notes = ("- AC-gadget-2: It glows.\n\nBuilt under 1.x:\n\n"
                 "- AC-gadget-1: It hums.\n- Paths: src/app.py")
        laid = ["docs/sdd/spec/README.md", "docs/sdd/changes/gadget/change.md"]
        _write(repo, laid[0], "# Specification\n\nOne line per area.\n")
        _write(repo, laid[1], DRAFT_NOTE.format(name="gadget", notes=notes))
        git(repo, "add", *laid)
        git(repo, "rm", "-r", "-q", "--", "docs/sdd/gadget")
        git(repo, "commit", "-q", "-m", "chore(sdd): lay out the specification", "--", *laid, "docs/sdd/gadget")
        self.assertEqual(self.cli("status").stdout.splitlines()[0], "migrating\t0\t0")
        base = git(repo, "rev-parse", "HEAD")
        # Step 3: the built list becomes the area, `next:` above both old ids, and
        # leaves the note; the backfill note and plan follow as for any derived area.
        write_area(repo, "gadget", {1: "It hums."}, next=3)
        _write(repo, laid[0], (repo / laid[0]).read_text() + "\n- gadget: built under 1.x\n")
        _write(repo, laid[1], DRAFT_NOTE.format(name="gadget", notes="- AC-gadget-2: It glows."))
        note = "docs/sdd/changes/backfill/change.md"
        _write(repo, note, (
            f"---\nchange: backfill\nstatus: approved\nbase: {base}\n"
            "approved_by: operator\n---\n\n# backfill\n\n## Intent\n\nPin what exists.\n\n"
            "## Non-goals\n\nNone.\n\n## Assumptions\n\nNone.\n\n## Defects\n\nNone.\n\n"
            "## Other tests that change\n\nNone.\n\n## Expected failures\n\nNone.\n"
        ))
        # The built criterion is the backfill's delta: it was written after the base.
        self.assertIn("AC-gadget-1", self.cli("delta", "backfill").stdout)
        digest = self.cli("contract-hash", "backfill").stdout.strip()
        (repo / note).write_text((repo / note).read_text().replace(
            "approved_by: operator\n", f"approved_by: operator\ncontract_sha256: {digest}\n"))
        approved = ["docs/sdd/spec/gadget.md", *laid, note]
        git(repo, "add", *approved)
        git(repo, "commit", "-q", "-m", "docs(backfill): approve", "--", *approved)
        plan = (
            f"---\nchange: backfill\ncontract_sha256: {digest}\nbase: {base}\n---\n\n"
            "- [ ] **C1** — gadget\n  AC: AC-gadget-1\n  Interface: existing code\n"
            "  Paths: src/app.py\n  Depends on: none\n"
        )
        commit(repo, "chore(backfill): plan", {"docs/sdd/changes/backfill/plan.md": plan})
        self.assertEqual(self.cli("status", "backfill").stdout, "backfill\tbuilding\n")
        # The 1.x test already names the criterion, so the workflow adds no test.
        write_ledger(repo, "backfill", [("C1-1", "caught", "")])
        commit(repo, "chore(backfill): close C1", {
            "docs/sdd/changes/backfill/plan.md": plan.replace("- [ ]", "- [x]"),
        })
        _write(repo, "docs/sdd/changes/backfill/report.md",
               f"---\nchange: backfill\nbase: {base}\nhead: x\nstatus: fail\n---\n\n## Gate\n")
        self.cli("gate", "backfill")
        commit(repo, "chore(backfill): gate", {})
        commit(repo, "chore(sdd): migrate to marker 6", {"docs/.sdd-version": "6\n"})
        # After the marker the unbuilt part is an ordinary draft change.
        self.assertIn("gadget\tdraft", self.cli("status").stdout.splitlines())

    def test_a_marker_five_project_with_no_passed_feature(self):
        # 1.x left one unbuilt feature and its config; nothing passed, so no area.
        commit(self.repo, "chore: a 1.x project", {
            "docs/.sdd-version": "5\n",
            ".sdd/config.toml": _toml({**DEFAULT_CONFIG, "test_command": COLLECTING_COMMAND}),
            "docs/sdd/widget/spec.md": "---\nfeature: widget\nstatus: draft\n---\n\n"
                                       "## Acceptance criteria\n\n- **AC-widget-1** It spins.\n",
        })
        self.walk("widget", "- AC-widget-1: It spins.", write_config=False,
                  retired={"docs/sdd/widget": ["AC-widget-1"]})

    def test_a_project_with_no_marker_and_0x_documents(self):
        commit(self.repo, "chore: a 0.x project", {
            "docs/requirements/r.md": "# Requirements\n",
            "docs/ws/w1/kickoff.md": "# Kickoff\n\nBuild the widget.\n",
        })
        self.walk("w1", "- Build the widget (the kickoff's intent).", write_config=True)
        # The 0.x documents are not part of the deletion: they stay as they were.
        self.assertEqual(git(self.repo, "ls-files", "docs/requirements", "docs/ws"),
                         "docs/requirements/r.md\ndocs/ws/w1/kickoff.md")

    def test_the_skill_commits_the_index_before_any_sddcheck_call(self):
        # The walk above is only as good as its match with the skill: the layout step
        # must say the index is written and committed even with no area.
        text = MIGRATE.read_text()
        layout = text.split("### 2.", 1)[1].split("### 3.", 1)[0]
        self.assertIn("even with no area", layout)
        self.assertIn("tracked", layout)
        self.assertLess(text.index("lay out the specification"), text.index("contract-hash"))

    def test_the_skill_deletes_what_the_marker_five_walk_deletes(self):
        # The marker-5 walk removes the converted feature directories and features.md
        # in the layout commit, after checking every id carried over: so must the skill.
        layout = " ".join(MIGRATE.read_text().split("### 2.", 1)[1].split("### 3.", 1)[0].split())
        phrases = ("every criterion id", "git rm -r -q -- docs/sdd/<feature>",
                   "git rm -q -- docs/sdd/features.md", "chore(sdd): lay out the specification")
        for phrase in phrases:
            self.assertIn(phrase, layout)
        order = [layout.index(p) for p in phrases]
        self.assertEqual(order, sorted(order))


class MigratedDraftTests(unittest.TestCase):
    """A draft change laid out from a 1.x draft feature, picked up after the marker."""

    def test_it_reads_draft_and_sdd_spec_gives_it_a_base(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = make_repo(Path(tmp.name) / "r")
        commit(repo, "chore(sdd): lay out the specification", {
            "docs/sdd/changes/widget/change.md": DRAFT_NOTE.format(
                name="widget", notes="- AC-widget-1: It spins."),
        })
        self.assertEqual(run_cli("--root", repo, "status", "widget").stdout, "widget\tdraft\n")
        # No base yet: delta says what writes it rather than failing obscurely.
        r = run_cli("--root", repo, "delta", "widget")
        self.assertEqual(r.returncode, 2)
        self.assertIn("has no `base:` in its note", r.stderr)
        self.assertIn("sdd:spec writes it", r.stderr)
        # sdd:spec on the change's branch: base written, the criterion moved into its
        # area file and its text deleted from the note.
        git(repo, "switch", "-q", "-c", "widget")
        note = repo / "docs/sdd/changes/widget/change.md"
        base = git(repo, "rev-parse", "HEAD")
        text = note.read_text().replace("status: draft\n", f"status: draft\nbase: {base}\n")
        note.write_text(text.replace("- AC-widget-1: It spins.", "None."))
        write_area(repo, "widget", {1: "It spins."})
        r = run_cli("--root", repo, "delta", "widget")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"id":"AC-widget-1"', r.stdout)

    def test_sdd_spec_says_how_to_pick_such_a_draft_up(self):
        spec = " ".join((ROOT / "plugins/sdd/skills/spec/SKILL.md").read_text().split())
        self.assertIn("**A draft change laid out by `sdd:migrate`** has no `base:` and keeps "
                      "its criteria under `## Notes`", spec)
        self.assertIn("move each of those criteria into its area file", spec)
        self.assertIn("delete their text from the note, and write `base:`", spec)


if __name__ == "__main__":
    unittest.main()
