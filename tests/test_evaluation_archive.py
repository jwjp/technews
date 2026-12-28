import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest

from scripts import evaluation_archive as archive

START = datetime(2026, 12, 28, tzinfo=timezone.utc)


def article(name, title, hours, **more):
    stamp = (START + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")
    return dict(id=name, title=title, publishedAt=stamp, firstSeenAt=stamp, sourceIds=["s"], summary="", url="https://example.org/" + name, **more)


class ArchiveTests(unittest.TestCase):
    def test_keeps_only_what_the_detector_reads(self):
        data = dict(generatedAt="2026-12-28T06:00:00Z", sources=[dict(id="s", type="news", name="이름", url="https://example.org/feed")],
                    articles=[article("a", "첫 소식", 0, contentSketch=["m1", "m2"], categories="경제"), article("b", "둘째 소식", 1, contentSketch=["m1", "m3"])])
        data["articles"][0]["summary"] = "출판사의 소개 문장"
        small = archive.reduce(data)
        self.assertNotIn("출판사의", json.dumps(small, ensure_ascii=False))
        self.assertNotIn("example.org", json.dumps(small))
        # A fingerprint that no other article has cannot connect anything.
        self.assertEqual([row[-1] for row in small["rows"]], [["m1"], ["m1"]])
        again = archive.restore(json.loads(json.dumps(small)))
        self.assertEqual([a["title"] for a in again["articles"]], ["첫 소식", "둘째 소식"])
        self.assertEqual(again["sources"], [dict(id="s", type="news")])

    def test_only_articles_first_collected_after_the_freeze(self):
        rows = [article("old", "가나전자 신형 로봇 공개 행사 개최", 0), article("limit", "정각에 들어온 다른 소식 하나", 2),
                article("copy", "가나전자, 신형 로봇 공개 행사 개최!", 3), article("variant", "가나전자 신형 로봇 공개 행사 개최한다", 3),
                article("next", "로봇 공개 뒤 가나전자 주가 반응", 3), article("used", "이미 판정한 기사의 제목", 3),
                article("late", "처음 나온 전혀 다른 사건", 3)]
        # Published before the freeze but collected after it: the detector never saw it, so it counts.
        rows.append(dict(article("slow", "늦게 수집된 별개의 발표", 3), publishedAt=rows[0]["publishedAt"]))
        kept, reasons = archive.fresh(rows, "2026-12-28T02:00:00Z", {(4, 0): (.6, False), (6, 1): (.4, False)}, {"used"})
        self.assertEqual([rows[i]["id"] for i in kept], ["late", "slow"])
        self.assertEqual(reasons, {"same title": 1, "title variant": 1, "continues an older story": 1, "labeled before": 1})

    def test_stored_archives_are_complete(self):
        known = json.loads(archive.VERSIONS.read_text(encoding="utf8"))
        stored = {name: entry for name, entry in known.items() if "archive" in entry}
        self.assertTrue(stored)
        for name, entry in stored.items():
            data, digest = archive.read(archive.FOLDER / entry["archive"]["file"])
            self.assertEqual(digest, entry["archive"]["sha256"], name)
            self.assertEqual(len(data["articles"]), entry["archive"]["rows"])
            self.assertTrue(entry["frozen"]["commit"])
            by_id = {a["id"]: a for a in data["articles"]}
            with Path("reports", name).open(encoding="utf8", newline="") as file:
                rows = list(csv.DictReader(file))
            for row in rows:
                for side in ("left", "right"):
                    found = by_id[row[side]]
                    self.assertEqual((found["title"], found["firstSeenAt"]), (row[side + "_title"], row[side + "_seen"]))

    def test_strict_samples_start_after_the_public_freeze(self):
        known = json.loads(archive.VERSIONS.read_text(encoding="utf8"))
        names = [name for name in known if name.endswith("-after.csv") or name.startswith("forward-")]
        self.assertTrue(names)
        for name in names:
            with Path("reports", name).open(encoding="utf8", newline="") as file:
                first = min(row[side] for row in csv.DictReader(file) for side in ("left_seen", "right_seen"))
            self.assertGreater(archive.moment(first), archive.moment(known[name]["frozen"]["public"]), name)


if __name__ == "__main__":
    unittest.main()
