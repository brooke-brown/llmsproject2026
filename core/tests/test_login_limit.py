"""Tests for T-27 (#166): limit failed login attempts.

After 5 failed logins for one username from one IP address within 15 minutes, more attempts
for that pair are refused for 15 minutes, even with the right password. The refusal says to
wait, and doesn't reveal whether the username exists. A successful login clears the pair's
count, and failures from another IP address don't lock the account. Every limit is a setting.
The password change page that a forced change leads to, and the admin login, are limited too.

Every user here is made up. Time is pinned by patching django.utils.timezone.now.
"""

from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

User = get_user_model()
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=ZoneInfo("America/New_York"))
RIGHT = "A-right-password-1"
ADA_IP, MALLORY_IP = "10.0.0.1", "10.0.0.66"
WAIT_MESSAGE = "wait"  # The refusal tells the user to wait and try again.


class LoginLimitTestCase(TestCase):
    def setUp(self):
        self.now = NOW
        patcher = mock.patch("django.utils.timezone.now", side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ada = User.objects.create_user("ada-dev", github_login="ada-dev", password=RIGHT)
        self.bo = User.objects.create_user("bo-dev", github_login="bo-dev", password=RIGHT)

    def later(self, **delta):
        self.now = self.now + timedelta(**delta)

    def log_in(self, username="ada-dev", password=RIGHT, ip=ADA_IP, client=None):
        client = client or Client()
        response = client.post(
            reverse("login"), {"username": username, "password": password}, REMOTE_ADDR=ip
        )
        return client, response

    def fail(self, times, username="ada-dev", ip=ADA_IP):
        for _ in range(times):
            self.log_in(username, "wrong-password", ip)

    def assertLoggedIn(self, client):
        self.assertIn("_auth_user_id", client.session)

    def assertRefused(self, response, client):
        self.assertNotIn("_auth_user_id", client.session)
        self.assertContains(response, WAIT_MESSAGE)


class LockoutTests(LoginLimitTestCase):
    def test_five_failures_lock_the_pair_even_for_the_right_password(self):
        self.fail(5)
        client, response = self.log_in()
        self.assertRefused(response, client)

    def test_four_failures_do_not_lock_anyone(self):
        self.fail(4)
        client, _ = self.log_in()
        self.assertLoggedIn(client)

    def test_each_failure_up_to_the_limit_gets_the_usual_wrong_password_message(self):
        _, response = self.log_in(password="wrong-password")
        self.assertContains(response, "correct username and password")
        self.assertNotContains(response, WAIT_MESSAGE)

    def test_the_refusal_says_to_wait_and_is_the_same_for_a_username_that_does_not_exist(self):
        self.fail(5)
        self.fail(5, username="no-such-user")
        _, known = self.log_in()
        _, unknown = self.log_in("no-such-user")
        self.assertContains(known, "wait 15 minutes and try again")
        self.assertEqual(known.content.decode().count("wait 15 minutes"), 1)
        self.assertContains(unknown, "wait 15 minutes and try again")
        for response in (known, unknown):
            self.assertNotContains(response, "exist")

    def test_the_lock_lasts_fifteen_minutes(self):
        self.fail(5)
        self.later(minutes=14, seconds=59)
        client, response = self.log_in()
        self.assertRefused(response, client)
        self.later(seconds=2)
        client, _ = self.log_in()
        self.assertLoggedIn(client)

    def test_attempts_while_locked_do_not_extend_the_lock(self):
        self.fail(5)
        self.later(minutes=10)
        self.fail(3)
        self.later(minutes=5, seconds=1)
        client, _ = self.log_in()
        self.assertLoggedIn(client)

    def test_failures_spread_over_more_than_fifteen_minutes_do_not_add_up(self):
        self.fail(4)
        self.later(minutes=16)
        self.fail(1)
        client, _ = self.log_in()
        self.assertLoggedIn(client)

    def test_the_username_is_matched_ignoring_case(self):
        self.fail(5, username="Ada-Dev")
        client, response = self.log_in("ada-dev")
        self.assertRefused(response, client)


class ResetAndSeparationTests(LoginLimitTestCase):
    def test_a_successful_login_clears_the_pairs_count(self):
        self.fail(4)
        self.log_in()
        self.fail(4)
        client, _ = self.log_in()
        self.assertLoggedIn(client)

    def test_failures_from_another_ip_address_do_not_lock_the_account(self):
        self.fail(10, ip=MALLORY_IP)
        client, _ = self.log_in(ip=ADA_IP)
        self.assertLoggedIn(client)

    def test_the_other_ip_address_is_locked_on_its_own_count(self):
        self.fail(5, ip=MALLORY_IP)
        client, response = self.log_in(ip=MALLORY_IP)
        self.assertRefused(response, client)

    def test_failures_for_one_username_do_not_lock_another_from_the_same_ip(self):
        self.fail(5, username="ada-dev")
        client, _ = self.log_in("bo-dev")
        self.assertLoggedIn(client)


class SettingsTests(LoginLimitTestCase):
    @override_settings(LOGIN_MAX_FAILURES=2)
    def test_the_failure_limit_is_a_setting(self):
        self.fail(2)
        client, response = self.log_in()
        self.assertRefused(response, client)

    @override_settings(LOGIN_LOCKOUT_MINUTES=1)
    def test_the_lockout_length_is_a_setting(self):
        self.fail(5)
        self.later(minutes=1, seconds=1)
        client, _ = self.log_in()
        self.assertLoggedIn(client)

    @override_settings(LOGIN_FAILURE_WINDOW_MINUTES=1)
    def test_the_window_is_a_setting(self):
        self.fail(4)
        self.later(minutes=2)
        self.fail(1)
        client, _ = self.log_in()
        self.assertLoggedIn(client)

    def test_the_defaults_are_five_failures_in_fifteen_minutes_and_a_fifteen_minute_lock(self):
        from django.conf import settings

        self.assertEqual(settings.LOGIN_MAX_FAILURES, 5)
        self.assertEqual(settings.LOGIN_FAILURE_WINDOW_MINUTES, 15)
        self.assertEqual(settings.LOGIN_LOCKOUT_MINUTES, 15)
        self.assertEqual(settings.LOGIN_TRUSTED_PROXIES, 0)


class ProxyTests(LoginLimitTestCase):
    def test_a_forwarded_for_header_is_ignored_by_default_so_it_cannot_be_used_to_dodge_the_limit(self):
        for fake in ("1.1.1.1", "2.2.2.2", "3.3.3.3", "4.4.4.4", "5.5.5.5"):
            Client().post(
                reverse("login"),
                {"username": "ada-dev", "password": "wrong-password"},
                REMOTE_ADDR=MALLORY_IP,
                HTTP_X_FORWARDED_FOR=fake,
            )
        client, response = self.log_in(ip=MALLORY_IP)
        self.assertRefused(response, client)

    @override_settings(LOGIN_TRUSTED_PROXIES=1)
    def test_behind_one_trusted_proxy_the_address_the_proxy_added_is_used(self):
        # The proxy appends the address it saw, so the last entry can't be forged by the user.
        for fake in ("1.1.1.1", "2.2.2.2", "3.3.3.3", "4.4.4.4", "5.5.5.5"):
            Client().post(
                reverse("login"),
                {"username": "ada-dev", "password": "wrong-password"},
                REMOTE_ADDR="172.16.0.1",
                HTTP_X_FORWARDED_FOR=f"{fake}, {MALLORY_IP}",
            )
        client = Client()
        response = client.post(
            reverse("login"),
            {"username": "ada-dev", "password": RIGHT},
            REMOTE_ADDR="172.16.0.1",
            HTTP_X_FORWARDED_FOR=f"9.9.9.9, {MALLORY_IP}",
        )
        self.assertRefused(response, client)
        # Another real client behind the same proxy is not locked.
        client = Client()
        client.post(
            reverse("login"),
            {"username": "ada-dev", "password": RIGHT},
            REMOTE_ADDR="172.16.0.1",
            HTTP_X_FORWARDED_FOR=f"9.9.9.9, {ADA_IP}",
        )
        self.assertLoggedIn(client)


class PasswordChangePageTests(LoginLimitTestCase):
    """A student who must change a temporary password reaches this page, which asks for the
    old password, so wrong guesses there are limited the same way."""

    def setUp(self):
        super().setUp()
        self.ada.must_change_password = True
        self.ada.save()

    def logged_in_client(self):
        client = Client()
        client.force_login(self.ada)
        return client

    def change(self, client, old, ip=ADA_IP, new="A-brand-new-one-2"):
        return client.post(
            reverse("password_change"),
            {"old_password": old, "new_password1": new, "new_password2": new},
            REMOTE_ADDR=ip,
        )

    def test_wrong_old_passwords_lock_the_page_even_for_the_right_one(self):
        client = self.logged_in_client()
        for _ in range(5):
            self.change(client, "wrong-password")
        response = self.change(client, RIGHT)
        self.assertContains(response, WAIT_MESSAGE)
        self.ada.refresh_from_db()
        self.assertTrue(self.ada.check_password(RIGHT))
        self.assertTrue(self.ada.must_change_password)

    def test_the_lock_ends_after_fifteen_minutes(self):
        client = self.logged_in_client()
        for _ in range(5):
            self.change(client, "wrong-password")
        self.later(minutes=15, seconds=1)
        self.change(client, RIGHT)
        self.ada.refresh_from_db()
        self.assertFalse(self.ada.must_change_password)

    def test_four_wrong_guesses_then_the_right_password_works(self):
        client = self.logged_in_client()
        for _ in range(4):
            self.change(client, "wrong-password")
        self.change(client, RIGHT)
        self.ada.refresh_from_db()
        self.assertFalse(self.ada.must_change_password)

    def test_another_ip_address_is_not_locked(self):
        client = self.logged_in_client()
        for _ in range(5):
            self.change(client, "wrong-password", ip=MALLORY_IP)
        self.change(client, RIGHT, ip=ADA_IP)
        self.ada.refresh_from_db()
        self.assertFalse(self.ada.must_change_password)

    def test_a_locked_student_can_still_log_out(self):
        client = self.logged_in_client()
        for _ in range(5):
            self.change(client, "wrong-password")
        response = client.post(reverse("logout"), REMOTE_ADDR=ADA_IP)
        self.assertEqual(response.status_code, 302)

    def test_wrong_guesses_on_this_page_and_the_login_page_count_together(self):
        client = self.logged_in_client()
        for _ in range(3):
            self.change(client, "wrong-password")
        self.fail(2)
        new_client, response = self.log_in()
        self.assertRefused(response, new_client)


class AdminLoginTests(LoginLimitTestCase):
    def setUp(self):
        super().setUp()
        self.root = User.objects.create_superuser(
            "root-dev", password=RIGHT, github_login="root-dev"
        )

    def admin_login(self, password, ip=ADA_IP):
        client = Client()
        response = client.post(
            reverse("admin:login"),
            {"username": "root-dev", "password": password, "next": "/admin/"},
            REMOTE_ADDR=ip,
        )
        return client, response

    def test_the_admin_login_has_the_same_limit(self):
        for _ in range(5):
            self.admin_login("wrong-password")
        client, response = self.admin_login(RIGHT)
        self.assertRefused(response, client)

    def test_the_admin_login_works_below_the_limit(self):
        for _ in range(4):
            self.admin_login("wrong-password")
        client, _ = self.admin_login(RIGHT)
        self.assertLoggedIn(client)
