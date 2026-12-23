"""Measure semantic drift and transfer to held-out intents."""

from common import init, t
from experiment import views, restore, write
from features import unit
from dictionary import pool
from transfer import labeled
from memory import Memory
from prefixes import stream_order
import json
from common import work


def test(z, support, gold):
    head = unit(z[support].mean(1)).half().float()
    return (z[3000:] @ head.T).argmax(1) == gold


def main():
    init()
    labels, support, _, ok, y = labeled()
    x = t.cat([pool(views("val")), pool(views("test"))])
    initial = restore(1000)
    head = unit(initial.code(x[:3000])[support].mean(1)).half().float()
    rows = []
    for n in (1000, 5000, 10000, 15000):
        m = restore(n)
        now = ((m.code(x[3000:]) @ head.T).argmax(1) == y)[ok]
        if n == 1000:
            first = now
        rows.append(
            dict(
                requests=n,
                correct=int(now.sum()),
                total=len(now),
                lost=int((first & ~now).sum()),
                gained=int((now & ~first).sum()),
            )
        )
    write("drift.csv", rows)
    print(rows)
    # A separate diagnostic. Only the evaluator sees labels to REMOVE categories
    # before learning. Each test class is scored in exactly one of three folds.
    data = json.loads((work / "clinc.json").read_text())
    ids = t.tensor([labels.index(k) for _, k in data["train"]])
    train = pool(views("train"))
    rows = []
    for fold in range(3):
        select = ids % 3 != fold
        stream = train[select][stream_order(int(select.sum()))]
        m = Memory()
        for u in stream.split(1000):
            m.observe(u)
        for key, z in [
            ("frozen", unit(x - m.mean)),
            ("whitened", m.transform(x)),
            ("semantic", m.code(x)),
        ]:
            for shots in (1, 5):
                acc = test(z, support[:, :shots], y)[ok & (y % 3 == fold)]
                rows.append(
                    dict(
                        fold=fold,
                        method=key,
                        shots=shots,
                        count=len(acc),
                        correct=int(acc.sum()),
                    )
                )
    write("unseen.csv", rows)
    print(rows)


if __name__ == "__main__":
    main()
