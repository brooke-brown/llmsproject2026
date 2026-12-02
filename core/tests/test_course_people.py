"""Tests for US-58 (#176): adding, changing and removing a course's instructors and TAs.

These test the services in `core/services.py`. The pages are tested in
`dashboard/tests/test_course_people_views.py`. Every person is made up.

Services are imported inside each helper, so each criterion passes or fails on its own instead
of the whole module failing on a single ImportError.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Course, Enrollment, Project, Team, TeamMembership
from dashboard.tests.test_course_overview import enroll, make_user

User = get_user_model()
Role = Enrollment.Role


def add_staff(course, username, name="", email="", role=Role.TA):
    from core.services import add_course_staff

    return add_course_staff(course, username, name, email, role)


def change_role(enrollment, role):
    from core.services import change_staff_role

    return change_staff_role(enrollment, role)


def remove(enrollment):
    from core.services import remove_staff

    return remove_staff(enrollment)


def setup_error():
    from core.services import ProjectSetupError

    return ProjectSetupError


class CoursePeopleFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.other_course = Course.objects.create(name="CS 3240, Fall 2026")
        cls.project = Project.objects.create(course=cls.course, name="Project One")
        cls.team = Team.objects.create(project=cls.project, name="Team Alpha")

        cls.instructor = make_user("sample-instructor", "Ida", "Instructor")
        cls.instructor_enrollment = enroll(cls.instructor, cls.course, Role.INSTRUCTOR)

        # A student on a team in this course.
        cls.student = make_user("sample-student", "Sam", "Student")
        enroll(cls.student, cls.course, Role.STUDENT)
        TeamMembership.objects.create(user=cls.student, team=cls.team)

        # A student in another course only, who will become a TA here.
        cls.other_student = make_user("sample-other-student", "Olive", "Other")
        cls.other_student.email = "olive@example.edu"
        cls.other_student.save()
        cls.other_student_enrollment = enroll(cls.other_student, cls.other_course, Role.STUDENT)


class AddNewAccountTests(CoursePeopleFixture):
    def test_a_new_account_is_created_and_enrolled_with_the_role(self):
        add_staff(self.course, "sample-new-ta", "Nora New", "nora@example.edu", Role.TA)

        user = User.objects.get(username="sample-new-ta")
        self.assertEqual(
            Enrollment.objects.get(user=user, course=self.course).role, Role.TA
        )

    def test_a_new_account_gets_the_name_and_email_given(self):
        add_staff(self.course, "sample-new-ta", "Nora New", "nora@example.edu", Role.TA)

        user = User.objects.get(username="sample-new-ta")
        self.assertEqual(user.get_full_name(), "Nora New")
        self.assertEqual(user.email, "nora@example.edu")

    def test_a_new_account_has_an_unusable_password(self):
        add_staff(self.course, "sample-new-ta", "Nora New", "nora@example.edu", Role.TA)

        user = User.objects.get(username="sample-new-ta")
        self.assertFalse(user.has_usable_password())

    def test_a_new_account_is_not_a_django_staff_account(self):
        # Course roles live on Enrollment, never on User.
        add_staff(self.course, "sample-new-ta", "Nora New", "nora@example.edu", Role.TA)

        user = User.objects.get(username="sample-new-ta")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_the_result_says_the_account_is_new(self):
        result = add_staff(self.course, "sample-new-ta", "Nora New", "nora@example.edu", Role.TA)

        self.assertFalse(result.existing_account)
        self.assertEqual(result.enrollment.role, Role.TA)

    def test_an_instructor_can_be_added(self):
        add_staff(self.course, "sample-co-instructor", "Cora Co", "", Role.INSTRUCTOR)

        self.assertTrue(
            Enrollment.objects.filter(
                user__username="sample-co-instructor", course=self.course, role=Role.INSTRUCTOR
            ).exists()
        )

    def test_the_username_is_required(self):
        with self.assertRaises(setup_error()):
            add_staff(self.course, "   ", "Nora New", "nora@example.edu", Role.TA)

        self.assertEqual(self.course.enrollments.count(), 2)

    def test_student_is_not_a_role_this_page_gives(self):
        # Students are added through teams.
        with self.assertRaises(setup_error()):
            add_staff(self.course, "sample-new-ta", "Nora New", "", Role.STUDENT)

        self.assertFalse(User.objects.filter(username="sample-new-ta").exists())

    def test_a_bad_email_is_refused_and_nothing_is_created(self):
        with self.assertRaises(setup_error()):
            add_staff(self.course, "sample-new-ta", "Nora New", "not-an-email", Role.TA)

        self.assertFalse(User.objects.filter(username="sample-new-ta").exists())


class AddExistingAccountTests(CoursePeopleFixture):
    def test_an_existing_account_is_enrolled_with_the_role(self):
        add_staff(self.course, "sample-other-student", "", "", Role.TA)

        self.assertEqual(
            Enrollment.objects.get(user=self.other_student, course=self.course).role, Role.TA
        )
        self.assertEqual(User.objects.filter(username="sample-other-student").count(), 1)

    def test_the_result_says_it_used_an_existing_account(self):
        result = add_staff(self.course, "sample-other-student", "", "", Role.TA)

        self.assertTrue(result.existing_account)

    def test_its_name_email_and_password_are_not_changed(self):
        password_before = self.other_student.password

        add_staff(self.course, "sample-other-student", "Someone Else", "else@example.edu", Role.TA)

        self.other_student.refresh_from_db()
        self.assertEqual(self.other_student.get_full_name(), "Olive Other")
        self.assertEqual(self.other_student.email, "olive@example.edu")
        self.assertEqual(self.other_student.password, password_before)
        self.assertTrue(self.other_student.check_password("not-a-real-password"))

    def test_their_other_course_enrollment_is_kept(self):
        add_staff(self.course, "sample-other-student", "", "", Role.TA)

        self.other_student_enrollment.refresh_from_db()
        self.assertEqual(self.other_student_enrollment.role, Role.STUDENT)
        self.assertEqual(self.other_student_enrollment.course, self.other_course)

    def test_someone_already_staff_here_is_not_added_twice(self):
        ta = make_user("sample-ta")
        enroll(ta, self.course, Role.TA)

        with self.assertRaises(setup_error()):
            add_staff(self.course, "sample-ta", "", "", Role.INSTRUCTOR)

        self.assertEqual(Enrollment.objects.get(user=ta, course=self.course).role, Role.TA)


class StudentInThisCourseTests(CoursePeopleFixture):
    def test_a_student_on_a_team_here_cant_be_made_staff(self):
        with self.assertRaises(setup_error()) as raised:
            add_staff(self.course, "sample-student", "", "", Role.TA)

        self.assertIn("team", str(raised.exception))
        self.assertIn("remove", str(raised.exception).lower())
        self.assertEqual(
            Enrollment.objects.get(user=self.student, course=self.course).role, Role.STUDENT
        )

    def test_a_student_enrolled_here_but_on_no_team_cant_be_made_staff_either(self):
        loner = make_user("sample-loner")
        enroll(loner, self.course, Role.STUDENT)

        with self.assertRaises(setup_error()):
            add_staff(self.course, "sample-loner", "", "", Role.INSTRUCTOR)

        self.assertEqual(Enrollment.objects.get(user=loner, course=self.course).role, Role.STUDENT)


class StaffChecksStillHoldTests(CoursePeopleFixture):
    """Reuses US-27 and US-29: once someone is staff anywhere, team setup can't give them a
    temporary password."""

    def test_a_new_ta_cant_be_given_a_temporary_password(self):
        add_staff(self.course, "sample-other-student", "", "", Role.TA)

        from core.services import ProjectSetupError, set_temporary_password

        self.other_student.refresh_from_db()
        with self.assertRaises(ProjectSetupError):
            set_temporary_password(self.other_student, "Temporary-pass-123")


class ChangeRoleTests(CoursePeopleFixture):
    def test_a_ta_can_be_made_an_instructor(self):
        ta = make_user("sample-ta")
        enrollment = enroll(ta, self.course, Role.TA)

        change_role(enrollment, Role.INSTRUCTOR)

        enrollment.refresh_from_db()
        self.assertEqual(enrollment.role, Role.INSTRUCTOR)

    def test_an_instructor_can_be_made_a_ta_when_another_instructor_remains(self):
        co = make_user("sample-co-instructor")
        enrollment = enroll(co, self.course, Role.INSTRUCTOR)

        change_role(enrollment, Role.TA)

        enrollment.refresh_from_db()
        self.assertEqual(enrollment.role, Role.TA)

    def test_the_only_instructor_cant_be_demoted(self):
        with self.assertRaises(setup_error()) as raised:
            change_role(self.instructor_enrollment, Role.TA)

        self.assertIn("only instructor", str(raised.exception))
        self.instructor_enrollment.refresh_from_db()
        self.assertEqual(self.instructor_enrollment.role, Role.INSTRUCTOR)

    def test_a_ta_isnt_an_instructor_for_the_only_instructor_check(self):
        enroll(make_user("sample-ta"), self.course, Role.TA)

        with self.assertRaises(setup_error()):
            change_role(self.instructor_enrollment, Role.TA)

    def test_an_instructor_in_another_course_doesnt_count_either(self):
        enroll(make_user("sample-elsewhere"), self.other_course, Role.INSTRUCTOR)

        with self.assertRaises(setup_error()):
            change_role(self.instructor_enrollment, Role.TA)

    def test_a_student_enrollment_cant_be_changed_here(self):
        enrollment = Enrollment.objects.get(user=self.student, course=self.course)

        with self.assertRaises(setup_error()):
            change_role(enrollment, Role.TA)

        enrollment.refresh_from_db()
        self.assertEqual(enrollment.role, Role.STUDENT)

    def test_staff_cant_be_made_a_student_here(self):
        ta = make_user("sample-ta")
        enrollment = enroll(ta, self.course, Role.TA)

        with self.assertRaises(setup_error()):
            change_role(enrollment, Role.STUDENT)

        enrollment.refresh_from_db()
        self.assertEqual(enrollment.role, Role.TA)


class RemoveTests(CoursePeopleFixture):
    def test_a_ta_is_removed_from_the_course(self):
        ta = make_user("sample-ta")
        enrollment = enroll(ta, self.course, Role.TA)

        remove(enrollment)

        self.assertFalse(Enrollment.objects.filter(user=ta, course=self.course).exists())

    def test_removing_keeps_their_account_and_other_courses(self):
        ta = make_user("sample-ta")
        enrollment = enroll(ta, self.course, Role.TA)
        elsewhere = enroll(ta, self.other_course, Role.STUDENT)

        remove(enrollment)

        self.assertTrue(User.objects.filter(pk=ta.pk).exists())
        self.assertTrue(Enrollment.objects.filter(pk=elsewhere.pk).exists())

    def test_an_instructor_can_be_removed_when_another_remains(self):
        co = make_user("sample-co-instructor")
        enrollment = enroll(co, self.course, Role.INSTRUCTOR)

        remove(enrollment)

        self.assertFalse(Enrollment.objects.filter(pk=enrollment.pk).exists())

    def test_the_only_instructor_cant_be_removed(self):
        with self.assertRaises(setup_error()) as raised:
            remove(self.instructor_enrollment)

        self.assertIn("only instructor", str(raised.exception))
        self.assertTrue(Enrollment.objects.filter(pk=self.instructor_enrollment.pk).exists())

    def test_a_student_enrollment_cant_be_removed_here(self):
        # Students leave through their team, which deletes their summaries with them.
        enrollment = Enrollment.objects.get(user=self.student, course=self.course)

        with self.assertRaises(setup_error()):
            remove(enrollment)

        self.assertTrue(Enrollment.objects.filter(pk=enrollment.pk).exists())
