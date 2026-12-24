"""Encode public titles locally, reusing vectors from the same model revision."""
from pathlib import Path
from hashlib import sha256
import json
import time
import urllib.request

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

ROOT = Path(".local/events")
REV = "2c4055b12046f11709e9df2c122e59ffbdc2f900"


def asset(name, digest):
    path = ROOT / Path(name).name
    if not path.exists() or sha256(path.read_bytes()).hexdigest() != digest:
        url = f"https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2/resolve/{REV}/{name}"
        with urllib.request.urlopen(url, timeout=45) as response:
            raw = response.read()
        if sha256(raw).hexdigest() != digest:
            raise ValueError("Model digest mismatch")
        path.write_bytes(raw)
    return str(path)


def key(title):
    return sha256((REV + title).encode()).hexdigest()


def excerpt(row):
    text = row.get("summary","").strip()
    return text[:240] if len(text)>=48 and text!=row["title"] else ""


def encode(articles, cache_name="vectors.npz"):
    start = time.monotonic()
    ROOT.mkdir(parents=True, exist_ok=True)
    cache = ROOT / cache_name
    previous = {}
    if cache.exists():
        with np.load(cache, allow_pickle=False) as data:
            previous = dict(zip(data["keys"], data["vectors"]))
    keys = {key(a["title"]): a["title"] for a in articles}
    keys.update({key(t): t for a in articles if (t := excerpt(a))})
    pending = sorted(set(keys) - previous.keys(), key=lambda k: (len(keys[k]), k))
    if pending:
        tokenizer = Tokenizer.from_file(asset("tokenizer.json", "b60b6b43406a48bf3638526314f3d232d97058bc93472ff2de930d43686fa441"))
        tokenizer.enable_truncation(max_length=80)
        tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        model = ort.InferenceSession(asset("onnx/model_quantized.onnx",
            "66fc00f5f29afcaff34092e1bdd20008ca3918265a82fb9695a551e510cc4ebc"),
            sess_options=options, providers=["CPUExecutionProvider"])
        for offset in range(0, len(pending), 32):
            batch = pending[offset:offset + 32]
            encoded = tokenizer.encode_batch([keys[k] for k in batch])
            ids = np.array([e.ids for e in encoded], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            states = model.run(None, dict(input_ids=ids, attention_mask=mask, token_type_ids=np.zeros_like(ids)))[0]
            vectors = (states * mask[..., None]).sum(axis=1)
            vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
            previous.update(zip(batch, vectors.astype(np.float32)))
    np.savez(ROOT / "pending.npz", keys=list(keys), vectors=[previous[k] for k in keys])
    (ROOT / "pending.npz").replace(cache)
    print(f"MiniLM {len(keys)} texts, {len(pending)} new, {time.monotonic()-start:.1f}s")


if __name__ == "__main__":
    encode(json.loads(Path(".local/articles.json").read_bytes())["articles"])
