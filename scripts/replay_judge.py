"""Optional paired judge replay, separate from the forward sample."""
import csv
import json
from pathlib import Path
from blind_audit import verdict, metrics


def replay(batches):
    inputs = {tuple(p["ids"]): p["inputs"] for batch in batches for p in batch["pairs"]}
    with Path("reports/forward-review.csv").open(encoding="utf8") as f:
        cases = list(csv.DictReader(f))
    results = []
    for row in cases:
        key = row["left"], row["right"]
        votes, label, reason = verdict(inputs[key])
        results.append(dict(ids=key, votes=votes, reason=reason, expected="A" if row["same"] == "1" else "B",
                            old=row["judge"], new=label))
    for k in ("old", "new"):
        print(k, metrics([dict(label=x[k], prediction=x["expected"]) for x in results]))
    return results


if __name__ == "__main__":
    history = json.loads(Path(".local/previous/review.json").read_bytes())
    Path(".local/judge-replay.json").write_text(json.dumps(replay(history["blind"])))
