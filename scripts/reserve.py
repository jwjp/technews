"""Keep fresh pairs for the weekly evaluation, before other work uses them up or they leave the archive.

Two reports with similar titles are what every training set and evaluation looks for first. On 2026-12-29 the archive
held 711 such pairs of four weeks, and 702 of them contained an article that had been labeled before. The archive also
keeps only the newest articles of a busy outlet, so a third of them is gone within a day. Every build therefore sets a
few new pairs aside. They are chosen by their titles alone, without vectors, probabilities or groups, and stay out of
every other sample: evaluation_archive.py draws none of them.

Only what an evaluation needs is kept: ids, times, titles, links and sources, no description. Each build also notes
whether the published groups join the two articles, as long as both exist. The weekly run reads that note only after
the judgment, and only if the model and the rules are still the same.

The branch `evaluation-queue` holds one commit, like the collected feeds. Losing it costs a week of candidates and
nothing that was measured.

  python scripts/reserve.py collect    after build_site.py --local
  python scripts/reserve.py fetch      before weekly_quality.py
"""
from collections import Counter
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import random
import sys

if __package__:
    from .blind_audit import candidates, copies, used
    from .build_site import is_trial
    from .checkpoint import fetch, git, publish
    from .data_paths import GROUPS, LOCAL_ARTICLES
    from .pair_model import version
    from .quality_history import known
else:
    from blind_audit import candidates, copies, used
    from build_site import is_trial
    from checkpoint import fetch, git, publish
    from data_paths import GROUPS, LOCAL_ARTICLES
    from pair_model import version
    from quality_history import known

BRANCH = "evaluation-queue"
FILE = "queue.json"
LOCAL = Path(".local/queue.json")
# The other ways to find pairs reach their targets from the archive.
BAND = "high"
# Eight builds a day. A round takes 24 pairs, and twice as many let it avoid a crowd from one outlet.
PER_BUILD, STOCK = 2, 72
FRESH_HOURS = 48
KEEP_DAYS = 14
# Of the pairs in store, at most this part may come from one outlet.
SHARE = .15


def checked(queue):
    for pair in queue["pairs"]:
        if not (len(pair["ids"]) == len(pair["inputs"]) == len(pair["urls"]) == len(pair["sources"]) == 2 and pair["band"] and pair["queued"]):
            raise ValueError("Damaged pair")
    return queue


def held(queue):
    return {i for pair in queue["pairs"] for i in pair["ids"]}


def refresh(queue, rows, groups, generated, taken, titles, mark):
    """The queue after one build. `groups` maps an article to its story, or is None after an incomplete build."""
    now, by_id = datetime.fromisoformat(generated), {x["id"]: x for x in rows}
    pairs = [dict(p) for p in queue["pairs"] if not taken & set(p["ids"])
             and now - datetime.fromisoformat(p["queued"]) <= timedelta(days=KEEP_DAYS)]
    # First the choice, then the look at the groups.
    if len(pairs) < STOCK:
        reserved = [title for p in pairs for _, title in p["inputs"]]
        # A second report of a stored headline would count one event twice.
        closed = taken | {i for p in pairs for i in p["ids"]}
        recent = [x for x in rows if now - datetime.fromisoformat(x["publishedAt"]) <= timedelta(hours=FRESH_HOURS)]
        closed |= copies(recent, titles | set(reserved))
        pool = candidates([x for x in recent if x["id"] not in closed], now - timedelta(hours=FRESH_HOURS))[BAND]
        random.Random(generated).shuffle(pool)
        outlets = Counter(s for p in pairs for side in p["sources"] for s in side)
        added = set()
        for a, b in pool:
            if len(added) == 2 * PER_BUILD:
                break
            mine = {s for i in (a, b) for s in by_id[i]["sourceIds"]}
            if added & {a, b} or any(outlets[s] >= max(2, SHARE * STOCK) for s in mine):
                continue
            added |= {a, b}
            outlets.update(mine)
            two = [by_id[a], by_id[b]]
            pairs.append(dict(ids=[a, b], band=BAND, queued=generated, inputs=[[x["publishedAt"], x["title"]] for x in two],
                              urls=[x["url"] for x in two], sources=[x["sourceIds"] for x in two]))
    if groups is not None:
        for p in pairs:
            if all(i in by_id for i in p["ids"]):
                stories = [groups.get(i, i) for i in p["ids"]]
                p["seen"] = dict(version=mark, at=generated, stories=stories)
    return dict(updatedAt=generated, pairs=pairs)


def usable(queue, present, mark):
    """Pairs that still have a prediction of the present model: from the archive, or noted before an article left it."""
    return [p for p in queue["pairs"] if present.issuperset(p["ids"]) or p.get("seen", {}).get("version") == mark]


def load():
    """The branch's queue and commit. No branch is an empty queue."""
    commit = fetch(BRANCH)
    if not commit:
        return dict(updatedAt=None, pairs=[]), ""
    return checked(json.loads(git("show", f"{commit}:{FILE}"))), commit


def text(queue):
    """One pair per line."""
    lines = ",\n".join(json.dumps(p, ensure_ascii=False, separators=(",", ":")) for p in queue["pairs"])
    return f'{{"updatedAt": {json.dumps(queue["updatedAt"])}, "pairs": [\n{lines}\n]}}\n'


def collect():
    data = json.loads(LOCAL_ARTICLES.read_bytes())
    groups = None
    if os.getenv("EVENT_VECTORS") == "1" and os.getenv("EVENT_SCORES") == "1":
        built = json.loads(GROUPS.read_bytes())
        if built["generatedAt"] != data["generatedAt"]:
            raise SystemExit("::error::The groups belong to another collection")
        groups = built["stories"]
    old, commit = load()
    taken, titles = used(known()["blind"])
    rows = [x for x in data["articles"] if not is_trial(x)]
    new = refresh(old, rows, groups, data["generatedAt"], taken, titles, version())
    blob = git("hash-object", "-w", "--stdin", data=text(new).encode()).decode().strip()
    publish(BRANCH, commit, {FILE: blob})
    before = held(old)
    print(f"Reserved for the weekly evaluation: {len(new['pairs'])} pairs, {sum(not before & set(p['ids']) for p in new['pairs'])} new")


if __name__ == "__main__":
    if sys.argv[1:] == ["collect"]:
        collect()
    elif sys.argv[1:] == ["fetch"]:
        LOCAL.parent.mkdir(parents=True, exist_ok=True)
        LOCAL.write_text(text(load()[0]), encoding="utf8")
    else:
        raise SystemExit(__doc__)
