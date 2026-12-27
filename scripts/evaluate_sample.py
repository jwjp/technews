"""Recompute the weighted scores of a frozen, labeled pair sample. Needs no archive and no model.

  python scripts/evaluate_sample.py reports/independent-2026-12.csv [--bootstrap 4000] [--json]

Each row is one pair of articles. `stratum` and `pool` say from how many pairs it was drawn, `same` is
the label (1, 0, or ? when the titles do not decide it), and the prediction columns hold 0 or 1.
A labeled pair stands for pool / labeled pairs of its stratum.
"""
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
import random
import sys

# Columns that describe a pair. Every other 0/1 column is the prediction of a detector.
DESCRIPTION = {"left", "right", "same", "stratum", "pool", "event", "note", "left_title", "right_title",
               "left_time", "right_time"}


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    pools = {}
    for row in rows:
        if pools.setdefault(row["stratum"], int(row["pool"])) != int(row["pool"]):
            raise ValueError("One stratum has two pool sizes: " + row["stratum"])
    if len({tuple(sorted((r["left"], r["right"]))) for r in rows}) != len(rows):
        raise ValueError("A pair appears twice")
    return rows, pools


def detectors(rows):
    return [name for name in rows[0] if name not in DESCRIPTION and {r[name] for r in rows} <= {"0", "1"}]


def events(rows):
    """Pairs that share an article depend on each other, so they are resampled together."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for row in rows:
        parent[find(row["left"])] = find(row["right"])
    return [find(row["left"]) for row in rows]


def score(rows, pools, name, factor=None, deferred=None):
    """Return precision, recall and F1. `deferred` counts undecided pairs as 0 or 1 instead of leaving them out."""
    factor = factor or [1.0] * len(rows)
    truth = [row["same"] if row["same"] in {"0", "1"} else deferred for row in rows]
    mass = defaultdict(float)
    for row, same, f in zip(rows, truth, factor):
        if same is not None:
            mass[row["stratum"]] += f
    total = Counter()
    for row, same, f in zip(rows, truth, factor):
        if same is not None and mass[row["stratum"]]:
            total[same, row[name]] += pools[row["stratum"]] * f / mass[row["stratum"]]
    tp, fp, fn = total["1", "1"], total["0", "1"], total["1", "0"]

    def ratio(a, b):
        return a / b if b else math.nan
    return ratio(tp, tp + fp), ratio(tp, tp + fn), ratio(2 * tp, 2 * tp + fp + fn)


def interval(values):
    values = sorted(v for v in values if not math.isnan(v))
    return (values[int(.025 * (len(values) - 1))], values[round(.975 * (len(values) - 1))]) if values else (math.nan,) * 2


def bootstrap(rows, pools, names, rounds, seed=20261228):
    """Bayesian bootstrap over events. Strata keep their pool sizes. Detectors share the draws, so they compare."""
    rng = random.Random(seed)
    group = events(rows)
    order = sorted(set(group))
    draws = {name: [] for name in names}
    for _ in range(rounds):
        weight = {key: rng.expovariate(1) for key in order}
        factor = [weight[key] for key in group]
        for name in names:
            draws[name].append(score(rows, pools, name, factor))
    return draws


def wilson(hits, n):
    """Interval for a plain proportion. It stays open when no error was seen, unlike the bootstrap."""
    if not n:
        return math.nan, math.nan
    p, z = hits / n, 1.96
    middle, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (middle - half) / (1 + z * z / n), (middle + half) / (1 + z * z / n)


def evaluate(path, rounds=2000):
    rows, pools = read(path)
    names = detectors(rows)
    draws = bootstrap(rows, pools, names, rounds)
    decided = sum(row["same"] in {"0", "1"} for row in rows)
    result = dict(file=str(path), pairs=len(rows), decided=decided, deferred=1 - decided / len(rows),
                  events=len(set(events(rows))), strata={}, detectors={})
    for stratum, pool in pools.items():
        group = [row for row in rows if row["stratum"] == stratum]
        result["strata"][stratum] = dict(pool=pool, drawn=len(group), same=sum(r["same"] == "1" for r in group),
                                         different=sum(r["same"] == "0" for r in group),
                                         deferred=sum(r["same"] not in {"0", "1"} for r in group))
    for name in names:
        precision, recall, f1 = score(rows, pools, name)
        linked = [r for r in rows if r[name] == "1" and r["same"] in {"0", "1"}]
        hits = sum(r["same"] == "1" for r in linked)
        worst, best = (score(rows, pools, name, deferred=value) for value in ("0", "1"))
        result["detectors"][name] = dict(
            precision=precision, recall=recall, f1=f1,
            intervals=dict(zip(("precision", "recall", "f1"), map(interval, zip(*draws[name])))),
            linked=dict(right=hits, decided=len(linked), interval=wilson(hits, len(linked)),
                        deferred=sum(r[name] == "1" and r["same"] not in {"0", "1"} for r in rows)),
            deferred_as_different=worst, deferred_as_same=best)
    if len(names) > 1:
        first, last = names[0], names[-1]
        result["difference"] = {"from": first, "to": last, **{
            key: interval([b[k] - a[k] for a, b in zip(draws[first], draws[last])])
            for k, key in enumerate(("precision", "recall", "f1"))}}
    return result


def show(result):
    print(f"{result['file']}: {result['pairs']}쌍 (사건 {result['events']}개), 판정 {result['decided']}, 보류 {result['deferred']:.1%}")
    print("| 층 | 전체 쌍 | 표본 | 같음 | 다름 | 보류 | 가중치 |\n|---|---:|---:|---:|---:|---:|---:|")
    for name, s in result["strata"].items():
        n = s["same"] + s["different"]
        print(f"| {name} | {s['pool']} | {s['drawn']} | {s['same']} | {s['different']} | {s['deferred']} | {s['pool']/n if n else 0:.1f} |")
    print("\n| 판정기 | 정밀도 (95%) | 재현율 (95%) | F1 | 묶은 쌍의 단순 정밀도 (Wilson 95%) | 보류를 다름/같음으로 볼 때 정밀도 |\n|---|---:|---:|---:|---:|---:|")
    for name, d in result["detectors"].items():
        i, link = d["intervals"], d["linked"]
        print(f"| {name} | {d['precision']:.1%} ({i['precision'][0]:.1%}~{i['precision'][1]:.1%}) "
              f"| {d['recall']:.1%} ({i['recall'][0]:.1%}~{i['recall'][1]:.1%}) | {d['f1']:.1%} "
              f"| {link['right']}/{link['decided']} ({link['interval'][0]:.1%}~{link['interval'][1]:.1%}) "
              f"| {d['deferred_as_different'][0]:.1%} / {d['deferred_as_same'][0]:.1%} |")
    if "difference" in result:
        d = result["difference"]
        print(f"\n{d['from']} → {d['to']} 차이의 95% 구간: " + ", ".join(
            f"{label} {d[key][0]*100:+.1f}~{d[key][1]*100:+.1f}%p" for key, label in
            (("precision", "정밀도"), ("recall", "재현율"), ("f1", "F1"))))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+")
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    for name in args.files:
        found = evaluate(name, args.bootstrap)
        print(json.dumps(found, ensure_ascii=False)) if args.json else show(found)
