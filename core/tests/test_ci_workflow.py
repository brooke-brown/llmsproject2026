"""Tests for T-25 (#164): the CI workflow and the opt-in smoke test.

The workflow can't run here, so these check its file for what the issue asks of it.
"""

import os
import re
import unittest
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"


class WorkflowTests(SimpleTestCase):
    def setUp(self):
        self.assertTrue(WORKFLOW.exists(), f"{WORKFLOW.relative_to(ROOT)} is missing.")
        self.text = WORKFLOW.read_text()

    def test_runs_on_pull_requests_and_pushes_to_main(self):
        self.assertRegex(self.text, r"(?m)^  pull_request:\n    branches: \[main\]")
        self.assertRegex(self.text, r"(?m)^  push:\n    branches: \[main\]")

    def test_uses_python_3_12(self):
        self.assertRegex(self.text, r"python-version: ['\"]?3\.12['\"]?")

    def test_runs_the_suite_in_parallel(self):
        self.assertRegex(self.text, r"manage\.py test --parallel")

    def test_measures_coverage_and_prints_the_metrics(self):
        self.assertIn("coverage json -q -o coverage.json", self.text)
        self.assertIn("manage.py test_metrics", self.text)
        self.assertIn("GITHUB_STEP_SUMMARY", self.text)

    def test_never_overrides_what_coveragerc_measures(self):
        for option in ("--source", "--omit", "--include", "--branch", "--rcfile"):
            self.assertNotIn(option, self.text)

    def test_needs_no_secrets(self):
        self.assertNotRegex(self.text, r"\bsecrets\.\w")
        for name in ("GITHUB_TOKEN", "LLM_API_KEY", "STRIVE_SMOKE"):
            self.assertNotIn(name, self.text)

    def test_only_reads_the_repo(self):
        self.assertRegex(self.text, r"(?m)^permissions:\n  contents: read")


class SmokeTestIsOptIn(SimpleTestCase):
    def run_smoke_test(self):
        from summaries.tests import test_smoke

        suite = unittest.defaultTestLoader.loadTestsFromModule(test_smoke)
        result = unittest.TestResult()
        suite.run(result)
        return suite, result

    def test_skipped_without_strive_smoke(self):
        environment = {k: v for k, v in os.environ.items() if k != "STRIVE_SMOKE"}
        with (
            mock.patch.dict(os.environ, environment, clear=True),
            mock.patch("github.Github", side_effect=AssertionError("called GitHub")),
            mock.patch("anthropic.Anthropic", side_effect=AssertionError("called the LLM")),
        ):
            suite, result = self.run_smoke_test()
        self.assertGreater(suite.countTestCases(), 0)
        self.assertEqual(len(result.skipped), suite.countTestCases())
        self.assertEqual(result.errors + result.failures, [])

    def test_skipped_when_strive_smoke_is_not_1(self):
        with mock.patch.dict(os.environ, {"STRIVE_SMOKE": "0"}):
            suite, result = self.run_smoke_test()
        self.assertEqual(len(result.skipped), suite.countTestCases())

    def test_uses_a_public_repo_with_no_student_data(self):
        from summaries.tests import test_smoke

        self.assertEqual(test_smoke.SMOKE_REPO, "octocat/test-repo1")

    def test_never_logs_the_prompt_or_reply(self):
        source = (ROOT / "summaries" / "tests" / "test_smoke.py").read_text()
        self.assertNotRegex(source, r"\bprint\(|logging|logger")


class ReadmeTests(SimpleTestCase):
    def test_readme_says_how_who_and_when_to_run_the_smoke_test(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("STRIVE_SMOKE=1 python manage.py test summaries.tests.test_smoke", readme)
        section = readme[readme.index("### Smoke test"):]
        section = section[: section.index("\n## ")]
        self.assertRegex(section, r"(?i)before each milestone demo")
        self.assertRegex(section, r"(?i)API credits")
        self.assertRegex(section, re.escape("octocat/test-repo1"))
