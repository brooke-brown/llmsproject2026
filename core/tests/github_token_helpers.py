"""Shared setup for US-59 (#177): a course's own GitHub token.

GitHub is mocked on PyGithub's own class, so nothing touches the network. Which token a
request used is read by spying on `github.Auth.Token`, so the tests don't depend on which
module builds the client. Every token here is made up.
"""

import logging
import os
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from cryptography.fernet import Fernet
from django.db import connection
from django.test import override_settings
from github import Auth, GithubException, UnknownObjectException

# A key for the tests only, made fresh each run.
ENCRYPTION_KEY = Fernet.generate_key().decode()
TOKEN = "github_pat_11SAMPLE0000000000000000ab12"
OTHER_TOKEN = "github_pat_11SAMPLE1111111111111111cd34"
SERVER_TOKEN = "sample-server-token-ef56"
TOKEN_ACCOUNT = "sample-instructor-gh"
NEEDS_TOKEN = "This course needs a GitHub token"


def token_settings(allow_server_token=False):
    """The settings US-59 adds: the encryption key, and the development-only fallback to
    GITHUB_TOKEN, which is off unless a test turns it on."""
    return override_settings(
        STRIVE_ENCRYPTION_KEY=ENCRYPTION_KEY,
        STRIVE_ALLOW_SERVER_GITHUB_TOKEN=allow_server_token,
    )


def not_found():
    return UnknownObjectException(404, {"message": "Not Found"}, {})


def github_error(status, message="GitHub's message"):
    return GithubException(status, {"message": message}, {})


class GitHubMocks:
    """Mixin: patches GitHub for each test and spies on which tokens were used."""

    def start_github_mocks(self):
        self.token_spy = self.patch("github.Auth.Token", wraps=Auth.Token)
        self.get_user = self.patch(
            "github.Github.get_user", return_value=SimpleNamespace(login=TOKEN_ACCOUNT)
        )
        self.get_repo = self.patch("github.Github.get_repo")

    def patch(self, target, **kwargs):
        patcher = mock.patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def tokens_used(self):
        return [
            call.args[0] if call.args else call.kwargs.get("token")
            for call in self.token_spy.call_args_list
        ]

    def unreadable(self, *full_names):
        """get_repo returns 404 for these repos and works for every other."""

        def get_repo(full_name, *args, **kwargs):
            if full_name in full_names:
                raise not_found()
            return SimpleNamespace(full_name=full_name)

        self.get_repo.side_effect = get_repo


def database_holds(text):
    """Whether any row of any table holds `text`, so a test can show a token is encrypted
    without knowing which model or column stores it."""
    with connection.cursor() as cursor:
        for table in connection.introspection.table_names(cursor):
            cursor.execute(f'SELECT * FROM "{table}"')
            for row in cursor.fetchall():
                if any(text in str(value) for value in row if value is not None):
                    return True
    return False


@contextmanager
def captured_logs():
    """Every log record from any logger, at any level, while the block runs."""
    records = []

    class Collect(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Collect(level=logging.DEBUG)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield records
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)


def logged_text(records):
    return "\n".join(record.getMessage() for record in records)


# The GITHUB_TOKEN that tests written before US-59 read GitHub with.
LEGACY_SERVER_TOKEN = "sample-legacy-server-token"


def uses_server_token(cls):
    """Class decorator for tests written before US-59, whose courses have no token of their own:
    they read GitHub with GITHUB_TOKEN through the development fallback, as seed data does.

    GITHUB_TOKEN is set before the class's own setUp, so a test can still set or remove it.
    """
    original_setup = cls.setUp

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"GITHUB_TOKEN": LEGACY_SERVER_TOKEN})
        patcher.start()
        self.addCleanup(patcher.stop)
        original_setup(self)

    cls.setUp = setUp
    return override_settings(STRIVE_ALLOW_SERVER_GITHUB_TOKEN=True)(cls)
