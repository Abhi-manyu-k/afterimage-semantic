"""Measure label competition separately from parameter drift."""

from common import init, t, work
from experiment import views, write
from dictionary import pool
from prefixes import stream_order
from stable import Stable
from stable_eval import banks
from contrast import pair
from transfer import labeled
from memory import size
from safetensors.torch import load_file, save_file


def mixed():
    init()
    _, ix, _, ok, y = labeled()
    s, f = pair("val")
    x, z = pair("test")
    data = pool(views("train"))
    rows = []
    for seed in (307, 911, 2017):
        order = t.randperm(150, generator=t.Generator().manual_seed(seed))
        stream = data[stream_order(15000)]
        for method in ("raw", "support", "full"):
            m = Stable()
            entered = t.zeros(150, dtype=t.bool)
            initial = t.zeros_like(ok)
            prior = None
            for i, block in enumerate(stream.split(1000)):
                m.observe(block)
                if i not in (0, 7, 14):
                    continue
                ids = order.split(50)[i // 7]
                h = m.make_rows(s[ix[ids]], f[ix[ids]], method)
                m.enroll(ids, h)
                scores = m.scores(x, x if method == "raw" else z)
                if prior is not None:
                    assert t.equal(
                        scores[:, :150][:, entered], prior[:, :150][:, entered]
                    )
                now = (scores.argmax(1) == y) & ok
                old = entered[y] & ok
                entered[ids] = True
                new = entered[y] & ok & ~old
                initial |= now & new
                rows.append(
                    dict(
                        seed=seed,
                        method=method,
                        classes=int(entered.sum()),
                        total=int((entered[y] & ok).sum()),
                        correct=int(now.sum()),
                        new_total=int(new.sum()),
                        new_correct=int((now & new).sum()),
                        previously_correct=int((initial & old).sum()),
                        lost_to_competition=int((initial & ~now).sum()),
                        bytes=size(m),
                    )
                )
                prior = scores
    write("expansion.csv", rows)
    m = Stable()
    m.load_state_dict(load_file(str(work / "stable.safetensors")))
    before = m.scores(x, z)
    tags, (a, b), (u, v), valid, by = banks()
    m.enroll(t.arange(150, 227), m.make_rows(a, b))
    m.name_slots(150, ["bank/" + tag for tag in tags])
    after = m.scores(x, z)
    assert t.equal(before[:, :150], after[:, :150])
    save_file(m.state_dict(), str(work / "joint.safetensors"))
    scores = m.scores(u, v)
    rows = []
    for dataset, p, good, labels, start, stop in [
        ("clinc", after, ok, y, 0, 150),
        ("bank77", scores, valid, by + 150, 150, 227),
    ]:
        solo = p[:, start:stop].argmax(1) + start
        rows.append(
            dict(
                dataset=dataset,
                total=int(good.sum()),
                separate=int(((solo == labels) & good).sum()),
                joint=int(((p.argmax(1) == labels) & good).sum()),
                bytes=size(m),
            )
        )
    write("joint.csv", rows)
    print(rows)


if __name__ == "__main__":
    mixed()
