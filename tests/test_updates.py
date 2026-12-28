import contextlib
import io
import json
from datetime import datetime, timedelta, timezone
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from uuid import uuid4
from xml.etree import ElementTree as ET

from scripts import fetch_feeds as feed
from scripts.build_site import build
from scripts.report_failures import reports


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

    def test_curl_errors_keep_their_cause(self):
        url = "https://rss.etnews.com/03.xml"
        for code, message, expected in [
            (22, b"curl: (22) The requested URL returned error: 403", "HTTP 403"),
            (28, b"curl: (28) Connection timed out", "시간 초과"),
            (35, b"curl: (35) TLS error", "연결 오류"),
        ]:
            error = feed.subprocess.CalledProcessError(code, "curl", stderr=message)
            with self.subTest(code=code), patch.object(feed.subprocess, "run", side_effect=error) as curl, \
                    patch.object(feed.urllib.request, "urlopen") as request, \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(feed.read_feed({"url": url}, True)[1], expected)
                self.assertEqual(curl.call_count, 1)
                request.assert_not_called()

    def test_refused_site_gets_quick_checks_until_it_answers(self):
        answers = {"a1": "HTTP 403", "a2": "시간 초과", "a3": "", "a4": "XML 오류 (행 1)", "a5": "", "b1": ""}
        calls = {}

        def read(source, quick):
            calls[source["id"]] = quick
            return [], answers[source["id"]]

        sources = [{"id": sid, "url": f"https://{sid[0]}.example/{sid}"} for sid in answers]
        with patch.object(feed.time, "sleep"), patch.object(feed, "read_feed", side_effect=read):
            results = feed.read_feeds(sources)
        self.assertEqual([error for _, error in results], list(answers.values()))
        self.assertEqual(calls, {"a1": False, "a2": True, "a3": True, "a4": False, "a5": False, "b1": False})

    def test_intermittent_failures_are_reported_once_per_site(self):
        item = {}
        for check in range(30):
            item = feed.track_recent({"id": "a", "ok": check % 3 != 2}, item)
        self.assertEqual((len(item["recentChecks"]), item["recentFailures"]), (24, 8))
        failing = {**item, "ok": False}
        document = {
            "sources": [{"id": sid, "url": url} for sid, url in [
                ("a", "https://one.example/1"), ("b", "https://one.example/2"),
                ("c", "https://two.example/"), ("d", "https://three.example/")]],
            "sourceHealth": [failing, {**failing, "id": "b"}, {**item, "id": "c", "ok": True},
                             {"id": "d", "ok": False, "recentChecks": "0", "recentFailures": 1}],
        }
        (title, body), = reports(document)
        self.assertIn("one.example", title)
        self.assertIn("a 8/24회, b 8/24회", body)

    def test_malformed_xml_and_empty_feed(self):
        with patch.object(feed, "fetch_xml", side_effect=lambda url, quick: ET.fromstring(url)):
            self.assertIn("XML", feed.read_feed({"url": "<rss>"})[1])
            self.assertIn("유효", feed.read_feed({"url": "<rss/>"})[1])

    def test_empty_feed_is_checked_with_the_publisher(self):
        now = datetime.now(timezone.utc)
        source = {"id": "a", "url": "feed", "type": "economy", "emptyCheck": {
            "hours": 6, "page": "page", "sitemap": "map", "pattern": r"/view/(\d+)\?trc=main"}}
        empty = "<rss><channel><title>t</title></channel></rss>"

        def sitemap(*ages):
            return ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                    'xmlns:n="http://www.google.com/schemas/sitemap-news/0.9">' + "".join(
                        f"<url><loc>https://example.org/view/{i}</loc><n:news><n:publication_date>"
                        f"{(now - timedelta(hours=age)).isoformat()}</n:publication_date><n:title>Title {i}</n:title>"
                        "</n:news></url>" for i, age in enumerate(ages)) + "</urlset>")

        def read(feed_xml, ages, listed=range(6), links=()):
            answers = {"feed": feed_xml, "map": sitemap(*ages),
                       "page": "".join(f'<a href="/view/{i}?trc=main">' for i in (*listed, *links)) + '<a href="/view/9?trc=hot">'}
            with patch.object(feed, "download", side_effect=lambda url, quick: answers[url].encode()), \
                    patch.object(feed.time, "sleep"), contextlib.redirect_stderr(io.StringIO()), \
                    contextlib.redirect_stdout(io.StringIO()):
                return feed.read_feed(source)
        # The last article is recent but belongs to another section. It shows that the sitemap is up to date.
        old = [8, 9, 10, 11, 12, 13, 14, 15, 16, 1]
        self.assertEqual(read(empty, old), ([], feed.QUIET))
        # An article from a side column does not belong to the section.
        self.assertEqual(read(empty, old[:-1] + [2, 1]), ([], feed.QUIET))
        # A page article without a date is harmless while it is older than the period, but not when it is newer.
        self.assertEqual(read(empty, old, listed=range(1, 6), links=[0]), ([], feed.QUIET))
        self.assertNotEqual(read(empty, old, links=[50])[1], feed.QUIET)
        # A sitemap that stopped says nothing about the last hours.
        for stopped in ([8.5, 9, 10, 11, 12, 13], [30, 31, 32, 33, 34, 35]):
            entries, error = read(empty, stopped)
            self.assertEqual(entries, [])
            self.assertTrue(error and error != feed.QUIET)
        entries, error = read(empty, [1] + old)
        self.assertEqual(([e["title"] for e in entries], error), (["Title 0"], ""))
        self.assertEqual(entries[0]["id"], feed.hashlib.sha256(b"https://example.org/view/0").hexdigest()[:20])
        # Anything that cannot be confirmed stays a failure.
        for broken in (read(empty, old, listed=[]), read(empty, []), read(empty, [1, 2, 3, 4, 5]),
                       read("<rss/>", old), read(empty.replace("</channel>", "<item/></channel>"), old)):
            self.assertEqual(broken[0], [])
            self.assertTrue(broken[1] and broken[1] != feed.QUIET, broken)

    def test_quiet_is_neither_success_nor_failure(self):
        before = {"id": "a", "ok": True, "lastSuccessAt": "before", "recentChecks": "10"}
        item = feed.track_recent(feed.quiet_health("a", before, "2026-12-28T00:00:00Z"), before)
        self.assertEqual((item["ok"], item["lastSuccessAt"], item["recentChecks"], item["recentFailures"]),
                         (False, "before", "10-", 1))
        self.assertEqual(feed.failed_health("a", item, "later", "error")["consecutiveFailures"], 1)
        self.assertEqual(reports({"sources": [{"id": "a", "url": "https://a.example/"}],
                                  "sourceHealth": [{**item, "recentFailures": 20}]}), [])

    def test_endless_silence_becomes_a_failure(self):
        health = {"id": "a", "ok": True, "lastSuccessAt": "2026-12-01T00:00:00Z", "recentChecks": "1"}
        for hour in range(0, 63, 3):
            now = f"2026-12-{1 + hour // 24:02}T{hour % 24:02}:00:00Z"
            health = feed.track_recent(feed.quiet_health("a", health, now), health)
            self.assertEqual(bool(health.get("quiet")), hour <= feed.QUIET_LIMIT_HOURS, hour)
            if hour == 12:
                # A failure in between does not start the count again.
                health = feed.track_recent(feed.failed_health("a", health, now, "HTTP 500"), health)
        self.assertEqual(health["quietSince"], "2026-12-01T00:00:00Z")
        self.assertGreaterEqual(health["recentFailures"], 8)
        self.assertEqual(health["recentChecks"][-3:], "000")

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

    def test_build_replaces_previous_output_only_after_success(self):
        with tempfile.TemporaryDirectory() as temp:
            site, target = Path(temp) / "site", Path(temp) / "public"
            (site / "data").mkdir(parents=True)
            (site / "data/articles.json").write_text('{"articles":[]}', encoding="utf-8")
            candidates = site / "data/candidates.json"
            candidates.write_text('{"candidates":[]}', encoding="utf-8")
            build(site, target)
            (target / "old-file").write_text("old", encoding="utf-8")
            candidates.write_text("invalid JSON", encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                build(site, target)
            self.assertTrue((target / "old-file").exists())
            candidates.write_text('{"candidates":[]}', encoding="utf-8")
            build(site, target)
            self.assertFalse((target / "old-file").exists())
            self.assertEqual({path.name for path in Path(temp).iterdir()}, {"site", "public"})

    @unittest.skipUnless(sys.platform == "win32", "Windows access rules")
    def test_build_output_keeps_the_access_rules_of_its_folder(self):
        # A folder from tempfile has its own rules, so the check needs a normal one.
        folder = Path(tempfile.gettempdir()) / f"technews-test-{uuid4().hex[:8]}"
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        site, target = folder / "site", folder / "public"
        (site / "data").mkdir(parents=True)
        for name in ("articles", "candidates"):
            (site / f"data/{name}.json").write_text(json.dumps({name: []}), encoding="utf-8")
        build(site, target)

        def rules(path):
            output = subprocess.run(["icacls", str(path)], capture_output=True, check=True).stdout
            return output.replace(str(path).encode("mbcs"), b"").split()

        self.assertEqual(rules(target), rules(site))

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
                read.side_effect = lambda source, quick: ([], "failure") if source["id"] == "a" else ([entry], "")
                self.assertEqual(feed.main(), 0)
                checkpoint = output.read_bytes()
                health = json.loads(checkpoint)["sourceHealth"]
                self.assertEqual([item["id"] for item in health], ["a", "b"])
                self.assertEqual(health[0]["consecutiveFailures"], 1)
                self.assertTrue(health[1]["ok"])
                self.assertEqual([item["recentChecks"] for item in health], ["0", "1"])
                read.side_effect = lambda source, quick: ([], "failure")
                self.assertEqual(feed.main(), 1)
                self.assertEqual(output.read_bytes(), checkpoint)

    def test_retry_reads_only_failed_feeds(self):
        with tempfile.TemporaryDirectory() as temp:
            sources, output = Path(temp) / "sources.json", Path(temp) / "articles.json"
            sources.write_text('[{"id":"a"},{"id":"b"},{"id":"c"}]')
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            working = {"b"}
            calls = []

            def read(source, quick):
                sid = source["id"]
                calls.append(sid)
                return ([dict(id=sid, sourceIds=[sid], url=f"https://example.org/{sid}", title=f"Article {sid}",
                              publishedAt=now, summary="")], "") if sid in working else ([], "HTTP 403")

            def run(*args):
                calls.clear()
                with patch("sys.argv", ["fetch", *args]):
                    self.assertEqual(feed.main(), 0)
                return json.loads(output.read_bytes())

            with patch.object(feed, "SOURCES", sources), patch.object(feed, "OUTPUT", output), \
                    patch.object(feed, "read_feed", side_effect=read), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                run()
                first = run()
                before = output.read_bytes()
                run("--retry-failed")
                self.assertEqual(sorted(calls), ["a", "c"])
                self.assertEqual(output.read_bytes(), before)
                working.add("a")
                document = run("--retry-failed")
                health = document["sourceHealth"]
                self.assertEqual([item["id"] for item in health], ["a", "b", "c"])
                self.assertEqual([item["ok"] for item in health], [True, True, False])
                self.assertEqual([item["recentChecks"] for item in health], ["01", "11", "00"])
                self.assertEqual(health[0]["recentFailures"], 1)
                self.assertEqual(health[1:], first["sourceHealth"][1:])
                self.assertEqual({item["id"] for item in document["articles"]}, {"a", "b"})
                working.add("c")
                run("--retry-failed")
                before = output.read_bytes()
                run("--retry-failed")
                self.assertEqual(calls, [])
                self.assertEqual(output.read_bytes(), before)
