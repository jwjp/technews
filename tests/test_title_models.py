"""The small models that read title vectors must match the code, and the rules must work without them."""
import csv
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import numpy as np
except ImportError:
    np = None

from scripts import classification, highlights, news_value, topic_model

SOURCES = [{"id": "e", "name": "E", "type": "economy", "topics": ["경제"]}, {"id": "n", "name": "N", "type": "news"}]


def article(title, source="e"):
    return {"id": title, "title": title, "sourceIds": [source], "summary": "", "categories": ""}


class ModelTests(unittest.TestCase):
    def test_models_belong_to_the_code(self):
        from scripts import pair_model  # noqa: F401
        model = json.loads(topic_model.MODEL.read_bytes())
        names = classification.SECTIONS["economy"]
        self.assertEqual(model["topics"], names)
        width = 384 + len(topic_model.cues(names, "", [], set()))
        self.assertEqual({len(row) for row in model["weights"]}, {width})
        self.assertEqual(len(model["weights"]), len(model["bias"]))
        value = json.loads(news_value.MODEL.read_bytes())
        self.assertEqual(len(value["weights"]), 384)
        self.assertEqual(value["embedding"], model["embedding"])

    def test_training_never_uses_an_evaluation_sample(self):
        economy = [label for label, _ in topic_model.labeled()]
        fitted = json.loads(topic_model.MODEL.read_bytes())["n"]
        self.assertEqual(fitted, sum(not row["split"].startswith("release") for row in economy))
        with open("reports/news-value.csv", encoding="utf8", newline="") as file:
            weeks = {row["week"] for row in csv.DictReader(file)}
        with open("reports/highlight-holdout.csv", encoding="utf8", newline="") as file:
            self.assertFalse(weeks & {row["week"] for row in csv.DictReader(file)})

    def test_topic_choice(self):
        names = ["주식", "금융", "정책", "부동산", "경제"]
        self.assertEqual(topic_model.choose(names, [-3, -1, -2, -4, -5]), ["금융"])
        self.assertEqual(topic_model.choose(names, [1, 2, -1, -1, 3]), ["주식", "금융"])
        self.assertEqual(topic_model.choose(names, [1, 2, 3, 4, -1]), ["금융", "정책", "부동산"])
        self.assertEqual(topic_model.choose(names, [-1, -1, -1, -1, 2]), ["경제"])

    def test_rules_decide_without_vectors(self):
        rows = [article("코스피 5000선 회복"), article("서울 아파트 전셋값 상승")]
        with patch.dict(os.environ, {"EVENT_VECTORS": ""}):
            classification.reclassify(rows, SOURCES)
            self.assertIsNone(news_value.reader(["제목"]))
        self.assertIn("주식", rows[0]["topics"])
        self.assertIn("부동산", rows[1]["topics"])

    @unittest.skipIf(np is None, "Needs numpy")
    def test_missing_or_other_vectors_fall_back(self):
        try:
            from scripts import embed
        except ImportError:
            self.skipTest("Needs the encoder packages")
        rows = [article("코스피 5000선 회복"), article("서울 아파트 전셋값 상승"), article("새 앱 출시", "n")]
        with TemporaryDirectory() as folder, patch.object(embed, "ROOT", Path(folder)), \
                patch.dict(os.environ, EVENT_VECTORS="1"), patch("builtins.print") as shown:
            classification.reclassify(rows, SOURCES)
            self.assertIn("주식", rows[0]["topics"])
            self.assertIsNone(news_value.reader(["제목"]))
            self.assertTrue(shown.called)
            # Vectors that point to one topic change the economy section only.
            model = json.loads(topic_model.MODEL.read_bytes())
            weights = np.array(model["weights"])[:, :384]
            place = model["topics"].index("금융")
            toward = weights[place] - weights.mean(0)
            keys = np.array([embed.key(row["title"]) for row in rows])
            np.savez(Path(folder, "vectors.npz"), keys=keys, vectors=np.tile((toward / np.linalg.norm(toward)).astype(np.float32), (3, 1)))
            technical = list(rows[2]["topics"])
            classification.reclassify(rows, SOURCES)
            self.assertIn("금융", rows[0]["topics"])
            self.assertEqual(rows[2]["topics"], technical)
            reader = news_value.reader([row["title"] for row in rows])
            self.assertTrue(0 <= reader.routine([0, 1]) <= 1)
            self.assertAlmostEqual(reader.closeness([0], [1, 2]), 1, 4)


class RankingTests(unittest.TestCase):
    def test_copied_releases_count_once(self):
        copied = ["가나전자, 새 로봇 청소기 공개", "가나전자 새 로봇 청소기 공개", "가나전자, 신형 로봇 청소기 공개"]
        self.assertEqual(highlights.wordings(copied), 1)
        self.assertEqual(highlights.wordings(copied + ["물걸레까지 스스로 빤다…가전업계 경쟁 치열"]), 2)
        self.assertEqual(highlights.wordings(copied[::-1]), highlights.wordings(copied))

    def test_parts_of_one_event_do_not_follow_each_other(self):
        def story(name, score, place):
            return {"section": "news", "topic": name, "score": score, "profile": {}, "members": [place], "articles": [{"id": name}]}
        rows = [story("a", 5, 0), story("b", 4.8, 1), story("c", 3.5, 2)]
        order = highlights.spread(rows, lambda a, b: 0, lambda a, b: .95 if {*a, *b} == {0, 1} else .8)
        self.assertEqual([row["topic"] for row in order], ["a", "c", "b"])
        self.assertTrue(all("members" not in row for row in order))


if __name__ == "__main__":
    unittest.main()
