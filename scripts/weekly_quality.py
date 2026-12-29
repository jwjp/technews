"""Write a weekly sample for editorial review to the Actions summary."""
from collections import defaultdict
from datetime import datetime, timedelta
from html import escape
from ipaddress import ip_address
import json
from pathlib import Path
import random
import socket
import subprocess
from urllib.parse import urlsplit

from build_site import is_trial
from classification import reclassify, sections_of
from stories import assign_stories
from quality_gate import inspect, describe
from highlights import highlights


def probe(url):
    # Pin the public destination and leave redirects for manual review.
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.port not in (None, 443) or parsed.username is not None:
            return "skip"
        host = parsed.hostname.encode("idna").decode()
        address = socket.gethostbyname(host)
        if not ip_address(address).is_global:
            return "skip"
        result = subprocess.run(["curl", "-q", "-s", "--head", "--noproxy", "*", "--proto", "=https",
                                 "--resolve", f"{host}:443:{address}", "--max-time", "6", "-o", "/dev/null",
                                 "-w", "%{http_code}", "--", url], capture_output=True, text=True, timeout=8)
        return result.stdout if result.returncode == 0 else "unreachable"
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return "unreachable"


def main():
    data = json.loads(Path(".local/articles.json").read_bytes())
    # The same rows as the published build. Word rarity and the reranker cache depend on them.
    articles, sources = [a for a in data["articles"] if not is_trial(a)], data["sources"]
    reclassify(articles, sources)
    baseline = [dict(a) for a in articles]
    assign_stories(baseline, sources, semantic=False)
    highlights(baseline, sources)
    assign_stories(articles, sources)
    since = datetime.fromisoformat(data["generatedAt"]) - timedelta(days=7)
    kinds = {s["id"]: s.get("type") for s in sources}
    health = {s["id"]: s for s in data.get("sourceHealth", [])}
    groups, outlets = defaultdict(list), defaultdict(list)
    for item in articles:
        for sid in item["sourceIds"]:
            outlets[sid].append(item)
        if datetime.fromisoformat(item.get("firstSeenAt") or item["publishedAt"]) >= since:
            for section in sections_of(kinds[s] for s in item["sourceIds"]):
                groups[section].append(item)
    print("## 출처별 최근 수집 성공률 · 7일 발행 수 · 보관 글 중 중복 보도 비율 · 최신 발행일")
    print("<pre>")
    for source in sources:
        sid = source["id"]
        rows = outlets[sid]
        checks = health.get(sid, {}).get("recentChecks", "").replace("-", "")
        success = f"{checks.count('1') / len(checks):.0%}" if checks else "-"
        freq = sum(datetime.fromisoformat(a["publishedAt"]) >= since for a in rows)
        dup = sum("story" in a or len(a["sourceIds"]) > 1 for a in rows)
        latest = max((a["publishedAt"] for a in rows), default="-")
        print(escape(source["name"]), success, freq, f"{dup}/{len(rows)}", latest[:10])
    print("</pre>")
    stories = highlights(articles, sources)
    current, errors = inspect(data, articles, stories, None)
    from event_score import report_pairs
    current["events"] = report_pairs(articles)
    for error in errors:
        print("::warning::" + error)
    from blind_audit import GRAMMAR, PROMPT, audit
    from judges import asker, serve
    from quality_history import load, lost
    past = load()
    history = past["history"]
    from evidence import collect
    from pair_model import version
    from reserve import LOCAL, checked, report, usable
    queue = checked(json.loads(LOCAL.read_bytes())) if LOCAL.exists() else {"pairs": []}
    ready = usable(queue, {a["id"] for a in articles}, version())
    if len(ready) < len(queue["pairs"]):
        print(f"::notice::대기열 {len(queue['pairs'])}쌍 가운데 {len(queue['pairs']) - len(ready)}쌍은 기사가 보관본에서 빠졌고 지금 모델의 예측이 없어 쓰지 않음")
    blind = audit(articles, data["generatedAt"], past["blind"], second=asker(PROMPT, GRAMMAR), third=asker(PROMPT, GRAMMAR),
                  running=serve, workers=2, baseline=baseline, look_up=collect, kinds=kinds, reserve=ready)
    report(queue)
    if history:
        last = history[-1]
        for field, threshold in (("other", .05), ("sources", -.15)):
            for key, value in current[field].items():
                change = value - last[field].get(key, value)
                if (change > threshold if threshold > 0 else change < threshold):
                    name = {"other": "분야가 기타인 글", "sources": "수집 성공률"}[field]
                    print(f"::warning::지난 점검보다 달라짐: {key} {name} {change:+.1%}")
    history = history + [dict(current, date=data["generatedAt"])]
    if missing := lost(past, {"history": history, "blind": blind}):
        raise SystemExit("::error::Earlier rounds are missing from the new record: " + ", ".join(missing))
    print(f"이어 온 이력: 품질 점검 {len(past['history'])} → {len(history)}회, 독립 평가 {len(past['blind'])} → {len(blind)}회")
    print("## 최근 점검 추이 · 고정 평가 표본")
    for row in history[-13:]:
        print("-", row["date"], describe(row), f"중복 기사 포함 묶음 {row['duplicate']:.1%}")
    review = {"blind": blind, "history": history, "generatedAt": data["generatedAt"],
              "checkpoint": subprocess.check_output(["git", "rev-parse", "refs/technews/feed-data"], text=True).strip(),
              "sample": [], "highlights": stories[:10]}
    rng = random.Random(data["generatedAt"])
    for section, rows in sorted(groups.items()):
        def labels(a):
            return a.get("topicsBySection", {}).get(section, a["topics"])
        print(f"### {section} · 신규 기타 {sum(not labels(a) for a in rows)}/{len(rows)}")
        print("<pre>")
        for i, item in enumerate(rng.sample(rows, min(10, len(rows)))):
            code = probe(item["url"]) if i < 5 else "-"
            review["sample"].append({"section": section, "topics": labels(item), "http": code,
                                     **{key: item[key] for key in ("id", "title", "url", "publishedAt", "sourceIds")}})
            print(item["id"], code, escape(item["title"]), escape(", ".join(labels(item)) or "기타"))
        print("</pre>")
    print("HTTP HEAD 표본에서 404·410은 삭제 후보입니다. 리디렉션과 차단 응답은 확인이 필요합니다.")
    print("### 주요 소식 상위 10건 검토")
    print("<pre>")
    Path(".local/review.json").write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf8")
    for story in review["highlights"]:
        print(escape(story["topic"]), escape(" / ".join(a["title"] for a in story["articles"][:3])))
    print("</pre>")


if __name__ == "__main__":
    main()
