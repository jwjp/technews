"""Choose the topics of economy news from the meaning of the title together with the keyword rules.

The rules of topics.json see words. They miss a title that names a subject in other words, and a company
name can mislead them. The title vector of embed.py carries the meaning, so a linear model weighs both.
Without vectors the rules decide alone, as they do during collection.

  python scripts/topic_model.py fit    refit from reports/topic-labels.csv, needs scikit-learn
"""
import json
import os
from pathlib import Path

MODEL = Path(__file__).with_name("topic-model.json")
SECTION = "economy"
# Title vectors have length 1, so without this the rules would outweigh them.
VECTOR_WEIGHT = 8
# A further topic needs this probability. The most probable topic is always given.
LIMIT = 0.5
MAX_TOPICS = 3


def cues(names, title, ruled, wanted):
    """Which topics the rules chose, their plain and vague cues, and the topic of the feed."""
    if __package__:
        from .classification import detect, detect_weak
    else:
        from classification import detect, detect_weak
    groups = (ruled, detect(SECTION, title), detect_weak(SECTION, title), wanted)
    return [float(name in group) for group in groups for name in names]


def choose(names, logits):
    """The most probable topics, first the best one. The general topic only stands alone."""
    order = sorted(range(len(names)), key=lambda n: (-logits[n], n))
    found = [names[order[0]], *(names[n] for n in order[1:MAX_TOPICS] if logits[n] >= 0)]
    if len(found) > 1:
        found = [name for name in found if name != names[-1]]
    # The same order as the rules, which the reader shows.
    return [name for name in names if name in found]


def refine(entries):
    """Return better topics for [(title, ruled topics, feed topics)], or None where the rules stay."""
    result = [None] * len(entries)
    if os.getenv("EVENT_VECTORS") != "1" or not entries:
        return result
    try:
        import numpy as np
        if __package__:
            from . import embed
        else:
            import embed
        model = json.loads(MODEL.read_bytes())
        if model["embedding"] != embed.REV:
            raise ValueError("The topic model belongs to other vectors")
        lookup = embed.load(embed.ROOT / "vectors.npz")
        places = [n for n, (title, ruled, _) in enumerate(entries) if ruled and embed.key(title) in lookup]
        if not places:
            return result
        table = np.array([[*(lookup[embed.key(entries[n][0])] * VECTOR_WEIGHT), *cues(model["topics"], *entries[n])]
                          for n in places], dtype=np.float64)
        # Six decimals keep the last digits of different processors out of the decision.
        logits = np.round(table @ np.array(model["weights"]).T + np.array(model["bias"]), 6)
        for n, row in zip(places, logits.tolist()):
            result[n] = choose(model["topics"], row)
    except Exception as exc:
        print("::warning::Economy topics from the rules alone:", type(exc).__name__)
        return [None] * len(entries)
    return result


def labeled():
    """Economy labels with the text they were judged on: [(row, inputs)]."""
    import csv
    with open("reports/topic-inputs.csv", encoding="utf-8-sig", newline="") as file:
        inputs = {row["id"]: row for row in csv.DictReader(file)}
    with open("reports/topic-labels.csv", encoding="utf-8-sig", newline="") as file:
        return [(row, inputs[row["id"]]) for row in csv.DictReader(file) if row["section"] == SECTION and row["id"] in inputs]


def fit():
    """Fit one logistic regression per topic and compare it with the rules on labels it did not see."""
    import csv
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import KFold
    import classification
    import embed
    names = classification.SECTIONS[SECTION]
    sources = {source["id"]: source for source in json.loads(Path("sources.json").read_bytes())}
    # Labels of the frozen independent sample never enter the training.
    rows = [(label, text) for label, text in labeled() if not label["split"].startswith("release")]
    embed.encode([dict(title=text["title"]) for _, text in rows], "topics.npz")
    lookup = embed.load(embed.ROOT / "topics.npz")
    table, ruled = [], []
    for _, text in rows:
        group = [sources[s] for s in text["sources"].split("|") if s in sources and sources[s].get("type") == SECTION]
        found = classification.classify(group or [{"type": SECTION}], text["title"], text["categories"])
        wanted = {topic for source in group for topic in source.get("topics", [])}
        ruled.append(set(found))
        table.append([*(lookup[embed.key(text["title"])] * VECTOR_WEIGHT), *cues(names, text["title"], found, wanted)])
    table = np.array(table, dtype=np.float64)
    main = [set(filter(None, label["main"].split("|"))) for label, _ in rows]
    also = [set(filter(None, label["also"].split("|"))) for label, _ in rows]

    def solve(part):
        weights, bias = [], []
        for name in names:
            # A topic that is acceptable but not central says nothing in either direction.
            use = [n for n in part if name in main[n] or name not in also[n]]
            y = [int(name in main[n]) for n in use]
            if sum(y) < 3:
                weights.append([0.0] * table.shape[1])
                bias.append(-9.0)
                continue
            model = LogisticRegression(C=1.0, max_iter=5000).fit(table[use], y)
            weights.append([round(float(w), 5) for w in model.coef_[0]])
            bias.append(round(float(model.intercept_[0]), 5))
        return np.array(weights), np.array(bias)

    def report(title, predictions):
        for split in [*dict.fromkeys(label["split"] for label, _ in rows), "all"]:
            part = [n for n, (label, _) in enumerate(rows) if split in ("all", label["split"])]
            hit = [bool(main[n] & predictions[n]) if main[n] else predictions[n] <= also[n] for n in part]
            clean = [h and predictions[n] <= main[n] | also[n] for h, n in zip(hit, part)]
            print(f"{title:12} {split:18} hit {sum(hit)}/{len(part)}, clean {sum(clean)}/{len(part)}")

    held_out = [None] * len(rows)
    for train, test in KFold(10, shuffle=True, random_state=0).split(table):
        weights, bias = solve(train)
        for n in test:
            held_out[n] = set(choose(names, (weights @ table[n] + bias).tolist()))
    report("rules", ruled)
    report("held out", held_out)
    weights, bias = solve(range(len(rows)))
    MODEL.write_text(json.dumps(dict(n=len(rows), embedding=embed.REV, topics=names, bias=bias.tolist(),
                                     weights=weights.tolist()), ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf8")
    return rows, ruled, held_out


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["fit"]:
        raise SystemExit(__doc__)
    fit()
