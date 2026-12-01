"""Tests for US-51 (#169): a student sees which of their teammates were flagged.

Only that a teammate was flagged in the project's latest ended sprint shows, as an icon next
to their name, never the reason, severity, dispute, shares or summaries.
"""

from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse

from core.models import Course, Enrollment, Project, Team, TeamMembership
from dashboard import services
from dashboard.models import Flag, FlagDispute

from .sprint_helpers import sprint_for
from .test_course_overview import enroll, make_user
from .test_student_home import make_dispute, make_flag

Role = Enrollment.Role
ICON = 'class="teammate-flag"'


class TeammateFlagsFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.project = Project.objects.create(course=cls.course, name="Project One")
        cls.team = Team.objects.create(project=cls.project, name="Team Alpha")
        cls.other_team = Team.objects.create(project=cls.project, name="Team Beta")
        cls.sprint1 = sprint_for(cls.project, "Sprint 1")
        cls.sprint2 = sprint_for(
            cls.project, "Sprint 2", start=date(2026, 11, 2), end=date(2026, 11, 8)
        )

        cls.student = make_user("sample-casey", "Casey", "Sample")
        cls.teammate = make_user("sample-riley", "Riley", "Sample")
        cls.other_teammate = make_user("sample-avery", "Avery", "Sample")
        cls.stranger = make_user("sample-jordan", "Jordan", "Sample")
        for user in (cls.student, cls.teammate, cls.other_teammate, cls.stranger):
            enroll(user, cls.course, Role.STUDENT)
        for user in (cls.student, cls.teammate, cls.other_teammate):
            TeamMembership.objects.create(user=user, team=cls.team)
        TeamMembership.objects.create(user=cls.stranger, team=cls.other_team)

    def get_home(self, user=None):
        self.client.force_login(user or self.student)
        return self.client.get(reverse("dashboard:student_home"))


class FlaggedStudentsServiceTests(TeammateFlagsFixture):
    def test_returns_students_with_a_raised_flag_in_the_sprint(self):
        make_flag(self.team, self.teammate, self.sprint2, "About Riley.")
        self.assertEqual(services.flagged_students(self.team, self.sprint2), {self.teammate.id})

    def test_leaves_out_warnings_withdrawn_flags_other_sprints_and_team_flags(self):
        make_flag(self.team, self.teammate, self.sprint2, "Warned.", Flag.Severity.WARNING)
        make_flag(self.team, self.other_teammate, self.sprint2, "Withdrawn.")
        make_dispute(
            self.team, self.other_teammate, self.sprint2, status=FlagDispute.Status.FLAG_WITHDRAWN
        )
        make_flag(self.team, self.student, self.sprint1, "Earlier sprint.")
        make_flag(self.team, None, self.sprint2, "About the whole team.")
        self.assertEqual(services.flagged_students(self.team, self.sprint2), set())

    def test_a_kept_or_open_dispute_still_counts(self):
        make_flag(self.team, self.teammate, self.sprint2, "Kept.")
        make_dispute(self.team, self.teammate, self.sprint2, status=FlagDispute.Status.FLAG_KEPT)
        make_flag(self.team, self.other_teammate, self.sprint2, "Open.")
        make_dispute(self.team, self.other_teammate, self.sprint2)
        self.assertEqual(
            services.flagged_students(self.team, self.sprint2),
            {self.teammate.id, self.other_teammate.id},
        )

    def test_no_sprint_means_no_one(self):
        make_flag(self.team, self.teammate, self.sprint2, "About Riley.")
        self.assertEqual(services.flagged_students(self.team, None), set())


class TeammateFlagIconTests(TeammateFlagsFixture):
    def test_a_flagged_teammate_has_an_icon_labelled_with_the_sprint(self):
        make_flag(self.team, self.teammate, self.sprint2, "About Riley.")
        response = self.get_home()
        self.assertContains(response, ICON, count=1)
        self.assertContains(response, 'aria-label="Flagged in Sprint 2"', count=1)
        self.assertContains(response, 'data-tooltip="Flagged in Sprint 2"', count=1)
        # Focusable, so keyboard users see the tooltip too.
        self.assertContains(response, 'tabindex="0"')

    def test_the_icon_sits_next_to_the_flagged_teammates_name(self):
        make_flag(self.team, self.teammate, self.sprint2, "About Riley.")
        content = self.get_home().content.decode()
        icon = content.index(ICON)
        self.assertLess(content.index("Riley Sample"), icon)
        self.assertLess(icon, content.index("</li>", content.index("Riley Sample")))
        self.assertNotIn(ICON, content[content.index("Avery Sample"):content.index("Riley Sample")])

    def test_warnings_show_no_icon(self):
        make_flag(self.team, self.teammate, self.sprint2, "Warned.", Flag.Severity.WARNING)
        self.assertNotContains(self.get_home(), ICON)

    def test_a_withdrawn_flag_shows_no_icon(self):
        make_flag(self.team, self.teammate, self.sprint2, "Withdrawn.")
        make_dispute(
            self.team, self.teammate, self.sprint2, status=FlagDispute.Status.FLAG_WITHDRAWN
        )
        self.assertNotContains(self.get_home(), ICON)

    def test_a_flag_from_an_earlier_sprint_shows_no_icon(self):
        make_flag(self.team, self.teammate, self.sprint1, "Earlier sprint.")
        self.assertNotContains(self.get_home(), ICON)

    def test_a_running_sprint_does_not_hide_the_latest_ended_one(self):
        today = services.reporting_today()
        sprint_for(
            self.project, "Sprint 3", start=today - timedelta(days=1), end=today + timedelta(days=5)
        )
        make_flag(self.team, self.teammate, self.sprint2, "About Riley.")
        self.assertContains(self.get_home(), 'aria-label="Flagged in Sprint 2"')

    def test_an_unflagged_teammate_has_no_icon_or_placeholder(self):
        response = self.get_home()
        self.assertNotContains(response, ICON)
        self.assertNotContains(response, "Flagged in")
        self.assertContains(response, "<li>Avery Sample</li>", html=True)

    def test_never_shows_the_reason_severity_dispute_or_shares(self):
        make_flag(self.team, self.teammate, self.sprint2, "Riley did 10% of the work.")
        make_dispute(self.team, self.teammate, self.sprint2, flag_reason="Riley did 10%.")
        response = self.get_home()
        self.assertContains(response, ICON)
        self.assertNotContains(response, "10%")
        self.assertNotContains(response, "I paired on most of it.")
        self.assertNotContains(response, "Disputed")
        # The only flag-severity wording is the student's own "No flags about you".
        self.assertNotContains(response, ">Flag<")
        self.assertContains(response, "No flags about you")

    def test_no_ended_sprint_means_no_icons(self):
        today = services.reporting_today()
        project = Project.objects.create(course=self.course, name="Project Two")
        team = Team.objects.create(project=project, name="Team Gamma")
        for user in (self.student, self.teammate):
            TeamMembership.objects.create(user=user, team=team)
        running = sprint_for(
            project, "Sprint 1", start=today - timedelta(days=1), end=today + timedelta(days=5)
        )
        make_flag(team, self.teammate, running, "Not possible, but never shown.")
        self.assertNotContains(self.get_home(), ICON)

    def test_only_my_teams_members_get_icons(self):
        make_flag(self.other_team, self.stranger, self.sprint2, "About Jordan.")
        response = self.get_home()
        self.assertNotContains(response, ICON)
        self.assertNotContains(response, "Jordan Sample")

    def test_my_own_flag_is_not_shown_as_a_teammate_icon(self):
        make_flag(self.team, self.student, self.sprint2, "About Casey.")
        self.assertNotContains(self.get_home(), ICON)
