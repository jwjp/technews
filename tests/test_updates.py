import contextlib
import io
import json
from datetime import datetime, timezone
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from xml.etree import ElementTree as ET

from scripts import fetch_feeds as feed
from scripts.build_site import build


class UpdateTests(unittest.TestCase):
    def test_error_types_survive_retry(self):
        for error, prefix in [(HTTPError("url", 503, "", {}, None), "HTTP 503"),
                              (URLError(TimeoutError()), "시간 초과"),
                              (URLError("offline"), "연결 오류")]:
            with self.subTest(prefix=prefix), patch.object(feed.time, "sleep"), \
                    patch.object(feed.urllib.request, "urlopen", side_effect=error) as request:
                self.assertEqual(feed.read_feed({"url": "https://example.com"})[1], prefix)
                self.assertEqual(request.call_count, 2)

    def test_curl_reads_a_feed_blocked_for_python_on_cloud_runner(self):
        xml = b"<rss><channel><item><title>Recovered</title></item></channel></rss>"
        with patch.object(feed.urllib.request, "urlopen",
                          side_effect=HTTPError("url", 403, "", {}, None)) as request, \
                patch.object(feed.subprocess, "run",
                             return_value=type("Result", (), {"stdout": xml})()) as curl:
            root = feed.fetch_xml("https://www.hankyung.com/feed/finance")
            self.assertEqual(root.findtext(".//title"), "Recovered")
            self.assertEqual(curl.call_count, 1)
            request.assert_not_called()
            self.assertIn("--max-filesize", curl.call_args.args[0])

    def test_malformed_xml_and_empty_feed(self):
        with patch.object(feed, "fetch_xml", side_effect=lambda url: ET.fromstring(url)):
            self.assertIn("XML", feed.read_feed({"url": "<rss>"})[1])
            self.assertIn("유효", feed.read_feed({"url": "<rss/>"})[1])

    def test_streak_reset(self):
        previous = {"ok": True, "lastSuccessAt": "before"}
        for i in range(1, 9):
            previous = feed.failed_health("a", previous, str(i), "error")
            self.assertEqual(previous["consecutiveFailures"], i)
            self.assertEqual(previous["failedSince"], "1")
            self.assertEqual(previous["lastSuccessAt"], "before")
        previous["ok"] = True
        self.assertEqual(feed.failed_health("a", previous, "9", "error")["consecutiveFailures"], 1)

    def test_classification(self):
        self.assertIn("개발", feed.article_topics("Docker로 API를 배포", {}))
        self.assertIn("AI", feed.article_topics("Codex를 이용한 작업", {}))
        self.assertNotIn("주식", feed.article_topics("건물주가 바뀐다", {"type":"economy"}))
        self.assertIn("주식", feed.article_topics("나스닥 하락", {"type":"economy"}))
        self.assertIn("부동산", feed.article_topics("실거래가 공개", {"type":"economy"}))

    def test_build_preserves_checkpoint(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp) / "site"
            target = Path(temp) / "public"
            (site / "data").mkdir(parents=True)
            articles = site / "data/articles.json"
            articles.write_text('{"articles":[{"categories":"x","title":"t","publishedAt":"2026-12-01T00:00:00Z"}],"retentionHistory":[]}')
            (site / "data/candidates.json").write_text('{"candidates":[],"archive":[1]}')
            build(site, target)
            self.assertIn("retentionHistory", json.loads(articles.read_bytes()))
            self.assertEqual(json.loads((target / "data/articles.json").read_bytes()),
                             {"articles": [{"title": "t", "publishedAt": "2026-12-01T00:00:00Z"}], "hasArchive": False})
            self.assertEqual(json.loads((target / "data/candidates.json").read_bytes()), {"candidates": []})

    def test_partial_failure_and_empty_run(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            sources = path / "sources.json"
            output = path / "articles.json"
            sources.write_text('[{"id":"a"},{"id":"b"}]')
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            entry = dict(id="one", sourceIds=["b"], url="https://example.org/",
                         title="Test article", publishedAt=now, summary="")
            with patch.object(feed, "SOURCES", sources), patch.object(feed, "OUTPUT", output), \
                    patch.object(feed, "read_feed") as read, patch("sys.argv", ["fetch"]), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                read.side_effect = lambda source: ([], "failure") if source["id"] == "a" else ([entry], "")
                self.assertEqual(feed.main(), 0)
                checkpoint = output.read_bytes()
                health = json.loads(checkpoint)["sourceHealth"]
                self.assertEqual([item["id"] for item in health], ["a", "b"])
                self.assertEqual(health[0]["consecutiveFailures"], 1)
                self.assertTrue(health[1]["ok"])
                read.side_effect = lambda source: ([], "failure")
                self.assertEqual(feed.main(), 1)
                self.assertEqual(output.read_bytes(), checkpoint)
