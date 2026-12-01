"""Tests for T-25 (#164): the `test_metrics` command that prints a PR's Test Metrics lines.

CI runs the suite, then this command reads the test log and coverage.json and prints the
three lines CLAUDE.md asks every PR description to end with.
"""

import json
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]

COVERAGE = {
    "totals": {
        "covered_lines": 3622,
        "num_statements": 3645,
        "covered_branches": 775,
        "num_branches": 784,
    }
}


class TestMetricsCommandTests(SimpleTestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.coverage = self.dir / "coverage.json"
        self.coverage.write_text(json.dumps(COVERAGE))

    def run_command(self, log_text, **options):
        log = self.dir / "test-output.txt"
        log.write_text(log_text)
        out = StringIO()
        call_command("test_metrics", log=str(log), coverage=str(self.coverage), stdout=out, **options)
        return out.getvalue()

    def test_prints_the_three_lines_in_claude_md_format(self):
        output = self.run_command("....\nRan 2704 tests in 70.812s\n\nOK\n")
        self.assertEqual(
            output,
            "## Test Metrics\n"
            "- Tests: 2704 total, 2704 passing (<new> new)\n"
            "- Line coverage: 99.4% (3622/3645 lines)\n"
            "- Branch coverage: 98.9% (775/784)\n",
        )

    def test_failures_and_errors_are_not_passing(self):
        output = self.run_command("Ran 10 tests in 1.0s\n\nFAILED (failures=2, errors=1)\n")
        self.assertIn("- Tests: 10 total, 7 passing", output)

    def test_skipped_tests_count_toward_neither_total_nor_passing(self):
        output = self.run_command("Ran 10 tests in 1.0s\n\nOK (skipped=1)\n")
        self.assertIn("- Tests: 9 total, 9 passing", output)

    def test_skips_and_failures_together(self):
        log = "Ran 10 tests in 1.0s\n\nFAILED (failures=1, skipped=2, unexpected successes=1)\n"
        self.assertIn("- Tests: 8 total, 6 passing", self.run_command(log))

    def test_expected_failures_pass(self):
        output = self.run_command("Ran 3 tests in 1.0s\n\nOK (expected failures=1)\n")
        self.assertIn("- Tests: 3 total, 3 passing", output)

    def test_reads_the_last_summary_in_the_log(self):
        log = "Ran 1 test in 0.1s\n\nOK\nmore output\nRan 5 tests in 1.0s\n\nOK\n"
        self.assertIn("- Tests: 5 total, 5 passing", self.run_command(log))

    def test_new_tests_are_the_difference_from_the_base_checkout(self):
        counts = {str(Path(".").resolve()): 2710, str(self.dir.resolve()): 2700}
        with mock.patch(
            "core.management.commands.test_metrics.count_tests",
            side_effect=lambda directory: counts[str(Path(directory).resolve())],
        ):
            output = self.run_command("Ran 2710 tests in 1.0s\n\nOK\n", base_dir=str(self.dir))
        self.assertIn("(10 new)", output)

    def test_fewer_tests_than_the_base_reports_zero_new(self):
        with mock.patch(
            "core.management.commands.test_metrics.count_tests", side_effect=[2690, 2700]
        ):
            output = self.run_command("Ran 2690 tests in 1.0s\n\nOK\n", base_dir=str(self.dir))
        self.assertIn("(0 new)", output)

    def test_a_log_with_no_results_is_an_error(self):
        with self.assertRaisesMessage(CommandError, "No test results"):
            self.run_command("Traceback (most recent call last):\n  ImportError\n")

    def test_a_missing_log_is_an_error(self):
        with self.assertRaisesMessage(CommandError, "missing.txt"):
            call_command(
                "test_metrics",
                log=str(self.dir / "missing.txt"),
                coverage=str(self.coverage),
                stdout=StringIO(),
            )

    def test_missing_coverage_is_an_error(self):
        self.coverage.unlink()
        with self.assertRaisesMessage(CommandError, "coverage.json"):
            self.run_command("Ran 1 test in 0.1s\n\nOK\n")

    def test_no_branches_reads_as_full_coverage(self):
        self.coverage.write_text(
            json.dumps(
                {"totals": {"covered_lines": 0, "num_statements": 0,
                            "covered_branches": 0, "num_branches": 0}}
            )
        )
        output = self.run_command("Ran 1 test in 0.1s\n\nOK\n")
        self.assertIn("- Line coverage: 100.0% (0/0 lines)", output)
        self.assertIn("- Branch coverage: 100.0% (0/0)", output)

    def test_coverage_just_under_100_is_not_rounded_up(self):
        self.coverage.write_text(
            json.dumps(
                {"totals": {"covered_lines": 9999, "num_statements": 10000,
                            "covered_branches": 1, "num_branches": 1}}
            )
        )
        output = self.run_command("Ran 1 test in 0.1s\n\nOK\n")
        self.assertIn("- Line coverage: 99.9% (9999/10000 lines)", output)


class CountTestsTests(SimpleTestCase):
    def test_counts_a_checkouts_tests_without_running_them(self):
        from core.management.commands.test_metrics import count_tests

        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "manage.py").write_text("")
            (project / "countme").mkdir()
            (project / "countme" / "__init__.py").write_text("")
            (project / "countme" / "settings.py").write_text(
                "SECRET_KEY = 'x'\nINSTALLED_APPS = []\nDATABASES = {}\n"
            )
            (project / "countme" / "tests.py").write_text(
                "from unittest import TestCase\n"
                "class T(TestCase):\n"
                "    def test_a(self): raise SystemExit('ran')\n"
                "    def test_b(self): raise SystemExit('ran')\n"
            )
            self.assertEqual(count_tests(project, settings_module="countme.settings"), 2)

    def test_a_checkout_that_wont_load_is_an_error(self):
        from core.management.commands.test_metrics import count_tests

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesMessage(CommandError, "Couldn't count the tests"):
                count_tests(directory, settings_module="no_such_settings")
