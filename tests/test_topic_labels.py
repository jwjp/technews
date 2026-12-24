import csv
import json
import unittest

from scripts.quality_gate import by_section, labeled


class TopicLabelTests(unittest.TestCase):
    def test_labels_are_scored_without_the_archive(self):
        with open("sources.json", encoding="utf-8") as file:
            sources = json.load(file)
        sources = sources["sources"] if isinstance(sources, dict) else sources
        judged = by_section({"sources": sources}, labeled(sources))
        with open("reports/topic-labels.csv", encoding="utf-8-sig", newline="") as file:
            rows = [row for row in csv.DictReader(file) if row["split"].startswith("test")]
        found = sum(row["id"] in judged[row["section"]] for row in rows)
        self.assertGreater(found, 250)
        self.assertEqual(len(rows), len({(row["section"], row["id"]) for row in rows}))
