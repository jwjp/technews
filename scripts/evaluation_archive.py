"""Keep what an evaluation needs to be repeated, and draw the next one from articles that came later.

The live data keeps the newest 20 articles a day of each news source (30 of a blog), so evaluated articles leave it
within hours. Groups also depend on every other title through word rarity. An archive therefore holds all rows of the
collection, but of each only the id, title, times, sources and the fingerprints that at least two articles share.
It holds no description and no text.

  python scripts/evaluation_archive.py pack <articles.json> <sample.csv> [collection commit]
  python scripts/evaluation_archive.py check <sample.csv>            group the archive again and compare the predictions
  python scripts/evaluation_archive.py groups <articles.json> <out.json> [scripts folder of another revision]
  python scripts/evaluation_archive.py draw <articles.json> <frozen at> <before.json> <after.json> <folder> [seed]
  python scripts/evaluation_archive.py label <folder> <sample.csv>   join the labels in <folder>/labels.txt

`frozen at` is the time of the public commit of the last change to a rule, limit or model. Only articles first
collected after it count. If anything is changed after the result was seen, the sample becomes development data and
the next evaluation needs a later time.
"""
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path
import random
import re
import sys

FOLDER = Path("reports/archives")
VERSIONS = Path("reports/evaluations.json")
COLUMNS = ("id", "title", "publishedAt", "firstSeenAt", "sourceIds", "marks")
# How many pairs to label from each stratum. What both versions link or only one links decides precision.
QUOTAS = {"both": 130, "old only": 70, "new only": 90, "p>=0.5": 60, "p 0.2-0.5": 60, "p 0.1-0.2": 40, "p 0.05-0.1": 30,
          "p<0.05": 30, "outside, shared words": 40, "outside, similar titles": 40, "outside, other": 40}
HOURS = 72
# An article with this chance of continuing an older story is no new event.
CONTINUES = 0.5
# Titles this alike are one article under two addresses, or a corrected headline.
SAME_TITLE = 0.8


def moment(raw):
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def seen(article):
    return article.get("firstSeenAt") or article["publishedAt"]


def reduce(data):
    """The rows a detector reads, without anything it does not use."""
    if __package__:
        from .build_site import is_trial
        from .pair_model import sketch
    else:
        from build_site import is_trial
        from pair_model import sketch
    rows = sorted((a for a in data["articles"] if not is_trial(a)), key=lambda a: (a["publishedAt"], a["id"]))
    marks = [a.get("contentSketch") or sketch(a.get("summary", "")) for a in rows]
    common = {m for m, n in Counter(m for group in marks for m in set(group)).items() if n > 1}
    return dict(generatedAt=data["generatedAt"], columns=COLUMNS,
                sources=[[s["id"], s.get("type")] for s in data["sources"]],
                rows=[[a["id"], a["title"], a["publishedAt"], seen(a), a["sourceIds"], [m for m in group if m in common]]
                      for a, group in zip(rows, marks)])


def restore(small):
    articles = [dict(zip(("id", "title", "publishedAt", "firstSeenAt", "sourceIds", "contentSketch"), row), summary="", url="", topics=[])
                for row in small["rows"]]
    return dict(generatedAt=small["generatedAt"], sources=[dict(id=i, **({"type": kind} if kind else {})) for i, kind in small["sources"]],
                articles=articles)


def write(small, path):
    raw = json.dumps(small, ensure_ascii=False, separators=(",", ":")).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(lzma.compress(raw, preset=9))
    return sha256(raw).hexdigest()


def read(path):
    """The archive and the checksum of its content, which does not depend on the version of the compressor."""
    raw = lzma.decompress(Path(path).read_bytes())
    return restore(json.loads(raw)), sha256(raw).hexdigest()


def prepare(rows):
    """Vectors and reranker scores for these rows, from the caches or computed now. Returns their digests."""
    import numpy as np
    if __package__:
        from . import embed, events, pair_model, rerank
    else:
        import embed, events, pair_model, rerank
    os.environ["EVENT_VECTORS"] = "1"
    lookup = {}
    for path in sorted(embed.ROOT.glob("*.npz")):
        if not path.name.startswith("rerank"):
            lookup.update(embed.load(path))
    missing = [row for row in rows if embed.key(row["title"]) not in lookup]
    if missing:
        embed.encode(missing, "evaluation.npz")
        lookup.update(embed.load(embed.ROOT / "evaluation.npz"))
    vectors = {i: lookup[embed.key(row["title"])] for i, row in enumerate(rows)}
    events.vectors = lambda found: {i: lookup[embed.key(row["title"])] for i, row in enumerate(found)}
    scores = rerank.load()
    for path in sorted(embed.ROOT.glob("rerank-*.npz")):
        scores.update(rerank.load(path))
    pairs = rerank.wanted(rows, vectors)
    if missing := [p for p in pairs if rerank.digest(p) not in scores]:
        fresh = rerank.score(missing, seconds=600)
        scores.update(fresh)
        keys = sorted(fresh)
        np.savez(embed.ROOT / f"rerank-{sha256(''.join(keys).encode()).hexdigest()[:8]}.npz", keys=np.array(keys),
                 scores=np.array([fresh[k] for k in keys]))
    pair_model.load_scores = lambda: scores
    marks = sorted({embed.key(row["title"]) for row in rows})
    return dict(vectors=sha256(b"".join(lookup[k].tobytes() for k in marks)).hexdigest()[:12],
                scores=sha256("".join(f"{k}{dict.get(scores, k):.3f}" for k in sorted(map(rerank.digest, pairs))).encode()).hexdigest()[:12])


def group(data):
    """Put every article into a story with the code beside this file."""
    if __package__:
        from .build_site import is_trial
        from .stories import assign_stories
    else:
        from build_site import is_trial
        from stories import assign_stories
    rows = sorted((dict(a) for a in data["articles"] if not is_trial(a)), key=lambda a: (a["publishedAt"], a["id"]))
    digests = prepare(rows)
    assign_stories(rows, data["sources"])
    return {row["id"]: row.get("story", row["id"]) for row in rows}, digests


def title_key(title):
    return re.sub(r"\W", "", title.casefold())


def fresh(rows, frozen, scored, used):
    """Positions of the articles that count: first collected after the freeze and no continuation of anything older."""
    limit = moment(frozen)
    late = {i for i, row in enumerate(rows) if moment(seen(row)) > limit}
    old_titles = [title_key(row["title"]) for i, row in enumerate(rows) if i not in late]
    known, grams = set(old_titles), defaultdict(set)
    letters = []
    for n, title in enumerate(old_titles):
        letters.append(set(zip(title, title[1:])))
        for gram in letters[-1]:
            grams[gram].add(n)
    reasons = {}
    for i in sorted(late):
        title = title_key(rows[i]["title"])
        mine = set(zip(title, title[1:]))
        if rows[i]["id"] in used:
            reasons[i] = "labeled before"
        elif title in known:
            reasons[i] = "same title"
        else:
            hits = Counter(n for gram in mine for n in grams.get(gram, ()))
            if any(2 * n / (len(mine) + len(letters[k])) >= SAME_TITLE for k, n in hits.items()):
                reasons[i] = "title variant"
    for (i, j), (p, _) in scored.items():
        if p >= CONTINUES and (i in late) != (j in late):
            reasons.setdefault(i if i in late else j, "continues an older story")
    return sorted(late - reasons.keys()), Counter(reasons.values())


def strata(rows, keep, before, after):
    """All pairs of the kept articles within HOURS, by what the two versions and the probability say."""
    import numpy as np
    if __package__:
        from . import events, pair_model
    else:
        import events, pair_model
    times = [moment(row["publishedAt"]).timestamp() / 3600 for row in rows]
    vectors = events.vectors(rows)
    archive, scored = pair_model.score_pairs(rows, vectors, times)
    keep = keep(scored) if callable(keep) else keep
    table = np.array([vectors[i] for i in keep])
    close = table @ table.T
    found = defaultdict(list)
    for x, i in enumerate(keep):
        for y in range(x):
            j = keep[y]
            if abs(times[i] - times[j]) > HOURS:
                continue
            a, b = rows[i]["id"], rows[j]["id"]
            old, new, p = before[a] == before[b], after[a] == after[b], scored.get((i, j))
            if old or new:
                name = "both" if old and new else "old only" if old else "new only"
            elif p:
                name = next(s for low, s in ((.5, "p>=0.5"), (.2, "p 0.2-0.5"), (.1, "p 0.1-0.2"), (.05, "p 0.05-0.1"), (-1, "p<0.05"))
                            if p[0] >= low)
            else:
                weight = sum(archive.idf[t] for t in sorted(archive.tokens[i] & archive.tokens[j]))
                name = "outside, shared words" if weight >= 8 else "outside, similar titles" if close[x, y] >= .86 else "outside, other"
            found[name].append((j, i, None if p is None else p[0]))
    return found


def used_ids():
    """Every article of any labeled pair file and any weekly round."""
    found = set()
    for path in sorted(Path("reports").glob("*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            if {"left", "right"} <= set(reader.fieldnames or ()):
                found.update(row[k] for row in reader for k in ("left", "right"))
    rounds = json.loads(Path("reports/weekly-rounds.json").read_bytes())["blind"]
    return found | {i for batch in rounds for pair in batch["pairs"] for i in pair["ids"]}


def draw(data, frozen, before, after, folder, seed="1"):
    """Write what the judge reads to blind.txt and everything else to key.json."""
    if __package__:
        from .build_site import is_trial
    else:
        from build_site import is_trial
    rows = sorted((a for a in data["articles"] if not is_trial(a)), key=lambda a: (a["publishedAt"], a["id"]))
    prepare(rows)
    counts = {}

    def keep(scored):
        left, counts["excluded"] = fresh(rows, frozen, scored, used_ids())
        counts["kept"] = len(left)
        return left
    found = strata(rows, keep, before, after)
    rng, drawn = random.Random(seed), []
    for name, wanted in QUOTAS.items():
        pool = sorted(found.get(name, ()), key=lambda pair: (rows[pair[0]]["id"], rows[pair[1]]["id"]))
        rng.shuffle(pool)
        drawn += [dict(left=rows[i]["id"], right=rows[j]["id"], stratum=name, pool=len(pool), probability="" if p is None else f"{p:.3f}",
                       before=int(before[rows[i]["id"]] == before[rows[j]["id"]]), after=int(after[rows[i]["id"]] == after[rows[j]["id"]]),
                       **{f"{side}_{field}": value for side, row in (("left", rows[i]), ("right", rows[j]))
                          for field, value in (("title", row["title"]), ("published", row["publishedAt"]), ("seen", seen(row)))})
                  for i, j, p in pool[:wanted]]
    rng.shuffle(drawn)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "key.json").write_text(json.dumps(drawn, ensure_ascii=False), encoding="utf8")

    def shown(raw):
        return moment(raw).astimezone(timezone(timedelta(hours=9))).strftime("%m-%d %H:%M")
    (folder / "blind.txt").write_text("\n".join(
        f"{n}. [{shown(p['left_published'])}] {p['left_title'][:110]} ¦ [{shown(p['right_published'])}] {p['right_title'][:110]}"
        for n, p in enumerate(drawn)), encoding="utf8")
    print("Collection", data["generatedAt"], "frozen", frozen, "kept", counts["kept"], "excluded", dict(counts["excluded"]))
    print("Strata", {name: f"{min(len(found[name]), QUOTAS[name])}/{len(found[name])}" for name in QUOTAS if found.get(name)})


FIELDS = ("left", "right", "same", "stratum", "pool", "before", "after", "probability", "left_title", "right_title",
          "left_published", "right_published", "left_seen", "right_seen")


def label(folder, target):
    """labels.txt holds one line `<number> <1, 0 or ?>` for every pair of blind.txt."""
    drawn = json.loads(Path(folder, "key.json").read_bytes())
    labels = dict(line.split()[:2] for line in Path(folder, "labels.txt").read_text(encoding="utf8").splitlines() if line.strip())
    if set(labels) != set(map(str, range(len(drawn)))) or not set(labels.values()) <= {"0", "1", "?"}:
        raise SystemExit("Every pair needs one label: 1, 0 or ?")
    with Path(target).open("w", encoding="utf8", newline="") as file:
        writer = csv.DictWriter(file, FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows({**{k: pair[k] for k in FIELDS if k != "same"}, "same": labels[str(n)]} for n, pair in enumerate(drawn))


def pack(source, sample, commit="-"):
    """Store the reduced collection beside the sample and record both."""
    raw = Path(source).read_bytes()
    data = json.loads(raw)
    name = Path(sample).stem + ".json.xz"
    small = reduce(data)
    digest = write(small, FOLDER / name)
    with open(sample, encoding="utf8", newline="") as file:
        missing = {row[k] for row in csv.DictReader(file) for k in ("left", "right")} - {row[0] for row in small["rows"]}
    if missing:
        raise SystemExit(f"{len(missing)} articles of the sample are not in this collection")
    known = json.loads(VERSIONS.read_text(encoding="utf8"))
    known.setdefault(Path(sample).name, {})["archive"] = dict(
        file=name, sha256=digest, rows=len(small["rows"]), collectedAt=data["generatedAt"], commit=commit,
        source=sha256(raw).hexdigest())
    VERSIONS.write_text(json.dumps(known, ensure_ascii=False, indent=1) + "\n", encoding="utf8", newline="\n")
    print(name, (FOLDER / name).stat().st_size, "bytes", len(small["rows"]), "rows")


def check(sample, column="after"):
    """Group the stored collection again. The prediction of the recorded version must come out."""
    known = json.loads(VERSIONS.read_text(encoding="utf8"))[Path(sample).name]
    data, digest = read(FOLDER / known["archive"]["file"])
    if digest != known["archive"]["sha256"]:
        raise SystemExit("The archive is not the recorded one")
    groups, digests = group(data)
    with open(sample, encoding="utf8", newline="") as file:
        rows = list(csv.DictReader(file))
    changed = [r for r in rows if (groups[r["left"]] == groups[r["right"]]) != (r[column] == "1")]
    print(f"{Path(sample).name}: {len(rows) - len(changed)}/{len(rows)} pairs as recorded in `{column}`, all {len(rows)} could be repeated, {digests}")
    for r in changed:
        print("  now", "linked" if r[column] == "0" else "apart ", "label", r["same"], r["left_title"][:60], "|", r["right_title"][:60])
    return groups, changed


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    command, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("", [])
    if command == "groups" and len(args) in (2, 3):
        if len(args) == 3:
            sys.path.insert(0, args[2])
        content = read(args[0])[0] if args[0].endswith(".xz") else json.loads(Path(args[0]).read_bytes())
        found, marks = group(content)
        Path(args[1]).write_text(json.dumps(found), encoding="utf8")
        print(len(found), "articles", len(set(found.values())), "groups", marks)
    elif command == "draw" and len(args) in (5, 6):
        content = read(args[0])[0] if args[0].endswith(".xz") else json.loads(Path(args[0]).read_bytes())
        draw(content, args[1], *(json.loads(Path(p).read_bytes()) for p in args[2:4]), *args[4:])
    elif command == "label" and len(args) == 2:
        label(*args)
    elif command == "pack" and len(args) in (2, 3):
        pack(*args)
    elif command == "check" and len(args) in (1, 2):
        check(*args)
    else:
        raise SystemExit(__doc__)
