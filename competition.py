"""Measure the retention-price curve when two label spaces compete."""

from common import init, t, work
from experiment import write
from stable import coordinates, Stable
from stable_eval import banks
from contrast import pair
from transfer import labeled
from safetensors.torch import load_file, save_file
from memory import size


def main():
    init()
    _, ix, _, keep, y = labeled()
    s, f = pair("val")
    x, z = pair("test")
    names, (a, b), (u, v), valid, by = banks()
    m = Stable()
    m.load_state_dict(load_file(str(work / "joint.safetensors")))
    # Two support means are the only extra state. They can be accumulated
    # independently when each cohort arrives and stored in half precision.
    old = coordinates(s[ix], f[ix]).mean((0, 1)).half()
    new = coordinates(a, b).mean((0, 1)).half()
    q = coordinates(t.cat([x[keep], u[valid]]), t.cat([z[keep], v[valid]]))
    scores = m.scores(t.cat([x[keep], u[valid]]), t.cat([z[keep], v[valid]]))
    ao, io = scores[:, :150].max(1)
    an, jn = scores[:, 150:].max(1)
    n = int(keep.sum())
    base = io[:n] == y[keep]
    fresh = jn[n:] == by[valid]
    shift = new.float() - old.float()
    domain = (q - 0.5 * (old.float() + new.float())) @ shift / shift.square().sum()
    # Whitened mean shift gives less weight to common directions of variation.
    discriminant = t.linalg.solve(m.prior() + 0.5 * t.eye(len(shift)), shift)
    fisher = (
        (q - 0.5 * (old.float() + new.float())) @ discriminant / (discriminant @ shift)
    )
    rows = []
    for rule, gap in [
        ("score", an - ao),
        ("mean", domain),
        ("combined", an - ao + 0.25 * domain),
        ("discriminant", an - ao + 0.25 * fisher),
    ]:
        # Diagnostic only. The last threshold is selected using test outcomes
        # and gives an optimistic upper bound for this family on this sample.
        for point, threshold in [
            ("natural", 0.0),
            ("protect_005", 0.05),
            ("protect_010", 0.1),
            ("protect_020", 0.2),
            ("oracle_zero_loss", float(gap[:n][base].max())),
        ]:
            accept = gap > threshold
            lost = int((base & accept[:n]).sum())
            new_correct = int((fresh & accept[n:]).sum())
            rows.append(
                dict(
                    rule=rule,
                    setting=point,
                    threshold=round(threshold, 7),
                    old_total=n,
                    old_before=int(base.sum()),
                    lost=lost,
                    new_total=len(fresh),
                    new_correct=new_correct,
                    joint_correct=int(base.sum()) - lost + new_correct,
                    bytes=size(m),
                )
            )
    write("competition.csv", rows)
    m.load_state_dict(load_file(str(work / "stable.safetensors")))
    assert t.equal(m.origin, old)
    m.add_cohort(a, b)
    m.name_slots(150, ["bank/" + tag for tag in names])
    save_file(m.state_dict(), str(work / "expanded.safetensors"))
    m.load_state_dict(load_file(str(work / "expanded.safetensors")))
    old_pred = m.scores(x, z).argmax(1)
    new_pred = m.scores(u, v).argmax(1)
    target = next(
        r for r in rows if r["rule"] == "discriminant" and r["setting"] == "protect_010"
    )
    assert int(((old_pred == y) & keep).sum()) == target["old_before"] - target["lost"]
    assert int(((new_pred == by + 150) & valid).sum()) == target["new_correct"]
    print(target)


if __name__ == "__main__":
    main()
