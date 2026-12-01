"""Tests for US-57 (#175): create, rename and delete a course in STRIVE.

Every name here is made up. Pages are fetched through the real test client, so these check
what an instructor sees. URLs are reversed per test rather than at module level, so each
criterion passes or fails on its own instead of the whole module failing on a NoReverseMatch.
"""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from core import services as setup
from core.models import Course, Enrollment, Project

from .test_course_overview import enroll, main_html, make_user, overview_url

Role = Enrollment.Role


def create_url():
    return reverse("dashboard:course_create")


def rename_url(course_id):
    return reverse("dashboard:course_rename", args=[course_id])


def delete_url(course_id):
    return reverse("dashboard:course_delete", args=[course_id])


def home_url():
    return reverse("dashboard:home")


def menu_url():
    return reverse("dashboard:menu")


class CourseFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.instructor = make_user("instructor-one")
        enroll(cls.instructor, cls.course, Role.INSTRUCTOR)
        cls.ta = make_user("ta-one")
        enroll(cls.ta, cls.course, Role.TA)
        cls.student = make_user("student-one")
        enroll(cls.student, cls.course, Role.STUDENT)
        cls.outsider = make_user("outsider-one")
        cls.site_staff = make_user("site-staff")
        cls.site_staff.is_staff = True
        cls.site_staff.save()

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client


class CreateCourseServiceTests(CourseFixture):
    def test_creating_makes_the_user_its_instructor(self):
        course = setup.create_course(self.outsider, "  CS 3240, Spring 2027  ")

        self.assertEqual(course.name, "CS 3240, Spring 2027")
        enrollment = Enrollment.objects.get(course=course)
        self.assertEqual(enrollment.user, self.outsider)
        self.assertEqual(enrollment.role, Role.INSTRUCTOR)

    def test_a_blank_name_is_refused(self):
        with self.assertRaisesMessage(setup.ProjectSetupError, "Enter a course name."):
            setup.create_course(self.instructor, "   ")
        self.assertEqual(Course.objects.count(), 1)

    def test_a_name_over_the_limit_is_refused(self):
        with self.assertRaises(setup.ProjectSetupError):
            setup.create_course(self.instructor, "x" * 201)
        self.assertEqual(Course.objects.count(), 1)

    def test_two_courses_can_share_a_name(self):
        # Courses don't belong to anything, so another instructor's course may have this name.
        setup.create_course(self.outsider, "CS 4501, Fall 2026")
        self.assertEqual(Course.objects.filter(name="CS 4501, Fall 2026").count(), 2)


class RenameCourseServiceTests(CourseFixture):
    def test_renaming_strips_the_name(self):
        setup.rename_course(self.course, "  CS 4501, Fall 2026 (Section 2) ")
        self.course.refresh_from_db()
        self.assertEqual(self.course.name, "CS 4501, Fall 2026 (Section 2)")

    def test_a_blank_name_is_refused(self):
        with self.assertRaisesMessage(setup.ProjectSetupError, "Enter a course name."):
            setup.rename_course(self.course, "")
        self.course.refresh_from_db()
        self.assertEqual(self.course.name, "CS 4501, Fall 2026")


class DeleteCourseServiceTests(CourseFixture):
    def test_a_course_with_no_projects_is_deleted_with_its_enrollments(self):
        setup.delete_course(self.course)
        self.assertFalse(Course.objects.exists())
        self.assertFalse(Enrollment.objects.exists())
        # People keep their accounts.
        self.assertTrue(get_user_model().objects.filter(pk=self.student.pk).exists())

    def test_a_course_with_a_project_is_refused(self):
        Project.objects.create(course=self.course, name="Project One")
        with self.assertRaisesMessage(setup.ProjectSetupError, "Delete its projects first"):
            setup.delete_course(self.course)
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())


class AddCourseFormTests(CourseFixture):
    def test_an_instructor_sees_the_form(self):
        response = self.client_for(self.instructor).get(create_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="name"')
        self.assertContains(response, "CS 4501, Fall 2026")  # The example in the form.

    def test_a_staff_account_with_no_enrollments_sees_the_form(self):
        response = self.client_for(self.site_staff).get(create_url())
        self.assertEqual(response.status_code, 200)

    def test_others_get_a_403(self):
        for user in (self.ta, self.student, self.outsider):
            with self.subTest(user=user.username):
                self.assertEqual(self.client_for(user).get(create_url()).status_code, 403)
                response = self.client_for(user).post(create_url(), {"name": "New course"})
                self.assertEqual(response.status_code, 403)
        self.assertEqual(Course.objects.count(), 1)

    def test_logged_out_visitors_are_sent_to_log_in(self):
        response = Client().get(create_url())
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_creating_opens_the_overview_which_offers_the_first_project(self):
        response = self.client_for(self.instructor).post(
            create_url(), {"name": "CS 3240, Spring 2027"}, follow=True
        )
        course = Course.objects.get(name="CS 3240, Spring 2027")
        self.assertRedirects(response, overview_url(course.id))
        self.assertTrue(
            Enrollment.objects.filter(
                user=self.instructor, course=course, role=Role.INSTRUCTOR
            ).exists()
        )
        main = main_html(response)
        self.assertIn(reverse("dashboard:project_create", args=[course.id]), main)
        self.assertIn("Create the first project", main)

    def test_a_staff_account_becomes_the_instructor_of_its_course(self):
        self.client_for(self.site_staff).post(create_url(), {"name": "CS 3240, Spring 2027"})
        course = Course.objects.get(name="CS 3240, Spring 2027")
        self.assertEqual(
            Enrollment.objects.get(course=course, user=self.site_staff).role, Role.INSTRUCTOR
        )

    def test_a_blank_name_is_rejected_and_the_form_shown_again(self):
        response = self.client_for(self.instructor).post(create_url(), {"name": "   "})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enter a course name.")
        self.assertEqual(Course.objects.count(), 1)

    def test_what_was_typed_is_kept(self):
        typed = "C" * 201
        response = self.client_for(self.instructor).post(create_url(), {"name": typed})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'value="{typed}"')
        self.assertEqual(Course.objects.count(), 1)

    def test_creating_needs_a_post(self):
        for method in ("put", "delete"):
            with self.subTest(method=method):
                response = getattr(self.client_for(self.instructor), method)(create_url())
                self.assertEqual(response.status_code, 405)

    def test_creating_is_protected_from_cross_site_requests(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.instructor)
        response = client.post(create_url(), {"name": "CS 3240, Spring 2027"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Course.objects.count(), 1)


class AddCourseLinkTests(CourseFixture):
    def test_the_side_menu_offers_add_course_to_an_instructor(self):
        response = self.client_for(self.instructor).get(menu_url())
        self.assertContains(response, f'href="{create_url()}"')
        self.assertContains(response, "Add course")

    def test_the_side_menu_offers_add_course_to_a_staff_account(self):
        response = self.client_for(self.site_staff).get(menu_url())
        self.assertContains(response, f'href="{create_url()}"')

    def test_the_side_menu_offers_it_to_no_one_else(self):
        for user in (self.ta, self.student):
            with self.subTest(user=user.username):
                response = self.client_for(user).get(menu_url())
                self.assertNotContains(response, f'href="{create_url()}"')

    def test_the_courses_page_offers_add_course_to_an_instructor(self):
        # With two courses the Courses page is shown rather than skipped.
        second = Course.objects.create(name="CS 3240, Spring 2027")
        enroll(self.instructor, second, Role.INSTRUCTOR)
        response = self.client_for(self.instructor).get(home_url())
        self.assertIn(f'href="{create_url()}"', main_html(response))

    def test_the_courses_page_offers_add_course_to_a_staff_account_with_no_courses(self):
        response = self.client_for(self.site_staff).get(home_url())
        self.assertIn(f'href="{create_url()}"', main_html(response))

    def test_the_courses_page_offers_it_to_no_one_else(self):
        second = Course.objects.create(name="CS 3240, Spring 2027")
        enroll(self.ta, second, Role.TA)
        for user in (self.ta, self.outsider):
            with self.subTest(user=user.username):
                response = self.client_for(user).get(home_url())
                self.assertNotIn(f'href="{create_url()}"', main_html(response))


class RenameCourseTests(CourseFixture):
    def test_the_overview_offers_rename_to_an_instructor(self):
        response = self.client_for(self.instructor).get(overview_url(self.course.id))
        self.assertIn(f"{overview_url(self.course.id)}?edit=1", main_html(response))

        editing = self.client_for(self.instructor).get(overview_url(self.course.id) + "?edit=1")
        main = main_html(editing)
        self.assertIn(f'action="{rename_url(self.course.id)}"', main)
        self.assertIn('value="CS 4501, Fall 2026"', main)

    def test_the_overview_offers_no_rename_or_delete_to_a_ta(self):
        response = self.client_for(self.ta).get(overview_url(self.course.id) + "?edit=1")
        main = main_html(response)
        self.assertNotIn(rename_url(self.course.id), main)
        self.assertNotIn(delete_url(self.course.id), main)
        self.assertNotIn("?edit=1", main)

    def test_an_instructor_renames_the_course(self):
        response = self.client_for(self.instructor).post(
            rename_url(self.course.id), {"name": "CS 4501, Fall 2026 (Section 2)"}, follow=True
        )
        self.assertRedirects(response, overview_url(self.course.id))
        self.course.refresh_from_db()
        self.assertEqual(self.course.name, "CS 4501, Fall 2026 (Section 2)")
        self.assertContains(response, "Renamed the course to CS 4501, Fall 2026 (Section 2).")

    def test_a_blank_name_is_refused(self):
        response = self.client_for(self.instructor).post(
            rename_url(self.course.id), {"name": " "}, follow=True
        )
        self.assertContains(response, "Enter a course name.")
        self.course.refresh_from_db()
        self.assertEqual(self.course.name, "CS 4501, Fall 2026")

    def test_only_the_courses_instructors_can_rename_it(self):
        other = Course.objects.create(name="CS 3240, Spring 2027")
        enroll(self.instructor, other, Role.TA)
        cases = [(self.ta, self.course), (self.student, self.course), (self.outsider, self.course)]
        cases.append((self.instructor, other))
        for user, course in cases:
            with self.subTest(user=user.username, course=course.name):
                response = self.client_for(user).post(rename_url(course.id), {"name": "Renamed"})
                self.assertEqual(response.status_code, 403)
        self.assertFalse(Course.objects.filter(name="Renamed").exists())

    def test_a_missing_course_is_a_404(self):
        response = self.client_for(self.instructor).post(rename_url(999999), {"name": "Renamed"})
        self.assertEqual(response.status_code, 404)

    def test_renaming_needs_a_post(self):
        response = self.client_for(self.instructor).get(rename_url(self.course.id))
        self.assertEqual(response.status_code, 405)

    def test_renaming_is_protected_from_cross_site_requests(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.instructor)
        response = client.post(rename_url(self.course.id), {"name": "Renamed"})
        self.assertEqual(response.status_code, 403)
        self.course.refresh_from_db()
        self.assertEqual(self.course.name, "CS 4501, Fall 2026")


class DeleteCourseTests(CourseFixture):
    def test_the_overview_asks_for_confirmation_before_deleting(self):
        response = self.client_for(self.instructor).get(overview_url(self.course.id))
        main = main_html(response)
        self.assertIn(f'action="{delete_url(self.course.id)}"', main)
        self.assertIn("return confirm(", main)

    def test_an_instructor_deletes_a_course_with_no_projects(self):
        response = self.client_for(self.instructor).post(delete_url(self.course.id), follow=True)
        self.assertRedirects(response, home_url())
        self.assertFalse(Course.objects.filter(pk=self.course.pk).exists())
        self.assertContains(response, "Deleted CS 4501, Fall 2026.")

    def test_the_overview_says_to_delete_the_projects_first(self):
        Project.objects.create(course=self.course, name="Project One")
        response = self.client_for(self.instructor).get(overview_url(self.course.id))
        main = main_html(response)
        self.assertNotIn(f'action="{delete_url(self.course.id)}"', main)
        self.assertIn("delete its projects first", main)

    def test_a_course_with_projects_is_not_deleted(self):
        Project.objects.create(course=self.course, name="Project One")
        response = self.client_for(self.instructor).post(delete_url(self.course.id), follow=True)
        self.assertRedirects(response, overview_url(self.course.id))
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())
        self.assertContains(response, "Delete its projects first")

    def test_only_the_courses_instructors_can_delete_it(self):
        for user in (self.ta, self.student, self.outsider):
            with self.subTest(user=user.username):
                response = self.client_for(user).post(delete_url(self.course.id))
                self.assertEqual(response.status_code, 403)
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())

    def test_a_missing_course_is_a_404(self):
        response = self.client_for(self.instructor).post(delete_url(999999))
        self.assertEqual(response.status_code, 404)

    def test_deleting_needs_a_post(self):
        response = self.client_for(self.instructor).get(delete_url(self.course.id))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())

    def test_deleting_is_protected_from_cross_site_requests(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.instructor)
        response = client.post(delete_url(self.course.id))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())


class CoursesPageWithOneCourseTests(CourseFixture):
    """Review of #185: someone with one course skips the Courses page, so its Add course button
    was out of reach. Logging in still skips it; the explicit links to it open it."""

    def all_courses_url(self):
        return home_url() + "?all=1"

    def test_logging_in_still_skips_to_the_only_course(self):
        response = self.client_for(self.instructor).get(home_url())
        self.assertRedirects(response, overview_url(self.course.id))

    def test_the_courses_link_opens_the_page_with_add_course(self):
        client = self.client_for(self.instructor)
        header = client.get(overview_url(self.course.id)).content.decode()
        self.assertIn(f'href="{self.all_courses_url()}">Courses</a>', header)

        response = client.get(self.all_courses_url())
        self.assertEqual(response.status_code, 200)
        main = main_html(response)
        self.assertIn(f'href="{create_url()}"', main)
        self.assertIn(f'href="{overview_url(self.course.id)}"', main)

    def test_a_ta_with_one_course_sees_the_page_without_add_course(self):
        response = self.client_for(self.ta).get(self.all_courses_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(f'href="{create_url()}"', main_html(response))

    def test_a_student_is_still_sent_to_their_projects(self):
        response = self.client_for(self.student).get(self.all_courses_url())
        self.assertRedirects(response, reverse("dashboard:student_home"))

    def test_the_new_course_page_leads_back_to_the_courses_page(self):
        main = main_html(self.client_for(self.instructor).get(create_url()))
        self.assertEqual(main.count(f'href="{self.all_courses_url()}"'), 1)  # Cancel
        page = self.client_for(self.instructor).get(create_url()).content.decode()
        self.assertIn(f'<a href="{self.all_courses_url()}">Courses</a> / New course', page)


class RenameKeepsSprintsTests(CourseFixture):
    """Review of #185: renaming returns to the overview with the sprints chosen in its menus."""

    def setUp(self):
        self.chosen = overview_url(self.course.id) + "?sprint=7&sprint=9"

    def test_the_rename_link_keeps_the_chosen_sprints(self):
        main = main_html(self.client_for(self.instructor).get(self.chosen))
        self.assertIn(f'href="{self.chosen.replace("&", "&amp;")}&amp;edit=1"', main)

    def test_the_rename_form_returns_to_the_chosen_sprints(self):
        main = main_html(self.client_for(self.instructor).get(self.chosen + "&edit=1"))
        escaped = self.chosen.replace("&", "&amp;")
        self.assertIn(f'name="next" value="{escaped}"', main)
        self.assertIn(f'<a href="{escaped}">Cancel</a>', main)
        # The other forms on the page don't reopen the rename field either.
        self.assertNotIn('value="' + escaped + '&amp;edit=1"', main)

    def test_renaming_returns_to_the_chosen_sprints(self):
        response = self.client_for(self.instructor).post(
            rename_url(self.course.id), {"name": "Renamed", "next": self.chosen}
        )
        self.assertRedirects(response, self.chosen, fetch_redirect_response=False)

    def test_a_refused_rename_returns_to_the_chosen_sprints(self):
        response = self.client_for(self.instructor).post(
            rename_url(self.course.id), {"name": " ", "next": self.chosen}
        )
        self.assertRedirects(response, self.chosen, fetch_redirect_response=False)

    def test_another_sites_next_is_ignored(self):
        response = self.client_for(self.instructor).post(
            rename_url(self.course.id), {"name": "Renamed", "next": "https://example.com/"}
        )
        self.assertRedirects(response, overview_url(self.course.id), fetch_redirect_response=False)

    def test_the_rename_field_uses_the_shared_name_form(self):
        main = main_html(self.client_for(self.instructor).get(self.chosen + "&edit=1"))
        self.assertIn('class="name-edit"', main)
        self.assertIn('aria-label="Course name"', main)
