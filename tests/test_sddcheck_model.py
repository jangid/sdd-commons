"""Tests for sddcheck's reading half: config, spec, plan and phase detection."""
import tempfile
import unittest
from pathlib import Path

from tests.helpers import DEFAULT_CONFIG, make_repo, run_cli, write_plan, write_spec

from sddcheck import (  # noqa: E402  (path set up by tests.helpers)
    SddError,
    feature_phase,
    is_test_path,
    list_features,
    load_config,
    load_plan,
    load_spec,
)


class ModelTests(unittest.TestCase):
    def setUp(self):
        # Two throwaway directories, removed after each test.
        tmps = [tempfile.TemporaryDirectory() for _ in range(2)]
        for t in tmps:
            self.addCleanup(t.cleanup)
        self.tmp, self.tmp2 = (Path(t.name) / "r" for t in tmps)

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
        cfg.write_text("test_command = [oops")
        with self.assertRaises(SddError):
            load_config(repo)
        cfg.write_text('test_command = "x"\n')  # no test_globs
        with self.assertRaises(SddError):
            load_config(repo)
        cfg.write_text('test_globs = ["tests/**"]\n')  # no test_command
        with self.assertRaises(SddError):
            load_config(repo)

    def test_config_optional_fields_default(self):
        repo = make_repo(self.tmp)
        (repo / ".sdd/config.toml").write_text('test_command = "x"\ntest_globs = ["t/**"]\n')
        cfg = load_config(repo)
        self.assertEqual((cfg.source_globs, cfg.mutation_command), ([], ""))

    def test_focused_test_command_is_optional_and_needs_its_placeholder(self):
        repo = make_repo(self.tmp)
        self.assertEqual(load_config(repo).focused_test_command, "")
        base = 'test_command = "x"\ntest_globs = ["t/**"]\n'
        (repo / ".sdd/config.toml").write_text(base + 'focused_test_command = "pytest {files}"\n')
        self.assertEqual(load_config(repo).focused_test_command, "pytest {files}")
        # Without the placeholder the command would run something other than the
        # files it is given, so the config is refused.
        (repo / ".sdd/config.toml").write_text(base + 'focused_test_command = "pytest tests"\n')
        with self.assertRaises(SddError):
            load_config(repo)

    def test_is_test_path(self):
        cfg = load_config(make_repo(self.tmp))
        self.assertTrue(is_test_path(cfg, "tests/unit/deep/test_x.py"))
        self.assertTrue(is_test_path(cfg, "tests/test_x.py"))
        self.assertFalse(is_test_path(cfg, "src/tests_helper.py"))
        self.assertFalse(is_test_path(cfg, "mytests/test_x.py"))

    def test_is_test_path_infix_globstar(self):
        cfg = load_config(make_repo(self.tmp))
        cfg.test_globs[:] = ["src/**/test_*.py", "*.spec.js"]
        self.assertTrue(is_test_path(cfg, "src/test_a.py"))  # ** matches zero directories
        self.assertTrue(is_test_path(cfg, "src/a/b/test_a.py"))
        self.assertFalse(is_test_path(cfg, "src/a/b/helper.py"))
        self.assertTrue(is_test_path(cfg, "x.spec.js"))
        self.assertFalse(is_test_path(cfg, "a/x.spec.js"))  # a single * stays in one directory

    def test_load_spec(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "auth-v2", acs=3)
        spec = load_spec(repo, "auth-v2")
        self.assertEqual(spec.ac_ids, ["AC-auth-v2-1", "AC-auth-v2-2", "AC-auth-v2-3"])
        self.assertFalse(spec.changes_behaviour)
        self.assertEqual((spec.feature, spec.status), ("auth-v2", "approved"))
        self.assertEqual(len(spec.sha256), 64)

    def test_spec_ids_ignore_other_features_and_duplicates(self):
        repo = make_repo(self.tmp)
        path = write_spec(repo, "auth", acs=1)
        text = path.read_text().replace(
            "## Behaviour that changes",
            "- **AC-auth-v2-9** other feature.\n- see AC-auth-1 again\n- **AC-auth-2** two.\n\n"
            "## Behaviour that changes",
        )
        path.write_text(text)
        self.assertEqual(load_spec(repo, "auth").ac_ids, ["AC-auth-1", "AC-auth-2"])

    def test_spec_ids_only_under_acceptance_section(self):
        repo = make_repo(self.tmp)
        path = write_spec(repo, "f", acs=1, changes="- breaks AC-f-7")
        self.assertEqual(load_spec(repo, "f").ac_ids, ["AC-f-1"])
        self.assertTrue(path.exists())

    def test_spec_with_changes(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "f", changes="- login now rejects empty passwords")
        self.assertTrue(load_spec(repo, "f").changes_behaviour)

    def test_missing_spec_raises(self):
        with self.assertRaises(SddError):
            load_spec(make_repo(self.tmp), "nope")

    def test_load_plan(self):
        repo = make_repo(self.tmp)
        spec = write_spec(repo, "f")
        self.assertIsNone(load_plan(repo, "f"))
        write_plan(repo, "f", chunks=3, ticked=2)
        plan = load_plan(repo, "f")
        self.assertEqual(plan.chunks, [("C1", True), ("C2", True), ("C3", False)])
        self.assertEqual(plan.spec_sha256, load_spec(repo, "f").sha256)
        self.assertEqual(len(plan.base), 40)
        self.assertTrue(spec.exists())

    def test_phase_progression(self):
        repo = make_repo(self.tmp)
        self.assertEqual(feature_phase(repo, "f"), "no-spec")
        write_spec(repo, "f", status="draft")
        self.assertEqual(feature_phase(repo, "f"), "spec-draft")
        write_spec(repo, "f")
        self.assertEqual(feature_phase(repo, "f"), "spec-approved")
        write_plan(repo, "f", spec_sha="0" * 64)
        self.assertEqual(feature_phase(repo, "f"), "plan-stale")
        write_plan(repo, "f", ticked=1)
        self.assertEqual(feature_phase(repo, "f"), "building")
        write_plan(repo, "f", ticked=2)
        self.assertEqual(feature_phase(repo, "f"), "built")
        report = repo / "docs/sdd/f/report.md"
        report.write_text("---\nfeature: f\nstatus: blocked\n---\n")
        self.assertEqual(feature_phase(repo, "f"), "blocked")
        report.write_text("---\nfeature: f\n---\n")  # no status line reads as built
        self.assertEqual(feature_phase(repo, "f"), "built")

    def test_a_blocked_report_outranks_unticked_chunks_and_an_amended_spec(self):
        # A run that blocked mid-build leaves chunks unticked, and its remedy is often
        # amending the spec: the operator must still be told the build is blocked.
        repo = make_repo(self.tmp)
        write_spec(repo, "f")
        write_plan(repo, "f", ticked=1)
        (repo / "docs/sdd/f/report.md").write_text("---\nfeature: f\nstatus: blocked\n---\n")
        self.assertEqual(feature_phase(repo, "f"), "blocked")
        write_spec(repo, "f", status="draft", changes="- answers the question")
        self.assertEqual(feature_phase(repo, "f"), "blocked")

    def test_plan_with_no_chunks_is_building(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "f")
        write_plan(repo, "f", chunks=0)  # parses to zero chunks: nothing is complete
        self.assertEqual(feature_phase(repo, "f"), "building")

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

    def test_unreadable_files_raise_sdd_error(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "f")
        write_plan(repo, "f", ticked=2)
        feat = repo / "docs/sdd/f"
        (feat / "plan.md").write_bytes(b"\xff\xfe\x00bad")  # not UTF-8
        with self.assertRaises(SddError):
            load_plan(repo, "f")
        (feat / "plan.md").unlink()
        (feat / "plan.md").mkdir()  # OSError (IsADirectoryError) on read
        with self.assertRaises(SddError):
            load_plan(repo, "f")
        (feat / "plan.md").rmdir()
        write_plan(repo, "f", ticked=2)
        (feat / "report.md").write_bytes(b"\xff\xfe\x00bad")
        with self.assertRaises(SddError):
            feature_phase(repo, "f")
        self.assertEqual(run_cli("--root", repo, "status", "f").returncode, 2)
        (feat / "spec.md").unlink()
        (feat / "spec.md").mkdir()
        with self.assertRaises(SddError):
            load_spec(repo, "f")

    def test_list_features(self):
        repo = make_repo(self.tmp)
        self.assertEqual(list_features(repo), [])
        write_spec(repo, "b")
        write_spec(repo, "a")
        (repo / "docs/sdd/stray").mkdir()  # a directory with no spec is not a feature
        self.assertEqual(list_features(repo), ["a", "b"])

    def test_cli_status_exit_codes(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "f")
        r = run_cli("--root", repo, "status")
        self.assertEqual((r.returncode, r.stdout), (0, "f\tspec-approved\n"))
        r = run_cli("--root", repo, "status", "f")
        self.assertEqual((r.returncode, r.stdout), (0, "f\tspec-approved\n"))
        self.assertEqual(
            run_cli("--root", make_repo(self.tmp2, config=None), "spec-hash", "f").returncode, 2
        )

    def test_cli_spec_hash(self):
        repo = make_repo(self.tmp)
        write_spec(repo, "f")
        r = run_cli("--root", repo, "spec-hash", "f")
        self.assertEqual((r.returncode, r.stdout), (0, load_spec(repo, "f").sha256 + "\n"))

    def test_cli_usage_errors_exit_2(self):
        repo = make_repo(self.tmp)
        self.assertEqual(run_cli("--root", repo).returncode, 2)
        self.assertEqual(run_cli("--root", repo, "bogus").returncode, 2)
        self.assertEqual(run_cli("--root", repo, "status", "BAD_Name").returncode, 2)
        self.assertEqual(run_cli("--root", repo, "spec-hash", "nope").returncode, 2)


if __name__ == "__main__":
    unittest.main()
