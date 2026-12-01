"""Tests for US-59 (#177): an instructor gives their course its own GitHub token.

These cover the services and storage. The page is tested in
`dashboard/tests/test_course_github_token_views.py`, and ingest's use of the token in
`ingest/tests/test_course_github_token.py`.

Proposed contract (core/, so agree on it in #177 before implementing):
- `core.models.CourseSettings`: one per course (`course`, a one-to-one with
  `related_name="settings"`), holding the token encrypted with Fernet, its last 4 characters
  (`github_token_last4`), `github_token_set_by` and `github_token_set_at`.
- `core.tokens.github_token_for(course) -> str | None`: the course's token, or `GITHUB_TOKEN`
  when the course has none and `STRIVE_ALLOW_SERVER_GITHUB_TOKEN` is on, or None.
- `core.services.set_course_github_token(course, token, user)`: checks GitHub accepts the
  token, saves it, and returns which of the course's repos it can read (`readable` and
  `unreadable`, lists of `Repo.full_name`). Raises `ProjectSetupError` if it isn't saved.
- `core.services.remove_course_github_token(course)`.
- Settings `STRIVE_ENCRYPTION_KEY` and `STRIVE_ALLOW_SERVER_GITHUB_TOKEN`, from the
  environment, with the fallback off by default.

Every person and token is made up.
"""

import os
import runpy
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import requests
from cryptography.fernet import Fernet
from django.test import SimpleTestCase, TestCase, override_settings
from github import BadCredentialsException, RateLimitExceededException

from core.models import Course, Enrollment, Project, Repo, Team
from dashboard.tests.test_course_overview import enroll, make_user

from .github_token_helpers import (
    OTHER_TOKEN,
    SERVER_TOKEN,
    TOKEN,
    GitHubMocks,
    captured_logs,
    database_holds,
    github_error,
    logged_text,
    token_settings,
)

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 2, 12, 0, tzinfo=ZoneInfo("America/New_York"))
Role = Enrollment.Role


def services():
    # Reached through a function, so each test fails on its own until the code exists.
    from core import services

    return services


def github_token_for(course):
    from core.tokens import github_token_for

    return github_token_for(course)


def course_settings(course):
    from core.models import CourseSettings

    return CourseSettings.objects.filter(course=course).first()


@token_settings()
class CourseTokenFixture(GitHubMocks, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(name="CS 4501, Fall 2026")
        cls.other_course = Course.objects.create(name="CS 3240, Fall 2026")
        cls.instructor = make_user("sample-instructor", "Ida", "Instructor")
        cls.co_instructor = make_user("sample-co-instructor", "Cora", "Teacher")
        cls.instructor_enrollment = enroll(cls.instructor, cls.course, Role.INSTRUCTOR)
        enroll(cls.co_instructor, cls.course, Role.INSTRUCTOR)
        enroll(cls.instructor, cls.other_course, Role.INSTRUCTOR)

        # Repos in two of the course's projects, and one in another course.
        cls.project = Project.objects.create(course=cls.course, name="Project One")
        cls.later_project = Project.objects.create(course=cls.course, name="Project Two")
        for project, team_name, full_name in [
            (cls.project, "Team 1", "acme/team-1"),
            (cls.project, "Team 7", "acme/team-7"),
            (cls.later_project, "Team 9", "acme/team-9"),
        ]:
            team = Team.objects.create(project=project, name=team_name)
            Repo.objects.create(team=team, url=f"https://github.com/{full_name}", full_name=full_name)
        other_project = Project.objects.create(course=cls.other_course, name="Other Project")
        other_team = Team.objects.create(project=other_project, name="Other Team")
        Repo.objects.create(
            team=other_team, url="https://github.com/acme/elsewhere", full_name="acme/elsewhere"
        )

    def setUp(self):
        self.start_github_mocks()
        self.patch("django.utils.timezone.now", return_value=NOW)
        env = mock.patch.dict(os.environ, {"GITHUB_TOKEN": SERVER_TOKEN})
        env.start()
        self.addCleanup(env.stop)

    def set_token(self, token=TOKEN, user=None, course=None):
        return services().set_course_github_token(
            course or self.course, token, user or self.instructor
        )


class SettingTheTokenTests(CourseTokenFixture):
    def test_a_course_starts_with_no_token(self):
        self.assertIsNone(github_token_for(self.course))

    def test_saving_checks_the_token_with_github_using_that_token(self):
        self.set_token()

        self.get_user.assert_called()
        self.assertIn(TOKEN, self.tokens_used())
        self.assertNotIn(SERVER_TOKEN, self.tokens_used())

    def test_an_accepted_token_is_saved_for_the_course(self):
        self.set_token()

        self.assertEqual(github_token_for(self.course), TOKEN)

    def test_pasted_whitespace_is_stripped(self):
        self.set_token(f"  {TOKEN}\n")

        self.assertEqual(github_token_for(self.course), TOKEN)

    def test_a_blank_token_is_refused_without_calling_github(self):
        for blank in ["", "   "]:
            with self.subTest(token=repr(blank)):
                with self.assertRaises(services().ProjectSetupError):
                    self.set_token(blank)

                self.assertEqual(self.tokens_used(), [])
                self.assertIsNone(github_token_for(self.course))

    def test_saving_records_who_set_it_when_and_its_last_four_characters(self):
        self.set_token()

        saved = course_settings(self.course)
        self.assertEqual(saved.github_token_set_by, self.instructor)
        self.assertEqual(saved.github_token_set_at, NOW)
        self.assertEqual(saved.github_token_last4, TOKEN[-4:])

    def test_one_course_has_at_most_one_settings_row(self):
        from core.models import CourseSettings

        self.set_token()
        self.set_token(OTHER_TOKEN)

        self.assertEqual(CourseSettings.objects.filter(course=self.course).count(), 1)


class RejectedTokenTests(CourseTokenFixture):
    def assert_refused(self, failure, says):
        self.get_user.side_effect = failure

        with self.assertRaises(services().ProjectSetupError) as raised:
            self.set_token()

        self.assertIn(says, str(raised.exception).lower())
        self.assertNotIn(TOKEN, str(raised.exception))
        self.assertIsNone(github_token_for(self.course))
        self.assertIsNone(course_settings(self.course))
        return raised.exception

    def test_a_token_github_rejects_is_not_saved_and_the_message_says_why(self):
        self.assert_refused(BadCredentialsException(401, {"message": "Bad credentials"}, {}), "accept")

    def test_a_rejected_token_leaves_the_previous_token_in_place(self):
        self.set_token()
        self.get_user.side_effect = BadCredentialsException(401, {"message": "Bad credentials"}, {})

        with self.assertRaises(services().ProjectSetupError):
            self.set_token(OTHER_TOKEN, user=self.co_instructor)

        self.assertEqual(github_token_for(self.course), TOKEN)
        self.assertEqual(course_settings(self.course).github_token_set_by, self.instructor)

    def test_a_rate_limit_is_not_saved_and_says_so(self):
        self.assert_refused(
            RateLimitExceededException(403, {"message": "API rate limit exceeded"}, {}),
            "rate limit",
        )

    def test_no_network_is_not_saved_and_says_so(self):
        self.assert_refused(requests.ConnectionError("no network"), "reach github")

    def test_any_other_github_error_is_not_saved(self):
        self.assert_refused(github_error(500), "github")

    def test_githubs_own_error_is_kept_out_of_the_traceback(self):
        error = self.assert_refused(
            BadCredentialsException(401, {"message": f"Bad credentials {TOKEN}"}, {}), "accept"
        )

        self.assertIsNone(error.__cause__)
        self.assertTrue(error.__suppress_context__)


class RepoAccessTests(CourseTokenFixture):
    def test_saving_lists_which_of_the_courses_repos_the_token_can_read(self):
        self.unreadable("acme/team-7")

        access = self.set_token()

        self.assertEqual(sorted(access.readable), ["acme/team-1", "acme/team-9"])
        self.assertEqual(list(access.unreadable), ["acme/team-7"])

    def test_a_403_counts_as_cant_read(self):
        def get_repo(full_name, *args, **kwargs):
            if full_name == "acme/team-9":
                raise github_error(403)
            return mock.Mock(full_name=full_name)

        self.get_repo.side_effect = get_repo

        access = self.set_token()

        self.assertEqual(list(access.unreadable), ["acme/team-9"])

    def test_the_token_is_saved_even_when_it_cant_read_some_repos(self):
        self.unreadable("acme/team-1", "acme/team-7", "acme/team-9")

        access = self.set_token()

        self.assertEqual(access.readable, [])
        self.assertEqual(github_token_for(self.course), TOKEN)

    def test_other_courses_repos_are_not_checked(self):
        self.unreadable()

        access = self.set_token()

        checked = [call.args[0] for call in self.get_repo.call_args_list]
        self.assertNotIn("acme/elsewhere", checked)
        self.assertNotIn("acme/elsewhere", [*access.readable, *access.unreadable])

    def test_a_course_with_no_repos_checks_none(self):
        self.unreadable()
        course = Course.objects.create(name="CS 2100, Fall 2026")
        enroll(self.instructor, course, Role.INSTRUCTOR)

        access = self.set_token(course=course)

        self.get_repo.assert_not_called()
        self.assertEqual([*access.readable, *access.unreadable], [])


class StorageTests(CourseTokenFixture):
    def test_the_token_is_encrypted_at_rest(self):
        self.set_token()

        self.assertTrue(database_holds("acme/team-7"))  # The scan does find stored text.
        self.assertFalse(database_holds(TOKEN))
        # Not just the prefix trimmed off: no long piece of it is stored either.
        self.assertFalse(database_holds(TOKEN[11:-4]))

    def test_the_token_is_never_logged(self):
        with captured_logs() as records:
            self.set_token()
            self.get_user.side_effect = BadCredentialsException(401, {"message": "Bad credentials"}, {})
            with self.assertRaises(services().ProjectSetupError):
                self.set_token(OTHER_TOKEN)

        self.assertNotIn(TOKEN, logged_text(records))
        self.assertNotIn(OTHER_TOKEN, logged_text(records))

    def test_each_course_keeps_its_own_token(self):
        self.set_token(TOKEN, course=self.course)
        self.set_token(OTHER_TOKEN, course=self.other_course)

        self.assertEqual(github_token_for(self.course), TOKEN)
        self.assertEqual(github_token_for(self.other_course), OTHER_TOKEN)


class ReplaceAndRemoveTests(CourseTokenFixture):
    def test_the_last_token_saved_is_the_one_used(self):
        self.set_token(TOKEN, user=self.instructor)
        self.set_token(OTHER_TOKEN, user=self.co_instructor)

        saved = course_settings(self.course)
        self.assertEqual(github_token_for(self.course), OTHER_TOKEN)
        self.assertEqual(saved.github_token_set_by, self.co_instructor)
        self.assertEqual(saved.github_token_last4, OTHER_TOKEN[-4:])

    def test_removing_the_token_leaves_the_course_with_none(self):
        self.set_token()

        services().remove_course_github_token(self.course)

        self.assertIsNone(github_token_for(self.course))
        saved = course_settings(self.course)
        self.assertTrue(saved is None or not saved.github_token_last4)

    def test_removing_one_courses_token_keeps_the_others(self):
        self.set_token(TOKEN, course=self.course)
        self.set_token(OTHER_TOKEN, course=self.other_course)

        services().remove_course_github_token(self.course)

        self.assertEqual(github_token_for(self.other_course), OTHER_TOKEN)

    def test_removing_when_there_is_no_token_is_harmless(self):
        services().remove_course_github_token(self.course)

        self.assertIsNone(github_token_for(self.course))

    def test_the_token_stays_when_the_instructor_who_set_it_leaves_the_course(self):
        self.set_token(user=self.instructor)

        self.instructor_enrollment.delete()

        self.assertEqual(github_token_for(self.course), TOKEN)
        self.assertEqual(course_settings(self.course).github_token_set_by, self.instructor)


class ServerTokenFallbackTests(CourseTokenFixture):
    def test_with_the_fallback_off_a_course_with_no_token_has_none(self):
        self.assertIsNone(github_token_for(self.course))

    def test_with_the_fallback_on_a_course_with_no_token_uses_github_token(self):
        with token_settings(allow_server_token=True):
            self.assertEqual(github_token_for(self.course), SERVER_TOKEN)

    def test_with_the_fallback_on_a_course_with_a_token_uses_its_own(self):
        self.set_token()

        with token_settings(allow_server_token=True):
            self.assertEqual(github_token_for(self.course), TOKEN)

    def test_with_the_fallback_on_but_no_github_token_there_is_none(self):
        with token_settings(allow_server_token=True), mock.patch.dict(os.environ):
            del os.environ["GITHUB_TOKEN"]

            self.assertIsNone(github_token_for(self.course))


class SettingsTests(SimpleTestCase):
    """The settings come from the environment, read when settings.py loads."""

    def load_settings(self, **environment):
        base = {"DJANGO_DEBUG": "1"}
        with mock.patch.dict(os.environ, {**base, **environment}, clear=True):
            return runpy.run_path(str(ROOT / "strive" / "settings.py"))

    def test_the_server_token_fallback_is_off_by_default(self):
        self.assertIs(self.load_settings()["STRIVE_ALLOW_SERVER_GITHUB_TOKEN"], False)

    def test_the_server_token_fallback_turns_on_with_1(self):
        loaded = self.load_settings(STRIVE_ALLOW_SERVER_GITHUB_TOKEN="1")

        self.assertIs(loaded["STRIVE_ALLOW_SERVER_GITHUB_TOKEN"], True)

    def test_other_values_leave_the_fallback_off(self):
        for value in ["0", "", "no"]:
            with self.subTest(value=value):
                loaded = self.load_settings(STRIVE_ALLOW_SERVER_GITHUB_TOKEN=value)

                self.assertIs(loaded["STRIVE_ALLOW_SERVER_GITHUB_TOKEN"], False)

    def test_the_encryption_key_comes_from_the_environment(self):
        loaded = self.load_settings(STRIVE_ENCRYPTION_KEY="sample-key")

        self.assertEqual(loaded["STRIVE_ENCRYPTION_KEY"], "sample-key")


class DocumentationTests(SimpleTestCase):
    def test_env_example_documents_both_new_variables_with_placeholders(self):
        text = (ROOT / ".env.example").read_text()

        self.assertIn("STRIVE_ENCRYPTION_KEY=", text)
        self.assertIn("STRIVE_ALLOW_SERVER_GITHUB_TOKEN", text)
        # Off unless a developer turns it on.
        self.assertNotRegex(text, r"(?m)^STRIVE_ALLOW_SERVER_GITHUB_TOKEN=1")

    def test_readme_documents_the_course_token_and_the_fallback(self):
        readme = (ROOT / "README.md").read_text()

        self.assertIn("STRIVE_ALLOW_SERVER_GITHUB_TOKEN", readme)
        self.assertIn("STRIVE_ENCRYPTION_KEY", readme)
        self.assertRegex(readme, r"(?i)GitHub token page")

    def test_claude_md_records_the_new_model(self):
        text = (ROOT / "CLAUDE.md").read_text()

        self.assertIn("CourseSettings", text)


class UncheckedRepoTests(CourseTokenFixture):
    def fail_on(self, full_name, failure):
        def get_repo(name, *args, **kwargs):
            if name == full_name:
                raise failure
            return mock.Mock(full_name=name)

        self.get_repo.side_effect = get_repo

    def test_a_rate_limit_or_lost_network_partway_leaves_the_rest_unchecked(self):
        failures = [
            RateLimitExceededException(403, {"message": "API rate limit exceeded"}, {}),
            requests.ConnectionError("no network"),
        ]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                self.fail_on("acme/team-7", failure)

                access = self.set_token()

                self.assertEqual(access.readable, ["acme/team-1"])
                self.assertEqual(access.unchecked, ["acme/team-7", "acme/team-9"])
                self.assertIn("Can read 1 of 3 repos.", access.summary)
                self.assertIn("Couldn't check", access.summary)
                self.assertEqual(github_token_for(self.course), TOKEN)

    def test_any_other_error_leaves_only_that_repo_unchecked(self):
        self.fail_on("acme/team-7", github_error(500))

        access = self.set_token()

        self.assertEqual(access.readable, ["acme/team-1", "acme/team-9"])
        self.assertEqual(access.unchecked, ["acme/team-7"])

    def test_one_repo_is_called_a_repo(self):
        self.unreadable()
        Repo.objects.exclude(full_name="acme/team-1").filter(team__project__course=self.course).delete()

        self.assertEqual(self.set_token().summary, "Can read 1 of 1 repo.")


class EncryptionKeyTests(CourseTokenFixture):
    def test_without_a_key_a_token_is_refused_before_calling_github(self):
        with override_settings(STRIVE_ENCRYPTION_KEY=""):
            with self.assertRaises(services().ProjectSetupError) as raised:
                self.set_token()

        self.assertIn("STRIVE_ENCRYPTION_KEY", str(raised.exception))
        self.assertEqual(self.tokens_used(), [])

    def test_an_invalid_key_is_refused_the_same_way(self):
        with override_settings(STRIVE_ENCRYPTION_KEY="not-a-fernet-key"):
            with self.assertRaises(services().ProjectSetupError):
                self.set_token()

    def test_a_token_saved_under_another_key_reads_as_no_token(self):
        self.set_token()

        with override_settings(STRIVE_ENCRYPTION_KEY=Fernet.generate_key().decode()):
            self.assertIsNone(github_token_for(self.course))


class RepoSetupMessageTests(CourseTokenFixture):
    def test_when_github_wont_name_the_account_the_message_still_asks_for_access(self):
        self.set_token()
        team = Team.objects.create(project=self.project, name="Team New")
        self.get_repo.side_effect = github_error(404)
        self.get_user.side_effect = requests.ConnectionError("no network")

        with self.assertRaises(services().ProjectSetupError) as raised:
            services().add_repo(team, "https://github.com/acme/team-new")

        message = str(raised.exception)
        self.assertIn("acme/team-new", message)
        self.assertIn("course's GitHub token", message)
        self.assertIn("access", message)
        self.assertNotIn("GITHUB_TOKEN", message)
