from datetime import datetime, timedelta, timezone
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import fetch_feeds as feed
from scripts.build_site import build


def article(url, source, hours, title="여러 곳에 실린 같은 제목의 글", **extra):
    published = datetime.now(timezone.utc) - timedelta(hours=hours)
    stamp = published.isoformat(timespec="seconds").replace("+00:00", "Z")
    return {"id": url, "url": url, "title": title, "summary": "", "publishedAt": stamp, "firstSeenAt": stamp,
            "sourceIds": [source], "topics": [], "categories": "", **extra}


class RetentionTests(unittest.TestCase):
    def test_quiet_source_survives_busy_section(self):
        sources = [{"id": "busy", "type": "economy"}, {"id": "quiet", "type": "economy"}]
        busy = [article(f"https://busy.example/{i}", "busy", i * 2, f"바쁜 소스의 글 번호 {i}") for i in range(100)]
        quiet = [article("https://quiet.example/1", "quiet", 24 * 100, "가끔 발행하는 소스의 글")]
        with patch.dict(feed.SECTION_LIMITS, {"economy": 40}):
            kept = feed.merge_articles([], busy + quiet, sources)
        self.assertEqual(len(kept), 40)
        self.assertEqual(kept[-1]["sourceIds"], ["quiet"])

    def test_identity_survives_partial_feed_removal(self):
        sources = [{"id": "aggregator"}, {"id": "original"}]
        aggregator = "https://news.hada.io/topic?id=1"
        original = "https://example.com/post"
        listed = [article(aggregator, "aggregator", 1), article(original, "original", 5)]
        first = feed.merge_articles([], listed, sources)[0]
        self.assertEqual(first["url"], original)
        for url, source in [(original, "original"), (aggregator, "aggregator")]:
            with self.subTest(remaining=source):
                incoming = [article(url, source, 5)]
                feed.carry_identity(incoming, [first])
                result = feed.merge_articles([], incoming, sources)
                self.assertEqual(len(result), 1)
                for key in ("id", "url", "sourceIds", "firstSeenAt"):
                    self.assertEqual(result[0][key], first[key])

    def test_newer_copy_does_not_replace_known_id(self):
        sources = [{"id": "a"}, {"id": "b"}]
        known = article("https://a.example/1", "a", 10)
        result = feed.merge_articles([known], [article("https://b.example/1", "b", 1)], sources)
        self.assertEqual([item["id"] for item in result], [known["id"]])
        self.assertEqual(result[0]["sourceIds"], ["a", "b"])

    def test_html_response_is_reported(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, limit): return b"<!DOCTYPE html><html><body>Checking</body></html>"
        with patch.object(feed.time, "sleep"), patch.object(feed.urllib.request, "urlopen", return_value=Response()):
            self.assertIn("웹페이지", feed.read_feed({"id": "a", "url": "https://example.com"})[1])

    def test_build_splits_archive_and_versions_modules(self):
        with tempfile.TemporaryDirectory() as temp:
            site, target = Path(temp) / "site", Path(temp) / "public"
            (site / "data").mkdir(parents=True)
            recent, old = article("https://a.example/1", "a", 1), article("https://a.example/2", "a", 24 * 30)
            (site / "data/articles.json").write_text(json.dumps({"articles": [recent, old]}), encoding="utf-8")
            (site / "data/candidates.json").write_text('{"candidates":[]}')
            (site / "index.html").write_text('<script src="./app.js?v=old"></script>')
            (site / "app.js").write_text('import { x } from "./state.js";')
            (site / "state.js").write_text("export const x = 1;")
            build(site, target)
            data = json.loads((target / "data/articles.json").read_bytes())
            self.assertTrue(data["hasArchive"])
            self.assertEqual([item["id"] for item in data["articles"]], [recent["id"]])
            archive = json.loads((target / "data/archive.json").read_bytes())
            self.assertEqual([item["id"] for item in archive["articles"]], [old["id"]])
            version = (target / "index.html").read_text().split("?v=")[1].split('"')[0]
            self.assertNotEqual(version, "old")
            self.assertIn(f'./state.js?v={version}"', (target / "app.js").read_text())


if __name__ == "__main__":
    unittest.main()
