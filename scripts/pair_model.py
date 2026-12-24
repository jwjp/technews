"""Find and score pairs of titles that may report one event, then join them into groups."""
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import re

if __package__:
    from .stories import tokens, comparable, conflicts
else:
    from stories import tokens, comparable, conflicts

MODEL = Path(__file__).with_name("pair-model.json")
MARKET = re.compile("코스피|코스닥|환율|나스닥|증시|시황")
WINDOW_HOURS = 72
NEIGHBOURS = 20
# A pair needs this probability to propose a join. All pairs of the joined group are then checked.
JOIN = 0.85
AVERAGE = 0.75
FLOOR = 0.15
FEATURES = ("adjusted", "cosine", "containment", "words", "numbers", "other_numbers", "gap", "same_source", "conflict")
_WORD = re.compile(r"[가-힣]{2,}|[a-z][a-z0-9.\-]+")
_BRACKETS = re.compile(r"\[[^\]]*\]|\([^)]*\)|【[^】]*】")


def sketch(content):
    """Bottom-k phrase hashes for RSS full text and descriptions; discard raw text."""
    text = re.sub(r"[\W_]", "", content.casefold())[:1200]
    if len(text) < 70:
        return []
    hashes = {hashlib.blake2s(text[i:i+12].encode(), digest_size=6).hexdigest()
              for i in range(len(text)-11)}
    return sorted(hashes)[:24]


class Archive:
    """Word rarity and crowding depend on all titles, so they are computed once per build."""

    def __init__(self, rows, times, vec):
        import numpy as np
        if __package__:
            from .events import normalize
        else:
            from events import normalize
        self.rows, self.times = rows, np.asarray(times, dtype=np.float64)
        text = [normalize(row["title"]) for row in rows]
        self.tokens = [tokens(t) for t in text]
        self.words = [set(_WORD.findall(_BRACKETS.sub(" ", t))) for t in text]
        self.numbers = [set(re.findall(r"\d+(?:\.\d+)?", t)) for t in text]
        counts = Counter(w for group in self.tokens for w in group)
        self.idf = {w: math.log(len(rows) / n) for w, n in counts.items()}
        # Sorted sums are identical whatever the hash seed is.
        self.mass = [sum(self.idf[w] for w in sorted(group)) for group in self.tokens]
        self.size = [math.sqrt(sum(self.idf[w] ** 2 for w in sorted(group))) for group in self.tokens]
        self.vectors = np.stack([vec[i] for i in range(len(rows))])
        self.crowd = np.empty(len(rows))
        self.near = {}
        for start in range(0, len(rows), 512):
            block = self.vectors[start:start+512] @ self.vectors.T
            apart = np.abs(self.times[start:start+512, None] - self.times[None])
            # Stock phrases are close to everything. Compare with titles from other days.
            distant = np.where(apart >= WINDOW_HOURS, block, -1.0)
            k = min(10, len(rows))
            self.crowd[start:start+512] = np.sort(distant, axis=1)[:, -k:].mean(axis=1)
            block[apart > WINDOW_HOURS] = -1
            for offset, scores in enumerate(block):
                scores[start + offset] = -1
                best = np.argsort(-scores, kind="stable")[:NEIGHBOURS]
                self.near[start + offset] = [int(j) for j in best if scores[j] > 0]

    def features(self, i, j):
        shared = sorted(self.tokens[i] & self.tokens[j])
        mass = sum(self.idf[w] for w in shared)
        square = sum(self.idf[w] ** 2 for w in shared)
        short, long = sorted((self.words[i], self.words[j]), key=lambda g: (len(g), sorted(g)))
        # Korean particles change word endings, so three leading letters are enough.
        heads = {w[:3] for w in long}
        matched = sum(w in long or len(w) >= 3 and w[:3] in heads for w in short)
        a, b = self.numbers[i], self.numbers[j]
        left, right = self.rows[i], self.rows[j]
        return (float(self.vectors[i] @ self.vectors[j]) - (self.crowd[i] + self.crowd[j]) / 2,
                square / max(1e-9, self.size[i] * self.size[j]),
                mass / max(1e-9, min(self.mass[i], self.mass[j])),
                matched / max(1, len(short)),
                min(3, sum(len(n) > 1 for n in a & b)),
                float(bool(a and b and not a & b)),
                math.log1p(abs(self.times[i] - self.times[j])),
                float(bool(set(left["sourceIds"]) & set(right["sourceIds"]))),
                float(conflicts(left["title"], right["title"])))


def probabilities(model, table):
    """Evaluate the boosted trees of scripts/train_pairs.py without its training library."""
    import numpy as np
    table = np.asarray(table, dtype=np.float64)
    total = np.full(len(table), model["base"])
    for tree in model["trees"]:
        node = np.zeros(len(table), dtype=int)
        feature, threshold, left, right, value = (np.array(column) for column in zip(*tree))
        for _ in range(model["depth"]):
            inner = feature[node] >= 0
            smaller = table[np.arange(len(table)), np.maximum(feature[node], 0)] <= threshold[node]
            node = np.where(inner, np.where(smaller, left[node], right[node]), node)
        total += value[node]
    return 1 / (1 + np.exp(-total))


def evidence_pairs(rows, times):
    """Pairs whose feeds carried the same phrases, with the number of phrases."""
    marks = [set(row.get("contentSketch") or sketch(row.get("summary", ""))) for row in rows]
    index, found = defaultdict(list), {}
    for i, group in enumerate(marks):
        for mark in sorted(group):
            for j in index[mark][-32:]:
                if abs(times[i] - times[j]) <= 48:
                    found[i, j] = len(group & marks[j])
            index[mark].append(i)
    return found


def score_pairs(rows, vec, times):
    """Return {(newer, older): (probability, same text)} for every candidate."""
    shared = {pair: n for pair, n in evidence_pairs(rows, times).items() if n >= 6}
    if len(rows) < 2 or len(vec) < len(rows):
        # Without vectors only copied text is convincing.
        words = [tokens(row["title"]) for row in rows]
        return None, {(i, j): (1.0, True) for i, j in shared
                      if len(words[i] & words[j]) > .14 * len(words[i] | words[j])}
    archive = Archive(rows, times, vec)
    pairs = sorted({(max(i, j), min(i, j)) for i, near in archive.near.items() for j in near} | shared.keys())
    values = probabilities(json.loads(MODEL.read_bytes()), [archive.features(i, j) for i, j in pairs])
    return archive, {pair: (float(p), pair in shared and p >= .3) for pair, p in zip(pairs, values)}


def apply_model(rows, vec, times, signatures, sources, group, trace=None):
    """Join groups along the most probable pairs. Rows must be in a fixed order."""
    controls = {s["id"] for s in sources if s.get("type") not in ("economy", "news")}
    titles = [row["title"] for row in rows]
    model = json.loads(MODEL.read_bytes())
    archive, scored = score_pairs(rows, vec, times)
    known = {pair: p for pair, (p, _) in scored.items()}

    def refuse(left, right, copied):
        """Return why two groups are different events, or an empty string."""
        merged = left + right
        if max(times[k] for k in merged) - min(times[k] for k in merged) > WINDOW_HOURS:
            return "window"
        if len({signatures[k] for k in merged if signatures[k]}) > 1:
            return "signature"
        cross = [(max(u, v), min(u, v)) for u in left for v in right]
        for u, v in cross:
            # Different openings only lower the probability. 오픈AI and OpenAI are one company.
            if conflicts(titles[u], titles[v], subject=False):
                return "conflict"
            if not comparable(titles[u], titles[v]):
                return "series"
            if set(rows[u]["sourceIds"]) & set(rows[v]["sourceIds"]) & controls:
                return "same blog"
            if MARKET.search(titles[u]) and MARKET.search(titles[v]) and abs(times[u] - times[v]) > 3:
                return "market session"
        if copied or archive is None:
            return ""
        missing = [pair for pair in cross if pair not in known]
        if missing:
            known.update(zip(missing, map(float, probabilities(model, [archive.features(*p) for p in missing]))))
        values = [known[pair] for pair in cross]
        # One bridge headline must not connect two events, so the whole groups have to agree.
        if sum(values) / len(values) < AVERAGE or min(values) < FLOOR:
            return "group"
        return ""

    joins = 0
    links = sorted(((-p, i, j, copied) for (i, j), (p, copied) in scored.items() if p >= JOIN or copied))
    for _, i, j, copied in links:
        left, right = group[i], group[j]
        if left is right:
            continue
        reason = refuse(left, right, copied)
        if trace is not None:
            trace[i, j] = reason or "joined"
        if reason:
            continue
        merged = left + right
        for k in merged:
            group[k] = merged
        joins += 1
    print(f"Pair model: {len(scored)} candidates, {len(links)} likely, {joins} joins")
    return group
