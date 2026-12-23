from datetime import datetime, timedelta, timezone
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET

from scripts import fetch_feeds as feed
from scripts.build_site import version_assets
from scripts.classification import SECTIONS, SLUGS, sections_of
from scripts.feeds import article_origin, write_feeds
from scripts.stories import assign_stories

START = datetime(2026, 12, 18, tzinfo=timezone.utc)
# Unrelated headlines give common words a realistic weight.
FILLER = [f"{a} {b}" for a in ("반도체 수출", "아파트 청약", "로봇 전시회", "은행 금리", "전기차 충전")
          for b in ("전망 발표", "일정 공개", "행사 개최", "규모 확대", "기준 변경", "지원 종료")]


def stories(*titles):
    """Return the story of each (title, source, hours) entry."""
    articles = [{"id": f"f{i}", "title": title, "sourceIds": [f"filler{i}"], "publishedAt": START.isoformat()}
                for i, title in enumerate(FILLER)]
    for i, (title, source, hours) in enumerate(titles):
        articles.append({"id": f"a{i}", "title": title, "sourceIds": [source],
                         "publishedAt": (START + timedelta(hours=hours)).isoformat()})
    assign_stories(articles, [{"id": "a", "type": "news"}, {"id": "b", "type": "news"}, {"id": "blog"}])
    return [item.get("story") for item in articles[len(FILLER):]]


class StoryTests(unittest.TestCase):
    def test_conflicting_reports(self):
        from scripts.stories import conflicts
        self.assertTrue(conflicts("코스피 외국인 매수에 상승", "코스피 외국인 매도에 급락"))
        self.assertTrue(conflicts("1분기 매출 발표", "2분기 매출 공개"))
        self.assertFalse(conflicts("코스피 급등", "코스피 강세"))

    def test_origin_prefers_original_blog_then_section(self):
        sources = {
            "index": {"url": "https://directory.example/all"},
            "a": {"url": "https://rss.blog.naver.com/a.xml", "type": "economy-blog"},
            "b": {"url": "https://rss.blog.naver.com/b.xml", "type": "economy-blog"},
            "news": {"url": "https://feeds.example/rss", "siteUrl": "https://www.daily.example/",
                     "type": "news"},
        }
        item = {"sourceIds": list(sources), "url": "https://blog.naver.com/b/123"}
        self.assertIs(article_origin(item, sources, "economy-blog"), sources["b"])
        item["url"] = "https://m.blog.naver.com/PostView.naver?blogId=b&logNo=123"
        self.assertIs(article_origin(item, sources, "economy-blog"), sources["b"])
        item["url"] = "https://daily.example/article"
        self.assertIs(article_origin(item, sources, "reading"), sources["news"])
        item["url"] = "https://unknown.example/article"
        self.assertIs(article_origin(item, sources, "news"), sources["news"])
        self.assertIs(article_origin(item, sources, "reading"), sources["index"])

    def test_same_news_is_grouped_under_the_oldest(self):
        self.assertEqual(stories(
            ("공정위, 진에어에 이행강제금 107억 부과... 좌석 공급 의무 위반", "b", 2),
            ("공정위, 진에어에 이행강제금 107억원…청주~제주 좌석 유지 의무 위반", "a", 0)), ["a1", "a1"])

    def test_lookalikes_stay_separate(self):
        for first, second, gap in [
            (("GS건설, 도시정비 수주 11조원 돌파⋯창사 이래 최대", "a"), ("대우건설, 도시정비 수주 8조원 돌파…창사 이래 최대", "b"), 3),
            (("오늘의 로봇 기업 주식 시세(2026-12-14)", "a"), ("오늘의 로봇 기업 주식 시세(2026-12-15)", "a"), 24),
            (("ELB for Envoy 활용하기 [1부: Gateway 대체]", "a"), ("ELB for Envoy 활용하기 [2부: 트래픽 분배]", "b"), 1),
            (("뉴욕증시, 기술주 반등에 나스닥 상승 마감", "a"), ("뉴욕증시, 기술주 반등에 나스닥 상승 마감", "b"), 30),
            (("Node.js 26, 인증 없이 원격 코드 실행 가능한 취약점(CVE-2026-1) 긴급 업데이트 권고", "a"),
             ("Oracle, 인증 없이 원격 코드 실행 가능한 취약점(CVE-2026-2) 긴급 업데이트 권고", "b"), 1),
            (("지금 우리 국장은? (feat 물가 지표)", "blog"), ("지금 우리 국장은? (feat 국민연금)", "blog"), 5),
            (("구미 파크원 데시앙 선착순 계약 진행", "a"), ("구미 파크원 데시앙 선착순 계약 진행", "b"), 60),
        ]:
            with self.subTest(title=first[0]):
                self.assertEqual(stories((*first, 0), (*second, gap)), [None, None])

    def test_window_covers_the_whole_story(self):
        title = "공정위, 진에어에 이행강제금 107억 부과... 좌석 공급 의무 위반"
        self.assertEqual(stories((title, "a", 0), (title, "b", 30), (title, "c", 60)), ["a0", "a0", None])
        market = "코스피, 저가 매수세에 반등해 5030선 마감"
        self.assertEqual(stories((market, "a", 0), (market, "b", 6), (market, "c", 12)), ["a0", "a0", None])

    def test_sections_match_the_reader(self):
        cases = json.loads(Path(__file__).with_name("section_cases.json").read_text(encoding="utf-8"))
        for case in cases:
            with self.subTest(case["name"]):
                self.assertEqual(sections_of(case["types"]), set(case["sections"]))

    def test_topic_feeds(self):
        self.assertEqual({name for names in SECTIONS.values() for name in names}, set(SLUGS))
        self.assertEqual(len(set(SLUGS.values())), len(SLUGS))
        def item(key, hours, **extra):
            return {"id": key, "title": f"<{key}> & \x0b", "url": f"https://example.com/{key}?a=1&b=2", "summary": "",
                    "publishedAt": (START + timedelta(hours=hours)).isoformat(), "sourceIds": ["n"], "topics": ["AI"], **extra}
        data = {"generatedAt": START.isoformat(), "sources": [{"id": "n", "type": "news"}, {"id": "e", "type": "economy"}],
                "articles": [item("late", 2, story="early"), item("early", 0, story="early"),
                             item("both", 1, sourceIds=["n", "e"], topics=["보안", "정책"],
                                  topicsBySection={"news": ["보안"], "economy": ["정책"]})]}
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "feeds"
            write_feeds(folder, data, SECTIONS, SLUGS)
            ids = lambda name: [node.text for node in ET.parse(folder / name).iter("guid")]
            self.assertEqual(ids("news.xml"), ["both", "early"])
            self.assertEqual(ids("news-ai.xml"), ["early"])
            self.assertEqual(ids("news-security.xml"), ["both"])
            self.assertEqual(ids("economy-policy.xml"), ["both"])
            self.assertEqual(ids("reading.xml"), [])
            self.assertEqual(next(ET.parse(folder / "news-ai.xml").iter("item")).find("title").text, "<early> & ")

    def test_worker_lists_versioned_shell(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)
            (target / "app.js").write_text("1")
            (target / "sw.js").write_text('const VERSION = "__VERSION__"; const ASSETS = "__ASSETS__";')
            version_assets(target)
            code = (target / "sw.js").read_text()
            version = code.split('"')[1]
            assets = json.loads(code.split("ASSETS = ")[1].rstrip(";"))
            self.assertEqual(assets, ["./", f"./app.js?v={version}"])


class RequestTests(unittest.TestCase):
    def test_one_request_per_site_and_stable_order(self):
        sources = [{"id": str(i), "url": f"https://site{i % 3}.example/{i}"} for i in range(9)]
        active, most, lock = {}, {}, threading.Lock()

        def read(source, quick):
            host = source["url"].split("/")[2]
            with lock:
                active[host] = active.get(host, 0) + 1
                most[host] = max(most.get(host, 0), active[host])
            time.sleep(0.005)
            with lock:
                active[host] -= 1
            return [source["id"]], ""
        with patch.object(feed, "read_feed", side_effect=read), patch.object(feed, "HOST_DELAY_SECONDS", 0):
            results = feed.read_feeds(sources)
        self.assertEqual([entries[0] for entries, _ in results], [source["id"] for source in sources])
        self.assertEqual(set(most.values()), {1})


if __name__ == "__main__":
    unittest.main()
