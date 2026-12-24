"""Pair metrics on labeled articles still present in the rolling archive."""
import csv
from pathlib import Path


def evaluate_pairs(rows, filename="event-pairs.csv"):
    groups = {a["id"]: a.get("story", a["id"]) for a in rows}
    counts = dict(tp=0, fp=0, fn=0, tn=0)
    with (Path(__file__).resolve().parents[1] / "reports" / filename).open(encoding="utf8") as f:
        for pair in csv.DictReader(f):
            left, right = pair["left"], pair["right"]
            if pair["same"] not in {"0", "1"}:
                continue
            if left not in groups or right not in groups:
                continue
            predicted = groups[left] == groups[right]
            actual = pair["same"] == "1"
            counts[("t" if predicted == actual else "f") + ("p" if predicted else "n")] += 1
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return dict(counts, n=sum(counts.values()), accuracy=(tp+counts["tn"])/max(1,sum(counts.values())), precision=tp / max(1, tp + fp),
                recall=tp / max(1, tp + fn), f1=2 * tp / max(1, 2 * tp + fp + fn))


def report_pairs(rows):
    stats = evaluate_pairs(rows)
    print("사건 판정 표본", stats)
    print("별도 평가 표본 · 보관 중", evaluate_pairs(rows, "semantic-holdout.csv"))
    if stats["n"] < 50:
        print("::warning::Refresh event labels, fewer than 50 retained pairs")
    elif stats["fp"] > 2 or stats["f1"] < .75:
        print("::warning::Review event clustering")
    return stats
