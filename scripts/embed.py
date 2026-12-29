"""Encode public titles locally, reusing vectors from the same model revision."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import time
import urllib.request

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

ROOT = Path(".local/events")
REPOSITORY = "Xenova/multilingual-e5-small"
REV = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
# The 8-bit file gives other vectors on processors without VNNI, and with them other groups.
FILES = {"onnx/model.onnx": "4aa845c27760e06e9a686b9d8b5d440eae4b6612cd09e5b522b716d3941f77ff",
         "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"}
# Stop before the job's own limit, and keep the finished vectors for the next run.
MAX_SECONDS = 150


def asset(name, repository=REPOSITORY, revision=REV, files=FILES, prefix="e5-", url="https://huggingface.co/{repository}/resolve/{revision}/{name}"):
    path = ROOT / (prefix + Path(name).name)
    if not path.exists() or file_digest(path) != files[name]:
        url = url.format(repository=repository, revision=revision, name=name)
        partial = path.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=45) as response, partial.open("wb") as file:
            shutil.copyfileobj(response, file, 1 << 20)
        if file_digest(partial) != files[name]:
            partial.unlink()
            raise ValueError("Model digest mismatch")
        partial.replace(path)
    return str(path)


def file_digest(path):
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def key(title):
    return sha256((REV + "fp32" + title).encode()).hexdigest()


def load(path):
    """Return cached vectors. A damaged cache only costs time."""
    try:
        with np.load(path, allow_pickle=False) as data:
            found = dict(zip(data["keys"].tolist(), data["vectors"]))
        return {k: v for k, v in found.items() if v.shape == (384,) and np.isfinite(v).all()}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        print("::warning::Rebuilding the vector cache:", type(exc).__name__)
        return {}


def encode(articles, cache_name="vectors.npz"):
    start = time.monotonic()
    ROOT.mkdir(parents=True, exist_ok=True)
    cache = ROOT / cache_name
    known = load(cache)
    keys = {key(title): title for a in articles for title in (a["title"], a.get("formerTitle")) if title}
    pending = sorted(keys.keys() - known.keys())
    if pending:
        tokenizer = Tokenizer.from_file(asset("tokenizer.json"))
        tokenizer.enable_truncation(max_length=96)
        tokenizer.no_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        model = ort.InferenceSession(asset("onnx/model.onnx"),
                                     sess_options=options, providers=["CPUExecutionProvider"])

        def vector(name):
            # Padding in a batch would change the last digits, so encode one title at a time.
            if time.monotonic() - start > MAX_SECONDS:
                return None
            ids = np.array([tokenizer.encode("query: " + keys[name]).ids], dtype=np.int64)
            states = model.run(None, dict(input_ids=ids, attention_mask=np.ones_like(ids),
                                          token_type_ids=np.zeros_like(ids)))[0]
            mean = states[0].mean(axis=0)
            return (mean / max(np.linalg.norm(mean), 1e-9)).astype(np.float32)

        with ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
            known.update((k, v) for k, v in zip(pending, pool.map(vector, pending)) if v is not None)
    kept = sorted(keys.keys() & known.keys())
    np.savez(ROOT / "pending.npz", keys=np.array(kept), vectors=np.array([known[k] for k in kept]))
    (ROOT / "pending.npz").replace(cache)
    digest = sha256(b"".join(known[k].tobytes() for k in kept)).hexdigest()[:12]
    print(f"Embeddings {len(kept)}/{len(keys)} titles, {len(pending)} new, "
          f"{time.monotonic()-start:.1f}s, digest {digest}")
    if len(kept) < len(keys):
        raise SystemExit("Ran out of time. The next run continues from here.")


if __name__ == "__main__":
    from topic_model import labeled
    # The labeled titles too, so that the quality check judges the topic model and not the rules.
    encode([*json.loads(Path(".local/articles.json").read_bytes())["articles"], *(text for _, text in labeled())])
