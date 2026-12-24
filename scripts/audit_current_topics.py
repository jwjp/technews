"""Compare the current feed with the frozen independent topic labels."""
import csv
from collections import defaultdict
import json
from pathlib import Path
import subprocess

from classification import reclassify, sections_of

ROOT = Path(__file__).resolve().parents[1]


def main():
    raw = subprocess.check_output(["git", "show", "origin/feed-data:articles.json"], cwd=ROOT)
    data = json.loads(raw)
    sources = {source["id"]: source for source in data["sources"]}
    articles = data["articles"]
    reclassify(articles, data["sources"])
    by_section = defaultdict(dict)
    for article in articles:
        types = [sources[sid].get("type") for sid in article["sourceIds"]]
        for section in sections_of(types):
            by_section[section][article["id"]] = article.get("topicsBySection", {}).get(section, article["topics"])
    with (ROOT / "reports/topic-labels.csv").open(encoding="utf-8-sig", newline="") as stream:
        labels = list(csv.DictReader(stream))
    for section in ("reading", "news", "economy-blog", "economy"):
        group = by_section[section]
        other = sum(not topics for topics in group.values())
        print(f"{section}: {len(group)} articles, other {other} ({other / len(group):.1%})")
        sample = [row for row in labels if row["split"].startswith("test") and row["section"] == section
                  and row["id"] in group]
        hit = clean = relevant = predicted = 0
        for row in sample:
            topics = set(group[row["id"]])
            main = set(filter(None, row["main"].split("|")))
            accepted = main | set(filter(None, row["also"].split("|")))
            found = bool(main & topics) if main else topics <= accepted
            hit += found
            clean += found and topics <= accepted
            relevant += len(topics & accepted)
            predicted += len(topics)
        print(f"  frozen test: {len(sample)}/{len([r for r in labels if r['split'].startswith('test') and r['section'] == section])} retained, "
              f"hit {hit}/{len(sample)}, clean {clean}/{len(sample)}, relevant tags {relevant}/{predicted}")


if __name__ == "__main__":
    main()
