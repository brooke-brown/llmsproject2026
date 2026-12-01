"""Tests for US-50 (#168): see a sprint's requirements on its page, only when I ask.

The course overview drops its Requirements panel and links to each sprint's page instead. The
sprint page hides its requirements in a <details> whose <summary> says "See requirements (N)",
and "Hide requirements" once it's open, so it needs no JavaScript. It's open whenever the page is
showing an edit form or follows editing or deleting a requirement. TAs see the button and list,
without any controls that change them.

These drive the real pages. Every name here is made up.
"""

import re
from datetime import date

from django.test import Client

from core.models import Project, Sprint

from .test_course_overview import enroll, make_user, overview_url
from .test_sprint_setup import Role, SprintFixture, url

DETAILS = re.compile(r"<details(?P<attrs>[^>]*)>(?P<body>.*?)</details>", re.DOTALL)
SUMMARY = re.compile(r"<summary[^>]*>(?P<text>.*?)</summary>", re.DOTALL)


def requirements_toggle(content):
    """The <details> holding the requirements, as (is open, its <summary>, its whole body), or
    None if the page has none."""
    for match in DETAILS.finditer(content):
        summary = SUMMARY.search(match["body"])
        if summary and "requirements" in summary["text"].lower():
            is_open = re.search(r"\bopen\b", match["attrs"]) is not None
            return is_open, summary["text"], match["body"]
    return None


def project_section(content, project):
    start = content.index(f'id="project-{project.id}"')
    return content[start : content.index("</section>", start)]


class SprintPageToggleFixture(SprintFixture):
    def setUp(self):
        super().setUp()
        self.target = self.sprint("Sprint 2", date(2026, 10, 8), date(2026, 10, 14))
        self.earlier = self.sprint("Sprint 1")
        self.requirements = [
            self.requirement(self.target, number, f"Sample requirement {number}")
            for number in range(1, 7)
        ]

    def page(self, client=None, **query):
        response = (client or self.client).get(url("sprint", self.target.id), query)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def toggle(self, content):
        toggle = requirements_toggle(content)
        self.assertIsNotNone(toggle, "The page has no <details> for its requirements.")
        return toggle


class SprintPageButtonTests(SprintPageToggleFixture):
    def test_the_button_names_how_many_requirements_there_are(self):
        _, summary, _ = self.toggle(self.page())
        self.assertIn("See requirements (6)", summary)

    def test_it_says_hide_requirements_for_when_it_is_open(self):
        _, summary, _ = self.toggle(self.page())
        self.assertIn("Hide requirements", summary)

    def test_the_requirements_are_hidden_until_asked_for(self):
        is_open, _, _ = self.toggle(self.page())
        self.assertFalse(is_open)

    def test_every_requirement_is_inside_the_toggle_in_number_order(self):
        _, _, body = self.toggle(self.page())
        positions = [body.index(f"Sample requirement {n}<") for n in range(1, 7)]
        self.assertEqual(positions, sorted(positions))

    def test_no_requirement_is_listed_outside_the_toggle(self):
        content = self.page()
        outside = DETAILS.sub("", content)
        for number in range(1, 7):
            self.assertNotIn(f"Sample requirement {number}<", outside)

    def test_the_count_is_this_sprints_only(self):
        self.requirement(self.earlier, 1, "Earlier requirement")
        _, summary, body = self.toggle(self.page())
        self.assertIn("See requirements (6)", summary)
        self.assertNotIn("Earlier requirement", body)

    def test_the_edit_and_delete_controls_are_inside_the_toggle(self):
        _, _, body = self.toggle(self.page())
        requirement = self.requirements[0]
        self.assertIn(f"?edit_requirement={requirement.id}", body)
        self.assertIn(url("requirement_delete", requirement.id), body)


class SprintPageStaysOpenTests(SprintPageToggleFixture):
    def test_opening_a_requirement_to_edit_opens_the_list(self):
        requirement = self.requirements[2]
        is_open, _, body = self.toggle(self.page(edit_requirement=requirement.id))
        self.assertTrue(is_open)
        self.assertIn(url("requirement_edit", requirement.id), body)

    def test_an_edit_link_for_another_sprints_requirement_leaves_it_closed(self):
        other = self.requirement(self.earlier, 1)
        is_open, _, _ = self.toggle(self.page(edit_requirement=other.id))
        self.assertFalse(is_open)

    def test_editing_a_requirement_leaves_the_list_open(self):
        requirement = self.requirements[0]
        response = self.client.post(
            url("requirement_edit", requirement.id), {"text": "Sign in"}, follow=True
        )
        self.assertEqual(response.request["PATH_INFO"], url("sprint", self.target.id))
        is_open, _, body = self.toggle(response.content.decode())
        self.assertTrue(is_open)
        self.assertIn("Sign in", body)

    def test_a_refused_edit_leaves_the_list_open(self):
        response = self.client.post(
            url("requirement_edit", self.requirements[0].id), {"text": "   "}, follow=True
        )
        is_open, _, _ = self.toggle(response.content.decode())
        self.assertTrue(is_open)

    def test_deleting_a_requirement_leaves_the_list_open(self):
        response = self.client.post(url("requirement_delete", self.requirements[0].id), follow=True)
        self.assertEqual(response.request["PATH_INFO"], url("sprint", self.target.id))
        is_open, summary, _ = self.toggle(response.content.decode())
        self.assertTrue(is_open)
        self.assertIn("See requirements (5)", summary)

    def test_a_refused_delete_leaves_the_list_open_with_its_reason(self):
        self.cite(self.target, 1)
        response = self.client.post(url("requirement_delete", self.requirements[0].id), follow=True)
        content = response.content.decode()
        self.assertIn("A claim cites this requirement", content)
        is_open, _, _ = self.toggle(content)
        self.assertTrue(is_open)

    def test_it_is_closed_again_on_the_next_visit(self):
        self.client.post(url("requirement_delete", self.requirements[0].id), follow=True)
        is_open, _, _ = self.toggle(self.page())
        self.assertFalse(is_open)


class SprintPageWithNoRequirementsTests(SprintFixture):
    def setUp(self):
        super().setUp()
        self.target = self.sprint("Sprint 2", date(2026, 10, 8), date(2026, 10, 14))
        self.earlier = self.sprint("Sprint 1")
        self.requirement(self.earlier, 1, "Earlier requirement")

    def page(self):
        return self.client.get(url("sprint", self.target.id)).content.decode()

    def test_it_says_so_with_no_button(self):
        content = self.page()
        self.assertIn("No requirements yet", content)
        self.assertIsNone(requirements_toggle(content))
        self.assertNotIn("See requirements", content)

    def test_it_offers_adding_copying_and_importing_outside_any_toggle(self):
        content = self.page()
        for name in ("sprint_requirement_add", "sprint_requirements_copy", "sprint_requirements_import"):
            self.assertIn(url(name, self.target.id), content, name)
        self.assertIn("Copy requirements from an earlier sprint", content)
        self.assertNotIn("<details", content)


class TASprintPageTests(SprintPageToggleFixture):
    def setUp(self):
        super().setUp()
        self.ta = make_user("sample-ta")
        enroll(self.ta, self.course, Role.TA)
        self.ta_client = Client()
        self.ta_client.force_login(self.ta)

    def test_a_ta_sees_the_same_button_and_list(self):
        is_open, summary, body = self.toggle(self.page(self.ta_client))
        self.assertFalse(is_open)
        self.assertIn("See requirements (6)", summary)
        for number in range(1, 7):
            self.assertIn(f"Sample requirement {number}<", body)

    def test_a_ta_gets_no_controls_that_change_requirements_or_the_sprint(self):
        content = self.page(self.ta_client)
        self.assertNotIn("?edit_requirement=", content)
        for requirement in self.requirements:
            self.assertNotIn(url("requirement_edit", requirement.id), content)
            self.assertNotIn(url("requirement_delete", requirement.id), content)
        for name in ("sprint_requirement_add", "sprint_requirements_copy",
                     "sprint_requirements_import", "sprint_edit", "sprint_delete"):
            self.assertNotIn(url(name, self.target.id), content, name)
        self.assertNotIn("?edit=1", content)

    def test_a_ta_asking_to_edit_gets_no_edit_form(self):
        requirement = self.requirements[0]
        content = self.page(self.ta_client, edit_requirement=requirement.id, edit="1")
        self.assertNotIn(url("requirement_edit", requirement.id), content)
        self.assertNotIn(url("sprint_edit", self.target.id), content)

    def test_a_ta_with_no_requirements_sees_none_and_no_forms(self):
        empty = self.sprint("Sprint 3", date(2026, 10, 15), date(2026, 10, 21))
        response = self.ta_client.get(url("sprint", empty.id))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("No requirements yet", content)
        self.assertIsNone(requirements_toggle(content))
        for name in ("sprint_requirement_add", "sprint_requirements_copy", "sprint_requirements_import"):
            self.assertNotIn(url(name, empty.id), content, name)

    def test_a_ta_still_cannot_change_requirements(self):
        requirement = self.requirements[0]
        for path, data in [
            (url("requirement_edit", requirement.id), {"text": "Changed"}),
            (url("requirement_delete", requirement.id), {}),
            (url("sprint_requirement_add", self.target.id), {"text": "New"}),
        ]:
            self.assertEqual(self.ta_client.post(path, data).status_code, 403, path)
        requirement.refresh_from_db()
        self.assertEqual(requirement.text, "Sample requirement 1")
        self.assertEqual(self.target.requirements.count(), 6)

    def test_students_and_outsiders_still_get_a_403(self):
        student = make_user("sample-student")
        enroll(student, self.course, Role.STUDENT)
        for user in (student, make_user("sample-outsider")):
            client = Client()
            client.force_login(user)
            self.assertEqual(client.get(url("sprint", self.target.id)).status_code, 403, user)

    def test_a_ta_in_another_course_gets_a_403(self):
        other_ta = make_user("sample-other-ta")
        enroll(other_ta, self.other_course, Role.TA)
        client = Client()
        client.force_login(other_ta)
        self.assertEqual(client.get(url("sprint", self.target.id)).status_code, 403)


class OverviewHasNoRequirementsPanelTests(SprintFixture):
    def setUp(self):
        super().setUp()
        # Sprint 1 has ended and Sprint 2 hasn't started yet (today is Nov 9).
        self.ended = self.sprint("Sprint 1")
        self.future = self.sprint("Sprint 2", date(2026, 11, 20), date(2026, 11, 26))
        self.requirement(self.ended, 1, "Ended sprint requirement")
        self.requirement(self.future, 1, "Future sprint requirement")
        self.empty_project = Project.objects.create(course=self.course, name="Project Two")
        self.ta = make_user("sample-ta")
        enroll(self.ta, self.course, Role.TA)

    def content(self, user=None):
        client = Client()
        client.force_login(user or self.instructor)
        response = client.get(overview_url(self.course.id))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_no_project_has_a_requirements_panel(self):
        for user in (self.instructor, self.ta):
            content = self.content(user)
            for project in (self.project, self.empty_project):
                section = project_section(content, project)
                self.assertNotIn("<h2>Requirements</h2>", section, (user, project))
                self.assertNotIn('class="rail"', section, (user, project))

    def test_no_requirement_text_is_shown(self):
        for user in (self.instructor, self.ta):
            content = self.content(user)
            self.assertNotIn("Ended sprint requirement", content)
            self.assertNotIn("Future sprint requirement", content)

    def test_no_message_about_missing_requirements(self):
        content = self.content(self.ta)
        self.assertNotIn("no requirements to show", content)
        self.assertNotIn("No requirements for", content)

    def test_each_project_links_to_every_one_of_its_sprints_pages(self):
        for user in (self.instructor, self.ta):
            section = project_section(self.content(user), self.project)
            for sprint in (self.ended, self.future):
                self.assertIn(f'href="{url("sprint", sprint.id)}"', section, (user, sprint.name))

    def test_a_project_links_only_to_its_own_sprints(self):
        other = Sprint.objects.create(
            project=self.empty_project, name="Sprint 1",
            start_date=date(2026, 10, 1), end_date=date(2026, 10, 7),
        )
        content = self.content()
        self.assertNotIn(url("sprint", other.id), project_section(content, self.project))
        self.assertIn(url("sprint", other.id), project_section(content, self.empty_project))
