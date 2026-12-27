"""Compare the event groups that different computers make from the same articles.

  python scripts/fingerprint.py write <out.json>          groups and top stories of .local/articles.json
  python scripts/fingerprint.py compare <a.json> <b.json> ...   exits with 1 when any result differs
"""
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sys


def digest(values):
    return sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()[:12]


def write(out):
    os.environ["EVENT_VECTORS"] = "1"
    import embed
    import rerank
    from build_site import is_trial
    from classification import reclassify
    from events import vectors
    from highlights import highlights
    from stories import assign_stories
    data = json.loads(Path(".local/articles.json").read_bytes())
    articles = sorted((a for a in data["articles"] if not is_trial(a)), key=lambda a: (a["publishedAt"], a["id"]))
    found = vectors(articles)
    scores = rerank.load()
    pairs = rerank.wanted(articles, found) if found else []
    missing = sum(scores.get(p) is None for p in pairs)
    if not found or missing:
        # Without them both sides would agree on the fallback and prove nothing.
        raise SystemExit(f"Run embed.py and rerank.py first: {len(found)} vectors, {missing} scores missing")
    raw = sha256(b"".join(found[i].tobytes() for i in range(len(articles)))).hexdigest()[:12]
    reclassify(articles, data["sources"])
    assign_stories(articles, data["sources"])
    groups = {a["id"]: a["story"] for a in articles if "story" in a}
    top = [[a["id"] for a in story["articles"]] for story in highlights(articles, data["sources"])]
    result = dict(system=platform.system(), processor=processor(), articles=digest([a["id"] for a in articles]),
                  count=len(articles), vectors=raw, scores=digest([scores.get(p) for p in pairs]), scored=len(pairs),
                  groups=groups, top=top)
    Path(out).write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
    print(describe(out, result))


def processor():
    try:
        return next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name"))
    except (OSError, StopIteration):
        return os.getenv("PROCESSOR_IDENTIFIER") or platform.processor()


def linked(groups):
    members = defaultdict(list)
    for article, story in sorted(groups.items()):
        members[story].append(article)
    return {(a, b) for rows in members.values() for n, b in enumerate(rows) for a in rows[:n]}


def describe(name, row):
    return (f"| {Path(name).stem} | {row['system']} | {row['processor']} | {row['vectors']} | {row['scores']} | "
            f"{len(set(row['groups'].values()))} | {len(linked(row['groups']))} | {digest(row['top'])} |")


def compare(names):
    rows = [json.loads(Path(name).read_bytes()) for name in names]
    print("| 실행 | 운영체제 | CPU | 벡터 해시 | 재순위 해시 | 묶음 | 묶인 쌍 | 주요 소식 해시 |\n|---|---|---|---|---|---:|---:|---|")
    for name, row in zip(names, rows):
        print(describe(name, row))
    print()
    failed = False
    first = linked(rows[0]["groups"])
    for name, row in zip(names[1:], rows[1:]):
        if row["articles"] != rows[0]["articles"]:
            raise SystemExit(f"{name} used other articles")
        other = linked(row["groups"])
        same = first == other and rows[0]["top"] == row["top"]
        failed |= not same
        print(f"- {Path(names[0]).stem} ↔ {Path(name).stem}: 달라진 쌍 {len(first ^ other)} / {len(first | other)}, "
              f"주요 소식 {'같음' if rows[0]['top'] == row['top'] else '다름'}")
    return failed


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "write":
        write(sys.argv[2])
    elif len(sys.argv) > 3 and sys.argv[1] == "compare":
        sys.exit(compare(sys.argv[2:]))
    else:
        raise SystemExit(__doc__)
