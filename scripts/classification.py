"""One set of section definitions for collection, publication and evaluation."""
import json
import re
from pathlib import Path

_RULES = json.loads(Path(__file__).with_name("topics.json").read_text(encoding="utf-8"))
SECTIONS = _RULES["sections"]
# File names of the topic feeds. Changing one breaks existing subscriptions.
SLUGS = _RULES["slugs"]
_PATTERNS = {name: re.compile(pattern, re.I) for name, pattern in _RULES["patterns"].items()}
_TRANSLATION = re.compile(r"^\*?이 콘텐츠는 AI 번역 도구를 사용하여[^.]*[.]?")


def detect(section, text):
    matches = [name for name in SECTIONS[section] if _PATTERNS[name].search(text)]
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
    return matches


def classify(sources, title, categories="", summary=""):
    section = sources[0].get("type") or "reading"
    # A generic RSS category must not override a specific headline.
    matches = detect(section, title) or detect(section, categories)
    if not matches and section == "reading" and summary:
        # RSS wrappers append navigation links and translation credits.
        excerpt = re.split(r"🔤|🔗|https?://|Read more:", _TRANSLATION.sub("", summary), maxsplit=1)[0]
        matches = detect(section, excerpt[:160])[:2]
    if not matches and section == "reading" and re.match(r"show (?:hn|gn):", title, re.I):
        return ["도구·오픈소스"]
    if matches:
        return matches
    defaults = {topic for source in sources for topic in source.get("topics", [])}
    return [name for name in SECTIONS[section] if name in defaults]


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
