"""Tests for US-53 (#171): keep the password I chose from being replaced by my instructor.

A student has chosen their own password once they have logged in with no change pending
(`User.has_set_own_password`). The team page then offers no password field, the service refuses
to replace it, and only a site admin can reset it in the Django admin. A student who hasn't logged
in yet, or still has a temporary password, can be given a new one as before.

Every student here is made up. The page tests reuse the temporary password fixture.
"""

from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core import services as setup
from core.models import Enrollment

from .test_course_overview import enroll, make_user
from .test_generate_summary import page_messages
from .test_temporary_passwords import (
    CURRENT_PASSWORD,
    OWN_PASSWORD,
    TEMPORARY_PASSWORD,
    TemporaryPasswordFixture,
)

User = get_user_model()
REFUSAL = "has set their own password"


def choose_own_password(student, password=OWN_PASSWORD):
    """Put the student where they are after logging in and changing a temporary password."""
    student.set_password(password)
    student.must_change_password = False
    student.last_login = timezone.now()
    student.save()
    return student


def give_temporary_password(student, password=TEMPORARY_PASSWORD):
    """Put the student where they are after an instructor set a temporary password."""
    student.set_password(password)
    student.must_change_password = True
    student.last_login = None
    student.save()
    return student


class ChosenPasswordFixture(TemporaryPasswordFixture):
    def setUp(self):
        super().setUp()
        choose_own_password(self.grace)

    def assert_own_password_kept(self):
        stored = self.stored()
        self.assertTrue(stored.check_password(OWN_PASSWORD))
        self.assertIs(stored.must_change_password, False)


class EditFormTests(ChosenPasswordFixture):
    def test_the_password_field_is_gone_and_the_form_says_they_set_their_own(self):
        form = self.edit_form()
        self.assertNotIn('name="temporary_password"', form)
        self.assertIn(f"{self.grace.display_name} {REFUSAL}.", form)

    def test_the_form_tells_the_instructor_a_site_admin_resets_a_forgotten_password(self):
        form = self.edit_form()
        self.assertIn("forgot", form)
        self.assertIn("site admin", form)

    def test_the_name_can_still_be_edited(self):
        self.edit(full_name="Grace Hopper")
        self.assertEqual(self.stored().get_full_name(), "Grace Hopper")
        self.assert_own_password_kept()

    def test_a_student_who_has_not_logged_in_yet_still_gets_the_field(self):
        mate = make_user("sample-mate", "Mate", "Example")
        enroll(mate, self.course, Enrollment.Role.STUDENT)
        mate.set_unusable_password()
        mate.save()
        from core.models import TeamMembership

        membership = TeamMembership.objects.create(user=mate, team=self.team)
        self.assertIn('name="temporary_password"', self.edit_form(membership))

    def test_a_student_with_a_temporary_password_they_have_not_changed_still_gets_the_field(self):
        give_temporary_password(self.grace)
        self.assertIn('name="temporary_password"', self.edit_form())

    def test_a_new_temporary_password_can_replace_an_unchanged_temporary_one(self):
        give_temporary_password(self.grace)
        self.edit(temporary_password="a-newer-Lantern-4471")
        stored = self.stored()
        self.assertTrue(stored.check_password("a-newer-Lantern-4471"))
        self.assertIs(stored.must_change_password, True)


class RefusedPostTests(ChosenPasswordFixture):
    def test_a_post_that_sets_a_password_anyway_is_refused_and_nothing_is_saved(self):
        response = self.edit(full_name="Grace Hopper", temporary_password=TEMPORARY_PASSWORD)
        self.assertIn(REFUSAL, page_messages(response))
        self.assertEqual(self.stored().get_full_name(), "Grace Example")
        self.assert_own_password_kept()

    def test_the_refusal_mentions_the_admin(self):
        response = self.edit(temporary_password=TEMPORARY_PASSWORD)
        self.assertIn("admin", page_messages(response))

    def test_a_blank_field_is_still_fine(self):
        self.edit(full_name="Grace Hopper", temporary_password="")
        self.assertEqual(self.stored().get_full_name(), "Grace Hopper")
        self.assert_own_password_kept()

    def test_adding_an_existing_student_with_their_own_password_and_a_typed_one_is_refused(self):
        other_team_student = make_user("sample-ada", "Ada", "Example")
        enroll(other_team_student, self.course, Enrollment.Role.STUDENT)
        choose_own_password(other_team_student)
        response = self.add(github_login="sample-ada", temporary_password=TEMPORARY_PASSWORD)
        self.assertIn(REFUSAL, page_messages(response))
        self.assertFalse(self.team.memberships.filter(user=other_team_student).exists())
        self.assertTrue(User.objects.get(pk=other_team_student.pk).check_password(OWN_PASSWORD))


class ServiceTests(ChosenPasswordFixture):
    def test_the_service_refuses_it_so_no_view_can_replace_their_password(self):
        with self.assertRaises(setup.ProjectSetupError) as caught:
            setup.set_temporary_password(self.grace, TEMPORARY_PASSWORD)
        self.assertIn(REFUSAL, str(caught.exception))
        self.assert_own_password_kept()

    def test_the_service_checks_the_database_not_a_stale_copy(self):
        """The instance was loaded while the temporary password was pending, then the student
        chose their own before the instructor saved."""
        give_temporary_password(self.grace)
        stale = User.objects.get(pk=self.grace.pk)
        choose_own_password(User.objects.get(pk=self.grace.pk))
        with self.assertRaises(setup.ProjectSetupError):
            setup.set_temporary_password(stale, "a-newer-Lantern-4471")
        self.assert_own_password_kept()

    def test_a_refused_edit_student_saves_neither_the_name_nor_the_password(self):
        with self.assertRaises(setup.ProjectSetupError):
            setup.edit_student(self.grace, "Grace Hopper", TEMPORARY_PASSWORD, self.instructor)
        self.assertEqual(self.stored().get_full_name(), "Grace Example")
        self.assert_own_password_kept()

    def test_the_same_check_covers_a_student_who_has_never_logged_in_with_a_usable_password(self):
        """A usable password with no login yet was set by someone else, so it can be replaced."""
        User.objects.filter(pk=self.grace.pk).update(last_login=None)
        setup.set_temporary_password(User.objects.get(pk=self.grace.pk), TEMPORARY_PASSWORD)
        self.assertTrue(self.stored().check_password(TEMPORARY_PASSWORD))


class BulkGenerationTests(ChosenPasswordFixture):
    def test_the_page_says_how_many_students_are_left_alone(self):
        waiting = make_user("sample-wait", "Wanda", "Waiting")
        enroll(waiting, self.course, Enrollment.Role.STUDENT)
        waiting.set_unusable_password()
        waiting.save()
        from core.models import TeamMembership

        TeamMembership.objects.create(user=waiting, team=self.team)
        page = self.client.get(
            reverse("dashboard:passwords", args=[self.project.id])
        ).content.decode()
        self.assertIn("1 student chose their own password and is left alone", page)

    def test_generating_leaves_a_chosen_password_alone(self):
        waiting = make_user("sample-wait", "Wanda", "Waiting")
        enroll(waiting, self.course, Enrollment.Role.STUDENT)
        waiting.set_unusable_password()
        waiting.save()
        from core.models import TeamMembership

        TeamMembership.objects.create(user=waiting, team=self.team)
        response = self.client.post(reverse("dashboard:passwords_generate", args=[self.project.id]))
        self.assertNotIn(b"sample-grace", response.content)
        self.assert_own_password_kept()


class AdminStillWorksTests(ChosenPasswordFixture):
    def test_a_site_admin_can_set_a_password_in_the_django_admin_and_it_must_be_changed(self):
        root = User.objects.create_superuser("root-dev", password="Root-pass-9", github_login="root-dev")
        client = Client()
        client.force_login(root)
        url = reverse("admin:auth_user_password_change", args=[self.grace.pk])
        response = client.post(
            url,
            {"usable_password": "true", "password1": TEMPORARY_PASSWORD, "password2": TEMPORARY_PASSWORD},
        )
        self.assertEqual(response.status_code, 302)
        stored = self.stored()
        self.assertTrue(stored.check_password(TEMPORARY_PASSWORD))
        self.assertIs(stored.must_change_password, True)
