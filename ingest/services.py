import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Exists, OuterRef, QuerySet
from github import Auth, Github, GithubException, RateLimitExceededException

from core import tokens
from core.models import Course, Repo, Team, TeamMembership, User
from ingest.models import Artifact

REPORTING_TIME_ZONE = ZoneInfo("America/New_York")
MAX_DIFF_CHARS = 100_000
# What a fine-grained GitHub token needs, all read-only. The README lists the same ones.
TOKEN_PERMISSIONS = "Metadata, Contents, Pull requests and Issues"
# GitHub's placeholder author for activity from a deleted account.
DELETED_ACCOUNT_LOGIN = "ghost"
# A review that's been started but not submitted.
PENDING_REVIEW_STATE = "PENDING"
# Matched against a whole line, so a mention inside a sentence isn't a trailer.
CO_AUTHOR_TRAILER = re.compile(
    r"co-authored-by:(?P<name>[^<>]*)<(?P<email>[^<>\s@]+@[^<>\s@]+)>\s*", re.IGNORECASE
)
# Both of GitHub's formats: 123+login@users.noreply.github.com and login@users.noreply.github.com.
NOREPLY_EMAIL = re.compile(
    r"(?:\d+\+)?(?P<login>[^@+]+)@users\.noreply\.github\.com", re.IGNORECASE
)


class IngestError(Exception):
    """GitHub activity couldn't be collected. The message is safe to show to a user."""


class BadTokenError(IngestError):
    """The course has no GitHub token, or GitHub won't accept it for this request."""


class RepoNotFoundError(IngestError):
    """GitHub has no such repo, or won't show it to this token."""


class RateLimitError(IngestError):
    """GitHub's rate limit was reached."""


def ingest(repo: Repo, week_start: date, week_end: date) -> list[Artifact]:
    """Collects a repo's commits, PRs, reviews and issues for a range of days and returns its
    artifacts.

    The range runs from the start of week_start through the end of week_end, in the reporting
    time zone. The parameters keep the names they had when a report was always a week, but
    any range works, and a sprint's report passes its first day and its last covered day.
    Commits come from every branch, and merge commits are skipped.
    Co-authors are matched against the students on the repo's team at the time of the run,
    on every stored commit, so a corrected login reaches commits from earlier dates too.
    A PR counts when it merged, or when it was created if unmerged. An issue counts when
    it was created. A review counts when it was submitted, whatever the PR's own date, but
    not if it's pending or by the PR's author. Activity from a deleted GitHub account is
    stored with no author login.

    Running again is how a range is refreshed. Issues stored for any date, and PRs updated on
    GitHub since the range began along with their reviews, pick up changes from GitHub, and
    each stays one row, so claims citing it keep their links. GitHub may not update a PR when
    one of its reviews is dismissed or edited, so that change is only certain to be picked up
    by running the review's own range again. An artifact that's gone from GitHub stays stored.

    This is fetch, then save: every GitHub request is made before the one short transaction
    that saves, so the database's write lock isn't held while GitHub answers. A failure
    anywhere leaves the stored data as it was. An error from GitHub is raised as an
    IngestError or one of its subclasses. Its message is written here and never copied from
    GitHub, so it can't carry the token.
    """
    activity = fetch(repo, week_start, week_end)
    save(activity)
    start, end = _day_bounds(week_start, week_end)
    return list(
        Artifact.objects.filter(repo=repo, timestamp__gte=start, timestamp__lt=end).order_by(
            "timestamp", "pk"
        )
    )


@dataclass
class FetchedActivity:
    """A repo's activity as fetch collected it, saved by save with no further GitHub requests.

    Each artifact is an (artifact_id, fields) pair, with fields as the Artifact stores them.
    """

    repo: Repo
    artifacts: list[tuple[str, dict]] = field(default_factory=list)


def fetch(repo: Repo, week_start: date, week_end: date) -> FetchedActivity:
    """Makes every GitHub request ingest needs for the range, and none after. Nothing is
    written, and no transaction is opened, so other users can write meanwhile.

    It reads which artifacts are already stored, to refresh them. GitHub is read with the
    token of the repo's own course. Raises an IngestError as ingest does.
    """
    start, end = _day_bounds(week_start, week_end)
    token = course_token(repo.team.project.course)
    client = github_client(token)
    activity = FetchedActivity(repo)
    try:
        github_repo = client.get_repo(repo.full_name)
        for commit in _commits_authored_between(github_repo, start, end):
            activity.artifacts.append(_commit_artifact(repo, commit))
        activity.artifacts.extend(_pull_and_review_artifacts(repo, github_repo, start, end))
        activity.artifacts.extend(_issue_artifacts(repo, github_repo, start, end))
    except GithubException as error:
        # `from None` keeps GitHub's response, which could echo the token, out of tracebacks.
        raise ingest_error(error, repo, token) from None
    return activity


def save(activity: FetchedActivity) -> None:
    """Saves what fetch collected in one transaction, all or nothing, making no GitHub requests.

    Co-authors are matched here, against the team as it is when saving, on every stored
    commit including these.
    """
    repo = activity.repo
    with transaction.atomic():
        students = list(
            User.objects.filter(team_memberships__team=repo.team).values_list(
                "github_login", "email"
            )
        )
        for artifact_id, fields in activity.artifacts:
            Artifact.objects.update_or_create(repo=repo, artifact_id=artifact_id, defaults=fields)
        _rematch_stored_co_authors(repo, students)


def course_token(course: Course) -> tokens.GitHubToken:
    """The token to read this course's repos with, or raise BadTokenError if it has none."""
    token = tokens.course_token(course)
    if token is None:
        raise BadTokenError(tokens.missing_token_message())
    return token


def github_client(token: tokens.GitHubToken) -> Github:
    """A client reading GitHub with this token."""
    # PyGithub's default retry sleeps until a rate limit resets, which would hang the request.
    return Github(auth=Auth.Token(token.value), retry=None)


def ingest_error(error: GithubException, repo: Repo, token: tokens.GitHubToken) -> IngestError:
    """The IngestError for an error from GitHub, with a message that's safe to show users.

    It names which token was used (the course's, or GITHUB_TOKEN in development), never its value.
    """
    # Rate limits come first, because GitHub can send them as a 403. PyGithub only recognizes
    # those, so a 429 arrives as a plain GithubException.
    if isinstance(error, RateLimitExceededException) or error.status == 429:
        return RateLimitError("GitHub's rate limit was reached. Try again later.")
    if error.status == 401:
        # The token itself was rejected, so no permission would fix it.
        return BadTokenError(
            f"GitHub didn't accept {token.name} for {repo.full_name}. "
            "Check that it's valid and hasn't expired, or replace it."
        )
    if error.status == 403:
        # A fine-grained token missing a permission gets a 403 on the first request needing it.
        return BadTokenError(
            f"GitHub didn't accept {token.name} for {repo.full_name}. "
            "Check that it's valid, that its account can read this repo, and that it has "
            f"read-only access to {TOKEN_PERMISSIONS}."
        )
    if error.status == 404:
        return RepoNotFoundError(
            f"GitHub couldn't find {repo.full_name}. "
            f"Check the repo's name, and that {token.name} can read it if it's private: its "
            "account needs access, and a fine-grained token's repository access must include it."
        )
    return IngestError(f"GitHub returned an error (status {error.status}). Try again later.")


def _commits_authored_between(github_repo, start: datetime, end: datetime) -> list:
    """The non-merge commits on any branch with an author date in [start, end)."""
    # GitHub filters on committer date, which a rebase moves later than the author date.
    # So `until` would lose rebased commits, and author dates are checked here instead.
    # PyGithub labels `since` as UTC without converting it, so it must already be in UTC.
    since = start.astimezone(timezone.utc)
    commits_by_sha = {
        commit.sha: commit
        for branch in github_repo.get_branches()
        for commit in github_repo.get_commits(sha=branch.name, since=since)
    }
    return [
        commit
        for commit in commits_by_sha.values()
        if len(commit.parents) <= 1 and start <= commit.commit.author.date < end
    ]


def _commit_artifact(repo: Repo, commit) -> tuple[str, dict]:
    """A commit's artifact, without co-authors, which save matches. Reading `files` makes a
    request, so it's read here."""
    git_author = commit.commit.author
    return f"{repo.full_name}:commit:{commit.sha}", {
        "type": Artifact.Type.COMMIT,
        "url": commit.html_url,
        "timestamp": git_author.date,
        "title": commit.commit.message,
        "author_login": commit.author.login if commit.author else "",
        "git_author_name": git_author.name,
        "git_author_email": git_author.email,
        **_diff_fields(commit.files),
    }


def _rematch_stored_co_authors(repo: Repo, students: list[tuple[str, str]]) -> None:
    """Updates co-author credit on the repo's stored commits from their saved messages.

    Commits older than the week being ingested aren't fetched again, so a login fixed in
    admin would otherwise never reach them.
    """
    changed = []
    commits = Artifact.objects.filter(repo=repo, type=Artifact.Type.COMMIT).only(
        "title", "co_author_logins", "unmatched_co_authors"
    )
    for commit in commits:
        logins, unmatched = _match_co_authors(commit.title, students)
        if logins != commit.co_author_logins or unmatched != commit.unmatched_co_authors:
            commit.co_author_logins = logins
            commit.unmatched_co_authors = unmatched
            changed.append(commit)
    Artifact.objects.bulk_update(changed, ["co_author_logins", "unmatched_co_authors"])


def _pull_and_review_artifacts(
    repo: Repo, github_repo, start: datetime, end: datetime
) -> list[tuple[str, dict]]:
    """The PRs dated in [start, end) and their reviews, plus updates to any already stored.

    Updating those moves a PR out of the range it was first stored in once it merges later.
    PRs are listed most recently updated first, stopping at the first one last updated before
    the range. GitHub bumps a PR's updated date when it merges or gets a review, so every
    PR after that one has nothing new in the range or since, and a late-semester repo isn't
    listed in full on every run. A PR merged in the range can have been opened long ago.
    """
    stored_ids = _stored_ids(repo, Artifact.Type.PR)
    stored_review_ids = _stored_ids(repo, Artifact.Type.REVIEW)
    artifacts = []
    for pull in github_repo.get_pulls(state="all", sort="updated", direction="desc"):
        if pull.updated_at < start:
            break
        artifact_id = f"{repo.full_name}:pr:{pull.number}"
        timestamp = pull.merged_at or pull.created_at
        if start <= timestamp < end or artifact_id in stored_ids:
            artifacts.append(
                (
                    artifact_id,
                    {
                        "type": Artifact.Type.PR,
                        "timestamp": timestamp,
                        **_pull_or_issue_fields(pull),
                        **_diff_fields(pull.get_files()),
                    },
                )
            )
        artifacts.extend(_review_artifacts(repo, pull, start, end, stored_review_ids))
    return artifacts


def _stored_ids(repo: Repo, artifact_type: str) -> set[str]:
    return set(
        Artifact.objects.filter(repo=repo, type=artifact_type).values_list(
            "artifact_id", flat=True
        )
    )


def _review_artifacts(
    repo: Repo, pull, start: datetime, end: datetime, stored_ids: set[str]
) -> list[tuple[str, dict]]:
    """A PR's reviews submitted in [start, end), plus updates to any already stored.

    Updating those picks up a review dismissed or edited after its own range, but only when
    its PR is listed, which a later range's run may not do. Reviews by the PR's author are
    left out.
    """
    # Deleted accounts all share one login, so two of them aren't known to be one person.
    pull_author = _credited_login(pull.user).lower()
    artifacts = []
    for review in pull.get_reviews():
        submitted = review.submitted_at
        if review.state == PENDING_REVIEW_STATE or submitted is None:
            continue
        reviewer = _credited_login(review.user)
        artifact_id = f"{repo.full_name}:review:{review.id}"
        in_range_or_stored = start <= submitted < end or artifact_id in stored_ids
        if in_range_or_stored and (not reviewer or reviewer.lower() != pull_author):
            artifacts.append(
                (
                    artifact_id,
                    {
                        "type": Artifact.Type.REVIEW,
                        "url": review.html_url,
                        "timestamp": submitted,
                        # GitHub sends a null body when the reviewer wrote nothing.
                        "body": review.body or "",
                        "author_login": reviewer,
                        "review_state": review.state,
                    },
                )
            )
    return artifacts


def _issue_artifacts(
    repo: Repo, github_repo, start: datetime, end: datetime
) -> list[tuple[str, dict]]:
    """The issues created in [start, end), plus updates to any already stored.

    Every issue is listed, since a stored one can have been edited before this range, which
    GitHub's `since` would filter out. The PRs GitHub also lists as issues are left out.
    """
    stored_ids = _stored_ids(repo, Artifact.Type.ISSUE)
    return [
        (
            f"{repo.full_name}:issue:{issue.number}",
            {
                "type": Artifact.Type.ISSUE,
                "timestamp": issue.created_at,
                **_pull_or_issue_fields(issue),
            },
        )
        for issue in github_repo.get_issues(state="all")
        if issue.pull_request is None
        and (
            start <= issue.created_at < end
            or f"{repo.full_name}:issue:{issue.number}" in stored_ids
        )
    ]


def _pull_or_issue_fields(item) -> dict[str, str]:
    return {
        "url": item.html_url,
        "title": item.title,
        # GitHub sends a null body when there's no description.
        "body": item.body or "",
        "author_login": _credited_login(item.user),
    }


def _credited_login(github_user) -> str:
    """The user's login, or an empty string for a deleted account, which earns no credit."""
    if github_user is None or github_user.login == DELETED_ACCOUNT_LOGIN:
        return ""
    return github_user.login


def _match_co_authors(
    message: str, students: list[tuple[str, str]]
) -> tuple[list[str], list[dict[str, str]]]:
    """Splits a commit message's co-authors into student logins and records of everyone else.

    `students` holds (github_login, email) pairs. Only emails are matched, never names.
    A line that isn't a well-formed trailer is skipped, since it names no one to match.
    """
    logins = []
    unmatched = []
    seen_emails = set()
    for line in message.splitlines():
        trailer = CO_AUTHOR_TRAILER.fullmatch(line)
        if trailer is None or trailer["email"].lower() in seen_emails:
            continue
        seen_emails.add(trailer["email"].lower())
        login = _student_login(trailer["email"], students)
        if login is None:
            unmatched.append({"name": trailer["name"].strip(), "email": trailer["email"]})
        elif login not in logins:
            logins.append(login)
    return logins, unmatched


def _student_login(email: str, students: list[tuple[str, str]]) -> str | None:
    """The login of the one student this email identifies, or None."""
    noreply = NOREPLY_EMAIL.fullmatch(email)
    if noreply:
        matches = [login for login, _ in students if login.lower() == noreply["login"].lower()]
    else:
        # User.email isn't unique, so an address two teammates share identifies neither.
        matches = [login for login, address in students if address.lower() == email.lower()]
    return matches[0] if len(matches) == 1 else None


def _diff_fields(files) -> dict:
    # GitHub sends no patch for binary files, so those are listed by name only.
    diff = "".join(
        f"--- a/{file.filename}\n+++ b/{file.filename}\n{file.patch or ''}\n" for file in files
    )
    return {"diff": diff[:MAX_DIFF_CHARS], "diff_truncated": len(diff) > MAX_DIFF_CHARS}


def student_artifacts(user: User, team: Team, first_day: date, last_day: date) -> list[Artifact]:
    """The artifacts in a team's repos that credit a student from first_day through last_day.

    A student is credited as an artifact's author, co-author or reviewer (a review's
    author_login is its reviewer). Logins are compared ignoring case. Both days are inclusive,
    in the reporting time zone.
    """
    start, end = _day_bounds(first_day, last_day)
    artifacts = Artifact.objects.filter(
        repo__team=team, timestamp__gte=start, timestamp__lt=end
    ).order_by("timestamp", "pk")

    # Compared in Python, because a database search of the co-author JSON matches
    # substrings: sample-student would also match sample-student-2.
    login = user.github_login.lower()
    return [
        artifact
        for artifact in artifacts
        if artifact.author_login.lower() == login
        or login in (co_author.lower() for co_author in artifact.co_author_logins)
    ]


def unattributed_commits(repo: Repo, first_day: date, last_day: date) -> list[Artifact]:
    """A repo's commits from first_day through last_day whose author matches no one on its
    team. Both days are inclusive, in the reporting time zone."""
    start, end = _day_bounds(first_day, last_day)
    artifacts = Artifact.objects.filter(repo=repo, timestamp__gte=start, timestamp__lt=end)
    return list(only_unattributed_commits(artifacts).order_by("timestamp", "pk"))


def only_unattributed_commits(artifacts: QuerySet[Artifact]) -> QuerySet[Artifact]:
    """Narrows artifacts to commits with no GitHub login, or a login not on the repo's team.

    This reads the team as it is now, so a login fixed in admin applies straight away. It
    looks only at the commit's author: a student co-author is still credited separately.
    """
    on_team = TeamMembership.objects.filter(
        team=OuterRef("repo__team"), user__github_login__iexact=OuterRef("author_login")
    )
    return artifacts.filter(~Exists(on_team), type=Artifact.Type.COMMIT)


def _day_bounds(first_day: date, last_day: date) -> tuple[datetime, datetime]:
    """The start and end, exclusive, of first_day through last_day."""
    # Built from dates, because a day with a clock change isn't exactly 24 hours long.
    start = datetime.combine(first_day, time.min, tzinfo=REPORTING_TIME_ZONE)
    end = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=REPORTING_TIME_ZONE)
    return start, end
