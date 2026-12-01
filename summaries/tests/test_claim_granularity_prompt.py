"""Tests for T-24 (#163), Part 2: the prompt says how fine-grained claims should be, and gives
an example for each significance level, so significance is judged the same way for every student.
"""

from django.test import SimpleTestCase

from summaries.prompts import SYSTEM_PROMPT


class ClaimGranularityPromptTests(SimpleTestCase):
    def test_says_how_fine_grained_claims_should_be(self):
        self.assertIn("one claim per", SYSTEM_PROMPT.lower())

    def test_says_splitting_an_artifact_across_claims_doesnt_add_credit(self):
        prompt = SYSTEM_PROMPT.lower()

        self.assertIn("once", prompt)
        self.assertIn("split", prompt)

    def test_gives_an_example_for_each_significance_level(self):
        lines = SYSTEM_PROMPT.lower().splitlines()
        for level in ("minor", "moderate", "major"):
            with self.subTest(level=level):
                self.assertTrue(
                    any(level in line and "example" in line for line in lines),
                    f"No line gives an example of {level} work.",
                )
