from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

# With core.fsmonitor in the user's settings every temporary repository would leave a git process behind.
os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.fsmonitor", GIT_CONFIG_VALUE_0="false")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import checkpoint
import export_backup


def feed(day):
    return json.dumps({"sources": [{"id": "s"}], "articles": [
        {"id": str(day), "title": "글", "publishedAt": f"{day}T00:00:00Z",
         "url": "https://example.com", "sourceIds": ["s"]}]}).encode()


class RotationTests(unittest.TestCase):
    def test_both_copies_keep_the_same_fourteen_days(self):
        # Runs the real rotation against a local remote, around the day the first copy expires.
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        work = Path(temp.name)
        repo, copy = work / "repo", work / "copy"
        repo.mkdir(parents=True)
        os.chdir(repo)
        subprocess.run(["git", "init", "-q", "--bare", "../remote"], check=True)
        subprocess.run(["git", "init", "-q"], check=True)
        subprocess.run(["git", "remote", "add", "origin", "../remote"], check=True)
        start = date(2026, 12, 21)
        days = (0, 1, 13, 14, 15)
        for offset in days:
            today = start + timedelta(days=offset)

            class Clock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime(today.year, today.month, today.day, 9, 47, tzinfo=tz or timezone.utc)

            old = checkpoint.fetch(checkpoint.LIVE)
            blob = checkpoint.git("hash-object", "-w", "--stdin", data=feed(today)).decode().strip()
            checkpoint.publish(checkpoint.LIVE, old, {"articles.json": blob})
            checkpoint.backup(checkpoint.fetch(checkpoint.LIVE), today)
            checkpoint.fetch(checkpoint.BACKUPS)
            # The restore check builds the whole site and has its own coverage.
            with patch.object(export_backup, "datetime", Clock), patch.object(export_backup, "verify"), \
                    patch.object(export_backup, "keep_rounds"), \
                    redirect_stdout(io.StringIO()):
                export_backup.main(copy)
            wanted = [str(start + timedelta(days=day)) for day in days if 0 <= offset - day < 14]
            branch = checkpoint.git("ls-tree", "--name-only", "refs/technews/feed-backups").decode().split()
            self.assertEqual([name.removesuffix(".json") for name in branch], wanted)
            self.assertEqual(sorted(p.name.removesuffix(".json.gz") for p in (copy / "daily").iterdir()), wanted)
