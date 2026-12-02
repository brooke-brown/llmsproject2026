"""Tests for US-61 (#179): email students their temporary passwords.

Confirming "Generate student passwords" opens a page with an Email link for each student, which
opens the instructor's own email app with the message written, and a Download CSV link with the
same file as US-44. STRIVE sends no email. The passwords exist only in that one response, never
saved or logged, and reloading or coming back doesn't show them again.

Every student here is made up.
"""

import re
from html import unescape
from urllib.parse import parse_qs, unquote, urlparse

from django.contrib.auth import get_user_model
from django.urls import reverse

from core import services as setup
from core.models import Enrollment
from core.tests.test_temp_passwords import PasswordFixture

from .test_course_overview import enroll
from .test_temp_password_views import csv_text, generate_url, passwords_url, post_generate, start

User = get_user_model()


def page_rows(response):
    """The result page's rows, as {github_login: row HTML}."""
    html = response.content.decode()
    return {login: body for login, body in re.findall(r'<tr data-row="([^"]+)">(.*?)</tr>', html, re.S)}


def mailto(row_html):
    link = re.search(r'<a\b[^>]*\bhref="(mailto:[^"]*)"', row_html)
    return unescape(link.group(1)) if link else None


def message(link):
    """The parts of a mailto link: (address, subject, body)."""
    parsed = urlparse(link)
    query = parse_qs(parsed.query, keep_blank_values=True)
    return unquote(parsed.path), query["subject"][0], query["body"][0]


class EmailFixture(PasswordFixture):
    def setUp(self):
        super().setUp()
        for user, address in ((self.new, "new.student@example.com"), (self.waiting, "wait.student@example.com")):
            user.email = address
            user.save()

    def generate(self, **extra):
        return post_generate(self.client, self.project.id, **extra)


class ResultPageTests(EmailFixture):
    def test_confirming_opens_a_page_not_only_a_download(self):
        response = self.generate()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"].split(";")[0], "text/html")
        self.assertNotIn("attachment", response.get("Content-Disposition", ""))

    def test_it_lists_each_student_with_their_team_name_and_email(self):
        response = self.generate()
        rows = page_rows(response)
        self.assertEqual(set(rows), {"new-student", "waiting-student"})
        new = rows["new-student"]
        for text in (self.team.name, "Sam Sample", "new.student@example.com"):
            self.assertIn(text, new)

    def test_each_student_has_an_email_link(self):
        rows = page_rows(self.generate())
        for login in rows:
            self.assertIsNotNone(mailto(rows[login]), login)
            self.assertIn("Email", rows[login])


class EmailLinkTests(EmailFixture):
    def link_for(self, login="new-student", **extra):
        response = self.generate(**extra)
        self.last_response = response
        return mailto(page_rows(response)[login])

    def test_the_link_is_addressed_to_the_student_with_the_subject(self):
        address, subject, _ = message(self.link_for())
        self.assertEqual(address, "new.student@example.com")
        self.assertEqual(subject, "Your STRIVE login")

    def test_the_body_has_the_login_url_the_username_and_the_temporary_password(self):
        link = self.link_for()
        _, _, body = message(link)
        password = {r["github_login"]: r["temporary_password"] for r in __import__("csv").DictReader(__import__("io").StringIO(csv_text(self.last_response)))}["new-student"]
        self.assertIn("http://testserver" + reverse("login"), body)
        self.assertIn("new-student", body)
        self.assertIn(password, body)
        self.assertIn("choose your own password", body)

    def test_the_password_in_the_link_is_the_one_that_was_saved(self):
        _, _, body = message(self.link_for())
        password = re.search(r"Temporary password: (\S+)", body).group(1)
        self.new.refresh_from_db()
        self.assertTrue(self.new.check_password(password))
        self.assertTrue(self.new.must_change_password)

    def test_the_body_names_the_username_they_log_in_with_even_if_it_differs_from_github(self):
        User.objects.filter(pk=self.waiting.pk).update(username="old-style-login")
        _, _, body = message(self.link_for("waiting-student"))
        self.assertIn("Username: old-style-login", body)

    def test_the_link_is_url_encoded_so_any_name_or_address_is_safe(self):
        User.objects.filter(pk=self.new.pk).update(email="odd+tag&more@example.com", first_name="Zoë & Co")
        link = self.link_for()
        self.assertNotIn(" ", link)
        self.assertNotIn("\n", link)
        address, _, body = message(link)
        self.assertEqual(address, "odd+tag&more@example.com")

    def test_the_message_is_short_enough_for_email_apps(self):
        self.assertLess(len(self.link_for()), 600)


class MissingAddressTests(EmailFixture):
    def test_a_student_with_no_email_address_says_so_instead_of_a_link(self):
        User.objects.filter(pk=self.new.pk).update(email="")
        row = page_rows(post_generate(self.client, self.project.id))["new-student"]
        self.assertIn("No email address", row)
        self.assertIsNone(mailto(row))

    def test_an_account_that_cannot_be_given_a_password_has_no_link_even_with_an_address(self):
        ta = self.add_student("busy-student", self.team)
        ta.email = "busy@example.com"
        ta.set_unusable_password()
        ta.save()
        enroll(ta, self.other_course, Enrollment.Role.TA)
        row = page_rows(post_generate(self.client, self.project.id))["busy-student"]
        self.assertIsNone(mailto(row))
        self.assertIn("admin", row)


class OpenedMarkerTests(EmailFixture):
    def test_each_link_can_mark_its_row_opened_in_email_and_nothing_is_saved_server_side(self):
        response = post_generate(self.client, self.project.id)
        html = response.content.decode()
        row = page_rows(response)["new-student"]
        self.assertIn("Opened in email", row)
        self.assertIn("hidden", re.search(r'<[^>]*>[^<]*Opened in email', row).group(0))  # Hidden until clicked.
        self.assertIn("<script", html)
        script = re.search(r"<script[^>]*data-email-marker[^>]*>(.*?)</script>", html, re.S).group(1)
        self.assertIn("click", script)
        self.assertNotIn("fetch(", script)
        self.assertNotIn("XMLHttpRequest", script)
        self.assertNotIn("localStorage", script)


class DownloadTests(EmailFixture):
    def test_the_page_still_has_download_csv_with_the_same_file_as_before(self):
        response = post_generate(self.client, self.project.id)
        self.assertContains(response, "Download CSV")
        csv_content = csv_text(response)
        self.assertEqual(csv_content.splitlines()[0], ",".join(setup.PASSWORD_CSV_COLUMNS))
        self.assertIn("new-student", csv_content)
        self.assertIn("waiting-student", csv_content)

    def test_the_csv_is_built_into_the_page_so_no_second_request_is_needed(self):
        html = post_generate(self.client, self.project.id).content.decode()
        link = re.search(r'<a\b[^>]*\bhref="(data:text/csv[^"]*)"', html)
        self.assertIsNotNone(link)
        self.assertIn("download=", html)


class WarningTests(EmailFixture):
    def test_the_page_warns_the_passwords_disappear_and_to_send_or_download_first(self):
        text = unescape(post_generate(self.client, self.project.id).content.decode())
        self.assertIn("disappear", text)
        self.assertIn("reload", text)
        self.assertIn("send the emails or download the CSV first", text)

    def test_the_page_says_the_password_goes_into_the_instructors_email_app_and_sent_folder(self):
        text = unescape(post_generate(self.client, self.project.id).content.decode())
        self.assertIn("sent folder", text)

    def test_the_page_says_strive_sends_no_email_itself(self):
        text = unescape(post_generate(self.client, self.project.id).content.decode())
        self.assertIn("STRIVE doesn't send these", text)


class PasswordsStayUnsavedTests(EmailFixture):
    def test_the_response_is_never_cached(self):
        response = post_generate(self.client, self.project.id)
        self.assertIn("no-store", response["Cache-Control"])

    def test_nothing_is_logged_while_generating(self):
        with self.assertNoLogs():
            post_generate(self.client, self.project.id)

    def test_only_hashes_are_stored(self):
        response = post_generate(self.client, self.project.id)
        password = re.search(r"Temporary password: (\S+)", message(mailto(page_rows(response)["new-student"]))[2]).group(1)
        self.new.refresh_from_db()
        self.assertNotIn(password, self.new.password)

    def test_coming_back_to_the_confirm_page_does_not_show_them_again(self):
        response = post_generate(self.client, self.project.id)
        password = re.search(r"Temporary password: (\S+)", message(mailto(page_rows(response)["new-student"]))[2]).group(1)
        again = self.client.get(passwords_url(self.project.id))
        self.assertNotContains(again, password)

    def test_reloading_the_result_does_not_show_them_again_or_generate_new_ones(self):
        nonce = start(self.client, self.project.id)
        first = self.client.post(generate_url(self.project.id), {"nonce": nonce})
        password = re.search(r"Temporary password: (\S+)", message(mailto(page_rows(first)["new-student"]))[2]).group(1)
        reload = self.client.post(generate_url(self.project.id), {"nonce": nonce})
        self.assertEqual(reload.status_code, 200)
        self.assertNotContains(reload, password)
        self.assertContains(reload, "generate new ones")
        self.assertNotContains(reload, "mailto:")
        self.new.refresh_from_db()
        self.assertTrue(self.new.check_password(password))  # Nothing was regenerated.

    def test_a_post_with_no_token_does_not_generate_anything(self):
        response = self.client.post(generate_url(self.project.id))
        self.assertContains(response, "generate new ones")
        self.new.refresh_from_db()
        self.assertFalse(self.new.has_usable_password())

    def test_a_token_is_good_once_and_only_for_its_own_project(self):
        nonce = start(self.client, self.project.id)
        other = self.client.post(generate_url(self.project.id), {"nonce": nonce + "x"})
        self.assertContains(other, "generate new ones")
        self.new.refresh_from_db()
        self.assertFalse(self.new.has_usable_password())

    def test_two_open_tabs_can_each_confirm(self):
        first = start(self.client, self.project.id)
        second = start(self.client, self.project.id)
        self.assertNotEqual(first, second)
        self.assertContains(self.client.post(generate_url(self.project.id), {"nonce": first}), "mailto:")
        self.assertContains(self.client.post(generate_url(self.project.id), {"nonce": second}), "mailto:")


class AccessTests(EmailFixture):
    def test_only_instructors_can_generate_and_see_it(self):
        from django.test import Client

        from .test_course_overview import make_user

        ta = make_user("sample-ta")
        enroll(ta, self.course, Enrollment.Role.TA)
        for user in (ta, self.grace, make_user("sample-outsider")):
            client = Client()
            client.force_login(user)
            self.assertEqual(client.get(passwords_url(self.project.id)).status_code, 403, user)
            self.assertEqual(client.post(generate_url(self.project.id), {"nonce": "x"}).status_code, 403, user)
        self.new.refresh_from_db()
        self.assertFalse(self.new.has_usable_password())
