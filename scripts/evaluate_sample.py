"""Recompute the weighted scores of a frozen, labeled pair sample. Needs no archive and no model.

  python scripts/evaluate_sample.py reports/independent-2026-12.csv [--json]
  python scripts/evaluate_sample.py --write     rewrite the generated tables of the reports

The same file always gives the same numbers: rows are put in a fixed order, an event is named by its
smallest article id, and seed and number of draws are fixed. reports/evaluations.json records which
commit and model made each prediction column and the checksum of each file.

Each row is one pair of articles. `stratum` and `pool` say from how many pairs it was drawn, `same` is
the label (1, 0, or ? when the titles do not decide it), and the prediction columns hold 0 or 1.
A labeled pair stands for pool / labeled pairs of its stratum.
"""
import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import re
import sys

SEED, ROUNDS = 20261228, 10000
VERSIONS = Path("reports/evaluations.json")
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
    # Draws are handed out in this order, so the order of the file must not matter.
    rows.sort(key=lambda r: tuple(sorted((r["left"], r["right"]))))
    return rows, dict(sorted(pools.items()))


def detectors(rows):
    return [name for name in rows[0] if name not in DESCRIPTION and {r[name] for r in rows} <= {"0", "1"}]


def events(rows):
    """Name the events of both articles of each pair. Only pairs labeled the same join two articles.

    Joining every drawn pair would chain unrelated events through pairs of different events. One sample of
    310 pairs then fell into 44 groups and its intervals came out far too narrow.
    """
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for row in rows:
        if row["same"] == "1":
            low, high = sorted((find(row["left"]), find(row["right"])))
            parent[high] = low
    return [(find(row["left"]), find(row["right"])) for row in rows]


def score(rows, pools, name, deferred=None):
    """Return precision, recall and F1. `deferred` counts undecided pairs as 0 or 1 instead of leaving them out."""
    truth = [row["same"] if row["same"] in {"0", "1"} else deferred for row in rows]
    mass = defaultdict(float)
    for row, same in zip(rows, truth):
        if same is not None:
            mass[row["stratum"]] += 1
    total = Counter()
    for row, same in zip(rows, truth):
        if same is not None:
            total[same, row[name]] += pools[row["stratum"]] / mass[row["stratum"]]
    tp, fp, fn = total["1", "1"], total["0", "1"], total["1", "0"]

    def ratio(a, b):
        return a / b if b else math.nan
    return ratio(tp, tp + fp), ratio(tp, tp + fn), ratio(2 * tp, 2 * tp + fp + fn)


def by_event(rows, pools, name):
    """Give every event, and every article, one vote, so that a story with twenty reports does not decide the result."""
    drawn = Counter(row["stratum"] for row in rows if row["same"] in {"0", "1"})
    share, reports, wrong = defaultdict(lambda: [0, 0]), {}, defaultdict(bool)
    for row, (event, _) in zip(rows, events(rows)):
        if row["same"] == "1":
            weight = pools[row["stratum"]] / drawn[row["stratum"]]
            share[event][0] += weight * (row[name] == "1")
            share[event][1] += weight
            for side in ("left", "right"):
                reports[row[side]] = reports.get(row[side], False) or row[name] == "1"
        if row["same"] in {"0", "1"} and row[name] == "1":
            for side in ("left", "right"):
                wrong[row[side]] |= row["same"] == "0"
    found = [hit / total for hit, total in share.values()]
    return dict(events=len(found), recall=sum(found) / len(found) if found else math.nan, whole=sum(f == 1 for f in found),
                missed=sum(f == 0 for f in found), articles=len(reports), found=sum(reports.values()),
                linked=len(wrong), wrong=sum(wrong.values()))


def interval(values):
    values = sorted(v for v in values if not math.isnan(v))
    return (values[int(.025 * (len(values) - 1))], values[round(.975 * (len(values) - 1))]) if values else (math.nan,) * 2


def bootstrap(rows, pools, names, rounds=ROUNDS, seed=SEED):
    """Bayesian bootstrap over events. Detectors share the draws, so they compare.

    The number of pairs in a stratum varies with the events. Were it fixed, a stratum such as "only the new
    model linked it" would look certain, although another week would have other events in it.

    A pair inside one event has the weight of the event, a pair of two events the product of both weights.
    """
    import numpy as np
    rng = random.Random(seed)
    group = events(rows)
    order = {key: n for n, key in enumerate(sorted({key for pair in group for key in pair}))}
    # Python's own generator, whose numbers do not change between versions and computers.
    weight = np.array([rng.expovariate(1) for _ in range(rounds * len(order))]).reshape(rounds, len(order))
    pair = np.array([weight[:, order[a]] if a == b else weight[:, order[a]] * weight[:, order[b]] for a, b in group]).T

    def drawn(keep):
        """The total weight of the kept rows in every draw."""
        return pair @ np.array([float(row["same"] in {"0", "1"} and keep(row)) for row in rows])
    mass = Counter(row["stratum"] for row in rows if row["same"] in {"0", "1"})
    draws = {}
    with np.errstate(divide="ignore", invalid="ignore"):
        for name in names:
            tp, fp, fn = (sum(pools[s] * drawn(lambda row: (row["stratum"], row["same"], row[name]) == (s, *cell)) / mass[s]
                              for s in pools if mass[s]) for cell in (("1", "1"), ("0", "1"), ("1", "0")))
            draws[name] = np.array([tp / (tp + fp), tp / (tp + fn), 2 * tp / (2 * tp + fp + fn)]).T.tolist()
    return draws


def wilson(hits, n):
    """Interval for a plain proportion. It stays open when no error was seen, unlike the bootstrap."""
    if not n:
        return math.nan, math.nan
    p, z = hits / n, 1.96
    middle, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (middle - half) / (1 + z * z / n), (middle + half) / (1 + z * z / n)


def most_unseen(pool, checked, alpha=.05):
    """The largest number of events in a pool that still leaves a chance of alpha to draw none of them.

    Pairs are drawn without replacement, so what was checked cannot hide anything: a full check gives 0.
    """
    if not 0 <= checked <= pool:
        raise ValueError(f"{checked} pairs checked out of {pool}")
    if not checked:
        return pool
    chance, hidden = 1.0, 0
    while hidden < pool - checked:
        # One more event among the pool: none of them may be among the checked pairs.
        chance *= (pool - checked - hidden) / (pool - hidden)
        # Rounding must not decide a chance of exactly alpha, such as 1 of 20.
        if chance < alpha * (1 - 1e-9):
            break
        hidden += 1
    return hidden


def unseen(rows, pools, names):
    """What strata without a single event could still hide. Resampling zeros can only give zeros.

    Deferred pairs were looked at without a decision. They are neither checked nor unknown to the draw, so they
    are counted apart. The bound covers the draw only, not a wrong label.
    """
    result = {}
    for stratum, pool in pools.items():
        group = [r for r in rows if r["stratum"] == stratum and r["same"] in {"0", "1"}]
        if group and not any(r["same"] == "1" for r in group) and all(r[n] == "0" for r in group for n in names):
            deferred = sum(r["stratum"] == stratum and r["same"] not in {"0", "1"} for r in rows)
            result[stratum] = dict(pool=pool, judged=len(group), deferred=deferred,
                                   pairs=most_unseen(pool - deferred, len(group)))
    return result


def one_label(rows, pools, name):
    """The lowest precision and recall if a single label were wrong, each with the stratum of that pair.

    No interval covers that. A pair from a large stratum stands for thousands, so its label weighs as much.
    """
    lowest = [(math.inf, ""), (math.inf, "")]
    for n, row in enumerate(rows):
        if row["same"] in {"0", "1"}:
            changed = [*rows[:n], {**row, "same": str(1 - int(row["same"]))}, *rows[n + 1:]]
            lowest = [min(a, (b, row["stratum"])) for a, b in zip(lowest, score(changed, pools, name))]
    return tuple(lowest)


def checksum(path):
    """Of the text, because Git may change the line ends."""
    return sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def describe(path):
    """The recorded origin of the predictions, only when the file is still the one that was recorded."""
    known = json.loads(VERSIONS.read_text(encoding="utf8")).get(Path(path).name)
    if not known:
        return []
    if known["sha256"] != checksum(path):
        raise SystemExit(f"{path} is not the file recorded in {VERSIONS}")
    return [f"평가 자료: `{Path(path).name}` (sha256 {known['sha256'][:12]}), {known['articles']}", f"용도: {known['use']}",
            *(f"`{name}`: 커밋 {v['commit']}, {v['model']}" for name, v in known["detectors"].items())]


def tables(path):
    """The text that the reports show."""
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        show(evaluate(path))
    return out.getvalue().strip()


def generated(text):
    """Refresh every block between <!-- evaluate: file --> and <!-- end -->."""
    def table(name):
        if name.startswith("highlight-"):
            if __package__:
                from .evaluate_highlights import holdout
            else:
                from evaluate_highlights import holdout
            return holdout("reports/" + name)
        return tables("reports/" + name)
    # An empty block has no line of its own. Without the check its match would run on to the end of the next block.
    if len(re.findall(r"<!-- evaluate: \S+ -->\n(?:(?!<!-- evaluate: ).)*?<!-- end -->", text, flags=re.S)) != text.count("<!-- evaluate: "):
        raise SystemExit("A block <!-- evaluate: file --> has no <!-- end -->")
    return re.sub(r"(<!-- evaluate: (\S+) -->\n).*?(<!-- end -->)",
                  lambda m: m[1] + table(m[2]) + "\n" + m[3], text, flags=re.S)


def evaluate(path, rounds=ROUNDS):
    rows, pools = read(path)
    names = detectors(rows)
    draws = bootstrap(rows, pools, names, rounds)
    decided = sum(row["same"] in {"0", "1"} for row in rows)
    result = dict(file=str(path), pairs=len(rows), decided=decided, deferred=1 - decided / len(rows),
                  events=len({a for row, (a, _) in zip(rows, events(rows)) if row["same"] == "1"}),
                  articles=len({row[side] for row in rows for side in ("left", "right")}), strata={}, detectors={})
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
            deferred_as_different=worst, deferred_as_same=best, one_label=one_label(rows, pools, name), by_event=by_event(rows, pools, name))
    result["unseen"] = unseen(rows, pools, names)
    if len(names) > 1:
        first, last = names[0], names[-1]
        result["difference"] = {"from": first, "to": last, **{
            key: interval([b[k] - a[k] for a, b in zip(draws[first], draws[last])])
            for k, key in enumerate(("precision", "recall", "f1"))}}
    return result


def show(result):
    for line in describe(result["file"]):
        print("-", line)
    print(f"- {result['pairs']}쌍 (기사 {result['articles']}편, 두 편 이상이 다룬 사건 {result['events']}개), 판정 {result['decided']}, 보류 {result['deferred']:.1%}. "
          f"구간은 시드 {SEED}, {ROUNDS:,}회 추출\n")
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
    print("\n사건과 기사에 한 표씩 주면 다음과 같다. 표본에 뽑힌 쌍만 센다.\n")
    print("| 판정기 | 사건별 재현율의 평균 | 모두 묶은 사건 | 하나도 못 묶은 사건 | 같은 사건의 다른 글과 묶인 기사 | 잘못 묶인 쌍이 있는 기사 |\n|---|---:|---:|---:|---:|---:|")
    for name, d in result["detectors"].items():
        e = d["by_event"]
        print(f"| {name} | {e['recall']:.1%} | {e['whole']}/{e['events']} | {e['missed']}/{e['events']} "
              f"| {e['found']}/{e['articles']} ({e['found'] / e['articles'] if e['articles'] else 0:.1%}) | {e['wrong']}/{e['linked']} |")
    if "difference" in result:
        d = result["difference"]
        print(f"\n{d['from']} → {d['to']} 차이의 95% 구간: " + ", ".join(
            f"{label} {d[key][0]*100:+.1f}~{d[key][1]*100:+.1f}%p" for key, label in
            (("precision", "정밀도"), ("recall", "재현율"), ("f1", "F1"))))
    print("\n위 구간은 표본을 뽑는 데서 오는 불확실성만 담는다. 판정 하나가 반대였다면 가장 나쁜 경우 "
          + ", ".join(f"{name} 정밀도 {p:.1%}(`{a}` 층), 재현율 {r:.1%}(`{b}` 층)" for name, d in result["detectors"].items()
                      for (p, a), (r, b) in [d["one_label"]]) + "이다. 큰 층에서 뽑은 한 쌍은 수천 쌍을 대표하므로 재현율은 그 층의 판정에 크게 달려 있다.")
    if result["unseen"]:
        def line(name, u):
            rest = f", 보류 {u['deferred']}쌍은 별도" if u["deferred"] else ""
            if u["judged"] + u["deferred"] == u["pool"]:
                return f"{name} {u['pool']:,}쌍을 모두 뽑아 확인{rest}(뽑지 않은 쌍 없음)"
            return f"{name} {u['judged']}쌍 확인, 전체 {u['pool']:,}쌍 중 최대 {u['pairs']:,}쌍{rest}"
        print("\n같은 사건이 한 쌍도 나오지 않은 층은 위 재현율에 0으로 들어간다. 뽑지 않은 쌍에 남아 있을 수 있는 수의 95% 상한"
              "(비복원추출, 초기하분포)은 다음과 같다: " + ", ".join(line(name, u) for name, u in result["unseen"].items()) + ".")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.write:
        for report in Path("reports").glob("*.md"):
            text = report.read_text(encoding="utf8")
            if (fresh := generated(text)) != text:
                report.write_text(fresh, encoding="utf8", newline="\n")
                print("Updated", report)
    for name in args.files:
        found = evaluate(name)
        print(json.dumps(found, ensure_ascii=False)) if args.json else show(found)
