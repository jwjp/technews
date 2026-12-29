"""Recognize reports of one market close or opening. Their titles share little, but the market, day and figures are the same.

A close is an event with a name: the market and the trading day. A title belongs to it when it was published in the
hours after the close, speaks of the index itself, and its figures agree with those of the other reports.
The first 45 minutes of a Korean trading day are such an event too, but there only the direction has to agree.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import re

KOREA = timezone(timedelta(hours=9))
# Market, its names, and the hours of a report in Korean time. New York closes in the Korean morning.
MARKETS = (("kospi", re.compile("코스피|kospi", re.I), 15.5, 19), ("kosdaq", re.compile("코스닥|kosdaq", re.I), 15.5, 19),
           ("won", re.compile("환율|원·달러|원/달러|원달러|원화값"), 15.5, 19),
           ("new york", re.compile("뉴욕 ?증시|나스닥|다우|s&p ?500", re.I), 5, 9))
# Without the word for a close only an early report with a figure counts. Later ones explain or comment.
IMPLIED_HOURS = 1.5
_CLOSE = re.compile(r"마감|거래를? ?마[쳐쳤]|종가")
# The first reports of a Korean trading day. By ten o'clock they are followed by reports of the morning.
OPENING = 9, 9.75
_OPENED = re.compile("개장|출발|장 ?초반|시초가|거래를? ?시작")
# An earlier moment of the day, unless the title goes on to the close.
_EARLIER = re.compile("장중|장 ?초반|개장|출발|오전시황|오후시황")
# Another span of time, another subject, or a question.
_OTHER = re.compile(
    r"선물|전망|예상|주간|이번 ?주|지난 ?주|다음 ?주|내주|내일|월간|올해|내년|올 들어|연간|"
    r"상반기|하반기|야간|마감 ?(?:후|이후|앞두고|직전|임박)|전날|어제|전일|특징주|핫스탁|급등락주|52주|신고가|상장|입성|공모가|"
    r"순매[수도] ?(?:상위|1위)|etf|레버리지|사이드카|서킷브레이커|코인|비트|청약|목표[주가]|리포트|브리핑|컷\]|\?", re.I)
_MOVE = re.compile("하락|상승|급락|급등|↑|↓|내린|내려|오른|올라|약세|강세|보합|후퇴|탈환|회복|내줘|내줬|턱걸이|붕괴|이탈|깨져|지켜|지켰|방어|사수")
_DOWN, _UP = re.compile("하락|급락|↓|내린|내려|약세|후퇴|내줘|내줬|붕괴|이탈|약보합|깨져"), re.compile("상승|급등|↑|오른|올라|강세|탈환|회복|강보합|반등")
_PERCENT = re.compile(r"(\d{1,2}(?:\.\d+)?)\s?%")
_LEVEL = re.compile(r"(?<![\d.])(\d{3,5}(?:\.\d+)?)(?=\s?(?:선|원|에 |로 |으로 |\(|마감|$|…|·|⋯))")
_CLAUSE = re.compile(r"^[^…⋯,·\[]*")
# How far a rounded figure may be from the exact one, in percent points and as a share.
PERCENT_ROOM, LEVEL_ROOM = 1.0, 0.021


def report(title, published):
    """Market and day, change in percent, levels and direction of a title about a close, or None."""
    when = datetime.fromisoformat(published.replace("Z", "+00:00")).astimezone(KOREA)
    text = re.sub(r"(?<=\d),(?=\d{3})", "", title)
    hour = when.hour + when.minute / 60
    names = [(found.start(), name, start, end) for name, pattern, start, end in MARKETS if (found := pattern.search(text))]
    if not names or when.weekday() > (4 if hour > 12 else 5) or _OTHER.search(text):
        return None
    # Of two markets in one title the first is the subject, and what is said of the others does not count.
    (_, name, start, end), *others = sorted(names)
    opening = OPENING[0] <= hour <= OPENING[1] and start > 12
    if not opening and not start <= hour <= end:
        return None
    closed = _CLOSE.search(text)
    for place, *_ in reversed(others):
        text = text[:place] + _CLAUSE.sub("", text[place:], count=1)
    percent = [float(p) for p in _PERCENT.findall(text)]
    level = [float(p) for p in _LEVEL.findall(text)]
    if opening:
        if closed or not (_OPENED.search(text) or (percent or level) and _MOVE.search(text)):
            return None
    elif not closed and _EARLIER.search(text):
        return None
    elif not closed and not (hour <= start + IMPLIED_HOURS and (percent or level) and _MOVE.search(text)):
        return None
    down, up = _DOWN.search(text), _UP.search(text)
    direction = 0 if bool(down) == bool(up) else -1 if down else 1
    return dict(key=(name, when.date().isoformat(), "open" if opening else "close"), percent=percent[:1], level=level[:2], direction=direction)


def agree(a, b):
    """Two reports of one close may round a figure or leave it out, but not contradict each other."""
    if a["key"] != b["key"]:
        return False
    if a["key"][2] == "open":
        # The index moves fast in these minutes, and titles add the figures of single shares.
        return a["direction"] * b["direction"] >= 0
    if a["percent"] and b["percent"] and abs(a["percent"][0] - b["percent"][0]) >= PERCENT_ROOM:
        return False
    if a["level"] and b["level"] and min(abs(x - y) / max(x, y) for x in a["level"] for y in b["level"]) > LEVEL_ROOM:
        return False
    return a["direction"] * b["direction"] >= 0


def closing(rows, news):
    """Pairs (newer, older) of news reports about the same close."""
    days = defaultdict(list)
    for i, row in enumerate(rows):
        if news.intersection(row["sourceIds"]) and (found := report(row["title"], row["publishedAt"])):
            days[found["key"]].append((i, found))
    return {(max(i, j), min(i, j)) for group in days.values() for n, (i, a) in enumerate(group) for j, b in group[:n] if agree(a, b)}
