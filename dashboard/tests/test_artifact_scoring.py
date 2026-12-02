"""Tests for T-24 (#163), Part 2: score shares by artifact instead of claim count.

A student's score counts each artifact they cite in verified, requirement-tied claims once, at
the highest significance any of those claims gives it (minor = 1, moderate = 2, major = 3). How
the LLM splits the work into claims no longer changes a share.

Two students on one team, so an equal share is 50%: below 25% is a flag, and from 25% up to
37.5% is a warning. The clock is fixed after the sprint has ended.
"""

from datetime import date, datetime
from fractions import Fraction
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Course, Project, Repo, Sprint, Team, TeamMembership
from dashboard.models import Flag
from ingest.models import Artifact
from summaries.models import Claim, Summary, ValidationRun

NEW_YORK = ZoneInfo("America/New_York")
NOW = datetime(2026, 11, 10, 12, 0, tzinfo=NEW_YORK)
GENERATED = datetime(2026, 11, 3, 9, 0, tzinfo=NEW_YORK)  # After the sprint ended.
REPO = "acme/app"


def sprint_shares(team, sprint):
    from dashboard.flags import sprint_shares

    return sprint_shares(team, sprint)


class ArtifactScoringTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        course = Course.objects.create(name="CS 4501, Fall 2026")
        project = Project.objects.create(course=course, name="Project One")
        cls.sprint = Sprint.objects.create(
            project=project, name="Sprint 1", start_date=date(2026, 10, 26),
            end_date=date(2026, 11, 1),
        )
        cls.team = Team.objects.create(project=project, name="Team Alpha")
        cls.repo = Repo.objects.create(
            team=cls.team, url=f"https://github.com/{REPO}", full_name=REPO
        )
        users = get_user_model().objects
        cls.ada = users.create_user("sample-ada", password="x", github_login="sample-ada")
        cls.grace = users.create_user("sample-grace", password="x", github_login="sample-grace")
        for student in (cls.ada, cls.grace):
            TeamMembership.objects.create(user=student, team=cls.team)

    def setUp(self):
        patcher = mock.patch("django.utils.timezone.now", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)

    def pr(self, number, author):
        """A merged PR in the sprint, stored as ingest would."""
        artifact, _ = Artifact.objects.get_or_create(
            repo=self.repo,
            artifact_id=f"{REPO}:pr:{number}",
            defaults={
                "type": "pr",
                "url": f"https://github.com/{REPO}/pull/{number}",
                "timestamp": datetime(2026, 10, 28, 12, 0, tzinfo=NEW_YORK),
                "title": f"Sample PR {number}",
                "author_login": author.github_login,
            },
        )
        return artifact

    def claim(
        self, student, significance, *artifacts, tied=True, status=Claim.Status.VERIFIED
    ):
        """Add one claim citing `artifacts` to the student's summary for the sprint."""
        summary, created = Summary.objects.get_or_create(
            team=self.team, user=student, sprint=self.sprint
        )
        if created:
            run = ValidationRun.objects.create(
                summary=summary, claims_total=0, claims_first_pass=0, claims_dropped=0, retries=0
            )
            ValidationRun.objects.filter(pk=run.pk).update(created_at=GENERATED)
        claim = Claim.objects.create(
            summary=summary,
            text=f"Sample {significance} work",
            category="feature",
            artifact_ids=[artifact.artifact_id for artifact in artifacts],
            requirement_ids=[1] if tied else [],
            significance=significance,
            status=status,
        )
        claim.artifacts.set(artifacts)
        return claim

    def shares(self):
        """{github_login: share} for the sprint."""
        shares = sprint_shares(self.team, self.sprint)
        return {
            student.github_login: shares[student.id] for student in (self.ada, self.grace)
        }

    def flagged(self):
        from dashboard.flags import compute_flags

        compute_flags(self.team)
        return {
            flag.user.github_login: flag.severity
            for flag in Flag.objects.filter(team=self.team, sprint=self.sprint)
        }

    # Splitting work across claims

    def test_splitting_one_pr_across_several_claims_doesnt_change_a_share(self):
        ada_pr = self.pr(1, self.ada)
        for _ in range(3):
            self.claim(self.ada, "major", ada_pr)
        self.claim(self.grace, "major", self.pr(2, self.grace))

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 2), "sample-grace": Fraction(1, 2)})

    def test_one_claim_citing_several_prs_counts_each_of_them(self):
        self.claim(self.ada, "major", self.pr(1, self.ada), self.pr(2, self.ada))
        self.claim(self.grace, "major", self.pr(3, self.grace))
        self.claim(self.grace, "major", self.pr(4, self.grace))

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 2), "sample-grace": Fraction(1, 2)})

    def test_an_artifact_counts_at_the_highest_significance_any_claim_gives_it(self):
        ada_pr = self.pr(1, self.ada)
        self.claim(self.ada, "minor", ada_pr)
        self.claim(self.ada, "major", ada_pr)
        self.claim(self.ada, "moderate", ada_pr)
        grace_pr = self.pr(2, self.grace)
        self.claim(self.grace, "major", grace_pr)

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 2), "sample-grace": Fraction(1, 2)})

    def test_artifacts_are_weighted_by_significance(self):
        self.claim(self.ada, "minor", self.pr(1, self.ada))  # 1 point.
        self.claim(self.grace, "major", self.pr(2, self.grace))  # 3 points.

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 4), "sample-grace": Fraction(3, 4)})

    def test_two_students_with_the_same_artifacts_at_the_same_significance_get_equal_shares(self):
        # Two PRs both students cite (co-authored), grouped into claims differently.
        shared_pr = self.pr(1, self.ada)
        other_pr = self.pr(2, self.ada)
        self.claim(self.ada, "moderate", shared_pr, other_pr)
        self.claim(self.grace, "moderate", shared_pr)
        self.claim(self.grace, "moderate", other_pr)
        self.claim(self.grace, "moderate", other_pr)

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 2), "sample-grace": Fraction(1, 2)})

    def test_the_same_artifact_counts_for_each_student_who_cites_it(self):
        shared_pr = self.pr(1, self.ada)
        self.claim(self.ada, "major", shared_pr)
        self.claim(self.grace, "major", shared_pr)

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 2), "sample-grace": Fraction(1, 2)})

    # What never counts

    def test_an_artifact_cited_only_in_unverified_claims_counts_for_nothing(self):
        self.claim(self.ada, "major", self.pr(1, self.ada), status=Claim.Status.COULDNT_VERIFY)
        self.claim(self.ada, "minor", self.pr(2, self.ada))
        self.claim(self.grace, "minor", self.pr(3, self.grace))

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 2), "sample-grace": Fraction(1, 2)})

    def test_an_unverified_claim_doesnt_raise_an_artifacts_significance(self):
        ada_pr = self.pr(1, self.ada)
        self.claim(self.ada, "minor", ada_pr)
        self.claim(self.ada, "major", ada_pr, status=Claim.Status.COULDNT_VERIFY)
        self.claim(self.grace, "minor", self.pr(2, self.grace))

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 2), "sample-grace": Fraction(1, 2)})

    def test_an_artifact_cited_only_in_claims_with_no_requirement_counts_for_nothing(self):
        self.claim(self.ada, "major", self.pr(1, self.ada), tied=False)
        self.claim(self.ada, "minor", self.pr(2, self.ada))
        self.claim(self.grace, "minor", self.pr(3, self.grace))

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 2), "sample-grace": Fraction(1, 2)})

    def test_a_claim_with_no_requirement_doesnt_raise_an_artifacts_significance(self):
        ada_pr = self.pr(1, self.ada)
        self.claim(self.ada, "minor", ada_pr)
        self.claim(self.ada, "major", ada_pr, tied=False)
        self.claim(self.grace, "minor", self.pr(2, self.grace))

        self.assertEqual(self.shares(), {"sample-ada": Fraction(1, 2), "sample-grace": Fraction(1, 2)})

    def test_no_shares_when_no_artifact_is_in_a_verified_requirement_tied_claim(self):
        self.claim(self.ada, "major", self.pr(1, self.ada), tied=False)
        self.claim(self.grace, "major", self.pr(2, self.grace), status=Claim.Status.COULDNT_VERIFY)

        self.assertIsNone(sprint_shares(self.team, self.sprint))

    # Flags

    def test_flags_follow_artifact_scores_not_claim_counts(self):
        # Ada's one PR, split into three major claims, scores 3. Grace's two PRs in one major
        # claim score 6. Ada has 1/3 of the work, 2/3 of an equal share: a warning.
        ada_pr = self.pr(1, self.ada)
        for _ in range(3):
            self.claim(self.ada, "major", ada_pr)
        self.claim(self.grace, "major", self.pr(2, self.grace), self.pr(3, self.grace))

        self.assertEqual(self.flagged(), {"sample-ada": "warning"})

    def test_splitting_work_into_more_claims_cant_avoid_a_flag(self):
        # Ada's one minor PR in five claims still scores 1, against Grace's 2 major PRs: 1/7.
        ada_pr = self.pr(1, self.ada)
        for _ in range(5):
            self.claim(self.ada, "minor", ada_pr)
        self.claim(self.grace, "major", self.pr(2, self.grace), self.pr(3, self.grace))

        self.assertEqual(self.flagged(), {"sample-ada": "flag"})
