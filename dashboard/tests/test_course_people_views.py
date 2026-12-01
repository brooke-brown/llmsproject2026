"""Tests for US-58 (#176): a course's People page, where instructors add, change and remove its
instructors and TAs.

The services behind it are tested in `core/tests/test_course_people.py`. The side menu's
People link waits for US-56 (#174) and is tested with it. Every person is made up.

URLs are reversed per test rather than at module level, so each criterion passes or fails
on its own instead of the whole module failing on a single NoReverseMatch.
"""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Course, Enrollment, Project, Team, TeamMembership

from .test_course_overview import enroll, make_user, overview_url
from .test_generate_summary import page_messages

User = get_user_model()
Role = Enrollment.Role


def people_url(course_id):
    return reverse("dashboard:course_people", args=[course_id])


def add_url(course_id):
    return reverse("dashboard:course_people_add", args=[course_id])


def role_url(enrollment_id):
    return reverse("dashboard:enrollment_role", args=[enrollment_id])


def remove_url(enrollment_id):
    return reverse("dashboard:enrollment_remove", args=[enrollment_id])


def project_setup_url(project_id):
    return reverse("dashboard:project_setup", args=[project_id])


def student_home_url():
    return reverse("dashboard:student_home")


def form_for(content, action):
    """The <form> tag and body that posts to `action`."""
    end = content.index(f'action="{action}"')
    start = content.rindex("<form", 0, end)
    return content[start : content.index("</form>", start)]


class PeopleFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.other_course = Course.objects.create(name="CS 3240, Fall 2026")
        cls.project = Project.objects.create(course=cls.course, name="Project One")
        cls.second_project = Project.objects.create(course=cls.course, name="Project Two")
        cls.team = Team.objects.create(project=cls.project, name="Team Alpha")
        cls.team_two = Team.objects.create(project=cls.second_project, name="Team Beta")

        cls.instructor = make_user("sample-instructor", "Ida", "Instructor")
        cls.instructor_enrollment = enroll(cls.instructor, cls.course, Role.INSTRUCTOR)
        cls.ta = make_user("sample-ta", "Tara", "Assistant")
        cls.ta_enrollment = enroll(cls.ta, cls.course, Role.TA)

        # Three students on teams; one is on a team in both projects and counts once.
        cls.students = []
        for login in ["sample-sam", "sample-sky", "sample-sol"]:
            student = make_user(login, login.split("-")[1].title(), "Student")
            enroll(student, cls.course, Role.STUDENT)
            TeamMembership.objects.create(user=student, team=cls.team)
            cls.students.append(student)
        TeamMembership.objects.create(user=cls.students[0], team=cls.team_two)

        # A student in another course only.
        cls.other_student = make_user("sample-other-student", "Olive", "Other")
        cls.other_project = Project.objects.create(course=cls.other_course, name="Other Project")
        cls.other_team = Team.objects.create(project=cls.other_project, name="Team Gamma")
        enroll(cls.other_student, cls.other_course, Role.STUDENT)
        TeamMembership.objects.create(user=cls.other_student, team=cls.other_team)

    def setUp(self):
        self.client.force_login(self.instructor)

    def add(self, username, full_name="", email="", role=Role.TA):
        return self.client.post(
            add_url(self.course.id),
            {"username": username, "full_name": full_name, "email": email, "role": role},
            follow=True,
        )

    def state(self):
        return (
            sorted(Enrollment.objects.values_list("user_id", "course_id", "role")),
            User.objects.count(),
        )


class PeoplePageTests(PeopleFixture):
    def test_the_page_lists_instructors_and_tas_with_name_username_and_role(self):
        page = self.client.get(people_url(self.course.id))

        self.assertEqual(page.status_code, 200)
        for text in ["Ida Instructor", "sample-instructor", "Tara Assistant", "sample-ta"]:
            self.assertContains(page, text)
        self.assertContains(page, "Instructor")
        self.assertContains(page, "TA")

    def test_students_are_not_listed(self):
        page = self.client.get(people_url(self.course.id))

        for student in self.students:
            self.assertNotContains(page, student.username)

    def test_students_on_teams_are_counted_once_each(self):
        page = self.client.get(people_url(self.course.id))

        self.assertContains(page, "3 students on teams")

    def test_staff_of_other_courses_are_not_listed(self):
        enroll(make_user("sample-elsewhere"), self.other_course, Role.INSTRUCTOR)

        page = self.client.get(people_url(self.course.id))

        self.assertNotContains(page, "sample-elsewhere")

    def test_it_links_to_each_projects_teams(self):
        page = self.client.get(people_url(self.course.id))

        self.assertContains(page, f'href="{project_setup_url(self.project.id)}')
        self.assertContains(page, f'href="{project_setup_url(self.second_project.id)}')

    def test_the_course_overview_links_to_it_for_instructors(self):
        page = self.client.get(overview_url(self.course.id))

        self.assertContains(page, f'href="{people_url(self.course.id)}"')

    def test_the_course_overview_has_no_link_for_tas(self):
        self.client.force_login(self.ta)

        page = self.client.get(overview_url(self.course.id))

        self.assertNotContains(page, people_url(self.course.id))

    def test_the_page_has_an_add_person_form(self):
        content = self.client.get(people_url(self.course.id)).content.decode()

        form = form_for(content, add_url(self.course.id))
        for field in ['name="username"', 'name="full_name"', 'name="email"', 'name="role"']:
            self.assertIn(field, form)
        self.assertIn('value="instructor"', form)
        self.assertIn('value="ta"', form)
        self.assertNotIn('value="student"', form)

    def test_each_person_has_a_role_and_a_remove_form(self):
        content = self.client.get(people_url(self.course.id)).content.decode()

        for enrollment in [self.instructor_enrollment, self.ta_enrollment]:
            with self.subTest(person=enrollment.user.username):
                self.assertIn(f'action="{role_url(enrollment.id)}"', content)
                self.assertIn(f'action="{remove_url(enrollment.id)}"', content)

    def test_removing_asks_for_confirmation_first(self):
        content = self.client.get(people_url(self.course.id)).content.decode()

        form = form_for(content, remove_url(self.ta_enrollment.id))
        self.assertIn('onsubmit="return confirm(', form)


class AddPersonTests(PeopleFixture):
    def test_a_new_account_is_created_and_the_page_says_an_admin_sets_its_password(self):
        response = self.add("sample-new-ta", "Nora New", "nora@example.edu", Role.TA)

        self.assertRedirects(response, people_url(self.course.id))
        user = User.objects.get(username="sample-new-ta")
        self.assertFalse(user.has_usable_password())
        self.assertEqual(Enrollment.objects.get(user=user, course=self.course).role, Role.TA)
        self.assertIn("site admin", page_messages(response))
        self.assertContains(response, "Nora New")

    def test_an_existing_account_is_enrolled_and_the_page_says_so(self):
        response = self.add("sample-other-student", "Someone Else", "", Role.INSTRUCTOR)

        self.assertRedirects(response, people_url(self.course.id))
        self.assertEqual(
            Enrollment.objects.get(user=self.other_student, course=self.course).role,
            Role.INSTRUCTOR,
        )
        self.assertIn("existing account", page_messages(response))
        self.other_student.refresh_from_db()
        self.assertEqual(self.other_student.get_full_name(), "Olive Other")

    def test_a_student_in_this_course_is_refused_and_told_to_remove_them_from_their_team(self):
        before = self.state()

        response = self.add("sample-sam", role=Role.TA)

        self.assertEqual(self.state(), before)
        self.assertIn("team", page_messages(response))
        self.assertIn("Remove", page_messages(response))

    def test_a_student_of_another_course_keeps_their_student_home_and_gets_staff_pages(self):
        self.add("sample-other-student", role=Role.TA)
        self.client.force_login(self.other_student)

        self.assertEqual(self.client.get(student_home_url()).status_code, 200)
        self.assertContains(self.client.get(student_home_url()), "Other Project")
        self.assertEqual(self.client.get(overview_url(self.course.id)).status_code, 200)
        self.assertEqual(self.client.get(overview_url(self.other_course.id)).status_code, 403)


class ChangeAndRemoveTests(PeopleFixture):
    def test_a_ta_can_be_made_an_instructor(self):
        response = self.client.post(role_url(self.ta_enrollment.id), {"role": Role.INSTRUCTOR})

        self.assertRedirects(response, people_url(self.course.id))
        self.ta_enrollment.refresh_from_db()
        self.assertEqual(self.ta_enrollment.role, Role.INSTRUCTOR)

    def test_a_person_can_be_removed_and_keeps_their_account_and_other_courses(self):
        elsewhere = enroll(self.ta, self.other_course, Role.STUDENT)

        response = self.client.post(remove_url(self.ta_enrollment.id))

        self.assertRedirects(response, people_url(self.course.id))
        self.assertFalse(Enrollment.objects.filter(pk=self.ta_enrollment.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.ta.pk).exists())
        self.assertTrue(Enrollment.objects.filter(pk=elsewhere.pk).exists())

    def test_the_only_instructor_cant_demote_themselves(self):
        response = self.client.post(
            role_url(self.instructor_enrollment.id), {"role": Role.TA}, follow=True
        )

        self.instructor_enrollment.refresh_from_db()
        self.assertEqual(self.instructor_enrollment.role, Role.INSTRUCTOR)
        self.assertIn("only instructor", page_messages(response))

    def test_the_only_instructor_cant_remove_themselves(self):
        response = self.client.post(remove_url(self.instructor_enrollment.id), follow=True)

        self.assertTrue(Enrollment.objects.filter(pk=self.instructor_enrollment.pk).exists())
        self.assertIn("only instructor", page_messages(response))

    def test_an_instructor_who_demotes_themselves_lands_where_a_ta_can_go(self):
        enroll(make_user("sample-co-instructor"), self.course, Role.INSTRUCTOR)

        response = self.client.post(role_url(self.instructor_enrollment.id), {"role": Role.TA})

        self.assertRedirects(response, overview_url(self.course.id))

    def test_a_student_enrollment_cant_be_changed_or_removed_here(self):
        enrollment = Enrollment.objects.get(user=self.students[0], course=self.course)
        before = self.state()

        self.client.post(role_url(enrollment.id), {"role": Role.TA})
        self.client.post(remove_url(enrollment.id))

        self.assertEqual(self.state(), before)


class AccessTests(PeopleFixture):
    def requests(self):
        return [
            ("add", add_url(self.course.id), {"username": "sample-x", "role": Role.TA}),
            ("change role", role_url(self.ta_enrollment.id), {"role": Role.INSTRUCTOR}),
            ("remove", remove_url(self.ta_enrollment.id), {}),
        ]

    def test_tas_students_and_outsiders_get_403(self):
        other_instructor = make_user("sample-other-instructor")
        enroll(other_instructor, self.other_course, Role.INSTRUCTOR)
        outsider = make_user("sample-outsider")
        before = self.state()
        for user in [self.ta, self.students[0], outsider, other_instructor]:
            self.client.force_login(user)
            with self.subTest(user=user.username, request="page"):
                self.assertEqual(self.client.get(people_url(self.course.id)).status_code, 403)
            for description, url, data in self.requests():
                with self.subTest(user=user.username, request=description):
                    self.assertEqual(self.client.post(url, data).status_code, 403)
        self.assertEqual(self.state(), before)

    def test_logged_out_visitors_are_sent_to_log_in(self):
        self.client.logout()
        url = people_url(self.course.id)

        response = self.client.get(url)

        self.assertRedirects(
            response, f"{reverse('login')}?next={url}", fetch_redirect_response=False
        )

    def test_missing_course_and_enrollment_return_404(self):
        self.assertEqual(self.client.get(people_url(self.course.id + 1000)).status_code, 404)
        self.assertEqual(
            self.client.post(remove_url(self.ta_enrollment.id + 1000)).status_code, 404
        )

    def test_changes_refuse_get(self):
        before = self.state()
        for description, url, _data in self.requests():
            with self.subTest(request=description):
                self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.state(), before)

    def test_changes_need_a_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.instructor)
        before = self.state()
        for description, url, data in self.requests():
            with self.subTest(request=description):
                self.assertEqual(client.post(url, data).status_code, 403)
        self.assertEqual(self.state(), before)

    def test_every_form_on_the_page_posts_with_a_csrf_token(self):
        content = self.client.get(people_url(self.course.id)).content.decode()

        forms = content.split("<form")[1:]
        self.assertTrue(forms)
        for form in forms:
            self.assertIn('method="post"', form.split(">")[0])
            self.assertIn("csrfmiddlewaretoken", form)
