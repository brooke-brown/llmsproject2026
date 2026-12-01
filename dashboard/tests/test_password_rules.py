"""Tests for US-55 (#173): see the password rules as I type.

The rules are relaxed (no more "too similar to your username"), the password change page lists
them with live checks, and a password the server still rejects shows its error under the new
password field. Django tests can only check the markup and the server's behaviour, so the live
checks are verified by hand in the PR.

Every user here is made up.
"""

import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from core import services as setup

User = get_user_model()
CURRENT = "Current-pass-9"
RULES = ("At least 8 characters", "Not only numbers", "Not a common password")


def password_page(user=None, must_change=False):
    user = user or User.objects.create_user("sample-casey", password=CURRENT, github_login="sample-casey")
    user.must_change_password = must_change
    user.save()
    client = Client()
    client.force_login(user)
    return client, user


def change(client, new, confirm=None, old=CURRENT):
    return client.post(
        reverse("password_change"),
        {"old_password": old, "new_password1": new, "new_password2": new if confirm is None else confirm},
    )


class RelaxedRulesTests(TestCase):
    def test_the_similarity_validator_is_gone_and_the_other_three_stay(self):
        names = [v["NAME"].rsplit(".", 1)[-1] for v in settings.AUTH_PASSWORD_VALIDATORS]
        self.assertNotIn("UserAttributeSimilarityValidator", names)
        self.assertCountEqual(
            names, ["MinimumLengthValidator", "CommonPasswordValidator", "NumericPasswordValidator"]
        )

    def test_the_minimum_length_is_one_setting_shared_with_the_page(self):
        (length,) = [
            v for v in settings.AUTH_PASSWORD_VALIDATORS if v["NAME"].endswith("MinimumLengthValidator")
        ]
        self.assertEqual(length["OPTIONS"]["min_length"], settings.PASSWORD_MIN_LENGTH)
        self.assertEqual(settings.PASSWORD_MIN_LENGTH, 8)

    def test_a_password_like_the_username_is_now_accepted(self):
        user = User(username="sample-casey", github_login="sample-casey", first_name="Casey")
        validate_password("sample-casey1", user=user)
        validate_password("casey-example-9", user=user)

    def test_the_other_rules_still_refuse(self):
        for password, words in (
            ("short1x", "too short"),
            ("password123", "too common"),
            ("83749283749", "entirely numeric"),
        ):
            with self.subTest(password=password), self.assertRaises(ValidationError) as caught:
                validate_password(password)
            self.assertIn(words, " ".join(caught.exception.messages))


class SameRulesEverywhereTests(TestCase):
    def test_the_password_change_page_accepts_a_username_like_password(self):
        client, user = password_page()
        response = change(client, "sample-casey1")
        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.check_password("sample-casey1"))

    def test_a_temporary_password_like_the_username_is_accepted(self):
        student = User.objects.create_user("sample-dee", github_login="sample-dee")
        setup.set_temporary_password(student, "sample-dee1")
        self.assertTrue(student.check_password("sample-dee1"))

    def test_a_temporary_password_that_breaks_a_remaining_rule_is_still_refused(self):
        student = User.objects.create_user("sample-dee", github_login="sample-dee")
        for password in ("short1x", "password123", "83749283749"):
            with self.subTest(password=password), self.assertRaises(setup.ProjectSetupError):
                setup.set_temporary_password(student, password)

    def test_generated_passwords_still_pass_the_rules(self):
        student = User.objects.create_user("sample-eli", github_login="sample-eli")
        for _ in range(50):
            password = setup._random_valid_password(student)
            validate_password(password, user=student)


class ChecklistMarkupTests(TestCase):
    def page(self, **kwargs):
        client, _ = password_page(**kwargs)
        return client.get(reverse("password_change")).content.decode()

    def test_the_three_rules_are_listed_under_the_new_password_field(self):
        html = self.page()
        field = html.index('id="id_new_password1"')
        confirm = html.index('id="id_new_password2"')
        for rule in RULES:
            self.assertTrue(field < html.index(rule) < confirm, rule)

    def test_the_common_password_rule_says_it_is_checked_when_you_save(self):
        html = self.page()
        item = re.search(r"<li[^>]*>[^<]*Not a common password.*?</li>", html, re.S).group(0)
        self.assertIn("Checked when you save", item)

    def test_passwords_match_is_listed_under_the_confirm_field(self):
        html = self.page()
        self.assertGreater(html.index("Passwords match"), html.index('id="id_new_password2"'))

    def test_the_checklist_is_announced_politely_to_screen_readers(self):
        self.assertGreaterEqual(self.page().count('aria-live="polite"'), 2)  # Rules and match.

    def test_the_checklist_is_plain_text_without_javascript(self):
        html = self.page()
        self.assertNotRegex(html, r"<(ul|li|p)[^>]*data-rule[^>]*\bhidden\b")
        before_noscript = html.split("<noscript")[0]
        for rule in RULES:
            self.assertIn(rule, before_noscript)

    def test_the_script_is_inline_vanilla_and_names_each_state_in_words_not_just_colour(self):
        html = self.page()
        script = re.search(r"<script>(.*?)</script>", html[html.index("Passwords match") :], re.S).group(1)
        self.assertNotIn("src=", script)
        self.assertIn("not met", script)
        self.assertIn("met", script)

    def test_the_script_is_only_on_this_page(self):
        login = Client().get(reverse("login")).content.decode()
        self.assertNotIn("data-rule", login)

    def test_it_is_there_for_a_forced_change_too(self):
        html = self.page(must_change=True)
        for rule in RULES:
            self.assertIn(rule, html)

    def test_the_minimum_length_in_the_checklist_comes_from_the_setting(self):
        self.assertIn(f"At least {settings.PASSWORD_MIN_LENGTH} characters", self.page())


class ServerErrorPlacementTests(TestCase):
    def setUp(self):
        self.client, self.user = password_page()

    def errors(self, response):
        return response.context["form"].errors

    def under_the_new_password_field(self, response, words):
        html = response.content.decode()
        start = html.index('id="id_new_password1"')
        end = html.index('id="id_new_password2"')
        self.assertIn(words, html[start:end])

    def test_a_too_short_password_shows_its_error_under_the_new_password_field(self):
        response = change(self.client, "short1x")
        self.assertIn("too short", " ".join(self.errors(response)["new_password1"]))
        self.assertNotIn("new_password2", self.errors(response))
        self.under_the_new_password_field(response, "too short")

    def test_every_remaining_rule_does_the_same(self):
        for password, words in (("password123", "too common"), ("83749283749", "entirely numeric")):
            with self.subTest(rule=words):
                response = change(self.client, password)
                self.assertIn(words, " ".join(self.errors(response)["new_password1"]))
                self.under_the_new_password_field(response, words)

    def test_a_mismatch_is_shown_under_the_confirm_field(self):
        response = change(self.client, "A-long-new-pass-1", confirm="A-long-new-pass-2")
        self.assertIn("new_password2", self.errors(response))
        self.assertNotIn("new_password1", self.errors(response))

    def test_a_wrong_old_password_is_still_shown_under_the_old_password_field(self):
        response = change(self.client, "A-long-new-pass-1", old="not-it")
        self.assertIn("old_password", self.errors(response))

    def test_an_error_is_shown_once_not_also_at_the_top_of_the_page(self):
        response = change(self.client, "short1x")
        self.assertEqual(response.content.decode().count("too short"), 1)

    def test_a_good_password_is_saved_and_the_forced_change_ends(self):
        self.user.must_change_password = True
        self.user.save()
        response = change(self.client, "A-long-new-pass-1")
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertFalse(self.user.must_change_password)
