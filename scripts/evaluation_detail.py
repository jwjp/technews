"""Where an evaluation finds the errors: by stage, list, outlet and kind of event, and over time.

  python scripts/evaluation_detail.py reports/forward-2026-12-29.csv

A part of a sample is small. Every number therefore comes with its interval, and a part with fewer than FEW reports of
one event is marked as too small, whatever its score is.
"""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
import sys

if __package__:
    from .evaluate_sample import VERSIONS, bootstrap, interval, read, wilson
else:
    from evaluate_sample import VERSIONS, bootstrap, interval, read, wilson

FEW = 30
LISTS = {"reading": "기술 글", "news": "기술 뉴스", "economy-blog": "경제 글", "economy": "경제 뉴스"}
KINDS = (("사진 기사", re.compile(r"\[(?:포토|사진)[^\]]*\]")),
         ("증시·환율 시황", re.compile("코스피|코스닥|환율|나스닥|증시|시황|다우")),
         ("종목·주가", re.compile(r"특징주|목표주?가|주가|상한가|하한가|급등|급락|투자의견|株")),
         ("통계·실적·보고서", re.compile(r"\d\s?%|\d조|\d억|\d만|역대|최대|최저|분기|집계|전망")))
# Below this chance that nothing changed, a drop is reported. Two scores are compared every week, so one false alarm in
# about half a year is accepted.
ALARM = .02
RECENT = 4


def kind(titles):
    """What two titles are about, by the first rule that fits either. Titles of two languages are a translation."""
    if len({bool(re.search("[가-힣]", t)) for t in titles}) == 2:
        return "원문과 번역"
    return next((name for name, pattern in KINDS if any(pattern.search(t) for t in titles)), "그 밖의 소식")


def stages(rows, names, limit=.8):
    """Add a column for every step that a pair has to pass. Pairs outside every step are in the strata `outside`.

    `limit` is JOIN of the last detector."""
    last = names[-1]
    steps = {"후보로 찾음": lambda r: not r["stratum"].startswith("outside")}
    if all("probability" in r for r in rows):
        def reached(limit):
            return lambda r: r["probability"] != "" and float(r["probability"]) >= limit
        steps.update({"확률 0.1 이상 (재순위 모델이 봄)": reached(.1), "확률 0.5 이상": reached(.5), f"확률 {limit:.2g} 이상 (묶기 후보)": reached(limit)})
    steps["한 묶음이 됨"] = lambda r: r[last] == "1"
    return [dict(r, **{name: str(int(r[last] == "1" or step(r))) for name, step in steps.items()}) for r in rows], list(steps)


def origins(path):
    """List and outlets of every article, from the stored collection of the sample, or None."""
    if __package__:
        from .evaluation_archive import FOLDER, read as unpack
    else:
        from evaluation_archive import FOLDER, read as unpack
    known = json.loads(VERSIONS.read_text(encoding="utf8")).get(Path(path).name, {}).get("archive")
    if not known:
        return None
    data, _ = unpack(FOLDER / known["file"])
    types = {s["id"]: s.get("type") or "reading" for s in data["sources"]}
    return {a["id"]: (types[a["sourceIds"][0]], sorted(a["sourceIds"])) for a in data["articles"]}


def percent(value, spread=None):
    if value != value:
        return "-"
    return f"{value:.1%}" + (f" ({spread[0]:.1%}~{spread[1]:.1%})" if spread and spread[0] == spread[0] else "")


def recall(rows, pools, name):
    drawn = Counter(r["stratum"] for r in rows if r["same"] in {"0", "1"})
    found = Counter()
    for r in rows:
        if r["same"] == "1":
            found[r[name]] += pools[r["stratum"]] / drawn[r["stratum"]]
    return found["1"] / (found["0"] + found["1"]) if found else math.nan


def part(rows, pools, all_rows, name, rounds):
    """One line for a part of the sample. Weights come from the whole sample, because the strata were drawn from it."""
    drawn = Counter(r["stratum"] for r in all_rows if r["same"] in {"0", "1"})
    weight = {s: pools[s] / drawn[s] for s in pools if drawn[s]}
    same = [r for r in rows if r["same"] == "1"]
    linked = [r for r in rows if r["same"] in {"0", "1"} and r[name] == "1"]
    hits = sum(r["same"] == "1" for r in linked)
    total = sum(weight[r["stratum"]] for r in same)
    value = sum(weight[r["stratum"]] for r in same if r[name] == "1") / total if total else math.nan
    spread = None
    if same:
        # Pools of this part, so that every pair keeps its weight.
        judged = Counter(r["stratum"] for r in rows if r["same"] in {"0", "1"})
        own = {s: weight[s] * n for s, n in judged.items()}
        spread = interval([d[1] for d in bootstrap([r for r in rows if r["same"] in {"0", "1"}], own, [name], rounds)[name]])
    return (f"{len(same)} | {percent(value, spread)} | {hits}/{len(linked)}"
            + (f" ({percent(wilson(hits, len(linked))[0])}~{percent(wilson(hits, len(linked))[1])})" if linked else "")
            + f" | {'표본 부족' if len(same) < FEW else ''} |")


def detail(path, rounds=2000):
    rows, pools = read(path)
    names = [n for n in ("before", "after") if n in rows[0]]
    lines = ["| 단계 | 여기까지 온 같은 사건 (95%) |", "|---|---:|"]
    recorded = json.loads(VERSIONS.read_text(encoding="utf8")).get(Path(path).name, {}).get("detectors", {})
    staged, steps = stages(rows, names, recorded.get(names[-1], {}).get("join", .8))
    draws = bootstrap(staged, pools, steps, rounds)
    for step in steps:
        lines.append(f"| {step} | {percent(recall(staged, pools, step), interval([d[1] for d in draws[step]]))} |")
    where = origins(path)
    lines += ["", "| 나눈 기준 | 같은 사건 | 재현율 (95%) | 묶은 쌍의 정밀도 (95%) | |", "|---|---:|---:|---:|---|"]
    last = names[-1]
    groups = defaultdict(list)
    for r in rows:
        if where:
            found = {where[r[side]][0] for side in ("left", "right")}
            groups["목록", LISTS[min(found)] if len(found) == 1 else "두 목록에 걸침"].append(r)
        groups["유형", kind([r["left_title"], r["right_title"]])].append(r)
    if where:
        same = Counter(s for r in rows if r["same"] == "1" for s in {s for side in ("left", "right") for s in where[r[side]][1]})
        for outlet, n in same.most_common(6):
            groups["매체", outlet] = [r for r in rows if outlet in {s for side in ("left", "right") for s in where[r[side]][1]}]
    for (axis, name), mine in sorted(groups.items(), key=lambda x: (x[0][0], -sum(r["same"] == "1" for r in x[1]), x[0][1])):
        if any(r["same"] == "1" for r in mine):
            lines.append(f"| {axis}: {name} | " + part(mine, pools, rows, last, rounds))
    small = sum("표본 부족" in line for line in lines)
    lines += ["", f"같은 사건이 {FEW}쌍보다 적은 {small}개 항목은 차이를 통계적으로 확정할 수 없다. 매체는 한 쌍의 두 글 중 하나라도 그 매체면 센다."]
    return "\n".join(lines)


def fisher(bad, n, bad_before, n_before):
    """The chance of at least `bad` errors among `n`, if the errors of both periods were spread at random."""
    total, errors = n + n_before, bad + bad_before
    ways = math.comb(total, errors)
    return sum(math.comb(n, k) * math.comb(n_before, errors - k) for k in range(bad, min(n, errors) + 1) if errors - k <= n_before) / ways


def trend(batches, label):
    """Lines about the rounds one by one, and a warning when the last ones are worse than those before.

    Only rounds of the newest protocol are compared, because another way to judge moves the scores by itself.
    `label` returns the answer that counts for a pair.
    """
    newest = max((b.get("protocol") or 0 for b in batches), default=0)
    rounds = [b for b in batches if (b.get("protocol") or 0) == newest]
    lines = [f"\n### 회차별 추이 · 판정 방식 {newest}", "", "| 회차 | 규칙 | 쌍 | 같은 사건 | 정밀도 | 재현율 | 보류 |", "|---|---|---:|---:|---:|---:|---:|"]
    cells = []
    for b in rounds:
        c = Counter((label(b, p), p["prediction"]) for p in b["pairs"])
        cells.append(c)
        tp, fp, fn = c["A", "A"], c["B", "A"], c["A", "B"]
        lines.append(f"| {b['date'][:16]} | {b.get('rules', '-')} | {len(b['pairs'])} | {tp + fn} | {tp}/{tp + fp} | {tp}/{tp + fn} "
                     f"| {sum(n for (answer, _), n in c.items() if answer == 'C')} |")
    late, early = cells[-RECENT:], cells[:-RECENT]
    if not early:
        return lines + ["", f"비교하려면 같은 방식의 회차가 {RECENT + 1}번 이상 필요합니다. 지금은 {len(rounds)}번이라 나빠졌는지 판단하지 않습니다."]
    for name, bad, good in (("정밀도", ("B", "A"), ("A", "A")), ("재현율", ("A", "B"), ("A", "A"))):
        (x, a), (y, b) = ((sum(c[bad] for c in side), sum(c[good] for c in side)) for side in (late, early))
        if min(x + a, y + b) < FEW:
            lines.append(f"\n{name}: 최근 {x + a}쌍, 이전 {y + b}쌍. {FEW}쌍보다 적어 변화를 통계적으로 확정할 수 없습니다.")
            continue
        chance = fisher(x, x + a, y, y + b)
        text = f"{name} 최근 {len(late)}회 {a}/{x + a}, 이전 {len(early)}회 {b}/{y + b}, 우연일 확률 {chance:.1%}"
        lines.append(f"::warning::성능 저하 의심: {text}" if chance < ALARM else f"\n{text}: 뚜렷한 저하 없음")
    return lines


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    for name in sys.argv[1:]:
        print(detail(name))
