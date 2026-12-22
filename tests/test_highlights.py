from datetime import datetime, timedelta, timezone
import unittest

from scripts.classification import reclassify
from scripts.highlights import PER_SECTION, SHOWN_ARTICLES, highlights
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


if __name__ == "__main__":
    unittest.main()
