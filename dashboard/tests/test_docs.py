"""Tests for STRIVE's documentation: help pages inside the app, linked from the side menu.

The docs are plain server-rendered pages at /docs/: an index of guides grouped by who they're
for, and one page per guide. Every logged-in user can read every guide, whatever their role.

Every name here is made up.
"""

import re

from django.test import TestCase
from django.urls import reverse

from core.models import Course, Enrollment

from .test_course_overview import enroll, main_html, make_user
from .test_side_menu import link_texts

Role = Enrollment.Role

# The guides asked for, by slug, with a word each page's title must contain.
REQUIRED_GUIDES = {
    "getting-started": "Getting started",
    "add-a-course": "Add a course",
    "edit-a-course": "Edit a course",
    "set-up-a-project": "project",
    "create-a-team": "team",
    "generate-summaries": "Generate summaries",
    "change-your-password": "Change your password",
}


def docs_url(slug=None):
    if slug is None:
        return reverse("dashboard:docs")
    return reverse("dashboard:docs_page", args=[slug])


class DocsFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.instructor = make_user("sample-instructor", "Iris", "Instructor")
        enroll(cls.instructor, cls.course, Role.INSTRUCTOR)
        cls.ta = make_user("sample-ta", "Tess", "Assistant")
        enroll(cls.ta, cls.course, Role.TA)
        cls.student = make_user("sample-student", "Grace", "Example")
        enroll(cls.student, cls.course, Role.STUDENT)

    def get(self, user, url):
        self.client.force_login(user)
        return self.client.get(url)


class DocsMenuTests(DocsFixture):
    def panel(self, user):
        html = self.get(user, reverse("dashboard:menu")).content.decode()
        return re.search(r'<nav[^>]*id="side-menu".*?</nav>', html, re.S).group(0)

    def test_everyone_sees_documentation_just_above_change_password(self):
        for user in (self.instructor, self.ta, self.student):
            texts = link_texts(self.panel(user))
            self.assertIn("Documentation", texts, user)
            self.assertEqual(texts.index("Documentation") + 1, texts.index("Change password"), user)

    def test_it_links_to_the_docs_index(self):
        self.assertIn(f'href="{docs_url()}"', self.panel(self.student))

    def test_the_no_javascript_menu_page_has_it_too(self):
        response = self.get(self.instructor, reverse("dashboard:menu"))
        self.assertIn(f'href="{docs_url()}"', main_html(response))


class DocsIndexTests(DocsFixture):
    def test_it_lists_every_guide_asked_for(self):
        html = main_html(self.get(self.student, docs_url()))
        for slug in REQUIRED_GUIDES:
            self.assertIn(f'href="{docs_url(slug)}"', html, slug)

    def test_guides_are_grouped_by_who_they_are_for(self):
        html = main_html(self.get(self.instructor, docs_url()))
        for heading in ("Everyone", "Instructors and TAs", "Students"):
            self.assertRegex(html, rf"<h2[^>]*>{heading}</h2>")

    def test_its_title_is_documentation(self):
        response = self.get(self.ta, docs_url())
        self.assertEqual(response.status_code, 200)
        self.assertIn("<title>Documentation · STRIVE</title>", response.content.decode())


class DocsPageTests(DocsFixture):
    def test_every_guide_asked_for_has_a_page_with_its_title(self):
        for slug, title in REQUIRED_GUIDES.items():
            response = self.get(self.student, docs_url(slug))
            self.assertEqual(response.status_code, 200, slug)
            h1 = re.search(r"<h1[^>]*>(.*?)</h1>", main_html(response), re.S).group(1)
            self.assertIn(title.lower(), h1.lower(), slug)

    def test_every_listed_guide_opens(self):
        html = main_html(self.get(self.student, docs_url()))
        slugs = re.findall(re.escape(docs_url()) + r'([a-z-]+)/"', html)
        self.assertGreaterEqual(len(slugs), len(REQUIRED_GUIDES))
        for slug in slugs:
            self.assertEqual(self.get(self.student, docs_url(slug)).status_code, 200, slug)

    def test_a_guide_links_back_to_the_index_and_lists_the_others(self):
        html = main_html(self.get(self.instructor, docs_url("create-a-team")))
        self.assertIn(f'href="{docs_url()}"', html)
        self.assertIn(f'href="{docs_url("generate-summaries")}"', html)
        # The page being read is marked, not linked as if it were elsewhere.
        self.assertRegex(html, rf'href="{re.escape(docs_url("create-a-team"))}"[^>]*aria-current="page"')

    def test_the_progress_track_has_a_dot_per_guide_in_order_with_only_the_current_one_marked(self):
        from dashboard.docs import ORDER

        html = main_html(self.get(self.student, docs_url("create-a-team")))
        track = re.search(r'<nav class="docs-progress".*?</nav>', html, re.S).group(0)
        slugs = re.findall(re.escape(docs_url()) + r'([a-z-]+)/"', track)
        self.assertEqual(slugs, [guide.slug for _, guide in ORDER])
        self.assertEqual(track.count('aria-current="page"'), 1)
        position = slugs.index("create-a-team") + 1
        self.assertIn(f"Guide {position} of {len(ORDER)} · Instructors and TAs", track)

    def test_an_unknown_guide_is_not_found(self):
        self.assertEqual(self.get(self.student, docs_url("no-such-guide")).status_code, 404)


class DocsAccessTests(DocsFixture):
    def test_logged_out_visitors_are_sent_to_log_in(self):
        for url in (docs_url(), docs_url("getting-started")):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertTrue(response["Location"].startswith(reverse("login")), url)

    def test_a_user_with_no_enrollments_can_still_read_them(self):
        newcomer = make_user("sample-newcomer", "Nia", "New")
        self.assertEqual(self.get(newcomer, docs_url("getting-started")).status_code, 200)
