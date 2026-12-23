#!/usr/bin/env bash
# Check the exact commit before advancing main with GITHUB_TOKEN.
set -euo pipefail
branch="automation/$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-$(git rev-parse --short HEAD)"
sha=$(git rev-parse HEAD)
case "$(git diff --name-only HEAD^ HEAD | grep -Ev '^(sources[.]json|site/data/(candidates|source_catalog)[.]json)$' || true)" in
  "") ;;
  *) echo "Unexpected automation changes"; exit 1 ;;
esac
git push origin "HEAD:refs/heads/$branch"
trap 'git push origin --delete "$branch" || true' EXIT
gh workflow run browser.yml --ref "$branch"
for attempt in {1..60}; do
  status=$(gh run list --workflow browser.yml --branch "$branch" --commit "$sha" --event workflow_dispatch --json conclusion --jq '.[0].conclusion // ""')
  case "$status" in
    success)
      # Publish the result of the completed check for the exact staged SHA.
      run=$(gh run list --workflow browser.yml --branch "$branch" --commit "$sha" --event workflow_dispatch --status success --json url --jq '.[0].url')
      test -n "$run"
      gh api --silent -X POST "repos/$GITHUB_REPOSITORY/statuses/$sha" -f context=browser -f state=success -f target_url="$run"
      git push origin HEAD:main
      exit 0 ;;
    "") sleep 5 ;;
    *) echo "Checks failed: $status"; exit 1 ;;
  esac
done
exit 1
