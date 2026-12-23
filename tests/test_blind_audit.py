import csv
from unittest.mock import patch
from pathlib import Path
import unittest

from scripts.blind_audit import audit, metrics
from scripts.events import anchors, normalize


class BlindTests(unittest.TestCase):
    def test_regressions_and_controls(self):
        key = lambda title: anchors(normalize(title))
        with Path("reports/event-pairs.csv").open(encoding="utf8") as f:
            misses = [r for r in csv.DictReader(f) if r["same"] == "1" and r["after"] == "0"]
        self.assertEqual(len(misses), 10)
        for row in misses:
            self.assertTrue(key(row["title1"]))
            self.assertEqual(key(row["title1"]), key(row["title2"]))
        for other in ("코스피", "오른", "745.27", "개장"):
            left = "코스닥 내린 744.27(장마감)"
            right = left.replace({"코스피":"코스닥", "오른":"내린", "745.27":"744.27", "개장":"마감"}[other], other)
            self.assertNotEqual(key(left), key(right))
        self.assertNotEqual(key("SK증권 기업혁신대상 장관상"), key("한화증권 기업혁신대상 장관상"))

    @patch("builtins.print")
    def test_blind_reversed_and_no_reuse(self, _print):
        date = "2026-12-23T06:00:00Z"
        rows = [dict(id=str(i), story="secret", title="기업 실적 발표 " + str(i), publishedAt=date)
                for i in range(4)]
        calls = []
        def label(a,b):
            self.assertNotIn("secret", str([a,b]))
            calls.append((a,b))
            return "B" if len(calls) == 4 else "A"
        history = audit(rows, date, [], label)
        self.assertEqual(calls[0], calls[1][::-1])
        self.assertEqual(history[0]["metrics"]["deferred"], 1)
        self.assertEqual(history[0]["metrics"]["tp"], 1)
        self.assertEqual(audit(rows, date, history, label), history)
        self.assertEqual(len(calls), 4)
        self.assertIsNone(metrics([])["accuracy"])
