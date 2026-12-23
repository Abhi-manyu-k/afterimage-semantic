"""Rebuild or import the 400-document checkpoint, pack and verify old predictions."""

import argparse
from pathlib import Path
from safetensors.torch import load_file, save_file
import corpus
from common import init, t, work
from experiment import write
from legacy.learner import Learner, filterread, unique
from legacy.reserve import addresses
from memory import Memory


def hits(model, ids):
    return filterread(model.filter, addresses(ids))


def pack(old):
    a = old["bank.free"]
    assert t.equal(a, a.mT)
    i, j = t.tril_indices(a.size(-1), a.size(-1))
    return {**old, "bank.free": a[:, i, j]}


def unpack(p):
    old = Learner()
    a = old.bank.free
    i, j = t.tril_indices(a.size(-1), a.size(-1))
    a[:, i, j] = a[:, j, i] = p["bank.free"]
    old.load_state_dict({**p, "bank.free": a})
    return old


def count(state):
    return sum(v.nbytes for v in state.values())


def assemble(legacy, new, path):
    packed = pack(legacy.state_dict())
    both = {"legacy." + k: v for k, v in packed.items()}
    both.update(new)
    assert count(both) <= legacy.size()
    save_file(both, str(path))
    return count(both)


def restore_both(path):
    both = load_file(str(path))
    old = unpack({k[7:]: v for k, v in both.items() if k.startswith("legacy.")})
    new = Memory()
    new.load_state_dict({k: v for k, v in both.items() if not k.startswith("legacy.")})
    return old, new


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--cache", type=Path, default=corpus.cache)
    args = parser.parse_args()
    corpus.cache = args.cache
    init()
    d = corpus.saved("train", 0, 400)
    w = t.load(args.cache / "head.pt", weights_only=True)
    mask, keep = unique(d)
    m = Learner()
    if args.source:
        m.load_state_dict(t.load(args.source, weights_only=True))
    else:
        stats = m.consolidate(d, w, steps=2600)
        print(stats, flush=True)
        assert "peak" in stats
        t.save(m.state_dict(), work / "rebuilt.pt")
    before = m.read(d, w)
    new = load_file(str(work / "online.safetensors"))
    path = work / "combined.safetensors"
    total = assemble(m, new, path)
    old, mem = restore_both(path)
    assert all(t.equal(v, old.state_dict()[k]) for k, v in m.state_dict().items())
    assert all(t.equal(v, mem.state_dict()[k]) for k, v in new.items())
    old.bank.free = pack(old.state_dict())["bank.free"]
    assert old.size() + count(new) == total
    valid = d["y"] >= 0
    assert hits(old, d["ids"][:, :-1])[valid].all()
    after = old.read(d, w)
    row = dict(
        old_targets=int(valid.sum()),
        unique=int(mask.sum()),
        compatible=int(keep.sum()),
        before=int((before == d["y"]).sum()),
        after=int((after == d["y"]).sum()),
        changed=int((after[valid] != before[valid]).sum()),
        old_bytes=m.size(),
        packed_bytes=total - count(new),
        semantic_bytes=count(new),
        combined_bytes=total,
    )
    print(row)
    assert row["changed"] == 0 and row["after"] == row["compatible"]
    write("legacy.csv", [row])


if __name__ == "__main__":
    main()
