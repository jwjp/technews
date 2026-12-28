import csv
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts.blind_audit import verdict
from scripts.events import contextual_key, normalize
from scripts.stories import assign_stories, conflicts


def items(pair):
    return [dict(time=time, title=title) for time, title in pair]


def answer(letter):
    return lambda *_: {"A": "S", "B": "R"}[letter]


class RecallTests(unittest.TestCase):
    def test_session_override(self):
        vote = answer("A")
        pair = [["2026-12-21T06:51", "원·달러 환율 상승 마감"],
                ["2026-12-22T06:32", "원·달러 환율 하락 마감"]]
        self.assertEqual(verdict(items(pair), vote)[1], "B")
        pair[0][0] = "2026-12-22T06:33"
        self.assertEqual(verdict(items(pair), vote)[1], "A")
        pair[0] = ["2026-12-21T06:51", "전날 환율 마감 분석"]
        self.assertEqual(verdict(items(pair), vote)[2], "same")

    @patch.dict("os.environ", {"EVENT_VECTORS":"0"})
    def test_forward_misses(self):
        with Path("reports/forward-review.csv").open(encoding="utf8") as f:
            cases = list(csv.DictReader(f))
        changed = [r for r in cases if (r["same"] == "1") != (r["original"] == "A")]
        self.assertEqual(len(changed), 7)
        for r in changed:
            rows = [dict(id=str(i), title=r["title"+str(i)], publishedAt="2026-12-20T01:00:00Z",
                         sourceIds=["news"]) for i in (1,2)]
            assign_stories(rows, [{"id":"news", "type":"news"}])
            self.assertEqual("story" in rows[0], r["same"] == "1", r["title1"])

    def test_intraday_and_annual(self):
        pair = [["2026-12-22T04:18", "코스피 5200선 이탈"], ["2026-12-23T05:06", "코스피 오후시황"]]
        self.assertEqual(verdict(items(pair), answer("A"))[1], "B")
        pair[0][0] = "2026-12-23T04:18"
        self.assertEqual(verdict(items(pair), answer("A"))[1], "A")
        pair[0][1] = "경기는 늘고 내년 새 아파트 입주"
        pair[1][1] = "내년 아파트 입주 경기·대전 늘고"
        self.assertTrue(contextual_key(pair[0][1]))
        self.assertEqual(*[contextual_key(t) for _,t in pair])
        self.assertFalse(contextual_key("내년 1월 아파트 입주 경기 증가"))

    def test_cross_post(self):
        pair = [["2026-12-20T01:00", "Cloud Max 구독을 취소합니다"],
                ["2026-12-20T02:00", "Cloud Max 구독을 해지합니다"]]
        votes = iter([answer("A")(), answer("B")()])
        self.assertEqual(verdict(items(pair), lambda *_: next(votes))[1], "C")
        rows = [dict(id=str(i), title=prefix+"AI를 함께 쓰는 법", publishedAt="2026-12-20T01:00:00Z",
                     sourceIds=[source]) for i,(prefix,source) in enumerate([("", "a"), ("[팀] ", "b"), ("[팀] ", "b")])]
        assign_stories(rows, [])
        self.assertEqual(rows[0]["story"], rows[1]["story"])
        self.assertNotIn("story", rows[2])

    def test_routes(self):
        rows = [dict(id=str(i), title="가상공항 국제선 3년 만에 재개 " + city + "행",
                     publishedAt="2026-12-20T01:00:00Z", sourceIds=["news"])
                for i,city in enumerate(("상하이", "도쿄"))]
        assign_stories(rows, [{"id":"news", "type":"news"}])
        self.assertNotIn("story", rows[0])

    def test_contract_and_translation(self):
        a = contextual_key("ipark현산, 5596억 규모 숙대입구역세권 재개발 수주")
        b = contextual_key("ipark현대산업개발, 숙대입구역세권 재개발 수주…공사비 5596억원")
        self.assertTrue(a)
        self.assertEqual(a, b)
        self.assertNotEqual(a, contextual_key("다른건설 숙대입구역세권 재개발 수주 5596억"))

    def test_negative_controls(self):
        for left, right in [
            ("양양공항 국제선 3년 만에 재개", "제주공항 국제선 3년 만에 재개"),
            ("서울 31개월 만에 최저 청약", "서울 31개월 만에 최고 청약"),
            ("중흥장학회 고교생 장학금 1억8300만원", "중흥장학회 고교생 장학금 1.38억"),
            ("우리은행 AI 기업대출 10일→6일", "우리은행 AI 기업대출 10일→5일")
        ]:
            self.assertNotEqual(contextual_key(normalize(left)), contextual_key(normalize(right)))
        self.assertTrue(conflicts("두 기업 목표가 하향", "두 기업 주가 하락 마감"))
