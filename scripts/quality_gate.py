"""Evaluate the built collection against fixed labels and the last rule revision."""
import re
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from collections import defaultdict

if __package__:
    from .classification import reclassify, sections_of
else:
    from classification import reclassify, sections_of


def labeled(sources):
    """Labeled articles with the text they were judged on, so they outlive the archive."""
    known = {source["id"] for source in sources}
    with open("reports/topic-inputs.csv", encoding="utf-8", newline="") as file:
        rows = [{**row, "sourceIds": [s for s in row["sources"].split("|") if s in known], "topics": []}
                for row in csv.DictReader(file)]
    return [row for row in rows if row["sourceIds"]]


def baseline(articles, sources):
    """Classify the same articles with the rules before their last change."""
    files = ["scripts/classification.py", "scripts/topics.json", "scripts/topic_model.py", "scripts/topic-model.json"]
    rev = subprocess.check_output(["git", "log", "-1", "--format=%H", "--", *files], text=True).strip()
    with TemporaryDirectory() as temp:
        for name in subprocess.check_output(["git", "ls-tree", "--name-only", f"{rev}^", "scripts/"], text=True).split():
            if name.endswith((".py", ".json")):
                Path(temp, Path(name).name).write_bytes(subprocess.check_output(["git", "show", f"{rev}^:{name}"]))
        # The working folder stays, because the older rules read the same title vectors.
        code = ("import json,sys; sys.path.insert(0,sys.argv[1]); import classification as c; d=json.load(sys.stdin); "
                "c.reclassify(d['articles'],d['sources']); print(json.dumps(d['articles']))")
        return json.loads(subprocess.check_output([sys.executable, "-c", code, temp],
                          input=json.dumps(dict(articles=articles, sources=sources)).encode(), env={**os.environ, "PYTHONUTF8":"1"}))


def by_section(data, articles):
    types = {s["id"]: s.get("type") for s in data["sources"]}
    topics = defaultdict(dict)
    for a in articles:
        for section in sections_of(types[s] for s in a["sourceIds"]):
            topics[section][a["id"]] = set(a.get("topicsBySection", {}).get(section, a["topics"]))
    return topics


def metrics(data, articles, samples):
    topics = by_section(data, articles)
    judged = by_section(data, samples)
    n = hits = clean = 0
    with open("reports/topic-labels.csv", encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            guessed = judged[row["section"]].get(row["id"])
            if guessed is None or not row["split"].startswith(("test", "release")):
                continue
            main = set(filter(None, row["main"].split("|")))
            allowed = main | set(row["also"].split("|"))
            found = bool(main & guessed) if main else guessed <= allowed
            hits += found
            clean += found and guessed <= allowed
            n += 1
    other = {key: sum(not v for v in rows.values()) / len(rows) for key, rows in topics.items() if rows}
    return dict(n=n, hits=hits, clean=clean, other=other)


def inspect(data, articles, stories, previous, samples=()):
    result = metrics(data, articles, samples)
    seen = set()
    titles = set()
    repeats = 0
    errors = []
    for story in stories:
        rows = story["articles"]
        ids = {a["id"] for a in rows}
        names = {re.sub(r"\W", "", a["title"].casefold()) for a in rows}
        names = {name for name in names if len(name) >= 14}
        repeats += bool(ids & seen or names & titles or len(ids) < len(rows))
        titles.update(names)
        seen.update(ids)
        if not rows or len(rows) != story["coverage"] or story["latestAt"] != max(a["publishedAt"] for a in rows):
            errors.append("Incorrect story metadata")
    result["duplicate"] = repeats / max(1, len(stories))
    result["sources"] = {}
    for s in data.get("sourceHealth", []):
        checks = s.get("recentChecks", "").replace("-", "")
        if len(checks) >= 5:
            result["sources"][s["id"]] = checks.count("1") / len(checks)
    if repeats:
        errors.append("Repeated articles in highlights")
    if previous and result["n"] < 40:
        print(f"::warning::Only {result['n']} labeled test articles are left. Topic regressions are not checked.")
    if previous:
        for key in ("hits", "clean"):
            if result["n"] >= 40 and result[key] < previous[key] - 0.03 * result["n"]:
                errors.append("Regression in " + key)
        for key, ratio in result["other"].items():
            if ratio > previous["other"].get(key, ratio) + .05:
                errors.append("Other increased over 5pp in " + key)
    return result, errors


def describe(result):
    return f"핵심 {result['hits']}/{result['n']} · 엄격 {result['clean']}/{result['n']} · 기타 " + ", ".join(
        f"{k} {v:.1%}" for k, v in sorted(result["other"].items()))


if __name__ == "__main__":
    folder = Path("_pages/data")
    data = json.loads((folder / "articles.json").read_bytes())
    rows = data["articles"] + json.loads((folder / "archive.json").read_bytes())["articles"]
    from event_score import report_pairs
    report_pairs(rows)
    collected = json.loads(Path(".local/articles.json").read_bytes())
    samples = labeled(data["sources"])
    before = metrics(data, baseline(collected["articles"], collected["sources"]), baseline(samples, data["sources"]))
    reclassify(samples, data["sources"])
    result, failures = inspect(data, rows, data["highlights"], before, samples)
    print("이전 분류 규칙", describe(before))
    print("배포 후보", describe(result), "중복", result["duplicate"])
    if not data["highlights"] or failures:
        raise SystemExit(failures or "Empty highlights")
