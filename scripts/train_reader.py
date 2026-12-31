"""Teach the reranker what this archive calls one event. Needs torch and transformers, which publishing does not.

  python scripts/train_reader.py fold <0-4>   train without a fifth of the events and score them, fold-<n>.json
  python scripts/train_reader.py final        train on every reviewed pair and write weights/
  python scripts/train_reader.py export       turn weights/ into reader/model.onnx and compare the two
  python scripts/train_reader.py join <fold.json> [...]   put the held-out scores into reports/pair-training.csv

The base model is the reranker that was used before. The second stage of the pair model must learn from the scores of
folds that did not contain the event, because the final model has seen the answers. .github/workflows/train-reader.yml
runs the folds next to each other, about an hour each. Afterwards publish reader/ as a release, set its address and
digests in rerank.py and run `python scripts/train_pairs.py fit second`.
"""
import csv
import json
import os
from pathlib import Path
import random
import sys
import time

NAME, REVISION = "Alibaba-NLP/gte-multilingual-reranker-base", "9ba3cad4568fc0c9299265c963d1eb11df23840d"
FOLDS, EPOCHS, BATCH, RATE = 5, 3, 16, 2e-5
# Reviewed answers are not certain either.
SOFT = .05
# Later files correct earlier ones. evaluation samples are only listed after a newer one has replaced them.
SOURCES = ("event-audit", "event-pairs", "forward-review", "semantic-holdout", "precision-blind", "precision-check",
           "precision-final", "precision-holdout", "precision-release", "joint-november", "joint-december", "joint-boundary",
           "independent-2026-12", "independent-2026-12b", "independent-2026-12c", "memory-review", "independent-release",
           "independent-2026-12-28", "forward-2026-12-28", "forward-2026-12-29")


def pairs(folder=Path("reports")):
    """Every reviewed pair with both titles, and the event it belongs to."""
    found = {}

    def add(row, same):
        ends = sorted(((row["left"], row.get("left_title") or row.get("title1")), (row["right"], row.get("right_title") or row.get("title2"))))
        found[ends[0][0], ends[1][0]] = dict(left=ends[0][0], right=ends[1][0], a=ends[0][1], b=ends[1][1], same=same)
    for name in SOURCES:
        with (folder / f"{name}.csv").open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                if row["same"] in ("0", "1"):
                    add(row, int(row["same"]))
    with (folder / "weekly-review.csv").open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            if row["reviewed"] in ("A", "B") and tuple(sorted((row["left"], row["right"]))) not in found:
                add(row, int(row["reviewed"] == "A"))
    rows = [found[k] for k in sorted(found)]
    if any(not (r["a"] and r["b"]) for r in rows):
        raise SystemExit("A reviewed pair has no title")
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            x = parent[x]
        return x
    for r in rows:
        parent[find(r["left"])] = find(r["right"])
    events = sorted({find(r["left"]) for r in rows})
    random.Random(0).shuffle(events)
    fold = {event: n % FOLDS for n, event in enumerate(events)}
    return [dict(r, fold=fold[find(r["left"])]) for r in rows]


def train(rows, log):
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup
    torch.set_num_threads(os.cpu_count())
    torch.manual_seed(0)
    rng = random.Random(0)
    tokenizer = AutoTokenizer.from_pretrained(NAME, revision=REVISION)
    model = AutoModelForSequenceClassification.from_pretrained(NAME, revision=REVISION, num_labels=1, dtype=torch.float32)
    optimizer = torch.optim.AdamW(model.parameters(), lr=RATE, weight_decay=.01)
    steps = EPOCHS * (len(rows) // BATCH + 1)
    schedule = get_linear_schedule_with_warmup(optimizer, steps // 10, steps)
    start = time.monotonic()
    model.train()
    for epoch in range(EPOCHS):
        order = rows[:]
        rng.shuffle(order)
        # Titles of similar length share a batch, which saves padding.
        order = [r for k in range(0, len(order), BATCH * 20) for r in sorted(order[k:k + BATCH * 20], key=lambda r: len(r["a"] + r["b"]))]
        batches = [order[k:k + BATCH] for k in range(0, len(order), BATCH)]
        rng.shuffle(batches)
        total = 0
        for batch in batches:
            sides = [(r["a"], r["b"]) if rng.random() < .5 else (r["b"], r["a"]) for r in batch]
            text = tokenizer([a for a, _ in sides], [b for _, b in sides], padding=True, truncation=True, max_length=128, return_tensors="pt")
            goal = torch.tensor([1 - SOFT if r["same"] else SOFT for r in batch])
            loss = torch.nn.functional.binary_cross_entropy_with_logits(model(**text).logits.view(-1).float(), goal)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            schedule.step()
            optimizer.zero_grad()
            total += loss.item()
        print(log, "epoch", epoch, f"loss {total / len(batches):.3f} {time.monotonic() - start:.0f}s", flush=True)
    return model.eval(), tokenizer


def answers(model, tokenizer, rows):
    """Scores as rerank.py asks for them: one pair at a time, the titles in the order of pair_key."""
    import torch
    with torch.no_grad():
        return [round(float(model(**tokenizer(*sorted((r["a"], r["b"])), truncation=True, max_length=192, return_tensors="pt"))
                            .logits.view(-1)[0]), 3) for r in rows]


def auc(rows, scores):
    ranked = sorted(zip(scores, (r["same"] for r in rows)))
    yes = sum(same for _, same in ranked)
    return (sum(n for n, (_, same) in enumerate(ranked, 1) if same) - yes * (yes + 1) / 2) / (yes * (len(ranked) - yes))


def export(model, tokenizer, rows, folder=Path("reader")):
    """Write the ONNX file and check that it answers like the model it came from."""
    import numpy as np
    import onnxruntime as ort
    import torch
    folder.mkdir(exist_ok=True)
    text = tokenizer("가나전자 실적 발표", "가나전자, 3분기 실적 공개", return_tensors="pt")
    names = ["input_ids", "attention_mask"]
    if "token_type_ids" in text:
        names.append("token_type_ids")

    class Plain(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.model = model

        def forward(self, *values):
            return self.model(**dict(zip(names, values))).logits
    # eval() also on the wrapper: the exporter puts back the mode it found, and training mode would blur the check below.
    torch.onnx.export(Plain().eval(), tuple(text[n] for n in names), str(folder / "model.onnx"), input_names=names, output_names=["logits"],
                      dynamic_axes={n: {0: "batch", 1: "length"} for n in names}, opset_version=17, dynamo=False)
    tokenizer.save_pretrained(folder)
    session = ort.InferenceSession(str(folder / "model.onnx"), providers=["CPUExecutionProvider"])
    print("inputs", [i.name for i in session.get_inputs()], "size", (folder / "model.onnx").stat().st_size)
    some = rows[::max(1, len(rows) // 200)]
    wanted = answers(model, tokenizer, some)
    got = []
    for r in some:
        text = tokenizer(*sorted((r["a"], r["b"])), truncation=True, max_length=192, return_tensors="np")
        got.append(float(session.run(None, {i.name: text[i.name].astype(np.int64) for i in session.get_inputs()})[0][0][0]))
    worst = max(abs(a - b) for a, b in zip(wanted, got))
    print(f"{len(some)} pairs, largest difference between the two {worst:.4f}")
    if worst > .01:
        raise SystemExit("The exported model answers differently")


def join(names):
    from train_pairs import TABLE, read
    scores = {}
    for name in names:
        for left, right, value in json.loads(Path(name).read_bytes())["scores"]:
            scores[left, right] = value
    rows = read()
    missing = [r for r in rows if (r["left"], r["right"]) not in scores]
    if missing:
        raise SystemExit(f"{len(missing)} training pairs have no held-out score")
    with TABLE.open("w", encoding="utf8", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(dict(r, reranker=f"{scores[r['left'], r['right']]:.5f}") for r in rows)
    print(len(rows), "pairs updated")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "fold":
        number, rows = int(sys.argv[2]), pairs()
        held = [r for r in rows if r["fold"] == number]
        found = answers(*train([r for r in rows if r["fold"] != number], f"fold {number}"), held)
        print(f"fold {number}: {len(held)} held-out pairs, AUC {auc(held, found):.4f}")
        Path(f"fold-{number}.json").write_text(json.dumps(dict(scores=[[r["left"], r["right"], s] for r, s in zip(held, found)])), encoding="utf8")
    elif sys.argv[1:] == ["final"]:
        rows = pairs()
        for part in train(rows, "final"):
            part.save_pretrained("weights")
    elif sys.argv[1:] == ["export"]:
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        # The published release was exported with this attention.
        model = AutoModelForSequenceClassification.from_pretrained("weights", attn_implementation="eager").eval()
        export(model, AutoTokenizer.from_pretrained("weights"), pairs())
    elif len(sys.argv) > 2 and sys.argv[1] == "join":
        join(sys.argv[2:])
    else:
        raise SystemExit(__doc__)
