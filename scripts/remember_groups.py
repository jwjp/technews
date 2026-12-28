"""Write what the finished build linked into the collected articles, so that the next build knows it.

  python scripts/remember_groups.py     after build_site.py --local, before checkpoint.py save

pair_model.remembered explains what the memory may do. Nothing is written after a build that had to do without
vectors or scores, because its groups are only a substitute.
"""
import json
import os
from pathlib import Path

if __package__:
    from .data_paths import GROUPS, LOCAL_ARTICLES
    from .pair_model import version
else:
    from data_paths import GROUPS, LOCAL_ARTICLES
    from pair_model import version


def remember(articles, stories, mark):
    """Set `grouped` of every article in a story and remove it everywhere else. Return how many changed."""
    changed = 0
    for article in articles:
        story = stories.get(article["id"])
        value = f"{mark}:{story}" if story else None
        changed += article.get("grouped") != value
        article.pop("grouped", None)
        if value:
            article["grouped"] = value
    return changed


def main():
    if os.getenv("EVENT_VECTORS") != "1" or os.getenv("EVENT_SCORES") != "1":
        print("::warning::Groups of an incomplete build are not remembered")
        return
    built = json.loads(GROUPS.read_bytes())
    data = json.loads(LOCAL_ARTICLES.read_bytes())
    if built["generatedAt"] != data["generatedAt"]:
        raise SystemExit("::error::The groups belong to another collection")
    changed = remember(data["articles"], built["stories"], version())
    LOCAL_ARTICLES.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Remembered {len(built['stories'])} articles in {len(set(built['stories'].values()))} stories, {changed} changed")


if __name__ == "__main__":
    main()
