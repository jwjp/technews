import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import evaluation_archive as archive
from scripts.evaluate_sample import checksum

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
        self.assertEqual([row[archive.COLUMNS.index("marks")] for row in small["rows"]], [["m1"], ["m1"]])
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


class StrictTests(unittest.TestCase):
    """Each kind of mismatch ends the program with a code of its own."""

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        rows = [article("a", "첫 소식", 0), article("b", "둘째 소식", 1)]
        data = dict(generatedAt="2026-12-28T06:00:00Z", sources=[dict(id="s", type="news")], articles=rows)
        self.sample = self.root / "sample.csv"
        self.sample.write_text("left,right,same,after,left_title,right_title\na,b,1,1,첫 소식,둘째 소식\n", encoding="utf8", newline="\n")
        digest = archive.write(archive.reduce(data), self.root / "sample.json.xz")
        self.known = {"sample.csv": dict(sha256=checksum(self.sample), detectors=dict(after=dict(commit="c0")),
                                         archive=dict(file="sample.json.xz", sha256=digest))}
        self.store()
        for p in (patch.object(archive, "FOLDER", self.root), patch.object(archive, "VERSIONS", self.root / "known.json"),
                  patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)

    def store(self):
        (self.root / "known.json").write_text(json.dumps(self.known), encoding="utf8")

    def run_check(self, stories, recorded=None, **options):
        """Returns the exit code of check() with these groups and this recorded detector."""
        real = archive.parts
        with patch.object(archive, "group", lambda data: (stories, {})), \
                patch.object(archive, "parts", lambda folder=None, commit=None: (real() if recorded is None else recorded) if commit else real()):
            try:
                archive.check(self.sample, **options)
            except SystemExit as stop:
                return stop.code
        return 0

    def test_codes(self):
        same, apart = dict(a="s", b="s"), dict(a="a", b="b")
        other = dict(archive.parts(), **{"pair-model.json": "another"})
        self.assertEqual(self.run_check(same), 0)
        self.assertEqual(self.run_check(apart), archive.OTHER_PREDICTIONS)
        # Another model is refused even when it happens to give the same groups.
        self.assertEqual(self.run_check(same, other), archive.OTHER_MODEL)
        self.assertEqual(self.run_check(apart, other, compare=True), 0)
        self.assertEqual(self.run_check(same, {}), archive.DAMAGED, "The recorded commit is gone")
        self.assertEqual(len({0, 1, 2, archive.DAMAGED, archive.OTHER_MODEL, archive.OTHER_PREDICTIONS}), 6)

    def test_damaged_input(self):
        same = dict(a="s", b="s")
        packed = self.root / "sample.json.xz"
        good, labels = packed.read_bytes(), self.sample.read_bytes()
        for broken in (b"", good[:len(good) // 2], b"no archive at all"):
            packed.write_bytes(broken)
            self.assertEqual(self.run_check(same), archive.DAMAGED)
            # The comparison mode forgives a new model, not a damaged file.
            self.assertEqual(self.run_check(same, compare=True), archive.DAMAGED)
        packed.unlink()
        self.assertEqual(self.run_check(same), archive.DAMAGED)
        packed.write_bytes(good)
        self.sample.write_bytes(labels.replace(b",1,1,", b",0,1,"))
        self.assertEqual(self.run_check(same), archive.DAMAGED)
        self.sample.write_bytes(labels.replace(b"\n", b"\r\n"))
        self.assertEqual(self.run_check(same), 0, "Line ends are no damage")
        self.known.clear()
        self.store()
        self.assertEqual(self.run_check(same), archive.DAMAGED)

    def test_the_command_passes_the_code_on(self):
        for args, code in ((["check"], 2), (["check", "reports/none.csv"], archive.DAMAGED), (["reproduce", "reports/none.csv"], archive.DAMAGED)):
            done = subprocess.run([sys.executable, "scripts/evaluation_archive.py", *args], capture_output=True)
            self.assertEqual(done.returncode, code, args)

    def test_the_recorded_code_is_on_main(self):
        def git(*args):
            return subprocess.run(["git", *args], capture_output=True, text=True)
        if git("rev-parse", "--is-shallow-repository").stdout.strip() != "false":
            self.skipTest("Needs the history")
        for name, entry in json.loads(Path("reports/evaluations.json").read_text(encoding="utf8")).items():
            for column, detector in entry["detectors"].items() if "archive" in entry else ():
                used = archive.source(entry, column)
                self.assertEqual(git("merge-base", "--is-ancestor", used, "HEAD").returncode, 0, (name, column))
                if git("cat-file", "-e", detector["commit"]).returncode == 0:
                    self.assertEqual(archive.parts(commit=used), archive.parts(commit=detector["commit"]))

    def test_reproduced_every_week(self):
        text = Path(".github/workflows/reproducible.yml").read_text(encoding="utf8")
        for name, entry in json.loads(Path("reports/evaluations.json").read_text(encoding="utf8")).items():
            if name.startswith(("forward-", "independent-2026-12-28.")):
                self.assertIn("reports/" + name, text)


if __name__ == "__main__":
    unittest.main()
