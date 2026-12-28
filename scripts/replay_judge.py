"""Measure how often the weekly judge itself is wrong, on a fixed panel of reviewed pairs.

The panel is drawn from reports/independent-release.csv, half same and half different events. Its answers
came from a separate review. The result is stored with a fingerprint of the model, the prompt,
so that the weekly report can tell when it no longer applies.

  python scripts/replay_judge.py          needs the server of .github/workflows/quality.yml, about half an hour
"""
import csv
from concurrent.futures import ThreadPoolExecutor
import json
import random

from blind_audit import MODEL, PANEL, fingerprint, metrics, verdict

SOURCE = "reports/independent-release.csv"
SIZE = 50


def panel():
    with open(SOURCE, encoding="utf-8-sig", newline="") as file:
        # Pairs without any resemblance are too easy to tell anything about the judge.
        rows = sorted((r for r in csv.DictReader(file) if r["same"] in {"0", "1"} and r["stratum"] != "outside, other"),
                      key=lambda r: (r["left"], r["right"]))
    rng = random.Random(20261228)
    return [row for answer in "10" for row in rng.sample([r for r in rows if r["same"] == answer], SIZE)]


def measure(rows, classify=None):
    options = [classify] if classify else []

    def one(row):
        items = [dict(time=row[side + "_published"][:16], title=row[side + "_title"][:180]) for side in ("left", "right")]
        votes, label, reason = verdict(items, *options)
        return dict(left=row["left"], right=row["right"], expected="A" if row["same"] == "1" else "B", label=label,
                    votes=votes, reason=reason)
    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(one, rows))


if __name__ == "__main__":
    answers = measure(panel())
    # Here the reviewed answer is the truth and the judge is what is tested.
    result = metrics([dict(label="C" if r["label"] == "C" else r["expected"], prediction=r["label"]) for r in answers])
    PANEL.write_text(json.dumps({"judge": fingerprint(), "model": MODEL, "source": SOURCE, "pairs": len(answers),
                                 "metrics": result, "answers": answers}, ensure_ascii=False, indent=1) + "\n",
                     encoding="utf8", newline="\n")
    print("판정 모델 오류율", result)
