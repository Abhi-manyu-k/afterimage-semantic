"""Warm up on 1,000 requests, then predict, reveal and write one target at a time."""

import argparse
import numpy as np
from safetensors.torch import save_file, load_file
from common import init, t, work
from experiment import views, get, write, restore
from prefixes import stream_order
from dictionary import pool, N
from features import unit
from memory import Memory, WIDTH, size
from score_lm import measure


def step(ids, values, global_counts, alpha, ix, top, base, p, y):
    # All arrays used across events are zero-copy views of fixed torch buffers.
    loc = ids[ix]
    v = values[:, ix].astype(np.float32)
    row, j, k = np.nonzero(loc[:, :, None] == top[None, None, :])
    a = np.zeros((2, 4, len(top)), np.float32)
    a[:, row, k] = v[:, row, j]
    g, h = global_counts[:, top].astype(np.float32)
    shift = 0.5 * np.log((g + 2) / (h + 2)).clip(-3, 3) + 0.8 * (
        alpha[:, None] * np.log((a[0] + 0.25) / (a[1] + 0.25))
    ).sum(0)
    prediction = top[(base + shift).argmax()]

    # Only now read the target. Coalesce tokens before truncation, including token 0.
    global_counts[0, y] += 1
    global_counts[1, top] += p
    # Append any unseen candidate and gold weights at the end of each row.
    extra = np.zeros((2, 4, len(top) + 1), np.float32)
    extra[1, :, :-1] = alpha[:, None] * p
    extra[1, row, k] = 0
    v[1, row, j] += alpha[row] * p[k]
    present = loc == y
    v[0, np.arange(4), present.argmax(1)] += alpha * present.any(1)
    if (top == y).any():
        extra[0, :, int((top == y).argmax())] = alpha * ~present.any(1)
    else:
        extra[0, :, -1] = alpha * ~present.any(1)
    val = np.concatenate([v, extra], 2)
    all_ids = np.empty((4, WIDTH + len(top) + 1), np.uint16)
    all_ids[:, :WIDTH] = loc
    all_ids[:, WIDTH:-1] = top
    all_ids[:, -1] = y
    keep = np.argpartition(-val.sum(0), WIDTH, axis=1)[:, :WIDTH]
    r = np.arange(4)[:, None]
    picked = val[:, r, keep]
    # Duplicate padding slots have token id zero. Canonicalize unused slots
    # to a sentinel chosen outside the vocabulary.
    ids[ix] = np.where(picked.sum(0) > 0, all_ids[r, keep], 65535)
    values[:, ix] = picked
    return prediction


def sequential(m, d, save=None):
    alpha, ix = m.route(d["x"])
    p = (d["base"] - d["logz"][:, None]).exp()
    args = [v.numpy() for v in (m.synapses, m.evidence, m.global_evidence)]
    data = [v.numpy() for v in (alpha, ix, d["top"], d["base"], p, d["y"])]
    pred = np.array([step(*args, *vals) for vals in zip(*data)])
    m.seen[1] += len(pred)
    if save is not None:
        t.save(t.from_numpy(pred), save)
    return int((pred == data[-1]).sum())


def main(mode):
    init()
    x = pool(views("train"))[stream_order(15000)]
    m = Memory()
    m.observe(x[:1000])
    if mode == "fixed":
        m.book.proto.copy_(unit(m.transform(x[:N]) - m.book.center))
    if mode == "random":
        m.book.proto.copy_(
            unit(t.randn(N, 576, generator=t.Generator().manual_seed(415)))
        )
    for j in [0, 500]:
        m.write(get("train", j))
    m.synapses.copy_(
        t.where(m.evidence.sum(0) > 0, m.synapses.int(), 65535).to(t.uint16)
    )
    first = measure(m, "train", 1000)["semantic"][0]
    rows = []
    total = correct = 0
    for i in range(1000, 15000, 1000):
        for j in [i, i + 500]:
            d = get("train", j)
            correct += sequential(
                m, d, work / f"pre-{j:05d}.pt" if mode == "learned" else None
            )
            total += len(d["y"])
        if mode == "learned":
            m.observe(x[i : i + 1000])
        else:
            m.seen[0] += 1000
        acc, loss = measure(m, "train", 1000)["semantic"]
        row = dict(
            requests=i + 1000,
            online_writes=total,
            pre_correct=correct,
            first_correct=int(first.sum()),
            now_correct=int(acc.sum()),
            lost=int((first & ~acc).sum()),
            gained=int((~first & acc).sum()),
            bytes=size(m),
        )
        print(row, flush=True)
        rows.append(row)
    write(f"online_{mode}.csv", rows)
    if mode == "learned":
        assert t.equal(m.book.proto, restore().book.proto)
        m.readout.copy_(load_file(str(work / "semantic.safetensors"))["readout"])
        save_file(m.state_dict(), str(work / "online.safetensors"))
    scores = measure(m, "test", 4500, True)
    out = [
        dict(
            model=name,
            targets=len(a),
            correct=int(a.sum()),
            accuracy=round(a.float().mean().item(), 6),
            nll=round(b.mean().item(), 6),
            ppl=round(b.mean().exp().item(), 4),
        )
        for name, (a, b) in scores.items()
    ]
    print(out)
    write(f"test_{mode}.csv", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["learned", "fixed", "random"])
    main(parser.parse_args().mode)
