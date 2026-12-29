"""Measure how often the weekly judges themselves are wrong, on fixed panels of reviewed pairs.

Three panels, none of which is ever drawn again:

  release  100 pairs of reports/independent-release.csv, half same and half different events
  forward  100 pairs of the two evaluations of 28 and 29 December, half and half. Together with `release` it was used to
           choose the other judges and the rule that settles a pair, so its result is a little too good
  weekly   the pairs of the weekly rounds that were reviewed. Most were reviewed because the first judge was unsure or
           differed from the groups, so this panel is harder than a normal week. The other judges were chosen without it

Their answers come from separate reviews by an AI, not by a person. The judges read the pages of the articles, as they
do every week. The result is stored with a fingerprint of the models and the prompts, so that the weekly report can tell
when it no longer applies.

  python scripts/replay_judge.py run <panel> <out.json>    as .github/workflows/judge-panel.yml does, up to four hours
  python scripts/replay_judge.py join <out.json> [...]     write reports/judge-panel.json
"""
import csv
from collections import defaultdict
import json
from pathlib import Path
import random
import sys

if __package__:
    from . import judges
    from .blind_audit import GRAMMAR, MODEL, PANEL, PROMPT, fingerprint, judge, metrics, verdict
    from .evidence import collect
else:
    import judges
    from blind_audit import GRAMMAR, MODEL, PANEL, PROMPT, fingerprint, judge, metrics, verdict
    from evidence import collect

SOURCE = "reports/independent-release.csv"
LINKS = "reports/judge-panel-links.csv"  # these articles have left the archive
CASES = "reports/judge-panel-cases.csv"
SIZE = 50
SIDES = ("left", "right")


def table(path):
    with open(path, encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def panel():
    # Pairs without any resemblance are too easy to tell anything about the judge.
    rows = sorted((r for r in table(SOURCE) if r["same"] in {"0", "1"} and r["stratum"] != "outside, other"),
                  key=lambda r: (r["left"], r["right"]))
    rng = random.Random(20261228)
    links = {r["id"]: r["url"] for r in table(LINKS)}
    return [dict(row, **{side + "_url": links[row[side]] for side in SIDES})
            for answer in "10" for row in rng.sample([r for r in rows if r["same"] == answer], SIZE)]


def panels():
    found = defaultdict(list, release=panel())
    for row in table(CASES):
        found[row["panel"]].append(row)
    return dict(found)


def measure(rows, first=judge, second=None, third=None, look_up=collect, running=None, workers=1):
    found = look_up([dict(id=row[side], title=row[side + "_title"], url=row[side + "_url"]) for row in rows for side in SIDES])
    cases = [[dict(time=row[side + "_published"][:16], title=row[side + "_title"][:180],
                   text=found[row[side]]["text"], links=found[row[side]]["links"]) for side in SIDES] for row in rows]
    answers = judges.read(cases, lambda items: verdict(items, first), second, third, running, workers)
    return [dict(left=row["left"], right=row["right"], expected="A" if row["same"] == "1" else "B",
                 **{k: v for k, v in answer.items() if k not in {"label", "reason"}},
                 final=dict(label=answer["label"], reason=answer["reason"]), evidence=[found[row[side]]["kinds"] for side in SIDES])
            for row, answer in zip(rows, answers)]


def score(answers):
    """Here the reviewed answer is the truth and the judges are what is tested."""
    result = {who: metrics([dict(label="C" if r[who]["label"] == "C" else r["expected"], prediction=r[who]["label"]) for r in answers])
              for who in ("first", "second", "final")}
    same, kappa = judges.agreement([(r["first"]["label"], r["second"]["label"]) for r in answers])
    return dict(pairs=len(answers), metrics=result, agreement=round(same, 4), kappa=kappa and round(kappa, 4))


def run(name):
    ask = judges.asker(PROMPT, GRAMMAR)
    rows = measure(panels()[name], second=ask, third=ask, running=judges.serve, workers=2)
    print("판정 오류율", name, score(rows))
    return dict(judge=fingerprint(), models=[MODEL, judges.SECOND, judges.THIRD], panels={name: dict(score(rows), answers=rows)})


def join(parts):
    if {p["judge"] for p in parts} != {fingerprint()}:
        raise SystemExit("::error::Measured with other models or another prompt")
    found = {name: part for p in parts for name, part in p["panels"].items()}
    return dict(parts[0], panels={name: found[name] for name in panels()})


if __name__ == "__main__":
    if sys.argv[1:2] == ["run"]:
        result, target = run(sys.argv[2]), Path(sys.argv[3])
    elif sys.argv[1:2] == ["join"]:
        result, target = join([json.loads(Path(name).read_bytes()) for name in sys.argv[2:]]), PANEL
    else:
        raise SystemExit(__doc__)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf8", newline="\n")
