"""Resample support examples to check sensitivity to the few-shot split."""

from common import init, t
from experiment import views, restore, write
from features import unit
from dictionary import pool
from transfer import labeled
from drift import test


def main():
    init()
    m = restore()
    _, support, _, ok, y = labeled()
    x = t.cat([pool(views("val")), pool(views("test"))])
    reps = {
        "frozen": unit(x - m.mean),
        "whitened": m.transform(x),
        "semantic": m.code(x),
    }
    rows = []
    # Restrict draws to the five designated support items for each class.
    for i in range(24):
        sample = support.gather(1, t.randint(5, (150, 1)))
        row = dict(draw=i, total=int(ok.sum()))
        for name, z in reps.items():
            row[name] = int(test(z, sample, y)[ok].sum())
        rows.append(row)
    write("supports.csv", rows)
    for k in reps:
        a = t.tensor([r[k] for r in rows]) / ok.sum()
        print(k, float(a.mean()), float(a.std()), float(a.min()), float(a.max()))


if __name__ == "__main__":
    main()
