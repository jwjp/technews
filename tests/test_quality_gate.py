import unittest
from unittest.mock import patch
from scripts.quality_gate import inspect


class QualityGateTests(unittest.TestCase):
    def test_bad_counts_duplicate_reports_and_quality_decline(self):
        previous = dict(n=100, hits=90, clean=85, other={"reading": .1})
        current = dict(n=100, hits=86, clean=85, other={"reading": .16})
        story = dict(articles=[dict(id="a", title="Example", publishedAt="2026-10-01")],
                     coverage=2, latestAt="2026-10-01")
        with patch("scripts.quality_gate.metrics", return_value=current):
            result, errors = inspect({}, [], [story, story], previous)
        self.assertEqual(result["duplicate"], .5)
        self.assertIn("Incorrect story metadata", errors)
        self.assertIn("Regression in hits", errors)
        self.assertTrue(any("Other increased" in error for error in errors))
