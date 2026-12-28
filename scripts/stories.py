"""Group articles that report the same news, using titles and available source evidence."""
from collections import Counter, defaultdict
from datetime import datetime
import math
import re

if __package__:
    from .precision import incompatible
else:
    from precision import incompatible

WINDOW_HOURS = 48
# A new article must closely match one member and resemble the story overall.
BEST_MATCH = 0.5
AVERAGE_MATCH = 0.4
# One publisher often reuses a headline template for unrelated items.
SAME_SOURCE_MATCH = 0.62

_BRACKETS = re.compile(r"\[[^\]]*\]|\([^)]*\)|【[^】]*】")
_PART = re.compile(r"(\d+)\s*(?:부|편|화|주차|탄|회차|일차|장)(?![가-힣])|(?:#|part\s*|ep\.?\s*|vol\.?\s*)(\d+)|(\d+/\d+)", re.I)
# Digests and photo captions mention many stories or none in particular.
_SKIP = re.compile(r"^\s*\[(?:포토|사진|인사|부고|카드뉴스|표)\]|\s外\s*$|뉴스 종합|^(?:ask|tell) hn", re.I)
_SUBJECT = re.compile(r"^\W*([^\s,]{2,20})(?:\s[^\s,]{1,12}){0,2},\s")
_IDENTIFIER = re.compile(r"\bCVE-\d{4}-\d+", re.I)
# These headlines repeat a form, so two alike ones still report different things.
SERIES = re.compile(r"^\s*\[(?:인사|부고|표|시황|신차공개|급등락주[^\]]*)\]|뉴스 종합|주요 일정|오늘의(?!집)|시세\(|신고가|\s外\s*$")
PHOTO = re.compile(r"\[(?:포토|사진)[^\]]*\]")
# A report on the reaction or the inquiry is a new event, not the event it follows.
STEPS = (re.compile(r"\[특징주\]"),
         re.compile(r"(?:조사|수사)[에를]?\s?(?:착수|중$|나서|나섰|확대)|합동조사|(?:검찰|경찰|당국).{0,12}(?:조사|수사)|압수수색"))
_MOVE = re.compile(r"급등|급락|폭등|폭락|강세|약세|상승|하락|[상하]한가|\d%")
# Market updates look alike every day, so only the same session may match.
_MARKET = re.compile(r"코스피|코스닥|증시|나스닥|환율|장중|마감|시황")
MARKET_WINDOW_HOURS = 10


def tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9.]{2,}|[가-힣]+", _BRACKETS.sub(" ", title.lower()))
    result = set()
    for word in words:
        if "가" <= word[0] <= "힣":
            # Character pairs tolerate particles and compound spacing.
            result.update(word[i:i + 2] for i in range(len(word) - 1))
        else:
            result.add(word.strip("."))
    return result - {""}


def parts(title: str) -> set[str]:
    return {next(filter(None, groups)) for groups in _PART.findall(title)}


def same_name(a: str, b: str) -> bool:
    """Recognize short forms such as 개보위 for 개인정보위원회, which keep some letters in order."""
    for x in re.split(r"[·∙ㆍ・&\-]", a.lower()):
        for y in re.split(r"[·∙ㆍ・&\-]", b.lower()):
            short, long = sorted((x, y), key=len)
            letters = iter(long)
            if len(short) >= 2 and short[0] == long[0] and all(letter in letters for letter in short):
                return True
    return False


def conflicts(a: str, b: str, *, subject: bool = True) -> bool:
    """Tell apart headlines that differ only in who did it, or in the date of a daily column."""
    if incompatible(a, b):
        return True
    left, right = (_SUBJECT.search(_BRACKETS.sub(" ", title)) for title in (a, b))
    if subject and left and right and left[1] not in b and right[1] not in a and not same_name(left[1], right[1]):
        return True
    for pattern in (r"[가-힣]{2,5}\d+구역", r"아우디|볼보|BMW|토요타|현대차|기아|벤츠|테슬라"):
        names = [set(re.findall(pattern, t)) for t in (a, b)]
        if all(names) and names[0].isdisjoint(names[1]):
            return True
    if "실손보험료" in a and "실손보험료" in b and any(re.search("줄일 방법|절약|절감법", t) for t in (a, b)):
        return a != b
    # An investor trade is distinct from an analyst revising a target price.
    if any(re.search("목표(?:주)?가|투자의견", x) and not re.search("목표(?:주)?가|투자의견", y)
           and re.search("초고수|순매[수도]|담고|던졌|사들였|%[↑↓]|(?:마감|장중|개장)", y) for x, y in ((a,b), (b,a))):
        return True
    grades = [set(re.findall(r"\d+등급", t)) for t in (a, b)]
    if all(grades) and grades[0].isdisjoint(grades[1]):
        return True
    # Opposite price moves and different reporting quarters are separate events.
    if _MARKET.search(a) and _MARKET.search(b):
        sessions = [set(re.findall("마감|장중|오후시황|오전시황|개장|출발", t.replace("거래 마쳐", "마감"))) for t in (a, b)]
        if all(sessions) and ("마감" in sessions[0]) != ("마감" in sessions[1]):
            return True
        moves = [set(re.findall(r"상승|하락|급등|급락|강세|약세", t)) for t in (a, b)]
        directions = [{word in {"상승", "급등", "강세"} for word in group} for group in moves]
        if all(directions) and directions[0].isdisjoint(directions[1]):
            return True
    quarters = [set(re.findall(r"[1-4]분기", t)) for t in (a, b)]
    if all(quarters) and quarters[0].isdisjoint(quarters[1]):
        return True
    numbers = [set(_IDENTIFIER.findall(title.upper())) for title in (a, b)]
    if all(numbers) and not numbers[0] & numbers[1]:
        return True
    return a != b and re.sub(r"\d+", "", a) == re.sub(r"\d+", "", b)


def comparable(a, b, *, sure=False):
    """Digests and numbered series repeat a headline without repeating the event.

    `sure` says that the pair model has little doubt. Then a caption may join the report, and so may a price
    report without the tag of the others. The reaction of a price still stays apart from the news behind it.
    """
    if sure and all(_MOVE.search(t) for t in (a, b)):
        a, b = (t.replace("[특징주]", "") for t in (a, b))
    if any(SERIES.search(t) or not sure and PHOTO.search(t) for t in (a, b)):
        return False
    if any(bool(step.search(a)) != bool(step.search(b)) for step in STEPS):
        return False
    return parts(a) == parts(b)


def group_stories(articles: list[dict], news_sources: set[str]) -> list[list[int]]:
    """Return lists of article positions, oldest first, for stories with two or more articles."""
    words = [tokens(item["title"]) for item in articles]
    counts = Counter(word for group in words for word in group)
    weight = {word: math.log(len(articles) / count) ** 2 for word, count in counts.items()}
    size = [math.sqrt(sum(weight[word] for word in group)) for group in words]
    sources = [set(item["sourceIds"]) for item in articles]
    series = [parts(item["title"]) for item in articles]
    hours = [datetime.fromisoformat(item["publishedAt"].replace("Z", "+00:00")).timestamp() / 3600 for item in articles]
    common = max(20, len(articles) * 0.05)

    def similarity(a: int, b: int) -> float:
        # sorted() keeps floating point sums identical between runs.
        shared = sum(weight[word] for word in sorted(words[a] & words[b]))
        return shared / (size[a] * size[b]) if shared else 0.0

    index: dict[str, list[int]] = defaultdict(list)
    story_of: dict[int, list[int]] = {}
    for current in sorted(range(len(articles)), key=lambda i: (hours[i], articles[i]["id"])):
        if len(words[current]) < 4 or _SKIP.search(articles[current]["title"]):
            continue
        overlap: Counter = Counter()
        for word in sorted(words[current]):
            if counts[word] > common:
                continue
            for other in index[word]:
                if hours[current] - hours[other] <= WINDOW_HOURS:
                    overlap[other] += weight[word]
            index[word].append(current)
        best, chosen = 0.0, None
        for other in overlap:
            if series[current] != series[other]:
                continue
            score = similarity(current, other)
            same_source = sources[current] & sources[other]
            if score < (SAME_SOURCE_MATCH if same_source else BEST_MATCH) or score <= best:
                continue
            story = story_of[other]
            titles = [articles[member]["title"] for member in (*story, current)]
            # Measure from the oldest report, or a chain of matches could outgrow the window.
            limit = MARKET_WINDOW_HOURS if any(map(_MARKET.search, titles)) else WINDOW_HOURS
            if hours[current] - hours[story[0]] > limit:
                continue
            # Two posts in one blog are never two reports of the same news.
            if any((sources[current] & sources[member]) - news_sources for member in story):
                continue
            if any(conflicts(titles[-1], title) or not comparable(titles[-1], title) for title in titles[:-1]):
                continue
            if sum(similarity(current, member) for member in story) / len(story) >= AVERAGE_MATCH:
                best, chosen = score, story
        if chosen is None:
            chosen = []
        chosen.append(current)
        story_of[current] = chosen
    unique = {id(story): story for story in story_of.values() if len(story) > 1}
    return list(unique.values())


def assign_stories(articles: list[dict], sources: list[dict], *, semantic=True, trace=None) -> None:
    """Mark members with the ID of the oldest article in their story."""
    # The result must not depend on the order in which the feeds were read.
    articles = sorted(articles, key=lambda item: (item["publishedAt"], item["id"]))
    for article in articles:
        article.pop("story", None)
        article.pop("stage", None)
    if not articles:
        return
    if __package__:
        from .events import enrich, vectors
    else:
        from events import enrich, vectors
    vec = vectors(articles) if semantic else {}
    news_sources = {source["id"] for source in sources if source.get("type") in {"news", "economy"}}
    # With vectors the pair model decides alone. It is more precise than word overlap.
    for story in [] if vec else group_stories(articles, news_sources):
        for position in story:
            articles[position]["story"] = articles[story[0]]["id"]
    # A syndicated blog headline may be too short to survive token filtering.
    by_title = {}
    for item in articles:
        if "story" in item or news_sources.intersection(item["sourceIds"]):
            continue
        title = re.sub(r"^\[[^\]]+\]\s*", "", item["title"]).strip()
        if len(title) < 10 or title.startswith(("제목 없음", "Untitled")):
            continue
        other, seen = by_title.setdefault((title, item["publishedAt"]), (item, set()))
        if seen.isdisjoint(item["sourceIds"]):
            seen.update(item["sourceIds"])
            if other is not item:
                item["story"] = other["story"] = other["id"]
    enrich(articles, sources, vec, semantic=semantic, trace=trace)
