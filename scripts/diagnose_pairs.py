"""Show at which stage labeled pairs of one event were lost, and which wrong pairs were linked.

  EVENT_VECTORS=1 python scripts/diagnose_pairs.py [labels.csv ...]
"""
from collections import Counter
import csv
from datetime import datetime
import json
from pathlib import Path
import sys

import pair_model
from events import vectors
from stories import assign_stories


def labeled(names):
    for name in names:
        with open(name, encoding="utf8", newline="") as file:
            for row in csv.DictReader(file):
                if row["same"] in {"0", "1"}:
                    yield tuple(sorted((row["left"], row["right"]))), row["same"] == "1"


def diagnose(rows, sources, pairs):
    """Return the stage and probability of every labeled pair that is still in the archive."""
    rows = sorted(rows, key=lambda a: (a["publishedAt"], a["id"]))
    place = {row["id"]: i for i, row in enumerate(rows)}
    times = [datetime.fromisoformat(a["publishedAt"].replace("Z", "+00:00")).timestamp() / 3600 for a in rows]
    scored = pair_model.score_pairs(rows, vectors(rows), times)[1]
    trace = {}
    assign_stories(rows, sources, trace=trace)
    for (left, right), same in pairs.items():
        if left not in place or right not in place:
            continue
        i, j = sorted((place[left], place[right]), reverse=True)
        linked = "story" in rows[i] and rows[i]["story"] == rows[j].get("story")
        score = scored.get((i, j), (None,))[0]
        stage = ("linked" if linked else "not a candidate" if score is None else
                 "low probability" if (i, j) not in trace else trace[i, j])
        yield same, linked, stage, score, rows[j]["title"], rows[i]["title"]


if __name__ == "__main__":
    data = json.loads(Path(".local/articles.json").read_bytes())
    names = sys.argv[1:] or ["reports/pair-training.csv"]
    found = list(diagnose(data["articles"], data["sources"], dict(labeled(names))))
    same = [row for row in found if row[0]]
    print(f"{len(found)} pairs. Candidate recall {sum(r[2] != 'not a candidate' for r in same)}/{len(same)}, "
          f"final recall {sum(r[1] for r in same)}/{len(same)}, wrong links {sum(r[1] for r in found if not r[0])}")
    print(Counter(row[2] for row in same).most_common())
    for truth, linked, stage, score, a, b in sorted(found, key=lambda row: row[2]):
        if truth != linked:
            print("missed" if truth else "WRONG", stage, score and round(score, 2), a, "¦", b)
