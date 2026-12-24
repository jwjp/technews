"""Veto clearly different events without raising the global similarity floor."""
from functools import lru_cache
import re

AWARD = re.compile(r"시상식|시상(?:…|\s|$)|수상|장관상|혁신상|기술대상|공로상|어워드|어워즈|표창|공모전")
TAG = re.compile(r"^\s*\[[^\]]+\]\s*")
WINNER = re.compile(r"수상|선정|영예|차지|인정|쾌거|등극|받아")
CEREMONY = re.compile(r"시상식|수상자 발표|수상작 발표|시상 행사")
GENERIC = set("대한민국 한국 올해의 올해 대상 수상 선정 시상 기업 기업상 부문 수상자 시상식 공모전 개최 연속 장관상 과기정통부 세계 최초 종합 서비스 혁신상 특별대상".split())
STAGES = [
    re.compile(r"입찰|발주|수주전"),
    re.compile(r"보조금.{0,10}(?:승인|허가)|(?:승인|허가).{0,10}보조금"),
    re.compile(r"준공|완공|개통식"),
]
DIGEST = re.compile(r"^\[(?:위클리|주간뉴스|뉴스 종합|분양캘린더|급등락주 짚어보기)|뉴스 종합")
OUTLOOK = re.compile(r"\[(?:환율|증시|외환|주간증시|주간채권)전망\]")
DEPUTY = re.compile(r"(국토|기재|산업|과기|재경|환경|해수|행안)(?:부)?\s*(?:[12]차관|차관)")
MINISTER = re.compile(r"(국토|기재|산업|과기|재경|환경|해수|행안)(?:부)?\s*장관")
# Distinguish editorial formats, follow-ups and incompatible reporting periods.
FORMAT = re.compile(r"^\[[^]]*(?:칼럼|사설|기고)\]")
APOLOGY = re.compile("고개 숙|사과문|공식 사과|대국민 사과")
INCIDENT = re.compile("해킹|뚫렸|유출|침해사고")
# The word before 해킹 names the victim, except for these.
VICTIM = re.compile(r"([가-힣A-Za-z]{2,}?)(?:도|서|에서)?\s?(?:해킹|뚫렸)")
NOT_VICTIM = re.compile("^(?:대규모|잇단|연이은|추가|모의|연쇄|외부|의심|서버|홈페이지|시스템|북한|중국|이번|금융권|고객|또|거래소|업무|화이트|개인정보|내부|직원|정부)$|서버$|시스템$|사이트$")
FINANCE = re.compile("파이낸싱|대출 약정|금융 약정")
YEARLY = re.compile(r"작년|지난해|연간")
QUARTER = re.compile(r"[1-4]분기")
BUILDER = re.compile(r"[가-힣a-zA-Z]+건설(?!업|사|부)")
PREVIEW = re.compile(r"출시 준비|출시 임박|공개 임박|출시설|출시 정황")
MODEL = re.compile(r"(?:gpt|claude|gemini)[ -]?\d+\.\d+(?: [가-힣a-z]+)?", re.I)
DEBUT = re.compile(r"공개|출시(?:했|한다|…| -|$)")
REACTION = re.compile(r"장관[, ]|차관[, ]|노조[, ]")
MARKET = re.compile("코스피|코스닥|나스닥|원.?달러 환율")
MOVE = re.compile(r"(\d+\.\d+)\s*(?:에\s*)?(?:\(?개장|\(?마감|출발|거래 마쳐)")


@lru_cache(maxsize=12000)
def profile(title):
    raw = TAG.sub("", title)
    words = {w for w in re.findall("[가-힣a-z]{2,}", raw.lower())
             if w not in GENERIC and not w.endswith(("대상","시상식","어워드","수상"))}
    return (bool(AWARD.search(title)), bool(WINNER.search(raw)), bool(CEREMONY.search(raw)),
            frozenset(words), frozenset(i for i, p in enumerate(STAGES) if p.search(raw)),
            frozenset(MARKET.findall(raw)), frozenset(MOVE.findall(raw)))


def incompatible(a, b):
    if a == b:
        return False
    award, win, event, words, steps, markets, closes = profile(a)
    award2, win2, event2, words2, steps2, markets2, closes2 = profile(b)
    if bool(DIGEST.search(a)) != bool(DIGEST.search(b)):
        return True
    if bool(FORMAT.search(a)) != bool(FORMAT.search(b)):
        return True
    if INCIDENT.search(a) and INCIDENT.search(b) and bool(APOLOGY.search(a)) != bool(APOLOGY.search(b)):
        return True
    victims = [{name for name in VICTIM.findall(t) if not NOT_VICTIM.search(name)} for t in (a, b)]
    if all(victims) and not any(name in b for name in victims[0]) and not any(name in a for name in victims[1]):
        return True
    if bool(OUTLOOK.search(a)) != bool(OUTLOOK.search(b)):
        return True
    if all(re.search("재건축|정비사업|도시정비", t) for t in (a, b)):
        firms = [set(BUILDER.findall(t.lower())) for t in (a, b)]
        if all(firms) and firms[0] != firms[1]:
            return True
    for x, y in ((a, b), (b, a)):
        if re.search("쏟아지는 호평|사용 후기|실사용기", x) and (DEBUT.search(y) or MODEL.fullmatch(y)):
            return True
        if PREVIEW.search(x) and not PREVIEW.search(y) and (DEBUT.search(y) or MODEL.fullmatch(y)):
            return True
        if "지방이전" in x and REACTION.search(x) and "지방이전" in y and not REACTION.search(y) and "정부" in y:
            return True
        if re.search("콘퍼런스|컨퍼런스|설명회 개최", x) and re.search("株|특징주|종목NOW", y):
            return True
        if YEARLY.search(x) and not QUARTER.search(x) and QUARTER.search(y) and not YEARLY.search(y):
            return True
        if FINANCE.search(x) and re.search("완공|준공", y) and not FINANCE.search(y):
            return True
        if "수주" in x and "전략 공개" in y and "수주" not in y:
            return True
        if "취약점" in x and "취약점" in y and x.count("·") >= 3 and y.count("·") < 2:
            return True
        if re.search("가결|법안 통과", x) and re.search("대비|입법 촉구|통과 촉구", y) and "가결" not in y:
            return True
        if ("차관" in x and "장관" in y and "장관" not in x and "차관" not in y
                and set(DEPUTY.findall(x)) & set(MINISTER.findall(y))):
            return True
    if markets and markets2 and markets.isdisjoint(markets2) and closes and closes2:
        return True
    if steps and steps2 and steps.isdisjoint(steps2):
        return True
    if markets and markets2 and closes and closes2 and closes.isdisjoint(closes2):
        return True
    if award or award2:
        # Event headers and organizer names alone are not evidence of a shared winner.
        if event != event2 and (win2 if event else win) and not (
                len(words & words2) >= 2 or re.search(r"수상자|\d+곳 선정", b if event else a)):
            return True
        if (award and award2) or (win and win2):
            common = words & words2
            if not common and words and words2:
                return True
            if TAG.match(a) and TAG.match(b) and win != win2 and len(common) < 2:
                return True
        if award != award2 and not (words & words2) and (win or win2):
            return True
    return False
