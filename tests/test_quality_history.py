"""The weekly evaluation continues from the record of earlier runs."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import blind_audit, quality_history as history


def round_(date, *ids, protocol=7):
    return dict(date=date, protocol=protocol, metrics={}, pairs=[dict(ids=list(pair), label="A", prediction="A") for pair in ids])


def record(*rounds):
    return {"blind": list(rounds), "history": [dict(date=r["date"], hits=1) for r in rounds], "sample": []}


OLD, NEW = round_("2026-12-24T01:00:33Z", ("a", "b"), protocol=6), round_("2026-12-28T04:47:36Z", ("c", "d"))


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def store(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf8")
        return path

    def test_every_layout_an_artifact_had(self):
        # Until run 52209186948, run 52227019096 with a second file, and the present one.
        for n, files in enumerate((["review.json"], [".local/review.json", "reports/judge-panel.json"], ["review.json", "judge-panel.json"])):
            for file in files:
                self.store(f"{n}/{file}", record(OLD, NEW) if file.endswith("review.json") else {"judge": "x"})
            self.assertEqual(history.read(self.root / str(n))["blind"], [OLD, NEW], files)

    def test_unreadable_record_is_not_an_empty_one(self):
        self.store("none/reports/judge-panel.json", {})
        self.store("cut/review.json", '{"blind": [')
        self.store("bare/review.json", {"blind": [], "history": []})
        for name in ("none", "cut", "bare"):
            with self.assertRaises(ValueError, msg=name):
                history.read(self.root / name)

    def test_merge_keeps_every_round_once(self):
        same_archive = round_(NEW["date"], ("e", "f"))
        merged = history.merge(record(OLD), record(OLD, NEW), record(same_archive))
        self.assertEqual(merged["blind"], [OLD, NEW, same_archive])
        self.assertEqual(history.lost(record(OLD, NEW), merged), [])
        self.assertEqual(history.lost(merged, record(NEW)), [OLD["date"], OLD["date"], NEW["date"]])
        twice = dict(record(OLD), history=[{"date": "x"}] * 2)
        self.assertEqual(len(history.merge(twice, twice)["history"]), 2)

    def fetch(self, stored):
        """Run fetch() against artifacts given as {run: {file: content}}."""
        def gh(*args):
            if args[0] == "api":
                return json.dumps({"artifacts": [dict(expired=False, created_at=str(run), workflow_run=dict(id=run, head_branch="main"))
                                                 for run in stored] + [
                    dict(expired=False, created_at="999", workflow_run=dict(id=999, head_branch="trial"))]})
            for name, content in stored[int(args[2])].items():
                self.store(f"artifacts/{args[2]}/{name}", content)
        floor = self.store("floor.json", record(OLD))
        with patch.object(history, "gh", gh), patch.object(history, "FLOOR", floor), patch("builtins.print"), \
                patch.object(history, "PREVIOUS", self.root / "previous.json"), patch.object(history.time, "sleep"), \
                patch.dict(os.environ, GITHUB_REPOSITORY="a/b", GITHUB_ACTIONS="true"):
            history.fetch(self.root / "artifacts")
            return history.load(history.PREVIOUS, floor)

    def test_two_runs_in_a_row(self):
        first = self.fetch({1: {".local/review.json": record(OLD, NEW), "reports/judge-panel.json": {}}})
        third = round_("2027-01-04T02:15:00Z", ("g", "h"))
        second = self.fetch({1: {".local/review.json": record(OLD, NEW)},
                             2: {"review.json": record(*first["blind"], third), "judge-panel.json": {}}})
        self.assertEqual(second["blind"], [OLD, NEW, third])
        self.assertEqual(len(second["history"]), 3)

    def test_newest_record_must_be_readable(self):
        good = {"review.json": record(OLD, NEW)}
        with self.assertRaisesRegex(SystemExit, "run 2 exists but cannot be read"):
            self.fetch({1: good, 2: {"reports/judge-panel.json": {}}})
        # An older one is only a second source.
        self.assertEqual(self.fetch({1: {"other.json": {}}, 2: good})["blind"], [OLD, NEW])

    def test_expired_artifacts_leave_the_copy(self):
        self.assertEqual(self.fetch({})["blind"], [OLD])

    def test_missing_fetch_stops_in_actions(self):
        floor = self.store("floor.json", record(OLD))
        with patch.dict(os.environ, GITHUB_ACTIONS="true"), self.assertRaises(SystemExit):
            history.load(self.root / "none.json", floor)
        with patch.dict(os.environ, GITHUB_ACTIONS=""):
            self.assertEqual(history.load(self.root / "none.json", floor)["blind"], [OLD])

    def test_repository_copy(self):
        floor = history.checked(json.loads(history.FLOOR.read_bytes()))
        self.assertGreaterEqual(len(floor["history"]), 12)
        self.assertGreaterEqual(len(floor["blind"]), 9)
        self.assertEqual(history.merge(floor), {field: floor[field] for field in history.FIELDS})

    @patch("builtins.print")
    def test_sampled_articles_are_not_drawn_again(self, _):
        date = "2026-12-23T06:00:00Z"
        rows = [dict(id=str(i), title=f"기업 실적 발표 {i}", publishedAt=date, url=f"https://a.kr/{i}") for i in range(6)]
        first = blind_audit.audit(rows, date, [], lambda *_: "S")
        used = {i for p in first[0]["pairs"] for i in p["ids"]}
        # The record goes through an artifact in between.
        stored = self.store("a/.local/review.json", {"blind": first, "history": [{"date": date}]})
        again = blind_audit.audit(rows + [dict(rows[0], id=f"new{i}") for i in range(2)], date, history.read(stored.parents[1])["blind"], lambda *_: "S")
        self.assertEqual(again[0], first[0])
        self.assertFalse(used & {i for p in again[1]["pairs"] for i in p["ids"]})

    def test_workflow_uploads_one_folder(self):
        text = Path(".github/workflows/quality.yml").read_text(encoding="utf8")
        self.assertIn("python scripts/quality_history.py fetch", text)
        self.assertIn("          path: .local/editorial-review/\n", text)


if __name__ == "__main__":
    unittest.main()
