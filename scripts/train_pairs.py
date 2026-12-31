"""Fit both stages of the pair model on reviewed development pairs. Needs scikit-learn, which publishing does not.

  python scripts/train_pairs.py collect <articles.json> <labels.csv> [...]   add features of labeled pairs
  python scripts/train_pairs.py fit [second]                                 cross-validate and write the model

`fit second` keeps the first stage, so the reranker scores and the support of other reports stay the same.

Features depend on the whole archive, so they are stored with the labels and training
can be repeated after the articles have left it. Never collect the newest independent evaluation in
reports/evaluations.json, or it stops being one. Collected pairs need a reranker score of a fold that did not contain
their event, so run train_reader.py again afterwards.
"""
import csv
from datetime import datetime
import json
from pathlib import Path
import sys

import embed
from pair_model import CONTENT, DETAILS, FEATURES, MODEL, evidence_pairs, first_stage, pair_key, probabilities, supporters
import rerank

TABLE = Path("reports/pair-training.csv")
# More evidence may never lower the probability, whatever the sample suggests.
DIRECTIONS = dict(adjusted=1, cosine=1, containment=1, words=1, numbers=1, other_numbers=-1, gap=-1, conflict=-1,
                  margin=1, shared_rarity=1, other_amounts=-1, session=-1, money=1, money_diff=-1, dice=1, quoted=1,
                  percent=1, percent_diff=-1, support=1, reranker=1, **{name: 1 for name in CONTENT})
DEPTH = 3
# Chosen on months that were left out of the training, before the independent sample was opened.
STAGES = {"first": (FEATURES, dict(max_iter=80, min_samples_leaf=25)),
          "second": (FEATURES + DETAILS + CONTENT, dict(max_iter=200, min_samples_leaf=15))}


def read():
    with TABLE.open(encoding="utf8", newline="") as file:
        return list(csv.DictReader(file))


def collect(archive_name, names):
    rows = sorted(json.loads(Path(archive_name).read_bytes())["articles"], key=lambda a: (a["publishedAt"], a["id"]))
    place = {row["id"]: i for i, row in enumerate(rows)}
    times = [datetime.fromisoformat(a["publishedAt"].replace("Z", "+00:00")).timestamp() / 3600 for a in rows]
    embed.encode(rows, "training.npz")
    lookup = embed.load(embed.ROOT / "training.npz")
    shared = {pair for pair, n in evidence_pairs(rows, times).items() if n >= 6}
    archive, pairs, _, values = first_stage(
        rows, {i: lookup[embed.key(row["title"])] for i, row in enumerate(rows)}, times, shared)
    support = supporters(pairs, values)
    table = {(r["left"], r["right"]): r for r in read()} if TABLE.exists() else {}
    found = {}
    for name in names:
        with open(name, encoding="utf8", newline="") as file:
            for pair in csv.DictReader(file):
                left, right = sorted((pair["left"], pair["right"]))
                if pair["same"] not in {"0", "1"} or left not in place or right not in place:
                    continue
                found[left, right] = pair["same"], pair.get("origin") or Path(name).stem
    titles = {pair: pair_key(rows[place[pair[0]]], rows[place[pair[1]]]) for pair in found}
    scores = rerank.score(sorted(set(titles.values())), seconds=3600)
    for (left, right), (same, origin) in found.items():
        i, j = sorted((place[left], place[right]), reverse=True)
        values = (*archive.features(i, j), *archive.details(i, j), *support(i, j), scores[rerank.digest(titles[left, right])],
                  *archive.texts(i, j))
        table[left, right] = dict(left=left, right=right, same=same, origin=origin,
                                  **{k: "" if v != v else f"{v:.5f}" for k, v in zip(FEATURES + DETAILS + CONTENT, values)})
    with TABLE.open("w", encoding="utf8", newline="") as file:
        writer = csv.DictWriter(file, ["left", "right", "same", "origin", *FEATURES, *DETAILS, *CONTENT], lineterminator="\n")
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


def fit(stages=tuple(STAGES)):
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.model_selection import GroupKFold
    rows = read()
    same = np.array([int(row["same"]) for row in rows])
    model = {**json.loads(MODEL.read_bytes()), "n": len(rows), "embedding": embed.REV, "reranker": rerank.REV}
    for stage in stages:
        names, options = STAGES[stage]
        print("##", stage)
        table = np.array([[float(row[name] or "nan") for name in names] for row in rows])
        model[stage] = fit_stage(np, table, same, events(rows), names, lambda: HistGradientBoostingClassifier(
            max_depth=DEPTH, learning_rate=.07, early_stopping=False, random_state=0,
            monotonic_cst=[DIRECTIONS.get(name, 0) for name in names], **options), GroupKFold)
    MODEL.write_text(json.dumps(model, separators=(",", ":")) + "\n", encoding="utf8")
    print(len(rows), "pairs")


def fit_stage(np, table, same, groups, names, new, GroupKFold):
    held_out = np.zeros(len(table))
    for train, test in GroupKFold(8, shuffle=True, random_state=0).split(table, same, groups):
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
                      [int(n["feature_idx"]), round(float(n["num_threshold"]), 6), int(n["left"]), int(n["right"]), 0,
                       *([1] if n["missing_go_to_left"] and names[n["feature_idx"]] in CONTENT else [])]
                      for n in predictor.nodes])
    model = dict(features=names, depth=DEPTH, base=round(float(final._baseline_prediction.ravel()[0]), 6), trees=trees)
    difference = np.abs(probabilities(model, table) - final.predict_proba(table)[:, 1]).max()
    if difference > .001:
        raise SystemExit(f"Exported model differs by {difference}")
    print(len(trees), "trees")
    return model


if __name__ == "__main__":
    if sys.argv[1:] in (["fit"], ["fit", "second"]):
        fit(sys.argv[2:] or tuple(STAGES))
    elif len(sys.argv) > 3 and sys.argv[1] == "collect":
        collect(sys.argv[2], sys.argv[3:])
    else:
        raise SystemExit(__doc__)
