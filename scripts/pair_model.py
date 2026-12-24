"""Independent title embedding search and supervised pair scoring."""
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re

if __package__:
    from .stories import tokens, parts, conflicts
else:
    from stories import tokens, parts, conflicts

MODEL = Path(__file__).with_name("pair-model.json")
SERIES = re.compile(r"^\s*\[(?:포토|사진|인사|부고|표|시황)|뉴스 종합|주요 일정|오늘의|시세\(|\s外\s*$")
MARKET = re.compile("코스피|코스닥|환율|나스닥|증시|시황")
NUMBER = re.compile(r"\d+(?:\.\d+)?(?:%|가구|명|곳|개월|대|억|조|km|달러|원|월|년)?")
BRACKETS = re.compile(r"^\[[^\]]+\]\s*")


def sketch(content):
    """Bottom-k phrase hashes for RSS full text and descriptions; discard raw text."""
    text = re.sub(r"[\W_]", "", content.casefold())[:1200]
    if len(text) < 70:
        return []
    hashes = {hashlib.blake2s(text[i:i+12].encode(), digest_size=6).hexdigest()
              for i in range(len(text)-11)}
    return sorted(hashes)[:24]


def details(text):
    t = BRACKETS.sub("", text.lower()).replace("포인트", "p").replace("kg모빌리티", "kgm")
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)
    words = tokens(t)
    stems = {s for s in re.findall(r"[가-힣]{3,}|[a-z]{3,}", t)}
    return words, stems, set(NUMBER.findall(t))


def features(left, right, sim, gap):
    a, b, n = left
    x, y, m = right
    return [sim, len(a & x)/max(1,len(a | x)), len(a & x)/max(1,min(len(a),len(x))),
            min(len(b & y),3), min(len(n & m),3), int(bool(n and m and not n & m)),
            math.log1p(gap)]


def train(rows, lookup):
    """L2-regularized logistic head. Only frozen, reviewed development pairs."""
    import numpy as np
    data, labels = [], []
    for row in rows:
        x, y = row["title1"], row["title2"]
        sim = float(lookup[x] @ lookup[y])
        data.append(features(details(x), details(y), sim, float(row["hours"])))
        labels.append(int(row["same"]))
    data = np.array(data)
    mean, sd = data.mean(axis=0), data.std(axis=0).clip(.01)
    X = np.column_stack([np.ones(len(data)), (data - mean) / sd])
    w = np.zeros(X.shape[1])
    penalty = np.diag([0]+[3]*(len(w)-1))
    # Training pairs were selected for unusually similar headings. Anchor
    # the semantic coefficient to a positive prior under that selection bias.
    prior = np.zeros_like(w)
    prior[1] = 1.5
    for _ in range(25):
        p = 1/(1+np.exp(-X@w))
        h = X.T @ (X * (p*(1-p))[:,None]) + penalty
        w -= np.linalg.solve(h, X.T@(p-labels)+penalty@(w-prior))
    return dict(n=len(data), weights=[float(w[0]-mean@(w[1:]/sd)), *(w[1:]/sd).tolist()])


def probability(weights, values):
    return 1/(1+math.exp(-weights[0]-sum(a*b for a,b in zip(weights[1:],values))))


def candidates(rows, vec, times):
    """Block nearest-neighbour retrieval. No shared word required."""
    if len(vec) < 2:
        return
    import numpy as np
    order = sorted(vec, key=lambda i: (times[i],rows[i]["id"]))
    vectors = np.stack([vec[i] for i in order])
    dates = np.array([times[i] for i in order])
    for start in range(0,len(order),96):
        end = min(len(order), start+96)
        first = int(np.searchsorted(dates,dates[start]-36))
        scores = vectors[start:end] @ vectors[first:end].T
        for offset, scores_i in enumerate(scores):
            pos = start+offset
            ids = np.flatnonzero(scores_i[:pos-first] >= .52)
            for r in ids[np.argsort(-scores_i[ids],kind="stable")[:12]]:
                if dates[pos]-dates[first+r] <= 36:
                    yield order[pos], order[first+r], float(scores_i[r])


def apply_model(rows, vec, times, summaries, signatures, sources, group):
    weights = json.loads(MODEL.read_bytes())["weights"]
    titles = [a["title"] for a in rows]
    info = [details(t) for t in titles]
    controls = {s["id"] for s in sources if s.get("type") not in ("economy","news")}
    prints = [set(x.get("contentSketch") or sketch(x.get("summary",""))) for x in rows]
    evidence = defaultdict(list)
    edges = {}
    for i, marks in enumerate(prints):
        for mark in marks:
            for j in evidence[mark][-32:]:
                if abs(times[i]-times[j]) <= 48:
                    edges[i,j] = 0
            evidence[mark].append(i)
    for i,j,sim in candidates(rows,vec,times):
        edges[max(i,j),min(i,j)] = sim
    links = []
    breaches = re.compile("유출|해킹|침해|탈취|털렸")
    generic = tokens("개인정보 시스템 유출 해킹 사건 정부 조사 보안 피해 고객 대응 개인정보보호위원회")
    for (i,j), sim in edges.items():
        if group[i] is group[j]:
            continue
        x,y = titles[i], titles[j]
        if SERIES.search(x) or SERIES.search(y) or parts(x)!=parts(y):
            continue
        gap = abs(times[i]-times[j])
        is_market = MARKET.search(x) or MARKET.search(y)
        if is_market and (gap > .5 or not info[i][2] & info[j][2] or
                          set(MARKET.findall(x))!=set(MARKET.findall(y))):
            continue
        if re.search("공모전|시상식|대상 수상|수상작", x+y) and gap > 1:
            continue
        if conflicts(x,y):
            continue
        same_source = bool(set(rows[i]["sourceIds"]) & set(rows[j]["sourceIds"]))
        f = features(info[i],info[j],sim,gap)
        score = probability(weights,f)
        common = len(prints[i] & prints[j])
        summary = float(summaries[i] @ summaries[j]) if i in summaries and j in summaries else None
        if summary is not None and summary < .25 and common < 5:
            continue
        verified = (common >= 6 and (sim>.42 or f[1]>.14)) or (
            summary is not None and summary >= .80 and sim >= .64 and f[1]>.10)
        if not verified:
            if breaches.search(x+y) and len((info[i][0] & info[j][0])-generic)<2 and not f[4]:
                continue
            if not f[4] and f[3] < 2 and f[1] < .23 and sim < .81:
                continue
            if score < (.95 if same_source else .80) or sim < .56 or f[5]:
                continue
            if f[1]<.14 and not (f[4] and f[3] or sim>.86):
                continue
        links.append((score+verified,i,j,verified))
    accepted = verified_count = 0
    for _,i,j,verified in sorted(links,reverse=True):
        left,right = group[i],group[j]
        if left is right:
            continue
        merged = left+right
        if max(times[k] for k in merged)-min(times[k] for k in merged)>48:
            continue
        if len({signatures[k] for k in merged if signatures[k]})>1:
            continue
        if any(conflicts(titles[u],titles[v]) or parts(titles[u])!=parts(titles[v])
               or set(rows[u]["sourceIds"]) & set(rows[v]["sourceIds"]) & controls
               or (u in vec and v in vec and float(vec[u] @ vec[v]) < (.42 if verified else .53))
               or (not verified and len(info[u][0] & info[v][0]) < 2)
               or (not verified and info[u][2] and info[v][2] and not info[u][2] & info[v][2])
               for u in left for v in right):
            continue
        for k in merged:
            group[k] = merged
        accepted += 1
        verified_count += verified
    print(f"Pair model: {len(edges)} candidates, {accepted} joins, {verified_count} content-supported")
    return group
