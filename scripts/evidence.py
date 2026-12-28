"""Look up what an article says, so that a judge does not depend on the headline alone.

The text is used for one judgment and then dropped. Only links and the kinds of evidence are stored,
because the descriptions belong to the publishers and the review file can be downloaded by others.
"""
from concurrent.futures import ThreadPoolExecutor
import html
import re
import urllib.parse

LIMIT = 3_000_000
LENGTH = 320


def canonical(url):
    """The same page under one name: no protocol, www, tracking parameters or trailing slash."""
    parts = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query)
             if not re.match(r"utm_|fbclid|gclid|ref$|rss$|from$|guestAccessKey$|trc$", k)]
    host = re.sub(r"^(?:www|m|mobile)\.", "", (parts.hostname or "").lower())
    return host + (parts.path.rstrip("/") or "/") + ("?" + urllib.parse.urlencode(sorted(query)) if query else "")


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def read_page(url):
    """Description and canonical link of a public https page."""
    if __package__:
        from .discover_sources import fetch_bytes
    else:
        from discover_sources import fetch_bytes
    return parse(fetch_bytes(url, LIMIT), url)


def parse(raw, url):
    charset = re.search(rb"charset=[\"']?([\w-]+)", raw[:4000], re.I)
    try:
        page = raw.decode(charset[1].decode() if charset else "utf-8", "replace")
    except LookupError:
        page = raw.decode("utf-8", "replace")
    meta = {}
    for tag in re.findall(r"<meta\b[^>]*>", page, re.I):
        name = re.search(r"(?:property|name)=[\"']([^\"']+)", tag)
        value = re.search(r"content=([\"'])(.*?)\1", tag, re.S)
        if name and value:
            meta.setdefault(name[1].lower(), value[2])
    link = re.search(r"<link[^>]+rel=[\"']canonical[\"'][^>]*href=[\"']([^\"']+)", page)
    # Some sites name their front page as the canonical address of every article.
    links = {canonical(urllib.parse.urljoin(url, link[1]))} if link else set()
    return {"text": clean(meta.get("og:description") or meta.get("description")),
            "links": {u for u in links if not u.endswith("/")}}


def collect(articles, read=read_page):
    """Return {id: {text, links, kinds}}. A page that cannot be read leaves what the feed gave."""
    def one(article):
        found = {"text": clean(article.get("summary")), "links": {canonical(article["url"])}, "kinds": []}
        found["links"].update(canonical(u) for u in article.get("aliases") or () if str(u).startswith("http"))
        if found["text"]:
            found["kinds"].append("feed summary")
        try:
            page = read(article["url"])
            found["links"] |= page["links"]
            if page["text"] and page["text"] not in article["title"]:
                found["text"] = page["text"]
                found["kinds"].append("page description")
        except Exception as exc:
            found["kinds"].append("page " + (f"HTTP {exc.code}" if hasattr(exc, "code") else "unreachable"))
        found["text"] = found["text"][:LENGTH]
        return article["id"], found
    with ThreadPoolExecutor(8) as pool:
        return dict(pool.map(one, articles))
