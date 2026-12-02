"""Tests for US-60 (#178): find the teams and students import easily.

Every name here is made up. Pages are fetched through the real test client, and each link is
checked against `dashboard:team_import`, the existing import page from US-43 (#126).
"""

import re

from django.test import TestCase
from django.urls import reverse

from core.models import Course, Enrollment, Project, Team, TeamMembership

from .test_course_overview import enroll, main_html, make_user

Role = Enrollment.Role
LABEL = "Import teams and students"


def import_url(project):
    return reverse("dashboard:team_import", args=[project.id])


def links_to(html, url):
    """Every <a> in `html` whose href is exactly `url`."""
    return re.findall(rf'<a\b[^>]*href="{re.escape(url)}"[^>]*>.*?</a>', html, re.S)


def is_button(link):
    return re.search(r'\brole="button"', link) is not None


def is_primary(link):
    return re.search(r'\bclass="[^"]*\bprimary\b[^"]*"', link) is not None


class FindImportFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.instructor = make_user("sample-instructor", "Iris", "Instructor")
        enroll(cls.instructor, cls.course, Role.INSTRUCTOR)
        cls.ta = make_user("sample-ta", "Tess", "Assistant")
        enroll(cls.ta, cls.course, Role.TA)
        cls.student = make_user("sample-student", "Grace", "Example")
        enroll(cls.student, cls.course, Role.STUDENT)

        cls.with_teams = Project.objects.create(course=cls.course, name="Project One")
        cls.team = Team.objects.create(project=cls.with_teams, name="Team Alpha")
        TeamMembership.objects.create(user=cls.student, team=cls.team)
        cls.without_teams = Project.objects.create(course=cls.course, name="Project Empty")

    def get(self, user, url):
        self.client.force_login(user)
        return self.client.get(url)

    def overview(self, user=None):
        response = self.get(
            user or self.instructor, reverse("dashboard:course_overview", args=[self.course.id])
        )
        self.assertEqual(response.status_code, 200)
        return main_html(response)

    def project_section(self, html, project):
        match = re.search(
            rf'<section[^>]*id="project-{project.id}"[^>]*>.*?</section>', html, re.S
        )
        self.assertIsNotNone(match, f"no section for {project.name}")
        return match.group(0)

    def import_links(self, html, project):
        return [link for link in links_to(html, import_url(project)) if LABEL in link]


class OverviewWithoutTeamsTests(FindImportFixture):
    def test_a_project_with_no_teams_has_an_import_button(self):
        section = self.project_section(self.overview(), self.without_teams)
        links = self.import_links(section, self.without_teams)
        self.assertEqual(len(links), 1, f"expected one {LABEL!r} button, got {links}")
        self.assertTrue(is_button(links[0]), links[0])

    def test_the_import_button_is_the_projects_main_action(self):
        section = self.project_section(self.overview(), self.without_teams)
        links = self.import_links(section, self.without_teams)
        self.assertEqual(len(links), 1, f"expected one {LABEL!r} button, got {links}")
        link = links[0]
        self.assertTrue(is_primary(link), f"not a primary button: {link}")
        primaries = [
            tag
            for tag in re.findall(r"<(?:a|button)\b[^>]*>", section)
            if re.search(r'\bclass="[^"]*\bprimary\b', tag)
        ]
        self.assertEqual(len(primaries), 1, f"more than one primary action: {primaries}")

    def test_the_import_button_sits_beside_add_team(self):
        section = self.project_section(self.overview(), self.without_teams)
        self.assertIn(">Add team<", section)
        self.assertIn(f">{LABEL}<", section)
        add_team = section.index(">Add team<")
        button = section.index(f">{LABEL}<")
        # Beside: nothing but markup and whitespace between the two controls' labels, with no
        # other text or control in the way.
        between = section[min(add_team, button) : max(add_team, button)]
        # The slice can end inside the second control's opening tag, so strip a trailing one too.
        text = re.sub(r"<[^>]*(?:>|$)", "", between).replace(">Add team", "").replace(f">{LABEL}", "")
        self.assertEqual(text.strip(" >\n"), "", f"something between them: {between!r}")


class OverviewWithTeamsTests(FindImportFixture):
    def test_a_project_with_teams_has_import_in_its_actions(self):
        section = self.project_section(self.overview(), self.with_teams)
        links = self.import_links(section, self.with_teams)
        self.assertEqual(len(links), 1, f"expected one {LABEL!r} action, got {links}")

    def test_each_project_links_to_its_own_import_page(self):
        html = self.overview()
        for project, other in [
            (self.with_teams, self.without_teams),
            (self.without_teams, self.with_teams),
        ]:
            section = self.project_section(html, project)
            self.assertEqual(links_to(section, import_url(other)), [])


class EditProjectTests(FindImportFixture):
    def panel(self):
        response = self.get(
            self.instructor, reverse("dashboard:project_setup", args=[self.with_teams.id])
        )
        self.assertEqual(response.status_code, 200)
        html = main_html(response)
        match = re.search(r"<section[^>]*>\s*<h2>Teams</h2>.*?</section>", html, re.S)
        self.assertIsNotNone(match, "no Teams panel")
        return match.group(0)

    def test_the_teams_panel_shows_import_as_a_button(self):
        links = self.import_links(self.panel(), self.with_teams)
        self.assertEqual(len(links), 1, f"expected one {LABEL!r} button, got {links}")
        self.assertTrue(is_button(links[0]), links[0])

    def test_the_teams_panel_no_longer_links_import_inside_a_sentence(self):
        panel = self.panel()
        self.assertNotIn("Import from CSV", panel)
        for link in links_to(panel, import_url(self.with_teams)):
            self.assertTrue(is_button(link), f"import link that isn't a button: {link}")


class SideMenuTests(FindImportFixture):
    def menu(self, user):
        """The no-JavaScript menu page's own list, without the panel every page carries."""
        response = self.get(user, reverse("dashboard:menu"))
        self.assertEqual(response.status_code, 200)
        return main_html(response)

    def test_the_side_menu_no_longer_lists_import_per_project(self):
        # The menu is a short list (Courses, Add course, Documentation, Change password, Log out); import is
        # reached from the course overview and the project's edit page.
        menu = self.menu(self.instructor)
        for project in (self.with_teams, self.without_teams):
            self.assertEqual(self.import_links(menu, project), [], project.name)


class StaffOnlyTests(FindImportFixture):
    def test_tas_never_see_the_import_button(self):
        html = self.overview(self.ta)
        self.assertNotIn(LABEL, html)
        for project in (self.with_teams, self.without_teams):
            self.assertEqual(links_to(html, import_url(project)), [])

    def test_tas_never_see_import_on_any_page(self):
        pages = [
            reverse("dashboard:course_overview", args=[self.course.id]),
            reverse("dashboard:team", args=[self.team.id]),
            reverse("dashboard:menu"),
        ]
        for url in pages:
            response = self.get(self.ta, url)
            self.assertEqual(response.status_code, 200, url)
            self.assertNotIn(LABEL, response.content.decode(), url)

    def test_students_never_see_import(self):
        response = self.get(self.student, reverse("dashboard:student_home"))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(LABEL, response.content.decode())

    def test_tas_and_students_still_get_403_on_the_import_page(self):
        for user in (self.ta, self.student):
            for project in (self.with_teams, self.without_teams):
                response = self.get(user, import_url(project))
                self.assertEqual(response.status_code, 403, (user.username, project.name))

    def test_the_import_page_still_works_for_instructors(self):
        response = self.get(self.instructor, import_url(self.without_teams))
        self.assertEqual(response.status_code, 200)
