"""Compare the top stories of two rule versions on the same articles.

  EVENT_VECTORS=1 python scripts/evaluate_highlights.py list <revision> > new.csv    stories that still need a label
  EVENT_VECTORS=1 python scripts/evaluate_highlights.py score <revision>             scores of both versions
  python scripts/evaluate_highlights.py holdout      the weeks that no rule and no model had seen, from the stored lists

<revision> holds the earlier scripts/highlights.py. Groups and topics come from the current code for both,
so that only the ranking differs. Labels are in reports/highlight-labels.csv:

  kind   important, ordinary, or promo (a company or agency announcing itself)
  event  the same name for stories about one event
"""
from collections import Counter
from copy import deepcopy
import csv
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

if __package__:
    from .build_site import is_trial
    from .classification import reclassify
    from .stories import assign_stories
    from . import highlights as current
else:
    from build_site import is_trial
    from classification import reclassify
    from stories import assign_stories
    import highlights as current

LABELS = Path("reports/highlight-labels.csv")
# Hours and number of stories of each period, as in site/state.js.
PERIODS = {"24시간": (24, 10), "3일": (72, 15), "1주일": (168, 20)}
# A story this widely covered must be judged even if neither version ranks it.
WIDE = 4


def earlier(revision):
    path = Path(".local/highlights_before.py")
    path.write_bytes(subprocess.check_output(["git", "show", f"{revision}:scripts/highlights.py"]))
    spec = importlib.util.spec_from_file_location("highlights_before", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load():
    data = json.loads(Path(".local/articles.json").read_bytes())
    data["articles"] = [a for a in data["articles"] if not is_trial(a)]
    reclassify(data["articles"], data["sources"])
    assign_stories(data["articles"], data["sources"])
    return data


def lists(data, module):
    end = datetime.fromisoformat(data["generatedAt"]).timestamp() / 3600
    found = {}
    for story in module.highlights(deepcopy(data["articles"]), data["sources"]):
        for period, (hours, limit) in PERIODS.items():
            recent = [a for a in story["articles"] if end - current.moment(a["publishedAt"]) <= hours]
            rows = found.setdefault((story["section"], period), [])
            if recent and len(rows) < limit:
                rows.append(story)
    return found


def wide(data):
    """Groups that many publishers covered, whatever either ranking says about them."""
    names = {s["id"]: current.publisher(s) for s in data["sources"] if s.get("type") in {"news", "economy"}}
    groups = {}
    for article in data["articles"]:
        if "story" in article and set(article["sourceIds"]) & names.keys():
            groups.setdefault(article["story"], []).append(article)
    end = max(current.moment(a["publishedAt"]) for g in groups.values() for a in g)
    return [g for g in groups.values() if len({names[s] for a in g for s in a["sourceIds"] if s in names}) >= WIDE
            and end - max(current.moment(a["publishedAt"]) for a in g) <= 168]


def read():
    with LABELS.open(encoding="utf8", newline="") as file:
        return {row["id"]: row for row in csv.DictReader(file)}


def label(labels, story):
    """A story has a label when any of its articles has one."""
    return next((labels[a["id"]] for a in story["articles"] if a["id"] in labels), None)


def pending(data, versions):
    labels = read() if LABELS.exists() else {}
    seen, rows = set(), []
    stories = [s for version in versions for group in version.values() for s in group]
    stories += [{"articles": g, "section": "wide"} for g in wide(data)]
    for story in stories:
        ids = {a["id"] for a in story["articles"]}
        if ids & seen or label(labels, story):
            continue
        seen |= ids
        rows.append([story["articles"][0]["id"], "", "", " / ".join(a["title"] for a in story["articles"][:3])])
    rows.sort()
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["id", "kind", "event", "titles"])
    writer.writerows(rows)


def holdout(path="reports/highlight-holdout.csv"):
    """Labels were given to the mixed lists of both versions, without the version or the rank."""
    with open(path, encoding="utf8", newline="") as file:
        rows = list(csv.DictReader(file))
    lines = ["| 기간 | 규칙 | 소식 | 중요 | 보통 | 홍보성 | 같은 사건 중복 |", "|---|---|---:|---:|---:|---:|---:|"]
    for period in PERIODS:
        for column, name in (("before", "이전"), ("after", "현재")):
            count, events = Counter(), Counter()
            for row in rows:
                for place in filter(None, row[column].split(";")):
                    section, shown = place.split(":")
                    if shown == period:
                        count[row["kind"]] += 1
                        events[row["week"], section, row["event"] or row["id"]] += 1
            n = sum(count.values())
            lines.append(f"| {period} | {name} | {n} | {count['important']} ({count['important'] / n:.0%}) | {count['ordinary']} | "
                         f"{count['promo']} ({count['promo'] / n:.0%}) | {sum(events.values()) - len(events)} |")
    important = {(r["week"], r["event"] or r["id"]) for r in rows if r["kind"] == "important"}
    shown = {column: len({(r["week"], r["event"] or r["id"]) for r in rows if r["kind"] == "important" and "1주일" in r[column]})
             for column in ("before", "after")}
    lines += ["", f"두 규칙이 고른 중요 사건 {len(important)}개 가운데 1주일 목록에 나온 것: 이전 {shown['before']}개, 현재 {shown['after']}개."]
    return "\n".join(lines)


def score(data, versions):
    labels = read()
    kinds = {s["id"]: current.publisher(s) for s in data["sources"]}
    important = {row["event"] or row["id"] for g in wide(data)
                 if (row := label(labels, {"articles": g})) and row["kind"] == "important"}
    print("| 분야 · 기간 | 규칙 | 소식 | 중요 | 홍보성 | 같은 사건 중복 | 가장 많은 매체의 비중 | 주제 수 | 가장 많은 주제의 비중 | 라벨 없음 |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for key in versions[0][1]:
        for name, version in versions:
            stories = version.get(key, [])
            found = [label(labels, s) for s in stories]
            known = [row for row in found if row]
            count = Counter(row["kind"] for row in known)
            events = Counter(row["event"] or row["id"] for row in known)
            # Each publisher counts once per story.
            outlets = Counter(o for s in stories for o in {kinds[i] for a in s["articles"] for i in a["sourceIds"]})
            topics = Counter(s["topic"] for s in stories)
            total = max(1, len(stories))
            print(f"| {key[0]} · {key[1]} | {name} | {len(stories)} | {count['important']} | {count['promo']} | "
                  f"{sum(n - 1 for n in events.values())} | {outlets.most_common(1)[0][0]} "
                  f"{max(outlets.values()) / total:.0%} | {len(topics)} | {topics.most_common(1)[0][0] or '기타'} "
                  f"{max(topics.values()) / total:.0%} | {len(stories) - len(known)} |")
    print()
    for name, version in versions:
        week = [s for (section, period), rows in version.items() if period == "1주일" for s in rows]
        shown = {row["event"] or row["id"] for s in week if (row := label(labels, s))}
        missed = sorted(important - shown)
        print(f"- {name}: {WIDE}개 이상 매체가 다룬 중요 사건 {len(important)}개 중 1주일 목록에 없는 것 {len(missed)}개")
        for event in missed:
            print("  -", event if event not in labels else labels[event]["titles"][:90])
    before, after = ({(s["section"], frozenset(a["id"] for a in s["articles"])): s for (_, p), rows in v.items()
                      if p == "1주일" for s in rows} for _, v in versions)
    for title, rows in (("내려간 소식", before.keys() - after.keys()), ("올라온 소식", after.keys() - before.keys())):
        print(f"\n{title}")
        for key in sorted(rows, key=lambda k: (k[0], sorted(k[1]))):
            story = (before if key in before else after)[key]
            row = label(labels, story)
            print("-", key[0], row["kind"] if row else "?", story["articles"][0]["title"][:90])


if __name__ == "__main__":
    if sys.argv[1:] == ["holdout"]:
        print(holdout())
        raise SystemExit
    if len(sys.argv) != 3 or sys.argv[1] not in {"list", "score"}:
        raise SystemExit(__doc__)
    collected = load()
    old, new = lists(collected, earlier(sys.argv[2])), lists(collected, current)
    if sys.argv[1] == "list":
        pending(collected, (old, new))
    else:
        score(collected, (("이전 " + sys.argv[2][:7], old), ("현재", new)))
