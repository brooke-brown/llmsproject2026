"""Tests for T-21 (#125), part 2: the dashboard reaches requirements through sprints only.

The alpha's project-wide requirements page is gone; each sprint's page manages its own. The
course overview no longer shows requirements at all (US-50, see test_sprint_requirements_toggle).
"""

from django.urls import NoReverseMatch, reverse

from core.services import add_sprint_requirement

from .test_overview_sprint import OverviewSprintFixture


class ProjectRequirementsPageIsGoneTests(OverviewSprintFixture):
    def test_its_urls_are_removed(self):
        for name in ("project_requirements", "requirements_import", "requirement_add"):
            with self.assertRaises(NoReverseMatch, msg=name):
                reverse(f"dashboard:{name}", args=[self.project.id])

    def test_editing_and_deleting_a_requirement_still_work_from_its_sprint(self):
        requirement = add_sprint_requirement(self.sprint2, "Log in")
        self.client.force_login(self.instructor)
        response = self.client.post(
            reverse("dashboard:requirement_edit", args=[requirement.id]), {"text": "Sign in"}
        )
        self.assertRedirects(response, reverse("dashboard:sprint", args=[self.sprint2.id]))
        requirement.refresh_from_db()
        self.assertEqual(requirement.text, "Sign in")

