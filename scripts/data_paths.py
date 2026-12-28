"""Repository-relative paths for generated data, outside the static site."""
from pathlib import Path

LOCAL_ARTICLES = Path(".local/articles.json")
# Which story each article joined in the last build. See remember_groups.py.
GROUPS = Path(".local/groups.json")
