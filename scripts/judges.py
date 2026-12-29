"""More readings of the weekly pairs, by models that never learn what the others said.

The first judge of blind_audit.py calls two reports of one event different more often than the other way round, and it
is unsure in every sixth pair. Asking it again does not help, because it repeats its mistakes.

  second  a model of another maker reads every pair and takes no shortcut by rules
  third   a larger model reads only the pairs where exactly one of the two was sure

`settle` gives a label where two judges are sure of the same answer and none is sure of the opposite. If the first two
contradict each other, the pair stays open and nobody is asked to break the tie: a vote would only hide that the
question is hard. review_pairs.py lists the open pairs for a review.

All models are free and run on the runner, one after the other, because together they do not fit into its memory. No
service is paid or asked. No judge is part of the product, and none sees a group.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.request

PORT = 8091
SECOND = "gemma-4-E4B-it-qat-q4_0"
THIRD = "Qwen3.5-9B-Q4_K_M"
# Address below huggingface.co, with the revision, and SHA-256.
FILES = {
    "first": ("unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
              "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"),
    "second": ("google/gemma-4-E4B-it-qat-q4_0-gguf/resolve/4b4a2c1d584be7264f87aac328a1bc739ce81b6c/gemma-4-E4B_q4_0-it.gguf",
               "676c35070db6dbe52f93e9c864ee0fba4eddea94b9c875d9cb10daff453fbaee"),
    "third": ("unsloth/Qwen3.5-9B-GGUF/resolve/3885219b6810b007914f3a7950a8d1b469d598a5/Qwen3.5-9B-Q4_K_M.gguf",
              "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8")}


def fetch(name, target):
    address, wanted = FILES[name]
    subprocess.run(["curl", "-fsSL", "--retry", "3", "https://huggingface.co/" + address, "-o", str(target)], check=True)
    with target.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != wanted:
            raise SystemExit(f"::error::The file of the {name} judge is not the expected one")


@contextmanager
def serve(name):
    """Download one judge, run its server and delete the file. The disk of a runner does not hold all three for sure.

    The folder JUDGES holds the program, which the workflow puts there.
    """
    home = Path(os.environ["JUDGES"])
    model, start = home / f"{name}.gguf", time.monotonic()
    fetch(name, model)
    with (home / f"{name}.log").open("w") as log:
        server = subprocess.Popen(
            [str(home / "llama-server"), "-m", str(model), "--host", "127.0.0.1", "--port", str(PORT),
             "-c", "6144", "-np", "2", "--cache-ram", "512"],
            env={**os.environ, "LD_LIBRARY_PATH": str(home)}, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(100):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=5):
                        break
                except OSError:
                    if server.poll() is not None:
                        break
                    time.sleep(3)
            else:
                server.kill()
            if server.poll() is not None:
                raise SystemExit(f"::error::The {name} judge did not start: " + (home / f"{name}.log").read_text(errors="replace")[-600:])
            yield
        finally:
            server.kill()
            server.wait()
            model.unlink()
            print(f"{name} judge: {(time.monotonic() - start) / 60:.0f} minutes")


def asker(prompt, grammar):
    """A judge behind the chat template of its own model. Returns the letter, or None without an answer."""
    def ask(left, right):
        text = "\n".join(f"Item {n}: " + json.dumps(item, ensure_ascii=False).replace("<", "\\u003c") for n, item in ((1, left), (2, right)))
        payload = dict(messages=[dict(role="system", content=prompt), dict(role="user", content=text)], grammar=grammar,
                       max_tokens=480, temperature=0, cache_prompt=True, chat_template_kwargs=dict(enable_thinking=False))
        request = urllib.request.Request(f"http://127.0.0.1:{PORT}/v1/chat/completions", json.dumps(payload).encode(),
                                         {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=600) as r:
            answer = re.search(r"\nAnswer: ([SRDN])\s*$", json.load(r)["choices"][0]["message"]["content"])
        return answer[1] if answer else None
    return ask


def verdict(items, classify):
    """Judge two items in both orders, without any rule. The judge sees no link."""
    shown = [{k: item[k] for k in ("time", "title", "text") if item.get(k)} for item in items]
    votes = [classify(*shown), classify(*reversed(shown))]
    if None in votes or votes.count("S") == 1:
        return votes, "C", "no_answer" if None in votes else "order_disagreement"
    return votes, "A" if votes[0] == "S" else "B", "same" if votes[0] == "S" else "different"


def undecided(first, second):
    """Can a third reading settle the pair? Not if the two contradict each other or neither is sure."""
    return (first == "C") != (second == "C")


def settle(first, second, third=None):
    """Return the label that counts and why."""
    if first == second != "C":
        return first, "agreed"
    if "C" not in (first, second):
        return "C", "judges_disagree"
    if first == second:
        return "C", "both_unsure"
    sure = second if first == "C" else first
    if third == sure:
        return sure, "two_of_three"
    return "C", "third_unsure" if third == "C" else "third_disagrees" if third else "one_unsure"


def read(cases, first, second=None, third=None, running=None, workers=1):
    """Return one record per case. `first` takes the two items and returns (votes, label, reason), the others a letter.

    Every judge finishes before the next one starts, and none is told an earlier answer.
    """
    def everyone(name, judge, items):
        def one(pair):
            votes, label, reason = judge(pair)
            return dict(votes=votes, label=label, reason=reason)
        if not items:
            return []
        if running is None:
            return [one(pair) for pair in items]
        with running(name), ThreadPoolExecutor(workers) as pool:
            return list(pool.map(one, items))
    found = [dict(first=answer) for answer in everyone("first", first, cases)]
    if second:
        for record, answer in zip(found, everyone("second", lambda pair: verdict(pair, second), cases)):
            record["second"] = answer
        if third:
            open_ = [n for n, r in enumerate(found) if undecided(r["first"]["label"], r["second"]["label"])]
            for n, answer in zip(open_, everyone("third", lambda pair: verdict(pair, third), [cases[n] for n in open_])):
                found[n]["third"] = answer
    for r in found:
        r["label"], r["reason"] = settle(r["first"]["label"], r["second"]["label"], r.get("third", {}).get("label")) if second else (
            r["first"]["label"], r["first"]["reason"])
    return found


def agreement(pairs):
    """Observed agreement and Cohen's kappa over the labels A, B and C of (first, second) pairs."""
    n = len(pairs)
    if not n:
        return None, None
    same = sum(a == b for a, b in pairs) / n
    chance = sum(sum(a == k for a, _ in pairs) * sum(b == k for _, b in pairs) for k in "ABC") / n ** 2
    return same, (same - chance) / (1 - chance) if chance < 1 else None
