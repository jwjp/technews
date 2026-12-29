"""Keep fresh pairs for the weekly evaluation, before other work uses them up or they leave the archive.

Two reports with similar titles are what every training set and evaluation looks for first. On 2026-12-29 the archive
held 711 such pairs of four weeks, and 702 of them contained an article that had been labeled before. The archive also
keeps only the newest articles of a busy outlet, so a third of them is gone within a day. Pairs
that only the descriptions or a few rare words reveal ran short as well. Every build therefore sets a few new pairs of
each kind aside, spread over the days of the week. They are found by blind_audit.candidates, from titles and fingerprints
of descriptions, without vectors, probabilities or groups, and stay out of every other sample: evaluation_archive.py
draws none of them.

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
import math
import os
from pathlib import Path
import random
import sys

if __package__:
    from .blind_audit import BAND_NAMES, BANDS, ONE_EVENT, candidates, copies, korea, used
    from .build_site import is_trial
    from .checkpoint import fetch, git, publish
    from .data_paths import GROUPS, LOCAL_ARTICLES
    from .pair_model import version
    from .quality_history import known
else:
    from blind_audit import BAND_NAMES, BANDS, ONE_EVENT, candidates, copies, korea, used
    from build_site import is_trial
    from checkpoint import fetch, git, publish
    from data_paths import GROUPS, LOCAL_ARTICLES
    from pair_model import version
    from quality_history import known

BRANCH = "evaluation-queue"
FILE = "queue.json"
LOCAL = Path(".local/queue.json")
# How many pairs a Korean day may add. A round takes 24, 12, 12 and 24, and pairs of every day of the week should be
# there to choose from. On working days the feeds bring 50 to 100 new pairs of each kind. `low` never runs short.
PER_DAY = {"high": 7, "body": 4, "words": 4, "mid": 5}
# Eight builds a day. No build takes more than this part of a day, or the morning would fill it.
PART = 1 / 3
FRESH_HOURS = 48
KEEP_DAYS = 14
# Of the pairs in store for one band, at most this part may come from one outlet.
SHARE = .15
# Notes about every build, for the trend in the weekly summary.
LOG_DAYS = 14


def checked(queue):
    for pair in queue["pairs"]:
        if not (len(pair["ids"]) == len(pair["inputs"]) == len(pair["urls"]) == len(pair["sources"]) == 2 and pair["band"] and pair["queued"]):
            raise ValueError("Damaged pair")
    return queue


def held(queue):
    return {i for pair in queue["pairs"] for i in pair["ids"]}


def refresh(queue, rows, groups, generated, taken, titles, mark):
    """The queue after one build. `groups` maps an article to its story, or is None after an incomplete build."""
    now, by_id, today = datetime.fromisoformat(generated), {x["id"]: x for x in rows}, korea(generated)[:10]
    pairs, dropped = [], Counter()
    for p in queue["pairs"]:
        if set(taken) & set(p["ids"]):
            dropped["used"] += 1
        elif now - datetime.fromisoformat(p["queued"]) > timedelta(days=KEEP_DAYS):
            dropped["old"] += 1
        else:
            pairs.append(dict(p))
    # First the choice, then the look at the groups.
    recent = [x for x in rows if now - datetime.fromisoformat(x["publishedAt"]) <= timedelta(hours=FRESH_HOURS)]
    # A second report of a stored event would count this event twice.
    closed = set(taken) | held(dict(pairs=pairs)) | copies(recent, titles)
    closed |= copies(recent, {title for p in pairs for _, title in p["inputs"]}, ONE_EVENT)
    pools = candidates([x for x in recent if x["id"] not in closed], now - timedelta(hours=FRESH_HOURS))
    rng, fresh, new, chosen = random.Random(generated), {}, Counter(), []
    for band, day in PER_DAY.items():
        pool = pools[band]
        fresh[band] = len(pool)
        rng.shuffle(pool)
        stored = [p for p in pairs if p["band"] == band]
        outlets = Counter(s for p in stored for s in {s for side in p["sources"] for s in side})
        room = min(math.ceil(day * PART), day - sum(korea(p["queued"])[:10] == today for p in stored))
        most = max(2, math.ceil(SHARE * day * 7))
        for a, b in pool:
            if new[band] >= room:
                break
            mine = {s for i in (a, b) for s in by_id[i]["sourceIds"]}
            two = [by_id[a], by_id[b]]
            if {a, b} & closed or any(outlets[s] >= most for s in mine) or copies(two, chosen, ONE_EVENT):
                continue
            closed |= {a, b}
            chosen += [x["title"] for x in two]
            outlets.update(mine)
            new[band] += 1
            pairs.append(dict(ids=[a, b], band=band, queued=generated, inputs=[[x["publishedAt"], x["title"]] for x in two],
                              urls=[x["url"] for x in two], sources=[x["sourceIds"] for x in two]))
    if groups is not None:
        for p in pairs:
            if all(i in by_id for i in p["ids"]):
                stories = [groups.get(i, i) for i in p["ids"]]
                p["seen"] = dict(version=mark, at=generated, stories=stories)
    log = [e for e in queue.get("log", ()) if now - datetime.fromisoformat(e["at"]) <= timedelta(days=LOG_DAYS)]
    log.append(dict(at=generated, fresh=fresh, added=dict(new), dropped=dict(dropped),
                    gone=sum(not by_id.keys() >= set(p["ids"]) for p in pairs)))
    return dict(updatedAt=generated, log=log, pairs=pairs)


def report(queue):
    """The trend of the last two weeks and whether the next round can be filled."""
    log = queue.get("log") or []
    if not log:
        return
    first, last = (datetime.fromisoformat(log[k]["at"]) for k in (0, -1))
    days = max(1, (last - first).total_seconds() / 86400)
    print(f"\n### 대기열 추이 · 최근 {days:.1f}일, 빌드 {len(log)}번\n")
    print("| 찾은 방법 | 보관 | 한 회차 목표 | 하루 평균 추가 | 하루 한도 | 빌드마다 쓸 수 있던 새 후보(중앙값) | 다음 회차까지 7일 예상 |\n|---|---:|---:|---:|---:|---:|---:|")
    for band, limit in PER_DAY.items():
        stock = sum(p["band"] == band for p in queue["pairs"])
        rate = sum(e["added"].get(band, 0) for e in log) / days
        middle = sorted(e["fresh"].get(band, 0) for e in log)[len(log) // 2]
        print(f"| {BAND_NAMES[band]} (`{band}`) | {stock} | {BANDS[band]} | {rate:.1f} | {limit} | {middle} | {stock + min(rate, limit) * 7:.0f} |")
    lost = Counter()
    for e in log:
        lost.update(e["dropped"])
    print(f"\n평가에 써서 뺀 쌍 {lost['used']}, {KEEP_DAYS}일이 지나 뺀 쌍 {lost['old']}. 보관 중인 쌍 가운데 {log[-1]['gone']}쌍은 기사가 보관본에서 빠졌지만 여기 남아 있습니다.")
    outlets = Counter(s for p in queue["pairs"] for s in {s for side in p["sources"] for s in side})
    if outlets:
        print("가장 많은 출처: " + ", ".join(f"{name} {n}/{len(queue['pairs'])}쌍" for name, n in outlets.most_common(3)))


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
    log = ",\n".join(json.dumps(e, separators=(",", ":")) for e in queue.get("log", ()))
    return f'{{"updatedAt": {json.dumps(queue["updatedAt"])}, "log": [\n{log}\n], "pairs": [\n{lines}\n]}}\n'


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
