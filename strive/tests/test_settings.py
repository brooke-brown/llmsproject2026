"""Tests for T-22 (#161): debug, host and secret key settings come from the environment.

Each test runs a fresh copy of `strive/settings.py` with a made-up environment and command
line, so nothing here changes the settings the rest of the suite runs with.
"""

import os
import runpy
from pathlib import Path
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.test import Client, SimpleTestCase, override_settings

SETTINGS_FILE = Path(__file__).resolve().parent.parent / "settings.py"
SERVER = ["manage.py", "runserver"]
TESTS = ["manage.py", "test"]


# Every variable settings.py reads, so the machine running the tests can't leak one in.
SETTINGS_VARIABLES = (
    "DJANGO_DEBUG",
    "DJANGO_ALLOWED_HOSTS",
    "DJANGO_SECRET_KEY",
    "DJANGO_HTTPS",
    "STRIVE_DATABASE_PATH",
    "LOGIN_TRUSTED_PROXIES",
    "RENDER_EXTERNAL_HOSTNAME",
)


def load_settings(env=None, argv=SERVER):
    """Run settings.py with only `env` set for its variables, and `argv` as the command."""
    env = env or {}
    names = SETTINGS_VARIABLES
    with mock.patch.dict(os.environ, env), mock.patch("sys.argv", argv):
        for name in names:
            if name not in env:
                os.environ.pop(name, None)
        return runpy.run_path(str(SETTINGS_FILE))


class DebugTests(SimpleTestCase):
    key = {"DJANGO_SECRET_KEY": "sample-key-for-tests"}

    def test_debug_is_off_when_unset(self):
        self.assertIs(load_settings(self.key)["DEBUG"], False)

    def test_true_values_turn_debug_on(self):
        for value in ("1", "true", "True", "yes", "on", " TRUE "):
            with self.subTest(value=value):
                self.assertIs(load_settings({"DJANGO_DEBUG": value})["DEBUG"], True)

    def test_anything_else_leaves_debug_off(self):
        for value in ("", "0", "false", "no", "off", "debug"):
            with self.subTest(value=value):
                self.assertIs(load_settings({**self.key, "DJANGO_DEBUG": value})["DEBUG"], False)


class AllowedHostsTests(SimpleTestCase):
    key = {"DJANGO_SECRET_KEY": "sample-key-for-tests"}

    def test_empty_when_unset(self):
        self.assertEqual(load_settings(self.key)["ALLOWED_HOSTS"], [])

    def test_read_as_a_comma_separated_list(self):
        env = {**self.key, "DJANGO_ALLOWED_HOSTS": "strive.example.edu, localhost,,127.0.0.1 "}
        self.assertEqual(
            load_settings(env)["ALLOWED_HOSTS"], ["strive.example.edu", "localhost", "127.0.0.1"]
        )

    def test_blank_is_empty(self):
        env = {**self.key, "DJANGO_ALLOWED_HOSTS": " , "}
        self.assertEqual(load_settings(env)["ALLOWED_HOSTS"], [])


class SecretKeyTests(SimpleTestCase):
    def test_debug_off_with_no_key_refuses_to_start_and_names_the_variable(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_SECRET_KEY"):
            load_settings({})

    def test_a_blank_key_counts_as_no_key(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_SECRET_KEY"):
            load_settings({"DJANGO_SECRET_KEY": "  "})

    def test_debug_off_uses_the_key_from_the_environment(self):
        settings = load_settings({"DJANGO_SECRET_KEY": "sample-key-for-tests"})
        self.assertEqual(settings["SECRET_KEY"], "sample-key-for-tests")

    def test_debug_on_falls_back_to_the_development_key(self):
        settings = load_settings({"DJANGO_DEBUG": "1"})
        self.assertIn("insecure", settings["SECRET_KEY"])

    def test_the_test_command_falls_back_to_the_development_key_with_debug_off(self):
        settings = load_settings({}, argv=TESTS)
        self.assertIs(settings["DEBUG"], False)
        self.assertIn("insecure", settings["SECRET_KEY"])

    def test_only_the_test_command_is_exempt(self):
        for argv in (["manage.py", "migrate"], ["gunicorn", "strive.wsgi"], ["manage.py"]):
            with self.subTest(argv=argv):
                with self.assertRaises(ImproperlyConfigured):
                    load_settings({}, argv=argv)


@override_settings(DEBUG=False, ALLOWED_HOSTS=["strive.example.edu"])
class DebugOffPagesTests(SimpleTestCase):
    """With debug off, users get the custom error pages, never Django's debug page."""

    databases = "__all__"

    def test_an_unknown_url_gets_the_custom_404(self):
        response = Client(HTTP_HOST="strive.example.edu").get("/no/such/page/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Page not found", status_code=404)
        self.assertNotContains(response, "URLconf", status_code=404)

    def test_an_unhandled_error_gets_the_custom_500(self):
        client = Client(HTTP_HOST="strive.example.edu", raise_request_exception=False)
        with mock.patch("django.contrib.auth.views.LoginView.get", side_effect=RuntimeError("boom-xyz")):
            response = client.get("/accounts/login/")
        self.assertEqual(response.status_code, 500)
        self.assertContains(response, "Something went wrong", status_code=500)
        for leaked in ("Traceback", "boom-xyz", "RuntimeError"):
            self.assertNotContains(response, leaked, status_code=500)

    def test_a_rejected_host_gets_no_debug_page(self):
        response = Client(HTTP_HOST="evil.example.com").get("/accounts/login/")
        self.assertEqual(response.status_code, 400)
        for leaked in ("DisallowedHost", "Traceback", "ALLOWED_HOSTS"):
            self.assertNotContains(response, leaked, status_code=400)
