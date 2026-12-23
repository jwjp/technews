"""Copy validated feed snapshots into an independent, append-only repository."""
import argparse
from datetime import date
import gzip
from pathlib import Path
import subprocess

from checkpoint import validate


def git(*args):
    return subprocess.check_output(["git", *args])


def main(target):
    target = Path(target)
    daily = target / "daily"
    daily.mkdir(parents=True, exist_ok=True)
    names = git("ls-tree", "-r", "--name-only", "refs/technews/feed-backups").decode().splitlines()
    if not names:
        raise ValueError("No daily snapshots available")
    for name in names:
        if name != f"{date.fromisoformat(name.removesuffix('.json'))}.json":
            raise ValueError(f"Unexpected snapshot: {name}")
        raw = validate(git("show", f"refs/technews/feed-backups:{name}"))
        destination = daily / f"{name}.gz"
        compressed = gzip.compress(raw, compresslevel=9, mtime=0)
        if destination.exists() and destination.read_bytes() != compressed:
            raise ValueError(f"Existing independent backup differs: {name}")
        destination.write_bytes(compressed)
    raw = validate(git("show", "refs/technews/feed-data:articles.json"))
    (target / "latest.json.gz").write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    print(f"Validated {len(names)} daily snapshots and latest feed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    main(parser.parse_args().target)
