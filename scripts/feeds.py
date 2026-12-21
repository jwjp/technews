"""Publish one RSS file per section and per topic."""
from datetime import datetime
from email.utils import format_datetime
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit
import xml.etree.ElementTree as ET

if __package__:
    from .classification import sections_of
else:
    from classification import sections_of

SITE_URL = "https://jiwon.io/technews/"
SECTION_NAMES = {"reading": "기술 글", "news": "기술 뉴스", "economy-blog": "경제 글", "economy": "경제 뉴스"}
FEED_ITEMS = 50
ATOM = "http://www.w3.org/2005/Atom"
_INVALID_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")

ET.register_namespace("atom", ATOM)


def feed_name(section: str, slug: str = "") -> str:
    return f"{section}-{slug}.xml" if slug else f"{section}.xml"


def moment(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def add(parent: ET.Element, tag: str, text: str, **attributes: str) -> None:
    ET.SubElement(parent, tag, attributes).text = _INVALID_XML.sub("", text)


def publisher_key(url: str) -> tuple[str, str]:
    """Match publisher domains, keeping individual blogs on shared hosts separate."""
    parts = urlsplit(url)
    host = re.sub(r"^(?:www|rss|feeds|m)\.", "", parts.hostname or "")
    if host == "blog.naver.com":
        account = parse_qs(parts.query).get("blogId", [""])[0] or parts.path.strip("/").split("/")[0]
        return host, account.removesuffix(".xml").lower()
    return host, ""


def article_origin(article: dict, sources: dict, section: str) -> dict:
    candidates = [sources[sid] for sid in article["sourceIds"]]
    if len(candidates) == 1:
        return candidates[0]
    target = publisher_key(article["url"])

    def rank(source):
        same_site = any(target == publisher_key(url) for url in
                        (source.get("siteUrl"), source.get("url")) if url)
        return same_site, (source.get("type") or "reading") == section

    return max(candidates, key=rank)


def render(title: str, filename: str, items: list[tuple[dict, list[str]]], generated_at: str,
           sources: dict[str, dict], section: str) -> bytes:
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    add(channel, "title", f"모아읽기 · {title}")
    add(channel, "link", SITE_URL)
    add(channel, "description", f"모아읽기의 {title} 목록")
    add(channel, "language", "ko")
    add(channel, "lastBuildDate", format_datetime(moment(generated_at)))
    ET.SubElement(channel, f"{{{ATOM}}}link", href=f"{SITE_URL}feeds/{filename}", rel="self", type="application/rss+xml")
    for article, topics in items:
        item = ET.SubElement(channel, "item")
        add(item, "title", article["title"])
        add(item, "link", article["url"])
        add(item, "guid", article["id"], isPermaLink="false")
        add(item, "pubDate", format_datetime(moment(article["publishedAt"])))
        origin = article_origin(article, sources, section)
        add(item, "source", origin.get("name", origin["id"]), url=origin.get("url", SITE_URL))
        for topic in topics:
            add(item, "category", topic)
        if article.get("summary"):
            add(item, "description", article["summary"])
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def write_feeds(folder: Path, data: dict, options: dict[str, list[str]], slugs: dict[str, str]) -> None:
    folder.mkdir()
    sources = {source["id"]: source for source in data["sources"]}
    oldest_first = sorted(data["articles"], key=lambda item: (item["publishedAt"], item["id"]))
    for section, names in options.items():
        members = []
        for article in oldest_first:
            if section in sections_of(sources[source].get("type") for source in article["sourceIds"]):
                members.append((article, article.get("topicsBySection", {}).get(section, article["topics"])))
        for topic in ["", *names]:
            seen, items = set(), []
            for article, topics in members:
                # Later reports of a known story would only repeat a notification.
                story = article.get("story", article["id"])
                if (topic and topic not in topics) or story in seen:
                    continue
                seen.add(story)
                items.append((article, topics))
            filename = feed_name(section, slugs[topic] if topic else "")
            title = f"{SECTION_NAMES[section]} · {topic}" if topic else SECTION_NAMES[section]
            (folder / filename).write_bytes(render(title, filename, items[::-1][:FEED_ITEMS],
                                                  data["generatedAt"], sources, section))
