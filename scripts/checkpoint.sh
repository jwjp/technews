#!/usr/bin/env bash
# Keep the collector's data in a single-commit branch, so that frequent
# updates do not grow the history of main.
set -euo pipefail

branch=feed-data
file=site/data/articles.json

case "${1:-}" in
  load)
    # Exit code 2 means the branch does not exist yet: start from the copy in main.
    # Any other error must stop the run, or old data would replace the checkpoint.
    status=0
    git ls-remote --exit-code --heads origin "refs/heads/$branch" > /dev/null || status=$?
    if [ "$status" -eq 2 ]; then
      echo "No $branch branch yet; using $file from main"
      exit 0
    fi
    [ "$status" -eq 0 ] || exit "$status"
    git fetch --quiet --depth=1 origin "refs/heads/$branch"
    git show FETCH_HEAD:articles.json > "$file.tmp"
    mv "$file.tmp" "$file"
    ;;
  save)
    export GIT_AUTHOR_NAME="github-actions[bot]" GIT_COMMITTER_NAME="github-actions[bot]"
    export GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"
    export GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
    blob=$(git hash-object -w "$file")
    tree=$(printf '100644 blob %s\tarticles.json\n' "$blob" | git mktree)
    commit=$(git commit-tree "$tree" -m "Update feed index")
    git push --quiet --force origin "$commit:refs/heads/$branch"
    ;;
  *)
    echo "usage: $0 load|save" >&2
    exit 64
    ;;
esac
