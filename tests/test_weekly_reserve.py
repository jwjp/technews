"""Warnings reach the page of the run, and fresh pairs wait for the weekly evaluation."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import blind_audit, reserve, summary

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2027, 1, 4, 2, 15, tzinfo=timezone.utc)
# Unlike names, so that only the two reports of one pair resemble each other.
NAMES = ("가나전자", "대한조선", "미래제약", "한빛항공", "동해물산", "서울식품", "부산철강", "광주화학", "제주관광", "울산정유")
EVENTS = ("신형 배터리 공장 착공", "임금 협상 최종 타결", "항암제 임상 승인", "파리 노선 증편", "해외 광산 지분 인수",
          "라면 가격 인하", "전기로 가동 중단", "분리막 기술 수출", "숙박 할인권 배포", "탄소 포집 설비 준공")


def rows(count=10, hours=5, outlet=None):
    when = (NOW - timedelta(hours=hours)).isoformat()
    return [dict(id=f"{n}{side}", title=f"{NAMES[n]} {EVENTS[n]}{tail}", publishedAt=when, url=f"https://a.kr/{n}{side}",
                 sourceIds=[outlet or f"s{n}{side}"]) for n in range(count) for side, tail in (("a", ""), ("b", " 확정"))]


def build(queue, articles, groups=None, hours=0, taken=(), titles=(), mark="v1"):
    return reserve.refresh(queue, articles, groups, (NOW + timedelta(hours=hours)).isoformat(), set(taken), set(titles), mark)


EMPTY = dict(updatedAt=None, pairs=[])


class SummaryTests(unittest.TestCase):
    def run_filter(self, text):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "summary.md"
            done = subprocess.run([sys.executable, "scripts/summary.py"], input=text.encode(), capture_output=True, cwd=ROOT,
                                  env=dict(os.environ, GITHUB_STEP_SUMMARY=str(target)), check=True)
            return done.stdout.decode().replace("\r\n", "\n"), target.read_text(encoding="utf8")

    def test_warning_reaches_log_and_summary(self):
        log, page = self.run_filter("## 이번 주\n::warning::표본 부족: 3/24쌍, 12%\n| a | b |\n::warning::표본 부족: 3/24쌍, 12%\n::notice::참고\n")
        self.assertTrue(log.startswith("\n::warning::표본 부족: 3/24쌍, 12%25\n"), "Text before it without a line break must not hide it")
        self.assertEqual(log.count("::warning::"), 1)
        self.assertTrue(page.startswith("> **경고 1건**\n>\n> - 표본 부족: 3/24쌍, 12%\n"))
        self.assertIn("## 이번 주\n| a | b |", page)
        self.assertNotIn("::", page)

    def test_quoted_headlines_are_no_commands(self):
        log, _ = self.run_filter("::add-mask::x\n::warning::a\n")
        token = re.search(r"::stop-commands::(\w{32})\n", log)[1]
        self.assertLess(log.index("::warning::a"), log.index("::stop-commands::"))
        self.assertTrue(log.index("::stop-commands::") < log.index("::add-mask::") < log.index(f"::{token}::"))

    def test_the_last_annotation_names_the_rest(self):
        found, _ = summary.split([f"::warning::w{n}" for n in range(14)])
        shown = list(summary.commands(found))
        self.assertEqual(len(shown), 10)
        self.assertEqual(shown[-1], "::warning::5 more: w9 / w10 / w11 / w12 / w13")

    def test_no_report_is_redirected_past_the_filter(self):
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            text = path.read_text(encoding="utf8")
            self.assertNotIn("$GITHUB_STEP_SUMMARY", text, path.name)
            # A pipe hides the exit code of the report unless the shell is bash with pipefail.
            for step in re.split(r"\n      - ", text):
                if "summary.py" in step:
                    self.assertIn("shell: bash", step, path.name)

    @patch("builtins.print")
    def test_weekly_warnings_are_commands(self, shown):
        blind_audit.audit(rows(2), NOW.isoformat(), [], lambda *_: "S")
        lines = [str(call.args[0]).strip() for call in shown.call_args_list if call.args]
        found, _ = summary.split(lines)
        self.assertTrue(any("표본 부족" in m and "(high) 2/24" in m for m in found["warning"]))
        self.assertTrue(any("독립 평가 불충분" in m for m in found["warning"]))
        with patch.object(blind_audit, "PROMPT", "another"):
            self.assertTrue(summary.split([blind_audit.judge_error()])[0]["warning"])


class ReserveTests(unittest.TestCase):
    def test_a_few_new_pairs_per_build(self):
        first = build(EMPTY, rows())
        self.assertEqual(len(first["pairs"]), 3)
        second = build(first, rows(), hours=3)
        self.assertEqual(second["pairs"][:3], first["pairs"])
        self.assertEqual(len(reserve.held(second)), 12)
        self.assertEqual(build(EMPTY, rows()), first, "The same build draws the same pairs")
        for pair in second["pairs"]:
            self.assertEqual({i[0] for i in pair["ids"]}, {pair["ids"][0][0]})
            self.assertEqual(set(pair), {"ids", "band", "queued", "inputs", "urls", "sources"}, "No text of a publisher")

    def test_a_day_has_a_limit_and_the_next_one_goes_on(self):
        queue = EMPTY
        for hours in range(0, 12, 3):
            queue = build(queue, rows(), hours=hours)
        self.assertEqual(len(queue["pairs"]), reserve.PER_DAY["high"])
        # 02:15 UTC is 11:15 in Korea, so the next day begins thirteen hours later.
        self.assertEqual(len(build(queue, rows(hours=-12), hours=13)["pairs"]), reserve.PER_DAY["high"] + 3)

    def test_every_kind_is_kept_and_the_log_tells_the_trend(self):
        when = (NOW - timedelta(hours=2)).isoformat()
        items = rows(2) + [dict(id=i, title=t, contentSketch=m, publishedAt=when, url="https://a.kr/" + i, sourceIds=[i]) for i, t, m in (
            ("x1", "구글, 3D 디지털 휴먼 기술 공개", ["m1", "m2", "x"]), ("x2", "얼굴을 복원하는 오픈소스 모델 GNM 선보여", ["m1", "m2", "y"]),
            ("y1", "고팍스 52일 만에 매매 재시작", []), ("y2", "해킹 협박을 겪은 고팍스 입출금이 52일째 되는 날부터 차례로 정상화 수순", []))]
        queue = build(EMPTY, items)
        self.assertEqual({p["band"] for p in queue["pairs"]}, {"high", "body", "words"})
        self.assertNotIn("m1", reserve.text(queue))
        self.assertEqual(reserve.checked(json.loads(reserve.text(queue))), queue)
        self.assertEqual(queue["log"][-1]["added"], {"high": 2, "body": 1, "words": 1})
        later = build(queue, [], hours=24, taken={"0a"})
        self.assertEqual((later["log"][-1]["dropped"], later["log"][-1]["gone"], len(later["log"])), ({"used": 1}, 3, 2))
        self.assertEqual(len(build(later, [], hours=24 * 20)["log"]), 1)
        with patch("builtins.print") as shown:
            reserve.report(later)
        self.assertTrue(any("(`body`) | 1 | 12 |" in str(call) for call in shown.call_args_list))

    def test_labeled_old_and_copied_articles_stay_out(self):
        self.assertEqual(build(EMPTY, rows(2), taken={"0a", "1b"})["pairs"], [])
        self.assertEqual(build(EMPTY, rows(2), titles={x["title"] for x in rows(2)})["pairs"], [])
        self.assertEqual(build(EMPTY, rows(2, hours=60))["pairs"], [])
        # An article that was labeled since then takes its pair along.
        stored = build(EMPTY, rows(2))
        self.assertEqual(len(build(stored, [], taken={"0a"})["pairs"]), 1)
        self.assertEqual(build(stored, [], hours=24 * 15)["pairs"], [])
        # The same event under new addresses is not stored twice.
        again = [dict(x, id="n" + x["id"], sourceIds=["n" + x["id"]]) for x in rows(2)]
        self.assertEqual(len(build(stored, again, hours=3)["pairs"]), 2)

    def test_one_outlet_does_not_fill_the_store(self):
        queue = EMPTY
        for n in range(10):
            fresh = [dict(x, id=f"{n}-{x['id']}", title=x["title"] + f" {chr(0xac00 + 97 * n)}{chr(0xb098 + 89 * n)}{chr(0xb2e4 + 83 * n)}" * 3)
                     for x in rows(outlet="busy")]
            queue = build(queue, fresh, hours=n)
        self.assertTrue(0 < len(queue["pairs"]) <= reserve.SHARE * reserve.PER_DAY["high"] * 7 + 1)

    def test_groups_are_noted_after_the_choice(self):
        plain = build(EMPTY, rows())
        joined = build(EMPTY, rows(), {x["id"]: x["id"][0] + "a" for x in rows()})
        self.assertEqual([p["ids"] for p in plain["pairs"]], [p["ids"] for p in joined["pairs"]])
        self.assertTrue(all(len(set(p["seen"]["stories"])) == 1 for p in joined["pairs"]))
        # The groups change while both articles exist, and the last note stays when one is gone.
        apart = build(joined, rows(), {}, hours=3)
        self.assertEqual(len(set(apart["pairs"][0]["seen"]["stories"])), 2)
        self.assertEqual(build(apart, [], {}, hours=6)["pairs"][0], apart["pairs"][0])
        self.assertEqual(reserve.usable(apart, set(), "v1")[:2], apart["pairs"][:2])
        self.assertEqual(reserve.usable(apart, set(), "v2"), [], "A note of another model is no prediction of this one")
        self.assertEqual(len(reserve.usable(plain, {x["id"] for x in rows()}, "v2")), 3)

    @patch("builtins.print")
    def test_weekly_round_takes_the_reserve_first(self, _):
        groups = {x["id"]: x["id"][0] + "a" for x in rows()}
        queue = build(EMPTY, rows(), groups)
        queue = build(queue, rows(), groups, hours=3)
        gone = reserve.held(queue)
        self.assertEqual(len(gone), 12)
        left = [x for x in rows() if x["id"] not in gone]
        seen = []

        def judge(a, b):
            self.assertFalse({"stories", "seen", "story"} & {*a, *b})
            seen.append(a["title"])
            return "S"
        untouched = deepcopy(queue)
        batch, = blind_audit.audit(left, NOW.isoformat(), [], judge, baseline=left, kinds={},
                                   look_up=lambda items: {x["id"]: dict(text="", links=[x["url"]], kinds=[]) for x in items}, reserve=queue["pairs"])
        self.assertEqual(queue, untouched)
        stored = [p for p in batch["pairs"] if "queued" in p]
        self.assertEqual({tuple(p["ids"]) for p in stored}, {tuple(p["ids"]) for p in queue["pairs"]})
        self.assertTrue(all(p["prediction"] == p["label"] == "A" for p in stored))
        self.assertTrue(all("baseline" not in p for p in stored), "The rules never saw an article that is gone")
        self.assertEqual(batch["coverage"]["high"]["fromReserve"], 6)
        self.assertEqual(batch["coverage"]["high"]["drawn"], 10)
        self.assertEqual(batch["baseline"]["scored"] + batch["baseline"]["deferred"], 4)
        # Once drawn, never again: neither from the reserve nor from the archive.
        self.assertEqual(blind_audit.audit(rows(), NOW.isoformat(), [batch], judge, reserve=queue["pairs"]), [batch])

    def test_other_bands_leave_the_reserve_alone(self):
        items = rows()
        held = [("0a", "0b"), ("1a", "1b")]
        log = {}
        drawn = list(blind_audit.sample(items, NOW, set(), "x", {"high": 1, "mid": 5, "low": 5}, log, reserved={"high": held}))
        ids = {i for _, a, b, *_ in drawn for i in (a, b)}
        self.assertEqual(len(ids & {"0a", "0b", "1a", "1b"}), 2)
        self.assertEqual(log["high"]["windows"], [])
        with patch("builtins.print"):
            blind_audit.coverage(log)

    def test_forward_evaluations_do_not_draw_it(self):
        from scripts import evaluation_archive, quality_history
        with patch.object(reserve, "load", return_value=(build(EMPTY, rows()), "")), \
                patch.object(quality_history, "known", return_value={"blind": []}):
            self.assertGreaterEqual(evaluation_archive.used_ids(), reserve.held(build(EMPTY, rows())))


if __name__ == "__main__":
    unittest.main()
