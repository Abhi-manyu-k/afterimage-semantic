"""Chronological word adaptation with a fixed set of semantic competitors."""

from common import t, init, work, root
from experiment import views, get, write
from online import sequential
from stable import Stable, coordinates
from dictionary import pool
from prefixes import stream_order
from transfer import labeled
from contrast import pair
from memory import size
from score_lm import measure
from safetensors.torch import save_file, load_file


def main():
    init()
    names, support, _, ok, y = labeled()
    a, b = pair("val")
    x, z = pair("test")
    data = pool(views("train"))[stream_order(15000)]
    m = Stable()
    budget = size(m)
    base = load_file(str(root / "weights/online.safetensors"))
    assert budget <= sum(v.nbytes for v in base.values())
    rows = []
    for i, block in enumerate(data.split(1000)):
        if not i:
            m.observe(block)
            for j in [0, 500]:
                m.write(get("train", j))
            m.synapses.copy_(
                t.where(m.evidence.sum(0) > 0, m.synapses.int(), 65535).to(t.uint16)
            )
            m.enroll(t.arange(150), m.make_rows(a[support], b[support]))
            m.name_slots(0, names)
            m.origin.copy_(coordinates(a[support], b[support]).mean((0, 1)))
            start = m.scores(x, z)
            original = (start.argmax(1) == y) & ok
            previous = original
            ever = original.clone()
            any_loss = t.zeros_like(ever)
            pre = 0
        else:
            for j in [1000 * i, 1000 * i + 500]:
                pre += sequential(m, get("train", j))
            m.observe(block)
        scores = m.scores(x, z)
        correct = (scores.argmax(1) == y) & ok
        assert t.equal(start, scores) and size(m) == budget
        any_loss |= ever & ~correct
        ever |= correct
        rows.append(
            dict(
                requests=int(m.seen[0]),
                targets=int(m.seen[1]),
                writes=int(m.seen[1]) - 8336,
                before_write_correct=pre,
                total=int(ok.sum()),
                correct=int(correct.sum()),
                lost=int((original & ~correct).sum()),
                step_lost=int((previous & ~correct).sum()),
                ever_lost=int(any_loss.sum()),
                bytes=budget,
            )
        )
        previous = correct
        print(rows[-1], flush=True)
    assert all(t.equal(v, m.state_dict()[k]) for k, v in base.items() if k != "readout")
    write("stable_stream.csv", rows)
    good, loss = measure(m, "test", 4500)["semantic"]
    write(
        "stable_lm.csv",
        [
            dict(
                correct=int(good.sum()),
                targets=len(good),
                ppl=round(loss.mean().exp().item(), 4),
            )
        ],
    )
    save_file(m.state_dict(), str(work / "stable.safetensors"))


if __name__ == "__main__":
    main()
