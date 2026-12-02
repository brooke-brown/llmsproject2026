"""Tests for US-49 (#167): retry failed summaries from any session.

Which students failed for a team is saved in the database, not the browser session, so any
instructor or TA of the course can retry after logging out, or when a colleague started the run.
`ingest` and `generate_sprint_summary` are mocked, as in the other generation tests.
"""

from django.test import Client
from django.urls import reverse

from core.models import Enrollment, TeamMembership

from dashboard import services

from .test_course_overview import enroll, make_user, overview_url
from .test_generate_summary import page_messages, retry_url, team_article
from .test_sprint_generation import SprintGenerationFixture

Role = Enrollment.Role


def failed_row(team):
    from dashboard.models import FailedSummaries

    return FailedSummaries.objects.filter(team=team).first()


class SavedInTheDatabaseTests(SprintGenerationFixture):
    def test_a_failed_run_saves_who_failed_for_the_team_and_sprint(self):
        self.fail_for(self.grace)
        self.post(self.ended)
        row = failed_row(self.team)
        self.assertEqual(row.sprint, self.ended)
        self.assertEqual(row.student_ids, [self.grace.id])

    def test_nothing_is_kept_in_the_session_any_more(self):
        self.fail_for(self.grace)
        self.post(self.ended)
        self.assertNotIn("failed_summaries", self.client.session)
        self.assertFalse(hasattr(services, "RETRY_SESSION_KEY"))

    def test_a_run_where_everyone_succeeds_saves_nothing(self):
        self.post(self.ended)
        self.assertIsNone(failed_row(self.team))

    def test_an_ingest_failure_leaves_the_saved_failures_as_they_were(self):
        from ingest.services import IngestError

        self.fail_for(self.grace)
        self.post(self.ended)
        self.ingest.side_effect = IngestError("GitHub is down.")
        self.post(self.ended)
        self.assertEqual(failed_row(self.team).student_ids, [self.grace.id])

    def test_deleting_the_sprint_or_the_team_removes_the_saved_failures(self):
        from dashboard.models import FailedSummaries

        self.fail_for(self.grace)
        self.post(self.ended)
        self.ended.delete()
        self.assertFalse(FailedSummaries.objects.exists())


class AnyInstructorOrTaCanRetryTests(SprintGenerationFixture):
    def setUp(self):
        super().setUp()
        self.colleague = make_user("sample-colleague", "Cole", "Instructor")
        enroll(self.colleague, self.course, Role.INSTRUCTOR)
        self.ta = make_user("sample-ta", "Tess", "Assistant")
        enroll(self.ta, self.course, Role.TA)
        self.fail_for(self.grace)
        self.post(self.ended)  # The first instructor starts the run, and it fails for Grace.
        self.generate.side_effect = self.save_summary
        self.generate.reset_mock()
        self.ingest.reset_mock()

    def overview_as(self, user):
        client = Client()
        client.force_login(user)
        return client, client.get(overview_url(self.course.id)).content.decode()

    def test_a_colleague_who_did_not_start_the_run_sees_the_retry_button(self):
        for user in (self.colleague, self.ta):
            _, html = self.overview_as(user)
            self.assertIn("Retry failed summaries", team_article(html, "Team Alpha"), user)

    def test_the_button_is_still_there_after_logging_out_and_back_in(self):
        self.client.logout()
        self.client.force_login(self.instructor)
        html = self.client.get(overview_url(self.course.id)).content.decode()
        self.assertIn("Retry failed summaries", team_article(html, "Team Alpha"))

    def test_a_colleague_retry_writes_only_the_failed_student_for_that_sprint_without_ingest(self):
        client, _ = self.overview_as(self.colleague)
        response = client.post(retry_url(self.team.id), follow=True)
        self.ingest.assert_not_called()
        self.assertEqual(
            [call.args for call in self.generate.call_args_list],
            [(self.grace, self.team, self.ended)],
        )
        self.assertIn("Generated summaries for 1 student", page_messages(response))

    def test_a_tas_retry_works_too(self):
        client, _ = self.overview_as(self.ta)
        client.post(retry_url(self.team.id))
        self.assertEqual(self.generate.call_count, 1)

    def test_students_never_see_the_button_or_the_list(self):
        client = Client()
        client.force_login(self.grace)
        self.assertEqual(client.get(overview_url(self.course.id)).status_code, 403)
        self.assertEqual(client.post(retry_url(self.team.id)).status_code, 403)
        html = client.get(reverse("dashboard:student_home")).content.decode()
        self.assertNotIn("Retry failed summaries", html)
        self.assertNotIn("couldn't generate", html.lower())


class ClearingAndReplacingTests(SprintGenerationFixture):
    def test_a_retry_that_succeeds_for_everyone_clears_the_saved_failures(self):
        self.fail_for(self.grace)
        self.post(self.ended)
        self.generate.side_effect = self.save_summary
        self.client.post(retry_url(self.team.id))
        self.assertIsNone(failed_row(self.team))
        html = self.client.get(overview_url(self.course.id)).content.decode()
        self.assertNotIn("Retry failed summaries", team_article(html, "Team Alpha"))

    def test_a_retry_that_still_fails_keeps_only_who_still_failed(self):
        self.fail_for(self.grace, self.ada)
        self.post(self.ended)
        self.assertCountEqual(failed_row(self.team).student_ids, [self.ada.id, self.grace.id])
        self.fail_for(self.grace)  # Ada works this time.
        self.client.post(retry_url(self.team.id))
        self.assertEqual(failed_row(self.team).student_ids, [self.grace.id])

    def test_a_full_run_that_succeeds_clears_earlier_failures(self):
        self.fail_for(self.grace)
        self.post(self.ended)
        self.generate.side_effect = self.save_summary
        self.post(self.ended)
        self.assertIsNone(failed_row(self.team))

    def test_a_newer_runs_failures_replace_the_older_ones(self):
        self.fail_for(self.grace)
        self.post(self.ended)
        self.fail_for(self.ada)
        self.post(self.running)
        row = failed_row(self.team)
        self.assertEqual(row.sprint, self.running)
        self.assertEqual(row.student_ids, [self.ada.id])

    def test_a_student_who_left_the_team_is_skipped_and_the_failure_is_cleared(self):
        self.fail_for(self.grace)
        self.post(self.ended)
        TeamMembership.objects.filter(user=self.grace, team=self.team).delete()
        self.generate.side_effect = self.save_summary
        self.generate.reset_mock()
        response = self.client.post(retry_url(self.team.id), follow=True)
        self.generate.assert_not_called()
        self.assertIn("Nobody left to retry", page_messages(response))
        self.assertIsNone(failed_row(self.team))

    def test_retrying_with_nothing_saved_runs_nothing(self):
        response = self.client.post(retry_url(self.team.id), follow=True)
        self.assertIn("has no failed summaries to retry", page_messages(response))
        self.generate.assert_not_called()
        self.ingest.assert_not_called()
