#!/usr/bin/env python3
"""Fetch RSS/Atom into a small, safe JSON index for the static reader."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import html
import http.client
from html.parser import HTMLParser
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path


if __package__:
    from .pair_model import sketch, words_of
    from .data_paths import LOCAL_ARTICLES
    from .classification import SECTIONS, article_topics, reclassify
else:
    from pair_model import sketch, words_of
    from data_paths import LOCAL_ARTICLES
    from classification import SECTIONS, article_topics, reclassify

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "sources.json"
OUTPUT = ROOT / LOCAL_ARTICLES
ATOM = "{http://www.w3.org/2005/Atom}"
DC = "{http://purl.org/dc/elements/1.1/}"
TRACKING_KEYS = {"fbclid", "gclid", "igshid", "mc_cid", "mc_eid", "source"}
AGGREGATOR_HOSTS = {"velopers.kr", "www.velopers.kr", "news.hada.io", "indieblog.net", "www.indieblog.net"}
MAX_FEED_BYTES = 5_000_000
# What the grouping of events knows of an article besides its title. The site does not publish these fields.
EVENT_FIELDS = ("contentSketch", "contentWords", "formerTitle", "grouped")
CURL_FALLBACK_HOSTS = {"www.etnews.com", "rss.etnews.com", "www.hankyung.com",
                       "mss.go.kr", "www.mss.go.kr"}
MAX_AGE_DAYS = 180
SECTION_LIMITS = {"reading": 2000, "news": 4000, "economy-blog": 1000, "economy": 4000}
# Newest articles kept per source before the section limit applies, so that
# monthly publishers are not pushed out by high-volume ones.
MIN_PER_SOURCE = 20
HOST_DELAY_SECONDS = 1
# Three days of scheduled runs. Some sites refuse only part of the runners, so
# a streak alone would miss feeds that keep failing every few runs.
RECENT_CHECKS = 24
REPORT_FAILURES = 8


SITEMAP = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9", "n": "http://www.google.com/schemas/sitemap-news/0.9"}
# Neither a success nor a failure: the publisher confirmed that there was nothing to collect.
QUIET = "새 글 없음"


class NotAFeed(ValueError):
    """The server answered with a web page instead of a feed."""


# The site publishes at least this often, nights and weekends included. The longest pause seen was 5 hours.
SITEMAP_MAX_AGE_HOURS = 8
# No section of these sources was silent for more than 25 hours. A longer silence needs a look.
QUIET_LIMIT_HOURS = 36


class Quiet(Exception):
    """The feed is empty because the section published nothing in the feed's period."""


class PlainText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "svg"}:
            self.hidden += 1
        elif tag in {"p", "br", "li", "div"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "svg"} and self.hidden:
            self.hidden -= 1
        elif tag in {"p", "li", "div"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def clean_text(value: str | None, limit: int) -> str:
    parser = PlainText()
    parser.feed(value or "")
    value = html.unescape(" ".join(parser.parts))
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit].rstrip()


def child_text(element: ET.Element, *names: str) -> str:
    for name in names:
        child = element.find(name)
        if child is not None and child.text:
            return child.text.strip()
    return ""


def parse_date(raw: str, timezone_name: str = "UTC") -> str | None:
    if not raw:
        return None
    if re.fullmatch(r"\d{14}", raw):
        parsed = datetime.strptime(raw, "%Y%m%d%H%M%S").replace(tzinfo=timezone(timedelta(hours=9)))
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError):
            return None
    if parsed.tzinfo is None:
        feed_timezone = timezone(timedelta(hours=9)) if timezone_name == "Asia/Seoul" else timezone.utc
        parsed = parsed.replace(tzinfo=feed_timezone)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def canonical_url(raw: str) -> str | None:
    try:
        parsed = urllib.parse.urlsplit(raw.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        host = parsed.hostname.lower()
        port = f":{parsed.port}" if parsed.port and parsed.port not in {80, 443} else ""
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        query = [(key, value) for key, value in query if not key.lower().startswith("utm_") and key.lower() not in TRACKING_KEYS]
        path = parsed.path.rstrip("/") or "/"
        return urllib.parse.urlunsplit((parsed.scheme.lower(), host + port, path, urllib.parse.urlencode(query), ""))
    except ValueError:
        return None


def curl_bytes(url: str) -> bytes:
    """Read with curl, reporting failures as the errors urllib would raise."""
    try:
        return subprocess.run(
            ["curl", "-4", "-f", "-L", "-sS", "--connect-timeout", "8",
             "--max-time", "25", "--max-filesize", str(MAX_FEED_BYTES), url],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        ).stdout
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("curl timed out") from exc
    except subprocess.CalledProcessError as exc:
        status = re.search(rb"returned error: (\d{3})", exc.stderr or b"")
        if status:
            raise urllib.error.HTTPError(url, int(status[1]), "curl", None, None) from exc
        if exc.returncode == 28:
            raise TimeoutError("curl timed out") from exc
        raise ConnectionError(f"curl exit {exc.returncode}") from exc


def python_bytes(url: str, timeout: int) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "TechNewsPersonalReader/1.0 (RSS reader; https://github.com/jwjp/technews)", "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(MAX_FEED_BYTES + 1)


def download(url: str, quick: bool) -> bytes:
    if urllib.parse.urlsplit(url).hostname not in CURL_FALLBACK_HOSTS:
        return python_bytes(url, 8 if quick else 25)
    try:
        return curl_bytes(url)
    except OSError as exc:
        print(f"{url}: curl failed ({exc!r})", file=sys.stderr)
        if quick:
            raise
        return python_bytes(url, 12)


def fetch_xml(url: str, quick: bool = False) -> ET.Element:
    """Try twice, or only once when the same site has just refused another feed."""
    for last in ([True] if quick else [False, True]):
        try:
            data = download(url, quick)
            if len(data) > MAX_FEED_BYTES:
                raise ValueError("feed exceeds 5 MB")
            if re.match(rb"(?:\xef\xbb\xbf)?\s*<(?:!doctype\s+html|html)\b", data[:500], re.IGNORECASE):
                raise NotAFeed("HTML page instead of a feed")
            return ET.fromstring(data)
        except (OSError, http.client.HTTPException, ET.ParseError, ValueError):
            if last:
                raise
            time.sleep(1)


def listed_entries(source: dict, now: datetime | None = None) -> list[dict]:
    """Check an empty feed against the publisher's own section page and news sitemap.

    Some feeds only carry the last few hours, so they are empty at night. The section page says
    which articles belong to the section and the sitemap gives their titles and dates. Return the
    articles the feed should have had, or raise Quiet when there were none.

    Quiet needs proof: the sitemap must be up to date, and the section page may not list an article that
    is newer than the period but absent from the sitemap. Everything else stays a failure.
    """
    rule = source["emptyCheck"]
    now = now or datetime.now(timezone.utc)
    page = download(rule["page"], False).decode("utf-8", "replace")
    listed = dict.fromkeys(re.findall(rule["pattern"], page))
    known = {}
    for item in fetch_xml(rule["sitemap"]).findall("s:url", SITEMAP):
        link = canonical_url(item.findtext("s:loc", "", SITEMAP))
        published = parse_date(item.findtext("n:news/n:publication_date", "", SITEMAP), source.get("timezone", "UTC"))
        title = clean_text(item.findtext("n:news/n:title", "", SITEMAP), 220)
        if link and published and title:
            known[link.rsplit("/", 1)[-1]] = (link, published, title)
    # A redesigned page or an old sitemap proves nothing, so the feed still counts as failed.
    if len(listed) < 5 or not known:
        raise ValueError("section page or sitemap could not be read")
    since = now - timedelta(hours=rule["hours"])

    def moment(key: str) -> datetime:
        return datetime.fromisoformat(known[key][1].replace("Z", "+00:00"))
    if min(map(moment, known)) > since:
        raise ValueError("sitemap does not cover the period of the feed")
    newest = max(map(moment, known))
    if now - newest > timedelta(hours=SITEMAP_MAX_AGE_HOURS):
        raise ValueError(f"sitemap stopped at {newest.isoformat()}")
    recent = [known[key] for key in listed if key in known and moment(key) >= since]
    if not recent:
        # Numbers grow with time, so a higher one than all older articles have is new, dated or not.
        last = max((int(key) for key in known if key.isdigit() and moment(key) < since), default=0)
        unknown = [key for key in listed if key not in known and key.isdigit() and int(key) > last]
        if unknown:
            raise ValueError(f"{len(unknown)} new articles on the section page are missing from the sitemap")
        raise Quiet
    return [article_entry(source, title, link, published) for link, published, title in recent]


def article_entry(source: dict, title: str, link: str, published: str) -> dict:
    return {"id": hashlib.sha256(link.encode("utf-8")).hexdigest()[:20], "title": title, "url": link, "summary": "",
            "publishedAt": published, "sourceIds": [source["id"]], "topics": list(article_topics(title, source)),
            "categories": ""}


def entries_from(root: ET.Element, source: dict) -> list[dict]:
    entries = root.findall(".//item") if root.tag != f"{ATOM}feed" else root.findall(f"{ATOM}entry")
    result = []
    for entry in entries[:150]:
        title = clean_text(child_text(entry, "title", f"{ATOM}title"), 220)
        if root.tag == f"{ATOM}feed":
            links = entry.findall(f"{ATOM}link")
            link = next((item.get("href", "") for item in links if item.get("rel", "alternate") == "alternate"), "")
            if not link and links:
                link = links[0].get("href", "")
        else:
            link = child_text(entry, "link")
        link = canonical_url(link)
        if not title or not link:
            continue
        published = parse_date(child_text(entry, "pubDate", f"{ATOM}published", f"{ATOM}updated", f"{DC}date"), source.get("timezone", "UTC"))
        if not published:
            continue
        categories = " ".join(clean_text(item.text, 100) for item in entry.findall("category"))
        categories += " " + " ".join(item.get("term", "") for item in entry.findall(f"{ATOM}category"))
        description = child_text(entry, "description", f"{ATOM}summary", f"{ATOM}content")
        summary = "" if source.get("type") in {"news", "economy"} else clean_text(description, 280)
        topics = article_topics(title, source, categories, summary)
        if source.get("classify") and not topics:
            continue
        if summary.casefold() == title.casefold():
            summary = ""
        body = child_text(entry, "{http://purl.org/rss/1.0/modules/content/}encoded", f"{ATOM}content")
        full = clean_text(body, 100000) if body else ""
        length = len(full)
        excerpt = full[:1800] if length >= 100 else clean_text(description, 1800)
        marks = sketch(excerpt) if excerpt != title else []
        # The description of a news article is not kept. Only hashes of its phrases and words are.
        packed = words_of(excerpt) if excerpt != title and not summary else ""
        result.append({
            **({"contentSketch": marks} if marks else {}),
            **({"contentWords": packed} if packed else {}),
            **({"readMinutes": (length + 499) // 500} if length >= 500 else {}),
            "id": hashlib.sha256(link.encode("utf-8")).hexdigest()[:20],
            "title": title,
            "url": link,
            "summary": summary,
            "publishedAt": published,
            "sourceIds": [source["id"]],
            "topics": list(topics),
            "categories": categories,
        })
    return result


def title_key(article: dict) -> str:
    return re.sub(r"[^\w가-힣]", "", article["title"].casefold())


def link_quality(url: str) -> int:
    host = urllib.parse.urlsplit(url).hostname or ""
    return 0 if host in AGGREGATOR_HOSTS else 1


def carry_identity(incoming: list[dict], previous: list[dict]) -> None:
    """Keep IDs, sources and links of known articles when only some feeds still list them."""
    known = {url: article for article in previous for url in [article["url"], *article.get("aliases", [])]}
    for entry in incoming:
        old = known.get(entry["url"])
        if not old:
            continue
        urls = {entry["url"], old["url"], *old.get("aliases", [])}
        if link_quality(old["url"]) > link_quality(entry["url"]):
            entry["url"] = old["url"]
        entry["id"] = old["id"]
        entry["firstSeenAt"] = old.get("firstSeenAt", old["publishedAt"])
        entry["sourceIds"] = list(dict.fromkeys(entry["sourceIds"] + old["sourceIds"]))
        for field in EVENT_FIELDS:
            if old.get(field) and not entry.get(field):
                entry[field] = old[field]
        if old.get("title") and title_key(entry) != title_key(old):
            entry["formerTitle"] = old["title"]
        entry["summary"] = entry["summary"] or old.get("summary", "")
        entry["aliases"] = sorted(urls - {entry["url"]})


def merge_articles(old: list[dict], incoming: list[dict], sources: list[dict]) -> list[dict]:
    source_order = [source["id"] for source in sources]
    news_sources = {source["id"] for source in sources if source.get("type") == "news"}
    economy_sources = {source["id"] for source in sources if source.get("type") == "economy"}
    economy_blogs = {source["id"] for source in sources if source.get("type") == "economy-blog"}
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=MAX_AGE_DAYS)
    valid = []
    for article in old + incoming:
        try:
            known_sources = [source_id for source_id in article["sourceIds"] if source_id in source_order]
            if known_sources and cutoff <= datetime.fromisoformat(article["publishedAt"].replace("Z", "+00:00")) <= now + timedelta(minutes=15):
                valid.append({**article, "sourceIds": known_sources})
        except (KeyError, ValueError):
            continue
    valid.sort(key=lambda item: item["publishedAt"], reverse=True)
    merged: list[dict] = []
    by_url: dict[str, dict] = {}
    by_id: dict[str, dict] = {}
    by_title: dict[str, list[dict]] = {}
    for article in valid:
        key = title_key(article)
        match = by_url.get(article["url"]) or by_id.get(article["id"])
        if not match and len(key) >= 8:
            for candidate in by_title.get(key, []):
                left = datetime.fromisoformat(candidate["publishedAt"].replace("Z", "+00:00"))
                right = datetime.fromisoformat(article["publishedAt"].replace("Z", "+00:00"))
                if abs(left - right) <= timedelta(days=2):
                    match = candidate
                    break
        if match:
            first_seen = article.get("firstSeenAt", article["publishedAt"])
            if first_seen < match["firstSeenAt"]:
                # Readers store IDs, so the copy they saw first keeps its ID.
                match["id"], match["firstSeenAt"] = article["id"], first_seen
            urls = {match["url"], article["url"], *match["aliases"], *article.get("aliases", [])}
            match["sourceIds"] = sorted(set(match["sourceIds"] + article["sourceIds"]), key=source_order.index)
            if article.get("categories") and article["categories"] not in match["categories"]:
                match["categories"] = (match["categories"] + " " + article["categories"]).strip()
            if link_quality(article["url"]) > link_quality(match["url"]):
                match["url"] = article["url"]
            for field in EVENT_FIELDS:
                if article.get(field) and not match.get(field):
                    match[field] = article[field]
            if not match.get("summary") and article.get("summary"):
                match["summary"] = article["summary"]
            if article.get("readMinutes"):
                match["readMinutes"] = article["readMinutes"]
            match["aliases"] = sorted(urls - {match["url"]})
            by_url[article["url"]] = match
            by_id[article["id"]] = match
        else:
            copied = {key: article[key] for key in ("id", "title", "url", "summary", "publishedAt", "sourceIds")}
            if article.get("readMinutes"):
                copied["readMinutes"] = article["readMinutes"]
            copied.update((field, article[field]) for field in EVENT_FIELDS if article.get(field))
            copied["firstSeenAt"] = article.get("firstSeenAt", article["publishedAt"])
            copied["categories"] = article.get("categories", "")
            copied["aliases"] = article.get("aliases", [])
            copied["sourceIds"] = [source_id for source_id in source_order if source_id in copied["sourceIds"]]
            merged.append(copied)
            by_url[copied["url"]] = copied
            by_id[copied["id"]] = copied
            by_title.setdefault(key, []).append(copied)
    for article in merged:
        # Two feeds may list one address under two titles, and either may be the one that stayed.
        if "formerTitle" in article and title_key(dict(title=article["formerTitle"])) == title_key(article):
            del article["formerTitle"]
    # Limit high-volume publishers per day so older and quieter sources survive.
    allowed = []
    daily_counts: dict[tuple, int] = {}
    source_counts: dict[str, int] = {}
    reserved: set[int] = set()
    for article in merged:
        ids = set(article["sourceIds"])
        section = "economy-blog" if ids & economy_blogs else "economy" if ids & economy_sources else "news" if ids & news_sources else "reading"
        day = datetime.fromisoformat(article["publishedAt"].replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=9))).date().isoformat()
        daily_limit = 20 if section in {"news", "economy"} else 30
        keys = [(section, source_id, day) for source_id in article["sourceIds"]]
        if all(daily_counts.get(key, 0) >= daily_limit for key in keys):
            continue
        for key in keys:
            daily_counts[key] = daily_counts.get(key, 0) + 1
        if any(source_counts.get(source_id, 0) < MIN_PER_SOURCE for source_id in ids):
            reserved.add(id(article))
        for source_id in ids:
            source_counts[source_id] = source_counts.get(source_id, 0) + 1
        allowed.append((section, article))
    room = dict(SECTION_LIMITS)
    for section, article in allowed:
        room[section] -= id(article) in reserved
    kept = []
    for section, article in allowed:
        if id(article) in reserved:
            kept.append(article)
        elif room[section] > 0:
            room[section] -= 1
            kept.append(article)
    reclassify(kept, sources)
    return kept


def read_feed(source: dict, quick: bool = False) -> tuple[list[dict], str]:
    try:
        root = fetch_xml(source["url"], quick)
        entries = entries_from(root, source)
        if source.get("emptyCheck") and root.find("channel/title") is not None and not root.findall(".//item"):
            entries = listed_entries(source)
            print(f"::warning::{source['id']}: the feed was empty, {len(entries)} articles came from the section page")
        if not entries:
            print(f"{source.get('id')}: no usable entries in <{root.tag[:80]}> "
                  f"with {len(root.findall('.//item'))} items", file=sys.stderr)
        return entries, "" if entries else "유효한 글 없음"
    except Quiet:
        return [], QUIET
    except urllib.error.HTTPError as exc:
        return [], f"HTTP {exc.code}"
    except NotAFeed:
        return [], "RSS 대신 웹페이지 응답 (수집 차단 가능성)"
    except (OSError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        return [], "시간 초과" if isinstance(reason, TimeoutError) else "연결 오류"
    except ET.ParseError as exc:
        return [], f"XML 오류 (행 {exc.position[0]})"
    except Exception as exc:
        print(f"{source['id']}: {exc!r}", file=sys.stderr)
        return [], f"피드 처리 오류 ({type(exc).__name__})"


def site_refused(error: str) -> bool:
    return error in {"시간 초과", "연결 오류", "HTTP 403", "HTTP 429"}


def read_feeds(sources: list[dict]) -> list[tuple[list[dict], str]]:
    """Read different sites in parallel, but ask each site for one feed at a time."""
    hosts: dict[str, list[int]] = {}
    for position, source in enumerate(sources):
        host = urllib.parse.urlsplit(source.get("url", "")).hostname or source["id"]
        hosts.setdefault(host, []).append(position)
    results: dict[int, tuple[list[dict], str]] = {}

    def read_host(positions: list[int]) -> None:
        refused = False
        for turn, position in enumerate(positions):
            if turn:
                time.sleep(HOST_DELAY_SECONDS)
            results[position] = read_feed(sources[position], refused)
            refused = site_refused(results[position][1])

    with ThreadPoolExecutor(max_workers=5) as pool:
        # Start the longest queues first. list() re-raises errors from the workers.
        list(pool.map(read_host, sorted(hosts.values(), key=len, reverse=True)))
    return [results[position] for position in range(len(sources))]


def failed_health(sid: str, previous: dict, now: str, error: str) -> dict:
    streak = {} if previous.get("ok") else previous
    return {"id": sid, "ok": False, "count": 0, "error": error,
            "lastSuccessAt": previous.get("lastSuccessAt"),
            **({"quietSince": previous["quietSince"]} if previous.get("quietSince") else {}),
            "failedSince": streak.get("failedSince", now),
            "consecutiveFailures": streak.get("consecutiveFailures", 0) + 1}


def quiet_health(sid: str, previous: dict, now: str) -> dict:
    """Nothing was collected, so the last success stays where it was. A silence without end is a failure."""
    since = previous.get("quietSince") or now
    hours = (datetime.fromisoformat(now) - datetime.fromisoformat(since)).total_seconds() / 3600
    if hours > QUIET_LIMIT_HOURS:
        return failed_health(sid, {**previous, "quietSince": since}, now, f"{int(hours)}시간째 새 글 없음 (확인 필요)")
    return {"id": sid, "ok": False, "quiet": True, "count": 0, "error": QUIET, "checkedAt": now,
            "quietSince": since, "lastSuccessAt": previous.get("lastSuccessAt")}


def track_recent(item: dict, previous: dict) -> dict:
    """Record the latest results, oldest first: 1 for success, 0 for failure and - for a confirmed empty feed."""
    recent = (previous.get("recentChecks", "") + ("1" if item["ok"] else "-" if item.get("quiet") else "0"))[-RECENT_CHECKS:]
    return {**item, "recentChecks": recent, "recentFailures": recent.count("0")}


def recovered(item: dict, previous: dict) -> dict:
    """The retry belongs to the same check, so it replaces the last result."""
    return track_recent(item, {"recentChecks": previous.get("recentChecks", "")[:-1]})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-all", action="store_true", help="Fail if any feed fails")
    parser.add_argument("--allow-large-drop", action="store_true", help="Accept a verified drop of 30%% or more")
    parser.add_argument("--retry-failed", action="store_true",
                        help="Read only the feeds that failed in the last check")
    args = parser.parse_args()
    sources = json.loads(SOURCES.read_text(encoding="utf-8"))
    old_doc = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {"articles": []}
    incoming: list[dict] = []
    failures = []
    health = []
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    previous_health = {item["id"]: item for item in old_doc.get("sourceHealth", [])}
    wanted = sources
    if args.retry_failed:
        wanted = [source for source in sources if previous_health.get(source["id"], {}).get("ok") is False
                  and not previous_health[source["id"]].get("quiet")]
    for source, (entries, error) in zip(wanted, read_feeds(wanted)):
        sid = source["id"]
        if error == QUIET:
            track = recovered if args.retry_failed else track_recent
            previous = previous_health.get(sid, {})
            health.append(track(quiet_health(sid, previous, checked_at), previous))
            print(f"{sid}: nothing new, confirmed on the section page")
            continue
        if error and args.retry_failed:
            # The first attempt already counted this failure.
            print(f"{sid}: still failing, {error}", file=sys.stderr)
            continue
        if error:
            failures.append(sid)
            previous = previous_health.get(sid, {})
            item = track_recent(failed_health(sid, previous, checked_at, error), previous)
            health.append(item)
            print(f"{sid}: {error}", file=sys.stderr)
            if item["recentFailures"] >= REPORT_FAILURES:
                print(f"::warning::Feed {sid} failed {item['recentFailures']} of the last "
                      f"{len(item['recentChecks'])} checks")
            continue
        for entry in entries:
            entry["firstSeenAt"] = checked_at
        incoming.extend(entries)
        track = recovered if args.retry_failed else track_recent
        health.append(track({"id": sid, "ok": True, "count": len(entries), "lastSuccessAt": checked_at},
                            previous_health.get(sid, {})))
        print(f"{sid}: {len(entries)} entries")
    if args.retry_failed:
        if not health:
            print("Nothing recovered, articles unchanged")
            return 0
        fixed = {item["id"]: item for item in health}
        health = [fixed.get(item["id"], item) for item in old_doc["sourceHealth"]]
    if (not incoming and not args.retry_failed) or (args.require_all and failures):
        return 1
    carry_identity(incoming, old_doc.get("articles", []))
    refreshed_ids = {article["id"] for article in incoming}
    previous = [article for article in old_doc.get("articles", []) if article["id"] not in refreshed_ids]
    merged = merge_articles(previous, incoming, sources)
    if not merged:
        print("No articles within retention window", file=sys.stderr)
        return 1
    before_count = len(old_doc.get("articles", []))
    if len(merged) * 10 <= before_count * 7 and not args.allow_large_drop:
        print(f"::error::Article count dropped from {before_count} to {len(merged)}. "
              "Checkpoint unchanged. Review sources and retention before overriding.", file=sys.stderr)
        return 1
    retention_stats = []
    # A retry adds to what the first attempt of this check already excluded.
    excluded = {item["id"]: item["excluded"] for item in old_doc.get("retentionStats", [])} if args.retry_failed else {}
    for source in sources:
        before = {article["url"] for article in previous + incoming if source["id"] in article["sourceIds"]}
        retained = [article for article in merged if source["id"] in article["sourceIds"]]
        retention_stats.append({"id": source["id"], "kept": len(retained), "excluded": excluded.get(source["id"], 0) + len(before - {article["url"] for article in retained}), "oldestAt": min((article["publishedAt"] for article in retained), default=None)})
    # Keep one observation per Korean calendar day, for two weeks of policy review.
    day = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    history = [item for item in old_doc.get("retentionHistory", []) if item.get("day") != day][-13:]
    history.append({"day": day, "sources": retention_stats})
    document = {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "sourceHealth": health,
        "retentionStats": retention_stats,
        "retentionHistory": history,
        "topicOptions": SECTIONS,
        "sources": sources,
        "articles": merged,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(merged)} articles ({sum(not item['ok'] and not item.get('quiet') for item in health)} failed feeds, "
          f"{sum(bool(item.get('quiet')) for item in health)} without new articles)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
