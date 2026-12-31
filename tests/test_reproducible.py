import json
import math
import os
from pathlib import Path
import random
import subprocess
import sys
import unittest
from unittest.mock import patch

from scripts import events, pair_model
from scripts.build_site import TRIAL
from scripts.stories import assign_stories, comparable, conflicts, same_name

try:
    import numpy as np
except ImportError:
    np = None

SOURCES = [dict(id=str(i), type="news") for i in range(6)]
TITLES = ["한전 고객 개인정보 152만명 유출 확인", "한전 152만명 개인정보 유출, 고객 정보 포함", "한전서 고객 개인정보 152만건 유출",
          "GS건설 목동12단지 재건축 수주", "목동12단지 재건축 GS건설이 수주", "내년 공시가격 현실화율 69% 동결",
          "공시가격 현실화율 내년에도 69% 동결", "뉴욕주 스마트폰 규제 법안 통과", "코스피 5200선 마감 외국인 매수"]


def articles():
    return [dict(id=f"a{i}", title=title, sourceIds=[str(i % 6)], publishedAt=f"2026-12-0{1 + i % 2}T0{i}:00:00Z")
            for i, title in enumerate(TITLES)] + [
        # Word rarity needs a collection, not nine headlines.
        dict(id=f"b{i}", title=" ".join("".join(chr(0xAC00 + (i * 7919 + j * 131 + k * 17) % 11172) for k in range(3))
                                        for j in range(6)),
             sourceIds=[str(i % 6)], publishedAt=f"2026-11-{1 + i % 28:02}T00:00:00Z") for i in range(120)]


def fake_vectors(rows):
    """Stand-in for the encoder: letter pairs on 384 axes. Depends on the title alone."""
    found = {}
    for i, row in enumerate(rows):
        vector = np.zeros(384, dtype=np.float32)
        for a, b in zip(row["title"], row["title"][1:]):
            vector[(ord(a) * 31 + ord(b)) % 384] += 1
        found[i] = vector / np.linalg.norm(vector)
    return found


def grouped(rows):
    with patch.object(events, "vectors", fake_vectors), patch("builtins.print"):
        assign_stories(rows, SOURCES)
    return {row["id"]: row.get("story") for row in rows}


@unittest.skipUnless(np, "Needs numpy, which the vector step installs")
class ReproducibleTests(unittest.TestCase):
    def test_repeat_and_input_order(self):
        first = grouped(articles())
        self.assertEqual(first["a0"], first["a2"])
        self.assertIsNone(first["a7"])
        self.assertEqual(first, grouped(articles()))
        for seed in range(5):
            rows = articles()
            random.Random(seed).shuffle(rows)
            self.assertEqual(first, grouped(rows))

    def test_hash_seed(self):
        code = "import json; from tests.test_reproducible import *; print(json.dumps(grouped(articles())))"
        root = Path(__file__).resolve().parents[1]
        runs = {subprocess.check_output([sys.executable, "-c", code], cwd=root, text=True,
                                        env={**os.environ, "PYTHONHASHSEED": seed}) for seed in ("1", "2")}
        self.assertEqual(len(runs), 1)
        self.assertEqual(json.loads(runs.pop()), grouped(articles()))

    def test_partial_or_damaged_vectors(self):
        from tempfile import TemporaryDirectory
        try:
            from scripts import embed
        except ImportError:
            self.skipTest("Needs the encoder packages")
        with TemporaryDirectory() as folder, patch.object(embed, "ROOT", Path(folder)), \
                patch.dict(os.environ, EVENT_VECTORS="1"), patch("builtins.print"):
            cache = Path(folder, "vectors.npz")
            self.assertEqual(events.vectors(articles()), {})
            cache.write_bytes(b"damaged")
            self.assertEqual(events.vectors(articles()), {})
            rows = articles()
            vectors = np.ones((len(rows), 384), dtype=np.float32)
            keys = np.array([embed.key(row["title"]) for row in rows])
            np.savez(cache, keys=keys[1:], vectors=vectors[1:])
            self.assertEqual(events.vectors(articles()), {})
            np.savez(cache, keys=keys, vectors=vectors)
            self.assertEqual(len(events.vectors(rows)), len(rows))

    def test_model_matches_features(self):
        model = json.loads(pair_model.MODEL.read_bytes())
        self.assertEqual(tuple(model["first"]["features"]), pair_model.FEATURES)
        self.assertEqual(tuple(model["second"]["features"]), pair_model.FEATURES + pair_model.DETAILS + pair_model.CONTENT)
        weak, strong = [0, 0, 0, 0, 0, 1, 4, 1, 1], [.2, .9, .9, 1, 2, 0, 0, 0, 0]
        low, high = pair_model.probabilities(model["first"], [weak, strong])
        self.assertLess(low, .05)
        self.assertGreater(high, .95)
        low, high = pair_model.probabilities(model["second"], [weak + [0] * 15 + [.01] + [math.nan] * 6,
                                                               strong + [.1, 5] + [0] * 7 + [.9, .5, 0, 0, .9, 1, .99] + [math.nan] * 6])
        self.assertLess(low, .05)
        self.assertGreater(high, .9)

    def test_second_look_needs_every_score(self):
        rows = articles()
        rows.sort(key=lambda a: (a["publishedAt"], a["id"]))
        times = [i / 10 for i in range(len(rows))]
        vec = fake_vectors(rows)

        class Same(dict):
            def get(self, key, default=None):
                return .9
        asked = []

        class Partial(dict):
            def get(self, key, default=None):
                asked.append(key)
                return None if len(asked) == 1 else .9
        with patch("builtins.print") as shown:
            _, first = pair_model.score_pairs(rows, vec, times, {})
            _, partial = pair_model.score_pairs(rows, vec, times, Partial())
            _, both = pair_model.score_pairs(rows, vec, times, Same())
        self.assertGreater(len(asked), 1)
        self.assertEqual(first, partial)
        self.assertNotEqual(first, both)
        self.assertTrue(any("first stage alone" in str(call) for call in shown.call_args_list))
        # What the first stage rules out stays ruled out.
        self.assertTrue(all(both[k] == v for k, v in first.items() if v[0] < pair_model.SECOND_LOOK))

    def test_damaged_reranker_cache(self):
        from tempfile import TemporaryDirectory
        try:
            from scripts import rerank
        except ImportError:
            self.skipTest("Needs the encoder packages")
        with TemporaryDirectory() as folder, patch("builtins.print"):
            path = Path(folder, "rerank.npz")
            self.assertEqual(len(rerank.load(path)), 0)
            path.write_bytes(b"damaged")
            self.assertEqual(len(rerank.load(path)), 0)
            np.savez(path, keys=np.array([rerank.digest(("a", "b")), "x"]), scores=np.array([.5, np.nan]))
            self.assertEqual(rerank.load(path).get(("a", "b")), .5)
            self.assertEqual(len(rerank.load(path)), 1)


class EvaluationTests(unittest.TestCase):
    def test_independent_samples_stay_out_of_training(self):
        """A sample may only leave this rule by being called training data where its result is recorded."""
        import csv
        import json
        from scripts.train_reader import SOURCES

        def articles(name):
            with Path("reports", name).open(encoding="utf-8-sig", newline="") as file:
                return {article for row in csv.DictReader(file) for article in (row["left"], row["right"])}
        recorded = json.loads(Path("reports/evaluations.json").read_text(encoding="utf8"))
        learned = articles("pair-training.csv").union(*(articles(f"{name}.csv") for name in SOURCES))
        for name, entry in recorded.items():
            if "독립 평가" in entry["use"] and not entry["use"].startswith("학습용"):
                with self.subTest(name):
                    self.assertFalse(articles(name) & learned)

    def test_different_events_do_not_hang_together(self):
        from scripts.evaluate_sample import by_event, events
        rows = [dict(left=a, right=b, same=same, stratum="s", new=new) for a, b, same, new in (
            ("a1", "a2", "1", "1"), ("a2", "a3", "1", "0"), ("a3", "b1", "0", "0"), ("b1", "b2", "1", "1"), ("b2", "c1", "0", "1"))]
        self.assertEqual(events(rows), [("a1", "a1"), ("a1", "a1"), ("a1", "b1"), ("b1", "b1"), ("b1", "c1")])
        self.assertEqual(by_event(rows, {"s": 5}, "new"), dict(
            events=2, recall=.75, whole=1, missed=0, articles=5, found=4, linked=5, wrong=2))

    @unittest.skipIf(np is None, "Needs numpy")
    def test_scores_are_repeatable(self):
        from scripts.evaluate_sample import evaluate
        first, again = (evaluate("reports/independent-release.csv", 50) for _ in range(2))
        # The order of the rows in the file must not matter either.
        from tempfile import TemporaryDirectory
        lines = Path("reports/independent-release.csv").read_text(encoding="utf8").splitlines()
        with TemporaryDirectory() as folder:
            other = Path(folder, "independent-release.csv")
            other.write_text("\n".join([lines[0], *lines[:0:-1]]) + "\n", encoding="utf8")
            turned = evaluate(other, 50)
        self.assertEqual({**turned, "file": ""}, {**first, "file": ""})
        self.assertEqual(json.dumps(first), json.dumps(again))
        self.assertGreaterEqual(first["detectors"]["after"]["precision"], .98)
        self.assertGreater(first["detectors"]["after"]["recall"], first["detectors"]["before"]["recall"])

    @unittest.skipIf(np is None, "Needs numpy")
    def test_reports_show_what_the_files_give(self):
        from scripts import evaluate_sample
        found = 0
        for report in Path("reports").glob("*.md"):
            text = report.read_text(encoding="utf8")
            found += text.count("<!-- evaluate: ")
            self.assertEqual(evaluate_sample.generated(text), text, f"Run evaluate_sample.py --write for {report}")
        self.assertGreater(found, 0)

    def test_every_sample_names_its_versions(self):
        from scripts import evaluate_sample
        known = json.loads(evaluate_sample.VERSIONS.read_text(encoding="utf8"))
        for path in [*Path("reports").glob("independent-*.csv"), Path("reports/precision-blind.csv")]:
            self.assertEqual(known[path.name]["sha256"], evaluate_sample.checksum(path), path)
            self.assertTrue(known[path.name]["detectors"])


class RuleTests(unittest.TestCase):
    def test_short_names(self):
        self.assertTrue(same_name("개보위", "개인정보보호위원회"))
        self.assertTrue(same_name("ipark현산", "ipark현대산업개발"))
        self.assertFalse(same_name("삼성전자", "엘지전자"))
        self.assertFalse(conflicts("개보위, 한전 유출 신고 접수", "개인정보보호위원회, 한전 유출 신고 접수"))

    def test_different_victims(self):
        self.assertTrue(conflicts("한국신용카드결제 해킹…신용카드번호 유출", "업스테이지도 해킹 피해…카드번호 일부 유출"))
        self.assertFalse(conflicts("금융투자협회도 해킹 피해…16명 유출", "금융투자협회 업무관리시스템 해킹"))

    def test_trial_entries_only(self):
        for title in ("[HANKYUNG-1789] t3", "HK1789-AA-001643-46839087", "HK1789XSS-AA-003025-46839290", "test"):
            self.assertTrue(TRIAL.fullmatch(title), title)
        for title in ("CVE-2026-134401", "DeepSeek-v4.1-Flash-1214", "GPT-6.2", "[JDK-8300000] 가상 스레드 개선",
                      "ISO-27001-2022", "test driven development", "카카오", "UTF-8"):
            self.assertFalse(TRIAL.fullmatch(title), title)

    def test_forms_and_steps(self):
        self.assertTrue(comparable("[인사이트] AI 인프라 구조", "AI 인프라 구조의 변화"))
        self.assertTrue(comparable("오늘의집 매출 1조 돌파", "오늘의집, 매출 1조 첫 돌파"))
        self.assertFalse(comparable("[인사] LG전자", "[인사] LG디스플레이"))
        self.assertFalse(comparable("한전 152만명 개인정보 유출", "개인정보위, 한전 개인정보 유출 조사 착수"))
        self.assertFalse(comparable("[특징주] 다올투자증권 27% 급등", "다올투자증권 경영권 매각설"))
