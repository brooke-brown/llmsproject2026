"""Tests for US-54 (#172): show the password I'm typing.

Every password field gets an eye button that shows or hides it. The button is added by a few lines
of vanilla JavaScript, so without JavaScript the fields are plain password fields and no button
appears. Django tests can only check the markup, so these check that every page with a password
field carries the script, what the script says about its button, and that the server renders no
button itself. How it behaves is checked by hand in the PR, in a real browser.

Every user here is made up.
"""

import re

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Course, Enrollment, Project, Team, TeamMembership

User = get_user_model()
SCRIPT_MARKER = 'data-password-toggle'


def password_fields(html):
    return re.findall(r"<input\b[^>]*\btype=\"password\"[^>]*>", html)


def toggle_script(html):
    match = re.search(r"<script\b[^>]*data-password-toggle[^>]*>(.*?)</script>", html, re.S)
    assert match, "the page has no password toggle script"
    return match.group(1)


class PagesWithPasswordFieldsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        course = Course.objects.create(name="Course")
        cls.project = Project.objects.create(course=course, name="Project")
        cls.team = Team.objects.create(project=cls.project, name="Team")
        cls.instructor = User.objects.create_user("inst", password="Pass-word-1", github_login="inst")
        Enrollment.objects.create(user=cls.instructor, course=course, role=Enrollment.Role.INSTRUCTOR)
        cls.student = User.objects.create_user("stu", github_login="stu", first_name="Stu", last_name="Dent")
        Enrollment.objects.create(user=cls.student, course=course, role=Enrollment.Role.STUDENT)
        cls.membership = TeamMembership.objects.create(user=cls.student, team=cls.team)

    def setUp(self):
        self.client.force_login(self.instructor)

    def pages(self):
        """Every page that has a password field, as (name, html)."""
        team = reverse("dashboard:team", args=[self.team.id])
        anonymous = Client().get(reverse("login")).content.decode()
        return [
            ("login", anonymous),
            ("password change", self.client.get(reverse("password_change")).content.decode()),
            ("team page, add student", self.client.get(team).content.decode()),
            (
                "team page, edit student",
                self.client.get(f"{team}?edit_student={self.membership.id}").content.decode(),
            ),
        ]

    def test_every_page_with_a_password_field_carries_the_script(self):
        for name, html in self.pages():
            with self.subTest(page=name):
                self.assertTrue(password_fields(html), f"{name} has no password field")
                self.assertIn(SCRIPT_MARKER, html)

    def test_the_login_page_has_one_field_the_password_change_page_has_three(self):
        pages = dict(self.pages())
        self.assertEqual(len(password_fields(pages["login"])), 1)
        self.assertEqual(len(password_fields(pages["password change"])), 3)

    def test_the_script_is_inline_vanilla_javascript(self):
        script = toggle_script(self.pages()[0][1])
        self.assertNotIn("import ", script)
        self.assertNotIn("require(", script)
        self.assertNotRegex(script, r"\b(jQuery|React|Vue|\$\()")
        self.assertIsNone(re.search(r"<script\b[^>]*data-password-toggle[^>]*\bsrc=", self.pages()[0][1]))

    def test_the_script_adds_a_button_that_does_not_submit_the_form(self):
        script = toggle_script(self.pages()[0][1])
        self.assertRegex(script, r"""setAttribute\(\s*["']type["']\s*,\s*["']button["']""")

    def test_the_button_has_an_accessible_label_for_each_state(self):
        script = toggle_script(self.pages()[0][1])
        self.assertIn("Show password", script)
        self.assertIn("Hide password", script)
        self.assertIn("aria-label", script)
        self.assertIn("aria-pressed", script)

    def test_it_works_on_each_field_on_its_own(self):
        script = toggle_script(self.pages()[0][1])
        self.assertRegex(script, r"querySelectorAll\(\s*['\"]input\[type=\"?password\"?\]['\"]\s*\)")
        self.assertRegex(script, r"forEach")  # One closure per field, so they toggle separately.

    def test_the_icons_are_inline_svg_and_change_between_states(self):
        html = self.pages()[0][1]
        script = toggle_script(html)
        self.assertGreaterEqual(script.count("<svg"), 2)  # An eye, and a crossed-out eye.
        self.assertNotIn("<img", script)

    def test_the_button_sits_at_the_right_of_the_field_whatever_the_page_styles_buttons(self):
        """The login card makes its buttons full width (`article.form-card button`, specificity
        0,1,2), which once stretched the eye over the whole field so clicks never reached it. The
        toggle's own rules must outrank that, and pin the button's width and right edge."""
        html = self.pages()[0][1]
        match = re.search(r"\.pw-wrap > button\.pw-toggle \{(.*?)\}", html, re.S)
        self.assertIsNotNone(match, "the toggle's rule isn't scoped as .pw-wrap > button.pw-toggle")
        rule = match.group(1)
        self.assertRegex(rule, r"\bwidth:\s*32px")
        self.assertRegex(rule, r"\bright:\s*6px")
        self.assertRegex(rule, r"\bleft:\s*auto")

    def test_the_server_renders_plain_password_fields_and_no_button(self):
        """Without JavaScript the fields are plain password fields and no button appears."""
        for name, html in self.pages():
            with self.subTest(page=name):
                page = re.sub(r"<script\b.*?</script>", "", html, flags=re.S)
                page = re.sub(r"<style\b.*?</style>", "", page, flags=re.S)
                self.assertNotIn("Show password", page)
                self.assertNotIn("pw-toggle", page)
                for field in password_fields(page):
                    self.assertIn('type="password"', field)
                    self.assertNotIn("hidden", field)

    def test_submitting_with_the_password_shown_works_as_normal(self):
        """A shown password is a text input the form still submits, under the same name."""
        script = toggle_script(self.pages()[0][1])
        self.assertIn("type", script)
        self.assertNotRegex(script, r"\.name\s*=")  # The field's name never changes.
        response = self.client.post(
            reverse("dashboard:membership_edit", args=[self.membership.id]),
            {"full_name": "Stu Dent", "temporary_password": "river-Lantern-9317"},
        )
        self.assertEqual(response.status_code, 302)

    def test_a_page_with_no_password_field_does_not_need_the_script_to_do_anything(self):
        html = self.client.get(reverse("dashboard:home")).content.decode()
        self.assertFalse(password_fields(html))
