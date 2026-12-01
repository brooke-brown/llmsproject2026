"""Print the `## Test Metrics` section CLAUDE.md asks every PR description to end with.

Run the suite with its output saved, measure coverage, then run this:

    coverage run manage.py test 2>&1 | tee test-output.txt
    coverage json -q -o coverage.json
    python manage.py test_metrics --log test-output.txt --base-dir ../main-checkout

`--base-dir` is a checkout of the branch the PR merges into. Without it, the new-test
count is left as `<new>` to fill in by hand. CI passes it, so its job summary is complete.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

# Run in a checkout's directory, so it counts that checkout's tests with its own code.
_COUNT_SCRIPT = """\
import os, sys
sys.path.insert(0, os.getcwd())
os.environ["DJANGO_SETTINGS_MODULE"] = sys.argv[1]
import django
django.setup()
from django.test.runner import DiscoverRunner
print(DiscoverRunner(verbosity=0).build_suite().countTestCases())
"""

_RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
_OUTCOME = re.compile(r"^(OK|FAILED)(?: \((.*)\))?\s*$", re.MULTILINE)
_NOT_PASSING = ("failures", "errors", "unexpected successes")


def count_tests(directory, settings_module="strive.settings") -> int:
    """How many tests a checkout has, found the way `manage.py test` finds them, unrun."""
    result = subprocess.run(
        [sys.executable, "-c", _COUNT_SCRIPT, settings_module],
        cwd=directory,
        # Settings only use their development key in debug or `manage.py test` runs.
        env={**os.environ, "DJANGO_DEBUG": "1"},
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise CommandError(f"Couldn't count the tests in {directory}.")
    return int(result.stdout.split()[-1])


class Command(BaseCommand):
    help = "Print the Test Metrics section for a PR description."

    def add_arguments(self, parser):
        parser.add_argument("--log", required=True, help="The saved output of manage.py test.")
        parser.add_argument("--coverage", default="coverage.json", help="From `coverage json`.")
        parser.add_argument("--base-dir", help="A checkout of the PR's base branch.")

    def handle(self, *args, log, coverage, base_dir, **options):
        total, passing = _test_results(Path(log))
        totals = _coverage_totals(Path(coverage))
        new = "<new>"
        if base_dir:
            new = max(count_tests(Path(".")) - count_tests(Path(base_dir)), 0)

        lines = totals["covered_lines"], totals["num_statements"]
        branches = totals["covered_branches"], totals["num_branches"]
        self.stdout.write(
            "## Test Metrics\n"
            f"- Tests: {total} total, {passing} passing ({new} new)\n"
            f"- Line coverage: {_percent(*lines)} ({lines[0]}/{lines[1]} lines)\n"
            f"- Branch coverage: {_percent(*branches)} ({branches[0]}/{branches[1]})\n",
            ending="",
        )


def _test_results(log: Path) -> tuple[int, int]:
    """(total, passing) from the last unittest summary in the log. Skipped tests are in neither."""
    try:
        text = log.read_text()
    except OSError:
        raise CommandError(f"Couldn't read {log}.") from None
    ran = _RAN.findall(text)
    outcome = _OUTCOME.findall(text)
    if not ran or not outcome:
        raise CommandError(f"No test results in {log}. Did the test run finish?")

    counts = {}
    for part in filter(None, (piece.strip() for piece in outcome[-1][1].split(","))):
        name, _, number = part.partition("=")
        counts[name] = int(number)
    total = int(ran[-1]) - counts.get("skipped", 0)
    return total, total - sum(counts.get(name, 0) for name in _NOT_PASSING)


def _coverage_totals(path: Path) -> dict:
    try:
        return json.loads(path.read_text())["totals"]
    except (OSError, ValueError, KeyError):
        raise CommandError(f"Couldn't read coverage totals from {path}.") from None


def _percent(covered: int, total: int) -> str:
    """Rounded to one decimal place, but nothing short of full coverage reads as 100%."""
    if total == 0:
        return "100.0%"
    percent = round(100 * covered / total, 1)
    if covered < total:
        percent = min(percent, 99.9)
    return f"{percent:.1f}%"
