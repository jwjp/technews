from datetime import datetime, timedelta, timezone
import unittest

from scripts.classification import reclassify
from scripts.highlights import PER_SECTION, SHOWN_ARTICLES, highlights, spread
from scripts.stories import assign_stories

START = datetime(2026, 12, 18, tzinfo=timezone.utc)
SOURCES = [{"id": f"{kind}{i}", "name": f"{kind}{i} · 종합", "type": kind} for kind in ("news", "economy") for i in range(4)]
SOURCES += [{"id": "news0b", "name": "news0 · 보안", "type": "news"}, {"id": "blog"}]
# Unrelated headlines give common words a realistic weight.
FILLER = [f"{a} {b}" for a in ("반도체 수출", "아파트 청약", "로봇 전시회", "은행 금리", "전기차 충전")
          for b in ("전망 발표", "일정 공개", "행사 개최", "규모 확대", "기준 변경", "지원 종료")]


def run(*reports):
    """Rank (title, source, hours) reports."""
    entries = [(title, "blog", 0) for title in FILLER] + list(reports)
    articles = [{"id": f"a{i}", "title": title, "url": f"https://example.org/{i}", "summary": "", "sourceIds": [source],
                 "publishedAt": (START + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")}
                for i, (title, source, hours) in enumerate(entries)]
    reclassify(articles, SOURCES)
    assign_stories(articles, SOURCES)
    return highlights(articles, SOURCES)


LEAK = "가나은행 고객 개인정보 3만건 유출"


class HighlightTests(unittest.TestCase):
    def test_needs_two_publishers(self):
        self.assertEqual(run((LEAK, "news0", 0), (LEAK + " 확인", "news0b", 1)), [])
        story, = run((LEAK, "news0", 0), (LEAK + " 확인", "news1", 1))
        self.assertEqual((story["section"], story["topic"], story["coverage"]), ("news", "보안", 2))
        self.assertEqual(story["latestAt"], "2026-12-18T01:00:00Z")
        self.assertEqual(set(story["articles"][0]), {"id", "title", "url", "publishedAt", "sourceIds"})

    def test_announcements_and_daily_prices_are_left_out(self):
        for title in ("가나은행 임직원 연탄 나눔 봉사활동", "가나은행 고객만족 대상 수상", "가나은행 다라대학교 업무협약 체결",
                      "코스피 외국인 매도 4000선 하락 마감"):
            with self.subTest(title=title):
                self.assertEqual(run(*((title, f"economy{i}", i) for i in range(4))), [])

    def test_company_promotion_scores_low(self):
        title = "가나보안 내년 보안 트렌드 발표 자율 방어체계 부상"
        self.assertEqual(run((title, "news0", 0), (title, "news1", 1)), [])

    def test_notices_are_not_follow_ups(self):
        story, = run((LEAK, "news0", 0), (LEAK, "news1", 1), ("[인사]가나은행", "news2", 2))
        self.assertEqual(story["coverage"], 2)

    def test_same_hours_and_figure_join_stories(self):
        first, second = "정부 대미투자 1호에 76억달러 추가 송금 확정", "정부 텍사스 발전소 투자금 76억달러 송금 승인"

        def count(second, hours):
            return len(run(*((title, "news3", 0) for title in FILLER), (first, "economy0", 0), (first, "economy1", 1),
                           (second, "economy2", hours), (second, "economy0", hours + 1)))

        self.assertEqual(count(second, 1), 1)
        self.assertEqual(count(second, 25), 2)
        self.assertEqual(count(second.replace("76", "31"), 1), 2)

    def test_related_stories_do_not_follow_each_other(self):
        def story(name, score, **profile):
            return {"section": "news", "topic": name, "score": score, "profile": profile, "articles": [{"id": name}]}

        def similarity(a, b):
            return 0.5 * bool(a.keys() & b.keys())

        order = spread([story("a", 5, gtx=1), story("b", 4.8, gtx=1), story("c", 4.5, bank=1)], similarity)
        self.assertEqual([item["topic"] for item in order], ["a", "c", "b"])

    def test_section_diversity_without_a_quota(self):
        def story(section, score, name):
            return {"section": section, "topic": name, "score": score, "profile": {},
                    "articles": [{"id": name}]}
        rows = [story("economy", 7, "a"), story("economy", 6, "b"),
                story("economy", 5, "c"), story("news", 4.8, "d")]
        self.assertEqual([s["topic"] for s in spread(rows, lambda a, b: 0)], list("abdc"))

    def test_wide_coverage_and_impact_rank_first(self):
        stories = run((LEAK, "news0", 0), (LEAK, "news1", 1), (LEAK, "news2", 1),
                      ("마바모터스 신형 전기 트럭 공개", "news0", 0), ("마바모터스 신형 전기 트럭 공개", "news1", 1),
                      ("마바모터스 신형 전기 트럭 공개", "news2", 1), ("마바모터스 신형 전기 트럭 공개", "news3", 1))
        self.assertEqual(stories[0]["articles"][0]["title"], LEAK)

    def test_technology_in_economy_papers(self):
        leak, = run((LEAK, "economy0", 0), (LEAK, "economy1", 1))
        self.assertEqual((leak["section"], leak["topic"]), ("news", "보안"))
        title = "국토부 재건축 특별법 개정안 국회 통과"
        policy, = run((title, "economy0", 0), (title, "economy1", 1))
        self.assertEqual(policy["section"], "economy")

    def test_only_the_last_week_counts(self):
        now = ("사아전자 공장 화재 전국 물류 중단", "economy0", 24 * 9)
        self.assertEqual(run((LEAK, "news0", 0), (LEAK, "news1", 1), now), [])

    def test_limits(self):
        self.assertLessEqual(len(run(*((LEAK, f"{kind}{i}", i) for kind in ("news", "economy") for i in range(4)))[0]["articles"]),
                             SHOWN_ARTICLES)
        self.assertGreaterEqual(PER_SECTION, 40)


    def test_internal_notices_are_routine_but_public_reorganisations_are_not(self):
        from scripts.highlights import routine
        self.assertTrue(routine(["하나증권, 각자대표 체제 맞춰 조직개편"]))
        self.assertTrue(routine(["시큐브, 안티랜섬웨어 솔루션 보안기능확인서 획득"]))
        self.assertFalse(routine(["정부 조직개편 확정…기후부 신설"]))
        self.assertFalse(routine(["스포티파이, 조직 개편...400명 감원"]))

if __name__ == "__main__":
    unittest.main()
