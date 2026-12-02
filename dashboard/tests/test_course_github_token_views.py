"""Tests for US-59 (#177): a course's GitHub token page, and repo setup and summary generation
using the course's token.

The services and storage are tested in `core/tests/test_course_github_token.py`, which also
sets out the proposed contract. The side menu's link to this page waits for US-56 (#174) and
is tested with it. GitHub is mocked on PyGithub's own class, and the LLM is never called.
Every person and token is made up.

URLs are reversed per test rather than at module level, so each criterion passes or fails
on its own instead of the whole module failing on a single NoReverseMatch.
"""

import os
import re
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.urls import reverse
from github import BadCredentialsException

from core.models import Course, Enrollment, Project, Repo, Sprint, Team, TeamMembership
from core.tests.github_token_helpers import (
    NEEDS_TOKEN,
    OTHER_TOKEN,
    SERVER_TOKEN,
    TOKEN,
    GitHubMocks,
    github_error,
    not_found,
    token_settings,
)
from summaries.models import Summary

from .test_course_overview import enroll, make_user, overview_url, team_url
from .test_generate_summary import generate_url, page_messages, team_article

Role = Enrollment.Role
NOW = datetime(2026, 11, 2, 12, 0, tzinfo=ZoneInfo("America/New_York"))
GITHUB_TOKEN_DOCS = "docs.github.com"


def token_url(course_id):
    return reverse("dashboard:course_github_token", args=[course_id])


def set_url(course_id):
    return reverse("dashboard:course_github_token_set", args=[course_id])


def remove_url(course_id):
    return reverse("dashboard:course_github_token_remove", args=[course_id])


def repo_add_url(team_id):
    return reverse("dashboard:repo_add", args=[team_id])


def form_for(content, action):
    """The <form> tag and body that posts to `action`."""
    end = content.index(f'action="{action}"')
    start = content.rindex("<form", 0, end)
    return content[start : content.index("</form>", start)]


@token_settings()
class TokenPageFixture(GitHubMocks, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.other_course = Course.objects.create(name="CS 3240, Fall 2026")

        cls.instructor = make_user("sample-instructor", "Ida", "Instructor")
        cls.co_instructor = make_user("sample-co-instructor", "Cora", "Teacher")
        cls.ta = make_user("sample-ta", "Tara", "Assistant")
        cls.student = make_user("sample-sam", "Sam", "Student")
        cls.other_instructor = make_user("sample-other-instructor", "Otto", "Other")
        cls.instructor_enrollment = enroll(cls.instructor, cls.course, Role.INSTRUCTOR)
        enroll(cls.co_instructor, cls.course, Role.INSTRUCTOR)
        enroll(cls.ta, cls.course, Role.TA)
        enroll(cls.student, cls.course, Role.STUDENT)
        enroll(cls.other_instructor, cls.other_course, Role.INSTRUCTOR)
        # Teaches the other course too, so that course's token must stay separate.
        enroll(cls.instructor, cls.other_course, Role.INSTRUCTOR)

        cls.project = Project.objects.create(course=cls.course, name="Project One")
        cls.sprint = Sprint.objects.create(
            project=cls.project,
            name="Sprint 1",
            start_date=date(2026, 10, 19),
            end_date=date(2026, 11, 15),
        )
        cls.team = Team.objects.create(project=cls.project, name="Team Alpha")
        TeamMembership.objects.create(user=cls.student, team=cls.team)
        cls.repo = Repo.objects.create(
            team=cls.team, url="https://github.com/acme/team-1", full_name="acme/team-1"
        )
        cls.team_seven = Team.objects.create(project=cls.project, name="Team Seven")
        Repo.objects.create(
            team=cls.team_seven, url="https://github.com/acme/team-7", full_name="acme/team-7"
        )
        # A team still waiting for its repo.
        cls.new_team = Team.objects.create(project=cls.project, name="Team New")

        other_project = Project.objects.create(course=cls.other_course, name="Other Project")
        cls.other_team = Team.objects.create(project=other_project, name="Other Team")

    def setUp(self):
        self.start_github_mocks()
        self.patch("django.utils.timezone.now", return_value=NOW)
        self.generate = self.patch("summaries.services.generate_sprint_summary")
        env = mock.patch.dict(os.environ, {"GITHUB_TOKEN": SERVER_TOKEN})
        env.start()
        self.addCleanup(env.stop)
        self.client.force_login(self.instructor)

    def save(self, token=TOKEN, user=None, course=None, **kwargs):
        self.client.force_login(user or self.instructor)
        return self.client.post(
            set_url((course or self.course).id), {"token": token}, follow=True, **kwargs
        )

    def get_page(self, user=None, course=None):
        self.client.force_login(user or self.instructor)
        return self.client.get(token_url((course or self.course).id))

    def current_token(self, course=None):
        from core.tokens import github_token_for

        return github_token_for(course or self.course)

    def saved_quietly(self, token=TOKEN, course=None):
        """Save a token, then forget the GitHub calls that took."""
        self.save(token, course=course)
        self.assertEqual(self.current_token(course), token)
        self.token_spy.reset_mock()
        self.get_repo.reset_mock()
        self.get_user.reset_mock()


class TokenPageTests(TokenPageFixture):
    def test_instructors_get_the_page(self):
        response = self.get_page()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "GitHub token")

    def test_the_form_posts_a_password_field_with_csrf(self):
        content = self.get_page().content.decode()

        form = form_for(content, set_url(self.course.id))
        self.assertIn('method="post"', form)
        self.assertIn("csrfmiddlewaretoken", form)
        token_input = re.search(r'<input[^>]*name="token"[^>]*>', form).group()
        self.assertIn('type="password"', token_input)
        self.assertNotIn("value=", token_input)

    def test_the_page_explains_whose_token_it_must_be(self):
        response = self.get_page()

        self.assertRegex(response.content.decode(), r"(?i)can read the students'? repos")

    def test_the_page_links_to_githubs_instructions_for_a_read_only_token(self):
        content = self.get_page().content.decode()

        self.assertRegex(content, rf'href="https://{re.escape(GITHUB_TOKEN_DOCS)}/[^"]*token')
        self.assertRegex(content, r"(?i)read-only")

    def test_the_page_explains_fine_grained_tokens_for_an_organization(self):
        content = self.get_page().content.decode()

        self.assertRegex(content, r"(?i)fine-grained")
        self.assertRegex(content, r"(?i)resource owner")
        self.assertRegex(content, r"(?i)organization")
        self.assertRegex(content, r"(?i)approve")

    def test_a_course_with_no_token_says_so_and_offers_no_remove(self):
        content = self.get_page().content.decode()

        self.assertIn(NEEDS_TOKEN, content)
        self.assertNotIn(f'action="{remove_url(self.course.id)}"', content)

    def test_a_missing_course_is_404(self):
        self.client.force_login(self.instructor)

        response = self.client.get(token_url(999999))

        self.assertEqual(response.status_code, 404)


class SavingTests(TokenPageFixture):
    def test_saving_an_accepted_token_keeps_it_and_says_so(self):
        response = self.save()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.current_token(), TOKEN)
        self.assertRegex(page_messages(response), r"(?i)saved")
        self.assertIn(TOKEN, self.tokens_used())

    def test_after_saving_the_token_is_never_shown_again(self):
        response = self.save()

        self.assertNotContains(response, TOKEN)
        self.assertNotContains(self.get_page(), TOKEN)

    def test_the_page_shows_only_the_last_4_characters_who_set_it_and_when(self):
        self.save()

        content = self.get_page().content.decode()

        self.assertIn(TOKEN[-4:], content)
        self.assertNotIn(TOKEN[-8:], content)
        self.assertIn("Ida Instructor", content)
        self.assertIn("Nov 2, 2026", content)

    def test_a_rejected_token_is_not_saved_and_the_message_says_why(self):
        self.get_user.side_effect = BadCredentialsException(401, {"message": "Bad credentials"}, {})

        response = self.save()

        self.assertIsNone(self.current_token())
        self.assertRegex(page_messages(response), r"(?i)accept")
        self.assertNotContains(response, TOKEN)

    def test_a_blank_token_is_refused(self):
        response = self.save("   ")

        self.assertIsNone(self.current_token())
        self.assertTrue(page_messages(response))
        self.assertEqual(self.tokens_used(), [])

    def test_saving_lists_the_repos_the_token_cant_read(self):
        self.unreadable("acme/team-7")

        response = self.save()

        self.assertIn("Can read 1 of 2 repos. Can't read: acme/team-7", page_messages(response))
        self.assertEqual(self.current_token(), TOKEN)

    def test_when_every_repo_is_readable_nothing_is_listed_as_unreadable(self):
        self.unreadable()

        response = self.save()

        self.assertIn("2 of 2", page_messages(response))
        self.assertNotIn("Can't read", page_messages(response))

    def test_a_course_with_no_repos_says_nothing_about_repos(self):
        self.unreadable()
        course = Course.objects.create(name="CS 2100, Fall 2026")
        enroll(self.instructor, course, Role.INSTRUCTOR)

        response = self.save(course=course)

        self.assertNotIn("Can read", page_messages(response))
        self.get_repo.assert_not_called()


class ReplaceAndRemoveTests(TokenPageFixture):
    def test_another_instructor_can_replace_the_token_and_the_page_says_whose_it_is(self):
        self.saved_quietly(TOKEN)

        self.save(OTHER_TOKEN, user=self.co_instructor)
        # As Cora, since the header names whoever is signed in.
        content = self.get_page(user=self.co_instructor).content.decode()

        self.assertEqual(self.current_token(), OTHER_TOKEN)
        self.assertIn(OTHER_TOKEN[-4:], content)
        self.assertIn("Cora Teacher", content)
        self.assertNotIn("Ida Instructor", content)

    def test_the_remove_form_is_a_post_with_csrf(self):
        self.saved_quietly()

        form = form_for(self.get_page().content.decode(), remove_url(self.course.id))

        self.assertIn('method="post"', form)
        self.assertIn("csrfmiddlewaretoken", form)

    def test_removing_the_token(self):
        self.saved_quietly()

        response = self.client.post(remove_url(self.course.id), follow=True)

        self.assertIsNone(self.current_token())
        self.assertRegex(page_messages(response), r"(?i)removed")
        self.assertContains(self.get_page(), NEEDS_TOKEN)

    def test_the_token_stays_when_the_instructor_who_set_it_leaves(self):
        self.saved_quietly()

        self.instructor_enrollment.delete()
        content = self.get_page(user=self.co_instructor).content.decode()

        self.assertEqual(self.current_token(), TOKEN)
        self.assertIn("Ida Instructor", content)


class AccessTests(TokenPageFixture):
    def outsiders(self):
        return [self.ta, self.student, self.other_instructor]

    def test_only_the_courses_instructors_see_the_page(self):
        for user in self.outsiders():
            with self.subTest(user=user.username):
                self.assertEqual(self.get_page(user=user).status_code, 403)

    def test_only_the_courses_instructors_can_save(self):
        for user in self.outsiders():
            with self.subTest(user=user.username):
                self.client.force_login(user)

                response = self.client.post(set_url(self.course.id), {"token": TOKEN})

                self.assertEqual(response.status_code, 403)
                self.assertIsNone(self.current_token())
                self.assertEqual(self.tokens_used(), [])

    def test_only_the_courses_instructors_can_remove(self):
        self.saved_quietly()
        for user in self.outsiders():
            with self.subTest(user=user.username):
                self.client.force_login(user)

                response = self.client.post(remove_url(self.course.id))

                self.assertEqual(response.status_code, 403)
                self.assertEqual(self.current_token(), TOKEN)

    def test_logged_out_visitors_are_sent_to_log_in(self):
        self.client.logout()
        requests = [
            (self.client.get, token_url(self.course.id)),
            (self.client.post, set_url(self.course.id)),
            (self.client.post, remove_url(self.course.id)),
        ]
        for send, url in requests:
            with self.subTest(url=url):
                response = send(url)

                self.assertRedirects(
                    response, f"{reverse('login')}?next={url}", fetch_redirect_response=False
                )
        self.assertIsNone(self.current_token())

    def test_changes_are_posts_only(self):
        for url in [set_url(self.course.id), remove_url(self.course.id)]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)

    def test_changes_without_a_csrf_token_are_rejected(self):
        self.saved_quietly()
        self.client = self.client_class(enforce_csrf_checks=True)
        self.client.force_login(self.instructor)

        saved = self.client.post(set_url(self.course.id), {"token": OTHER_TOKEN})
        removed = self.client.post(remove_url(self.course.id))

        self.assertEqual(saved.status_code, 403)
        self.assertEqual(removed.status_code, 403)
        self.assertEqual(self.current_token(), TOKEN)

    def test_an_instructor_of_two_courses_sets_each_courses_token_separately(self):
        self.save(TOKEN, course=self.course)
        self.save(OTHER_TOKEN, course=self.other_course)

        self.assertEqual(self.current_token(self.course), TOKEN)
        self.assertEqual(self.current_token(self.other_course), OTHER_TOKEN)
        self.assertNotContains(self.get_page(course=self.other_course), TOKEN[-4:])


class RepoSetupTests(TokenPageFixture):
    def add_repo(self, team=None, user=None, url="https://github.com/acme/team-new"):
        self.client.force_login(user or self.instructor)
        return self.client.post(repo_add_url((team or self.new_team).id), {"url": url}, follow=True)

    def test_a_course_with_no_token_cant_add_repos(self):
        response = self.add_repo()

        self.assertIn(NEEDS_TOKEN, page_messages(response))
        self.assertFalse(Repo.objects.filter(team=self.new_team).exists())
        self.get_repo.assert_not_called()

    def test_the_team_page_says_the_course_needs_a_token_and_links_to_its_page(self):
        content = self.client.get(team_url(self.new_team.id)).content.decode()

        self.assertIn(NEEDS_TOKEN, content)
        self.assertIn(f'href="{token_url(self.course.id)}"', content)

    def test_a_repo_is_checked_with_the_courses_token_only(self):
        self.saved_quietly()

        self.add_repo()

        self.assertTrue(Repo.objects.filter(team=self.new_team, full_name="acme/team-new").exists())
        self.assertEqual(set(self.tokens_used()), {TOKEN})

    def test_an_unreadable_repo_names_it_and_asks_for_the_tokens_account_to_have_access(self):
        self.saved_quietly()
        self.get_repo.side_effect = not_found()

        response = self.add_repo()
        message = page_messages(response)

        self.assertIn("acme/team-new", message)
        self.assertRegex(message, r"(?i)access")
        self.assertNotIn("GITHUB_TOKEN", message)
        self.assertFalse(Repo.objects.filter(team=self.new_team).exists())

    def test_another_courses_token_is_not_used(self):
        self.saved_quietly(OTHER_TOKEN, course=self.other_course)

        response = self.add_repo(team=self.new_team)

        self.assertIn(NEEDS_TOKEN, page_messages(response))
        self.assertNotIn(OTHER_TOKEN, self.tokens_used())

    def test_with_the_server_fallback_on_github_token_is_used(self):
        with token_settings(allow_server_token=True):
            self.add_repo()

        self.assertEqual(set(self.tokens_used()), {SERVER_TOKEN})
        self.assertTrue(Repo.objects.filter(team=self.new_team).exists())


class GenerationTests(TokenPageFixture):
    def generate_as(self, user):
        self.client.force_login(user)
        return self.client.post(
            generate_url(self.team.id), {"sprint": str(self.sprint.id)}, follow=True
        )

    def overview_as(self, user):
        self.client.force_login(user)
        return self.client.get(overview_url(self.course.id)).content.decode()

    def test_a_course_with_no_token_cant_generate(self):
        response = self.generate_as(self.instructor)

        self.assertIn(NEEDS_TOKEN, page_messages(response))
        self.get_repo.assert_not_called()
        self.generate.assert_not_called()
        self.assertFalse(Summary.objects.filter(team=self.team).exists())

    def test_tas_are_told_to_ask_an_instructor(self):
        response = self.generate_as(self.ta)

        self.assertIn(NEEDS_TOKEN, page_messages(response))
        self.assertRegex(page_messages(response), r"(?i)ask an instructor")
        self.generate.assert_not_called()

    def test_the_overview_links_instructors_to_the_token_page(self):
        content = self.overview_as(self.instructor)

        self.assertIn(NEEDS_TOKEN, content)
        self.assertIn(f'href="{token_url(self.course.id)}"', content)

    def test_the_overview_tells_tas_to_ask_an_instructor_without_a_link(self):
        content = self.overview_as(self.ta)

        self.assertIn(NEEDS_TOKEN, content)
        self.assertRegex(content, r"(?i)ask an instructor")
        self.assertNotIn(f'href="{token_url(self.course.id)}"', content)

    def test_the_overview_offers_generate_once_the_course_has_a_token(self):
        self.saved_quietly()

        content = self.overview_as(self.instructor)

        self.assertNotIn(NEEDS_TOKEN, content)
        self.assertIn("Generate summaries", team_article(content, "Team Alpha"))

    def test_generation_reads_github_with_the_courses_token_only(self):
        self.saved_quietly()
        self.get_repo.side_effect = not_found()

        self.generate_as(self.instructor)

        self.assertEqual(set(self.tokens_used()), {TOKEN})

    def test_an_unreadable_repo_names_it_and_asks_for_the_tokens_account_to_have_access(self):
        self.saved_quietly()
        for failure in [not_found(), github_error(403)]:
            with self.subTest(status=failure.status):
                self.get_repo.side_effect = failure

                message = page_messages(self.generate_as(self.instructor))

                self.assertIn("acme/team-1", message)
                self.assertRegex(message, r"(?i)account")
                self.assertRegex(message, r"(?i)access")
                self.assertNotIn("GITHUB_TOKEN", message)
                self.generate.assert_not_called()

    def test_another_courses_token_is_never_used(self):
        self.saved_quietly(OTHER_TOKEN, course=self.other_course)

        response = self.generate_as(self.instructor)

        self.assertIn(NEEDS_TOKEN, page_messages(response))
        self.assertNotIn(OTHER_TOKEN, self.tokens_used())
