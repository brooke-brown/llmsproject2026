"""Tests for US-52 (#170): record offline hours as whole numbers.

Hours are optional and run from 1 to 24. They show as "3 hours" or "1 hour" everywhere, and
existing fractional values are rounded to the nearest whole hour by a data migration, with
anything under 1 becoming 1, keeping each contribution and its confirmations.
"""

import re
from decimal import Decimal

from django.db import connection, models
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from contributions.models import Contribution, Corroboration

from .test_confirm_contributions import team_list_url
from .test_offline_contributions import (
    VALID,
    OfflineContributionsTestCase,
    add_url,
    edit_url,
    list_url,
    page_text,
    without,
)
from .test_see_offline_contributions import SeeContributionsTestCase


def hours_input(response):
    """The attributes of the add or edit form's hours field, as a dict."""
    match = re.search(r"<input\b[^>]*\bname=\"hours\"[^>]*>", page_text(response))
    assert match, "the form has no hours field"
    return dict(re.findall(r'([\w-]+)="([^"]*)"', match.group(0)))


class HoursFieldTests(OfflineContributionsTestCase):
    def test_the_model_stores_a_small_whole_number(self):
        from contributions import models as contribution_models

        field = Contribution._meta.get_field("hours")
        self.assertIsInstance(field, models.PositiveSmallIntegerField)
        self.assertEqual((contribution_models.MIN_HOURS, contribution_models.MAX_HOURS), (1, 24))

    def test_the_browser_field_is_a_number_input_that_steps_by_one(self):
        attrs = hours_input(self.client.get(add_url(self.project.id)))
        self.assertEqual(attrs["type"], "number")
        self.assertEqual((attrs["step"], attrs["min"], attrs["max"]), ("1", "1", "24"))

    def test_the_edit_form_steps_by_one_too(self):
        contribution = self.make_contribution(hours=3)
        attrs = hours_input(self.client.get(edit_url(contribution.pk)))
        self.assertEqual(attrs["step"], "1")
        self.assertEqual(attrs["value"], "3")

    def test_whole_numbers_from_one_to_twenty_four_are_accepted(self):
        for hours in ("1", "12", "24"):
            with self.subTest(hours=hours):
                Contribution.objects.all().delete()
                response = self.client.post(add_url(self.project.id), {**VALID, "hours": hours})
                self.assertRedirects(response, list_url(self.project.id))
                self.assertEqual(Contribution.objects.get().hours, int(hours))

    def test_hours_stay_optional(self):
        for data in (without(VALID, "hours"), {**VALID, "hours": ""}):
            with self.subTest(data=data):
                Contribution.objects.all().delete()
                self.client.post(add_url(self.project.id), data)
                self.assertIsNone(Contribution.objects.get().hours)

    def test_a_decimal_is_rejected_with_a_clear_message_and_what_was_typed_is_kept(self):
        for hours in ("1.5", "0.5", "2.25"):
            with self.subTest(hours=hours):
                response = self.client.post(add_url(self.project.id), {**VALID, "hours": hours})
                self.assertEqual(response.status_code, 200)
                self.assertIn("whole number", page_text(response))
                self.assertEqual(hours_input(response)["value"], hours)
                self.assertFalse(Contribution.objects.exists())

    def test_a_number_outside_one_to_twenty_four_is_rejected(self):
        for hours in ("0", "25", "-1", "100"):
            with self.subTest(hours=hours):
                response = self.client.post(add_url(self.project.id), {**VALID, "hours": hours})
                self.assertEqual(response.status_code, 200)
                self.assertIn("between 1 and 24", page_text(response))
                self.assertEqual(hours_input(response)["value"], hours)
                self.assertFalse(Contribution.objects.exists())

    def test_editing_follows_the_same_rules(self):
        contribution = self.make_contribution(hours=2)
        response = self.client.post(edit_url(contribution.pk), {**VALID, "hours": "1.5"})
        self.assertIn("whole number", page_text(response))
        contribution.refresh_from_db()
        self.assertEqual(contribution.hours, 2)

        self.client.post(edit_url(contribution.pk), {**VALID, "hours": "5"})
        contribution.refresh_from_db()
        self.assertEqual(contribution.hours, 5)

    def test_the_model_refuses_a_value_outside_the_range_too(self):
        from django.core.exceptions import ValidationError

        for hours in (0, 25):
            with self.subTest(hours=hours), self.assertRaises(ValidationError) as caught:
                self.make_contribution(hours=hours).full_clean()
            self.assertIn("hours", caught.exception.message_dict)


class HoursShownAsWholeNumbersTests(OfflineContributionsTestCase):
    def test_the_students_list_says_3_hours_and_1_hour(self):
        three = self.make_contribution(hours=3)
        one = self.make_contribution(hours=1, description="Something else.")
        response = self.client.get(list_url(self.project.id))
        self.assertIn("3 hours", self.row(response, three))
        self.assertNotIn("3.00", self.row(response, three))
        self.assertRegex(self.row(response, one), r"\b1 hour\b(?!s)")

    def test_a_contribution_with_no_hours_shows_none(self):
        contribution = self.make_contribution(hours=None)
        row = self.row(self.client.get(list_url(self.project.id)), contribution)
        self.assertNotRegex(row, r"\bhours?\b")

    def test_the_teammates_list_shows_whole_hours(self):
        contribution = self.make_contribution(student=self.student_b, hours=2)
        row = self.row(self.client.get(team_list_url(self.project.id)), contribution)
        self.assertIn("2 hours", row)
        self.assertNotIn("2.00", row)


class HoursOnStaffPagesTests(SeeContributionsTestCase):
    def test_the_team_page_shows_whole_hours(self):
        contribution = self.make_contribution(hours=4)
        text = self.team_row(contribution).text
        self.assertIn("4 hours", text)
        self.assertNotIn("4.00", text)

    def test_the_summary_page_shows_whole_hours(self):
        summary = self.summary_for(self.student_a)
        self.make_contribution(hours=1)
        text = self.summary_section(summary).text
        self.assertRegex(text, r"\b1 hour\b(?!s)")


LAST_BEFORE = ("contributions", "0002_limit_description_length")


class RoundingMigrationTests(TransactionTestCase):
    """Starts from the schema with fractional hours and runs every migration from there."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        from core.models import Course, Project, Team

        course = Course.objects.create(name="Course")
        project = Project.objects.create(course=course, name="Project")
        self.team = Team.objects.create(project=project, name="Team")
        User = get_user_model()
        self.student = User.objects.create_user("s", password="x", github_login="s")
        self.mate = User.objects.create_user("m", password="x", github_login="m")

        executor = MigrationExecutor(connection)
        executor.migrate([LAST_BEFORE])
        self.addCleanup(self.migrate_to_latest)
        self.old_apps = executor.loader.project_state([LAST_BEFORE]).apps

    def migrate_to_latest(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def old_contribution(self, hours):
        return self.old_apps.get_model("contributions", "Contribution").objects.create(
            team_id=self.team.pk,
            student_id=self.student.pk,
            date="2026-08-12",
            category="meeting",
            description="Work.",
            hours=None if hours is None else Decimal(hours),
        )

    def test_hours_round_to_the_nearest_whole_hour_and_under_one_becomes_one(self):
        cases = [
            ("1.50", 2), ("2.50", 3), ("2.40", 2), ("0.25", 1), ("0.49", 1),
            ("0.75", 1), ("3", 3), ("23.50", 24), ("24", 24), (None, None),
        ]
        ids = [(self.old_contribution(hours).pk, expected) for hours, expected in cases]

        self.migrate_to_latest()

        for pk, expected in ids:
            self.assertEqual(Contribution.objects.get(pk=pk).hours, expected, pk)

    def test_a_rounded_contribution_keeps_its_confirmations(self):
        pk = self.old_contribution("1.50").pk
        self.old_apps.get_model("contributions", "Corroboration").objects.create(
            contribution_id=pk, teammate_id=self.mate.pk
        )

        self.migrate_to_latest()

        self.assertEqual(Contribution.objects.get(pk=pk).hours, 2)
        self.assertEqual(Corroboration.objects.filter(contribution_id=pk).count(), 1)

    def test_it_can_be_reversed(self):
        pk = self.old_contribution("1.50").pk
        self.migrate_to_latest()

        executor = MigrationExecutor(connection)
        executor.migrate([LAST_BEFORE])
        old = MigrationExecutor(connection).loader.project_state([LAST_BEFORE]).apps
        self.assertEqual(old.get_model("contributions", "Contribution").objects.get(pk=pk).hours, Decimal("2"))
