"""Optional paired judge replay, separate from the forward sample."""
import csv
import json
from pathlib import Path
from blind_audit import verdict, metrics


def replay():
    with Path("reports/forward-review.csv").open(encoding="utf8") as f:
        cases = list(csv.DictReader(f))
    results = []
    for row in cases:
        key = row["left"], row["right"]
        votes, label, reason = verdict([[row["time"+i], row["title"+i]] for i in ("1","2")])
        results.append(dict(ids=key, votes=votes, reason=reason, expected="A" if row["same"] == "1" else "B",
                            old=row["judge"], new=label))
    for k in ("old", "new"):
        scored = [x for x in results if x[k] != "C"]
        print(k, "deferred", len(results) - len(scored),
              metrics([dict(label=x["expected"], prediction=x[k]) for x in scored]))
    return results


if __name__ == "__main__":
    Path(".local/judge-replay.json").write_text(json.dumps(replay()))
