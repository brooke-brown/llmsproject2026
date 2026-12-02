"""Measure how stable a finished sprint's flags are (T-24, #163).

    python manage.py flag_stability <team_id> <sprint_id> [--runs 5]

Generates every student's summary for the sprint `--runs` times, from the artifacts already
ingested (it never ingests, so every run sees the same input), and prints each student's share
and flag severity on every run, then each student's spread. Each run calls the LLM once per
student per chunk, and replaces the team's summaries for the sprint; flags are recomputed at the
end, so they match the last run.

Only shares and severities are printed, never claim text: summaries are education records.
Run it only on a team that's fine to use, such as our own repo or a seeded team.
"""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.models import Sprint, Team
from dashboard.flags import compute_flags, low_requirement_share, sprint_shares
from ingest.services import REPORTING_TIME_ZONE
from summaries.llm import LLMError
from summaries.services import generate_sprint_summary

SEVERITIES = ("flag", "warning", "none")


class Command(BaseCommand):
    help = "Generate one finished sprint several times for one team and report how shares and flags vary."

    def add_arguments(self, parser):
        parser.add_argument("team_id", type=int)
        parser.add_argument("sprint_id", type=int)
        parser.add_argument("--runs", type=int, default=5, help="How many times to generate (default 5).")

    def handle(self, *args, team_id, sprint_id, runs, **options):
        if runs < 1:
            raise CommandError("--runs must be at least 1.")
        team = Team.objects.filter(pk=team_id).first()
        if team is None:
            raise CommandError(f"No team with ID {team_id}.")
        sprint = Sprint.objects.filter(pk=sprint_id).first()
        if sprint is None:
            raise CommandError(f"No sprint with ID {sprint_id}.")
        if sprint.project_id != team.project_id:
            raise CommandError(f"{sprint.name} belongs to a different project than {team.name}.")
        today = timezone.now().astimezone(REPORTING_TIME_ZONE).date()
        if sprint.end_date >= today:
            raise CommandError(f"{sprint.name} hasn't ended, so its flags can't be measured yet.")

        students = sorted(
            (membership.user for membership in team.memberships.select_related("user")),
            key=lambda student: student.github_login,
        )
        shares_by_student = {student.id: [] for student in students}
        severities_by_student = {student.id: [] for student in students}

        for run in range(1, runs + 1):
            for student in students:
                try:
                    generate_sprint_summary(student, team, sprint)
                except LLMError as error:
                    raise CommandError(
                        f"Run {run}: couldn't generate {student.github_login}'s summary: {error}"
                    ) from error
            shares = sprint_shares(team, sprint)
            severities = {flag.user_id: flag.severity for flag in low_requirement_share(team, sprint)}
            for student in students:
                severities_by_student[student.id].append(severities.get(student.id, "none"))
            if shares is None:
                self.stdout.write(f"Run {run}: no requirement-tied work")
                continue
            parts = []
            for student in students:
                shares_by_student[student.id].append(shares[student.id])
                parts.append(
                    f"{student.github_login} {_percent(shares[student.id])} "
                    f"{severities.get(student.id, 'none')}"
                )
            self.stdout.write(f"Run {run}: " + ", ".join(parts))

        self.stdout.write("Spread:")
        for student in students:
            shares = shares_by_student[student.id]
            spread = (
                f"{_percent(min(shares))} to {_percent(max(shares))}"
                if shares else "no requirement-tied work in any run"
            )
            counts = ", ".join(
                f"{severity} {severities_by_student[student.id].count(severity)}"
                for severity in SEVERITIES
            )
            self.stdout.write(f"{student.github_login}: {spread}; {counts}")

        compute_flags(team)


def _percent(share):
    return f"{round(share * 100)}%"
