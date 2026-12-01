"""T-25 (#164): an opt-in smoke test against the real GitHub and Anthropic APIs.

Skipped unless STRIVE_SMOKE=1. Every other test fakes both services, so this is what
catches a change on their side, such as a renamed field or a new model's reply format.
It costs API credits, so CI never runs it. Run it by hand, as the README describes:

    STRIVE_SMOKE=1 python manage.py test summaries.tests.test_smoke

It reads one small public repo with no student data, and nothing here prints or logs the
prompt or the reply. Failure messages name what went wrong, never the reply's text.
"""

import os
import unittest
from datetime import date

from django.test import TestCase

SMOKE_REPO = "octocat/test-repo1"
# The repo's only commit is from 2016-03-19, and none of its PRs or issues are in range.
FIRST_DAY = date(2016, 3, 13)
LAST_DAY = date(2016, 3, 26)


@unittest.skipUnless(os.environ.get("STRIVE_SMOKE") == "1", "set STRIVE_SMOKE=1 to run")
class SmokeTest(TestCase):
    longMessage = False  # So a failed assertion can't print the reply.

    def setUp(self):
        for name in ("GITHUB_TOKEN", "LLM_API_KEY"):
            if not os.environ.get(name, "").strip():
                self.fail(f"The smoke test needs {name}. Load .env first.")

    def test_ingests_a_public_repo_and_gets_claims_from_the_llm(self):
        from core.models import Course, Project, Repo, Team
        from ingest.services import ingest
        from summaries.llm import generate_claims
        from summaries.prompts import SYSTEM_PROMPT, build_prompt
        from summaries.schemas import Claim

        course = Course.objects.create(name="Smoke test course")
        team = Team.objects.create(
            project=Project.objects.create(course=course, name="Smoke test project"),
            name="Smoke test team",
        )
        repo = Repo.objects.create(
            team=team, url=f"https://github.com/{SMOKE_REPO}", full_name=SMOKE_REPO
        )

        artifacts = ingest(repo, FIRST_DAY, LAST_DAY)
        self.assertTrue(artifacts, f"Ingest found nothing in {SMOKE_REPO}.")
        artifact_ids = {artifact.artifact_id for artifact in artifacts}
        self.assertTrue(
            all(artifact_id.startswith(f"{SMOKE_REPO}:") for artifact_id in artifact_ids),
            "An artifact ID doesn't start with the repo's full name.",
        )

        period = f"Smoke sprint ({FIRST_DAY} to {LAST_DAY})"
        prompt = build_prompt(artifacts, [], period, "Smoke sprint")
        claims = generate_claims(prompt, system=SYSTEM_PROMPT)

        self.assertTrue(claims, "The LLM returned no claims.")
        self.assertTrue(
            all(isinstance(claim, Claim) for claim in claims),
            "A claim didn't fit the claim schema.",
        )
        self.assertTrue(
            all(claim.artifact_ids for claim in claims), "A claim cites no artifacts."
        )
        self.assertTrue(
            all(set(claim.artifact_ids) <= artifact_ids for claim in claims),
            "A claim cites an artifact that wasn't ingested.",
        )
        self.assertTrue(
            all(not claim.requirement_ids for claim in claims),
            "A claim cites a requirement, though the sprint has none.",
        )
