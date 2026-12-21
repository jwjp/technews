"""Build the Pages artifact without modifying the collector's checkpoint."""
from datetime import datetime, timedelta
import hashlib
import json
import re
import shutil
from pathlib import Path

if __package__:
    from .classification import SECTIONS, reclassify
else:
    from classification import SECTIONS, reclassify


# Articles older than this load after the first screen.
RECENT_DAYS = 7


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def split_articles(articles: list[dict]) -> tuple[list[dict], list[dict]]:
    if not articles:
        return [], []
    dates = [datetime.fromisoformat(item["publishedAt"].replace("Z", "+00:00")) for item in articles]
    cutoff = max(dates) - timedelta(days=RECENT_DAYS)
    recent = [item for item, date in zip(articles, dates) if date >= cutoff]
    return recent, [item for item, date in zip(articles, dates) if date < cutoff]


def version_assets(target: Path) -> None:
    """Give every script and style one content version, so browsers never mix releases."""
    assets = sorted([*target.glob("*.js"), *target.glob("*.css")])
    version = hashlib.sha256(b"".join(path.read_bytes() for path in assets)).hexdigest()[:12]
    for path in target.glob("*.js"):
        code = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r'(from "\./[\w-]+\.js)"', rf'\1?v={version}"', code), encoding="utf-8")
    page = target / "index.html"
    if page.exists():
        html = page.read_text(encoding="utf-8")
        page.write_text(re.sub(r'(\./[\w-]+\.(?:js|css))\?v=[\w-]+', rf'\1?v={version}', html), encoding="utf-8")


def build(source: Path, target: Path, *, articles: bytes | None = None) -> None:
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("data"))
    version_assets(target)
    (target / "data").mkdir()
    for name in ("articles", "candidates"):
        filename = f"{name}.json"
        raw = articles if name == "articles" and articles is not None else (source / "data" / filename).read_bytes()
        data = json.loads(raw)
        if not isinstance(data[name], list):
            raise ValueError(filename)
        if name == "articles":
            data.pop("retentionHistory", None)
            if "sources" in data:
                reclassify(data[name], data["sources"])
                data["topicOptions"] = SECTIONS
            for article in data[name]:
                article.pop("categories", None)
                article.pop("aliases", None)
            data[name], older = split_articles(data[name])
            data["hasArchive"] = bool(older)
            write_json(target / "data" / "archive.json", {"generatedAt": data.get("generatedAt"), "articles": older})
        else:
            data.pop("archive", None)
        write_json(target / "data" / filename, data)


if __name__ == "__main__":
    build(Path("site"), Path("_pages"))
