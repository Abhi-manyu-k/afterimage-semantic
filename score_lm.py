"""Measure adaptation on unseen text and re-test the first batch after later writes."""

import math
from common import t, init
from experiment import restore, write, iterdata


def score(d, delta):
    top = d["top"]
    y = d["y"]
    pick = top.gather(1, (d["base"] + delta).argmax(1, keepdim=True))[:, 0]
    # Only the top 16 logits change. All remaining probability mass stays
    # in the denominator, even when the answer falls outside the shortlist.
    p = (d["base"] - d["logz"][:, None]).exp()
    correction = t.log1p((p * delta.expm1()).sum(1))
    nll = d["logz"] - d["gold"] - ((top == y[:, None]) * delta).sum(1) + correction
    return pick == y, nll


def measure(m, split, n, compare=False):
    data = {}
    for d in iterdata(split, n):
        changes = {"semantic": m.change(d)}
        if compare:
            g = m.components(d)[-1]
            changes.update(
                frozen=0 * g, global_only=0.5 * g, permuted=m.change(d, True)
            )
            if split == "val":
                for w in [0.25, 0.75, 1, 1.25]:
                    changes[f"global_{w}"] = g * w
        for key, delta in changes.items():
            data.setdefault(key, []).append(score(d, delta))
    return {k: tuple(t.cat(part) for part in zip(*v)) for k, v in data.items()}


def main():
    init()
    rows = []
    for n in [1000, 5000, 10000, 15000]:
        m = restore(n)
        for split, count in [("train", 1000), ("val", 3000), ("test", 4500)]:
            if split == "test" and n < 15000:
                continue
            for key, (acc, loss) in measure(m, split, count, n == 15000).items():
                lost = gained = ""
                if split == "train" and key == "semantic":
                    if n == 1000:
                        first = acc
                    lost = int((first & ~acc).sum())
                    gained = int((~first & acc).sum())
                row = dict(
                    after_requests=n,
                    split=split,
                    method=key,
                    targets=len(acc),
                    correct=int(acc.sum()),
                    accuracy=round(acc.float().mean().item(), 6),
                    nll=round(loss.mean().item(), 6),
                    ppl=round(math.exp(loss.mean().item()), 4),
                    lost=lost,
                    gained=gained,
                )
                print(row, flush=True)
                rows.append(row)
    write("language.csv", rows)


if __name__ == "__main__":
    main()
