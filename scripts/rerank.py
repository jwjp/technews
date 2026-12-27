"""Score the pairs of titles that the first stage did not rule out, reusing earlier scores.

The model (gte-multilingual-reranker-base, Apache-2.0) reads both titles together. It runs once per pair.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import time

import numpy as np

if __package__:
    from .pair_model import SECOND_LOOK, evidence_pairs, first_stage, pair_key
else:
    from pair_model import SECOND_LOOK, evidence_pairs, first_stage, pair_key

ROOT = Path(".local/events")
CACHE = "rerank.npz"
REPOSITORY = "onnx-community/gte-multilingual-reranker-base"
REV = "ee64367e35a2db0da46bb6497e13a18f8bd585cb"
# Full precision for the same reason as in embed.py. The 8-bit file moves scores by up to 0.9.
FILES = {"onnx/model.onnx": "4712afa6eed2ba8c3f00bf5b90f37fa2c58e60f4f22cf37763d4a48f523ffcc9",
         "tokenizer.json": "3ffb37461c391f096759f4a9bbbc329da0f36952f88bab061fcf84940c022e98"}
# Stop before the job's own limit, and keep the finished scores for the next run.
MAX_SECONDS = int(os.getenv("EVENT_SECONDS", "240"))


class Scores(dict):
    """Looks up a pair of titles by its digest."""

    def get(self, pair, default=None):
        return super().get(digest(pair), default)


def digest(pair):
    return sha256("\x1f".join((REV, *pair)).encode()).hexdigest()[:32]


def load(path=None):
    try:
        with np.load(path or ROOT / CACHE, allow_pickle=False) as data:
            return Scores((k, float(v)) for k, v in zip(data["keys"].tolist(), data["scores"]) if np.isfinite(v))
    except FileNotFoundError:
        return Scores()
    except Exception as exc:
        print("::warning::Rebuilding the reranker cache:", type(exc).__name__)
        return Scores()


def score(pairs, seconds=MAX_SECONDS):
    """Return {digest: score} for as many pairs as the time allows."""
    import onnxruntime as ort
    from tokenizers import Tokenizer
    if __package__:
        from .embed import asset
    else:
        from embed import asset
    start = time.monotonic()
    ROOT.mkdir(parents=True, exist_ok=True)
    source = dict(repository=REPOSITORY, revision=REV, files=FILES, prefix="gte-")
    tokenizer = Tokenizer.from_file(asset("tokenizer.json", **source))
    tokenizer.enable_truncation(max_length=192)
    tokenizer.no_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    model = ort.InferenceSession(asset("onnx/model.onnx", **source), sess_options=options,
                                 providers=["CPUExecutionProvider"])

    def one(pair):
        if time.monotonic() - start > seconds:
            return None
        text = tokenizer.encode(*pair)
        ids = np.array([text.ids], dtype=np.int64)
        logits = model.run(None, dict(input_ids=ids, attention_mask=np.ones_like(ids),
                                      token_type_ids=np.array([text.type_ids], dtype=np.int64)))[0]
        # Processors differ in the last digits. Rounding keeps them out of the decision trees.
        return round(float(logits[0][0]), 3)
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
        return {digest(p): v for p, v in zip(pairs, pool.map(one, pairs)) if v is not None}


def wanted(articles, vec):
    """Pairs of titles that need a second look. Rows must be ordered as in assign_stories."""
    times = [datetime.fromisoformat(a["publishedAt"].replace("Z", "+00:00")).timestamp() / 3600 for a in articles]
    shared = {pair for pair, n in evidence_pairs(articles, times).items() if n >= 6}
    _, pairs, _, values = first_stage(articles, vec, times, shared)
    return sorted({pair_key(articles[i], articles[j]) for (i, j), p in zip(pairs, values) if p >= SECOND_LOOK})


def update(articles, vec):
    start = time.monotonic()
    known = load()
    pairs = wanted(articles, vec)
    pending = [p for p in pairs if digest(p) not in known]
    if pending:
        known.update(score(pending))
    kept = sorted(k for k in map(digest, pairs) if k in known)
    np.savez(ROOT / "pending-rerank.npz", keys=np.array(kept), scores=np.array([known[k] for k in kept]))
    (ROOT / "pending-rerank.npz").replace(ROOT / CACHE)
    mark = sha256("".join(f"{k}{known[k]:.3f}" for k in kept).encode()).hexdigest()[:12]
    print(f"Reranker {len(kept)}/{len(pairs)} pairs, {len(pending)} new, {time.monotonic()-start:.1f}s, digest {mark}")
    if len(kept) < len(pairs):
        raise SystemExit("Ran out of time. The next run continues from here.")


if __name__ == "__main__":
    from build_site import is_trial
    from events import vectors
    data = json.loads(Path(".local/articles.json").read_bytes())
    # The same rows in the same order as the published build, because rarity depends on all titles.
    rows = sorted((a for a in data["articles"] if not is_trial(a)), key=lambda a: (a["publishedAt"], a["id"]))
    os.environ["EVENT_VECTORS"] = "1"
    found = vectors(rows)
    if not found:
        raise SystemExit("Run scripts/embed.py first")
    update(rows, found)
