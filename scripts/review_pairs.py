"""Review weekly pairs without seeing what the judges or the groups said.

  python scripts/review_pairs.py list [agreed] [seed]   write .local/review.csv with the open pairs of all rounds that no
                                                        one reviewed yet, mixed with some that both judges agreed on
  python scripts/review_pairs.py add                    move the filled lines to reports/weekly-review.csv

Fill in `reviewed` (A same event, B different, C cannot be told), `relation` (same, related, digest or unrelated) and
`grounds`. Nothing in the file tells why a pair is there. Without the agreed pairs nobody would learn how often two
judges are wrong together. The judges and the groups are joined only when the answers are complete.
"""
import csv
from pathlib import Path
import random
import sys

if __package__:
    from . import quality_history
    from .blind_audit import REVIEW
else:
    import quality_history
    from blind_audit import REVIEW

OPEN = Path(".local/review.csv")
SHOWN = ("batch", "left", "right", "time1", "time2", "title1", "title2", "url1", "url2", "reviewed", "relation", "grounds")
AGREED = 12


def rows(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def choose(batches, done, agreed=AGREED, seed="1"):
    """Open pairs and a random part of the settled ones, in one shuffled list."""
    left = [(b["date"], p) for b in batches for p in b["pairs"] if "first" in p and (b["date"], *p["ids"]) not in done]
    rng = random.Random(seed)
    settled = [x for x in left if x[1]["label"] != "C"]
    chosen = [x for x in left if x[1]["label"] == "C"] + rng.sample(settled, min(agreed, len(settled)))
    rng.shuffle(chosen)
    return [dict(batch=date, left=p["ids"][0], right=p["ids"][1], time1=p["inputs"][0][0], time2=p["inputs"][1][0],
                 title1=p["inputs"][0][1], title2=p["inputs"][1][1], url1=p["urls"][0], url2=p["urls"][1],
                 reviewed="", relation="", grounds="") for date, p in chosen]


def join(answers, batches, fields):
    known = {(b["date"], *p["ids"]): p for b in batches for p in b["pairs"]}
    found = []
    for r in answers:
        if r["reviewed"] not in {"A", "B", "C"} or not r["grounds"] or (r["reviewed"] == "A") != (r["relation"] == "same"):
            raise SystemExit(f"::error::Incomplete or contradictory answer: {r['title1']}")
        p = known[r["batch"], r["left"], r["right"]]
        found.append(dict(dict.fromkeys(fields, ""), **{k: v for k, v in r.items() if k in fields}, band=p["band"], judge=p["label"],
                          evidence="제목, 발행 시각, 기사 소개와 링크. 판정과 묶음은 보지 않음", model=p["prediction"], rules=p.get("baseline", "")))
    return found


def write(path, fields, lines):
    path.parent.mkdir(exist_ok=True)
    with path.open("w", encoding="utf8", newline="") as file:
        out = csv.DictWriter(file, fields, lineterminator="\n")
        out.writeheader()
        out.writerows(lines)


if __name__ == "__main__":
    batches, earlier = quality_history.known()["blind"], rows(REVIEW)
    if sys.argv[1:2] == ["list"]:
        if any(r["reviewed"] for r in rows(OPEN)):
            raise SystemExit(f"::error::{OPEN} holds answers that were not added yet")
        found = choose(batches, {(r["batch"], r["left"], r["right"]) for r in earlier}, *map(int, sys.argv[2:3]), seed=(sys.argv[3:] or ["1"])[0])
        write(OPEN, SHOWN, found)
        print(f"{OPEN}: {len(found)}")
    elif sys.argv[1:] == ["add"]:
        fields = list(earlier[0])
        write(REVIEW, fields, earlier + join(rows(OPEN), batches, fields))
        OPEN.unlink()
    else:
        raise SystemExit(__doc__)
