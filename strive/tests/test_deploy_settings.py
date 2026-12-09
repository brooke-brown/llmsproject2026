"""Tests for T-28 (#210): the settings a Render deployment needs, all read from the environment.

Like test_settings.py, each test runs a fresh copy of `strive/settings.py`, so nothing here
changes the settings the rest of the suite runs with.
"""

from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import Client, TestCase, SimpleTestCase, override_settings
from django.urls import reverse

from core.models import User
from strive.tests.test_settings import load_settings

KEY = {"DJANGO_SECRET_KEY": "sample-key-for-tests"}
PROJECT_FOLDER = Path(__file__).resolve().parent.parent.parent


class DatabasePathTests(SimpleTestCase):
    def test_the_database_is_in_the_project_folder_when_unset(self):
        name = load_settings(KEY)["DATABASES"]["default"]["NAME"]
        self.assertEqual(Path(name), PROJECT_FOLDER / "db.sqlite3")

    def test_the_database_path_is_read_from_the_environment(self):
        env = {**KEY, "STRIVE_DATABASE_PATH": "/var/data/db.sqlite3"}
        name = load_settings(env)["DATABASES"]["default"]["NAME"]
        self.assertEqual(Path(name), Path("/var/data/db.sqlite3"))

    def test_a_blank_path_counts_as_unset(self):
        env = {**KEY, "STRIVE_DATABASE_PATH": "  "}
        name = load_settings(env)["DATABASES"]["default"]["NAME"]
        self.assertEqual(Path(name), PROJECT_FOLDER / "db.sqlite3")


class StaticFilesTests(SimpleTestCase):
    def test_collectstatic_has_a_folder_to_write_to(self):
        self.assertEqual(
            Path(load_settings(KEY)["STATIC_ROOT"]), PROJECT_FOLDER / "staticfiles"
        )

    def test_whitenoise_serves_static_files_right_after_the_security_middleware(self):
        middleware = load_settings(KEY)["MIDDLEWARE"]
        self.assertEqual(middleware[0], "django.middleware.security.SecurityMiddleware")
        self.assertEqual(middleware[1], "whitenoise.middleware.WhiteNoiseMiddleware")


class HttpsTests(SimpleTestCase):
    def test_off_when_unset_so_runserver_works_over_plain_http(self):
        settings = load_settings(KEY)
        self.assertIsNone(settings.get("SECURE_PROXY_SSL_HEADER"))
        self.assertFalse(settings.get("SESSION_COOKIE_SECURE", False))
        self.assertFalse(settings.get("CSRF_COOKIE_SECURE", False))

    def test_on_behind_an_https_proxy(self):
        env = {**KEY, "DJANGO_HTTPS": "1", "DJANGO_ALLOWED_HOSTS": "strive.example.edu"}
        settings = load_settings(env)
        self.assertEqual(settings["SECURE_PROXY_SSL_HEADER"], ("HTTP_X_FORWARDED_PROTO", "https"))
        self.assertIs(settings["SESSION_COOKIE_SECURE"], True)
        self.assertIs(settings["CSRF_COOKIE_SECURE"], True)
        self.assertEqual(settings["CSRF_TRUSTED_ORIGINS"], ["https://strive.example.edu"])

    def test_anything_but_a_true_value_leaves_it_off(self):
        for value in ("", "0", "no", "https"):
            with self.subTest(value=value):
                settings = load_settings({**KEY, "DJANGO_HTTPS": value})
                self.assertIsNone(settings.get("SECURE_PROXY_SSL_HEADER"))


class RenderHostTests(SimpleTestCase):
    def test_render_s_own_host_name_is_allowed(self):
        env = {
            **KEY,
            "DJANGO_ALLOWED_HOSTS": "strive.example.edu",
            "RENDER_EXTERNAL_HOSTNAME": "strive.onrender.com",
        }
        self.assertEqual(
            load_settings(env)["ALLOWED_HOSTS"], ["strive.example.edu", "strive.onrender.com"]
        )

    def test_it_is_a_trusted_origin_behind_https(self):
        env = {**KEY, "DJANGO_HTTPS": "1", "RENDER_EXTERNAL_HOSTNAME": "strive.onrender.com"}
        self.assertEqual(
            load_settings(env)["CSRF_TRUSTED_ORIGINS"], ["https://strive.onrender.com"]
        )


class TrustedProxiesTests(SimpleTestCase):
    def test_zero_when_unset(self):
        self.assertEqual(load_settings(KEY)["LOGIN_TRUSTED_PROXIES"], 0)

    def test_read_from_the_environment(self):
        env = {**KEY, "LOGIN_TRUSTED_PROXIES": " 2 "}
        self.assertEqual(load_settings(env)["LOGIN_TRUSTED_PROXIES"], 2)

    def test_a_value_that_is_not_a_whole_number_refuses_to_start_and_names_the_variable(self):
        for value in ("one", "-1", "1.5"):
            with self.subTest(value=value):
                with self.assertRaisesMessage(ImproperlyConfigured, "LOGIN_TRUSTED_PROXIES"):
                    load_settings({**KEY, "LOGIN_TRUSTED_PROXIES": value})


@override_settings(
    DEBUG=False,
    ALLOWED_HOSTS=["strive.example.edu"],
    SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
    SESSION_COOKIE_SECURE=True,
    CSRF_COOKIE_SECURE=True,
)
class LoginBehindHttpsProxyTests(TestCase):
    """The proxy ends HTTPS and forwards plain HTTP: a login form post must still pass CSRF."""

    def test_a_user_can_log_in(self):
        User.objects.create_user(username="ada-dev", password="a-sample-password", github_login="ada-dev")
        client = Client(
            enforce_csrf_checks=True,
            HTTP_HOST="strive.example.edu",
            HTTP_X_FORWARDED_PROTO="https",
        )
        page = client.get(reverse("login"))
        token = page.cookies["csrftoken"]
        self.assertTrue(token["secure"])
        response = client.post(
            reverse("login"),
            {
                "username": "ada-dev",
                "password": "a-sample-password",
                "csrfmiddlewaretoken": token.value,
            },
            HTTP_ORIGIN="https://strive.example.edu",
            HTTP_REFERER="https://strive.example.edu/accounts/login/",
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.cookies["sessionid"]["secure"])
