from datetime import timedelta

from django.conf import settings
from django.db import models

from core.models import Sprint, Team


class Flag(models.Model):
    """A notice that a team's work looks imbalanced, raised by a rule in flags.py.

    Flags are derived data: compute_flags replaces a team's flags each time it runs,
    so nobody edits them by hand.
    """

    class Severity(models.TextChoices):
        WARNING = "warning", "Warning"
        FLAG = "flag", "Flag"

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="flags")
    # The student the flag is about. Empty for a flag about the whole team.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="flags",
        null=True,
        blank=True,
    )
    # Names the rule that raised it, such as "low-share-week".
    rule = models.SlugField(max_length=50)
    # Shown to instructors. Describes observable activity only.
    reason = models.TextField()
    severity = models.CharField(max_length=20, choices=Severity.choices)
    # The sprint the rule looked at. Each sprint keeps its own flags.
    sprint = models.ForeignKey(Sprint, on_delete=models.CASCADE, related_name="flags")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(severity__in=["warning", "flag"]),
                name="dashboard_flag_severity_valid",
            ),
        ]

    def __str__(self):
        return f"{self.rule} on {self.team}, {self.sprint.name}"


class FlagDispute(models.Model):
    """A student's explanation of a flag or warning about them, and the instructor's decision.

    It isn't linked to a Flag row, because compute_flags replaces a team's flags on every run.
    It matches its flag by team, student, rule and sprint instead (see services.dispute_for), and
    keeps the flag's reason and severity as they were when the student disputed it.
    """

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        FLAG_KEPT = "flag_kept", "Flag kept"
        FLAG_WITHDRAWN = "flag_withdrawn", "Flag withdrawn"

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="flag_disputes")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="flag_disputes"
    )
    # With team and student, these identify the disputed flag.
    rule = models.SlugField(max_length=50)
    sprint = models.ForeignKey(Sprint, on_delete=models.CASCADE, related_name="flag_disputes")
    # The flag as the student saw it when they disputed it.
    flag_reason = models.TextField()
    severity = models.CharField(max_length=20, choices=Flag.Severity.choices)
    # The student's own words. Never sent to the LLM.
    explanation = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    resolution_note = models.TextField(blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="resolved_flag_disputes",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["team", "student", "rule", "sprint"],
                name="dashboard_flagdispute_one_per_flag",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["open", "flag_kept", "flag_withdrawn"]),
                name="dashboard_flagdispute_status_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(severity__in=["warning", "flag"]),
                name="dashboard_flagdispute_severity_valid",
            ),
        ]

    @property
    def was_edited(self):
        """True once the student has edited their explanation. Both timestamps are set a moment
        apart on creation, and deciding a dispute doesn't touch updated_at."""
        return self.updated_at - self.created_at > timedelta(seconds=1)

    def __str__(self):
        # Leaves out the explanation, a student education record, so it stays out of logs.
        return (
            f"{self.student.github_login}'s dispute of {self.rule} on {self.team}, "
            f"{self.sprint.name}"
        )


class GenerationRun(models.Model):
    """Marks a team as generating summaries. It exists only while a run is going.

    The link to the team is one-to-one, so the database refuses a second run even if two
    start at the same moment. If the server dies mid-run nothing removes the row, so it stops
    counting at `expires_at`.
    """

    team = models.OneToOneField(Team, on_delete=models.CASCADE, related_name="generation_run")
    started_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    # Progress, for the overview and team page. Zero students means the run hasn't counted yet.
    student_count = models.PositiveIntegerField(default=0)
    done_count = models.PositiveIntegerField(default=0)
    # Students whose summary failed so far, each {"name": ..., "reason": ...}. A reason is
    # never student work, so it is safe to show.
    failures = models.JSONField(default=list, blank=True)

    def __str__(self):
        return f"{self.team} generating since {self.started_at}"


class FailedSummaries(models.Model):
    """Which students' summaries failed in a team's latest run, so any instructor or TA can retry
    them, even after logging out or when a colleague started the run.

    One row per team: a newer run replaces it, and a run or retry where every student succeeds
    deletes it. It holds student IDs and a sprint, never names, reasons or student work.
    """

    team = models.OneToOneField(Team, on_delete=models.CASCADE, related_name="failed_summaries")
    sprint = models.ForeignKey(Sprint, on_delete=models.CASCADE, related_name="failed_summaries")
    student_ids = models.JSONField(default=list)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Failed summaries for {self.team} in {self.sprint.name}"
