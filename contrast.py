"""Generate a second view of each request with conversational scaffolding reduced."""

import csv
import hashlib
import subprocess
from common import t, work, init, load
from features import texts, embed
from transfer import words, STOP
from dictionary import pool
from experiment import views

BANK_REV = "57ec275d8078af65b7731c2a98be812d844a6d6b"
DIGEST = {
    "train": "b06e26ac675513959a63135f11b94ea7786ed02da65db93a5650d8838cbc664b",
    "test": "d12d6e3bc4c3103966ae786dc435913c0c563dfa328f5a3646d0e62cfeeb474d",
}


def banking(part):
    file = work / f"bank-{part}.csv"
    if not file.exists():
        url = f"https://raw.githubusercontent.com/PolyAI-LDN/task-specific-datasets/{BANK_REV}/banking_data/{part}.csv"
        subprocess.run(
            ["curl", "-fsSL", "--retry", "3", url, "-o", str(file)], check=True
        )
    if hashlib.sha256(file.read_bytes()).hexdigest() != DIGEST[part]:
        raise ValueError("Banking77 digest mismatch")
    with file.open() as f:
        return [(r["text"], r["category"]) for r in csv.DictReader(f)]


def bank_support():
    seen = {}
    out = []
    for s, k in banking("train"):
        seen[k] = seen.get(k, 0) + 1
        if seen[k] <= 5:
            out.append((s, k))
    return out


def focus(s):
    kept = [w for w in words(s) if w not in STOP]
    return " " + " ".join(kept) if kept else s


def compute(tok, lm, seq):
    order = sorted(range(len(seq)), key=lambda i: len(seq[i]))
    v = t.empty((len(seq), 5, 576), dtype=t.float16)
    for start in range(0, len(order), 48):
        ix = order[start : start + 48]
        v[ix] = embed(tok, lm, [seq[i] for i in ix]).half()
    return v


def pair(part):
    return pool(views(part)), pool(views("focus-" + part))


def main():
    init()
    tok, lm = load()
    for part in ["val", "test", "bank"]:
        seq = (
            texts(part)
            if part != "bank"
            else [s for s, _ in bank_support() + banking("test")]
        )
        for prefix in ["", "focus-"] if part == "bank" else ["focus-"]:
            file = work / f"{prefix}{part}-views.pt"
            if not file.exists():
                print("extract", file.name, len(seq), flush=True)
                t.save(
                    compute(tok, lm, [focus(s) for s in seq] if prefix else seq), file
                )


if __name__ == "__main__":
    main()
