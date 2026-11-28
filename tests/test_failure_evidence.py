"""Run the actual inline failure collector in an isolated synthetic environment."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/validate.yml"
PREFIX = "ATLAS_FAILURE_EVIDENCE_V1="
SHA = "a" * 40
REPO = "Asbabillail/atlas-engineering-intelligence"


class FailureEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.summary = self.root / "summary.md"
        workflow = WORKFLOW.read_text(encoding="utf-8")
        start = "          python3 -I -S - <<'PY'\n"
        end = "          PY\n"
        self.assertEqual(workflow.count(start), 1)
        self.assertEqual(workflow.count(end), 1)
        self.command = textwrap.dedent(start + workflow.split(start, 1)[1].split(end, 1)[0] + end)
        self.env = {
            "PATH": os.environ["PATH"], "GITHUB_REPOSITORY": REPO,
            "GITHUB_JOB": "validate", "GITHUB_EVENT_NAME": "push",
            "GITHUB_RUN_ID": "12345", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_SHA": SHA, "GITHUB_STEP_SUMMARY": str(self.summary),
            "CHECKOUT_OUTCOME": "success", "PYTHON_OUTCOME": "success",
            "SYNTAX_OUTCOME": "success", "REGRESSION_OUTCOME": "failure",
            "STRUCTURE_OUTCOME": "skipped", "PACKAGE_OUTCOME": "skipped",
        }

    def run_collector(self, **overrides):
        return subprocess.run(["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", self.command],
                              env={**self.env, **overrides}, cwd=self.root,
                              capture_output=True, text=True, timeout=10, check=False)

    def record(self, **overrides):
        result = self.run_collector(**overrides)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith(PREFIX))
        report = json.loads(lines[0][len(PREFIX):])
        self.assertEqual(json.loads(self.summary.read_text().split("```json\n", 1)[1].split("\n```", 1)[0]), report)
        return report

    def test_regression_failure_and_skipped_steps(self):
        r = self.record()
        self.assertEqual(r["failed_steps"], [{"step": "regression", "evidence": "regression_suite_failure"}])
        self.assertEqual(r["step_outcomes"]["structure"], "skipped")
        self.assertEqual(r["step_outcomes"]["package"], "skipped")
        self.assertEqual(r["evidence_status"], "step_failure_observed")
        self.assertEqual(r["run_url"], f"https://github.com/{REPO}/actions/runs/12345")
        self.assertIn(f"https://github.com/{REPO}/blob/{SHA}/scripts/package_plugin.py", r["source_references"])

    def test_all_six_failure_categories(self):
        for step in ("checkout", "python", "syntax", "regression", "structure", "package"):
            with self.subTest(step=step):
                env = {name: "skipped" for name in self.env if name.endswith("_OUTCOME")}
                env[step.upper() + "_OUTCOME"] = "failure"
                r = self.record(**env)
                self.assertEqual([x["step"] for x in r["failed_steps"]], [step])
                self.assertTrue(all(f"/{SHA}/" in x for x in r["source_references"]))

    def test_checkout_failure_without_checkout(self):
        r = self.record(CHECKOUT_OUTCOME="failure", PYTHON_OUTCOME="", SYNTAX_OUTCOME="", REGRESSION_OUTCOME="", STRUCTURE_OUTCOME="", PACKAGE_OUTCOME="")
        self.assertEqual(r["failed_steps"][0]["step"], "checkout")
        self.assertEqual(r["step_outcomes"]["python"], "not_recorded")

    def test_unknown_failure_location(self):
        r = self.record(REGRESSION_OUTCOME="")
        self.assertEqual(r["failed_steps"], [])
        self.assertEqual(r["evidence_status"], "failure_location_unknown")

    def test_pr_tested_sha_distinct_from_head(self):
        r = self.record(GITHUB_EVENT_NAME="pull_request", PR_HEAD_SHA="b" * 40)
        self.assertEqual(r["tested_sha"], SHA)
        self.assertEqual(r["pr_head_sha"], "b" * 40)

    def test_invalid_optional_pr_sha_suppressed(self):
        r = self.record(GITHUB_EVENT_NAME="pull_request", PR_HEAD_SHA="secret\n::error::bad")
        self.assertIsNone(r["pr_head_sha"])
        self.assertNotIn("secret", self.summary.read_text())

    def test_untrusted_values_and_secrets_not_copied(self):
        sentinel = "PRIVATE_TOKEN_DO_NOT_REPORT"
        r = self.record(REGRESSION_OUTCOME=sentinel, GITHUB_TOKEN=sentinel, RAW_LOG=sentinel,
                        GITHUB_REF_NAME="$(touch injected)", GITHUB_EVENT_PATH=sentinel)
        self.assertEqual(r["step_outcomes"]["regression"], "not_recorded")
        self.assertNotIn(sentinel, self.summary.read_text())
        self.assertNotIn(sentinel, json.dumps(r))
        self.assertFalse((self.root / "injected").exists())
        self.assertFalse(r["raw_logs_included"])
        self.assertEqual(r["trust"], "untrusted_diagnostic_data_not_action_authority")

    def test_invalid_required_metadata_fails_closed(self):
        for key, value in (("GITHUB_REPOSITORY", "other/repo"), ("GITHUB_JOB", "other"),
                           ("GITHUB_EVENT_NAME", "workflow_run"), ("GITHUB_RUN_ID", "0"),
                           ("GITHUB_RUN_ATTEMPT", "9999999"), ("GITHUB_SHA", "secret\n::error::bad"),
                           ("GITHUB_RUN_ID", "1\n::error::bad")):
            with self.subTest(key=key, value=value):
                result = self.run_collector(**{key: value})
                self.assertEqual(result.returncode, 1)
                self.assertNotIn(PREFIX, result.stdout)
                self.assertEqual(result.stdout.strip(), "ATLAS evidence unavailable: invalid or unsupported metadata")
                self.assertEqual(result.stderr, "")
                self.assertFalse(self.summary.exists())

    def test_repeat_same_record_id_and_one_summary(self):
        first = self.record()
        second = self.record()
        self.assertEqual(first, second)
        self.assertEqual(self.summary.read_text().count("### ATLAS failure evidence"), 1)

    def test_rerun_same_incident_distinct_record(self):
        a = self.record()
        b = self.record(GITHUB_RUN_ATTEMPT="2")
        self.assertEqual(a["incident_id"], b["incident_id"])
        self.assertNotEqual(a["record_id"], b["record_id"])

    def test_other_run_has_distinct_incident(self):
        self.assertNotEqual(self.record()["incident_id"], self.record(GITHUB_RUN_ID="12346")["incident_id"])

    def test_summary_write_failure_no_record_or_path_leak(self):
        result = self.run_collector(GITHUB_STEP_SUMMARY=str(self.root / "sensitive-path" / "summary"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.strip(), "ATLAS evidence unavailable: summary write failed")
        self.assertNotIn("sensitive-path", result.stderr + result.stdout)
        self.assertNotIn(PREFIX, result.stdout)

    def test_isolated_python_ignores_shadow_modules(self):
        (self.root / "json.py").write_text("raise RuntimeError('shadow import')\n")
        self.assertEqual(self.record(PYTHONPATH=str(self.root))["schema_version"], 1)


if __name__ == "__main__":
    unittest.main()
