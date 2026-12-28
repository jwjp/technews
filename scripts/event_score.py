"""Pair metrics on labeled articles still present in the rolling archive."""
import csv
import json
from pathlib import Path


def evaluate_pairs(rows, filename="event-pairs.csv", *, audit=False, baseline=False):
    groups = {a["id"]: a.get("story", a["id"]) for a in rows}
    counts = dict(tp=0, fp=0, fn=0, tn=0)
    with (Path(__file__).resolve().parents[1] / "reports" / filename).open(encoding="utf8") as f:
        for pair in csv.DictReader(f):
            left, right = pair["left"], pair["right"]
            if (pair.get("band") == "audit") != audit:
                continue
            if pair["same"] not in {"0", "1"}:
                continue
            if left not in groups or right not in groups:
                continue
            predicted = pair["before"] == "1" if baseline else groups[left] == groups[right]
            actual = pair["same"] == "1"
            counts[("t" if predicted == actual else "f") + ("p" if predicted else "n")] += 1
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return dict(counts, n=sum(counts.values()), accuracy=(tp+counts["tn"])/max(1,sum(counts.values())), precision=tp / max(1, tp + fp),
                recall=tp / max(1, tp + fn), f1=2 * tp / max(1, 2 * tp + fp + fn))


def origin(filename, column):
    """Which version made the stored predictions. They are a fixed reference, not the last deployment."""
    known = json.loads((Path(__file__).resolve().parents[1] / "reports/evaluations.json").read_text(encoding="utf8"))[filename]
    return f"커밋 {known['detectors'][column]['commit']} ({known['detectors'][column]['model']}), 평가 자료 {known['articles']}"


def report_pairs(rows):
    stats = evaluate_pairs(rows)
    print("## 회귀 확인 · 독립 성능 아님")
    print("이미 판정해 학습과 개발에 쓴 쌍 중 아직 보관 중인 것입니다. 이전보다 나빠지지 않았는지만 봅니다.")
    print("사건 판정 표본", stats)
    print("추가 회귀 표본 · 보관 중", evaluate_pairs(rows, "semantic-holdout.csv"))
    panel = "precision-blind.csv"
    current = evaluate_pairs(rows, panel)
    previous = evaluate_pairs(rows, panel, baseline=True)
    linked = evaluate_pairs(rows, panel, audit=True)
    print("현재 모델 · 제목 유사도 표본", current)
    print("비교 기준 · 같은 쌍의 저장된 판정", previous, "·", origin(panel, "before"))
    print("중복 후보 · 정답/판정", linked["tp"], linked["tp"] + linked["fp"])
    if linked["tp"] + linked["fp"] >= 50 and linked["precision"] < .98:
        print("::warning::Retained duplicate sample precision below 98%")
    if current["tp"] + current["fn"] >= 10 and current["recall"] < previous["recall"]:
        print("::warning::Recall below the stored rules of 1995c5a on retained pairs")
    if stats["n"] < 50:
        print("::warning::Refresh event labels, fewer than 50 retained pairs")
    elif stats["fp"] > 2 or stats["f1"] < .75:
        print("::warning::Review event clustering")
    return stats
