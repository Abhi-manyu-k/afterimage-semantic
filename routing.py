"""Measure legacy filter crossings and route those prefixes through the old model."""

from common import load, work, init, t
from legacy_audit import restore_both, hits
from prefixes import stream_order
from features import texts
from experiment import get, write
from corpus import features


def route_cache(old, tok, lm, split):
    seq = tok(texts(split), add_special_tokens=False).input_ids
    order = stream_order(len(seq))
    rows = []
    for i in range(0, len(order), 500):
        d = get(split, i)
        seqs = [seq[j] for j in order[i : i + 500]]
        ids = t.nn.utils.rnn.pad_sequence([t.tensor(s) for s in seqs], batch_first=True)
        a = hits(old, ids[:, :-1])
        valid = (
            t.arange(a.shape[1])[None, :] + 3
            < t.tensor([len(s) for s in seqs])[:, None]
        )
        seen = a & valid
        selected = seen.any(1).nonzero().flatten().tolist()
        pred = t.full(ids[:, :-1].shape, -1, dtype=t.long)
        if selected:
            y = old.read(features(lm, [seqs[j] for j in selected]), lm.lm_head.weight)
            for s, p in zip(selected, y):
                idx = seen[s].nonzero().flatten()
                pred[s, idx + 2] = p[idx]
        select = (
            t.arange(pred.shape[1])[None, :] + 1
            < t.tensor([len(s) for s in seqs])[:, None]
        )
        assert t.equal(ids[:, 1:][select], d["y"])
        forced = pred[select]
        t.save(forced, work / f"route-{split}-{i:05d}.pt")
        rows.append(
            dict(
                split=split,
                offset=i,
                crossings=int((forced >= 0).sum()),
                correct=int((forced == d["y"]).sum()),
            )
        )
    return rows


if __name__ == "__main__":
    init()
    tok, lm = load()
    old, _ = restore_both(work / "combined.safetensors")
    rows = route_cache(old, tok, lm, "train") + route_cache(old, tok, lm, "test")
    write("crossings.csv", rows)
    print(sum(r["crossings"] for r in rows))
