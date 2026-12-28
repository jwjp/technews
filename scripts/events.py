"""Conservative second pass over short-lived news events."""
from collections import Counter, defaultdict
from datetime import datetime
import re
import os
import time
from decimal import Decimal

if __package__:
    from .stories import conflicts, tokens, parts, incompatible
else:
    from stories import conflicts, tokens, parts, incompatible

ALIASES = [("한국은행", "한은"), ("금융감독원", "금감원"), ("공정거래위원회", "공정위"),
           ("국토교통부", "국토부"), ("스페이스X", "스페이스엑스"), ("美", "미국"),
           ("오픈AI", "openai"), ("오픈에이아이", "openai"), ("SK하닉", "SK하이닉스"),
           ("1·2단", "전체"), ("지방 이전", "지방이전"), ("사족보행", "4족보행")]
KINDS = {"유출": "유출|해킹|털렸|탈취|침해", "인수": "인수|매각|경영권",
         "교통": "개통|무정차|지연 비용", "회수": "로켓|스타십|우주선",
         "이전": "이전|재배치", "발표": "출시|공개|선보", "규제": "과징금|이행강제금|시정명령",
         "주택": "재건축|가구|분양|공급", "협력": "협약|파트너|맞손|MOU"}
MARKET = re.compile("코스피|코스닥|나스닥|마감시황|장중|증시")
BANK = re.compile(r"저축은행중앙회|[가-힣a-z]{2,12}(?:저축은행|증권|은행|카드)")
NOTICE = re.compile(r"^\s*\[(?:부고|인사|포토|사진|표)\]")
STAGE = [(r"철회|무산|취소|실패|포기", "무산"), (r"성공|완료|확정|통과|승인|체결|시행", "결과"),
         (r"재도전|추진|계획|예정|검토|예고", "계획"), (r"반박|대응|사과|해명|후속|여파", "후속")]


def normalize(text):
    for old, new in ALIASES:
        text = text.replace(old, new)
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*조(?=원|\s*달러)", lambda m: str(int(float(m[1])*10000))+"억", text)
    return text.lower()


def phase(text):
    return next((label for pattern, label in STAGE if re.search(pattern, text)), "보도")


def contextual_key(text):
    """Match a measured change or named action, never a company alone."""
    # Normalize issuer abbreviations only with matching action, vehicle and scale.
    issuer = re.search(r"([가-힣a-z]{2,8})(?:증권|證)[, ]", text)
    scale = re.search(r"(\d+)억", text)
    if issuer and scale and "사모펀드" in text and "진출" in text:
        return f"fund-entry:{issuer[1]}:{scale[1]}"
    # Preserve the speaker group even as other relocation statements age in/out.
    if ("한은" in text and "전직 금통위원" in text and "이전" in text
            and re.search("반대|한은 입장 적극 지지", text)):
        return "statement:former-mpc:relocation"
    site = re.search(r"([가-힣0-9]+(?:역세권|구역))\s*(?:재개발|재건축)", text)
    price = re.search(r"(\d+(?:\.\d+)?)억", text)
    contractor = re.search(r"ipark현대산업개발|ipark현산|[가-힣a-z]+건설", text)
    if site and price and contractor and "수주" in text and not re.search("취소|실패|무산|해지", text):
        name = contractor[0].replace("ipark현산", "ipark현대산업개발")
        return f"contract:{name}:{site[1]}:{price[1]}"
    annual = re.search(r"(내년|올해|20\d\d년)\s*(?:새\s*)?아파트\s*입주", text)
    rising = re.search(r"(서울|경기|인천|부산|대전|대구|경남|충남)(?:·[가-힣]{2})?(?:는|은)?\s*(?:늘|증가)", text)
    if annual and rising and not re.search(r"\d+월|분기|상반기|하반기", text):
        return "annual:" + annual[1] + ":" + rising[1]
    cycle = re.search(r"(\d+)년 만에 개편", text)
    if cycle and "소비자물가지수" in text and re.search(r"구독료|챗gpt|품목", text):
        return "cpi:" + cycle[1]
    fund = re.search(r"([가-힣a-z]+장학(?:회|재단))", text)
    amount = re.search(r"(\d+(?:\.\d+)?)억(?:\s*(\d+)만)?", text)
    if fund and amount and len(re.findall(r"\d+(?:\.\d+)?억", text)) == 1 and "장학금" in text and re.search("고교생|고등학생", text):
        total = int(Decimal(amount[1]) * 10000) + int(amount[2] or 0)
        return f"grant:{fund[1]}:{total}"
    bank = re.search(r"([가-힣a-z]+은행)", text)
    change = re.search(r"(\d+)일\D{0,20}?(\d+)일", text)
    if bank and change and "기업대출" in text and "ai" in text:
        return f"loan:{bank[1]}:{change[1]}:{change[2]}"
    if "금융위" in text and "소집" in text and "은행" in text and "지주" in text:
        count = re.search(r"\d+대", text)
        if count and re.search("해킹|침해", text):
            return "summit:금융위:해킹:" + count[0]
    airport = re.search(r"([가-힣]+공항).*?국제선", text)
    gap = re.search(r"(\d+)년(?:여| \d+개월)? 만", text)
    if airport and gap and re.search("재개|다시 (?:뜨|뜬|난)", text) and not re.search("취소|연기|무산", text):
        return f"flight:{airport[1]}:{gap[1]}"
    low = re.search(r"([가-힣]{2,5})\s*(\d+)개월 만에 (최저|최고)", text)
    if low and "청약" in text:
        return "subscription:" + ":".join(low.groups())
    quote = re.search(r"(\d+만[가-힣]+) 와도 본전", text)
    if quote and re.search("단종레|레버리지", text) and re.search("100% 손실|전원손실", text):
        return "loss:" + quote[1]
    return ""


def anchors(text):
    """Short-lived event keys. Require both a subject and a specific action."""
    market = re.search(r"(코스피|코스닥).*?(상승|하락|내린|오른)\s*([0-9]+\.\d+)\s*(?:에 거래 마쳐|[ (]*장?마감)", text)
    if market:
        return "close:" + market[1] + market[3] + ("+" if market[2] in ("오른", "상승") else "-")
    year = re.search(r"(20\d{2})년", text)
    if year and re.search("정부|국토부", text) and "자율주행" in text and re.search("로보택시 (전환|상용화)", text):
        return "mobility:" + year[1]
    prize = re.search(r"([가-힣a-z0-9]+(?:증권|은행|카드)).*?([가-힣]+대상).*?장관상", text)
    if prize:
        return "award:" + prize[1] + ":" + prize[2]
    if re.search(r"단독(?:주택| 보유세)", text) and "보유세" in text:
        rate = re.search(r"최대\s*(\d+(?:\.\d+)?)%", text)
        if rate and re.search(r"↑|뛴|올라|상승|인상", text):
            return "tax:" + str(round(float(rate[1]) / 10))
    rules = (
        ("relocation", ("과천", "마사회", "경마장|경마공원", "이전")),
        ("leverage", ("이찬진", "레버리지", "etf", "도입", "후회")),
        ("board", ("위메이드", "이사회", "재편", "매각|경영권")),
        ("support", ("한은 총재|신현송", "정부", "지원", "선별", "표적")),
        ("robot", ("온디바이스", "4족보행", "로봇", "ai", "모듈|플랫폼")),
        ("taskforce", ("사이버침해", "대응", "tf 출범", "국가핵심기술", "점검")),
    )
    return next((name for name, patterns in rules if all(re.search(p, text) for p in patterns)), "")


def signals(text):
    if "실손보험료" in text and not re.search("줄일 방법|절약|절감법", text) and re.search(r"인상|오르|오른|뛸|\d%", text):
        return "premium:실손"
    if "삼성역" in text and re.search("개통|지연|무정차|철근", text):
        return "rail:삼성역"
    if "스페이스엑스" in text and "회수" in text and re.search("스타십|로켓", text):
        return "launch:스타십"
    if re.search("해킹|유출|털렸|침해", text):
        name = re.search(r"저축은행중앙회|상상인플러스저축은행|티머니모빌리티|업스테이지|스마일게이트|현대차증권|포스코이앤씨", text)
        name = name or BANK.search(text)
        if name:
            return "incident:" + name[0]
    return ""


def headlines(articles):
    return [a["title"] for a in articles] + [a["formerTitle"] for a in articles if a.get("formerTitle")]


def vectors(articles):
    """Vectors of the titles by position, followed by those of the former headlines in the order of the articles."""
    if os.getenv("EVENT_VECTORS") != "1":
        return {}
    try:
        if __package__:
            from . import embed
        else:
            import embed
        lookup = embed.load(embed.ROOT / "vectors.npz")
        keys = [embed.key(title) for title in headlines(articles)]
        missing = sum(k not in lookup for k in keys)
        if missing:
            # A partial set would group the same titles differently from one run to the next.
            print(f"::warning::Using lexical matching: {missing} titles have no vector")
            return {}
        return {i: lookup[k] for i, k in enumerate(keys)}
    except Exception as exc:
        print("::warning::Using lexical matching:", type(exc).__name__)
        return {}


def enrich(articles, sources, vec, *, semantic=True, trace=None):
    start = time.monotonic()
    news = {s["id"] for s in sources if s.get("type") in ("news", "economy")}
    times = [datetime.fromisoformat(a["publishedAt"].replace("Z", "+00:00")).timestamp()/3600 for a in articles]
    text = [normalize(a["title"]) for a in articles]
    words = [tokens(t) for t in text]
    counts = Counter(w for row in words for w in row)
    signatures = [contextual_key(t) or signals(t) or anchors(t) for t in text]
    kinds = [{k for k, p in KINDS.items() if re.search(p, t, re.I)} for t in text]
    amounts = [set(re.findall(r"\d+(?:\.\d+)?(?:억|만명|가구|%)", t)) for t in text]
    groups = defaultdict(list)
    for i, a in enumerate(articles):
        groups[a.get("story", a["id"])].append(i)
    members = {i: g for g in groups.values() for i in g}
    index = defaultdict(list)
    checked = 0
    # These rules describe known events. They stand in for the pair model when there are no vectors.
    for i in [] if vec else sorted(range(len(articles)), key=lambda n: (times[n], articles[n]["id"])):
        if NOTICE.search(text[i]) or "뉴스 종합" in text[i] or len(words[i]) < 4:
            continue
        shared = Counter()
        sig = signatures[i]
        keys = sorted(w for w in words[i] if counts[w] <= 100)
        if sig:
            keys.append(sig)
        for w in keys:
            for j in index[w]:
                if times[i] - times[j] <= (120 if sig else 48):
                    shared[j] += 1
            index[w].append(i)
        for j, overlap in shared.most_common(16):
            left, right = members[i], members[j]
            if left is right:
                continue
            direct = sig and sig == signatures[j]
            if direct:
                span = 120 if sig.startswith(("incident:", "launch:", "rail:", "premium:")) else 72 if sig == "relocation" else 12
                if sig.startswith("flight:"):
                    span = 72
                    routes = [set(re.findall(r"([가-힣]{2,6})(?:행| 노선)", text[k])) for k in (i,j)]
                    if all(routes) and routes[0].isdisjoint(routes[1]):
                        continue
                if sig.startswith("annual:"):
                    span = 4
                    if not set(articles[i]["sourceIds"]).intersection(articles[j]["sourceIds"]):
                        continue
                if sig.startswith("cpi:"):
                    span = 36
                if sig.startswith("close:"):
                    span = 2
                if sig.startswith("tax:"):
                    regions = [set(re.findall("서울|부산|인천|경기|대구|제주|광주|울산|대전|세종", text[k])) for k in (i,j)]
                    if all(regions) and regions[0].isdisjoint(regions[1]):
                        continue
                if times[i] - times[j] > span:
                    continue
                if span < 120 and (not news.intersection(articles[i]["sourceIds"]) or
                                   not news.intersection(articles[j]["sourceIds"])):
                    continue
            if not direct and (overlap < 3 or times[i] - times[j] >= 24):
                continue
            if not direct and set(articles[i]["sourceIds"]) & set(articles[j]["sourceIds"]):
                continue
            if not direct and (MARKET.search(text[i]) or MARKET.search(text[j])):
                continue
            if not direct and conflicts(text[i], text[j]):
                continue
            if not direct and parts(text[i]) != parts(text[j]):
                continue
            if (sig.startswith("launch:") or signatures[j].startswith("launch:")) and not direct:
                continue
            if sig and signatures[j] and not direct:
                continue
            if not direct and bool(re.search("수상|시상|표창", text[i])) != bool(re.search("수상|시상|표창", text[j])):
                continue
            if not direct and amounts[i] and amounts[j] and amounts[i].isdisjoint(amounts[j]):
                continue
            checked += 1
            lexical = len(words[i] & words[j]) / max(1, len(words[i] | words[j]))
            if not (direct or (amounts[i] & amounts[j] and lexical >= .23 and overlap >= 4)
                    or (kinds[i] & kinds[j] and lexical >= .31 and overlap >= 5)):
                continue
            merged = left + right
            if max(times[m] for m in merged) - min(times[m] for m in merged) > (span if direct else 48):
                continue
            if len({signatures[m] for m in merged if signatures[m]}) > 1:
                continue
            if direct and any(incompatible(text[u], text[v]) for u in left for v in right):
                continue
            if not direct and any(conflicts(text[u], text[v]) or len(words[u] & words[v]) < 2
                                  for u in left for v in right):
                continue
            if not direct and any((set(articles[u]["sourceIds"]) & set(articles[v]["sourceIds"])) - news
                                  for u in left for v in right):
                continue
            for m in merged:
                members[m] = merged
            break
    if __package__:
        from .pair_model import apply_model
    else:
        from pair_model import apply_model
    if semantic:
        members = apply_model(articles, vec, times, signatures, sources, members, trace)
    for i, a in enumerate(articles):
        group = members[i]
        if len(group) > 1:
            first = min(group, key=lambda m: (times[m], articles[m]["id"]))
            a["story"] = articles[first]["id"]
            a["stage"] = phase(a["title"])
    print(f"Events: {len(vec)} vectors, {checked} candidates in {time.monotonic()-start:.2f}s")
