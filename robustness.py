"""Re-enroll the new cohort from disjoint sets of support strings."""

from common import init, t, work, load
from stable_eval import banks
from contrast import pair, compute, banking, focus
from dictionary import pool
from transfer import labeled
from stable import Stable
from experiment import write
from safetensors.torch import load_file


def main():
    init()
    _, _, _, ok, y = labeled()
    x, z = pair("test")
    labels, _, (u, v), valid, by = banks()
    items = banking("train")
    f = work / "extra-support.pt"
    if not f.exists():
        tok, lm = load()
        seq = [s for k in labels for s in [a for a, b in items if b == k][5:25]]
        assert len(seq) == 77 * 20
        t.save((compute(tok, lm, seq), compute(tok, lm, [focus(s) for s in seq])), f)
    a, b = [pool(h.float()).reshape(77, 20, -1) for h in t.load(f, weights_only=True)]
    m = Stable()
    data = load_file(str(work / "stable.safetensors"))
    rows = []
    for i in range(0, 20, 5):
        m.load_state_dict(data)
        base = (m.scores(x, z).argmax(1) == y) & ok
        m.add_cohort(a[:, i : i + 5], b[:, i : i + 5])
        for method in ("calibrated", "plain"):
            if method == "plain":
                m.shift.zero_()
            now = m.scores(x, z).argmax(1)
            new = m.scores(u, v).argmax(1)
            rows.append(
                dict(
                    start=i + 5,
                    method=method,
                    old_before=int(base.sum()),
                    lost=int((base & (now != y)).sum()),
                    new_total=int(valid.sum()),
                    new_correct=int(((new == by + 150) & valid).sum()),
                )
            )
    print(rows)
    write("robustness.csv", rows)


if __name__ == "__main__":
    main()
