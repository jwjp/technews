"""Groups must not fall apart between two builds, and must still be able to change."""
import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import events, evaluation_archive, market_close, pair_model, remember_groups
from scripts.fetch_feeds import carry_identity, merge_articles

try:
    import numpy as np
except ImportError:
    np = None

START = datetime(2026, 12, 28, 6, 40, tzinfo=timezone.utc)  # Monday 15:40 in Korea


def row(name, title, minutes=0, source="n", **more):
    return dict(id=name, title=title, sourceIds=[source], summary="", topics=[], url="https://example.org/" + name,
                publishedAt=(START + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z"), **more)


class CloseTests(unittest.TestCase):
    def found(self, title, minutes=0):
        got = market_close.report(title, row("a", title, minutes)["publishedAt"])
        return got and (got["key"][0], got["percent"], got["level"], got["direction"])

    def test_reads_market_figures_and_direction(self):
        self.assertEqual(self.found("[속보] 코스피 107.34p(2.05%) 내린 5139.09(마감)"), ("kospi", [2.05], [5139.09], -1))
        self.assertEqual(self.found("코스피, 외인 매도에 5,200선 내줘"), ("kospi", [], [5200.0], -1))
        # What is said of the second market does not describe the first.
        self.assertEqual(self.found("코스피 2% 하락 마감…코스닥은 3% 상승"), ("kospi", [2.0], [], -1))

    def test_other_moments_and_subjects(self):
        for title in ("코스피 장중 5200선 붕괴", "코스피 2% 하락 출발", "내년 코스피 6000 전망", "코스피200 선물 2% 하락 마감",
                      "가나전자 5% 상승 마감", "코스피 상장 첫날 20% 급등 마감"):
            self.assertIsNone(self.found(title), title)
        # Hours later only the word for the close makes it a report of the close.
        self.assertIsNone(self.found("코스피 2% 하락, 외국인은 왜 팔았나", 150))
        self.assertIsNone(self.found("코스피 2% 하락 마감", 24 * 60 * 5), "Saturday")

    def test_joins_one_close_only(self):
        rows = [row("a", "[속보] 코스피 107.34p(2.05%) 내린 5139.09(마감)"), row("b", "외국인 투매에 코스피 2%대 하락 마감", 20),
                row("c", "코스피 1% 상승 마감", 25), row("d", "코스닥 2% 내린 744 마감", 25), row("e", "코스피 2% 하락 마감", 24 * 60),
                row("f", "코스피 2% 하락 마감", 30, source="blog")]
        self.assertEqual(market_close.closing(rows, {"n"}), {(1, 0)})


class OpenTests(unittest.TestCase):
    """The first reports of a Korean trading day, 09:00 to 09:45. START is 15:40."""
    EARLY = -(6 * 60 + 40)

    def test_joins_the_reports_of_one_opening(self):
        at = self.EARLY
        rows = [row("a", "[속보] 코스피, 32.15p(0.62%) 오른 5,214.30 출발", at), row("b", "코스피 상승 출발…반도체 강세", at + 12),
                row("c", "코스피, 장 초반 1%대 하락", at + 20), row("d", "코스닥 0.8% 오른 912 개장", at + 5),
                row("e", "코스피 1% 상승 출발", at + 24 * 60), row("f", "코스피 상승 출발", at + 6, source="blog"),
                row("g", "코스피 1% 상승 마감", 10)]
        # Not the fall, the other market, the next day, a blog or the close.
        self.assertEqual(market_close.closing(rows, {"n"}), {(1, 0)})

    def test_later_in_the_morning_is_another_report(self):
        for minutes, wanted in ((0, True), (45, True), (50, False), (120, False)):
            title = "코스피 1% 상승 출발"
            self.assertEqual(bool(market_close.report(title, row("a", title, self.EARLY + minutes)["publishedAt"])), wanted, minutes)

    def test_other_subjects_in_the_same_minutes(self):
        for title in ("코스피 상승 출발 전망", "가나전자, 장 초반 5% 급등", "코스피 어제 2% 하락 마감", "코스피 투자자가 알아둘 점",
                      "코스피200 선물 상승 출발", "뉴욕증시 상승 출발"):
            self.assertIsNone(market_close.report(title, row("a", title, self.EARLY + 5)["publishedAt"]), title)


class FormerTitleTests(unittest.TestCase):
    def test_first_headline_and_words_are_carried(self):
        old = row("a", "해약준비금 39조 풀린다", contentWords="abcd", grouped="v:s")
        new = row("x", "보험사들 쌓아둔 39조 어디로")
        # The merge drops what is older than a month.
        old["publishedAt"] = new["publishedAt"] = datetime.now(timezone.utc).isoformat()
        new["url"] = old["url"]
        # As in main(): the identity first, then the merge without the old copy.
        carry_identity([new], [old])
        merged, = merge_articles([], [new], [dict(id="n", type="news")])
        self.assertEqual((merged["id"], merged["title"], merged["formerTitle"], merged["contentWords"], merged["grouped"]),
                         ("a", "보험사들 쌓아둔 39조 어디로", "해약준비금 39조 풀린다", "abcd", "v:s"))
        again = dict(new, id="y")
        del again["formerTitle"]
        carry_identity([again], [merged])
        self.assertEqual(again["formerTitle"], "해약준비금 39조 풀린다")
        # Back to the first headline: the other one is now the former.
        back = dict(old, id="z")
        carry_identity([back], [merged])
        self.assertEqual(back["formerTitle"], "보험사들 쌓아둔 39조 어디로")
        same, = merge_articles([], [dict(old, formerTitle=old["title"])], [dict(id="n", type="news")])
        self.assertNotIn("formerTitle", same)

    def test_vectors_cover_both_headlines(self):
        rows = [row("a", "새 제목", formerTitle="옛 제목"), row("b", "다른 글")]
        self.assertEqual(events.headlines(rows), ["새 제목", "다른 글", "옛 제목"])
        self.assertEqual(evaluation_archive.headlines(rows), events.headlines(rows))
        again = evaluation_archive.restore(json.loads(json.dumps(evaluation_archive.reduce(
            dict(generatedAt="2026-12-28T07:00:00Z", sources=[dict(id="n", type="news")], articles=rows)))))
        self.assertEqual([a["formerTitle"] for a in again["articles"]], ["옛 제목", ""])


class RememberTests(unittest.TestCase):
    def test_only_a_complete_build_is_remembered(self):
        with TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as shown:
            groups, articles = Path(folder, "groups.json"), Path(folder, "articles.json")
            data = dict(generatedAt="now", articles=[row("a", "가"), row("b", "나"), row("c", "다", grouped="old:c")])
            articles.write_text(json.dumps(data), encoding="utf8")
            groups.write_text(json.dumps(dict(generatedAt="now", stories=dict(a="s", b="s"))), encoding="utf8")
            with patch.object(remember_groups, "GROUPS", groups), patch.object(remember_groups, "LOCAL_ARTICLES", articles):
                with patch.dict(os.environ, EVENT_VECTORS="1", EVENT_SCORES="0"):
                    remember_groups.main()
                self.assertEqual(json.loads(articles.read_bytes()), data)
                self.assertIn("::warning::", shown.getvalue())
                with patch.dict(os.environ, EVENT_VECTORS="1", EVENT_SCORES="1"):
                    remember_groups.main()
                    kept = [a.get("grouped") for a in json.loads(articles.read_bytes())["articles"]]
                    self.assertEqual(kept, [f"{pair_model.version()}:s"] * 2 + [None])
                    groups.write_text(json.dumps(dict(generatedAt="earlier", stories={})), encoding="utf8")
                    with self.assertRaises(SystemExit):
                        remember_groups.main()

    def test_another_model_or_rule_forgets(self):
        rows = [row("a", "가", grouped=pair_model.version() + ":s"), row("b", "나", grouped=pair_model.version() + ":s"),
                row("c", "다", grouped="00000000:s")]
        self.assertEqual(pair_model.remembered(rows), {(1, 0)})

    def test_nothing_of_it_is_published(self):
        from scripts.build_site import build
        with TemporaryDirectory() as folder:
            raw = json.dumps(dict(articles=[row("a", "가", contentWords="abcd", formerTitle="나", grouped="v:s", contentSketch=["m"])]))
            with contextlib.redirect_stdout(io.StringIO()):
                build(Path("site"), Path(folder, "out"), articles=raw.encode())
            text = Path(folder, "out/data/articles.json").read_text(encoding="utf8")
            for field in ("contentWords", "formerTitle", "grouped", "contentSketch"):
                self.assertNotIn(field, text)


@unittest.skipUnless(np, "Needs numpy, which the vector step installs")
class MemoryTests(unittest.TestCase):
    def pair(self, p, titles=("중소조선 보증 확대", "조선업 일감 지원"), scores=None, hours=1, **more):
        """The value of a pair whose first stage always says `p`, or p of the title of the newer article."""
        rows = [row(str(i), t, i, source=str(i), **more) for i, t in enumerate(titles)]
        vec = {i: np.ones(384, dtype=np.float32) / 384 ** .5 for i in range(4)}
        with patch.object(pair_model, "probabilities", lambda model, table: [p] * len(table)), contextlib.redirect_stdout(io.StringIO()):
            return pair_model.score_pairs(rows, vec, [0, hours], scores or {})[1][1, 0][0]

    def test_memory_lowers_the_limit_and_does_not_replace_it(self):
        mark, near = pair_model.version() + ":s", pair_model.KEEP + .01
        self.assertEqual(self.pair(near), near)
        self.assertEqual(self.pair(near, grouped=mark), pair_model.KEPT_VALUE)
        self.assertGreaterEqual(pair_model.KEPT_VALUE, pair_model.JOIN)
        # Clear evidence ends it, and so does another version of the rules.
        self.assertEqual(self.pair(.5, grouped=mark), .5)
        self.assertEqual(self.pair(near, grouped="00000000:s"), near)
        # A report of the next day is usually the next step of the story.
        self.assertEqual(self.pair(near, grouped=mark, hours=pair_model.KEEP_HOURS + 1), near)
        self.assertEqual(self.pair(.95, grouped=mark), .95)

    def test_a_rule_still_separates_a_remembered_pair(self):
        rows = [row("a", "[인사] LG전자", grouped=pair_model.version() + ":s"),
                row("b", "[인사] LG디스플레이", 5, grouped=pair_model.version() + ":s")]
        vec = {i: np.ones(384, dtype=np.float32) / 384 ** .5 for i in range(2)}
        group = {i: [i] for i in range(2)}
        with patch.object(pair_model, "probabilities", lambda model, table: [.7] * len(table)), patch.object(pair_model, "load_scores", dict), \
                contextlib.redirect_stdout(io.StringIO()):
            pair_model.apply_model(rows, vec, [0, .1], ["", ""], [dict(id="n", type="news")], group)
        self.assertIsNot(group[0], group[1])

    def test_a_former_headline_speaks_for_its_article(self):
        rows = [row("a", "보험사들 쌓아둔 39조 어디로", formerTitle="해약준비금 39조 풀린다"), row("b", "해약준비금 39조원 배당 허용", 5)]
        vec = {i: np.eye(384, dtype=np.float32)[0] for i in range(3)}
        seen = []

        def probability(model, table):
            seen.append(len(table))
            return [.05, .05, .9][:len(table)] if len(table) == 2 else [.9] * len(table)
        with patch.object(pair_model, "probabilities", probability), contextlib.redirect_stdout(io.StringIO()):
            _, found = pair_model.score_pairs(rows, vec, [0, .1], {})
        # One value for the pair of articles, and none for an article with itself.
        self.assertEqual(list(found), [(1, 0)])
        self.assertEqual(seen[0], 2)

    def test_photos_of_one_call(self):
        marks = [f"m{i}" for i in range(24)]
        rows = [row("a", "[포토] K뷰티 체험하는 관광객", contentSketch=marks), row("b", "[포토] 쇼핑 즐기는 외국인", 20, contentSketch=marks),
                row("c", "[포토] 다른 날 같은 설명", 60 * 30, contentSketch=marks), row("d", "K뷰티 행사 개막", 20, contentSketch=marks)]
        times = [0, 1 / 3, 30, 1 / 3]
        self.assertEqual(pair_model.captions(rows, times, pair_model.evidence_pairs(rows, times)), {(1, 0)})


if __name__ == "__main__":
    unittest.main()
