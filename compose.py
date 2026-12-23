"""Synthetic transfer to missing cells of a six-action by six-object grid."""

from common import init, t, work, load
from stable import Stable, coordinates, logits
from contrast import compute, focus
from experiment import write
from features import unit
from dictionary import pool
from safetensors.torch import load_file

# Three support terms and four independent query terms per object/action.
THINGS = [
    (
        "drone",
        "quadcopter",
        "flying camera",
        "aerial robot",
        "unmanned aircraft",
        "mini helicopter",
        "remote controlled aircraft",
    ),
    (
        "laptop",
        "notebook computer",
        "portable pc",
        "macbook",
        "folding computer",
        "windows notebook",
        "chromebook",
    ),
    (
        "headphones",
        "earbuds",
        "headset",
        "airpods",
        "earphones",
        "wireless ear pieces",
        "over ear speakers",
    ),
    (
        "wristwatch",
        "watch",
        "smartwatch",
        "timepiece",
        "fitness band",
        "wrist clock",
        "apple watch",
    ),
    (
        "printer",
        "inkjet",
        "laser printer",
        "photocopier",
        "office copier",
        "printing machine",
        "deskjet",
    ),
    (
        "phone",
        "mobile",
        "cellphone",
        "handset",
        "iphone",
        "smart phone",
        "android device",
    ),
]
ACTIONS = [
    (
        "find my {}",
        "help locate my {}",
        "where did i leave my {}",
        "i misplaced the {}",
        "my {} has gone missing",
        "can you track down the {}",
        "i lost my {} yesterday",
    ),
    (
        "repair my {}",
        "fix my {}",
        "my {} is broken",
        "the {} stopped working",
        "how to troubleshoot a faulty {}",
        "my {} needs servicing",
        "the {} is malfunctioning",
    ),
    (
        "sell my {}",
        "list the {} for sale",
        "trade in my {}",
        "get cash for a used {}",
        "how much could my {} fetch",
        "auction off this {}",
        "find a buyer for my {}",
    ),
    (
        "clean my {}",
        "remove dirt from my {}",
        "wipe down a {}",
        "dust off the {}",
        "get stains off the {}",
        "disinfect my {}",
        "sanitize the {}",
    ),
    (
        "charge my {}",
        "power up the {}",
        "the {} battery is low",
        "my {} has no juice left",
        "plug in this {}",
        "recharge the {}",
        "the {} needs electricity",
    ),
    (
        "return my {}",
        "get a refund for my {}",
        "send the {} back",
        "can i get my money back on the {}",
        "the shop needs to take this {} back",
        "i regret purchasing the {}",
        "undo my {} purchase",
    ),
]


def design():
    eye = t.eye(6)
    return t.cat([eye.repeat_interleave(6, 0), eye.repeat(6, 1)], 1)


def synthesize(support, seen, permute=False):
    # Fit one vector per factor with no interactions. No text for the missing
    # pairs is passed in. Only the support labels supply the factorization.
    matrix = design()
    ids = seen.nonzero().flatten()
    if permute:
        ids = ids[t.randperm(len(ids), generator=t.Generator().manual_seed(74))]
    solution = t.linalg.pinv(matrix[ids]) @ support.mean(1)
    predicted = unit(matrix @ solution)
    # Equalize the number of views per class for estimating shared covariance,
    # while keeping the observed samples for the known classes.
    all_values = predicted[:, None].repeat(1, support.size(1), 1)
    all_values[seen] = support
    return all_values


def main():
    init()
    tok, lm = load()
    seq = [
        a.format(obj)
        for act in ACTIONS
        for things in THINGS
        for a, obj in zip(act, things)
    ]
    raw, short = [
        pool(compute(tok, lm, items).float()).view(36, 7, -1)
        for items in (seq, [focus(s) for s in seq])
    ]
    rows = []
    for fold in range(3):
        ids = t.arange(36)
        seen = (ids // 6 + ids % 6) % 3 != fold
        # Each factor occurs in four known classes. Only the intersection is new.
        assert (design()[seen].sum(0) == 4).all()
        x, z = [a[~seen, 3:].flatten(0, 1) for a in (raw, short)]
        truth = ids[~seen].repeat_interleave(4)
        for key in ["shuffled", "frozen", "support", "portable", "full"]:
            m = Stable()
            m.load_state_dict(load_file(str(work / "stable.safetensors")))
            a, b = [
                synthesize(v[seen, :3], seen, key == "shuffled") for v in (raw, short)
            ]
            if key == "frozen":
                pred = (unit(x - m.mean) @ unit(a.mean(1) - m.mean).T).argmax(1)
                joint = ""
            else:
                h = m.make_rows(a, b, "portable" if key == "shuffled" else key)
                pred = logits(coordinates(x, z), h).argmax(1)
                m.add_cohort(a, b, method="portable" if key == "shuffled" else key)
                joint = int((m.scores(x, z).argmax(1) == truth + 150).sum())
            rows.append(
                dict(
                    fold=fold,
                    method=key,
                    total=len(truth),
                    correct=int((pred == truth).sum()),
                    action=int((pred // 6 == truth // 6).sum()),
                    object=int((pred % 6 == truth % 6).sum()),
                    joint_correct=joint,
                )
            )
    write("composition.csv", rows)


if __name__ == "__main__":
    main()
