"""Tell announcements and daily market reports from news by the meaning of the headlines.

Several publishers print the same announcement, so coverage alone does not make it news, and a list of
words never ends. A linear model on the title vectors of embed.py learns the difference from the labeled
stories in reports/news-value.csv. Without vectors the word rules of highlights.py decide.

  python scripts/news_value.py fit    refit from the labels, needs scikit-learn
"""
import json
import os
from pathlib import Path

MODEL = Path(__file__).with_name("news-value.json")
LABELS = Path("reports/news-value.csv")
VECTOR_WEIGHT = 8
SEPARATOR = " ¦ "
# promo: a company or agency presenting itself. market: a daily report about prices.
ROUTINE = {"promo", "market"}


class Reader:
    """Judge groups of headlines by the average of their vectors."""

    def __init__(self, titles):
        import numpy as np
        if __package__:
            from . import embed
        else:
            import embed
        model = json.loads(MODEL.read_bytes())
        if model["embedding"] != embed.REV:
            raise ValueError("The model belongs to other vectors")
        lookup = embed.load(embed.ROOT / "vectors.npz")
        self.np = np
        self.table = np.array([lookup[embed.key(title)] for title in titles], dtype=np.float64)
        self.weights, self.bias = np.array(model["weights"]), model["bias"]

    def routine(self, group):
        """The probability that these headlines are an announcement or a daily market report."""
        logit = float(self.table[group].mean(0) @ self.weights) * VECTOR_WEIGHT + self.bias
        # Rounded, so that the last digits of different processors do not change the order.
        return round(1 / (1 + float(self.np.exp(-logit))), 5)

    def closeness(self, a, b):
        x, y = self.table[a].mean(0), self.table[b].mean(0)
        return round(float(x @ y / self.np.sqrt((x @ x) * (y @ y))), 5)


def reader(titles):
    """Return a Reader, or None where vectors are not in use or one is missing."""
    if os.getenv("EVENT_VECTORS") != "1" or not titles:
        return None
    try:
        return Reader(titles)
    except Exception as exc:
        print("::warning::Top stories from the word rules alone:", type(exc).__name__)
        return None


def fit():
    import csv
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import KFold
    import embed
    from highlights import routine
    with LABELS.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    groups = [row["titles"].split(SEPARATOR) for row in rows]
    embed.encode([dict(title=title) for group in groups for title in group], "value.npz")
    lookup = embed.load(embed.ROOT / "value.npz")
    table = np.array([np.mean([lookup[embed.key(t)] for t in group], 0) for group in groups], dtype=np.float64) * VECTOR_WEIGHT
    y = np.array([row["kind"] in ROUTINE for row in rows])
    solve = lambda part: LogisticRegression(C=0.3, max_iter=5000).fit(table[part], y[part])
    held_out = np.zeros(len(rows))
    for train, test in KFold(10, shuffle=True, random_state=1).split(table):
        held_out[test] = solve(train).predict_proba(table[test])[:, 1]
    print(f"{len(rows)} stories, AUC held out {roc_auc_score(y, held_out):.3f}, word rules {roc_auc_score(y, [routine(g) for g in groups]):.3f}")
    model = solve(np.arange(len(rows)))
    MODEL.write_text(json.dumps(dict(n=len(rows), embedding=embed.REV, bias=round(float(model.intercept_[0]), 5),
                                     weights=[round(float(w), 5) for w in model.coef_[0]]), separators=(",", ":")) + "\n", encoding="utf8")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["fit"]:
        raise SystemExit(__doc__)
    fit()
