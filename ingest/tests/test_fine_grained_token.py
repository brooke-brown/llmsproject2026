"""Tests for T-26 (#165): reading repos with a fine-grained, read-only GitHub token.

A fine-grained token missing one of the permissions ingest needs gets a 403 on the first
request that needs it, partway through the run. These fake that response, so nothing here
touches the network. The docs tests check the README and .env.example for what the issue
asks them to say.
"""

import re
import traceback
from pathlib import Path

from django.test import SimpleTestCase

from ingest import services
from ingest.tests.test_failed_refresh import (
    BAD_CREDENTIALS,
    NO_ACCESS,
    NOT_AUTHENTICATED,
    FailedRefreshTestCase,
    github_error,
    raises,
)
from ingest.tests.test_ingest_commits import FULL_NAME, FakeGitHubRepo

ROOT = Path(__file__).resolve().parents[2]
PERMISSIONS = ("Metadata", "Contents", "Pull requests", "Issues")
# The shape of a real fine-grained token, though not a working one.
FINE_GRAINED_TOKEN = "github_pat_11SAMPLE0000000000000000_sampleSampleSampleSampleSampleSample00"

# The request that needs each permission, after get_repo, which only needs Metadata.
REQUESTS_BY_PERMISSION = {
    "Contents": ("get_branches", "get_commits"),
    "Pull requests": ("get_pulls",),
    "Issues": ("get_issues",),
}


class MissingPermissionTests(FailedRefreshTestCase):
    def attempt_without(self, method, token=FINE_GRAINED_TOKEN):
        # One branch, so the commits on it are listed.
        github_repo = FakeGitHubRepo({"main": []})
        setattr(github_repo, method, raises(github_error(*NO_ACCESS, echoing=token)))
        return self.attempt(github_repo, token=token)

    def every_missing_permission(self):
        for permission, methods in REQUESTS_BY_PERMISSION.items():
            for method in methods:
                yield permission, method

    def test_a_missing_permission_is_reported_as_a_bad_token(self):
        for permission, method in self.every_missing_permission():
            with self.subTest(permission=permission, request=method):
                self.assertIsInstance(self.attempt_without(method), services.BadTokenError)

    def test_the_message_names_the_repo_and_every_permission_needed(self):
        for permission, method in self.every_missing_permission():
            with self.subTest(permission=permission, request=method):
                message = str(self.attempt_without(method))
                self.assertIn("GITHUB_TOKEN", message)
                self.assertIn(FULL_NAME, message)
                for needed in PERMISSIONS:
                    self.assertIn(needed, message)
                self.assertIn("read-only", message)

    def test_a_rejected_token_is_not_told_to_add_permissions(self):
        # A 401 means the token itself is invalid, expired or revoked, which no permission fixes.
        for response in (BAD_CREDENTIALS, NOT_AUTHENTICATED):
            with self.subTest(response=response):
                error = self.attempt(get_repo_error=github_error(*response))
                self.assertIsInstance(error, services.BadTokenError)
                self.assertIn("GITHUB_TOKEN", str(error))
                self.assertIn(FULL_NAME, str(error))
                for permission in PERMISSIONS:
                    self.assertNotIn(permission, str(error))

    def test_a_repo_outside_the_tokens_access_is_reported_as_missing(self):
        # A fine-grained token can't see a private repo outside its repository access.
        error = self.attempt(get_repo_error=github_error(404, "Not Found"))
        self.assertIsInstance(error, services.RepoNotFoundError)
        self.assertIn("GITHUB_TOKEN can read it", str(error))

    def test_a_fine_grained_token_never_reaches_the_error(self):
        for permission, method in self.every_missing_permission():
            with self.subTest(permission=permission, request=method):
                error = self.attempt_without(method)
                for text in (
                    str(error),
                    repr(vars(error)),
                    "".join(traceback.format_exception(error)),
                ):
                    self.assertNotIn(FINE_GRAINED_TOKEN, text)


def section(text, heading):
    """The text under a Markdown heading, up to the next heading of the same level or higher."""
    level = len(heading) - len(heading.lstrip("#"))
    match = re.search(rf"(?ms)^{re.escape(heading)}\n(.*?)(?=^#{{1,{level}}} |\Z)", text)
    if match is None:
        raise AssertionError(f"No {heading!r} section.")
    return match.group(1)


class TokenDocsTests(SimpleTestCase):
    def setUp(self):
        self.readme = (ROOT / "README.md").read_text()
        self.env_example = (ROOT / ".env.example").read_text()
        self.token_section = section(self.readme, "### GitHub token")

    def assert_asks_for_a_fine_grained_read_only_token(self, text):
        self.assertIn("fine-grained", text)
        self.assertIn("read-only", text)
        for permission in PERMISSIONS:
            self.assertIn(permission, text)

    def test_the_readme_asks_for_a_fine_grained_read_only_token(self):
        self.assert_asks_for_a_fine_grained_read_only_token(self.token_section)

    def test_env_example_asks_for_a_fine_grained_read_only_token(self):
        comments = "\n".join(
            line for line in self.env_example.splitlines() if line.startswith("#")
        )
        self.assert_asks_for_a_fine_grained_read_only_token(comments)

    def test_env_example_keeps_a_placeholder_token(self):
        self.assertIn("GITHUB_TOKEN=replace-me", self.env_example.splitlines())

    def test_env_example_keeps_the_smoke_test_hint(self):
        self.assertIn("# STRIVE_SMOKE=1", self.env_example.splitlines())

    def test_the_readme_says_to_keep_team_repos_under_one_owner(self):
        self.assertIn("one owner", self.token_section)
        self.assertIn("organization", self.token_section)
        self.assertIn("GitHub Classroom", self.token_section)

    def test_the_environment_table_points_to_the_token_section(self):
        variables = section(self.readme, "## Environment variables")
        row = next(line for line in variables.splitlines() if line.startswith("| `GITHUB_TOKEN`"))
        self.assertIn("fine-grained", row)
        self.assertIn("(#github-token)", row)
