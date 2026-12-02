"""Tests for US-59 (#177): ingest reads a repo with its own course's GitHub token.

`ingest(repo, week_start, week_end)` keeps its signature and finds the token from
`repo.team.project.course`. GitHub is mocked; which token was used is read from a spy on
`github.Auth.Token`. Tokens are saved through `core.services.set_course_github_token`, the
contract proposed in `core/tests/test_course_github_token.py`.
"""

import os
from datetime import date
from unittest import mock

from django.test import TestCase
from github import BadCredentialsException

from core.models import Course, Enrollment, Project, Repo, Team
from core.tests.github_token_helpers import (
    NEEDS_TOKEN,
    OTHER_TOKEN,
    SERVER_TOKEN,
    TOKEN,
    GitHubMocks,
    captured_logs,
    github_error,
    logged_text,
    not_found,
    token_settings,
)
from dashboard.tests.test_course_overview import enroll, make_user
from ingest import services as ingest_services

Role = Enrollment.Role
FIRST_DAY = date(2026, 10, 19)
LAST_DAY = date(2026, 11, 1)


@token_settings()
class IngestTokenFixture(GitHubMocks, TestCase):
    @classmethod
    def setUpTestData(cls):
        # The same instructor teaches both courses, and each course has its own token.
        cls.instructor = make_user("sample-instructor", "Ida", "Instructor")
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.other_course = Course.objects.create(name="CS 3240, Fall 2026")
        cls.repo = cls.make_repo(cls.course, "acme/team-1")
        cls.other_repo = cls.make_repo(cls.other_course, "acme/elsewhere")
        for course in [cls.course, cls.other_course]:
            enroll(cls.instructor, course, Role.INSTRUCTOR)

    @staticmethod
    def make_repo(course, full_name):
        project = Project.objects.create(course=course, name="Project One")
        team = Team.objects.create(project=project, name="Team Alpha")
        return Repo.objects.create(team=team, url=f"https://github.com/{full_name}", full_name=full_name)

    def setUp(self):
        self.start_github_mocks()
        env = mock.patch.dict(os.environ, {"GITHUB_TOKEN": SERVER_TOKEN})
        env.start()
        self.addCleanup(env.stop)

    def set_token(self, course, token):
        from core.services import set_course_github_token

        set_course_github_token(course, token, self.instructor)
        self.token_spy.reset_mock()
        self.get_repo.reset_mock()

    def fetch(self, repo=None):
        """Fetch with GitHub answering 404, which stops fetch right after it picks its token."""
        self.get_repo.side_effect = not_found()
        with self.assertRaises(ingest_services.IngestError) as raised:
            ingest_services.fetch(repo or self.repo, FIRST_DAY, LAST_DAY)
        return raised.exception


class WhichTokenTests(IngestTokenFixture):
    def test_ingest_keeps_its_signature(self):
        import inspect

        self.assertEqual(
            list(inspect.signature(ingest_services.ingest).parameters),
            ["repo", "week_start", "week_end"],
        )

    def test_a_repo_is_read_with_its_courses_token_only(self):
        self.set_token(self.course, TOKEN)

        self.fetch()

        self.assertEqual(set(self.tokens_used()), {TOKEN})

    def test_one_courses_token_is_never_used_for_another_courses_repo(self):
        self.set_token(self.course, TOKEN)
        self.set_token(self.other_course, OTHER_TOKEN)

        self.fetch(self.other_repo)

        self.assertEqual(set(self.tokens_used()), {OTHER_TOKEN})

    def test_a_course_with_no_token_never_borrows_another_courses(self):
        self.set_token(self.course, TOKEN)

        error = self.fetch(self.other_repo)

        self.assertNotIn(TOKEN, self.tokens_used())
        self.assertIn(NEEDS_TOKEN, str(error))

    def test_ingest_uses_the_courses_token_too(self):
        self.set_token(self.course, TOKEN)
        self.get_repo.side_effect = not_found()

        with self.assertRaises(ingest_services.IngestError):
            ingest_services.ingest(self.repo, FIRST_DAY, LAST_DAY)

        self.assertEqual(set(self.tokens_used()), {TOKEN})


class NoTokenTests(IngestTokenFixture):
    def test_a_course_with_no_token_is_refused_without_calling_github(self):
        with self.assertRaises(ingest_services.BadTokenError) as raised:
            ingest_services.fetch(self.repo, FIRST_DAY, LAST_DAY)

        self.assertIn(NEEDS_TOKEN, str(raised.exception))
        self.assertEqual(self.tokens_used(), [])
        self.get_repo.assert_not_called()

    def test_github_token_is_not_used_while_the_fallback_is_off(self):
        with self.assertRaises(ingest_services.BadTokenError):
            ingest_services.fetch(self.repo, FIRST_DAY, LAST_DAY)

        self.assertNotIn(SERVER_TOKEN, self.tokens_used())

    def test_with_the_fallback_on_a_course_with_no_token_uses_github_token(self):
        with token_settings(allow_server_token=True):
            self.fetch()

        self.assertEqual(set(self.tokens_used()), {SERVER_TOKEN})

    def test_with_the_fallback_on_a_course_with_a_token_still_uses_its_own(self):
        self.set_token(self.course, TOKEN)

        with token_settings(allow_server_token=True):
            self.fetch()

        self.assertEqual(set(self.tokens_used()), {TOKEN})


class ErrorMessageTests(IngestTokenFixture):
    def setUp(self):
        super().setUp()
        self.set_token(self.course, TOKEN)

    def error_for(self, failure):
        self.get_repo.side_effect = failure
        with self.assertRaises(ingest_services.IngestError) as raised:
            ingest_services.fetch(self.repo, FIRST_DAY, LAST_DAY)
        return raised.exception

    def test_an_unreadable_repo_is_named_and_needs_the_tokens_account_to_have_access(self):
        for failure in [not_found(), github_error(403)]:
            with self.subTest(status=failure.status):
                message = str(self.error_for(failure))

                self.assertIn("acme/team-1", message)
                self.assertRegex(message, r"(?i)account")
                self.assertRegex(message, r"(?i)access")
                self.assertNotIn("GITHUB_TOKEN", message)

    def test_a_rejected_course_token_says_so_without_naming_github_token(self):
        message = str(
            self.error_for(BadCredentialsException(401, {"message": "Bad credentials"}, {}))
        )

        self.assertRegex(message, r"(?i)course's GitHub token")
        self.assertNotIn("GITHUB_TOKEN", message)

    def test_no_message_or_traceback_holds_the_token(self):
        failure = BadCredentialsException(401, {"message": f"Bad credentials {TOKEN}"}, {})

        with captured_logs() as records:
            error = self.error_for(failure)

        self.assertNotIn(TOKEN, str(error))
        self.assertIsNone(error.__cause__)
        self.assertTrue(error.__suppress_context__)
        self.assertNotIn(TOKEN, logged_text(records))
