"""Chronological decision protection using the frozen model's top three suggestions."""

from common import init, t, work
from experiment import write, get, restore
from legacy_audit import pack, count, restore_both
from memory import Memory
from safetensors.torch import save_file, load_file

CAPACITY = 42001


class Guard:
    def __init__(self, table=None):
        self.table = t.zeros(CAPACITY, dtype=t.uint32) if table is None else table
        self.slots = self.table.numpy()

    def find(self, top):
        a, b, c = map(int, top[:3])
        key = 1 + (((a * 49152 + b) * 49152 + c) * 2654435761 % 268435455)
        pos = key % len(self.slots)
        for _ in range(len(self.slots)):
            item = int(self.slots[pos])
            if not item:
                return pos, key, -1
            if (item >> 4) == key:
                return pos, key, item & 15
            pos = (pos + 1) % len(self.slots)
        return -1, key, -1

    def choose(self, top, prediction, gold=None):
        pos, key, rank = self.find(top)
        if rank >= 0:
            return top[rank], True
        if gold is not None and prediction == gold:
            if pos < 0:
                raise BufferError("Guard full")
            self.slots[pos] = (key << 4) | top.index(prediction)
        return prediction, False


def choose_all(guard, top, proposal, forced, labels=None):
    picks = []
    used = []
    for i, (cand, p, f) in enumerate(
        zip(top.tolist(), proposal.tolist(), forced.tolist())
    ):
        choice, hit = (
            (f, False)
            if f >= 0
            else guard.choose(cand, p, None if labels is None else labels[i])
        )
        picks.append(choice)
        used.append(hit)
    return t.tensor(picks), t.tensor(used)


def predict(m, d):
    rank = (d["base"] + m.change(d)).argmax(1)
    return d["top"].gather(1, rank[:, None])[:, 0]


def routes(split, i):
    return t.load(work / f"route-{split}-{i:05d}.pt", weights_only=True)


def learn():
    # The table never feeds back into the fast weights. Replay only their
    # recorded pre-write proposals so that both policies see the same inputs.
    m0 = restore(1000)
    guard = Guard()
    for i in range(0, 15000, 500):
        d = get("train", i)
        proposal = (
            predict(m0, d)
            if i < 1000
            else t.load(work / f"pre-{i:05d}.pt", weights_only=True)
        )
        picked, _ = choose_all(
            guard, d["top"], proposal, routes("train", i), d["y"].tolist()
        )
        t.save(picked, work / f"issued-{i:05d}.pt")
    return guard


def audit(m, guard):
    rows = []
    for name, split, start, end in [
        ("warmup", "train", 0, 1000),
        ("online", "train", 1000, 15000),
        ("test", "test", 0, 4500),
    ]:
        targets = correct = used = helped = harmed = issued = lost = 0
        for i in range(start, end, 500):
            d = get(split, i)
            forced = routes(split, i)
            proposal = predict(m, d)
            picked, hit = choose_all(guard, d["top"], proposal, forced)
            free = t.where(forced >= 0, forced, proposal) == d["y"]
            good = picked == d["y"]
            if split == "train":
                first = t.load(work / f"issued-{i:05d}.pt", weights_only=True) == d["y"]
                issued += int(first.sum())
                lost += int((first & ~good).sum())
            targets += len(good)
            correct += int(good.sum())
            used += int(hit.sum())
            helped += int((~free & good).sum())
            harmed += int((free & ~good).sum())
        rows.append(
            dict(
                split=name,
                targets=targets,
                without_guard=correct - helped + harmed,
                guarded=correct,
                hits=used,
                helped=helped,
                harmed=harmed,
                initial_correct=issued if split == "train" else "",
                lost=lost if split == "train" else "",
            )
        )
        print(rows[-1])
    write("guard.csv", rows)
    assert all(r["lost"] == 0 for r in rows[:2])


def main():
    init()
    old, _ = restore_both(work / "combined.safetensors")
    new = load_file(str(work / "online.safetensors"))
    guard = learn()
    state = {"legacy." + k: v for k, v in pack(old.state_dict()).items()}
    state.update(new)
    state["decisions"] = guard.table
    assert count(state) <= old.size()
    path = work / "protected.safetensors"
    save_file(state, str(path))
    state = load_file(str(path))
    rows = [
        dict(
            capacity=CAPACITY,
            occupied=int((guard.table != 0).sum()),
            table_bytes=guard.table.nbytes,
            total_bytes=count(state),
            previous_budget=old.size(),
        )
    ]
    print(rows)
    write("budget.csv", rows)
    m = Memory()
    m.load_state_dict({k: state[k] for k in m.state_dict()})
    audit(m, Guard(state["decisions"]))


if __name__ == "__main__":
    main()
