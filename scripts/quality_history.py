"""Carry the weekly evaluation history from run to run.

Every run uploads all earlier rounds together with its own. The next run downloads them again, and the rounds
also decide which articles may not be sampled a second time. Losing them silently would both reset the cumulative
scores and reuse old samples, so a record that exists but cannot be read stops the run.

reports/weekly-rounds.json is a copy in the repository. It is the floor under the artifacts, which expire after
90 days. reports/judge-panel.json is not carried over: the committed file is the only one in use, and the copy
in an artifact only documents a new measurement until somebody commits it.

  python scripts/quality_history.py fetch                  in Actions, before weekly_quality.py
  python scripts/quality_history.py floor <review.json>    refresh the copy in the repository
"""
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ARTIFACT = "editorial-review"
FLOOR = Path("reports/weekly-rounds.json")
PREVIOUS = Path(".local/previous/review.json")
FIELDS = ("history", "blind")


def read(folder):
    """The record in a downloaded artifact.

    upload-artifact names files from the deepest folder that all uploaded files share. The same file was therefore
    review.json until 2026-12-27 and .local/review.json when a second file from another folder was added.
    """
    found = sorted(p for p in Path(folder).rglob("review.json") if p.is_file())
    if len(found) != 1:
        raise ValueError(f"{len(found)} review.json in {folder}")
    return checked(json.loads(found[0].read_bytes()))


def checked(record):
    for field in FIELDS:
        if not isinstance(record.get(field), list) or not record[field]:
            raise ValueError(f"No {field} in the record")
    for batch in record["blind"]:
        if not batch["date"] or not all(len(p["ids"]) == 2 and p["label"] in {"A", "B", "C"} for p in batch["pairs"]):
            raise ValueError("Damaged round")
    return record


def key(field, entry):
    # One archive can be sampled twice, so the date alone does not name a round.
    if field == "blind":
        return entry["date"], entry.get("protocol") or 0, tuple(sorted(tuple(p["ids"]) for p in entry["pairs"]))
    return entry["date"], json.dumps(entry, sort_keys=True)


def named(field, entries):
    """Pairs of key and entry. The same check of the same archive may stand twice, which stays two checks."""
    count = Counter()
    for entry in entries:
        name = key(field, entry)
        count[name] += 1
        yield (name, count[name]), entry


def merge(*records):
    """All rounds of all records, each once, in order of date."""
    result = {}
    for field in FIELDS:
        rounds = {}
        for record in records:
            for name, entry in named(field, record.get(field, [])):
                rounds.setdefault(name, entry)
        result[field] = sorted(rounds.values(), key=lambda entry: entry["date"])
    return result


def load(previous=PREVIOUS, floor=FLOOR):
    """What weekly_quality.py continues from. In Actions the earlier runs must have been fetched."""
    records = [checked(json.loads(floor.read_bytes()))]
    if previous.exists():
        records.append(checked(json.loads(previous.read_bytes())))
    elif os.getenv("GITHUB_ACTIONS") == "true":
        raise SystemExit("::error::The history of earlier weekly evaluations was not fetched")
    return merge(*records)


def lost(before, after):
    """Rounds that a new record no longer has."""
    result = []
    for field in FIELDS:
        kept = {name for name, _ in named(field, after[field])}
        result += [entry["date"] for name, entry in named(field, before[field]) if name not in kept]
    return result


def gh(*args):
    return subprocess.run(["gh", *args], stdout=subprocess.PIPE, check=True, text=True, encoding="utf8").stdout


def runs(branch="main", tries=3, wait=10):
    """Runs of the branch whose record is still stored, newest first."""
    for turn in range(tries):
        listed = json.loads(gh("api", f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts?name={ARTIFACT}&per_page=100"))
        stored = [a for a in listed["artifacts"] if not a["expired"] and a["workflow_run"]["head_branch"] == branch]
        if stored:
            return [a["workflow_run"]["id"] for a in sorted(stored, key=lambda a: a["created_at"], reverse=True)]
        # Lists of GitHub can lag behind and be empty for a moment.
        if turn + 1 < tries:
            time.sleep(wait)
    return []


def fetch(folder=Path(".local/artifacts"), keep=3):
    floor = checked(json.loads(FLOOR.read_bytes()))
    records, newest = [floor], runs()
    if not newest:
        print("::warning::No stored weekly evaluation. Continuing from reports/weekly-rounds.json")
    for turn, run in enumerate(newest[:keep]):
        target = folder / str(run)
        try:
            gh("run", "download", str(run), "-n", ARTIFACT, "-D", str(target))
            records.append(read(target))
        except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
            if turn == 0:
                raise SystemExit(f"::error::The record of run {run} exists but cannot be read: {exc}")
            print(f"::warning::The older record of run {run} cannot be read: {exc}")
    merged = merge(*records)
    PREVIOUS.parent.mkdir(parents=True, exist_ok=True)
    PREVIOUS.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf8")
    print(f"History: {len(merged['history'])} quality checks, {len(merged['blind'])} independent rounds from {len(records) - 1} runs")
    return merged


if __name__ == "__main__":
    if sys.argv[1:] == ["fetch"]:
        fetch()
    elif len(sys.argv) == 3 and sys.argv[1] == "floor":
        fresh = merge(*([json.loads(FLOOR.read_bytes())] if FLOOR.exists() else []), checked(json.loads(Path(sys.argv[2]).read_bytes())))
        lines = [json.dumps(field) + ": [\n" + ",\n".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in fresh[field]) + "\n]" for field in FIELDS]
        FLOOR.write_text("{" + ",\n".join(lines) + "}\n", encoding="utf8", newline="\n")
    else:
        raise SystemExit(__doc__)
