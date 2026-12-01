"""Tests for T-23 (#162): listing only the PRs that can have changed in the range.

PRs are listed most recently updated first, and listing stops at the first one last updated
before the range's first day, so a late-semester repo isn't listed in full on every run.
That's safe because GitHub bumps a PR's updated date when it merges and when a review is
submitted (checked against GitHub's API), which the fake PR mirrors.
"""

import os
from datetime import timedelta
from unittest import mock

from ingest.tests.test_ingest_commits import MID_WEEK, WEEK_END, WEEK_START, FakeGitHubRepo
from ingest.tests.test_ingest_prs_issues import (
    LAST_WEEK,
    NEXT_WEEK_MID,
    ActivityTestCase,
    fake_pull,
    pr_id,
)
from ingest.tests.test_review_credit import LONG_AGO, fake_review, review_id

STALE = LAST_WEEK - timedelta(days=1)  # Before the range's first day.


def untouchable(pull):
    """A PR whose files and reviews mustn't be fetched."""

    def fail():
        raise AssertionError(f"Fetched PR {pull.number}, last updated before the range.")

    pull.get_files = fail
    pull.get_reviews = fail
    return pull


class CountingGitHubRepo(FakeGitHubRepo):
    """Counts how many PRs ingest reads from the listing."""

    pulls_read = 0

    def get_pulls(self, **kwargs):
        for pull in super().get_pulls(**kwargs):
            self.pulls_read += 1
            yield pull


class PullListingTests(ActivityTestCase):
    def ingest_pulls(self, pulls):
        from ingest.services import ingest

        github_repo = CountingGitHubRepo({}, pulls=pulls)
        with (
            mock.patch("ingest.services.Github") as github,
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "fake-token"}),
        ):
            github.return_value.get_repo.return_value = github_repo
            ingest(self.repo, WEEK_START, WEEK_END)
        return github_repo

    def test_listing_stops_at_the_first_pr_last_updated_before_the_range(self):
        github_repo = self.ingest_pulls(
            [
                fake_pull(1),
                # Created after PR 1 was, so GitHub's default order (newest created first)
                # would list both of these ahead of it.
                untouchable(fake_pull(2, created=STALE)),
                untouchable(fake_pull(3, created=STALE - timedelta(days=1))),
            ]
        )
        self.assertTrue(self.saved(pr_id(1)))
        # PR 1, then PR 2, which shows that every PR after it is older still.
        self.assertEqual(github_repo.pulls_read, 2)

    def test_a_stored_pr_last_updated_before_the_range_isnt_fetched_again(self):
        self.stored_artifact(2, timestamp=STALE)
        # untouchable fails the run if PR 2's files or reviews are fetched.
        self.ingest_pulls([fake_pull(1), untouchable(fake_pull(2, created=STALE))])
        self.assertTrue(self.saved(pr_id(1)))

    def test_a_pr_opened_long_ago_and_merged_in_the_range_is_saved(self):
        self.ingest_pulls(
            [
                untouchable(fake_pull(2, created=STALE)),
                fake_pull(1, created=LONG_AGO, merged=MID_WEEK),
            ]
        )
        self.assertEqual(self.saved(pr_id(1)).timestamp, MID_WEEK)

    def test_a_pr_merged_in_the_range_and_updated_since_is_saved(self):
        self.ingest_pulls(
            [
                untouchable(fake_pull(2, created=STALE)),
                fake_pull(1, created=LONG_AGO, merged=MID_WEEK, updated=NEXT_WEEK_MID),
            ]
        )
        self.assertEqual(self.saved(pr_id(1)).timestamp, MID_WEEK)

    def test_a_new_review_in_the_range_on_a_stored_pr_is_saved(self):
        self.stored_artifact(1, timestamp=LONG_AGO)
        self.ingest_pulls(
            [
                untouchable(fake_pull(2, created=STALE)),
                fake_pull(1, created=LONG_AGO, merged=LONG_AGO, reviews=[fake_review(1)]),
            ]
        )
        self.assertEqual(self.saved(review_id(1)).timestamp, MID_WEEK)
