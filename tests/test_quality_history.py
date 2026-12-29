"""The weekly evaluation continues from the record of earlier runs."""
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import blind_audit, history_backup as backup, quality_history as history

# With core.fsmonitor in the user's settings every temporary repository would leave a git process behind.
os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.fsmonitor", GIT_CONFIG_VALUE_0="false")


def round_(date, *ids, protocol=7):
    return dict(date=date, protocol=protocol, metrics={}, pairs=[dict(ids=list(pair), label="A", prediction="A") for pair in ids])


def record(*rounds):
    return {"blind": list(rounds), "history": [dict(date=r["date"], hits=1) for r in rounds], "sample": []}


ROOT = Path(__file__).resolve().parents[1]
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
                patch.object(history, "branch", return_value=(None, None)), \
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
        # Three events, because an event is drawn once.
        rows = [dict(id=str(i), title=f"{name} {i % 2}", publishedAt=date, url=f"https://a{i}.kr/{i}")
                for i, name in enumerate(n for n in ("가나전자 실적 발표", "대한조선 파업 돌입", "미래제약 신약 허가") for _ in range(2))]
        first = blind_audit.audit(rows, date, [], lambda *_: "S")
        used = {i for p in first[0]["pairs"] for i in p["ids"]}
        # The record goes through an artifact in between.
        stored = self.store("a/.local/review.json", {"blind": first, "history": [{"date": date}]})
        again = blind_audit.audit(rows + [dict(rows[0], id=f"new{i}") for i in range(2)] + [dict(rows[0], id=f"late{i}", title=f"한빛항공 노선 증편 {i}") for i in range(2)], date, history.read(stored.parents[1])["blind"], lambda *_: "S")
        self.assertEqual(again[0], first[0])
        self.assertEqual(used, set(map(str, range(6))))
        # Neither the same articles nor the same headline under a new address.
        self.assertEqual({i for p in again[1]["pairs"] for i in p["ids"]} - {"late0", "late1"} - set(map(str, range(6))), set())
        self.assertFalse(used & {i for p in again[1]["pairs"] for i in p["ids"]})

    def test_workflow_uploads_one_folder(self):
        text = Path(".github/workflows/quality.yml").read_text(encoding="utf8")
        self.assertIn("python scripts/quality_history.py fetch", text)
        self.assertIn("          path: .local/editorial-review/\n", text)


class Repository(unittest.TestCase):
    """A real repository with a remote, for the tests below."""

    def setUp(self):
        folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        self.root = Path(folder.name)
        self.git("init", "-q", "--bare", str(self.root / "remote"))
        self.git("init", "-q", str(self.root / "work"))
        os.chdir(self.root / "work")
        self.git("remote", "add", "origin", str(self.root / "remote"))
        (self.root / "floor.json").write_text(json.dumps(record(OLD)), encoding="utf8")
        for p in (patch.object(history, "FLOOR", self.root / "floor.json"), patch.object(history.time, "sleep"), patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)

    def git(self, *args, **more):
        return subprocess.run(["git", *args], check=True, capture_output=True, **more).stdout.decode().strip()

    def finished(self, *rounds):
        path = self.root / "review.json"
        path.write_text(json.dumps(record(*rounds)), encoding="utf8")
        return path

    def put(self, raw, parent):
        """Somebody writes a commit of their own."""
        blob = self.git("hash-object", "-w", "--stdin", input=raw)
        tree = self.git("mktree", input=f"100644 blob {blob}\t{history.FILE}\n".encode())
        commit = self.git("-c", "user.name=x", "-c", "user.email=x@example.org", "commit-tree", tree, "-p", parent, "-m", "x")
        self.git("push", "-q", "origin", f"{commit}:refs/heads/{history.BRANCH}")
        return commit


class BranchTests(Repository):
    """The durable copy."""

    def test_every_run_adds_a_commit_and_nothing_is_rewritten(self):
        self.assertTrue(history.store(self.finished(OLD, NEW)))
        first = history.branch()[1]
        third = round_("2027-01-04T02:15:00Z", ("g", "h"))
        # A record that lost earlier rounds cannot remove them.
        self.assertTrue(history.store(self.finished(third)))
        stored, head = history.branch()
        self.assertEqual(stored["blind"], [OLD, NEW, third])
        self.assertEqual(self.git("rev-list", head).split(), [head, first])
        self.assertFalse(history.store(self.finished(third)), "The same record needs no new commit")

    def test_all_artifacts_expired(self):
        history.store(self.finished(OLD, NEW))
        with patch.object(history, "runs", return_value=[]), patch.object(history, "PREVIOUS", self.root / "previous.json"):
            self.assertEqual(history.fetch()["blind"], [OLD, NEW])

    def test_a_damaged_commit_does_not_hide_the_earlier_ones(self):
        history.store(self.finished(OLD, NEW))
        for raw in (b'{"blind": [', b'{"blind": [], "history": []}', b"[]"):
            broken = self.put(raw, history.branch()[1])
            self.assertEqual(history.branch(), (history.merge(record(OLD, NEW)), broken))
        # A shortened one is readable, but its parents still count.
        self.put(json.dumps(record(OLD)).encode(), broken)
        self.assertEqual(history.known()["blind"], [OLD, NEW])
        third = round_("2027-01-04T02:15:00Z", ("g", "h"))
        history.store(self.finished(third))
        self.assertEqual(json.loads(self.git("show", f"{history.branch()[1]}:{history.FILE}"))["blind"], [OLD, NEW, third])

    def test_two_runs_at_once(self):
        history.store(self.finished(OLD, NEW))
        third, fourth = round_("2027-01-04T02:15:00Z", ("g", "h")), round_("2027-01-04T05:00:00Z", ("i", "j"))
        real, turns = history.branch, []

        def overtaken(remote="origin"):
            found = real(remote)
            if not turns:
                turns.append(self.put(history.text(record(OLD, NEW, third)).encode(), found[1]))
            return found
        with patch.object(history, "branch", overtaken):
            history.store(self.finished(OLD, NEW, fourth))
        stored, head = history.branch()
        self.assertEqual(stored["blind"], [OLD, NEW, third, fourth])
        self.assertIn(turns[0], self.git("rev-list", head).split())

    def test_status_names_what_the_branch_lacks(self):
        now = datetime(2026, 12, 29, tzinfo=timezone.utc)
        with patch.dict(os.environ, GITHUB_REPOSITORY=""):
            self.assertEqual(len(history.status(first="", now=now)), 1, "No branch")
            history.store(self.finished(OLD))
            self.assertEqual(history.status(first="", now=now), [])
            (self.root / "floor.json").write_text(json.dumps(record(OLD, NEW)), encoding="utf8")
            self.assertEqual(len(history.status(first="", now=now)), 2)
        third = round_("2027-01-04T02:15:00Z", ("g", "h"))
        folder = self.root / "status"
        (folder / "7").mkdir(parents=True)
        history.store(self.finished(OLD, NEW))
        (folder / "7" / "review.json").write_text(json.dumps(record(OLD, NEW, third)), encoding="utf8")
        with patch.dict(os.environ, GITHUB_REPOSITORY="a/b"), patch.object(history, "runs", return_value=[7]):
            found = history.status(first="", now=now, folder=folder)
        self.assertEqual(len(found), 2)
        self.assertIn("run 7", found[0])

    def test_every_commit_is_held_by_the_newest(self):
        history.store(self.finished(OLD, NEW))
        _, first = history.branch()
        history.store(self.finished(round_("2027-01-04T02:15:00Z", ("g", "h"))))
        history.branch()
        self.assertEqual(history.chain(first), [])
        self.assertEqual(len(history.chain("0000000")), 1, "Another root means a rewritten branch")
        # Lost, changed and moved rounds. Each has the right commit before it.
        third = json.loads(self.git("show", f"{history.REF}:{history.FILE}"))["blind"][2]
        changed = dict(NEW, pairs=[dict(NEW["pairs"][0], label="B")])
        head = history.branch()[1]
        for rounds in ((OLD, NEW), (OLD, changed, third), (NEW, OLD, third)):
            self.git("push", "-q", "-f", "origin", f"{head}:refs/heads/{history.BRANCH}")
            self.put(json.dumps(dict(record(*rounds), history=history.known()["history"])).encode(), head)
            history.branch()
            self.assertTrue(history.chain(first), rounds)
        # Repaired by the next run: the commit in between is no error.
        self.git("push", "-q", "-f", "origin", f"{head}:refs/heads/{history.BRANCH}")
        self.put(b"{", head)
        history.branch()
        self.assertEqual(len(history.chain(first)), 1)
        history.store(self.finished(round_("2027-01-11T02:15:00Z", ("i", "j"))))
        self.assertEqual(history.chain(first), [])

    def test_workflow_stores_on_main_only_and_never_forces(self):
        text = (ROOT / ".github/workflows/quality.yml").read_text(encoding="utf8")
        keep = text[text.index("  keep:"):]
        self.assertIn("if: github.ref == 'refs/heads/main'", keep)
        self.assertIn("quality_history.py store", keep)
        self.assertNotIn("contents: write", text[:text.index("  keep:")])
        self.assertNotIn("force", (ROOT / "scripts/quality_history.py").read_text(encoding="utf8").replace("Without force", ""))
        # No push to the branch may build the site.
        self.assertIn("branches: [main]", (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf8"))


class RestoreTests(Repository):
    """The private copy can replace the branch, and knows when the branch is not the one it was."""

    def setUp(self):
        super().setUp()
        history.store(self.finished(OLD, NEW))
        self.first = history.branch()[1]
        self.third = round_("2027-01-04T02:15:00Z", ("g", "h"))
        history.store(self.finished(self.third))
        self.copy = self.root / "private"
        self.save()

    def save(self):
        backup.export(self.copy, first=self.first)
        (self.copy / backup.RECORD).write_bytes(gzip.compress(history.text(history.known()).encode()))

    def test_drill_rebuilds_the_branch_and_finds_every_damage(self):
        before = self.git("ls-remote", "origin")
        lines = backup.drill(self.copy, first=self.first)
        self.assertEqual(sum("이상 감지" in line for line in lines), len(backup.DAMAGE) + 2)
        self.assertEqual(self.git("ls-remote", "origin"), before, "The real branch is only read")

    def test_lost_branch_comes_back_with_the_same_commits(self):
        head = history.branch()[1]
        self.git("push", "-q", "origin", f":refs/heads/{history.BRANCH}")
        self.assertEqual(backup.problems(self.copy, first=self.first), [f"The branch {history.BRANCH} does not exist"])
        self.assertEqual(backup.rebuild(self.copy, self.root / "new.git"), [self.first, head])

    def test_rewritten_branch_is_not_copied(self):
        good = (self.copy / backup.BUNDLE).read_bytes()
        # The same first commit and valid rounds, but another judgment in the second commit.
        self.git("push", "-q", "-f", "origin", f"{self.first}:refs/heads/{history.BRANCH}")
        changed = round_(self.third["date"], ("g", "x"))
        history.store(self.finished(changed))
        history.branch()
        self.assertEqual(history.chain(self.first), [], "The commits alone do not show it")
        with self.assertRaisesRegex(SystemExit, "rewritten"):
            backup.export(self.copy, first=self.first)
        self.assertEqual((self.copy / backup.BUNDLE).read_bytes(), good)

    def test_numbers_may_not_go_down(self):
        entry = dict(commit="a", sha256="x", totals=dict(checks=3, rounds=3, pairs=90))
        less = dict(commit="b", sha256="y", totals=dict(checks=3, rounds=2, pairs=60))
        self.assertEqual(len(backup.compare([entry], [entry, less])), 2)
        self.assertEqual(backup.compare([entry], [entry]), [])

    def test_damaged_private_copy_fails_the_drill(self):
        ledger = json.loads((self.copy / backup.LEDGER).read_bytes())
        (self.copy / backup.LEDGER).write_text(json.dumps(ledger[:1]), encoding="utf8")
        with self.assertRaises(SystemExit):
            backup.drill(self.copy, first=self.first)
        (self.copy / backup.BUNDLE).write_bytes(b"broken")
        with self.assertRaises(subprocess.CalledProcessError):
            backup.rebuild(self.copy, self.root / "broken.git")


class PrivateCopyTests(unittest.TestCase):
    def test_keeps_what_the_public_copies_lost(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import export_backup
        with TemporaryDirectory() as folder, patch("builtins.print"):
            target = Path(folder)
            for rounds in ((OLD, NEW), (NEW,)):
                with patch.object(export_backup.quality_history, "known", return_value=history.merge(record(*rounds))):
                    export_backup.keep_rounds(target)
            kept = json.loads(gzip.decompress((target / export_backup.ROUNDS).read_bytes()))
            self.assertEqual(kept["blind"], [OLD, NEW])
            lacking = history.merge(record(OLD, NEW, round_("2027-01-04T02:15:00Z", ("g", "h"))))
            with patch.object(export_backup.quality_history, "known", return_value=lacking), self.assertRaisesRegex(ValueError, "2027-01-04"):
                export_backup.verify(target, [])


if __name__ == "__main__":
    unittest.main()
