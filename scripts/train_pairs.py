"""Fit the pair model on reviewed development pairs. Needs scikit-learn, which publishing does not.

  python scripts/train_pairs.py collect <articles.json> <labels.csv> [...]   add features of labeled pairs
  python scripts/train_pairs.py fit                                          cross-validate and write the model

Features depend on the whole archive, so they are stored with the labels and training
can be repeated after the articles have left it. Never collect the holdout.
"""
import csv
from datetime import datetime
import json
from pathlib import Path
import sys

import embed
from events import vectors
from pair_model import FEATURES, MODEL, Archive, probabilities

TABLE = Path("reports/pair-training.csv")
# More evidence may never lower the probability, whatever the sample suggests.
DIRECTIONS = dict(adjusted=1, cosine=1, containment=1, words=1, numbers=1, other_numbers=-1, gap=-1, conflict=-1)
DEPTH = 3


def read():
    with TABLE.open(encoding="utf8", newline="") as file:
        return list(csv.DictReader(file))


def collect(archive_name, names):
    rows = sorted(json.loads(Path(archive_name).read_bytes())["articles"], key=lambda a: (a["publishedAt"], a["id"]))
    place = {row["id"]: i for i, row in enumerate(rows)}
    times = [datetime.fromisoformat(a["publishedAt"].replace("Z", "+00:00")).timestamp() / 3600 for a in rows]
    archive = Archive(rows, times, vectors(rows))
    table = {(r["left"], r["right"]): r for r in read()} if TABLE.exists() else {}
    for name in names:
        with open(name, encoding="utf8", newline="") as file:
            for pair in csv.DictReader(file):
                left, right = sorted((pair["left"], pair["right"]))
                if pair["same"] not in {"0", "1"} or left not in place or right not in place:
                    continue
                values = archive.features(place[left], place[right])
                table[left, right] = dict(left=left, right=right, same=pair["same"], origin=Path(name).stem,
                                          **{k: f"{v:.5f}" for k, v in zip(FEATURES, values)})
    with TABLE.open("w", encoding="utf8", newline="") as file:
        writer = csv.DictWriter(file, ["left", "right", "same", "origin", *FEATURES], lineterminator="\n")
        writer.writeheader()
        writer.writerows(table[k] for k in sorted(table))
    print(len(table), "pairs")


def events(rows):
    """Pairs that share an article belong together, so no event is on both sides of a split."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            x = parent[x]
        return x
    for row in rows:
        parent[find(row["left"])] = find(row["right"])
    return [find(row["left"]) for row in rows]


def fit():
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.model_selection import GroupKFold
    rows = read()
    table = np.array([[float(row[name]) for name in FEATURES] for row in rows])
    same = np.array([int(row["same"]) for row in rows])

    def new():
        return HistGradientBoostingClassifier(max_depth=DEPTH, max_iter=80, learning_rate=.07, min_samples_leaf=25,
                                              early_stopping=False, random_state=0,
                                              monotonic_cst=[DIRECTIONS.get(name, 0) for name in FEATURES])
    held_out = np.zeros(len(rows))
    for train, test in GroupKFold(8, shuffle=True, random_state=0).split(table, same, events(rows)):
        held_out[test] = new().fit(table[train], same[train]).predict_proba(table[test])[:, 1]
    for limit in (.5, .7, .8, .85, .9, .95):
        chosen = held_out >= limit
        hits = int(same[chosen].sum())
        print(f"cross-validation p>={limit}: precision {hits}/{chosen.sum()} {hits/chosen.sum():.3f}, "
              f"recall {hits}/{same.sum()} {hits/same.sum():.3f}")
    print("calibration", [(f"{a:.1f}", round(float(same[m].mean()), 2), int(m.sum())) for a in np.arange(0, 1, .1)
                          if (m := (held_out >= a) & (held_out < a + .1)).any()])
    final = new().fit(table, same)
    trees = []
    for (predictor,) in final._predictors:
        trees.append([[-1, 0, 0, 0, round(float(n["value"]), 5)] if n["is_leaf"] else
                      [int(n["feature_idx"]), round(float(n["num_threshold"]), 6), int(n["left"]), int(n["right"]), 0]
                      for n in predictor.nodes])
    model = dict(n=len(rows), features=FEATURES, embedding=embed.REV, depth=DEPTH,
                 base=round(float(final._baseline_prediction.ravel()[0]), 6), trees=trees)
    difference = np.abs(probabilities(model, table) - final.predict_proba(table)[:, 1]).max()
    if difference > .001:
        raise SystemExit(f"Exported model differs by {difference}")
    MODEL.write_text(json.dumps(model, separators=(",", ":")) + "\n", encoding="utf8")
    print(len(rows), "pairs,", len(trees), "trees")


if __name__ == "__main__":
    if sys.argv[1:] == ["fit"]:
        fit()
    elif len(sys.argv) > 3 and sys.argv[1] == "collect":
        collect(sys.argv[2], sys.argv[3:])
    else:
        raise SystemExit(__doc__)
