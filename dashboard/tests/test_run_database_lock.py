"""Tests for T-23 (#162): a summary run doesn't hold the database's write lock while it
pulls from GitHub.

A run makes every GitHub request first, with no transaction open, then saves what it
fetched in one short transaction. These tests use real database connections in other
threads, so they're TransactionTestCases: a TestCase's own transaction would hide the lock.
GitHub is faked, and generate_sprint_summary and compute_flags are mocked, so nothing
makes a network or LLM call. Every wait has a timeout, so a regression fails, not hangs.
"""

import os
import threading
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.db import OperationalError, connection
from django.test import TransactionTestCase

from core.models import Course, Project, Repo, Sprint, Team, TeamMembership
from dashboard import services
from ingest.models import Artifact
from ingest.tests.test_ingest_commits import FakeGitHubRepo, fake_commit, sha
from ingest.tests.test_ingest_prs_issues import fake_issue, fake_pull
from core.tests.github_token_helpers import uses_server_token

from .test_course_overview import make_user

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 10, 22, 12, 0, tzinfo=NY)
IN_SPRINT = datetime(2026, 10, 21, 12, 0, tzinfo=NY)
WAIT_SECONDS = 10
REPOS = ("sample-org/app", "sample-org/api")


def in_thread(work):
    """Run work on its own database connection, and return the thread and its outcome."""
    outcome = {}

    def run():
        try:
            outcome["result"] = work()
        except BaseException as error:  # Reported by the test, not lost with the thread.
            outcome["error"] = error
        finally:
            connection.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def short_busy_timeout():
    """Fail a locked write quickly rather than after the 60 s the settings allow."""
    connection.ensure_connection()
    connection.connection.execute("PRAGMA busy_timeout = 200")


class WatchedGitHubRepo(FakeGitHubRepo):
    """Records whether a transaction was open for each GitHub request, and can pause on one.

    `on_request` is called with the method's name before each request is answered.
    """

    def __init__(self, full_name, on_request=None):
        number = 1 if full_name == REPOS[0] else 2
        super().__init__(
            {"main": [fake_commit(sha(str(number)), authored=IN_SPRINT, login="sample-ada")]},
            pulls=[fake_pull(number, created=IN_SPRINT, login="sample-ada")],
            issues=[fake_issue(10 + number, created=IN_SPRINT, login="sample-ada")],
        )
        self.full_name = full_name
        self.on_request = on_request or (lambda name: None)
        self.requests = []
        for pull in self.pulls:
            self._watch(pull, "get_files")
            self._watch(pull, "get_reviews")

    def _watch(self, obj, name):
        method = getattr(obj, name)

        def watched(*args, **kwargs):
            self._record(name)
            return method(*args, **kwargs)

        setattr(obj, name, watched)

    def _record(self, name):
        self.requests.append((self.full_name, name, connection.in_atomic_block))
        self.on_request(name)

    def get_branches(self):
        self._record("get_branches")
        return super().get_branches()

    def get_commits(self, **kwargs):
        self._record("get_commits")
        return super().get_commits(**kwargs)

    def get_pulls(self, **kwargs):
        self._record("get_pulls")
        return super().get_pulls(**kwargs)

    def get_issues(self, **kwargs):
        self._record("get_issues")
        return super().get_issues(**kwargs)


@uses_server_token
class RunLockTestCase(TransactionTestCase):
    def setUp(self):
        clock = mock.patch("django.utils.timezone.now", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        for target in ("summaries.services.generate_sprint_summary", "dashboard.flags.compute_flags"):
            patcher = mock.patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        token = mock.patch.dict(os.environ, {"GITHUB_TOKEN": "fake-token"})
        token.start()
        self.addCleanup(token.stop)

        course = Course.objects.create(name="CS 4501, Fall 2026")
        project = Project.objects.create(course=course, name="Project One")
        self.team = Team.objects.create(project=project, name="Team Alpha")
        for full_name in REPOS:
            Repo.objects.create(
                team=self.team, url=f"https://github.com/{full_name}", full_name=full_name
            )
        TeamMembership.objects.create(user=make_user("sample-ada"), team=self.team)
        self.sprint = Sprint.objects.create(
            project=project, name="Sprint 1", start_date=date(2026, 10, 19), end_date=date(2026, 10, 25)
        )

    def github(self, on_request=None):
        """Patch GitHub so each of the team's repos is a WatchedGitHubRepo, and return them."""
        repos = {name: WatchedGitHubRepo(name, on_request) for name in REPOS}
        patcher = mock.patch("ingest.services.Github")
        github = patcher.start()
        self.addCleanup(patcher.stop)
        github.return_value.get_repo.side_effect = lambda full_name, **kwargs: repos[full_name]
        return repos

    def generate(self):
        return services.generate_team_sprint_summaries(self.team, self.sprint)


class FetchBeforeSavingTests(RunLockTestCase):
    def test_every_github_request_is_made_with_no_transaction_open(self):
        repos = self.github()
        self.generate()
        requests = [request for repo in repos.values() for request in repo.requests]
        self.assertTrue(requests)
        self.assertEqual([request for request in requests if request[2]], [])

    def test_the_fetched_activity_of_every_repo_is_saved(self):
        self.github()
        self.generate()
        self.assertEqual(
            set(Artifact.objects.values_list("artifact_id", flat=True)),
            {
                f"sample-org/app:commit:{sha('1')}",
                "sample-org/app:pr:1",
                "sample-org/app:issue:11",
                f"sample-org/api:commit:{sha('2')}",
                "sample-org/api:pr:2",
                "sample-org/api:issue:12",
            },
        )

    def test_another_connection_can_write_while_a_run_is_fetching_from_github(self):
        fetching = threading.Event()
        written = threading.Event()

        def pause_on_the_first_request(name):
            if not fetching.is_set():
                fetching.set()
                written.wait(WAIT_SECONDS)

        self.github(pause_on_the_first_request)
        run, run_outcome = in_thread(self.generate)
        self.assertTrue(fetching.wait(WAIT_SECONDS), "The run never reached GitHub.")

        short_busy_timeout()
        try:
            make_user("sample-grace")
            write_error = None
        except OperationalError as error:
            write_error = error
        finally:
            written.set()
        run.join(WAIT_SECONDS)

        self.assertIsNone(write_error, "A write failed while the run was fetching from GitHub.")
        self.assertNotIn("error", run_outcome)


class LockedSaveTests(RunLockTestCase):
    def test_a_run_that_cant_get_the_write_lock_says_another_run_is_saving(self):
        # Another connection takes the write lock once the run has made its last request,
        # and holds it until the run has finished.
        locked = threading.Event()
        run_finished = threading.Event()
        lock_outcome = {}

        def hold_the_write_lock():
            short_busy_timeout()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("BEGIN IMMEDIATE")
                    lock_outcome["held"] = True
                    locked.set()
                    run_finished.wait(WAIT_SECONDS)
                    cursor.execute("ROLLBACK")
            finally:
                locked.set()

        state = SimpleNamespace(issue_lists=0, locker=None)

        def lock_after_the_last_request(name):
            # Listing issues is each repo's last request.
            if name == "get_issues":
                state.issue_lists += 1
                if state.issue_lists == len(REPOS):
                    state.locker, _ = in_thread(hold_the_write_lock)
                    locked.wait(WAIT_SECONDS)

        self.github(lock_after_the_last_request)
        short_busy_timeout()
        try:
            with self.assertRaises(services.GenerationError) as raised:
                self.generate()
        finally:
            run_finished.set()
            if state.locker is not None:
                state.locker.join(WAIT_SECONDS)

        self.assertTrue(lock_outcome.get("held"), "The other connection never got the lock.")
        message = str(raised.exception)
        self.assertIn("another run is saving", message.lower())
        self.assertIn("try again", message.lower())
        self.assertNotIn("Couldn't pull", message)
        self.assertFalse(Artifact.objects.exists())
