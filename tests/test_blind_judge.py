"""The weekly judge: evidence, one rule for events, deferral, review history and its own error rate."""
from contextlib import nullcontext
import csv
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import blind_audit, evaluation_detail, evidence, judges, review_pairs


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
        self.assertEqual(batch["protocol"], 8, "One judge alone is the earlier way")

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

    def test_error_rate_belongs_to_these_judges(self):
        m = blind_audit.metrics([dict(label=a, prediction=b) for a, b in ("AA", "AB", "BB", "BA")])
        panel = {"judge": blind_audit.fingerprint(),
                 "panels": {"release": dict(pairs=4, metrics=dict(first=m, second=m, final=m))}}
        with TemporaryDirectory() as folder, patch.object(blind_audit, "PANEL", Path(folder, "p.json")):
            self.assertIn("측정한 적 없음", blind_audit.judge_error())
            blind_audit.PANEL.write_text(json.dumps(panel), encoding="utf8")
            self.assertIn("| 2/4 |", blind_audit.judge_error())
            with patch.object(judges, "THIRD", "another"):
                self.assertIn("::warning::", blind_audit.judge_error())

    def test_panel_uses_the_evidence_of_the_weekly_run(self):
        from scripts import replay_judge
        parts = replay_judge.panels()
        self.assertEqual(set(parts), {"release", "forward", "weekly"})
        for name in ("release", "forward"):
            self.assertEqual(sum(row["same"] == "1" for row in parts[name]), 50)
        texts = []

        def look_up(articles):
            self.assertTrue(all(a["url"].startswith("http") for a in articles))
            return {a["id"]: dict(text="소개", links=set(), kinds=["page description"]) for a in articles}
        for rows in parts.values():
            answers = replay_judge.measure(rows, lambda a, b: texts.append(a["text"]) or "S", lambda a, b: "S", look_up=look_up)
            self.assertNotIn("소개", json.dumps(answers, ensure_ascii=False))
        self.assertEqual(set(texts), {"소개"})
        found = replay_judge.score(answers)
        self.assertEqual(found["metrics"]["second"]["scored"], len(answers))


class SecondJudgeTests(unittest.TestCase):
    def test_two_agree_and_none_objects(self):
        for given, wanted in (("AA", "A"), ("BB", "B"), ("AB", "C"), ("BA", "C"), ("CC", "C"), ("CA", "C"), ("BC", "C"),
                              ("CAA", "A"), ("BCB", "B"), ("CAB", "C"), ("CAC", "C"), ("ABA", "C"), ("CCA", "C")):
            self.assertEqual(judges.settle(*given)[0], wanted, given)

    def test_the_third_reads_only_what_it_can_settle(self):
        cases = [[item(name), item(name + "2")] for name in "abcde"]
        answers = dict(a="AA", b="AB", c="CA", d="BC", e="CC")
        letters = dict(A=["S", "S"], B=["R", "R"], C=["S", "R"])
        started, asked = [], []

        def judge(place):
            left = {name: iter(letters[given[place]]) for name, given in answers.items()}
            return lambda x, y: next(left[x["title"][0]])
        first = judge(0)
        found = judges.read(cases, lambda items: blind_audit.verdict(items, first), judge(1),
                            lambda x, y: asked.append(x["title"][0]) or "S", lambda name: started.append(name) or nullcontext())
        self.assertEqual(started, ["first", "second", "third"], "One model is in memory at a time")
        self.assertEqual(set(asked), {"c", "d"})
        self.assertEqual([(r["label"], r["reason"]) for r in found],
                         [("A", "agreed"), ("C", "judges_disagree"), ("A", "two_of_three"), ("C", "third_disagrees"), ("C", "both_unsure")])

    def test_it_answers_itself_where_the_first_follows_a_rule(self):
        pair = [item("하나", links={"a.kr/1"}, text="소개"), item("[위클리] 둘", links={"a.kr/1"})]
        seen = []
        self.assertEqual(judges.verdict(pair, lambda *x: seen.append(x) or "R")[1], "B")
        self.assertEqual(len(seen), 2)
        self.assertFalse(any("links" in x for pair in seen for x in pair))
        self.assertEqual(judges.verdict(pair, lambda *_: None)[1:], ("C", "no_answer"))

    def test_agreement_beyond_chance(self):
        self.assertEqual(judges.agreement([]), (None, None))
        self.assertEqual(judges.agreement([("A", "A"), ("B", "B")]), (1, 1))
        self.assertAlmostEqual(judges.agreement([("A", "A"), ("A", "B"), ("B", "A"), ("B", "B")])[1], 0)

    @patch("builtins.print")
    def test_every_answer_is_kept_and_blind(self, shown):
        date = "2026-12-23T06:00:00Z"
        titles = ("가나전자 신형 로봇 공개", "가나전자 신형 로봇 공개 행사", "라임건설 아파트 분양 시작", "라임건설 아파트 분양 시작 소식")
        rows = [dict(id=str(i), title=t, publishedAt=date, url=f"https://a.kr/{i}", story="hidden") for i, t in enumerate(titles)]

        def second(a, b):
            self.assertFalse({"story", "first", "label"} & {*a, *b})
            return "S" if "가나" in a["title"] else "R"
        batch, = blind_audit.audit(rows, date, [], lambda *_: "S", second=second)
        self.assertEqual((batch["protocol"], len(batch["judges"])), (blind_audit.PROTOCOL, 3))
        found = {p["ids"][0]: p for p in batch["pairs"]}
        self.assertEqual([(p["first"]["label"], p["second"]["label"], p["label"], p["reason"]) for p in (found["0"], found["2"])],
                         [("A", "A", "A", "agreed"), ("A", "B", "C", "judges_disagree")])
        self.assertEqual(batch["metrics"]["deferred"], 1)
        text = "\n".join(str(c.args[0]) for c in shown.call_args_list if c.args)
        self.assertIn("판정이 갈렸거나", text)
        # The open pair is listed without the group, so that a review of it stays blind.
        line, = [str(c) for c in shown.call_args_list if "- 첫 판정 같음" in str(c)]
        self.assertNotIn("묶", line)
        # The list for the review tells neither the reason nor any answer.
        todo = review_pairs.choose([batch], set(), agreed=1)
        self.assertEqual({r["left"] for r in todo}, {"0", "2"})
        self.assertEqual(set(todo[0]), set(review_pairs.SHOWN))
        self.assertEqual(review_pairs.choose([batch], {(date, "0", "1"), (date, "2", "3")}), [])
        with self.assertRaises(SystemExit):
            review_pairs.join(todo, [batch], ["judge"])
        done = review_pairs.join([dict(r, reviewed="A", relation="same", grounds="같은 발표") for r in todo], [batch], ["left", "judge", "model"])
        self.assertEqual({r["left"]: (r["judge"], r["model"]) for r in done}, {"0": ("A", "A"), "2": ("C", "A")})

    def test_errors_of_the_groups_and_of_the_judges_are_told_apart(self):
        pairs = [({"date": "d"}, dict(ids=[str(n), "x"], label=label, prediction=prediction)) for n, (label, prediction) in enumerate(("BA", "BA", "AB", "AA"))]
        with patch("builtins.print") as shown:
            blind_audit.blame(pairs, {("d", "0", "x"): "A", ("d", "1", "x"): "B"})
        self.assertIn("3쌍: 확인해 보니 묶기 오류 1, 판정 오류 1, 확인해도 알 수 없음 0, 확인 전 1", str(shown.call_args))


class TrendTests(unittest.TestCase):
    def rounds(self, *cells):
        return [dict(date=f"2026-12-{n + 1:02}T00:00:00Z", protocol=9, pairs=[dict(label=a, prediction=b) for a, b in cell]) for n, cell in enumerate(cells)]

    def lines(self, *cells):
        return "\n".join(evaluation_detail.trend(self.rounds(*cells), lambda b, p: p["label"]))

    def test_a_drop_is_told_from_chance(self):
        good, bad = ["AA"] * 20, ["AA"] * 10 + ["AB"] * 10
        self.assertIn("판단하지 않습니다", self.lines(good, good))
        self.assertNotIn("::warning::", self.lines(*[good] * 8))
        self.assertIn("::warning::성능 저하 의심: 재현율 최근 4회 40/80", self.lines(*[good] * 4, *[bad] * 4))
        self.assertIn("확정할 수 없습니다", self.lines(*[["AA"] * 3] * 8))

    def test_chance_of_a_difference(self):
        self.assertAlmostEqual(evaluation_detail.fisher(3, 3, 0, 3), 1 / 20)
        self.assertEqual(evaluation_detail.fisher(0, 5, 0, 5), 1)

    @unittest.skipUnless(find_spec("numpy"), "needs numpy")
    def test_parts_of_a_stored_sample(self):
        text = evaluation_detail.detail("reports/forward-2026-12-29.csv", rounds=20)
        self.assertIn("| 후보로 찾음 | 100.0%", text)
        self.assertRegex(text, r"\| 한 묶음이 됨 \| 66\.3%")
        self.assertRegex(text, r"\| 목록: 기술 뉴스 \| 9 \|.*표본 부족")
        # The parts of one division add up to the whole.
        whole = 134
        for axis in ("목록", "유형"):
            self.assertEqual(sum(int(line.split("|")[2]) for line in text.splitlines() if line.startswith(f"| {axis}:")), whole)

    def test_kinds(self):
        self.assertEqual(evaluation_detail.kind(["Show HN: A tool", "도구 공개"]), "원문과 번역")
        self.assertEqual(evaluation_detail.kind(["코스피 1% 상승", "증시 반등"]), "증시·환율 시황")
        self.assertEqual(evaluation_detail.kind(["가나전자 로봇 공개", "로봇 공개한 가나전자"]), "그 밖의 소식")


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
