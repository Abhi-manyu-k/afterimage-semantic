"""One chronological stream of unlabeled WikiText prose with the previous starting point."""

import pyarrow.parquet as pq

from common import init, load, t, work
from stories import stories

cache = work / "latent"
OLD = 128


def documents(tok, split="train", limit=400):
    lines = pq.read_table(work / (split + ".parquet"))["text"].to_pylist()
    seq = []
    for s in lines:
        if len(s) <= 660:
            continue
        row = tok.encode(s, add_special_tokens=False, verbose=False)[:99]
        if len(row) < 99:
            continue
        seq.append(row)
        if len(seq) >= limit:
            break
    if split == "train":
        seq = (
            seq[:8]
            + [tok.encode(s, add_special_tokens=False) for s in stories]
            + seq[8:10]
            + [seq[10][:35]]
            + seq[11:]
        )
        assert sum(len(a) - 3 for a in seq[:OLD]) == 12000
    return seq[:limit]


def padded(seq):
    ids = t.zeros(len(seq), 99, dtype=t.long)
    y = t.full((len(seq), 96), -1)
    for i, a in enumerate(seq):
        ids[i, : len(a)] = t.tensor(a)
        y[i, : len(a) - 3] = ids[i, 3 : len(a)]
    return ids, y


@t.no_grad()
def features(lm, seq):
    ids, y = padded(seq)
    o = lm.model(ids[:, :-1], use_cache=False, output_hidden_states=True)
    h = o.last_hidden_state[:, 2:]
    tops = []
    scores = []
    lse = []
    for v in h.flatten(0, 1).split(128):
        logits = v @ lm.lm_head.weight.T
        s, j = logits.topk(32, dim=1)
        tops.append(j.int())
        scores.append(s)
        lse.append(logits.logsumexp(1))
    return dict(
        ids=ids,
        y=y,
        low=o.hidden_states[3].half(),
        mid=o.hidden_states[16][:, 2:].half(),
        h=h.half(),
        top=t.cat(tops).reshape(len(y), 96, -1),
        scores=t.cat(scores).reshape(len(y), 96, -1),
        lse=t.cat(lse).reshape(y.shape),
    )


def saved(split, start=0, end=None):
    packs = []
    for f in sorted(cache.glob(split + "-*.pt")):
        i = int(f.stem.split("-")[-1])
        if i + 8 <= start or (end is not None and i >= end):
            continue
        d = t.load(f, weights_only=True)
        packs.append(
            {
                k: v[max(0, start - i) : None if end is None else end - i]
                for k, v in d.items()
            }
        )
    return {k: t.cat([b[k] for b in packs]) for k in packs[0]}


def prepare():
    init()
    tok, lm = load()
    cache.mkdir(exist_ok=True)
    t.save(lm.lm_head.weight.detach().clone(), cache / "head.pt")
    for split, n in [("train", 400)]:
        docs = documents(tok, split, n)
        for i in range(0, len(docs), 8):
            f = cache / f"{split}-{i:04d}.pt"
            if not f.exists():
                t.save(features(lm, docs[i : i + 8]), f)
            if i % 32 == 0:
                print(split, i + 8, len(docs), flush=True)


if __name__ == "__main__":
    prepare()
