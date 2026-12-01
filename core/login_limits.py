"""Limiting failed logins (T-27, #166).

After LOGIN_MAX_FAILURES failed attempts for one username from one IP address within
LOGIN_FAILURE_WINDOW_MINUTES, that pair is refused for LOGIN_LOCKOUT_MINUTES, even with the right
password. A successful login clears the pair's count, and failures from another IP address count
separately, so nobody can lock a classmate out from their own machine.

The counts are in the database, not the cache, so they're shared by every server process and
survive a restart. The same limit covers the login page, the admin login and the old password
asked for on the password change page. Nothing here says whether a username exists.
"""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.models import FailedLogin


def locked_message():
    minutes = settings.LOGIN_LOCKOUT_MINUTES
    unit = "minute" if minutes == 1 else "minutes"
    return f"Too many failed attempts. Please wait {minutes} {unit} and try again."


def client_ip(request) -> str:
    """The address the request came from. A forwarded-for header is believed only behind
    LOGIN_TRUSTED_PROXIES proxies, taking the address the outermost one added, which a user
    can't forge. Otherwise anyone could dodge the limit by sending a new header each time."""
    if request is None:
        return ""
    proxies = settings.LOGIN_TRUSTED_PROXIES
    if proxies > 0:
        forwarded = [
            part.strip()
            for part in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")
            if part.strip()
        ]
        if len(forwarded) >= proxies:
            return forwarded[-proxies]
    return request.META.get("REMOTE_ADDR", "")


def _key(username: str) -> str:
    return username.strip().lower()


def is_locked(username: str, ip_address: str) -> bool:
    """Whether this username from this address is being refused right now."""
    return FailedLogin.objects.filter(
        username=_key(username), ip_address=ip_address, locked_until__gt=timezone.now()
    ).exists()


def record_failure(username: str, ip_address: str) -> None:
    """Count a failed attempt, and lock the pair once it reaches the limit. An attempt made
    while it's already locked is ignored, so waiting out the lock can't be made longer."""
    now = timezone.now()
    window = timedelta(minutes=settings.LOGIN_FAILURE_WINDOW_MINUTES)
    with transaction.atomic():
        # Stale rows are tidied as new ones are made, so the table doesn't grow forever.
        FailedLogin.objects.filter(first_failure_at__lt=now - window).exclude(
            locked_until__gt=now
        ).delete()
        row, _ = FailedLogin.objects.get_or_create(
            username=_key(username),
            ip_address=ip_address,
            defaults={"first_failure_at": now},
        )
        if row.locked_until is not None and row.locked_until > now:
            return
        if row.locked_until is not None or now - row.first_failure_at > window:
            row.count, row.first_failure_at, row.locked_until = 0, now, None
        row.count += 1
        if row.count >= settings.LOGIN_MAX_FAILURES:
            row.locked_until = now + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
        row.save()


def clear(username: str, ip_address: str) -> None:
    """A successful login starts the pair's count again."""
    FailedLogin.objects.filter(username=_key(username), ip_address=ip_address).delete()
