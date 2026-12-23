"""One set of section definitions for collection, publication and evaluation."""
import json
import re
from pathlib import Path

_RULES = json.loads(Path(__file__).with_name("topics.json").read_text(encoding="utf-8"))
SECTIONS = _RULES["sections"]
# File names of the topic feeds. Changing one breaks existing subscriptions.
SLUGS = _RULES["slugs"]
_PATTERNS = {name: re.compile(pattern, re.I) for name, pattern in _RULES["patterns"].items()}
# Donations and awards name a company, but say nothing about its market.
_OVERRIDES = {section: {name: re.compile(pattern, re.I) for name, pattern in cues.items()}
              for section, cues in _RULES["overrides"].items()}
# Some blogs put the same categories on every post.
_NO_CATEGORIES = set(_RULES["ignoreCategories"])
# Company blogs carry a name such as "[Example Cloud]" that is not a subject.
_COMPANY_TAG = re.compile(r"^\[[^\]]*(?:클라우드|오픈소스컨설팅)[^\]]*\]\s*")
# Cues that are too vague to add a label next to a specific one.
_WEAK = {section: {name: re.compile(pattern, re.I) for name, pattern in cues.items()}
         for section, cues in _RULES["weak"].items()}
MAX_TOPICS = 3
_TRANSLATION = re.compile(r"^\*?이 콘텐츠는 AI 번역 도구를 사용하여[^.]*[.]?")


def detect(section, text):
    matches = [name for name in SECTIONS[section] if _PATTERNS[name].search(text)]
    if "거시경제" in matches and "생활경제" in matches and re.search("확장재정|나랏빚|국가채무", text):
        matches.remove("생활경제")
    if section == "reading" and "제품·디자인" in matches and re.search(r"SaaS", text, re.I):
        if not _PATTERNS["제품·디자인"].search(re.sub("SaaS", "", text, flags=re.I)) and re.search(
                r"개발|구현|배포|아키텍처|migration|deployment", text, re.I):
            matches.remove("제품·디자인")
            if "개발" not in matches:
                matches.append("개발")
    if section == "reading" and "AI" in matches and re.search("OCR", text, re.I) and re.search(
            r"SDK|콜백|스캐너|자동화|구현", text, re.I) and "개발" not in matches:
        matches.append("개발")
    # Suppress overlapping labels when the context favors a narrower topic.
    if "통신·플랫폼" in matches and "게임·콘텐츠" in matches and "IPTV" in text:
        matches.remove("통신·플랫폼")
    if "보안" in matches and "도구·오픈소스" in matches and not re.search("오픈 ?소스|open source", text, re.I):
        matches.remove("도구·오픈소스")
    if len(matches) > 1 and "기업·산업" in matches:
        matches.remove("기업·산업")
    if "환율·채권" in matches and "거시경제" in matches and not re.search(
            r"금리|물가|한은|연준|성장률|GDP", text, re.I):
        matches.remove("거시경제")
    if "세금·연금" in matches and "정책" in matches and not re.search(
            r"개정|법안|정부|제도|정책|규제", text):
        matches.remove("정책")
    if len(matches) > MAX_TOPICS:
        # Headlines lead with their subject, so keep the labels mentioned first.
        # An incident stays a security story whatever it affected.
        first = sorted(matches, key=lambda name: (name != "보안", _PATTERNS[name].search(text).start()))[:MAX_TOPICS]
        matches = [name for name in matches if name in first]
    return matches


def detect_weak(section, title):
    """Return the one topic whose vague cue comes first."""
    found = [(match.start(), order, name) for order, (name, pattern) in enumerate(_WEAK[section].items())
             if (match := pattern.search(title))]
    return [min(found)[2]] if found else []


def classify(sources, title, categories="", summary=""):
    section = sources[0].get("type") or "reading"
    if re.match(r"^\s*\[(?:부고|인사)\]", title):
        return []
    if section == "reading":
        title = _COMPANY_TAG.sub("", title)
    for name, pattern in _OVERRIDES.get(section, {}).items():
        if pattern.search(title):
            if section == "economy" and name == "정책":
                additional = [t for t in detect(section, title) if t in {"주식", "환율·채권"}]
                if re.search("아파트|특별공급|특공|집값|주택", title):
                    additional.append("부동산")
                return [name, *additional[:MAX_TOPICS - 1]]
            return [name]
    # A generic RSS category must not override a specific headline.
    matches = detect(section, title)
    if not matches and section == "economy":
        # Economy feeds tag articles by newspaper section, which says less than a vague cue.
        matches = detect_weak(section, title)
    if not matches and section not in _NO_CATEGORIES:
        matches = detect(section, categories)
    if not matches and section == "reading" and summary:
        # RSS wrappers append navigation links and translation credits.
        excerpt = re.split(r"🔤|🔗|https?://|Read more:", _TRANSLATION.sub("", summary), maxsplit=1)[0]
        matches = detect(section, excerpt[:160])[:2]
    if not matches and section == "reading" and re.match(r"show (?:hn|gn):", title, re.I):
        return ["도구·오픈소스"]
    if matches:
        return matches
    wanted = {topic for source in sources for topic in source.get("topics", [])}
    defaults = [name for name in SECTIONS[section] if name in wanted]
    # The last topic of a section is the general one, so any cue says more than it does.
    if not defaults or defaults == SECTIONS[section][-1:]:
        return detect_weak(section, title) or defaults
    return defaults


def sections_of(types):
    """Lists that show an article. site/filters.js follows the same rule."""
    found = {name or "reading" for name in types}
    if found & {"economy", "economy-blog"}:
        found.discard("reading")
    return found


def article_topics(title, source, categories="", summary=""):
    return classify([source], title, categories, summary)


def reclassify(articles, sources):
    """Only update labels. Preserve IDs, URLs, order, dates and retention data."""
    by_id = {source["id"]: source for source in sources}
    for article in articles:
        groups = {}
        for sid in article["sourceIds"]:
            source = by_id[sid]
            groups.setdefault(source.get("type") or "reading", []).append(source)
        labels = {section: classify(group, article["title"], article.get("categories", ""),
                                    article.get("summary", ""))
                  for section, group in groups.items()}
        article["topics"] = list(dict.fromkeys(t for names in labels.values() for t in names))
        if len(groups) > 1:
            article["topicsBySection"] = labels
        else:
            article.pop("topicsBySection", None)
