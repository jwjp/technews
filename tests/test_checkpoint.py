import contextlib
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import checkpoint as cp
from scripts import fetch_feeds as feed


def document(identifier):
    item = {"id": identifier, "url": "https://example.org/1", "sourceIds": ["s"],
            "publishedAt": "2026-12-01T00:00:00Z"}
    return json.dumps({"articles": [item], "sources": [{"id": "s"}]}).encode()


class CheckpointTests(unittest.TestCase):
    def test_rotate_restore_and_reject_stale_writer(self):
        # Never push test data to the working repository's origin.
        with tempfile.TemporaryDirectory() as temp:
            remote = Path(temp).resolve() / "remote.git"
            work = remote.parent / "work"
            subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
            subprocess.run(["git", "init", "-q", str(work)], check=True)
            original = Path.cwd()
            os.chdir(work)
            try:
                cp.git("remote", "add", "origin", str(remote))
                self.assertEqual(Path(cp.git("remote", "get-url", "origin").decode().strip()), remote)
                cp.FILE.parent.mkdir(parents=True)
                with self.assertRaises(ValueError):
                    cp.load("", True)
                base = Path(".git/technews-base")
                base.write_text("")
                cp.FILE.write_bytes(document("first"))
                cp.save()
                first = cp.fetch(cp.LIVE)
                day = date(2026, 12, 1)
                cp.backup(first, day)
                with patch.object(cp, "backup") as rotate:
                    cp.load("", True)
                    rotate.assert_called_once()
                cp.FILE.write_bytes(document("second"))
                cp.save()
                second = cp.fetch(cp.LIVE)
                cp.backup(second, day)
                cp.load(day.isoformat(), False)
                self.assertEqual(cp.FILE.read_bytes(), document("first"))
                cp.FILE.write_bytes(document("stale"))
                with self.assertRaises(subprocess.CalledProcessError):
                    cp.save()
                self.assertEqual(cp.snapshot(cp.fetch(cp.LIVE)), document("second"))
                cp.backup(second, day + timedelta(days=13))
                cp.backup(second, day + timedelta(days=14))
                self.assertEqual(cp.git("ls-tree", "--name-only", cp.fetch(cp.BACKUPS)).splitlines(),
                                 [b"2026-12-14.json", b"2026-12-15.json"])
            finally:
                os.chdir(original)

    def test_invalid_checkpoint(self):
        with self.assertRaises(ValueError):
            cp.validate(b'{"articles": []}')
        data = json.loads(document("dup"))
        data["articles"] *= 2
        with self.assertRaises(ValueError):
            cp.validate(json.dumps(data).encode())

    def test_drop_boundary_and_override(self):
        with tempfile.TemporaryDirectory() as temp:
            sources = Path(temp) / "sources.json"
            output = Path(temp) / "articles.json"
            sources.write_text('[{"id":"s"}]')
            items = [dict(id=str(i), url=f"https://example.org/{i}", sourceIds=["s"], summary="",
                          publishedAt="2026-12-01T00:00:00Z") for i in range(10)]
            original = json.dumps({"articles": items}).encode()
            for count, override, expected in [(8, False, 0), (7, False, 1), (7, True, 0), (0, True, 1)]:
                output.write_bytes(original)
                argv = ["fetch", "--allow-large-drop"] if override else ["fetch"]
                with self.subTest(count=count, override=override), patch.object(feed, "SOURCES", sources), \
                        patch.object(feed, "OUTPUT", output), patch("sys.argv", argv), \
                        patch.object(feed, "read_feed", return_value=([items[0].copy()], "")), \
                        patch.object(feed, "merge_articles", return_value=items[:count]), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(feed.main(), expected)
                    if expected:
                        self.assertEqual(output.read_bytes(), original)
                    else:
                        self.assertEqual(len(json.loads(output.read_bytes())["articles"]), count)
