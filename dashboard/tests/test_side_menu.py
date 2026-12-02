"""Tests for the side menu (US-56, #174), opened from a menu button on every page.

The menu is one vertical list: Courses (staff), My projects (students), Add course (anyone who
can create one), Documentation and Change password, then Log out at the bottom. A small × closes it.

Every name here is made up. Pages are fetched through the real test client. The menu's
JavaScript can't run here, so those criteria are checked against the markup and script it
ships with; the no-JavaScript page is checked for real.
"""

import re

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Course, Enrollment, Project, Team, TeamMembership

from .test_course_overview import enroll, make_user

Role = Enrollment.Role


def courses_url():
    return reverse("dashboard:home") + "?all=1"


def link_texts(html):
    """The menu's link and button labels, top to bottom."""
    return [t.strip() for t in re.findall(r'<(?:a|button type="submit")[^>]*>([^<]*)<', html)]


class SideMenuFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.project = Project.objects.create(course=cls.course, name="Project One")
        cls.team = Team.objects.create(project=cls.project, name="Team Alpha")

        cls.instructor = make_user("sample-instructor", "Iris", "Instructor")
        enroll(cls.instructor, cls.course, Role.INSTRUCTOR)
        cls.ta = make_user("sample-ta", "Tess", "Assistant")
        enroll(cls.ta, cls.course, Role.TA)
        cls.student = make_user("sample-student", "Grace", "Example")
        enroll(cls.student, cls.course, Role.STUDENT)
        TeamMembership.objects.create(user=cls.student, team=cls.team)

        # A course the users above have nothing to do with.
        cls.other_course = Course.objects.create(name="CS 3240, Fall 2026")

    def page(self, user, url=None):
        self.client.force_login(user)
        response = self.client.get(url or reverse("dashboard:home"), follow=True)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def panel(self, user, url=None):
        html = self.page(user, url)
        match = re.search(r'<nav[^>]*id="side-menu".*?</nav>', html, re.S)
        self.assertIsNotNone(match, "no side menu panel")
        return match.group(0)

    def button(self, html):
        match = re.search(r'<a[^>]*id="menu-button".*?</a>', html, re.S)
        self.assertIsNotNone(match, "no menu button")
        return match.group(0)


class MenuButtonTests(SideMenuFixture):
    def test_every_page_has_a_menu_button_labelled_menu_at_the_left_of_the_header(self):
        pages = [
            (self.instructor, reverse("dashboard:course_overview", args=[self.course.id])),
            (self.instructor, reverse("dashboard:team", args=[self.team.id])),
            (self.instructor, reverse("dashboard:project_setup", args=[self.project.id])),
            (self.ta, reverse("dashboard:course_overview", args=[self.course.id])),
            (self.student, reverse("dashboard:student_home")),
            (self.instructor, reverse("password_change")),
        ]
        for user, url in pages:
            html = self.page(user, url)
            header = re.search(r'<header class="top">.*?</header>', html, re.S).group(0)
            button = self.button(header)
            self.assertIn('class="menu-icon"', button, url)
            self.assertIn("Menu", button, url)
            # It comes first in the bar, before the brand.
            self.assertLess(header.index('id="menu-button"'), header.index('class="brand"'), url)

    def test_the_button_controls_the_panel_and_starts_closed(self):
        html = self.page(self.instructor)
        button = self.button(html)
        self.assertIn('aria-controls="side-menu"', button)
        self.assertIn('aria-expanded="false"', button)
        panel_tag = re.search(r'<nav[^>]*id="side-menu"[^>]*>', html).group(0)
        self.assertIn("hidden", panel_tag)
        self.assertIn('aria-label="Menu"', panel_tag)

    def test_without_javascript_the_button_links_to_a_page_with_the_same_links(self):
        button = self.button(self.page(self.instructor))
        self.assertIn(f'href="{reverse("dashboard:menu")}"', button)

    def test_the_login_page_has_no_menu_button(self):
        html = self.client.get(reverse("login")).content.decode()
        self.assertNotIn('id="menu-button"', html)
        self.assertNotIn('id="side-menu"', html)


class MenuIconTests(SideMenuFixture):
    """The icon is three horizontal lines while the menu is closed. Opening it stands the lines
    up as the three tall bars of STRIVE's bar-graph logo, with the logo's short orange bar
    beside them; closing it lays them back down. CSS drives it from aria-expanded."""

    def rule(self, html, selector):
        match = re.search(re.escape(selector) + r" \{[^}]*\}", html)
        self.assertIsNotNone(match, f"no rule for {selector}")
        return match.group(0)

    def test_the_icon_has_three_lines_a_hidden_orange_bar_and_four_hidden_dots(self):
        button = self.button(self.page(self.instructor))
        icon = re.search(r'<span class="menu-icon" aria-hidden="true">(.*?)</span>', button, re.S)
        self.assertIsNotNone(icon, "the icon isn't hidden from screen readers")
        self.assertEqual(icon.group(1).count("<i></i>"), 8)

    def test_open_every_bar_has_a_dot_beneath_it_like_the_logo(self):
        html = self.page(self.instructor)
        prefix = '.menu-button[aria-expanded="true"] .menu-icon'
        self.assertIn("border-radius: 50%", self.rule(html, ".menu-icon i:nth-child(n+5)"))
        self.assertIn("opacity: 0", self.rule(html, ".menu-icon i:nth-child(n+5)"))
        self.assertIn("opacity: 1", self.rule(html, f"{prefix} i:nth-child(n+5)"))
        # Each dot sits in its bar's column: the same x offset as the bar above it.
        for bar, dot in ((1, 5), (2, 6), (3, 7), (4, 8)):
            bar_x = re.search(r"translate\(([-\d.]+px)", self.rule(html, f"{prefix} i:nth-child({bar})")).group(1)
            dot_x = re.search(r"translate\(([-\d.]+px)", self.rule(html, f".menu-icon i:nth-child({dot})")).group(1)
            self.assertEqual(bar_x, dot_x, f"dot {dot} isn't under bar {bar}")
        self.assertIn("background: var(--logo-orange)", self.rule(html, ".menu-icon i:nth-child(8)"))

    def test_the_orange_bar_is_at_least_3px_tall(self):
        # Every bar is a 2px line scaled into place, so scaleY × 2px is its height.
        rule = self.rule(self.page(self.instructor), '.menu-button[aria-expanded="true"] .menu-icon i:nth-child(4)')
        scale_y = float(re.search(r"scale\([\d.]+, ([\d.]+)\)", rule).group(1))
        self.assertGreaterEqual(scale_y * 2, 3)

    def test_closed_the_lines_are_horizontal_and_the_orange_bar_is_hidden(self):
        html = self.page(self.instructor)
        for n in (1, 2, 3):
            self.assertIn("rotate(0deg)", self.rule(html, f".menu-icon i:nth-child({n})"))
        self.assertIn("opacity: 0", self.rule(html, ".menu-icon i:nth-child(4)"))

    def test_open_the_lines_stand_up_as_white_bars_beside_an_orange_one(self):
        html = self.page(self.instructor)
        prefix = '.menu-button[aria-expanded="true"] .menu-icon'
        for n in (1, 2, 3):
            self.assertIn("rotate(90deg)", self.rule(html, f"{prefix} i:nth-child({n})"))
        self.assertIn("background: #fff", self.rule(html, ".menu-icon i"))
        self.assertIn("opacity: 1", self.rule(html, f"{prefix} i:nth-child(4)"))
        self.assertIn("background: var(--logo-orange)", self.rule(html, ".menu-icon i:nth-child(4)"))

    def test_the_icon_is_centred_on_the_label(self):
        # Pico's a[role=button] { display: inline-block } would otherwise win, leaving the icon
        # on the text's baseline and above the letters.
        rule = self.rule(self.page(self.instructor), "a.menu-button")
        self.assertIn("display: inline-flex", rule)
        self.assertIn("align-items: center", rule)

    def test_the_animation_is_off_for_reduced_motion(self):
        html = self.page(self.instructor)
        self.assertIn(
            "@media (prefers-reduced-motion: reduce) { body, .side-menu, .menu-icon i { transition: none; } }",
            html,
        )


class PushLayoutTests(SideMenuFixture):
    """Except on a phone, the open menu pushes the page right instead of covering it, so the
    page and the menu button's animation stay in view."""

    def test_on_wider_screens_the_open_menu_pushes_the_page_by_its_width(self):
        html = self.page(self.instructor)
        block = re.search(r"@media \(min-width: 700px\) \{(.*?)\n    \}", html, re.S)
        self.assertIsNotNone(block, "no push layout for wider screens")
        rules = block.group(1)
        self.assertIn('body:has(#menu-button[aria-expanded="true"]) { padding-left: 280px; }', rules)
        self.assertIn("transition: padding-left .2s ease", rules)

    def test_the_panel_is_280px_wide_there_so_it_meets_the_page(self):
        html = self.page(self.instructor)
        rule = re.search(r"\.side-menu \{[^}]*\}", html).group(0)
        self.assertIn("width: min(280px, 88vw)", rule)


class OpenAndCloseTests(SideMenuFixture):
    """The script can't run in the test client, so these check that it handles each way of
    opening and closing the menu."""

    def script(self):
        html = self.page(self.instructor)
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        menu_scripts = [s for s in scripts if 'getElementById("side-menu")' in s]
        self.assertEqual(len(menu_scripts), 1, "no menu script")
        return menu_scripts[0]

    def test_the_button_toggles_the_panel(self):
        script = self.script()
        self.assertIn('getElementById("menu-button")', script)
        self.assertIn('getElementById("side-menu")', script)
        self.assertIn('"click"', script)
        self.assertIn("aria-expanded", script)
        self.assertIn("preventDefault", script)

    def test_clicking_outside_or_pressing_escape_closes_it(self):
        script = self.script()
        self.assertIn('"Escape"', script)
        self.assertIn('document.addEventListener("click"', script)
        self.assertIn(".contains(", script)

    def test_following_a_link_in_the_panel_closes_it(self):
        script = self.script()
        self.assertIn('panel.addEventListener("click"', script)
        self.assertIn('closest("a")', script)

    def test_opening_moves_focus_into_the_panel_and_closing_returns_it_to_the_button(self):
        # Focus goes to the panel itself, not its first link, so Courses doesn't open ringed.
        script = self.script()
        self.assertIn("panel.focus()", script)
        self.assertNotIn('querySelector("a").focus()', script)
        self.assertIn("button.focus()", script)
        panel_tag = re.search(r'<nav[^>]*id="side-menu"[^>]*>', self.page(self.instructor)).group(0)
        self.assertIn('tabindex="-1"', panel_tag)

    def test_menu_items_have_space_between_them(self):
        html = self.page(self.instructor)
        rule = re.search(r"\.menu-links \.menu-list \{[^}]*\}", html).group(0)
        gap = int(re.search(r"gap: (\d+)px", rule).group(1))
        self.assertGreaterEqual(gap, 6)

    def test_the_close_button_closes_it(self):
        self.assertIn('querySelector(".menu-close").addEventListener("click"', self.script())

    def test_the_close_button_is_a_small_plain_x_at_the_top_right(self):
        html = self.page(self.instructor)
        close = re.search(r'<button[^>]*class="menu-close"[^>]*>([^<]*)</button>', self.panel(self.instructor))
        self.assertIsNotNone(close, "no close button")
        self.assertEqual(close.group(1), "×")
        self.assertIn('aria-label="Close menu"', close.group(0))
        rule = re.search(r"\.side-menu \.menu-close, [^{]*\{[^}]*\}", html).group(0)
        self.assertIn("align-self: flex-end", rule)
        self.assertIn("--pico-border-color: transparent", rule)

    def test_the_panel_slides_in_from_the_left(self):
        html = self.page(self.instructor)
        rule = re.search(r"\.side-menu \{[^}]*\}", html).group(0)
        self.assertIn("left: 0", rule)
        self.assertIn("transform", html[html.index(".side-menu"):])

    def test_at_phone_width_it_covers_most_of_the_screen(self):
        html = self.page(self.instructor)
        rule = re.search(r"\.side-menu \{[^}]*\}", html).group(0)
        self.assertRegex(rule, r"width: min\(\d+px, (8[5-9]|9\d)vw\)")


class MenuContentsTests(SideMenuFixture):
    def test_instructors_see_courses_add_course_documentation_change_password_then_log_out(self):
        self.assertEqual(
            link_texts(self.panel(self.instructor)),
            ["Courses", "Add course", "Documentation", "Change password", "Log out"],
        )

    def test_each_item_links_to_its_page(self):
        panel = self.panel(self.instructor)
        self.assertIn(f'href="{courses_url()}"', panel)
        self.assertIn(f'href="{reverse("dashboard:course_create")}"', panel)
        self.assertIn(f'href="{reverse("password_change")}"', panel)

    def test_tas_see_courses_but_not_add_course(self):
        self.assertEqual(link_texts(self.panel(self.ta)), ["Courses", "Documentation", "Change password", "Log out"])

    def test_students_see_my_projects_instead_of_courses(self):
        panel = self.panel(self.student, reverse("dashboard:student_home"))
        self.assertIn(f'href="{reverse("dashboard:student_home")}"', panel)
        self.assertEqual(link_texts(panel), ["My projects", "Documentation", "Change password", "Log out"])

    def test_someone_who_is_staff_in_one_course_and_a_student_in_another_sees_both(self):
        both = make_user("sample-both", "Bea", "Both")
        enroll(both, self.course, Role.TA)
        enroll(both, self.other_course, Role.STUDENT)
        self.assertEqual(
            link_texts(self.panel(both)), ["Courses", "My projects", "Documentation", "Change password", "Log out"]
        )

    def test_it_does_not_list_each_course_and_project(self):
        panel = self.panel(self.instructor)
        self.assertNotIn("CS 4501, Fall 2026", panel)
        self.assertNotIn("Project One", panel)
        self.assertNotIn(reverse("dashboard:project_setup", args=[self.project.id]), panel)

    def test_a_user_who_must_change_their_password_sees_no_menu_button(self):
        self.student.must_change_password = True
        self.student.save()
        html = self.page(self.student, reverse("password_change"))
        self.assertNotIn('id="menu-button"', html)
        self.assertNotIn('id="side-menu"', html)


class LogOutTests(SideMenuFixture):
    def test_log_out_is_always_last(self):
        cases = [
            (self.instructor, None),
            (self.ta, None),
            (self.student, reverse("dashboard:student_home")),
        ]
        for user, url in cases:
            self.assertEqual(link_texts(self.panel(user, url))[-1], "Log out", user)

    def test_log_out_is_pinned_to_the_bottom_of_the_panel(self):
        html = self.page(self.instructor)
        panel_rule = re.search(r"\.side-menu \{[^}]*\}", html).group(0)
        self.assertIn("flex-direction: column", panel_rule)
        logout_rule = re.search(r"\.menu-links \.menu-logout \{[^}]*\}", html).group(0)
        self.assertIn("margin: auto 0 0", logout_rule)

    def test_log_out_is_a_post_form_with_csrf(self):
        panel = self.panel(self.instructor)
        form = re.search(
            r'<form[^>]*action="%s"[^>]*>.*?</form>' % reverse("logout"), panel, re.S
        ).group(0)
        self.assertIn('method="post"', form)
        self.assertIn("csrfmiddlewaretoken", form)


class MenuPageTests(SideMenuFixture):
    """The page the button links to when JavaScript is off."""

    def menu_page(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard:menu"))
        self.assertEqual(response.status_code, 200)
        return re.search(r"<main.*?</main>", response.content.decode(), re.S).group(0)

    def test_it_lists_the_same_links_as_the_panel(self):
        for user in (self.instructor, self.ta, self.student):
            self.assertEqual(
                link_texts(self.menu_page(user)), link_texts(self.panel(user)), user
            )

    def test_it_needs_a_login(self):
        response = self.client.get(reverse("dashboard:menu"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_a_user_who_must_change_their_password_is_sent_to_that_page(self):
        self.student.must_change_password = True
        self.student.save()
        self.client.force_login(self.student)
        response = self.client.get(reverse("dashboard:menu"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("password_change")))


class QueryCountTests(SideMenuFixture):
    """The menu is on every page, so its cost mustn't grow with the number of courses."""

    def count(self, user):
        self.client.force_login(user)
        with CaptureQueriesContext(connection) as queries:
            self.client.get(reverse("dashboard:menu"))
        return len(queries)

    def test_more_courses_and_projects_add_no_queries(self):
        before = self.count(self.instructor)
        for n in range(3):
            course = Course.objects.create(name=f"CS 9{n}00, Fall 2026")
            enroll(self.instructor, course, Role.INSTRUCTOR if n % 2 else Role.TA)
            for p in range(4):
                Project.objects.create(course=course, name=f"Extra {n}.{p}")
        self.assertEqual(self.count(self.instructor), before)
