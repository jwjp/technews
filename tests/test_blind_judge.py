"""The weekly judge: evidence, one rule for events, deferral, review history and its own error rate."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import blind_audit, evidence


def item(title, time="2026-12-23T01:00", **more):
    return dict(time=time, title=title, **more)


class JudgeTests(unittest.TestCase):
    def test_doubt_is_set_aside(self):
        pair = [item("가나전자 새 공장 착공"), item("가나전자 공장 첫 삽")]
        self.assertEqual(blind_audit.verdict(pair, lambda *_: "S")[1:], ("A", "same"))
        self.assertEqual(blind_audit.verdict(pair, lambda *_: "R")[1:], ("B", "related"))
        for answers, reason in ((["S", "R"], "order_disagreement"), (["D", "S"], "order_disagreement"), (["S", None], "no_answer")):
            votes = iter(answers)
            self.assertEqual(blind_audit.verdict(pair, lambda *_: next(votes))[1:], ("C", reason))

    def test_known_relations_need_no_model(self):
        def never(*_):
            raise AssertionError
        links = [item("뉴욕 주변 자전거", links={"example.com/a"}), item("자전거로 뉴욕 둘러보기", links={"example.com/a", "news.example/1"})]
        self.assertEqual(blind_audit.verdict(links, never)[1:], ("A", "same_original"))
        digest = [item("스테이블코인 발행사도 자금세탁방지 규제"), item("[위클리크립토] 스테이블코인 규제 外")]
        self.assertEqual(blind_audit.verdict(digest, never)[1:], ("B", "digest"))

    def test_judge_reads_text_but_no_link(self):
        seen = []

        def look(a, b):
            seen.append((a, b))
            return "S"
        blind_audit.verdict([item("하나", text="본문 소개", links={"a.kr/1"}), item("둘", links={"b.kr/2"})], look)
        self.assertEqual(seen[0], seen[1][::-1])
        self.assertEqual(seen[0][0]["text"], "본문 소개")
        self.assertFalse(any("links" in x for pair in seen for x in pair))

    @patch("builtins.print")
    def test_publishers_text_is_not_kept(self, _):
        date = "2026-12-23T06:00:00Z"
        rows = [dict(id=str(i), title=f"기업 실적 발표 {i}", publishedAt=date, url=f"https://a.kr/{i}", story="hidden") for i in range(2)]

        def look_up(articles):
            self.assertFalse(any("story" in a for a in articles))
            return evidence.collect(articles, lambda url: {"text": "출판사의 소개 문장", "links": set()})
        batch = blind_audit.audit(rows, date, [], lambda *_: "S", look_up=look_up)[0]
        self.assertNotIn("출판사의", json.dumps(batch, ensure_ascii=False))
        self.assertEqual(batch["pairs"][0]["evidence"], [["page description"]] * 2)
        self.assertEqual(batch["protocol"], blind_audit.PROTOCOL)

    def test_first_label_and_correction_are_both_kept(self):
        with open("reports/weekly-review.csv", encoding="utf8", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertTrue(all(row["judge"] in "ABC" and row["reviewed"] in "ABC" and row["grounds"] for row in rows))
        for row in rows:
            self.assertEqual(row["reviewed"] == "A", row["relation"] == "same", row["title1"])
        batches = [{"date": date, "protocol": 6, "pairs": [
            dict(ids=[r["left"], r["right"]], label=r["judge"], prediction=r["model"]) for r in rows if r["batch"] == date]}
            for date in ("2026-12-24T01:00:33Z", "2026-12-27T17:04:41Z")]  # the rounds reviewed in full
        with patch("builtins.print") as shown:
            blind_audit.summary(batches)
        text = "\n".join(str(call.args[0]) for call in shown.call_args_list if call.args)
        self.assertIn("2회차, 90쌍", text)
        self.assertIn("73.3%", text)
        self.assertIn("100.0%", text)

    def test_error_rate_belongs_to_one_judge(self):
        panel = {"judge": blind_audit.fingerprint(), "pairs": 4, "metrics": blind_audit.metrics(
            [dict(label=a, prediction=b) for a, b in ("AA", "AB", "BB", "BA")])}
        with TemporaryDirectory() as folder, patch.object(blind_audit, "PANEL", Path(folder, "p.json")):
            self.assertIn("측정한 적 없음", blind_audit.judge_error())
            blind_audit.PANEL.write_text(json.dumps(panel), encoding="utf8")
            self.assertIn("틀림 2/4", blind_audit.judge_error())
            blind_audit.PANEL.write_text(json.dumps(dict(panel, judge="other")), encoding="utf8")
            self.assertIn("::warning::", blind_audit.judge_error())

    def test_panel_uses_the_evidence_of_the_weekly_run(self):
        from scripts import replay_judge
        rows = replay_judge.panel()
        self.assertEqual(sum(row["same"] == "1" for row in rows), len(rows) / 2)
        texts = []

        def look_up(articles):
            self.assertTrue(all(a["url"].startswith("http") for a in articles))
            return {a["id"]: dict(text="소개", links=set(), kinds=["page description"]) for a in articles}
        answers = replay_judge.measure(rows, lambda a, b: texts.append(a["text"]) or "S", look_up)
        self.assertEqual(set(texts), {"소개"})
        self.assertNotIn("소개", json.dumps(answers, ensure_ascii=False))


class EvidenceTests(unittest.TestCase):
    def test_one_address_for_one_page(self):
        name = evidence.canonical("https://www.Example.com/a/?utm_source=x&id=3")
        self.assertEqual(name, evidence.canonical("http://m.example.com/a?id=3"))
        self.assertNotEqual(name, evidence.canonical("https://example.com/a?id=4"))

    def test_page_and_fallback(self):
        page = '<meta charset="utf-8"><meta property="og:description" content="첫 &amp; 소개"><link rel="canonical" href="/news/1">'
        self.assertEqual(evidence.parse(page.encode(), "https://a.kr/x"), {"text": "첫 & 소개", "links": {"a.kr/news/1"}})
        front = b'<link rel="canonical" href="https://a.kr/">'
        self.assertEqual(evidence.parse(front, "https://a.kr/x")["links"], set())

        def closed(url):
            raise OSError
        found = evidence.collect([dict(id="1", title="제목", url="https://a.kr/x", summary="<b>피드</b> 소개")], closed)["1"]
        self.assertEqual((found["text"], found["kinds"]), ("피드 소개", ["feed summary", "page unreachable"]))


if __name__ == "__main__":
    unittest.main()
