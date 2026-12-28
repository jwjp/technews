"""Rank the news of the last week by how widely and how seriously it was covered."""
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
import math
import re

if __package__:
    from .classification import SECTIONS, detect
    from .news_value import reader
    from .stories import conflicts, tokens, incompatible
else:
    from classification import SECTIONS, detect
    from news_value import reader
    from stories import conflicts, tokens, incompatible

DAYS = 7
# The reader hides sources and shorter periods on its own, so it gets some spare stories.
PER_SECTION = 60
SHOWN_ARTICLES = 6
# Reports of one event a few days apart join; looser matches only count as follow-ups.
SAME_EVENT = 0.42
# Headlines from the same hours that quote the same figure may differ more.
SAME_HOURS_EVENT = 0.27
SAME_HOURS = 6
FOLLOW_UP = 0.30
FOLLOW_UP_HOURS = 72
# An issue without matching headlines needs reports from this many publishers.
ISSUE_OUTLETS = 3
# They share fewer words, so the headlines themselves must say that something is at stake.
ISSUE_IMPORTANCE = 0.7
# One shared word such as 디스플레이 is not an issue. The headlines must also be about the same thing.
ISSUE_CLOSENESS = 0.88
MIN_SCORE = 1.0
# From here on a story is an announcement or a daily market report, not news.
ROUTINE = 0.5
# Where the words say so as well, less is enough.
ROUTINE_WITH_WORDS = 0.3
ROUTINE_COST = 1.5
# Headlines this alike were copied from one press release and count as one report.
COPIED = 0.7
REPORT_VALUE = 0.7
OUTLET_VALUE = 0.3
FOLLOW_UP_VALUE = 0.4
# An older story loses this much a day.
DAILY_COST = 0.2
# A topic that fills the list pushes everything else out.
SAME_TOPIC_COST = 0.75
# Two sides of one matter should not follow each other.
RELATED = 0.2
RELATED_COST = 1.0
# Stories whose headlines mean nearly the same are parts of one event that were not joined.
SAME_MATTER = 0.925
# With shared words too, a slightly lower closeness is enough.
SAME_WORDS_MATTER = 0.9
SAME_MATTER_COST = 2.0

# Several publishers printing one announcement does not make it news.
_ANNOUNCEMENT = re.compile(
    r"건강검진 지원|검진 지원|ELS.{0,12}출시|보안 트렌드 발표|시장 공략|경품|증정|선착순|사은품|체험단|기념행사|특가전|기부|기탁|성금|장학|봉사|취약계층|쪽방촌|나눔|후원|김장|시상|수상|표창|공로상|유공|어워[드즈]|올해의|대상에|최우수|최고 등급|"
    r"인증 ?(?:획득|취득|받)|인증(?=$|[….,])|가족친화|MOU|업무협약|맞손|손잡|협약|협력(?=$|[….,⋯])|캠페인|이벤트|모집|프로모션|"
    r"할인|경품|계약 (?:개시|진행)|선착순|분양|견본주택|청약|팝업|전시회?|개최|참가|성료|등재|선정|교육 (?:실시|진행)|"
    r"안전점검|현장 ?점검|간담회|취임|선임|임명|발탁|대표에|별세|부고|인사(?=$|[….,])|(?<!정부)(?<!정부 )조직 ?개편(?!안|법|.*감원)|확인서 (?:획득|취득)|신규 상장|분배금|무상증자|CMA|시제품|"
    r"에디션|사전 ?예약|체험|특강|세미나|콘퍼런스|컨퍼런스|포럼|워크숍|무재해|참여(?=$|[….,])|무료 공개|오픈소스 공개|수주(?!전)|지원 ?(?:나서|동참)|비대면 제공", re.I)
# Prices move every day, and every publisher writes a report about it.
_DAILY = re.compile(
    r"특징주|시황|핫스탁|순매[수도]|팔자|사자|장중|장 ?초반|급등주|목표 ?주?가|마감|[상하]한가|"
    r"(?:코스피|코스닥|증시|나스닥|다우|환율|닛케이|비트코인|국제유가|삼전|하닉).*(?:상승|하락|약세|강세|반등|급등|급락|보합|출발|[↑↓]|\d선)")
# Notices and captions share words with the news but do not report it.
_NOT_A_REPORT = re.compile(r"^\s*\[(?:포토|사진|인사|부고|카드뉴스|표)\]")
_TECHNOLOGY = {"AI", "반도체·기기", "로봇·자동화", "자동차", "보안"}
_MARKET = re.compile(r"[가-힣]주(?![가-힣])|ETF|물가|EDCF|레버리지|주가|주식|자사주|증시|지분|인수|대출|금융지원|펀드|공급망|단지|주택|재건축")
_WEIGHTS = [(re.compile(pattern, re.I), weight) for pattern, weight in [
    # Decisions and rules that change what people may do or pay.
    (r"정부|대통령|국회|법안|특별법|개정|규제|공정위|금융위|금감원|국토부|산업부|과기정통부|국세청|대법|EU|백악관|의회", 1.0),
    (r"의무화|시행|폐지|연장|금지|허용|도입|인상|인하|개편|지정|승인|통과|확정", 0.6),
    (r"기준금리|금리|물가|관세|수출 ?통제|수출 ?규제|한은|한국은행|연준|부채|성장률|세제|전기요금|전기료|연금|정년", 1.0),
    # Incidents.
    (r"해킹|유출|침해|랜섬웨어|취약점|장애|중단|붕괴|화재|파산|법정관리|파업|제재|과징금|리콜|소송|조사|담합|철수|포기", 1.3),
    # Size and reach.
    (r"\d+(?:\.\d+)?조|\d{3}억 ?달러|역대 ?(?:최대|최고|최저)|세계 최초|사상 (?:첫|최대)|전국|국민", 0.7),
    (r"오픈AI|앤트로픽|구글|엔비디아|애플|메타|테슬라|삼성전자|하이닉스|SK하닉|현대차|네이버|카카오|TSMC|MS(?![a-z])", 0.6),
    (r"로또|복권 당첨", -1.5),
    (r"출시|공개|선보|첫선|신차", -0.5),
    # Companies presenting themselves.
    (r"시연|CES ?(?:20)?\d\d|트렌드 발표|접근성|합류|협의체.{0,3} 참여|가입 ?지원|수출 탄력|레이싱", -1.5),
]]


def moment(raw):
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp() / 3600


def importance(titles):
    """Average the cues over all headlines, so one loud headline cannot lift a story."""
    return sum(weight for title in titles for pattern, weight in _WEIGHTS if pattern.search(title)) / len(titles)


def routine(titles):
    marked = sum(bool(_ANNOUNCEMENT.search(title) or _DAILY.search(title)) for title in titles)
    return marked * 2 >= len(titles)


def wordings(titles):
    """How many reports were written on their own rather than copied from one release."""
    kept = []
    for title in sorted(re.sub(r"\W", "", title.casefold()) for title in titles):
        if all(SequenceMatcher(None, title, other, autojunk=False).ratio() < COPIED for other in kept):
            kept.append(title)
    return len(kept)


def publisher(source):
    return (source.get("name") or source["id"]).split(" · ")[0]


def rank(articles, sources):
    """Return stories from the last week, the most important first, with their section and topic."""
    by_id = {source["id"]: source for source in sources}
    kinds = {sid: source.get("type") for sid, source in by_id.items()}
    news = [item for item in articles if any(kinds[sid] in {"news", "economy"} for sid in item["sourceIds"])]
    if not news:
        return []
    end = max(moment(item["publishedAt"]) for item in news)
    news = sorted((item for item in news if end - moment(item["publishedAt"]) <= DAYS * 24
                   and not _NOT_A_REPORT.search(item["title"])),
                  key=lambda item: (item["publishedAt"], item["id"]))
    words = [tokens(item["title"]) for item in news]
    figures = [set(re.findall(r"\d+", item["title"])) for item in news]
    hours = [moment(item["publishedAt"]) for item in news]
    outlets = [{publisher(by_id[sid]) for sid in item["sourceIds"]} for item in news]
    values = reader([item["title"] for item in news])

    def chance(group):
        """The probability that a group is routine. Prices are plain from the words alone."""
        titles = [news[member]["title"] for member in group]
        if values is None:
            return float(routine(titles))
        if sum(bool(_DAILY.search(title)) for title in titles) * 2 >= len(titles):
            return 1.0
        found = values.routine(group)
        return max(found, ROUTINE) if found >= ROUTINE_WITH_WORDS and routine(titles) else found

    alone = [chance([position]) >= ROUTINE for position in range(len(news))]
    counts = Counter(word for group in words for word in group)
    weight = {word: math.log(len(news) / count) ** 2 for word, count in counts.items()}

    def similarity(a, b):
        shared = sum(a[word] * b[word] for word in sorted(a.keys() & b.keys()))
        return shared / math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values())) if shared else 0.0

    def vector(members):
        total = Counter(word for member in members for word in words[member])
        # Square roots because the product of two entries should give the squared weight once.
        return {word: math.sqrt(weight[word]) * count / len(members) for word, count in sorted(total.items())}

    groups = defaultdict(list)
    for position, item in enumerate(news):
        if "story" in item:
            groups[item["story"]].append(position)
    groups = [group for group in groups.values() if chance(group) < ROUTINE]
    # Stories are cut after 48 hours. Join the parts that still describe one event.
    joined = []

    def same_event(group, other, score):
        if any("회수" in news[i]["title"] and re.search("스타십|로켓", news[i]["title"]) for i in group + other):
            if any("피소" in news[i]["title"] for i in group + other):
                return False
        return score >= SAME_EVENT or score >= SAME_HOURS_EVENT and any(
            abs(hours[a] - hours[b]) <= SAME_HOURS and figures[a] & figures[b] for a in group for b in other)

    for group in sorted(groups, key=lambda group: (-len(group), group)):
        profile = vector(group)
        best = max(((score, -index) for index, other in enumerate(joined)
                    if abs(hours[group[0]] - hours[other[0]]) <= FOLLOW_UP_HOURS
                    and same_event(group, other, score := similarity(profile, vector(other)))
                    and not any(conflicts(news[a]["title"], news[b]["title"]) for a in group for b in other)),
                   default=None)
        if best:
            joined[-best[1]].extend(group)
        else:
            joined.append(list(group))

    index = defaultdict(set)
    for position, group in enumerate(words):
        for word in group:
            index[word].add(position)

    def follow_ups(group):
        profile = vector(group)
        # The most distinctive words are enough to find candidates.
        keys = sorted(profile, key=lambda word: (-profile[word], word))[:12]
        nearby = set().union(*(index[word] for word in keys)) - set(group)
        return [other for other in sorted(nearby)
                if min(abs(hours[other] - hours[member]) for member in group) <= FOLLOW_UP_HOURS
                and not alone[other]
                and not any(conflicts(news[other]["title"], news[i]["title"]) for i in group)
                and similarity(profile, vector([other])) >= FOLLOW_UP]

    found, grouped = [], {member for group in joined for member in group}
    for group in joined:
        covered = set().union(*(outlets[member] for member in group))
        if len(covered) > 1:
            found.append((group, follow_ups(group), covered))
    # Publishers word a running issue differently. Its follow-ups show that it is one.
    issues = []
    for position, item in enumerate(news):
        if position in grouped or len(words[position]) < 4 or alone[position]:
            continue
        related = [other for other in follow_ups([position])
                   if values is None or values.closeness([position], [other]) >= ISSUE_CLOSENESS]
        voices = outlets[position].union(*(outlets[other] for other in related))
        if len(voices) >= ISSUE_OUTLETS:
            issues.append((len(voices), len(related), position, related))
    taken = {member for group, related, _ in found for member in (*group, *related)}
    for _, _, position, related in sorted(issues, key=lambda issue: (-issue[0], -issue[1], issue[2])):
        if position in taken or len(taken.intersection(related)) * 2 > len(related):
            continue
        group = [position, *(other for other in related if other not in taken)]
        covered = set().union(*(outlets[member] for member in group))
        if len(covered) >= ISSUE_OUTLETS and importance([news[member]["title"] for member in group]) >= ISSUE_IMPORTANCE:
            found.append((group, follow_ups(group), covered))
            taken.update(group)

    # A paper that prints nearly everything says less about a story than one that rarely joins in.
    presence = Counter(outlet for _, _, covered in found for outlet in covered)

    def weight_of(voices):
        return sum(1 - presence[outlet] / (len(found) + 1) for outlet in sorted(voices))

    ranked = []
    for group, related, covered in found:
        voices = covered.union(*(outlets[other] for other in related))
        titles = [news[member]["title"] for member in group]
        likely = chance(group)
        score = (importance(titles) + REPORT_VALUE * math.log2(1 + wordings(titles)) + FOLLOW_UP_VALUE * math.log2(1 + len(related))
                 + OUTLET_VALUE * (weight_of(covered) + 0.5 * weight_of(voices - covered)) - ROUTINE_COST * likely)
        if any(by_id[sid].get("group") == "정책·지표 원문" for i in group for sid in news[i]["sourceIds"]):
            score += 0.5
        score -= sum(bool(re.search(r"충격|경악|알고 보니|대박|무슨 일|이럴 수가", t)) for t in titles) / len(titles)
        if score < MIN_SCORE or likely >= ROUTINE:
            continue
        economy = sum(any(kinds[sid] == "economy" for sid in news[member]["sourceIds"]) for member in group)
        section = "economy" if economy * 2 > len(group) and not technical(titles) else "news"
        profile = vector(group)
        # The headline closest to all others speaks for the story, unless it opens with a tag.
        lead = max(group, key=lambda member: (not news[member]["title"].startswith("["), similarity(profile, vector([member])), hours[member], news[member]["id"]))
        rest = sorted((member for member in group if member != lead), key=lambda m: (-hours[m], news[m]["id"]))
        ranked.append({"section": section, "topic": story_topic([news[member] for member in group], section),
                       "score": round(score, 2), "profile": profile, "members": group, "coverage": len(group) + len(related),
                       "latestAt": max(news[member]["publishedAt"] for member in group),
                       "articles": [news[member] for member in (lead, *rest)]})
    # A policy announcement and reports about its exemptions share a single slot.
    decisions = {}
    combined = []
    for story in sorted(ranked, key=lambda item: -item["coverage"]):
        titles = [item["title"] for item in story["articles"]]
        size = next((match[1] for title in titles
                     if (match := re.search(r"(\d+)(?:개|곳).{0,18}만\d*명", title))), None)
        if size and story["section"] == "economy" and any(
                re.search(r"공공기관.{0,30}(?:이전|잔류)|국책은행.{0,15}서울 잔류", t) for t in titles):
            key = (story["latestAt"][:10], size)
            parent = decisions.get(key)
            if parent:
                seen = {a["id"] for a in parent["articles"]}
                parent["members"] = parent["members"] + story["members"]
                parent["articles"].extend(a for a in story["articles"] if a["id"] not in seen)
                parent["latestAt"] = max(parent["latestAt"], story["latestAt"])
                parent["coverage"] = max(len(parent["articles"]), parent["coverage"], story["coverage"])
                parent["score"] = max(parent["score"], story["score"]) + 0.5
                continue
            decisions[key] = story
        combined.append(story)
    ranked = combined
    # Merge reports about the same rail disruption across different angles.
    merged = []
    rail = {}
    for story in ranked:
        text = " ".join(a["title"] for a in story["articles"])
        station = re.search(r"GTX(?:-[A-F])?\s*([가-힣]{2,8}역)", text)
        if station and re.search("개통 지연|개통.{0,6}차질|철근 누락|무정차 통과", text):
            key = (story["section"], station[1])
            previous = rail.get(key)
            if previous and abs(moment(previous["latestAt"]) - moment(story["latestAt"])) <= FOLLOW_UP_HOURS:
                previous["articles"].extend(story["articles"])
                previous["members"] = previous["members"] + story["members"]
                previous["latestAt"] = max(previous["latestAt"], story["latestAt"])
                continue
            rail[key] = story
        merged.append(story)
    ranked = merged
    # A later decision should outrank an equally covered preview from last week.
    for story in ranked:
        age = max(0, end - moment(story["latestAt"]))
        story["score"] -= DAILY_COST * age / 24
    return spread(ranked, similarity, values and values.closeness)


def technical(titles):
    """Economy papers also report leaks, chips and robots, which readers expect under technology."""
    marked = sum(bool(_TECHNOLOGY.intersection(detect("news", title))) and not _MARKET.search(title)
                 for title in titles)
    return marked * 2 > len(titles)


def story_topic(articles, section):
    """Choose the label most reports share. The general label of a section says little."""
    votes = Counter()
    for article in articles:
        topics = article.get("topicsBySection", {}).get(section)
        if topics is None:
            # The labels of an article from the other section do not exist here.
            topics = [topic for topic in article["topics"] if topic in SECTIONS[section]]
            if not topics:
                topics = detect(section, article["title"])
        for topic in topics:
            votes[topic] += 1 / len(topics)
    names = [name for name in SECTIONS[section] if votes[name]]
    # An incident is a security story whatever it affected.
    return max(names, key=lambda name: (name != SECTIONS[section][-1], votes[name] + 0.3 * (name == "보안")), default="")


def spread(stories, similarity, closeness=None):
    """Order by score, but let each further story on one topic or matter wait a little."""
    result, used, sections = [], Counter(), Counter()
    waiting = sorted(stories, key=lambda story: (-story["score"], story["articles"][0]["id"]))
    # Each story remembers its closest one among those already placed.
    related = {id(story): 0.0 for story in waiting}
    repeated = Counter()
    while waiting:
        best = max(waiting, key=lambda story: story["score"] - SAME_TOPIC_COST * used[story["section"], story["topic"]]
                   - 0.45 * sections[story["section"]]
                   - RELATED_COST * (related[id(story)] >= RELATED) - SAME_MATTER_COST * repeated[id(story)])
        waiting.remove(best)
        profile, members = best.pop("profile"), best.pop("members", None)
        for story in waiting:
            if closeness and closeness(members, story["members"]) >= (
                    SAME_MATTER if similarity(profile, story["profile"]) < RELATED else SAME_WORDS_MATTER):
                repeated[id(story)] = 1
            if story["section"] == best["section"]:
                related[id(story)] = max(related[id(story)], similarity(profile, story["profile"]))
        used[best["section"], best["topic"]] += 1
        sections[best["section"]] += 1
        result.append(best)
    return result


def highlights(articles, sources):
    """Return the compact form that is published with the article index."""
    fields = ("id", "title", "url", "publishedAt", "sourceIds")
    kept, result = Counter(), []
    used = set()
    aliases = {}
    headlines = set()
    by_id = {s["id"]: s for s in sources}
    if __package__:
        from .events import phase
    else:
        from events import phase
    members = defaultdict(list)
    for item in articles:
        members[item.get("story", item["id"])].append(item["title"])
    for story in rank(articles, sources):
        if kept[story["section"]] < PER_SECTION:
            def headline(article):
                return re.sub(r"\W", "", article["title"].casefold())
            reports = {a["id"]: a for a in story["articles"] if a["id"] not in used and headline(a) not in headlines}
            # A bridge headline must not rejoin events separated earlier.
            titles = []
            for key, item in list(reports.items()):
                group = members[item.get("story", key)]
                if any(incompatible(a, b) for a in titles for b in group):
                    del reports[key]
                else:
                    titles.extend(group)
            ordered = sorted(reports.values(), key=lambda a: a["publishedAt"], reverse=True)
            selected = ordered[:SHOWN_ARTICLES]
            voices = lambda rows: {publisher(by_id[s]) for a in rows for s in a["sourceIds"]}
            if len(voices(selected)) < 2:
                if len(voices(ordered)) < 2:
                    continue
                selected[-1] = next(a for a in ordered if voices([a]) - voices(selected))
            used.update(reports)
            headlines.update(headline(a) for a in selected if len(headline(a)) >= 14)
            story["articles"] = selected
            story["latestAt"] = selected[0]["publishedAt"]
            story["coverage"] = len(selected)
            # Reuse the same event identity for cross-publisher headline variants.
            event = next((a["story"] for a in selected if a.get("story")), selected[-1]["id"])
            story["event"] = event
            for item in reports.values():
                aliases[item.get("story", item["id"])] = event
            kept[story["section"]] += 1
            # The order carries the score.
            del story["score"]
            result.append({**story, "articles": [{key: article[key] for key in fields}
                                                 for article in story["articles"][:SHOWN_ARTICLES]]})
    for article in articles:
        key = article.get("story", article["id"])
        if key in aliases:
            article["story"] = aliases[key]
            article["stage"] = phase(article["title"])
    return result
