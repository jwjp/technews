"""Copy validated feed snapshots into an independent, rotating repository."""
import argparse
from datetime import date, datetime, timezone, timedelta
from tempfile import TemporaryDirectory
import json
from build_site import build, is_trial
import gzip
from pathlib import Path
import subprocess

from checkpoint import validate
import quality_history

ROUNDS = Path("quality/weekly-rounds.json.gz")


def git(*args):
    return subprocess.check_output(["git", *args])


def main(target):
    target = Path(target)
    daily = target / "daily"
    daily.mkdir(parents=True, exist_ok=True)
    names = git("ls-tree", "-r", "--name-only", "refs/technews/feed-backups").decode().splitlines()
    if not names:
        raise ValueError("No daily snapshots available")
    today = datetime.now(timezone(timedelta(hours=9))).date()
    if f"{today}.json" not in names:
        raise ValueError("Missing today's backup")
    for name in names:
        if name != f"{date.fromisoformat(name.removesuffix('.json'))}.json":
            raise ValueError(f"Unexpected snapshot: {name}")
        raw = validate(git("show", f"refs/technews/feed-backups:{name}"))
        destination = daily / f"{name}.gz"
        if not destination.exists():
            destination.write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
        if gzip.decompress(destination.read_bytes()) != raw:
            raise ValueError(f"Independent backup differs: {name}")
    raw = validate(git("show", "refs/technews/feed-data:articles.json"))
    (target / "latest.json.gz").write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    keep_rounds(target)
    verify(target, names)
    for path in daily.glob("*.json.gz"):
        day = date.fromisoformat(path.name.removesuffix(".json.gz"))
        if (today - day).days >= 14:
            path.unlink()
    print(f"Validated {len(names)} daily snapshots and latest feed")


def keep_rounds(target):
    """Add the weekly evaluations. A round that the public copies lost stays in this one."""
    record, path = quality_history.known(), target / ROUNDS
    if path.exists():
        old = quality_history.checked(json.loads(gzip.decompress(path.read_bytes())))
        if missing := quality_history.lost(old, record):
            print("::warning::Only the private copy still holds: " + ", ".join(missing))
        record = quality_history.merge(record, old)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(quality_history.text(record).encode(), compresslevel=9, mtime=0))


def verify(target, names):
    if missing := quality_history.lost(quality_history.known(), json.loads(gzip.decompress((target / ROUNDS).read_bytes()))):
        raise ValueError("The private copy lacks weekly rounds: " + ", ".join(missing))
    for name in names:
        raw = gzip.decompress((target / "daily" / (name + ".gz")).read_bytes())
        if raw != validate(git("show", f"refs/technews/feed-backups:{name}")):
            raise ValueError(name)
    latest = gzip.decompress((target / "latest.json.gz").read_bytes())
    if latest != validate(git("show", "refs/technews/feed-data:articles.json")):
        raise ValueError("Latest copy differs")
    oldest = gzip.decompress((target / "daily" / (min(names) + ".gz")).read_bytes())
    for raw in (oldest, latest):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "site"
            build(Path("site"), output, articles=raw)
            restored = [a["id"] for file in ("articles", "archive")
                        for a in json.loads((output / "data" / (file + ".json")).read_bytes())["articles"]]
            if sorted(restored) != sorted(a["id"] for a in json.loads(raw)["articles"] if not is_trial(a)):
                raise ValueError("Restore lost articles")
            print("Restored", len(restored), "articles")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        verify(Path(args.target), git("ls-tree", "--name-only", "refs/technews/feed-backups").decode().splitlines())
    else:
        main(args.target)
