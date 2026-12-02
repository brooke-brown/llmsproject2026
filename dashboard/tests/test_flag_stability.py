"""Tests for T-24 (#163), Part 1: measure how stable a sprint's flags are.

`python manage.py flag_stability <team_id> <sprint_id> [--runs N]` generates one finished sprint
N times (default 5) for one team, from the artifacts already ingested, and reports each
student's share and flag severity on every run, then each student's spread:

    Run 1: ada-dev 50% none, bo-dev 50% none
    Run 2: ada-dev 25% warning, bo-dev 75% none
    ...
    Spread:
    ada-dev: 25% to 50%; flag 0, warning 2, none 2
    bo-dev: 50% to 75%; flag 0, warning 0, none 4

The LLM is mocked, so nothing here makes a network call. Ada's claim about her one commit is
major on odd runs and minor on even ones; Bo's is always major. So Ada has 50% (3 of 6) on odd
runs and 25% (1 of 4), half an equal share and so a warning, on even ones.
"""

import re
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError

from core.models import Course, Project, Sprint
from dashboard.models import Flag
from summaries.schemas import Claim
from summaries.tests.sprint_helpers import REPO, SprintTestCase, at

ADA_COMMIT = f"{REPO}:commit:a1"
BO_COMMIT = f"{REPO}:commit:b1"


class FlagStabilityTests(SprintTestCase):
    def setUp(self):
        super().setUp()
        self.add_requirement(self.sprint, 1, "Students can log in.")
        self.add_commit("a1", at(10, 25), author="ada-dev")
        self.add_commit("b1", at(10, 26), author="bo-dev")
        self.set_now(at(11, 2))  # After the sprint ends.
        self.calls = {"ada": 0, "bo": 0}
        patcher = mock.patch("summaries.services.generate_claims", side_effect=self.fake_llm)
        self.llm = patcher.start()
        self.addCleanup(patcher.stop)
        ingest = mock.patch("ingest.services.ingest")
        self.ingest = ingest.start()
        self.addCleanup(ingest.stop)

    def set_now(self, moment):
        patcher = mock.patch("django.utils.timezone.now", return_value=moment)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_llm(self, prompt, *args, **kwargs):
        """One claim about the student's own commit; Ada's alternates major and minor."""
        if ADA_COMMIT in prompt:
            self.calls["ada"] += 1
            significance = "major" if self.calls["ada"] % 2 else "minor"
            artifact = ADA_COMMIT
        else:
            self.calls["bo"] += 1
            significance, artifact = "major", BO_COMMIT
        return [
            Claim(
                text="Added the login form.",
                category="feature",
                artifact_ids=[artifact],
                requirement_ids=[1],
                significance=significance,
            )
        ]

    def run_command(self, *args, team=None, sprint=None, **options):
        out = StringIO()
        call_command(
            "flag_stability",
            str((team or self.team).pk),
            str((sprint or self.sprint).pk),
            *args,
            stdout=out,
            **options,
        )
        return out.getvalue()

    # Generating

    def test_generates_the_sprint_five_times_by_default(self):
        output = self.run_command()

        self.assertEqual(self.calls, {"ada": 5, "bo": 5})
        for run in range(1, 6):
            self.assertRegex(output, rf"(?m)^Run {run}:")
        self.assertNotRegex(output, r"(?m)^Run 6:")

    def test_runs_sets_how_many_times_it_generates(self):
        output = self.run_command("--runs", "3")

        self.assertEqual(self.calls, {"ada": 3, "bo": 3})
        self.assertNotRegex(output, r"(?m)^Run 4:")

    def test_uses_the_artifacts_already_ingested_instead_of_ingesting_again(self):
        self.run_command("--runs", "2")

        self.ingest.assert_not_called()

    # Reporting

    def test_reports_each_students_share_and_severity_on_every_run(self):
        output = self.run_command("--runs", "4")

        for run in (1, 3):
            self.assertRegex(output, rf"(?m)^Run {run}:.*ada-dev 50% none")
            self.assertRegex(output, rf"(?m)^Run {run}:.*bo-dev 50% none")
        for run in (2, 4):
            self.assertRegex(output, rf"(?m)^Run {run}:.*ada-dev 25% warning")
            self.assertRegex(output, rf"(?m)^Run {run}:.*bo-dev 75% none")

    def test_reports_each_students_spread_of_shares_and_severities(self):
        output = self.run_command("--runs", "4")

        spread = output[output.index("Spread:"):]
        self.assertRegex(spread, r"(?m)^ada-dev: 25% to 50%; flag 0, warning 2, none 2$")
        self.assertRegex(spread, r"(?m)^bo-dev: 50% to 75%; flag 0, warning 0, none 4$")

    def test_a_run_with_no_requirement_tied_work_says_so(self):
        with mock.patch(
            "summaries.services.generate_claims",
            return_value=[
                Claim(
                    text="Added the login form.", category="feature",
                    artifact_ids=[ADA_COMMIT], requirement_ids=[], significance="major",
                )
            ],
        ):
            # Bo's claim would fail validation, so only Ada's untied claim is verified.
            output = self.run_command("--runs", "1")

        self.assertRegex(output, r"(?m)^Run 1:.*no requirement-tied work")

    def test_leaves_the_teams_flags_matching_the_last_run(self):
        self.run_command("--runs", "4")  # Run 4 gives Ada a warning.

        flags = Flag.objects.filter(team=self.team, sprint=self.sprint)
        self.assertEqual(
            {(flag.user.github_login, flag.severity) for flag in flags}, {("ada-dev", "warning")}
        )

    # Refusing

    def test_refuses_a_sprint_that_hasnt_ended(self):
        self.set_now(at(10, 28))

        with self.assertRaisesMessage(CommandError, "hasn't ended"):
            self.run_command("--runs", "1")
        self.llm.assert_not_called()

    def test_refuses_a_sprint_from_another_project(self):
        other = Project.objects.create(
            course=Course.objects.create(name="CS 3240, Fall 2026"), name="Other"
        )
        sprint = Sprint.objects.create(
            project=other, name="Sprint 1", start_date=self.sprint.start_date,
            end_date=self.sprint.end_date,
        )

        with self.assertRaisesMessage(CommandError, "belongs to a different project"):
            self.run_command("--runs", "1", sprint=sprint)
        self.llm.assert_not_called()

    def test_refuses_a_team_that_doesnt_exist(self):
        with self.assertRaisesMessage(CommandError, "No team with ID 999999"):
            call_command("flag_stability", "999999", str(self.sprint.pk), stdout=StringIO())
        self.llm.assert_not_called()

    def test_refuses_a_sprint_that_doesnt_exist(self):
        with self.assertRaisesMessage(CommandError, "No sprint with ID 999999"):
            call_command("flag_stability", str(self.team.pk), "999999", stdout=StringIO())
        self.llm.assert_not_called()

    def test_a_failed_llm_call_stops_with_an_error_naming_the_run_and_student(self):
        from summaries.llm import LLMError

        self.llm.side_effect = LLMError("The LLM is unavailable.")

        with self.assertRaisesMessage(CommandError, "Run 1: couldn't generate ada-dev's summary"):
            self.run_command("--runs", "2")

    def test_refuses_fewer_than_one_run(self):
        with self.assertRaisesMessage(CommandError, "at least 1"):
            self.run_command("--runs", "0")
        self.llm.assert_not_called()

    def test_output_has_no_claim_text(self):
        # Shares and severities only: summaries are education records, kept out of logs.
        output = self.run_command("--runs", "1")

        self.assertNotIn("Added the login form.", output)
        self.assertIsNone(re.search(r"commit:a1", output))
