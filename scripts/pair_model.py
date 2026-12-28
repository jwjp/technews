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
JOIN = 0.75
AVERAGE = 0.7
FLOOR = 0.15
# The first stage sees the titles separately. It is cheap enough for every candidate.
FEATURES = ("adjusted", "cosine", "containment", "words", "numbers", "other_numbers", "gap", "same_source", "conflict")
# The second stage judges what the first one did not rule out, with a model that reads both titles together.
DETAILS = ("margin", "shared_rarity", "editorial", "other_amounts", "outlook", "market", "session", "money", "money_diff",
           "dice", "quoted", "percent", "percent_diff", "support", "common", "reranker")
SECOND_LOOK = 0.1
# A third report that resembles both titles at least this much supports the pair.
SUPPORT = 0.2
# Market reports from different hours and photo captions often look alike, so they need more evidence.
STRONG = 0.9
# Two publishers whose descriptions share a phrase write from one source, so a middling pair of titles is enough.
# Of 56 reviewed pairs with a shared phrase 54 were one event. Blogs repeat phrases between parts of a series,
# and a visit to a show flat or a product test quotes the announcement without being a report of it.
SAME_WORDS = 0.5
SAME_WORDS_VALUE = 0.8
_VISIT = re.compile(r"가보니|가봤|써보니|써봤|타보니|타봤|\[(?:현장|르포|체험|리뷰|집스포)[^\]]*\]")
_WORD = re.compile(r"[가-힣]{2,}|[a-z][a-z0-9.\-]+")
# Amounts with their unit, so that 5,300선 and 5,400선 differ but 3곳 and 5% do not.
_AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(%|억|만명|만원|만|명|원|선|가구|개국|개|대|일|달러|배|곳|층|호|년|월|분기|단계|위|회|건|종|차)")
# Columns, serials, interviews and explainers return to a subject without reporting an event.
_EDITORIAL = re.compile(
    r"\[[^\]]*(?:칼럼|사설|기고|인터뷰|기획|분석|심층|르포|전망|리포트|다시|기자|데스크|[①-⑨]|스페셜|리뷰|해설|Q&A|줌인|이슈|포커스|"
    r"돋보기|톡톡|人|시선|시론|논단|\d+[^\]]*[회편부])[^\]]*\]|[①-⑨]|\?\s*$|이유는|배경은|왜\s|어떻게|비결|속내|관전 ?포인트|총정리|"
    r"살펴보니|따져보니|뜯어보니", re.I)
_OUTLOOK = re.compile(r"전망|내다|예상|예측|관측|오를 것|내릴 것|뛴다|강세 계속|가능성")
_MARKET_REPORT = re.compile("코스피|코스닥|환율|나스닥|증시|시황|비트코인|다우")
# One spelling per organisation. Only the comparison of letters uses it, so a wrong pair cannot join by name alone.
_NAMES = [("한국투자증권", "한투"), ("한투증권", "한투"), ("NH투자증권", "NH투자"), ("삼성전자", "삼전"), ("SK하이닉스", "하닉"),
          ("SK하닉", "하닉"), ("하이닉스", "하닉"), ("현대자동차", "현대차"), ("미국", "美"), ("한국", "韓"), ("중국", "中"), ("일본", "日"),
          ("국토교통부", "국토부"), ("중소벤처기업부", "중기부"), ("한국은행", "한은"), ("금융위원회", "금융위"),
          ("금융감독원", "금감원"), ("공정거래위원회", "공정위"), ("한국토지주택공사", "LH"), ("마이크로소프트", "MS"),
          ("오픈AI", "OpenAI"), ("엔비디아", "NVIDIA"), ("앤스로픽", "앤트로픽"), ("Anthropic", "앤트로픽"),
          ("영업이익", "영업익"), ("이재명 대통령", "李대통령")]
_NUMBER = r"(\d+(?:\.\d+)?)"
_MONEY = re.compile(_NUMBER + r"조\s*(?:" + _NUMBER + r"\s*억)?|" + _NUMBER + "억")
_PERCENT = re.compile(_NUMBER + r"\s*%")
_QUOTED = re.compile("[‘'“\"]([^’'”\"]{2,20})[’'”\"]")
_BRACKETS = re.compile(r"\[[^\]]*\]|\([^)]*\)|【[^】]*】")


def sketch(content):
    """Bottom-k phrase hashes for RSS full text and descriptions; discard raw text."""
    text = re.sub(r"[\W_]", "", content.casefold())[:1200]
    if len(text) < 70:
        return []
    hashes = {hashlib.blake2s(text[i:i+12].encode(), digest_size=6).hexdigest()
              for i in range(len(text)-11)}
    return sorted(hashes)[:24]


def session(title, hour):
    """Part of the Korean trading day a market report is about: 0 before, 1 during, 2 after."""
    if re.search("마감|거래 마쳐|종가", title):
        return 2
    if re.search("장중|장 ?초반|개장|출발|오전시황|오후시황|선 돌파|사이드카", title):
        return 1
    clock = (hour + 9) % 24
    return 0 if clock < 9 else 1 if clock < 15.5 else 2


def spell(title):
    """The title with one form for each organisation and no digit grouping."""
    for long, short in _NAMES:
        title = title.replace(long, short)
    return re.sub(r"(?<=\d),(?=\d{3})", "", title)


def money(title):
    """Amounts in units of 억, so that 6.4조 and 6조4000억 agree."""
    title = re.sub(r"(\d)천(?=[억만])", r"\g<1>000", spell(title))
    title = re.sub(r"(\d)백(?=[억만])", r"\g<1>00", title)
    return [float(m[1]) * 10000 + float(m[2] or 0) if m[1] else float(m[3]) for m in _MONEY.finditer(title)]


def letters(text):
    return re.sub(r"\W", "", spell(text).lower())


def wording(a, b):
    """What two titles say in the same words, whatever the spelling of names and amounts."""
    x, y = money(a), money(b)
    gap = min((abs(p - q) / max(p, q, 1e-9) for p in x for q in y), default=None)
    grams = []
    for title in (a, b):
        text = letters(re.sub(r"\[[^\]]*\]", "", title))
        grams.append(set(zip(text, text[1:])))
    quoted = any(letters(name) in letters(other) for title, other in ((a, b), (b, a)) for name in _QUOTED.findall(title))
    p, q = (set(_PERCENT.findall(title)) for title in (a, b))
    return (float(gap is not None and gap <= .03), float(gap is not None and gap > .15),
            2 * len(grams[0] & grams[1]) / max(1, len(grams[0]) + len(grams[1])), float(quoted),
            float(len(p & q)), float(bool(p and q and not p & q)))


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
        self.amounts = []
        for t in text:
            found = defaultdict(set)
            for value, unit in _AMOUNT.findall(t):
                found[unit].add(value)
            self.amounts.append(found)
        self.editorial = [bool(_EDITORIAL.search(row["title"])) for row in rows]
        self.outlook = [bool(_OUTLOOK.search(row["title"])) for row in rows]
        self.market = [bool(_MARKET_REPORT.search(row["title"])) for row in rows]
        self.session = [session(row["title"], hour) for row, hour in zip(rows, times)]
        self.crowd = np.empty(len(rows))
        self.nearby = np.zeros(len(rows))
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
                best = [int(j) for j in best if scores[j] > 0]
                self.near[start + offset] = best
                # How close the other reports of these days are, without the closest one.
                if len(best) > 1:
                    self.nearby[start + offset] = scores[best[1:9]].mean()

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

    def details(self, i, j):
        """Second-stage features except the support of other reports and the reranker score."""
        rarity = sorted((self.idf[w] for w in self.tokens[i] & self.tokens[j]), reverse=True)
        a, b = self.amounts[i], self.amounts[j]
        both = self.market[i] and self.market[j]
        return (float(self.vectors[i] @ self.vectors[j]) - (self.nearby[i] + self.nearby[j]) / 2,
                rarity[2] if len(rarity) > 2 else 0.0,
                float(self.editorial[i] + self.editorial[j]),
                float(sum(not a[unit] & b[unit] for unit in a.keys() & b.keys())),
                float(self.outlook[i] != self.outlook[j]),
                float(both),
                float(both and self.session[i] != self.session[j]),
                *wording(self.rows[i]["title"], self.rows[j]["title"]))


def supporters(pairs, values):
    """Return a function that says how well third reports connect two articles.

    Publishers word one event differently, but a third headline often resembles both.
    """
    near = defaultdict(dict)
    for (i, j), p in zip(pairs, values):
        if p >= SUPPORT:
            near[i][j] = near[j][i] = float(p)

    def support(i, j):
        shared = [min(near[i][k], near[j][k]) for k in near[i].keys() & near[j].keys()] if i in near and j in near else []
        return max(shared, default=0.0), float(len(shared))
    return support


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


def load_scores():
    """Reranker scores of scripts/rerank.py, or none."""
    try:
        if __package__:
            from .rerank import load
        else:
            from rerank import load
        return load()
    except Exception as exc:
        print("::warning::No reranker scores:", type(exc).__name__)
        return {}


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


def pair_key(a, b):
    return tuple(sorted((a["title"], b["title"])))


def first_stage(rows, vec, times, shared=()):
    """Return the archive, the candidates, their features and first probabilities."""
    archive = Archive(rows, times, vec)
    pairs = sorted({(max(i, j), min(i, j)) for i, near in archive.near.items() for j in near} | set(shared))
    table = [archive.features(i, j) for i, j in pairs]
    return archive, pairs, table, probabilities(json.loads(MODEL.read_bytes())["first"], table)


def score_pairs(rows, vec, times, scores=None, blogs=frozenset()):
    """Return {(newer, older): (probability, same text)} for every candidate.

    `scores` maps pair_key to the reranker score. When some are missing the first stage decides alone.
    `blogs` names the sources that are not news publishers.
    """
    phrases = evidence_pairs(rows, times)
    shared = {pair: n for pair, n in phrases.items() if n >= 6}
    if len(rows) < 2 or len(vec) < len(rows):
        # Without vectors only copied text is convincing.
        words = [tokens(row["title"]) for row in rows]
        return None, {(i, j): (1.0, True) for i, j in shared
                      if len(words[i] & words[j]) > .14 * len(words[i] | words[j])}
    archive, pairs, table, values = first_stage(rows, vec, times, shared)
    if scores is None:
        scores = load_scores()
    unsure = [n for n, p in enumerate(values) if p >= SECOND_LOOK]
    found = [scores.get(pair_key(rows[pairs[n][0]], rows[pairs[n][1]])) for n in unsure]
    if unsure and None not in found:
        support = supporters(pairs, values)
        second = probabilities(json.loads(MODEL.read_bytes())["second"], [
            (*table[n], *archive.details(*pairs[n]), *support(*pairs[n]), score) for n, score in zip(unsure, found)])
        for n, p in zip(unsure, second):
            values[n] = p
    elif unsure:
        # A partial set would group the same titles differently from one run to the next.
        print(f"::warning::Using the first stage alone: {found.count(None)} of {len(unsure)} pairs have no reranker score")
    for n, pair in enumerate(pairs):
        if SAME_WORDS <= values[n] < SAME_WORDS_VALUE and pair in phrases:
            left, right = (rows[k] for k in pair)
            if not blogs & {*left["sourceIds"], *right["sourceIds"]} and (
                    bool(_VISIT.search(left["title"])) == bool(_VISIT.search(right["title"]))):
                values[n] = SAME_WORDS_VALUE
    return archive, {pair: (float(p), pair in shared and p >= .3) for pair, p in zip(pairs, values)}


def apply_model(rows, vec, times, signatures, sources, group, trace=None):
    """Join groups along the most probable pairs. Rows must be in a fixed order."""
    controls = {s["id"] for s in sources if s.get("type") not in ("economy", "news")}
    titles = [row["title"] for row in rows]
    model = json.loads(MODEL.read_bytes())["first"]
    archive, scored = score_pairs(rows, vec, times, blogs=controls)
    known = {pair: p for pair, (p, _) in scored.items()}

    def refuse(left, right, copied):
        """Return why two groups are different events, or an empty string."""
        merged = left + right
        if max(times[k] for k in merged) - min(times[k] for k in merged) > WINDOW_HOURS:
            return "window"
        # The named events of events.py only decide without this model, which knows them better.
        if archive is None and len({signatures[k] for k in merged if signatures[k]}) > 1:
            return "signature"
        cross = [(max(u, v), min(u, v)) for u in left for v in right]
        for u, v in cross:
            # Different openings only lower the probability. 오픈AI and OpenAI are one company.
            if conflicts(titles[u], titles[v], subject=False):
                return "conflict"
            if not comparable(titles[u], titles[v], sure=known.get((u, v), 0) >= STRONG):
                return "series"
            # One blog rarely reports an event twice, but it may post a translation of its own article.
            if set(rows[u]["sourceIds"]) & set(rows[v]["sourceIds"]) & controls and known.get((u, v), 0) < JOIN:
                return "same blog"
            if (MARKET.search(titles[u]) and MARKET.search(titles[v]) and abs(times[u] - times[v]) > 3
                    and known.get((u, v), 0) < STRONG):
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
