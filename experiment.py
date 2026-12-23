"""Chronological training on request text. No intent labels or replay."""

import csv
from common import t, init, work, results
from dictionary import pool
from prefixes import stream_order
from memory import Memory, size


def write(file, rows):
    with open(results / file, "w", newline="") as f:
        out = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def views(split):
    return t.load(work / (split + "-views.pt"), weights_only=True).float()


def get(split, start):
    return t.load(work / f"prefix-{split}-{start:05d}.pt", weights_only=True)


def iterdata(split, n):
    for i in range(0, n, 500):
        yield get(split, i)


def evaluate(m, d):
    delta = m.change(d)
    top = d["top"]
    y = d["y"]
    base = d["base"]
    out = top.gather(1, (base + delta).argmax(1, keepdim=True))[:, 0]
    return out == y


def train():
    init()
    x = pool(views("train"))
    order = stream_order(len(x))
    m = Memory()
    rows = []
    for i in range(0, len(order), 1000):
        m.observe(x[order[i : i + 1000]])
        for j in (i, i + 500):
            m.write(get("train", j))
        row = dict(utterances=int(m.seen[0]), targets=int(m.seen[1]), bytes=size(m))
        print(row, flush=True)
        rows.append(row)
        if i + 1000 in (1000, 5000, 10000, 15000):
            t.save(m.state_dict(), work / f"stage-{i + 1000}.pt")
    write("stream.csv", rows)
    return m


def restore(n=15000):
    m = Memory()
    m.load_state_dict(t.load(work / f"stage-{n}.pt", weights_only=True))
    return m


if __name__ == "__main__":
    train()
