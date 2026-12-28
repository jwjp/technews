"""Build the Pages artifact without modifying the collector's checkpoint."""
import argparse
from datetime import datetime, timedelta
import hashlib
import json
import re
import shutil
from pathlib import Path
from uuid import uuid4

if __package__:
    from .data_paths import GROUPS, LOCAL_ARTICLES
    from .classification import SECTIONS, SLUGS, reclassify
    from .feeds import write_feeds
    from .highlights import highlights
    from .stories import assign_stories
else:
    from data_paths import GROUPS, LOCAL_ARTICLES
    from classification import SECTIONS, SLUGS, reclassify
    from feeds import write_feeds
    from highlights import highlights
    from stories import assign_stories


# Articles older than this load after the first screen.
RECENT_DAYS = 2


# Publishers sometimes post trial entries through the real feed. The collected data keeps them.
TRIAL = re.compile(r"\[[A-Z]+-\d+\]\s*\w{0,4}|(?=.*\d{6})[A-Z0-9]+(?:-[A-Z0-9]+){3,}|test|테스트", re.I)


def is_trial(article: dict) -> bool:
    return bool(TRIAL.fullmatch(article["title"].strip()))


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
    worker = target / "sw.js"
    if worker.exists():
        shell = ["./", *(f"./{path.name}?v={version}" for path in assets if path != worker)]
        code = worker.read_text(encoding="utf-8").replace("__VERSION__", version)
        worker.write_text(code.replace('"__ASSETS__"', json.dumps(shell)), encoding="utf-8")
    page = target / "index.html"
    if page.exists():
        html = page.read_text(encoding="utf-8")
        page.write_text(re.sub(r'(\./[\w-]+\.(?:js|css))\?v=[\w-]+', rf'\1?v={version}', html), encoding="utf-8")


def _build(source: Path, target: Path, *, articles: bytes | None = None, groups: Path | None = None) -> None:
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
            trials = [item for item in data[name] if is_trial(item)]
            if trials:
                print(f"Held back {len(trials)} trial entries:", ", ".join(item["title"] for item in trials[:10]))
                data[name] = [item for item in data[name] if not is_trial(item)]
            if "sources" in data:
                reclassify(data[name], data["sources"])
                data["topicOptions"] = SECTIONS
                assign_stories(data[name], data["sources"])
                if groups:
                    # Before the highlights, which join some stories for their list only.
                    groups.parent.mkdir(parents=True, exist_ok=True)
                    write_json(groups, {"generatedAt": data.get("generatedAt"),
                                        "stories": {a["id"]: a["story"] for a in data[name] if a.get("story")}})
                data["highlights"] = highlights(data[name], data["sources"])
                if data.get("generatedAt"):
                    write_feeds(target / "feeds", data, SECTIONS, SLUGS)
                    data["feedSlugs"] = SLUGS
            for article in data[name]:
                for field in ("contentSketch", "contentWords", "formerTitle", "grouped"):
                    article.pop(field, None)
                article.pop("categories", None)
                article.pop("aliases", None)
            data[name], older = split_articles(data[name])
            data["hasArchive"] = bool(older)
            write_json(target / "data" / "archive.json", {"generatedAt": data.get("generatedAt"), "articles": older})
        else:
            data.pop("archive", None)
        write_json(target / "data" / filename, data)


def build(source: Path, target: Path, *, articles: bytes | None = None, groups: Path | None = None) -> None:
    """Build beside the destination, then replace it only after a successful build."""
    target.parent.mkdir(parents=True, exist_ok=True)
    # On Windows a folder from tempfile is closed to other accounts, and the build would stay closed after the move.
    temporary = target.parent / f"technews-build-{uuid4().hex[:8]}"
    temporary.mkdir()
    try:
        staging = temporary / "site"
        previous = temporary / "previous"
        _build(source, staging, articles=articles, groups=groups)
        if target.exists():
            target.rename(previous)
        try:
            staging.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Require the collected articles instead of the sample")
    args = parser.parse_args()
    build(Path("site"), Path("_pages"), articles=LOCAL_ARTICLES.read_bytes() if args.local else None,
          groups=GROUPS if args.local else None)
