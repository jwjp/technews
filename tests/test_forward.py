"""Bounds of small samples, the weekly draw, and the rules added on 2026-12-28."""
from datetime import datetime, timedelta, timezone
from math import comb
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import blind_audit, pair_model
from scripts.classification import article_topics
from scripts.evaluate_sample import most_unseen, one_label, unseen
from scripts.stories import comparable

try:
    import numpy as np
except ImportError:
    np = None


def pairs(stratum, same, new=None, start=0):
    return [dict(left=f"{stratum}{start + i}a", right=f"{stratum}{start + i}b", same=s, stratum=stratum, new=n)
            for i, (s, n) in enumerate(zip(same, new or "0" * len(same)))]


class BoundTests(unittest.TestCase):
    def test_nothing_hides_in_a_full_check(self):
        for pool in (1, 5, 22, 451):
            self.assertEqual(most_unseen(pool, pool), 0)
        # The report of 2026-12-28 claimed that three of these 22 checked pairs could still be one event.
        rows = pairs("similar", "0" * 22)
        self.assertEqual(unseen(rows, {"similar": 22}, ["new"])["similar"]["pairs"], 0)

    def test_nothing_checked_and_one_left(self):
        self.assertEqual(most_unseen(40, 0), 40)
        self.assertEqual(most_unseen(0, 0), 0)
        # One unchecked pair among 22 would have been missed with a chance of 1/22, below 5%.
        self.assertEqual(most_unseen(22, 21), 0)
        self.assertEqual(most_unseen(20, 19), 1)
        with self.assertRaises(ValueError):
            most_unseen(5, 6)

    def test_agrees_with_the_hypergeometric_distribution(self):
        for pool in range(1, 40):
            for checked in range(1, pool + 1):
                exact = max(k for k in range(pool + 1) if comb(pool - k, checked) / comb(pool, checked) >= .05)
                self.assertEqual(most_unseen(pool, checked), exact, (pool, checked))

    def test_more_checks_never_raise_the_bound(self):
        bounds = [most_unseen(500, n) for n in range(501)]
        self.assertEqual(bounds, sorted(bounds, reverse=True))

    def test_large_pool_approaches_the_simple_formula(self):
        self.assertAlmostEqual(most_unseen(83455, 25) / 83455, 1 - .05 ** (1 / 25), places=3)

    def test_deferred_pairs_are_counted_apart(self):
        found = unseen(pairs("s", "000??"), {"s": 5}, ["new"])["s"]
        self.assertEqual((found["judged"], found["deferred"], found["pairs"]), (3, 2, 0))
        # A stratum with an event, or with a link, is no empty stratum.
        self.assertEqual(unseen(pairs("s", "001"), {"s": 9}, ["new"]), {})
        self.assertEqual(unseen(pairs("s", "000", "010"), {"s": 9}, ["new"]), {})

    def test_one_wrong_label(self):
        rows = pairs("a", "1111", "1111") + pairs("b", "0000")
        (precision, _), (recall, where) = one_label(rows, {"a": 4, "b": 40}, "new")
        self.assertEqual(precision, .75)
        # The label stands for ten pairs, so a single error would cost far more than the interval shows.
        self.assertAlmostEqual(recall, 4 / 14)
        self.assertEqual(where, "b")


class WeeklySampleTests(unittest.TestCase):
    def rows(self):
        now = datetime(2026, 12, 28, tzinfo=timezone.utc)
        titles = [("구글, 3D 디지털 휴먼 기술 공개", ["m1", "m2", "x"]), ("얼굴을 복원하는 오픈소스 모델 GNM 선보여", ["m1", "m2", "y"]),
                  ("고팍스 52일 만에 매매 재시작", []), ("해킹 협박을 겪은 고팍스 입출금이 52일째 되는 날부터 차례로 정상화 수순", []),
                  ("가나전자 신형 로봇 공개 행사", []), ("가나전자 신형 로봇 공개 행사 개최", [])]
        return [dict(id=f"r{i}", title=t, contentSketch=m, publishedAt=(now + timedelta(hours=i)).isoformat())
                for i, (t, m) in enumerate(titles)]

    def draw(self, rows, **options):
        return list(blind_audit.sample(rows, datetime(2026, 12, 29, tzinfo=timezone.utc), set(), "seed", **options))

    def test_finds_events_under_unlike_titles(self):
        found = {frozenset(ids): band for band, *ids, _, _ in self.draw(self.rows())}
        self.assertEqual(found[frozenset(("r0", "r1"))], "body")
        self.assertEqual(found[frozenset(("r2", "r3"))], "words")
        self.assertEqual(found[frozenset(("r4", "r5"))], "high")

    def test_knows_nothing_of_the_detector(self):
        rows = self.rows()
        marked = [dict(row, story="one", stage="x", topics=["AI"]) for row in rows]
        self.assertEqual(self.draw(rows), self.draw(marked))
        self.assertEqual(self.draw(rows), self.draw(rows[::-1]))

    def test_every_article_once_and_within_the_limits(self):
        drawn = self.draw(self.rows(), bands={"high": 1, "body": 0})
        self.assertEqual([band for band, *_ in drawn], ["high"])
        ids = [i for _, *pair, _, _ in self.draw(self.rows()) for i in pair]
        self.assertEqual(len(ids), len(set(ids)))

    @patch("builtins.print")
    def test_only_a_short_band_looks_further_back(self, shown):
        now = datetime(2026, 12, 29, tzinfo=timezone.utc)
        words = "가나전자 로봇 공개|나라은행 금리 인하|다온제약 신약 허가|라임건설 분양 시작|마루게임 신작 출시|바람항공 노선 증편".split("|")
        rows = [dict(id=f"{n}{side}", title=title + end, publishedAt=(now - timedelta(days=age, hours=side)).isoformat())
                for n, (title, age) in enumerate(zip(words, (1, 2, 9, 10, 23, 40))) for side, end in enumerate((" 행사", " 소식"))]
        log = {}
        drawn = list(blind_audit.sample(rows, now, set(), "seed", bands={"high": 4}, log=log))
        self.assertEqual(sorted(days for *_, days, _ in drawn), [7, 7, 14, 14])
        self.assertEqual((log["high"]["drawn"], log["high"]["days"], [w["unused"] for w in log["high"]["windows"]]), (4, 14, [2, 4]))
        # The oldest pair is outside every window, and used articles do not come back in a longer one.
        self.assertEqual(len(list(blind_audit.sample(rows, now, {"0a", "00"}, "seed", bands={"high": 9}, log=log))), 4)
        self.assertEqual((log["high"]["drawn"], log["high"]["days"]), (4, 28))
        blind_audit.coverage(log)
        self.assertTrue(any("::warning::Sample short: high 4/9 after 28 days, 4 of 5" in str(call) for call in shown.call_args_list))

    def test_no_outlet_decides_a_band_while_others_are_left(self):
        now = datetime(2026, 12, 29, tzinfo=timezone.utc)
        rows = [dict(id=f"{n:02}{side}", title=chr(0xac00 + 97 * n) * 2 + chr(0xb000 + 89 * n) * 2 + " 발표" + side, publishedAt=now.isoformat())
                for n in range(30) for side in "ab"]
        outlet = lambda i: ["big"] if int(i[:2]) < 24 else [f"small{i[:2]}"]
        drawn = list(blind_audit.sample(rows, now, set(), "seed", bands={"high": 8}, traits=outlet))
        self.assertEqual(sum(outlet(a) == ["big"] for _, a, *_ in drawn), 2)
        self.assertEqual(len(drawn), 8)
        # With one outlet alone the band is filled all the same.
        self.assertEqual(len(list(blind_audit.sample(rows[:40], now, set(), "seed", bands={"high": 8}, traits=outlet))), 8)

    def test_a_near_copy_of_a_used_article_is_used(self):
        rows = [dict(id="a", title="가나전자, 신형 로봇 공개 행사 개최"), dict(id="b", title="라임건설 새 아파트 분양 시작")]
        self.assertEqual(blind_audit.copies(rows, ["가나전자 신형 로봇 공개 행사 개최한다"]), {"a"})

    def test_the_judge_is_not_part_of_the_product(self):
        product = Path("scripts/embed.py").read_text(encoding="utf8") + Path("scripts/rerank.py").read_text(encoding="utf8")
        self.assertNotIn("qwen", product.lower())
        self.assertNotIn("8091", product)

    def test_small_samples_say_so(self):
        self.assertIn("모자랍니다", blind_audit.reading(dict(tp=4, fn=0)))
        self.assertIn("참고용", blind_audit.reading(dict(tp=30, fn=0)))
        self.assertIn("95% 구간", blind_audit.reading(dict(tp=100, fn=0)))

    @patch("builtins.print")
    def test_records_the_balance(self, shown):
        rows = [dict(row, story="e", sourceIds=["n"]) for row in self.rows()]
        batch, = blind_audit.audit(rows, "2026-12-28T06:00:00Z", [], lambda a, b: "S", kinds={"n": "news"})
        self.assertEqual({tuple(p["events"]) for p in batch["pairs"]}, {("e", "e")})
        self.assertEqual(batch["pairs"][0]["sections"], [["news"], ["news"]])
        self.assertIn("detector", batch)
        # The phrases of the publishers' texts are not written into the record.
        self.assertNotIn("contentSketch", str(batch))
        self.assertTrue(any("표본의 치우침" in str(call) for call in shown.call_args_list))


class RuleTests(unittest.TestCase):
    def test_research_signed_by_a_broker(self):
        for title in ('"지슨, 본업 성장에 AI 시험 부정 방지 수혜 기대"-신한', '"SK하이닉스, 미중 갈등에 메모리 공급 제약 가능성"-하나',
                      '“농심, 4분기 내수·수출 동반호조” - 가나투자증권'):
            self.assertEqual(article_topics(title, {"type": "economy"}), ["주식"], title)
        for title in ('"수출 회복세 뚜렷"-산업부', "하나-신한 금융지주 순이익 격차", '"금리 내려야"-한국은행 총재'):
            self.assertNotEqual(article_topics(title, {"type": "economy"}), ["주식"], title)

    def test_exchange_rate_outlooks_keep_their_topic(self):
        for title in ("[환율전망] 강달러 부담", "내년 원·달러 환율 1400원대 전망", "고환율 장기화 우려…외환당국 개입 경계",
                      "원·달러 환율, 달러 약세에 하락 출발 예상"):
            self.assertIn("환율·채권", article_topics(title, {"type": "economy"}), title)

    def test_the_title_model_cannot_move_a_settled_topic(self):
        from scripts import topic_model
        from scripts.classification import reclassify
        titles = ('네고 물량 vs 배당 역송금 "1330원 중반서 등락" [환율전망]', "[환율마감] 원·달러 사흘째 하락, 반도체 수출발 네고",
                  '"지슨, 본업 성장에 AI 시험 부정 방지 수혜 기대"-신한', "소 등급판정 전환율 1년 새 5배 상승")
        articles = [dict(id=t, title=t, sourceIds=["e"]) for t in titles]
        with patch.object(topic_model, "refine", lambda entries: [["정책"]] * len(entries)):
            reclassify(articles, [dict(id="e", type="economy")])
        self.assertEqual([a["topics"] for a in articles], [["환율·채권"], ["환율·채권"], ["주식"], ["정책"]])

    def test_an_empty_block_does_not_swallow_the_text_after_it(self):
        from scripts import evaluate_sample
        block = "<!-- evaluate: {}.csv -->\n{}<!-- end -->\n"
        text = block.format("a", "") + "between\n" + block.format("b", "old\n") + "after\n"
        with patch.object(evaluate_sample, "tables", lambda path: "new " + path):
            self.assertEqual(evaluate_sample.generated(text), block.format("a", "new reports/a.csv\n") + "between\n"
                             + block.format("b", "new reports/b.csv\n") + "after\n")
            with self.assertRaises(SystemExit):
                evaluate_sample.generated("<!-- evaluate: a.csv -->\nbetween\n" + block.format("b", ""))

    def test_price_reports_with_and_without_a_tag(self):
        tagged, plain = "[특징주] 범양건영, 정리매매 첫날 95%대 급락", "범양건영, 정리매매 첫날 95% 폭락"
        self.assertFalse(comparable(tagged, plain))
        self.assertTrue(comparable(tagged, plain, sure=True))
        # The news behind the price stays another event, however sure the model is.
        self.assertFalse(comparable("[특징주] 다올투자증권 27% 급등", "다올투자증권 경영권 매각설", sure=True))
        self.assertFalse(comparable("[인사] LG전자", "[인사] LG디스플레이", sure=True))

    @unittest.skipUnless(np, "Needs numpy, which the vector step installs")
    def test_shared_phrase_settles_a_middling_pair(self):
        def value(p, left="중소조선 보증 확대", right="조선업 일감 지원", sources=("a", "b"), marks=("m", "m")):
            rows = [dict(id=str(i), title=t, sourceIds=[s], contentSketch=[m])
                    for i, (t, s, m) in enumerate(zip((left, right), sources, marks))]
            vec = {i: np.ones(384, dtype=np.float32) / 384 ** .5 for i in range(2)}
            with patch.object(pair_model, "probabilities", lambda model, table: [p] * len(table)), patch("builtins.print"), \
                    patch.dict(os.environ, EVENT_VECTORS="1"):
                (found, _), = pair_model.score_pairs(rows, vec, [0, 1], {}, blogs={"blog"})[1].values()
            return found
        self.assertEqual(value(.6), pair_model.SAME_WORDS_VALUE)
        self.assertEqual(value(.4), .4)
        self.assertEqual(value(.9), .9)
        self.assertEqual(value(.6, marks=("m", "n")), .6)
        self.assertEqual(value(.6, sources=("a", "blog")), .6)
        self.assertEqual(value(.6, right="디에이치 반포 가보니"), .6)
        # The parts of one series open with the same introduction.
        self.assertEqual(value(.6, "배당 17% 증가 [주주환원 시대]", "삼전닉스 112조 쐈다 [주주환원 시대]"), .6)
        self.assertEqual(value(.6, "[단독] 보증 확대", "[단독] 일감 지원"), pair_model.SAME_WORDS_VALUE)
