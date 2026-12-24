"""Run at the repository root with the same dependencies as event-vectors."""
import csv
import json
from pathlib import Path

import embed
from pair_model import MODEL, train


def records(name):
    with Path("reports",name+".csv").open(encoding="utf8") as file:
        yield from csv.DictReader(file)


def main():
    hours = {(r["left"],r["right"]):r["hours"] for r in records("training-hours")}
    rows = [dict(r,hours=hours[r["left"],r["right"]]) for name in
            ("event-pairs","event-audit","forward-review") for r in records(name)]
    titles = sorted({r[k] for r in rows for k in ("title1","title2")})
    embed.encode([dict(title=t) for t in titles], cache_name="training.npz")
    with embed.np.load(embed.ROOT/"training.npz",allow_pickle=False) as data:
        vectors = dict(zip(data["keys"],data["vectors"]))
    params = train(rows,{t:vectors[embed.key(t)] for t in titles})
    MODEL.write_text(json.dumps(params,indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    main()
