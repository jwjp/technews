"""Reproduce the counts from the frozen comparison and relevance judgments."""
import csv
from pathlib import Path

REPORTS = Path(__file__).resolve().parents[1] / "reports"


def read(name):
    with (REPORTS / name).open(encoding="utf-8-sig", newline="") as stream:
        rows = {}
        for row in csv.DictReader(stream):
            key = (row["section"], row["id"])
            if key in rows:
                raise ValueError(f"Duplicate row {key}")
            rows[key] = {field: set(row[field].split("|")) if row[field] else set()
                         for field in ("before", "after", "relevant") if field in row}
        return rows


def main():
    all_rows = read("topic-comparison.csv")
    sample = read("topic-review.csv")
    for key, row in sample.items():
        if any(row[field] != all_rows[key][field] for field in ("before", "after")):
            raise ValueError(f"Inconsistent predictions for {key}")
        if not row["relevant"] <= row["before"] | row["after"]:
            raise ValueError(f"Unreviewed label for {key}")

    for section in [*dict.fromkeys(k[0] for k in all_rows), "all"]:
        rows = {k: v for k, v in all_rows.items() if section in ("all", k[0])}
        reviewed = [sample[k] for k in rows if k in sample]
        ids = {key[1] for key in rows}
        for field in ("before", "after"):
            classified = {k[1] for k, row in rows.items() if row[field]}
            hits = [r[field] & r["relevant"] for r in reviewed]
            clean = sum(bool(r[field]) and r[field] <= r["relevant"] for r in reviewed)
            print(f"{section:13} {field:6} other {len(ids - classified)}/{len(ids)}, "
                  f"hit {sum(map(bool, hits))}/{len(reviewed)}, clean {clean}/{len(reviewed)}, "
                  f"relevant tags {sum(map(len, hits))}/{sum(len(r[field]) for r in reviewed)}")


if __name__ == "__main__":
    main()
