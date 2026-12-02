"""Each course's GitHub token (US-59, #177): encrypted at rest, and looked up per course.

A course's repos are read only with that course's token. `GITHUB_TOKEN` is used instead only
when `STRIVE_ALLOW_SERVER_GITHUB_TOKEN` is on and the course has no token of its own, which is
for development, seed data and tests. Nothing here logs a token or puts one in a message.
"""

import os
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from core.models import Course, CourseSettings

NEEDS_TOKEN = "This course needs a GitHub token"
NO_ENCRYPTION_KEY = (
    "STRIVE_ENCRYPTION_KEY isn't set, so STRIVE can't store a GitHub token. "
    "Ask whoever runs STRIVE to set it."
)


@dataclass(frozen=True)
class GitHubToken:
    value: str
    from_course: bool

    @property
    def name(self) -> str:
        """What messages call this token."""
        return "the course's GitHub token" if self.from_course else "GITHUB_TOKEN"

    def __repr__(self):
        # Keeps the value out of tracebacks and debug pages that print locals.
        return f"GitHubToken(from_course={self.from_course})"


def _fernet() -> Fernet:
    key = getattr(settings, "STRIVE_ENCRYPTION_KEY", "")
    if not key:
        raise ImproperlyConfigured(NO_ENCRYPTION_KEY)
    try:
        return Fernet(key.encode() if isinstance(key, str) else key)
    except (ValueError, TypeError):
        raise ImproperlyConfigured(
            "STRIVE_ENCRYPTION_KEY isn't a valid key. Make one with: python -c "
            '"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
        ) from None


def can_store_tokens() -> bool:
    try:
        _fernet()
    except ImproperlyConfigured:
        return False
    return True


def encrypt(token: str) -> str:
    return _fernet().encrypt(token.encode()).decode()


def decrypt(stored: str) -> str | None:
    """The token, or None if it can't be decrypted, such as after the key changed."""
    try:
        return _fernet().decrypt(stored.encode()).decode()
    except (InvalidToken, ImproperlyConfigured):
        return None


def server_token_allowed() -> bool:
    return bool(getattr(settings, "STRIVE_ALLOW_SERVER_GITHUB_TOKEN", False))


def course_token(course: Course) -> GitHubToken | None:
    """The token to read this course's repos with, or None if there isn't one."""
    stored = (
        CourseSettings.objects.filter(course=course)
        .exclude(github_token_encrypted="")
        .values_list("github_token_encrypted", flat=True)
        .first()
    )
    if stored:
        value = decrypt(stored)
        if value:
            return GitHubToken(value, from_course=True)
    if server_token_allowed():
        value = os.environ.get("GITHUB_TOKEN", "").strip()
        if value:
            return GitHubToken(value, from_course=False)
    return None


def github_token_for(course: Course) -> str | None:
    token = course_token(course)
    return token.value if token else None


def missing_token_message(for_instructor: bool | None = None) -> str:
    """Why a course with no token can't read GitHub. Instructors are pointed to the token page,
    TAs to an instructor, and anyone else (None) to both."""
    if for_instructor is True:
        advice = "Add one on the course's GitHub token page."
    elif for_instructor is False:
        advice = "Ask an instructor to add one."
    else:
        advice = "An instructor can add one on the course's GitHub token page."
    message = f"{NEEDS_TOKEN} before STRIVE can read its repos. {advice}"
    if server_token_allowed():
        message += " STRIVE_ALLOW_SERVER_GITHUB_TOKEN is on, but GITHUB_TOKEN isn't set either."
    return message
