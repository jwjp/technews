"""Print one tab-separated issue title and body per site that keeps failing."""
import json
import sys
from urllib.parse import urlsplit

if __package__:
    from .data_paths import LOCAL_ARTICLES
    from .fetch_feeds import REPORT_FAILURES
else:
    from data_paths import LOCAL_ARTICLES
    from fetch_feeds import REPORT_FAILURES


def reports(document: dict) -> list[tuple[str, str]]:
    hosts = {source["id"]: urlsplit(source["url"]).hostname for source in document["sources"]}
    failing: dict[str, list[str]] = {}
    for item in document["sourceHealth"]:
        # A feed that works again must not reopen an issue the owner has closed.
        if not item["ok"] and not item.get("quiet") and item.get("recentFailures", 0) >= REPORT_FAILURES:
            failing.setdefault(hosts[item["id"]], []).append(
                f"{item['id']} {item['recentFailures']}/{len(item['recentChecks'])}회")
    return [(f"[RSS] {host} 반복 수집 실패",
             f"최근 수집에서 실패한 횟수: {', '.join(feeds)}. 수집 상태와 보관 현황을 확인하세요.")
            for host, feeds in failing.items()]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    for title, body in reports(json.loads(LOCAL_ARTICLES.read_text(encoding="utf-8"))):
        print(title, body, sep="\t")
