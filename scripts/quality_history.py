"""Carry the weekly evaluation history from run to run.

Every run uploads all earlier rounds together with its own. The next run downloads them again, and the rounds
also decide which articles may not be sampled a second time. Losing them silently would both reset the cumulative
scores and reuse old samples, so a record that exists but cannot be read stops the run.

Three copies stand behind each other. The artifacts expire after 90 days. The branch `quality-history` gets every
finished run as one more commit and is never rewritten, so an earlier state can always be read again. The file
reports/weekly-rounds.json on `main` is the floor under both and is refreshed by hand. A fourth copy with every commit
lies in the private backup, see history_backup.py. A push of the Actions token
to that branch starts no workflow, and the site is only built from `main`. reports/judge-panel.json is not carried over: the committed file is the only one in use, and the copy
in an artifact only documents a new measurement until somebody commits it.

  python scripts/quality_history.py fetch                  in Actions, before weekly_quality.py
  python scripts/quality_history.py store <review.json>    add a finished record to the branch
  python scripts/quality_history.py status                 compare the copies and all commits, fails when a round was lost, changed or moved
  python scripts/quality_history.py export <file>          write the best record there is
  python scripts/quality_history.py floor <review.json>    refresh the copy in the repository
"""
from collections import Counter
from datetime import datetime, timezone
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
BRANCH = "quality-history"
REF = f"refs/technews/{BRANCH}"
FILE = "weekly-rounds.json"
# The review runs every Monday. A longer silence means that a run failed or was not stored.
SILENT_DAYS = 9
# The first commit of the branch. A head that does not descend from it was rewritten.
FIRST = "d714da2d03bf8fb99b78a241ad7d8f5f73442b3f"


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


def totals(record):
    """The numbers that may only grow."""
    return dict(checks=len(record["history"]), rounds=len(record["blind"]), pairs=sum(len(b["pairs"]) for b in record["blind"]))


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
    records, newest = [known()], runs()
    if not newest:
        print("::warning::No stored weekly evaluation. Continuing from the branch and reports/weekly-rounds.json")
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


def git(*args, data=None):
    return subprocess.run(["git", *args], input=data, stdout=subprocess.PIPE, check=True).stdout


def branch(remote="origin"):
    """The newest valid record of the branch and its present commit, or two times None without a branch.

    A damaged or shortened newest commit does not hide what the commits before it still hold.
    """
    ref = f"refs/heads/{BRANCH}"
    if not git("ls-remote", "--heads", remote, ref):
        return None, None
    git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", remote, f"+{ref}:{REF}")
    head = git("rev-parse", REF).decode().strip()
    good = []
    for commit in git("rev-list", "--first-parent", head).decode().split():
        try:
            good.append(checked(json.loads(git("show", f"{commit}:{FILE}"))))
        except (ValueError, KeyError, TypeError, AttributeError, subprocess.CalledProcessError):
            print(f"::warning::The record in commit {commit[:7]} of {BRANCH} is damaged. Using an earlier one")
    if not good:
        raise SystemExit(f"::error::No commit of {BRANCH} holds a readable record")
    if missing := {date for old in good[1:] for date in lost(old, good[0])}:
        print(f"::warning::The newest record of {BRANCH} lacks earlier rounds: " + ", ".join(sorted(missing)))
    return merge(*good), head


def known(remote="origin"):
    """Everything outside the artifacts: the copy on `main` and the branch."""
    record = branch(remote)[0]
    return merge(checked(json.loads(FLOOR.read_bytes())), *([record] if record else []))


def text(record):
    """One round per line, so that a commit shows what it added."""
    lines = [json.dumps(field) + ": [\n" + ",\n".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in record[field]) + "\n]" for field in FIELDS]
    return "{" + ",\n".join(lines) + "}\n"


def store(path, remote="origin", tries=5, wait=3):
    """Add the record to the branch. Two runs may finish together: the later one merges and tries again."""
    fresh = checked(json.loads(Path(path).read_bytes()))
    for turn in range(tries):
        old, head = branch(remote)
        merged = merge(checked(json.loads(FLOOR.read_bytes())), *([old] if old else []), fresh)
        raw = text(merged).encode()
        if head and subprocess.run(["git", "show", f"{head}:{FILE}"], capture_output=True).stdout == raw:
            print(f"{BRANCH} already holds these rounds")
            return False
        blob = git("hash-object", "-w", "--stdin", data=raw).decode().strip()
        tree = git("mktree", data=f"100644 blob {blob}\t{FILE}\n".encode()).decode().strip()
        commit = git("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                     "commit-tree", tree, *(["-p", head] if head else []),
                     "-m", f"Record {len(merged['history'])} checks and {len(merged['blind'])} rounds").decode().strip()
        # Without force: a commit that somebody added in between must stay.
        if subprocess.run(["git", "push", "--quiet", remote, f"{commit}:refs/heads/{BRANCH}"]).returncode == 0:
            break
        if turn + 1 < tries:
            time.sleep(wait * (turn + 1))
    else:
        raise SystemExit(f"::error::{BRANCH} could not be updated")
    again, _ = branch(remote)
    if missing := lost(merged, again):
        raise SystemExit(f"::error::{BRANCH} lacks rounds after the push: " + ", ".join(missing))
    print(f"{BRANCH}: {len(again['history'])} quality checks, {len(again['blind'])} independent rounds")
    return True


def chain(first=FIRST):
    """Check the commits that branch() fetched. Returns errors: the newest one must hold every earlier one, unchanged
    and in order. A commit in between that was damaged and repaired since is only worth a warning."""
    commits = [line.split() for line in git("rev-list", "--topo-order", "--parents", REF).decode().splitlines()]
    root, errors, newest = commits[-1][0], [], None
    if not root.startswith(first):
        errors.append(f"{BRANCH} no longer descends from its first commit {first}")
    for commit, *_ in commits:
        try:
            record = checked(json.loads(git("show", f"{commit}:{FILE}")))
        except (ValueError, KeyError, TypeError, AttributeError, subprocess.CalledProcessError):
            if commit == commits[0][0]:
                return [*errors, f"The newest record of {BRANCH} is damaged"]
            continue
        rows = {field: [json.dumps(entry, sort_keys=True) for entry in record[field]] for field in FIELDS}
        newest = newest or rows
        for field in FIELDS:
            left = iter(newest[field])
            if not all(entry in left for entry in rows[field]):
                errors.append(f"{BRANCH} changed, moved or dropped a part of {field} since commit {commit[:7]}")
    blind = [json.loads(entry) for entry in newest["blind"]]
    drawn = Counter(i for batch in blind for pair in batch["pairs"] for i in pair["ids"])
    if again := sum(n > 1 for n in drawn.values()):
        # A round that was stored twice, or an article that decided two pairs.
        errors.append(f"{BRANCH}: {again} articles stand in more than one pair of the weekly evaluations")
    print(f"{BRANCH}: {len(commits)} commits since {root[:7]}, {sum(len(b['pairs']) for b in blind)} pairs of {len(drawn)} articles, "
          + ("nothing of an earlier commit changed" if not errors else f"{len(errors)} errors"))
    return errors


def status(remote="origin", now=None, first=FIRST, folder=Path(".local/status")):
    """Compare the copies. Returns the errors: rounds that the branch should have and does not."""
    floor, (stored, _) = checked(json.loads(FLOOR.read_bytes())), branch(remote)
    if not stored:
        return [f"The branch {BRANCH} does not exist"]
    errors = chain(first) + [f"{BRANCH} lacks a round of reports/weekly-rounds.json: {date}" for date in lost(floor, stored)]
    ahead = lost(stored, floor)
    print(f"{BRANCH}: {len(stored['history'])} checks, {len(stored['blind'])} rounds. "
          f"reports/weekly-rounds.json: {len(floor['history'])} checks, {len(floor['blind'])} rounds, {len(ahead)} behind")
    if len(ahead) > 8:
        print("::warning::reports/weekly-rounds.json is more than a month behind. Refresh it with `floor`")
    if os.getenv("GITHUB_REPOSITORY"):
        newest = runs()
        if newest:
            try:
                target = folder / str(newest[0])
                if not target.exists():
                    gh("run", "download", str(newest[0]), "-n", ARTIFACT, "-D", str(target))
                errors += [f"{BRANCH} lacks a round of run {newest[0]}: {date}" for date in lost(read(target), stored)]
            except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
                errors.append(f"The record of run {newest[0]} cannot be read: {exc}")
    last = datetime.fromisoformat(stored["history"][-1]["date"])
    days = ((now or datetime.now(timezone.utc)) - last).days
    if days > SILENT_DAYS:
        print(f"::warning::The last weekly evaluation is {days} days old")
    return errors


if __name__ == "__main__":
    if sys.argv[1:] == ["fetch"]:
        fetch()
    elif len(sys.argv) == 3 and sys.argv[1] == "floor":
        FLOOR.write_text(text(merge(*([json.loads(FLOOR.read_bytes())] if FLOOR.exists() else []),
                                    checked(json.loads(Path(sys.argv[2]).read_bytes())))), encoding="utf8", newline="\n")
    elif len(sys.argv) == 3 and sys.argv[1] == "store":
        store(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "export":
        Path(sys.argv[2]).write_text(text(known()), encoding="utf8", newline="\n")
    elif sys.argv[1:] == ["status"]:
        if found := status():
            raise SystemExit("\n".join("::error::" + line for line in found))
    else:
        raise SystemExit(__doc__)
